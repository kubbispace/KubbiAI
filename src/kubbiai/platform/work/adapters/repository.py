"""SQL for products, cards, artifacts and checks. Stage moves are compare-and-set."""

from __future__ import annotations

import time

from sqlalchemy import and_, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from kubbiai.platform.shared.adapters.db import Database, row
from kubbiai.platform.shared.domain.errors import Conflict
from kubbiai.platform.work.adapters.tables import artifacts, cards, checks, products
from kubbiai.platform.work.domain.stages import checks_summary


class SqlWorkRepository:
    def __init__(self, db: Database):
        self.db = db

    # Products ----------------------------------------------------------------------------

    def products(self, team_ids=None) -> list[dict]:
        query = select(products).order_by(products.c.key)
        if team_ids is not None:
            query = query.where(products.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def product(self, product_id) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(products).where(products.c.id == product_id)).mappings().first())

    def add_product(self, tx, values: dict) -> int:
        if tx.execute(select(products.c.id).where(products.c.key == values["key"])).first():
            raise Conflict("product_exists")
        try:
            return tx.execute(insert(products).values(**values, created_at=time.time())).inserted_primary_key[
                0
            ]
        except IntegrityError:
            raise Conflict("product_exists") from None

    # Cards -------------------------------------------------------------------------------

    def card(self, card_id, tx=None) -> dict | None:
        if tx is not None:
            return row(tx.execute(select(cards).where(cards.c.id == card_id)).mappings().first())
        with self.db.read() as c:
            return row(c.execute(select(cards).where(cards.c.id == card_id)).mappings().first())

    def card_keys(self, card_ids) -> dict[int, str]:
        card_ids = list(card_ids)
        if not card_ids:
            return {}
        with self.db.read() as c:
            return dict(c.execute(select(cards.c.id, cards.c.key).where(cards.c.id.in_(card_ids))).all())

    def card_by_key(self, key: str) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(cards).where(cards.c.key == key)).mappings().first())

    def _visible(self, query, subject, admin, team_ids):
        """Pipeline cards (`/cards`, stats) the person sees: items outside the pipeline stay out."""
        query = query.where(cards.c.pipeline.is_(True))
        if admin:
            return query
        return query.where(or_(cards.c.requester == subject, cards.c.team_id.in_(list(team_ids))))

    def visible_cards(
        self, subject, admin, team_ids, *, stage=None, product_id=None, team_id=None, mine=False
    ):
        query = self._visible(
            select(cards).order_by(cards.c.updated_at.desc()).limit(500), subject, admin, team_ids
        )
        if stage:
            query = query.where(cards.c.stage == stage)
        if product_id is not None:
            query = query.where(cards.c.product_id == product_id)
        if team_id is not None:
            query = query.where(cards.c.team_id == team_id)
        if mine:
            query = query.where(cards.c.requester == subject)
        with self.db.read() as c:
            rows = [dict(r) for r in c.execute(query).mappings()]
            summary = {r["id"]: checks_summary() for r in rows}
            if rows:
                counted = c.execute(
                    select(checks.c.card_id, checks.c.status, func.count())
                    .where(checks.c.card_id.in_(list(summary)))
                    .group_by(checks.c.card_id, checks.c.status)
                )
                for card_id, status, count in counted:
                    summary[card_id][status] = count
        for item in rows:
            item["checks_summary"] = summary[item["id"]]
        return rows

    def stage_counts(self, subject, admin, team_ids) -> dict[str, int]:
        query = self._visible(
            select(cards.c.stage, func.count()).group_by(cards.c.stage), subject, admin, team_ids
        )
        with self.db.read() as c:
            return dict(c.execute(query).all())

    def pending_count(self, reviewer_teams, executor_teams) -> int:
        with self.db.read() as c:
            return c.scalar(
                select(func.count())
                .select_from(cards)
                .where(
                    cards.c.pipeline.is_(True),
                    or_(
                        and_(
                            cards.c.team_id.in_(list(reviewer_teams)),
                            cards.c.stage.in_(("revisao", "aprovacao")),
                        ),
                        and_(
                            cards.c.team_id.in_(list(executor_teams)),
                            cards.c.stage.in_(("execucao", "quality_gate", "dev")),
                        ),
                    ),
                )
            )

    def move(self, tx, card: dict, to_stage: str, detail: str = "", **values):
        """Compare-and-set on the current stage; raises Conflict when someone moved it first."""
        moved = tx.execute(
            update(cards)
            .where(cards.c.id == card["id"], cards.c.stage == card["stage"])
            .values(
                stage=to_stage,
                status_detail=detail,
                updated_at=time.time(),
                version=func.coalesce(cards.c.version, 1) + 1,
                **values,
            )
        ).rowcount
        if not moved:
            raise Conflict("stage_changed")
        version = tx.scalar(select(cards.c.version).where(cards.c.id == card["id"]))
        card.update(stage=to_stage, status_detail=detail, version=version, **values)

    def touch(self, tx, card: dict, **values):
        tx.execute(
            update(cards)
            .where(cards.c.id == card["id"], cards.c.stage == card["stage"])
            .values(updated_at=time.time(), **values)
        )
        card.update(values)

    # Artifacts and checks ----------------------------------------------------------------

    def artifacts(self, card_id) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(artifacts)
                    .where(artifacts.c.card_id == card_id)
                    .order_by(artifacts.c.kind, artifacts.c.version.desc())
                ).mappings()
            ]

    def latest_artifact(self, card_id, kind, tx=None) -> dict | None:
        query = (
            select(artifacts)
            .where(artifacts.c.card_id == card_id, artifacts.c.kind == kind)
            .order_by(artifacts.c.version.desc())
            .limit(1)
        )
        if tx is not None:
            return row(tx.execute(query).mappings().first())
        with self.db.read() as c:
            return row(c.execute(query).mappings().first())

    def add_artifact(self, tx, card_id, kind, content: str, author: str, run_id: int | None = None) -> int:
        version = (
            tx.scalar(
                select(func.max(artifacts.c.version)).where(
                    artifacts.c.card_id == card_id, artifacts.c.kind == kind
                )
            )
            or 0
        ) + 1
        tx.execute(
            insert(artifacts).values(
                card_id=card_id,
                kind=kind,
                version=version,
                content=content,
                author=author,
                created_at=time.time(),
                run_id=run_id,
            )
        )
        return version

    def checks(self, card_id, tx=None) -> list[dict]:
        query = select(checks).where(checks.c.card_id == card_id).order_by(checks.c.name)
        if tx is not None:
            return [dict(r) for r in tx.execute(query).mappings()]
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def put_check(
        self,
        tx,
        card_id,
        name,
        status,
        url=None,
        summary=None,
        *,
        source="manual",
        head_sha=None,
        required=True,
    ):
        tx.execute(delete(checks).where(checks.c.card_id == card_id, checks.c.name == name))
        tx.execute(
            insert(checks).values(
                card_id=card_id,
                name=name[:100],
                status=status,
                url=url,
                summary=summary[:1000] if summary else summary,
                source=source,
                head_sha=head_sha,
                required=required,
                updated_at=time.time(),
            )
        )

    def clear_github_checks(self, tx, card_id):
        """Every GitHub check of the card except the review, before a new head SHA's checks."""
        tx.execute(
            delete(checks).where(
                checks.c.card_id == card_id, checks.c.source == "github", checks.c.name != "review"
            )
        )
