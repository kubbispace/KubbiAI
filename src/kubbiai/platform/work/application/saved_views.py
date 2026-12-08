"""Saved views and boards: the filter tree is validated on the server and evaluated there; a board
groups items by column (statuses), shows WIP and swimlanes; dropping a card asks for the first
transition the column allows, so a board never skips the flow or a gate."""

from __future__ import annotations

from kubbiai.platform.shared.application.ports import UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, NotFound
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.items import ItemService, VersionConflict
from kubbiai.platform.work.domain import views as rules
from kubbiai.platform.work.domain.policy import policy

BOARD_ITEMS = 1000


class SavedViews:
    def __init__(self, uow: UnitOfWork, items: ItemService):
        self.uow, self.items, self.repo = uow, items, items.repo

    def _statuses(self, team_id) -> list[str]:
        return [s["key"] for s in self.items.workflow_for(team_id)["statuses"]]

    def view_view(self, row: dict, actor: Actor) -> dict:
        people = self.items.teams.directory()
        return {
            "id": row["id"],
            "name": row["name"],
            "scope": row["scope"],
            "team_id": row["team_id"],
            "owner": row["owner"],
            "owner_person": people.view(row["owner"]),
            "layout": row["layout"],
            "filter": row["filter"],
            "sort": row["sort"],
            "columns": row["columns"],
            "board": row["board"],
            "version": row["version"],
            "editable": policy.can(actor, "view.edit", row),
            "updated_at": iso(row["updated_at"]),
        }

    def visible(self, actor: Actor, view_id: int) -> dict:
        row = self.repo.view(view_id)
        if row is None or not policy.can(actor, "view.see", row):
            raise NotFound("view_not_found")
        return row

    def list(self, actor: Actor, team_id=None) -> dict:
        rows = [r for r in self.repo.views(team_id) if policy.can(actor, "view.see", r)]
        return {"data": [self.view_view(r, actor) for r in rows]}

    def _checked(self, actor: Actor, values: dict) -> dict:
        checked = rules.validate_view(values, self.items.catalog(), self._statuses(values.get("team_id")))
        if checked["scope"] == "team" and not (actor.admin or actor.member_of(checked["team_id"])):
            raise Forbidden("not_a_team_member")
        if checked["scope"] == "org" and not actor.admin:
            raise Forbidden()
        return checked

    def create(self, actor: Actor, body: dict) -> dict:
        checked = self._checked(actor, body)
        with self.uow.begin() as tx:
            view_id = self.repo.insert_view(tx, actor.subject, checked)
        return self.view_view(self.repo.view(view_id), actor)

    def get(self, actor: Actor, view_id: int) -> dict:
        return self.view_view(self.visible(actor, view_id), actor)

    def patch(self, actor: Actor, view_id: int, version: int | None, body: dict) -> dict:
        row = self.visible(actor, view_id)
        policy.require(actor, "view.edit", row)
        if version is not None and version != row["version"]:
            raise VersionConflict()
        merged = {
            k: row[k] for k in ("name", "scope", "team_id", "layout", "filter", "sort", "columns", "board")
        }
        checked = self._checked(actor, {**merged, **body})
        with self.uow.begin() as tx:
            self.repo.update_view(tx, view_id, row["version"], checked)
        return self.view_view(self.repo.view(view_id), actor)

    def delete(self, actor: Actor, view_id: int) -> dict:
        row = self.visible(actor, view_id)
        policy.require(actor, "view.edit", row)
        with self.uow.begin() as tx:
            self.repo.delete_view(tx, view_id)
        return {"id": view_id, "deleted": True}

    def data(self, actor: Actor, view_id: int, quick_ids=(), cursor=None, limit=50) -> dict:
        row = self.visible(actor, view_id)
        extra = rules.quick(row, quick_ids)
        if row["layout"] == "list":
            return self.items.search(
                actor, row["filter"], row["sort"], cursor=cursor, limit=limit, extra=extra
            )
        found = self.items.search(actor, row["filter"], row["sort"], extra=extra, all_items=True)
        board = rules.layout(row["board"], found["data"][:BOARD_ITEMS])
        return {**board, "total": found["total"]}

    def move(
        self, actor: Actor, view_id: int, key: str, column_id: str, before_key=None, after_key=None
    ) -> dict:
        """Drop on a column: the first status of the column the flow lets this person reach."""
        row = self.visible(actor, view_id)
        if row["layout"] != "board":
            raise Conflict("not_a_board")
        column = rules.column(row["board"], column_id)
        item = self.items.visible(actor, key)
        if item["status"] not in column["statuses"]:
            options = [o for o in self.items.transitions(actor, item) if o["to"] in column["statuses"]]
            allowed = [o for o in options if o["allowed"] and not o.get("reject")]
            if not allowed:
                reason = options[0]["reason"] if options else "transition_not_allowed"
                raise Forbidden(reason) if reason == "transition_role" else Conflict(reason)
            self.items.transition(actor, key, allowed[0]["to"], source="ui")
        if before_key or after_key:
            self.items.rank(actor, key, before_key, after_key)
        return self.items.view(self.items.repo.item_by_key(key), actor)
