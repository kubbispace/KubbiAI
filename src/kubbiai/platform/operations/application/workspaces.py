"""Task workspaces (docs/task-workspaces.md): the platform side of one workspace per agent turn.

The platform requests a workspace; a cluster runner (outbound only, its pool token) claims it,
creates the pod (clone with a short-lived token restricted to the repository, prepare through the
egress proxy, then the workspace server) and relays the tool calls the agent makes. The agent loop
and every credential stay here; the pod only sees the repository, its toolchain and the proxy.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import time

from kubbiai.platform.operations.domain import workspaces as rules
from kubbiai.platform.shared.application.ports import UnitOfWork
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound, Unauthenticated
from kubbiai.platform.shared.domain.time import iso


def topic(workspace_id: int) -> str:
    return f"workspace:{workspace_id}"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class WorkspaceService:
    def __init__(self, uow: UnitOfWork, repo, live, egress, *, audit=None, clock=time.time):
        self.uow, self.repo, self.live, self.egress, self.audit, self.clock = (
            uow,
            repo,
            live,
            egress,
            audit,
            clock,
        )
        # async (repo) -> a short-lived token that can only read that repository (the GitHub App).
        self.clone_token = None
        # Where workspace pods reach the egress proxy (host:port) and the default workspace image.
        self.proxy = "kubbiai-egress:3128"
        self.image = None
        # The live topic runners' claims wait on (set by the composition root).
        self.queue = "workspaces"
        # When each runner's serving mark was last written (claims long-poll; one write per minute).
        self.marked: dict[int, float] = {}

    @staticmethod
    def view(workspace: dict) -> dict:
        return {
            **{
                k: workspace[k]
                for k in ("id", "kind", "card_id", "team_id", "repo", "ref", "state", "error", "head_sha")
            },
            "phase": rules.phase(workspace["state"]),
            "created_at": iso(workspace["created_at"]),
            "ready_at": iso(workspace["ready_at"]),
            "closed_at": iso(workspace["closed_at"]),
        }

    def available(self) -> bool:
        """A cluster runner serves workspaces now (otherwise a request would wait for nobody)."""
        return self.repo.capable(self.clock() - rules.SERVING_SECONDS)

    def workspace(self, workspace_id: int) -> dict:
        found = self.repo.workspace(workspace_id)
        if found is None:
            raise NotFound("workspace_not_found")
        return found

    # The platform's side ----------------------------------------------------------------------

    def open(
        self,
        subject: str,
        *,
        kind: str,
        repo: str,
        ref: str,
        env: dict,
        team_id=None,
        card_id=None,
        deadline_seconds: int | None = None,
    ) -> dict:
        if kind not in rules.KINDS:
            raise Invalid("invalid_workspace_kind")
        if not isinstance(repo, str) or repo.count("/") != 1 or len(repo) > 201:
            raise Invalid("invalid_repo")
        if not isinstance(ref, str) or not 0 < len(ref) <= 255 or ref.startswith("-") or ".." in ref:
            raise Invalid("invalid_ref")
        rules.prepare_script(env, kind=kind)  # refuses an install directory that leaves the checkout
        now = self.clock()
        with self.uow.begin() as tx:
            workspace_id = self.repo.insert(
                tx,
                {
                    "kind": kind,
                    "card_id": card_id,
                    "team_id": team_id,
                    "repo": repo,
                    "ref": ref,
                    "env": env,
                    "image": env.get("image") or self.image,
                    "state": "requested",
                    "requested_by": subject,
                    "deadline_at": rules.deadline(now, deadline_seconds),
                    "created_at": now,
                },
            )
            self.live.append(tx, topic(workspace_id), "requested", {"kind": kind})
            self.live.append(tx, self.queue, "requested", {"id": workspace_id})
        return self.view(self.repo.workspace(workspace_id))

    async def ready(self, workspace_id: int, wait_seconds: float = 600) -> dict:
        """Until the workspace is ready (or ends): the agent starts only on a prepared checkout."""
        limit = time.monotonic() + wait_seconds
        while True:
            found = await asyncio.to_thread(self.workspace, workspace_id)
            if found["state"] == "ready":
                return self.view(found)
            if found["state"] in ("failed", "closed", "closing"):
                raise Conflict(f"workspace_{found['state']}:{found['error'] or ''}"[:120])
            if time.monotonic() > limit:
                await asyncio.to_thread(self.close, workspace_id, "not_ready")
                raise Conflict("workspace_not_ready")
            await self.live.wait(topic(workspace_id), 1.0)

    async def call(
        self, workspace_id: int, tool: str, args: dict, wait_seconds: float = rules.CALL_SECONDS
    ) -> dict:
        """One tool call on the workspace, relayed by its runner; the agent waits for the answer."""
        found = await asyncio.to_thread(self.workspace, workspace_id)
        rules.check_call(found["kind"], tool, args)
        if found["state"] != "ready":
            raise Conflict("workspace_not_ready")
        if len(json.dumps(args)) > rules.ARG_BYTES:
            raise Invalid("argument_too_large")

        def enqueue():
            with self.uow.begin() as tx:
                call_id = self.repo.insert_call(tx, workspace_id, tool, args)
                self.repo.change(tx, workspace_id, {"last_activity_at": self.clock()})
                self.live.append(tx, topic(workspace_id), "call", {"call_id": call_id})
            return call_id

        call_id = await asyncio.to_thread(enqueue)
        limit = time.monotonic() + wait_seconds
        while True:
            current = await asyncio.to_thread(self.repo.call, call_id)
            if current["status"] in ("done", "failed"):
                return {"ok": current["status"] == "done", **(current["result"] or {})}
            if time.monotonic() > limit:
                await asyncio.to_thread(self._fail_call, call_id, "call_timeout")
                return {"ok": False, "error": "call_timeout"}
            await self.live.wait(topic(workspace_id), 1.0)

    def _fail_call(self, call_id: int, reason: str):
        with self.uow.begin() as tx:
            self.repo.finish_call(tx, call_id, "failed", {"error": reason})

    def close(self, workspace_id: int, reason: str = "done") -> dict:
        found = self.workspace(workspace_id)
        with self.uow.begin() as tx:
            if found["state"] == "requested":
                self.repo.change(
                    tx,
                    workspace_id,
                    {"state": "closed", "error": reason[:200], "closed_at": self.clock()},
                    expected=("requested",),
                )
            elif found["state"] in ("preparing", "ready"):
                self.repo.change(
                    tx,
                    workspace_id,
                    {"state": "closing", "error": None if reason == "done" else reason[:200]},
                    expected=("preparing", "ready"),
                )
            self.repo.fail_open_calls(tx, workspace_id, "workspace_closing")
            self.live.append(tx, topic(workspace_id), "closing", {"reason": reason})
        return self.view(self.workspace(workspace_id))

    # The cluster runner's side ----------------------------------------------------------------

    def _own(self, runner: dict, workspace_id: int) -> dict:
        found = self.workspace(workspace_id)
        if found["runner_id"] != runner["id"]:
            raise Forbidden("not_your_workspace")
        return found

    async def claim(self, runner: dict, body: dict) -> dict | None:
        """The next requested workspace for a cluster runner, with what its pod needs. The clone
        token is minted now, restricted to that repository, and never stored."""
        if runner["kind"] != "cluster" or body.get("isolation") != "kubernetes":
            raise Forbidden("cluster_kubernetes_only")
        instance = str(body.get("instance") or "padrao")[:80]
        now = self.clock()

        def take():
            with self.uow.begin() as tx:
                self._mark(tx, runner["id"], now)
                for candidate in self.repo.requested(tx):
                    secret = secrets.token_urlsafe(32)
                    taken = self.repo.change(
                        tx,
                        candidate["id"],
                        {
                            "state": "preparing",
                            "runner_id": runner["id"],
                            "instance": instance,
                            "proxy_secret_hash": digest(secret),
                            "last_activity_at": now,
                        },
                        expected=("requested",),
                    )
                    if taken:
                        self.live.append(tx, topic(candidate["id"]), "preparing", {})
                        return candidate, secret
            return None, None

        found, secret = await asyncio.to_thread(take)
        if found is None:
            return None
        try:
            token = await self.clone_token(found["repo"]) if self.clone_token else None
        except Exception:  # noqa: BLE001 - any failure to mint the token fails this workspace only
            await asyncio.to_thread(self._fail, found["id"], "clone_token_failed")
            return None
        return {
            "id": found["id"],
            "kind": found["kind"],
            "repo": found["repo"],
            "ref": found["ref"],
            "image": found["image"],
            "clone_url": f"https://github.com/{found['repo']}.git",
            "clone_token": token,
            "submodules": bool((found["env"] or {}).get("submodules")),
            "prepare": rules.prepare_script(found["env"] or {}, kind=found["kind"]),
            "services": (found["env"] or {}).get("services") or [],
            "resources": (found["env"] or {}).get("resources") or "medium",
            "container_engine": bool((found["env"] or {}).get("container_engine")),
            "java_truststore": found["kind"] == "code" and rules.java_truststore(found["env"] or {}),
            "proxy": f"http://ws{found['id']}:{secret}@{self.proxy}",
            "server_token": secrets.token_urlsafe(32),
            "deadline_seconds": max(60, int(found["deadline_at"] - now)),
        }

    def _fail(self, workspace_id: int, reason: str):
        with self.uow.begin() as tx:
            self.repo.change(
                tx,
                workspace_id,
                {"state": "failed", "error": reason[:200], "closed_at": self.clock()},
                expected=rules.LIVE,
            )
            self.repo.fail_open_calls(tx, workspace_id, reason)
            self.live.append(tx, topic(workspace_id), "failed", {"error": reason})

    def report_state(self, runner: dict, workspace_id: int, body: dict) -> dict:
        found = self._own(runner, workspace_id)
        target = body.get("state")
        if target not in ("ready", "failed", "closed"):
            raise Invalid("invalid_state")
        if target == "failed":
            self._fail(workspace_id, str(body.get("error") or "prepare_failed"))
            return self.view(self.workspace(workspace_id))
        rules.check_transition(found["state"], target)
        now = self.clock()
        values = {"state": target}
        if target == "ready":
            values.update(ready_at=now, last_activity_at=now, pod=str(body.get("pod") or "")[:120] or None)
            head = str(body.get("head_sha") or "")
            if len(head) == 40 and all(c in "0123456789abcdef" for c in head):
                values["head_sha"] = head
        else:
            values["closed_at"] = now
        with self.uow.begin() as tx:
            if not self.repo.change(tx, workspace_id, values, expected=(found["state"],)):
                raise Conflict("workspace_changed")
            self.live.append(tx, topic(workspace_id), target, {})
        return self.view(self.workspace(workspace_id))

    def _mark(self, tx, runner_id: int, now: float):
        """The runner serves workspaces now (`available`): written at most a few times a window."""
        if now - self.marked.get(runner_id, 0) > rules.SERVING_SECONDS / 3:
            self.repo.seen(tx, runner_id, now)
            self.marked[runner_id] = now

    def next_call(self, runner: dict, workspace_id: int) -> dict | None:
        """The next tool call for this runner's workspace, or `{"close": true}` when it must go."""
        found = self._own(runner, workspace_id)
        if found["state"] in ("closing", "closed", "failed"):
            return {"close": True}
        with self.uow.begin() as tx:
            # A runner busy serving its workspaces claims nothing new and still serves.
            self._mark(tx, runner["id"], self.clock())
            call = self.repo.next_call(tx, workspace_id)
            if call and self.repo.take_call(tx, call["id"], self.clock() + rules.CALL_SECONDS):
                return {"call_id": call["id"], "tool": call["tool"], "args": call["args"]}
        return None

    def report_call(self, runner: dict, workspace_id: int, call_id: int, body: dict) -> None:
        self._own(runner, workspace_id)
        call = self.repo.call(call_id)
        if call is None or call["workspace_id"] != workspace_id:
            raise NotFound("call_not_found")
        result = body.get("result") if isinstance(body.get("result"), dict) else {}
        error = body.get("error")
        if len(json.dumps(result)) > rules.RESULT_BYTES:
            result, error = {}, "result_too_large"
        status = "failed" if error else "done"
        payload = {**result, **({"error": str(error)[:300]} if error else {})}
        with self.uow.begin() as tx:
            self.repo.finish_call(tx, call_id, status, payload)
            self.repo.change(tx, workspace_id, {"last_activity_at": self.clock()})
            self.live.append(tx, topic(workspace_id), "result", {"call_id": call_id})

    def owned(self, runner: dict) -> dict:
        """For the runner's orphan sweep: the workspaces it should still have pods for."""
        return {"data": self.repo.owned(runner["id"])}

    def egress_session(self, workspace: str, secret: str) -> dict:
        """For the egress proxy: the workspace's phase and compiled allowlist, from its secret."""
        if not (isinstance(workspace, str) and workspace.startswith("ws") and workspace[2:].isdigit()):
            raise Unauthenticated("workspace_unknown")
        found = self.repo.workspace(int(workspace[2:]))
        if (
            found is None
            or found["state"] not in ("preparing", "ready")
            or not found["proxy_secret_hash"]
            or not hmac.compare_digest(found["proxy_secret_hash"], digest(str(secret or "")))
        ):
            raise Unauthenticated("workspace_unknown")
        compiled = self.egress.compiled(found["team_id"], found["repo"])
        return {
            "workspace": workspace,
            "team_id": found["team_id"],
            "repo": found["repo"],
            "phase": rules.phase(found["state"]),
            **compiled,
        }

    # The sweep (every 30 s with the platform's worker) ------------------------------------------

    def sweep(self) -> int:
        now, ended = self.clock(), 0
        for found in self.repo.live():
            reason = rules.due_to_close(found, now)
            if reason == "no_capacity":
                self._fail(found["id"], reason)
                ended += 1
            elif reason:
                self.close(found["id"], reason)
                ended += 1
            elif (
                found["state"] == "closing"
                and now - (found["last_activity_at"] or found["created_at"]) > rules.CLOSING_SECONDS
            ):
                with self.uow.begin() as tx:
                    self.repo.change(
                        tx,
                        found["id"],
                        {"state": "closed", "error": "close_unconfirmed", "closed_at": now},
                        expected=("closing",),
                    )
                ended += 1
        for call in self.repo.expired_calls(now):
            self._fail_call(call["id"], "runner_lost")
        return ended
