import json
import threading
import time
from ipaddress import ip_address

import httpx
import jwt

from kubbiai.config import Settings
from kubbiai.models import Principal


class AuthenticationError(Exception):
    pass


def caller_context(request) -> dict[str, str]:
    """Resolves trusted peer IP and user-agent without trusting raw X-Forwarded-For."""
    try:
        source_ip = str(ip_address(request.client.host))
    except (ValueError, AttributeError):
        # Unknown peer metadata, not a listening address.
        source_ip = "0.0.0.0"  # nosec B104
    return {"source_ip": source_ip, "user_agent": request.headers.get("user-agent", "kubbiai")[:256]}


class Authenticator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._keys: dict = {}
        self._loaded = 0.0
        self._last_attempt = float("-inf")
        self._file_signature = None
        self._parsed_keys: dict = {}
        self._lock = threading.Lock()

    def close(self):
        return None

    def _key(self, kid: str):
        with self._lock:
            if self.settings.jwks_file:
                stat = self.settings.jwks_file.stat()
                signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                if signature != self._file_signature:
                    if stat.st_size > 128_000:
                        raise AuthenticationError()
                    self._keys = json.loads(self.settings.jwks_file.read_text())
                    self._parsed_keys.clear()
                    self._file_signature = signature
            else:
                if not self.settings.jwks_url:
                    raise AuthenticationError()
                known = any(k.get("kid") == kid for k in self._keys.get("keys", []))
                age = time.monotonic() - self._loaded
                # Unknown kids cannot force an unbounded burst of outbound requests.
                if not self._keys or age > 300 or (not known and age > 10):
                    if time.monotonic() - self._last_attempt < 10:
                        # Failed refreshes also back off; never reuse stale keys to permit access.
                        raise AuthenticationError()
                    self._last_attempt = time.monotonic()
                    with httpx.Client(
                        timeout=5,
                        follow_redirects=False,
                        trust_env=False,
                        verify=self.settings.tls_context(),
                    ) as client:
                        with client.stream("GET", self.settings.jwks_url) as response:
                            response.raise_for_status()
                            content = bytearray()
                            for chunk in response.iter_bytes():
                                content.extend(chunk)
                                if len(content) > 128_000:
                                    raise AuthenticationError()
                        self._keys = json.loads(content)
                        self._parsed_keys.clear()
                        self._loaded = time.monotonic()
            if kid not in self._parsed_keys:
                candidates = [k for k in self._keys["keys"] if k.get("kid") == kid]
                if len(candidates) != 1 or candidates[0].get("kty") != "RSA":
                    raise AuthenticationError()
                self._parsed_keys[kid] = jwt.PyJWK.from_dict(candidates[0], algorithm="RS256").key
            return self._parsed_keys[kid]

    def _decode(self, token: str) -> dict:
        try:
            if len(token) > 16_384:
                raise AuthenticationError()
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
                raise AuthenticationError()
            return jwt.decode(
                token,
                self._key(header["kid"]),
                algorithms=["RS256"],
                audience=self.settings.audience,
                issuer=self.settings.issuer,
                options={
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iat": True,
                    "verify_iss": True,
                    "require": ["sub", "exp", "iat", "iss", "aud"],
                    "verify_aud": True,
                },
            )
        except (jwt.PyJWTError, ValueError, KeyError, TypeError, OSError, httpx.HTTPError):
            raise AuthenticationError() from None

    def claims(self, token: str) -> dict:
        return self._decode(token)

    def verify(self, token: str) -> Principal:
        claims = self._decode(token)
        try:
            subject = claims.get(self.settings.subject_claim)
            if not isinstance(subject, str) or not 1 <= len(subject) <= 256:
                raise AuthenticationError()
            return Principal(subject=subject, expires_at=float(claims["exp"]))
        except (jwt.PyJWTError, ValueError, KeyError, TypeError, OSError, httpx.HTTPError):
            raise AuthenticationError() from None
