"""Which item types a team's space uses — Jira's issue type scheme per project.

Developer teams work with stories, bugs and epics through the AI pipeline; security operations teams
(SecOps, SOC) handle incidents and SIEM alerts. A space without a choice uses every type. Items that
already exist keep their type; only creating (and alert sources) follow the choice.
"""

from __future__ import annotations

from kubbiai.platform.shared.domain.errors import Invalid

PRESETS = {
    "desenvolvimento": {
        "name": "Software Development",
        "description": "Projects, epics, stories, and bugs flowing through the AI delivery pipeline.",
        "types": ["project", "epic", "story", "bug", "support", "subtask"],
    },
    "operacao_seguranca": {
        "name": "Security Operations (SOC & SecOps)",
        "description": "Incidents and SIEM alerts with SLAs, reminders, and recurring routines.",
        "types": ["incident", "siem_alert", "support", "reminder", "recurring", "subtask"],
    },
}


def check_space_types(types, preset, known: dict) -> tuple[list[str] | None, str | None]:
    """(types, preset) to store: None means every type. Unknown or archived types are refused."""
    if preset is not None and preset not in PRESETS:
        raise Invalid("unknown_space_preset")
    if types is None and preset is None:
        return None, None
    chosen = list(dict.fromkeys(types if types is not None else PRESETS[preset]["types"]))
    if not chosen:
        raise Invalid("space_types_required")
    for key in chosen:
        kind = known.get(key)
        if kind is None or kind.get("archived"):
            raise Invalid(f"unknown_type:{key}")
    if not any(known[k]["level"] >= 0 for k in chosen):
        raise Invalid("space_needs_a_top_level_type")
    return chosen, preset if types is None or set(chosen) == set(
        PRESETS.get(preset, {}).get("types", [])
    ) else None
