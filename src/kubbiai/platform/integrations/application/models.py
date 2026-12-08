"""Model providers, catalog, policy, resolution and the proxy (ADR 0006).

- Providers by scope (personal, team, organization) with encrypted credentials; the server's
  configured provider becomes the organization's default.
- Catalog read by the worker from the provider's own list, with the curator's changes.
- Resolution at the start of each run: choice → person's preference → team → organization,
  each candidate visible, active and allowed by the area's policy.
- Proxy: a short ticket bound to person, run, provider and model; every request checks the ticket,
  the current policy and the budget, swaps in the provider credential, streams without
  accumulating, and records tokens and cost. Bodies and keys are never logged.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import time
from datetime import UTC, datetime
from urllib.parse import urlencode

from kubbiai.platform.integrations.domain import model_identity as identity_rules
from kubbiai.platform.integrations.domain import models as rules
from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.chat_stream import ChatDeltas
from kubbiai.platform.shared.domain.errors import Conflict, DomainError, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger("kubbiai.platform")
REQUEST_LIMIT = 8_000_000
STREAM_LIMIT = 32_000_000
STREAM_SECONDS = 600
CATALOG_SECONDS = 3600
OPENROUTER_AUTH = "https://openrouter.ai/auth"
OPENROUTER_BASE = "https://openrouter.ai/api/v1"
OAUTH_SECONDS = 600
PROVIDER_VIEW = (
    "id",
    "scope",
    "team_id",
    "owner",
    "name",
    "kind",
    "base_url",
    "headers_extra",
    "status",
    "source",
    "version",
)


class ProxyError(DomainError):
    """A refused or failed model request; the route answers in the protocol's own error format."""


class UpstreamError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def month_start(now: float) -> float:
    day = datetime.fromtimestamp(now, UTC)
    return datetime(day.year, day.month, 1, tzinfo=UTC).timestamp()


class ModelService:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, forwarder, *, demo: bool, proxy_url: str):
        self.uow, self.repo, self.audit, self.forwarder = uow, repo, audit, forwarder
        self.demo, self.proxy_url = demo, proxy_url.rstrip("/")
        self.teams = None  # identity: team(id), actor(subject)
        self.identity = None  # ModelIdentity: keyless connections (docs/model-credentials.md)
        self.public_url = ""  # where OpenRouter sends the person back

    # Views and access --------------------------------------------------------------------

    def provider_view(self, row: dict, policy: dict | None = None) -> dict:
        set_at = row.get("credential_set_at")
        age = int((time.time() - set_at) // 86400) if set_at else None
        limit = (policy or self.policy()).get("key_max_age_days")
        return {
            **{k: row[k] for k in PROVIDER_VIEW},
            "protocol": rules.protocol_of(row["kind"]),
            "has_credential": bool(row["has_credential"]) or bool(row.get("connection_id")),
            "auth": identity_rules.auth_kind(row, row.get("connection_kind")),
            "connection_id": row.get("connection_id"),
            "target": row.get("target") or {},
            "credential_age_days": age,
            "credential_old": bool(limit and age is not None and age > limit),
            "catalog_fetched_at": iso(row["catalog_fetched_at"]),
            "catalog_error": row["catalog_error"],
        }

    def policy(self) -> dict:
        found = self.repo.policy()
        if found is None:
            return {**rules.DEFAULT_POLICY, "version": 0}
        return {
            "areas": found["areas"],
            "allowed_domains": found["allowed_domains"],
            "auth_kinds": found.get("auth_kinds") or rules.DEFAULT_POLICY["auth_kinds"],
            "key_max_age_days": found.get("key_max_age_days"),
            "version": found["version"],
        }

    async def credential(self, provider: dict) -> tuple[str, str | None]:
        """("bearer", token) for a keyless provider, ("key", stored key) for the others."""
        if provider.get("connection_id"):
            if self.identity is None:
                raise UpstreamError("identity_not_configured")
            return "bearer", await self.identity.token(
                provider["connection_id"], provider.get("target") or {}
            )
        return "key", await asyncio.to_thread(self.repo.secret, provider["id"])

    def _manages(self, actor: Actor, provider: dict) -> bool:
        if provider["scope"] == "organization":
            return actor.admin
        if provider["scope"] == "team":
            return actor.leads(provider["team_id"])
        return provider["owner"] == actor.subject

    def _provider(self, actor: Actor, provider_id: int, *, manage=False) -> dict:
        found = self.repo.provider(provider_id)
        if found is None or not rules.visible(found, actor.subject, actor.team_ids, actor.admin):
            raise NotFound("provider_not_found")
        if manage and not self._manages(actor, found):
            raise Forbidden()
        return found

    def providers(self, actor: Actor) -> dict:
        rows = [
            p for p in self.repo.providers() if rules.visible(p, actor.subject, actor.team_ids, actor.admin)
        ]
        policy = self.policy()
        return {"data": [self.provider_view(p, policy) for p in rows]}

    # Providers ---------------------------------------------------------------------------

    def create(self, actor: Actor, body: dict, *, source: str = "manual") -> dict:
        scope = body.get("scope")
        if scope not in rules.SCOPES:
            raise Invalid("invalid_scope")
        team_id = body.get("team_id") if scope == "team" else None
        if scope == "team" and (team_id is None or self.teams.team(team_id) is None):
            raise Invalid("team_required")
        probe = {"scope": scope, "team_id": team_id, "owner": actor.subject}
        if not self._manages(actor, probe):
            raise Forbidden()
        policy = self.policy()
        extra = {}
        if body.get("connection_id") is not None:
            extra, body = self._connected(scope, body, policy)
            credential = None
        else:
            credential = body.get("credential") or None
            if credential is not None and (not isinstance(credential, str) or len(credential) > 4000):
                raise Invalid("invalid_credential")
            auth = "openrouter_oauth" if source == "oauth" else "api_key"
            if auth not in policy["auth_kinds"].get(scope, []):
                raise Invalid("auth_kind_not_allowed")
        values = rules.validate_provider(body, policy, demo=self.demo)
        with self.uow.begin() as tx:
            provider_id = self.repo.insert_provider(
                tx,
                {
                    **values,
                    **extra,
                    "scope": scope,
                    "team_id": team_id,
                    "owner": actor.subject,
                    "status": "active",
                    "source": source,
                },
                credential=credential,
            )
            self.audit.record(
                tx, actor.subject, "model_provider_created", {"provider_id": provider_id, "scope": scope}
            )
        return self.provider_view(self.repo.provider(provider_id))

    # OpenRouter's OAuth PKCE: the person creates a key for KubbiAI with their own limit and expiry.

    def openrouter_start(self, actor: Actor, callback_url: str) -> dict:
        if "openrouter_oauth" not in self.policy()["auth_kinds"].get("personal", []):
            raise Forbidden("auth_kind_not_allowed")
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(32)
        with self.uow.begin() as tx:
            self.repo.put_oauth_state(
                tx,
                hashlib.sha256(state.encode()).hexdigest(),
                actor.subject,
                verifier,
                time.time() + OAUTH_SECONDS,
            )
        query = urlencode(
            {
                "callback_url": callback_url,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
                "key_label": "KubbiAI",
                "expiration": "90-days",
            }
        )
        return {"url": f"{OPENROUTER_AUTH}?{query}"}

    async def openrouter_finish(self, actor: Actor, code: str, state: str) -> dict:
        """The callback: only the person who started the flow, once, within ten minutes."""
        if not (0 < len(code or "") <= 2000 and 0 < len(state or "") <= 200):
            raise Invalid("invalid_callback")
        state_hash = hashlib.sha256(state.encode()).hexdigest()

        def take():
            with self.uow.begin() as tx:
                return self.repo.take_oauth_state(tx, state_hash)

        found = await asyncio.to_thread(take)
        if found is None or found["subject"] != actor.subject:
            raise Invalid("oauth_state_invalid")
        key = await self.forwarder.openrouter_key(code, found["verifier"])
        body = {
            "scope": "personal",
            "name": "OpenRouter",
            "kind": "openrouter",
            "base_url": OPENROUTER_BASE,
            "credential": key,
        }
        provider = await asyncio.to_thread(self.create, actor, body, source="oauth")
        await self.refresh(await asyncio.to_thread(self.repo.provider, provider["id"]))
        return provider

    def _connected(self, scope: str, body: dict, policy: dict) -> tuple[dict, dict]:
        """A provider on the organization's keyless connection: the vendor and URL come from the
        connection, the provider adds its target. Never for a person's own provider."""
        if scope == "personal" or self.identity is None:
            raise Invalid("connection_not_allowed")
        connection = self.repo.connection(body["connection_id"])
        if connection is None or connection["status"] != "active":
            raise Invalid("connection_not_found")
        if connection["kind"] not in policy["auth_kinds"].get(scope, []):
            raise Invalid("auth_kind_not_allowed")
        target = identity_rules.validate_target(connection["kind"], body.get("target"))
        shaped = {
            **body,
            "kind": identity_rules.PROVIDER_KIND[connection["kind"]],
            "base_url": connection["base_url"],
        }
        return {"connection_id": connection["id"], "target": target}, shaped

    def patch(self, actor: Actor, provider_id: int, version: int | None, body: dict) -> dict:
        found = self._provider(actor, provider_id, manage=True)
        if version is not None and version != found["version"]:
            raise Conflict("version_conflict")
        fixed = ("kind", "base_url") if found.get("connection_id") else ()
        merged = {
            k: found[k] if k in fixed else body.get(k, found[k])
            for k in ("name", "kind", "base_url", "headers_extra")
        }
        values = rules.validate_provider(merged, self.policy(), demo=self.demo or found["source"] != "manual")
        if body.get("status") not in (None, "active", "disabled"):
            raise Invalid("invalid_status")
        if "status" in body:
            values["status"] = body["status"]
        if "target" in body:
            if not found.get("connection_id"):
                raise Invalid("target_needs_connection")
            values["target"] = identity_rules.validate_target(found["connection_kind"], body["target"])
        with self.uow.begin() as tx:
            self.repo.update_provider(tx, provider_id, found["version"], values)
            self.audit.record(tx, actor.subject, "model_provider_changed", {"provider_id": provider_id})
        return self.provider_view(self.repo.provider(provider_id))

    def set_credential(self, actor: Actor, provider_id: int, credential: str | None) -> dict:
        found = self._provider(actor, provider_id, manage=True)
        if found["source"] == "config":
            raise Conflict("managed_by_config")
        if found.get("connection_id"):
            raise Conflict("keyless_provider")
        if credential is not None and (not isinstance(credential, str) or not 1 <= len(credential) <= 4000):
            raise Invalid("invalid_credential")
        with self.uow.begin() as tx:
            self.repo.set_credential(tx, provider_id, credential)
            # The event says a key changed, never which.
            self.audit.record(
                tx,
                actor.subject,
                "model_credential_set",
                {"provider_id": provider_id, "set": credential is not None},
            )
        return self.provider_view(self.repo.provider(provider_id))

    # Catalog -----------------------------------------------------------------------------

    async def fetch(self, provider: dict) -> list[dict]:
        payload = await self.forwarder.list_models(provider, await self.credential(provider))
        return rules.parse_catalog(provider["kind"], payload)

    async def refresh(self, provider: dict) -> dict:
        now = time.time()
        try:
            entries = await self.fetch(provider)
            error = None
        except UpstreamError as failure:
            entries, error = [], failure.code
        await asyncio.to_thread(self._store_catalog, provider["id"], entries, now, error)
        return {"ok": error is None, "models": len(entries), "error": error}

    def _store_catalog(self, provider_id, entries, now, error):
        with self.uow.begin() as tx:
            if entries:
                self.repo.merge_catalog(tx, provider_id, entries, now)
            self.repo.set_catalog_state(tx, provider_id, now if error is None else None, error)

    async def refresh_one(self, actor: Actor, provider_id: int) -> dict:
        found = await asyncio.to_thread(self._provider, actor, provider_id, manage=True)
        return await self.refresh(found)

    async def test(self, actor: Actor, provider_id: int) -> dict:
        found = await asyncio.to_thread(self._provider, actor, provider_id, manage=True)
        try:
            return {"ok": True, "models": len(await self.fetch(found)), "error": None}
        except UpstreamError as failure:
            return {"ok": False, "models": 0, "error": failure.code}

    async def refresh_due(self, now: float | None = None) -> int:
        """The worker: catalogs older than an hour (one provider failing never stops the others)."""
        now = now or time.time()
        due = [
            p
            for p in await asyncio.to_thread(self.repo.providers)
            if p["status"] == "active"
            and (p["catalog_fetched_at"] or 0) < now - CATALOG_SECONDS
            and p["source"] != "demo"
        ]
        for provider in due:
            await self.refresh(provider)
        return len(due)

    def entry_view(self, provider: dict, entry: dict, policy: dict, area: str | None) -> dict:
        reason = rules.policy_allows(policy, area, provider) if area else None
        return {
            "provider_id": provider["id"],
            "provider_name": provider["name"],
            "provider_scope": provider["scope"],
            "kind": provider["kind"],
            "protocol": rules.protocol_of(provider["kind"]),
            "model": entry["model"],
            "name": entry["name"],
            "context_window": entry["context_window"],
            "max_output": entry["max_output"],
            "input_price": entry["input_price"],
            "output_price": entry["output_price"],
            "capabilities": entry["capabilities"],
            "default": entry["is_default"],
            "hidden": entry["hidden"],
            "policy": {"allowed": reason is None, "reason": reason} if area else None,
        }

    def catalog(self, actor: Actor, area: str | None = None, team_id=None) -> dict:
        if area is not None and area not in rules.AREAS:
            raise Invalid("invalid_area")
        providers = {
            p["id"]: p
            for p in self.repo.providers()
            if p["status"] == "active"
            and rules.visible(p, actor.subject, actor.team_ids, actor.admin)
            and (team_id is None or p["scope"] != "team" or p["team_id"] == team_id)
        }
        policy = self.policy()
        data = []
        for entry in self.repo.catalog(providers):
            provider = providers[entry["provider_id"]]
            if entry["hidden"] and not self._manages(actor, provider):
                continue
            data.append(self.entry_view(provider, entry, policy, area))
        return {"data": data}

    def curate(self, actor: Actor, provider_id: int, model: str, changes: dict) -> dict:
        provider = self._provider(actor, provider_id, manage=True)
        current = self.repo.entry(provider_id, model)
        if current is None:
            raise NotFound("model_not_found")
        updated = rules.curated(current, changes)
        values = {k: updated[k] for k in changes if k != "default"}
        if "default" in changes:
            values["is_default"] = bool(changes["default"])
        curated_keys = [
            k
            for k in changes
            if k in ("context_window", "max_output", "input_price", "output_price", "capabilities")
        ]
        with self.uow.begin() as tx:
            self.repo.put_entry(tx, provider_id, model, values, curated_keys)
        return self.entry_view(provider, self.repo.entry(provider_id, model), self.policy(), None)

    # Defaults, preferences, policy and budgets -------------------------------------------

    def _choice_ok(self, choice: dict) -> dict:
        provider = self.repo.provider(choice.get("provider_id"))
        entry = self.repo.entry(choice.get("provider_id"), choice.get("model") or "") if provider else None
        if provider is None or entry is None:
            raise Invalid("unknown_model")
        return provider

    def preference(self, actor: Actor) -> dict | None:
        found = self.repo.default("user:" + actor.subject)
        return {"provider_id": found["provider_id"], "model": found["model"]} if found else None

    def set_preference(self, actor: Actor, choice: dict | None) -> dict | None:
        if choice:
            provider = self._choice_ok(choice)
            if not rules.visible(provider, actor.subject, actor.team_ids, actor.admin):
                raise Invalid("unknown_model")
        with self.uow.begin() as tx:
            self.repo.put_default(
                tx,
                "user:" + actor.subject,
                *(choice["provider_id"], choice["model"]) if choice else (None, None),
            )
        return self.preference(actor)

    def defaults(self, actor: Actor, team_id=None) -> dict | None:
        if team_id is not None and not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        found = self.repo.default(f"team:{team_id}" if team_id else "org")
        return {"provider_id": found["provider_id"], "model": found["model"]} if found else None

    def set_default(self, actor: Actor, team_id, choice: dict | None) -> dict | None:
        if team_id is not None:
            if self.teams.team(team_id) is None:
                raise NotFound("team_not_found")
            if not actor.leads(team_id):
                raise Forbidden()
        elif not actor.admin:
            raise Forbidden()
        if choice:
            provider = self._choice_ok(choice)
            if provider["scope"] == "personal" or (
                provider["scope"] == "team" and provider["team_id"] != team_id
            ):
                raise Invalid("provider_out_of_scope")
        with self.uow.begin() as tx:
            key = f"team:{team_id}" if team_id else "org"
            self.repo.put_default(
                tx, key, *(choice["provider_id"], choice["model"]) if choice else (None, None)
            )
            self.audit.record(tx, actor.subject, "model_default_set", {"scope": key})
        return self.defaults(actor, team_id)

    def set_policy(self, actor: Actor, version: int | None, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden()
        current = self.policy()
        if version is not None and version != current["version"]:
            raise Conflict("version_conflict")
        # What the request leaves out keeps its current value.
        values = rules.validate_policy({**{k: v for k, v in current.items() if k != "version"}, **body})
        with self.uow.begin() as tx:
            self.repo.put_policy(tx, values, current["version"] or None, actor.subject)
            self.audit.record(tx, actor.subject, "model_policy_changed", {"areas": values["areas"]})
        return self.policy()

    def budgets(self, actor: Actor) -> dict:
        if not actor.admin:
            raise Forbidden()
        return {"data": self.repo.budgets()}

    def set_budget(self, actor: Actor, scope_key: str, monthly_usd: float | None) -> dict:
        if not actor.admin:
            raise Forbidden()
        if not (scope_key == "org" or scope_key.startswith(("team:", "user:"))) or len(scope_key) > 300:
            raise Invalid("invalid_scope_key")
        if monthly_usd is not None and (isinstance(monthly_usd, bool) or not 0 <= monthly_usd <= 10_000_000):
            raise Invalid("invalid_budget")
        with self.uow.begin() as tx:
            self.repo.put_budget(tx, scope_key, monthly_usd)
        return self.budgets(actor)

    def usage(self, actor: Actor, team_id=None, since=None, until=None) -> dict:
        now = time.time()
        start, end = since or month_start(now), until or now + 1
        if team_id is not None:
            if not (actor.admin or actor.leads(team_id)):
                raise Forbidden()
            rows = self.repo.usage(start, end, team_id=team_id)
        else:
            rows = self.repo.usage(start, end, subject=None if actor.admin else actor.subject)
        return {
            "total_usd": round(sum(r["cost_usd"] for r in rows), 6),
            "input_tokens": sum(r["input_tokens"] for r in rows),
            "output_tokens": sum(r["output_tokens"] for r in rows),
            "data": [
                {
                    **{
                        k: r[k]
                        for k in (
                            "run_ref",
                            "subject",
                            "area",
                            "provider_id",
                            "model",
                            "input_tokens",
                            "output_tokens",
                            "cost_usd",
                            "status",
                        )
                    },
                    "at": iso(r["created_at"]),
                }
                for r in rows[:500]
            ],
        }

    # Resolution --------------------------------------------------------------------------

    def resolve(
        self,
        subject: str,
        area: str,
        *,
        team_id=None,
        choice: dict | None = None,
        protocol: str | None = None,
    ) -> dict:
        """Choice → preference → team → organization: the first visible, active, curated-in and
        allowed by the area's policy (and of the protocol asked, when one is)."""
        accept = self._judge(subject, area, team_id, protocol)

        if choice and "provider_id" not in choice and choice.get("model"):
            # A model named without its provider (an agent's setting): the first that offers it.
            found = next(
                (e for e in self.repo.catalog() if e["model"] == choice["model"] and accept(e) is None),
                None,
            )
            choice = {"provider_id": found["provider_id"], "model": found["model"]} if found else None
        organization = self.repo.default("org")
        candidates = [
            ("choice", choice),
            ("preference", self.repo.default("user:" + subject) if subject else None),
            ("team", self.repo.default(f"team:{team_id}") if team_id else None),
            ("organization", organization),
        ]
        found = rules.resolve(candidates, lambda candidate: accept(candidate) is None)
        if found is None:
            raise Conflict("model_not_available")
        source, picked = found
        provider = self.repo.provider(picked["provider_id"])
        entry = self.repo.entry(picked["provider_id"], picked["model"])
        return {
            "source": source,
            "provider_id": provider["id"],
            "provider_name": provider["name"],
            "provider_source": provider["source"],
            "model": entry["model"],
            "protocol": rules.protocol_of(provider["kind"]),
            "context_window": entry["context_window"],
            "max_output": entry["max_output"],
            "catalog_version": str(int(entry["fetched_at"])),
        }

    def _judge(self, subject: str, area: str, team_id, protocol: str | None):
        """Why a candidate `{provider_id, model}` cannot run for the person in the area now (or None):
        visible to them, active, curated in, allowed by the area's policy, of the protocol asked."""
        if area not in rules.AREAS:
            raise Invalid("invalid_area")
        person = (
            self.teams.actor(subject)
            if subject and not subject.startswith(("automation:", "system"))
            else None
        )
        team_ids = person.team_ids if person else ([team_id] if team_id else [])
        admin = bool(person and person.admin)
        policy = self.policy()

        def refusal(candidate: dict | None) -> str | None:
            provider = self.repo.provider((candidate or {}).get("provider_id"))
            if provider is None or not rules.visible(provider, subject, team_ids, admin):
                return "unknown_provider"
            entry = self.repo.entry(provider["id"], candidate.get("model") or "")
            if entry is None or entry["hidden"]:
                return "model_not_in_catalog"
            if provider["status"] != "active":
                return "provider_disabled"
            if protocol is not None and rules.protocol_of(provider["kind"]) != protocol:
                return "protocol_mismatch"
            reason = rules.policy_allows(policy, area, provider)
            if reason is None and area == "soc" and not (entry["context_window"] and entry["max_output"]):
                # The investigation runtime sizes its context from these (and refuses a turn without
                # them): a model whose window nobody knows is skipped, and the admin can set it.
                return "model_window_unknown"
            return reason

        return refusal

    def check_choice(self, subject: str, area: str, choice: dict, *, team_id=None, protocol="openai") -> dict:
        """A model saved on an agent, a heartbeat or a triage: it must itself be usable by whoever saves
        it, without falling back. A model without its provider takes the first one offering it."""
        refusal = self._judge(subject, area, team_id, protocol)
        if choice.get("provider_id") is None:
            offers = [e for e in self.repo.catalog() if e["model"] == choice["model"]]
            reasons = [refusal(e) for e in offers]
            if None not in reasons:
                raise Invalid(next(iter(reasons), "model_not_in_catalog"))
            choice = offers[reasons.index(None)]
        reason = refusal(choice)
        if reason is not None:
            raise Invalid(reason)
        return {"provider_id": choice["provider_id"], "model": choice["model"]}

    def provider_names(self, ids) -> dict:
        wanted = {i for i in ids if i is not None}
        return {p["id"]: p["name"] for p in self.repo.providers() if p["id"] in wanted}

    def session_models(self, subject: str, session_ids) -> dict:
        """The model of each investigation's last turn, for the session list and the session."""
        used = self.repo.latest_models(subject, ["session:" + s for s in session_ids])
        names = self.provider_names(u["provider_id"] for u in used.values())
        return {
            ref.removeprefix("session:"): {**u, "provider_name": names.get(u["provider_id"])}
            for ref, u in used.items()
        }

    def resolve_for(self, actor: Actor, area: str, team_id=None, choice=None) -> dict:
        if team_id is not None and not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        return self.resolve(actor.subject, area, team_id=team_id, choice=choice)

    # Tickets -----------------------------------------------------------------------------

    def issue(self, subject: str, run_ref: str, area: str, resolved: dict, team_id=None) -> str:
        ticket = rules.TICKET_PREFIX + secrets.token_urlsafe(32)
        with self.uow.begin() as tx:
            self.repo.insert_ticket(
                tx,
                {
                    "hash": rules.ticket_hash(ticket),
                    "subject": subject,
                    "run_ref": run_ref[:120],
                    "area": area,
                    "team_id": team_id,
                    "provider_id": resolved["provider_id"],
                    "model": resolved["model"],
                    "protocol": resolved["protocol"],
                    "expires_at": time.time() + rules.TICKET_SECONDS,
                },
            )
        return ticket

    def turn(self, resolved: dict, ticket: str) -> dict:
        """What the runtime gets per turn: OpenAI clients append `/chat/completions` to the base
        URL; Anthropic ones append `/v1/messages`."""
        suffix = "openai/v1" if resolved["protocol"] == "openai" else "anthropic"
        return {
            "protocol": resolved["protocol"],
            "base_url": f"{self.proxy_url}/kubbi/platform/model/{suffix}",
            "model": resolved["model"],
            "ticket": ticket,
            "context_window": resolved["context_window"],
            "max_output": resolved["max_output"],
        }

    def prompt_model(self, subject: str, session_id: str, choice: dict | None) -> dict:
        """The `model` the gateway adds to a `/prompt` of the investigation (area SOC)."""
        resolved = self.resolve(subject, "soc", choice=choice)
        return self.turn(resolved, self.issue(subject, "session:" + session_id, "soc", resolved))

    def renew_model(self, subject: str, session_id: str) -> dict:
        """A new ticket for the same provider and model of a session whose turn resumed
        (`ticket_required`); refused if the policy or the catalog no longer allows it."""
        previous = self.repo.latest_ticket("session:" + session_id, subject)
        if previous is None:
            raise NotFound("session_model_not_found")
        provider = self.repo.provider(previous["provider_id"])
        entry = self.repo.entry(previous["provider_id"], previous["model"]) if provider else None
        if provider is None or entry is None or provider["status"] != "active" or entry["hidden"]:
            raise Conflict("model_not_available")
        if rules.policy_allows(self.policy(), previous["area"], provider) is not None:
            raise Conflict("policy_blocked")
        resolved = {
            "provider_id": provider["id"],
            "model": entry["model"],
            "protocol": rules.protocol_of(provider["kind"]),
            "context_window": entry["context_window"],
            "max_output": entry["max_output"],
        }
        return self.turn(resolved, self.issue(subject, "session:" + session_id, previous["area"], resolved))

    def authorize(self, ticket: str | None, protocol: str, model: str | None) -> tuple[dict, dict, dict]:
        """Every request: the ticket, its model and protocol, the provider, the policy now, the budget."""
        if not ticket or not ticket.startswith(rules.TICKET_PREFIX) or len(ticket) > 200:
            raise ProxyError("invalid_ticket", 401)
        found = self.repo.ticket(rules.ticket_hash(ticket))
        if found is None:
            raise ProxyError("invalid_ticket", 401)
        if found["expires_at"] < time.time():
            raise ProxyError("ticket_expired", 401)
        if found["protocol"] != protocol:
            raise ProxyError("protocol_mismatch", 403)
        if model is not None and model != found["model"]:
            raise ProxyError("model_not_allowed", 403)
        provider = self.repo.provider(found["provider_id"])
        if provider is None or provider["status"] != "active":
            raise ProxyError("provider_disabled", 403)
        if rules.policy_allows(self.policy(), found["area"], provider) is not None:
            raise ProxyError("policy_blocked", 403)
        self.check_budget(found["subject"], found.get("team_id"))
        return found, provider, self.repo.entry(provider["id"], found["model"]) or {}

    def check_budget(self, subject: str, team_id=None):
        budgets = {b["scope_key"]: b["monthly_usd"] for b in self.repo.budgets()}
        if not budgets:
            return
        since = month_start(time.time())
        checks = [("user:" + subject, {"subject": subject}), ("org", {})]
        if team_id:
            checks.append((f"team:{team_id}", {"team_id": team_id}))
        for key, scope in checks:
            if key in budgets and self.repo.spent(since, **scope) >= budgets[key]:
                raise ProxyError("budget_exceeded", 429)

    def record(self, ticket: dict, entry: dict, status: int, tokens: tuple[int, int]):
        self.repo.add_usage(
            {
                "run_ref": ticket["run_ref"],
                "subject": ticket["subject"],
                "team_id": ticket.get("team_id"),
                "area": ticket["area"],
                "provider_id": ticket["provider_id"],
                "model": ticket["model"],
                "input_tokens": tokens[0],
                "output_tokens": tokens[1],
                "cost_usd": rules.cost(tokens[0], tokens[1], entry),
                "status": status,
            }
        )
        log.info(
            "platform_model_call provider=%s status=%s tokens_in=%s tokens_out=%s",
            ticket["provider_id"],
            status,
            tokens[0],
            tokens[1],
        )

    # Proxy -------------------------------------------------------------------------------

    def model_list(self, ticket: str | None, protocol: str) -> dict:
        found, provider, entry = self.authorize(ticket, protocol, None)
        return {
            "object": "list",
            "data": [
                {
                    "id": found["model"],
                    "object": "model",
                    "owned_by": provider["name"],
                    "context_window": entry.get("context_window"),
                    "max_output": entry.get("max_output"),
                }
            ],
        }

    async def forward(
        self, ticket: str | None, protocol: str, body: bytes, client_headers: dict, query: str = ""
    ):
        """(status, content type, bytes) or (status, content type, async iterator) when streaming."""
        if len(body) > REQUEST_LIMIT:
            raise ProxyError("request_too_large", 413)
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            raise ProxyError("invalid_json", 400) from None
        if not isinstance(data, dict) or not isinstance(data.get("model"), str):
            raise ProxyError("model_required", 400)
        found, provider, entry = await asyncio.to_thread(self.authorize, ticket, protocol, data["model"])
        stream = bool(data.get("stream"))
        if stream and protocol == "openai":
            data["stream_options"] = {**(data.get("stream_options") or {}), "include_usage": True}
        credential = await self.credential(provider)
        path = "/messages" if protocol == "anthropic" else "/chat/completions"
        if protocol == "anthropic" and query == "beta=true":
            path += "?beta=true"  # the Anthropic client asks for beta features this way
        headers = {k: v for k, v in client_headers.items() if k.lower().startswith(rules.FORWARDED_PREFIX)}
        upstream = await self.forwarder.open(provider, credential, path, json.dumps(data).encode(), headers)
        content_type = upstream.content_type
        # A provider that ignores `stream` answers in one piece: read and meter it as such.
        if not stream or upstream.status >= 400 or not content_type.startswith("text/event-stream"):
            payload = await upstream.read(STREAM_LIMIT)
            tokens = (0, 0)
            if upstream.status < 400:
                try:
                    tokens = rules.usage_of(protocol, json.loads(payload))
                except ValueError:
                    pass
            await asyncio.to_thread(self.record, found, entry, upstream.status, tokens)
            return upstream.status, content_type, payload
        return upstream.status, content_type, self._relay(upstream, found, entry, protocol)

    async def _relay(self, upstream, found: dict, entry: dict, protocol: str):
        """Passes the stream through as it comes: no buffering beyond one SSE line for the meter."""
        meter = rules.StreamMeter(protocol)
        sent, deadline, status = 0, time.monotonic() + STREAM_SECONDS, upstream.status
        try:
            async for chunk in upstream.chunks():
                sent += len(chunk)
                if sent > STREAM_LIMIT or time.monotonic() > deadline:
                    status = 499
                    break
                meter.feed(chunk)
                yield chunk
        except UpstreamError:
            status = 502
        finally:
            await upstream.close()
            await asyncio.to_thread(
                self.record, found, entry, status, (meter.input_tokens, meter.output_tokens)
            )

    # Platform agents ---------------------------------------------------------------------

    async def complete(
        self, context: dict | None, messages: list[dict], *, model=None, tools=None, max_tokens=4096
    ) -> dict:
        """A platform agent's call (refinement, execution, heartbeat, triage, knowledge) through the
        same path as the proxy: the run's resolved model, the policy now, the budget, the usage."""
        context = context or {"subject": "system", "area": "engineering", "run_ref": "platform"}
        resolved = context.get("resolved")
        if resolved is None:
            choice = {"model": model} if model else None
            resolved = await asyncio.to_thread(
                self.resolve,
                context["subject"],
                context["area"],
                team_id=context.get("team_id"),
                choice=choice,
                protocol="openai",
            )
        ticket = await asyncio.to_thread(
            self.issue,
            context["subject"],
            context["run_ref"],
            context["area"],
            resolved,
            context.get("team_id"),
        )
        body = {
            "model": resolved["model"],
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": rules.output_budget(max_tokens, resolved.get("max_output")),
        }
        if tools:
            body["tools"] = tools
        status, _content_type, payload = await self._forward_agent(ticket, body)
        if status >= 400:
            raise ProxyError(f"model_http_{status}", 502)
        try:
            data = json.loads(payload)
            message = data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise ProxyError("model_invalid_response", 502) from None
        tokens = rules.usage_of("openai", data)
        if data["choices"][0].get("finish_reason") == "length" and not (
            message.get("content") or message.get("tool_calls")
        ):
            # The budget ran out before any answer (a reasoning model's thinking counts in it).
            raise ProxyError("model_output_limit", 502)
        return {
            "content": message.get("content") or "",
            "tool_calls": list(message.get("tool_calls") or []),
            "tokens_in": tokens[0],
            "tokens_out": tokens[1],
        }

    async def _forward_agent(self, ticket: str, body: dict):
        """A platform agent's request through the proxy path; a provider that cannot be reached or
        answers too slowly is the model's error (the turn fails with its code), not an internal one."""
        try:
            return await self.forward(ticket, "openai", json.dumps(body).encode(), {})
        except UpstreamError as error:
            raise ProxyError(f"model_{error.code}", 502) from None

    async def complete_stream(
        self, context: dict | None, messages: list[dict], *, model=None, max_tokens=4096
    ):
        """Like `complete`, streamed (ADR 0008): yields ("text", piece) as the model writes and, at the
        end, ("usage", (input, output)). Same resolution, policy, budget and metering as the proxy."""
        context = context or {"subject": "system", "area": "engineering", "run_ref": "platform"}
        resolved = context.get("resolved")
        if resolved is None:
            resolved = await asyncio.to_thread(
                self.resolve,
                context["subject"],
                context["area"],
                team_id=context.get("team_id"),
                choice={"model": model} if model else None,
                protocol="openai",
            )
        ticket = await asyncio.to_thread(
            self.issue,
            context["subject"],
            context["run_ref"],
            context["area"],
            resolved,
            context.get("team_id"),
        )
        body = {
            "model": resolved["model"],
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": rules.output_budget(max_tokens, resolved.get("max_output")),
            "stream": True,
        }
        status, _content_type, payload = await self._forward_agent(ticket, body)
        if status >= 400:
            raise ProxyError(f"model_http_{status}", 502)
        deltas = ChatDeltas()
        if isinstance(payload, bytes):
            # A provider that ignored `stream` answered in one piece.
            try:
                data = json.loads(payload)
                text = data["choices"][0]["message"].get("content") or ""
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                raise ProxyError("model_invalid_response", 502) from None
            if text:
                yield "text", text
            yield "usage", rules.usage_of("openai", data)
            return
        wrote = False
        try:
            async for chunk in payload:
                text = deltas.feed(chunk)
                if text:
                    wrote = True
                    yield "text", text
        finally:
            # A stopped turn closes the upstream now (and the meter records what was used).
            await payload.aclose()
        yield "usage", deltas.tokens
        if deltas.finish_reason == "length" and not wrote:
            # The budget ran out before any answer (a reasoning model's thinking counts in it).
            raise ProxyError("model_output_limit", 502)

    def run_usage(self, run_ref: str) -> dict:
        rows = self.repo.usage(0, time.time() + 1, run_ref=run_ref)
        return {
            "calls": len(rows),
            "input_tokens": sum(r["input_tokens"] for r in rows),
            "output_tokens": sum(r["output_tokens"] for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        }

    # Server and demo providers -----------------------------------------------------------

    def ensure_server_provider(self, url: str, model: str, key_file: str | None, *, examples: bool):
        """The server's configured model becomes the organization's provider and default; the
        demo adds an example OpenAI-compatible provider pointing at the same synthetic model."""
        if not url or not model:
            return
        configured = [("config", "Server", model)]
        if examples:
            configured.append(("demo", "Exemplo compatível com OpenAI", "demo/alternativo"))
        for source, name, model_id in configured:
            existing = self.repo.by_source(source)
            with self.uow.begin() as tx:
                if existing:
                    provider_id = existing[0]["id"]
                    if existing[0]["base_url"] != url.rstrip("/"):
                        self.repo.update_provider(tx, provider_id, None, {"base_url": url.rstrip("/")})
                else:
                    values = {
                        "scope": "organization",
                        "team_id": None,
                        "owner": "system",
                        "name": name,
                        "kind": "openai_compatible",
                        "base_url": url.rstrip("/"),
                        "headers_extra": {},
                        "status": "active",
                        "source": source,
                    }
                    provider_id = self.repo.insert_provider(
                        tx,
                        values,
                        credential_file=str(key_file) if (key_file and source == "config") else None,
                    )
                window, output = rules.known_window(model_id)
                entry = {
                    "model": model_id,
                    "name": model_id,
                    "context_window": window or 128_000,
                    "max_output": output or 16_384,
                    "input_price": None,
                    "output_price": None,
                    "capabilities": ["tools"],
                }
                self.repo.merge_catalog(tx, provider_id, [entry], time.time())
                if source == "config" and self.repo.default("org") is None:
                    self.repo.put_default(tx, "org", provider_id, model_id)
                    self.repo.put_entry(tx, provider_id, model_id, {"is_default": True})
