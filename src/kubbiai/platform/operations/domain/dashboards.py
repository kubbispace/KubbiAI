"""Saved dashboards (ADR 0012): the definition the AI writes, who may see or change it, and how a
query's answer becomes a block's numbers.

A dashboard is a definition, never data: filters, named queries (a tool gateway action with its
parameters, on edges or on one connection) and blocks the platform draws with its own charts. No
script written by a model runs on the page. Pure: no I/O.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import datetime

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Invalid

TEMPORARY_SECONDS = 7 * 86400
SNAPSHOT_SECONDS = 90 * 86400
TRASH_SECONDS = 30 * 86400
# Results are never kept: an answer is reused for at most this long, per permission scope.
CACHE_SECONDS = 300
CACHE_BYTES = 1_000_000
MAX_SPEC_BYTES = 64_000
MAX_QUERIES, MAX_BLOCKS, MAX_FILTERS = 12, 24, 6
BLOCK_TYPES = ("numero", "colunas", "linha", "tabela", "texto")
AGGREGATIONS = ("contar", "soma", "media", "max", "min", "distintos")
PERIODS = {"15m": 900, "1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800, "30d": 2592000}
REFRESH = {"manual": None, "5min": 300, "15min": 900, "1h": 3600}
ROLES = ("ver", "editar")

ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
CONNECTOR = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")
ACTION = re.compile(r"^[a-z][a-z0-9_]{0,59}$")
EDGE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
FIELD = re.compile(r"^[A-Za-z0-9_.@-]{1,80}$")
INTERVAL = re.compile(r"^(\d{1,3})([mhd])$")
ROWS = re.compile(r"^(hits|edges|total|agg:[A-Za-z0-9_.-]{1,60})$")
PLACEHOLDER = re.compile(r"^\{\{([a-z][a-z0-9_]{0,39})\}\}$")
UNITS = {"m": 60, "h": 3600, "d": 86400}


# The definition ------------------------------------------------------------------------------


def _text(value, where: str, limit: int, *, required=True) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise Invalid(f"invalid_dashboard:{where}")
    return " ".join(value.split()) if limit <= 200 else value.strip()


def _field(value, where: str, *, required=False) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not FIELD.fullmatch(value):
        raise Invalid(f"invalid_dashboard:{where}")
    return value


def _int(value, where: str, low: int, high: int, default=None) -> int | None:
    if value is None:
        return default
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise Invalid(f"invalid_dashboard:{where}")
    return value


def _filter(raw, i: int) -> dict:
    where = f"filtros.{i}"
    if not isinstance(raw, dict):
        raise Invalid(f"invalid_dashboard:{where}")
    fid = raw.get("id")
    if not isinstance(fid, str) or not ID.fullmatch(fid):
        raise Invalid(f"invalid_dashboard:{where}.id")
    kind = raw.get("tipo")
    label = _text(raw.get("rotulo"), f"{where}.rotulo", 40, required=False)
    if kind == "periodo":
        options = raw.get("opcoes") or ["1h", "24h", "7d"]
        if not isinstance(options, list) or not options or any(o not in PERIODS for o in options):
            raise Invalid(f"invalid_dashboard:{where}.opcoes")
        options = sorted(dict.fromkeys(options), key=PERIODS.get)
        default = raw.get("padrao") or ("24h" if "24h" in options else options[0])
        if default not in options:
            raise Invalid(f"invalid_dashboard:{where}.padrao")
        return {"id": fid, "tipo": kind, "rotulo": label or "Period", "opcoes": options, "padrao": default}
    if kind == "edges":
        return {"id": fid, "tipo": kind, "rotulo": label or "Edges"}
    if kind == "opcoes":
        options = raw.get("opcoes")
        if (
            not isinstance(options, list)
            or not 1 <= len(options) <= 20
            or any(not isinstance(o, str) or not o.strip() or len(o) > 60 for o in options)
        ):
            raise Invalid(f"invalid_dashboard:{where}.opcoes")
        options = list(dict.fromkeys(options))
        default = raw.get("padrao", options[0])
        if default not in options:
            raise Invalid(f"invalid_dashboard:{where}.padrao")
        return {"id": fid, "tipo": kind, "rotulo": label or fid, "opcoes": options, "padrao": default}
    raise Invalid(f"invalid_dashboard:{where}.tipo")


def _placeholders(value, found: set[str]):
    if isinstance(value, str):
        match = PLACEHOLDER.fullmatch(value)
        if match:
            found.add(match.group(1))
    elif isinstance(value, dict):
        for item in value.values():
            _placeholders(item, found)
    elif isinstance(value, list):
        for item in value:
            _placeholders(item, found)


def _query(raw, i: int, filters: dict[str, dict]) -> dict:
    where = f"consultas.{i}"
    if not isinstance(raw, dict):
        raise Invalid(f"invalid_dashboard:{where}")
    qid = raw.get("id")
    if not isinstance(qid, str) or not ID.fullmatch(qid):
        raise Invalid(f"invalid_dashboard:{where}.id")
    connector, action = raw.get("conector"), raw.get("acao")
    if not isinstance(connector, str) or not CONNECTOR.fullmatch(connector):
        raise Invalid(f"invalid_dashboard:{where}.conector")
    if not isinstance(action, str) or not ACTION.fullmatch(action):
        raise Invalid(f"invalid_dashboard:{where}.acao")
    edges, connection = raw.get("edges"), raw.get("conexao")
    if (edges is None) == (connection is None):
        raise Invalid(f"invalid_dashboard:{where}.edges_ou_conexao")
    if edges is not None and edges != "todos":
        if (
            not isinstance(edges, list)
            or not 1 <= len(edges) <= 20
            or any(not isinstance(e, str) or not EDGE.fullmatch(e.lower()) for e in edges)
        ):
            raise Invalid(f"invalid_dashboard:{where}.edges")
        edges = list(dict.fromkeys(e.lower() for e in edges))
    _int(connection, f"{where}.conexao", 1, 10**9)
    params = raw.get("parametros") or {}
    if not isinstance(params, dict) or len(json.dumps(params)) > 16_000:
        raise Invalid(f"invalid_dashboard:{where}.parametros")
    used: set[str] = set()
    _placeholders(params, used)
    for name in used - {"agora"}:
        known = filters.get(name)
        if known is None or known["tipo"] == "edges":
            raise Invalid(f"invalid_dashboard:{where}.parametros.{name}")
    query = {"id": qid, "conector": connector, "acao": action, "parametros": params}
    query["edges" if edges is not None else "conexao"] = edges if edges is not None else connection
    return query


def _block(raw, i: int, queries: dict[str, dict]) -> dict:
    where = f"blocos.{i}"
    if not isinstance(raw, dict):
        raise Invalid(f"invalid_dashboard:{where}")
    kind = raw.get("tipo")
    if kind not in BLOCK_TYPES:
        raise Invalid(f"invalid_dashboard:{where}.tipo")
    block = {
        "tipo": kind,
        "titulo": _text(raw.get("titulo"), f"{where}.titulo", 120),
        "subtitulo": _text(raw.get("subtitulo"), f"{where}.subtitulo", 200, required=False),
        "largura": _int(raw.get("largura"), f"{where}.largura", 1, 2, 2 if kind == "tabela" else 1),
    }
    if kind == "texto":
        block["texto"] = _text(raw.get("texto"), f"{where}.texto", 4000)
        return block
    query = raw.get("consulta")
    if query not in queries:
        raise Invalid(f"invalid_dashboard:{where}.consulta")
    rows = raw.get("linhas") or ("total" if kind == "numero" and not raw.get("y") else "hits")
    if not isinstance(rows, str) or not ROWS.fullmatch(rows):
        raise Invalid(f"invalid_dashboard:{where}.linhas")
    if rows == "edges" and "edges" not in queries[query]:
        raise Invalid(f"invalid_dashboard:{where}.linhas")
    aggregation = raw.get("agregacao")
    if aggregation is not None and aggregation not in AGGREGATIONS:
        raise Invalid(f"invalid_dashboard:{where}.agregacao")
    interval = raw.get("intervalo")
    if interval is not None and (not isinstance(interval, str) or not INTERVAL.fullmatch(interval)):
        raise Invalid(f"invalid_dashboard:{where}.intervalo")
    columns = raw.get("colunas")
    if columns is not None and (not isinstance(columns, list) or not 1 <= len(columns) <= 8):
        raise Invalid(f"invalid_dashboard:{where}.colunas")
    block.update(
        consulta=query,
        linhas=rows,
        x=_field(raw.get("x"), f"{where}.x", required=kind in ("colunas", "linha")),
        y=_field(raw.get("y"), f"{where}.y"),
        serie=_field(raw.get("serie"), f"{where}.serie"),
        agregacao=aggregation,
        intervalo=interval,
        colunas=[_field(c, f"{where}.colunas", required=True) for c in columns] if columns else None,
        limite=_int(raw.get("limite"), f"{where}.limite", 1, 200),
        ordem=raw.get("ordem") if raw.get("ordem") in ("asc", "desc") else None,
    )
    return {k: v for k, v in block.items() if v is not None}


def parse_spec(raw) -> dict:
    """The definition, checked and normalized; any problem is `invalid_dashboard:<where>`."""
    if not isinstance(raw, dict):
        raise Invalid("invalid_dashboard")
    if len(json.dumps(raw, ensure_ascii=False, default=str)) > MAX_SPEC_BYTES:
        raise Invalid("invalid_dashboard:tamanho")
    raw_filters, raw_queries, raw_blocks = (
        raw.get("filtros") or [],
        raw.get("consultas") or [],
        raw.get("blocos"),
    )
    if not isinstance(raw_filters, list) or len(raw_filters) > MAX_FILTERS:
        raise Invalid("invalid_dashboard:filtros")
    if not isinstance(raw_queries, list) or len(raw_queries) > MAX_QUERIES:
        raise Invalid("invalid_dashboard:consultas")
    if not isinstance(raw_blocks, list) or not 1 <= len(raw_blocks) <= MAX_BLOCKS:
        raise Invalid("invalid_dashboard:blocos")
    filters = [_filter(f, i) for i, f in enumerate(raw_filters)]
    by_id = {f["id"]: f for f in filters}
    kinds = [f["tipo"] for f in filters if f["tipo"] != "opcoes"]
    if len(by_id) != len(filters) or len(kinds) != len(set(kinds)):
        raise Invalid("invalid_dashboard:filtros.repetido")
    queries = [_query(q, i, by_id) for i, q in enumerate(raw_queries)]
    query_ids = {q["id"]: q for q in queries}
    if len(query_ids) != len(queries):
        raise Invalid("invalid_dashboard:consultas.repetido")
    blocks = [_block(b, i, query_ids) for i, b in enumerate(raw_blocks)]
    return {"filtros": filters, "consultas": queries, "blocos": blocks}


# Filters and the calls they make ---------------------------------------------------------------


def edge_universe(spec: dict, enabled: list[str]) -> list[str]:
    """The edges the queries can go to: their own lists, or every enabled edge for "todos"."""
    found: list[str] = []
    for query in spec["consultas"]:
        edges = query.get("edges")
        if edges == "todos":
            found.extend(enabled)
        elif isinstance(edges, list):
            found.extend(edges)
    return list(dict.fromkeys(found))


def resolve_filters(spec: dict, given: dict | None, universe: list[str]) -> dict:
    """The value of each filter: the one asked for, if it is among the declared options, or the
    default. Anything else is refused: the browser never chooses what a query may do."""
    given = given or {}
    if not isinstance(given, dict):
        raise Invalid("invalid_filters")
    values: dict = {}
    for f in spec["filtros"]:
        value = given.get(f["id"])
        if f["tipo"] == "edges":
            if value in (None, "todos", []):
                values[f["id"]] = universe
            elif isinstance(value, list) and value and all(v in universe for v in value):
                values[f["id"]] = list(dict.fromkeys(value))
            else:
                raise Invalid(f"invalid_filter:{f['id']}")
        elif value is None:
            values[f["id"]] = f["padrao"]
        elif value in f["opcoes"]:
            values[f["id"]] = value
        else:
            raise Invalid(f"invalid_filter:{f['id']}")
    return values


def _substitute(value, replacements: dict):
    if isinstance(value, str):
        match = PLACEHOLDER.fullmatch(value)
        return replacements.get(match.group(1), value) if match else value
    if isinstance(value, dict):
        return {k: _substitute(v, replacements) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, replacements) for v in value]
    return value


def call_for(spec: dict, query: dict, values: dict, now: float) -> dict:
    """The gateway call of one query: its parameters with the filters applied, and its edges."""
    replacements: dict = {"agora": now}
    edges_filter = None
    for f in spec["filtros"]:
        if f["tipo"] == "periodo":
            replacements[f["id"]] = now - PERIODS[values[f["id"]]]
        elif f["tipo"] == "opcoes":
            replacements[f["id"]] = values[f["id"]]
        else:
            edges_filter = values[f["id"]]
    call = {"params": _substitute(query["parametros"], replacements)}
    if "edges" in query:
        edges = query["edges"]
        if edges_filter is not None:
            edges = edges_filter if edges == "todos" else [e for e in edges if e in edges_filter]
        call["edges"] = edges
    else:
        call["source_id"] = query["conexao"]
    return call


def cache_filters(spec: dict, query: dict, values: dict) -> dict:
    """The filter values a query's answer depends on (part of its cache key)."""
    used: set[str] = set()
    _placeholders(query["parametros"], used)
    relevant = {
        f["id"] for f in spec["filtros"] if f["id"] in used or (f["tipo"] == "edges" and "edges" in query)
    }
    return {k: v for k, v in values.items() if k in relevant}


# From an answer to rows ------------------------------------------------------------------------


def _flat(value, prefix: str = "", out: dict | None = None) -> dict:
    out = {} if out is None else out
    if isinstance(value, dict):
        for key, item in value.items():
            _flat(item, f"{prefix}.{key}" if prefix else str(key), out)
    elif isinstance(value, list):
        out[prefix] = (
            ", ".join(str(v) for v in value[:20])
            if all(not isinstance(v, dict | list) for v in value)
            else json.dumps(value, default=str)[:300]
        )
    else:
        out[prefix] = value
    return out


def _bucket_rows(name: str, aggregation: dict, base: dict) -> list[dict]:
    buckets = aggregation.get("buckets")
    if isinstance(buckets, dict):
        buckets = [{"key": key, **bucket} for key, bucket in buckets.items()]
    if not isinstance(buckets, list):
        # A metric (value_count, cardinality, avg…): one row with its value.
        if "value" in aggregation:
            return [{**base, name: aggregation["value"]}]
        if "doc_count" in aggregation:
            row = {**base, "count": aggregation["doc_count"]}
            nested = [k for k, v in aggregation.items() if isinstance(v, dict) and "buckets" in v]
            if nested:
                return [r for k in nested for r in _bucket_rows(k, aggregation[k], row)]
            return [row]
        return []
    rows: list[dict] = []
    for bucket in buckets:
        if not isinstance(bucket, dict):
            continue
        key = bucket.get("key")
        if "key_as_string" in bucket and isinstance(key, int | float):
            key = key / 1000  # date_histogram: epoch milliseconds
        row = {**base, name: key, "count": bucket.get("doc_count")}
        nested = []
        for sub, value in bucket.items():
            if isinstance(value, dict):
                if "buckets" in value:
                    nested.append(sub)
                elif "value" in value:
                    row[sub] = value["value"]
        if nested:
            for sub in nested:
                rows.extend(_bucket_rows(sub, bucket[sub], row))
        else:
            rows.append(row)
    return rows


def rows_of(answer: dict, source: str) -> list[dict]:
    """The rows a block reads from a query's answer (one edge or several, ADR 0011)."""
    result = answer.get("result") or {}
    clusters = answer.get("_clusters")
    if source == "total":
        total = result.get("hits.total")
        if isinstance(total, dict):
            total = total.get("value")
        if total is None and isinstance(result.get("hits"), dict):
            total = (result["hits"].get("total") or {}).get("value")
        return [{"total": total}] if isinstance(total, int | float) else []
    if source == "edges":
        details = (clusters or {}).get("details") or {}
        return [
            {
                "_edge": edge,
                "status": d.get("status"),
                "ok": 1 if d.get("status") in ("successful", "partial") else 0,
                "total": d.get("total"),
                "took": d.get("took"),
                "hits": d.get("hits"),
            }
            for edge, d in details.items()
        ]
    if source == "hits":
        hits = result.get("hits.hits")
        if hits is None and isinstance(result.get("hits"), dict):
            hits = result["hits"].get("hits")
        rows = []
        for hit in hits or []:
            if not isinstance(hit, dict):
                continue
            row = _flat(hit.get("_source") or {})
            row.update({k: hit[k] for k in ("_edge", "_id", "_index") if k in hit})
            rows.append(row)
        return rows
    name = source.removeprefix("agg:")
    if clusters is not None:
        rows = []
        for edge, aggregations in (result.get("aggregations_by_edge") or {}).items():
            if isinstance(aggregations, dict) and isinstance(aggregations.get(name), dict):
                rows.extend(_bucket_rows(name, aggregations[name], {"_edge": edge}))
        return rows
    aggregations = result.get("aggregations") or {}
    return _bucket_rows(name, aggregations[name], {}) if isinstance(aggregations.get(name), dict) else []


# From rows to a block --------------------------------------------------------------------------


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and math.isfinite(value):
        return value
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _reduce(rows: list[dict], aggregation: str, field: str | None):
    if aggregation == "contar":
        return len(rows) if field in (None, "count") else sum(1 for r in rows if r.get(field) is not None)
    if aggregation == "distintos":
        return len({json.dumps(r.get(field), default=str) for r in rows if r.get(field) is not None})
    values = [n for n in (_number(r.get(field)) for r in rows) if n is not None]
    if not values:
        return None
    if aggregation == "soma":
        return sum(values)
    if aggregation == "media":
        return sum(values) / len(values)
    return max(values) if aggregation == "max" else min(values)


def _round(value):
    return round(value, 2) if isinstance(value, float) else value


def _epoch(value) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value / 1000 if value > 1e11 else float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _seconds(interval: str | None) -> int | None:
    if not interval:
        return None
    found = INTERVAL.fullmatch(interval)
    return int(found.group(1)) * UNITS[found.group(2)] if found else None


def _label(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)[:80]


def shape(block: dict, rows: list[dict]) -> dict:
    """What the page draws for one block, from its query's rows."""
    kind = block["tipo"]
    aggregation = block.get("agregacao") or ("soma" if block.get("y") else "contar")
    if kind == "numero":
        if block["linhas"] == "total" and not block.get("y"):
            return {"valor": rows[0]["total"] if rows else None}
        return {"valor": _round(_reduce(rows, aggregation, block.get("y")))}
    if kind == "tabela" and not block.get("x"):
        columns = block.get("colunas") or [k for k in (rows[0] if rows else {}) if k != "message"][:6]
        ordered = rows
        if block.get("y"):
            ordered = sorted(
                rows,
                key=lambda r: (_number(r.get(block["y"])) is None, _number(r.get(block["y"])) or 0),
                reverse=block.get("ordem", "desc") == "desc",
            )
        limit = block.get("limite", 20)
        return {"colunas": columns, "linhas": [[_round(r.get(c)) for c in columns] for r in ordered[:limit]]}
    x, series_field = block["x"], block.get("serie")
    time_axis = kind == "linha"
    step = _seconds(block.get("intervalo"))
    groups: dict = defaultdict(lambda: defaultdict(list))
    for row in rows:
        key = row.get(x)
        if time_axis:
            key = _epoch(key)
            if key is None:
                continue
            if step:
                key = math.floor(key / step) * step
        series = _label(row.get(series_field)) if series_field else block.get("titulo")
        groups[series][key].append(row)
    keys = list(dict.fromkeys(k for series in groups.values() for k in series))
    if time_axis:
        keys.sort()
        if step and keys and (keys[-1] - keys[0]) / step <= 400:
            keys = [keys[0] + i * step for i in range(int((keys[-1] - keys[0]) / step) + 1)]
    else:
        totals = {
            k: sum((_reduce(s.get(k, []), aggregation, block.get("y")) or 0) for s in groups.values())
            for k in keys
        }
        keys.sort(key=lambda k: totals[k], reverse=block.get("ordem", "desc") == "desc")
        keys = keys[: block.get("limite", 12)]
    names = sorted(groups) if series_field else list(groups)
    series = [
        {
            "nome": name,
            "valores": [
                _round(_reduce(groups[name].get(k, []), aggregation, block.get("y")) or 0) for k in keys
            ],
        }
        for name in names[:8]
    ]
    if kind == "tabela":
        head = [x, *(s["nome"] for s in series)] if series_field else [x, block.get("y") or "total"]
        lines = [[_label(k), *(s["valores"][i] for s in series)] for i, k in enumerate(keys)]
        return {"colunas": head, "linhas": lines}
    return {
        "x": keys if time_axis else [_label(k) for k in keys],
        "tempo": time_axis,
        "intervalo": step,
        "series": series,
    }


# Who may see and change a dashboard --------------------------------------------------------------


def saved(dashboard: dict) -> bool:
    return dashboard.get("expires_at") is None


def share_role(actor: Actor, shares: list[dict]) -> str | None:
    roles = {
        s["role"]
        for s in shares
        if (s["kind"] == "pessoa" and s["ref"] == actor.subject)
        or (s["kind"] == "time" and str(s["ref"]).isdigit() and actor.member_of(int(s["ref"])))
    }
    return "editar" if "editar" in roles else ("ver" if roles else None)


def can_view(actor: Actor, dashboard: dict, shares: list[dict]) -> bool:
    if dashboard.get("deleted_at") is not None:
        return False
    if actor.admin or dashboard["created_by"] == actor.subject:
        return True
    if not saved(dashboard):
        return False  # a temporary dashboard is its author's until saved
    return bool(
        dashboard.get("org_view") or actor.member_of(dashboard["team_id"]) or share_role(actor, shares)
    )


def can_edit(actor: Actor, dashboard: dict, shares: list[dict]) -> bool:
    if not can_view(actor, dashboard, shares):
        return False
    if actor.admin or dashboard["created_by"] == actor.subject:
        return True
    return saved(dashboard) and (
        actor.member_of(dashboard["team_id"]) or share_role(actor, shares) == "editar"
    )


def can_delete(actor: Actor, dashboard: dict) -> bool:
    return dashboard.get("deleted_at") is None and (
        actor.admin or dashboard["created_by"] == actor.subject or actor.leads(dashboard["team_id"])
    )
