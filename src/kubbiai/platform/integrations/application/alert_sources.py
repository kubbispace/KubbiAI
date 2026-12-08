"""Alert sources (ADR 0009): declarative connectors whose alerts open items with SLA.

Each tool is a manifest (`integrations/manifests/*.yaml`): its form, auth, streams, pagination and
the mapping of a record to an OCSF Detection Finding. Every `READ_SECONDS` the worker claims the
sources due and reads each stream from its cursor (minus the manifest's lookback, so alerts indexed
late are not lost; repeats are deduplicated by the work context by id and version). One transaction
records the read, moves the cursors and publishes `integrations.alerts_received`. A failed stream keeps
its cursor and shows its code on the card. Secrets are encrypted at rest and never leave the gateway.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time

from kubbiai.platform.integrations.application.tool_actions import run_action
from kubbiai.platform.integrations.domain.alerts import DEFAULT_SLA_GOALS
from kubbiai.platform.integrations.domain.artex_webhook import parse_artex_webhook, verify_webhook_secret
from kubbiai.platform.integrations.domain.finding import SEVERITY, MappingError, item_payload, to_finding
from kubbiai.platform.integrations.domain.manifest import Manifest
from kubbiai.platform.integrations.domain.openapi import ConnectorError, check_base_url
from kubbiai.platform.integrations.domain.policy import policy
from kubbiai.platform.integrations.domain.template import TemplateError, render
from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Invalid, NotFound, Unauthenticated
from kubbiai.platform.shared.domain.events import ALERTS_RECEIVED, DomainEvent
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger("kubbiai.platform")
READ_SECONDS = 60
READ_BUDGET_SECONDS = 45.0
NO_ITEMS = "none"
ZONE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
ITEM_TYPES = ("siem_alert", "incident")
MIN_SEVERITY = {"informational": 1, "low": 2, "medium": 3, "high": 4, "critical": 5}
VALUE_CHARS = 2000


class AlertSources:
    def __init__(
        self,
        uow: UnitOfWork,
        repo,
        audit: Audit,
        outbox: Outbox,
        runtime,
        manifests: dict[str, Manifest],
        *,
        demo: bool,
        demo_tools=None,
    ):
        self.uow, self.repo, self.audit, self.outbox = uow, repo, audit, outbox
        self.runtime, self.manifests, self.demo = runtime, manifests, demo
        # The demo's synthetic Elastic and Falcon (port 8092), offered in the form; None outside the demo.
        self.demo_tools = demo_tools if demo else None
        self.teams = None  # identity: team(team_id), directory()
        self.sla = None  # work: covers(team_id, type) and add_default(actor, team_id, types, goals)
        self.items = None  # work: opened(source_ids) -> {source_id: items opened}
        # work: accepts(team_id, type) and teams_accepting(type, team_ids) — the spaces' item types.
        self.spaces = None
        # ADR 0010: reads take their turn on the tool in the detections lane; None runs them directly.
        self.gateway = None
        # ADR 0011: the edges registry — check(key) refuses an unknown or disabled edge.
        self.edges = None

    # Views -------------------------------------------------------------------------------

    def view(self, source: dict, people=None, opened: dict | None = None) -> dict:
        team = self.teams.team(source["team_id"]) if self.teams is not None else None
        if opened is None:
            opened = self.items.opened([source["id"]]) if self.items is not None else {}
        cursors = source.get("cursors") or {}
        return {
            "id": source["id"],
            "kind": source["kind"],
            "name": source["name"],
            "base_url": source["base_url"],
            "config": source.get("config") or {},
            "team_id": source["team_id"],
            "team_name": team["name"] if team else None,
            "item_type": source["item_type"],
            "settings": self._placed(source)["settings"],
            "enabled": source["enabled"],
            "has_credential": bool(source.get("has_secret")),
            "webhook_url": (
                f"/kubbi/platform/api/integrations/alert-sources/{source['id']}/webhook"
                if source["kind"] == "artex"
                else None
            ),
            "cursors": {
                stream: iso(value) for stream, value in cursors.items() if isinstance(value, int | float)
            },
            "last_poll_at": iso(source["last_poll_at"]),
            "last_error": source["last_error"] if source.get("config") is not None else "reconfigure",
            "last_count": source["last_count"],
            "total_count": source["total_count"],
            "opened": (opened or {}).get(source["id"], 0),
            "sla": self.sla.covers(source["team_id"], source["item_type"])
            if self.sla is not None and source["item_type"] != NO_ITEMS
            else None,
            "created_by": source["created_by"],
            "created_by_person": people.view(source["created_by"]) if people is not None else None,
            "version": source["version"],
        }

    def catalog(self, actor: Actor) -> dict:
        rows = self.repo.sources(None if actor.admin else actor.team_ids)
        people = self.teams.directory() if self.teams is not None else None
        opened = self.items.opened([r["id"] for r in rows]) if self.items is not None else {}
        team_ids = [t["id"] for t in self.teams.teams()] if self.teams is not None else []
        return {
            # Teams whose space takes each item type (a developer space has no incidents).
            "eligible": {
                kind: (self.spaces.teams_accepting(kind, team_ids) if self.spaces is not None else team_ids)
                for kind in ITEM_TYPES
            },
            "kinds": [m.public() for m in self.manifests.values()],
            "sources": [self.view(r, people, opened) for r in rows if r["kind"] in self.manifests],
            "item_types": list(ITEM_TYPES),
            "read_seconds": READ_SECONDS,
            "demo": self.demo_tools,
        }

    def _visible(self, actor: Actor, source_id: int) -> dict:
        source = self.repo.source(source_id)
        if source is None or not policy.can(actor, "alert_source.view", source["team_id"]):
            raise NotFound("alert_source_not_found")
        return source

    def usage(self) -> dict[str, dict[str, int]]:
        """How many connections each edge has, per tool (the edges screen)."""
        found: dict[str, dict[str, int]] = {}
        for row in self.repo.sources(None):
            settings = self._placed(row).get("settings") or {}
            edge = settings.get("edge") or settings.get("zone")
            if edge and row["enabled"]:
                found.setdefault(edge, {})
                found[edge][row["kind"]] = found[edge].get(row["kind"], 0) + 1
        return found

    def connections(self, actor: Actor, kind: str) -> list[dict]:
        """The enabled connections of a tool the person may use (their teams', or all for an admin)."""
        rows = self.repo.sources(None if actor.admin else actor.team_ids)
        return [
            self._placed(r)
            for r in rows
            if r["kind"] == kind and r["enabled"] and r.get("config") is not None
        ]

    def _placed(self, source: dict) -> dict:
        """A global service (manifest `edges: false`) has no edge, whatever an older save kept: the
        platform calls it itself and no edge counts it (ADR 0011)."""
        manifest = self.manifests.get(source.get("kind"))
        settings = source.get("settings") or {}
        if manifest is None or manifest.edges or not ({"edge", "zone"} & set(settings)):
            return source
        return {**source, "settings": {k: v for k, v in settings.items() if k not in ("edge", "zone")}}

    def _defaults(self, source: dict) -> dict:
        """A field the manifest gained after the connection was saved takes its default."""
        manifest = self.manifests.get(source["kind"])
        defaults = {f.key: f.default for f in manifest.fields if f.default is not None} if manifest else {}
        return self._placed({**source, "config": {**defaults, **(source.get("config") or {})}})

    def system_connection(self, source_id: int) -> tuple[dict, dict]:
        """For the platform's own edge executors (ADR 0010): no person, the call was already allowed."""
        source = self.repo.source(source_id)
        if source is None or source.get("config") is None:
            raise NotFound("alert_source_not_found")
        return self._defaults(source), self.repo.secrets(source_id)

    def connection(self, actor: Actor, source_id, kind: str) -> tuple[dict, dict]:
        """A team's configured tool, for the gateway's actions (ADR 0010): its config and secrets."""
        if source_id is None:
            raise Invalid("source_required")
        source = self._visible(actor, int(source_id))
        if source["kind"] != kind or source.get("config") is None or not source["enabled"]:
            raise Invalid("connection_unavailable")
        return self._defaults(source), self.repo.secrets(source["id"])

    def _turn(self, source: dict, stream_id: str):
        if self.gateway is None:
            return _direct()
        return self.gateway.turn(
            kind=source["kind"],
            base_url=source["base_url"],
            lane="deteccao",
            team_id=source["team_id"],
            subject=f"integration:{source['kind']}:{source['id']}",
            action=f"read:{stream_id}",
            hold_seconds=READ_BUDGET_SECONDS + 15,
        )

    def _manifest(self, kind: str) -> Manifest:
        manifest = self.manifests.get(kind)
        if manifest is None:
            raise Invalid("unknown_source_kind")
        if not manifest.available:
            raise Conflict("source_not_available")
        return manifest

    # Configuration -----------------------------------------------------------------------

    def _config(self, manifest: Manifest, given: dict, current: dict | None = None) -> dict:
        """The manifest's non-secret fields, checked: HTTPS URLs (loopback in the demo), enum values,
        patterns; required ones present."""
        config = {}
        for spec in manifest.fields:
            if spec.type == "secret":
                continue
            raw = given.get(spec.key, (current or {}).get(spec.key, spec.default))
            value = str(raw).strip() if raw is not None else ""
            if not value:
                if spec.required:
                    raise Invalid(f"field_required:{spec.key}")
                continue
            if len(value) > VALUE_CHARS:
                raise Invalid(f"invalid_field:{spec.key}")
            if spec.type == "url":
                try:
                    value = check_base_url(value, self.demo)
                except ConnectorError as error:
                    raise Invalid(f"{error.code}:{spec.key}") from None
            elif spec.type == "enum" and value not in {v for v, _label in spec.options}:
                raise Invalid(f"invalid_field:{spec.key}")
            if spec.pattern and not re.fullmatch(spec.pattern, value):
                raise Invalid(f"invalid_field:{spec.key}")
            config[spec.key] = value
        return config

    @staticmethod
    def _secrets(manifest: Manifest, given: dict, current: dict | None) -> dict | None:
        """The secret fields to store: the new ones over the current; None when nothing changed."""
        secret_fields = [f for f in manifest.fields if f.type == "secret"]
        keys = [f.key for f in secret_fields]
        required_keys = [f.key for f in secret_fields if f.required]
        fresh = {k: str(given[k]).strip() for k in keys if str(given.get(k) or "").strip()}
        if any(len(v) > VALUE_CHARS for v in fresh.values()):
            raise Invalid("credential_too_long")
        if current is None:
            missing = [k for k in required_keys if k not in fresh]
            if missing:
                raise Invalid(f"field_required:{missing[0]}")
            return fresh
        return {**current, **fresh} if fresh else None

    def _settings(self, manifest: Manifest, body: dict, current: dict | None = None) -> dict:
        severity = body.get("min_severity") or (current or {}).get("min_severity") or "low"
        if severity not in MIN_SEVERITY:
            raise Invalid("invalid_min_severity")
        # ADR 0011: the edge (datacenter) of this connection; its executor calls the tool unless the
        # edge is central. "zone" is the name it had before the edges (ADR 0010).
        if "edge" in body:
            edge = body["edge"]
        elif "zone" in body:
            edge = body["zone"]
        else:
            edge = (current or {}).get("edge") or (current or {}).get("zone")
        edge = (edge or "").strip().lower()
        if not manifest.edges:
            # A global service has no edge: asking for one is a mistake; an older save loses it.
            if str(body.get("edge") or body.get("zone") or "").strip():
                raise Invalid("edge_not_allowed")
            edge = ""
        if edge and not ZONE.fullmatch(edge):
            raise Invalid("invalid_edge")
        if edge and self.edges is not None:
            self.edges.check(edge)
        # A search-only connection (an edge's Elasticsearch searched by people and agents) reads no
        # alerts: the alerts come from one connection, not again from every edge.
        reads = (
            body["read_alerts"]
            if body.get("read_alerts") is not None
            else (current or {}).get("read_alerts", True)
        )
        return {
            "min_severity": severity,
            **({"edge": edge} if edge else {}),
            **({} if reads else {"read_alerts": False}),
        }

    @staticmethod
    def _item_type(manifest: Manifest, given) -> str:
        """Action-only connectors (firewalls) open no items: their connection has no item type."""
        if not manifest.streams:
            return NO_ITEMS
        item_type = given or manifest.item_type
        if item_type not in ITEM_TYPES:
            raise Invalid("invalid_item_type")
        return item_type

    def _base(self, manifest: Manifest, config: dict) -> str:
        try:
            return str(render(manifest.base_url, {"config": config}, {"config"})).rstrip("/")
        except TemplateError:
            raise Invalid("field_required:base_url") from None

    def create(self, actor: Actor, body: dict) -> dict:
        team_id = body.get("team_id")
        if self.teams is None or not isinstance(team_id, int) or self.teams.team(team_id) is None:
            raise Invalid("unknown_team")
        policy.require(actor, "alert_source.manage", team_id)
        manifest = self._manifest(str(body.get("kind")))
        config = self._config(manifest, body.get("config") or {})
        secrets = self._secrets(manifest, body.get("secrets") or {}, None)
        item_type = self._item_type(manifest, body.get("item_type"))
        self._accepts(team_id, item_type)
        if (
            body.get("create_sla")
            and item_type != NO_ITEMS
            and self.sla is not None
            and not self.sla.covers(team_id, item_type)
        ):
            self.sla.add_default(actor, team_id, [item_type], DEFAULT_SLA_GOALS)
        values = {
            "kind": manifest.id,
            "name": " ".join(str(body.get("name") or manifest.name).split())[:120],
            "base_url": self._base(manifest, config),
            "team_id": team_id,
            "item_type": item_type,
            "settings": self._settings(manifest, body),
            "config": config,
            "cursors": {},
            "enabled": bool(body.get("enabled", True)),
        }
        with self.uow.begin() as tx:
            source_id = self.repo.add(tx, values, secrets, actor.subject)
            self.audit.record(
                tx, actor.subject, "alert_source_created", {"source_id": source_id, "kind": manifest.id}
            )
        return self.view(self.repo.source(source_id))

    def patch(self, actor: Actor, source_id: int, body: dict) -> dict:
        source = self._visible(actor, source_id)
        policy.require(actor, "alert_source.manage", source["team_id"])
        if body.get("version") is not None and body["version"] != source["version"]:
            raise Conflict("version_conflict")
        manifest = self._manifest(source["kind"])
        config = self._config(manifest, body.get("config") or {}, source.get("config") or {})
        # A row from before the manifests has no usable secret: the form must send them all again.
        legacy = source.get("config") is None
        secrets = None
        if body.get("secrets") or legacy:
            current = None if legacy else self.repo.secrets(source_id)
            secrets = self._secrets(manifest, body.get("secrets") or {}, current)
        item_type = self._item_type(manifest, body.get("item_type") or source["item_type"])
        self._accepts(source["team_id"], item_type)
        values = {
            "name": " ".join(str(body.get("name") or source["name"]).split())[:120],
            "base_url": self._base(manifest, config),
            "item_type": item_type,
            "settings": self._settings(manifest, body, source["settings"]),
            "config": config,
        }
        if legacy:
            values["cursors"] = {}
        if "enabled" in body:
            values["enabled"] = bool(body["enabled"])
        if (
            body.get("create_sla")
            and item_type != NO_ITEMS
            and self.sla is not None
            and not self.sla.covers(source["team_id"], item_type)
        ):
            self.sla.add_default(actor, source["team_id"], [item_type], DEFAULT_SLA_GOALS)
        with self.uow.begin() as tx:
            if values.get("enabled") and not source["enabled"]:
                values["next_poll_at"] = time.time()
            self.repo.update(tx, source_id, values, secrets)
            self.audit.record(tx, actor.subject, "alert_source_updated", {"source_id": source_id})
        if secrets is not None or values["base_url"] != source["base_url"]:
            self.runtime.forget(source_id)
        return self.view(self.repo.source(source_id))

    def _accepts(self, team_id: int, item_type: str):
        if item_type == NO_ITEMS:
            return
        if self.spaces is not None and not self.spaces.accepts(team_id, item_type):
            raise Invalid("type_not_in_space")

    def delete(self, actor: Actor, source_id: int) -> None:
        source = self._visible(actor, source_id)
        policy.require(actor, "alert_source.manage", source["team_id"])
        with self.uow.begin() as tx:
            self.repo.remove(tx, source_id)
            self.audit.record(tx, actor.subject, "alert_source_deleted", {"source_id": source_id})
        self.runtime.forget(source_id)

    # Reading -----------------------------------------------------------------------------

    def _probe(self, actor: Actor, body: dict) -> tuple[Manifest, dict, dict, int]:
        source_id = body.get("source_id")
        stored = self._visible(actor, source_id) if isinstance(source_id, int) else None
        team_id = stored["team_id"] if stored else body.get("team_id")
        if not isinstance(team_id, int):
            raise Invalid("unknown_team")
        policy.require(actor, "alert_source.manage", team_id)
        manifest = self._manifest(stored["kind"] if stored else str(body.get("kind")))
        config = self._config(manifest, body.get("config") or {}, (stored or {}).get("config"))
        given = body.get("secrets") or {}
        known = self.repo.secrets(source_id) if stored and stored.get("config") is not None else {}
        secrets = {**known, **{k: v for k, v in given.items() if v}}
        if any(f.type == "secret" and f.required and not secrets.get(f.key) for f in manifest.fields):
            raise Invalid("credential_required")
        return manifest, config, secrets, -(source_id or 1)

    async def test(self, actor: Actor, body: dict) -> dict:
        """Reads the last day of the first stream with the form's values, saving nothing."""
        manifest, config, secrets, probe_id = await asyncio.to_thread(self._probe, actor, body)
        if not manifest.streams:
            return await self._test_action(manifest, config, secrets, probe_id)
        stream = manifest.streams[0]
        since = time.time() - manifest.first_run_seconds
        try:
            result = await self.runtime.read(
                manifest, probe_id, config, secrets, stream, since, budget_seconds=20
            )
        except Exception as error:  # noqa: BLE001 - a source error becomes the card's code
            return {"ok": False, "error": getattr(error, "code", "unreachable"), "count": 0, "sample": []}
        finally:
            self.runtime.forget(probe_id)
        findings, skipped = self._findings(manifest, config, result.records)
        return {
            "ok": True,
            "error": None,
            "count": len(findings),
            "skipped": skipped,
            "more": not result.complete,
            "sample": [
                {
                    "title": f.title,
                    "severity": SEVERITY.get(f.severity_id),
                    "status": f.status,
                    "detected_at": iso(f.created_time),
                }
                for f in findings[:5]
            ],
        }

    async def _test_action(self, manifest: Manifest, config: dict, secrets: dict, probe_id: int) -> dict:
        """An action-only connector (a firewall) is tested with its first read that needs no parameter."""
        action = next(
            (a for a in manifest.actions.values() if not a.write and not any(p.required for p in a.params)),
            None,
        )
        if action is None:
            return {"ok": False, "error": "nothing_to_test", "count": 0, "sample": []}
        try:
            outcome = await run_action(
                self.runtime, manifest, action, probe_id, config, secrets, {}, manifest.limits.defaults()
            )
        except Exception as error:  # noqa: BLE001 - the tool's error becomes the form's code
            return {"ok": False, "error": getattr(error, "code", "unreachable"), "count": 0, "sample": []}
        finally:
            self.runtime.forget(probe_id)
        preview = json.dumps(outcome["result"], ensure_ascii=False, default=str)
        return {
            "ok": True,
            "error": None,
            "count": 0,
            "sample": [],
            "action": action.label,
            "preview": preview[:600],
        }

    def _manageable(self, actor: Actor, source_id: int) -> dict:
        source = self._visible(actor, source_id)
        policy.require(actor, "alert_source.manage", source["team_id"])
        return source

    def ingest_webhook(
        self,
        source_id: int,
        payload,
        *,
        header_secret: str | None = None,
        authorization: str | None = None,
    ) -> dict:
        """Real-time webhook intake for ARTEX (`notify/webhook.go` -> OCSF Detection Findings)."""
        source = self.repo.source(source_id)
        if (
            source is None
            or not source["enabled"]
            or source["kind"] != "artex"
            or source.get("config") is None
            or (source.get("settings") or {}).get("read_alerts") is False
        ):
            raise NotFound("alert_source_not_found")
        secrets = self.repo.secrets(source_id)
        if not verify_webhook_secret(
            secrets.get("webhook_secret"), header_secret=header_secret, authorization=authorization
        ):
            raise Unauthenticated("invalid_webhook_secret")
        if self.spaces is not None and not self.spaces.accepts(source["team_id"], source["item_type"]):
            raise Conflict("type_not_in_space")
        findings = parse_artex_webhook(payload, base_url=source["base_url"])
        now = time.time()
        cursors = dict(source.get("cursors") or {})
        self._record(source, now, cursors, findings, None)
        with self.uow.begin() as tx:
            self.audit.record(
                tx,
                f"integration:{source['kind']}",
                "artex_webhook_received",
                {"source_id": source_id, "count": len(findings)},
            )
        return {"ok": True, "received": len(findings)}

    async def read_now(self, actor: Actor, source_id: int) -> dict:
        source = await asyncio.to_thread(self._manageable, actor, source_id)
        await self._read(source)
        return await asyncio.to_thread(lambda: self.view(self.repo.source(source_id)))

    async def read_due(self, now: float | None = None) -> int:
        """The worker's sweep: every source due is read once (claimed, so one replica reads it)."""
        due = await asyncio.to_thread(self.repo.claim_due, now or time.time(), READ_SECONDS)
        for source in due:
            await self._read(source)
        return len(due)

    @staticmethod
    def _findings(manifest: Manifest, config: dict, records: list[dict]):
        findings, skipped = [], 0
        for record in records:
            try:
                findings.append(to_finding(manifest.mapping, record, config, manifest.version_paths))
            except MappingError:
                skipped += 1
        return findings, skipped

    async def _read(self, source: dict) -> None:
        manifest = self.manifests.get(source["kind"])
        now = time.time()
        cursors = dict(source.get("cursors") or {})
        if manifest is None or not manifest.available or source.get("config") is None:
            await asyncio.to_thread(self._record, source, now, cursors, [], "reconfigure")
            return
        if not manifest.streams or (source.get("settings") or {}).get("read_alerts") is False:
            # An action-only connection (a firewall) or a search-only one: nothing to read or open.
            await asyncio.to_thread(self._record, source, now, cursors, [], None)
            return
        if self.spaces is not None and not await asyncio.to_thread(
            self.spaces.accepts, source["team_id"], source["item_type"]
        ):
            # The team's space stopped using the type: nothing is read until the source is fixed.
            await asyncio.to_thread(self._record, source, now, cursors, [], "type_not_in_space")
            return
        secrets = await asyncio.to_thread(self.repo.secrets, source["id"])
        found: dict[str, object] = {}
        error = None
        for stream in manifest.streams:
            previous = cursors.get(stream.id)
            start = previous if isinstance(previous, int | float) else now - manifest.first_run_seconds
            try:
                async with self._turn(source, stream.id) as turn:
                    try:
                        result = await self.runtime.read(
                            manifest,
                            source["id"],
                            source["config"],
                            secrets,
                            stream,
                            start - manifest.lookback_seconds,
                            budget_seconds=READ_BUDGET_SECONDS,
                        )
                    except Exception as failure:
                        code = getattr(failure, "code", "unreachable")
                        pushed = code in ("timeout", "unreachable") or code in {
                            f"http_{s}" for s in (manifest.limits.backpressure if manifest.limits else ())
                        }
                        turn.report("drop" if pushed else "ignore", reason=code[:80], latency=False)
                        raise
                    turn.report("ok", latency=False)
            except Exception as failure:  # noqa: BLE001 - one stream failing keeps the others' progress
                error = getattr(failure, "code", "unreachable")
                if error == "auth_failed":
                    self.runtime.forget(source["id"])
                log.warning(
                    "platform_alert_source_failed id=%s stream=%s reason=%s", source["id"], stream.id, error
                )
                break
            findings, _skipped = self._findings(manifest, source["config"], result.records)
            for finding in findings:
                found[finding.uid] = finding
            # Never backwards; the next read starts here minus the lookback.
            cursors[stream.id] = max(result.cursor or 0, start)
        await asyncio.to_thread(self._record, source, now, cursors, list(found.values()), error)

    def _record(self, source: dict, now: float, cursors: dict, findings: list, error: str | None):
        """The read and its batch in one transaction: cursors move only with the alerts they cover."""
        threshold = MIN_SEVERITY[source["settings"].get("min_severity", "low")]
        with self.uow.begin() as tx:
            self.repo.record_read(
                tx, source["id"], cursors=cursors, count=len(findings), error=error, now=now
            )
            if not findings:
                return
            manifest = self.manifests[source["kind"]]
            self.outbox.publish(
                tx,
                DomainEvent(
                    ALERTS_RECEIVED,
                    {
                        "source_id": source["id"],
                        "kind": source["kind"],
                        "name": source["name"],
                        "team_id": source["team_id"],
                        "item_type": source["item_type"],
                        "alerts": [
                            {
                                **item_payload(source["kind"], manifest.name, f, self.demo),
                                # Below the source's threshold: never opens an item, but still
                                # updates one that exists.
                                "below_threshold": f.severity_id < threshold,
                            }
                            for f in findings
                        ],
                    },
                ),
            )


class _DirectTurn:
    def report(self, *_args, **_kwargs):
        pass


@contextlib.asynccontextmanager
async def _direct():
    yield _DirectTurn()
