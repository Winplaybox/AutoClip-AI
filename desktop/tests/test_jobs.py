from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import Mock
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from jobs import JobQueue, attach
from standalone import attach as attach_standalone

class DurableQueue(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/'jobs.sqlite3';self.state={};self.calls=[]
        def handler(payload):
            self.calls.append(payload);child='child'+str(len(self.calls));self.state[child]={'status':'done','value':payload['value']};return {'job':child}
        self.handlers={'export':handler}
        self.queue=JobQueue(self.path,self.handlers,self.state,autostart=False)

    def test_connections_close_after_commit_and_rollback(self):
        with self.queue.connect() as db:
            db.execute("INSERT INTO settings VALUES ('paused','1')")
        with self.assertRaisesRegex(sqlite3.ProgrammingError,'closed database'):
            db.execute('SELECT 1')
        self.assertTrue(self.queue.paused())

        with self.assertRaisesRegex(ValueError,'abort transaction'):
            with self.queue.connect() as db:
                db.execute("UPDATE settings SET value='0' WHERE key='paused'")
                raise ValueError('abort transaction')
        with self.assertRaisesRegex(sqlite3.ProgrammingError,'closed database'):
            db.execute('SELECT 1')
        self.assertTrue(self.queue.paused())

    def test_connections_wait_up_to_1500_ms_on_sqlite_contention(self):
        with self.queue.connect() as db:
            self.assertEqual(db.execute('PRAGMA busy_timeout').fetchone()[0],1500)

    def test_pause_and_resume_preserve_payload_and_order(self):
        one=self.queue.enqueue('export',{'value':1});self.queue.enqueue('export',{'value':2})
        self.queue.pause(True);self.assertFalse(self.queue.run_once());self.assertEqual(self.calls,[])
        restarted=JobQueue(self.path,self.handlers,self.state,autostart=False)
        self.assertTrue(restarted.paused());restarted.pause(False)
        self.assertTrue(restarted.run_once());self.assertTrue(restarted.run_once())
        self.assertEqual([p['value'] for p in self.calls],[1,2]);self.assertEqual(restarted.get(one['id'])['status'],'done')

    def test_scheduled_and_canceled_jobs_do_not_run(self):
        future=self.queue.enqueue('export',{'value':1},time.time()+1000)
        canceled=self.queue.enqueue('export',{'value':2});self.queue.change(canceled['id'],'cancel')
        self.assertFalse(self.queue.run_once());self.assertEqual(self.calls,[])
        self.queue.change(canceled['id'],'retry');self.assertTrue(self.queue.run_once())
        self.assertEqual(self.calls,[{'value':2}]);self.assertEqual(self.queue.get(future['id'])['status'],'queued')

    def test_restart_marks_running_job_interrupted_without_duplicate_execution(self):
        item=self.queue.enqueue('export',{'value':3});self.queue.claim()
        restarted=JobQueue(self.path,self.handlers,self.state,autostart=False)
        self.assertEqual(restarted.get(item['id'])['status'],'interrupted');self.assertFalse(restarted.run_once())
        restarted.change(item['id'],'retry');self.assertTrue(restarted.run_once());self.assertEqual(len(self.calls),1)

    def test_failed_handler_records_error_and_accepts_retry(self):
        def broken(payload):raise ValueError('Controlled render failure')
        self.queue.handlers={'export':broken};item=self.queue.enqueue('export',{'value':1});self.queue.run_once()
        self.assertEqual(self.queue.get(item['id'])['status'],'error')
        self.assertIn('Controlled render failure',self.queue.get(item['id'])['result']['error'])
        with self.assertRaises(HTTPException):self.queue.change(item['id'],'unknown')


def test_queue_worker_runs_only_during_app_lifespan(tmp_path):
    app=FastAPI()
    attach(app,tmp_path,{},{})
    queue=app.processing_queue
    assert queue.worker is None
    with TestClient(app) as client:
        worker=queue.worker
        assert worker.is_alive()
        assert client.get('/queue').json()['jobs']==[]
    assert not worker.is_alive()


def test_queue_shutdown_bounds_join_and_warns_if_worker_is_still_running(tmp_path,caplog):
    queue=JobQueue(tmp_path/'jobs.sqlite3',{},{},autostart=False)
    queue.worker=Mock()
    queue.worker.is_alive.return_value=True

    queue.close()

    assert queue.stopped.is_set()
    assert queue.wake.is_set()
    queue.worker.join.assert_called_once_with(timeout=2)
    assert 'Processing queue worker still running after 2 seconds of shutdown' in caplog.messages


def wait_for(check):
    deadline=time.monotonic()+4
    while time.monotonic()<deadline:
        if check():return
        time.sleep(.02)
    assert check()


@pytest.mark.parametrize('lock_mode',['IMMEDIATE','EXCLUSIVE'])
def test_queue_startup_recovers_from_locked_database(tmp_path,caplog,lock_mode):
    app=FastAPI()
    attach_standalone(app,tmp_path,{},None)
    started=Event()

    def handler(_payload):
        started.set()
        return {'job':'child'}

    path=tmp_path/'jobs.sqlite3'
    handlers={'export':handler}
    queued=JobQueue(path,handlers,{},autostart=False).enqueue('export',{})
    with closing(sqlite3.connect(path)) as writer:
        writer.execute(f'BEGIN {lock_mode}')
        attach(app,tmp_path,{'child':{'status':'done'}},handlers)
        with TestClient(app) as client:
            assert client.get('/healthz').status_code==200
            response=client.get('/queue')
            assert response.status_code==503
            assert response.json()['detail']=='Processing queue database is busy. Try again shortly.'
            assert 'Processing queue initialization deferred: OperationalError (SQLITE_BUSY): database is locked' in caplog.text
            wait_for(lambda:'Processing queue poll deferred' in caplog.text)
            assert not started.is_set()

            writer.rollback()
            assert started.wait(4)
            wait_for(lambda:app.processing_queue.get(queued['id'])['status']=='done')
            assert client.get('/queue').status_code==200


def test_queue_retries_result_writes_without_running_job_twice(tmp_path,caplog):
    app=FastAPI()
    attach_standalone(app,tmp_path,{},None)
    started=Event();finish=Event();calls=[]

    def handler(payload):
        calls.append(payload)
        started.set()
        finish.wait(4)
        return {'job':'child'}

    attach(app,tmp_path,{'child':{'status':'done'}},{'export':handler})
    queue=app.processing_queue
    queued=queue.enqueue('export',{'value':1})
    with closing(sqlite3.connect(queue.path)) as writer, TestClient(app) as client:
        assert started.wait(4)
        writer.execute('BEGIN IMMEDIATE')
        try:
            finish.set()
            assert client.get('/healthz').status_code==200
            assert client.post('/queue/pause',json={'paused':True}).status_code==503
            wait_for(lambda:'Processing queue save child deferred' in caplog.text)
        finally:
            writer.rollback()
        wait_for(lambda:queue.get(queued['id'])['status']=='done')
        assert calls==[{'value':1}]


if __name__=='__main__':unittest.main()
