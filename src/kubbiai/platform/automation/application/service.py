"""Automation use cases: agents, heartbeats, runs, the periodic sweep and queued card runs."""

from __future__ import annotations

import json
import time

from kubbiai.platform.automation.application.ports import Cards, Memberships, Models, Tools
from kubbiai.platform.automation.application.runner import Runner
from kubbiai.platform.automation.domain.budget import stale_before
from kubbiai.platform.automation.domain.heartbeat import DEFAULT_REPEAT
from kubbiai.platform.automation.domain.policy import policy
from kubbiai.platform.shared.application.ports import Audit, Live, Outbox, UnitOfWork, card_topic
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Invalid, NotFound
from kubbiai.platform.shared.domain.events import RUN_FINISHED, DomainEvent
from kubbiai.platform.shared.domain.time import iso

REQUIRED_AGENT_FIELDS = (
    "name",
    "connector_ids",
    "monthly_budget_cents",
    "enabled",
    "instructions",
    "purpose",
)


def _person(people, subject):
    return people.view(subject) if people is not None and subject else None


def run_view(run: dict, card_key: str | None = None, people=None, providers=None) -> dict:
    return {
        "id": run["id"],
        "agent_id": run["agent_id"],
        "card_key": card_key,
        "heartbeat_id": run["heartbeat_id"],
        "kind": run["kind"],
        "status": run["status"],
        "input": run["input"],
        "output": run["output"],
        "tokens_in": run["tokens_in"],
        "tokens_out": run["tokens_out"],
        "cost_cents": run["cost_cents"],
        # What ran (ADR 0006); before the start, the model asked for the run, if any.
        "provider_id": run.get("provider_id"),
        "provider_name": (providers or {}).get(run.get("provider_id")),
        "model": run.get("model"),
        "error": run["error"],
        "requested_by": run["requested_by"],
        "requested_by_person": _person(people, run["requested_by"]),
        "started_at": iso(run["started_at"]),
        "finished_at": iso(run["finished_at"]),
        # ADR 0008: a conversation turn's note, stage, stop and steps.
        "note": run.get("note") or "",
        "card_stage": run.get("card_stage"),
        "cancel": run.get("cancel"),
        "steps": run.get("steps") or [],
    }


def message_ids(raw: str | None) -> list[int]:
    """The conversation messages a turn's input hands to it (the work context writes the input)."""
    if not raw or not raw.startswith("{"):
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    found = data.get("messages") if isinstance(data, dict) else None
    return [i for i in found if isinstance(i, int)] if isinstance(found, list) else []


def agent_view(agent: dict, people=None) -> dict:
    return {
        **agent,
        "created_by_person": _person(people, agent.get("created_by")),
        "created_at": iso(agent["created_at"]),
    }


def heartbeat_view(heartbeat: dict, people=None) -> dict:
    # The notice's text is run output: it stays with the runs, which have their own visibility.
    return {
        **{k: v for k, v in heartbeat.items() if k != "notified_text"},
        "created_by_person": _person(people, heartbeat.get("created_by")),
        "last_run_at": iso(heartbeat["last_run_at"]),
        "next_run_at": iso(heartbeat["next_run_at"]),
        "repeat_minutes": heartbeat.get("repeat_minutes") or DEFAULT_REPEAT,
        "notified_at": iso(heartbeat.get("notified_at")),
    }


class AutomationService:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, outbox: Outbox, runner: Runner):
        self.uow, self.repo, self.audit, self.outbox, self.runner = uow, repo, audit, outbox, runner
        self.cards: Cards | None = None
        self.tools: Tools | None = None
        self.memberships: Memberships | None = None
        self.models: Models | None = None  # integrations: choices checked, provider names
        self.teams = None  # identity: team(team_id), directory()
        self.live: Live | None = None  # the items' live feed (ADR 0008)

    def _people(self):
        """Name, login and photo of who requested or created something (never e-mail or teams)."""
        return self.teams.directory() if self.teams is not None else None

    def _providers(self, rows) -> dict:
        ids = {r.get("provider_id") for r in rows} - {None}
        return self.models.provider_names(ids) if self.models is not None and ids else {}

    def _check_model(self, actor: Actor, values: dict, current: dict, area: str, team_id: int):
        """`model` (and `provider_id`) of an agent or heartbeat must be usable now in the area: the
        person sees the provider, it is active, the model is curated in, the policy allows it.
        `model: null` clears both; `provider_id` alone keeps the current model."""
        if not {"model", "provider_id"} & set(values) and not (current.get("model") and "stage" in values):
            return
        model = values["model"] if "model" in values else current.get("model")
        provider_id = (
            values.get("provider_id")
            if "model" in values
            else values.get("provider_id", current.get("provider_id"))
        )
        if model is None:
            if provider_id is not None:
                raise Invalid("model_required")
            values.update(model=None, provider_id=None)
        elif self.models is not None:
            choice = {"provider_id": provider_id, "model": model}
            values.update(self.models.check_choice(actor.subject, area, choice, team_id=team_id))

    @staticmethod
    def _area(stage) -> str:
        """Card work is engineering; operation agents (connectors, heartbeats) are SOC."""
        return "engineering" if stage else "soc"

    # Agents ------------------------------------------------------------------------------

    def agents(self, actor: Actor, team_id=None) -> list[dict]:
        rows = self.repo.agents(None if actor.admin else actor.team_ids)
        people = self._people()
        return [agent_view(a, people) for a in rows if team_id is None or a["team_id"] == team_id]

    def _check_connectors(self, actor: Actor, team_id: int, connector_ids):
        for connector_id in connector_ids:
            # An agent uses team connectors or ones its author owns; never another person's.
            if not self.tools.usable(connector_id, team_id, actor.subject):
                raise Invalid("invalid_connector")

    def create_agent(self, actor: Actor, values: dict) -> dict:
        if self.teams.team(values["team_id"]) is None:
            raise Invalid("unknown_team")
        policy.require(actor, "agent.manage", values)
        self._check_connectors(actor, values["team_id"], values["connector_ids"])
        self._check_model(actor, values, {}, self._area(values.get("stage")), values["team_id"])
        with self.uow.begin() as tx:
            agent_id = self.repo.add_agent(tx, values, actor.subject)
            self.audit.record(
                tx, actor.subject, "agent_created", {"agent_id": agent_id, "team_id": values["team_id"]}
            )
        return agent_view(self.repo.agent(agent_id), self._people())

    def _visible_agent(self, actor: Actor, agent_id) -> dict:
        agent = self.repo.agent(agent_id)
        if agent is None or not policy.can(actor, "agent.view", agent):
            raise NotFound("agent_not_found")
        return agent

    def update_agent(self, actor: Actor, agent_id: int, values: dict) -> dict:
        agent = self._visible_agent(actor, agent_id)
        policy.require(actor, "agent.manage", agent)
        if values.get("connector_ids") is not None:
            self._check_connectors(actor, agent["team_id"], values["connector_ids"])
        for required in REQUIRED_AGENT_FIELDS:
            if required in values and values[required] is None:
                raise Invalid("invalid_request:" + required)
        stage = values["stage"] if "stage" in values else agent["stage"]
        self._check_model(actor, values, agent, self._area(stage), agent["team_id"])
        with self.uow.begin() as tx:
            self.repo.update_agent(tx, agent_id, values)
            self.audit.record(
                tx, actor.subject, "agent_updated", {"agent_id": agent_id, "fields": sorted(values)}
            )
        return agent_view(self.repo.agent(agent_id), self._people())

    def run_agent(self, actor: Actor, agent_id: int, text: str) -> int:
        agent = self._visible_agent(actor, agent_id)
        policy.require(actor, "agent.run", agent)
        if not agent["enabled"]:
            raise Conflict("agent_disabled")
        with self.uow.begin() as tx:
            run_id = self.repo.create_run(
                tx, kind="manual", requested_by=actor.subject, input_text=text, agent_id=agent_id
            )
            self.audit.record(tx, actor.subject, "agent_run", {"agent_id": agent_id, "run_id": run_id})
        return run_id

    def run(self, run_id) -> dict:
        found = self.repo.run(run_id)
        return run_view(found, people=self._people(), providers=self._providers([found]))

    def runs(self, actor: Actor, *, agent_id=None, card_key=None, heartbeat_id=None) -> dict:
        card_id = self.cards.visible_card_id(actor, card_key) if card_key else None
        visible = [] if actor.admin else self.cards.visible_card_ids(actor)
        rows = self.repo.runs_for(
            actor.subject,
            actor.admin,
            actor.team_ids,
            visible,
            agent_id=agent_id,
            card_id=card_id,
            heartbeat_id=heartbeat_id,
        )
        keys = self.cards.keys({r["card_id"] for r in rows if r["card_id"] is not None})
        people, providers = self._people(), self._providers(rows)
        return {"data": [run_view(r, keys.get(r["card_id"]), people, providers) for r in rows]}

    # Heartbeats --------------------------------------------------------------------------

    def heartbeats(self, actor: Actor) -> dict:
        people = self._people()
        return {
            "data": [
                heartbeat_view(h, people)
                for h in self.repo.heartbeats(None if actor.admin else actor.team_ids)
            ]
        }

    def create_heartbeat(self, actor: Actor, values: dict) -> dict:
        agent = self.repo.agent(values["agent_id"])
        if agent is None or not policy.can(actor, "agent.view", agent):
            raise Invalid("unknown_agent")
        policy.require(actor, "heartbeat.create", agent)
        self._check_model(actor, values, {}, "soc", agent["team_id"])
        with self.uow.begin() as tx:
            heartbeat_id = self.repo.add_heartbeat(
                tx, values, actor.subject, time.time() + values["interval_minutes"] * 60
            )
            self.audit.record(tx, actor.subject, "heartbeat_created", {"heartbeat_id": heartbeat_id})
        return heartbeat_view(self.repo.heartbeat(heartbeat_id), self._people())

    def _managed_heartbeat(self, actor: Actor, heartbeat_id) -> dict:
        heartbeat = self.repo.heartbeat(heartbeat_id)
        if heartbeat is None or not policy.can(actor, "heartbeat.view", heartbeat):
            raise NotFound("heartbeat_not_found")
        policy.require(actor, "heartbeat.manage", heartbeat)
        return heartbeat

    def update_heartbeat(self, actor: Actor, heartbeat_id: int, values: dict) -> dict:
        heartbeat = self._managed_heartbeat(actor, heartbeat_id)
        if any(v is None for k, v in values.items() if k not in ("model", "provider_id")):
            raise Invalid("invalid_request")
        agent = self.repo.agent(heartbeat["agent_id"])
        self._check_model(actor, values, heartbeat, "soc", agent["team_id"])
        if "interval_minutes" in values:
            values["next_run_at"] = time.time() + values["interval_minutes"] * 60
        with self.uow.begin() as tx:
            self.repo.update_heartbeat(tx, heartbeat_id, values)
            self.audit.record(
                tx,
                actor.subject,
                "heartbeat_updated",
                {"heartbeat_id": heartbeat_id, "fields": sorted(values)},
            )
        return heartbeat_view(self.repo.heartbeat(heartbeat_id), self._people())

    def run_heartbeat(self, actor: Actor, heartbeat_id: int) -> int:
        heartbeat = self._managed_heartbeat(actor, heartbeat_id)
        with self.uow.begin() as tx:
            run_id = self.repo.create_run(
                tx,
                kind="heartbeat",
                requested_by=heartbeat["created_by"],
                input_text=heartbeat["prompt"],
                agent_id=heartbeat["agent_id"],
                heartbeat_id=heartbeat_id,
                choice=self._heartbeat_choice(heartbeat),
            )
            self.audit.record(
                tx, actor.subject, "heartbeat_run", {"heartbeat_id": heartbeat_id, "run_id": run_id}
            )
        return run_id

    def heartbeat_counts(self, actor: Actor) -> dict:
        result = {"ok": 0, "warn": 0, "crit": 0, "error": 0}
        for item in self.repo.heartbeats(None if actor.admin else actor.team_ids):
            if item["last_status"] in result:
                result[item["last_status"]] += 1
        return result

    # Sweep and queued card runs ----------------------------------------------------------

    def fail_stale_runs(self):
        """Runs lost with their process are failed; a card run tells the work context."""
        with self.uow.begin() as tx:
            for run in self.repo.stale_runs(tx, stale_before()):
                if self.repo.interrupt(tx, run) and run["card_id"] is not None:
                    self.outbox.publish(
                        tx,
                        DomainEvent(
                            RUN_FINISHED,
                            {
                                "run_id": run["id"],
                                "kind": run["kind"],
                                "card_id": run["card_id"],
                                "agent_id": run["agent_id"],
                                "status": "failed",
                                "output": "",
                                "error": "interrupted",
                            },
                        ),
                    )

    def queue_due_heartbeats(self) -> list[int]:
        due = self.repo.claim_due_heartbeats(time.time())
        with self.uow.begin() as tx:
            return [
                self.repo.create_run(
                    tx,
                    kind="heartbeat",
                    requested_by=heartbeat["created_by"],
                    input_text=heartbeat["prompt"],
                    agent_id=heartbeat["agent_id"],
                    heartbeat_id=heartbeat["id"],
                    choice=self._heartbeat_choice(heartbeat),
                )
                for heartbeat in due
            ]

    def accept_run_request(self, event) -> int:
        """Handler of `run.requested` (work): the run row and the processed mark commit together."""
        data = event.data
        with self.uow.begin() as tx:
            self.outbox.done(tx, event)
            agent = self.repo.stage_agent(tx, data["team_id"], data["stage"])
            run_id = self.repo.create_run(
                tx,
                kind=data["kind"],
                requested_by=data["requested_by"],
                input_text=data["input"],
                agent_id=agent["id"] if agent else None,
                card_id=data["card_id"],
                choice=data.get("model_choice"),
                card_stage=data.get("card_stage"),
            )
            if self.live is not None:
                self.live.append(
                    tx,
                    card_topic(data["card_id"]),
                    "turn.queued",
                    {
                        "run_id": run_id,
                        "kind": data["kind"],
                        "card_stage": data.get("card_stage"),
                        "requested_by": data["requested_by"],
                        "messages": message_ids(data["input"]),
                    },
                )
            return run_id

    def stop_turn(self, card_id: int, reason: str) -> int | None:
        """A person stops the item's turn in progress (the work context checked who may)."""
        with self.uow.begin() as tx:
            run = self.repo.active_card_run(card_id, tx)
            if run is None or not self.repo.request_cancel(tx, run["id"], reason):
                return None
            if run["status"] == "queued" and self.repo.cancel_queued(tx, run["id"]):
                # Never started: it ends here, and the work context hears of it like any other end.
                self.runner.publish_end(tx, {**run, "cancel": reason}, "cancelled", "stopped")
                return run["id"]
        self.runner.cancel_local(run["id"])
        return run["id"]

    def active_turn(self, card_id: int) -> dict | None:
        run = self.repo.active_card_run(card_id)
        return run_view(run, people=self._people(), providers=self._providers([run])) if run else None

    # For other contexts ------------------------------------------------------------------

    def card_runs(self, card_id: int) -> list[dict]:
        rows = self.repo.card_runs(card_id)
        people, providers = self._people(), self._providers(rows)
        return [run_view(r, people=people, providers=providers) for r in rows]

    @staticmethod
    def _heartbeat_choice(heartbeat: dict) -> dict | None:
        if not heartbeat.get("model"):
            return None
        return {"provider_id": heartbeat.get("provider_id"), "model": heartbeat["model"]}

    def run_state(self, card_id: int, kind: str) -> tuple[bool, bool]:
        history = self.repo.card_runs(card_id, kind)
        return any(r["status"] in ("queued", "running") for r in history), bool(history) and history[0][
            "status"
        ] == "failed"

    def agents_for_teams(self, team_ids) -> list[dict]:
        agents = self.repo.agents(team_ids)
        latest = self.repo.latest_runs([a["id"] for a in agents])
        result = []
        for item in agents:
            last = latest.get(item["id"])
            result.append(
                {
                    "id": item["id"],
                    "team_id": item["team_id"],
                    "name": item["name"],
                    "stage": item["stage"],
                    "purpose": item["purpose"],
                    "enabled": item["enabled"],
                    "running": bool(last and last["running"]),
                    "last_run": {
                        "id": last["id"],
                        "kind": last["kind"],
                        "status": last["status"],
                        "started_at": iso(last["started_at"]),
                        "finished_at": iso(last["finished_at"]),
                    }
                    if last
                    else None,
                }
            )
        return result
