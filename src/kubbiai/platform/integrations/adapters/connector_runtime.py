"""The runtime of the declarative connectors (ADR 0009): reads one stream of a manifest.

- Every request goes to the configured base URL plus a path from the manifest; nothing from a response
  (next-page URLs, redirects) can send the credential elsewhere.
- OAuth2 client credentials are cached per source and renewed `refresh_skew_seconds` early; a 401 on
  a data request renews the token once (Airbyte's REFRESH_TOKEN_THEN_RETRY).
- 429/5xx are retried with backoff, honouring the manifest's rate-limit header (the Falcon's
  `X-RateLimit-RetryAfter` is a Unix time) or `Retry-After`, within the read's time budget.
- `success_when` catches errors returned with a 200 (the Falcon's `errors[]`); `error_code_path` also
  names the tool's code in a 4xx/5xx (`http_422:validation_error`).
- `login_token`: a JSON login (user and password) whose answer carries the token (the ITSM Hub's
  integration-app); extra `auth.headers` go on every data request (the Hub's own x-api-key).
- `idempotency_header`: every write carries a UUID, the same through its retries and, for an approved
  call, fixed by the gateway so a call sent again after a 503 is replayed by the tool, not repeated.
- Pages: a token from the response, or Elasticsearch `search_after` inside a point in time that is
  always closed. A read that runs out of pages or time stops; the cursor covers only what was read.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import re
import time
import uuid
from dataclasses import dataclass

import httpx

from kubbiai.platform.integrations.domain.manifest import Condition, Manifest, Stream
from kubbiai.platform.integrations.domain.retry import wait_before
from kubbiai.platform.integrations.domain.template import TemplateError, parse_time, pick, render
from kubbiai.platform.integrations.domain.xmldoc import XmlError, to_dict

PAGE_BYTES = 8_000_000
USER_AGENT = "kubbiai-platform"
# A tool's error code worth showing next to the HTTP status (the ITSM Hub's `validation_error`).
ERROR_CODE = re.compile(r"[A-Za-z0-9_.-]{1,60}")


class SourceError(Exception):
    """Stable code shown on the source's card: auth_failed, unreachable, timeout, http_503…"""

    def __init__(self, code: str, *, status: int | None = None, retry_after: float | None = None):
        super().__init__(code)
        self.code = code
        # For the tool gateway (ADR 0010): the tool's HTTP status and its Retry-After, in seconds.
        self.status, self.retry_after = status, retry_after


@dataclass
class ReadResult:
    records: list[dict]
    cursor: float | None
    pages: int
    complete: bool


def holds(condition: Condition, data) -> bool:
    value = pick(data, condition.path)
    if condition.op == "empty":
        return value in (None, "", [], {})
    if condition.op == "exists":
        return value is not None
    if condition.op == "eq":
        return value == condition.value
    return isinstance(condition.value, list) and value in condition.value


class ConnectorRuntime:
    def __init__(
        self, *, transport=None, verify=True, sleep=asyncio.sleep, clock=time.time, max_connections=10
    ):
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=verify,
            timeout=httpx.Timeout(30),
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(
                max_connections=max_connections, max_keepalive_connections=max(4, max_connections // 2)
            ),
        )
        self.sleep, self.clock = sleep, clock
        self.tokens: dict[int, tuple[str, float]] = {}

    def forget(self, source_id: int):
        self.tokens.pop(source_id, None)

    async def aclose(self):
        await self.http.aclose()

    # Reading -----------------------------------------------------------------------------

    async def read(
        self,
        manifest: Manifest,
        source_id: int,
        config: dict,
        secrets: dict,
        stream: Stream,
        since: float,
        *,
        budget_seconds: float = 45.0,
    ) -> ReadResult:
        deadline = self.clock() + budget_seconds
        context = {"config": config, "window": {"start": since}}
        try:
            base = str(render(manifest.base_url, context, {"config"})).rstrip("/")
            body = render(stream.body, context, {"config", "window"})
            query = render(stream.query, context, {"config", "window"})
            path = render(stream.path, context, {"config", "window"})
            pit_open = (
                render(stream.paginate.pit_open, context, {"config"}) if stream.paginate.pit_open else None
            )
        except TemplateError as error:
            raise SourceError("config_incomplete") from error
        call = _Call(self, manifest, source_id, base, config, secrets, deadline)
        paging = stream.paginate
        pit_id = None
        if pit_open:
            opened = await call("POST", pit_open)
            pit_id = opened.get("id")
            if not isinstance(pit_id, str):
                raise SourceError("invalid_response")
            path = paging.pit_search
        records: list[dict] = []
        cursor: float | None = None
        pages, token, after, complete = 0, None, None, False
        try:
            while True:
                request_body = copy.deepcopy(body) if isinstance(body, dict) else body
                params = dict(query)
                if pit_id is not None:
                    request_body["pit"] = {"id": pit_id, "keep_alive": paging.pit_keep_alive}
                if after is not None:
                    request_body["search_after"] = after
                if token is not None:
                    if paging.inject_in == "query":
                        params[paging.inject_name] = token
                    else:
                        request_body[paging.inject_name] = token
                data = await call(stream.method, path, params=params or None, json_body=request_body)
                page = pick(data, stream.records)
                if page is None:
                    page = []
                if not isinstance(page, list):
                    raise SourceError("invalid_response")
                for hit in page:
                    record = pick(hit, stream.record_root) if stream.record_root else hit
                    if not isinstance(record, dict):
                        continue
                    records.append(record)
                    moment = parse_time(pick(record, stream.cursor))
                    if moment is not None and (cursor is None or moment > cursor):
                        cursor = moment
                pages += 1
                if paging.type == "token":
                    token = pick(data, paging.token_path)
                    more = bool(token) and bool(page)
                elif paging.type == "search_after":
                    pit_id = data.get("pit_id") or pit_id
                    size = request_body.get("size") if isinstance(request_body, dict) else None
                    after = page[-1].get("sort") if page and isinstance(page[-1], dict) else None
                    more = bool(page) and after is not None and (size is None or len(page) >= size)
                else:
                    more = False
                if not more:
                    complete = True
                    break
                if pages >= paging.max_pages or self.clock() >= deadline:
                    break
        finally:
            if pit_id is not None:
                try:
                    await call("DELETE", paging.pit_close, json_body={"id": pit_id}, retries=False)
                except SourceError:
                    pass  # the point in time expires by itself (keep_alive)
        return ReadResult(records, cursor, pages, complete)

    async def request(
        self,
        manifest: Manifest,
        source_id: int,
        config: dict,
        secrets: dict,
        method: str,
        path: str,
        body=None,
        *,
        seconds: float,
        query: dict | None = None,
        format: str = "json",
        idempotency: str | None = None,
    ) -> dict:
        """One action call for the tool gateway (ADR 0010): no retries here, so a 429 or a timeout
        reaches the gateway, which shrinks the tool's ceiling and decides whether to queue it again."""
        deadline = self.clock() + seconds
        try:
            base = str(render(manifest.base_url, {"config": config}, {"config"})).rstrip("/")
        except TemplateError as error:
            raise SourceError("config_incomplete") from error
        call = _Call(
            self,
            manifest,
            source_id,
            base,
            config,
            secrets,
            deadline,
            seconds=seconds,
            idempotency=idempotency,
        )
        return await call(method, path, params=query or None, json_body=body, retries=False, format=format)

    # Auth --------------------------------------------------------------------------------

    async def auth_headers(
        self, manifest: Manifest, source_id: int, base: str, config: dict, secrets: dict, deadline: float
    ) -> dict:
        auth = manifest.auth
        context = {"config": config, "secrets": secrets}
        try:
            if auth.type == "api_key_header":
                value = str(render(auth.value, context, {"config", "secrets"}))
                return {auth.header: f"{auth.prefix} {value}" if auth.prefix else value}
            extra = {k: str(v) for k, v in render(auth.headers or {}, context, {"config", "secrets"}).items()}
            cached = self.tokens.get(source_id)
            if cached and cached[1] - auth.refresh_skew_seconds > self.clock():
                return {"Authorization": "Bearer " + cached[0], **extra}
            if auth.type == "login_token":
                return {
                    "Authorization": "Bearer "
                    + await self._login(auth, source_id, base, context, deadline, manifest),
                    **extra,
                }
            form = {
                "client_id": str(render(auth.client_id, context, {"config", "secrets"})),
                "client_secret": str(render(auth.client_secret, context, {"config", "secrets"})),
            }
            if auth.grant_type:
                form["grant_type"] = auth.grant_type
            if scope := _optional(auth.scope, context):
                form["scope"] = scope
            # The token service may be another host, but only the URL field the admin saved (checked
            # like the base URL); the manifest itself never names a host.
            target = (
                str(render(auth.token_url, context, {"config"})) if auth.token_url else base + auth.token_path
            )
        except TemplateError as error:
            raise SourceError("credential_required") from error
        data = await _send(
            self,
            "POST",
            target,
            deadline,
            manifest.http.timeout_seconds,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
            data=form,
        )
        token = data.get("access_token")
        if not isinstance(token, str) or not token:
            raise SourceError("auth_failed")
        expires = data.get("expires_in")
        lifetime = (
            float(expires) if isinstance(expires, int | float) and not isinstance(expires, bool) else 1799.0
        )
        self.tokens[source_id] = (token, self.clock() + lifetime)
        return {"Authorization": "Bearer " + token, **extra}

    async def _login(self, auth, source_id: int, base: str, context: dict, deadline: float, manifest) -> str:
        """`login_token`: a JSON login (ITSM Hub's integration-app); the token is in `token_field`."""
        try:
            body = render(auth.login_body, context, {"config", "secrets"})
            headers = {
                k: str(v) for k, v in render(auth.login_headers or {}, context, {"config", "secrets"}).items()
            }
            target = (
                str(render(auth.token_url, context, {"config"})) if auth.token_url else base + auth.token_path
            )
        except TemplateError as error:
            raise SourceError("credential_required") from error
        data = await _send(
            self,
            "POST",
            target,
            deadline,
            manifest.http.timeout_seconds,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT, **headers},
            json=body,
        )
        token = pick(data, auth.token_field)
        if not isinstance(token, str) or not token:
            raise SourceError("auth_failed")
        expires = data.get("expires_in")
        lifetime = (
            float(expires) if isinstance(expires, int | float) and not isinstance(expires, bool) else 1799.0
        )
        self.tokens[source_id] = (token, self.clock() + lifetime)
        return token


def _optional(template: str | None, context: dict) -> str | None:
    """An optional config field in a template: empty or not filled means "not sent"."""
    if not template:
        return None
    try:
        value = str(render(template, context, {"config", "secrets"})).strip()
    except TemplateError:
        return None
    return value or None


class _Call:
    """One data request with the source's auth, retries and checks."""

    def __init__(
        self,
        runtime: ConnectorRuntime,
        manifest: Manifest,
        source_id: int,
        base: str,
        config: dict,
        secrets: dict,
        deadline: float,
        *,
        seconds: float | None = None,
        idempotency: str | None = None,
    ):
        self.runtime, self.manifest, self.source_id = runtime, manifest, source_id
        self.base, self.config, self.secrets, self.deadline = base, config, secrets, deadline
        self.seconds = seconds if seconds is not None else manifest.http.timeout_seconds
        try:
            self.headers = {
                k: str(v) for k, v in render(manifest.http.headers, {"config": config}, {"config"}).items()
            }
        except TemplateError as error:
            raise SourceError("config_incomplete") from error
        # One key per request: the same through this call's retries (and, for an approved write, the
        # one the gateway fixed for that call), a new one for a new request.
        self.idempotency = idempotency or str(uuid.uuid4())

    async def __call__(
        self, method: str, path: str, *, params=None, json_body=None, retries=True, format: str = "json"
    ) -> dict:
        http = self.manifest.http
        attempt, renewed = 0, False
        while True:
            auth = await self.runtime.auth_headers(
                self.manifest, self.source_id, self.base, self.config, self.secrets, self.deadline
            )
            headers = {"Accept": "application/json", "User-Agent": USER_AGENT, **self.headers, **auth}
            if http.idempotency_header and method.upper() not in ("GET", "HEAD"):
                headers[http.idempotency_header] = self.idempotency
            try:
                status, response_headers, data = await _exchange(
                    self.runtime,
                    method,
                    self.base + path,
                    self.deadline,
                    self.seconds,
                    headers=headers,
                    params=params,
                    json_body=json_body,
                    format=format,
                )
            except SourceError as error:
                if error.code not in ("timeout", "unreachable") or not retries:
                    raise
                status, response_headers, data = 504, {}, None
            if (
                status == 401
                and self.manifest.auth.type in ("oauth2_client_credentials", "login_token")
                and not renewed
            ):
                self.runtime.forget(self.source_id)
                renewed = True
                continue
            if status == 401:
                raise SourceError("auth_failed")
            if status == 403:
                # Valid credentials without the privilege the call needs (e.g. Elasticsearch checks a
                # point in time's search against the alias's backing indices).
                raise SourceError("permission_denied")
            if status >= 400:
                wait = None
                if retries and attempt < http.retries:
                    wait = wait_before(
                        attempt,
                        status,
                        self._retry_after(response_headers),
                        self.runtime.clock(),
                        self.deadline,
                    )
                if wait is None:
                    retry_after = self._retry_after(response_headers)
                    try:
                        seconds = float(retry_after) if retry_after is not None else None
                    except ValueError:
                        seconds = None
                    why = self._why(data, status)
                    raise SourceError(
                        "timeout" if status == 504 and data is None else f"http_{status}{why}",
                        status=status,
                        retry_after=seconds,
                    )
                await self.runtime.sleep(wait)
                attempt += 1
                continue
            if isinstance(data, list):
                data = {"items": data}
            if not isinstance(data, dict):
                raise SourceError("invalid_response")
            if http.success_when is not None and not holds(http.success_when, data):
                code = pick(data, http.error_code_path) if http.error_code_path else None
                raise SourceError(
                    f"source_error_{code}"
                    if isinstance(code, int | str) and str(code).isalnum()
                    else "source_error"
                )
            return data

    def _why(self, data, status: int) -> str:
        """The tool's own error code next to the status (`http_422:validation_error`), when the manifest
        says where it is; only a short token, never the tool's message."""
        path = self.manifest.http.error_code_path
        code = pick(data, path) if path and isinstance(data, dict) else None
        if isinstance(code, bool) or not isinstance(code, int | str) or str(code) == str(status):
            return ""
        return ":" + str(code) if ERROR_CODE.fullmatch(str(code)) else ""

    def _retry_after(self, headers) -> str | None:
        http = self.manifest.http
        if http.rate_limit_header and headers.get(http.rate_limit_header.lower()):
            value = headers[http.rate_limit_header.lower()]
            if http.rate_limit_format == "unix_seconds":
                try:
                    return str(max(0, math.ceil(float(value) - self.runtime.clock())))
                except ValueError:
                    return None
            return value
        return headers.get("retry-after")


async def _exchange(
    runtime: ConnectorRuntime,
    method,
    url,
    deadline,
    seconds,
    *,
    headers,
    params=None,
    json_body=None,
    format: str = "json",
):
    """(status, lowercase headers, parsed JSON or None); size-bounded; network errors become codes."""
    remaining = max(1.0, min(float(seconds), deadline - runtime.clock()))
    content = json.dumps(json_body).encode() if json_body is not None else None
    if content is not None:
        headers = {**headers, "Content-Type": "application/json"}
    try:
        async with runtime.http.stream(
            method, url, headers=headers, params=params, content=content, timeout=httpx.Timeout(remaining)
        ) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > PAGE_BYTES:
                    raise SourceError("response_too_large")
            response_headers = {k.lower(): v for k, v in response.headers.items()}
            status = response.status_code
    except httpx.TimeoutException:
        raise SourceError("timeout") from None
    except httpx.HTTPError:
        raise SourceError("unreachable") from None
    data = None
    if body:
        try:
            data = to_dict(bytes(body)) if format == "xml" else json.loads(body)
        except (ValueError, XmlError):
            data = None
    return status, response_headers, data


async def _send(runtime: ConnectorRuntime, method, url, deadline, seconds, *, headers, data=None, json=None):
    """The token request (form body, or JSON for a `login_token`)."""
    remaining = max(1.0, min(float(seconds), deadline - runtime.clock()))
    try:
        response = await runtime.http.request(
            method, url, headers=headers, data=data, json=json, timeout=httpx.Timeout(remaining)
        )
    except httpx.TimeoutException:
        raise SourceError("timeout") from None
    except httpx.HTTPError:
        raise SourceError("unreachable") from None
    if response.status_code in (400, 401, 403):
        raise SourceError("auth_failed")
    if response.status_code >= 300:
        raise SourceError(f"http_{response.status_code}")
    try:
        parsed = response.json()
    except ValueError:
        raise SourceError("invalid_response") from None
    return parsed if isinstance(parsed, dict) else {}
