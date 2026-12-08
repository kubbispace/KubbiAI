"""Card, product and stats views of the work API (the HTTP contract of docs/plataforma.md)."""

from __future__ import annotations

import json

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.roles import EXECUTORS, REVIEWERS, ROLES
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.workflow import Workflow
from kubbiai.platform.work.domain.spec import validate_spec
from kubbiai.platform.work.domain.stages import STAGE_IDS, checks_summary


def artifact(row, directory=None) -> dict:
    content = row["content"]
    if row["kind"] == "dev_evidence":
        content = json.loads(content)
    return {
        "id": row["id"],
        "kind": row["kind"],
        "version": row["version"],
        "content": content,
        "author": row["author"],
        "author_person": directory.view(row["author"]) if directory else None,
        "created_at": iso(row["created_at"]),
    }


class WorkViews:
    def __init__(self, workflow: Workflow):
        self.flow, self.repo = workflow, workflow.repo

    def catalog(self) -> tuple[dict, dict]:
        products = {p["id"]: p for p in self.repo.products()}
        teams = {t["id"]: t for t in self.flow.teams.teams(archived=True)}
        return products, teams

    @staticmethod
    def summary(card, products, teams, directory=None) -> dict:
        product = products.get(card["product_id"])
        team = teams.get(card["team_id"])
        return {
            "key": card["key"],
            "title": card["title"],
            "stage": card["stage"],
            "status_detail": card["status_detail"],
            "product": {"id": product["id"], "key": product["key"], "name": product["name"]}
            if product
            else None,
            "team": {"id": team["id"], "name": team["name"], "github_org": team["github_org"]}
            if team
            else None,
            "repo": card["repo"],
            "requester": card["requester"],
            "requester_person": directory.view(card["requester"]) if directory else None,
            "created_at": iso(card["created_at"]),
            "updated_at": iso(card["updated_at"]),
            "pr_url": card["pr_url"],
            "checks_summary": card.get("checks_summary") or checks_summary(),
        }

    def cards(self, actor: Actor, *, stage=None, product_id=None, team_id=None, mine=False) -> dict:
        rows = self.repo.visible_cards(
            actor.subject,
            actor.admin,
            actor.team_ids,
            stage=stage,
            product_id=product_id,
            team_id=team_id,
            mine=mine,
        )
        products, teams = self.catalog()
        directory = self.flow.teams.directory()
        return {"data": [self.summary(r, products, teams, directory) for r in rows]}

    def detail(self, actor: Actor, card: dict) -> dict:
        products, teams = self.catalog()
        rows = self.repo.artifacts(card["id"])
        latest = {}
        for item in rows:
            latest.setdefault(item["kind"], item)
        spec = latest.get("spec")
        checks = self.repo.checks(card["id"])
        directory = self.flow.teams.directory()
        timeline = self.flow.audit.timeline(card["id"])
        # Everyone who appears on the card: requester, team members and whoever acted on it.
        subjects = [card["requester"], *(e["actor"] for e in timeline)]
        if card["team_id"] is not None:
            subjects += self.flow.teams.team_subjects(card["team_id"], ROLES)
        return {
            **self.summary(
                {**card, "checks_summary": checks_summary(c["status"] for c in checks)},
                products,
                teams,
                directory,
            ),
            "people": {s: directory.view(s) for s in dict.fromkeys(subjects)},
            "requirement": card["requirement"],
            "jira_key": card["jira_key"],
            "artifacts": {
                kind: (artifact(latest[kind], directory) if kind in latest else None)
                for kind in ("spec", "plan", "dev_evidence")
            },
            "artifact_history": [artifact(r, directory) for r in rows],
            "criteria": [
                {"id": c.id, "text": c.text, "verification": c.verification}
                for c in (validate_spec(spec["content"]).criteria if spec else [])
            ],
            "checks": [
                {k: (iso(v) if k == "updated_at" else v) for k, v in check.items() if k != "card_id"}
                for check in checks
            ],
            "prs": [
                {
                    "number": pr["number"],
                    "url": pr["url"],
                    "state": "merged" if pr["merged"] else pr["state"],
                    "draft": pr["draft"],
                    "head_ref": pr["head_ref"],
                    "head_sha": pr["head_sha"],
                    "repo": pr["repo"],
                }
                for pr in self.flow.repositories.pull_requests(card["id"])
            ],
            "github": self.flow.github(card),
            "release_approved": card["release_approved"],
            "runs": [{**run, "card_key": card["key"]} for run in self.flow.runs.card_runs(card["id"])],
            "events": [
                {
                    "id": e["id"],
                    "actor": e["actor"],
                    "actor_person": directory.view(e["actor"]),
                    "type": e["type"],
                    "data": e["data"],
                    "created_at": iso(e["created_at"]),
                }
                for e in timeline
            ],
            "allowed_actions": self.flow.actions_for(actor, card),
        }

    def products(self) -> dict:
        teams = {t["id"]: t for t in self.flow.teams.teams(archived=True)}
        return {"data": [self.product(p, teams) for p in self.repo.products()]}

    @staticmethod
    def product(product, teams) -> dict:
        team = teams.get(product["team_id"])
        return {
            **product,
            "team": {"id": team["id"], "name": team["name"]} if team else None,
            "created_at": iso(product["created_at"]),
        }

    def stats(self, actor: Actor) -> dict:
        counts = self.repo.stage_counts(actor.subject, actor.admin, actor.team_ids)
        return {
            "by_stage": {stage: counts.get(stage, 0) for stage in STAGE_IDS},
            "my_pending": self.repo.pending_count(
                [t for t, r in actor.roles.items() if r in REVIEWERS],
                [t for t, r in actor.roles.items() if r in EXECUTORS],
            ),
        }
