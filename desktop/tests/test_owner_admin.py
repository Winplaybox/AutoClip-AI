import asyncio
import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import keyring
from keyring.errors import NoKeyringError, PasswordDeleteError
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

import admin_auth
import admin_oauth
import admin_publish
import admin_queue
import owner_admin
import standalone
from admin_store import SecretStoreError, Store


TEST_OWNER = 'owner@example.test'


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch):
    vault = {}

    def get_password(service, name):
        return vault.get((service, name))

    def set_password(service, name, value):
        vault[(service, name)] = value

    def delete_password(service, name):
        if (service, name) not in vault:
            raise PasswordDeleteError('missing')
        del vault[(service, name)]

    monkeypatch.setattr(keyring, 'get_password', get_password)
    monkeypatch.setattr(keyring, 'set_password', set_password)
    monkeypatch.setattr(keyring, 'delete_password', delete_password)
    monkeypatch.delenv(admin_auth.OWNER_ENV, raising=False)
    return vault


@pytest.fixture
def firebase(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    identity = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'test securetoken')])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(identity).issuer_name(identity)
                   .public_key(key.public_key()).serial_number(1).not_valid_before(now-timedelta(days=1))
                   .not_valid_after(now+timedelta(days=1)).sign(key, hashes.SHA256()))

    def certificates(url, **kwargs):
        assert url == admin_auth.CERTS
        return httpx.Response(200, request=httpx.Request('GET', url), headers={'cache-control': 'public, max-age=60'},
                              json={'test': certificate.public_bytes(serialization.Encoding.PEM).decode()})

    monkeypatch.setattr(admin_auth.httpx, 'get', certificates)

    def token(**changes):
        claims = dict(iss=admin_auth.ISSUER, aud=admin_auth.PROJECT, sub='owner-uid',
                      iat=int(time.time())-1, exp=int(time.time())+600, auth_time=int(time.time())-2,
                      email=TEST_OWNER, email_verified=True, firebase={'sign_in_provider': 'google.com'})
        claims.update(changes)

        def encode(raw):
            return base64.urlsafe_b64encode(raw).rstrip(b'=')

        parts = b'.'.join(encode(json.dumps(obj).encode()) for obj in ({'alg': 'RS256', 'kid': 'test'}, claims))
        signature = key.sign(parts, padding.PKCS1v15(), hashes.SHA256())
        return (parts + b'.' + encode(signature)).decode()

    return token


@pytest.mark.parametrize('changes', [
    {'aud': 'wrong-project'}, {'iss': 'https://other.invalid'}, {'email': 'someone@example.test'},
    {'email_verified': False}, {'exp': 1}, {'firebase': {'sign_in_provider': 'password'}},
])
def test_firebase_rejects_forbidden_claims_even_when_signed(firebase, changes):
    verifier = admin_auth.FirebaseVerifier(TEST_OWNER)
    assert verifier.verify(firebase()) == 'owner-uid'
    with pytest.raises(ValueError, match='Invalid owner sign-in'):
        verifier.verify(firebase(**changes))


def test_firebase_requires_configured_owner_email(firebase, tmp_path, monkeypatch):
    assert not hasattr(admin_auth, 'DEFAULT_OWNER')
    verifier = admin_auth.FirebaseVerifier()
    assert not verifier.configured
    with pytest.raises(ValueError, match='Owner email is not configured'):
        verifier.verify(firebase())
    owner_dir = tmp_path / 'owner-admin'
    owner_dir.mkdir()
    (owner_dir / 'owner.txt').write_text('\n  local-owner@example.test \n', encoding='utf-8')
    assert admin_auth.resolve_owner_email(tmp_path) == 'local-owner@example.test'
    monkeypatch.setenv(admin_auth.OWNER_ENV, 'env-owner@example.test')
    assert admin_auth.resolve_owner_email(tmp_path) == 'env-owner@example.test'


def test_firebase_rejects_signature_change(firebase):
    parts = firebase().split('.')
    parts[-1] = ('A' if parts[-1][0] != 'A' else 'B') + parts[-1][1:]
    with pytest.raises(ValueError, match='Invalid owner sign-in'):
        admin_auth.FirebaseVerifier(TEST_OWNER).verify('.'.join(parts))


def test_admin_requires_owner_and_loopback_and_keeps_settings_local(tmp_path, firebase, monkeypatch, memory_keyring):
    app = FastAPI()
    jobs = {}

    def make(options):
        assert options == {'url': 'https://www.youtube.com/watch?v=example', 'count': 1}
        jobs['batch'] = {'status': 'done', 'clips': [{'file': 'clip', 'title': 'An example'}]}
        return {'job': 'batch'}

    async def upload(_file):
        return {'id': 'source'}

    package = {'youtube': {'title': 'Initial', 'description': 'Details', 'tags': ['shorts']},
               'facebook': {'caption': 'FB'}, 'instagram': {'caption': 'IG'}}
    (tmp_path/'clip.json').write_text(json.dumps({'settings': {'platform_packages': package}, 'result': {'status': 'done'}}))
    owner_admin.attach(app, tmp_path, tmp_path, upload, make, jobs)
    monkeypatch.setattr(admin_queue.Scheduler, 'start', lambda self: None)
    calls = []
    revokes = []

    def provider(method, url, **kw):
        calls.append((method, url, kw))
        if url == admin_oauth.GOOGLE_TOKEN:
            return {'access_token': 'provider-token', 'refresh_token': 'offline-token'}
        assert url.endswith('/channels') and kw['params']['mine'] == 'true'
        return {'items': [{'id': 'channel', 'snippet': {'title': 'Owner channel'}}]}

    def revoke(method, url, **kw):
        revokes.append((method, url, kw))
        return True

    monkeypatch.setattr(admin_oauth, 'request', provider)
    monkeypatch.setattr(admin_oauth, 'revoke_request', revoke)

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 12345))
        origin = 'http://127.0.0.1:8770'
        headers = {'authorization': 'Bearer '+firebase()}
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            assert (await client.get('/admin/api/settings', headers=headers)).status_code == 503
            monkeypatch.setenv(admin_auth.OWNER_ENV, TEST_OWNER)
            assert (await client.get('/admin/api/settings')).status_code == 401
            assert (await client.post('/admin/api/source')).status_code == 401
            assert (await client.get('/admin/api/settings', headers={'authorization': 'Bearer '+firebase(email_verified=False)})).status_code == 401
            assert (await client.put('/admin/api/credentials', headers=headers, json={
                'google_id': 'client', 'google_secret': 'fake-secret',
            })).status_code == 200
            settings = (await client.get('/admin/api/settings', headers=headers)).json()
            assert settings['credentials']['google_secret'] is True
            assert 'fake-secret' not in str(settings)
            response = await client.post('/admin/api/oauth/youtube/start', headers=headers)
            params = parse_qs(urlsplit(response.json()['url']).query)
            state = params['state'][0]
            assert params['code_challenge_method'] == ['S256'] and params['access_type'] == ['offline']
            assert params['redirect_uri'] == [admin_oauth.LOOPBACK+'/google/callback']
            cb = '/admin/oauth/google/callback'
            assert (await client.get(cb, params={'code': 'fake', 'state': 'wrong'})).headers['location'] == '/admin#oauth-error'
            assert (await client.get(cb, params={'code': 'code', 'state': state})).headers['location'] == '/admin#oauth='+state
            assert not calls
            assert (await client.post('/admin/api/oauth/complete', json={'state': state})).status_code == 401
            assert (await client.post('/admin/api/oauth/complete', headers=headers, json={'state': state})).json() == [
                {'id': 'channel', 'platform': 'youtube', 'name': 'Owner channel'}]
            assert calls[0][2]['data']['code_verifier']
            response = await client.post('/admin/api/oauth/select', headers=headers, json={
                'state': state, 'platform': 'youtube', 'account': 'channel',
            })
            assert response.status_code == 200
            raw_db = (tmp_path / 'owner-admin' / 'scheduler.sqlite3').read_bytes()
            assert b'fake-secret' not in raw_db
            assert b'offline-token' not in raw_db
            await client.post('/admin/api/batch', headers=headers, json={
                'url': 'https://www.youtube.com/watch?v=example', 'count': 1,
            })
            assert (await client.get('/admin/api/batch/batch', headers=headers)).json()['clips'][0]['copy'] == package
            response = await client.post('/admin/api/batch/batch/queue', headers=headers, json={'entries': [{
                'file': 'clip', 'platform': 'youtube', 'copy': dict(package['youtube'], title='Edited'),
            }]})
            assert response.status_code == 200
            assert (await client.get('/admin/api/queue', headers=headers)).json()[0]['status'] == 'queued'
            disc = await client.delete('/admin/api/accounts/youtube', headers=headers)
            assert disc.status_code == 200 and disc.json() == {'ok': True, 'revoked': True, 'shared': False}
            assert revokes == [('POST', admin_oauth.GOOGLE_REVOKE, {'data': {'token': 'offline-token'}})]
            assert ('autoclip-owner-admin', 'account:youtube:refresh') not in memory_keyring
            assert (await client.get('/admin/api/settings', headers=headers)).json()['accounts'] == {}
        lan = httpx.ASGITransport(app=app, client=('192.168.1.100', 54321))
        async with httpx.AsyncClient(transport=lan, base_url=origin) as client:
            assert (await client.get('/admin/api/settings', headers=headers)).status_code == 403

    asyncio.run(exercise())
    with Store(tmp_path).db() as db:
        assert json.loads(db.execute('SELECT copy FROM queue').fetchone()[0])['title'] == 'Edited'


def test_meta_expiring_state_and_account_discovery(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.set('credentials', {'meta_id': 'id', 'meta_secret': 'secret', 'meta_config': 'config'})
    connection = admin_oauth.Connections(store)
    replies = iter([{'access_token': 'short'}, {'access_token': 'long'}, {'data': [
        {'id': 'page', 'name': 'Page', 'access_token': 'page-token', 'tasks': ['CREATE_CONTENT'],
         'instagram_business_account': {'id': 'ig', 'username': 'clipaccount'}},
        {'id': 'denied', 'name': 'Denied', 'access_token': 'denied-token', 'tasks': ['ANALYZE']},
    ]}])
    monkeypatch.setattr(admin_oauth, 'request', lambda *args, **kwargs: next(replies))
    params = parse_qs(urlsplit(connection.start('meta', 'owner')).query)
    stale = params['state'][0]
    connection.pending[stale]['expires'] = 0
    assert not connection.callback('meta', stale, 'stale-code')
    params = parse_qs(urlsplit(connection.start('meta', 'owner')).query)
    state = params['state'][0]
    assert params['config_id'] == ['config'] and params['redirect_uri'] == [admin_oauth.RELAY+'/meta.html']
    assert connection.callback('meta', state, 'good-code')
    assert not connection.callback('meta', state, 'replayed-code')
    with pytest.raises(admin_oauth.OAuthError):
        connection.complete(state, 'another-uid')
    accounts = connection.complete(state, 'owner')
    assert accounts == [{'id': 'page', 'name': 'Page', 'platform': 'facebook'},
                        {'id': 'ig', 'name': 'clipaccount', 'platform': 'instagram'}]
    connection.select(state, 'owner', 'instagram', 'ig')
    assert store.get('account:instagram')['token'] == 'page-token'


def test_schedule_pause_retry_and_instagram_preparation(tmp_path, monkeypatch):
    store = Store(tmp_path)
    scheduler = admin_queue.Scheduler(store, tmp_path)
    monkeypatch.setattr(scheduler, 'start', lambda: None)
    now = int(datetime(2026, 1, 1, 12, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(admin_queue.time, 'time', lambda: now)
    settings = admin_queue.schedule_settings(dict(timezone='Asia/Kolkata', daily=1, slots=['18:00', '19:00'], active=[]))
    store.set('schedule', settings)
    store.set('account:instagram', {'id': 'account', 'client_id': 'meta'})
    store.set('credentials', {'meta_id': 'meta'})
    (tmp_path/'clip.mp4').write_bytes(b'clip')
    scheduler.enqueue('batch', [('clip', 'instagram', {'caption': 'Edited'})])
    item = scheduler.list()[0]
    assert item['slot'] == now+1800
    assert not scheduler.tick(now+1200)
    store.set('schedule', dict(settings, active=['instagram']))
    assert not scheduler.tick(now+1000)
    calls = []

    def publish(account, config, path, slot, copy, remote, save, at):
        calls.append(at)
        assert copy['caption'] == 'Edited' and path.read_bytes() == b'clip'
        if len(calls) == 1:
            save(container='saved-container')
            raise admin_publish.PublishError('Try later.', retry=True)
        assert remote['container'] == 'saved-container'
        return 'published' if at >= slot else 'wait'

    monkeypatch.setitem(admin_queue.PUBLISHERS, 'instagram', publish)
    assert scheduler.tick(now+1200)
    assert scheduler.list()[0]['status'] == 'retry' and scheduler.list()[0]['error'] == 'Try later.'
    assert not scheduler.tick(now+1201)
    assert scheduler.tick(now+1260) and scheduler.list()[0]['status'] == 'preparing'
    assert scheduler.tick(now+1800) and scheduler.list()[0]['status'] == 'published'


def test_publish_local_bytes_and_scheduled_provider_fields(tmp_path, monkeypatch):
    path = tmp_path/'clip.mp4'
    path.write_bytes(b'locally rendered mp4')
    uploads = []
    monkeypatch.setattr(admin_publish, 'request', lambda *args, **kwargs: {'access_token': 'google'})
    ig_state = iter(('IN_PROGRESS', 'FINISHED', 'FINISHED'))

    def send(method, url, **kw):
        parsed = urlsplit(url)
        if 'content' in kw:
            uploads.append((parsed.hostname, b''.join(kw['content'])))
            assert kw['headers']['Content-Length'] == str(path.stat().st_size)
            return httpx.Response(200, json={'success': True, 'id': 'video'})
        if 'www.googleapis.com' == parsed.hostname:
            assert kw['json']['status']['privacyStatus'] == 'private'
            assert kw['json']['status']['publishAt'] == '2026-01-01T00:00:00+00:00'
            return httpx.Response(200, headers={'location': url+'?upload_id=mock'})
        if parsed.path.endswith('/video_reels'):
            if kw['data']['upload_phase'] == 'start':
                return httpx.Response(200, json={'video_id': 'video', 'upload_url': 'https://rupload.facebook.com/video-upload/video'})
            assert kw['data']['video_state'] == 'SCHEDULED'
            assert kw['data']['scheduled_publish_time'] == '1767225600'
            return httpx.Response(200, json={'success': True})
        if parsed.path.endswith('/media'):
            assert kw['data'] == {'media_type': 'REELS', 'upload_type': 'resumable', 'caption': 'Caption'}
            return httpx.Response(200, json={'id': 'container', 'uri': 'https://rupload.facebook.com/ig-api-upload/v27.0/container'})
        if parsed.path.endswith('/container'):
            return httpx.Response(200, json={'status_code': next(ig_state)})
        assert parsed.path.endswith('/media_publish') and kw['data']['creation_id'] == 'container'
        return httpx.Response(200, json={'id': 'posted'})

    monkeypatch.setattr(admin_publish, '_send', send)
    slot = 1767225600
    account = {'id': 'account', 'token': 'meta', 'refresh': 'refresh', 'client_id': 'google'}
    config = {'google_id': 'google', 'google_secret': 'secret'}
    remote = {}
    assert admin_publish.youtube(account, config, path, slot, {'title': 'Title'}, remote, remote.update, slot-900) == 'scheduled'
    remote = {}
    assert admin_publish.facebook(account, config, path, slot, {'caption': 'Caption'}, remote, remote.update, slot-900) == 'scheduled'
    remote = {}
    for at, status in ((slot-500, 'wait'), (slot-30, 'wait'), (slot, 'published')):
        assert admin_publish.instagram(account, config, path, slot, {'caption': 'Caption'}, remote, remote.update, at) == status
    assert uploads == [(host, path.read_bytes()) for host in (
        'www.googleapis.com', 'rupload.facebook.com', 'rupload.facebook.com')]


def test_store_keeps_secrets_in_keyring_and_migrates_legacy_plaintext(tmp_path, monkeypatch, memory_keyring):
    store = Store(tmp_path)
    store.set('credentials', {'google_id': 'gid', 'google_secret': 'gsec', 'meta_id': 'mid', 'meta_secret': 'msec'})
    store.set('account:youtube', {'id': 'ch', 'name': 'YT', 'platform': 'youtube', 'refresh': 'yt-ref', 'client_id': 'gid'})
    store.set('account:facebook', {'id': 'pg', 'name': 'FB', 'platform': 'facebook', 'token': 'pg-tok', 'user_token': 'usr-tok', 'client_id': 'mid'})
    raw_db = store.path.read_bytes()
    for secret in (b'gsec', b'msec', b'yt-ref', b'pg-tok', b'usr-tok'):
        assert secret not in raw_db
    assert store.get('credentials')['google_secret'] == 'gsec'
    assert store.get('credentials')['meta_secret'] == 'msec'
    assert store.get('account:youtube')['refresh'] == 'yt-ref'
    assert store.get('account:facebook')['token'] == 'pg-tok'
    assert store.get('account:facebook')['user_token'] == 'usr-tok'
    assert 'refresh' not in store.get('account:youtube', include_secrets=False)

    memory_keyring.clear()
    with store.db() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)',
                   ('credentials', json.dumps({'google_id': 'gid', 'google_secret': 'legacy-secret'})))
    assert store.get('credentials') == {'google_id': 'gid'}
    assert not memory_keyring
    store.migrate_secrets()
    migrated = store.get('credentials')
    assert migrated['google_secret'] == 'legacy-secret'
    assert memory_keyring[('autoclip-owner-admin', 'credentials:google_secret')] == 'legacy-secret'
    with store.db() as db:
        row = json.loads(db.execute("SELECT value FROM settings WHERE key='credentials'").fetchone()[0])
    assert 'google_secret' not in row

    # Unavailable OS keychain fails closed without writing secrets to SQLite
    def fail_set(*_args):
        raise NoKeyringError('no backend')

    monkeypatch.setattr(keyring, 'set_password', fail_set)
    with pytest.raises(SecretStoreError):
        store.set('credentials', {'google_id': 'gid', 'google_secret': 'must-not-write'})
    assert b'must-not-write' not in store.path.read_bytes()

    def fail_unexpectedly(*_args):
        raise TypeError('unexpected keyring bug')

    monkeypatch.setattr(keyring, 'set_password', fail_unexpectedly)
    with pytest.raises(TypeError, match='unexpected keyring bug'):
        store.set('credentials', {'google_id': 'gid', 'google_secret': 'must-not-write'})


@pytest.mark.parametrize('legacy_rows', [True, False])
def test_startup_migrates_all_secrets_and_vacuums_once(tmp_path, monkeypatch, memory_keyring, legacy_rows):
    store = Store(tmp_path)
    rows = {
        'credentials': {'google_id': 'gid', 'google_secret': 'legacy-google', 'meta_secret': 'legacy-meta'},
        'account:youtube': {'id': 'yt', 'refresh': 'legacy-youtube'},
        'account:facebook': {'id': 'fb', 'token': 'legacy-page', 'user_token': 'legacy-fb-user'},
        'account:instagram': {'id': 'ig', 'token': 'legacy-instagram', 'user_token': 'legacy-ig-user'},
    }
    expected_vault = {(store.service, f'{key}:{field}'): value for key, row in rows.items()
                      for field, value in row.items() if value.startswith('legacy-')}
    public_rows = {key: {field: value for field, value in row.items() if not value.startswith('legacy-')}
                   for key, row in rows.items()}
    with store.db() as db:
        db.execute('PRAGMA secure_delete=OFF')
        db.executemany('INSERT INTO settings VALUES (?, ?)', [
            (key, json.dumps(row)) for key, row in (rows if legacy_rows else public_rows).items()
        ])
        db.execute('INSERT INTO settings VALUES (?, ?)', ('account:retired', '{"token":"stale-plaintext"}'))
        db.execute('DELETE FROM settings WHERE key=?', ('account:retired',))
    assert b'stale-plaintext' in store.path.read_bytes()
    if legacy_rows:
        assert b'legacy-google' in store.path.read_bytes()
    else:
        memory_keyring.update(expected_vault)

    statements = []
    connect = sqlite3.connect

    def trace_connection(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, 'connect', trace_connection)

    def assert_clean_before_scheduler_starts(_scheduler):
        assert memory_keyring == expected_vault
        with store.db() as db:
            assert db.execute('PRAGMA secure_delete').fetchone()[0] == 1
            assert {row[0]: json.loads(row[1]) for row in db.execute('SELECT * FROM settings')} == public_rows
        raw_db = store.path.read_bytes()
        assert b'stale-plaintext' not in raw_db
        assert all(value.encode() not in raw_db for value in expected_vault.values())

    monkeypatch.setattr(admin_queue.Scheduler, 'start', assert_clean_before_scheduler_starts)
    app = FastAPI()
    owner_admin.attach(app, tmp_path, tmp_path, None, None, {})
    with TestClient(app):
        pass
    assert statements.count('VACUUM') == 1

    def unexpected_write(*_args):
        pytest.fail('Already migrated secrets must not be written again')

    monkeypatch.setattr(keyring, 'set_password', unexpected_write)
    write_transactions = statements.count('BEGIN IMMEDIATE')
    with closing(connect(store.path)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        with TestClient(app):
            pass
    assert statements.count('BEGIN IMMEDIATE') == write_transactions
    assert statements.count('VACUUM') == 1


@pytest.mark.parametrize(('keychain_failure', 'diagnostic'), [
    (NoKeyringError, 'no keyring backend available'),
    (OSError, 'keyring backend failed (errno=5)'),
])
def test_startup_keeps_plaintext_and_defers_owner_admin_until_keychain_recovers(
    tmp_path, monkeypatch, memory_keyring, firebase, caplog, keychain_failure, diagnostic,
):
    store = Store(tmp_path)
    with store.db() as db:
        db.executemany('INSERT INTO settings VALUES (?, ?)', [
            ('credentials', '{"google_secret":"legacy-first"}'),
            ('account:youtube', '{"refresh":"legacy-second"}'),
        ])
    original_db = store.path.read_bytes()
    set_password = keyring.set_password
    keychain_down = True

    def fail_second(service, name, value):
        if keychain_down and name == 'account:youtube:refresh':
            message = f'backend rejected secret: {value}'
            if keychain_failure is OSError:
                raise OSError(5, message)
            raise keychain_failure(message)
        set_password(service, name, value)

    starts = []
    monkeypatch.setattr(admin_queue.Scheduler, 'start', lambda scheduler: starts.append(scheduler))

    monkeypatch.setattr(keyring, 'set_password', fail_second)
    monkeypatch.setenv(admin_auth.OWNER_ENV, TEST_OWNER)
    app = FastAPI()

    @app.get('/')
    def home():
        return {'ok': True}

    owner_admin.attach(app, tmp_path, tmp_path, None, None, {})
    headers = {'Authorization': f'Bearer {firebase()}'}
    warning = ('Owner admin keychain set_password failed for account:youtube:refresh: '
               f'{keychain_failure.__name__}: {diagnostic}')
    with TestClient(app, base_url='http://127.0.0.1:8770', client=('127.0.0.1', 50000)) as client:
        assert 'Owner admin migration deferred: OS keychain is unavailable' in caplog.text
        assert caplog.messages.count(warning) == 1
        assert client.get('/').json() == {'ok': True}
        assert client.get('/admin/api/queue').status_code == 401
        blocked = client.get('/admin/api/queue', headers=headers)
        assert blocked.status_code == 503
        assert 'OS keychain is unavailable' in blocked.json()['detail']
        assert caplog.messages.count(warning) == 2
        assert 'legacy-first' not in caplog.text
        assert 'legacy-second' not in caplog.text
        assert not starts
        assert memory_keyring == {(store.service, 'credentials:google_secret'): 'legacy-first'}
        assert store.path.read_bytes() == original_db

        keychain_down = False
        assert client.get('/admin/api/queue', headers=headers).json() == []
        assert memory_keyring[(store.service, 'account:youtube:refresh')] == 'legacy-second'
        raw_db = store.path.read_bytes()
        assert b'legacy-first' not in raw_db
        assert b'legacy-second' not in raw_db
        assert client.get('/admin/api/queue', headers=headers).status_code == 200
        assert len(starts) == 1


@pytest.mark.parametrize('lock_mode', ['IMMEDIATE', 'EXCLUSIVE'])
def test_startup_defers_locked_migration_and_retries_after_unlock(
    lock_mode, tmp_path, monkeypatch, memory_keyring, firebase, caplog,
):
    store = Store(tmp_path)
    store.set('owner_email', TEST_OWNER)
    with store.db() as db:
        db.execute('INSERT INTO settings VALUES (?, ?)', ('credentials', '{"google_secret":"locked-secret"}'))
    starts = []
    monkeypatch.setattr(admin_queue.Scheduler, 'start', lambda scheduler: starts.append(scheduler))
    app = FastAPI()
    standalone.attach(app, tmp_path, {}, None)
    owner_admin.attach(app, tmp_path, tmp_path, None, None, {})
    headers = {'Authorization': f'Bearer {firebase()}'}
    with closing(sqlite3.connect(store.path)) as writer:
        writer.execute(f'BEGIN {lock_mode}')
        with TestClient(app, base_url='http://127.0.0.1:8770', client=('127.0.0.1', 50000)) as client:
            assert client.get('/healthz').status_code == 200
            blocked = client.get('/admin/api/queue', headers=headers)
            assert blocked.status_code == 503
            assert blocked.json()['detail'] == 'Owner admin database is busy. Try again shortly.'
            assert 'Owner admin SQLite migration deferred: OperationalError (SQLITE_BUSY): database is locked' in caplog.text
            assert not starts
            assert not memory_keyring
            assert b'locked-secret' in store.path.read_bytes()

            writer.rollback()
            assert client.get('/admin/api/queue', headers=headers).json() == []
            assert memory_keyring[(store.service, 'credentials:google_secret')] == 'locked-secret'
            assert b'locked-secret' not in store.path.read_bytes()
            assert len(starts) == 1


def test_disconnect_revokes_meta_and_handles_shared_grant_and_provider_errors(tmp_path, monkeypatch, memory_keyring):
    store = Store(tmp_path)
    store.set('account:facebook', {'id': 'pg', 'name': 'FB', 'platform': 'facebook',
                                   'token': 'page-tok', 'user_token': 'user-tok', 'client_id': 'meta-app'})
    store.set('account:instagram', {'id': 'ig', 'name': 'IG', 'platform': 'instagram',
                                    'token': 'page-tok', 'user_token': 'user-tok', 'client_id': 'meta-app'})
    connection = admin_oauth.Connections(store)
    revokes = []

    def fake_revoke(method, url, **kw):
        revokes.append((method, url, kw))
        return True

    monkeypatch.setattr(admin_oauth, 'revoke_request', fake_revoke)

    # First disconnect keeps shared Meta grant while Instagram is still connected
    first = connection.disconnect('facebook')
    assert first == {'revoked': False, 'shared': True}
    assert revokes == []
    assert store.get('account:facebook') is None
    assert ('autoclip-owner-admin', 'account:facebook:token') not in memory_keyring

    # Disconnecting the last Meta platform revokes the Meta grant
    second = connection.disconnect('instagram')
    assert second == {'revoked': True, 'shared': False}
    assert revokes == [('DELETE', admin_oauth.GRAPH + '/me/permissions',
                        {'headers': {'Authorization': 'Bearer user-tok'}})]
    assert store.get('account:instagram') is None
    assert ('autoclip-owner-admin', 'account:instagram:user_token') not in memory_keyring

    # Provider revocation failure still removes local account and keyring secret
    store.set('account:youtube', {'id': 'ch', 'name': 'YT', 'platform': 'youtube', 'refresh': 'yt-ref', 'client_id': 'gid'})
    monkeypatch.setattr(admin_oauth, 'revoke_request', lambda *args, **kwargs: False)
    failed = connection.disconnect('youtube')
    assert failed == {'revoked': False, 'shared': False}
    assert store.get('account:youtube') is None
    assert ('autoclip-owner-admin', 'account:youtube:refresh') not in memory_keyring
