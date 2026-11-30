import base64
import hashlib
import secrets
from threading import Lock
import time
from urllib.parse import urlencode

import httpx


LOOPBACK = 'http://127.0.0.1:8770/admin/oauth'
RELAY = 'https://winplaybox.github.io/AutoClip-AI/oauth'
GRAPH = 'https://graph.facebook.com/v27.0'
GOOGLE_TOKEN = 'https://oauth2.googleapis.com/token'
GOOGLE_REVOKE = 'https://oauth2.googleapis.com/revoke'
class OAuthError(ValueError):
    pass


def request(method, url, **kwargs):
    try:
        response = httpx.request(method, url, timeout=25, follow_redirects=False, **kwargs)
        if not response.is_success:
            raise OAuthError(f'The provider rejected the request (HTTP {response.status_code}). Check access or reconnect.')
        return response.json()
    except (httpx.HTTPError, TypeError, ValueError) as error:
        if isinstance(error, OAuthError):
            raise
        raise OAuthError('Could not read the provider response. Try again.') from None


def revoke_request(method, url, **kwargs):
    try:
        response = httpx.request(method, url, timeout=15, follow_redirects=False, **kwargs)
        return response.is_success
    except httpx.HTTPError:
        return False


def bearer(token):
    return {'Authorization': 'Bearer ' + token}


class Connections:
    def __init__(self, store):
        self.store = store
        self.pending = {}
        self.lock = Lock()

    def _prune(self):
        for state in list(self.pending):
            if self.pending[state]['expires'] <= time.monotonic():
                del self.pending[state]

    def start(self, provider, uid):
        config = self.store.get('credentials', {})
        state = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(64)
        if provider == 'youtube':
            client = config.get('google_id')
            redirect = RELAY + '/google.html' if config.get('google_relay') else LOOPBACK + '/google/callback'
            url = 'https://accounts.google.com/o/oauth2/v2/auth'
            params = {'client_id': client, 'redirect_uri': redirect, 'response_type': 'code',
                      'state': state, 'access_type': 'offline', 'prompt': 'consent select_account',
                      'scope': 'https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly',
                      'code_challenge_method': 'S256',
                      'code_challenge': base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).decode().rstrip('=')}
        elif provider == 'meta':
            client = config.get('meta_id')
            redirect = RELAY + '/meta.html'
            url = 'https://www.facebook.com/v27.0/dialog/oauth'
            params = {'client_id': client, 'redirect_uri': redirect, 'response_type': 'code', 'state': state}
            if not config.get('meta_config'):
                raise OAuthError('Save the Facebook Login for Business configuration ID first.')
            params['config_id'] = config['meta_config']
        else:
            raise OAuthError('Unknown provider.')
        if not client or not config.get('google_secret' if provider == 'youtube' else 'meta_secret'):
            raise OAuthError('Save the provider credentials first.')
        with self.lock:
            self._prune()
            if len(self.pending) >= 20:
                raise OAuthError('Too many open connections. Wait a few minutes and try again.')
            self.pending[state] = dict(uid=uid, provider=provider, expires=time.monotonic()+300,
                                       redirect=redirect, verifier=code_verifier, config=config, step='start')
        return url + '?' + urlencode(params)

    def callback(self, provider, state, code):
        with self.lock:
            self._prune()
            flow = self.pending.get(state)
            if not flow or flow['provider'] != provider or flow['step'] != 'start':
                return False
            flow.update(step='callback', code=code)
            return True

    def complete(self, state, uid):
        with self.lock:
            self._prune()
            flow = self.pending.get(state)
            if not flow or flow['uid'] != uid or flow['step'] != 'callback':
                raise OAuthError('Connection expired. Start again.')
            flow['step'] = 'exchange'
        if not flow['code']:
            raise OAuthError('Provider sign-in was cancelled.')
        if flow['provider'] == 'youtube':
            choices = self._youtube(flow)
        else:
            choices = self._meta(flow)
        with self.lock:
            flow.update(step='select', choices=choices)
        return [{k: row[k] for k in ('id', 'name', 'platform')} for row in choices]

    def select(self, state, uid, platform, account):
        with self.lock:
            self._prune()
            flow = self.pending.get(state)
            if not flow or flow['uid'] != uid or flow['step'] != 'select':
                raise OAuthError('Connection expired. Connect again.')
            choices = flow['choices']
            for row in choices:
                if row['platform'] == platform and row['id'] == account:
                    self.store.set('account:' + platform, row)
                    flow['choices'] = [item for item in choices if item['platform'] != platform]
                    return
        raise OAuthError('Account not available.')

    def _youtube(self, flow):
        config = flow['config']
        token = request('POST', GOOGLE_TOKEN, data={
            'grant_type': 'authorization_code', 'code': flow['code'], 'code_verifier': flow['verifier'],
            'redirect_uri': flow['redirect'], 'client_id': config['google_id'], 'client_secret': config['google_secret'],
        })
        if not token.get('access_token') or not token.get('refresh_token'):
            raise OAuthError('No offline access was granted. Connect YouTube again.')
        channels = request('GET', 'https://www.googleapis.com/youtube/v3/channels',
                           headers=bearer(token['access_token']), params={'part': 'snippet', 'mine': 'true'})
        items = channels.get('items', [])
        if len(items) != 1:
            raise OAuthError('Choose one YouTube channel or Brand Account in Google consent, then connect again.')
        item = items[0]
        return [{'id': item['id'], 'name': item['snippet']['title'], 'platform': 'youtube',
                 'refresh': token['refresh_token'], 'client_id': config['google_id']}]

    def _meta(self, flow):
        config = flow['config']
        base = {'client_id': config['meta_id'], 'client_secret': config['meta_secret']}
        short = request('GET', GRAPH+'/oauth/access_token', params={
            **base, 'code': flow['code'], 'redirect_uri': flow['redirect']})
        long = request('GET', GRAPH+'/oauth/access_token', params={
            **base, 'grant_type': 'fb_exchange_token', 'fb_exchange_token': short['access_token']})
        choices, cursor = [], None
        for _ in range(20):
            params = {'fields': 'id,name,access_token,tasks,instagram_business_account{id,username}', 'limit': 50}
            if cursor:
                params['after'] = cursor
            pages = request('GET', GRAPH+'/me/accounts', headers=bearer(long['access_token']), params=params)
            for page in pages.get('data', []):
                if not page.get('access_token') or not {'CREATE_CONTENT', 'MANAGE'}.intersection(page.get('tasks', [])):
                    continue
                auth = {'token': page['access_token'], 'user_token': long['access_token'],
                        'page': page['id'], 'client_id': config['meta_id']}
                choices.append(dict(auth, platform='facebook', id=page['id'], name=page['name']))
                if ig := page.get('instagram_business_account'):
                    choices.append(dict(auth, platform='instagram', id=ig['id'], name=ig.get('username') or page['name']))
            paging = pages.get('paging', {})
            cursor = paging.get('cursors', {}).get('after')
            if not paging.get('next') or not cursor:
                break
        if not choices:
            raise OAuthError('No Pages with content access were granted.')
        return choices

    def disconnect(self, platform):
        account = self.store.get('account:' + platform)
        self.store.set('account:' + platform, None)
        if not account:
            return {'revoked': False, 'shared': False}
        if platform == 'youtube':
            refresh = account.get('refresh')
            if not refresh:
                return {'revoked': False, 'shared': False}
            return {'revoked': revoke_request('POST', GOOGLE_REVOKE, data={'token': refresh}), 'shared': False}
        if platform in ('facebook', 'instagram'):
            other = 'instagram' if platform == 'facebook' else 'facebook'
            other_account = self.store.get('account:' + other)
            revoke_token = account.get('user_token') or account.get('token')
            if not revoke_token:
                return {'revoked': False, 'shared': False}
            if other_account and (
                (account.get('user_token') and other_account.get('user_token') == account.get('user_token'))
                or (account.get('token') and other_account.get('token') == account.get('token'))
                or (account.get('client_id') and other_account.get('client_id') == account.get('client_id'))
            ):
                return {'revoked': False, 'shared': True}
            revoked = revoke_request('DELETE', GRAPH + '/me/permissions', headers=bearer(revoke_token))
            return {'revoked': revoked, 'shared': False}
        return {'revoked': False, 'shared': False}
