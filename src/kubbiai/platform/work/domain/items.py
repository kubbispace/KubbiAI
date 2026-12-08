"""Items: native fields, hierarchy, progress, key prefixes and the per-field history."""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date

from kubbiai.platform.shared.domain.errors import Invalid

PRIORITIES = {1: "Critical", 2: "High", 3: "Medium", 4: "Low", 5: "Lowest"}
DEFAULT_PRIORITY = 3
PREFIX = re.compile(r"[A-Z][A-Z0-9]{1,9}")
SUBJECT = re.compile(r"[A-Za-z0-9:._@+-]{1,256}")
LIST_LIMIT, LABEL_CHARS = 30, 50
# Fields of the per-field history (`fields.<key>` for custom ones).
TRACKED = (
    "title",
    "description_md",
    "type",
    "status",
    "stage",
    "pipeline",
    "team_id",
    "product_id",
    "assignee",
    "priority",
    "estimate",
    "start_date",
    "due_date",
    "labels",
    "components",
    "flagged",
    "flag_reason",
    "progress",
    "parent_key",
)
PERIODS = ("status", "stage", "assignee")


def _labels(values, code: str) -> list[str]:
    if not isinstance(values, list) or len(values) > LIST_LIMIT:
        raise Invalid(code)
    found = []
    for value in values:
        text = str(value).strip()
        if not text or len(text) > LABEL_CHARS or "\n" in text:
            raise Invalid(code)
        found.append(text)
    return list(dict.fromkeys(found))


def _date(value, code: str) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise Invalid(code) from None


def native(patch: dict) -> dict:
    """Validates the native fields present in a create or patch body."""
    result = {}
    if "title" in patch:
        title = str(patch["title"] or "").strip()
        if not 1 <= len(title) <= 200:
            raise Invalid("invalid_title")
        result["title"] = title
    if "description_md" in patch:
        text = str(patch["description_md"] or "")
        if len(text) > 100_000:
            raise Invalid("invalid_description")
        result["description_md"] = text
    if "priority" in patch:
        priority = patch["priority"]
        if priority not in PRIORITIES or isinstance(priority, bool):
            raise Invalid("invalid_priority")
        result["priority"] = priority
    if "estimate" in patch:
        estimate = patch["estimate"]
        if estimate is not None and (
            isinstance(estimate, bool)
            or not isinstance(estimate, (int, float))
            or not math.isfinite(estimate)
            or not 0 <= estimate <= 10_000
        ):
            raise Invalid("invalid_estimate")
        result["estimate"] = estimate
    for key in ("start_date", "due_date"):
        if key in patch:
            result[key] = _date(patch[key], "invalid_" + key)
    for key in ("labels", "components"):
        if key in patch:
            result[key] = _labels(patch[key] or [], "invalid_" + key)
    if "flagged" in patch:
        if not isinstance(patch["flagged"], bool):
            raise Invalid("invalid_flagged")
        result["flagged"] = patch["flagged"]
    if "flag_reason" in patch:
        reason = patch["flag_reason"]
        if reason is not None and (not isinstance(reason, str) or len(reason) > 300):
            raise Invalid("invalid_flag_reason")
        result["flag_reason"] = reason or None
    if "progress" in patch:
        progress = patch["progress"]
        if progress is not None and (
            isinstance(progress, bool) or not isinstance(progress, int) or not 0 <= progress <= 100
        ):
            raise Invalid("invalid_progress")
        result["progress"] = progress
    if "assignee" in patch:
        assignee = patch["assignee"]
        if assignee is not None and (not isinstance(assignee, str) or not SUBJECT.fullmatch(assignee)):
            raise Invalid("invalid_assignee")
        result["assignee"] = assignee
    return result


def check_dates(start: str | None, due: str | None):
    if start and due and start > due:
        raise Invalid("start_after_due")


def check_parent(child: dict, child_type: dict, parent: dict, parent_type: dict):
    """A child has a lower level than its parent, the same team, and is not its own ancestor."""
    if child_type["level"] >= parent_type["level"]:
        raise Invalid("parent_level")
    if child.get("team_id") != parent.get("team_id"):
        raise Invalid("parent_other_team")
    if child.get("id") is not None and (
        parent["id"] == child["id"] or child["id"] in (parent.get("ancestor_ids") or [])
    ):
        raise Invalid("parent_cycle")


def ancestors(parent: dict | None) -> list[int]:
    return [*(parent.get("ancestor_ids") or []), parent["id"]] if parent else []


def derived_progress(children: list[dict], manual: int | None) -> int:
    """With children: share of children done (cancelled ones do not count); else the manual value."""
    counted = [c for c in children if c["status_category"] != "cancelled"]
    if not counted:
        return manual or 0
    done = sum(1 for c in counted if c["status_category"] == "done")
    return round(100 * done / len(counted))


def prefix_from(name: str) -> str:
    """A key prefix suggested from a team name (`Segurança da Informação` → `SDI`)."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().upper()
    words = re.findall(r"[A-Z0-9]+", plain)
    if not words:
        return "ITEM"
    candidate = words[0][:6] if len(words) == 1 else "".join(w[0] for w in words)[:6]
    candidate = candidate if candidate[0].isalpha() else "T" + candidate
    return candidate if len(candidate) >= 2 else (candidate + "X")


def check_prefix(prefix: str):
    if not PREFIX.fullmatch(prefix or ""):
        raise Invalid("invalid_key_prefix")


def diff(before: dict, after: dict) -> list[dict]:
    """One change per field that differs (custom fields as `fields.<key>`)."""
    changes = [
        {"field": key, "old": before.get(key), "new": after.get(key)}
        for key in TRACKED
        if key in after and before.get(key) != after.get(key)
    ]
    old_fields, new_fields = before.get("fields") or {}, after.get("fields")
    if new_fields is not None:
        changes.extend(
            {"field": "fields." + key, "old": old_fields.get(key), "new": new_fields.get(key)}
            for key in sorted(set(old_fields) | set(new_fields))
            if old_fields.get(key) != new_fields.get(key)
        )
    return changes


def change_view(change: dict) -> dict:
    """Lists also say what was added and removed."""
    old, new = change["old"], change["new"]
    view = dict(change)
    if isinstance(old, list) or isinstance(new, list):
        old_set, new_set = list(old or []), list(new or [])
        view["added"] = [v for v in new_set if v not in old_set]
        view["removed"] = [v for v in old_set if v not in new_set]
    return view
