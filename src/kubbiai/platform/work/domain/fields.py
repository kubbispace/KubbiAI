"""Custom fields: definitions (organization, team or product) and values kept in the item's JSON.

Options have stable ids: renaming an option never rewrites items; an option in use is archived,
never removed. `cascade` options have a parent (Natureza da Demanda: área × tipo).
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date

from kubbiai.platform.shared.domain.errors import Invalid

KINDS = (
    "text",
    "longtext",
    "number",
    "date",
    "bool",
    "select",
    "multiselect",
    "cascade",
    "person",
    "people",
    "team",
    "url",
)
WITH_OPTIONS = ("select", "multiselect", "cascade")
KEY = re.compile(r"[a-z][a-z0-9_]{1,39}")
OPTION_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
SUBJECT = re.compile(r"[A-Za-z0-9:._@+-]{1,256}")
MAX_OPTIONS = 300


def _options(kind: str, raw) -> list[dict]:
    if kind not in WITH_OPTIONS:
        if raw:
            raise Invalid("options_not_allowed")
        return []
    if not raw or len(raw) > MAX_OPTIONS:
        raise Invalid("invalid_options")
    options, ids = [], set()
    for item in raw:
        option_id = str(item.get("id", ""))
        label = str(item.get("label", "")).strip()
        if not OPTION_ID.fullmatch(option_id) or option_id in ids or not 1 <= len(label) <= 80:
            raise Invalid("invalid_option:" + option_id[:40])
        ids.add(option_id)
        options.append(
            {
                "id": option_id,
                "label": label,
                "color": str(item.get("color") or "")[:16] or None,
                "parent_id": item.get("parent_id"),
                "archived": bool(item.get("archived", False)),
            }
        )
    tops = {o["id"] for o in options if o["parent_id"] is None}
    for option in options:
        parent = option["parent_id"]
        if kind != "cascade" and parent is not None:
            raise Invalid("parent_only_in_cascade")
        if parent is not None and parent not in tops:
            raise Invalid("invalid_option_parent:" + option["id"])
    return options


def validate_definition(values: dict, previous: dict | None = None) -> dict:
    """A definition as stored. On an update the key and kind stay and no option disappears."""
    key = values.get("key", previous["key"] if previous else "")
    kind = values.get("kind", previous["kind"] if previous else "")
    if not KEY.fullmatch(key):
        raise Invalid("invalid_field_key")
    if kind not in KINDS:
        raise Invalid("invalid_field_kind")
    if previous and (key != previous["key"] or kind != previous["kind"]):
        raise Invalid("field_key_and_kind_are_fixed")
    label = str(values.get("label", previous["label"] if previous else "")).strip()
    if not 1 <= len(label) <= 80:
        raise Invalid("invalid_field_label")
    options = _options(kind, values.get("options", previous["options"] if previous else []))
    if previous:
        gone = {o["id"] for o in previous["options"]} - {o["id"] for o in options}
        if gone:
            raise Invalid("option_removed:" + sorted(gone)[0])
    required = values.get("required_for", previous["required_for"] if previous else {}) or {}
    return {
        "key": key,
        "kind": kind,
        "label": label,
        "options": options,
        "applies_to": [
            str(t)[:40] for t in values.get("applies_to", previous["applies_to"] if previous else [])
        ][:20],
        "required_for": {
            "types": [str(t)[:40] for t in required.get("types") or []][:20],
            "statuses": [str(s)[:40] for s in required.get("statuses") or []][:40],
        },
        "position": int(values.get("position", previous["position"] if previous else 0) or 0),
        "archived": bool(values.get("archived", previous["archived"] if previous else False)),
        # Only plain choices: a cascade's tree is shaped by whoever configures the field.
        "open_options": kind in ("select", "multiselect")
        and bool(values.get("open_options", (previous or {}).get("open_options", False))),
    }


def slug(label: str, taken: set[str]) -> str:
    """A stable option id from its label ("Zone 8" → "zone-8"), unique among the field's options."""
    base = re.sub(
        r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
    )
    base = base.strip("-")[:36] or "opcao"
    if not OPTION_ID.fullmatch(base):
        base = "o-" + base
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base[:33]}-{n}", n + 1
    return candidate


def add_option(definition: dict, label: str) -> tuple[list[dict], dict, bool]:
    """(options, the option, created) for a label typed by a person; an existing one is reused."""
    if definition["kind"] not in ("select", "multiselect"):
        raise Invalid("options_not_addable")
    text = " ".join(str(label).split())
    if not 1 <= len(text) <= 80:
        raise Invalid("invalid_option_label")
    for option in definition["options"]:
        if option["label"].casefold() == text.casefold():
            return definition["options"], option, False
    if len(definition["options"]) >= MAX_OPTIONS:
        raise Invalid("too_many_options")
    option = {
        "id": slug(text, {o["id"] for o in definition["options"]}),
        "label": text,
        "color": None,
        "parent_id": None,
        "archived": False,
    }
    return [*definition["options"], option], option, True


def applies(definition: dict, type_key: str) -> bool:
    return not definition["archived"] and (
        not definition["applies_to"] or type_key in definition["applies_to"]
    )


def _option(definition: dict, option_id, *, top=None) -> str:
    found = next((o for o in definition["options"] if o["id"] == option_id), None)
    if found is None or found["archived"]:
        raise Invalid("invalid_option:" + definition["key"])
    if top is not None and found["parent_id"] != top:
        raise Invalid("invalid_option:" + definition["key"])
    return option_id


def _date(value) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise Invalid("invalid_date") from None


def validate_value(definition: dict, value):
    """The stored form of a value, or `Invalid("invalid_field_value:<key>")`."""
    kind, key = definition["kind"], definition["key"]
    bad = Invalid("invalid_field_value:" + key)
    if kind in ("text", "longtext", "url"):
        limit = {"text": 500, "longtext": 20000, "url": 2000}[kind]
        if not isinstance(value, str) or len(value) > limit:
            raise bad
        if kind == "url" and not re.fullmatch(r"https?://[^\s]{1,1990}", value):
            raise bad
        return value
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise bad
        return value
    if kind == "date":
        return _date(value)
    if kind == "bool":
        if not isinstance(value, bool):
            raise bad
        return value
    if kind == "select":
        if not isinstance(value, str):
            raise bad
        return _option(definition, value, top=None)
    if kind == "multiselect":
        if not isinstance(value, list) or len(value) > 50:
            raise bad
        return [_option(definition, v, top=None) for v in dict.fromkeys(value)]
    if kind == "cascade":
        if not isinstance(value, dict) or set(value) - {"parent", "child"}:
            raise bad
        parent = _option(definition, value.get("parent"), top=None)
        child = value.get("child")
        return {"parent": parent, "child": _option(definition, child, top=parent) if child else None}
    if kind == "person":
        if not isinstance(value, str) or not SUBJECT.fullmatch(value):
            raise bad
        return value
    if kind == "people":
        if (
            not isinstance(value, list)
            or len(value) > 50
            or not all(isinstance(v, str) and SUBJECT.fullmatch(v) for v in value)
        ):
            raise bad
        return list(dict.fromkeys(value))
    if kind == "team":
        if isinstance(value, bool) or not isinstance(value, int):
            raise bad
        return value
    raise bad


def merge(definitions: dict[str, dict], current: dict, patch: dict, type_key: str) -> dict:
    """The item's fields after a patch: `None` clears a value; unknown or inapplicable keys fail."""
    result = dict(current or {})
    for key, value in (patch or {}).items():
        definition = definitions.get(key)
        if definition is None or not applies(definition, type_key):
            raise Invalid("unknown_field:" + str(key)[:40])
        if value is None:
            result.pop(key, None)
        else:
            result[key] = validate_value(definition, value)
    return result


def empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def missing_required(definitions: dict[str, dict], fields: dict, type_key: str, status: str) -> list[str]:
    """Required fields still empty for this type, or for entering this status."""
    return [
        key
        for key, d in definitions.items()
        if applies(d, type_key)
        and (type_key in d["required_for"]["types"] or status in d["required_for"]["statuses"])
        and empty((fields or {}).get(key))
    ]


def _options_of(pairs):
    return [{"id": i, "label": label} for i, label in pairs]


# Example definitions of the security team (seeded in the demo, at the organization level).
SEG_FIELDS = (
    {
        "key": "natureza_demanda",
        "label": "Request Nature",
        "kind": "cascade",
        "options": [
            *_options_of(
                [
                    ("gateway", "Gateway Automation"),
                    ("platform", "Platform Automation"),
                    ("cloud", "Cloud Automation"),
                ]
            ),
            *(
                {"id": f"{area}-{kind}", "label": label, "parent_id": area}
                for area in ("gateway", "platform", "cloud")
                for kind, label in (
                    ("correcao", "Bug Fix"),
                    ("inovacao", "Enhancement"),
                    ("quebra", "Outage"),
                )
            ),
        ],
    },
    {
        "key": "area_solicitante",
        "label": "Requesting Area",
        "kind": "select",
        "options": _options_of(
            [
                ("security", "Information Security"),
                ("infra", "Infrastructure"),
                ("produto", "Product"),
                ("cs", "Customer Success"),
            ]
        ),
    },
    {
        "key": "times_envolvidos",
        "label": "Involved Teams",
        "kind": "multiselect",
        "options": _options_of(
            [
                ("soc", "SOC"),
                ("devsec", "AppSec"),
                ("cloudsec", "CloudSec"),
                ("infra", "Infra"),
                ("cloud", "Cloud"),
            ]
        ),
    },
    {
        "key": "datacenter",
        "label": "Cluster Zone",
        "kind": "multiselect",
        "options": _options_of(
            [("all", "All"), ("central", "Central")] + [(f"zone-{i}", f"Zone {i}") for i in range(1, 6)]
        ),
        # A new zone is registered by the team from the item itself.
        "open_options": True,
    },
    {
        "key": "tipo_demanda",
        "label": "Request Type",
        "kind": "select",
        "options": _options_of(
            [("iniciativa", "Initiative"), ("meta", "Goal"), ("compromisso", "Commitment")]
        ),
    },
    {"key": "item_de_meta", "label": "Goal Item", "kind": "bool"},
    {"key": "peso_meta", "label": "Weight", "kind": "number"},
    {
        "key": "justificativa_transbordo",
        "label": "Delay / Sprint Carryover Justification",
        "kind": "longtext",
    },
)
