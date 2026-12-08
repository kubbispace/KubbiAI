from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid

from sqlalchemy import (
    JSON,
    Column,
    Float,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    and_,
    create_engine,
    delete,
    event,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from kubbiai.catalog import APPROVAL_TOOLS, tool_definition
from kubbiai.config import Settings
from kubbiai.models import Asset, Completion, JobRequest, Policy, Principal
from kubbiai.policy import Denied, asset_by_id, fingerprint, permits

metadata = MetaData()
jobs = Table(
    "jobs",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("subject", String(256), nullable=False),
    Column("tenant", String(96), nullable=False),
    Column("edge", String(16), nullable=False),
    Column("asset_id", String(96), nullable=False),
    Column("asset_fingerprint", String(64), nullable=False),
    Column("request", JSON, nullable=False),
    Column("request_fingerprint", String(64), nullable=False),
    Column("idempotency_key", String(128), nullable=False),
    Column("status", String(20), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("owner", String(256)),
    Column("lease_token", String(64)),
    Column("lease_expires_at", Float),
    Column("result", JSON),
    Column("error", String(64)),
    Column("completed_at", Float),
    Column("completion_fingerprint", String(64)),
    UniqueConstraint("subject", "idempotency_key", name="uq_job_idempotency"),
    Index("ix_job_claim", "tenant", "edge", "status", "created_at"),
)
events = Table(
    "audit_events",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("job_id", String(36), nullable=False, index=True),
    Column("subject", String(256), nullable=False),
    Column("event", String(64), nullable=False),
    Column("at", Float, nullable=False),
)
# Files exported by a job (parquet) for the agent's Python sandbox; never returned to the model.
artifacts = Table(
    "job_artifacts",
    metadata,
    Column("job_id", String(36), primary_key=True),
    Column("content", LargeBinary, nullable=False),
    Column("created_at", Float, nullable=False, index=True),
)
ARTIFACT_SECONDS = 86_400
# The requester's decision on a job that changes the edge; without a row the job never leaves.
approvals = Table(
    "job_approvals",
    metadata,
    Column("job_id", String(36), primary_key=True),
    Column("subject", String(256), nullable=False),
    Column("decision", String(16), nullable=False),
    Column("decided_at", Float, nullable=False),
)


class Conflict(Exception):
    pass


def digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def public_job(row: dict) -> dict:
    return {
        key: row[key]
        for key in (
            "id",
            "tenant",
            "edge",
            "asset_id",
            "request",
            "status",
            "created_at",
            "expires_at",
            "attempts",
            "result",
            "error",
            "completed_at",
        )
    }


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings
        if settings.mode == "production" and not settings.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("production central requires PostgreSQL with the psycopg driver")
        kwargs = {"pool_pre_ping": True}
        if settings.database_url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 20}
            if settings.database_url.endswith(":memory:"):
                kwargs["poolclass"] = StaticPool
        self.engine = create_engine(settings.database_url, **kwargs)
        if self.engine.dialect.name == "sqlite":

            @event.listens_for(self.engine, "connect")
            def sqlite_settings(connection, _):
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA busy_timeout=20000")

    def initialize(self):
        from kubbiai import (
            stream_store,  # noqa: F401 - register additive streaming tables
        )

        metadata.create_all(self.engine)

    def ping(self):
        with self.engine.connect() as connection:
            connection.execute(select(jobs.c.id).limit(1))

    @staticmethod
    def _audit(connection, job_id: str, subject: str, action: str):
        connection.execute(
            insert(events).values(
                id=str(uuid.uuid4()),
                job_id=job_id,
                subject=subject,
                event=action,
                at=time.time(),
            )
        )

    def new_job(self, principal: Principal, asset: Asset, request: JobRequest, key: str) -> dict:
        now = time.time()
        payload = request.model_dump(mode="json")
        request_fingerprint = digest({"request": payload, "asset": fingerprint(asset)})
        return dict(
            id=str(uuid.uuid4()),
            subject=principal.subject,
            tenant=asset.tenant,
            edge=asset.edge,
            asset_id=asset.id,
            asset_fingerprint=fingerprint(asset),
            request=payload,
            request_fingerprint=request_fingerprint,
            idempotency_key=key,
            status="pending",
            created_at=now,
            expires_at=min(now + self.settings.job_ttl_seconds, principal.expires_at),
            attempts=0,
            owner=None,
            lease_token=None,
            lease_expires_at=None,
            result=None,
            error=None,
            completed_at=None,
            completion_fingerprint=None,
        )

    def create(self, principal: Principal, asset: Asset, request: JobRequest, key: str) -> dict:
        row = self.new_job(principal, asset, request, key)
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(jobs).values(**row))
                self._audit(connection, row["id"], principal.subject, "job.created")
        except IntegrityError:
            with self.engine.connect() as connection:
                prior = (
                    connection.execute(
                        select(jobs).where(
                            jobs.c.subject == principal.subject,
                            jobs.c.idempotency_key == key,
                        )
                    )
                    .mappings()
                    .first()
                )
            if prior is None or prior["request_fingerprint"] != row["request_fingerprint"]:
                raise Conflict() from None
            row = dict(prior)
        return public_job(row)

    def _expire(self):
        now = time.time()
        condition = and_(
            jobs.c.status.in_(["pending", "running"]),
            or_(
                jobs.c.expires_at <= now,
                and_(
                    jobs.c.attempts >= self.settings.max_attempts,
                    jobs.c.lease_expires_at <= now,
                ),
            ),
        )
        with self.engine.begin() as connection:
            rows = connection.execute(select(jobs.c.id).where(condition).limit(100)).all()
            for (job_id,) in rows:
                changed = connection.execute(
                    update(jobs)
                    .where(jobs.c.id == job_id, condition)
                    .values(
                        status="expired",
                        error="job_expired",
                        completed_at=now,
                    )
                )
                if changed.rowcount:
                    self._audit(connection, job_id, "system", "job.expired")

    @staticmethod
    def authorized_asset(policy: Policy, row: dict) -> Asset:
        asset = asset_by_id(policy, row["asset_id"])
        if fingerprint(asset) != row["asset_fingerprint"]:
            raise Denied()
        request = JobRequest.model_validate(row["request"])
        tool_definition(request.tool).validate_request(request, asset)
        if not permits(policy, row["subject"], asset.tenant, asset.edge, "analyst", request.tool):
            raise Denied()
        return asset

    def save_artifact(self, job_id: str, content: bytes):
        now = time.time()
        with self.engine.begin() as connection:
            connection.execute(delete(artifacts).where(artifacts.c.created_at < now - ARTIFACT_SECONDS))
            connection.execute(delete(artifacts).where(artifacts.c.job_id == job_id))
            connection.execute(insert(artifacts).values(job_id=job_id, content=content, created_at=now))

    def artifact(self, policy: Policy, principal: Principal, job_id: str) -> bytes:
        self.get(policy, principal, job_id)  # Same authorization as reading the job itself.
        with self.engine.connect() as connection:
            row = connection.execute(
                select(artifacts.c.content).where(
                    artifacts.c.job_id == job_id, artifacts.c.created_at >= time.time() - ARTIFACT_SECONDS
                )
            ).first()
        if row is None:
            raise Denied()
        return row.content

    def decide(self, policy: Policy, principal: Principal, job_id: str, approved: bool) -> dict:
        """Record the requester's decision on a job that changes the edge; once, never revised."""
        job = self.get(policy, principal, job_id)
        with self.engine.begin() as connection:
            row = connection.execute(select(jobs.c.subject).where(jobs.c.id == job_id)).first()
            # Only the analyst who asked may approve: an auditor reads the job but never decides.
            if (
                row.subject != principal.subject
                or job["status"] != "pending"
                or job["request"]["tool"] not in APPROVAL_TOOLS
            ):
                raise Denied()
            try:
                connection.execute(
                    insert(approvals).values(
                        job_id=job_id,
                        subject=principal.subject,
                        decision="approved" if approved else "rejected",
                        decided_at=time.time(),
                    )
                )
            except IntegrityError:
                raise Conflict() from None
            self._audit(connection, job_id, principal.subject, "job.approved" if approved else "job.rejected")
        return job

    def decision(self, job_id: str) -> str | None:
        with self.engine.connect() as connection:
            return connection.scalar(select(approvals.c.decision).where(approvals.c.job_id == job_id))

    def awaiting_approval(self, policy: Policy, principal: Principal) -> list[dict]:
        self._expire()
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(jobs)
                .outerjoin(approvals, approvals.c.job_id == jobs.c.id)
                .where(
                    jobs.c.subject == principal.subject,
                    jobs.c.status == "pending",
                    jobs.c.expires_at > time.time(),
                    approvals.c.job_id.is_(None),
                )
                .order_by(jobs.c.created_at)
            ).mappings()
            return [
                public_job(dict(r))
                for r in rows
                if r["request"]["tool"] in APPROVAL_TOOLS
                and permits(
                    policy, principal.subject, r["tenant"], r["edge"], "analyst", r["request"]["tool"]
                )
            ]

    def get(self, policy: Policy, principal: Principal, job_id: str, *, audit: bool = False):
        self._expire()
        with self.engine.connect() as connection:
            row = connection.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first()
            if row is None:
                raise Denied()
            asset = asset_by_id(policy, row["asset_id"])
            if fingerprint(asset) != row["asset_fingerprint"]:
                raise Denied()
            auditor = permits(
                policy, principal.subject, row["tenant"], row["edge"], "auditor", row["request"]["tool"]
            )
            requester = row["subject"] == principal.subject and permits(
                policy,
                principal.subject,
                row["tenant"],
                row["edge"],
                "analyst",
                row["request"]["tool"],
            )
            if not (auditor or requester):
                raise Denied()
            if audit:
                return [
                    dict(r)
                    for r in connection.execute(
                        select(events).where(events.c.job_id == job_id).order_by(events.c.at, events.c.id)
                    ).mappings()
                ]
            return public_job(dict(row))

    def claim(self, policy: Policy, principal: Principal, edge: str) -> dict | None:
        self._expire()
        current = policy.identities.get(principal.subject)
        if current is None or not current.enabled or current.kind != "worker":
            raise Denied()
        pairs = [
            and_(
                jobs.c.tenant == g.tenant,
                jobs.c.edge == g.edge,
                jobs.c.request["tool"].as_string().in_(g.tools),
            )
            for g in current.grants
            if g.edge == edge and "worker" in g.roles
        ]
        if not pairs:
            raise Denied()
        now = time.time()
        eligible = and_(
            or_(*pairs),
            jobs.c.expires_at > now,
            jobs.c.attempts < self.settings.max_attempts,
            or_(
                jobs.c.status == "pending",
                and_(
                    jobs.c.status == "running",
                    jobs.c.lease_expires_at <= now,
                ),
            ),
        )
        with self.engine.begin() as connection:
            candidates = (
                connection.execute(select(jobs).where(eligible).order_by(jobs.c.created_at).limit(25))
                .mappings()
                .all()
            )
            for candidate in candidates:
                row = dict(candidate)
                if row["request"]["tool"] in APPROVAL_TOOLS and (
                    connection.scalar(select(approvals.c.decision).where(approvals.c.job_id == row["id"]))
                    != "approved"
                ):
                    continue  # Never handed to a worker before the requester approves it.
                try:
                    asset = self.authorized_asset(policy, row)
                except (Denied, ValueError):
                    changed = connection.execute(
                        update(jobs)
                        .where(
                            jobs.c.id == row["id"],
                            eligible,
                        )
                        .values(status="failed", error="policy_denied", completed_at=now)
                    )
                    if changed.rowcount:
                        self._audit(connection, row["id"], principal.subject, "job.policy_denied")
                    continue
                lease = secrets.token_hex(32)
                expiry = min(now + self.settings.lease_seconds, row["expires_at"], principal.expires_at)
                changed = connection.execute(
                    update(jobs)
                    .where(
                        jobs.c.id == row["id"],
                        eligible,
                    )
                    .values(
                        status="running",
                        owner=principal.subject,
                        lease_token=lease,
                        lease_expires_at=expiry,
                        attempts=jobs.c.attempts + 1,
                    )
                )
                if changed.rowcount:
                    self._audit(connection, row["id"], principal.subject, "job.claimed")
                    return {
                        "id": row["id"],
                        "request": row["request"],
                        "asset": asset.model_dump(),
                        "lease_token": lease,
                        "lease_expires_at": expiry,
                    }
        return None

    def complete(self, policy: Policy, principal: Principal, job_id: str, outcome: Completion) -> dict:
        now = time.time()
        result = outcome.result.model_dump(mode="json") if outcome.result else None
        outcome_digest = digest({"result": result, "error": outcome.error})
        with self.engine.begin() as connection:
            row = connection.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first()
            if row is None or not permits(
                policy, principal.subject, row["tenant"], row["edge"], "worker", row["request"]["tool"]
            ):
                raise Denied()
            if row["owner"] != principal.subject or not secrets.compare_digest(
                row["lease_token"] or "",
                outcome.lease_token.get_secret_value(),
            ):
                raise Conflict()
            asset = self.authorized_asset(policy, dict(row))
            if result:
                request = JobRequest.model_validate(row["request"])
                tool_definition(request.tool).validate_result(
                    asset, request, outcome.result, demo=self.settings.mode == "demo"
                )
                if len(json.dumps(result, ensure_ascii=False).encode()) > 128_000:
                    raise Denied()
            if row["status"] in ("succeeded", "failed"):
                if row["completion_fingerprint"] == outcome_digest:
                    return public_job(dict(row))
                raise Conflict()
            condition = and_(
                jobs.c.id == job_id,
                jobs.c.status == "running",
                jobs.c.owner == principal.subject,
                jobs.c.lease_token == row["lease_token"],
                jobs.c.lease_expires_at > now,
                jobs.c.expires_at > now,
            )
            values = dict(
                status="succeeded" if result is not None else "failed",
                result=result,
                error=outcome.error,
                completed_at=now,
                completion_fingerprint=outcome_digest,
            )
            changed = connection.execute(update(jobs).where(condition).values(**values))
            if not changed.rowcount:
                raise Conflict()
            self._audit(connection, job_id, principal.subject, "job." + values["status"])
            return public_job({**row, **values})
