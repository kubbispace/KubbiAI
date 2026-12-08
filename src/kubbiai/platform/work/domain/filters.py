"""Filter trees (AND/OR), checked against the field catalog and evaluated on the server.

`{"op": "and", "rules": [{"field": "assignee", "operator": "eq", "value": "@me"}, {"op": "or", ...}]}`.
Values may be relative: `@me`; dates `today`, `-7d`, `+3d`. Only catalog fields and their
operators are accepted; nothing of the filter ever becomes query text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from kubbiai.platform.shared.domain.errors import Invalid

MAX_DEPTH, MAX_RULES = 5, 50
NATIVE = {
    "key": "text",
    "text": "text",
    "type": "enum",
    "status": "enum",
    "status_category": "enum",
    "stage": "enum",
    "pipeline": "bool",
    "team_id": "int",
    "product_id": "int",
    "assignee": "person",
    "reporter": "person",
    "priority": "int",
    "estimate": "number",
    "labels": "list",
    "components": "list",
    "flagged": "bool",
    "parent": "item",
    "ancestor": "item",
    "start_date": "date",
    "due_date": "date",
    "created_at": "datetime",
    "updated_at": "datetime",
    "resolved_at": "datetime",
    "sprint_id": "int",
    "intake": "enum",
}
CUSTOM = {
    "text": "text",
    "longtext": "text",
    "url": "text",
    "number": "number",
    "date": "date",
    "bool": "bool",
    "select": "enum",
    "multiselect": "list",
    "people": "list",
    "cascade": "cascade",
    "person": "person",
    "team": "int",
}
OPERATORS = {
    "text": ("eq", "neq", "in", "nin", "contains", "is_empty", "is_not_empty"),
    "enum": ("eq", "neq", "in", "nin", "is_empty", "is_not_empty"),
    "bool": ("eq",),
    "int": ("eq", "neq", "in", "nin", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
    "number": ("eq", "neq", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
    "person": ("eq", "neq", "in", "nin", "is_empty", "is_not_empty"),
    "list": ("has_any", "has_all", "is_empty", "is_not_empty"),
    "item": ("eq", "in"),
    "date": ("eq", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
    "datetime": ("gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
    "cascade": ("eq", "in", "is_empty", "is_not_empty"),
}
SORTABLE = (
    "rank",
    "priority",
    "due_date",
    "start_date",
    "created_at",
    "updated_at",
    "key",
    "estimate",
    "title",
)
RELATIVE = re.compile(r"(today|[+-]\d{1,4}d)")


@dataclass(frozen=True)
class Context:
    me: str
    today: date
    # key → id of the items named in `parent`/`ancestor` rules (resolved by the application).
    items: dict


def catalog(definitions: list[dict]) -> dict[str, str]:
    """Field → value kind: the native fields plus `cf.<key>` for each custom field."""
    found = dict(NATIVE)
    for d in definitions:
        if not d["archived"]:
            found["cf." + d["key"]] = CUSTOM[d["kind"]]
    return found


def _value(kind: str, operator: str, value):
    if operator in ("is_empty", "is_not_empty"):
        return None
    many = operator in ("in", "nin", "has_any", "has_all")
    values = value if many else [value]
    if not isinstance(values, list) or not values or len(values) > 100:
        raise Invalid("invalid_filter_value")
    for v in values:
        if kind in ("int", "number") and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise Invalid("invalid_filter_value")
        if kind == "bool" and not isinstance(v, bool):
            raise Invalid("invalid_filter_value")
        if kind in ("text", "enum", "person", "list", "item", "cascade") and (
            not isinstance(v, (str, int)) or isinstance(v, bool) or len(str(v)) > 300
        ):
            raise Invalid("invalid_filter_value")
        if kind in ("date", "datetime") and not (
            isinstance(v, str) and (RELATIVE.fullmatch(v) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", v))
        ):
            raise Invalid("invalid_filter_value")
    return value


def validate(tree, fields: dict[str, str], _depth=1, _count=None) -> dict | None:
    """The tree as stored, or `Invalid`. `None` or `{}` means no filter."""
    if not tree:
        return None
    count = _count if _count is not None else [0]
    if _depth > MAX_DEPTH or not isinstance(tree, dict):
        raise Invalid("invalid_filter")
    if "op" in tree:
        if (
            tree["op"] not in ("and", "or")
            or not isinstance(tree.get("rules"), list)
            or set(tree) - {"op", "rules"}
        ):
            raise Invalid("invalid_filter")
        return {"op": tree["op"], "rules": [validate(r, fields, _depth + 1, count) for r in tree["rules"]]}
    count[0] += 1
    if count[0] > MAX_RULES or set(tree) - {"field", "operator", "value"}:
        raise Invalid("invalid_filter")
    field, operator = tree.get("field"), tree.get("operator")
    kind = fields.get(field)
    if kind is None:
        raise Invalid("unknown_filter_field:" + str(field)[:40])
    if operator not in OPERATORS[kind]:
        raise Invalid("invalid_filter_operator:" + str(field)[:40])
    return {"field": field, "operator": operator, "value": _value(kind, operator, tree.get("value"))}


def resolve(value, kind: str, ctx: Context):
    if value == "@me":
        return ctx.me
    if kind in ("date", "datetime") and isinstance(value, str):
        if value == "today":
            day = ctx.today
        elif RELATIVE.fullmatch(value):
            day = ctx.today + timedelta(days=int(value[:-1]))
        else:
            day = date.fromisoformat(value)
        if kind == "datetime":
            return datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()
        return day.isoformat()
    if kind == "item":
        return ctx.items.get(value)
    return value


ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def fold(text) -> str:
    """`contains` ignores case in A–Z only (the same as SQL `LIKE` on SQLite)."""
    return str(text).translate(ASCII_LOWER)


def _actual(item: dict, field: str):
    if field.startswith("cf."):
        return (item.get("fields") or {}).get(field[3:])
    if field == "text":
        return [item.get("title") or "", item.get("description_md") or ""]
    if field == "parent":
        return item.get("parent_id")
    if field == "ancestor":
        return item.get("ancestor_ids") or []
    return item.get(field)


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _rule(rule: dict, item: dict, fields: dict, ctx: Context) -> bool:
    field, operator = rule["field"], rule["operator"]
    kind = fields.get(field, "text")
    actual = _actual(item, field)
    if operator == "is_empty":
        return _empty(actual)
    if operator == "is_not_empty":
        return not _empty(actual)
    raw = rule["value"]
    wanted = [resolve(v, kind, ctx) for v in raw] if isinstance(raw, list) else resolve(raw, kind, ctx)
    if kind == "cascade":
        picked = {actual.get("parent"), actual.get("child")} if isinstance(actual, dict) else set()
        options = wanted if isinstance(wanted, list) else [wanted]
        return bool(picked & set(options))
    if kind == "item":
        options = [w for w in (wanted if isinstance(wanted, list) else [wanted]) if w is not None]
        if field == "ancestor":
            return any(o in actual for o in options)
        return actual is not None and actual in options
    if kind == "list":
        have = set(actual or [])
        return bool(have & set(wanted)) if operator == "has_any" else set(wanted) <= have
    if operator == "contains":
        texts = actual if field == "text" else [actual or ""]
        return any(fold(wanted) in fold(t) for t in texts)
    if field == "text":
        actual = f"{actual[0]}\n{actual[1]}"
    if operator == "eq":
        return actual == wanted
    if operator == "neq":
        return actual != wanted
    if operator == "in":
        return actual in wanted
    if operator == "nin":
        return actual not in wanted
    if actual is None:
        return False
    return {
        "gt": actual > wanted,
        "gte": actual >= wanted,
        "lt": actual < wanted,
        "lte": actual <= wanted,
    }[operator]


def matches(tree: dict | None, item: dict, fields: dict, ctx: Context) -> bool:
    if not tree:
        return True
    if "op" in tree:
        results = (matches(r, item, fields, ctx) for r in tree["rules"])
        return all(results) if tree["op"] == "and" else any(results)
    return _rule(tree, item, fields, ctx)


def item_refs(tree: dict | None) -> set[str]:
    """Item keys named by `parent`/`ancestor` rules (to resolve to ids)."""
    if not tree:
        return set()
    if "op" in tree:
        return set().union(*(item_refs(r) for r in tree["rules"])) if tree["rules"] else set()
    if tree["field"] in ("parent", "ancestor"):
        value = tree["value"]
        return {str(v) for v in value} if isinstance(value, list) else {str(value)}
    return set()


def combine(*trees) -> dict | None:
    present = [t for t in trees if t]
    if not present:
        return None
    return present[0] if len(present) == 1 else {"op": "and", "rules": present}


def validate_sort(sort) -> list[dict]:
    if not sort:
        return [{"field": "rank", "dir": "asc"}]
    if not isinstance(sort, list) or len(sort) > 3:
        raise Invalid("invalid_sort")
    result = []
    for item in sort:
        if (
            not isinstance(item, dict)
            or item.get("field") not in SORTABLE
            or item.get("dir", "asc") not in ("asc", "desc")
        ):
            raise Invalid("invalid_sort")
        result.append({"field": item["field"], "dir": item.get("dir", "asc")})
    return result


def ordered(items: list[dict], sort: list[dict]) -> list[dict]:
    """Stable multi-key sort; empty values last whatever the direction."""
    result = sorted(items, key=lambda i: i["id"])
    for spec in reversed(sort):
        present = [i for i in result if i.get(spec["field"]) is not None]
        absent = [i for i in result if i.get(spec["field"]) is None]
        present.sort(key=lambda i: i[spec["field"]], reverse=spec["dir"] == "desc")
        result = present + absent
    return result


def uses_field(tree: dict | None, field: str) -> bool:
    if not tree:
        return False
    if "op" in tree:
        return any(uses_field(r, field) for r in tree["rules"])
    return tree["field"] == field


def categories(flows: dict) -> dict:
    """`{owner: {category: [status keys]}}` of each flow (`default` = the organization's)."""
    result = {}
    for owner, flow in flows.items():
        grouped: dict[str, list[str]] = {}
        for status in flow["statuses"]:
            grouped.setdefault(status["category"], []).append(status["key"])
        result[owner] = grouped
    return result
