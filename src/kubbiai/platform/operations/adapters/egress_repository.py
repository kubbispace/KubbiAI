"""SQL of the task workspaces' network allowlist (docs/task-workspaces.md §6.1): the organization's
policy, rules per layer, access requests and the connections the egress proxy refused."""

from __future__ import annotations

import time

from sqlalchemy import and_, delete, func, insert, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite

from kubbiai.platform.operations.adapters.tables import (
    egress_blocked,
    egress_policy,
    egress_requests,
    egress_rules,
)
from kubbiai.platform.shared.adapters.db import Database, Queries, insert_new
from kubbiai.platform.shared.domain.errors import Conflict

PAGE = 50


class SqlEgress(Queries):
    def __init__(self, db: Database):
        self.db = db

    # Policy ---------------------------------------------------------------------------------

    def policy(self) -> dict | None:
        return self._one(select(egress_policy).where(egress_policy.c.id == 1))

    def put_policy(self, tx, policy: dict, expected: int, actor: str):
        now = time.time()
        if expected == 0:
            created = insert_new(
                tx,
                egress_policy,
                {"id": 1, "policy": policy, "version": 1, "updated_by": actor, "updated_at": now},
                ["id"],
            )
            if not created:
                raise Conflict("version_conflict")
            return
        changed = tx.execute(
            update(egress_policy)
            .where(egress_policy.c.id == 1, egress_policy.c.version == expected)
            .values(policy=policy, version=expected + 1, updated_by=actor, updated_at=now)
        ).rowcount
        if not changed:
            raise Conflict("version_conflict")

    # Rules ----------------------------------------------------------------------------------

    def rule(self, rule_id: int, tx=None) -> dict | None:
        return self._one(select(egress_rules).where(egress_rules.c.id == rule_id), tx)

    def insert_rule(self, tx, values: dict, actor: str) -> int:
        return tx.execute(
            insert(egress_rules).values(**values, created_by=actor, created_at=time.time())
        ).inserted_primary_key[0]

    def delete_rule(self, tx, rule_id: int):
        tx.execute(delete(egress_rules).where(egress_rules.c.id == rule_id))

    def rules_for(self, team_id, repo: str | None, now: float) -> list[dict]:
        """Organization rules, the team's and the repository's, not expired."""
        layers = [egress_rules.c.scope == "organization"]
        if team_id is not None:
            layers.append(and_(egress_rules.c.scope == "team", egress_rules.c.team_id == team_id))
            if repo:
                layers.append(
                    and_(
                        egress_rules.c.scope == "repository",
                        egress_rules.c.team_id == team_id,
                        egress_rules.c.repo == repo,
                    )
                )
        live = or_(egress_rules.c.expires_at.is_(None), egress_rules.c.expires_at > now)
        return self._all(select(egress_rules).where(or_(*layers), live).order_by(egress_rules.c.id))

    def list_rules(
        self, *, team_ids: list | None, scope: str | None, query: str, page: int
    ) -> tuple[list, int]:
        """A page of rules (None = every team), newest first, with the total."""
        where = []
        if team_ids is not None:
            where.append(
                or_(egress_rules.c.scope == "organization", egress_rules.c.team_id.in_(team_ids or [-1]))
            )
        if scope:
            where.append(egress_rules.c.scope == scope)
        if query:
            like = f"%{query.lower()}%"
            where.append(
                or_(func.lower(egress_rules.c.host).like(like), func.lower(egress_rules.c.repo).like(like))
            )
        base = select(egress_rules).where(*where)
        with self.db.read() as c:
            total = c.execute(select(func.count()).select_from(base.subquery())).scalar_one()
            rows = c.execute(
                base.order_by(egress_rules.c.id.desc()).limit(PAGE).offset(page * PAGE)
            ).mappings()
            return [dict(r) for r in rows], total

    # Requests -------------------------------------------------------------------------------

    def request(self, request_id: int, tx=None) -> dict | None:
        return self._one(select(egress_requests).where(egress_requests.c.id == request_id), tx)

    def insert_request(self, tx, values: dict) -> int:
        return tx.execute(
            insert(egress_requests).values(**values, status="pending", created_at=time.time())
        ).inserted_primary_key[0]

    def settle_request(self, tx, request_id: int, status: str, actor: str, note: str, rule_id: int | None):
        changed = tx.execute(
            update(egress_requests)
            .where(egress_requests.c.id == request_id, egress_requests.c.status == "pending")
            .values(status=status, decided_by=actor, decided_at=time.time(), note=note, rule_id=rule_id)
        ).rowcount
        if not changed:
            raise Conflict("request_already_decided")

    def list_requests(self, *, status: str | None, team_ids: list | None, mine: str | None, page: int):
        where = []
        if status:
            where.append(egress_requests.c.status == status)
        if team_ids is not None or mine:
            visible = []
            if team_ids is not None:
                visible.append(egress_requests.c.team_id.in_(team_ids or [-1]))
            if mine:
                visible.append(egress_requests.c.requested_by == mine)
            where.append(or_(*visible))
        base = select(egress_requests).where(*where)
        with self.db.read() as c:
            total = c.execute(select(func.count()).select_from(base.subquery())).scalar_one()
            rows = c.execute(
                base.order_by(egress_requests.c.id.desc()).limit(PAGE).offset(page * PAGE)
            ).mappings()
            return [dict(r) for r in rows], total

    # Blocked connections --------------------------------------------------------------------

    def record_blocked(self, tx, items: list[dict], now: float):
        for item in items:
            values = {**item, "count": 1, "first_seen": now, "last_seen": now}
            dialect = postgresql if tx.dialect.name == "postgresql" else sqlite
            statement = dialect.insert(egress_blocked).values(**values)
            tx.execute(
                statement.on_conflict_do_update(
                    index_elements=["repo", "host", "phase", "method"],
                    set_={
                        "count": egress_blocked.c.count + 1,
                        "last_seen": now,
                        "path": statement.excluded.path,
                        "step": statement.excluded.step,
                        "port": statement.excluded.port,
                    },
                )
            )

    def blocked(self, team_id, repo: str, page: int) -> tuple[list, int]:
        base = select(egress_blocked).where(
            egress_blocked.c.repo == repo, egress_blocked.c.team_id == team_id
        )
        with self.db.read() as c:
            total = c.execute(select(func.count()).select_from(base.subquery())).scalar_one()
            rows = c.execute(
                base.order_by(egress_blocked.c.last_seen.desc()).limit(PAGE).offset(page * PAGE)
            ).mappings()
            return [dict(r) for r in rows], total

    def forget_blocked(self, tx, repo: str, host: str):
        tx.execute(delete(egress_blocked).where(egress_blocked.c.repo == repo, egress_blocked.c.host == host))
