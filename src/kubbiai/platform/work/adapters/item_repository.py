"""SQL of the v3 items: configuration (types, flows, fields, key prefixes), items with optimistic
versions, the per-field history and periods, comments, watchers, links, attachments and views."""

from __future__ import annotations

import re
import time

from sqlalchemy import and_, delete, func, insert, or_, select, update

from kubbiai.platform.shared.adapters.db import Database, Queries, insert_new, upsert
from kubbiai.platform.shared.domain.errors import Conflict
from kubbiai.platform.work.adapters.filter_sql import Compiler, order_by
from kubbiai.platform.work.adapters.tables import (
    attachments,
    cards,
    comments,
    field_definitions,
    item_changes,
    item_links,
    item_periods,
    item_types,
    key_sequences,
    products,
    space_types,
    team_settings,
    views,
    vocabulary,
    watchers,
    workflows,
)

ORGANIZATION = 0


class SqlItemRepository(Queries):
    def __init__(self, db: Database):
        self.db = db

    # Types -------------------------------------------------------------------------------

    def types(self) -> list[dict]:
        return self._all(select(item_types).order_by(item_types.c.position, item_types.c.key))

    def ensure_types(self, defaults: list[dict]):
        with self.db.begin() as tx:
            for position, values in enumerate(defaults):
                insert_new(tx, item_types, {**values, "archived": False, "position": position}, ["key"])

    def put_type(self, tx, values: dict, *, create: bool) -> None:
        if create:
            position = (tx.scalar(select(func.max(item_types.c.position))) or 0) + 1
            if not insert_new(tx, item_types, {**values, "position": position}, ["key"]):
                raise Conflict("type_exists")
            return
        if not tx.execute(
            update(item_types).where(item_types.c.key == values["key"]).values(**values)
        ).rowcount:
            raise Conflict("type_not_found")

    # Workflows ---------------------------------------------------------------------------

    def workflow(self, team_id: int | None) -> dict | None:
        """The team's own flow, else the organization's."""
        rows = self._all(
            select(workflows).where(workflows.c.team_id.in_([team_id or ORGANIZATION, ORGANIZATION]))
        )
        own = next((r for r in rows if r["team_id"] == (team_id or ORGANIZATION)), None)
        return own or next((r for r in rows if r["team_id"] == ORGANIZATION), None)

    def own_workflow(self, team_id: int | None) -> dict | None:
        return self._one(select(workflows).where(workflows.c.team_id == (team_id or ORGANIZATION)))

    def team_workflow_ids(self) -> set[int]:
        with self.db.read() as c:
            return set(
                c.execute(select(workflows.c.team_id).where(workflows.c.team_id != ORGANIZATION)).scalars()
            )

    def put_workflow(self, tx, team_id: int | None, values: dict, actor: str, expected: int | None) -> int:
        owner = team_id or ORGANIZATION
        now = time.time()
        if expected is None:
            if not insert_new(
                tx,
                workflows,
                {"team_id": owner, **values, "version": 1, "updated_by": actor, "updated_at": now},
                ["team_id"],
            ):
                raise Conflict("version_conflict")
            return 1
        changed = tx.execute(
            update(workflows)
            .where(workflows.c.team_id == owner, workflows.c.version == expected)
            .values(**values, version=expected + 1, updated_by=actor, updated_at=now)
        ).rowcount
        if not changed:
            raise Conflict("version_conflict")
        return expected + 1

    def statuses_in_use(self, team_ids: list[int] | None, excluding=()) -> set[str]:
        """Statuses items hold: of the given teams, or (None) of every team not in `excluding`."""
        query = select(cards.c.status).distinct().where(cards.c.status.is_not(None))
        if team_ids is not None:
            query = query.where(cards.c.team_id.in_(team_ids))
        elif excluding:
            query = query.where(or_(cards.c.team_id.is_(None), cards.c.team_id.not_in(list(excluding))))
        with self.db.read() as c:
            return set(c.execute(query).scalars())

    # Field definitions -------------------------------------------------------------------

    def definitions(self, team_id=None, product_id=None) -> list[dict]:
        """Organization fields plus the team's and the product's own."""
        scopes = [(ORGANIZATION, ORGANIZATION)]
        if team_id:
            scopes.append((team_id, ORGANIZATION))
        if product_id:
            scopes.append((ORGANIZATION, product_id))
        query = select(field_definitions).where(
            or_(
                *(
                    (field_definitions.c.team_id == t) & (field_definitions.c.product_id == p)
                    for t, p in scopes
                )
            )
        )
        return self._all(query.order_by(field_definitions.c.position, field_definitions.c.id))

    def all_definitions(self) -> list[dict]:
        return self._all(
            select(field_definitions).order_by(field_definitions.c.position, field_definitions.c.id)
        )

    def definition(self, definition_id: int) -> dict | None:
        return self._one(select(field_definitions).where(field_definitions.c.id == definition_id))

    def insert_definition(self, tx, team_id, product_id, values: dict) -> int:
        record = {
            "team_id": team_id or ORGANIZATION,
            "product_id": product_id or ORGANIZATION,
            **values,
            "created_at": time.time(),
        }
        if not insert_new(tx, field_definitions, record, ["team_id", "product_id", "key"]):
            raise Conflict("field_exists")
        return tx.scalar(
            select(field_definitions.c.id).where(
                field_definitions.c.team_id == record["team_id"],
                field_definitions.c.product_id == record["product_id"],
                field_definitions.c.key == values["key"],
            )
        )

    def update_definition(self, tx, definition_id: int, values: dict):
        tx.execute(update(field_definitions).where(field_definitions.c.id == definition_id).values(**values))

    # Key prefixes and sequences ----------------------------------------------------------

    def settings(self, team_id: int, tx=None) -> dict | None:
        return self._one(select(team_settings).where(team_settings.c.team_id == team_id), tx)

    def prefixes(self, excluding_team=None) -> set[str]:
        """Prefixes other teams and the products already use."""
        query = select(team_settings.c.key_prefix)
        if excluding_team is not None:
            query = query.where(team_settings.c.team_id != excluding_team)
        with self.db.read() as c:
            return set(c.execute(query).scalars()) | set(c.execute(select(products.c.key)).scalars())

    def claim_prefix(self, tx, team_id: int, prefix: str) -> str:
        """The team's first prefix; when a parallel request set it first, that one stays."""
        insert_new(tx, team_settings, {"team_id": team_id, "key_prefix": prefix}, ["team_id"])
        return tx.scalar(select(team_settings.c.key_prefix).where(team_settings.c.team_id == team_id))

    def put_settings(self, tx, team_id: int, prefix: str):
        owner = tx.scalar(select(team_settings.c.team_id).where(team_settings.c.key_prefix == prefix))
        product = tx.scalar(select(products.c.id).where(products.c.key == prefix))
        if (owner is not None and owner != team_id) or product is not None or prefix == "REQ":
            raise Conflict("key_prefix_taken")
        upsert(tx, team_settings, {"team_id": team_id, "key_prefix": prefix}, ["team_id"])

    # Space types (ADR 0009 follow-up) ----------------------------------------------------

    def space_types(self, team_id, tx=None) -> dict | None:
        if team_id is None:
            return None
        return self._one(select(space_types).where(space_types.c.team_id == team_id), tx)

    def all_space_types(self) -> dict[int, list[str]]:
        with self.db.read() as c:
            return {
                r.team_id: list(r.types)
                for r in c.execute(select(space_types.c.team_id, space_types.c.types))
            }

    def put_space_types(self, tx, team_id: int, types: list[str] | None, preset: str | None, subject: str):
        if types is None:
            tx.execute(delete(space_types).where(space_types.c.team_id == team_id))
            return
        upsert(
            tx,
            space_types,
            {
                "team_id": team_id,
                "types": types,
                "preset": preset,
                "updated_by": subject,
                "updated_at": time.time(),
            },
            ["team_id"],
        )

    def next_number(self, tx, prefix: str) -> int:
        """The next key number of a prefix, atomic across requests and replicas."""
        if tx.scalar(select(key_sequences.c.last).where(key_sequences.c.prefix == prefix)) is None:
            pattern = re.compile(re.escape(prefix) + r"-(\d+)")
            existing = tx.execute(select(cards.c.key).where(cards.c.key.like(prefix + "-%"))).scalars()
            highest = max((int(m[1]) for k in existing if (m := pattern.fullmatch(k))), default=0)
            insert_new(tx, key_sequences, {"prefix": prefix, "last": highest}, ["prefix"])
        return tx.execute(
            update(key_sequences)
            .where(key_sequences.c.prefix == prefix)
            .values(last=key_sequences.c.last + 1)
            .returning(key_sequences.c.last)
        ).scalar_one()

    # Items -------------------------------------------------------------------------------

    def insert_item(self, tx, values: dict) -> int:
        now = time.time()
        return tx.execute(
            insert(cards).values(
                status_detail="", release_approved=False, created_at=now, updated_at=now, version=1, **values
            )
        ).inserted_primary_key[0]

    def item(self, item_id, tx=None) -> dict | None:
        return self._one(select(cards).where(cards.c.id == item_id), tx)

    def item_by_key(self, key: str, tx=None) -> dict | None:
        return self._one(select(cards).where(cards.c.key == key), tx)

    def items(self, ids, tx=None) -> dict[int, dict]:
        ids = list(set(ids))
        if not ids:
            return {}
        return {r["id"]: r for r in self._all(select(cards).where(cards.c.id.in_(ids)), tx)}

    def items_by_keys(self, keys) -> dict[str, dict]:
        keys = list(set(keys))
        if not keys:
            return {}
        return {r["key"]: r for r in self._all(select(cards).where(cards.c.key.in_(keys)))}

    def visible_items(self, subject: str, admin: bool, team_ids, team_id=None) -> list[dict]:
        query = select(cards)
        if not admin:
            query = query.where(or_(cards.c.requester == subject, cards.c.team_id.in_(list(team_ids))))
        if team_id is not None:
            query = query.where(cards.c.team_id == team_id)
        return self._all(query)

    def search(
        self, *, subject, admin, team_ids, tree, catalog, ctx, categories, sort, offset=0, limit=None
    ) -> tuple[list[dict], int]:
        """Visible items matching the tree, ordered and paged in SQL (see `filter_sql`)."""
        dialect = self.db.engine.dialect.name
        where = Compiler(dialect, catalog, ctx, categories).compile(tree)
        if not admin:
            where = and_(where, or_(cards.c.requester == subject, cards.c.team_id.in_(list(team_ids))))
        with self.db.read() as c:
            total = c.scalar(select(func.count()).select_from(cards).where(where))
            query = select(cards).where(where).order_by(*order_by(sort, dialect)).offset(offset)
            if limit is not None:
                query = query.limit(limit)
            return [dict(r) for r in c.execute(query).mappings()], total

    def children_of(self, parent_ids) -> list[dict]:
        ids = list(set(parent_ids))
        if not ids:
            return []
        return self._all(select(cards).where(cards.c.parent_id.in_(ids)))

    def team_items(self, team_id, tx=None) -> list[dict]:
        return self._all(select(cards).where(cards.c.team_id == team_id), tx)

    def children(self, item_id) -> list[dict]:
        return self._all(select(cards).where(cards.c.parent_id == item_id).order_by(cards.c.rank, cards.c.id))

    def max_rank(self, tx, team_id) -> str | None:
        return tx.scalar(select(func.max(cards.c.rank)).where(cards.c.team_id == team_id))

    def update_item(self, tx, item: dict, values: dict) -> int:
        """Compare-and-set on the version; raises `version_conflict` when someone wrote first."""
        version = item.get("version") or 1
        changed = tx.execute(
            update(cards)
            .where(cards.c.id == item["id"], cards.c.version == version)
            .values(**values, version=version + 1, updated_at=time.time())
        ).rowcount
        if not changed:
            raise Conflict("version_conflict")
        item.update(values, version=version + 1)
        return version + 1

    def set_ancestors(self, tx, item_id: int, ancestors: list[int]):
        tx.execute(update(cards).where(cards.c.id == item_id).values(ancestor_ids=ancestors))

    # History -----------------------------------------------------------------------------

    def add_changes(self, tx, card_id: int, actor: str, source: str, batch: str, changes: list[dict]):
        now = time.time()
        for change in changes:
            tx.execute(
                insert(item_changes).values(
                    card_id=card_id,
                    batch_id=batch,
                    actor=actor[:300],
                    source=source,
                    field=change["field"][:60],
                    old=change["old"],
                    new=change["new"],
                    created_at=now,
                )
            )

    def changes(self, card_id: int, before_id: int | None, limit: int) -> list[dict]:
        query = select(item_changes).where(item_changes.c.card_id == card_id)
        if before_id:
            query = query.where(item_changes.c.id < before_id)
        return self._all(query.order_by(item_changes.c.id.desc()).limit(limit))

    def open_period(self, tx, card_id: int, dimension: str, value):
        now = time.time()
        tx.execute(
            update(item_periods)
            .where(
                item_periods.c.card_id == card_id,
                item_periods.c.dimension == dimension,
                item_periods.c.ended_at.is_(None),
            )
            .values(ended_at=now)
        )
        if value is not None:
            tx.execute(
                insert(item_periods).values(
                    card_id=card_id,
                    dimension=dimension,
                    value=str(value)[:256],
                    started_at=now,
                    ended_at=None,
                )
            )

    def periods(self, card_id: int) -> list[dict]:
        return self._all(
            select(item_periods).where(item_periods.c.card_id == card_id).order_by(item_periods.c.id)
        )

    # Comments ----------------------------------------------------------------------------

    def add_comment(self, tx, card_id: int, author: str, body: str, mentions: list[str]) -> int:
        return tx.execute(
            insert(comments).values(
                card_id=card_id, author=author, body_md=body, mentions=mentions, created_at=time.time()
            )
        ).inserted_primary_key[0]

    def comment(self, comment_id: int, tx=None) -> dict | None:
        return self._one(select(comments).where(comments.c.id == comment_id), tx)

    def comments(self, card_id: int) -> list[dict]:
        return self._all(select(comments).where(comments.c.card_id == card_id).order_by(comments.c.id))

    def update_comment(self, tx, comment_id: int, **values):
        tx.execute(update(comments).where(comments.c.id == comment_id).values(**values))

    # Watchers ----------------------------------------------------------------------------

    def watch(self, tx, card_id: int, subject: str, reason: str) -> bool:
        values = {"card_id": card_id, "subject": subject, "reason": reason, "created_at": time.time()}
        return insert_new(tx, watchers, values, ["card_id", "subject"])

    def unwatch(self, tx, card_id: int, subject: str):
        tx.execute(delete(watchers).where(watchers.c.card_id == card_id, watchers.c.subject == subject))

    def watchers(self, card_id: int, tx=None) -> list[dict]:
        return self._all(
            select(watchers).where(watchers.c.card_id == card_id).order_by(watchers.c.created_at), tx
        )

    # Links -------------------------------------------------------------------------------

    def add_link(self, tx, source: int, target: int, link_type: str, actor: str) -> int:
        values = {
            "source_id": source,
            "target_id": target,
            "link_type": link_type,
            "created_by": actor,
            "created_at": time.time(),
        }
        if not insert_new(tx, item_links, values, ["source_id", "target_id", "link_type"]):
            raise Conflict("link_exists")
        return tx.scalar(
            select(item_links.c.id).where(
                item_links.c.source_id == source,
                item_links.c.target_id == target,
                item_links.c.link_type == link_type,
            )
        )

    def link(self, link_id: int) -> dict | None:
        return self._one(select(item_links).where(item_links.c.id == link_id))

    def links(self, card_id: int) -> list[dict]:
        return self._all(
            select(item_links)
            .where(or_(item_links.c.source_id == card_id, item_links.c.target_id == card_id))
            .order_by(item_links.c.id)
        )

    def delete_link(self, tx, link_id: int):
        tx.execute(delete(item_links).where(item_links.c.id == link_id))

    # Attachments -------------------------------------------------------------------------

    def add_attachment(self, tx, values: dict) -> int:
        return tx.execute(insert(attachments).values(**values, created_at=time.time())).inserted_primary_key[
            0
        ]

    def attachment(self, attachment_id: int) -> dict | None:
        return self._one(select(attachments).where(attachments.c.id == attachment_id))

    def attachments(self, card_id: int) -> list[dict]:
        return self._all(
            select(attachments).where(attachments.c.card_id == card_id).order_by(attachments.c.id)
        )

    def delete_attachment(self, tx, attachment_id: int):
        tx.execute(delete(attachments).where(attachments.c.id == attachment_id))

    # Views -------------------------------------------------------------------------------

    def insert_view(self, tx, owner: str, values: dict) -> int:
        now = time.time()
        return tx.execute(
            insert(views).values(owner=owner, **values, version=1, created_at=now, updated_at=now)
        ).inserted_primary_key[0]

    def view(self, view_id: int) -> dict | None:
        return self._one(select(views).where(views.c.id == view_id))

    def views(self, team_id=None) -> list[dict]:
        query = select(views).order_by(views.c.name, views.c.id)
        if team_id is not None:
            query = query.where(or_(views.c.team_id == team_id, views.c.team_id.is_(None)))
        return self._all(query)

    def update_view(self, tx, view_id: int, expected: int, values: dict) -> int:
        changed = tx.execute(
            update(views)
            .where(views.c.id == view_id, views.c.version == expected)
            .values(**values, version=expected + 1, updated_at=time.time())
        ).rowcount
        if not changed:
            raise Conflict("version_conflict")
        return expected + 1

    def delete_view(self, tx, view_id: int):
        tx.execute(delete(views).where(views.c.id == view_id))

    # Team vocabulary (categories and components) --------------------------------------------

    def remember_terms(self, tx, team_id: int, kind: str, names, subject: str) -> None:
        """New terms join the team's catalog; one used again after being archived comes back."""
        now = time.time()
        for name in dict.fromkeys(names):
            created = insert_new(
                tx,
                vocabulary,
                {
                    "team_id": team_id,
                    "kind": kind,
                    "name": name,
                    "created_by": subject,
                    "created_at": now,
                    "archived_at": None,
                },
                ["team_id", "kind", "name"],
            )
            if not created:
                tx.execute(
                    update(vocabulary)
                    .where(
                        vocabulary.c.team_id == team_id,
                        vocabulary.c.kind == kind,
                        vocabulary.c.name == name,
                        vocabulary.c.archived_at.is_not(None),
                    )
                    .values(archived_at=None)
                )

    def terms(self, team_id: int, kind: str) -> list[dict]:
        return self._all(select(vocabulary).where(vocabulary.c.team_id == team_id, vocabulary.c.kind == kind))

    def archive_term(self, tx, team_id: int, kind: str, name: str) -> bool:
        return bool(
            tx.execute(
                update(vocabulary)
                .where(
                    vocabulary.c.team_id == team_id,
                    vocabulary.c.kind == kind,
                    vocabulary.c.name == name,
                    vocabulary.c.archived_at.is_(None),
                )
                .values(archived_at=time.time())
            ).rowcount
        )
