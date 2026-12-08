"""Connector use cases: catalog, registration, credentials, calls and agent tools.

The person's own credential takes precedence over the team's; a team credential is used only by
members of the connector's team. Writes (anything but GET/HEAD) wait for the requester's own
approval (operations context); agent runs receive read operations only, so no model path can
request or approve a write.
"""

from __future__ import annotations

import asyncio
import json
import time

from kubbiai.platform.integrations.domain.limits import OPENAPI_KIND
from kubbiai.platform.integrations.domain.mcp import (
    MCP_PROTOCOL_VERSION,
    empty_mcp_spec,
    encode_mcp_spec,
    find_mcp_tool,
    is_mcp_spec,
    mcp_metadata,
    mcp_tool_definition,
    mcp_tools,
    validate_mcp_arguments,
)
from kubbiai.platform.integrations.domain.openapi import (
    TOOL_RESULT_CHARS,
    ConnectorError,
    check_base_url,
    find,
    operations,
    prepare,
    tool_definition,
    tool_name,
)
from kubbiai.platform.integrations.domain.policy import policy
from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, DomainError, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso


class _NoPeople:
    @staticmethod
    def view(subject):
        return None


def public_call(row: dict, people=None) -> dict:
    return {
        "id": row["id"],
        "connector_id": row["connector_id"],
        "subject": row["subject"],
        "subject_person": people.view(row["subject"]) if people is not None else None,
        "operation_id": row["operation_id"],
        "method": row["method"],
        "path": row["path"],
        "request": {k: v for k, v in row["request"].items() if k in ("path", "query", "body", "via")},
        "status": row["status"],
        "http_status": row["http_status"],
        "response": row["response"],
        "created_at": iso(row["created_at"]),
    }


# What the tool says when it is struggling: the call goes back to the gateway's ceiling (ADR 0010).
PUSHBACK = (429, 502, 503, 504)
SEND_SECONDS = 35.0


class ConnectorService:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, client, *, demo: bool):
        self.uow, self.repo, self.audit, self.client, self.demo = uow, repo, audit, client, demo
        self.teams = None  # identity: team(team_id), directory()
        # ADR 0010: every call to a registered API takes its turn in the tool gateway (None: direct).
        self.gateway = None

    def _people(self):
        """Name, login and photo of who made a call (never e-mail or teams)."""
        return self.teams.directory() if self.teams is not None else None

    # Views -------------------------------------------------------------------------------

    @staticmethod
    def _kind(connector: dict) -> str:
        return "mcp" if is_mcp_spec(connector["spec"]) else "openapi"

    def view(self, actor: Actor, connector: dict, *, detail=False, people=None) -> dict:
        kind = self._kind(connector)
        try:
            ops = mcp_tools(connector["spec"]) if kind == "mcp" else operations(connector["spec"])
            found = [op.public() for op in ops]
        except ConnectorError:
            found = []
        result = {
            "id": connector["id"],
            "kind": kind,
            "name": connector["name"],
            "owner": connector["owner"],
            "owner_person": (people or self._people() or _NoPeople).view(connector["owner"]),
            "team_id": connector["team_id"],
            "base_url": connector["base_url"],
            "auth_scheme": connector["auth_scheme"],
            "auth_header": connector["auth_header"],
            "published": connector["published"],
            "created_at": iso(connector["created_at"]),
            "operations": found,
            "credentials": self.repo.credential_status(connector["id"], actor.subject),
        }
        if kind == "mcp":
            result["mcp"] = mcp_metadata(connector["spec"])
        if detail:
            result.update(spec=connector["spec"], docs=connector["docs"])
        return result

    def list(self, actor: Actor) -> dict:
        rows = self.repo.connectors_for(actor.subject, actor.admin, actor.team_ids)
        people = self._people()
        return {"data": [self.view(actor, r, people=people) for r in rows]}

    def catalog(self, actor: Actor) -> dict:
        result, people = [], self._people()
        for item in self.repo.connectors_for(actor.subject, False, actor.team_ids):
            if not (item["published"] or actor.member_of(item["team_id"])):
                continue
            view = self.view(actor, item, people=people)
            view["my_key"] = item["auth_scheme"] == "none" or any(
                c["scope"] == "user" for c in view["credentials"]
            )
            view["team_key"] = any(c["scope"] == "team" for c in view["credentials"])
            result.append(view)
        return {"data": result}

    def visible(self, actor: Actor, connector_id: int) -> dict:
        connector = self.repo.connector(connector_id)
        if connector is None or not policy.can(actor, "connector.view", connector):
            raise NotFound("connector_not_found")
        return connector

    # Registration and credentials --------------------------------------------------------

    def create(self, actor: Actor, values: dict) -> dict:
        values = dict(values)
        kind = values.pop("kind", "openapi")
        if (values["auth_scheme"] == "header") != (values["auth_header"] is not None):
            raise Invalid(
                "auth_header_required" if values["auth_scheme"] == "header" else "auth_header_unused"
            )
        if values["team_id"] is not None:
            team = self.teams.team(values["team_id"])
            if team is None:
                raise Invalid("unknown_team")
            policy.require(actor, "connector.create_for_team", team)
        if values["published"]:
            policy.require(actor, "connector.publish", values)
        base_url = check_base_url(values["base_url"], self.demo)
        if kind == "mcp":
            spec = values.get("spec") or empty_mcp_spec()
            mcp_tools(spec)
            values["spec"] = spec
        else:
            if not values.get("spec"):
                raise ConnectorError("invalid_spec")
            operations(values["spec"])
        with self.uow.begin() as tx:
            connector_id = self.repo.add_connector(tx, {**values, "base_url": base_url}, actor.subject)
            self.audit.record(
                tx, actor.subject, "connector_created", {"connector_id": connector_id, "kind": kind}
            )
        return self.view(actor, self.repo.connector(connector_id), detail=True)

    def update(self, actor: Actor, connector_id: int, values: dict) -> dict:
        """Name, address and documentation. A new address drops the stored keys: they were given
        for the old host and must not be sent to another one."""
        connector = self.visible(actor, connector_id)
        policy.require(actor, "connector.manage", connector)
        changes = {k: v for k, v in values.items() if k in ("name", "base_url", "docs") and v is not None}
        if "base_url" in changes:
            changes["base_url"] = check_base_url(changes["base_url"], self.demo)
        moved = "base_url" in changes and changes["base_url"] != connector["base_url"]
        if not changes:
            return self.view(actor, connector, detail=True)
        with self.uow.begin() as tx:
            self.repo.update_connector(tx, connector_id, changes)
            cleared = self.repo.delete_credentials(tx, connector_id) if moved else 0
            self.audit.record(
                tx,
                actor.subject,
                "connector_updated",
                {"connector_id": connector_id, "fields": sorted(changes), "keys_cleared": cleared},
            )
        return self.view(actor, self.repo.connector(connector_id), detail=True)

    def delete(self, actor: Actor, connector_id: int) -> None:
        connector = self.visible(actor, connector_id)
        policy.require(actor, "connector.manage", connector)
        with self.uow.begin() as tx:
            self.repo.delete_connector(tx, connector_id)
            gone = {"connector_id": connector_id, "name": connector["name"]}
            self.audit.record(tx, actor.subject, "connector_deleted", gone)

    async def discover(self, actor: Actor, connector_id: int) -> dict:
        """Discovers tools from a Remote MCP Server (`initialize` + `tools/list`) and persists them."""
        connector = await asyncio.to_thread(self.visible, actor, connector_id)
        if not is_mcp_spec(connector["spec"]):
            raise Invalid("not_mcp_connector")
        policy.require(actor, "connector.manage", connector)
        secret = await asyncio.to_thread(self.secret, connector, actor.subject, actor.roles)
        if secret is None:
            raise Conflict("credential_missing")
        discovered, err = await self._discover_mcp(connector, secret, subject=actor.subject)
        if err is not None:
            if err == "timeout":
                raise DomainError("mcp_timeout", 504)
            if err.startswith("connection_failed:"):
                raise DomainError("mcp_connection_failed", 502)
            if err in (
                "too_many_operations",
                "spec_too_large",
                "mcp_invalid_tools",
                "invalid_operation",
                "duplicate_operation_id",
            ):
                raise Invalid(err)
            raise DomainError(err, 502)
        encoded = encode_mcp_spec(
            discovered["tools"],
            server_info=discovered.get("server_info"),
            protocol_version=discovered.get("protocol_version") or MCP_PROTOCOL_VERSION,
            synced_at=time.time(),
        )

        def save():
            with self.uow.begin() as tx:
                self.repo.update_spec(tx, connector_id, encoded)
                self.audit.record(
                    tx,
                    actor.subject,
                    "mcp_tools_discovered",
                    {"connector_id": connector_id, "tools": len(discovered["tools"])},
                )
            return self.view(actor, self.repo.connector(connector_id), detail=True)

        return await asyncio.to_thread(save)

    def _credential_scope(self, actor: Actor, connector: dict, scope: str):
        if scope == "team":
            policy.require(actor, "credential.team", connector)

    def put_credential(self, actor: Actor, connector_id: int, scope: str, value: str) -> dict:
        connector = self.visible(actor, connector_id)
        self._credential_scope(actor, connector, scope)
        with self.uow.begin() as tx:
            self.repo.put_credential(tx, connector_id, scope, actor.subject, value)
            self.audit.record(
                tx, actor.subject, "credential_set", {"connector_id": connector_id, "scope": scope}
            )
        return {"scope": scope, "configured": True}

    def delete_credential(self, actor: Actor, connector_id: int, scope: str) -> dict:
        if scope not in ("user", "team"):
            raise Invalid("invalid_scope")
        connector = self.visible(actor, connector_id)
        self._credential_scope(actor, connector, scope)
        with self.uow.begin() as tx:
            if not self.repo.delete_credential(tx, connector_id, scope, actor.subject):
                raise NotFound("credential_not_found")
            self.audit.record(
                tx, actor.subject, "credential_deleted", {"connector_id": connector_id, "scope": scope}
            )
        return {"scope": scope, "configured": False}

    async def _send(
        self, connector: dict, prepared, secret: str, *, subject: str, lane: str, write: bool = False
    ):
        """The request, in its turn: the API's host shares one fair queue and one moving ceiling."""
        if self.gateway is None:
            return await self.client.send(connector, prepared, secret)
        async with self.gateway.turn(
            kind=OPENAPI_KIND,
            base_url=connector["base_url"],
            lane=lane,
            team_id=connector["team_id"],
            subject=subject,
            action=prepared.operation.operation_id,
            hold_seconds=SEND_SECONDS,
            write=write,
            detail={"connector_id": connector["id"]},
        ) as turn:
            started = time.monotonic()
            status, text, ok = await self.client.send(connector, prepared, secret)
            if status is None or status in PUSHBACK:
                turn.report("drop", reason=text[:80] if status is None else f"http_{status}")
            elif ok:
                turn.report("ok", rtt=time.monotonic() - started)
            else:
                turn.report("ignore", reason=f"http_{status}")
        return status, text, ok

    async def _discover_mcp(
        self, connector: dict, secret: str, *, subject: str
    ) -> tuple[dict | None, str | None]:
        if self.gateway is None:
            _status, discovered, err = await self.client.discover_mcp(connector, secret)
            return discovered, err
        async with self.gateway.turn(
            kind=OPENAPI_KIND,
            base_url=connector["base_url"],
            lane="analista",
            team_id=connector["team_id"],
            subject=subject,
            action="mcp_discover",
            hold_seconds=SEND_SECONDS,
            write=False,
            detail={"connector_id": connector["id"]},
        ) as turn:
            started = time.monotonic()
            status, discovered, err = await self.client.discover_mcp(connector, secret)
            if status is None or status in PUSHBACK:
                turn.report("drop", reason=(err or "error")[:80] if status is None else f"http_{status}")
            elif err is None:
                turn.report("ok", rtt=time.monotonic() - started)
            else:
                turn.report("ignore", reason=err[:80])
        return discovered, err

    async def _send_mcp(
        self,
        connector: dict,
        operation_id: str,
        arguments: dict,
        secret: str,
        *,
        subject: str,
        lane: str,
        write: bool = False,
    ) -> tuple[int | None, str, bool]:
        if self.gateway is None:
            return await self.client.call_mcp(connector, operation_id, arguments, secret)
        async with self.gateway.turn(
            kind=OPENAPI_KIND,
            base_url=connector["base_url"],
            lane=lane,
            team_id=connector["team_id"],
            subject=subject,
            action=operation_id[:60],
            hold_seconds=SEND_SECONDS,
            write=write,
            detail={"connector_id": connector["id"], "mcp": True},
        ) as turn:
            started = time.monotonic()
            status, text, ok = await self.client.call_mcp(connector, operation_id, arguments, secret)
            if status is None or status in PUSHBACK:
                turn.report("drop", reason=text[:80] if status is None else f"http_{status}")
            elif ok:
                turn.report("ok", rtt=time.monotonic() - started)
            else:
                turn.report("ignore", reason=f"http_{status}")
        return status, text, ok

    def secret(self, connector: dict, subject: str, team_ids) -> str | None:
        if connector["auth_scheme"] == "none":
            return ""
        found = self.repo.secret(connector["id"], "user", subject)
        if found is None and connector["team_id"] is not None and connector["team_id"] in team_ids:
            found = self.repo.secret(connector["id"], "team", None)
        return found

    # Calls -------------------------------------------------------------------------------

    def record_call(self, values: dict) -> dict:
        with self.uow.begin() as tx:
            call_id = self.repo.add_call(tx, values)
            self.audit.record(
                tx,
                values["subject"],
                "connector_call",
                {
                    "call_id": call_id,
                    "connector_id": values["connector_id"],
                    "operation_id": values["operation_id"],
                    "status": values["status"],
                },
            )
        return self.repo.call(call_id)

    async def call(self, actor: Actor, connector_id: int, operation_id: str, arguments: dict) -> dict:
        connector = await asyncio.to_thread(self.visible, actor, connector_id)
        is_mcp = is_mcp_spec(connector["spec"])
        if is_mcp:
            tool = find_mcp_tool(connector["spec"], operation_id)
            raw_args = (
                arguments.get("arguments")
                if arguments.get("arguments") is not None
                else arguments.get("body")
            )
            checked = validate_mcp_arguments(tool, raw_args)
            secret = await asyncio.to_thread(self.secret, connector, actor.subject, actor.roles)
            if secret is None:
                raise Conflict("credential_missing")
            record = {
                "connector_id": connector["id"],
                "subject": actor.subject,
                "operation_id": tool.operation_id,
                "method": tool.method,
                "path": tool.path,
                "request": {"body": checked, "arguments": {"arguments": checked}},
            }
            if not tool.read_only:
                return public_call(
                    await asyncio.to_thread(self.record_call, {**record, "status": "pending_approval"}),
                    await asyncio.to_thread(self._people),
                )
            status, text, ok = await self._send_mcp(
                connector, tool.operation_id, checked, secret, subject=actor.subject, lane="analista"
            )
            row = await asyncio.to_thread(
                self.record_call,
                {**record, "status": "done" if ok else "failed", "http_status": status, "response": text},
            )
            return public_call(row, await asyncio.to_thread(self._people))

        operation = find(connector["spec"], operation_id)
        prepared = prepare(operation, arguments["path_params"], arguments["query"], arguments["body"])
        secret = await asyncio.to_thread(self.secret, connector, actor.subject, actor.roles)
        if secret is None:
            raise Conflict("credential_missing")
        record = {
            "connector_id": connector["id"],
            "subject": actor.subject,
            "operation_id": operation.operation_id,
            "method": operation.method,
            "path": prepared.path,
            # The original arguments are kept so an approval validates them again against the spec.
            "request": {**prepared.record(), "arguments": arguments},
        }
        if not operation.read_only:
            return public_call(
                await asyncio.to_thread(self.record_call, {**record, "status": "pending_approval"}),
                await asyncio.to_thread(self._people),
            )
        status, text, ok = await self._send(
            connector, prepared, secret, subject=actor.subject, lane="analista"
        )
        row = await asyncio.to_thread(
            self.record_call,
            {**record, "status": "done" if ok else "failed", "http_status": status, "response": text},
        )
        return public_call(row, await asyncio.to_thread(self._people))

    def calls(self, actor: Actor, connector_id: int) -> dict:
        self.visible(actor, connector_id)
        rows = self.repo.calls(connector_id, None if actor.admin else actor.subject)
        people = self._people()
        return {"data": [public_call(r, people) for r in rows]}

    def pending_approvals(self, actor: Actor) -> dict:
        """Pending write calls requested by this actor (used by Chat's Approvals panel)."""
        rows = self.repo.pending_calls(actor.subject)
        result = []
        cache: dict[int, dict | None] = {}
        for row in rows:
            cid = row["connector_id"]
            if cid not in cache:
                cache[cid] = self.repo.connector(cid)
            connector = cache[cid]
            if connector is None or not policy.can(actor, "connector.view", connector):
                continue
            is_mcp = is_mcp_spec(connector["spec"])
            req = row.get("request") or {}
            if is_mcp:
                params = req.get("body") if isinstance(req.get("body"), dict) else {}
            else:
                params = {k: v for k, v in req.items() if k in ("path", "query", "body")}
            result.append(
                {
                    "id": row["id"],
                    "source": "connector",
                    "connector_id": connector["id"],
                    "kind": "mcp" if is_mcp else "openapi",
                    "connector": connector["name"],
                    "action": row["operation_id"],
                    "label": row["operation_id"],
                    "description": None,
                    "params": params,
                    "by_agent": str(req.get("via") or "").startswith(("chat:", "run:")),
                    "connection": "MCP" if is_mcp else "OpenAPI",
                    "subject": row["subject"],
                    "created_at": iso(row["created_at"]),
                }
            )
        return {"data": result}

    # Pending writes (the operations context decides; this executes) ----------------------

    def pending_call(self, call_id: int) -> dict | None:
        return self.repo.call(call_id)

    def settle_rejected(self, actor: Actor, call_id: int) -> dict:
        with self.uow.begin() as tx:
            if not self.repo.decide_pending(tx, call_id, actor.subject, "rejected"):
                raise Conflict("call_not_pending")
            self.audit.record(tx, actor.subject, "connector_call_rejected", {"call_id": call_id})
        return public_call(self.repo.call(call_id), self._people())

    async def execute_approved(self, actor: Actor, row: dict) -> dict:
        """Runs an approved write once: claimed as done before the request goes out."""
        call_id = row["id"]
        connector = await asyncio.to_thread(self.visible, actor, row["connector_id"])
        arguments = row["request"].get("arguments", {})
        is_mcp = is_mcp_spec(connector["spec"])
        if is_mcp:
            try:
                tool = find_mcp_tool(connector["spec"], row["operation_id"])
                raw_args = (
                    arguments.get("arguments")
                    if isinstance(arguments, dict) and arguments.get("arguments") is not None
                    else row["request"].get("body")
                )
                checked = validate_mcp_arguments(tool, raw_args)
            except ConnectorError as error:
                await asyncio.to_thread(self._decide, actor, call_id, "failed", error.code)
                return public_call(
                    await asyncio.to_thread(self.repo.call, call_id), await asyncio.to_thread(self._people)
                )
            secret = await asyncio.to_thread(self.secret, connector, actor.subject, actor.roles)
            if secret is None:
                raise Conflict("credential_missing")
            if not await asyncio.to_thread(self._decide, actor, call_id, "done", None, "approved"):
                raise Conflict("call_not_pending")
            status, text, ok = await self._send_mcp(
                connector,
                tool.operation_id,
                checked,
                secret,
                subject=actor.subject,
                lane="analista",
                write=True,
            )
            await asyncio.to_thread(self._settle, call_id, "done" if ok else "failed", status, text)
            return public_call(
                await asyncio.to_thread(self.repo.call, call_id), await asyncio.to_thread(self._people)
            )

        try:
            operation = find(connector["spec"], row["operation_id"])
            prepared = prepare(
                operation, arguments.get("path_params", {}), arguments.get("query", {}), arguments.get("body")
            )
        except ConnectorError as error:
            await asyncio.to_thread(self._decide, actor, call_id, "failed", error.code)
            return public_call(
                await asyncio.to_thread(self.repo.call, call_id), await asyncio.to_thread(self._people)
            )
        secret = await asyncio.to_thread(self.secret, connector, actor.subject, actor.roles)
        if secret is None:
            raise Conflict("credential_missing")
        if not await asyncio.to_thread(self._decide, actor, call_id, "done", None, "approved"):
            raise Conflict("call_not_pending")
        status, text, ok = await self._send(
            connector, prepared, secret, subject=actor.subject, lane="analista", write=True
        )
        await asyncio.to_thread(self._settle, call_id, "done" if ok else "failed", status, text)
        return public_call(
            await asyncio.to_thread(self.repo.call, call_id), await asyncio.to_thread(self._people)
        )

    def _decide(self, actor, call_id, status, response=None, label=None) -> bool:
        with self.uow.begin() as tx:
            changed = self.repo.decide_pending(tx, call_id, actor.subject, status, response=response)
            if changed:
                self.audit.record(
                    tx, actor.subject, "connector_call_" + (label or status), {"call_id": call_id}
                )
        return changed

    def _settle(self, call_id, status, http_status, response):
        with self.uow.begin() as tx:
            self.repo.settle_call(tx, call_id, status, http_status, response)

    # Agent & Chat tools ------------------------------------------------------------------

    def usable(self, connector_id: int, team_id: int, subject: str) -> bool:
        connector = self.repo.connector(connector_id)
        return connector is not None and (connector["team_id"] == team_id or connector["owner"] == subject)

    def bindings(self, agent: dict, subject: str, team_ids, *, writes: bool = False) -> list[dict]:
        """Tool bindings for an agent (explicit `connector_ids`, read-only) or Chat (`connector_ids=None`,
        all visible connectors with a usable credential; writes stop in `pending_approval`)."""
        result = []
        person = Actor(subject, False, dict.fromkeys(team_ids, "dev"), subject)
        explicit = agent.get("connector_ids")
        if explicit is None:
            candidates = [
                c
                for c in self.repo.connectors_for(subject, False, team_ids)
                if policy.can(person, "connector.use", c) and self.secret(c, subject, team_ids) is not None
            ]
        else:
            candidates = []
            for connector_id in explicit:
                connector = self.repo.connector(connector_id)
                if connector is not None and policy.can(person, "connector.use", connector):
                    candidates.append(connector)
        for connector in candidates:
            is_mcp = is_mcp_spec(connector["spec"])
            try:
                found = mcp_tools(connector["spec"]) if is_mcp else operations(connector["spec"])
            except ConnectorError:
                continue
            for op in found:
                if not op.read_only and not writes:
                    continue
                result.append(
                    {
                        "name": tool_name(connector["id"], op),
                        "label": f"{op.operation_id} · {connector['name']}",
                        "definition": (
                            mcp_tool_definition(connector, op) if is_mcp else tool_definition(connector, op)
                        ),
                        "connector_name": connector["name"],
                        "operation_id": op.operation_id,
                        "required_params": any(p.required for p in op.parameters),
                        "connector": connector,
                        "operation": op,
                        "mcp": is_mcp,
                        "writes_allowed": writes,
                    }
                )
        return result

    async def tool_call(self, run: dict, team_ids, binding: dict, arguments: dict) -> dict:
        operation, connector = binding["operation"], binding["connector"]
        is_mcp = bool(binding.get("mcp")) or is_mcp_spec(connector["spec"])
        if not operation.read_only and not binding.get("writes_allowed"):
            return {"error": "write_not_allowed"}
        subject = run["requested_by"]
        via = f"chat:{run['chat_id']}" if run.get("chat_id") else f"run:{run['id']}"
        lane = "analista" if run.get("chat_id") else "agente"
        if is_mcp:
            try:
                checked = validate_mcp_arguments(operation, arguments)
            except ConnectorError as error:
                return {"error": error.code}
            secret = await asyncio.to_thread(self.secret, connector, subject, team_ids)
            if secret is None:
                return {"error": "credential_missing"}
            request_record = {"body": checked, "arguments": {"arguments": checked}, "via": via}
            if not operation.read_only:
                row = await asyncio.to_thread(
                    self.record_call,
                    {
                        "connector_id": connector["id"],
                        "subject": subject,
                        "operation_id": operation.operation_id,
                        "method": operation.method,
                        "path": operation.path,
                        "request": request_record,
                        "status": "pending_approval",
                    },
                )
                return {
                    "response": json.dumps(
                        {
                            "status": "pending_approval",
                            "call_id": row["id"],
                            "connector": connector["name"],
                            "operation_id": operation.operation_id,
                            "message": "Write action queued for human approval.",
                        },
                        ensure_ascii=False,
                    )
                }
            try:
                status, text, ok = await self._send_mcp(
                    connector, operation.operation_id, checked, secret, subject=subject, lane=lane
                )
            except DomainError as busy:
                return {"error": busy.code, "retry_after": getattr(busy, "retry_after", None)}
            await asyncio.to_thread(
                self.record_call,
                {
                    "connector_id": connector["id"],
                    "subject": subject,
                    "operation_id": operation.operation_id,
                    "method": operation.method,
                    "path": operation.path,
                    "request": request_record,
                    "status": "done" if ok else "failed",
                    "http_status": status,
                    "response": text,
                },
            )
            return {"http_status": status, "response": text[:TOOL_RESULT_CHARS]}

        path_params = {
            p.name: arguments[p.name]
            for p in operation.parameters
            if p.location == "path" and p.name in arguments
        }
        query = {
            p.name: arguments[p.name]
            for p in operation.parameters
            if p.location == "query" and p.name in arguments
        }
        body = arguments.get("body") if operation.body != "none" else None
        try:
            prepared = prepare(operation, path_params, query, body)
        except ConnectorError as error:
            return {"error": error.code}
        secret = await asyncio.to_thread(self.secret, connector, subject, team_ids)
        if secret is None:
            return {"error": "credential_missing"}
        raw_args = {"path_params": path_params, "query": query, "body": body}
        request_record = {**prepared.record(), "arguments": raw_args, "via": via}
        if not operation.read_only:
            row = await asyncio.to_thread(
                self.record_call,
                {
                    "connector_id": connector["id"],
                    "subject": subject,
                    "operation_id": operation.operation_id,
                    "method": operation.method,
                    "path": prepared.path,
                    "request": request_record,
                    "status": "pending_approval",
                },
            )
            return {
                "response": json.dumps(
                    {
                        "status": "pending_approval",
                        "call_id": row["id"],
                        "connector": connector["name"],
                        "operation_id": operation.operation_id,
                        "message": "Write action queued for human approval.",
                    },
                    ensure_ascii=False,
                )
            }
        try:
            status, text, ok = await self._send(connector, prepared, secret, subject=subject, lane=lane)
        except DomainError as busy:
            # The API is busy for this person's agents: the model gets the code and when to retry.
            return {"error": busy.code, "retry_after": getattr(busy, "retry_after", None)}
        await asyncio.to_thread(
            self.record_call,
            {
                "connector_id": connector["id"],
                "subject": subject,
                "operation_id": operation.operation_id,
                "method": operation.method,
                "path": prepared.path,
                "request": request_record,
                "status": "done" if ok else "failed",
                "http_status": status,
                "response": text,
            },
        )
        return {"http_status": status, "response": text[:TOOL_RESULT_CHARS]}


__all__ = ["ConnectorService", "Forbidden", "public_call"]
