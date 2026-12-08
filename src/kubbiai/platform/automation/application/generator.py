"""Turns a run's brief into a draft: spec, plan, or an operational answer with read-only tools.

Card turns first read the item's repositories (docs/task-workspaces.md): a bounded research loop with
the read tools, whose notes and results reach the turn that writes as data, never as instructions."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable

from kubbiai.platform.automation.application.ports import Model
from kubbiai.platform.automation.application.repositories import RepositoryTools
from kubbiai.platform.automation.application.stream import RunStream
from kubbiai.platform.automation.domain import code_tools
from kubbiai.platform.automation.domain import implementation as coding
from kubbiai.platform.automation.domain.conversation import (
    PROTOCOL,
    REPLY_ONLY,
    ReplySplitter,
    history_messages,
    pending_prompt,
    synthetic_reply,
)
from kubbiai.platform.automation.domain.drafts import (
    DATA_NOTICE,
    OUTPUT_CHARS,
    CardBrief,
    Draft,
    assess,
    card_prompt,
    estimate_tokens,
    operation_report,
    strip_fences,
    synthetic_plan,
    synthetic_spec,
    system_message,
)
from kubbiai.platform.automation.domain.heartbeat import already_notified

TOOL_ROUNDS = 4
TOOL_CALLS = 8
# The research before a card turn writes: model rounds and tool calls at most.
RESEARCH_ROUNDS = 10
RESEARCH_CALLS = 30
RESEARCH = (
    "Before you answer, look at the code of {repos} with the tools. Find what this item touches: the "
    "files and functions to change, how they work today, their tests, and the commands that build and "
    "test them. Read only what you need; prefer search_code and find_files to reading whole trees. When "
    "you know enough, stop calling tools and write short notes for yourself: paths, what you learned, "
    "and what is still unknown. If the message needs no code, call no tools and write: none."
)
FOUND = "# What you found in the code"
# The output budget of each agent call. Reasoning models (GLM, OpenAI's o-series, DeepSeek, Qwen)
# count their thinking in it, and with a repository's findings in the prompt the thinking alone can
# pass a few thousand tokens; the gateway lowers it to the model's own maximum output.
TURN_TOKENS = 16_384
ToolCaller = Callable[[dict, dict], Awaitable[dict]]


DOCUMENT_SKILL = {"spec": "refinamento", "plan": "execucao"}
DOCUMENT_NAME = {"spec": "spec", "plan": "plan"}


class Generator:
    def __init__(self, model: Model, skills: dict[str, str], spec_errors, plan_errors, *, pace: float = 0.0):
        self.model, self.skills = model, skills
        self.spec_errors, self.plan_errors = spec_errors, plan_errors
        # Seconds between the demo model's words, so its replies stream like a real model's.
        self.pace = pace

    # Conversation turns (ADR 0008) -------------------------------------------------------

    async def converse(
        self, brief: CardBrief, stream: RunStream, code: RepositoryTools | None = None
    ) -> Draft:
        """One turn of the item's conversation, streamed: the note to the people and, when the turn
        writes it, the whole document; one rewrite when the document fails its validation. With the
        item's repositories, the turn reads their code first."""
        kind = brief.document_kind
        first = kind is not None and not (brief.previous_spec if kind == "spec" else brief.previous_plan)
        if self.model.synthetic:
            if code is not None and code.repos:
                await self._demo_research(code, stream)
            return await self._replay(brief, stream, first)
        messages = self._turn_messages(brief)
        draft, notes = Draft(""), []
        if code is not None and code.repos:
            found = await self._research(messages, brief, code, stream, draft)
            if found:
                messages[-1] = {
                    "role": "user",
                    "content": f"{messages[-1]['content']}\n\n{FOUND}\n\n{DATA_NOTICE}\n\n{found}",
                }
        for attempt in range(2):
            splitter = ReplySplitter(implicit_document=first)
            reply = await self._stream(messages, brief.model, splitter, stream, draft)
            notes.append(splitter.note_text)
            if kind is None:
                break
            if splitter.seen_document:
                draft.text = strip_fences(splitter.document_text)
                errors = await self._validate(kind, draft.text, stream)
                problem = "Document failed validation: " + ", ".join(errors[:20]) + "."
            else:
                # An answer without the document is fine in a revision; the first version must come.
                errors = [] if not first else ["no_document"]
                problem = "The response did not include the document."
            if not errors or attempt:
                break
            await stream.reset_document()
            messages += [
                {"role": "assistant", "content": reply},
                {
                    "role": "user",
                    "content": problem
                    + " Rewrite the complete document between <documento> and </documento>, fixing those "
                    "issues, and summarize what you fixed in one sentence.",
                },
            ]
        draft.note = "\n\n".join(note for note in notes if note)
        return draft

    async def _research(
        self, messages: list[dict], brief: CardBrief, code: RepositoryTools, stream: RunStream, draft: Draft
    ) -> str:
        """The read tools in a bounded loop; returns the notes and results for the writing call."""
        ask = RESEARCH.format(repos=", ".join(code.repos))
        conversation = [*messages[:-1], {"role": "user", "content": f"{messages[-1]['content']}\n\n{ask}"}]
        tools = code.definitions(write=False)
        entries: list[str] = []
        notes, calls = "", 0
        for _ in range(RESEARCH_ROUNDS):
            await stream.check()
            completion = await self.model.chat(
                conversation, model=brief.model, tools=tools, max_tokens=TURN_TOKENS
            )
            draft.tokens_in += completion.tokens_in
            draft.tokens_out += completion.tokens_out
            notes = completion.content or ""
            if not completion.tool_calls:
                break
            conversation.append(
                {"role": "assistant", "content": completion.content, "tool_calls": completion.tool_calls}
            )
            for call in completion.tool_calls:
                calls += 1
                if calls > RESEARCH_CALLS:
                    text = "error: tool_call_limit"
                else:
                    text, entry = await self.code_call(call, code, stream, code_tools.READ_NAMES)
                    if entry:
                        entries.append(entry)
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": f"{DATA_NOTICE}\n\n{text}",
                    }
                )
            if calls >= RESEARCH_CALLS:
                notes = ""
                break
        if notes.strip().lower().rstrip(".") == "none" and not entries:
            return ""
        return code_tools.findings(notes, entries)

    # The approved plan's code (docs/task-workspaces.md) ----------------------------------------

    async def implement(
        self, brief: CardBrief, stream: RunStream, code: RepositoryTools, env: dict, review: str | None = None
    ) -> tuple[Draft, list[dict]]:
        """The agent writes the code in its workspace, then the platform runs the checks; failed
        checks go back to the agent at most FIX_ROUNDS times. Returns the summary and the results."""
        checks = coding.checks_to_run(env)
        if self.model.synthetic:
            return await self._demo_implementation(brief, stream, code, checks)
        system = system_message(self.skills["implementacao"], brief.instructions)["content"]
        ask = f"Implement the approved plan in {brief.repo}."
        if review:
            ask = (
                f"Your draft pull request in {brief.repo} is checked out. A reviewer requested changes; "
                f"address them within the approved plan.\n\n{DATA_NOTICE}\n\n<review>\n{review}\n</review>"
            )
        note = coding.environment_note(env, checks)
        system += "\n\n# Item\n\n" + card_prompt(brief)
        if brief.memory:
            system += "\n\n" + brief.memory
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": ask + (f"\n\n{DATA_NOTICE}\n\n{note}" if note else "")},
        ]
        draft, budget = Draft(""), {"calls": 0}
        summary = await self._agent(messages, brief.model, code, stream, draft, budget)
        results: list[dict] = []
        for attempt in range(coding.FIX_ROUNDS + 1):
            results = await self._checks(code, checks, stream)
            draft.check_rounds.append(
                [{k: r[k] for k in ("name", "passed", "unfinished", "exit_code", "seconds")} for r in results]
            )
            failed = [r for r in results if not r["passed"]]
            # Checks that did not finish are the environment's: no fix round chases them (the PR
            # says they did not finish).
            if not failed or all(r["unfinished"] for r in failed) or attempt == coding.FIX_ROUNDS:
                break
            messages.append(
                {
                    "role": "user",
                    "content": "The platform ran the checks and some failed. Fix the code, run them "
                    f"again yourself, and write your summary again.\n\n{DATA_NOTICE}\n\n"
                    + coding.failures(results),
                }
            )
            summary = await self._agent(messages, brief.model, code, stream, draft, budget) or summary
        draft.note = summary.strip()[:OUTPUT_CHARS]
        return draft, results

    async def _demo_implementation(
        self, brief, stream, code: RepositoryTools, checks
    ) -> tuple[Draft, list[dict]]:
        """The demo model writes a notes file from the plan's tasks and runs the checks like a real one."""
        path, content = coding.demo_change(brief.key, brief.previous_plan)
        call = {
            "id": "demo-write",
            "function": {"name": "write_file", "arguments": json.dumps({"path": path, "content": content})},
        }
        await self.code_call(call, code, stream, code_tools.NAMES)
        results = await self._checks(code, checks, stream)
        note = f"Wrote {path} with the plan's tasks (demo model; no code was generated)."
        return Draft("", estimate_tokens(content), estimate_tokens(note), note=note), results

    async def _agent(self, messages, model, code: RepositoryTools, stream, draft: Draft, budget: dict) -> str:
        """The tool loop with every code tool, bounded; returns the agent's last words."""
        tools, content = code.definitions(write=True), ""
        for _ in range(coding.ROUNDS):
            await stream.check()
            coding.compact(messages)
            completion = await self.model.chat(messages, model=model, tools=tools, max_tokens=TURN_TOKENS)
            draft.tokens_in += completion.tokens_in
            draft.tokens_out += completion.tokens_out
            content = completion.content or ""
            if not completion.tool_calls:
                messages.append({"role": "assistant", "content": content})
                return content
            messages.append({"role": "assistant", "content": content, "tool_calls": completion.tool_calls})
            for call in completion.tool_calls:
                budget["calls"] += 1
                if budget["calls"] > coding.CALLS:
                    text = "error: tool_call_limit; stop and write your summary"
                else:
                    text, _entry = await self.code_call(call, code, stream, code_tools.NAMES)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": f"{DATA_NOTICE}\n\n{text}",
                    }
                )
            if budget["calls"] > coding.CALLS:
                break
        # Out of rounds or calls: one last answer without tools, for the summary.
        messages.append({"role": "user", "content": "Stop here and write your summary for the team."})
        completion = await self.model.chat(messages, model=model, max_tokens=TURN_TOKENS)
        draft.tokens_in += completion.tokens_in
        draft.tokens_out += completion.tokens_out
        messages.append({"role": "assistant", "content": completion.content or ""})
        return completion.content or content

    async def _checks(self, code: RepositoryTools, checks: list[dict], stream: RunStream) -> list[dict]:
        results = []
        for check in checks:
            name = str(check.get("name") or check["run"])[:80]
            async with stream.step("check", name, tool="run_command", target=check["run"][:200]) as step:
                args = {"command": check["run"], "timeout": coding.CHECK_SECONDS}
                if check.get("dir"):
                    args["cwd"] = check["dir"]
                started = time.monotonic()
                result = await code.call("run_command", args)
                seconds = round(time.monotonic() - started)
                passed = bool(result.get("ok", True)) and result.get("exit_code") == 0
                if not passed:
                    step["outcome"] = "error"
                    step["detail"] = str(result.get("error") or f"exit {result.get('exit_code')}")
            output = "\n".join(part for part in (result.get("stdout"), result.get("stderr")) if part)
            results.append(
                {
                    "name": name,
                    "run": check["run"],
                    "passed": passed,
                    "unfinished": not passed and coding.unfinished(result),
                    "exit_code": result.get("exit_code"),
                    "seconds": seconds,
                    "output": output[-coding.CHECK_OUTPUT :],
                }
            )
        return results

    async def _demo_research(self, code: RepositoryTools, stream: RunStream):
        """The demo model looks at the code like a real one would (the same tools and steps): it
        lists the files and reads the project's README or manifest. Nothing when it cannot open."""
        repo = code.repos[0]
        if await code.session(repo) is None:
            return
        listed, _ = await self.code_call(
            {
                "id": "demo-find",
                "function": {"name": "find_files", "arguments": json.dumps({"pattern": "**/*"})},
            },
            code,
            stream,
            code_tools.READ_NAMES,
        )
        present = set(listed.splitlines())
        wanted = [
            p for p in ("README.md", "AGENTS.md", "package.json", "go.mod", "pyproject.toml") if p in present
        ]
        for path in wanted[:2]:
            call = {
                "id": f"demo-read-{path}",
                "function": {"name": "read_file", "arguments": json.dumps({"path": path})},
            }
            await self.code_call(call, code, stream, code_tools.READ_NAMES)

    async def code_call(
        self, call: dict, code: RepositoryTools, stream: RunStream, allowed
    ) -> tuple[str, str | None]:
        """One code tool call shown as a step: the text for the model and, when it ran, an entry for
        the findings."""
        function = call.get("function") or {}
        name = function.get("name")
        args = code_tools.parse_arguments(function.get("arguments"))
        if name not in allowed or args is None:
            return "error: unknown_tool_or_invalid_arguments", None
        shown = code_tools.label(name, args)
        async with stream.step(
            "code",
            shown,
            tool=name,
            target=code_tools.target(name, args),
            repo=args.get("repo") or code.repos[0],
        ) as step:
            result = await code.call(name, args)
            if not result.get("ok", True) or result.get("error"):
                step["outcome"], step["detail"] = "error", str(result.get("error") or "failed")[:200]
            elif name == "run_command" and result.get("exit_code"):
                step["outcome"], step["detail"] = "error", f"exit {result['exit_code']}"
        text = code_tools.render(name, args, result)
        return text, f"## {shown}\n{text}"

    def _turn_messages(self, brief: CardBrief) -> list[dict]:
        skill = DOCUMENT_SKILL.get(brief.document_kind)
        if skill:
            system = system_message(self.skills[skill], brief.instructions)["content"] + "\n\n" + PROTOCOL
        else:
            system = system_message(REPLY_ONLY, brief.instructions)["content"]
        system += "\n\n# Item\n\n" + card_prompt(brief)
        if brief.memory:
            system += "\n\n" + brief.memory
        current = brief.previous_spec if brief.document_kind == "spec" else brief.previous_plan
        messages = [
            {"role": "system", "content": system},
            *history_messages(brief.history),
            {"role": "user", "content": pending_prompt(brief.messages, brief.document_kind, bool(current))},
        ]
        merged: list[dict] = []
        for message in messages:
            if merged and merged[-1]["role"] == message["role"] == "user":
                merged[-1] = {"role": "user", "content": merged[-1]["content"] + "\n\n" + message["content"]}
            else:
                merged.append(message)
        return merged

    async def _stream(self, messages, model, splitter: ReplySplitter, stream: RunStream, draft: Draft) -> str:
        raw: list[str] = []
        size = 0
        async for kind, value in self.model.stream(messages, model=model, max_tokens=TURN_TOKENS):
            if kind == "usage":
                draft.tokens_in += value[0]
                draft.tokens_out += value[1]
                continue
            size += len(value)
            if size > OUTPUT_CHARS * 2:
                continue  # beyond any document we keep; the usage still arrives at the end
            raw.append(value)
            for piece, text in splitter.feed(value):
                await stream.piece(piece, text)
        for piece, text in splitter.finish():
            await stream.piece(piece, text)
        await stream.flush()
        return "".join(raw)

    async def _validate(self, kind: str, document: str, stream: RunStream) -> list[str]:
        async with stream.step(
            "validation", "Plan validation" if kind == "plan" else "Spec validation"
        ) as step:
            errors = (self.spec_errors if kind == "spec" else self.plan_errors)(document)
            if errors:
                step["outcome"] = "error"
                step["detail"] = ", ".join(errors[:5])
            else:
                step["detail"] = "Sections and acceptance criteria verified."
        return errors

    async def _replay(self, brief: CardBrief, stream: RunStream, first: bool) -> Draft:
        """The demo model: a deterministic reply, streamed word by word through the same parser."""
        reply = synthetic_reply(brief)
        splitter = ReplySplitter(implicit_document=first)
        for word in re.findall(r"\S+\s*|\s+", reply):
            for piece, text in splitter.feed(word):
                await stream.piece(piece, text)
            if self.pace:
                await asyncio.sleep(self.pace)
        for piece, text in splitter.finish():
            await stream.piece(piece, text)
        await stream.flush()
        draft = Draft(
            "", estimate_tokens(card_prompt(brief)), estimate_tokens(reply), note=splitter.note_text
        )
        if brief.document_kind and splitter.seen_document:
            draft.text = splitter.document_text
            await self._validate(brief.document_kind, draft.text, stream)
        return draft

    async def _document(self, skill: str, brief: CardBrief, validate: Callable[[str], list[str]]) -> Draft:
        messages = [
            system_message(self.skills[skill], brief.instructions),
            {"role": "user", "content": card_prompt(brief)},
        ]
        result = Draft("")
        for attempt in range(2):
            completion = await self.model.chat(messages, model=brief.model)
            result.tokens_in += completion.tokens_in
            result.tokens_out += completion.tokens_out
            result.text = strip_fences(completion.content)
            errors = validate(result.text)
            if not errors or attempt:
                break
            # One repair round with the validator's findings, then the gate decides.
            messages += [
                {"role": "assistant", "content": completion.content},
                {
                    "role": "user",
                    "content": "Document failed validation: "
                    + ", ".join(errors[:20])
                    + ". Rewrite the complete document fixing those issues.",
                },
            ]
        return result

    async def refine(self, brief: CardBrief) -> Draft:
        if self.model.synthetic:
            text = synthetic_spec(brief)
            return Draft(text, estimate_tokens(card_prompt(brief)), estimate_tokens(text))
        return await self._document("refinamento", brief, self.spec_errors)

    async def plan(self, brief: CardBrief) -> Draft:
        if self.model.synthetic:
            text = synthetic_plan(brief)
            return Draft(text, estimate_tokens(card_prompt(brief)), estimate_tokens(text))
        return await self._document("execucao", brief, self.plan_errors)

    async def operate(
        self, agent: dict, prompt: str, bindings: list[dict], call_tool: ToolCaller, memory: str = ""
    ) -> Draft:
        if self.model.synthetic:
            results = [
                (b["connector_name"], b["operation_id"], await call_tool(b, {}))
                for b in bindings
                if not b["required_params"]
            ]
            status, lines, flagged = assess(results)
            text = operation_report(agent["name"], status, lines, flagged)
            if already_notified(prompt, text):
                text = text.replace(f"STATUS: {status}", f"STATUS: {status} repetido", 1)
            return Draft(text, estimate_tokens(prompt), estimate_tokens(text))
        by_name = {b["name"]: b for b in bindings}
        system = system_message(self.skills["operacao"], agent.get("instructions") or "")
        if memory:
            system = {**system, "content": system["content"] + "\n\n" + memory}
        messages = [system, {"role": "user", "content": prompt}]
        result, calls = Draft(""), 0
        for _ in range(TOOL_ROUNDS):
            completion = await self.model.chat(
                messages, model=agent.get("model"), tools=[b["definition"] for b in bindings] or None
            )
            result.tokens_in += completion.tokens_in
            result.tokens_out += completion.tokens_out
            result.text = completion.content
            if not completion.tool_calls or calls >= TOOL_CALLS:
                break
            messages.append(
                {"role": "assistant", "content": completion.content, "tool_calls": completion.tool_calls}
            )
            for call in completion.tool_calls:
                calls += 1
                function = call.get("function") or {}
                binding = by_name.get(function.get("name"))
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except ValueError:
                    arguments = None
                if binding is None or not isinstance(arguments, dict) or calls > TOOL_CALLS:
                    outcome = {"error": "unknown_tool_or_invalid_arguments"}
                else:
                    outcome = await call_tool(binding, arguments)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps({"aviso": DATA_NOTICE, **outcome}, ensure_ascii=False)[:8000],
                    }
                )
        else:
            completion = await self.model.chat(messages, model=agent.get("model"))
            result.tokens_in += completion.tokens_in
            result.tokens_out += completion.tokens_out
            result.text = completion.content
        result.text = result.text.strip()[:OUTPUT_CHARS]
        return result
