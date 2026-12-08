"""Saved views and boards. A board is a view with columns (each a set of statuses), WIP limits,
swimlanes and quick filters; dropping a card on a column asks for a transition."""

from __future__ import annotations

import re

from kubbiai.platform.shared.domain.errors import Invalid
from kubbiai.platform.work.domain import filters

SCOPES = ("private", "team", "org")
LAYOUTS = ("list", "board")
SWIMLANES = ("none", "assignee", "priority", "parent", "type")
COLUMN_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def _limit(value, code):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
        raise Invalid(code)
    return value


def validate_board(board: dict, statuses: list[str], fields: dict[str, str]) -> dict:
    columns, seen_ids, seen_statuses = [], set(), set()
    raw = board.get("columns") or []
    if not 1 <= len(raw) <= 20:
        raise Invalid("invalid_board_columns")
    for column in raw:
        column_id, name = str(column.get("id", "")), str(column.get("name", "")).strip()
        wanted = list(dict.fromkeys(column.get("statuses") or []))
        if not COLUMN_ID.fullmatch(column_id) or column_id in seen_ids or not 1 <= len(name) <= 60:
            raise Invalid("invalid_board_column")
        if not set(wanted) <= set(statuses) or seen_statuses & set(wanted):
            raise Invalid("invalid_board_column_statuses:" + column_id)
        seen_ids.add(column_id)
        seen_statuses |= set(wanted)
        low, high = _limit(column.get("wip_min"), "invalid_wip"), _limit(column.get("wip_max"), "invalid_wip")
        if low is not None and high is not None and low > high:
            raise Invalid("invalid_wip")
        columns.append({"id": column_id, "name": name, "statuses": wanted, "wip_min": low, "wip_max": high})
    lane = (board.get("swimlane") or {}).get("by", "none")
    if lane not in SWIMLANES and not (lane.startswith("cf.") and lane in fields):
        raise Invalid("invalid_swimlane")
    quick = []
    for item in board.get("quick_filters") or []:
        quick_id, name = str(item.get("id", "")), str(item.get("name", "")).strip()
        if not COLUMN_ID.fullmatch(quick_id) or not 1 <= len(name) <= 60:
            raise Invalid("invalid_quick_filter")
        quick.append({"id": quick_id, "name": name, "filter": filters.validate(item.get("filter"), fields)})
    if len(quick) > 20 or len({q["id"] for q in quick}) != len(quick):
        raise Invalid("invalid_quick_filter")
    return {"columns": columns, "swimlane": {"by": lane}, "quick_filters": quick}


def validate_view(values: dict, fields: dict[str, str], statuses: list[str]) -> dict:
    name = str(values.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_view_name")
    scope, layout = values.get("scope", "private"), values.get("layout", "list")
    if scope not in SCOPES or layout not in LAYOUTS:
        raise Invalid("invalid_view")
    if scope == "team" and not isinstance(values.get("team_id"), int):
        raise Invalid("team_required")
    columns = [str(c)[:60] for c in values.get("columns") or []][:30]
    board = values.get("board")
    if layout == "board" and not board:
        raise Invalid("board_required")
    return {
        "name": name,
        "scope": scope,
        "team_id": values.get("team_id"),
        "layout": layout,
        "filter": filters.validate(values.get("filter"), fields),
        "sort": filters.validate_sort(values.get("sort")),
        "columns": columns,
        "board": validate_board(board, statuses, fields) if layout == "board" else None,
    }


def quick(view: dict, ids) -> list[dict]:
    """The quick filters asked for, combined with AND (unknown ids fail)."""
    known = {q["id"]: q["filter"] for q in (view.get("board") or {}).get("quick_filters") or []}
    missing = [i for i in ids if i not in known]
    if missing:
        raise Invalid("unknown_quick_filter:" + str(missing[0])[:40])
    return [known[i] for i in ids if known[i]]


def lane_of(item: dict, by: str):
    if by == "none":
        return None
    if by == "type":
        return item.get("type")
    if by == "parent":
        return item.get("parent_key")
    if by.startswith("cf."):
        value = (item.get("fields") or {}).get(by[3:])
        return value.get("parent") if isinstance(value, dict) else (str(value) if value is not None else None)
    return item.get(by)


def layout(board: dict, items: list[dict]) -> dict:
    """Columns with their items (in the given order), counts and WIP state; swimlanes when set."""
    by = board["swimlane"]["by"]
    columns = []
    for column in board["columns"]:
        inside = [i for i in items if i["status"] in column["statuses"]]
        count = len(inside)
        columns.append(
            {
                **column,
                "count": count,
                "over_wip": column["wip_max"] is not None and count > column["wip_max"],
                "under_wip": column["wip_min"] is not None and count < column["wip_min"],
                "items": inside,
            }
        )
    lanes = None
    if by != "none":
        lanes = list(dict.fromkeys(lane_of(i, by) for i in items))
    return {"columns": columns, "swimlane": by, "swimlanes": lanes}


def column(board: dict, column_id: str) -> dict:
    found = next((c for c in board["columns"] if c["id"] == column_id), None)
    if found is None:
        raise Invalid("unknown_column")
    return found
