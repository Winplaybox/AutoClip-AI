from contextlib import contextmanager
import json
import os
import sqlite3


PLATFORMS = ('youtube', 'facebook', 'instagram')


class Store:
    def __init__(self, data):
        self.dir = data / 'owner-admin'
        self.path = self.dir / 'scheduler.sqlite3'

    @contextmanager
    def db(self):
        self.dir.mkdir(mode=0o700, exist_ok=True)
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            db.execute('''CREATE TABLE IF NOT EXISTS queue (
                id INTEGER PRIMARY KEY, batch TEXT NOT NULL, file TEXT NOT NULL, platform TEXT NOT NULL,
                account TEXT NOT NULL, slot INTEGER NOT NULL, copy TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
                next INTEGER NOT NULL, remote TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '',
                UNIQUE(file, platform))''')
            with db:
                yield db
        finally:
            db.close()

    def get(self, key, default=None):
        with self.db() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)', (key, json.dumps(value)))
