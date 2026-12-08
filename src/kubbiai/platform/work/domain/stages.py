"""The fixed stages of the pipeline (this version) and the check statuses."""

from __future__ import annotations

STAGES = (
    {
        "id": "requisito",
        "name": "Requirement",
        "kind": "human",
        "gate": "AI starts refinement as soon as the requirement is submitted",
    },
    {
        "id": "refinamento",
        "name": "AI Refinement",
        "kind": "ai",
        "gate": "AI delivers the specification with all sections and acceptance criteria",
    },
    {
        "id": "revisao",
        "name": "Team Review",
        "kind": "human",
        "gate": "Team PO or tech lead approves the spec; requesting changes returns it to refinement",
    },
    {
        "id": "execucao",
        "name": "Team AI Execution",
        "kind": "ai",
        "gate": "Team AI delivers the plan and an engineer links the PR",
    },
    {
        "id": "quality_gate",
        "name": "Quality gate",
        "kind": "automatic",
        "gate": "tests, SAST, and code review passed",
    },
    {
        "id": "dev",
        "name": "Dev deploy & tests",
        "kind": "automatic",
        "gate": "dev evidence with all verification criteria passing",
    },
    {
        "id": "aprovacao",
        "name": "Approval",
        "kind": "human",
        "gate": "Team PO or tech lead approves production release",
    },
    {"id": "concluido", "name": "Done", "kind": "terminal", "gate": ""},
    {"id": "cancelado", "name": "Cancelled", "kind": "terminal", "gate": ""},
)
STAGE_IDS = tuple(s["id"] for s in STAGES)
TERMINAL = ("concluido", "cancelado")
AI_STAGES = {"refinamento": "refinement", "execucao": "execution"}
REQUIRED_CHECKS = ("tests", "sast", "review")
CHECK_STATUSES = ("pass", "fail", "pending")


def checks_summary(statuses=()) -> dict[str, int]:
    summary = dict.fromkeys(CHECK_STATUSES, 0)
    for status in statuses:
        summary[status] += 1
    return summary


def expected_stage(kind: str) -> str:
    """The stage an AI run of this kind belongs to."""
    return "refinamento" if kind == "refinement" else "execucao"
