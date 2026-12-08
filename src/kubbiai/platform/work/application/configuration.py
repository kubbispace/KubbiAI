"""Work configuration: item types (organization), each team's flow, custom field definitions
(organization, team or product), team key prefixes, and the schema the forms and filters read.
Defaults (types and the SEG flow) are created at start; the SEG example fields only in the demo."""

from __future__ import annotations

from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound
from kubbiai.platform.work.application.items import ItemService, VersionConflict
from kubbiai.platform.work.domain import fields as custom
from kubbiai.platform.work.domain import filters
from kubbiai.platform.work.domain.items import PRIORITIES, check_prefix
from kubbiai.platform.work.domain.links import LINK_TYPES
from kubbiai.platform.work.domain.policy import policy
from kubbiai.platform.work.domain.space_types import PRESETS, check_space_types
from kubbiai.platform.work.domain.stages import STAGES
from kubbiai.platform.work.domain.workflows import (
    DEFAULT_TYPES,
    DEFAULT_WORKFLOW,
    validate_type,
    validate_workflow,
)

ORGANIZATION = 0


def field_view(d: dict) -> dict:
    scope = "product" if d["product_id"] else ("team" if d["team_id"] else "organization")
    return {
        "id": d["id"],
        "scope": scope,
        "team_id": d["team_id"] or None,
        "product_id": d["product_id"] or None,
        **{
            k: d[k]
            for k in ("key", "label", "kind", "options", "applies_to", "required_for", "position", "archived")
        },
        "open_options": bool(d.get("open_options")),
    }


class Configuration:
    def __init__(self, uow: UnitOfWork, items: ItemService, audit: Audit):
        self.uow, self.items, self.repo, self.audit = uow, items, items.repo, audit

    # Defaults ----------------------------------------------------------------------------

    def ensure_defaults(self):
        self.repo.ensure_types(list(DEFAULT_TYPES))
        if self.repo.own_workflow(None) is None:
            try:
                with self.uow.begin() as tx:
                    self.repo.put_workflow(tx, None, validate_workflow(DEFAULT_WORKFLOW), "system", None)
            except Conflict:
                pass  # another replica created it first

    def seed_examples(self):
        """The SEG field definitions, at the organization level (demo only)."""
        for values in custom.SEG_FIELDS:
            try:
                with self.uow.begin() as tx:
                    self.repo.insert_definition(tx, None, None, custom.validate_definition(values))
            except Conflict:
                continue

    # Schema ------------------------------------------------------------------------------

    def workflow_view(self, team_id) -> dict:
        flow = self.items.workflow_for(team_id)
        own = bool(team_id) and flow.get("team_id") == team_id
        return {
            "team_id": team_id,
            "own": own,
            "name": flow["name"],
            "statuses": flow["statuses"],
            "transitions": flow["transitions"],
            "version": flow.get("version", 0),
            "inherited_version": None if own else flow.get("version", 0),
        }

    def schema(self, actor: Actor, team_id=None, product_id=None) -> dict:
        definitions = self.repo.definitions(team_id, product_id)
        return {
            "types": [t for t in self.repo.types() if not t["archived"]],
            # What "Criar item" offers in this space (None: every type).
            "space_types": self.items.space_types(team_id) if team_id else None,
            "workflow": self.workflow_view(team_id),
            "fields": [field_view(d) for d in definitions if not d["archived"]],
            "link_types": [{"key": k, **v} for k, v in LINK_TYPES.items()],
            "priorities": [{"value": k, "name": v} for k, v in PRIORITIES.items()],
            "stages": list(STAGES),
            "filter": {
                "fields": filters.catalog(self.repo.all_definitions()),
                "operators": {k: list(v) for k, v in filters.OPERATORS.items()},
                "sortable": list(filters.SORTABLE),
            },
        }

    # Types -------------------------------------------------------------------------------

    def types(self, actor: Actor) -> dict:
        return {"data": self.repo.types()}

    def put_type(self, actor: Actor, values: dict, *, create: bool) -> dict:
        policy.require(actor, "config.organization", None)
        if not create:
            current = next((t for t in self.repo.types() if t["key"] == values.get("key")), None)
            if current is None:
                raise NotFound("type_not_found")
            values = {**current, **values}
        checked = validate_type(values)
        with self.uow.begin() as tx:
            self.repo.put_type(tx, checked, create=create)
            self.audit.record(tx, actor.subject, "work_type_saved", {"key": checked["key"]})
        return next(t for t in self.repo.types() if t["key"] == checked["key"])

    # Workflows ---------------------------------------------------------------------------

    def _manage(self, actor: Actor, team_id):
        if team_id:
            if self.items.teams.team(team_id) is None:
                raise NotFound("team_not_found")
            policy.require(actor, "config.team", team_id)
        else:
            policy.require(actor, "config.organization", None)

    def put_workflow(self, actor: Actor, team_id, body: dict, version: int | None) -> dict:
        self._manage(actor, team_id)
        own = self.repo.own_workflow(team_id)
        if own is not None and version != own["version"]:
            raise VersionConflict()
        if team_id:
            in_use = self.repo.statuses_in_use([team_id])
        else:
            in_use = self.repo.statuses_in_use(None, excluding=self.repo.team_workflow_ids())
        checked = validate_workflow(body, in_use)
        with self.uow.begin() as tx:
            self.repo.put_workflow(tx, team_id, checked, actor.subject, own["version"] if own else None)
            self.audit.record(tx, actor.subject, "work_workflow_saved", {"team_id": team_id or None})
        return self.workflow_view(team_id)

    # Fields ------------------------------------------------------------------------------

    def _field_scope(self, actor: Actor, team_id, product_id):
        if product_id:
            product = self.items.work_repo.product(product_id)
            if product is None:
                raise NotFound("product_not_found")
            if team_id and product["team_id"] != team_id:
                raise Invalid("product_not_in_team")
            policy.require(actor, "config.team", product["team_id"])
            return None, product_id
        self._manage(actor, team_id)
        return team_id, None

    def fields(self, actor: Actor, team_id=None, product_id=None) -> dict:
        return {"data": [field_view(d) for d in self.repo.definitions(team_id, product_id)]}

    def create_field(self, actor: Actor, body: dict) -> dict:
        team_id, product_id = self._field_scope(actor, body.get("team_id"), body.get("product_id"))
        values = {k: v for k, v in body.items() if k not in ("team_id", "product_id")}
        checked = custom.validate_definition(values)
        with self.uow.begin() as tx:
            definition_id = self.repo.insert_definition(tx, team_id, product_id, checked)
            self.audit.record(tx, actor.subject, "work_field_saved", {"key": checked["key"]})
        return field_view(self.repo.definition(definition_id))

    def patch_field(self, actor: Actor, definition_id: int, body: dict) -> dict:
        current = self.repo.definition(definition_id)
        if current is None:
            raise NotFound("field_not_found")
        self._field_scope(actor, current["team_id"] or None, current["product_id"] or None)
        checked = custom.validate_definition(body, current)
        with self.uow.begin() as tx:
            self.repo.update_definition(tx, definition_id, checked)
            self.audit.record(tx, actor.subject, "work_field_saved", {"key": checked["key"]})
        return field_view(self.repo.definition(definition_id))

    def add_option(self, actor: Actor, definition_id: int, label: str) -> dict:
        """A person adds a choice to a field from the item: whoever configures the field always may;
        people of the field's team(s) may when the field is open to it. An archived choice with the
        same name is not brought back here (the person who configures the field restores it)."""
        current = self.repo.definition(definition_id)
        if current is None or current["archived"]:
            raise NotFound("field_not_found")
        team_id, product_id = current["team_id"] or None, current["product_id"] or None
        if not self._may_add_option(actor, current, team_id, product_id):
            raise Forbidden("options_closed")
        options, option, created = custom.add_option(current, label)
        if option.get("archived"):
            raise Conflict("option_archived")
        if created:
            with self.uow.begin() as tx:
                self.repo.update_definition(tx, definition_id, {"options": options})
                self.audit.record(
                    tx,
                    actor.subject,
                    "work_field_option_added",
                    {"key": current["key"], "option": option["id"], "label": option["label"]},
                )
        return {
            "field": field_view(self.repo.definition(definition_id)),
            "option": option,
            "created": created,
        }

    def _may_add_option(self, actor: Actor, field: dict, team_id, product_id) -> bool:
        if product_id:
            product = self.items.work_repo.product(product_id)
            owner = product["team_id"] if product else None
        else:
            owner = team_id
        manages = actor.admin if owner is None else actor.leads(owner)
        if manages:
            return True
        if not field.get("open_options"):
            return False
        # An organization field is shared: anyone who belongs to a team may add to it.
        return bool(actor.team_ids) if owner is None else actor.member_of(owner)

    # Space types --------------------------------------------------------------------------

    def space_types(self, actor: Actor, team_id: int) -> dict:
        if self.items.teams.team(team_id) is None or not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        found = self.repo.space_types(team_id)
        return {
            "team_id": team_id,
            "types": list(found["types"]) if found else None,
            "preset": found["preset"] if found else None,
            "presets": [{"key": k, **v} for k, v in PRESETS.items()],
        }

    def put_space_types(
        self, actor: Actor, team_id: int, types: list[str] | None, preset: str | None
    ) -> dict:
        self._manage(actor, team_id)
        chosen, kept_preset = check_space_types(types, preset, self.items.types())
        with self.uow.begin() as tx:
            self.repo.put_space_types(tx, team_id, chosen, kept_preset, actor.subject)
            self.audit.record(
                tx,
                actor.subject,
                "work_space_types",
                {"team_id": team_id, "types": chosen, "preset": kept_preset},
            )
        return self.space_types(actor, team_id)

    def accepts(self, team_id: int, type_key: str) -> bool:
        """For alert sources: the team's space uses this type."""
        allowed = self.items.space_types(team_id)
        return allowed is None or type_key in allowed

    def teams_accepting(self, type_key: str, team_ids) -> list[int]:
        chosen = self.repo.all_space_types()
        return [t for t in team_ids if t not in chosen or type_key in chosen[t]]

    # Key prefixes ------------------------------------------------------------------------

    def settings(self, actor: Actor, team_id: int) -> dict:
        team = self.items.teams.team(team_id)
        if team is None or not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        found = self.repo.settings(team_id)
        return {"team_id": team_id, "key_prefix": found["key_prefix"] if found else None}

    def put_settings(self, actor: Actor, team_id: int, prefix: str) -> dict:
        self._manage(actor, team_id)
        check_prefix(prefix)
        with self.uow.begin() as tx:
            self.repo.put_settings(tx, team_id, prefix)
            self.audit.record(tx, actor.subject, "work_key_prefix", {"team_id": team_id, "prefix": prefix})
        return self.settings(actor, team_id)
