"""Declarative connector manifests (ADR 0009): one YAML per tool, read by one generic runtime.

The shape follows what production connector platforms do:
- typed components (Airbyte's low-code CDK): auth, request, pagination, records and cursor;
- a closed set of pagination types, a declared rate-limit header and a `success_when` check, as in
  the Microsoft Sentinel Codeless Connector Platform (the Falcon answers errors inside a 200);
- the output is an OCSF Detection Finding (class 2004), mapped in its own block;
- typed configuration with secret fields, filled in the form; secrets are allowed only in `auth`.

Parsing refuses unknown keys, so a typo in a manifest fails at startup, not at 3 a.m.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

from kubbiai.platform.integrations.domain.actions import Action, ActionError, parse_actions
from kubbiai.platform.integrations.domain.limits import LimitsError, LimitSpec, parse_limits
from kubbiai.platform.integrations.domain.template import placeholders

FIELD_TYPES = ("url", "string", "secret", "enum")
AUTH_TYPES = ("api_key_header", "oauth2_client_credentials", "login_token")
TOKEN_URL = re.compile(r"\$\{config\.[a-z_][a-z0-9_]*\}")
HEADER = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")
PAGINATION_TYPES = ("none", "token", "search_after")
METHODS = ("GET", "POST")
RATE_FORMATS = ("unix_seconds", "seconds")
OPERATORS = ("empty", "exists", "eq", "in")


class ManifestError(ValueError):
    def __init__(self, where: str):
        super().__init__(f"invalid_manifest:{where}")
        self.code = f"invalid_manifest:{where}"


def _keys(where: str, data, allowed: set[str], required: set[str] = frozenset()) -> dict:
    if not isinstance(data, dict):
        raise ManifestError(where)
    unknown = set(data) - allowed
    if unknown:
        raise ManifestError(f"{where}.{sorted(unknown)[0]}")
    missing = set(required) - set(data)
    if missing:
        raise ManifestError(f"{where}.{sorted(missing)[0]}")
    return data


def _roots(where: str, value, allowed: set[str]):
    used = placeholders(value)
    if used - allowed:
        raise ManifestError(f"{where}:{sorted(used - allowed)[0]}")


@dataclass(frozen=True)
class ConfigField:
    key: str
    label: str
    type: str
    required: bool = True
    default: str | None = None
    hint: str | None = None
    placeholder: str | None = None
    pattern: str | None = None
    # `enum`: the only values; `url`: suggestions (the tool's regions), any HTTPS URL accepted.
    options: tuple[tuple[str, str], ...] = ()

    def public(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "required": self.required,
            "default": self.default,
            "hint": self.hint,
            "placeholder": self.placeholder,
            "options": [{"value": v, "label": label} for v, label in self.options],
        }


@dataclass(frozen=True)
class Auth:
    type: str
    header: str = "Authorization"
    prefix: str | None = None
    value: str | None = None
    token_path: str | None = None
    # A token service on another host (an identity provider, ADR 0013): only a URL config field
    # the admin fills (`${config.token_url}`), never a URL written in the manifest.
    token_url: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    # OAuth 2.0 (RFC 6749 §4.4) asks for `grant_type`; CrowdStrike's token API takes the pair alone.
    grant_type: str | None = None
    scope: str | None = None
    refresh_skew_seconds: int = 120
    # `login_token`: a JSON login (user and password, not OAuth) whose answer carries the bearer token
    # in `token_field`; `login_headers` go only on the login (ITSM Hub: its own x-api-key).
    login_body: dict | None = None
    login_headers: dict | None = None
    token_field: str = "access_token"
    # Sent on every data request besides the bearer (ITSM Hub: the Hub's x-api-key).
    headers: dict | None = None


@dataclass(frozen=True)
class Condition:
    path: str
    op: str
    value: object = None


@dataclass(frozen=True)
class Http:
    headers: dict = field(default_factory=dict)
    timeout_seconds: int = 30
    retries: int = 4
    rate_limit_header: str | None = None
    rate_limit_format: str = "seconds"
    success_when: Condition | None = None
    error_code_path: str | None = None
    # Writes carry this header with a key that stays the same through the runtime's own retries, so
    # the tool can tell a retry from a new request (ITSM Hub: Idempotency-Key, a UUID v4).
    idempotency_header: str | None = None


@dataclass(frozen=True)
class Paginate:
    type: str = "none"
    token_path: str | None = None
    inject_in: str = "body"
    inject_name: str | None = None
    # Elasticsearch: a point in time keeps the pages consistent; `search_after` takes each hit's `sort`.
    pit_open: str | None = None
    pit_search: str | None = None
    pit_close: str | None = None
    pit_keep_alive: str = "1m"
    max_pages: int = 20


@dataclass(frozen=True)
class Stream:
    id: str
    method: str
    path: str
    query: dict
    body: object
    paginate: Paginate
    records: str
    record_root: str | None
    cursor: str


@dataclass(frozen=True)
class Manifest:
    id: str
    version: int
    name: str
    category: str
    summary: str
    available: bool
    item_type: str | None
    permissions: str | None
    fields: tuple[ConfigField, ...]
    base_url: str | None
    auth: Auth | None
    http: Http
    every_seconds: int
    lookback_seconds: int
    first_run_seconds: int
    streams: tuple[Stream, ...]
    key: str | None
    version_paths: tuple[str, ...]
    mapping: dict
    # ADR 0010: the tool gateway's limits and guards, and what agents and people may ask the tool.
    limits: LimitSpec | None = None
    actions: dict[str, Action] = field(default_factory=dict)
    # False for a global SaaS service: one connection serves every zone, so it has no edge and the
    # platform always calls it directly.
    edges: bool = True

    def field(self, key: str) -> ConfigField | None:
        return next((f for f in self.fields if f.key == key), None)

    def public(self) -> dict:
        return {
            "kind": self.id,
            "name": self.name,
            "category": self.category,
            "summary": self.summary,
            "available": self.available,
            "item_type": self.item_type,
            "permissions": self.permissions,
            "fields": [f.public() for f in self.fields],
            "every_seconds": self.every_seconds,
            "has_limits": self.limits is not None,
            # Action-only connectors (firewalls) read no alerts and open no items.
            "reads_alerts": bool(self.streams),
            "actions": [a.public() for a in self.actions.values()],
            "edges": self.edges,
        }


def _condition(where: str, data) -> Condition:
    data = _keys(where, data, {"path", "op", "value"}, {"path", "op"})
    if data["op"] not in OPERATORS:
        raise ManifestError(where + ".op")
    return Condition(str(data["path"]), data["op"], data.get("value"))


def _fields(data) -> tuple[ConfigField, ...]:
    result = []
    for key, spec in (data or {}).items():
        where = f"config.{key}"
        spec = _keys(
            where,
            spec,
            {"label", "type", "required", "default", "hint", "placeholder", "pattern", "options"},
            {"label", "type"},
        )
        if spec["type"] not in FIELD_TYPES:
            raise ManifestError(where + ".type")
        options = tuple((str(o["value"]), str(o["label"])) for o in spec.get("options") or [])
        if spec["type"] == "enum" and not options:
            raise ManifestError(where + ".options")
        result.append(
            ConfigField(
                key=key,
                label=str(spec["label"]),
                type=spec["type"],
                required=bool(spec.get("required", True)),
                default=spec.get("default"),
                hint=spec.get("hint"),
                placeholder=spec.get("placeholder"),
                pattern=spec.get("pattern"),
                options=options,
            )
        )
    return tuple(result)


def _auth(data) -> Auth | None:
    if data is None:
        return None
    data = _keys(
        "auth",
        data,
        {
            "type",
            "header",
            "prefix",
            "value",
            "token_path",
            "token_url",
            "client_id",
            "client_secret",
            "grant_type",
            "scope",
            "refresh_skew_seconds",
            "login_body",
            "login_headers",
            "token_field",
            "headers",
        },
        {"type"},
    )
    if data["type"] not in AUTH_TYPES:
        raise ManifestError("auth.type")
    _roots("auth", data, {"config", "secrets"})
    if data["type"] == "api_key_header" and not data.get("value"):
        raise ManifestError("auth.value")
    if data["type"] == "oauth2_client_credentials" and not (
        bool(data.get("token_path")) != bool(data.get("token_url"))
        and data.get("client_id")
        and data.get("client_secret")
    ):
        raise ManifestError("auth.token_path")
    if data["type"] == "login_token" and not (
        bool(data.get("token_path")) != bool(data.get("token_url"))
        and isinstance(data.get("login_body"), dict)
        and data["login_body"]
    ):
        raise ManifestError("auth.login_body")
    for key in ("login_headers", "headers"):
        headers = data.get(key)
        if headers is None:
            continue
        if not isinstance(headers, dict) or any(
            not isinstance(k, str) or not HEADER.fullmatch(k) or k.lower() == "authorization" for k in headers
        ):
            raise ManifestError(f"auth.{key}")
    if not re.fullmatch(r"[A-Za-z0-9_.]{1,64}", str(data.get("token_field", "access_token"))):
        raise ManifestError("auth.token_field")
    if data.get("token_path") and not str(data["token_path"]).startswith("/"):
        raise ManifestError("auth.token_path")
    if data.get("token_url") and not TOKEN_URL.fullmatch(str(data["token_url"])):
        raise ManifestError("auth.token_url")
    if data.get("grant_type") not in (None, "client_credentials"):
        raise ManifestError("auth.grant_type")
    return Auth(**data)


def _http(data) -> Http:
    data = _keys(
        "http",
        data or {},
        {
            "headers",
            "timeout_seconds",
            "retries",
            "rate_limit",
            "success_when",
            "error_code_path",
            "idempotency_header",
        },
    )
    _roots("http", data, {"config"})
    rate = _keys("http.rate_limit", data.get("rate_limit") or {}, {"header", "format"})
    if rate.get("format", "seconds") not in RATE_FORMATS:
        raise ManifestError("http.rate_limit.format")
    timeout, retries = int(data.get("timeout_seconds", 30)), int(data.get("retries", 4))
    if not 1 <= timeout <= 120 or not 0 <= retries <= 6:
        raise ManifestError("http.limits")
    return Http(
        headers=dict(data.get("headers") or {}),
        timeout_seconds=timeout,
        retries=retries,
        rate_limit_header=rate.get("header"),
        rate_limit_format=rate.get("format", "seconds"),
        success_when=_condition("http.success_when", data["success_when"])
        if data.get("success_when")
        else None,
        error_code_path=data.get("error_code_path"),
        idempotency_header=_header("http.idempotency_header", data.get("idempotency_header")),
    )


def _header(where: str, value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not HEADER.fullmatch(value):
        raise ManifestError(where)
    return value


def _paginate(where: str, data) -> Paginate:
    data = _keys(
        where, data or {"type": "none"}, {"type", "token_path", "inject", "pit", "max_pages"}, {"type"}
    )
    kind = data["type"]
    if kind not in PAGINATION_TYPES:
        raise ManifestError(where + ".type")
    inject = _keys(where + ".inject", data.get("inject") or {}, {"in", "name"})
    pit = _keys(where + ".pit", data.get("pit") or {}, {"open", "search", "close", "keep_alive"})
    if kind == "token" and not (data.get("token_path") and inject.get("name")):
        raise ManifestError(where + ".token_path")
    if inject.get("in", "body") not in ("body", "query"):
        raise ManifestError(where + ".inject.in")
    if pit and not (pit.get("open") and pit.get("search") and pit.get("close")):
        raise ManifestError(where + ".pit")
    for path in (pit.get("open"), pit.get("search"), pit.get("close")):
        if path is not None and not str(path).startswith("/"):
            raise ManifestError(where + ".pit")
    max_pages = int(data.get("max_pages", 20))
    if not 1 <= max_pages <= 100:
        raise ManifestError(where + ".max_pages")
    return Paginate(
        type=kind,
        token_path=data.get("token_path"),
        inject_in=inject.get("in", "body"),
        inject_name=inject.get("name"),
        pit_open=pit.get("open"),
        pit_search=pit.get("search"),
        pit_close=pit.get("close"),
        pit_keep_alive=str(pit.get("keep_alive", "1m")),
        max_pages=max_pages,
    )


def _streams(data) -> tuple[Stream, ...]:
    result = []
    for spec in data or []:
        where = f"streams.{spec.get('id', '?') if isinstance(spec, dict) else '?'}"
        spec = _keys(
            where,
            spec,
            {"id", "request", "paginate", "records", "record_root", "cursor"},
            {"id", "request", "records", "cursor"},
        )
        request = _keys(
            where + ".request", spec["request"], {"method", "path", "query", "body"}, {"method", "path"}
        )
        if request["method"] not in METHODS:
            raise ManifestError(where + ".request.method")
        if not str(request["path"]).startswith("/") or "://" in str(request["path"]):
            # Every request stays on the configured host: paths only, never URLs.
            raise ManifestError(where + ".request.path")
        _roots(where + ".request", request, {"config", "window"})
        result.append(
            Stream(
                id=str(spec["id"]),
                method=request["method"],
                path=str(request["path"]),
                query=dict(request.get("query") or {}),
                body=request.get("body"),
                paginate=_paginate(where + ".paginate", spec.get("paginate")),
                records=str(spec["records"]),
                record_root=spec.get("record_root"),
                cursor=str(spec["cursor"]),
            )
        )
    return tuple(result)


def parse_manifest(text: str) -> Manifest:
    data = yaml.safe_load(text)
    data = _keys(
        "manifest",
        data,
        {
            "id",
            "version",
            "name",
            "category",
            "summary",
            "available",
            "item_type",
            "permissions",
            "config",
            "base_url",
            "auth",
            "http",
            "schedule",
            "streams",
            "record",
            "mapping",
            "limits",
            "guards",
            "signals",
            "actions",
            "edges",
        },
        {"id", "version", "name", "category", "summary"},
    )
    if not isinstance(data.get("edges", True), bool):
        raise ManifestError("edges")
    available = bool(data.get("available", True))
    schedule = _keys(
        "schedule", data.get("schedule") or {}, {"every_seconds", "lookback_seconds", "first_run_seconds"}
    )
    record = _keys("record", data.get("record") or {}, {"key", "version"})
    if available:
        # A connector reads alerts (streams), runs actions, or both (ADR 0010: firewalls only act).
        if not data.get("streams") and not data.get("actions"):
            raise ManifestError("streams")
        for key in ("base_url", "auth") + (("record", "mapping") if data.get("streams") else ()):
            if not data.get(key):
                raise ManifestError(key)
        if data.get("streams") and not record.get("key"):
            raise ManifestError("record.key")
        _roots("base_url", data["base_url"], {"config"})
        if data.get("mapping"):
            _roots("mapping", data["mapping"], {"config", "record"})
    every = int(schedule.get("every_seconds", 60))
    lookback = int(schedule.get("lookback_seconds", 300))
    first = int(schedule.get("first_run_seconds", 86400))
    if not 30 <= every <= 3600 or not 0 <= lookback <= 3600 or not 0 < first <= 7 * 86400:
        raise ManifestError("schedule")
    versions = record.get("version") or []
    try:
        limits = (
            parse_limits({k: data.get(k) for k in ("limits", "guards", "signals")})
            if data.get("limits") is not None
            else None
        )
        if data.get("actions") and limits is None:
            # An action always runs through the gateway: no limits, no actions.
            raise ManifestError("actions.limits")
        actions = parse_actions(data.get("actions"), {g.key for g in limits.guards} if limits else set())
    except (LimitsError, ActionError) as error:
        raise ManifestError(error.code.removeprefix("invalid_manifest:")) from error
    fields = _fields(data.get("config"))
    auth = _auth(data.get("auth"))
    if auth is not None and auth.token_url:
        key = auth.token_url[len("${config.") : -1]
        if not any(f.key == key and f.type == "url" for f in fields):
            raise ManifestError("auth.token_url")
    return Manifest(
        id=str(data["id"]),
        version=int(data["version"]),
        name=str(data["name"]),
        category=str(data["category"]),
        summary=str(data["summary"]),
        available=available,
        item_type=data.get("item_type"),
        permissions=data.get("permissions"),
        fields=fields,
        base_url=data.get("base_url"),
        auth=auth,
        http=_http(data.get("http")),
        every_seconds=every,
        lookback_seconds=lookback,
        first_run_seconds=first,
        streams=_streams(data.get("streams")),
        key=record.get("key"),
        version_paths=tuple(versions if isinstance(versions, list) else [versions]),
        mapping=dict(data.get("mapping") or {}),
        limits=limits,
        actions=actions,
        edges=data.get("edges", True),
    )
