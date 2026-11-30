from datetime import datetime, time as clock, timedelta, timezone
import json
import re
import sqlite3
from threading import Event, Lock, Thread
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from admin_publish import PUBLISHERS, PublishError
from admin_store import PLATFORMS


DEFAULT = dict(timezone='Asia/Kolkata', slots=['18:00'], daily=1, active=[])
WAIT = 30
IG_PREPARE = 600
MAX_ATTEMPTS = 6


def schedule_settings(value):
    slots, daily, active = (value.get(k) for k in ('slots', 'daily', 'active'))
    if (not isinstance(slots, list) or not 1 <= len(slots) <= 24
        or any(not isinstance(t, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', t) for t in slots)
        or len(set(slots)) != len(slots) or type(daily) is not int or not 1 <= daily <= len(slots)
        or not isinstance(active, list) or any(p not in PLATFORMS for p in active)):
        raise ValueError('Enter distinct HH:MM slots, valid platforms and a daily limit no higher than the slot count.')
    try:
        zone = ZoneInfo(value.get('timezone', ''))
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        raise ValueError('Enter a valid IANA timezone, such as Asia/Kolkata.') from None
    return dict(timezone=zone.key, slots=sorted(slots), daily=daily, active=list(dict.fromkeys(active)))


def next_slot(settings, reserved, now):
    zone = ZoneInfo(settings['timezone'])
    local_day = datetime.fromtimestamp(now, zone).date()
    start = now + 660
    for i in range(29):
        day = local_day + timedelta(days=i)
        count = sum(datetime.fromtimestamp(s, zone).date() == day for s in reserved)
        if count >= settings['daily']:
            continue
        for value in settings['slots']:
            candidate = datetime.combine(day, clock.fromisoformat(value), zone)
            timestamp = int(candidate.timestamp())
            if datetime.fromtimestamp(timestamp, zone).replace(tzinfo=None) != candidate.replace(tzinfo=None):
                continue
            if start <= timestamp and timestamp not in reserved:
                return timestamp
    raise ValueError('No free slots in the next 29 days. Add more time slots or raise the daily limit.')


def copy_fields(platform, value):
    if not isinstance(value, dict):
        raise ValueError('Enter platform copy.')
    limits = {'title': 100, 'description': 5000} if platform == 'youtube' else {'caption': 2200}
    result = {}
    for field, limit in limits.items():
        text = value.get(field)
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= limit:
            raise ValueError(f'{field.capitalize()} must be 1–{limit} characters.')
        result[field] = text.strip()
    if platform == 'youtube':
        tags = value.get('tags')
        if (not isinstance(tags, list) or any(not isinstance(t, str) or not t.strip() for t in tags)
            or len(', '.join(tags)) > 500):
            raise ValueError('YouTube tags must total 500 characters or fewer.')
        result.update(tags=[tag.strip() for tag in tags], categoryId='22')
    return result


class Scheduler:
    def __init__(self, store, data):
        self.store = store
        self.data = data
        self.halt = Event()
        self.wake = Event()
        self.thread = None
        self.lock = Lock()

    def start(self):
        with self.lock:
            if not self.store.path.exists() or self.thread and self.thread.is_alive():
                return
            self.halt.clear()
            self.thread = Thread(target=self._work, daemon=True)
            self.thread.start()

    def stop(self):
        self.halt.set()
        self.wake.set()

    def enqueue(self, batch, entries):
        settings = self.store.get('schedule', DEFAULT)
        accounts = {p: self.store.get('account:'+p, include_secrets=False) for p in PLATFORMS}
        now = int(time.time())
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            ids = []
            for file, platform, copy in entries:
                account = accounts[platform]
                if not account:
                    raise ValueError(f'Connect {platform.title()} before queueing clips.')
                reserved = [row[0] for row in db.execute(
                    "SELECT slot FROM queue WHERE platform=? AND account=? AND slot >= ?",
                    (platform, account['id'], now-90000))]
                slot = next_slot(settings, reserved, now)
                ready = slot - IG_PREPARE if platform == 'instagram' else now
                try:
                    result = db.execute(
                        'INSERT INTO queue(batch,file,platform,account,slot,copy,next) VALUES (?,?,?,?,?,?,?)',
                        (batch, file, platform, account['id'], slot, json.dumps(copy), ready))
                except sqlite3.IntegrityError:
                    raise ValueError(f'This clip is already queued for {platform.title()}.') from None
                ids.append(result.lastrowid)
        self.start()
        self.wake.set()
        return ids

    def list(self):
        with self.store.db() as db:
            return [dict(row) for row in db.execute(
                'SELECT id,file,platform,account,slot,status,attempts,error FROM queue ORDER BY id DESC LIMIT 200')]

    def retry(self, item):
        with self.store.db() as db:
            rows = db.execute("UPDATE queue SET status='retry', attempts=0, next=?, error='' WHERE id=? AND status='failed'",
                              (int(time.time()), item)).rowcount
        if not rows:
            raise ValueError('Only failed posts can be retried.')
        self.start()
        self.wake.set()

    def _work(self):
        recovered = False
        while not self.halt.is_set():
            try:
                if not recovered:
                    with self.store.db() as db:
                        db.execute("UPDATE queue SET status='retry' WHERE status='uploading'")
                    recovered = True
                worked = self.tick()
            except (OSError, RuntimeError, sqlite3.Error):
                worked = False
            if not worked:
                self.wake.wait(15)
                self.wake.clear()

    def tick(self, now=None):
        now = int(time.time()) if now is None else now
        active = self.store.get('schedule', DEFAULT)['active']
        if not active:
            return False
        accounts = {p: self.store.get('account:'+p) for p in active}
        config = self.store.get('credentials', {})
        with self.store.db() as db:
            rows = db.execute('''SELECT * FROM queue WHERE status IN ('queued','preparing','retry')
                                 AND next <= ? ORDER BY next,id''', (now,))
            item = next((row for row in rows if accounts.get(row['platform'])
                         and row['account'] == accounts[row['platform']]['id']), None)
            if item is None:
                return False
            db.execute("UPDATE queue SET status='uploading' WHERE id=?", (item['id'],))
        remote = json.loads(item['remote'])

        def save(**changes):
            remote.update(changes)
            with self.store.db() as db:
                db.execute('UPDATE queue SET remote=? WHERE id=?', (json.dumps(remote), item['id']))

        platform, slot = item['platform'], item['slot']
        attempts, error, ready = item['attempts'], '', now
        try:
            path = self.data / (item['file']+'.mp4')
            if not path.is_file() or path.is_symlink():
                raise PublishError('The local clip is missing.')
            if platform != 'youtube' and accounts[platform]['client_id'] != config.get('meta_id'):
                raise PublishError('The Meta app changed. Reconnect before retrying.')
            if platform == 'instagram' and now > slot + 3600:
                raise PublishError('The Instagram slot was missed. AutoClip must be running at the scheduled time.')
            status = PUBLISHERS[platform](accounts[platform], config, path, slot,
                                          json.loads(item['copy']), remote, save, now)
            if status == 'wait':
                status, ready = 'preparing', now + WAIT
        except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
            attempts += 1
            retry = isinstance(exc, PublishError) and exc.retry and attempts < MAX_ATTEMPTS
            status = 'retry' if retry else 'failed'
            error = str(exc) if isinstance(exc, PublishError) else 'Could not process the local file or provider response.'
            ready = now + min(1800, 30 * 2**attempts)
        with self.store.db() as db:
            db.execute('UPDATE queue SET status=?, attempts=?, next=?, error=? WHERE id=?',
                       (status, attempts, ready, error, item['id']))
        return True
