import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from admin_oauth import GRAPH, GOOGLE_TOKEN, OAuthError, bearer, request


class PublishError(ValueError):
    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def _send(method, url, **kwargs):
    try:
        result = httpx.request(method, url, timeout=httpx.Timeout(90, connect=15), follow_redirects=False, **kwargs)
    except httpx.HTTPError:
        raise PublishError('Connection to the publisher failed.', retry=True) from None
    if result.status_code in (401, 403):
        raise PublishError('Publisher access was denied. Reconnect and retry.')
    if not result.is_success and result.status_code != 308:
        raise PublishError(f'Publisher returned HTTP {result.status_code}.',
                           retry=result.status_code in (408, 409, 429) or result.status_code >= 500)
    return result


def _json(method, url, **kwargs):
    result = _send(method, url, **kwargs)
    try:
        return result.json()
    except ValueError:
        raise PublishError('Publisher returned an unreadable response.', retry=True) from None


def _upload_url(url, host, prefix):
    parsed = urlsplit(url or '')
    if parsed.scheme != 'https' or parsed.netloc != host or not parsed.path.startswith(prefix):
        raise PublishError('Publisher returned an invalid upload location.')
    return url


def _file_chunks(source):
    while chunk := source.read(1024 * 1024):
        yield chunk


def youtube(account, config, path, slot, copy, remote, save, now):
    if not remote.get('session') and slot <= now:
        raise PublishError('The YouTube publishing slot has passed.')
    if account['client_id'] != config.get('google_id'):
        raise PublishError('The YouTube OAuth client changed. Reconnect before retrying.')
    try:
        token = request('POST', GOOGLE_TOKEN, data={
            'client_id': config['google_id'], 'client_secret': config['google_secret'],
            'refresh_token': account['refresh'], 'grant_type': 'refresh_token',
        })['access_token']
    except (OAuthError, KeyError):
        raise PublishError('Could not refresh YouTube access. Check your connection or reconnect.', retry=True) from None
    headers = bearer(token)
    total = path.stat().st_size
    start = 0
    if remote.get('session'):
        session = _upload_url(remote['session'], 'www.googleapis.com', '/upload/youtube/v3/videos')
        check = _send('PUT', session, headers={**headers, 'Content-Length': '0', 'Content-Range': f'bytes */{total}'})
        if check.is_success:
            return 'scheduled'
        if slot <= now:
            raise PublishError('The YouTube publishing slot passed before upload finished.')
        if received := re.fullmatch(r'bytes=0-(\d+)', check.headers.get('Range', '')):
            start = int(received[1]) + 1
    else:
        response = _send('POST', 'https://www.googleapis.com/upload/youtube/v3/videos',
                         params={'uploadType': 'resumable', 'part': 'snippet,status'},
                         headers={**headers, 'X-Upload-Content-Type': 'video/mp4', 'X-Upload-Content-Length': str(total)},
                         json={'snippet': copy, 'status': {'privacyStatus': 'private',
                               'publishAt': datetime.fromtimestamp(slot, timezone.utc).isoformat()}})
        session = _upload_url(response.headers.get('Location'), 'www.googleapis.com', '/upload/youtube/v3/videos')
        save(session=session)
    if not 0 <= start < total:
        raise PublishError('YouTube returned an invalid upload offset.')
    with path.open('rb') as source:
        source.seek(start)
        result = _send('PUT', session, headers={**headers, 'Content-Type': 'video/mp4',
                       'Content-Length': str(total-start), 'Content-Range': f'bytes {start}-{total-1}/{total}'},
                       content=_file_chunks(source))
    if result.status_code == 308:
        raise PublishError('The resumable upload has not finished.', retry=True)
    return 'scheduled'


def _meta_bytes(url, path, token, prefix):
    url = _upload_url(url, 'rupload.facebook.com', prefix)
    size = str(path.stat().st_size)
    with path.open('rb') as source:
        result = _json('POST', url, headers={'Authorization': 'OAuth '+token, 'offset': '0',
                       'file_size': size, 'Content-Length': size, 'Content-Type': 'application/octet-stream'},
                       content=_file_chunks(source))
    if result.get('success') is not True:
        raise PublishError('Meta did not confirm the file upload.', retry=True)


def facebook(account, config, path, slot, copy, remote, save, now):
    token = account['token']
    headers = bearer(token)
    endpoint = f"{GRAPH}/{account['id']}/video_reels"
    if remote.get('finishing'):
        status = _json('GET', f"{GRAPH}/{remote['video']}", headers=headers, params={'fields': 'status'}).get('status', {})
        publish = status.get('publishing_phase', {})
        if publish.get('status') == 'complete' or publish.get('publish_status') in ('scheduled', 'published'):
            return 'scheduled'
        if publish.get('status') == 'in_progress':
            return 'wait'
    if slot - now < 600:
        raise PublishError('Facebook needs a slot at least 10 minutes in the future.')
    if not remote.get('video'):
        result = _json('POST', endpoint, headers=headers, data={'upload_phase': 'start'})
        save(video=result['video_id'], upload=result['upload_url'])
    if not remote.get('uploaded'):
        _meta_bytes(remote['upload'], path, token, '/video-upload/')
        save(uploaded=True)
    save(finishing=True)
    result = _json('POST', endpoint, headers=headers, data={
        'upload_phase': 'finish', 'video_id': remote['video'], 'video_state': 'SCHEDULED',
        'scheduled_publish_time': str(slot), 'description': copy['caption'],
    })
    if result.get('success') is not True:
        raise PublishError('Facebook did not confirm the scheduled Reel.', retry=True)
    return 'scheduled'


def instagram(account, config, path, slot, copy, remote, save, now):
    token = account['token']
    headers = bearer(token)
    endpoint = f"{GRAPH}/{account['id']}"
    if not remote.get('container'):
        result = _json('POST', endpoint+'/media', headers=headers, data={
            'media_type': 'REELS', 'upload_type': 'resumable', 'caption': copy['caption'],
        })
        save(container=result['id'], upload=result['uri'])
    status = _json('GET', f"{GRAPH}/{remote['container']}", headers=headers,
                   params={'fields': 'status_code'}).get('status_code')
    if status == 'PUBLISHED':
        return 'published'
    if status in ('ERROR', 'EXPIRED'):
        raise PublishError(f'Instagram container status: {status.lower()}.')
    if not remote.get('uploaded') and status != 'FINISHED':
        _meta_bytes(remote['upload'], path, token, '/ig-api-upload/')
        save(uploaded=True)
        return 'wait'
    if status != 'FINISHED' or slot > now:
        return 'wait'
    result = _json('POST', endpoint+'/media_publish', headers=headers, data={'creation_id': remote['container']})
    if not result.get('id'):
        raise PublishError('Instagram did not confirm publishing.', retry=True)
    return 'published'


PUBLISHERS = {'youtube': youtube, 'facebook': facebook, 'instagram': instagram}
