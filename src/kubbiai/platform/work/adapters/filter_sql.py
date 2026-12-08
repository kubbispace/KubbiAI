"""Filter trees compiled to SQL (allowlist of fields and operators, values as bound parameters),
with the same semantics as `work.domain.filters.matches` — checked by an equivalence test on
SQLite and PostgreSQL.

PostgreSQL reads custom fields, labels, components and ancestors from `jsonb` columns with GIN
indexes: equality and membership become containment (`@>`), which the index serves. SQLite uses
`json_extract`/`json_each`.

Two definitions keep both sides equal: `contains` folds case only in A–Z (SQLite `LIKE`), and
`neq`/`nin` include items without a value.
"""

from __future__ import annotations

import json

from sqlalchemy import Float, and_, case, cast, exists, false, func, literal, not_, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB

from kubbiai.platform.work.adapters.tables import cards
from kubbiai.platform.work.domain.filters import Context, resolve

UPPER, LOWER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
NATIVE_COLUMNS = {
    "key": cards.c.key,
    "type": cards.c.type_key,
    "status": cards.c.status,
    "stage": cards.c.stage,
    "pipeline": cards.c.pipeline,
    "team_id": cards.c.team_id,
    "product_id": cards.c.product_id,
    "assignee": cards.c.assignee,
    "reporter": cards.c.requester,
    "priority": cards.c.priority,
    "estimate": cards.c.estimate,
    "flagged": cards.c.flagged,
    "parent": cards.c.parent_id,
    "start_date": cards.c.start_date,
    "due_date": cards.c.due_date,
    "created_at": cards.c.created_at,
    "updated_at": cards.c.updated_at,
    "resolved_at": cards.c.resolved_at,
    "sprint_id": cards.c.sprint_id,
    "intake": cards.c.intake,
}
LIST_COLUMNS = {"labels": cards.c.labels, "components": cards.c.components, "ancestor": cards.c.ancestor_ids}
SORT_COLUMNS = {
    "rank": cards.c.rank,
    "priority": cards.c.priority,
    "due_date": cards.c.due_date,
    "start_date": cards.c.start_date,
    "created_at": cards.c.created_at,
    "updated_at": cards.c.updated_at,
    "key": cards.c.key,
    "estimate": cards.c.estimate,
    "title": cards.c.title,
}
TEXT_SORT = ("rank", "key", "title", "due_date", "start_date")


def _not(expr):
    """NOT that treats an unknown (NULL) as false first, like Python's `!=` and `not in`."""
    return not_(func.coalesce(expr, false()))


def _like(pattern: str) -> str:
    escaped = pattern.translate(str.maketrans(UPPER, LOWER)).replace("\\", "\\\\")
    return "%" + escaped.replace("%", "\\%").replace("_", "\\_") + "%"


class Compiler:
    def __init__(self, dialect: str, catalog: dict[str, str], ctx: Context, categories: dict):
        self.pg = dialect == "postgresql"
        self.catalog, self.ctx, self.categories = catalog, ctx, categories

    # Helpers -----------------------------------------------------------------------------

    def contains(self, expr, pattern: str):
        if self.pg:
            return func.translate(expr, UPPER, LOWER).like(_like(pattern), escape="\\")
        return expr.like(_like(pattern), escape="\\")

    def doc(self, value) -> object:
        return cast(literal(json.dumps(value)), JSONB)

    def _each(self, *args, values: list, mode: str):
        """SQLite: the JSON array (column, optional path) holds any/all of the values."""
        found = []
        for value in values:
            elements = func.json_each(*args).table_valued("value")
            found.append(exists(select(literal(1)).select_from(elements).where(elements.c.value == value)))
        return and_(*found) if mode == "all" else or_(*found)

    def has(self, column, values: list, mode: str):
        """A JSON array column holds any/all of the values."""
        if self.pg:
            if mode == "all":
                return column.op("@>", is_comparison=True)(self.doc(values))
            return or_(*(column.op("@>", is_comparison=True)(self.doc([v])) for v in values))
        return self._each(column, values=values, mode=mode)

    # Custom fields -----------------------------------------------------------------------

    def cf_value(self, key: str):
        return func.json_extract(cards.c.fields, f"$.{key}")

    def cf_empty(self, key: str):
        if self.pg:
            value = cards.c.fields.op("->")(key)
            return or_(
                value.is_(None),
                value.in_([self.doc(None), self.doc(""), self.doc([]), self.doc({})]),
            )
        kind = func.json_type(cards.c.fields, f"$.{key}")
        value = self.cf_value(key)
        return or_(
            kind.is_(None),
            kind == "null",
            and_(kind == "text", value == ""),
            and_(kind == "array", func.json_array_length(cards.c.fields, f"$.{key}") == 0),
            and_(kind == "object", value == "{}"),
        )

    def cf_equals(self, key: str, value):
        if self.pg:
            return cards.c.fields.op("@>", is_comparison=True)(self.doc({key: value}))
        if isinstance(value, bool):
            return func.json_type(cards.c.fields, f"$.{key}") == ("true" if value else "false")
        return self.cf_value(key) == value

    def cf_list(self, key: str, values: list, mode: str):
        if self.pg:
            if mode == "all":
                return cards.c.fields.op("@>", is_comparison=True)(self.doc({key: values}))
            return or_(*(cards.c.fields.op("@>", is_comparison=True)(self.doc({key: [v]})) for v in values))
        return self._each(cards.c.fields, f"$.{key}", values=values, mode=mode)

    def cf_scalar(self, key: str, kind: str):
        """Comparable value of a number, date or text custom field."""
        if not self.pg:
            return self.cf_value(key)
        text_value = cards.c.fields.op("->>")(key)
        if kind == "number":
            numeric = func.jsonb_typeof(cards.c.fields.op("->")(key)) == "number"
            return case((numeric, cast(text_value, Float)), else_=None)
        return text_value

    # Rules -------------------------------------------------------------------------------

    def compile(self, tree):
        if not tree:
            return true()
        if "op" in tree:
            parts = [self.compile(r) for r in tree["rules"]]
            if not parts:
                return true() if tree["op"] == "and" else false()
            return and_(*parts) if tree["op"] == "and" else or_(*parts)
        return self.rule(tree)

    def rule(self, rule: dict):
        field, operator = rule["field"], rule["operator"]
        kind = self.catalog.get(field, "text")
        raw = rule.get("value")
        wanted = (
            [resolve(v, kind, self.ctx) for v in raw]
            if isinstance(raw, list)
            else resolve(raw, kind, self.ctx)
        )
        if field == "status_category":
            return self.category(operator, wanted)
        if field == "text":
            return self.text(operator, wanted)
        if field.startswith("cf."):
            return self.custom(field[3:], kind, operator, wanted)
        if field in LIST_COLUMNS or kind == "list":
            return self.native_list(field, operator, wanted)
        column = NATIVE_COLUMNS[field]
        if kind == "item":
            options = [w for w in (wanted if isinstance(wanted, list) else [wanted]) if w is not None]
            return column.in_(options) if options else false()
        return self.scalar(column, operator, wanted, text_kind=kind in ("text", "enum", "person"))

    def scalar(self, column, operator: str, wanted, *, text_kind: bool = False):
        if operator == "is_empty":
            return or_(column.is_(None), column == "") if text_kind else column.is_(None)
        if operator == "is_not_empty":
            return _not(or_(column.is_(None), column == "") if text_kind else column.is_(None))
        if operator == "contains":
            return func.coalesce(self.contains(column, str(wanted)), false())
        if operator == "eq":
            return column == wanted
        if operator == "neq":
            return _not(column == wanted)
        if operator == "in":
            return column.in_(wanted)
        if operator == "nin":
            return _not(column.in_(wanted))
        return {
            "gt": column > wanted,
            "gte": column >= wanted,
            "lt": column < wanted,
            "lte": column <= wanted,
        }[operator]

    def text(self, operator: str, wanted):
        if operator == "contains":
            return or_(
                self.contains(cards.c.title, str(wanted)),
                self.contains(func.coalesce(cards.c.requirement, ""), str(wanted)),
            )
        if operator in ("is_empty", "is_not_empty"):
            return false() if operator == "is_empty" else true()
        joined = func.coalesce(cards.c.title, "") + "\n" + func.coalesce(cards.c.requirement, "")
        return self.scalar(joined, operator, wanted)

    def native_list(self, field: str, operator: str, wanted):
        column = LIST_COLUMNS[field]
        if field == "ancestor":
            options = [w for w in (wanted if isinstance(wanted, list) else [wanted]) if w is not None]
            return self.has(column, options, "any") if options else false()
        if operator in ("is_empty", "is_not_empty"):
            empty = or_(column.is_(None), self._empty_array(column))
            return empty if operator == "is_empty" else _not(empty)
        return func.coalesce(
            self.has(column, list(wanted), "all" if operator == "has_all" else "any"), false()
        )

    def _empty_array(self, column):
        if self.pg:
            return column == self.doc([])
        return func.json_array_length(column) == 0

    def custom(self, key: str, kind: str, operator: str, wanted):
        if operator == "is_empty":
            return self.cf_empty(key)
        if operator == "is_not_empty":
            return _not(self.cf_empty(key))
        if kind == "list":
            return func.coalesce(
                self.cf_list(key, list(wanted), "all" if operator == "has_all" else "any"), false()
            )
        if kind == "cascade":
            options = wanted if isinstance(wanted, list) else [wanted]
            return or_(
                *(
                    self.cf_equals(key, {"parent": v}) if self.pg else self.cf_path(key, "parent") == v
                    for v in options
                ),
                *(
                    self.cf_equals(key, {"child": v}) if self.pg else self.cf_path(key, "child") == v
                    for v in options
                ),
            )
        if operator == "contains":
            return func.coalesce(self.contains(self.cf_scalar(key, "text"), str(wanted)), false())
        if operator in ("eq", "neq", "in", "nin"):
            options = wanted if isinstance(wanted, list) else [wanted]
            matched = or_(*(self.cf_equals(key, v) for v in options))
            return _not(matched) if operator in ("neq", "nin") else func.coalesce(matched, false())
        value = self.cf_scalar(key, kind)
        return {"gt": value > wanted, "gte": value >= wanted, "lt": value < wanted, "lte": value <= wanted}[
            operator
        ]

    def cf_path(self, key: str, part: str):
        return func.json_extract(cards.c.fields, f"$.{key}.{part}")

    def category(self, operator: str, wanted):
        """`status_category` through each flow: the organization's for teams without their own."""

        def holds(categories: list[str]):
            parts = []
            for owner, flow in self.categories.items():
                keys = [k for c, ks in flow.items() if c in categories for k in ks]
                if not keys:
                    continue
                if owner == "default":
                    own = [t for t in self.categories if t != "default"]
                    team = or_(cards.c.team_id.is_(None), cards.c.team_id.not_in(own)) if own else true()
                else:
                    team = cards.c.team_id == owner
                parts.append(and_(team, cards.c.status.in_(keys)))
            return or_(*parts) if parts else false()

        if operator in ("is_empty", "is_not_empty"):
            every = holds([c for flow in self.categories.values() for c in flow])
            return _not(every) if operator == "is_empty" else func.coalesce(every, false())
        options = wanted if isinstance(wanted, list) else [wanted]
        matched = holds(options)
        return _not(matched) if operator in ("neq", "nin") else func.coalesce(matched, false())


def order_by(sort: list[dict], dialect: str) -> list:
    clauses = []
    for spec in sort:
        column = SORT_COLUMNS[spec["field"]]
        if dialect == "postgresql" and spec["field"] in TEXT_SORT:
            column = column.collate("C")
        clauses.append((column.desc() if spec["dir"] == "desc" else column.asc()).nulls_last())
    clauses.append(cards.c.id.asc())
    return clauses
