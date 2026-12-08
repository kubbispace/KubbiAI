"""Asynchronous AI runs: one task per run, bounded by a global and a per-team semaphore.

Database work goes to worker threads; the model and connector calls use pooled async clients, so
a run never blocks the event loop. The outcome of a card run is published as `run.finished` in
the same transaction that records it; the work context reacts to it. A run cancelled at shutdown
is recorded as interrupted; one lost with its process is failed by the stale-run sweep.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time

from kubbiai.errors import reason
from kubbiai.platform.automation.application.generator import Generator
from kubbiai.platform.automation.application.ports import (
    RUN_MODEL,
    BudgetExceeded,
    Cards,
    CodeAccess,
    Memberships,
    ModelError,
    Models,
    Publisher,
    RunFailed,
    Tools,
)
from kubbiai.platform.automation.application.repositories import RepositoryTools
from kubbiai.platform.automation.application.stream import RunStream, Stopped
from kubbiai.platform.automation.domain import implementation as coding
from kubbiai.platform.automation.domain import lessons
from kubbiai.platform.automation.domain.budget import ALIVE_SECONDS, exceeded, month_start
from kubbiai.platform.automation.domain.drafts import CardBrief, Draft
from kubbiai.platform.automation.domain.heartbeat import NOTICE_CHARS, notice, read, remembered, title
from kubbiai.platform.shared.application.ports import Live, Outbox, UnitOfWork, card_topic
from kubbiai.platform.shared.application.viewer import background
from kubbiai.platform.shared.domain.errors import DomainError
from kubbiai.platform.shared.domain.events import MEMORY_LEARN, RUN_FINISHED, DomainEvent, notification
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger("kubbiai.platform")
# Card runs are turns of the item's conversation (ADR 0008); "reply" answers without a document.
TURNS = ("refinement", "execution", "reply")
# The AI writing an approved plan's code (docs/task-workspaces.md): a turn without a document.
IMPLEMENTATION = "implementation"


class Runner:
    def __init__(self, uow: UnitOfWork, repo, outbox: Outbox, generator: Generator, concurrency: int):
        self.uow, self.repo, self.outbox, self.generator = uow, repo, outbox, generator
        self.concurrency = concurrency
        self.slots = asyncio.Semaphore(concurrency)
        self.team_slots: dict[int | None, asyncio.Semaphore] = {}
        self.tasks: set[asyncio.Task] = set()
        self.cards: Cards | None = None
        self.tools: Tools | None = None
        self.memberships: Memberships | None = None
        self.models: Models | None = None  # integrations: resolution and measured usage
        self.live: Live | None = None  # the items' live feed (ADR 0008)
        self.code: CodeAccess | None = None  # the item's repositories (docs/task-workspaces.md)
        self.publisher: Publisher | None = None  # the item's branch and draft pull request
        # docs/memory.md: `context(subject, team_ids, product_id=, repo=, run_id=)` → the memories and
        # repository instructions a turn starts with; `learning` publishes what an item turn may teach.
        self.memory = None
        self.learning = False
        self.lessons: dict[int, dict] = {}
        self.running: dict[int, asyncio.Task] = {}
        self.streams: dict[int, RunStream] = {}
        self.stopping: set[int] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.closing = False

    def start(self):
        # Fresh primitives per lifespan: an app restarted in another event loop starts clean.
        self.slots = asyncio.Semaphore(self.concurrency)
        self.team_slots = {}
        self.loop, self.closing = asyncio.get_running_loop(), False

    def launch(self, run_ids):
        for run_id in run_ids:
            task = asyncio.create_task(self._run(run_id), context=background())
            self.tasks.add(task)
            self.running[run_id] = task

            def done(finished, run_id=run_id):
                self.tasks.discard(finished)
                if self.running.get(run_id) is finished:
                    del self.running[run_id]
                self.stopping.discard(run_id)

            task.add_done_callback(done)

    async def wait(self):
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)

    async def stop(self):
        self.closing = True
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*list(self.tasks), return_exceptions=True)

    def cancel_local(self, run_id: int):
        """Thread-safe: a person stopped this turn; when it runs in this process it stops now (another
        replica's runner sees the stop recorded on the run within a second)."""
        task, loop = self.running.get(run_id), self.loop
        if task is None or loop is None or loop.is_closed():
            return

        def cancel():
            self.stopping.add(run_id)
            task.cancel()

        loop.call_soon_threadsafe(cancel)

    def _team_slot(self, team_id):
        # Half of the global capacity per team, so one busy team leaves room for the others.
        if team_id not in self.team_slots:
            self.team_slots[team_id] = asyncio.Semaphore(max(1, math.ceil(self.concurrency / 2)))
        return self.team_slots[team_id]

    def _agent(self, run) -> dict | None:
        agent = self.repo.agent(run["agent_id"]) if run["agent_id"] else None
        if agent and exceeded(
            agent["monthly_budget_cents"], self.repo.month_cost(agent["id"], month_start())
        ):
            raise BudgetExceeded()
        return agent

    async def _run(self, run_id: int):
        run = await asyncio.to_thread(self.repo.run, run_id)
        if run is None:
            return
        agent = await asyncio.to_thread(self.repo.agent, run["agent_id"]) if run["agent_id"] else None
        async with self.slots, self._team_slot(agent["team_id"] if agent else None):
            if not await asyncio.to_thread(self.repo.start_run, run_id):
                return
            run = await asyncio.to_thread(self.repo.run, run_id)
            beat = asyncio.create_task(self._alive(run_id), context=background())
            try:
                draft = await self._execute(run)
            except Stopped:
                await asyncio.to_thread(self.finish, run, "cancelled", self._partial(run_id), "stopped")
            except asyncio.CancelledError:
                if self.closing or run_id not in self.stopping:
                    await asyncio.to_thread(self.finish, run, "failed", self._partial(run_id), "interrupted")
                    raise
                # A person's stop: the turn ends here with what it had written; the task goes on.
                asyncio.current_task().uncancel()
                await asyncio.to_thread(self.finish, run, "cancelled", self._partial(run_id), "stopped")
            except ModelError as error:
                await asyncio.to_thread(self.finish, run, "failed", self._partial(run_id), error.code)
            except Exception as error:  # noqa: BLE001 - one run failing must not stop the others
                log.error("platform_run_failed run=%s kind=%s reason=%s", run_id, run["kind"], reason(error))
                await asyncio.to_thread(self.finish, run, "failed", self._partial(run_id), "internal_error")
            else:
                errors = self._output_errors(run, draft)
                if errors:
                    await asyncio.to_thread(self.finish, run, "failed", draft, errors[0])
                else:
                    await asyncio.to_thread(self.finish, run, "succeeded", draft)
            finally:
                beat.cancel()
                self.streams.pop(run_id, None)

    async def _alive(self, run_id: int):
        """Tells the stale-run sweep this process still runs the turn."""
        while True:
            await asyncio.sleep(ALIVE_SECONDS)
            try:
                await asyncio.to_thread(self.repo.alive, run_id, time.time())
            except Exception as error:  # noqa: BLE001 - a missed beat is retried next minute
                log.warning("platform_run_alive_failed run=%s reason=%s", run_id, reason(error))

    def _partial(self, run_id: int) -> Draft:
        """What a turn had written when it stopped or failed (kept in the conversation, never applied)."""
        stream = self.streams.get(run_id)
        if stream is None:
            return Draft("")
        return Draft(stream.document_text, note=stream.note_text)

    def _output_errors(self, run: dict, draft: Draft) -> list[str]:
        if not run["card_id"]:
            return []
        if run["kind"] in ("reply", IMPLEMENTATION):
            return []
        if not draft.text:
            # A revision may answer without rewriting the document; the first version must come.
            return [] if self.cards.has_document(run["card_id"], run["kind"]) else ["no_document"]
        return self.cards.output_errors(run["kind"], draft.text)

    def _model_context(self, run: dict) -> dict | None:
        """Resolution at the start of the run (choice → preference → team → organization), recorded
        on the run; card work is engineering, operation agents with connectors are SOC."""
        if self.models is None:
            return None
        agent = self.repo.agent(run["agent_id"]) if run["agent_id"] else None
        team_id = (
            agent["team_id"] if agent else (self.cards.team_of(run["card_id"]) if run["card_id"] else None)
        )
        area = "engineering" if run["kind"] in (*TURNS, IMPLEMENTATION) else "soc"
        # The model asked for the run (heartbeat, triage) or else the agent's.
        source = run if run.get("model") else agent if agent and agent.get("model") else None
        choice = None
        if source is not None:
            choice = {"model": source["model"]}
            if source.get("provider_id"):
                choice["provider_id"] = source["provider_id"]
        try:
            resolved = self.models.resolve(
                run["requested_by"], area, team_id=team_id, choice=choice, protocol="openai"
            )
        except DomainError as error:
            raise ModelError(error.code) from None
        with self.uow.begin() as tx:
            self.repo.set_model(
                tx, run["id"], resolved["provider_id"], resolved["model"], resolved["catalog_version"]
            )
        return {
            "subject": run["requested_by"],
            "team_id": team_id,
            "area": area,
            "run_ref": f"run:{run['id']}",
            "resolved": resolved,
        }

    async def _execute(self, run: dict) -> Draft:
        if run["card_id"] is not None and self.live is not None:
            self.streams[run["id"]] = RunStream(
                self.live, card_topic(run["card_id"]), run["id"], self.repo.cancel_of
            )
        context = await asyncio.to_thread(self._model_context, run)
        token = RUN_MODEL.set(context)
        try:
            draft = await self._work(run, context)
        finally:
            RUN_MODEL.reset(token)
        if context is not None:
            # The proxy measured every call of the run: tokens and cost are exact.
            used = await asyncio.to_thread(self.models.run_usage, context["run_ref"])
            if used["calls"]:
                draft.tokens_in, draft.tokens_out = used["input_tokens"], used["output_tokens"]
                # Without a catalog price the estimate per token stays.
                draft.measured_cents = round(used["cost_usd"] * 100, 4) if used["cost_usd"] else None
        return draft

    def _remembered(self, run: dict, brief: CardBrief) -> str:
        """The memories in the item's reach (its team and product, who asked, the organization) and
        the instruction files of its repository; what a later proposal may learn from is kept."""
        team_id = (brief.team or {}).get("id")
        self.lessons[run["id"]] = {
            "kind": run["kind"],
            "key": brief.key,
            "title": brief.title,
            "repo": brief.repo,
            "team_id": team_id,
            "product_id": (brief.product or {}).get("id"),
            "messages": [m for m in brief.messages if (m.get("text") or "").strip()],
            "review": coding.review(run["input"]) if run["kind"] == IMPLEMENTATION else None,
        }
        if self.memory is None:
            return ""
        try:
            return self.memory.context(
                run["requested_by"],
                [team_id] if team_id else [],
                product_id=(brief.product or {}).get("id"),
                repo=brief.repo or (brief.repos[0] if len(brief.repos) == 1 else None),
                run_id=run["id"],
            )
        except Exception as error:  # noqa: BLE001 - a turn without memories is better than none
            log.warning("platform_memory_context_failed run=%s reason=%s", run["id"], reason(error))
            return ""

    def _learn(self, tx, run: dict, status: str, draft: Draft, error: str | None):
        """docs/memory.md: an item turn with something to learn goes to the memory proposals."""
        material = self.lessons.pop(run["id"], None)
        if not self.learning or material is None or status == "cancelled":
            return
        if not lessons.signal(material, draft.check_rounds):
            return
        self.outbox.publish(
            tx,
            DomainEvent(
                MEMORY_LEARN,
                {
                    "subject": run["requested_by"],
                    "team_id": material["team_id"],
                    "product_id": material["product_id"],
                    "area": "engineering",
                    # The model the turn ran on (recorded at its start) also writes its proposals.
                    "model_choice": {"provider_id": run["provider_id"], "model": run["model"]}
                    if run.get("provider_id") and run.get("model")
                    else None,
                    "source": {"kind": "run", "id": run["id"], "ref": material["key"]},
                    "turn": lessons.digest(material, status, error, draft.note, draft.check_rounds),
                },
            ),
        )

    async def _work(self, run: dict, context: dict | None = None) -> Draft:
        if run["kind"] == IMPLEMENTATION:
            return await self._implement(run, context)
        if run["kind"] in TURNS:
            agent = await asyncio.to_thread(self._agent, run)
            data = await asyncio.to_thread(
                self.cards.brief, run["card_id"], run["kind"], run["input"], run["id"]
            )
            brief = CardBrief(
                **data,
                instructions=agent["instructions"] if agent else "",
                model=agent["model"] if agent else None,
            )
            brief.memory = await asyncio.to_thread(self._remembered, run, brief)
            stream = self.streams.get(run["id"]) or RunStream(_Silent(), "", run["id"], lambda _id: None)
            resolved = (context or {}).get("resolved") or {}
            await stream.event(
                "turn.started",
                {
                    "kind": run["kind"],
                    "document": brief.document_kind,
                    "model": resolved.get("model") or brief.model,
                    "provider_id": resolved.get("provider_id"),
                    "requested_by": run["requested_by"],
                },
            )
            code = (
                RepositoryTools(
                    self.code,
                    run["requested_by"],
                    brief.repos,
                    team_id=(brief.team or {}).get("id"),
                    card_id=run["card_id"],
                )
                if self.code is not None and brief.repos
                else None
            )
            try:
                return await self.generator.converse(brief, stream, code)
            finally:
                if code is not None:
                    await code.close()
        agent, prompt, bindings, team_ids = await asyncio.to_thread(self._operation, run)

        async def call_tool(binding, arguments):
            return await self.tools.call(run, team_ids, binding, arguments)

        memory = ""
        if self.memory is not None:
            # An operation agent reads its team's memories (and the requester's own).
            memory = await asyncio.to_thread(
                self.memory.context, run["requested_by"], [agent["team_id"]], run_id=run["id"]
            )
        return await self.generator.operate(agent, prompt, bindings, call_tool, memory)

    def _operation(self, run: dict):
        agent = self.repo.agent(run["agent_id"])
        if agent is None or not agent["enabled"]:
            raise ModelError("agent_disabled")
        self._agent(run)
        # The run acts with the credentials of who asked for it, never with the agent creator's.
        team_ids = self.memberships.team_ids(run["requested_by"])
        if agent["team_id"] not in team_ids:
            raise ModelError("requester_not_in_team")
        prompt = run["input"]
        if run["heartbeat_id"] is not None:
            # ADR 0017: the instruction plus the notice still open, so the agent reports only news.
            heartbeat = self.repo.heartbeat(run["heartbeat_id"])
            prompt = remembered(
                heartbeat["prompt"],
                heartbeat["notified_status"],
                iso(heartbeat["notified_at"]),
                heartbeat["notified_text"],
            )
        return agent, prompt, self.tools.bindings(agent, run["requested_by"], team_ids), team_ids

    def finish(self, run: dict, status: str, draft: Draft, error: str | None = None):
        stream = self.streams.get(run["id"])
        steps = stream.finished_steps if stream is not None else None
        with self.uow.begin() as tx:
            if not self.repo.finish_run(
                tx,
                run["id"],
                status,
                output=draft.text,
                tokens_in=draft.tokens_in,
                tokens_out=draft.tokens_out,
                cost=draft.measured_cents if draft.measured_cents is not None else draft.cost_cents,
                error=error[:300] if error else None,
                note=draft.note,
                steps=steps,
            ):
                self.lessons.pop(run["id"], None)
                return
            if run["card_id"] is not None:
                current = self.repo.run(run["id"]) or run
                self.publish_end(tx, current, status, error, draft)
                self._learn(tx, current, status, draft, error)
                return
            if run["heartbeat_id"] is not None:
                self._heartbeat_notice(tx, run["heartbeat_id"], status, draft.text)

    def _heartbeat_notice(self, tx, heartbeat_id: int, status: str, text: str):
        """ADR 0017: the creator hears when a problem starts, changes or ends; the same open
        problem is repeated only after the heartbeat's repeat interval."""
        outcome, repeated = read(text) if status == "succeeded" else ("error", False)
        self.repo.heartbeat_result(tx, heartbeat_id, outcome)
        heartbeat = self.repo.heartbeat(heartbeat_id, tx)
        if heartbeat is None:
            return
        last, now = heartbeat["notified_status"], time.time()
        kind = notice(last, heartbeat["notified_at"], outcome, repeated, now, heartbeat["repeat_minutes"])
        if kind is None:
            return
        self.repo.heartbeat_notified(tx, heartbeat_id, outcome, now, text[:NOTICE_CHARS])
        heading = title(heartbeat["name"], kind, outcome, last)
        self.outbox.publish(tx, notification([heartbeat["created_by"]], heading, text[:1000]))

    async def _implement(self, run: dict, context: dict | None) -> Draft:
        """docs/task-workspaces.md: the approved plan's code, written in a code workspace, checked, and
        published to the item's `kubbi/` branch as a draft pull request. The approval of the plan
        version this run was started for authorizes the push; a newer plan stops it."""
        agent = await asyncio.to_thread(self._agent, run)
        data = await asyncio.to_thread(self.cards.brief, run["card_id"], run["kind"], run["input"], run["id"])
        brief = CardBrief(
            **data,
            instructions=agent["instructions"] if agent else "",
            model=agent["model"] if agent else None,
        )
        brief.memory = await asyncio.to_thread(self._remembered, run, brief)
        stream = self.streams.get(run["id"]) or RunStream(_Silent(), "", run["id"], lambda _id: None)
        resolved = (context or {}).get("resolved") or {}
        await stream.event(
            "turn.started",
            {
                "kind": run["kind"],
                "document": None,
                "model": resolved.get("model") or brief.model,
                "provider_id": resolved.get("provider_id"),
                "requested_by": run["requested_by"],
            },
        )
        version = coding.plan_version(run["input"])
        approval = await asyncio.to_thread(self.cards.plan_approval, run["card_id"])
        if approval is None or approval["version"] != version:
            raise RunFailed("plan_not_approved")
        if not brief.repo:
            raise RunFailed("no_repository")
        if self.code is None or self.publisher is None:
            raise RunFailed("code_agent_unavailable")
        branch = coding.branch_for(brief.key)
        target = await self._publishing(self.publisher.prepare_branch(brief.repo, branch))
        code = RepositoryTools(
            self.code,
            run["requested_by"],
            [brief.repo],
            write=True,
            team_id=(brief.team or {}).get("id"),
            card_id=run["card_id"],
            refs={brief.repo: target["ref"]},
        )
        try:
            async with stream.step("workspace", "Preparing the workspace", target=brief.repo) as step:
                session = await code.session(brief.repo)
                if session is None:
                    step["outcome"], step["detail"] = "error", code.failures.get(brief.repo, "unavailable")
            if session is None:
                raise RunFailed(code.failures.get(brief.repo, "repository_unavailable"))
            env = await code.environment(brief.repo)
            draft, results = await self.generator.implement(
                brief, stream, code, env, review=coding.review(run["input"])
            )
            changes = await code.changes(brief.repo)
            if not changes.get("ok", True):
                raise RunFailed(str(changes.get("error") or "changes_unavailable")[:80])
            files = changes.get("files") or []
            if not files:
                draft.note = (draft.note + "\n\nNo files changed; nothing was published.").strip()
                return draft
            # The plan may have changed while the agent worked: only the approved version is pushed.
            current = await asyncio.to_thread(self.cards.plan_approval, run["card_id"])
            if current != approval:
                raise RunFailed("plan_changed")
            async with stream.step("publish", "Publishing", target=branch) as step:
                published = await self._publishing(
                    self.publisher.publish_code(
                        card_id=run["card_id"],
                        run_id=run["id"],
                        repo=brief.repo,
                        branch=branch,
                        base=target["base"],
                        parent=changes["head"],
                        files=files,
                        message=coding.commit_message(
                            brief.key, brief.title, version, approval["approved_by"]
                        ),
                        title=f"feat({brief.key}): {brief.title}"[:250],
                        body=coding.pull_request_body(
                            brief.spec, version, approval["approved_by"], draft.note, results
                        ),
                        approval=approval,
                    ),
                    step,
                )
                # The note links the pull request; the step only names it.
                step["detail"] = f"PR #{published['number']}" if published.get("number") else ""
            draft.note = (draft.note + f"\n\nDraft pull request: {published.get('pr_url')}").strip()
            return draft
        finally:
            await code.close()

    @staticmethod
    async def _publishing(call, step: dict | None = None):
        """The code host's refusals (branch moved, not managed, permissions) end the run with their code."""
        try:
            return await call
        except (RunFailed, asyncio.CancelledError):
            raise
        except Exception as error:  # noqa: BLE001 - the code host's failure is the run's reason
            code = getattr(error, "code", None) or "publish_failed"
            if step is not None:
                step["outcome"], step["detail"] = "error", str(code)
            raise RunFailed(str(code)[:80]) from None

    def publish_end(self, tx, run: dict, status: str, error: str | None, draft: Draft | None = None):
        """The turn's end, in the transaction that records it: on the item's live feed and to the work
        context, which applies the document and hands the queued messages to the next turn."""
        draft = draft or Draft("")
        error = error[:300] if error else None
        if self.live is not None:
            self.live.append(
                tx,
                card_topic(run["card_id"]),
                "turn.finished",
                {
                    "run_id": run["id"],
                    "status": status,
                    "error": error,
                    "note": draft.note,
                    "has_document": bool(draft.text),
                    "cancel": run.get("cancel"),
                },
            )
        self.outbox.publish(
            tx,
            DomainEvent(
                RUN_FINISHED,
                {
                    "run_id": run["id"],
                    "kind": run["kind"],
                    "card_id": run["card_id"],
                    "agent_id": run["agent_id"],
                    "status": status,
                    "output": draft.text,
                    "note": draft.note,
                    "error": error,
                    "card_stage": run.get("card_stage"),
                    "cancel": run.get("cancel"),
                    "requested_by": run.get("requested_by"),
                },
            ),
        )


class _Silent:
    """A live feed that keeps nothing (a card run without the feed wired, e.g. in unit tests)."""

    def publish_many(self, topic, events):
        return 0
