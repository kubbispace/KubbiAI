"""Synthetic logs of the demo's Elasticsearch (one event every 30 s per edge) and the part of the
search API the dashboards use (ADR 0012): Query DSL filters and bucket/metric aggregations.

The density never changes (a 15-minute window has 30 events), but what each event is varies with
the edge and the hour, as real traffic does: failed logons peak in office hours and on ZONE3, a few
noisy sources stand out. Aggregations count every event of the window; a long window is sampled and
each sampled event weighs for the ones skipped, so a 30-day histogram stays fast.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

EVERY_SECONDS = 30
ACTIONS = ("logon", "logon-failed", "process-start", "network-connection", "dns-query")
HOT_SOURCES = ("185.220.101.34", "45.155.205.3", "10.20.14.7", "193.32.162.11", "162.247.74.200")
USERS = ("svc-backup", "administrator", "svc-deploy", "root", "carla.nunes", "joao.prado", "svc-monitor")
# How much more failed logons each edge sees (ZONE3 is the noisy one in the demo).
EDGE_NOISE = {
    "zone-2": 0.6,
    "zone-3": 2.2,
    "zone-4": 0.9,
    "zone-5": 0.4,
    "zone-6": 0.7,
    "zone-7": 1.5,
    "zone-8": 0.3,
}
MAX_SCAN = 25_000


class QueryError(ValueError):
    pass


def _mix(n: int, salt: int) -> float:
    """A stable pseudo-random number in [0, 1) for slot n."""
    x = (n * 2654435761 + salt * 40503) & 0xFFFFFFFF
    x ^= x >> 15
    x = (x * 2246822519) & 0xFFFFFFFF
    x ^= x >> 13
    return x / 0x100000000


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def event(n: int, at: float, site: str, salt: int, host: str) -> dict:
    """The event of slot n, at `at`."""
    hour = (int(at) // 3600 - 3) % 24  # Brasília time: busier from 8 h to 19 h
    busy = 8 <= hour <= 19
    roll = _mix(n, salt)
    failed = 0.05 * EDGE_NOISE.get(site, 1.0) * (1.8 if busy else 0.7)
    if roll < failed:
        action = "logon-failed"
    elif roll < failed + 0.12:
        action = "logon"
    elif roll < failed + 0.30:
        action = "process-start"
    elif roll < failed + 0.68:
        action = "network-connection"
    else:
        action = "dns-query"
    pick = _mix(n, salt + 7)
    source = (
        HOT_SOURCES[int(pick * 50) % len(HOT_SOURCES)]
        if pick < (0.45 if action == "logon-failed" else 0.12)
        else f"10.20.{n % 250}.{10 + n % 200}"
    )
    doc = {
        "@timestamp": iso(at),
        "host.name": host,
        "event.action": action,
        "event.outcome": "failure" if action == "logon-failed" else "success",
        "source.ip": source,
        "message": f"Evento sintético {action} em {host}.",
    }
    if action.startswith("logon"):
        doc["user.name"] = USERS[
            int(_mix(n, salt + 3) * len(USERS) * (0.5 if action == "logon-failed" else 1))
        ]
    return doc


# Query DSL (the subset the demo answers) ---------------------------------------------------------


def _value(spec):
    return spec.get("value", spec.get("query")) if isinstance(spec, dict) else spec


def _field_clause(clause: dict) -> tuple[str, object]:
    if not isinstance(clause, dict) or len(clause) != 1:
        raise QueryError("malformed query clause")
    return next(iter(clause.items()))


def matches(doc: dict, clause) -> bool:
    if clause in (None, {}):
        return True
    if isinstance(clause, list):
        return all(matches(doc, c) for c in clause)
    if not isinstance(clause, dict) or len(clause) != 1:
        raise QueryError("malformed query clause")
    kind, body = next(iter(clause.items()))
    if kind == "match_all":
        return True
    if kind == "bool":
        must = (body.get("must") or []) + (body.get("filter") or [])
        must = must if isinstance(must, list) else [must]
        should = body.get("should") or []
        should = should if isinstance(should, list) else [should]
        must_not = body.get("must_not") or []
        must_not = must_not if isinstance(must_not, list) else [must_not]
        return (
            all(matches(doc, c) for c in must)
            and (not should or any(matches(doc, c) for c in should))
            and not any(matches(doc, c) for c in must_not)
        )
    if kind == "term":
        field, spec = _field_clause(body)
        return doc.get(field) == _value(spec)
    if kind == "terms":
        field, values = _field_clause(body)
        return isinstance(values, list) and doc.get(field) in values
    if kind in ("match", "match_phrase"):
        field, spec = _field_clause(body)
        return str(_value(spec)).lower() in str(doc.get(field, "")).lower()
    if kind == "prefix":
        field, spec = _field_clause(body)
        return str(doc.get(field, "")).startswith(str(_value(spec)))
    if kind == "exists":
        return body.get("field") in doc
    if kind == "range":
        field, spec = _field_clause(body)
        if field == "@timestamp":
            return True  # the window is applied by the caller
        value = doc.get(field)
        try:
            return all(
                {"gt": value > b, "gte": value >= b, "lt": value < b, "lte": value <= b}.get(op, True)
                for op, b in spec.items()
            )
        except TypeError:
            return False
    if kind == "query_string":
        return _query_string(doc, str(body.get("query", "")))
    raise QueryError(f"unknown query [{kind}]")


def _query_string(doc: dict, text: str) -> bool:
    """`field:value AND field:"value"`, `NOT field:value` and bare words (the message)."""
    for part in re.split(r"\s+AND\s+", text.strip()):
        negate = part.startswith("NOT ")
        part = part[4:] if negate else part
        if not part or part == "*":
            continue
        if ":" in part:
            field, value = part.split(":", 1)
            hit = str(doc.get(field.strip(), "")).lower() == value.strip().strip('"').lower()
        else:
            hit = part.strip('"').lower() in str(doc.get("message", "")).lower()
        if hit == negate:
            return False
    return True


# Aggregations --------------------------------------------------------------------------------

INTERVALS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _interval(spec: dict) -> int:
    text = spec.get("fixed_interval") or spec.get("interval") or spec.get("calendar_interval") or "1h"
    named = {"minute": "1m", "hour": "1h", "day": "1d", "week": "7d"}
    text = named.get(str(text), str(text))
    found = re.fullmatch(r"(\d+)([smhd])", text)
    if not found:
        raise QueryError(f"invalid interval [{text}]")
    return max(60, int(found.group(1)) * INTERVALS[found.group(2)])


def _epoch_of(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def aggregate(docs: list[tuple[dict, float]], aggs: dict) -> dict:
    """`docs`: (document, weight) pairs; the answer has Elasticsearch's shape."""
    if not isinstance(aggs, dict):
        raise QueryError("aggs must be an object")
    out = {}
    for name, spec in aggs.items():
        if not isinstance(spec, dict):
            raise QueryError(f"malformed aggregation [{name}]")
        sub = spec.get("aggs") or spec.get("aggregations")
        kinds = [k for k in spec if k not in ("aggs", "aggregations", "meta")]
        if len(kinds) != 1:
            raise QueryError(f"aggregation [{name}] needs one type")
        kind, body = kinds[0], spec[kinds[0]]
        field = body.get("field") if isinstance(body, dict) else None
        if kind == "terms":
            groups: dict = {}
            for doc, weight in docs:
                if field in doc:
                    groups.setdefault(doc[field], []).append((doc, weight))
            ordered = sorted(groups.items(), key=lambda kv: (-sum(w for _, w in kv[1]), str(kv[0])))
            size = int(body.get("size", 10))
            buckets = []
            for key, members in ordered[:size]:
                bucket = {"key": key, "doc_count": round(sum(w for _, w in members))}
                if sub:
                    bucket.update(aggregate(members, sub))
                buckets.append(bucket)
            rest = sum(sum(w for _, w in m) for _, m in ordered[size:])
            out[name] = {
                "doc_count_error_upper_bound": 0,
                "sum_other_doc_count": round(rest),
                "buckets": buckets,
            }
        elif kind == "date_histogram":
            step = _interval(body)
            groups = {}
            for doc, weight in docs:
                at = _epoch_of(doc[field or "@timestamp"])
                groups.setdefault(int(at // step) * step, []).append((doc, weight))
            buckets = []
            for start in sorted(groups):
                bucket = {
                    "key_as_string": iso(start),
                    "key": start * 1000,
                    "doc_count": round(sum(w for _, w in groups[start])),
                }
                if sub:
                    bucket.update(aggregate(groups[start], sub))
                buckets.append(bucket)
            out[name] = {"buckets": buckets}
        elif kind == "cardinality":
            out[name] = {"value": len({doc.get(field) for doc, _ in docs if field in doc})}
        elif kind == "value_count":
            out[name] = {"value": round(sum(w for doc, w in docs if field in doc))}
        elif kind == "filter":
            chosen = [(doc, w) for doc, w in docs if matches(doc, body)]
            out[name] = {
                "doc_count": round(sum(w for _, w in chosen)),
                **(aggregate(chosen, sub) if sub else {}),
            }
        else:
            raise QueryError(f"unknown aggregation type [{kind}]")
    return out


def search(
    window: tuple[float, float], body: dict, *, offset: int, make, max_days: int = 90
) -> tuple[int, list[dict], dict | None]:
    """Total, newest hits (`size`, at most 100) and aggregations for one edge's logs.

    `make(n, at)` builds the document of slot n at time `at`."""
    start, end = window
    start = max(start, end - 86400 * max_days)
    first = int(end // EVERY_SECONDS) * EVERY_SECONDS - offset
    slots = max(0, int((end - start) // EVERY_SECONDS))
    user_query = [
        c for c in (((body.get("query") or {}).get("bool") or {}).get("filter") or []) if "range" not in c
    ]
    size = min(int(body.get("size") or 10), 100)
    aggs = body.get("aggs") or body.get("aggregations")
    if not user_query and not aggs:
        hits = [
            make(int((first - i * EVERY_SECONDS) // EVERY_SECONDS), first - i * EVERY_SECONDS)
            for i in range(min(size, slots))
        ]
        return slots, hits, None
    stride = max(1, -(-slots // MAX_SCAN))
    total, hits, kept = 0.0, [], []
    for i in range(0, slots, stride):
        at = first - i * EVERY_SECONDS
        doc = make(int(at // EVERY_SECONDS), at)
        if not matches(doc["_source"], user_query):
            continue
        total += stride
        if len(hits) < size and stride == 1:
            hits.append(doc)
        if aggs:
            kept.append((doc["_source"], float(stride)))
    if stride > 1:
        # Sampled: the newest hits come from a direct scan of the window's end.
        for i in range(min(slots, MAX_SCAN)):
            if len(hits) >= size:
                break
            at = first - i * EVERY_SECONDS
            doc = make(int(at // EVERY_SECONDS), at)
            if matches(doc["_source"], user_query):
                hits.append(doc)
    return round(total), hits, (aggregate(kept, aggs) if aggs else None)
