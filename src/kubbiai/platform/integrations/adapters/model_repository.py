"""SQL of model providers (ADR 0006): providers with encrypted credentials, the catalog with the
curator's changes, defaults and preferences, the organization's policy, run tickets (hashes only),
usage and budgets. The credential is decrypted only by `secret()`, where a request goes out.
Keyless connections (docs/model-credentials.md) hold only the vendor's identifiers."""

from __future__ import annotations

import time
from pathlib import Path

from sqlalchemy import delete, func, insert, select, update

from kubbiai.platform.integrations.adapters.tables import (
    model_budgets,
    model_catalog,
    model_connections,
    model_defaults,
    model_oauth_states,
    model_policy,
    model_providers,
    model_tickets,
    model_usage,
)
from kubbiai.platform.shared.adapters.db import Database, Queries, insert_new, upsert
from kubbiai.platform.shared.domain.errors import Conflict

PUBLIC = [c for c in model_providers.c if c.name not in ("credential", "credential_file")]
HAS_CREDENTIAL = (
    model_providers.c.credential.is_not(None) | model_providers.c.credential_file.is_not(None)
).label("has_credential")
CONNECTION_KIND = model_connections.c.kind.label("connection_kind")
WITH_CONNECTION = model_providers.outerjoin(
    model_connections, model_connections.c.id == model_providers.c.connection_id
)


class SqlModelRepository(Queries):
    def __init__(self, db: Database):
        self.db = db

    # Providers ---------------------------------------------------------------------------

    def _providers(self):
        return select(*PUBLIC, HAS_CREDENTIAL, CONNECTION_KIND).select_from(WITH_CONNECTION)

    def providers(self) -> list[dict]:
        return self._all(self._providers().order_by(model_providers.c.id))

    def provider(self, provider_id, tx=None) -> dict | None:
        return self._one(self._providers().where(model_providers.c.id == provider_id), tx)

    def by_source(self, source: str) -> list[dict]:
        return [p for p in self.providers() if p["source"] == source]

    def insert_provider(
        self, tx, values: dict, credential: str | None = None, credential_file: str | None = None
    ) -> int:
        return tx.execute(
            insert(model_providers).values(
                **values,
                credential=self.db.encrypt(credential) if credential else None,
                credential_file=credential_file,
                credential_set_at=time.time() if credential else None,
                version=1,
                created_at=time.time(),
            )
        ).inserted_primary_key[0]

    def update_provider(self, tx, provider_id: int, expected: int | None, values: dict):
        query = update(model_providers).where(model_providers.c.id == provider_id)
        if expected is not None:
            query = query.where(model_providers.c.version == expected)
        if not tx.execute(query.values(**values, version=model_providers.c.version + 1)).rowcount:
            raise Conflict("version_conflict")

    def set_credential(self, tx, provider_id: int, credential: str | None):
        tx.execute(
            update(model_providers)
            .where(model_providers.c.id == provider_id)
            .values(
                credential=self.db.encrypt(credential) if credential else None,
                credential_set_at=time.time() if credential else None,
                version=model_providers.c.version + 1,
            )
        )

    # Keyless connections -------------------------------------------------------------------

    def connections(self) -> list[dict]:
        return self._all(select(model_connections).order_by(model_connections.c.id))

    def connection(self, connection_id, tx=None) -> dict | None:
        return self._one(select(model_connections).where(model_connections.c.id == connection_id), tx)

    def insert_connection(self, tx, values: dict, actor: str) -> int:
        return tx.execute(
            insert(model_connections).values(
                **values, status="active", version=1, created_by=actor, created_at=time.time()
            )
        ).inserted_primary_key[0]

    def update_connection(self, tx, connection_id: int, expected: int | None, values: dict):
        query = update(model_connections).where(model_connections.c.id == connection_id)
        if expected is not None:
            query = query.where(model_connections.c.version == expected)
        if not tx.execute(query.values(**values, version=model_connections.c.version + 1)).rowcount:
            raise Conflict("version_conflict")

    def delete_connection(self, tx, connection_id: int):
        tx.execute(delete(model_connections).where(model_connections.c.id == connection_id))

    def connection_users(self, connection_id: int, tx=None) -> int:
        query = (
            select(func.count())
            .select_from(model_providers)
            .where(model_providers.c.connection_id == connection_id)
        )
        if tx is not None:
            return tx.execute(query).scalar_one()
        with self.db.read() as c:
            return c.execute(query).scalar_one()

    def connection_state(self, connection_id: int, ok: bool, error: str | None):
        with self.db.begin() as tx:
            values = {"last_ok_at": time.time(), "last_error": None} if ok else {"last_error": error}
            tx.execute(
                update(model_connections).where(model_connections.c.id == connection_id).values(**values)
            )

    # OpenRouter's OAuth flow ---------------------------------------------------------------

    def put_oauth_state(self, tx, state_hash: str, subject: str, verifier: str, expires_at: float):
        tx.execute(delete(model_oauth_states).where(model_oauth_states.c.expires_at < time.time()))
        tx.execute(
            insert(model_oauth_states).values(
                state_hash=state_hash,
                subject=subject,
                verifier=self.db.encrypt(verifier),
                expires_at=expires_at,
            )
        )

    def take_oauth_state(self, tx, state_hash: str) -> dict | None:
        """The flow's subject and verifier, once: the row is gone after this read."""
        found = (
            tx.execute(select(model_oauth_states).where(model_oauth_states.c.state_hash == state_hash))
            .mappings()
            .first()
        )
        if found is None:
            return None
        tx.execute(delete(model_oauth_states).where(model_oauth_states.c.state_hash == state_hash))
        if found["expires_at"] < time.time():
            return None
        return {"subject": found["subject"], "verifier": self.db.decrypt(found["verifier"])}

    def secret(self, provider_id: int) -> str | None:
        """The provider's key, only where a request goes out (never returned by the API)."""
        with self.db.read() as c:
            found = c.execute(
                select(model_providers.c.credential, model_providers.c.credential_file).where(
                    model_providers.c.id == provider_id
                )
            ).first()
        if found is None:
            return None
        if found.credential:
            return self.db.decrypt(found.credential)
        if found.credential_file:
            path = Path(found.credential_file)
            return path.read_text().strip() if path.is_file() else None
        return None

    def set_catalog_state(self, tx, provider_id: int, fetched_at: float | None, error: str | None):
        tx.execute(
            update(model_providers)
            .where(model_providers.c.id == provider_id)
            .values(catalog_fetched_at=fetched_at, catalog_error=error)
        )

    # Catalog -----------------------------------------------------------------------------

    def catalog(self, provider_ids=None) -> list[dict]:
        query = select(model_catalog).order_by(model_catalog.c.provider_id, model_catalog.c.model)
        if provider_ids is not None:
            query = query.where(model_catalog.c.provider_id.in_(list(provider_ids)))
        return self._all(query)

    def entry(self, provider_id: int, model: str, tx=None) -> dict | None:
        return self._one(
            select(model_catalog).where(
                model_catalog.c.provider_id == provider_id, model_catalog.c.model == model
            ),
            tx,
        )

    def merge_catalog(self, tx, provider_id: int, entries: list[dict], now: float):
        """New and refreshed models; the curator's fields, `hidden` and `default` stay."""
        for entry in entries:
            current = self.entry(provider_id, entry["model"], tx)
            if current is None:
                insert_new(
                    tx,
                    model_catalog,
                    {
                        **entry,
                        "provider_id": provider_id,
                        "hidden": False,
                        "is_default": False,
                        "curated": {},
                        "fetched_at": now,
                    },
                    ["provider_id", "model"],
                )
                continue
            # A list that says nothing about a field (an OpenAI-compatible `/models` has no window or
            # price) keeps what was known: the hourly refresh once erased the server model's window,
            # and every investigation turn was refused from then on (`model_context_invalid`).
            fresh = {
                k: v
                for k, v in entry.items()
                if k not in (current["curated"] or {}) and not (v is None and current.get(k) is not None)
            }
            tx.execute(
                update(model_catalog)
                .where(model_catalog.c.id == current["id"])
                .values(**fresh, fetched_at=now)
            )

    def put_entry(self, tx, provider_id: int, model: str, values: dict, curated_keys=()):
        current = self.entry(provider_id, model, tx)
        if current is None:
            raise Conflict("model_not_in_catalog")
        curated = {**(current["curated"] or {}), **{k: True for k in curated_keys}}
        if values.get("is_default"):
            tx.execute(
                update(model_catalog)
                .where(model_catalog.c.provider_id == provider_id)
                .values(is_default=False)
            )
        tx.execute(
            update(model_catalog).where(model_catalog.c.id == current["id"]).values(**values, curated=curated)
        )

    # Defaults and preferences ------------------------------------------------------------

    def default(self, scope_key: str) -> dict | None:
        return self._one(select(model_defaults).where(model_defaults.c.scope_key == scope_key))

    def put_default(self, tx, scope_key: str, provider_id: int | None, model: str | None):
        if provider_id is None:
            tx.execute(delete(model_defaults).where(model_defaults.c.scope_key == scope_key))
            return
        upsert(
            tx,
            model_defaults,
            {"scope_key": scope_key, "provider_id": provider_id, "model": model, "updated_at": time.time()},
            ["scope_key"],
        )

    # Policy ------------------------------------------------------------------------------

    def policy(self) -> dict | None:
        return self._one(select(model_policy).where(model_policy.c.id == 1))

    def put_policy(self, tx, values: dict, expected: int | None, actor: str) -> int:
        if expected is None:
            if not insert_new(
                tx,
                model_policy,
                {"id": 1, **values, "version": 1, "updated_by": actor, "updated_at": time.time()},
                ["id"],
            ):
                raise Conflict("version_conflict")
            return 1
        changed = tx.execute(
            update(model_policy)
            .where(model_policy.c.id == 1, model_policy.c.version == expected)
            .values(**values, version=expected + 1, updated_by=actor, updated_at=time.time())
        ).rowcount
        if not changed:
            raise Conflict("version_conflict")
        return expected + 1

    # Tickets, usage and budgets ----------------------------------------------------------

    def insert_ticket(self, tx, values: dict):
        tx.execute(insert(model_tickets).values(**values, created_at=time.time()))

    def latest_ticket(self, run_ref: str, subject: str) -> dict | None:
        return self._one(
            select(model_tickets)
            .where(model_tickets.c.run_ref == run_ref, model_tickets.c.subject == subject)
            .order_by(model_tickets.c.created_at.desc())
            .limit(1)
        )

    def latest_models(self, subject: str, run_refs: list[str]) -> dict:
        """`{run_ref: {provider_id, model}}` of the person's last call per run or session (usage is kept;
        tickets cover a turn that has not called the model yet)."""
        refs = list(dict.fromkeys(run_refs))[:500]
        if not refs:
            return {}
        latest = {}
        for table in (model_usage, model_tickets):
            last = (
                select(table.c.run_ref, func.max(table.c.created_at).label("at"))
                .where(table.c.subject == subject, table.c.run_ref.in_(refs))
                .group_by(table.c.run_ref)
                .subquery()
            )
            query = select(table.c.run_ref, table.c.provider_id, table.c.model, table.c.created_at).join(
                last, (table.c.run_ref == last.c.run_ref) & (table.c.created_at == last.c.at)
            )
            for r in self._all(query):
                if r["run_ref"] not in latest or r["created_at"] > latest[r["run_ref"]]["created_at"]:
                    latest[r["run_ref"]] = r
        return {ref: {"provider_id": r["provider_id"], "model": r["model"]} for ref, r in latest.items()}

    def ticket(self, digest: str) -> dict | None:
        return self._one(select(model_tickets).where(model_tickets.c.hash == digest))

    def prune_tickets(self, now: float) -> int:
        with self.db.begin() as tx:
            return tx.execute(delete(model_tickets).where(model_tickets.c.expires_at < now - 3600)).rowcount

    def add_usage(self, values: dict):
        with self.db.begin() as tx:
            tx.execute(insert(model_usage).values(**values, created_at=time.time()))

    def spent(self, since: float, *, subject=None, team_id=None) -> float:
        query = select(func.coalesce(func.sum(model_usage.c.cost_usd), 0.0)).where(
            model_usage.c.created_at >= since
        )
        if subject is not None:
            query = query.where(model_usage.c.subject == subject)
        if team_id is not None:
            query = query.where(model_usage.c.team_id == team_id)
        with self.db.read() as c:
            return float(c.scalar(query) or 0.0)

    def usage(self, since: float, until: float, *, subject=None, team_id=None, run_ref=None) -> list[dict]:
        query = select(model_usage).where(model_usage.c.created_at >= since, model_usage.c.created_at < until)
        if subject is not None:
            query = query.where(model_usage.c.subject == subject)
        if team_id is not None:
            query = query.where(model_usage.c.team_id == team_id)
        if run_ref is not None:
            query = query.where(model_usage.c.run_ref == run_ref)
        return self._all(query.order_by(model_usage.c.id.desc()).limit(5000))

    def budgets(self) -> list[dict]:
        return self._all(select(model_budgets).order_by(model_budgets.c.scope_key))

    def put_budget(self, tx, scope_key: str, monthly_usd: float | None):
        if monthly_usd is None:
            tx.execute(delete(model_budgets).where(model_budgets.c.scope_key == scope_key))
        else:
            upsert(tx, model_budgets, {"scope_key": scope_key, "monthly_usd": monthly_usd}, ["scope_key"])
