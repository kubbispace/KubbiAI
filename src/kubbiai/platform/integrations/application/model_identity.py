"""Keyless model credentials (docs/model-credentials.md): connections and their short-lived tokens.

The admin registers a connection (the vendor's federation identifiers, never a secret). At each
request for a provider that uses it, the gateway exchanges the pod's projected service account token,
audience-bound to that vendor and useless against the Kubernetes API, for a vendor token. Tokens are
cached in this process's memory per connection and target, refreshed before they expire, with one
exchange in flight per key; they never reach the database, logs, responses or agent runtimes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from kubbiai.platform.integrations.application.models import UpstreamError
from kubbiai.platform.integrations.domain import model_identity as rules
from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger("kubbiai.platform")
MAX_CACHED = 512


class IdentityError(UpstreamError):
    """A token exchange that did not produce a token (the proxy answers it like an upstream failure)."""


class ModelIdentity:
    def __init__(
        self,
        uow: UnitOfWork,
        repo,
        audit: Audit,
        exchanger,
        token_files: dict[str, Path | None],
        *,
        demo: bool = False,
        clock=time.time,
    ):
        self.uow, self.repo, self.audit, self.exchanger = uow, repo, audit, exchanger
        self.token_files, self.demo, self.clock = token_files, demo, clock
        self.tokens: dict[tuple[int, str], tuple[str, float]] = {}
        self.locks: dict[tuple[int, str], asyncio.Lock] = {}

    # The pod's own token --------------------------------------------------------------------

    def assertion(self, kind: str) -> str:
        path = self.token_files.get(kind)
        if path is None:
            raise IdentityError("identity_not_configured")
        try:
            token = Path(path).read_text().strip()
        except OSError:
            raise IdentityError("identity_token_missing") from None
        if not token or len(token) > rules.JWT_BYTES:
            raise IdentityError("identity_token_missing")
        return token

    def facts(self, kind: str) -> dict | None:
        try:
            return rules.token_facts(self.assertion(kind))
        except (IdentityError, Invalid):
            return None

    def setup(self, actor: Actor) -> dict:
        """What the admin copies to the vendor: issuer, subject and audience of the pod's token per
        vendor (the token itself never leaves the gateway)."""
        if not actor.admin:
            raise Forbidden("admin_only")
        found = {}
        for kind in rules.CONNECTION_KINDS:
            facts = self.facts(kind)
            found[kind] = {
                "configured": self.token_files.get(kind) is not None,
                "issuer": facts["issuer"] if facts else None,
                "subject": facts["subject"] if facts else None,
                "audience": facts["audience"] if facts else None,
                "kid": facts["kid"] if facts else None,
                "default_audience": rules.DEFAULTS[kind]["audience"],
            }
        return {"data": found}

    # Connections ----------------------------------------------------------------------------

    def view(self, row: dict, *, full: bool) -> dict:
        base = {"id": row["id"], "name": row["name"], "kind": row["kind"], "status": row["status"]}
        if not full:
            return base
        facts = self.facts(row["kind"])
        return {
            **base,
            "config": row["config"],
            "audience": row["audience"],
            "token_url": row["token_url"],
            "base_url": row["base_url"],
            "keys_registered": len(row["kids"] or []),
            "key_changed": bool(facts) and rules.key_changed(facts["kid"], row["kids"]),
            "last_ok_at": iso(row["last_ok_at"]),
            "last_error": row["last_error"],
            "providers": self.repo.connection_users(row["id"]),
            "version": row["version"],
            "created_at": iso(row["created_at"]),
        }

    def connections(self, actor: Actor) -> dict:
        """Admins see everything; tech leads see what they may point a team provider at."""
        if not (actor.admin or any(actor.leads(team_id) for team_id in actor.team_ids)):
            raise Forbidden()
        rows = self.repo.connections()
        if not actor.admin:
            rows = [r for r in rows if r["status"] == "active"]
        return {"data": [self.view(r, full=actor.admin) for r in rows]}

    def connection(self, connection_id: int) -> dict:
        found = self.repo.connection(connection_id)
        if found is None:
            raise NotFound("connection_not_found")
        return found

    def create(self, actor: Actor, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden("admin_only")
        values = rules.validate_connection(body, demo=self.demo)
        with self.uow.begin() as tx:
            connection_id = self.repo.insert_connection(tx, values, actor.subject)
            self.audit.record(
                tx,
                actor.subject,
                "model_connection_created",
                {"connection_id": connection_id, "kind": values["kind"]},
            )
        return self.view(self.connection(connection_id), full=True)

    def patch(self, actor: Actor, connection_id: int, version: int | None, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden("admin_only")
        found = self.connection(connection_id)
        merged = {
            "name": body.get("name", found["name"]),
            "kind": found["kind"],
            "config": body.get("config", found["config"]),
            "audience": body.get("audience", found["audience"]),
            "token_url": body.get("token_url", found["token_url"]),
            "base_url": body.get("base_url", found["base_url"]),
        }
        values = rules.validate_connection(merged, demo=self.demo)
        values.pop("kind")
        if body.get("status") not in (None, "active", "disabled"):
            raise Invalid("invalid_status")
        if "status" in body:
            values["status"] = body["status"]
        with self.uow.begin() as tx:
            self.repo.update_connection(tx, connection_id, version, values)
            self.audit.record(tx, actor.subject, "model_connection_changed", {"connection_id": connection_id})
        self.forget(connection_id)
        return self.view(self.connection(connection_id), full=True)

    def remove(self, actor: Actor, connection_id: int) -> None:
        if not actor.admin:
            raise Forbidden("admin_only")
        self.connection(connection_id)
        with self.uow.begin() as tx:
            if self.repo.connection_users(connection_id, tx):
                raise Conflict("connection_in_use")
            self.repo.delete_connection(tx, connection_id)
            self.audit.record(tx, actor.subject, "model_connection_removed", {"connection_id": connection_id})
        self.forget(connection_id)

    def set_keys(self, actor: Actor, connection_id: int, jwks: str) -> dict:
        """The cluster's public keys in the vendor's format; their ids are kept to notice a rotation."""
        if not actor.admin:
            raise Forbidden("admin_only")
        found = self.connection(connection_id)
        formats = rules.jwks_formats(jwks)
        with self.uow.begin() as tx:
            self.repo.update_connection(tx, connection_id, None, {"kids": formats["kids"]})
            self.audit.record(
                tx,
                actor.subject,
                "model_connection_keys",
                {"connection_id": connection_id, "keys": len(formats["kids"])},
            )
        vendor = "anthropic" if found["kind"] == "anthropic_wif" else "openai"
        return {"kids": formats["kids"], "document": formats[vendor]}

    async def test(self, actor: Actor, connection_id: int, target: dict | None) -> dict:
        if not actor.admin:
            raise Forbidden("admin_only")
        found = await asyncio.to_thread(self.connection, connection_id)
        target = rules.validate_target(found["kind"], target)
        try:
            _, expires_at = await self._exchange(found, target)
        except IdentityError as failure:
            return {"ok": False, "error": failure.code, "expires_in": None}
        return {"ok": True, "error": None, "expires_in": round(expires_at - self.clock())}

    # Tokens ---------------------------------------------------------------------------------

    def forget(self, connection_id: int):
        for key in [k for k in self.tokens if k[0] == connection_id]:
            self.tokens.pop(key, None)

    async def token(self, connection_id: int, target: dict | None) -> str:
        """A valid vendor token for this connection and target, exchanged only when needed."""
        key = (connection_id, rules.target_key(target or {}))
        cached = self.tokens.get(key)
        if cached and rules.fresh(cached[1], self.clock()):
            return cached[0]
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self.tokens.get(key)
            if cached and rules.fresh(cached[1], self.clock()):
                return cached[0]
            found = await asyncio.to_thread(self.repo.connection, connection_id)
            if found is None or found["status"] != "active":
                raise IdentityError("connection_unavailable")
            token, expires_at = await self._exchange(found, target or {})
            if len(self.tokens) >= MAX_CACHED:
                self.tokens.pop(next(iter(self.tokens)))
            self.tokens[key] = (token, expires_at)
            return token

    async def _exchange(self, connection: dict, target: dict) -> tuple[str, float]:
        assertion = self.assertion(connection["kind"])
        body = rules.exchange_body(connection, target, assertion)
        try:
            status, payload = await self.exchanger.exchange(connection["token_url"], body)
        except UpstreamError as failure:
            await asyncio.to_thread(self.repo.connection_state, connection["id"], False, failure.code)
            raise IdentityError(failure.code) from None
        if status != 200:
            code = f"exchange_http_{status}"
            log.warning("platform_model_identity_failed connection=%s status=%s", connection["id"], status)
            await asyncio.to_thread(self.repo.connection_state, connection["id"], False, code)
            raise IdentityError(code)
        try:
            token, expires_at = rules.parse_exchange(payload, self.clock())
        except Invalid as failure:
            await asyncio.to_thread(self.repo.connection_state, connection["id"], False, failure.code)
            raise IdentityError(failure.code) from None
        await asyncio.to_thread(self.repo.connection_state, connection["id"], True, None)
        return token, expires_at
