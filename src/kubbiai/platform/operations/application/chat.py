"""The platform's Chat (ADR 0015): one conversation per session, for everyone.

The AI's turn runs here, in the background: model rounds through the model gateway (ADR 0006, the
SOC area's policy, a ticket per call, usage measured as `chat:<id>`) and tool calls through the tool
gateway (ADR 0010) as the person, with their teams and never with admin rights — so what the AI can
reach is what the person reaches. A change (a write action) only becomes a request waiting for a
person's approval. The screen follows the turn on the live feed (`chat:<id>`), with the same events
the investigation runtime sent (`status`, `tool_start`, `tool_end`, `text_replace`, `snapshot`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from kubbiai.platform.operations.domain import chat as rules
from kubbiai.platform.operations.domain import code as code_rules
from kubbiai.platform.operations.domain.security_surface import frame_untrusted_output
from kubbiai.platform.shared.domain.errors import Conflict, DomainError, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger(__name__)


def topic(session_id: str) -> str:
    return f"chat:{session_id}"


def placement_of(session: dict | None) -> str:
    """Where this conversation's code runs; a place no longer offered reads as automatic."""
    stored = (session or {}).get("code_placement")
    return stored if stored in code_rules.PLACEMENTS else "auto"


class Chat:
    def __init__(
        self,
        uow,
        repo,
        live,
        *,
        tools=None,
        models=None,
        knowledge=None,
        skills=None,
        teams_of=None,
        code=None,
        memory=None,
        clock=time.time,
    ):
        """Ports wired by the composition root:
        - `tools.bindings(subject, team_ids)` and `tools.call(run, team_ids, binding, arguments)`;
        - `models.resolve(subject, area, choice=, protocol=)` and
          `await models.complete(context, messages, tools=)`;
        - `await knowledge(subject, team_ids, query)` → the Biblioteca's hits;
        - `skills.index_for(subject, team_ids)` and `skills.read(subject, team_ids, skill_id)` (ADR 0018);
        - `teams_of(subject)` → the person's team ids;
        - `code`: the code runners (ADR 0016) — `available`, `submit`, `wait`;
        - `memory` (docs/memory.md): `context(subject, team_ids)` → the person's memories for the
          prompt, `remember(subject, arguments)` → the saved memory, `teams(team_ids)` → their names,
          and `learn(subject, team_ids, session_id, transcript, model_choice)` (None: nothing is
          learned from conversations).
        """
        self.uow, self.repo, self.live, self.clock = uow, repo, live, clock
        self.tools, self.models, self.knowledge, self.skills, self.teams_of = (
            tools,
            models,
            knowledge,
            skills,
            teams_of,
        )
        self.code = code
        self.memory = memory
        # Turns running in this process (interrupt cancels them at once; others see `cancel`).
        self.tasks: dict[str, asyncio.Task] = {}

    # Views ----------------------------------------------------------------------------------

    @staticmethod
    def view(session: dict) -> dict:
        return {
            "id": session["id"],
            "title": session["title"],
            "status": session["status"],
            "created_at": iso(session["created_at"]),
            "updated_at": iso(session["updated_at"]),
            "platform_model": session["model"],
            "code_placement": placement_of(session),
        }

    def _own(self, actor, session_id) -> dict:
        session = self.repo.session(str(session_id or ""))
        if session is None or session["subject"] != actor.subject:
            raise NotFound("chat_not_found")
        if rules.stuck(session, self.clock()) and session["id"] not in self.tasks:
            self._lost(session["id"])
            session = self.repo.session(session["id"])
        return session

    def _transcript(self, session_id: str) -> tuple[list[dict], list[dict]]:
        messages = [
            {"id": str(m["id"]), "role": m["role"], "text": m["text"]} for m in self.repo.messages(session_id)
        ]
        steps = [
            {
                "id": s["call_id"],
                "name": s["name"],
                "tool": s["tool"],
                "args": s["args"],
                "status": s["status"],
                "output": s["output"],
                "files": s.get("files") or [],
                "approval_id": s.get("approval_id"),
                "duration_ms": s["duration_ms"],
                "anchor": s["anchor"],
                "started_at": iso(s["started_at"]),
            }
            for s in self.repo.steps(session_id)
        ]
        return messages, steps

    # Sessions -------------------------------------------------------------------------------

    def sessions(self, actor) -> dict:
        now = self.clock()
        rows = self.repo.sessions(actor.subject, rules.SESSIONS)
        for row in rows:
            if rules.stuck(row, now) and row["id"] not in self.tasks:
                self._lost(row["id"])
                row["status"] = "idle"
        return {"data": [self.view(r) for r in rows]}

    def create(self, actor) -> dict:
        now = self.clock()
        values = {
            "id": rules.new_id(),
            "subject": actor.subject,
            "title": "Nova conversa",
            "status": "idle",
            "model": None,
            "turn_started_at": None,
            "cancel": False,
            "created_at": now,
            "updated_at": now,
        }
        with self.uow.begin() as tx:
            self.repo.add(tx, values)
        return {"data": self.view(values)}

    def context(self, actor, session_id) -> dict:
        session = self._own(actor, session_id)
        messages, steps = self._transcript(session["id"])
        return {"data": {**self.view(session), "messages": messages, "steps": steps}}

    def snapshot(self, actor, session_id) -> tuple[dict, int]:
        """The SSE's first event and the feed sequence it covers (follow from there)."""
        session = self._own(actor, session_id)
        seq = self.live.last(topic(session["id"]))
        messages, steps = self._transcript(session["id"])
        return {"type": "snapshot", "messages": messages, "steps": steps, "status": session["status"]}, seq

    # A turn ---------------------------------------------------------------------------------

    async def prompt(self, actor, session_id, body: dict) -> dict:
        text = rules.check_text(body.get("text"))
        if text is None:
            raise Invalid("invalid_message")
        request_id = body.get("id")
        if request_id is not None and (not isinstance(request_id, str) or not 0 < len(request_id) <= 64):
            raise Invalid("invalid_request_id")
        placement = body.get("codigo_em")
        if placement is not None and placement not in code_rules.PLACEMENTS:
            raise Invalid("invalid_placement")
        choice = body.get("model_choice")
        if choice is not None and not (
            isinstance(choice, dict)
            and isinstance(choice.get("provider_id"), int)
            and isinstance(choice.get("model"), str)
            and 0 < len(choice["model"]) <= 160
        ):
            raise Invalid("invalid_model_choice")
        session = await asyncio.to_thread(self._own, actor, session_id)
        if request_id and await asyncio.to_thread(self.repo.by_request, session["id"], request_id):
            return {"data": {"accepted": True, "duplicate": True}}
        # The model is resolved now, so a refusal (policy, catalog) reaches the person as an answer.
        resolved = await asyncio.to_thread(
            self.models.resolve, actor.subject, rules.AREA, choice=choice, protocol="openai"
        )
        model = {
            "provider_id": resolved["provider_id"],
            "provider_name": resolved.get("provider_name"),
            "model": resolved["model"],
        }
        title = await asyncio.to_thread(self._start, session, text, request_id, model, placement)
        teams = list(await asyncio.to_thread(self.teams_of, actor.subject)) if self.teams_of else []
        task = asyncio.create_task(self._turn(session["id"], title, actor.subject, teams, resolved))
        self.tasks[session["id"]] = task
        task.add_done_callback(lambda _done, key=session["id"]: self.tasks.pop(key, None))
        return {"data": {"accepted": True}}

    def _start(self, session: dict, text: str, request_id: str | None, model: dict, placement=None) -> str:
        now = self.clock()
        changes = {"model": model, **({"code_placement": placement} if placement else {})}
        if session["title"] == "Nova conversa":
            changes["title"] = rules.title_of(text)
        with self.uow.begin() as tx:
            if not self.repo.start_turn(tx, session["id"], now, changes):
                raise Conflict("chat_busy")
            self.repo.add_message(
                tx,
                {
                    "session_id": session["id"],
                    "role": "user",
                    "text": text,
                    "request_id": request_id,
                    "created_at": now,
                },
            )
            self.live.append(tx, topic(session["id"]), "update", {"type": "status", "status": "running"})
        return changes.get("title", session["title"])

    def interrupt(self, actor, session_id) -> dict:
        session = self._own(actor, session_id)
        if session["status"] != "running":
            return {"data": {"status": session["status"]}}
        with self.uow.begin() as tx:
            self.repo.change(tx, session["id"], {"cancel": True})
        task = self.tasks.get(session["id"])
        if task is not None:
            task.cancel()
        return {"data": {"status": "stopping"}}

    async def _turn(self, session_id: str, title: str, subject: str, teams: list[int], resolved: dict):
        context = {
            "subject": subject,
            "team_id": None,
            "area": rules.AREA,
            "run_ref": f"chat:{session_id}",
            "resolved": resolved,
        }
        try:
            bindings = await asyncio.to_thread(self.tools.bindings, subject, teams) if self.tools else []
            if self.knowledge is not None:
                bindings = [*bindings, rules.KNOWLEDGE]
            skills_index = ""
            if self.skills is not None:
                skills_index, active_skills = await asyncio.to_thread(self.skills.index_for, subject, teams)
                if active_skills:
                    bindings = [*bindings, rules.SKILL_READ]
            if self.code is not None and await asyncio.to_thread(self.code.available, subject):
                bindings = [*bindings, code_rules.TOOL]
            remembered = ""
            if self.memory is not None:
                bindings = [*bindings, rules.REMEMBER]
                remembered = await asyncio.to_thread(self.memory.context, subject, teams)
            by_name = {b["name"]: b for b in bindings}
            definitions = [b["definition"] for b in bindings] or None
            settled = await asyncio.to_thread(self._settle, session_id, subject)
            stored = await asyncio.to_thread(self.repo.messages, session_id)
            anchor = len(stored)
            messages = [
                {"role": "system", "content": rules.system_prompt(skills_index, remembered)},
                *rules.history(stored),
            ]
            if settled and messages[-1]["role"] == "user":
                # The changes a person decided since the last turn: their results (approved) or why
                # they did not run, so the AI does not ask for them again.
                messages[-1] = {
                    **messages[-1],
                    "content": messages[-1]["content"] + "\n\n" + rules.decided_changes(settled),
                }
            # What the tools know of the caller: the person, and where a dashboard came from.
            run = {
                "id": None,
                "requested_by": subject,
                "card_id": None,
                "chat_id": session_id,
                "chat_title": title,
            }
            calls, text = 0, ""
            for _ in range(rules.TOOL_ROUNDS):
                await self._check_cancel(session_id)
                completion = await self.models.complete(context, messages, tools=definitions)
                text = completion["content"]
                tool_calls = completion["tool_calls"]
                if not tool_calls or calls >= rules.TOOL_CALLS:
                    break
                messages.append({"role": "assistant", "content": text or "", "tool_calls": tool_calls})
                attached_images: list[tuple[str, str]] = []
                for call in tool_calls:
                    calls += 1
                    result = await self._tool(session_id, run, teams, by_name, call, anchor, calls)
                    if result.get("image_data_url"):
                        attached_images.append(
                            (
                                str(result.get("image_label") or "Inspected video frame"),
                                result["image_data_url"],
                            )
                        )
                    fn_name = str((call.get("function") or {}).get("name") or "")[:64]
                    call_binding = by_name.get(fn_name) or {}
                    external_tool = bool(call_binding.get("gateway_action")) or not any(
                        call_binding.get(k)
                        for k in (
                            "knowledge",
                            "skill",
                            "memory",
                            "dashboard",
                            "code",
                            "meeting_action",
                            "security_action",
                        )
                    )
                    payload = {
                        k: v
                        for k, v in result.items()
                        if k not in ("display", "failed", "files", "image_data_url", "image_label")
                    }
                    if external_tool and isinstance(payload.get("response"), str):
                        payload["response"] = frame_untrusted_output(fn_name, payload["response"])
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": str(call.get("id") or ""),
                            "content": json.dumps(
                                {"notice": rules.DATA_NOTICE, **payload},
                                ensure_ascii=False,
                            )[: rules.TOOL_RESULT_CHARS],
                        }
                    )
                    await self._check_cancel(session_id)
                if attached_images:
                    parts: list[dict] = []
                    for label, url in attached_images[:4]:
                        parts.append({"type": "text", "text": f"Visual frame returned by tool: {label}."})
                        parts.append({"type": "image_url", "image_url": {"url": url}})
                    messages.append({"role": "user", "content": parts})
            else:
                # Every round asked for tools: one last call, without them, for the answer.
                completion = await self.models.complete(context, messages)
                text = completion["content"]
            await asyncio.to_thread(
                self._finish, session_id, "assistant", text.strip() or "No reply.", "idle"
            )
            await asyncio.to_thread(self._learn, session_id, subject, teams)
        except asyncio.CancelledError:
            await asyncio.shield(asyncio.to_thread(self._finish, session_id, "note", "Interrupted.", "idle"))
        except DomainError as error:
            await asyncio.to_thread(
                self._finish, session_id, "note", f"Could not reply ({error.code}).", "error"
            )
        except Exception:  # noqa: BLE001 - the person sees the turn end, the log keeps the cause
            log.exception("chat_turn_failed session=%s", session_id)
            await asyncio.to_thread(
                self._finish, session_id, "note", "Could not reply (internal error).", "error"
            )

    async def _check_cancel(self, session_id: str):
        if await asyncio.to_thread(self.repo.cancel_requested, session_id):
            raise asyncio.CancelledError

    async def _tool(self, session_id, run, teams, by_name, call, anchor, count) -> dict:
        function = call.get("function") or {}
        name = str(function.get("name") or "")[:64]
        call_id = str(call.get("id") or f"call_{count}")[:64]
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except ValueError:
            arguments = None
        binding = by_name.get(name)
        label = (binding or {}).get("label") or (binding or {}).get("connector_name") or name
        shown = rules.shown_args(arguments) if isinstance(arguments, dict) else {}
        if (binding or {}).get("code") and isinstance(arguments, dict):
            # The screen shows a code run as a terminal: the step is named after its language.
            language = arguments.get("linguagem")
            name = language if language in code_rules.LANGUAGES else "python"
            placement = await asyncio.to_thread(self._placement, session_id)
            label = f"{name.capitalize()} · {rules.PLACES[placement]}"
        step_id = await asyncio.to_thread(self._step_start, session_id, call_id, name, label, shown, anchor)
        started = time.monotonic()
        if binding is None or not isinstance(arguments, dict):
            outcome = {"error": "unknown_tool_or_invalid_arguments"}
        elif count > rules.TOOL_CALLS:
            outcome = {"error": "too_many_calls"}
        elif binding.get("knowledge"):
            outcome = await self._search(run["requested_by"], teams, arguments)
        elif binding.get("skill"):
            outcome = await self._read_skill(run["requested_by"], teams, arguments)
        elif binding.get("memory"):
            outcome = await asyncio.to_thread(self._remember, run["requested_by"], teams, arguments)
        elif binding.get("code"):
            outcome = await self._run_code(session_id, run["requested_by"], arguments)
        else:
            outcome = await self.tools.call(run, teams, binding, arguments)
        duration = round((time.monotonic() - started) * 1000)
        await asyncio.to_thread(self._step_end, session_id, step_id, call_id, name, outcome, duration)
        return outcome

    def _placement(self, session_id: str) -> str:
        return placement_of(self.repo.session(session_id))

    async def _run_code(self, session_id: str, subject: str, arguments: dict) -> dict:
        """ADR 0016: a job for a runner (cluster or the person's computer); the turn waits for it."""
        wanted = arguments.get("arquivos") or []
        if not isinstance(wanted, list) or not all(isinstance(w, str) for w in wanted):
            return {"error": "invalid_inputs"}
        inputs = await asyncio.to_thread(self._inputs, session_id, wanted[: code_rules.INPUTS])
        request = {
            "language": arguments.get("linguagem"),
            "code": arguments.get("codigo"),
            "inputs": inputs,
            "placement": await asyncio.to_thread(self._placement, session_id),
            "timeout": arguments.get("tempo_limite") or code_rules.DEFAULT_TIMEOUT,
        }
        try:
            job_id = await asyncio.to_thread(self.code.submit, subject, session_id, request)
            job = await self.code.wait(job_id)
        except DomainError as error:
            return {"error": error.code}
        result = job["result"] or {}
        if job["status"] == "expired":
            return {"error": "sem_capacidade", "display": "Nenhum lugar livre para rodar o código agora."}
        if result.get("error"):
            return {"error": result["error"], "display": f"[{result.get('where', '')}] {result['error']}"}
        answer = {
            "codigo_saida": result.get("exit_code"),
            "saida": result.get("stdout", "")[: rules.TOOL_RESULT_CHARS // 2],
            "erros": result.get("stderr", "")[: rules.TOOL_RESULT_CHARS // 4],
            "onde": result.get("where"),
            "tempo_esgotado": result.get("timed_out"),
            "truncado": result.get("truncated"),
            # What the code left in ./saida: the person sees and downloads them in the step.
            "arquivos_gerados": [
                {
                    "nome": f["name"],
                    "tamanho": f["size"],
                    "tipo": f["media_type"],
                    **({"inicio": f["preview"]} if f.get("preview") else {}),
                }
                for f in result.get("files") or []
            ],
        }
        display = result.get("stdout", "") + (("\n" + result["stderr"]) if result.get("stderr") else "")
        status = f"[{result.get('where')} · saída {result.get('exit_code')}]"
        outcome = {
            "response": json.dumps(answer, ensure_ascii=False),
            "display": f"{status}\n{display}".strip(),
            "files": [
                {k: f[k] for k in ("id", "name", "size", "media_type")} for f in result.get("files") or []
            ],
        }
        if result.get("exit_code") not in (0, None):
            outcome["failed"] = True
        return outcome

    def _inputs(self, session_id: str, wanted: list[str]) -> list[dict]:
        """Earlier results of this conversation, by call id, as ./dados/<id>.json."""
        steps = {s["call_id"]: s for s in self.repo.steps(session_id)}
        found = []
        for call_id in wanted:
            step = steps.get(call_id)
            if step is not None and step["data"]:
                content = step["data"][: code_rules.INPUT_BYTES]
                found.append({"name": code_rules.file_name(call_id), "content": content})
        return found

    async def _search(self, subject: str, teams: list[int], arguments: dict) -> dict:
        query = arguments.get("query") or arguments.get("consulta")
        if not isinstance(query, str) or not query.strip():
            return {"error": "query_required"}
        try:
            hits = await self.knowledge(subject, teams, query[:500])
        except DomainError as error:
            return {"error": error.code}
        found = [
            {
                "title": h["title"],
                "ref": h["ref"],
                "section": h.get("section_path"),
                "snippet": h.get("snippet"),
            }
            for h in hits
        ]
        return {"response": json.dumps(found, ensure_ascii=False)}

    def _remember(self, subject: str, teams: list[int], arguments: dict) -> dict:
        """docs/memory.md: the person's memory now, or a team/organization one sent for review."""
        values = {k: arguments.get(k) for k in ("text", "category", "scope")}
        if values["scope"] == "team":
            # The AI names the team; the person's own teams are the only ones it may pick.
            names = self.memory.teams(teams)
            wanted = str(arguments.get("team") or "").strip().casefold()
            chosen = [t for t, name in names.items() if name.casefold() == wanted]
            if not chosen and len(names) == 1:
                chosen = list(names)
            if len(chosen) != 1:
                return {"error": "team_required", "teams": sorted(names.values())}
            values["team_id"] = chosen[0]
        try:
            saved = self.memory.remember(subject, values)
        except DomainError as error:
            return {"error": error.code}
        if saved.get("duplicate"):
            state, shown = "already_remembered", "Already remembered; counted again."
        elif saved["status"] == "active":
            state, shown = "saved", "Saved to memory."
        else:
            state, shown = "under_review", "Sent for review."
        answer = {"state": state, "memory_id": saved["id"], "scope": saved["scope"]}
        return {"response": json.dumps(answer, ensure_ascii=False), "display": shown}

    def _learn(self, session_id: str, subject: str, teams: list[int]):
        """Every few messages from the person, the conversation goes to the memory proposals."""
        if self.memory is None or self.memory.learn is None:
            return
        session = self.repo.session(session_id)
        since = (session or {}).get("learned_through") or 0
        fresh = [m for m in self.repo.messages(session_id) if m["id"] > since]
        if sum(1 for m in fresh if m["role"] == "user") < rules.LEARN_EVERY:
            return
        used = (session or {}).get("model") or {}
        # The proposals come from the model this conversation used (the person chose and pays it).
        choice = (
            {"provider_id": used["provider_id"], "model": used["model"]} if used.get("provider_id") else None
        )
        try:
            self.memory.learn(subject, teams, session_id, rules.learning_transcript(fresh), choice)
        except Exception as error:  # noqa: BLE001 - the conversation goes on; it is tried again later
            log.warning("chat_learn_failed session=%s reason=%s", session_id, type(error).__name__)
            return
        with self.uow.begin() as tx:
            self.repo.change(tx, session_id, {"learned_through": fresh[-1]["id"]})

    async def _read_skill(self, subject: str, teams: list[int], arguments: dict) -> dict:
        skill_id = arguments.get("skill_id")
        if not isinstance(skill_id, int) or isinstance(skill_id, bool) or skill_id <= 0:
            return {"error": "invalid_skill_id"}
        found = await asyncio.to_thread(self.skills.read, subject, teams, skill_id)
        if found is None:
            return {"error": "skill_not_found"}
        return {"response": json.dumps(found, ensure_ascii=False)}

    def _step_start(self, session_id, call_id, name, label, shown, anchor) -> int:
        now = self.clock()
        with self.uow.begin() as tx:
            step_id = self.repo.add_step(
                tx,
                {
                    "session_id": session_id,
                    "call_id": call_id,
                    "name": name,
                    "tool": label[:200],
                    "args": shown,
                    "status": "running",
                    "anchor": anchor,
                    "started_at": now,
                },
            )
            self.repo.change(tx, session_id, {"updated_at": now})
            self.live.append(
                tx,
                topic(session_id),
                "update",
                {"type": "tool_start", "id": call_id, "name": name, "tool": label, "args": shown},
            )
        return step_id

    def _settle(self, session_id: str, subject: str) -> list[dict]:
        """Changes this conversation asked for that a person has decided since: each waiting step
        shows the outcome now, and the next turn gets it (the result used to stay in the tool's own
        history, and the AI asked for the same change again)."""
        decided = getattr(self.tools, "decided", None)
        if decided is None:
            return []
        settled = []
        for step in self.repo.steps(session_id):
            if step["status"] != "pending" or step.get("approval_id") is None:
                continue
            try:
                pending = json.loads(step.get("data") or step.get("output") or "")
            except ValueError:
                continue
            if not isinstance(pending, dict):
                continue
            outcome = decided(subject, pending)
            if outcome is None:
                continue
            output = rules.shown_output({"response": outcome["response"]})
            values = {
                "status": outcome["status"],
                "output": output,
                "data": outcome["response"][: code_rules.INPUT_BYTES],
            }
            with self.uow.begin() as tx:
                self.repo.finish_step(tx, step["id"], values)
                self.live.append(
                    tx,
                    topic(session_id),
                    "update",
                    {
                        "type": "tool_end",
                        "id": step["call_id"],
                        "name": step["name"],
                        "status": outcome["status"],
                        "duration_ms": step.get("duration_ms") or 0,
                        "output": output,
                    },
                )
            args = step.get("args") or {}
            settled.append({"tool": step["tool"], "args": args, "call_id": pending.get("call_id"), **outcome})
        return settled

    def _step_end(self, session_id, step_id, call_id, name, outcome, duration):
        status, output = rules.step_status(outcome), rules.shown_output(outcome)
        if outcome.get("failed"):
            status = "error"
        data = outcome.get("response")
        values = {"status": status, "output": output, "duration_ms": duration}
        if outcome.get("files"):
            values["files"] = outcome["files"]
        approval = rules.approval_of(outcome) if status == "pending" else None
        if approval is not None:
            values["approval_id"] = approval
        if isinstance(data, str):
            # The whole result, so later code may read it as ./dados/<call_id>.json.
            values["data"] = data[: code_rules.INPUT_BYTES]
        with self.uow.begin() as tx:
            self.repo.finish_step(tx, step_id, values)
            self.repo.change(tx, session_id, {"updated_at": self.clock()})
            self.live.append(
                tx,
                topic(session_id),
                "update",
                {
                    "type": "tool_end",
                    "id": call_id,
                    "name": name,
                    "status": status,
                    "duration_ms": duration,
                    "output": output,
                    **({"files": outcome["files"]} if outcome.get("files") else {}),
                    **({"approval_id": approval} if approval is not None else {}),
                },
            )

    def _finish(self, session_id: str, role: str, text: str, status: str):
        now = self.clock()
        with self.uow.begin() as tx:
            self.repo.close_running_steps(tx, session_id)
            self.repo.add_message(
                tx,
                {"session_id": session_id, "role": role, "text": text, "request_id": None, "created_at": now},
            )
            self.repo.change(tx, session_id, {"status": status, "cancel": False, "updated_at": now})
            if role == "assistant":
                self.live.append(tx, topic(session_id), "update", {"type": "text_replace", "text": text})
            self.live.append(tx, topic(session_id), "update", {"type": "status", "status": status})

    def _lost(self, session_id: str):
        """A turn nobody runs anymore (a restart in the middle): back to idle, with a note."""
        self._finish(
            session_id, "note", "A resposta se perdeu (a plataforma reiniciou). Envie de novo.", "idle"
        )

    def recover(self) -> int:
        """On the platform's tick: running turns that stopped touching their session."""
        now, fixed = self.clock(), 0
        for session in self.repo.running():
            if rules.stuck(session, now) and session["id"] not in self.tasks:
                self._lost(session["id"])
                fixed += 1
        return fixed
