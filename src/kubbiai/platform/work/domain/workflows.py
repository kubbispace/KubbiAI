"""Item types and team workflows (status ≠ stage).

A status belongs to the team's flow; a stage belongs to the pipeline. Each status says in which
stages it holds (`None` = neutral, any stage). Only gates move the stage; a status change never
skips one: on a pipeline item the target status must hold in the current stage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid
from kubbiai.platform.work.domain.stages import STAGE_IDS, STAGES

CATEGORIES = ("triage", "backlog", "todo", "in_progress", "done", "cancelled")
TRANSITION_ROLES = ("po", "tech_lead", "dev", "qa", "secops", "member", "reporter", "assignee")
KEY = re.compile(r"[a-z][a-z0-9_]{1,39}")
MAX_STATUSES, MAX_TRANSITIONS = 40, 400
GATE_TEXT = {s["id"]: s["gate"] for s in STAGES}

DEFAULT_TYPES = (
    {
        "key": "project",
        "name": "Project",
        "icon": "folder",
        "color": "#6b7280",
        "level": 2,
        "pipeline": False,
    },
    {"key": "epic", "name": "Epic", "icon": "bolt", "color": "#7c3aed", "level": 1, "pipeline": False},
    {
        "key": "story",
        "name": "Story",
        "icon": "bookmark",
        "color": "#16a34a",
        "level": 0,
        "pipeline": True,
    },
    {"key": "bug", "name": "Bug", "icon": "bug", "color": "#dc2626", "level": 0, "pipeline": True},
    {
        "key": "incident",
        "name": "Incident",
        "icon": "siren",
        "color": "#ea580c",
        "level": 0,
        "pipeline": False,
    },
    {"key": "siem_alert", "name": "SIEM", "icon": "radar", "color": "#0891b2", "level": 0, "pipeline": False},
    {
        "key": "support",
        "name": "Support Needed",
        "icon": "lifebuoy",
        "color": "#2563eb",
        "level": 0,
        "pipeline": False,
    },
    {
        "key": "reminder",
        "name": "Reminder",
        "icon": "bell",
        "color": "#ca8a04",
        "level": 0,
        "pipeline": False,
    },
    {
        "key": "recurring",
        "name": "Recurring",
        "icon": "repeat",
        "color": "#0d9488",
        "level": 0,
        "pipeline": False,
    },
    {
        "key": "subtask",
        "name": "Subtask",
        "icon": "check",
        "color": "#64748b",
        "level": -1,
        "pipeline": False,
    },
)


def _status(key, name, category, stages, default_for=(), waiting=False, color="#64748b"):
    return {
        "key": key,
        "name": name,
        "category": category,
        "stages": list(stages) if stages is not None else None,
        "default_for": list(default_for),
        "waiting": waiting,
        "color": color,
    }


_SEG_STATUSES = [
    _status("aberto", "Open", "triage", ["requisito"], ["requisito"], color="#94a3b8"),
    _status("tarefas_pendentes", "Backlog", "backlog", ["requisito"], color="#94a3b8"),
    _status("priorizado", "Prioritized", "todo", ["requisito"], color="#60a5fa"),
    _status(
        "planejamento", "Planning", "in_progress", ["refinamento", "revisao"], ["refinamento", "revisao"]
    ),
    _status("planejado", "Planned", "todo", ["execucao"], color="#60a5fa"),
    _status("em_andamento", "In Progress", "in_progress", ["execucao"], ["execucao"], color="#2563eb"),
    _status("pending", "Pending", "in_progress", None, waiting=True, color="#f59e0b"),
    _status("blocked", "Blocked", "in_progress", None, waiting=True, color="#dc2626"),
    _status("em_validacao", "In Validation", "in_progress", ["quality_gate", "dev"], ["quality_gate", "dev"]),
    _status("pronto_para_deploy", "Ready to Deploy", "in_progress", ["aprovacao"], ["aprovacao"]),
    _status("concluido", "Done", "done", ["concluido"], ["concluido"], color="#16a34a"),
    _status("rejeitada", "Rejected", "cancelled", ["cancelado"], color="#6b7280"),
    _status("cancelado", "Cancelled", "cancelled", ["cancelado"], ["cancelado"], color="#6b7280"),
]
DEFAULT_WORKFLOW = {
    "name": "Default Workflow",
    "statuses": _SEG_STATUSES,
    "transitions": [
        {
            "from": "*",
            "to": s["key"],
            "roles": ["member", "reporter"],
            "require_comment": s["category"] == "cancelled",
            "required_fields": [],
        }
        for s in _SEG_STATUSES
    ],
}


# Types -------------------------------------------------------------------------------------


def validate_type(values: dict) -> dict:
    if not KEY.fullmatch(values.get("key", "")):
        raise Invalid("invalid_type_key")
    name = str(values.get("name", "")).strip()
    if not 1 <= len(name) <= 60:
        raise Invalid("invalid_type_name")
    level = values.get("level", 0)
    if not isinstance(level, int) or isinstance(level, bool) or not -1 <= level <= 3:
        raise Invalid("invalid_type_level")
    return {
        "key": values["key"],
        "name": name,
        "icon": str(values.get("icon") or "circle")[:30],
        "color": str(values.get("color") or "#64748b")[:16],
        "level": level,
        "pipeline": bool(values.get("pipeline", False)),
        "archived": bool(values.get("archived", False)),
    }


# Workflows ---------------------------------------------------------------------------------


def validate_workflow(values: dict, in_use=frozenset()) -> dict:
    """The whole flow, checked before it is published: every pipeline stage has a status and one
    default status; terminal stages have terminal statuses; statuses in use do not disappear."""
    name = str(values.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_workflow_name")
    raw = values.get("statuses") or []
    if not 1 <= len(raw) <= MAX_STATUSES:
        raise Invalid("invalid_statuses")
    statuses, keys = [], set()
    for item in raw:
        key = item.get("key", "")
        if not KEY.fullmatch(key) or key in keys:
            raise Invalid("invalid_status_key:" + str(key)[:40])
        keys.add(key)
        if item.get("category") not in CATEGORIES:
            raise Invalid("invalid_status_category:" + key)
        stages = item.get("stages")
        if stages is not None and (not stages or not set(stages) <= set(STAGE_IDS)):
            raise Invalid("invalid_status_stages:" + key)
        default_for = list(item.get("default_for") or [])
        if default_for and (stages is None or not set(default_for) <= set(stages)):
            raise Invalid("invalid_default_for:" + key)
        status_name = str(item.get("name", "")).strip()
        if not 1 <= len(status_name) <= 60:
            raise Invalid("invalid_status_name:" + key)
        statuses.append(
            _status(
                key,
                status_name,
                item["category"],
                stages,
                default_for,
                bool(item.get("waiting", False)),
                str(item.get("color") or "#64748b")[:16],
            )
        )
    for stage in STAGE_IDS:
        defaults = [s for s in statuses if stage in s["default_for"]]
        if len(defaults) != 1:
            raise Invalid("stage_default:" + stage)
    for stage, category in (("concluido", "done"), ("cancelado", "cancelled")):
        if any(s["stages"] and stage in s["stages"] and s["category"] != category for s in statuses):
            raise Invalid("terminal_category:" + stage)
    if any(s["category"] == "done" and s["stages"] and set(s["stages"]) - {"concluido"} for s in statuses):
        raise Invalid("done_outside_conclusion")
    missing = sorted(set(in_use) - keys)
    if missing:
        raise Invalid("status_in_use:" + missing[0])
    transitions = []
    for item in values.get("transitions") or []:
        source, target = item.get("from", "*"), item.get("to")
        roles = list(dict.fromkeys(item.get("roles") or []))
        if (source != "*" and source not in keys) or target not in keys or source == target:
            raise Invalid("invalid_transition")
        if not roles or not set(roles) <= set(TRANSITION_ROLES):
            raise Invalid("invalid_transition_roles")
        fields = [str(f)[:40] for f in item.get("required_fields") or []][:20]
        transitions.append(
            {
                "from": source,
                "to": target,
                "roles": roles,
                "require_comment": bool(item.get("require_comment", False)),
                "required_fields": fields,
            }
        )
    if not transitions or len(transitions) > MAX_TRANSITIONS:
        raise Invalid("invalid_transitions")
    return {"name": name, "statuses": statuses, "transitions": transitions}


def status_of(workflow: dict, key: str | None) -> dict | None:
    return next((s for s in workflow["statuses"] if s["key"] == key), None)


def initial_status(workflow: dict) -> str:
    """Where a new item starts: the first triage status, else the first one."""
    found = next((s for s in workflow["statuses"] if s["category"] == "triage"), workflow["statuses"][0])
    return found["key"]


def holds(status: dict, stage: str) -> bool:
    return status["stages"] is None or stage in status["stages"]


def status_for_stage(workflow: dict, current: str | None, stage: str) -> str:
    """The status after a gate moved the item: the current one if it still holds, else the
    stage's default."""
    found = status_of(workflow, current)
    if found is not None and holds(found, stage):
        return found["key"]
    return next(s["key"] for s in workflow["statuses"] if stage in s["default_for"])


@dataclass(frozen=True)
class Mover:
    """Who asks for a transition, as the workflow matrix sees them."""

    admin: bool
    role: str | None
    member: bool
    reporter: bool
    assignee: bool

    def plays(self, roles) -> bool:
        return (
            self.admin
            or (self.role in roles)
            or ("member" in roles and self.member)
            or ("reporter" in roles and self.reporter)
            or ("assignee" in roles and self.assignee)
        )


@dataclass(frozen=True)
class Plan:
    """What a transition does: `status` (only the status) or `reject` (the pipeline's reject)."""

    kind: str
    status: str


def check_transition(
    workflow: dict,
    item: dict,
    to_status: str,
    mover: Mover,
    *,
    comment: str | None = None,
    missing_fields=(),
) -> Plan:
    """Raises the reason a transition is refused; returns what it does otherwise."""
    target = status_of(workflow, to_status)
    if target is None:
        raise Invalid("unknown_status")
    if item["status"] == to_status:
        raise Conflict("same_status")
    rules = [
        t for t in workflow["transitions"] if t["to"] == to_status and t["from"] in ("*", item["status"])
    ]
    if not rules:
        raise Conflict("transition_not_allowed")
    allowed = [t for t in rules if mover.plays(t["roles"])]
    if not allowed:
        raise Forbidden("transition_role")
    rule = allowed[0]
    if rule["require_comment"] and not (comment or "").strip():
        raise Invalid("comment_required")
    missing = [f for f in [*rule["required_fields"], *missing_fields] if f]
    if missing:
        raise Invalid("field_required:" + missing[0])
    if not item.get("pipeline"):
        return Plan("status", to_status)
    stage = item["stage"]
    if holds(target, stage):
        return Plan("status", to_status)
    if "cancelado" in target["stages"]:
        if not (comment or "").strip():
            raise Invalid("comment_required")
        return Plan("reject", to_status)
    position = STAGE_IDS.index(stage)
    ahead = [s for s in target["stages"] if STAGE_IDS.index(s) > position]
    if ahead:
        # Only a gate takes the item there; say which one.
        gate = STAGE_IDS[position]
        raise Conflict("gate:" + gate)
    raise Conflict("stage_backwards")


def gate_reason(code: str) -> str:
    """Words for a refused transition (`gate:<stage>` names the gate that holds the item)."""
    if code.startswith("gate:"):
        stage = code.split(":", 1)[1]
        return GATE_TEXT.get(stage) or "aguardando o gate da etapa"
    return {
        "stage_backwards": "voltar de etapa só com pedir ajustes ou rejeitar",
        "transition_not_allowed": "o fluxo do time não tem essa transição",
        "transition_role": "seu papel não faz essa transição",
        "comment_required": "exige comentário",
    }.get(code, code)
