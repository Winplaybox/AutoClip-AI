"""Persistent local processing queue with pause, scheduled starts and explicit interrupted-job retry."""
from contextlib import asynccontextmanager, closing, contextmanager
import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from fastapi import APIRouter, HTTPException

log=logging.getLogger(__name__)
SQLITE_BUSY_TIMEOUT=1.5
WORKER_JOIN_TIMEOUT=2

def database_busy(error):
    return (getattr(error,'sqlite_errorcode',0)&0xff) in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED)

def log_busy(operation,error):
    log.warning('Processing queue %s deferred: %s (%s): %s',operation,type(error).__name__,error.sqlite_errorname,error)

class JobQueue:
    def __init__(self,path,handlers,state,autostart=True):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.handlers=handlers;self.state=state;self.wake=threading.Event();self.stopped=threading.Event()
        self.worker=None
        self.initialized=False;self.init_lock=threading.Lock()
        try:self.initialize()
        except sqlite3.OperationalError as error:
            if not database_busy(error):raise
            log_busy('initialization',error)
        if autostart:
            self.start()

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path,timeout=SQLITE_BUSY_TIMEOUT)) as db, db:
            db.row_factory=sqlite3.Row
            yield db

    def initialize(self):
        with self.init_lock:
            if self.initialized:return
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,kind TEXT,payload TEXT,status TEXT,created REAL,updated REAL,not_before REAL,child TEXT,result TEXT,attempts INTEGER)')
                db.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT)')
                db.execute("UPDATE jobs SET status='interrupted',updated=? WHERE status='running'",(time.time(),))
            self.initialized=True

    @contextmanager
    def connect(self):
        self.initialize()
        with self._connect() as db:yield db

    def rows(self):
        with self.connect() as db:rows=db.execute('SELECT * FROM jobs ORDER BY created DESC').fetchall()
        return [self.decode(row) for row in rows]

    @staticmethod
    def decode(row):
        item=dict(row);item['payload']=json.loads(item['payload']);item['result']=json.loads(item['result'] or '{}')
        return item

    def _get(self,db,job):
        row=db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone()
        if row is None:raise HTTPException(404,'Queued job not found.')
        return self.decode(row)

    def get(self,job):
        with self.connect() as db:return self._get(db,job)

    def enqueue(self,kind,payload,not_before=0):
        if kind not in self.handlers:raise HTTPException(400,'Unsupported processing job.')
        job=uuid.uuid4().hex;now=time.time()
        with self.connect() as db:
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',(job,kind,json.dumps(payload),'queued',now,now,not_before,None,'{}',0))
            item=self._get(db,job)
        self.wake.set();return item

    def paused(self):
        with self.connect() as db:row=db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
        return bool(row and row['value']=='1')

    def pause(self,value):
        with self.connect() as db:db.execute("INSERT OR REPLACE INTO settings VALUES('paused',?)",('1' if value else '0',))
        self.wake.set()

    def change(self,job,action):
        row=self.get(job)
        if action=='cancel':
            if row['status']!='queued':raise HTTPException(409,'Only waiting jobs can be canceled here. Running work is preserved.')
            status='canceled'
        elif action=='retry':
            if row['status'] not in ('error','interrupted','canceled'):raise HTTPException(409,'Only failed, interrupted or canceled jobs can be retried.')
            status='queued'
        else:raise HTTPException(400,'Choose retry or cancel.')
        with self.connect() as db:
            db.execute('UPDATE jobs SET status=?,child=NULL,result=?,updated=?,not_before=? WHERE id=?',(status,'{}',time.time(),0,job))
            item=self._get(db,job)
        self.wake.set();return item

    def claim(self):
        if self.paused():return None
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM jobs WHERE status='queued' AND not_before<=? ORDER BY created LIMIT 1",(time.time(),)).fetchone()
            if row is None:return None
            db.execute("UPDATE jobs SET status='running',attempts=attempts+1,updated=? WHERE id=?",(time.time(),row['id']))
            return self._get(db,row['id'])

    def retry_busy(self,operation,action):
        warned=False
        while not self.stopped.is_set():
            try:return action()
            except sqlite3.OperationalError as error:
                if not database_busy(error):raise
                if not warned:
                    log_busy(operation,error)
                    warned=True
                self.stopped.wait(.5)

    def record(self,operation,sql,params):
        def write():
            with self.connect() as db:db.execute(sql,params)
        self.retry_busy(operation,write)

    def run_once(self):
        job=self.claim()
        if job is None:return False
        try:
            started=self.handlers[job['kind']](job['payload']);child=started['job']
            self.record('save child','UPDATE jobs SET child=? WHERE id=?',(child,job['id']))
            while not self.stopped.is_set():
                result=dict(self.state.get(child,{}))
                if result.get('status') not in ('running','queued',None):break
                self.record('save progress','UPDATE jobs SET result=?,updated=? WHERE id=?',(json.dumps(result),time.time(),job['id']))
                self.stopped.wait(.4)
            if self.stopped.is_set():return True
            status='done' if result.get('status')=='done' else 'error'
        except Exception as error:
            status='error';result={'status':'error','error':str(getattr(error,'detail',error))[-1000:]}
        self.record('save result','UPDATE jobs SET status=?,result=?,updated=? WHERE id=?',(status,json.dumps(result),time.time(),job['id']))
        return True

    def run(self):
        while not self.stopped.is_set():
            if not self.retry_busy('poll',self.run_once):self.wake.wait(.5);self.wake.clear()

    def start(self):
        if self.worker is not None and self.worker.is_alive():return
        self.stopped.clear()
        self.worker=threading.Thread(target=self.run,daemon=True);self.worker.start()

    def close(self):
        self.stopped.set();self.wake.set()
        if self.worker is not None:
            self.worker.join(timeout=WORKER_JOIN_TIMEOUT)
            if self.worker.is_alive():
                log.warning('Processing queue worker still running after %s seconds of shutdown',WORKER_JOIN_TIMEOUT)

def attach(app,data,state,handlers):
    queue=JobQueue(Path(data)/'jobs.sqlite3',handlers,state,autostart=False)
    app.processing_queue=queue

    @asynccontextmanager
    async def lifespan(_):
        queue.start()
        try:
            yield
        finally:
            queue.close()

    router=APIRouter(lifespan=lifespan)

    @contextmanager
    def queue_request(operation):
        try:yield
        except sqlite3.OperationalError as error:
            if not database_busy(error):raise
            log_busy(operation,error)
            raise HTTPException(503,'Processing queue database is busy. Try again shortly.') from None

    @router.get('/queue')
    def listing():
        with queue_request('list'):
            return {'paused':queue.paused(),'jobs':queue.rows(),
                    'policy':'Queued processing jobs run sequentially; existing render acceleration is unchanged. Interrupted jobs wait for explicit retry.'}

    @router.post('/queue')
    def add(body:dict):
        payload=body.get('payload')
        if not isinstance(payload,dict):raise HTTPException(400,'Provide job settings.')
        kind=str(body.get('kind','make'))
        if kind=='make' and not (payload.get('url') or payload.get('id')):raise HTTPException(400,'Choose a source video.')
        try:
            when=float(body.get('not_before',0))
            if not 0<=when<time.time()+366*86400:raise ValueError()
        except (ValueError,TypeError,OverflowError):raise HTTPException(400,'Choose a valid start time within one year.')
        with queue_request('enqueue'):return queue.enqueue(kind,payload,when)

    @router.post('/queue/pause')
    def pause(body:dict):
        paused=bool(body.get('paused'))
        with queue_request('pause'):queue.pause(paused)
        return {'paused':paused}

    @router.post('/queue/{job}/{action}')
    def action(job:str,action:str):
        with queue_request('change job'):return queue.change(job,action)

    app.include_router(router)
