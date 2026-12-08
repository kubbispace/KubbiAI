"""Task workspaces' network allowlist (docs/task-workspaces.md §6.1): who may change what, requests
from blocked connections, and the compiled list the egress proxy enforces.

- Platform admin: the organization's frame (registries preset, agent-phase mode, team rules, deny
  list, longest temporary rule) and organization rules.
- Tech lead: rules for the team and its repositories, within the frame; with "approval" their rule
  becomes a request to an admin.
- Developer: no edits; sees the effective list and asks for access from a blocked connection.
- A domain a repository asks for in `.kubbi/workspace.yaml` is only a request, never a grant.
"""

from __future__ import annotations

import time

from kubbiai.platform.operations.domain import egress as rules
from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.events import notification
from kubbiai.platform.shared.domain.time import iso

MAX_BLOCKED_REPORT = 100


def rule_view(rule: dict) -> dict:
    return {
        **{
            k: rule.get(k)
            for k in (
                "id",
                "scope",
                "team_id",
                "repo",
                "host",
                "subdomains",
                "path_prefix",
                "methods",
                "phase",
                "reason",
            )
        },
        "expires_at": iso(rule.get("expires_at")),
        "created_by": rule.get("created_by"),
    }


def request_view(found: dict) -> dict:
    return {
        **{
            k: found[k]
            for k in (
                "id",
                "requested_by",
                "scope",
                "team_id",
                "repo",
                "host",
                "subdomains",
                "path_prefix",
                "methods",
                "phase",
                "duration",
                "days",
                "reason",
                "status",
                "decided_by",
                "note",
                "rule_id",
            )
        },
        "decided_at": iso(found["decided_at"]),
        "created_at": iso(found["created_at"]),
        "approver": rules.approver(found["scope"]),
    }


class EgressService:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, outbox: Outbox | None = None, *, clock=time.time):
        self.uow, self.repo, self.audit, self.outbox, self.clock = uow, repo, audit, outbox, clock
        # Who grants a team's request (its tech leads, else the admins): wired by the composition root.
        self.approvers = lambda team_id: []

    # Policy ---------------------------------------------------------------------------------

    def policy(self) -> dict:
        found = self.repo.policy()
        if found is None:
            return {**rules.DEFAULT_POLICY, "version": 0, "preset_version": rules.PRESET_VERSION}
        return {
            **rules.DEFAULT_POLICY,
            **found["policy"],
            "version": found["version"],
            "preset_version": rules.PRESET_VERSION,
        }

    def set_policy(self, actor: Actor, version: int | None, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden("admin_only")
        current = self.policy()
        expected = current["version"] if version is None else version
        values = rules.validate_policy(body, {k: current[k] for k in rules.DEFAULT_POLICY})
        with self.uow.begin() as tx:
            self.repo.put_policy(tx, values, expected, actor.subject)
            self.audit.record(tx, actor.subject, "egress_policy_changed", {"policy": values})
        return self.policy()

    # Rules ----------------------------------------------------------------------------------

    def _can_write(self, actor: Actor, scope: str, team_id, phase: str, policy: dict) -> str:
        """'rule' (applies now), 'request' (needs an admin) or refuses."""
        if phase in ("agent", "both"):
            if policy["agent"] == "off":
                raise Forbidden("agent_network_off")
            if policy["agent"] == "admin" and not actor.admin:
                return "request" if actor.member_of(team_id) else self._deny()
        if actor.admin:
            return "rule"
        if scope == "organization" or team_id is None or not actor.leads(team_id):
            raise Forbidden()
        if policy["team_rules"] == "no":
            raise Forbidden("team_rules_off")
        return "request" if policy["team_rules"] == "approval" else "rule"

    @staticmethod
    def _deny():
        raise Forbidden()

    def add_rule(self, actor: Actor, body: dict) -> dict:
        policy = self.policy()
        values = rules.validate_rule(body, admin=actor.admin)
        mode = self._can_write(actor, values["scope"], values["team_id"], values["phase"], policy)
        if mode == "request":
            return {"request": self.request(actor, {**body, "scope": values["scope"]}), "rule": None}
        expires = rules.expiry(body.get("duration"), body.get("days"), self.clock(), policy)
        with self.uow.begin() as tx:
            rule_id = self.repo.insert_rule(tx, {**values, "expires_at": expires}, actor.subject)
            self.audit.record(
                tx, actor.subject, "egress_rule_added", {"rule_id": rule_id, **values, "expires_at": expires}
            )
        return {"rule": rule_view(self.repo.rule(rule_id)), "request": None}

    def remove_rule(self, actor: Actor, rule_id: int) -> None:
        found = self.repo.rule(rule_id)
        if found is None:
            raise NotFound("rule_not_found")
        if not (actor.admin or (found["scope"] != "organization" and actor.leads(found["team_id"]))):
            raise Forbidden()
        with self.uow.begin() as tx:
            self.repo.delete_rule(tx, rule_id)
            self.audit.record(
                tx, actor.subject, "egress_rule_removed", {"rule_id": rule_id, "host": found["host"]}
            )

    def list_rules(self, actor: Actor, scope: str | None, query: str, page: int) -> dict:
        if scope is not None and scope not in rules.SCOPES:
            raise Invalid("invalid_rule_scope")
        rows, total = self.repo.list_rules(
            team_ids=None if actor.admin else list(actor.team_ids), scope=scope, query=query[:100], page=page
        )
        return {"data": [rule_view(r) for r in rows], "total": total, "page": page}

    def effective(self, actor: Actor, team_id, repo: str | None) -> dict:
        """What this team's workspaces of this repository may reach, each entry with its source."""
        if team_id is not None and not (actor.admin or actor.member_of(team_id)):
            raise Forbidden()
        policy, now = self.policy(), self.clock()
        found = rules.effective(
            policy, self.repo.rules_for(team_id, repo, now), now, team_id=team_id, repo=repo
        )
        return {
            "data": [rule_view(r) if r.get("created_at") else {**r, "expires_at": None} for r in found],
            "policy": {k: policy[k] for k in ("agent", "team_rules", "preset", "learning", "preset_version")},
        }

    def compiled(self, team_id, repo: str | None) -> dict:
        """For the egress proxy: the decision data of one workspace, no reasons or authors."""
        policy, now = self.policy(), self.clock()
        found = rules.effective(
            policy, self.repo.rules_for(team_id, repo, now), now, team_id=team_id, repo=repo
        )
        keys = ("host", "subdomains", "path_prefix", "methods", "phase")
        return {
            "rules": [{k: r[k] for k in keys} for r in found],
            "deny": sorted(set(policy["deny"]) | set(rules.BUILT_IN_DENY)),
            "learning": bool(policy["learning"]),
        }

    # Requests -------------------------------------------------------------------------------

    def request(self, actor: Actor, body: dict) -> dict:
        """Ask whoever can grant this scope. Members of the team (or anyone, for the organization)."""
        scope = body.get("scope") or "repository"
        team_id = body.get("team_id")
        if scope != "organization" and not (actor.admin or actor.member_of(team_id)):
            raise Forbidden()
        values = rules.validate_rule({**body, "scope": scope}, admin=True)
        policy = self.policy()
        duration = body.get("duration") or "permanent"
        rules.expiry(duration, body.get("days"), self.clock(), policy)  # validated now, applied on approval
        with self.uow.begin() as tx:
            request_id = self.repo.insert_request(
                tx, {**values, "requested_by": actor.subject, "duration": duration, "days": body.get("days")}
            )
            self.audit.record(
                tx,
                actor.subject,
                "egress_access_requested",
                {"request_id": request_id, "host": values["host"]},
            )
            approvers = self.approvers(team_id if scope != "organization" else None)
            if self.outbox is not None and approvers:
                self.outbox.publish(
                    tx,
                    notification(
                        approvers,
                        f"Network access requested: {values['host']}",
                        f"{actor.subject} asks for {values['host']} ({values['phase']}) — {values['reason']}",
                        actor=actor.subject,
                        skip=actor.subject,
                    ),
                )
        return request_view(self.repo.request(request_id))

    def list_requests(self, actor: Actor, status: str | None, page: int) -> dict:
        if status is not None and status not in ("pending", "approved", "denied", "cancelled"):
            raise Invalid("invalid_status")
        team_ids = None if actor.admin else [t for t in actor.team_ids if actor.leads(t)]
        rows, total = self.repo.list_requests(
            status=status, team_ids=team_ids, mine=None if actor.admin else actor.subject, page=page
        )
        return {"data": [request_view(r) for r in rows], "total": total, "page": page}

    def decide(self, actor: Actor, request_id: int, approve: bool, changes: dict, note: str) -> dict:
        """The approver may narrow the rule and shorten its duration; an approval creates the rule."""
        found = self.repo.request(request_id)
        if found is None:
            raise NotFound("request_not_found")
        if found["requested_by"] == actor.subject and not approve:
            status = "cancelled"
        elif rules.approver(found["scope"]) == "admin" or (
            found["phase"] in ("agent", "both") and self.policy()["agent"] != "teams"
        ):
            if not actor.admin:
                raise Forbidden("admin_only")
            status = "approved" if approve else "denied"
        else:
            if not (actor.admin or actor.leads(found["team_id"])):
                raise Forbidden()
            status = "approved" if approve else "denied"
        note = str(note or "")[: rules.REASON_CHARS]
        rule_id = None
        with self.uow.begin() as tx:
            if status == "approved":
                merged = {**found, **{k: v for k, v in changes.items() if v is not None}}
                values = rules.validate_rule(merged, admin=actor.admin)
                expires = rules.expiry(
                    merged.get("duration"), merged.get("days"), self.clock(), self.policy()
                )
                rule_id = self.repo.insert_rule(
                    tx, {**values, "expires_at": expires, "request_id": request_id}, actor.subject
                )
                if found["repo"]:
                    self.repo.forget_blocked(tx, found["repo"], values["host"])
            self.repo.settle_request(tx, request_id, status, actor.subject, note, rule_id)
            self.audit.record(
                tx,
                actor.subject,
                "egress_access_decided",
                {"request_id": request_id, "status": status, "rule_id": rule_id},
            )
            if self.outbox is not None and status in ("approved", "denied"):
                self.outbox.publish(
                    tx,
                    notification(
                        [found["requested_by"]],
                        f"Network access {status}: {found['host']}",
                        note or found["reason"],
                        actor=actor.subject,
                        skip=actor.subject,
                    ),
                )
        return request_view(self.repo.request(request_id))

    # Blocked connections --------------------------------------------------------------------

    def report_blocked(self, team_id, repo: str, items: list) -> int:
        """From the egress proxy (runner token): connections it refused, aggregated."""
        if not isinstance(items, list) or len(items) > MAX_BLOCKED_REPORT:
            raise Invalid("invalid_report")
        clean = []
        for item in items:
            if not isinstance(item, dict):
                raise Invalid("invalid_report")
            try:
                host = rules.validate_host(item.get("host"))
            except Invalid:
                continue  # an IP or private name: never a rule anyway
            phase = item.get("phase") if item.get("phase") in ("prepare", "agent") else "agent"
            port = item.get("port") if isinstance(item.get("port"), int) and 0 < item["port"] < 65536 else 443
            clean.append(
                {
                    "team_id": team_id,
                    "repo": repo,
                    "host": host,
                    "port": port,
                    "method": str(item.get("method") or "CONNECT").upper()[:10],
                    "path": str(item.get("path") or "")[:300] or None,
                    "phase": phase,
                    "step": str(item.get("step") or "")[:200] or None,
                }
            )
        with self.uow.begin() as tx:
            self.repo.record_blocked(tx, clean, self.clock())
        return len(clean)

    def observed(self, actor: Actor, team_id, repo: str, page: int) -> dict:
        if not (actor.admin or actor.member_of(team_id)):
            raise Forbidden()
        rows, total = self.repo.blocked(team_id, repo, page)
        return {
            "data": [
                {
                    **{k: r[k] for k in ("id", "host", "port", "method", "path", "phase", "step", "count")},
                    "first_seen": iso(r["first_seen"]),
                    "last_seen": iso(r["last_seen"]),
                    "suggestion": rules.narrowest(r["host"], r["path"], r["method"]),
                }
                for r in rows
            ],
            "total": total,
            "page": page,
        }
