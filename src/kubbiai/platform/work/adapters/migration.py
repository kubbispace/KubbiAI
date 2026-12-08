"""v3 upgrade of an existing database: the card columns of the items, their indexes, and the
backfill that turns every pipeline card into a `story` item (status from its stage, reporter =
requester, rank by creation order, version 1). Idempotent: only rows without a type are touched."""

from __future__ import annotations

from sqlalchemy import inspect, select, text, update

from kubbiai.platform.work.adapters.tables import CARD_V3_COLUMNS, cards
from kubbiai.platform.work.domain import rank
from kubbiai.platform.work.domain.stages import TERMINAL
from kubbiai.platform.work.domain.workflows import DEFAULT_WORKFLOW, status_for_stage

INDEXED = ("status", "rank", "type_key", "parent_id", "assignee", "sprint_id")
# PostgreSQL: the JSON columns the filters read are `jsonb` with GIN (containment, `@>`).
DOCUMENTS = ("fields", "labels", "components", "ancestor_ids")


def upgrade_items(engine):
    present = {c["name"] for c in inspect(engine).get_columns("platform_cards")}
    with engine.begin() as c:
        for name, kind in CARD_V3_COLUMNS.items():
            if name not in present:
                # Fixed identifiers from this module, never from input.
                c.execute(text(f"ALTER TABLE platform_cards ADD COLUMN {name} {kind}"))  # nosec B608
        for name in INDEXED:
            c.execute(text(f"CREATE INDEX IF NOT EXISTS ix_platform_cards_{name} ON platform_cards ({name})"))  # nosec B608
        if engine.dialect.name == "postgresql":
            kinds = dict(
                c.execute(
                    text(
                        "SELECT column_name, data_type FROM information_schema.columns "
                        "WHERE table_name = 'platform_cards'"
                    )
                ).all()
            )
            for name in DOCUMENTS:
                # Fixed identifiers from this module, never from input.
                if kinds.get(name) == "json":
                    alter = f"ALTER TABLE platform_cards ALTER COLUMN {name} TYPE jsonb USING {name}::jsonb"  # nosec B608
                    c.execute(text(alter))
                index = f"ix_platform_cards_{name}_gin ON platform_cards USING gin ({name} jsonb_path_ops)"
                c.execute(text("CREATE INDEX IF NOT EXISTS " + index))
        rows = c.execute(
            select(cards.c.id, cards.c.team_id, cards.c.stage, cards.c.updated_at)
            .where(cards.c.type_key.is_(None))
            .order_by(cards.c.created_at, cards.c.id)
        ).all()
        by_team: dict = {}
        for found in rows:
            by_team.setdefault(found.team_id, []).append(found)
        for members in by_team.values():
            for found, key in zip(members, rank.spread(len(members)), strict=True):
                c.execute(
                    update(cards)
                    .where(cards.c.id == found.id)
                    .values(
                        type_key="story",
                        status=status_for_stage(DEFAULT_WORKFLOW, None, found.stage),
                        pipeline=True,
                        ancestor_ids=[],
                        priority=3,
                        labels=[],
                        components=[],
                        fields={},
                        flagged=False,
                        rank=key,
                        version=1,
                        resolved_at=found.updated_at if found.stage in TERMINAL else None,
                    )
                )
