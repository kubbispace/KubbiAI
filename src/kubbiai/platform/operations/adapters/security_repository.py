"""SQLAlchemy repository for KubbiAI's native Security Surface & Dual-Graph engine."""

from __future__ import annotations

from sqlalchemy import delete, insert, select, update

from kubbiai.platform.operations.adapters.tables import (
    asset_scopes,
    evidence_receipts,
    finding_verifications,
    investigation_edges,
    investigation_nodes,
    investigations,
    security_asset_edges,
    security_assets,
    security_findings,
)
from kubbiai.platform.shared.adapters.db import Database, row


class SqlSecuritySurface:
    def __init__(self, db: Database):
        self.db = db

    # Target scopes --------------------------------------------------------------------------

    def scopes(self, team_ids=None) -> list[dict]:
        query = select(asset_scopes).order_by(asset_scopes.c.effect.desc(), asset_scopes.c.id.asc())
        if team_ids is not None:
            query = query.where(asset_scopes.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def scope(self, scope_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(asset_scopes).where(asset_scopes.c.id == scope_id)).mappings().first()
            )

    def add_scope(self, tx, values: dict) -> int:
        existing = tx.execute(
            select(asset_scopes.c.id).where(
                asset_scopes.c.team_id == values["team_id"],
                asset_scopes.c.kind == values["kind"],
                asset_scopes.c.pattern == values["pattern"],
                asset_scopes.c.effect == values["effect"],
            )
        ).scalar()
        if existing is not None:
            tx.execute(
                update(asset_scopes)
                .where(asset_scopes.c.id == existing)
                .values(edge=values.get("edge"), notes=values.get("notes"))
            )
            return int(existing)
        return int(tx.execute(insert(asset_scopes).values(**values)).inserted_primary_key[0])

    def delete_scope(self, tx, scope_id: int) -> bool:
        return bool(tx.execute(delete(asset_scopes).where(asset_scopes.c.id == scope_id)).rowcount)

    # Asset Graph ----------------------------------------------------------------------------

    def assets(
        self,
        team_ids=None,
        *,
        asset_type: str | None = None,
        edge: str | None = None,
        query_text: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        stmt = select(security_assets).order_by(
            security_assets.c.risk_score.desc(), security_assets.c.last_seen_at.desc()
        )
        if team_ids is not None:
            stmt = stmt.where(security_assets.c.team_id.in_(list(team_ids)))
        if asset_type:
            stmt = stmt.where(security_assets.c.type == asset_type)
        if edge:
            stmt = stmt.where(security_assets.c.edge == edge)
        with self.db.read() as c:
            rows = [dict(r) for r in c.execute(stmt.limit(max(1, min(limit * 3, 1000)))).mappings()]
        if query_text:
            needle = query_text.strip().lower()
            rows = [
                r
                for r in rows
                if needle in r["value"].lower()
                or needle in r["type"].lower()
                or needle in str(r.get("attrs") or "").lower()
                or needle in str(r.get("edge") or "").lower()
            ]
        return rows[:limit]

    def asset(self, asset_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(security_assets).where(security_assets.c.id == asset_id)).mappings().first()
            )

    def upsert_asset(self, tx, values: dict) -> int:
        existing = row(
            tx.execute(select(security_assets).where(security_assets.c.fingerprint == values["fingerprint"]))
            .mappings()
            .first()
        )
        if existing is not None:
            merged_attrs = {**(existing.get("attrs") or {}), **(values.get("attrs") or {})}
            tx.execute(
                update(security_assets)
                .where(security_assets.c.id == existing["id"])
                .values(
                    attrs=merged_attrs,
                    edge=values.get("edge") or existing.get("edge"),
                    risk_score=max(int(existing.get("risk_score") or 0), int(values.get("risk_score") or 0)),
                    last_seen_at=values["last_seen_at"],
                )
            )
            return int(existing["id"])
        return int(tx.execute(insert(security_assets).values(**values)).inserted_primary_key[0])

    def update_asset(self, tx, asset_id: int, values: dict):
        tx.execute(update(security_assets).where(security_assets.c.id == asset_id).values(**values))

    def asset_edges(self, team_ids=None) -> list[dict]:
        stmt = select(security_asset_edges).order_by(security_asset_edges.c.id.asc())
        if team_ids is not None:
            stmt = stmt.where(security_asset_edges.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(stmt.limit(1000)).mappings()]

    def upsert_asset_edge(self, tx, values: dict) -> int:
        existing = tx.execute(
            select(security_asset_edges.c.id).where(
                security_asset_edges.c.src_asset_id == values["src_asset_id"],
                security_asset_edges.c.dst_asset_id == values["dst_asset_id"],
                security_asset_edges.c.kind == values["kind"],
            )
        ).scalar()
        if existing is not None:
            return int(existing)
        return int(tx.execute(insert(security_asset_edges).values(**values)).inserted_primary_key[0])

    # Evidence Store -------------------------------------------------------------------------

    def evidence_list(
        self,
        team_ids=None,
        *,
        asset_id: int | None = None,
        finding_id: int | None = None,
        investigation_id: int | None = None,
        limit: int = 100,
    ) -> list[dict]:
        stmt = select(evidence_receipts).order_by(evidence_receipts.c.created_at.desc())
        if team_ids is not None:
            stmt = stmt.where(evidence_receipts.c.team_id.in_(list(team_ids)))
        if asset_id is not None:
            stmt = stmt.where(evidence_receipts.c.asset_id == asset_id)
        if finding_id is not None:
            stmt = stmt.where(evidence_receipts.c.finding_id == finding_id)
        if investigation_id is not None:
            stmt = stmt.where(evidence_receipts.c.investigation_id == investigation_id)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(stmt.limit(max(1, min(limit, 500)))).mappings()]

    def evidence_one(self, evidence_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(evidence_receipts).where(evidence_receipts.c.id == evidence_id))
                .mappings()
                .first()
            )

    def add_evidence(self, tx, values: dict) -> int:
        return int(tx.execute(insert(evidence_receipts).values(**values)).inserted_primary_key[0])

    # Findings & HITL Verifications ----------------------------------------------------------

    def findings(
        self,
        team_ids=None,
        *,
        severity: str | None = None,
        status: str | None = None,
        asset_id: int | None = None,
        investigation_id: int | None = None,
        query_text: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        stmt = select(security_findings).order_by(security_findings.c.updated_at.desc())
        if team_ids is not None:
            stmt = stmt.where(security_findings.c.team_id.in_(list(team_ids)))
        if severity:
            stmt = stmt.where(security_findings.c.severity == severity)
        if status:
            stmt = stmt.where(security_findings.c.status == status)
        if asset_id is not None:
            stmt = stmt.where(security_findings.c.asset_id == asset_id)
        if investigation_id is not None:
            stmt = stmt.where(security_findings.c.investigation_id == investigation_id)
        with self.db.read() as c:
            rows = [dict(r) for r in c.execute(stmt.limit(max(1, min(limit * 2, 1000)))).mappings()]
        if query_text:
            needle = query_text.strip().lower()
            rows = [
                r
                for r in rows
                if needle in r["title"].lower()
                or needle in str(r.get("vuln_class") or "").lower()
                or needle in str(r.get("summary") or "").lower()
                or needle in str(r.get("work_item_key") or "").lower()
            ]
        return rows[:limit]

    def finding(self, finding_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(security_findings).where(security_findings.c.id == finding_id))
                .mappings()
                .first()
            )

    def find_finding_by_external(self, team_id: int, external_source: str, external_id: str) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(
                    select(security_findings).where(
                        security_findings.c.team_id == team_id,
                        security_findings.c.external_source == external_source,
                        security_findings.c.external_id == external_id,
                    )
                )
                .mappings()
                .first()
            )

    def add_finding(self, tx, values: dict) -> int:
        return int(tx.execute(insert(security_findings).values(**values)).inserted_primary_key[0])

    def update_finding(self, tx, finding_id: int, values: dict):
        tx.execute(update(security_findings).where(security_findings.c.id == finding_id).values(**values))

    def verifications(
        self, team_ids=None, *, finding_id: int | None = None, status: str | None = None
    ) -> list[dict]:
        stmt = select(finding_verifications).order_by(finding_verifications.c.created_at.desc())
        if team_ids is not None:
            stmt = stmt.where(finding_verifications.c.team_id.in_(list(team_ids)))
        if finding_id is not None:
            stmt = stmt.where(finding_verifications.c.finding_id == finding_id)
        if status:
            stmt = stmt.where(finding_verifications.c.status == status)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(stmt.limit(200)).mappings()]

    def verification(self, verification_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(finding_verifications).where(finding_verifications.c.id == verification_id))
                .mappings()
                .first()
            )

    def add_verification(self, tx, values: dict) -> int:
        return int(tx.execute(insert(finding_verifications).values(**values)).inserted_primary_key[0])

    def update_verification(self, tx, verification_id: int, values: dict):
        tx.execute(
            update(finding_verifications)
            .where(finding_verifications.c.id == verification_id)
            .values(**values)
        )

    # Exploration / Investigation Graph ------------------------------------------------------

    def investigations(self, team_ids=None, *, status: str | None = None, limit: int = 100) -> list[dict]:
        stmt = select(investigations).order_by(investigations.c.updated_at.desc())
        if team_ids is not None:
            stmt = stmt.where(investigations.c.team_id.in_(list(team_ids)))
        if status:
            stmt = stmt.where(investigations.c.status == status)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(stmt.limit(max(1, min(limit, 300)))).mappings()]

    def investigation(self, investigation_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(investigations).where(investigations.c.id == investigation_id))
                .mappings()
                .first()
            )

    def add_investigation(self, tx, values: dict) -> int:
        return int(tx.execute(insert(investigations).values(**values)).inserted_primary_key[0])

    def update_investigation(self, tx, investigation_id: int, values: dict):
        tx.execute(update(investigations).where(investigations.c.id == investigation_id).values(**values))

    def investigation_nodes(self, investigation_id: int) -> list[dict]:
        stmt = (
            select(investigation_nodes)
            .where(investigation_nodes.c.investigation_id == investigation_id)
            .order_by(investigation_nodes.c.id.asc())
        )
        with self.db.read() as c:
            return [dict(r) for r in c.execute(stmt).mappings()]

    def investigation_node(self, node_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(investigation_nodes).where(investigation_nodes.c.id == node_id))
                .mappings()
                .first()
            )

    def add_investigation_node(self, tx, values: dict) -> int:
        return int(tx.execute(insert(investigation_nodes).values(**values)).inserted_primary_key[0])

    def update_investigation_node(self, tx, node_id: int, values: dict):
        tx.execute(update(investigation_nodes).where(investigation_nodes.c.id == node_id).values(**values))

    def investigation_edges(self, investigation_id: int) -> list[dict]:
        stmt = (
            select(investigation_edges)
            .where(investigation_edges.c.investigation_id == investigation_id)
            .order_by(investigation_edges.c.id.asc())
        )
        with self.db.read() as c:
            return [dict(r) for r in c.execute(stmt).mappings()]

    def add_investigation_edge(self, tx, values: dict) -> int:
        existing = tx.execute(
            select(investigation_edges.c.id).where(
                investigation_edges.c.src_node_id == values["src_node_id"],
                investigation_edges.c.dst_node_id == values["dst_node_id"],
                investigation_edges.c.kind == values["kind"],
            )
        ).scalar()
        if existing is not None:
            return int(existing)
        return int(tx.execute(insert(investigation_edges).values(**values)).inserted_primary_key[0])

    def open_questions(self, team_ids=None) -> list[dict]:
        stmt = (
            select(investigation_nodes)
            .join(investigations, investigation_nodes.c.investigation_id == investigations.c.id)
            .where(
                investigation_nodes.c.kind == "side_question",
                investigation_nodes.c.answer.is_(None),
            )
            .order_by(investigation_nodes.c.created_at.desc())
        )
        if team_ids is not None:
            stmt = stmt.where(investigations.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(stmt.limit(100)).mappings()]
