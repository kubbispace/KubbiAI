"""Application service for KubbiAI's native Security Surface & Dual-Graph engine.

Unifies:
- Asset Graph (populated automatically from OCSF alerts via Outbox, manual registration,
  scope-authorized passive DNS/TLS/HTTP enrichment, and hybrid ARTEX sync);
- Investigation / Exploration Graph + Coverage Ledger + Operator Side-Questions;
- Immutable Evidence Store (SHA-256 receipts with header redaction);
- Findings Registry + HITL-gated Verification Retests (agents can never self-approve);
- Native Chat/Agent tools for SOC triage and AppSec remediation.
"""

from __future__ import annotations

import asyncio
import time

from kubbiai.platform.operations.domain import security_surface as rules
from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

_SEVERITY_RISK = {"critical": 90, "high": 70, "medium": 45, "low": 20, "info": 10}
_OCSF_SEVERITY = {5: "critical", 6: "critical", 4: "high", 3: "medium", 2: "low", 1: "info", 0: "low"}
_OCSF_STATUS = {
    "pending": "open",
    "new": "open",
    "in_progress": "in_progress",
    "confirmed": "confirmed",
    "resolved": "verified_fixed",
    "fixed": "verified_fixed",
    "closed": "verified_fixed",
    "false_positive": "false_positive",
    "ignored": "risk_accepted",
    "duplicate": "false_positive",
    "risk_accepted": "risk_accepted",
}


class SecuritySurfaceService:
    def __init__(
        self,
        uow: UnitOfWork,
        repo,
        audit: Audit,
        enricher,
        *,
        demo: bool = False,
        clock=time.time,
    ):
        self.uow, self.repo, self.audit, self.enricher = uow, repo, audit, enricher
        self.demo, self.clock = demo, clock
        # Ports wired by app.py (composition root):
        self.teams = None  # team(team_id), teams()
        self.artex_bridge = None  # async pull(actor, team_id) -> {assets, findings}, has_connection(actor)

    # Authorization helpers ------------------------------------------------------------------

    def _visible_teams(self, actor: Actor, team_id: int | None = None) -> list[int] | None:
        if team_id is not None:
            if not actor.admin and not actor.member_of(team_id):
                raise Forbidden("team_access_denied")
            return [team_id]
        if actor.admin:
            return None
        return list(actor.team_ids)

    def _require_team(self, actor: Actor, team_id: int, *, lead: bool = False):
        if not isinstance(team_id, int) or team_id <= 0:
            raise Invalid("team_id_required")
        if self.teams is not None and self.teams.team(team_id) is None:
            raise Invalid("unknown_team")
        if actor.admin:
            return
        if lead:
            if actor.role(team_id) not in ("tech_lead", "po"):
                raise Forbidden("lead_or_admin_required")
        elif not actor.member_of(team_id):
            raise Forbidden("team_access_denied")

    def _visible_asset(self, actor: Actor, asset_id: int) -> dict:
        found = self.repo.asset(asset_id)
        if found is None or (not actor.admin and not actor.member_of(found["team_id"])):
            raise NotFound("asset_not_found")
        return found

    def _visible_finding(self, actor: Actor, finding_id: int) -> dict:
        found = self.repo.finding(finding_id)
        if found is None or (not actor.admin and not actor.member_of(found["team_id"])):
            raise NotFound("finding_not_found")
        return found

    def _visible_investigation(self, actor: Actor, investigation_id: int) -> dict:
        found = self.repo.investigation(investigation_id)
        if found is None or (not actor.admin and not actor.member_of(found["team_id"])):
            raise NotFound("investigation_not_found")
        return found

    # Views ----------------------------------------------------------------------------------

    @staticmethod
    def _scope_view(row: dict) -> dict:
        return {**row, "created_at": iso(row["created_at"])}

    @staticmethod
    def _asset_view(row: dict, finding_counts: dict[int, int] | None = None) -> dict:
        return {
            **row,
            "findings_count": (finding_counts or {}).get(row["id"], 0),
            "first_seen_at": iso(row["first_seen_at"]),
            "last_seen_at": iso(row["last_seen_at"]),
        }

    @staticmethod
    def _evidence_view(row: dict) -> dict:
        return {**row, "created_at": iso(row["created_at"])}

    @staticmethod
    def _finding_view(row: dict, assets_by_id: dict[int, dict] | None = None) -> dict:
        asset = (assets_by_id or {}).get(row["asset_id"]) if row.get("asset_id") else None
        return {
            **row,
            "asset": (
                {"id": asset["id"], "type": asset["type"], "value": asset["value"], "edge": asset.get("edge")}
                if asset
                else None
            ),
            "created_at": iso(row["created_at"]),
            "updated_at": iso(row["updated_at"]),
        }

    @staticmethod
    def _verification_view(row: dict) -> dict:
        return {
            **row,
            "created_at": iso(row["created_at"]),
            "decided_at": iso(row.get("decided_at")),
        }

    @staticmethod
    def _node_view(row: dict) -> dict:
        return {
            **row,
            "created_at": iso(row["created_at"]),
            "answered_at": iso(row.get("answered_at")),
        }

    @staticmethod
    def _investigation_view(row: dict, nodes: list[dict] | None = None) -> dict:
        coverage = rules.compute_coverage(nodes or [])
        return {
            **row,
            "coverage": coverage,
            "created_at": iso(row["created_at"]),
            "updated_at": iso(row["updated_at"]),
        }

    # Summary --------------------------------------------------------------------------------

    def summary(self, actor: Actor, team_id: int | None = None) -> dict:
        team_ids = self._visible_teams(actor, team_id)
        assets = self.repo.assets(team_ids, limit=500)
        findings = self.repo.findings(team_ids, limit=500)
        invs = self.repo.investigations(team_ids, limit=200)
        pending_v = self.repo.verifications(team_ids, status="pending_approval")
        open_q = self.repo.open_questions(team_ids)
        scopes = self.repo.scopes(team_ids)

        by_type: dict[str, int] = {}
        for a in assets:
            by_type[a["type"]] = by_type.get(a["type"], 0) + 1
        by_sev: dict[str, int] = {}
        open_findings = 0
        for f in findings:
            if f["status"] not in ("verified_fixed", "false_positive", "risk_accepted"):
                open_findings += 1
                by_sev[f["severity"]] = by_sev.get(f["severity"], 0) + 1
        return {
            "assets_total": len(assets),
            "assets_by_type": by_type,
            "findings_total": len(findings),
            "findings_open": open_findings,
            "findings_by_severity": by_sev,
            "investigations_total": len(invs),
            "investigations_active": sum(1 for i in invs if i["status"] != "closed"),
            "pending_verifications": len(pending_v),
            "open_questions": len(open_q),
            "scopes_total": len(scopes),
            "artex_connected": bool(
                self.artex_bridge is not None and self.artex_bridge.has_connection(actor)
            ),
        }

    # Target Scopes (Allowlist / Denylist) ---------------------------------------------------

    def list_scopes(self, actor: Actor, team_id: int | None = None) -> dict:
        team_ids = self._visible_teams(actor, team_id)
        return {"data": [self._scope_view(r) for r in self.repo.scopes(team_ids)]}

    def create_scope(self, actor: Actor, body: dict) -> dict:
        team_id = body.get("team_id")
        self._require_team(actor, team_id, lead=True)
        kind, pattern, effect = rules.normalize_scope(
            body.get("kind"), body.get("pattern"), body.get("effect", "allow")
        )
        edge = str(body.get("edge") or "").strip().lower() or None
        notes = " ".join(str(body.get("notes") or "").split())[:300] or None
        now = self.clock()
        with self.uow.begin() as tx:
            scope_id = self.repo.add_scope(
                tx,
                {
                    "team_id": team_id,
                    "edge": edge,
                    "kind": kind,
                    "pattern": pattern,
                    "effect": effect,
                    "notes": notes,
                    "created_by": actor.subject,
                    "created_at": now,
                },
            )
            self.audit.record(
                tx,
                actor.subject,
                "security_scope_created",
                {"scope_id": scope_id, "team_id": team_id, "effect": effect, "pattern": pattern},
            )
        return self._scope_view(self.repo.scope(scope_id))

    def delete_scope(self, actor: Actor, scope_id: int) -> None:
        found = self.repo.scope(scope_id)
        if found is None:
            raise NotFound("scope_not_found")
        self._require_team(actor, found["team_id"], lead=True)
        with self.uow.begin() as tx:
            self.repo.delete_scope(tx, scope_id)
            self.audit.record(tx, actor.subject, "security_scope_deleted", {"scope_id": scope_id})

    def check_scope(self, actor: Actor, body: dict) -> dict:
        team_id = body.get("team_id")
        team_ids = self._visible_teams(actor, team_id)
        target = str(body.get("target") or "").strip()
        decision = rules.check_target_scope(target, self.repo.scopes(team_ids), allow_demo_nets=self.demo)
        return {
            "target": target,
            "allowed": decision.allowed,
            "reason": decision.reason,
            "matched_scope_id": decision.matched_scope_id,
            "matched_pattern": decision.matched_pattern,
        }

    # Asset Graph ----------------------------------------------------------------------------

    def list_assets(
        self,
        actor: Actor,
        *,
        team_id: int | None = None,
        asset_type: str | None = None,
        edge: str | None = None,
        q: str | None = None,
    ) -> dict:
        team_ids = self._visible_teams(actor, team_id)
        rows = self.repo.assets(team_ids, asset_type=asset_type, edge=edge, query_text=q)
        findings = self.repo.findings(team_ids, limit=500)
        counts: dict[int, int] = {}
        for f in findings:
            if f.get("asset_id") and f["status"] not in ("verified_fixed", "false_positive", "risk_accepted"):
                counts[f["asset_id"]] = counts.get(f["asset_id"], 0) + 1
        return {"data": [self._asset_view(r, counts) for r in rows]}

    def asset_graph(self, actor: Actor, team_id: int | None = None) -> dict:
        team_ids = self._visible_teams(actor, team_id)
        nodes = self.list_assets(actor, team_id=team_id)["data"]
        node_ids = {n["id"] for n in nodes}
        edges = [
            {**e, "created_at": iso(e["created_at"])}
            for e in self.repo.asset_edges(team_ids)
            if e["src_asset_id"] in node_ids and e["dst_asset_id"] in node_ids
        ]
        return {"nodes": nodes, "edges": edges}

    def create_asset(self, actor: Actor, body: dict) -> dict:
        team_id = body.get("team_id")
        self._require_team(actor, team_id)
        asset_type, canonical = rules.normalize_asset(body.get("type"), body.get("value"))
        edge = str(body.get("edge") or "").strip().lower() or None
        source = str(body.get("source") or "manual").strip()[:40]
        attrs = body.get("attrs") if isinstance(body.get("attrs"), dict) else {}
        now = self.clock()
        fp = rules.asset_fingerprint(team_id, asset_type, canonical)
        with self.uow.begin() as tx:
            asset_id = self.repo.upsert_asset(
                tx,
                {
                    "team_id": team_id,
                    "edge": edge,
                    "type": asset_type,
                    "value": canonical,
                    "fingerprint": fp,
                    "source": source,
                    "attrs": attrs,
                    "risk_score": int(body.get("risk_score") or 0),
                    "first_seen_at": now,
                    "last_seen_at": now,
                },
            )
            parent_id = body.get("parent_asset_id")
            if isinstance(parent_id, int) and parent_id > 0:
                edge_kind = str(body.get("edge_kind") or "related").strip().lower()
                if edge_kind not in rules.EDGE_KINDS:
                    raise Invalid("invalid_edge_kind")
                self.repo.upsert_asset_edge(
                    tx,
                    {
                        "team_id": team_id,
                        "src_asset_id": parent_id,
                        "dst_asset_id": asset_id,
                        "kind": edge_kind,
                        "attrs": {},
                        "created_at": now,
                    },
                )
            self.audit.record(
                tx,
                actor.subject,
                "security_asset_upserted",
                {"asset_id": asset_id, "type": asset_type, "value": canonical},
            )
        return self._asset_view(self.repo.asset(asset_id))

    async def enrich_asset(self, actor: Actor, asset_id: int) -> dict:
        """Runs scope-gated passive DNS/TLS/HTTP enrichment and stores an Evidence Receipt."""
        asset = await asyncio.to_thread(self._visible_asset, actor, asset_id)
        scopes = await asyncio.to_thread(self.repo.scopes, [asset["team_id"]])
        decision = rules.check_target_scope(asset["value"], scopes, allow_demo_nets=self.demo)
        if not decision.allowed:
            raise Forbidden(f"target_out_of_scope:{decision.reason}")

        telemetry = await self.enricher.enrich(asset)
        payload = rules.sanitize_evidence_payload(telemetry)
        digest = rules.evidence_digest(payload)
        now = self.clock()

        def persist():
            created_edges = 0
            with self.uow.begin() as tx:
                attrs = {
                    **(asset.get("attrs") or {}),
                    "dns": {"ips": telemetry.get("resolved_ips") or []},
                    **({"http": telemetry["http"]} if telemetry.get("http") else {}),
                    **({"tls": telemetry["tls"]} if telemetry.get("tls") else {}),
                    "enriched_at": iso(now),
                }
                self.repo.update_asset(tx, asset["id"], {"attrs": attrs, "last_seen_at": now})
                for ip_val in telemetry.get("resolved_ips") or []:
                    if asset["type"] == "ip" and ip_val == asset["value"]:
                        continue
                    try:
                        ip_type, ip_canon = rules.normalize_asset("ip", ip_val)
                    except Invalid:
                        continue
                    ip_id = self.repo.upsert_asset(
                        tx,
                        {
                            "team_id": asset["team_id"],
                            "edge": asset.get("edge"),
                            "type": ip_type,
                            "value": ip_canon,
                            "fingerprint": rules.asset_fingerprint(asset["team_id"], ip_type, ip_canon),
                            "source": "enrichment",
                            "attrs": {"resolved_from": asset["value"]},
                            "risk_score": 0,
                            "first_seen_at": now,
                            "last_seen_at": now,
                        },
                    )
                    self.repo.upsert_asset_edge(
                        tx,
                        {
                            "team_id": asset["team_id"],
                            "src_asset_id": asset["id"],
                            "dst_asset_id": ip_id,
                            "kind": "resolves",
                            "attrs": {"via": "dns"},
                            "created_at": now,
                        },
                    )
                    created_edges += 1
                evidence_id = self.repo.add_evidence(
                    tx,
                    {
                        "team_id": asset["team_id"],
                        "asset_id": asset["id"],
                        "investigation_id": None,
                        "finding_id": None,
                        "kind": "dns_tls_snapshot",
                        "title": f"DNS/TLS/HTTP enrichment · {asset['value']}"[:200],
                        "summary": str(telemetry.get("summary") or "")[:500],
                        "payload": payload,
                        "content_sha256": digest,
                        "created_by": actor.subject,
                        "created_at": now,
                    },
                )
                self.audit.record(
                    tx,
                    actor.subject,
                    "security_asset_enriched",
                    {"asset_id": asset["id"], "evidence_id": evidence_id, "edges": created_edges},
                )
                return evidence_id, created_edges

        evidence_id, created_edges = await asyncio.to_thread(persist)
        refreshed = await asyncio.to_thread(self.repo.asset, asset["id"])
        evidence = await asyncio.to_thread(self.repo.evidence_one, evidence_id)
        return {
            "asset": self._asset_view(refreshed),
            "evidence": self._evidence_view(evidence),
            "edges_created": created_edges,
        }

    # Evidence Store -------------------------------------------------------------------------

    def list_evidence(
        self,
        actor: Actor,
        *,
        team_id: int | None = None,
        asset_id: int | None = None,
        finding_id: int | None = None,
        investigation_id: int | None = None,
    ) -> dict:
        team_ids = self._visible_teams(actor, team_id)
        rows = self.repo.evidence_list(
            team_ids, asset_id=asset_id, finding_id=finding_id, investigation_id=investigation_id
        )
        return {"data": [self._evidence_view(r) for r in rows]}

    def create_evidence(self, actor: Actor, body: dict) -> dict:
        team_id = body.get("team_id")
        self._require_team(actor, team_id)
        kind = str(body.get("kind") or "note").strip().lower()
        if kind not in rules.EVIDENCE_KINDS:
            raise Invalid("invalid_evidence_kind")
        title = " ".join(str(body.get("title") or "").split())[:200]
        if not title:
            raise Invalid("title_required")
        summary = " ".join(str(body.get("summary") or "").split())[:500] or None
        payload = rules.sanitize_evidence_payload(body.get("payload") or {})
        digest = rules.evidence_digest(payload)
        now = self.clock()
        with self.uow.begin() as tx:
            ev_id = self.repo.add_evidence(
                tx,
                {
                    "team_id": team_id,
                    "asset_id": body.get("asset_id"),
                    "investigation_id": body.get("investigation_id"),
                    "finding_id": body.get("finding_id"),
                    "kind": kind,
                    "title": title,
                    "summary": summary,
                    "payload": payload,
                    "content_sha256": digest,
                    "created_by": actor.subject,
                    "created_at": now,
                },
            )
            self.audit.record(
                tx, actor.subject, "security_evidence_recorded", {"evidence_id": ev_id, "kind": kind}
            )
        return self._evidence_view(self.repo.evidence_one(ev_id))

    # Findings & HITL Verifications ----------------------------------------------------------

    def list_findings(
        self,
        actor: Actor,
        *,
        team_id: int | None = None,
        severity: str | None = None,
        status: str | None = None,
        asset_id: int | None = None,
        q: str | None = None,
    ) -> dict:
        team_ids = self._visible_teams(actor, team_id)
        rows = self.repo.findings(team_ids, severity=severity, status=status, asset_id=asset_id, query_text=q)
        assets = {a["id"]: a for a in self.repo.assets(team_ids, limit=500)}
        verifications = self.repo.verifications(team_ids)
        v_by_finding: dict[int, list[dict]] = {}
        for v in verifications:
            v_by_finding.setdefault(v["finding_id"], []).append(self._verification_view(v))
        data = []
        for f in rows:
            view = self._finding_view(f, assets)
            view["verifications"] = v_by_finding.get(f["id"], [])
            data.append(view)
        return {"data": data}

    def get_finding(self, actor: Actor, finding_id: int) -> dict:
        found = self._visible_finding(actor, finding_id)
        assets = {found["asset_id"]: self.repo.asset(found["asset_id"])} if found.get("asset_id") else {}
        view = self._finding_view(found, {k: v for k, v in assets.items() if v is not None})
        view["evidence"] = [
            self._evidence_view(e) for e in self.repo.evidence_list([found["team_id"]], finding_id=finding_id)
        ]
        view["verifications"] = [
            self._verification_view(v)
            for v in self.repo.verifications([found["team_id"]], finding_id=finding_id)
        ]
        if found.get("investigation_id"):
            inv = self.repo.investigation(found["investigation_id"])
            if inv:
                nodes = self.repo.investigation_nodes(inv["id"])
                view["investigation"] = self._investigation_view(inv, nodes)
        return view

    def create_finding(self, actor: Actor, body: dict) -> dict:
        team_id = body.get("team_id")
        self._require_team(actor, team_id)
        title = " ".join(str(body.get("title") or "").split())[:240]
        if not title:
            raise Invalid("title_required")
        severity = str(body.get("severity") or "medium").strip().lower()
        if severity not in rules.FINDING_SEVERITIES:
            raise Invalid("invalid_severity")
        status = str(body.get("status") or "open").strip().lower()
        if status not in rules.FINDING_STATUSES:
            raise Invalid("invalid_status")
        poe_level = int(body.get("poe_level") if body.get("poe_level") is not None else 1)
        if not 0 <= poe_level <= 3:
            raise Invalid("invalid_poe_level")
        now = self.clock()
        with self.uow.begin() as tx:
            fid = self.repo.add_finding(
                tx,
                {
                    "team_id": team_id,
                    "asset_id": body.get("asset_id"),
                    "investigation_id": body.get("investigation_id"),
                    "work_item_key": (str(body.get("work_item_key") or "").strip()[:32] or None),
                    "external_source": (str(body.get("external_source") or "").strip()[:40] or None),
                    "external_id": (str(body.get("external_id") or "").strip()[:200] or None),
                    "title": title,
                    "vuln_class": (str(body.get("vuln_class") or "").strip()[:120] or None),
                    "severity": severity,
                    "status": status,
                    "poe_level": poe_level,
                    "summary": str(body.get("summary") or title)[:4000],
                    "counterevidence": (str(body.get("counterevidence") or "").strip()[:4000] or None),
                    "remediation_md": (str(body.get("remediation_md") or "").strip()[:8000] or None),
                    "created_by": actor.subject,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            if body.get("asset_id"):
                asset = self.repo.asset(body["asset_id"])
                if asset is not None:
                    self.repo.update_asset(
                        tx,
                        asset["id"],
                        {"risk_score": max(int(asset.get("risk_score") or 0), _SEVERITY_RISK[severity])},
                    )
            self.audit.record(
                tx, actor.subject, "security_finding_created", {"finding_id": fid, "severity": severity}
            )
        return self.get_finding(actor, fid)

    def patch_finding(self, actor: Actor, finding_id: int, body: dict) -> dict:
        found = self._visible_finding(actor, finding_id)
        changes: dict = {}
        if "status" in body and body["status"] is not None:
            status = str(body["status"]).strip().lower()
            if status not in rules.FINDING_STATUSES:
                raise Invalid("invalid_status")
            changes["status"] = status
        if "severity" in body and body["severity"] is not None:
            severity = str(body["severity"]).strip().lower()
            if severity not in rules.FINDING_SEVERITIES:
                raise Invalid("invalid_severity")
            changes["severity"] = severity
        if "poe_level" in body and body["poe_level"] is not None:
            poe = int(body["poe_level"])
            if not 0 <= poe <= 3:
                raise Invalid("invalid_poe_level")
            changes["poe_level"] = poe
        if "counterevidence" in body:
            changes["counterevidence"] = str(body["counterevidence"] or "").strip()[:4000] or None
        if "remediation_md" in body:
            changes["remediation_md"] = str(body["remediation_md"] or "").strip()[:8000] or None
        if "work_item_key" in body:
            changes["work_item_key"] = str(body["work_item_key"] or "").strip()[:32] or None
        if not changes:
            raise Invalid("nothing_to_update")
        changes["updated_at"] = self.clock()
        with self.uow.begin() as tx:
            self.repo.update_finding(tx, found["id"], changes)
            self.audit.record(
                tx, actor.subject, "security_finding_updated", {"finding_id": found["id"], **changes}
            )
        return self.get_finding(actor, found["id"])

    def request_verification(
        self, actor: Actor, finding_id: int, body: dict, *, by_agent: bool = False
    ) -> dict:
        """Queues a HITL-gated verification retest (always pending_approval until a human decides)."""
        found = self._visible_finding(actor, finding_id)
        notes = " ".join(str(body.get("notes") or "Post-fix / post-mitigation verification").split())[:500]
        now = self.clock()
        with self.uow.begin() as tx:
            vid = self.repo.add_verification(
                tx,
                {
                    "team_id": found["team_id"],
                    "finding_id": found["id"],
                    "requested_by": actor.subject,
                    "by_agent": bool(by_agent),
                    "status": "pending_approval",
                    "approved_by": None,
                    "notes": notes,
                    "evidence_id": None,
                    "artex_call_id": None,
                    "created_at": now,
                    "decided_at": None,
                },
            )
            self.audit.record(
                tx,
                actor.subject,
                "security_verification_requested",
                {"verification_id": vid, "finding_id": found["id"], "by_agent": bool(by_agent)},
            )
        return self._verification_view(self.repo.verification(vid))

    async def approve_verification(
        self, actor: Actor, verification_id: int, body: dict | None = None, *, by_agent: bool = False
    ) -> dict:
        """Human-only approval: runs passive scope-gated verification and records an Evidence Receipt."""
        if by_agent:
            raise Forbidden("agents_cannot_approve")
        ver = await asyncio.to_thread(self.repo.verification, verification_id)
        if ver is None or (not actor.admin and not actor.member_of(ver["team_id"])):
            raise NotFound("verification_not_found")
        if ver["status"] != "pending_approval":
            raise Conflict("verification_already_decided")
        finding = await asyncio.to_thread(self.repo.finding, ver["finding_id"])
        if finding is None:
            raise NotFound("finding_not_found")

        outcome_hint = str((body or {}).get("outcome") or "").strip().lower()
        if outcome_hint and outcome_hint not in ("verified_fixed", "still_exposed"):
            raise Invalid("invalid_verification_outcome")

        probe_payload: dict = {
            "finding_id": finding["id"],
            "notes": ver.get("notes"),
            "approved_by": actor.subject,
            "mode": "passive_verification",
        }
        asset = (
            await asyncio.to_thread(self.repo.asset, finding["asset_id"]) if finding.get("asset_id") else None
        )
        if asset is not None:
            scopes = await asyncio.to_thread(self.repo.scopes, [finding["team_id"]])
            decision = rules.check_target_scope(asset["value"], scopes, allow_demo_nets=self.demo)
            probe_payload["scope_decision"] = {"allowed": decision.allowed, "reason": decision.reason}
            if decision.allowed:
                probe_payload["telemetry"] = await self.enricher.enrich(asset)

        final_status = outcome_hint or "verified_fixed"
        sanitized = rules.sanitize_evidence_payload(probe_payload)
        digest = rules.evidence_digest(sanitized)
        now = self.clock()

        def finish():
            with self.uow.begin() as tx:
                ev_id = self.repo.add_evidence(
                    tx,
                    {
                        "team_id": finding["team_id"],
                        "asset_id": finding.get("asset_id"),
                        "investigation_id": finding.get("investigation_id"),
                        "finding_id": finding["id"],
                        "kind": "http_exchange",
                        "title": f"Verification retest ({final_status}) · {finding['title'][:120]}",
                        "summary": f"Approved by {actor.subject}. {ver.get('notes') or ''}"[:500],
                        "payload": sanitized,
                        "content_sha256": digest,
                        "created_by": actor.subject,
                        "created_at": now,
                    },
                )
                self.repo.update_verification(
                    tx,
                    ver["id"],
                    {
                        "status": final_status,
                        "approved_by": actor.subject,
                        "evidence_id": ev_id,
                        "decided_at": now,
                    },
                )
                if final_status == "verified_fixed":
                    self.repo.update_finding(
                        tx, finding["id"], {"status": "verified_fixed", "poe_level": 3, "updated_at": now}
                    )
                self.audit.record(
                    tx,
                    actor.subject,
                    "security_verification_approved",
                    {"verification_id": ver["id"], "finding_id": finding["id"], "status": final_status},
                )
                return ev_id

        await asyncio.to_thread(finish)
        return self._verification_view(await asyncio.to_thread(self.repo.verification, ver["id"]))

    def reject_verification(self, actor: Actor, verification_id: int, *, by_agent: bool = False) -> dict:
        if by_agent:
            raise Forbidden("agents_cannot_approve")
        ver = self.repo.verification(verification_id)
        if ver is None or (not actor.admin and not actor.member_of(ver["team_id"])):
            raise NotFound("verification_not_found")
        if ver["status"] != "pending_approval":
            raise Conflict("verification_already_decided")
        now = self.clock()
        with self.uow.begin() as tx:
            self.repo.update_verification(
                tx, ver["id"], {"status": "rejected", "approved_by": actor.subject, "decided_at": now}
            )
            self.audit.record(
                tx, actor.subject, "security_verification_rejected", {"verification_id": ver["id"]}
            )
        return self._verification_view(self.repo.verification(ver["id"]))

    # Investigation / Exploration Graph + Side-Questions -------------------------------------

    def list_investigations(
        self, actor: Actor, *, team_id: int | None = None, status: str | None = None
    ) -> dict:
        team_ids = self._visible_teams(actor, team_id)
        rows = self.repo.investigations(team_ids, status=status)
        data = [self._investigation_view(r, self.repo.investigation_nodes(r["id"])) for r in rows]
        return {"data": data}

    def get_investigation(self, actor: Actor, investigation_id: int) -> dict:
        inv = self._visible_investigation(actor, investigation_id)
        nodes = self.repo.investigation_nodes(inv["id"])
        edges = self.repo.investigation_edges(inv["id"])
        evidence = self.repo.evidence_list([inv["team_id"]], investigation_id=inv["id"])
        findings = self.repo.findings([inv["team_id"]], investigation_id=inv["id"])
        return {
            **self._investigation_view(inv, nodes),
            "nodes": [self._node_view(n) for n in nodes],
            "edges": [{**e, "created_at": iso(e["created_at"])} for e in edges],
            "evidence": [self._evidence_view(e) for e in evidence],
            "findings": [self._finding_view(f) for f in findings],
        }

    def create_investigation(self, actor: Actor, body: dict) -> dict:
        team_id = body.get("team_id")
        self._require_team(actor, team_id)
        kind = str(body.get("kind") or "soc_incident").strip().lower()
        if kind not in rules.INVESTIGATION_KINDS:
            raise Invalid("invalid_investigation_kind")
        title = " ".join(str(body.get("title") or "").split())[:200]
        goal = str(body.get("goal") or "").strip()[:2000]
        if not title or not goal:
            raise Invalid("title_and_goal_required")
        now = self.clock()
        with self.uow.begin() as tx:
            inv_id = self.repo.add_investigation(
                tx,
                {
                    "team_id": team_id,
                    "work_item_key": (str(body.get("work_item_key") or "").strip()[:32] or None),
                    "kind": kind,
                    "title": title,
                    "goal": goal,
                    "status": "in_progress",
                    "created_by": actor.subject,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            # Seed root goal node in the Exploration Graph.
            self.repo.add_investigation_node(
                tx,
                {
                    "investigation_id": inv_id,
                    "kind": "goal",
                    "status": "running",
                    "title": title,
                    "detail": goal,
                    "asset_id": body.get("asset_id"),
                    "evidence_id": None,
                    "answer": None,
                    "answered_by": None,
                    "answered_at": None,
                    "created_by": actor.subject,
                    "created_at": now,
                },
            )
            self.audit.record(
                tx,
                actor.subject,
                "security_investigation_created",
                {"investigation_id": inv_id, "kind": kind},
            )
        return self.get_investigation(actor, inv_id)

    def add_investigation_node(self, actor: Actor, investigation_id: int, body: dict) -> dict:
        inv = self._visible_investigation(actor, investigation_id)
        kind = str(body.get("kind") or "fact").strip().lower()
        if kind not in rules.NODE_KINDS:
            raise Invalid("invalid_node_kind")
        default_status = "pending" if kind == "side_question" else "confirmed"
        status = str(body.get("status") or default_status).strip().lower()
        if status not in rules.NODE_STATUSES:
            raise Invalid("invalid_node_status")
        title = " ".join(str(body.get("title") or "").split())[:200]
        if not title:
            raise Invalid("title_required")
        detail = str(body.get("detail") or "").strip()[:4000] or None
        now = self.clock()
        with self.uow.begin() as tx:
            node_id = self.repo.add_investigation_node(
                tx,
                {
                    "investigation_id": inv["id"],
                    "kind": kind,
                    "status": status,
                    "title": title,
                    "detail": detail,
                    "asset_id": body.get("asset_id"),
                    "evidence_id": body.get("evidence_id"),
                    "answer": None,
                    "answered_by": None,
                    "answered_at": None,
                    "created_by": actor.subject,
                    "created_at": now,
                },
            )
            parent_id = body.get("parent_node_id")
            if isinstance(parent_id, int) and parent_id > 0:
                edge_kind = str(body.get("edge_kind") or "supports").strip().lower()
                if edge_kind not in rules.INV_EDGE_KINDS:
                    raise Invalid("invalid_edge_kind")
                self.repo.add_investigation_edge(
                    tx,
                    {
                        "investigation_id": inv["id"],
                        "src_node_id": parent_id,
                        "dst_node_id": node_id,
                        "kind": edge_kind,
                        "created_at": now,
                    },
                )
            new_inv_status = "waiting_operator" if kind == "side_question" else inv["status"]
            self.repo.update_investigation(tx, inv["id"], {"status": new_inv_status, "updated_at": now})
            self.audit.record(
                tx,
                actor.subject,
                "security_investigation_node_added",
                {"investigation_id": inv["id"], "node_id": node_id, "kind": kind},
            )
        return self._node_view(self.repo.investigation_node(node_id))

    def answer_side_question(self, actor: Actor, investigation_id: int, node_id: int, body: dict) -> dict:
        inv = self._visible_investigation(actor, investigation_id)
        node = self.repo.investigation_node(node_id)
        if node is None or node["investigation_id"] != inv["id"] or node["kind"] != "side_question":
            raise NotFound("side_question_not_found")
        answer = str(body.get("answer") or "").strip()[:4000]
        if not answer:
            raise Invalid("answer_required")
        now = self.clock()
        with self.uow.begin() as tx:
            self.repo.update_investigation_node(
                tx,
                node["id"],
                {
                    "answer": answer,
                    "answered_by": actor.subject,
                    "answered_at": now,
                    "status": "done",
                },
            )
            remaining = [
                n
                for n in self.repo.investigation_nodes(inv["id"])
                if n["kind"] == "side_question" and n["id"] != node["id"] and not n.get("answer")
            ]
            if not remaining and inv["status"] == "waiting_operator":
                self.repo.update_investigation(tx, inv["id"], {"status": "in_progress", "updated_at": now})
            self.audit.record(
                tx,
                actor.subject,
                "security_side_question_answered",
                {"investigation_id": inv["id"], "node_id": node["id"]},
            )
        return self._node_view(self.repo.investigation_node(node["id"]))

    # Automatic Outbox correlation from OCSF alerts (ELK, CrowdStrike, ARTEX, Firewalls) -----

    def on_alerts_received(self, event) -> dict:
        """Correlates incoming OCSF alerts into KubbiAI's Asset Graph, Evidence Store, and Findings."""
        data = event.data
        team_id = data.get("team_id")
        kind = str(data.get("kind") or "alert")
        source_name = str(data.get("name") or kind)
        if not isinstance(team_id, int) or team_id <= 0:
            return {"assets": 0, "findings": 0}

        now = self.clock()
        assets_touched = 0
        findings_touched = 0
        with self.uow.begin() as tx:
            for alert in data.get("alerts") or []:
                extracted = rules.extract_assets_from_alert(alert)
                sev = _OCSF_SEVERITY.get(int(alert.get("severity_id") or 0), "medium")
                risk = _SEVERITY_RISK.get(sev, 20)
                primary_asset_id = None
                host_asset_id = None
                ip_asset_id = None

                for asset_type, canonical in extracted:
                    fp = rules.asset_fingerprint(team_id, asset_type, canonical)
                    aid = self.repo.upsert_asset(
                        tx,
                        {
                            "team_id": team_id,
                            "edge": None,
                            "type": asset_type,
                            "value": canonical,
                            "fingerprint": fp,
                            "source": kind,
                            "attrs": {"last_alert": str(alert.get("title") or "")[:160]},
                            "risk_score": risk,
                            "first_seen_at": now,
                            "last_seen_at": now,
                        },
                    )
                    assets_touched += 1
                    if primary_asset_id is None:
                        primary_asset_id = aid
                    if asset_type in ("subdomain", "host", "root_domain") and host_asset_id is None:
                        host_asset_id = aid
                    elif asset_type == "ip" and ip_asset_id is None:
                        ip_asset_id = aid
                    elif asset_type == "url" and host_asset_id is not None:
                        self.repo.upsert_asset_edge(
                            tx,
                            {
                                "team_id": team_id,
                                "src_asset_id": host_asset_id,
                                "dst_asset_id": aid,
                                "kind": "exposes",
                                "attrs": {"source": kind},
                                "created_at": now,
                            },
                        )
                if host_asset_id and ip_asset_id:
                    self.repo.upsert_asset_edge(
                        tx,
                        {
                            "team_id": team_id,
                            "src_asset_id": host_asset_id,
                            "dst_asset_id": ip_asset_id,
                            "kind": "resolves",
                            "attrs": {"source": kind},
                            "created_at": now,
                        },
                    )

                # Mirror ARTEX findings directly into the native Findings Registry & Evidence Store.
                if kind == "artex" and alert.get("external_id"):
                    ext_id = str(alert["external_id"])[:200]
                    mapped_status = _OCSF_STATUS.get(str(alert.get("status") or "").lower(), "open")
                    existing = self.repo.find_finding_by_external(team_id, "artex", ext_id)
                    if existing is None:
                        fid = self.repo.add_finding(
                            tx,
                            {
                                "team_id": team_id,
                                "asset_id": primary_asset_id,
                                "investigation_id": None,
                                "work_item_key": None,
                                "external_source": "artex",
                                "external_id": ext_id,
                                "title": str(alert.get("title") or "ARTEX Finding")[:240],
                                "vuln_class": "ARTEX Finding",
                                "severity": sev,
                                "status": mapped_status,
                                "poe_level": 2,
                                "summary": str(alert.get("description_md") or "")[:4000],
                                "counterevidence": None,
                                "remediation_md": None,
                                "created_by": f"integration:{kind}",
                                "created_at": now,
                                "updated_at": now,
                            },
                        )
                        payload = rules.sanitize_evidence_payload(
                            {
                                "source": source_name,
                                "external_id": ext_id,
                                "title": alert.get("title"),
                                "severity": sev,
                                "url": alert.get("url"),
                            }
                        )
                        self.repo.add_evidence(
                            tx,
                            {
                                "team_id": team_id,
                                "asset_id": primary_asset_id,
                                "investigation_id": None,
                                "finding_id": fid,
                                "kind": "http_exchange",
                                "title": f"ARTEX finding receipt #{ext_id}",
                                "summary": str(alert.get("title") or "")[:500],
                                "payload": payload,
                                "content_sha256": rules.evidence_digest(payload),
                                "created_by": f"integration:{kind}",
                                "created_at": now,
                            },
                        )
                        findings_touched += 1
                    else:
                        self.repo.update_finding(
                            tx,
                            existing["id"],
                            {
                                "status": mapped_status,
                                "severity": sev,
                                "asset_id": primary_asset_id or existing.get("asset_id"),
                                "updated_at": now,
                            },
                        )
        return {"assets": assets_touched, "findings": findings_touched}

    # Hybrid ARTEX sync (pulls live assets & findings from plugged-in ARTEX connector) -------

    async def sync_artex(self, actor: Actor, team_id: int) -> dict:
        self._require_team(actor, team_id)
        if self.artex_bridge is None:
            raise Conflict("artex_not_connected")
        pulled = await self.artex_bridge.pull(actor, team_id)
        now = self.clock()

        def persist():
            synced_assets = 0
            synced_findings = 0
            with self.uow.begin() as tx:
                for raw in pulled.get("assets") or []:
                    atype = str(raw.get("type") or "host").lower()
                    if atype not in rules.ASSET_TYPES:
                        atype = "host"
                    val = raw.get("url") or raw.get("domain") or raw.get("ip") or raw.get("root_domain")
                    if not val:
                        continue
                    try:
                        norm_type, norm_val = rules.normalize_asset(atype, str(val))
                    except Invalid:
                        continue
                    self.repo.upsert_asset(
                        tx,
                        {
                            "team_id": team_id,
                            "edge": pulled.get("edge"),
                            "type": norm_type,
                            "value": norm_val,
                            "fingerprint": rules.asset_fingerprint(team_id, norm_type, norm_val),
                            "source": "artex",
                            "attrs": raw.get("attrs") if isinstance(raw.get("attrs"), dict) else {},
                            "risk_score": 0,
                            "first_seen_at": now,
                            "last_seen_at": now,
                        },
                    )
                    synced_assets += 1
                for f in pulled.get("findings") or []:
                    ext_id = str(f.get("id") or f.get("finding_id") or "")
                    if not ext_id:
                        continue
                    sev = str(f.get("severity") or "medium").lower()
                    if sev not in rules.FINDING_SEVERITIES:
                        sev = "medium"
                    st = _OCSF_STATUS.get(str(f.get("status") or "").lower(), "open")
                    primary_asset_id = None
                    for a in f.get("assets") or []:
                        label = str(a.get("label") or "")
                        if label:
                            clean = label.split()[-1] if " " in label else label
                            try:
                                k = "url" if clean.startswith(("http://", "https://")) else "subdomain"
                                nt, nv = rules.normalize_asset(k, clean)
                                primary_asset_id = self.repo.upsert_asset(
                                    tx,
                                    {
                                        "team_id": team_id,
                                        "edge": pulled.get("edge"),
                                        "type": nt,
                                        "value": nv,
                                        "fingerprint": rules.asset_fingerprint(team_id, nt, nv),
                                        "source": "artex",
                                        "attrs": {},
                                        "risk_score": _SEVERITY_RISK[sev],
                                        "first_seen_at": now,
                                        "last_seen_at": now,
                                    },
                                )
                                break
                            except Invalid:
                                continue
                    existing = self.repo.find_finding_by_external(team_id, "artex", ext_id)
                    if existing is None:
                        self.repo.add_finding(
                            tx,
                            {
                                "team_id": team_id,
                                "asset_id": primary_asset_id,
                                "investigation_id": None,
                                "work_item_key": None,
                                "external_source": "artex",
                                "external_id": ext_id,
                                "title": str(f.get("name") or f.get("vulnclass") or "ARTEX Finding")[:240],
                                "vuln_class": str(f.get("vulnclass") or "")[:120] or None,
                                "severity": sev,
                                "status": st,
                                "poe_level": min(3, max(0, int(f.get("poe_level") or 2))),
                                "summary": str(f.get("summary") or f.get("evidence") or "")[:4000],
                                "counterevidence": str(f.get("counterevidence") or "")[:4000] or None,
                                "remediation_md": str(f.get("report") or "")[:8000] or None,
                                "created_by": actor.subject,
                                "created_at": now,
                                "updated_at": now,
                            },
                        )
                        synced_findings += 1
                    else:
                        updates = {"status": st, "severity": sev, "updated_at": now}
                        if f.get("vulnclass"):
                            updates["vuln_class"] = str(f["vulnclass"])[:120]
                        if f.get("summary") or f.get("evidence"):
                            updates["summary"] = str(f.get("summary") or f.get("evidence"))[:4000]
                        if f.get("counterevidence"):
                            updates["counterevidence"] = str(f["counterevidence"])[:4000]
                        if f.get("report"):
                            updates["remediation_md"] = str(f["report"])[:8000]
                        if primary_asset_id and not existing.get("asset_id"):
                            updates["asset_id"] = primary_asset_id
                        self.repo.update_finding(tx, existing["id"], updates)
                self.audit.record(
                    tx,
                    actor.subject,
                    "security_artex_synced",
                    {"team_id": team_id, "assets": synced_assets, "findings": synced_findings},
                )
            return {"ok": True, "assets_synced": synced_assets, "findings_synced": synced_findings}

        return await asyncio.to_thread(persist)

    # Native Agent Tools entry point (wired into Chat & Agents) ------------------------------

    async def agent_call(self, action: str, subject: str, team_ids, arguments: dict) -> dict:
        actor = Actor(subject, False, dict.fromkeys(team_ids, "dev"), subject)
        default_team = next(iter(team_ids), None)
        if action == "query_assets":
            return await asyncio.to_thread(
                self.list_assets,
                actor,
                asset_type=arguments.get("type"),
                edge=arguments.get("edge"),
                q=arguments.get("query"),
            )
        if action == "list_findings":
            return await asyncio.to_thread(
                self.list_findings,
                actor,
                severity=arguments.get("severity"),
                status=arguments.get("status"),
                q=arguments.get("query"),
            )
        if action == "get_investigation":
            inv_id = int(arguments.get("investigation_id") or 0)
            if inv_id <= 0:
                raise Invalid("investigation_id_required")
            return await asyncio.to_thread(self.get_investigation, actor, inv_id)
        if action == "record_node":
            inv_id = int(arguments.get("investigation_id") or 0)
            if inv_id <= 0:
                raise Invalid("investigation_id_required")
            return await asyncio.to_thread(self.add_investigation_node, actor, inv_id, arguments)
        if action == "record_evidence":
            body = {**arguments, "team_id": arguments.get("team_id") or default_team}
            return await asyncio.to_thread(self.create_evidence, actor, body)
        if action == "request_verification":
            fid = int(arguments.get("finding_id") or 0)
            if fid <= 0:
                raise Invalid("finding_id_required")
            return await asyncio.to_thread(self.request_verification, actor, fid, arguments, by_agent=True)
        raise Invalid("unknown_security_action")
