"""Running the Chat's code (ADR 0016): jobs, the runners that pull them, and where each may run.

- A job waits in the platform until a runner asks for work: the cluster's pool (admin token) or the
  person's own computer (`kubbi ai runner`, registered with their login). Runners only connect out.
- `auto` gives the cluster the first seconds; if the pool is full (or offline), the person's computer
  takes the job. A job nobody takes in QUEUE_SECONDS fails with "sem capacidade".
- A person's computer only ever gets that person's jobs, and only runs them in a container without
  network; the admin may turn personal runners off for the organization.
- Results come back capped; the waiting Chat turn wakes on the job's live feed topic.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path

from kubbiai.platform.operations.domain import code as rules
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound, Unauthenticated
from kubbiai.platform.shared.domain.time import iso

QUEUE_TOPIC = "code:fila"
NAME = re.compile(r"^[A-Za-z0-9 ._@()-]{1,80}$")
INSTANCE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
TEXT = re.compile(r"^[A-Za-z0-9 ._:/()+-]{0,80}$")
RUNNERS_PER_PERSON = 5
HEARTBEAT_SECONDS = 10


def job_topic(job_id: int) -> str:
    return f"code:job:{job_id}"


class CodeRuns:
    def __init__(self, uow, repo, live, *, audit=None, clock=time.time):
        self.uow, self.repo, self.live, self.audit, self.clock = uow, repo, live, audit, clock
        self._beats: dict[int, float] = {}

    # Settings -------------------------------------------------------------------------------

    def settings(self) -> dict:
        stored = self.repo.settings()
        return {
            "local_allowed": bool(stored.get("local_allowed", True)),
            "image": stored.get("image") or None,
        }

    def change_settings(self, actor, body: dict) -> dict:
        """The admin's switches: personal computers on or off, and the approved image (or none: each
        runner's own default)."""
        if not actor.admin:
            raise Forbidden("admin_only")
        changes = {}
        if "local_allowed" in body:
            if not isinstance(body["local_allowed"], bool):
                raise Invalid("invalid_settings")
            changes["local_allowed"] = body["local_allowed"]
        if "image" in body:
            image = body["image"]
            if image not in (None, "") and not (
                isinstance(image, str) and len(image) <= 300 and rules.IMAGE.fullmatch(image)
            ):
                raise Invalid("invalid_image")
            changes["image"] = image or None
        if not changes:
            raise Invalid("invalid_settings")
        with self.uow.begin() as tx:
            for key, value in changes.items():
                self.repo.put_setting(tx, key, value, actor.subject, self.clock())
            if self.audit is not None:
                self.audit.record(tx, actor.subject, "code_settings_changed", changes)
        return self.settings()

    # Runners --------------------------------------------------------------------------------

    def view(self, runner: dict) -> dict:
        now = self.clock()
        processes, slots = rules.capacity(runner, now)
        return {
            "id": runner["id"],
            "kind": runner["kind"],
            "name": runner["name"],
            "subject": runner["subject"],
            "isolation": runner["isolation"],
            "runtime": runner["runtime"],
            "version": runner["version"],
            "slots": slots,
            "processes": processes,
            "online": rules.online(runner, now),
            "last_seen": iso(runner["last_seen"]) if runner["last_seen"] else None,
            "created_at": iso(runner["created_at"]),
        }

    def mine(self, actor) -> dict:
        return {
            "data": [self.view(r) for r in self.repo.runners(subject=actor.subject, kind="pessoal")],
            **self.settings(),
        }

    def pool(self, actor) -> dict:
        """The admin's view: the cluster's runners, everyone's computers and what is running."""
        if not actor.admin:
            raise Forbidden("admin_only")
        runners = [self.view(r) for r in self.repo.runners()]
        busy = self.repo.busy()
        cluster = [r for r in runners if r["kind"] == "cluster"]
        return {
            "data": runners,
            "cluster": {
                "online": sum(r["processes"] for r in cluster),
                "slots": sum(r["slots"] for r in cluster),
                "busy": sum(1 for j in busy if j["runner_kind"] == "cluster"),
            },
            **self.settings(),
        }

    def register(self, actor, body: dict) -> dict:
        """A runner and its token, shown once. A person registers their computer; an admin, the pool's."""
        kind = body.get("kind", "pessoal")
        if kind not in rules.KINDS:
            raise Invalid("invalid_kind")
        name = str(body.get("name") or "").strip()
        if not NAME.fullmatch(name):
            raise Invalid("invalid_name")
        if kind == "cluster" and not actor.admin:
            raise Forbidden("admin_only")
        if kind == "pessoal":
            if not self.settings()["local_allowed"]:
                raise Forbidden("local_runners_disabled")
            if len(self.repo.runners(subject=actor.subject, kind="pessoal")) >= RUNNERS_PER_PERSON:
                raise Conflict("too_many_runners")
        token = rules.new_token()
        now = self.clock()
        values = {
            "kind": kind,
            "subject": actor.subject if kind == "pessoal" else None,
            "name": name,
            "token_hash": rules.digest(token),
            "slots": 1,
            "created_by": actor.subject,
            "created_at": now,
        }
        with self.uow.begin() as tx:
            runner_id = self.repo.add_runner(tx, values)
            if self.audit is not None:
                self.audit.record(
                    tx, actor.subject, "code_runner_created", {"runner_id": runner_id, "kind": kind}
                )
        return {"runner": self.view(self.repo.runner(runner_id)), "token": token}

    def revoke(self, actor, runner_id: int) -> None:
        runner = self.repo.runner(runner_id)
        if runner is None or runner["revoked_at"] is not None:
            raise NotFound("runner_not_found")
        if not (actor.admin or (runner["kind"] == "pessoal" and runner["subject"] == actor.subject)):
            raise NotFound("runner_not_found")
        with self.uow.begin() as tx:
            self.repo.change_runner(tx, runner_id, {"revoked_at": self.clock()})
            if self.audit is not None:
                self.audit.record(tx, actor.subject, "code_runner_revoked", {"runner_id": runner_id})

    # The runner protocol --------------------------------------------------------------------

    def authenticate(self, authorization: str) -> dict:
        given = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
        runner = self.repo.runner_by_token(rules.digest(given)) if given else None
        if runner is None or not rules.same_token(given, runner["token_hash"]):
            raise Unauthenticated("runner_token_invalid")
        return runner

    def claim(self, runner: dict, body: dict) -> dict | None:
        """The next job this runner may take, or None. Also its heartbeat and what it runs with."""
        isolation = body.get("isolation")
        if isolation not in rules.ISOLATIONS:
            raise Invalid("invalid_isolation")
        if isolation not in rules.REQUIRED_ISOLATION[runner["kind"]]:
            # On a person's computer the code never runs bare: a container without network.
            raise Forbidden("container_required")
        if runner["kind"] != "cluster" and not self.settings()["local_allowed"]:
            raise Forbidden("local_runners_disabled")
        slots = body.get("slots", 1)
        if isinstance(slots, bool) or not isinstance(slots, int) or not 1 <= slots <= 8:
            raise Invalid("invalid_slots")
        runtime, version = str(body.get("runtime") or "")[:80], str(body.get("version") or "")[:40]
        if not TEXT.fullmatch(runtime) or not TEXT.fullmatch(version):
            raise Invalid("invalid_runner_info")
        # Each process sharing the token (a pod of the pool) has its own slots.
        instance = str(body.get("instance") or "padrao")
        if not INSTANCE.fullmatch(instance):
            raise Invalid("invalid_instance")
        now = self.clock()
        with self.uow.begin() as tx:
            beat = (runner["id"], instance)
            if now - self._beats.get(beat, float("-inf")) >= HEARTBEAT_SECONDS:
                self._beats[beat] = now
                current = self.repo.runner(runner["id"], tx) or runner
                self.repo.change_runner(
                    tx,
                    runner["id"],
                    {
                        "last_seen": now,
                        "isolation": isolation,
                        "runtime": runtime,
                        "version": version,
                        "slots": slots,
                        "instances": rules.heartbeat(current.get("instances"), instance, slots, now),
                    },
                )
            if self.repo.running_on(tx, runner["id"], instance) >= slots:
                return None
            for job in self.repo.queued(tx, runner):
                if not rules.can_take(runner, job, now):
                    continue
                lease = now + job["timeout_seconds"] + rules.LEASE_MARGIN_SECONDS
                if self.repo.take(tx, job["id"], runner, instance, now, lease):
                    self.live.append(
                        tx, job_topic(job["id"]), "running", {"where": rules.where(runner["kind"])}
                    )
                    return {
                        "id": job["id"],
                        "language": job["language"],
                        "code": job["code"],
                        "inputs": job["inputs"] or [],
                        "timeout_seconds": job["timeout_seconds"],
                        "output_bytes": rules.OUTPUT_BYTES,
                        # The admin's approved image (None: the runner's own default).
                        "image": self.settings()["image"],
                        "files": {"max": rules.FILES, "bytes": rules.FILES_BYTES},
                    }
        return None

    def report(self, runner: dict, job_id: int, body: dict) -> None:
        exit_code = body.get("exit_code")
        if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
            raise Invalid("invalid_result")
        stdout, cut_out = rules.clip(body.get("stdout"))
        stderr, cut_err = rules.clip(body.get("stderr"))
        error = body.get("error")
        if error is not None and not (isinstance(error, str) and re.fullmatch(r"[a-z0-9_]{1,60}", error)):
            raise Invalid("invalid_result")
        duration = body.get("duration_ms")
        files = rules.check_files(body.get("files"))
        if isinstance(files, str):
            raise Invalid(files)
        result = {
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "truncated": cut_out or cut_err,
            "timed_out": bool(body.get("timed_out")),
            "duration_ms": duration if isinstance(duration, int) and not isinstance(duration, bool) else None,
            "error": error,
            "where": rules.where(runner["kind"]),
            "runner": runner["name"],
        }
        now = self.clock()
        with self.uow.begin() as tx:
            job = self.repo.job(job_id, tx)
            if job is None or job["runner_id"] != runner["id"] or job["status"] != "running":
                raise Conflict("job_not_yours")
            result["files"] = []
            for name, content in files:
                media = rules.media_type(name)
                file_id = self.repo.add_file(
                    tx,
                    {
                        "job_id": job_id,
                        "subject": job["subject"],
                        "name": name,
                        "media_type": media,
                        "size": len(content),
                        "content": content,
                        "created_at": now,
                    },
                )
                result["files"].append(
                    {
                        "id": file_id,
                        "name": name,
                        "size": len(content),
                        "media_type": media,
                        "preview": rules.preview(media, content),
                    }
                )
            if not self.repo.finish(tx, job_id, runner["id"], "failed" if error else "done", result, now):
                raise Conflict("job_not_yours")
            self.live.append(tx, job_topic(job_id), "done", {"status": "failed" if error else "done"})

    def file(self, actor, file_id: int) -> dict:
        """A file the code produced: only for the person whose job it was."""
        found = self.repo.file(file_id)
        if found is None or found["subject"] != actor.subject:
            raise NotFound("file_not_found")
        return found

    def ensure_demo(self, path: Path | None) -> None:
        """The demo's cluster pool (`pool-demo`) and its token in `path`, for the runner the demo stack
        starts; a new token when the file is missing or no longer matches (after a database reset)."""
        if path is None:
            return
        try:
            current = path.read_text().strip()
        except OSError:
            current = ""
        found = self.repo.runner_by_token(rules.digest(current)) if current else None
        if found is not None and found["kind"] == "cluster":
            return
        token = rules.new_token()
        now = self.clock()
        with self.uow.begin() as tx:
            for old in self.repo.runners(kind="cluster"):
                if old["name"] == "pool-demo":
                    self.repo.change_runner(tx, old["id"], {"revoked_at": now})
            self.repo.add_runner(
                tx,
                {
                    "kind": "cluster",
                    "subject": None,
                    "name": "pool-demo",
                    "token_hash": rules.digest(token),
                    "slots": 2,
                    "created_by": "system",
                    "created_at": now,
                },
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(token)
        temporary.chmod(0o600)
        os.replace(temporary, path)

    # For the Chat ---------------------------------------------------------------------------

    def available(self, subject: str) -> bool:
        """Is there anywhere this person's code could run now?"""
        now = self.clock()
        runners = [r for r in self.repo.runners() if rules.online(r, now)]
        if any(r["kind"] == "cluster" for r in runners):
            return True
        return self.settings()["local_allowed"] and any(r["subject"] == subject for r in runners)

    def submit(self, subject: str, session_id: str | None, request: dict) -> int:
        language, code, inputs = request.get("language"), request.get("code"), request.get("inputs") or []
        reason = rules.check_job(language, code, inputs)
        if reason is not None:
            raise Invalid(reason)
        placement = request.get("placement") or "auto"
        if placement not in rules.PLACEMENTS:
            raise Invalid("invalid_placement")
        if placement == "local" and not self.settings()["local_allowed"]:
            raise Forbidden("local_runners_disabled")
        timeout = request.get("timeout") or rules.DEFAULT_TIMEOUT
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 5 <= timeout <= rules.MAX_TIMEOUT:
            raise Invalid("invalid_timeout")
        if self.repo.running_of(subject) >= rules.PER_PERSON:
            raise Conflict("too_many_code_runs")
        now = self.clock()
        with self.uow.begin() as tx:
            job_id = self.repo.add_job(
                tx,
                {
                    "subject": subject,
                    "session_id": session_id,
                    "language": language,
                    "code": code,
                    "inputs": inputs,
                    "timeout_seconds": timeout,
                    "placement": placement,
                    "status": "queued",
                    "created_at": now,
                },
            )
            # Wakes the runners waiting in this process; other replicas see it on their next poll.
            self.live.append(tx, QUEUE_TOPIC, "job", {"id": job_id})
        return job_id

    async def wait(self, job_id: int) -> dict:
        """Until the job ends (done, failed, expired); the sweep ends the ones nobody finishes."""
        topic = job_topic(job_id)
        while True:
            job = await asyncio.to_thread(self.repo.job, job_id)
            if job is None:
                raise NotFound("job_not_found")
            if job["status"] not in ("queued", "running"):
                return job
            if await asyncio.to_thread(self._overdue, job):
                continue
            await self.live.wait(topic, 1.0)

    def _overdue(self, job: dict) -> bool:
        now = self.clock()
        if job["status"] == "queued" and now - job["created_at"] > rules.QUEUE_SECONDS:
            self._end(job["id"], "expired", {"error": "sem_capacidade"})
            return True
        if job["status"] == "running" and job["lease_until"] and now > job["lease_until"]:
            self._end(
                job["id"], "failed", {"error": "runner_sumiu", "where": rules.where(job["runner_kind"])}
            )
            return True
        return False

    def _end(self, job_id: int, status: str, result: dict):
        with self.uow.begin() as tx:
            if self.repo.finish(tx, job_id, None, status, result, self.clock()):
                self.live.append(tx, job_topic(job_id), "done", {"status": status})

    def sweep(self) -> int:
        """On the platform's tick: jobs nobody took, and runners that vanished mid-job."""
        now, ended = self.clock(), 0
        for job in self.repo.stale(now, now - rules.QUEUE_SECONDS):
            ended += int(self._overdue(job))
        with self.uow.begin() as tx:
            self.repo.prune_files(tx, now - rules.FILE_DAYS * 86400)
        return ended
