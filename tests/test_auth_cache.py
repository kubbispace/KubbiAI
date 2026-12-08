import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from kubbiai.auth import AuthenticationError, Authenticator
from kubbiai.demo import create_demo, demo_settings
from kubbiai.opencode_setup import demo_gateway_settings


def test_cached_signing_key_rotates_even_when_kid_is_reused(tmp_path):
    create_demo(tmp_path)
    auth = Authenticator(demo_settings(tmp_path))
    token = (tmp_path / "analyst.token").read_text()
    with patch.object(jwt.PyJWK, "from_dict", wraps=jwt.PyJWK.from_dict) as parse:
        with ThreadPoolExecutor(max_workers=20) as pool:
            assert all(p.subject == "demo-analyst" for p in pool.map(auth.verify, [token] * 100))
        assert parse.call_count == 1
        replacement_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(replacement_key.public_key()))
        jwk["kid"] = "kubbiai-demo"
        replacement = tmp_path / "next.json"
        replacement.write_text(json.dumps({"keys": [jwk]}))
        replacement.replace(tmp_path / "jwks.json")
        with pytest.raises(AuthenticationError):
            auth.verify(token)
        claims = jwt.decode(token, options={"verify_signature": False})
        rotated = jwt.encode(claims, replacement_key, algorithm="RS256", headers={"kid": "kubbiai-demo"})
        assert auth.verify(rotated).subject == "demo-analyst"
        assert parse.call_count == 2
    (tmp_path / "jwks.json").write_text('{"keys": []}')
    with pytest.raises(AuthenticationError):
        auth.verify(rotated)


def test_key_cache_does_not_cache_token_expiration(tmp_path):
    create_demo(tmp_path)
    auth = Authenticator(demo_settings(tmp_path))
    token = (tmp_path / "analyst.token").read_text()
    auth.verify(token)
    with patch("jwt.api_jwt.datetime") as clock:
        clock.now.return_value = datetime.now(UTC) + timedelta(hours=2)
        with pytest.raises(AuthenticationError):
            auth.verify(token)


def test_workspace_refresh_coalesces_reads_and_rechecks_credentials(tmp_path):
    create_demo(tmp_path)
    config = demo_gateway_settings(tmp_path)
    read = Path.read_text
    catalog_reads = []

    def tracked_read(path, *args, **kwargs):
        if path == config.workspaces_file:
            catalog_reads.append(path)
        return read(path, *args, **kwargs)

    with patch.object(Path, "read_text", tracked_read):
        with ThreadPoolExecutor(max_workers=20) as pool:
            assert all(pool.map(lambda _: config.workspaces(), range(100)))
        assert len(catalog_reads) == 1
        config._workspace_checked = 0
        config.workspaces()
        assert len(catalog_reads) == 1
        first, second = config.workspaces()
        second.password_file.write_text(first.password_file.read_text())
        config._workspace_checked = 0
        with pytest.raises(ValueError, match="distinct_runtimes_and_credentials"):
            config.workspaces()


def test_remote_jwks_refresh_is_bounded_and_never_uses_expired_cache_on_failure(tmp_path, monkeypatch):
    create_demo(tmp_path)
    keys = json.loads((tmp_path / "jwks.json").read_text())
    calls, available = [], True

    def endpoint(request):
        calls.append(request.url)
        return httpx.Response(200, json=keys) if available else httpx.Response(503)

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(endpoint), **kwargs)
    )
    auth = Authenticator(
        demo_settings(tmp_path).model_copy(
            update={
                "jwks_file": None,
                "jwks_url": "https://keys.test/jwks",
            }
        )
    )
    token = (tmp_path / "analyst.token").read_text()
    assert auth.verify(token).subject == "demo-analyst"
    claims = jwt.decode(token, options={"verify_signature": False})
    unknown = jwt.encode(
        claims, (tmp_path / "private.pem").read_bytes(), algorithm="RS256", headers={"kid": "unknown"}
    )
    for _ in range(5):
        with pytest.raises(AuthenticationError):
            auth.verify(unknown)
    assert len(calls) == 1
    auth._loaded -= 11
    auth._last_attempt -= 11
    with pytest.raises(AuthenticationError):
        auth.verify(unknown)
    assert len(calls) == 2
    available = False
    auth._loaded -= 301
    auth._last_attempt -= 11
    with pytest.raises(AuthenticationError):
        auth.verify(token)
    failed_requests = len(calls)
    for _ in range(20):
        with pytest.raises(AuthenticationError):
            auth.verify(token)
    assert len(calls) == failed_requests
    available = True
    keys["keys"] = []
    auth._last_attempt -= 11
    with pytest.raises(AuthenticationError):
        auth.verify(token)


def test_duplicate_kid_or_invalid_jwks_cannot_reuse_a_previously_valid_key(tmp_path):
    create_demo(tmp_path)
    auth = Authenticator(demo_settings(tmp_path))
    token = (tmp_path / "analyst.token").read_text()
    auth.verify(token)
    path = tmp_path / "jwks.json"
    keys = json.loads(path.read_text())
    keys["keys"].append(keys["keys"][0])
    path.write_text(json.dumps(keys))
    with pytest.raises(AuthenticationError):
        auth.verify(token)
    path.write_text("invalid-json")
    with pytest.raises(AuthenticationError):
        auth.verify(token)
