from contextlib import asynccontextmanager
import logging
import re
import sqlite3
from threading import Lock

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from admin_auth import FirebaseVerifier, resolve_owner_email
from admin_oauth import Connections, OAuthError
from admin_queue import DEFAULT, Scheduler, copy_fields, schedule_settings
from admin_store import PLATFORMS, SecretStoreError, Store
from platform_packages import for_record
from reedit import read_record


log = logging.getLogger(__name__)
DATABASE_BUSY = 'Owner admin database is busy. Try again shortly.'
ASSETS = ('admin.js', 'admin.css')
CREDENTIALS = ('google_id', 'google_secret', 'meta_id', 'meta_secret', 'meta_config', 'google_relay')
STATE = re.compile(r'[a-zA-Z0-9_-]{43}')
HEADERS = {
    'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
    'Content-Security-Policy': ("default-src 'self'; script-src 'self' https://www.gstatic.com; "
        "connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com "
        "https://www.googleapis.com; frame-src https://winplaybox-ce209.firebaseapp.com; "
        "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
}


def attach(app, data, root, upload, make, jobs):
    store = Store(data)
    scheduler = Scheduler(store, data)
    connections = Connections(store)
    verifier = FirebaseVerifier(lambda: resolve_owner_email(data, store))
    migration_pending = False
    migration_lock = Lock()

    def local(request: Request):
        if (not request.client or request.client.host != '127.0.0.1'
            or request.url.hostname != '127.0.0.1'):
            raise HTTPException(403, 'Open Admin on this PC at 127.0.0.1.')

    def owner(request: Request):
        try:
            if not verifier.configured:
                raise HTTPException(503, 'Owner admin is not configured. Set AUTOCLIP_OWNER_EMAIL or save your email in owner-admin/owner.txt.')
            scheme, _, token = request.headers.get('authorization', '').partition(' ')
            try:
                if scheme.lower() != 'bearer':
                    raise ValueError()
                return verifier.verify(token)
            except ValueError:
                raise HTTPException(401, 'Sign in with the owner Google account.') from None
        except sqlite3.OperationalError as error:
            if not sqlite_busy(error):
                raise
            raise HTTPException(503, DATABASE_BUSY) from None

    def sqlite_busy(error):
        return (getattr(error, 'sqlite_errorcode', 0) & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)

    def clean_error(error):
        return HTTPException(400, str(error))

    def keychain_error(error):
        return HTTPException(503, str(error))

    def try_migrate():
        nonlocal migration_pending
        try:
            store.migrate_secrets()
        except SecretStoreError as error:
            migration_pending = True
            log.warning('Owner admin migration deferred: %s', error)
            return str(error)
        except sqlite3.OperationalError as error:
            if not sqlite_busy(error):
                raise
            migration_pending = True
            log.warning('Owner admin SQLite migration deferred: %s (%s): %s',
                        type(error).__name__, error.sqlite_errorname, error)
            return DATABASE_BUSY
        migration_pending = False
        scheduler.start()
        return None

    def require_migrated_secrets(_uid=Depends(owner)):
        with migration_lock:
            if migration_pending:
                detail = try_migrate()
                if detail is not None:
                    raise HTTPException(503, detail)

    @asynccontextmanager
    async def lifespan(_):
        try_migrate()
        try:
            yield
        finally:
            scheduler.stop()

    page = APIRouter(prefix='/admin', dependencies=[Depends(local)], lifespan=lifespan, include_in_schema=False)
    api = APIRouter(prefix='/admin/api', dependencies=[Depends(local), Depends(require_migrated_secrets)],
                    include_in_schema=False)

    @page.get('')
    def index():
        return FileResponse(root / 'admin.html', headers=HEADERS)

    @page.get('/assets/{asset}')
    def assets(asset: str):
        if asset not in ASSETS:
            raise HTTPException(404)
        return FileResponse(root / asset, headers={'Cache-Control': 'no-store'})

    @page.get('/oauth/{provider}/callback')
    def callback(request: Request, provider: str):
        state = request.query_params.get('state', '')
        code = request.query_params.get('code', '')
        request.scope['query_string'] = b''
        target = '/admin#oauth-error'
        name = {'google': 'youtube', 'meta': 'meta'}.get(provider)
        if name and STATE.fullmatch(state) and len(code) <= 4096 and connections.callback(name, state, code):
            target = '/admin#oauth=' + state
        return RedirectResponse(target, status_code=303, headers=HEADERS)

    @api.get('/settings')
    def settings():
        try:
            credentials = store.get('credentials', {})
        except SecretStoreError as error:
            raise keychain_error(error) from None
        accounts = {}
        for platform in PLATFORMS:
            account = store.get('account:'+platform, include_secrets=False)
            if account:
                accounts[platform] = {k: account[k] for k in ('id', 'name')}
        return {'credentials': {key: bool(credentials.get(key)) if key.endswith('_secret')
                               else credentials.get(key) for key in CREDENTIALS},
                'schedule': store.get('schedule', DEFAULT), 'accounts': accounts}

    @api.put('/credentials')
    def credentials(body: dict):
        try:
            saved = store.get('credentials', {})
        except SecretStoreError as error:
            raise keychain_error(error) from None
        for key in CREDENTIALS:
            if key not in body:
                continue
            value = body[key]
            if key == 'google_relay':
                if type(value) is not bool:
                    raise HTTPException(400, 'Invalid Google callback setting.')
            else:
                if not isinstance(value, str) or len(value) > 512 or any(c.isspace() for c in value.strip()):
                    raise HTTPException(400, 'Enter valid OAuth credentials without internal whitespace.')
                value = value.strip()
            if value or not key.endswith('_secret'):
                saved[key] = value
        try:
            store.set('credentials', saved)
        except SecretStoreError as error:
            raise keychain_error(error) from None
        return {'ok': True}

    @api.put('/schedule')
    def schedule(body: dict):
        try:
            value = schedule_settings(body)
        except ValueError as error:
            raise clean_error(error) from None
        store.set('schedule', value)
        scheduler.start()
        scheduler.wake.set()
        return value

    @api.post('/oauth/{provider}/start')
    def start(provider: str, uid=Depends(owner)):
        try:
            return {'url': connections.start(provider, uid)}
        except OAuthError as error:
            raise clean_error(error) from None
        except SecretStoreError as error:
            raise keychain_error(error) from None

    @api.post('/oauth/complete')
    def complete(body: dict, uid=Depends(owner)):
        try:
            return connections.complete(str(body.get('state', '')), uid)
        except (OAuthError, AttributeError, KeyError, TypeError) as error:
            if isinstance(error, OAuthError):
                raise clean_error(error) from None
            raise HTTPException(400, 'Incomplete response from OAuth provider.') from None

    @api.post('/oauth/select')
    def select(body: dict, uid=Depends(owner)):
        try:
            connections.select(str(body.get('state', '')), uid, body.get('platform'), body.get('account'))
        except OAuthError as error:
            raise clean_error(error) from None
        except SecretStoreError as error:
            raise keychain_error(error) from None
        scheduler.wake.set()
        return {'ok': True}

    @api.delete('/accounts/{platform}')
    def disconnect(platform: str):
        if platform not in PLATFORMS:
            raise HTTPException(404)
        try:
            result = connections.disconnect(platform)
        except SecretStoreError as error:
            raise keychain_error(error) from None
        return {'ok': True, **result}

    @api.post('/source')
    async def source(file: UploadFile = File(...)):
        return await upload(file)

    @api.post('/batch')
    def start_batch(body: dict, uid=Depends(owner)):
        result = make({key: body[key] for key in ('id', 'url', 'count') if key in body})
        store.set('batch:'+result['job'], uid)
        return result

    def admin_batch(batch, uid):
        if store.get('batch:'+batch) != uid or batch not in jobs:
            raise HTTPException(404, 'Admin batch not found. Start a new batch after restarting AutoClip.')
        return jobs[batch]

    @api.get('/batch/{batch}')
    def batch_status(batch: str, uid=Depends(owner)):
        job = admin_batch(batch, uid)
        result = {k: job.get(k) for k in ('status', 'stage', 'progress', 'error')}
        result['clips'] = []
        if result['status'] == 'done':
            for clip in job.get('clips', []):
                if clip.get('error'):
                    result['clips'].append({'title': clip['title'], 'error': clip['error']})
                    continue
                file = clip['file']
                record = read_record(data, file)
                result['clips'].append({'file': file, 'title': clip['title'],
                                        'copy': for_record(data, file, record)})
        return result

    @api.post('/batch/{batch}/queue')
    def queue_batch(batch: str, body: dict, uid=Depends(owner)):
        job = admin_batch(batch, uid)
        if job.get('status') != 'done':
            raise HTTPException(409, 'Wait for the clips to finish.')
        clips = {c['file'] for c in job.get('clips', []) if not c.get('error')}
        entries = body.get('entries')
        if not isinstance(entries, list) or not 1 <= len(entries) <= 36:
            raise HTTPException(400, 'Select at least one platform for a clip.')
        try:
            posts = []
            for row in entries:
                if not isinstance(row, dict) or not isinstance(row.get('file'), str) or row['file'] not in clips:
                    raise ValueError('Only completed clips from this batch can be queued.')
                platform = row.get('platform')
                if platform not in PLATFORMS:
                    raise ValueError('Unknown platform.')
                posts.append((row['file'], platform, copy_fields(platform, row.get('copy'))))
            return {'ids': scheduler.enqueue(batch, posts)}
        except ValueError as error:
            raise clean_error(error) from None

    @api.get('/queue')
    def queue():
        return scheduler.list()

    @api.post('/queue/{item}/retry')
    def retry(item: int):
        try:
            scheduler.retry(item)
        except ValueError as error:
            raise clean_error(error) from None
        return {'ok': True}

    app.include_router(page)
    app.include_router(api)
