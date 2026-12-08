"""The edges (ADR 0011): KubbiAI datacenters, each with its own tools and, unless central, an executor.

A connection (an Elasticsearch, a firewall) belongs to one edge. Calls to a central edge's tools go
from the platform itself; the others go through the executor running inside that edge, which asks
the platform for work. The screen shows each edge, whether its executor asked for work lately and
which connections it has.

Each edge's executor has its own token (the way Buildkite scopes agent tokens to a cluster and GitLab
gives each runner its own): an executor only gets the calls, and the credentials, of its edge. The
admin generates it on the edges screen and sees it once; the platform keeps only its SHA-256, and a
new token replaces the old one at once.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path

from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Forbidden, Invalid, NotFound, Unauthenticated
from kubbiai.platform.shared.domain.time import iso

KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
# An executor that asked for work in the last ONLINE_SECONDS is shown as online.
ONLINE_SECONDS = 30.0
# A prefix that says what the secret is (and lets secret scanners find a leaked one).
TOKEN_PREFIX = "kubbi_exec_"  # nosec B105
# An executor asks for work every half second; its heartbeat is written at most this often.
HEARTBEAT_SECONDS = 5.0
# Demo Kubernetes zones: central hosts the platform; remote zones run outward-polling executors.
DEMO_EDGES = (
    {"key": "zone-1", "name": "Zone 1 (us-east)", "central": False},
    {"key": "zone-2", "name": "Zone 2 (us-west)", "central": False},
    {"key": "zone-3", "name": "Zone 3 (eu-west)", "central": False},
    {"key": "zone-4", "name": "Zone 4 (eu-central)", "central": False},
    {"key": "zone-5", "name": "Zone 5 (ap-south)", "central": False},
    {"key": "central", "name": "Central Cluster", "central": True, "description": "Where the platform runs."},
)


class Edges:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, *, clock=time.time):
        self.uow, self.repo, self.audit, self.clock = uow, repo, audit, clock
        self.sources = None  # alert sources: usage() -> {edge: {kind: count}}
        self._beats: dict[tuple[str, str], float] = {}

    def ensure_demo(self, tokens: Path | None = None) -> None:
        """The demo's edges and, in `tokens`, one token file per edge for the demo's executor (a new
        token when the file is missing or no longer matches, as after a reset of the database)."""
        for edge in DEMO_EDGES:
            self.repo.ensure({"description": None, "enabled": True, **edge})
        if tokens is None:
            return
        tokens.mkdir(parents=True, exist_ok=True, mode=0o700)
        for edge in DEMO_EDGES:
            if edge["central"]:
                continue
            path = tokens / edge["key"]
            stored = (self.repo.edge(edge["key"]) or {}).get("token_hash")
            try:
                current = path.read_text().strip()
            except OSError:
                current = ""
            if current and stored and hmac.compare_digest(_digest(current), stored):
                continue
            token = _new_token()
            with self.uow.begin() as tx:
                self.repo.set_token(tx, edge["key"], _digest(token), "system", self.clock())
            temporary = path.with_suffix(".tmp")
            temporary.write_text(token)
            temporary.chmod(0o600)
            os.replace(temporary, path)

    # Reading ------------------------------------------------------------------------------

    def enabled(self) -> dict[str, dict]:
        return {e["key"]: e for e in self.repo.all() if e["enabled"]}

    def central(self, key: str | None) -> bool:
        edge = self.repo.edge(key) if key else None
        return bool(edge and edge["central"])

    def online(self, key: str) -> bool:
        """A central edge always is; another one when its executor asked for work lately (a call
        handed to an edge nobody serves would only wait for its lease to run out)."""
        edge = self.repo.edge(key)
        if edge is None or not edge["enabled"]:
            return False
        if edge["central"]:
            return True
        now = self.clock()
        return any(now - r["last_seen"] <= ONLINE_SECONDS for r in self.repo.executors(key))

    def check(self, key: str) -> str:
        edge = self.repo.edge(key)
        if edge is None or not edge["enabled"]:
            raise Invalid("unknown_edge")
        return key

    def view(self, actor: Actor) -> dict:
        now = self.clock()
        executors: dict[str, list[dict]] = {}
        for row in self.repo.executors():
            executors.setdefault(row["edge"], []).append(row)
        usage = self.sources.usage() if self.sources is not None else {}
        data = []
        for edge in self.repo.all():
            seen = sorted(executors.get(edge["key"], []), key=lambda r: -r["last_seen"])
            data.append(
                {
                    "key": edge["key"],
                    "name": edge["name"],
                    "description": edge["description"],
                    "central": edge["central"],
                    "enabled": edge["enabled"],
                    "online": edge["central"] or any(now - r["last_seen"] <= ONLINE_SECONDS for r in seen),
                    "executors": [
                        {
                            "name": r["name"],
                            "last_seen": iso(r["last_seen"]),
                            "online": now - r["last_seen"] <= ONLINE_SECONDS,
                        }
                        for r in seen[:5]
                    ],
                    "connections": usage.get(edge["key"], {}),
                    "token": (
                        {"created_at": iso(edge["token_created_at"]), "created_by": edge["token_created_by"]}
                        if edge.get("token_hash")
                        else None
                    ),
                }
            )
        return {"data": data, "can_manage": actor.admin}

    # Changing (admin) ---------------------------------------------------------------------

    def create(self, actor: Actor, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden("admin_only")
        key = str(body.get("key") or "").strip().lower()
        name = " ".join(str(body.get("name") or "").split())
        if not KEY.fullmatch(key) or not 1 <= len(name) <= 60:
            raise Invalid("invalid_edge")
        with self.uow.begin() as tx:
            self.repo.add(
                tx,
                {
                    "key": key,
                    "name": name,
                    "description": (str(body.get("description") or "").strip() or None),
                    "central": bool(body.get("central")),
                    "enabled": True,
                },
                actor.subject,
            )
            self.audit.record(tx, actor.subject, "edge_created", {"key": key})
        return self._one(actor, key)

    def patch(self, actor: Actor, key: str, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden("admin_only")
        if self.repo.edge(key) is None:
            raise NotFound("edge_not_found")
        values = {}
        if "name" in body:
            name = " ".join(str(body["name"] or "").split())
            if not 1 <= len(name) <= 60:
                raise Invalid("invalid_edge")
            values["name"] = name
        for flag in ("central", "enabled"):
            if flag in body:
                values[flag] = bool(body[flag])
        if "description" in body:
            values["description"] = str(body["description"] or "").strip()[:300] or None
        with self.uow.begin() as tx:
            self.repo.update(tx, key, values)
            self.audit.record(tx, actor.subject, "edge_updated", {"key": key, **values})
        return self._one(actor, key)

    def new_token(self, actor: Actor, key: str) -> dict:
        """A new executor token for the edge, shown once; the previous one stops working now."""
        if not actor.admin:
            raise Forbidden("admin_only")
        edge = self.repo.edge(key)
        if edge is None:
            raise NotFound("edge_not_found")
        if edge["central"]:
            raise Invalid("central_edge_has_no_executor")
        token = _new_token()
        with self.uow.begin() as tx:
            self.repo.set_token(tx, key, _digest(token), actor.subject, self.clock())
            # The token itself never reaches the audit log.
            self.audit.record(
                tx,
                actor.subject,
                "edge_executor_token_created",
                {"key": key, "replaced": bool(edge["token_hash"])},
            )
        return {"token": token, "edge": self._one(actor, key)}

    def authenticate(self, key: str, authorization: str) -> None:
        """The executor of `key` presented that edge's token; any other token is refused."""
        edge = self.repo.edge(key) if KEY.fullmatch(key) else None
        given = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
        stored = (edge or {}).get("token_hash")
        # Compared even without a stored hash, so a refusal takes the same time either way.
        valid = hmac.compare_digest(_digest(given), stored or "0" * 64) and bool(given and stored)
        if not valid:
            raise Unauthenticated("executor_token_invalid")
        if not edge["enabled"]:
            raise Forbidden("edge_disabled")

    def _one(self, actor: Actor, key: str) -> dict:
        return next(e for e in self.view(actor)["data"] if e["key"] == key)

    def seen(self, edge: str, executor: str) -> None:
        """An executor asked for work: its heartbeat, written at most every HEARTBEAT_SECONDS and only
        for a registered edge (an executor started with a wrong --zone leaves nothing behind)."""
        now = self.clock()
        if now - self._beats.get((edge, executor), float("-inf")) < HEARTBEAT_SECONDS:
            return
        if len(self._beats) > 1000:
            self._beats.clear()
        self._beats[(edge, executor)] = now
        if self.repo.edge(edge) is not None:
            self.repo.seen(edge, executor)


def _new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
