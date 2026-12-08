"""Automation rules ("when X, if Y, do Z") and their loop guards, plus the triage suggestion of
intake requests. Rules never approve a gate: they act as a team member through the same flow."""

from __future__ import annotations

import re
import unicodedata

from kubbiai.platform.shared.domain.errors import Invalid
from kubbiai.platform.work.domain import filters

EVENTS = (
    "item_created",
    "status_changed",
    "field_changed",
    "comment_added",
    "intake_accepted",
    "sla_warning",
    "sla_breached",
)
ACTIONS = ("set_field", "assign", "add_label", "comment", "notify", "transition", "send_to_pipeline")
SETTABLE = (
    "priority",
    "estimate",
    "due_date",
    "start_date",
    "labels",
    "components",
    "flagged",
    "flag_reason",
)
MAX_DEPTH = 3
MAX_RUNS_PER_MINUTE = 5
SUBJECT = re.compile(r"[A-Za-z0-9:._@+-]{1,256}")


def _action(action: dict, statuses: list[str], catalog: dict) -> dict:
    kind = action.get("kind")
    if kind not in ACTIONS:
        raise Invalid("invalid_rule_action")
    if kind == "set_field":
        field = str(action.get("field", ""))
        if field not in SETTABLE and not (field.startswith("cf.") and field in catalog):
            raise Invalid("invalid_rule_field")
        return {"kind": kind, "field": field, "value": action.get("value")}
    if kind == "assign":
        to = action.get("to")
        if to is not None and to != "@reporter" and not SUBJECT.fullmatch(str(to)):
            raise Invalid("invalid_rule_assignee")
        return {"kind": kind, "to": to}
    if kind == "add_label":
        label = str(action.get("label", "")).strip()
        if not 1 <= len(label) <= 50:
            raise Invalid("invalid_rule_label")
        return {"kind": kind, "label": label}
    if kind == "comment":
        body = str(action.get("body", "")).strip()
        if not 1 <= len(body) <= 2000:
            raise Invalid("invalid_rule_comment")
        return {"kind": kind, "body": body}
    if kind == "notify":
        to = [str(t) for t in action.get("to") or []][:20]
        if not to or not all(
            t in ("@assignee", "@reporter", "@watchers") or SUBJECT.fullmatch(t) for t in to
        ):
            raise Invalid("invalid_rule_recipients")
        return {"kind": kind, "to": to, "title": str(action.get("title") or "")[:200]}
    if kind == "transition":
        if action.get("to_status") not in statuses:
            raise Invalid("invalid_rule_status")
        return {"kind": kind, "to_status": action["to_status"]}
    return {"kind": kind}


def validate_rule(values: dict, statuses: list[str], catalog: dict) -> dict:
    name = str(values.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_rule_name")
    trigger = values.get("trigger") or {}
    if trigger.get("event") not in EVENTS:
        raise Invalid("invalid_rule_trigger")
    if trigger.get("to_status") is not None and trigger["to_status"] not in statuses:
        raise Invalid("invalid_rule_trigger")
    actions = [_action(a, statuses, catalog) for a in values.get("actions") or []]
    if not 1 <= len(actions) <= 10:
        raise Invalid("invalid_rule_actions")
    return {
        "name": name,
        "enabled": bool(values.get("enabled", True)),
        "trigger": {
            "event": trigger["event"],
            "to_status": trigger.get("to_status"),
            "field": str(trigger["field"])[:60] if trigger.get("field") else None,
        },
        "condition": filters.validate(values.get("condition"), catalog),
        "actions": actions,
    }


def triggered(rule: dict, event: dict) -> bool:
    trigger = rule["trigger"]
    if trigger["event"] != event["kind"]:
        return False
    if trigger.get("to_status") and event.get("to_status") != trigger["to_status"]:
        return False
    return not (trigger.get("field") and trigger["field"] not in (event.get("fields") or []))


def guard(rule_id: int, event: dict, recent_runs: int) -> str | None:
    """Why a triggered rule must not run now: a chain too deep, its own change, or too often."""
    if (event.get("depth") or 0) >= MAX_DEPTH:
        return "loop_depth"
    if event.get("rule_id") == rule_id:
        return "own_change"
    if recent_runs >= MAX_RUNS_PER_MINUTE:
        return "rate_limit"
    return None


# Triage --------------------------------------------------------------------------------------

TYPE_WORDS = {
    "incident": (
        "incident",
        "outage",
        "unavailable",
        "down",
        "attack",
        "breach",
        "leak",
        "compromis",
        "intrusion",
        "incidente",
        "indisponivel",
        "fora do ar",
        "ataque",
        "vazamento",
        "comprometid",
        "invasao",
    ),
    "siem_alert": (
        "alert",
        "alerta",
        "siem",
        "detection",
        "deteccao",
        "correlation rule",
        "regra de correlacao",
    ),
    "bug": (
        "error",
        "erro",
        "bug",
        "failure",
        "falha",
        "broken",
        "quebrou",
        "exception",
        "not working",
        "nao funciona",
    ),
    "support": (
        "access",
        "acesso",
        "grant",
        "liberar",
        "question",
        "duvida",
        "support",
        "suporte",
        "help",
        "ajuda",
        "permission",
        "permissao",
        "password",
        "senha",
    ),
    "story": (
        "implement",
        "implementar",
        "automate",
        "automatizar",
        "create",
        "criar",
        "new feature",
        "nova funcionalidade",
        "improvement",
        "melhoria",
        "integrate",
        "integrar",
    ),
}
URGENT = (
    "urgent",
    "urgente",
    "critical",
    "critico",
    "production down",
    "producao parada",
    "immediate",
    "imediato",
    "sev1",
    "p1",
)
HIGH = (
    "important",
    "importante",
    "high priority",
    "alta prioridade",
    "prioridade alta",
    "p2",
    "customer blocked",
    "cliente parado",
)


def plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{4,}", plain(text)))


def suggest(
    text: str, default_type: str, types: dict[str, dict], definitions: list[dict], candidates: list[dict]
) -> dict:
    """Heuristic suggestion: type and priority by key words, custom field options named in the
    text, and probable duplicates by shared words (Jaccard)."""
    flat = plain(text)
    scores = {k: sum(flat.count(w) for w in ws) for k, ws in TYPE_WORDS.items() if k in types}
    best = max(scores, key=scores.get) if scores and max(scores.values()) > 0 else default_type
    priority = 1 if any(w in flat for w in URGENT) else 2 if any(w in flat for w in HIGH) else 3
    fields = {}
    for d in definitions:
        if d["archived"] or d["kind"] not in ("select", "multiselect", "cascade"):
            continue
        named = [o for o in d["options"] if not o["archived"] and plain(o["label"]) in flat]
        tops = [o for o in named if o.get("parent_id") is None]
        if d["kind"] == "select" and tops:
            fields[d["key"]] = tops[0]["id"]
        elif d["kind"] == "multiselect" and tops:
            fields[d["key"]] = [o["id"] for o in tops]
        elif d["kind"] == "cascade" and tops:
            child = next((o["id"] for o in named if o.get("parent_id") == tops[0]["id"]), None)
            fields[d["key"]] = {"parent": tops[0]["id"], "child": child}
    mine = words(text)
    duplicates = []
    for item in candidates:
        theirs = words(f"{item['title']} {item.get('requirement') or ''}")
        if mine and theirs:
            score = len(mine & theirs) / len(mine | theirs)
            if score >= 0.25:
                duplicates.append({"key": item["key"], "title": item["title"], "score": round(score, 2)})
    duplicates.sort(key=lambda d: -d["score"])
    return {"type": best, "priority": priority, "fields": fields, "duplicates": duplicates[:3]}
