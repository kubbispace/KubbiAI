"""Keyless model credentials (docs/model-credentials.md), pure rules.

A **connection** is how KubbiAI proves who it is to a model vendor without a stored key: the pod's
projected service account token (audience-bound to the vendor, never a Kubernetes API credential) is
exchanged for a short-lived API token (Workload Identity Federation). A **provider** that uses a
connection adds a **target** (an Anthropic workspace, an OpenAI service account) so teams stay apart
without separate secrets. Nothing here does I/O.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from urllib.parse import urlsplit

from kubbiai.platform.shared.domain.errors import Invalid

CONNECTION_KINDS = ("anthropic_wif", "openai_wif")
# The provider kind (and so the protocol) each connection serves.
PROVIDER_KIND = {"anthropic_wif": "anthropic", "openai_wif": "openai"}
# How every provider authenticates, for the policy: a key, a connection kind, or OpenRouter's flow.
AUTH_KINDS = ("api_key", "openrouter_oauth", *CONNECTION_KINDS)
DEFAULTS = {
    "anthropic_wif": {
        "base_url": "https://api.anthropic.com/v1",
        "token_url": "https://api.anthropic.com/v1/oauth/token",  # nosec B105 -- endpoint URL
        "audience": "https://api.anthropic.com",
    },
    "openai_wif": {
        "base_url": "https://api.openai.com/v1",
        "token_url": "https://auth.openai.com/oauth/token",  # nosec B105 -- endpoint URL
        "audience": "https://api.openai.com/v1",
    },
}
UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
ANTHROPIC_IDS = {
    "federation_rule_id": re.compile(r"^fdrl_[A-Za-z0-9]{1,100}$"),
    "service_account_id": re.compile(r"^svac_[A-Za-z0-9]{1,100}$"),
    "workspace_id": re.compile(r"^wrkspc_[A-Za-z0-9]{1,100}$"),
}
OPENAI_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
AUDIENCE = re.compile(r"^[\x21-\x7e]{1,300}$")
# Refresh this long before the vendor's expiry; never keep a token past it.
REFRESH_EARLY = 120
MIN_LIFETIME = 30
MAX_LIFETIME = 86_400
JWT_BYTES = 16_384
JWKS_BYTES = 64_000
MAX_KEYS = 20


def https_url(value: str, *, demo: bool = False) -> str:
    url = str(value or "").strip().rstrip("/")
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost") and parts.scheme == "http"
    if (parts.scheme != "https" and not (demo and local)) or not parts.hostname:
        raise Invalid("https_url_required")
    if parts.username or parts.password or parts.query or parts.fragment or len(url) > 300:
        raise Invalid("invalid_url")
    return url


def validate_connection(values: dict, *, demo: bool = False) -> dict:
    """Name, kind, the vendor's identifiers (never a secret) and the URLs, with the vendor defaults."""
    name = str(values.get("name") or "").strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_connection_name")
    kind = values.get("kind")
    if kind not in CONNECTION_KINDS:
        raise Invalid("invalid_connection_kind")
    raw = values.get("config") or {}
    if not isinstance(raw, dict):
        raise Invalid("invalid_connection_config")
    if kind == "anthropic_wif":
        organization = str(raw.get("organization_id") or "").strip()
        rule = str(raw.get("federation_rule_id") or "").strip()
        if not UUID.fullmatch(organization):
            raise Invalid("invalid_organization_id")
        if not ANTHROPIC_IDS["federation_rule_id"].fullmatch(rule):
            raise Invalid("invalid_federation_rule_id")
        config = {"organization_id": organization.lower(), "federation_rule_id": rule}
        account = str(raw.get("service_account_id") or "").strip()
        if account:
            if not ANTHROPIC_IDS["service_account_id"].fullmatch(account):
                raise Invalid("invalid_service_account_id")
            config["service_account_id"] = account
    else:
        provider_id = str(raw.get("identity_provider_id") or "").strip()
        account = str(raw.get("service_account_id") or "").strip()
        if not OPENAI_ID.fullmatch(provider_id):
            raise Invalid("invalid_identity_provider_id")
        if not OPENAI_ID.fullmatch(account):
            raise Invalid("invalid_service_account_id")
        config = {"identity_provider_id": provider_id, "service_account_id": account}
    defaults = DEFAULTS[kind]
    audience = str(values.get("audience") or defaults["audience"]).strip()
    if not AUDIENCE.fullmatch(audience):
        raise Invalid("invalid_audience")
    return {
        "name": name,
        "kind": kind,
        "config": config,
        "audience": audience,
        "token_url": https_url(values.get("token_url") or defaults["token_url"], demo=demo),
        "base_url": https_url(values.get("base_url") or defaults["base_url"], demo=demo),
    }


def validate_target(kind: str, target) -> dict:
    """What a provider adds to its connection: the Anthropic workspace or the OpenAI service account."""
    target = target or {}
    if not isinstance(target, dict):
        raise Invalid("invalid_target")
    if kind == "anthropic_wif":
        workspace = str(target.get("workspace_id") or "").strip()
        if not workspace:
            return {}
        if not ANTHROPIC_IDS["workspace_id"].fullmatch(workspace):
            raise Invalid("invalid_workspace_id")
        return {"workspace_id": workspace}
    account = str(target.get("service_account_id") or "").strip()
    if not account:
        return {}
    if not OPENAI_ID.fullmatch(account):
        raise Invalid("invalid_service_account_id")
    return {"service_account_id": account}


def target_key(target: dict) -> str:
    return json.dumps(target or {}, sort_keys=True)


def exchange_body(connection: dict, target: dict, assertion: str) -> dict:
    """The token request for this vendor (Anthropic: RFC 7523 jwt-bearer; OpenAI: RFC 8693)."""
    config = connection["config"]
    if connection["kind"] == "anthropic_wif":
        body = {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
            "federation_rule_id": config["federation_rule_id"],
            "organization_id": config["organization_id"],
        }
        if config.get("service_account_id"):
            body["service_account_id"] = config["service_account_id"]
        if target.get("workspace_id"):
            body["workspace_id"] = target["workspace_id"]
        return body
    return {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",  # nosec B105 -- RFC 8693 type
        "subject_token": assertion,
        "identity_provider_id": config["identity_provider_id"],
        "service_account_id": target.get("service_account_id") or config["service_account_id"],
    }


def parse_exchange(payload, now: float) -> tuple[str, float]:
    """(access token, expiry) from the vendor's answer; anything unexpected is a failed exchange."""
    if not isinstance(payload, dict):
        raise Invalid("exchange_invalid")
    token = payload.get("access_token")
    if not isinstance(token, str) or not 8 <= len(token) <= 8192 or any(c.isspace() for c in token):
        raise Invalid("exchange_invalid")
    if str(payload.get("token_type", "Bearer")).lower() != "bearer":
        raise Invalid("exchange_invalid")
    expires_at = payload.get("expires_at")
    lifetime = payload.get("expires_in")
    if isinstance(expires_at, (int, float)) and not isinstance(expires_at, bool):
        lifetime = expires_at - now
    if not isinstance(lifetime, (int, float)) or isinstance(lifetime, bool):
        raise Invalid("exchange_invalid")
    lifetime = min(float(lifetime), MAX_LIFETIME)
    if lifetime < MIN_LIFETIME:
        raise Invalid("exchange_short_lived")
    return token, now + lifetime


def fresh(expires_at: float, now: float) -> bool:
    return expires_at - REFRESH_EARLY > now


def _segment(text: str) -> dict:
    padded = text + "=" * (-len(text) % 4)
    try:
        found = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise Invalid("invalid_token") from None
    if not isinstance(found, dict):
        raise Invalid("invalid_token")
    return found


def token_facts(jwt: str) -> dict:
    """What the setup screen shows about the pod's token: issuer, subject, audience, key id, expiry.
    Read without verifying (the vendor verifies); the token itself is never returned."""
    jwt = (jwt or "").strip()
    if not jwt or len(jwt) > JWT_BYTES or jwt.count(".") != 2:
        raise Invalid("invalid_token")
    header, claims, _ = jwt.split(".")
    head, body = _segment(header), _segment(claims)
    audience = body.get("aud")
    return {
        "issuer": str(body.get("iss") or ""),
        "subject": str(body.get("sub") or ""),
        "audience": audience if isinstance(audience, list) else [str(audience or "")],
        "kid": str(head.get("kid") or ""),
        "expires_at": body.get("exp") if isinstance(body.get("exp"), (int, float)) else None,
    }


def jwks_formats(text: str) -> dict:
    """The cluster's public keys in each vendor's format (Anthropic: the `keys` array; OpenAI: the
    whole document), plus their key ids. Private keys are refused."""
    if not text or len(text) > JWKS_BYTES:
        raise Invalid("invalid_jwks")
    try:
        document = json.loads(text)
    except ValueError:
        raise Invalid("invalid_jwks") from None
    keys = document.get("keys") if isinstance(document, dict) else document
    if not isinstance(keys, list) or not 1 <= len(keys) <= MAX_KEYS:
        raise Invalid("invalid_jwks")
    clean = []
    for key in keys:
        if not isinstance(key, dict) or not isinstance(key.get("kid"), str) or not key.get("kty"):
            raise Invalid("invalid_jwks")
        if any(private in key for private in ("d", "p", "q", "dp", "dq", "qi", "k")):
            raise Invalid("jwks_private_key")
        clean.append(key)
    return {
        "kids": [k["kid"] for k in clean],
        "anthropic": json.dumps(clean, indent=2),
        "openai": json.dumps({"keys": clean}, indent=2),
    }


def key_changed(kid: str, kids: list | None) -> bool:
    """The cluster signs with a key the vendor was never given: the registration needs the new set."""
    return bool(kids) and bool(kid) and kid not in kids


def auth_kind(provider: dict, connection_kind: str | None) -> str:
    if provider.get("connection_id"):
        return connection_kind or "anthropic_wif"
    if provider.get("source") == "oauth":
        return "openrouter_oauth"
    return "api_key"
