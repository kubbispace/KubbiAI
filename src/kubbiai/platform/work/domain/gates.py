"""Gates between stages (pure): manual quality gate, dev evidence and the GitHub-driven gate."""

from __future__ import annotations

import json

from kubbiai.platform.work.domain.spec import Criterion
from kubbiai.platform.work.domain.stages import REQUIRED_CHECKS

PASSING = ("success", "neutral", "skipped")


def quality_gate_passed(card_checks: list[dict]) -> bool:
    """Without GitHub: the required checks tests, sast and review all pass."""
    status = {c["name"]: c["status"] for c in card_checks}
    return all(status.get(name) == "pass" for name in REQUIRED_CHECKS)


def dev_gate(criteria: list[Criterion], evidence: dict | None) -> tuple[bool, list[str]]:
    """All `verificação: dev` criteria pass in the latest evidence. Returns the ones still open."""
    if evidence is None:
        return False, [c.id for c in criteria if c.verification == "dev"]
    results = {r["criterion"]: r["status"] for r in evidence.get("results", [])}
    open_items = [c.id for c in criteria if c.verification == "dev" and results.get(c.id) != "pass"]
    return not open_items, open_items


def current_head(prs: list[dict]) -> str | None:
    live = [p for p in prs if p["state"] == "open" or p["merged"]]
    return live[-1]["head_sha"] if live else None


def github_gate(
    prs: list[dict], checks: list[dict], dev_workflow: str | None, deploy_sha: str | None
) -> bool:
    """Required GitHub checks of the head SHA all green, the review approved and, with a deploy
    workflow configured, the deploy in dev of that same SHA succeeded."""
    return gate_waiting(prs, checks, dev_workflow, deploy_sha) is None


def gate_waiting(
    prs: list[dict], checks: list[dict], dev_workflow: str | None, deploy_sha: str | None
) -> str | None:
    """What the GitHub quality gate still waits for, in words the team reads on the card."""
    head = current_head(prs)
    if head is None:
        return "Awaiting GitHub PR."
    rows = [r for r in checks if r["source"] == "github" and r["required"]]
    failing = sorted(r["name"] for r in rows if r["status"] == "fail" and r["name"] != "review")
    if failing:
        return "Failing GitHub check: " + ", ".join(failing) + "."
    pending = sorted(
        r["name"] for r in rows if r["name"] != "review" and (r["status"] != "pass" or r["head_sha"] != head)
    )
    if not [r for r in rows if r["name"] != "review"] or pending:
        return "Awaiting GitHub checks" + (": " + ", ".join(pending) if pending else "") + "."
    review = next((r for r in rows if r["name"] == "review"), None)
    if review is None or review["status"] != "pass":
        if review is not None and review["status"] == "fail":
            return "Checks green; code review requested changes."
        return "Checks green; awaiting code review approval."
    if dev_workflow and deploy_sha != head:
        return (
            f'Checks and review approved; awaiting dev deploy workflow "{dev_workflow}" on commit {head[:7]}.'
        )
    return None


def merge_rows(
    current: list[dict], rows: list[dict], required: list[str] | None, verify: str
) -> tuple[list[dict], list[str]]:
    """GitHub checks of a head SHA as card checks: the verify check and review stay out; with branch
    protection only its contexts are required, and a required context not reported yet is pending.
    Returns the new rows and the names that turned to fail."""
    before = {r["name"]: r["status"] for r in current if r["source"] == "github"}
    result, names, failed = [], set(), []
    for item in rows:
        if item["name"] in (verify, "review") or item["name"] in names:
            continue
        names.add(item["name"])
        result.append({**item, "required": required is None or item["name"] in required})
        if item["status"] == "fail" and before.get(item["name"]) != "fail":
            failed.append(item["name"])
    result.extend(
        {"name": name, "status": "pending", "url": None, "summary": None, "required": True}
        for name in required or []
        if name not in names and name not in (verify, "review")
    )
    return result, failed


def review_status(state: str) -> str:
    return {"approved": "pass", "changes_requested": "fail"}.get(state, "pending")


def verify_results(conclusion: str, text: str | None) -> list[dict] | None:
    """The verify check's output.text carries `{results: [{criterion, status, detail}]}`."""
    if conclusion not in PASSING:
        return None
    try:
        data = json.loads(text or "")
        return [
            {
                "criterion": str(r["criterion"])[:10],
                "status": "pass" if r["status"] == "pass" else "fail",
                "detail": str(r.get("detail", ""))[:2000],
            }
            for r in data["results"][:100]
        ]
    except (ValueError, KeyError, TypeError):
        return None
