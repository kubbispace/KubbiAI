"""Model providers, catalog, policy, resolution and proxy rules (ADR 0006), pure.

Secrets never leave the gateway: credentials are only read where a request goes out, and the
runtime gets a short opaque ticket bound to a person, a run, a provider and a model.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from urllib.parse import urlsplit

from kubbiai.platform.integrations.domain.model_identity import AUTH_KINDS, auth_kind
from kubbiai.platform.shared.domain.errors import Invalid

KINDS = ("openai_compatible", "openrouter", "anthropic", "openai", "azure_openai")
SCOPES = ("personal", "team", "organization")
AREAS = ("personal", "engineering", "soc")
DEFAULT_POLICY = {
    "areas": {
        "personal": ["personal", "team", "organization"],
        "engineering": ["organization", "team", "personal"],
        # Customer data: organization providers only, unless the admin opens it.
        "soc": ["organization"],
    },
    "allowed_domains": [],
    # How providers of each scope may authenticate (docs/model-credentials.md). A person's own
    # provider never uses the organization's workload identity.
    "auth_kinds": {
        "personal": ["api_key", "openrouter_oauth"],
        "team": ["api_key", "anthropic_wif", "openai_wif"],
        "organization": ["api_key", "anthropic_wif", "openai_wif"],
    },
    # Static keys older than this many days show a rotation reminder (None = no reminder).
    "key_max_age_days": None,
}
PERSONAL_AUTH = ("api_key", "openrouter_oauth")
TICKET_SECONDS = 15 * 60
TICKET_PREFIX = "tk_"
# Headers a provider may get besides the credential: never anything that authenticates.
SECRET_HEADER = re.compile(
    r"(?i)^(authorization|proxy-authorization|cookie|x-api-key|api-key|.*(secret|token|key|password).*)$"
)
HEADER_NAME = re.compile(r"[A-Za-z0-9-]{1,60}")
# Client headers passed to the provider: Anthropic's protocol headers, nothing that authenticates.
FORWARDED_PREFIX = "anthropic-"


def protocol_of(kind: str) -> str:
    return "anthropic" if kind == "anthropic" else "openai"


def host_allowed(host: str, allowed: list[str]) -> bool:
    return not allowed or any(fnmatch.fnmatch(host, pattern.lower()) for pattern in allowed)


def validate_provider(values: dict, policy: dict, *, demo: bool = False) -> dict:
    name = str(values.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_provider_name")
    kind = values.get("kind")
    if kind not in KINDS:
        raise Invalid("invalid_provider_kind")
    url = str(values.get("base_url", "")).strip().rstrip("/")
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost") and parts.scheme == "http"
    if (
        (parts.scheme != "https" and not (demo and local))
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        raise Invalid("https_base_url_required")
    if parts.query or parts.fragment or len(url) > 300:
        raise Invalid("invalid_base_url")
    if not host_allowed(parts.hostname.lower(), policy.get("allowed_domains") or []):
        raise Invalid("domain_not_allowed")
    headers = {}
    for key, value in (values.get("headers_extra") or {}).items():
        if not HEADER_NAME.fullmatch(str(key)) or SECRET_HEADER.match(str(key)):
            raise Invalid("header_not_allowed:" + str(key)[:60])
        if not isinstance(value, str) or len(value) > 300 or "\n" in value:
            raise Invalid("invalid_header_value")
        headers[str(key)] = value
    if len(headers) > 10:
        raise Invalid("too_many_headers")
    return {"name": name, "kind": kind, "base_url": url, "headers_extra": headers}


def validate_policy(values: dict) -> dict:
    areas = {}
    for area in AREAS:
        scopes = list(dict.fromkeys((values.get("areas") or {}).get(area, DEFAULT_POLICY["areas"][area])))
        if not set(scopes) <= set(SCOPES):
            raise Invalid("invalid_policy_scope")
        areas[area] = scopes
    domains = [str(d).strip().lower() for d in values.get("allowed_domains") or []]
    if len(domains) > 50 or not all(re.fullmatch(r"(\*\.)?[a-z0-9.-]{1,200}", d) for d in domains):
        raise Invalid("invalid_allowed_domains")
    kinds = {}
    for scope in SCOPES:
        given = (values.get("auth_kinds") or {}).get(scope, DEFAULT_POLICY["auth_kinds"][scope])
        chosen = list(dict.fromkeys(given))
        if not set(chosen) <= set(AUTH_KINDS):
            raise Invalid("invalid_auth_kind")
        if scope == "personal" and not set(chosen) <= set(PERSONAL_AUTH):
            raise Invalid("personal_identity_not_allowed")
        kinds[scope] = chosen
    age = values.get("key_max_age_days")
    if age is not None and (isinstance(age, bool) or not isinstance(age, int) or not 1 <= age <= 3650):
        raise Invalid("invalid_key_max_age")
    return {"areas": areas, "allowed_domains": domains, "auth_kinds": kinds, "key_max_age_days": age}


def auth_allowed(policy: dict, provider: dict) -> bool:
    kinds = (policy.get("auth_kinds") or DEFAULT_POLICY["auth_kinds"]).get(provider["scope"], [])
    return auth_kind(provider, provider.get("connection_kind")) in kinds


def policy_allows(policy: dict, area: str, provider: dict) -> str | None:
    """Why this provider may not serve this area now (None = allowed)."""
    if area not in AREAS:
        return "invalid_area"
    if provider["scope"] not in policy["areas"].get(area, []):
        return "policy_blocked"
    if not auth_allowed(policy, provider):
        return "auth_blocked"
    host = (urlsplit(provider["base_url"]).hostname or "").lower()
    if not host_allowed(host, policy.get("allowed_domains") or []) and provider.get("source") != "config":
        return "domain_not_allowed"
    return None


def visible(provider: dict, subject: str, team_ids, admin: bool = False) -> bool:
    if provider["scope"] == "organization":
        return True
    if provider["scope"] == "team":
        return admin or provider["team_id"] in team_ids
    return provider["owner"] == subject


def resolve(candidates: list[tuple[str, dict | None]], check) -> tuple[str, dict] | None:
    """The first candidate (`choice`, `preference`, `team`, `organization`) that `check` accepts."""
    for source, choice in candidates:
        if choice and check(choice):
            return source, choice
    return None


def ticket_hash(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


def cost(input_tokens: int, output_tokens: int, model: dict | None) -> float:
    """US$ from the catalog price per 1M tokens (0 when the provider does not say)."""
    if not model:
        return 0.0
    price_in, price_out = model.get("input_price") or 0, model.get("output_price") or 0
    return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 6)


# Catalog -------------------------------------------------------------------------------------

KNOWN_WINDOWS = (
    ("claude", 200_000, 64_000),
    ("gpt-4.1", 1_047_576, 32_768),
    ("gpt-5", 400_000, 128_000),
    ("gpt-4o", 128_000, 16_384),
    ("o3", 200_000, 100_000),
    ("o4", 200_000, 100_000),
)


def known_window(model: str) -> tuple[int | None, int | None]:
    lowered = model.lower()
    return next(((w, o) for prefix, w, o in KNOWN_WINDOWS if prefix in lowered), (None, None))


def parse_catalog(kind: str, payload: dict) -> list[dict]:
    """Models from the provider's own list: OpenAI-compatible `/models`, OpenRouter (window and
    price), Anthropic `/models`."""
    result = []
    for item in (payload or {}).get("data") or []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        model = item["id"][:160]
        window, output = known_window(model)
        entry = {
            "model": model,
            "name": str(item.get("name") or item.get("display_name") or model)[:160],
            "context_window": window,
            "max_output": output,
            "input_price": None,
            "output_price": None,
            "capabilities": [],
        }
        if kind == "openrouter":
            pricing = item.get("pricing") or {}
            top = item.get("top_provider") or {}
            entry["context_window"] = _int(item.get("context_length")) or window
            entry["max_output"] = _int(top.get("max_completion_tokens")) or output
            entry["input_price"] = _per_million(pricing.get("prompt"))
            entry["output_price"] = _per_million(pricing.get("completion"))
            params = set(item.get("supported_parameters") or [])
            modalities = set((item.get("architecture") or {}).get("input_modalities") or [])
            entry["capabilities"] = sorted(
                ({"tools"} if "tools" in params else set())
                | ({"reasoning"} if "reasoning" in params else set())
                | ({"vision"} if "image" in modalities else set())
            )
        else:
            entry["context_window"] = (
                _int(item.get("context_window") or item.get("max_input_tokens")) or window
            )
            entry["max_output"] = _int(item.get("max_output_tokens") or item.get("max_tokens")) or output
        result.append(entry)
    return result[:2000]


def _int(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _per_million(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number * 1_000_000, 6) if number >= 0 else None


def curated(entry: dict, changes: dict) -> dict:
    """A catalog entry after the curator's changes (hidden, default, window, price, capabilities)."""
    result = dict(entry)
    for key in ("context_window", "max_output"):
        if key in changes:
            value = changes[key]
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10_000_000
            ):
                raise Invalid("invalid_" + key)
            result[key] = value
    for key in ("input_price", "output_price"):
        if key in changes:
            value = changes[key]
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 10_000
            ):
                raise Invalid("invalid_" + key)
            result[key] = value
    if "capabilities" in changes:
        caps = changes["capabilities"] or []
        if not set(caps) <= {"tools", "vision", "reasoning"}:
            raise Invalid("invalid_capabilities")
        result["capabilities"] = sorted(set(caps))
    for key in ("hidden", "default"):
        if key in changes:
            result[key] = bool(changes[key])
    return result


# Usage ---------------------------------------------------------------------------------------


def output_budget(asked: int, model_max: int | None) -> int:
    """What a platform agent's call asks for: its budget, never above the model's own maximum output
    (when the catalog knows it)."""
    return min(asked, model_max) if model_max and model_max > 0 else asked


def usage_of(protocol: str, payload: dict) -> tuple[int, int]:
    usage = (payload or {}).get("usage") or {}
    if protocol == "anthropic":
        return int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)


class StreamMeter:
    """Reads tokens from SSE `data:` lines as they pass, keeping only the current partial line."""

    LINE = 1_000_000

    def __init__(self, protocol: str):
        self.protocol = protocol
        self.input_tokens = self.output_tokens = 0
        self._partial = b""

    def feed(self, chunk: bytes):
        data = self._partial + chunk
        lines = data.split(b"\n")
        self._partial = lines.pop()
        if len(self._partial) > self.LINE:
            self._partial = b""  # a giant line carries no usage worth keeping
        for line in lines:
            self._line(line.strip())

    def _line(self, line: bytes):
        if not line.startswith(b"data:"):
            return
        text = line[5:].strip()
        if not text or text == b"[DONE]" or b"usage" not in text:
            return
        try:
            event = json.loads(text)
        except ValueError:
            return
        if self.protocol == "anthropic":
            message = event.get("message") or {}
            usage = message.get("usage") or event.get("usage") or {}
            self.input_tokens = max(self.input_tokens, int(usage.get("input_tokens") or 0))
            self.output_tokens = max(self.output_tokens, int(usage.get("output_tokens") or 0))
        else:
            found = usage_of("openai", event)
            if any(found):
                self.input_tokens, self.output_tokens = found
