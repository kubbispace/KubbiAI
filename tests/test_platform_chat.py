"""ADR 0015 — the Chat: everyone talks to the AI, and the AI reaches exactly the tools the person
reaches through the tool gateway (their teams, never admin rights); a change only becomes a request
waiting for a person's approval."""

import json
import time

import httpx
import pytest

from kubbiai.platform.operations.application.chat import topic
from kubbiai.platform.shared.domain.actor import Actor
from tests.platform_fixtures import ADMIN, OTHER, THIRD, completion, organization, platform  # noqa: F401
from tests.test_platform_alert_sources import tools

S = "/integrations/alert-sources"
C = "/chat/sessions"
ELK = {
    "kind": "elk",
    "config": {
        "base_url": "http://127.0.0.1:8092/elastic",
        "space": "default",
        "kibana_url": "http://127.0.0.1:8092/kibana",
    },
    "secrets": {"api_key": "chave-elk"},
}
PANOS = {
    "kind": "panos",
    "config": {
        "base_url": "http://127.0.0.1:8092/panos",
        "vsys": "vsys1",
        "rest_version": "v11.0",
        "admin": "soc-api",
    },
    "secrets": {"api_key": "demo-panos-sintetica"},
}


@pytest.fixture
def env(platform):  # noqa: F811
    platform.platform.alert_runtime.http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=tools(time.time))
    )
    platform.secops = organization(platform)["secops"]["id"]
    return platform


def connect(env, body, **extra) -> dict:
    created = env.post(ADMIN, S, {**body, "team_id": env.secops, **extra})
    assert created.status_code == 201, created.text
    return created.json()


def ask(env, who, text, session=None, request_id=None):
    session = session or env.post(who, C).json()["data"]["id"]
    sent = env.post(
        who, f"{C}/{session}/prompt", {"text": text, **({"id": request_id} if request_id else {})}
    )
    env.settle()
    return session, sent


def context(env, who, session) -> dict:
    found = env.get(who, f"{C}/{session}/context")
    assert found.status_code == 200, found.text
    return found.json()["data"]


def offered(request: dict) -> set[str]:
    return {t["function"]["name"] for t in request.get("tools") or []}


def tool_call(name: str, arguments: dict, call_id="c1") -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def test_everyone_chats_and_sees_only_their_own(env):
    env.model_replies.append(completion("Olá! Como posso ajudar?"))
    session, sent = ask(env, THIRD, "Oi, tudo bem?\nSegunda linha", request_id="r-1")
    assert sent.status_code == 202, sent.text
    data = context(env, THIRD, session)
    assert data["title"] == "Oi, tudo bem?" and data["status"] == "idle"
    assert [(m["role"], m["text"]) for m in data["messages"]] == [
        ("user", "Oi, tudo bem?\nSegunda linha"),
        ("assistant", "Olá! Como posso ajudar?"),
    ]
    assert data["platform_model"]["model"] == "kubbiai/demo"
    # The same prompt sent twice (a retry) is taken once.
    again = env.post(THIRD, f"{C}/{session}/prompt", {"text": "Oi, tudo bem?", "id": "r-1"})
    assert again.json()["data"]["duplicate"] is True
    assert len(context(env, THIRD, session)["messages"]) == 2
    # Nobody else sees it, not even in their list.
    assert env.get(OTHER, f"{C}/{session}/context").status_code == 404
    assert session not in [s["id"] for s in env.get(OTHER, C).json()["data"]]
    assert [s["id"] for s in env.get(THIRD, C).json()["data"]] == [session]
    # Empty or too long: refused before any turn.
    empty = env.post(THIRD, f"{C}/{session}/prompt", {"text": "  "})
    assert empty.status_code == 422 and empty.json()["detail"] == "invalid_message"
    assert env.post(THIRD, f"{C}/{session}/prompt", {"text": "x" * 8001}).status_code == 422
    # The model of the SOC area's policy: the system prompt goes first, then the conversation.
    first = env.model_requests[0]
    assert first["messages"][0]["role"] == "system" and first["messages"][-1]["role"] == "user"


def test_the_ai_reaches_the_persons_tools_and_nothing_more(env):
    elk = connect(env, ELK)
    name = f"elk_search_{elk['id']}"
    now = time.time()
    params = {"index": "logs-*", "start": now - 3600, "end": now - 60, "size": 3}
    env.model_replies += [
        completion(tool_calls=[tool_call(name, params)]),
        completion("Encontrei eventos no ELK do SOC."),
    ]
    session, _ = ask(env, OTHER, "Tem login suspeito na última hora?")
    first, second = env.model_requests[-2:]
    # The person's team connection, the Knowledge Library and the dashboard; called as the person.
    assert {name, "knowledge_search", "dashboard"} <= offered(first)
    tool_message = second["messages"][-1]
    assert tool_message["role"] == "tool" and json.loads(tool_message["content"])["notice"]
    data = context(env, OTHER, session)
    (step,) = data["steps"]
    assert (step["name"], step["status"], step["anchor"]) == (name, "ok", 1)
    assert step["tool"].startswith("Search") and step["args"]["index"] == "logs-*"
    assert data["messages"][-1] == {
        "id": data["messages"][-1]["id"],
        "role": "assistant",
        "text": "Encontrei eventos no ELK do SOC.",
    }
    # The screen followed it live: running, the step, the answer, idle.
    events = [e["data"]["type"] for e in env.platform.live.since(topic(session), 0)]
    assert events == ["status", "tool_start", "tool_end", "text_replace", "status"]
    snapshot, _seq = env.platform.chat.snapshot(Actor(OTHER, False, {}, OTHER), session)
    assert snapshot["type"] == "snapshot" and len(snapshot["messages"]) == 2
    # Someone outside the team: the model is never offered that connection.
    env.model_replies.append(completion("Não tenho acesso a essa ferramenta."))
    ask(env, THIRD, "Tem login suspeito na última hora?")
    assert name not in offered(env.model_requests[-1])
    assert "knowledge_search" in offered(env.model_requests[-1])


def test_a_change_from_the_chat_only_waits_for_approval(env):
    panos = connect(env, PANOS)
    name = f"panos_block_ip_{panos['id']}"
    env.model_replies += [
        completion(tool_calls=[tool_call(name, {"ip": "203.0.113.77"})]),
        completion("Pedi o bloqueio; ele espera a sua aprovação."),
    ]
    session, _ = ask(env, OTHER, "Bloqueie o 203.0.113.77 no firewall")
    (step,) = context(env, OTHER, session)["steps"]
    assert step["status"] == "pending"
    pending = env.get(OTHER, "/integrations/tools/calls/pending").json()["data"]
    assert [(p["action"], p["params"]["ip"], p["by_agent"]) for p in pending] == [
        ("block_ip", "203.0.113.77", True)
    ]
    # The conversation knows which change it asked for: only that one shows in it.
    assert step["approval_id"] == pending[0]["id"]
    registered = env.post(OTHER, "/integrations/tools/panos/registered_ips", {"source_id": panos["id"]})
    assert "203.0.113.77" not in registered.text

    # A person approves it outside the turn: the next turn shows the result and gives it to the AI,
    # which does not ask for the same change again.
    approved = env.post(OTHER, f"/integrations/tools/calls/{pending[0]['id']}/approve")
    assert approved.status_code == 200, approved.text
    env.settle()
    env.model_replies.append(completion("O bloqueio foi aplicado."))
    ask(env, OTHER, "Aprovei: Block IP (PAN-OS).", session=session)
    last = env.model_requests[-1]["messages"][-1]
    assert last["role"] == "user" and "approved and ran" in last["content"]
    assert "203.0.113.77" in last["content"]
    first = context(env, OTHER, session)["steps"][0]
    assert first["status"] == "ok" and first["output"]


def test_a_busy_conversation_and_a_lost_turn(env):
    session = env.post(OTHER, C).json()["data"]["id"]
    chat = env.platform.chat
    with chat.uow.begin() as tx:
        chat.repo.change(tx, session, {"status": "running", "updated_at": time.time()})
    busy = env.post(OTHER, f"{C}/{session}/prompt", {"text": "oi"})
    assert busy.status_code == 409 and busy.json()["detail"] == "chat_busy"
    # A turn that stopped touching its session (a restart): back to idle, with a note.
    with chat.uow.begin() as tx:
        chat.repo.change(tx, session, {"updated_at": time.time() - 3600})
    assert chat.recover() == 1
    data = context(env, OTHER, session)
    assert data["status"] == "idle" and data["messages"][-1]["role"] == "note"
    # A model that fails ends the turn with a note, not a hang.
    env.model_replies.append(httpx.Response(500, json={"error": "boom"}))
    ask(env, OTHER, "oi de novo", session)
    data = context(env, OTHER, session)
    assert data["status"] == "error" and data["messages"][-1]["text"].startswith("Could not reply")
