import asyncio
import base64
from datetime import datetime, timedelta, timezone
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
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
from admin_store import Store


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
                      email=admin_auth.DEFAULT_OWNER, email_verified=True, firebase={'sign_in_provider': 'google.com'})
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
    verifier = admin_auth.FirebaseVerifier()
    assert verifier.verify(firebase()) == 'owner-uid'
    with pytest.raises(ValueError, match='Invalid owner sign-in'):
        verifier.verify(firebase(**changes))


def test_firebase_rejects_signature_change(firebase):
    parts = firebase().split('.')
    parts[-1] = ('A' if parts[-1][0] != 'A' else 'B') + parts[-1][1:]
    with pytest.raises(ValueError, match='Invalid owner sign-in'):
        admin_auth.FirebaseVerifier().verify('.'.join(parts))


def test_admin_requires_owner_and_loopback_and_keeps_settings_local(tmp_path, firebase, monkeypatch):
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

    def provider(method, url, **kw):
        calls.append((method, url, kw))
        if url == admin_oauth.GOOGLE_TOKEN:
            return {'access_token': 'provider-token', 'refresh_token': 'offline-token'}
        assert url.endswith('/channels') and kw['params']['mine'] == 'true'
        return {'items': [{'id': 'channel', 'snippet': {'title': 'Owner channel'}}]}

    monkeypatch.setattr(admin_oauth, 'request', provider)

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 12345))
        origin = 'http://127.0.0.1:8770'
        headers = {'authorization': 'Bearer '+firebase()}
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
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
            await client.post('/admin/api/batch', headers=headers, json={
                'url': 'https://www.youtube.com/watch?v=example', 'count': 1,
            })
            assert (await client.get('/admin/api/batch/batch', headers=headers)).json()['clips'][0]['copy'] == package
            response = await client.post('/admin/api/batch/batch/queue', headers=headers, json={'entries': [{
                'file': 'clip', 'platform': 'youtube', 'copy': dict(package['youtube'], title='Edited'),
            }]})
            assert response.status_code == 200
            assert (await client.get('/admin/api/queue', headers=headers)).json()[0]['status'] == 'queued'
            assert (await client.delete('/admin/api/accounts/youtube', headers=headers)).status_code == 200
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
