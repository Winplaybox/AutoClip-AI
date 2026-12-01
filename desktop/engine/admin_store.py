from contextlib import contextmanager
import json
import logging
import os
import sqlite3

import keyring
from keyring.errors import InitError, KeyringError, KeyringLocked, NoKeyringError, PasswordDeleteError


log = logging.getLogger(__name__)
KEYCHAIN_WRITE_ERRORS = (KeyringError, OSError)
if os.name == 'nt':
    from keyring.backends import Windows

    windows_error = getattr(getattr(Windows, 'pywintypes', None), 'error', None)
    if windows_error is not None:
        KEYCHAIN_WRITE_ERRORS += (windows_error,)


PLATFORMS = ('youtube', 'facebook', 'instagram')
KEYRING_SERVICE = 'autoclip-owner-admin'
SECRET_FIELDS = {
    'credentials': ('google_secret', 'meta_secret'),
    'account:youtube': ('refresh',),
    'account:facebook': ('token', 'user_token'),
    'account:instagram': ('token', 'user_token'),
}


class SecretStoreError(RuntimeError):
    pass


def _keychain_error_detail(error):
    if isinstance(error, NoKeyringError):
        return 'no keyring backend available'
    if isinstance(error, KeyringLocked):
        return 'keyring is locked'
    if isinstance(error, InitError):
        return 'keyring could not be initialized'
    for code in ('winerror', 'errno'):
        number = getattr(error, code, None)
        if type(number) is int:
            return f'keyring backend failed ({code}={number})'
    return 'keyring backend failed'


class Store:
    def __init__(self, data, service=KEYRING_SERVICE):
        self.dir = data / 'owner-admin'
        self.path = self.dir / 'scheduler.sqlite3'
        self.service = service

    @contextmanager
    def db(self, *, timeout=5):
        self.dir.mkdir(mode=0o700, exist_ok=True)
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        if os.name != 'nt':
            try:
                os.chmod(self.dir, 0o700)
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        db = sqlite3.connect(self.path, timeout=timeout)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA secure_delete=ON')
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

    def _legacy_settings(self, db):
        for key, fields in SECRET_FIELDS.items():
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            if row:
                value = json.loads(row[0])
                if isinstance(value, dict) and any(field in value for field in fields):
                    yield key, value

    def migrate_secrets(self):
        if not self.path.exists():
            return
        with self.db(timeout=0) as db:
            if db.execute('PRAGMA user_version').fetchone()[0] != 0 and not any(self._legacy_settings(db)):
                return
            db.execute('BEGIN IMMEDIATE')
            needs_initial_vacuum = db.execute('PRAGMA user_version').fetchone()[0] == 0
            updates = []
            for key, value in self._legacy_settings(db):
                fields = SECRET_FIELDS[key]
                for field in fields:
                    secret = value.pop(field, None)
                    if isinstance(secret, str) and secret:
                        self._set_secret(f'{key}:{field}', secret)
                updates.append((json.dumps(value), key))
            if not updates and not needs_initial_vacuum:
                return
            db.executemany('UPDATE settings SET value=? WHERE key=?', updates)
            db.commit()
            db.execute('VACUUM')
            if needs_initial_vacuum:
                db.execute('PRAGMA user_version=1')

    def _get_secret(self, name):
        try:
            return keyring.get_password(self.service, name)
        except KeyringError:
            raise SecretStoreError('OS keychain is unavailable. Unlock or configure your system keyring.') from None

    def _set_secret(self, name, value):
        if not value:
            self._delete_secret(name)
            return
        try:
            keyring.set_password(self.service, name, value)
        except KEYCHAIN_WRITE_ERRORS as error:
            log.warning('Owner admin keychain set_password failed for %s: %s: %s',
                        name, type(error).__name__, _keychain_error_detail(error))
            raise SecretStoreError('OS keychain is unavailable. Unlock or configure your system keyring.') from None

    def _delete_secret(self, name):
        try:
            keyring.delete_password(self.service, name)
        except PasswordDeleteError:
            return
        except KeyringError:
            raise SecretStoreError('OS keychain is unavailable. Unlock or configure your system keyring.') from None

    def get(self, key, default=None, include_secrets=True):
        with self.db() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            if not row:
                return default
            value = json.loads(row[0])
            fields = SECRET_FIELDS.get(key)
            if isinstance(value, dict) and fields:
                for field in fields:
                    value.pop(field, None)
                    if not include_secrets:
                        continue
                    secret = self._get_secret(f'{key}:{field}')
                    if secret is not None:
                        value[field] = secret
            return value

    def set(self, key, value):
        fields = SECRET_FIELDS.get(key)
        stored = value
        if fields:
            if value is None:
                for field in fields:
                    self._delete_secret(f'{key}:{field}')
            elif isinstance(value, dict):
                stored = {k: v for k, v in value.items() if k not in fields}
                for field in fields:
                    secret = value.get(field)
                    self._set_secret(f'{key}:{field}', secret if isinstance(secret, str) and secret else None)
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)', (key, json.dumps(stored)))
