from datetime import datetime, timezone
from threading import Lock
import base64
import json
import re
import time

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
import httpx


PROJECT = 'winplaybox-ce209'
ISSUER = f'https://securetoken.google.com/{PROJECT}'
CERTS = 'https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com'
DEFAULT_OWNER = 'sagarsuthar530@gmail.com'


def _decode(segment):
    return base64.b64decode(segment + '=' * (-len(segment) % 4), altchars=b'-_', validate=True)


class FirebaseVerifier:
    def __init__(self, email=DEFAULT_OWNER):
        self.email = email.strip().casefold()
        self.lock = Lock()
        self.keys, self.until, self.last_fetch = {}, 0, float('-inf')

    def _key(self, kid):
        with self.lock:
            now = time.monotonic()
            if now >= self.until or (kid not in self.keys and now - self.last_fetch >= 60):
                if now - self.last_fetch < 5:
                    raise ValueError('Certificates unavailable')
                self.last_fetch = now
                response = httpx.get(CERTS, timeout=8)
                response.raise_for_status()
                self.keys = {name: x509.load_pem_x509_certificate(pem.encode()).public_key()
                             for name, pem in response.json().items()}
                age = re.search(r'max-age=(\d+)', response.headers.get('cache-control', ''))
                self.until = now + min(86400, int(age[1]) if age else 300)
            key = self.keys.get(kid)
            if not isinstance(key, rsa.RSAPublicKey):
                raise ValueError('Unknown certificate')
            return key

    def verify(self, token):
        if not 0 < len(token) <= 8192:
            raise ValueError('Invalid Firebase token')
        try:
            encoded_header, encoded_claims, signature = token.split('.')
            header, claims = (json.loads(_decode(part)) for part in (encoded_header, encoded_claims))
            now = datetime.now(timezone.utc).timestamp()
            if (header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str)
                or claims.get('aud') != PROJECT or claims.get('iss') != ISSUER
                or not isinstance(claims.get('sub'), str) or not 0 < len(claims['sub']) <= 128
                or any(type(claims.get(k)) is not int for k in ('iat', 'exp', 'auth_time'))
                or not claims['auth_time'] <= claims['iat'] <= now < claims['exp']
                or claims.get('email_verified') is not True
                or not self.email or claims.get('email', '').casefold() != self.email
                or claims.get('firebase', {}).get('sign_in_provider') != 'google.com'):
                raise ValueError('Invalid Firebase claims')
            self._key(header['kid']).verify(_decode(signature),
                                           f'{encoded_header}.{encoded_claims}'.encode('ascii'),
                                           padding.PKCS1v15(), hashes.SHA256())
        except (AttributeError, KeyError, TypeError, ValueError, InvalidSignature, httpx.HTTPError):
            raise ValueError('Invalid owner sign-in') from None
        return claims['sub']
