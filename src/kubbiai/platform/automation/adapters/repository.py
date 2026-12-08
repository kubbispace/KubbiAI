"""SQL for agents, runs and heartbeats. Run and heartbeat claims are compare-and-set."""

from __future__ import annotations

import time

from sqlalchemy import and_, func, insert, or_, select, update

from kubbiai.platform.automation.adapters.tables import agents, heartbeats, runs
from kubbiai.platform.shared.adapters.db import Database, row


class SqlAutomationRepository:
    def __init__(self, db: Database):
        self.db = db

    # Agents ------------------------------------------------------------------------------

    def agents(self, team_ids=None) -> list[dict]:
        query = select(agents).order_by(agents.c.team_id, agents.c.name)
        if team_ids is not None:
            query = query.where(agents.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def agent(self, agent_id) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(agents).where(agents.c.id == agent_id)).mappings().first())

    def stage_agent(self, tx, team_id, stage) -> dict | None:
        if team_id is None:
            return None
        return row(
            tx.execute(
                select(agents)
                .where(agents.c.team_id == team_id, agents.c.stage == stage, agents.c.enabled.is_(True))
                .order_by(agents.c.id)
                .limit(1)
            )
            .mappings()
            .first()
        )

    def add_agent(self, tx, values: dict, actor: str) -> int:
        return tx.execute(
            insert(agents).values(**values, created_by=actor, created_at=time.time())
        ).inserted_primary_key[0]

    def update_agent(self, tx, agent_id, values: dict):
        if values:
            tx.execute(update(agents).where(agents.c.id == agent_id).values(**values))

    def month_cost(self, agent_id, since: float) -> float:
        with self.db.read() as c:
            return float(
                c.scalar(
                    select(func.coalesce(func.sum(runs.c.cost_cents), 0)).where(
                        runs.c.agent_id == agent_id, runs.c.started_at >= since
                    )
                )
            )

    # Runs --------------------------------------------------------------------------------

    def create_run(
        self,
        tx,
        *,
        kind,
        requested_by,
        input_text="",
        agent_id=None,
        card_id=None,
        heartbeat_id=None,
        choice: dict | None = None,
        card_stage: str | None = None,
    ):
        """`choice` (`{provider_id?, model}`) is the model asked for this run; the runner resolves it at
        the start and records what actually ran in the same columns."""
        choice = choice or {}
        return tx.execute(
            insert(runs).values(
                provider_id=choice.get("provider_id"),
                model=choice.get("model"),
                kind=kind,
                status="queued",
                input=input_text,
                output="",
                tokens_in=0,
                tokens_out=0,
                cost_cents=0,
                requested_by=requested_by,
                agent_id=agent_id,
                card_id=card_id,
                heartbeat_id=heartbeat_id,
                card_stage=card_stage,
                started_at=time.time(),
            )
        ).inserted_primary_key[0]

    def run(self, run_id) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(runs).where(runs.c.id == run_id)).mappings().first())

    def card_runs(self, card_id, kind=None) -> list[dict]:
        query = select(runs).where(runs.c.card_id == card_id).order_by(runs.c.id.desc()).limit(50)
        if kind:
            query = query.where(runs.c.kind == kind)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def runs_for(
        self, subject, admin, team_ids, card_ids, *, agent_id=None, card_id=None, heartbeat_id=None, limit=100
    ):
        query = select(*runs.c).select_from(runs.outerjoin(agents, agents.c.id == runs.c.agent_id))
        if not admin:
            query = query.where(
                or_(
                    # Card runs follow the card's visibility (the ids come from the work context).
                    runs.c.card_id.in_(list(card_ids)),
                    # Heartbeat output is the team's operational view.
                    and_(runs.c.kind == "heartbeat", agents.c.team_id.in_(list(team_ids))),
                    # A manual run may hold data read with the person's own key: theirs only.
                    and_(runs.c.kind == "manual", runs.c.requested_by == subject),
                )
            )
        if agent_id is not None:
            query = query.where(runs.c.agent_id == agent_id)
        if card_id is not None:
            query = query.where(runs.c.card_id == card_id)
        if heartbeat_id is not None:
            query = query.where(runs.c.heartbeat_id == heartbeat_id)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query.order_by(runs.c.id.desc()).limit(limit)).mappings()]

    def start_run(self, run_id) -> bool:
        with self.db.begin() as tx:
            return bool(
                tx.execute(
                    update(runs)
                    .where(runs.c.id == run_id, runs.c.status == "queued")
                    .values(status="running", started_at=time.time())
                ).rowcount
            )

    def set_model(self, tx, run_id: int, provider_id: int, model: str, catalog_version: str):
        tx.execute(
            update(runs)
            .where(runs.c.id == run_id)
            .values(provider_id=provider_id, model=model[:160], catalog_version=catalog_version[:40])
        )

    def finish_run(
        self,
        tx,
        run_id,
        status,
        *,
        output="",
        tokens_in=0,
        tokens_out=0,
        cost=0.0,
        error=None,
        note=None,
        steps=None,
    ) -> bool:
        """Only a run still marked running records its outcome; a late result after the stale-run
        sweep failed it is dropped."""
        return bool(
            tx.execute(
                update(runs)
                .where(runs.c.id == run_id, runs.c.status == "running")
                .values(
                    status=status,
                    output=output,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    cost_cents=cost,
                    error=error,
                    note=note,
                    steps=steps,
                    finished_at=time.time(),
                )
            ).rowcount
        )

    # Conversation turns (ADR 0008) -------------------------------------------------------

    def active_card_run(self, card_id, tx=None) -> dict | None:
        query = (
            select(runs)
            .where(runs.c.card_id == card_id, runs.c.status.in_(("queued", "running")))
            .order_by(runs.c.id.desc())
            .limit(1)
        )
        if tx is not None:
            return row(tx.execute(query).mappings().first())
        with self.db.read() as c:
            return row(c.execute(query).mappings().first())

    def request_cancel(self, tx, run_id: int, reason: str) -> bool:
        """Marks a person's stop on a turn still waiting or working ("stop" | "redirect")."""
        return bool(
            tx.execute(
                update(runs)
                .where(runs.c.id == run_id, runs.c.status.in_(("queued", "running")))
                .values(cancel=reason)
            ).rowcount
        )

    def cancel_of(self, run_id: int) -> str | None:
        with self.db.read() as c:
            return c.execute(select(runs.c.cancel).where(runs.c.id == run_id)).scalar()

    def cancel_queued(self, tx, run_id: int) -> bool:
        """A turn stopped before it started ends here (the runner would skip it anyway)."""
        return bool(
            tx.execute(
                update(runs)
                .where(runs.c.id == run_id, runs.c.status == "queued")
                .values(status="cancelled", error="stopped", note="", finished_at=time.time())
            ).rowcount
        )

    def stale_runs(self, tx, before: float) -> list[dict]:
        """Queued since before `before`, or running with no sign of life since then."""
        last_seen = func.coalesce(runs.c.alive_at, runs.c.started_at)
        return [
            dict(r)
            for r in tx.execute(
                select(runs).where(
                    or_(
                        and_(runs.c.status == "queued", runs.c.started_at < before),
                        and_(runs.c.status == "running", last_seen < before),
                    )
                )
            ).mappings()
        ]

    def alive(self, run_id: int, now: float):
        with self.db.begin() as tx:
            tx.execute(
                update(runs).where(runs.c.id == run_id, runs.c.status == "running").values(alive_at=now)
            )

    def interrupt(self, tx, run: dict) -> bool:
        return bool(
            tx.execute(
                update(runs)
                .where(runs.c.id == run["id"], runs.c.status == run["status"])
                .values(status="failed", error="interrupted", finished_at=time.time())
            ).rowcount
        )

    def latest_runs(self, agent_ids) -> dict[int, dict]:
        """Latest run of each agent, and whether one of its runs is queued or running."""
        agent_ids = list(agent_ids)
        if not agent_ids:
            return {}
        with self.db.read() as c:
            newest = (
                select(runs.c.agent_id, func.max(runs.c.id).label("id"))
                .where(runs.c.agent_id.in_(agent_ids))
                .group_by(runs.c.agent_id)
                .subquery()
            )
            result = {
                r["agent_id"]: dict(r)
                for r in c.execute(select(runs).join(newest, newest.c.id == runs.c.id)).mappings()
            }
            busy = set(
                c.execute(
                    select(runs.c.agent_id)
                    .where(runs.c.agent_id.in_(agent_ids), runs.c.status.in_(("queued", "running")))
                    .distinct()
                ).scalars()
            )
        for agent_id, item in result.items():
            item["running"] = agent_id in busy
        return result

    # Heartbeats --------------------------------------------------------------------------

    def heartbeats(self, team_ids=None) -> list[dict]:
        query = (
            select(heartbeats, agents.c.team_id)
            .join(agents, agents.c.id == heartbeats.c.agent_id)
            .order_by(heartbeats.c.name)
        )
        if team_ids is not None:
            query = query.where(agents.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def heartbeat(self, heartbeat_id, tx=None) -> dict | None:
        query = (
            select(heartbeats, agents.c.team_id)
            .join(agents, agents.c.id == heartbeats.c.agent_id)
            .where(heartbeats.c.id == heartbeat_id)
        )
        if tx is not None:
            return row(tx.execute(query).mappings().first())
        with self.db.read() as c:
            return row(c.execute(query).mappings().first())

    def add_heartbeat(self, tx, values: dict, actor: str, next_run_at: float) -> int:
        return tx.execute(
            insert(heartbeats).values(**values, created_by=actor, next_run_at=next_run_at)
        ).inserted_primary_key[0]

    def update_heartbeat(self, tx, heartbeat_id, values: dict):
        if values:
            tx.execute(update(heartbeats).where(heartbeats.c.id == heartbeat_id).values(**values))

    def claim_due_heartbeats(self, now: float, limit=20) -> list[dict]:
        """Moves next_run_at forward with compare-and-set, so one replica runs each due heartbeat."""
        claimed = []
        with self.db.begin() as tx:
            due = tx.execute(
                select(heartbeats, agents.c.team_id)
                .join(agents, agents.c.id == heartbeats.c.agent_id)
                .where(
                    heartbeats.c.enabled.is_(True),
                    agents.c.enabled.is_(True),
                    heartbeats.c.next_run_at <= now,
                )
                .order_by(heartbeats.c.next_run_at)
                .limit(limit)
            ).mappings()
            for item in list(due):
                taken = tx.execute(
                    update(heartbeats)
                    .where(heartbeats.c.id == item["id"], heartbeats.c.next_run_at == item["next_run_at"])
                    .values(next_run_at=now + item["interval_minutes"] * 60)
                ).rowcount
                if taken:
                    claimed.append(dict(item))
        return claimed

    def heartbeat_result(self, tx, heartbeat_id, status):
        tx.execute(
            update(heartbeats)
            .where(heartbeats.c.id == heartbeat_id)
            .values(last_status=status, last_run_at=time.time())
        )

    def heartbeat_notified(self, tx, heartbeat_id, status: str, at: float, text: str):
        """ADR 0017: what the creator was last told, for the next run and the next notice."""
        tx.execute(
            update(heartbeats)
            .where(heartbeats.c.id == heartbeat_id)
            .values(notified_status=status, notified_at=at, notified_text=text)
        )
