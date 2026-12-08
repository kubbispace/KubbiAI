"""Tool actions declared in the manifest (ADR 0010): what agents and people may ask a tool.

Each action declares typed parameters and the request; the gateway, not the caller, fills what
protects the tool:
- the time window is two declared parameters checked against a guard (no query without a range, no
  "all time"), as Splunk's admission rules and Loki's `max_query_length` do;
- the timeout comes from a guard and is written into the request (the caller cannot override it:
  the old `elk.search` let the query replace it);
- sizes are capped by a guard; strings that reach the path must match a declared pattern;
- the result keeps only the declared paths and says when the tool answered partially
  (Elasticsearch returns 200 with `_shards.failed > 0` when some shards rejected the search).
Optional parameters that were not given drop their key from the request instead of failing.
- A `write` action changes the tool: it waits for a person's approval and holds the device's only
  write slot (PAN-OS has one commit queue per device; FortiGate edits are read-modify-write).
- `then` follows a job the tool started (a PAN-OS commit returns a job id, polled until `FIN`).
- `cache` keeps answers about a window that is already in the past (Loki's results cache rule:
  never the last minutes, which are still arriving).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field

from kubbiai.platform.integrations.domain.template import TOKEN, parse_time, pick, render
from kubbiai.platform.shared.domain.errors import Invalid

PARAM_TYPES = ("string", "integer", "time", "object", "list")
FORMATS = ("json", "xml")
OPERATORS = ("eq", "gt", "exists", "ne")
MAX_PARAM_BYTES = 20_000
FUTURE_SLACK = 300


class ActionError(ValueError):
    def __init__(self, where: str):
        super().__init__(f"invalid_manifest:{where}")
        self.code = f"invalid_manifest:{where}"


@dataclass(frozen=True)
class Param:
    key: str
    type: str
    required: bool
    default: object = None
    pattern: str | None = None
    min: int | None = None
    max: int | None = None
    # The guard that caps an integer (e.g. results per call).
    max_guard: str | None = None
    hint: str | None = None


@dataclass(frozen=True)
class Window:
    start: str
    end: str
    guard: str
    unit_seconds: int = 86400


@dataclass(frozen=True)
class Check:
    path: str
    op: str
    value: object = None


@dataclass(frozen=True)
class Poll:
    """A follow-up request repeated until a condition holds (a job the first request started)."""

    save: tuple[tuple[str, str], ...]
    method: str
    path: str
    query: dict
    until: Check
    every_seconds: float
    max_seconds: float


@dataclass(frozen=True)
class Fanout:
    """How the answers of several edges become one (ADR 0011), like a cross-cluster search."""

    hits: str
    total: str
    sort: str | None
    order: str = "desc"


@dataclass(frozen=True)
class Cache:
    fresh_seconds: int
    ttl_seconds: int
    align_seconds: int


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    params: tuple[Param, ...]
    window: Window | None
    timeout_guard: str | None
    method: str
    path: str
    body: object
    keep: tuple[str, ...]
    partial_when: tuple[tuple[str, str, object], ...]
    query: dict = field(default_factory=dict)
    format: str = "json"
    write: bool = False
    description: str | None = None
    success_when: Check | None = None
    error_path: str | None = None
    then: Poll | None = None
    cache: Cache | None = None
    fanout: Fanout | None = None

    def public(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "write": self.write,
            "fanout": self.fanout is not None,
            "params": [
                {"key": p.key, "type": p.type, "required": p.required, "hint": p.hint} for p in self.params
            ],
        }


def _keys(where: str, data, allowed: set, required: set = frozenset()) -> dict:
    if not isinstance(data, dict):
        raise ActionError(where)
    unknown = set(data) - allowed
    if unknown:
        raise ActionError(f"{where}.{sorted(unknown)[0]}")
    if set(required) - set(data):
        raise ActionError(f"{where}.{sorted(set(required) - set(data))[0]}")
    return data


def _param(where: str, key: str, spec) -> Param:
    spec = _keys(
        where, spec, {"type", "required", "default", "pattern", "min", "max", "max_guard", "hint"}, {"type"}
    )
    if spec["type"] not in PARAM_TYPES:
        raise ActionError(where + ".type")
    if spec.get("pattern") is not None:
        re.compile(spec["pattern"])
    return Param(
        key=key,
        type=spec["type"],
        required=bool(spec.get("required", spec.get("default") is None)),
        default=spec.get("default"),
        pattern=spec.get("pattern"),
        min=spec.get("min"),
        max=spec.get("max"),
        max_guard=spec.get("max_guard"),
        hint=spec.get("hint"),
    )


def _check(where: str, data) -> Check:
    data = _keys(where, data, {"path", "op", "value"}, {"path", "op"})
    if data["op"] not in OPERATORS:
        raise ActionError(where + ".op")
    return Check(str(data["path"]), data["op"], data.get("value"))


def holds(check: Check, data) -> bool:
    value = pick(data, check.path)
    if check.op == "exists":
        return value is not None
    if check.op == "eq":
        return value == check.value
    if check.op == "ne":
        return value != check.value
    return isinstance(value, int | float) and not isinstance(value, bool) and value > (check.value or 0)


def _path_params(where: str, path: str, params: tuple[Param, ...]):
    # A parameter that reaches the path must be a pattern-checked string: it cannot add a segment.
    if not path.startswith("/") or "://" in path:
        raise ActionError(where)
    for match in TOKEN.finditer(path):
        if match[1] == "params":
            param = next((p for p in params if p.key == match[2][1:]), None)
            if param is None or param.type != "string" or not param.pattern or "/" in param.pattern:
                raise ActionError(where)


def _poll(where: str, data, params: tuple[Param, ...]) -> Poll:
    data = _keys(
        where, data, {"save", "request", "until", "every_seconds", "max_seconds"}, {"request", "until"}
    )
    request = _keys(where + ".request", data["request"], {"method", "path", "query"}, {"method", "path"})
    if request["method"] != "GET":
        raise ActionError(where + ".request.method")
    _path_params(where + ".request.path", str(request["path"]), params)
    save = data.get("save") or {}
    if not isinstance(save, dict):
        raise ActionError(where + ".save")
    every, most = float(data.get("every_seconds", 2)), float(data.get("max_seconds", 120))
    if not 0.2 <= every <= 30 or not 1 <= most <= 900:
        raise ActionError(where + ".limits")
    return Poll(
        save=tuple((str(k), str(v)) for k, v in save.items()),
        method="GET",
        path=str(request["path"]),
        query=dict(request.get("query") or {}),
        until=_check(where + ".until", data["until"]),
        every_seconds=every,
        max_seconds=most,
    )


def _fanout(where: str, data, write: bool) -> Fanout | None:
    if not data:
        return None
    data = _keys(where, data, {"hits", "total", "sort", "order"}, {"hits", "total"})
    if write or data.get("order", "desc") not in ("asc", "desc"):
        # Only reads go to several edges at once: a change targets one device.
        raise ActionError(where)
    return Fanout(str(data["hits"]), str(data["total"]), data.get("sort"), data.get("order", "desc"))


def merge(action: Action, answers: dict[str, dict], size: int) -> dict:
    """The edges' answers as one: hits tagged with their edge, newest first, cut at `size`; totals
    added up; aggregations kept per edge (adding them up would be wrong for most of them)."""
    fan = action.fanout
    hits: list[dict] = []
    total, exact = 0, True
    aggregations = {}
    for edge, answer in answers.items():
        result = answer.get("result") or {}
        hits.extend({**hit, "_edge": edge} for hit in pick(result, fan.hits) or [] if isinstance(hit, dict))
        count = pick(result, fan.total)
        if isinstance(count, int | float) and not isinstance(count, bool):
            total += int(count)
        relation = pick(result, fan.total.rsplit(".", 1)[0] + ".relation") if "." in fan.total else None
        exact = exact and relation in (None, "eq")
        if result.get("aggregations") is not None:
            aggregations[edge] = result["aggregations"]
    if fan.sort:
        present = [h for h in hits if pick(h, fan.sort) is not None]
        absent = [h for h in hits if pick(h, fan.sort) is None]
        present.sort(key=lambda h: str(pick(h, fan.sort)), reverse=fan.order == "desc")
        hits = present + absent
    # The same flat keys a single call answers with (the action's `keep`): one shape for both.
    merged = {
        fan.hits: hits[:size],
        fan.total.rsplit(".", 1)[0]: {"value": total, "relation": "eq" if exact else "gte"},
    }
    if aggregations:
        merged["aggregations_by_edge"] = aggregations
    return merged


ACTION_KEYS = {
    "label",
    "description",
    "write",
    "params",
    "window",
    "timeout_guard",
    "request",
    "result",
    "success_when",
    "error_path",
    "then",
    "cache",
    "fanout",
}


def parse_actions(
    data, guards: set[str], methods=("GET", "POST", "PUT", "PATCH", "DELETE")
) -> dict[str, Action]:
    result: dict[str, Action] = {}
    for action_id, spec in (data or {}).items():
        where = f"actions.{action_id}"
        spec = _keys(where, spec, ACTION_KEYS, {"label", "request"})
        params = tuple(_param(f"{where}.params.{k}", k, v) for k, v in (spec.get("params") or {}).items())
        names = {p.key for p in params}
        window = None
        if spec.get("window"):
            w = _keys(where + ".window", spec["window"], {"start", "end", "guard"}, {"start", "end", "guard"})
            if w["start"] not in names or w["end"] not in names or w["guard"] not in guards:
                raise ActionError(where + ".window")
            window = Window(w["start"], w["end"], w["guard"])
        if spec.get("timeout_guard") is not None and spec["timeout_guard"] not in guards:
            raise ActionError(where + ".timeout_guard")
        for p in params:
            if p.max_guard is not None and p.max_guard not in guards:
                raise ActionError(f"{where}.params.{p.key}.max_guard")
        request = _keys(
            where + ".request",
            spec["request"],
            {"method", "path", "body", "query", "format"},
            {"method", "path"},
        )
        if request["method"] not in methods:
            raise ActionError(where + ".request.method")
        path = str(request["path"])
        _path_params(where + ".request.path", path, params)
        if request.get("format", "json") not in FORMATS:
            raise ActionError(where + ".request.format")
        write = bool(spec.get("write", False))
        if not write and request["method"] in ("PUT", "PATCH", "DELETE"):
            # PUT, PATCH and DELETE change the tool: only a declared write may use them.
            raise ActionError(where + ".write")
        cache = None
        if spec.get("cache"):
            c = _keys(where + ".cache", spec["cache"], {"fresh_seconds", "ttl_seconds", "align_seconds"})
            cache = Cache(
                int(c.get("fresh_seconds", 600)),
                int(c.get("ttl_seconds", 3600)),
                int(c.get("align_seconds", 60)),
            )
            if (
                write
                or window is None
                or not (0 < cache.align_seconds <= cache.fresh_seconds <= cache.ttl_seconds)
            ):
                # Only reads about a closed window are cacheable.
                raise ActionError(where + ".cache")
        result_spec = _keys(where + ".result", spec.get("result") or {}, {"keep", "partial_when"})
        partial = []
        for item in result_spec.get("partial_when") or []:
            item = _keys(where + ".result.partial_when", item, {"path", "op", "value"}, {"path", "op"})
            if item["op"] not in ("eq", "gt"):
                raise ActionError(where + ".result.partial_when")
            partial.append((str(item["path"]), item["op"], item.get("value")))
        result[str(action_id)] = Action(
            id=str(action_id),
            label=str(spec["label"]),
            params=params,
            window=window,
            timeout_guard=spec.get("timeout_guard"),
            method=request["method"],
            path=path,
            body=request.get("body"),
            keep=tuple(str(k) for k in result_spec.get("keep") or []),
            partial_when=tuple(partial),
            query=dict(request.get("query") or {}),
            format=request.get("format", "json"),
            write=write,
            description=spec.get("description"),
            success_when=_check(where + ".success_when", spec["success_when"])
            if spec.get("success_when")
            else None,
            error_path=spec.get("error_path"),
            then=_poll(where + ".then", spec["then"], params) if spec.get("then") else None,
            cache=cache,
            fanout=_fanout(where + ".fanout", spec.get("fanout"), write),
        )
    return result


def idempotency_key(seed: str) -> str:
    """A UUID v4-shaped key fixed by `seed` (the approved call): sending the same change again after a
    503 or a lost answer reuses it, so a tool that honours Idempotency-Key replays instead of repeating
    (deterministic UUIDv5 key across retries for idempotent writes)."""
    raw = bytearray(hashlib.sha256(seed.encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(raw)))


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def prepare(action: Action, given: dict, guards: dict[str, int], now: float) -> dict:
    """The caller's parameters, checked and completed; errors say what to narrow."""
    unknown = set(given) - {p.key for p in action.params}
    if unknown:
        raise Invalid(f"unknown_param:{sorted(unknown)[0]}")
    values: dict = {}
    for p in action.params:
        value = given.get(p.key, p.default)
        if value is None:
            if p.required and not (action.window and p.key == action.window.end):
                raise Invalid(f"param_required:{p.key}")
            continue
        if p.type == "string":
            if not isinstance(value, str) or (p.pattern and not re.fullmatch(p.pattern, value)):
                raise Invalid(f"invalid_param:{p.key}")
        elif p.type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise Invalid(f"invalid_param:{p.key}")
            if (p.min is not None and value < p.min) or (p.max is not None and value > p.max):
                raise Invalid(f"invalid_param:{p.key}")
            if p.max_guard is not None:
                value = min(value, guards[p.max_guard])
        elif p.type == "time":
            moment = parse_time(value)
            if moment is None:
                raise Invalid(f"invalid_param:{p.key}")
            value = moment
        elif p.type == "object":
            if not isinstance(value, dict) or _size(value) > MAX_PARAM_BYTES:
                raise Invalid(f"invalid_param:{p.key}")
        elif p.type == "list":
            if not isinstance(value, list) or _size(value) > MAX_PARAM_BYTES:
                raise Invalid(f"invalid_param:{p.key}")
        values[p.key] = value
    if action.window is not None:
        start = values.get(action.window.start)
        end = values.get(action.window.end, now)
        limit = guards[action.window.guard] * action.window.unit_seconds
        if start is None:
            raise Invalid(f"param_required:{action.window.start}")
        if end > now + FUTURE_SLACK or start >= end:
            raise Invalid("invalid_window")
        if end - start > limit:
            raise Invalid(f"window_too_long:{guards[action.window.guard]}")
        values[action.window.end] = end
    return values


def _drop_missing(value, params: dict):
    """Removes keys (and list items) whose whole value is an optional parameter that was not given."""
    if isinstance(value, dict):
        kept = {}
        for key, item in value.items():
            if isinstance(item, str):
                whole = TOKEN.fullmatch(item)
                if whole and whole[1] == "params" and whole[2][1:] not in params:
                    continue
            kept[key] = _drop_missing(item, params)
        return kept
    if isinstance(value, list):
        kept = []
        for item in value:
            if isinstance(item, str):
                whole = TOKEN.fullmatch(item)
                if whole and whole[1] == "params" and whole[2][1:] not in params:
                    continue
            kept.append(_drop_missing(item, params))
        return kept
    return value


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    query: dict
    body: object
    format: str


ROOTS = {"params", "guards", "config"}


def request(action: Action, params: dict, guards: dict[str, int], config: dict) -> Request:
    """The request with the caller's parameters and the gateway's guards."""
    context = {"params": params, "guards": guards, "config": config}
    path = str(render(action.path, context, ROOTS))
    query = {k: str(v) for k, v in render(_drop_missing(action.query, params), context, ROOTS).items()}
    body = render(_drop_missing(action.body, params), context, ROOTS) if action.body is not None else None
    return Request(action.method, path, query, body, action.format)


def follow_up(
    action: Action, params: dict, guards: dict[str, int], config: dict, first: dict
) -> Request | None:
    """The polling request of `then`, or None when the first answer started no job (nothing to commit)."""
    poll = action.then
    saved = {}
    for name, path in poll.save:
        value = pick(first, path)
        if value is None:
            return None
        saved[name] = value
    context = {"params": params, "guards": guards, "config": config, "saved": saved}
    roots = ROOTS | {"saved"}
    path = str(render(poll.path, context, roots))
    query = {k: str(v) for k, v in render(poll.query, context, roots).items()}
    return Request(poll.method, path, query, None, action.format)


def failed(action: Action, data) -> str | None:
    """The tool's own error inside a 2xx answer (PAN-OS answers `status="error"` with 200)."""
    if action.success_when is None or holds(action.success_when, data):
        return None
    detail = pick(data, action.error_path) if action.error_path else None
    if isinstance(detail, dict | list):
        detail = json.dumps(detail, ensure_ascii=False)
    return str(detail)[:200] if detail is not None else "tool_reported_error"


def cache_key(action: Action, source_id: int, params: dict, now: float) -> str | None:
    """A key for answers about a window already closed; None when the window still receives data."""
    if action.cache is None or action.window is None:
        return None
    end = params.get(action.window.end)
    if end is None or end > now - action.cache.fresh_seconds:
        return None
    align = action.cache.align_seconds
    aligned = dict(params)
    for key in (action.window.start, action.window.end):
        aligned[key] = int(aligned[key] // align) * align
    return json.dumps([source_id, action.id, aligned], sort_keys=True, ensure_ascii=False, default=str)


def timeout_seconds(action: Action, guards: dict[str, int], default: int) -> int:
    return guards[action.timeout_guard] if action.timeout_guard else default


def shape(action: Action, data: dict) -> tuple[dict, bool]:
    """The declared parts of the answer, and whether the tool answered only partially."""
    partial = False
    for path, op, expected in action.partial_when:
        value = pick(data, path)
        if op == "eq" and value == expected:
            partial = True
        elif (
            op == "gt"
            and isinstance(value, int | float)
            and not isinstance(value, bool)
            and value > (expected or 0)
        ):
            partial = True
    if not action.keep:
        return data, partial
    kept: dict = {}
    for path in action.keep:
        value = pick(data, path)
        if value is not None:
            kept[path] = value
    return kept, partial
