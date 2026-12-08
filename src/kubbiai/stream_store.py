"""Durable event log: one fenced producer, ordered events, resumable consumers."""

import json
import secrets
import time
import uuid

from sqlalchemy import JSON, Column, Float, Integer, String, Table, UniqueConstraint, insert, select, update
from sqlalchemy.exc import IntegrityError

from kubbiai.catalog import DEFINITIONS, tool_definition
from kubbiai.models import JobRequest, Principal
from kubbiai.policy import Denied, asset_by_id, fingerprint, identity, permits
from kubbiai.store import Conflict, Store, digest, jobs, metadata, public_job
from kubbiai.stream_models import FinishRun, InvestigationRequest, PublishEvent, QueryTool

runs = Table(
    "investigations",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("subject", String(256), nullable=False),
    Column("tenant", String(96), nullable=False),
    Column("edge", String(16), nullable=False),
    Column("asset_id", String(96), nullable=False),
    Column("asset_fingerprint", String(64), nullable=False),
    Column("question", String(8000), nullable=False),
    Column("tools", JSON, nullable=False),
    Column("provider", String(16), nullable=False),
    Column("model", String(128)),
    Column("request_fingerprint", String(64), nullable=False),
    Column("idempotency_key", String(128), nullable=False),
    Column("status", String(20), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=False),
    Column("owner", String(256)),
    Column("lease_token", String(64)),
    Column("lease_expires_at", Float),
    Column("next_seq", Integer, nullable=False),
    Column("event_bytes", Integer, nullable=False),
    Column("queries", JSON, nullable=False),
    Column("error", String(64)),
    UniqueConstraint("subject", "idempotency_key", name="uq_investigation_idempotency"),
)
stream_events = Table(
    "investigation_events",
    metadata,
    Column("run_id", String(36), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("event_key", String(160), nullable=False),
    Column("kind", String(64), nullable=False),
    Column("data", JSON, nullable=False),
    Column("at", Float, nullable=False),
    UniqueConstraint("run_id", "event_key", name="uq_investigation_event_key"),
)
TERMINAL = {"completed", "failed", "interrupted", "expired", "cancelled"}


def view(row):
    return {
        key: row[key]
        for key in (
            "id",
            "asset_id",
            "tenant",
            "edge",
            "question",
            "tools",
            "provider",
            "model",
            "status",
            "created_at",
            "expires_at",
            "next_seq",
            "error",
        )
    }


class StreamStore:
    def __init__(self, store: Store):
        self.store, self.engine, self.settings = store, store.engine, store.settings

    def _lock(self, connection, run_id):
        # Acquire a write lock before reading the sequence, for SQLite and PostgreSQL.
        connection.execute(update(runs).where(runs.c.id == run_id).values(next_seq=runs.c.next_seq))
        row = connection.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
        if row is None:
            raise Denied()
        return dict(row)

    def _emit(self, connection, row, key, kind, data, *, terminal=False):
        old = (
            connection.execute(
                select(stream_events).where(
                    stream_events.c.run_id == row["id"],
                    stream_events.c.event_key == key,
                )
            )
            .mappings()
            .first()
        )
        if old:
            if old["kind"] != kind or old["data"] != data:
                raise Conflict()
            return dict(old)
        size = len(json.dumps(data, ensure_ascii=False).encode())
        if not terminal and (
            row["next_seq"] >= self.settings.stream_max_events - 1
            or row["event_bytes"] + size > self.settings.stream_max_bytes - 1024
        ):
            raise ValueError("event_budget_exceeded")
        row["next_seq"] += 1
        row["event_bytes"] += size
        event = dict(
            run_id=row["id"], seq=row["next_seq"], event_key=key, kind=kind, data=data, at=time.time()
        )
        connection.execute(insert(stream_events).values(**event))
        connection.execute(
            update(runs)
            .where(runs.c.id == row["id"])
            .values(
                next_seq=row["next_seq"],
                event_bytes=row["event_bytes"],
            )
        )
        return event

    def _terminal(self, connection, row, status, error=None):
        if row["status"] in TERMINAL:
            return
        row.update(status=status, error=error)
        connection.execute(update(runs).where(runs.c.id == row["id"]).values(status=status, error=error))
        self._emit(
            connection, row, "terminal", "run." + status, {"status": status, "error": error}, terminal=True
        )

    def _expire(self, connection, row):
        now = time.time()
        if row["status"] not in TERMINAL:
            if row["expires_at"] <= now:
                self._terminal(connection, row, "expired", "deadline_exceeded")
            elif row["status"] == "running" and row["lease_expires_at"] <= now:
                self._terminal(connection, row, "failed", "producer_lost")

    def _scope(self, policy, row):
        asset = asset_by_id(policy, row["asset_id"])
        if fingerprint(asset) != row["asset_fingerprint"]:
            raise Denied()
        if not all(
            permits(policy, row["subject"], asset.tenant, asset.edge, "analyst", tool)
            for tool in row["tools"]
        ):
            raise Denied()
        return asset

    def _reader(self, policy, principal, row):
        if principal.expires_at <= time.time():
            raise Denied()
        asset = asset_by_id(policy, row["asset_id"])
        if fingerprint(asset) != row["asset_fingerprint"]:
            raise Denied()
        if not (
            (
                principal.subject == row["subject"]
                and all(
                    permits(policy, principal.subject, row["tenant"], row["edge"], "analyst", tool)
                    for tool in row["tools"]
                )
            )
            or all(
                permits(policy, principal.subject, row["tenant"], row["edge"], "auditor", tool)
                for tool in row["tools"]
            )
        ):
            raise Denied()

    def authorize_reader(self, policy, principal, run_id):
        with self.engine.connect() as connection:
            row = connection.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
            if row is None:
                raise Denied()
            self._reader(policy, principal, row)

    def _producer(self, policy, principal, row, lease, *, terminal=False):
        asset = self._scope(policy, row)
        if (
            identity(policy, principal.subject).kind != "agent"
            or principal.expires_at <= time.time()
            or row["owner"] != principal.subject
            or not secrets.compare_digest(row["lease_token"] or "", lease)
            or not all(
                permits(policy, principal.subject, row["tenant"], row["edge"], "agent", tool)
                for tool in row["tools"]
            )
        ):
            raise Denied()
        if not terminal and (
            row["status"] != "running"
            or row["lease_expires_at"] <= time.time()
            or row["expires_at"] <= time.time()
        ):
            raise Conflict()
        return asset

    def create(self, policy, principal: Principal, request: InvestigationRequest, key: str):
        if self.settings.agent_runtime == "disabled":
            raise ValueError("agent_runtime_disabled")
        asset = asset_by_id(policy, request.asset_id)
        allowed = [
            d.name
            for d in DEFINITIONS
            if d.supports(asset)
            and permits(policy, principal.subject, asset.tenant, asset.edge, "analyst", d.name)
        ]
        selected = sorted(set(request.tools if request.tools is not None else allowed))
        if not selected or any(t not in allowed for t in selected):
            raise Denied()
        signature = digest(
            {"request": request.model_dump(mode="json"), "tools": selected, "asset": fingerprint(asset)}
        )
        row = dict(
            id=str(uuid.uuid4()),
            subject=principal.subject,
            tenant=asset.tenant,
            edge=asset.edge,
            asset_id=asset.id,
            asset_fingerprint=fingerprint(asset),
            question=request.question,
            tools=selected,
            provider=self.settings.agent_runtime,
            model=self.settings.agent_model,
            request_fingerprint=signature,
            idempotency_key=key,
            status="pending",
            created_at=time.time(),
            expires_at=min(time.time() + self.settings.investigation_seconds, principal.expires_at),
            owner=None,
            lease_token=None,
            lease_expires_at=None,
            next_seq=0,
            event_bytes=0,
            queries={},
            error=None,
        )
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(runs).values(**row))
                self._emit(
                    connection,
                    row,
                    "created",
                    "run.created",
                    {
                        "asset_id": asset.id,
                        "provider": row["provider"],
                        "model": row["model"],
                    },
                )
        except IntegrityError:
            with self.engine.connect() as connection:
                prior = (
                    connection.execute(
                        select(runs).where(runs.c.subject == principal.subject, runs.c.idempotency_key == key)
                    )
                    .mappings()
                    .first()
                )
                if prior is None or prior["request_fingerprint"] != signature:
                    raise Conflict() from None
                row = dict(prior)
        return view(row)

    def read(self, policy, principal, run_id, after=0):
        with self.engine.begin() as connection:
            row = self._lock(connection, run_id)
            self._reader(policy, principal, row)
            self._expire(connection, row)
            if after < 0 or after > row["next_seq"]:
                raise ValueError("invalid_event_cursor")
            result = (
                connection.execute(
                    select(stream_events)
                    .where(
                        stream_events.c.run_id == run_id,
                        stream_events.c.seq > after,
                    )
                    .order_by(stream_events.c.seq)
                    .limit(100)
                )
                .mappings()
                .all()
            )
            return view(row), [{k: e[k] for k in ("seq", "kind", "data", "at")} for e in result]

    def claim(self, policy, principal, edge):
        current = identity(policy, principal.subject)
        if current.kind != "agent":
            raise Denied()
        tenants = [g.tenant for g in current.grants if g.edge == edge and "agent" in g.roles]
        if not tenants:
            raise Denied()
        with self.engine.connect() as connection:
            ids = (
                connection.execute(
                    select(runs.c.id)
                    .where(
                        runs.c.edge == edge,
                        runs.c.tenant.in_(tenants),
                        runs.c.status == "pending",
                        runs.c.provider == self.settings.agent_runtime,
                    )
                    .order_by(runs.c.created_at)
                    .limit(100)
                )
                .scalars()
                .all()
            )
        for run_id in ids:
            with self.engine.begin() as connection:
                row = self._lock(connection, run_id)
                self._expire(connection, row)
                if row["status"] != "pending" or not all(
                    permits(policy, principal.subject, row["tenant"], edge, "agent", tool)
                    for tool in row["tools"]
                ):
                    continue
                try:
                    asset = self._scope(policy, row)
                except Denied:
                    self._terminal(connection, row, "failed", "policy_denied")
                    continue
                row.update(
                    status="running",
                    owner=principal.subject,
                    lease_token=secrets.token_hex(32),
                    lease_expires_at=min(
                        time.time() + self.settings.agent_lease_seconds,
                        row["expires_at"],
                        principal.expires_at,
                    ),
                )
                connection.execute(
                    update(runs)
                    .where(runs.c.id == run_id)
                    .values(**{k: row[k] for k in ("status", "owner", "lease_token", "lease_expires_at")})
                )
                self._emit(connection, row, "started", "run.started", {"provider": row["provider"]})
                return {
                    **view(row),
                    "asset": asset.model_dump(mode="json"),
                    "lease_token": row["lease_token"],
                }
        return None

    def heartbeat(self, policy, principal, run_id, lease):
        with self.engine.begin() as connection:
            row = self._lock(connection, run_id)
            self._producer(policy, principal, row, lease)
            expiry = min(
                time.time() + self.settings.agent_lease_seconds, row["expires_at"], principal.expires_at
            )
            connection.execute(update(runs).where(runs.c.id == run_id).values(lease_expires_at=expiry))
            return {"lease_expires_at": expiry}

    def publish(self, policy, principal, run_id, body: PublishEvent):
        with self.engine.begin() as connection:
            row = self._lock(connection, run_id)
            self._producer(policy, principal, row, body.lease_token.get_secret_value())
            event = body.event.model_dump(mode="json", exclude_none=True)
            kind = event.pop("kind")
            result = self._emit(connection, row, "model:" + body.event_key, kind, event)
            return {"seq": result["seq"]}

    def query(self, policy, principal, run_id, body: QueryTool):
        with self.engine.begin() as connection:
            row = self._lock(connection, run_id)
            asset = self._producer(policy, principal, row, body.lease_token.get_secret_value())
            if body.tool not in row["tools"]:
                raise Denied()
            request = JobRequest(
                asset_id=asset.id,
                tool=body.tool,
                limit=body.limit,
                cursor=body.cursor,
                parameters=body.parameters,
            )
            tool_definition(body.tool).validate_request(request, asset)
            signature = digest(request.model_dump(mode="json"))
            prior = row["queries"].get(body.call_id)
            if prior:
                if prior["fingerprint"] != signature:
                    raise Conflict()
                return {"job_id": prior["job_id"]}
            if len(row["queries"]) >= self.settings.agent_max_queries:
                raise ValueError("query_budget_exceeded")
            user = Principal(subject=row["subject"], expires_at=row["expires_at"])
            key = "ai:" + run_id + ":" + digest({"call": body.call_id})[:48]
            job = self.store.new_job(user, asset, request, key)
            connection.execute(insert(jobs).values(**job))
            self.store._audit(connection, job["id"], row["subject"], "job.created")
            row["queries"][body.call_id] = {"job_id": job["id"], "fingerprint": signature}
            connection.execute(update(runs).where(runs.c.id == run_id).values(queries=row["queries"]))
            self._job_event(connection, row, job)
            return {"job_id": job["id"]}

    def _job_event(self, connection, row, job):
        self._emit(
            connection,
            row,
            f"job:{job['id']}:{job['status']}:{job['attempts']}",
            "tool.progress",
            {
                "job_id": job["id"],
                "tool": job["request"]["tool"],
                "status": job["status"],
                "attempts": job["attempts"],
            },
        )

    def query_status(self, policy, principal, run_id, job_id, lease):
        with self.engine.begin() as connection:
            row = self._lock(connection, run_id)
            self._producer(policy, principal, row, lease)
            if job_id not in {q["job_id"] for q in row["queries"].values()}:
                raise Denied()
            job = connection.execute(select(jobs).where(jobs.c.id == job_id)).mappings().one()
            self.store.authorized_asset(policy, dict(job))
            self._job_event(connection, row, job)
            return public_job(dict(job))

    def finish(self, policy, principal, run_id, body: FinishRun):
        with self.engine.begin() as connection:
            row = self._lock(connection, run_id)
            self._producer(policy, principal, row, body.lease_token.get_secret_value(), terminal=True)
            self._expire(connection, row)
            if body.status == "completed" and row["status"] not in TERMINAL:
                messages = (
                    connection.execute(
                        select(stream_events.c.data).where(
                            stream_events.c.run_id == run_id,
                            stream_events.c.kind.in_(["message.delta", "message.completed"]),
                        )
                    )
                    .scalars()
                    .all()
                )
                if not any(m.get("text") and m.get("phase") != "commentary" for m in messages):
                    self._terminal(connection, row, "failed", "runtime_no_answer")
                    return view(row)
            self._terminal(connection, row, body.status, body.error)
            return view(row)

    def cancel(self, policy, principal, run_id):
        with self.engine.begin() as connection:
            row = self._lock(connection, run_id)
            self._reader(policy, principal, row)
            if row["subject"] != principal.subject:
                raise Denied()
            self._terminal(connection, row, "cancelled")
            return view(row)
