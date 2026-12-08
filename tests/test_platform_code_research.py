"""docs/task-workspaces.md, rollout 1: a card turn reads the item's repositories before it writes.

The generator runs the read tools in a bounded loop (each call a visible step), and the notes and
results reach the writing call as data. Repositories open on first use and all close at the end; one
that cannot open answers with an error instead of failing the turn. Without a cluster runner, reads go
through the GitHub API, pinned to one commit."""

import asyncio
import json

import pytest

from kubbiai.platform.automation.application.generator import FOUND, RESEARCH_CALLS, Generator
from kubbiai.platform.automation.application.ports import Completion
from kubbiai.platform.automation.application.repositories import RepositoryTools
from kubbiai.platform.automation.application.stream import RunStream
from kubbiai.platform.automation.domain import implementation as coding
from kubbiai.platform.automation.domain.drafts import DATA_NOTICE, CardBrief
from kubbiai.platform.integrations.application.repository_code import RepositoryCode
from kubbiai.platform.shared.domain.errors import NotFound


def call(call_id, name, **args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class FakeModel:
    synthetic, configured = False, True

    def __init__(self, completions, text="Login lives in src/login.py."):
        self.completions, self.text = list(completions), text
        self.chats, self.streams = [], []

    async def chat(self, messages, *, model=None, tools=None, max_tokens=4096):
        self.chats.append({"messages": json.loads(json.dumps(messages)), "tools": tools})
        return self.completions.pop(0)

    async def stream(self, messages, *, model=None, max_tokens=4096):
        self.streams.append(messages)
        yield ("text", self.text)
        yield ("usage", (10, 5))


class Live:
    def __init__(self):
        self.events = []

    def publish_many(self, topic, events):
        self.events.extend(events)


class Session:
    write = False

    def __init__(self, repo, access):
        self.repo, self.access = repo, access

    async def call(self, name, args):
        self.access.calls.append((self.repo, name, args))
        if name == "search_code":
            return {"ok": True, "matches": [{"path": "src/login.py", "line": 12, "text": "def login(user):"}]}
        return {"ok": True, "content": "def login(user):\n    return check(user)\n", "total_lines": 2}

    async def close(self):
        self.access.closed.append(self.repo)


class Access:
    def __init__(self):
        self.opened, self.closed, self.calls = [], [], []

    async def open(self, subject, repo, *, write, team_id=None, card_id=None, ref=None):
        self.opened.append((subject, repo, write, card_id))
        if repo == "acme/legacy":
            raise NotFound("repository_not_managed")
        return Session(repo, self)


def brief(**changes):
    values = {
        "key": "SEC-7",
        "title": "Lock accounts after failed logins",
        "requirement": "Lock an account after 5 failed logins.",
        "product": None,
        "team": {"id": 3, "name": "DevSec"},
        "repos": ["acme/api", "acme/legacy"],
        "messages": [{"author": "ana", "text": "Where is the login checked today?"}],
    }
    return CardBrief(**{**values, **changes})


def run(coroutine):
    return asyncio.run(coroutine)


def test_a_turn_reads_the_code_before_it_answers():
    model = FakeModel(
        [
            Completion(
                "",
                [
                    call("c1", "search_code", pattern="def login"),
                    call("c2", "read_file", path="src/login.py"),
                    call("c3", "read_file", repo="acme/legacy", path="README.md"),
                    call("c4", "run_command", command="rm -rf /"),
                ],
                100,
                20,
            ),
            Completion("login() in src/login.py calls check(); no lockout yet.", [], 200, 30),
        ]
    )
    live, access = Live(), Access()
    stream = RunStream(live, "card:1", 9, lambda _id: None)
    tools = RepositoryTools(access, "ana", ["acme/api", "acme/legacy"], team_id=3, card_id=1)

    async def turn():
        try:
            return await Generator(model, {}, None, None).converse(brief(), stream, tools)
        finally:
            await tools.close()

    draft = run(turn())
    # The research call offers only read tools, with the repository to pick.
    offered = model.chats[0]["tools"]
    assert {t["function"]["name"] for t in offered} == {"read_file", "find_files", "search_code"}
    assert offered[0]["function"]["parameters"]["properties"]["repo"]["enum"] == ["acme/api", "acme/legacy"]
    assert "look at the code of acme/api, acme/legacy" in model.chats[0]["messages"][-1]["content"]
    # Tool results go back to the model as data.
    answers = [m for m in model.chats[1]["messages"] if m["role"] == "tool"]
    assert [a["tool_call_id"] for a in answers] == ["c1", "c2", "c3", "c4"]
    assert all(a["content"].startswith(DATA_NOTICE) for a in answers)
    assert "repository_not_managed" in answers[2]["content"]
    assert "unknown_tool_or_invalid_arguments" in answers[3]["content"]
    # The writing call gets the notes and what was read, marked as data.
    final = model.streams[0][-1]["content"]
    assert FOUND in final and DATA_NOTICE in final
    assert "no lockout yet" in final and "src/login.py:12: def login(user):" in final
    assert "return check(user)" in final
    assert draft.note == "Login lives in src/login.py."
    # Each call is a step the people see, worded by tool and target; the failed one says why.
    started = [e for kind, e in live.events if kind == "step.started"]
    assert [(s["name"], s["tool"], s["target"], s["repo"]) for s in started] == [
        ("code", "search_code", "def login", "acme/api"),
        ("code", "read_file", "src/login.py", "acme/api"),
        ("code", "read_file", "README.md", "acme/legacy"),
    ]
    finished = [e for kind, e in live.events if kind == "step.finished"]
    assert finished[2]["status"] == "error" and finished[2]["detail"] == "repository_not_managed"
    # One session per repository, opened once, read-only, and closed at the end.
    assert access.opened == [("ana", "acme/api", False, 1), ("ana", "acme/legacy", False, 1)]
    assert access.closed == ["acme/api"]
    assert not any(name == "run_command" for _repo, name, _args in access.calls)


def test_a_turn_that_needs_no_code_writes_at_once():
    model = FakeModel([Completion("none", [], 50, 2)], text="Done.")
    access = Access()
    tools = RepositoryTools(access, "ana", ["acme/api"])
    run(
        Generator(model, {}, None, None).converse(
            brief(repos=["acme/api"]), RunStream(Live(), "t", 1, lambda _: None), tools
        )
    )
    assert FOUND not in model.streams[0][-1]["content"]
    # A single repository needs no `repo` parameter, and nothing was opened.
    assert "repo" not in model.chats[0]["tools"][0]["function"]["parameters"]["properties"]
    assert access.opened == []


def test_the_research_stops_at_its_call_limit():
    many = [call(f"c{i}", "find_files", pattern="**/*.py") for i in range(RESEARCH_CALLS + 2)]
    model = FakeModel([Completion("", many, 10, 10)])
    access = Access()
    tools = RepositoryTools(access, "ana", ["acme/api"])
    run(
        Generator(model, {}, None, None).converse(
            brief(repos=["acme/api"]), RunStream(Live(), "t", 1, lambda _: None), tools
        )
    )
    assert len(access.calls) == RESEARCH_CALLS
    assert len(model.chats) == 1  # no further round after the limit


class FakeGitHub:
    configured = True

    def __init__(self):
        self.files = {
            "src/login.py": "def login(user):\n    return check(user)\n",
            "src/util.py": "x = 1\n",
            "node_modules/x/index.js": "y\n",
            "big.bin": "a\x00b",
        }
        self.searches = []

    async def branch_head(self, installation_id, repo, branch):
        return "a" * 40 if branch == "main" else "b" * 40

    async def tree(self, installation_id, repo, sha):
        return [{"path": p, "type": "blob", "size": len(c)} for p, c in self.files.items()]

    async def file(self, installation_id, repo, path, ref):
        return self.files[path]

    async def search_code(self, installation_id, repo, term):
        self.searches.append(term)
        return [
            {
                "path": "src/login.py",
                "text_matches": [{"fragment": "def login(user):\n    return check(user)"}],
            },
            {"path": "docs/login.md", "text_matches": [{"fragment": "login flow"}]},
        ]


class Repos:
    def managed(self, name):
        return {"installation_id": 5, "default_branch": "main"} if name == "acme/api" else None


def test_reads_through_the_github_api_without_a_workspace():
    github = FakeGitHub()
    code = RepositoryCode(github, Repos())

    async def scenario():
        with pytest.raises(NotFound):
            await code.open("acme/other")
        session = await code.open("acme/api")
        assert session.sha == "a" * 40 and session.write is False
        read = await session.call("read_file", {"path": "./src/login.py", "offset": 2})
        assert read == {
            "ok": True,
            "content": "    return check(user)\n",
            "total_lines": 2,
            "truncated": False,
        }
        assert (await session.call("read_file", {"path": "../etc/passwd"}))["error"] == "invalid_path"
        assert (await session.call("read_file", {"path": "missing.py"}))["error"] == "not_found"
        assert (await session.call("read_file", {"path": "big.bin"}))["error"] == "binary_file"
        found = await session.call("find_files", {"pattern": "**/*.py"})
        assert found["paths"] == ["src/login.py", "src/util.py"]
        assert (await session.call("find_files", {"pattern": "**/*.js"}))["paths"] == []
        # Code search takes the pattern's longest literal run; filters apply on our side.
        hits = await session.call("search_code", {"pattern": r"def\s+login\(", "path": "src"})
        assert github.searches == ["login"]
        assert hits["matches"] == [{"path": "src/login.py", "line": None, "text": "def login(user):"}]
        assert (await session.call("run_command", {"command": "id"}))["error"] == "tool_not_allowed"
        # Another branch pins its own commit and cannot use code search (default branch only).
        branch = await code.open("acme/api", ref="kubbi/SEC-7")
        assert branch.sha == "b" * 40
        assert (await branch.call("search_code", {"pattern": "login"}))[
            "error"
        ] == "search_default_branch_only"
        snapshot = await code.snapshot("acme/api", None, lambda p: p.endswith(".py"))
        assert snapshot["files"] == {p: github.files[p] for p in ("src/login.py", "src/util.py")}
        assert "big.bin" in snapshot["paths"]

    run(scenario())


def test_the_search_term_and_glob_rules():
    from kubbiai.platform.integrations.domain import repository_code as rules

    assert rules.search_term(r"^\s*def handle_(\w+)") == "def handle_"
    assert rules.search_term(".*") is None
    assert rules.glob_regex("src/**/test_*.py").match("src/a/b/test_x.py")
    assert rules.glob_regex("src/**/test_*.py").match("src/test_x.py")
    assert not rules.glob_regex("*.py").match("src/x.py")
    assert rules.clean_path("a/../../b") is None


class CodeSession:
    write = True

    def __init__(self):
        self.calls, self.fixed = [], False

    async def call(self, name, args):
        self.calls.append((name, args))
        if name == "edit_file":
            self.fixed = True
            return {"ok": True, "replacements": 1}
        if name == "run_command":
            passed = self.fixed or args["command"] != "make test"
            return {
                "ok": True,
                "exit_code": 0 if passed else 2,
                "stdout": "",
                "stderr": "" if passed else "FAIL lockout",
            }
        return {"ok": True, "bytes": 10}

    async def close(self):
        pass


class CodeAccess:
    def __init__(self, session):
        self.session = session

    async def open(self, subject, repo, *, write, team_id=None, card_id=None, ref=None):
        return self.session


def test_the_agent_codes_and_fixes_what_the_checks_catch():
    session = CodeSession()
    model = FakeModel(
        [
            Completion("", [call("w1", "write_file", path="src/lockout.py", content="LIMIT = 5\n")], 10, 10),
            Completion("Added src/lockout.py.", [], 10, 10),
            # The platform's check failed: the agent edits and answers again.
            Completion(
                "", [call("e1", "edit_file", path="src/lockout.py", old="5", new="5  # CA-01")], 10, 10
            ),
            Completion("Added src/lockout.py; make test passes.", [], 10, 10),
        ]
    )
    live = Live()
    tools = RepositoryTools(CodeAccess(session), "ana", ["acme/api"], write=True)
    env = {
        "tools": {"python": {"version": "3.14"}},
        "checks": [{"name": "unit", "run": "make test"}],
        "hints": [],
    }
    draft, results = run(
        Generator(model, {"implementacao": "Implement."}, None, None).implement(
            brief(repos=["acme/api"], repo="acme/api", previous_plan="## Tasks\n1. Lock (CA-01)"),
            RunStream(live, "t", 1, lambda _: None),
            tools,
            env,
        )
    )
    assert draft.note == "Added src/lockout.py; make test passes."
    assert [r["passed"] for r in results] == [True]
    assert [name for name, _ in session.calls] == ["write_file", "run_command", "edit_file", "run_command"]
    # Every code tool was offered; the environment and the checks were told to the agent as data.
    assert {t["function"]["name"] for t in model.chats[0]["tools"]} >= {
        "run_command",
        "write_file",
        "edit_file",
    }
    first = model.chats[0]["messages"][1]["content"]
    assert DATA_NOTICE in first and "python 3.14" in first and "`make test`" in first
    retry = model.chats[2]["messages"][-1]["content"]
    assert "some failed" in retry and "FAIL lockout" in retry
    checks = [e for kind, e in live.events if kind == "step.finished" and e["name"] == "check"]
    assert [c["status"] for c in checks] == ["error", "ok"]


class SlowChecks(CodeSession):
    """The repository's test suite cannot finish in the workspace (a hung browser, a timeout)."""

    async def call(self, name, args):
        if name == "run_command":
            self.calls.append((name, args))
            return {"ok": True, "exit_code": 124, "timed_out": True, "stdout": "", "stderr": ""}
        return await super().call(name, args)


def test_a_check_that_does_not_finish_sends_no_fix_round():
    session = SlowChecks()
    model = FakeModel(
        [
            Completion("", [call("w1", "write_file", path="README.md", content="# Docker\n")], 10, 10),
            Completion("Added the Docker section.", [], 10, 10),
        ]
    )
    tools = RepositoryTools(CodeAccess(session), "ana", ["acme/api"], write=True)
    env = {"checks": [{"name": "unit", "run": "npm test"}], "hints": []}
    draft, results = run(
        Generator(model, {"implementacao": "Implement."}, None, None).implement(
            brief(repos=["acme/api"], repo="acme/api", previous_plan="## Tasks\n1. Docs (CA-01)"),
            RunStream(Live(), "t", 1, lambda _: None),
            tools,
            env,
        )
    )
    # One check run, no "fix the code" round: the agent's two answers were all it was asked.
    assert [name for name, _ in session.calls] == ["write_file", "run_command"]
    assert len(model.chats) == 2 and results[0]["unfinished"] is True
    body = coding.pull_request_body(None, 1, "ana", draft.note, results)
    assert "did not finish (exit 124)" in body


def test_a_review_reaches_the_coding_agent_as_data():
    model = FakeModel([Completion("Added the test.", [], 5, 5)])
    tools = RepositoryTools(CodeAccess(CodeSession()), "ana", ["acme/api"], write=True)
    draft, results = run(
        Generator(model, {"implementacao": "Implement."}, None, None).implement(
            brief(repos=["acme/api"], repo="acme/api"),
            RunStream(Live(), "t", 1, lambda _: None),
            tools,
            {},
            review="bob: Add a test for the lockout.",
        )
    )
    asked = model.chats[0]["messages"][1]["content"]
    assert "requested changes" in asked and DATA_NOTICE in asked
    assert "<review>\nbob: Add a test for the lockout.\n</review>" in asked
    assert draft.note == "Added the test." and results == []
