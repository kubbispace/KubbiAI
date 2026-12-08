"""Saved dashboards (ADR 0012): made by the AI in a chat, kept by a team, shared, versioned.

Every query of a dashboard runs through the tool gateway as the person looking at it, in the
gateway's "dashboard" lane: someone without a connection sees "sem acesso" on that block, so sharing
never opens data. Results are not stored; a short cache (Fernet, keyed by the asker's permission
scope) spares the tools when several people of the same team look at the same panel. An evidence
snapshot keeps frozen, encrypted data for 90 days and opens only for people who reach every
connection it came from. No model path saves, shares or deletes: the agent only writes definitions,
which stay temporary until a person saves them.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import secrets
import time
from typing import Protocol

from kubbiai.platform.operations.domain import dashboards as rules
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, DomainError, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

NO_ACCESS = {
    "no_connection_on_edges",
    "alert_source_not_found",
    "connection_unavailable",
    "source_required",
    "forbidden",
    "not_found",
}
URL = "/kubbi/app/dashboards/"


class Tools(Protocol):
    """The tool gateway (integrations), always on behalf of a person."""

    async def call(
        self, actor: Actor, kind: str, action: str, body: dict, *, agent: bool, lane: str
    ) -> dict: ...

    async def call_edges(
        self, actor: Actor, kind: str, action: str, body: dict, *, agent: bool, lane: str
    ) -> dict: ...

    def connections(self, actor: Actor, kind: str) -> list[dict]: ...

    def enabled_edges(self) -> list[str]: ...

    def read_only(self, kind: str, action: str) -> bool: ...


class Dashboards:
    def __init__(self, db, repo, audit, *, clock=time.time, snapshots=True):
        self.db, self.repo, self.audit, self.clock = db, repo, audit, clock
        self.snapshots_enabled = snapshots
        self.tools: Tools | None = None
        # Composition: team(id) -> dict | None, person(subject) -> name | None,
        # item(actor, key) -> origin | None, ask(actor, key, text) -> dict.
        self.teams = None
        self.people = None
        self.items = None

    # Reading ------------------------------------------------------------------------------

    def _visible(self, actor: Actor, dashboard_id: str, tx=None) -> tuple[dict, list[dict]]:
        row = self.repo.get(dashboard_id, tx) if isinstance(dashboard_id, str) else None
        shares = self.repo.shares(dashboard_id, tx) if row else []
        if row is None or not rules.can_view(actor, row, shares):
            raise NotFound("dashboard_not_found")
        return row, shares

    def _editable(self, actor: Actor, dashboard_id: str, tx=None) -> tuple[dict, list[dict]]:
        row, shares = self._visible(actor, dashboard_id, tx)
        if not rules.can_edit(actor, row, shares):
            raise Forbidden("dashboard_read_only")
        return row, shares

    def _name(self, subject: str) -> str:
        return (self.people(subject) if self.people else None) or subject

    def _team_name(self, team_id) -> str | None:
        team = self.teams(team_id) if self.teams and team_id is not None else None
        return team["name"] if team else None

    def _view(self, actor: Actor, row: dict, shares: list[dict], *, full: bool) -> dict:
        spec = row["spec"]
        mine = row["created_by"] == actor.subject
        role = rules.share_role(actor, shares)
        view = {
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "team_id": row["team_id"],
            "team_name": self._team_name(row["team_id"]),
            "refresh": row["refresh"],
            "org_view": bool(row["org_view"]),
            "saved": rules.saved(row),
            "expires_at": iso(row["expires_at"]),
            "version": row["version"],
            "origin": row["origin"],
            "created_by": row["created_by"],
            "created_by_name": self._name(row["created_by"]),
            "created_at": iso(row["created_at"]),
            "updated_at": iso(row["updated_at"]),
            "url": URL + row["id"],
            "access": "dono"
            if mine
            else (role or ("editar" if rules.can_edit(actor, row, shares) else "ver")),
            "can_edit": rules.can_edit(actor, row, shares),
            "can_delete": rules.can_delete(actor, row),
            "sources": [
                {
                    "id": q["id"],
                    "conector": q["conector"],
                    "acao": q["acao"],
                    **({"edges": q["edges"]} if "edges" in q else {"conexao": q["conexao"]}),
                }
                for q in spec["consultas"]
            ],
            "shares": [
                {
                    "kind": s["kind"],
                    "ref": s["ref"],
                    "role": s["role"],
                    "name": self._team_name(int(s["ref"])) if s["kind"] == "time" else self._name(s["ref"]),
                }
                for s in shares
            ],
        }
        if full:
            view["spec"] = spec
            view["snapshots_enabled"] = self.snapshots_enabled
        return view

    def list(self, actor: Actor) -> dict:
        rows = self.repo.candidates(actor.subject, actor.team_ids, actor.admin)
        shares = self.repo.shares_of([r["id"] for r in rows])
        visible = [r for r in rows if rules.can_view(actor, r, shares.get(r["id"], []))]
        return {"data": [self._view(actor, r, shares.get(r["id"], []), full=False) for r in visible]}

    def get(self, actor: Actor, dashboard_id: str) -> dict:
        row, shares = self._visible(actor, dashboard_id)
        return self._view(actor, row, shares, full=True)

    # Writing ------------------------------------------------------------------------------

    def _checked_spec(self, raw) -> dict:
        spec = rules.parse_spec(raw)
        for i, query in enumerate(spec["consultas"]):
            # A dashboard only reads: a write action is refused here and again when it runs.
            if self.tools is None or not self.tools.read_only(query["conector"], query["acao"]):
                raise Invalid(f"invalid_dashboard:consultas.{i}.acao")
        return spec

    def _team_for(self, actor: Actor, team_id) -> int | None:
        if team_id is None:
            return actor.team_ids[0] if actor.team_ids else None
        if not isinstance(team_id, int) or (self.teams and self.teams(team_id) is None):
            raise Invalid("invalid_team")
        if not (actor.admin or actor.member_of(team_id)):
            raise Forbidden("team_forbidden")
        return team_id

    def create(self, actor: Actor, body: dict, *, origin: dict | None = None, via_agent=False) -> dict:
        title = rules._text(body.get("title"), "title", 120)
        description = rules._text(body.get("description"), "description", 500, required=False)
        spec = self._checked_spec(body.get("spec"))
        team_id = self._team_for(actor, body.get("team_id"))
        now = self.clock()
        dashboard_id = secrets.token_hex(12)
        with self.db.begin() as tx:
            self.repo.add(
                tx,
                {
                    "id": dashboard_id,
                    "team_id": team_id,
                    "title": title,
                    "description": description,
                    "spec": spec,
                    "version": 1,
                    "refresh": "manual",
                    "org_view": False,
                    "origin": origin,
                    "created_by": actor.subject[:256],
                    "created_at": now,
                    "updated_by": actor.subject[:256],
                    "updated_at": now,
                    "expires_at": now + rules.TEMPORARY_SECONDS,
                },
            )
            self.repo.add_version(
                tx,
                {
                    "dashboard_id": dashboard_id,
                    "version": 1,
                    "title": title,
                    "spec": spec,
                    "author": actor.subject[:256],
                    "via_agent": via_agent,
                    "note": "Criado" + (" pela IA" if via_agent else ""),
                    "created_at": now,
                },
            )
            self.audit.record(
                tx,
                actor.subject,
                "dashboard_created",
                {"id": dashboard_id, "via_agent": via_agent, "origin": origin},
            )
        return self.get(actor, dashboard_id)

    def _new_version(
        self,
        actor: Actor,
        dashboard_id: str,
        *,
        spec=None,
        title=None,
        note: str,
        via_agent=False,
        expected=None,
    ) -> dict:
        with self.db.begin() as tx:
            row, _ = self._editable(actor, dashboard_id, tx)
            if expected is not None and expected != row["version"]:
                raise Conflict("dashboard_changed")
            version, now = row["version"] + 1, self.clock()
            values = {
                "version": version,
                "spec": spec if spec is not None else row["spec"],
                "title": title if title is not None else row["title"],
                "updated_by": actor.subject[:256],
                "updated_at": now,
            }
            if not self.repo.bump(tx, dashboard_id, row["version"], values):
                raise Conflict("dashboard_changed")
            self.repo.add_version(
                tx,
                {
                    "dashboard_id": dashboard_id,
                    "version": version,
                    "title": values["title"],
                    "spec": values["spec"],
                    "author": actor.subject[:256],
                    "via_agent": via_agent,
                    "note": note[:300],
                    "created_at": now,
                },
            )
            self.repo.forget(tx, dashboard_id)
            self.audit.record(
                tx,
                actor.subject,
                "dashboard_changed",
                {"id": dashboard_id, "version": version, "via_agent": via_agent},
            )
        return self.get(actor, dashboard_id)

    def change(self, actor: Actor, dashboard_id: str, body: dict, *, via_agent=False) -> dict:
        """A new definition (and/or title): a new version."""
        spec = self._checked_spec(body["spec"]) if body.get("spec") is not None else None
        title = rules._text(body.get("title"), "title", 120, required=False)
        if spec is None and title is None:
            raise Invalid("nothing_to_change")
        note = body.get("note") or ("Mudou a definição" if spec is not None else "Renomeou")
        expected = body.get("version")
        return self._new_version(
            actor,
            dashboard_id,
            spec=spec,
            title=title,
            note=str(note),
            via_agent=via_agent,
            expected=expected,
        )

    def patch(self, actor: Actor, dashboard_id: str, body: dict) -> dict:
        """Save (keep), description, refresh, owning team; the title goes through `change`."""
        if body.get("title") is not None:
            self.change(actor, dashboard_id, {"title": body["title"], "version": body.get("version")})
        with self.db.begin() as tx:
            row, _ = self._editable(actor, dashboard_id, tx)
            values: dict = {}
            if "description" in body:
                values["description"] = rules._text(body["description"], "description", 500, required=False)
            if "refresh" in body:
                if body["refresh"] not in rules.REFRESH:
                    raise Invalid("invalid_refresh")
                values["refresh"] = body["refresh"]
            if "team_id" in body and body["team_id"] != row["team_id"]:
                values["team_id"] = self._team_for(actor, body["team_id"])
                if values["team_id"] is None:
                    raise Invalid("team_required")
            if "keep" in body:
                if body["keep"] is True and not rules.saved(row):
                    team = values.get("team_id", row["team_id"])
                    if team is None:
                        raise Invalid("team_required")
                    values["expires_at"] = None
                elif body["keep"] is False and rules.saved(row):
                    if row["created_by"] != actor.subject and not actor.admin:
                        raise Forbidden("only_author_unsaves")
                    if self.repo.shares(dashboard_id, tx) or row["org_view"]:
                        raise Conflict("unshare_first")
                    values["expires_at"] = self.clock() + rules.TEMPORARY_SECONDS
            if values:
                values.update(updated_by=actor.subject[:256], updated_at=self.clock())
                self.repo.update(tx, dashboard_id, values)
                event = {k: v for k, v in values.items() if k in ("team_id", "refresh", "expires_at")}
                if "expires_at" in values:
                    event["saved"] = values["expires_at"] is None
                self.audit.record(tx, actor.subject, "dashboard_updated", {"id": dashboard_id, **event})
        return self.get(actor, dashboard_id)

    def share(self, actor: Actor, dashboard_id: str, body: dict) -> dict:
        entries = body.get("shares") or []
        if not isinstance(entries, list) or len(entries) > 50:
            raise Invalid("invalid_shares")
        clean: dict[tuple, dict] = {}
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("role") not in rules.ROLES:
                raise Invalid("invalid_shares")
            kind, ref = entry.get("kind"), entry.get("ref")
            if kind == "time":
                if not isinstance(ref, int) or (self.teams and self.teams(ref) is None):
                    raise Invalid("invalid_share_team")
                ref = str(ref)
            elif kind == "pessoa":
                if (
                    not isinstance(ref, str)
                    or not ref
                    or len(ref) > 256
                    or (self.people and self.people(ref) is None)
                ):
                    raise Invalid("invalid_share_person")
            else:
                raise Invalid("invalid_shares")
            clean[(kind, ref)] = {"kind": kind, "ref": ref, "role": entry["role"]}
        org = body.get("org_view")
        if org is not None and not isinstance(org, bool):
            raise Invalid("invalid_org_view")
        with self.db.begin() as tx:
            row, _ = self._editable(actor, dashboard_id, tx)
            if not rules.saved(row):
                raise Conflict("save_first")
            self.repo.set_shares(tx, dashboard_id, list(clean.values()))
            if org is not None:
                self.repo.update(tx, dashboard_id, {"org_view": org})
            self.audit.record(
                tx,
                actor.subject,
                "dashboard_shared",
                {
                    "id": dashboard_id,
                    "teams": sorted(k[1] for k in clean if k[0] == "time"),
                    "people": sorted(k[1] for k in clean if k[0] == "pessoa"),
                    "org_view": org if org is not None else bool(row["org_view"]),
                },
            )
        return self.get(actor, dashboard_id)

    def versions(self, actor: Actor, dashboard_id: str) -> dict:
        self._visible(actor, dashboard_id)
        return {
            "data": [
                {
                    "version": v["version"],
                    "title": v["title"],
                    "author": v["author"],
                    "author_name": self._name(v["author"]),
                    "via_agent": bool(v["via_agent"]),
                    "note": v["note"],
                    "created_at": iso(v["created_at"]),
                }
                for v in self.repo.versions(dashboard_id)
            ]
        }

    def restore(self, actor: Actor, dashboard_id: str, version: int) -> dict:
        self._editable(actor, dashboard_id)
        old = self.repo.version(dashboard_id, version)
        if old is None:
            raise NotFound("version_not_found")
        return self._new_version(
            actor, dashboard_id, spec=old["spec"], title=old["title"], note=f"Restaurou a versão {version}"
        )

    def delete(self, actor: Actor, dashboard_id: str) -> None:
        with self.db.begin() as tx:
            row, _ = self._visible(actor, dashboard_id, tx)
            if not rules.can_delete(actor, row):
                raise Forbidden("dashboard_delete_forbidden")
            self.repo.update(tx, dashboard_id, {"deleted_at": self.clock()})
            self.repo.forget(tx, dashboard_id)
            self.audit.record(
                tx, actor.subject, "dashboard_deleted", {"id": dashboard_id, "title": row["title"]}
            )

    def duplicate(self, actor: Actor, dashboard_id: str) -> dict:
        row, _ = self._visible(actor, dashboard_id)
        origin = {"kind": "dashboard", "ref": row["id"], "title": row["title"]}
        title = ("Cópia de " + row["title"])[:120]
        team = row["team_id"] if actor.member_of(row["team_id"]) else None
        return self.create(
            actor,
            {"title": title, "description": row["description"], "spec": row["spec"], "team_id": team},
            origin=origin,
        )

    def ask(self, actor: Actor, dashboard_id: str, body: dict) -> dict:
        """A change asked to the AI in the conversation the dashboard came from (an item)."""
        row, _ = self._editable(actor, dashboard_id)
        origin = row["origin"] or {}
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise Invalid("invalid_text")
        if origin.get("kind") != "item" or self.items is None:
            raise Conflict("no_conversation")
        message = f"[Dashboard {row['id']} · {row['title']}] {text.strip()}"
        return self.items.ask(actor, origin["ref"], message)

    # Running the queries ---------------------------------------------------------------------

    def _scope(self, actor: Actor, kind: str) -> tuple[str, set[int]]:
        ids = {c["id"] for c in self.tools.connections(actor, kind)}
        digest = hashlib.sha256(json.dumps({"admin": actor.admin, "ids": sorted(ids)}).encode()).hexdigest()
        return digest, ids

    async def _answer(self, actor, row, spec, query, values, now, *, force: bool, agent: bool) -> dict:
        status = {"id": query["id"], "conector": query["conector"], "acao": query["acao"]}
        if not await asyncio.to_thread(self.tools.read_only, query["conector"], query["acao"]):
            return {**status, "status": "erro", "erro": "write_not_allowed"}
        scope, _ = await asyncio.to_thread(self._scope, actor, query["conector"])
        key = hashlib.sha256(
            json.dumps(
                [row["id"], row["version"], query["id"], rules.cache_filters(spec, query, values), scope],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        if not force:
            kept = await asyncio.to_thread(self._cached, key, now)
            if kept is not None:
                return {**kept, "cached": True}
        call = rules.call_for(spec, query, values, now)
        lane = "agente" if agent else "dashboard"
        try:
            if "edges" in call:
                if not call["edges"]:
                    return {**status, "status": "sem_edges", "computed_at": iso(now)}
                out = await self.tools.call_edges(
                    actor, query["conector"], query["acao"], call, agent=agent, lane=lane
                )
            else:
                out = await self.tools.call(
                    actor, query["conector"], query["acao"], call, agent=agent, lane=lane
                )
        except DomainError as error:
            code = error.code
            if code in NO_ACCESS or error.status in (403, 404):
                return {**status, "status": "sem_acesso", "computed_at": iso(now)}
            if code.startswith("tool_busy"):
                return {
                    **status,
                    "status": "ocupado",
                    "retry_after": getattr(error, "retry_after", None),
                    "computed_at": iso(now),
                }
            return {**status, "status": "erro", "erro": code[:120], "computed_at": iso(now)}
        details = (out.get("_clusters") or {}).get("details") or {}
        answer = {
            **status,
            "status": "parcial" if out.get("partial") else "ok",
            "computed_at": iso(self.clock()),
            "answer": {k: out[k] for k in ("result", "_clusters", "partial") if k in out},
            "edges": {
                edge: {k: d.get(k) for k in ("status", "took", "error", "total")}
                for edge, d in details.items()
            },
            "connections": sorted(
                {d["connection_id"] for d in details.values() if d.get("connection_id")}
                or ({call["source_id"]} if "source_id" in call else set())
            ),
        }
        if not out.get("partial"):
            await asyncio.to_thread(self._remember, key, row["id"], answer, now)
        return {**answer, "cached": False}

    # The cache holds ciphertexts only, never more than CACHE_SECONDS nor bigger than CACHE_BYTES;
    # an entry that cannot be read is a miss (the query runs again).
    def _cached(self, key: str, now: float) -> dict | None:
        hit = self.repo.cached(key, now)
        if hit is None:
            return None
        try:
            return json.loads(self.db.decrypt(hit["payload"]))
        except Exception:  # noqa: BLE001 - an entry made with a rotated key, or damaged: a miss
            return None

    def _remember(self, key: str, dashboard_id: str, answer: dict, now: float) -> None:
        text = json.dumps(answer, default=str)
        if len(text) <= rules.CACHE_BYTES:
            self.repo.remember(key, dashboard_id, self.db.encrypt(text), now, rules.CACHE_SECONDS)

    async def _run(self, actor: Actor, row: dict, filters, *, force=False, agent=False) -> dict:
        spec = row["spec"]
        enabled = await asyncio.to_thread(self.tools.enabled_edges)
        universe = rules.edge_universe(spec, enabled)
        values = rules.resolve_filters(spec, filters, universe)
        now = self.clock()
        answers = await asyncio.gather(
            *(
                self._answer(actor, row, spec, q, values, now, force=force, agent=agent)
                for q in spec["consultas"]
            )
        )
        # Shaping hundreds of hits is CPU work: off the event loop.
        blocks = await asyncio.to_thread(_blocks, spec, {a["id"]: a for a in answers})
        computed = [a["computed_at"] for a in answers if a.get("computed_at")]
        filters_out = [
            {**f, **({"opcoes": universe} if f["tipo"] == "edges" else {})} for f in spec["filtros"]
        ]
        return {
            "version": row["version"],
            "computed_at": min(computed) if computed else iso(now),
            "filters": values,
            "filtros": filters_out,
            "queries": [{k: v for k, v in a.items() if k != "answer"} for a in answers],
            "blocks": blocks,
        }

    async def data(self, actor: Actor, dashboard_id: str, body: dict | None = None) -> dict:
        body = body or {}
        row, _ = await asyncio.to_thread(self._visible, actor, dashboard_id)
        out = await self._run(actor, row, body.get("filters"), force=bool(body.get("force")))
        for query in out["queries"]:
            query.pop("connections", None)
        return out

    async def export_csv(self, actor: Actor, dashboard_id: str, filters=None) -> tuple[str, str]:
        row, _ = await asyncio.to_thread(self._visible, actor, dashboard_id)
        out = await self._run(actor, row, filters)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        for block in out["blocks"]:
            data = block.get("dados")
            if not data or block["tipo"] == "texto":
                continue
            writer.writerow([block["titulo"]])
            if "colunas" in data:
                writer.writerow(data["colunas"])
                writer.writerows(data["linhas"])
            elif "series" in data:
                writer.writerow(["x", *(s["nome"] for s in data["series"])])
                for i, x in enumerate(data["x"]):
                    label = iso(x) if data.get("tempo") else x
                    writer.writerow([label, *(s["valores"][i] for s in data["series"])])
            else:
                writer.writerow(["valor", data.get("valor")])
            writer.writerow([])
        await asyncio.to_thread(
            self.audit.record_now,
            actor.subject,
            "dashboard_exported",
            {"id": dashboard_id, "filters": out["filters"]},
        )
        name = "".join(c if c.isalnum() else "-" for c in row["title"].lower()).strip("-")[:60] or "dashboard"
        return name + ".csv", buffer.getvalue()

    # Evidence snapshots ----------------------------------------------------------------------

    async def snapshot(self, actor: Actor, dashboard_id: str, body: dict | None = None) -> dict:
        if not self.snapshots_enabled:
            raise Forbidden("snapshots_disabled")
        body = body or {}
        note = rules._text(body.get("note"), "note", 300, required=False)
        row, _ = await asyncio.to_thread(self._visible, actor, dashboard_id)
        out = await self._run(actor, row, body.get("filters"))
        sources: dict[str, list[int]] = {}
        for query in out["queries"]:
            ids = query.pop("connections", None) or []
            if ids:
                sources.setdefault(query["conector"], [])
                sources[query["conector"]] = sorted(set(sources[query["conector"]]) | set(ids))
        now = self.clock()
        snapshot_id = secrets.token_hex(12)

        def store():
            payload = self.db.encrypt(json.dumps(out, default=str))
            with self.db.begin() as tx:
                self.repo.add_snapshot(
                    tx,
                    {
                        "id": snapshot_id,
                        "dashboard_id": dashboard_id,
                        "version": row["version"],
                        "title": row["title"],
                        "note": note,
                        "filters": out["filters"],
                        "sources": sources,
                        "payload": payload,
                        "created_by": actor.subject[:256],
                        "created_at": now,
                        "expires_at": now + rules.SNAPSHOT_SECONDS,
                    },
                )
                self.audit.record(
                    tx,
                    actor.subject,
                    "dashboard_snapshot_saved",
                    {"id": dashboard_id, "snapshot": snapshot_id, "sources": sources},
                )

        await asyncio.to_thread(store)
        return {"id": snapshot_id, "expires_at": iso(now + rules.SNAPSHOT_SECONDS)}

    def _may_open(self, actor: Actor, snapshot: dict) -> bool:
        if actor.admin:
            return True
        for kind, ids in (snapshot["sources"] or {}).items():
            _, usable = self._scope(actor, kind)
            if not set(ids) <= usable:
                return False
        return True

    def _snapshot_view(self, snap: dict) -> dict:
        return {
            "id": snap["id"],
            "dashboard_id": snap["dashboard_id"],
            "version": snap["version"],
            "title": snap["title"],
            "note": snap["note"],
            "filters": snap["filters"],
            "created_by": snap["created_by"],
            "created_by_name": self._name(snap["created_by"]),
            "created_at": iso(snap["created_at"]),
            "expires_at": iso(snap["expires_at"]),
        }

    def snapshots(self, actor: Actor, dashboard_id: str) -> dict:
        self._visible(actor, dashboard_id)
        mine = [s for s in self.repo.snapshots(dashboard_id) if self._may_open(actor, s)]
        return {"data": [self._snapshot_view(s) for s in mine]}

    def open_snapshot(self, actor: Actor, snapshot_id: str) -> dict:
        snap = self.repo.snapshot(snapshot_id) if isinstance(snapshot_id, str) else None
        if snap is None or snap["expires_at"] <= self.clock():
            raise NotFound("snapshot_not_found")
        self._visible(actor, snap["dashboard_id"])
        if not self._may_open(actor, snap):
            # Frozen data of connections this person does not reach: as if it did not exist.
            raise NotFound("snapshot_not_found")
        self.audit.record_now(
            actor.subject, "dashboard_snapshot_opened", {"id": snap["dashboard_id"], "snapshot": snapshot_id}
        )
        return {**self._snapshot_view(snap), "data": json.loads(self.db.decrypt(snap["payload"]))}

    def delete_snapshot(self, actor: Actor, snapshot_id: str) -> None:
        snap = self.repo.snapshot(snapshot_id) if isinstance(snapshot_id, str) else None
        if snap is None or not (actor.admin or snap["created_by"] == actor.subject):
            raise NotFound("snapshot_not_found")
        with self.db.begin() as tx:
            self.repo.delete_snapshot(tx, snapshot_id)
            self.audit.record(tx, actor.subject, "dashboard_snapshot_deleted", {"snapshot": snapshot_id})

    def all_snapshots(self, actor: Actor) -> dict:
        """The admin's inventory: every evidence snapshot kept, without its data."""
        if not actor.admin:
            raise Forbidden("admin_only")
        return {
            "enabled": self.snapshots_enabled,
            "data": [self._snapshot_view(s) for s in self.repo.snapshots()],
        }

    # The AI -----------------------------------------------------------------------------------

    async def publish(self, actor: Actor, arguments: dict, origin: dict | None) -> dict:
        """The agent's tool: a new temporary dashboard, or a new version of one the person may change.
        It answers how each block came out, so the model can fix what did not."""
        if not isinstance(arguments, dict):
            raise Invalid("invalid_arguments")
        spec = arguments.get("definicao")
        title = arguments.get("titulo")
        note = arguments.get("nota") or "Mudança pedida à IA"
        if arguments.get("id"):
            view = await asyncio.to_thread(
                self.change,
                actor,
                str(arguments["id"]),
                {"spec": spec, "title": title, "note": note},
                via_agent=True,
            )
        else:
            body = {"title": title, "description": arguments.get("descricao"), "spec": spec}
            view = await asyncio.to_thread(self.create, actor, body, origin=origin, via_agent=True)
        row, _ = await asyncio.to_thread(self._visible, actor, view["id"])
        out = await self._run(actor, row, None, agent=True)
        return {
            "id": view["id"],
            "url": view["url"],
            "versao": view["version"],
            "salvo": view["saved"],
            "expira_em": view["expires_at"],
            "consultas": [
                {k: q.get(k) for k in ("id", "status", "erro", "edges") if q.get(k) is not None}
                for q in out["queries"]
            ],
            "blocos": [
                {
                    "titulo": b["titulo"],
                    **({"erro": b["erro"]} if b.get("erro") else {"pontos": _points(b.get("dados") or {})}),
                }
                for b in out["blocks"]
            ],
            "aviso": "O dashboard é temporário (7 dias) até uma pessoa salvar na tela de Dashboards.",
        }

    def prune(self) -> int:
        return self.repo.prune(self.clock(), rules.TRASH_SECONDS)


def _blocks(spec: dict, by_query: dict[str, dict]) -> list[dict]:
    blocks = []
    for block in spec["blocos"]:
        item = {k: block.get(k) for k in ("tipo", "titulo", "subtitulo", "largura", "consulta")}
        if block["tipo"] == "texto":
            item["dados"] = {"texto": block["texto"]}
        else:
            answer = by_query[block["consulta"]]
            if answer["status"] in ("ok", "parcial"):
                try:
                    item["dados"] = rules.shape(block, rules.rows_of(answer["answer"], block["linhas"]))
                except (TypeError, ValueError, KeyError):
                    item["erro"] = "formato"
            else:
                item["erro"] = answer["status"]
        blocks.append(item)
    return blocks


def _points(data: dict) -> int:
    if "valor" in data:
        return 0 if data["valor"] is None else 1
    if "linhas" in data:
        return len(data["linhas"])
    return sum(1 for s in data.get("series", []) for v in s["valores"] if v)
