"""ADR 0008 — an item's conversation with its AI: streamed turns, the queue, stop, versions and access."""

import json
import random
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from kubbiai.platform.automation.domain.conversation import ReplySplitter
from kubbiai.platform.shared.domain.chat_stream import ChatDeltas
from kubbiai.platform.work.adapters import conversation_routes
from tests.platform_fixtures import (  # noqa: F401
    ADMIN,
    ORIGIN,
    OTHER,
    THIRD,
    build_env,
    new_card,
    organization,
    platform,
    real_model,
)
from tests.test_platform import card


def talk(env, key, subject=ADMIN):
    response = env.get(subject, f"/cards/{key}/conversation")
    assert response.status_code == 200, response.text
    return response.json()


def feed(env, key):
    item = env.platform.work_repo.card_by_key(key)
    return env.platform.live.since(f"card:{item['id']}", 0, limit=5000)


def say(env, key, body, subject=ADMIN, **extra):
    return env.post(subject, f"/cards/{key}/conversation/messages", {"body": body, **extra})


@pytest.fixture
def paced(environment):
    """The demo model writing slowly enough to talk to it, stop it and queue behind it."""
    env = build_env(environment, platform_demo_stream_pace=0.01)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        yield env


def until(check, seconds=20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError("timed out")


# Domain ------------------------------------------------------------------------------------


def test_reply_splitter_separates_note_and_document_whatever_the_chunks():
    reply = (
        'Entendi: só o SSO.\n<documento tipo="spec">\n'
        "## Resumo\n\nTexto com <b> e < sinais.\n</documento>\nAté."
    )
    for seed in range(300):
        rng, splitter, at, pieces = random.Random(seed), ReplySplitter(), 0, []
        while at < len(reply):
            size = rng.randint(1, 7)
            pieces += splitter.feed(reply[at : at + size])
            at += size
        pieces += splitter.finish()
        assert splitter.document_text == "## Resumo\n\nTexto com <b> e < sinais."
        assert splitter.note_text.startswith("Entendi: só o SSO.") and splitter.note_text.endswith("Até.")
        # What streamed is exactly what was kept, in order.
        assert "".join(t for k, t in pieces if k == "document").strip() == splitter.document_text
    bare = ReplySplitter(implicit_document=True)
    bare.feed("```markdown\n# Spec\n\nabc\n```")
    bare.finish()
    assert bare.document_text == "# Spec\n\nabc" and bare.note_text == ""


def test_chat_deltas_read_text_and_usage_from_an_openai_stream():
    deltas = ChatDeltas()
    body = (
        'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Olá, "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"time"},"finish_reason":"stop"}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":3}}\n\n'
        "data: [DONE]\n\n"
    ).encode()
    text = "".join(deltas.feed(body[i : i + 9]) for i in range(0, len(body), 9))
    assert text == "Olá, time" and deltas.tokens == (12, 3) and deltas.finish_reason == "stop"


# Turns ---------------------------------------------------------------------------------------


def test_first_refinement_streams_into_the_conversation(platform):  # noqa: F811
    org = organization(platform)
    key = new_card(platform, org["secops"])
    conversation = talk(platform, key)
    assert conversation["stage"] == "revisao" and conversation["can_send"] and conversation["active"] is None
    assert conversation["requirement"]["body"].startswith("Quando um alerta")
    (turn,) = [t for t in conversation["timeline"] if t["type"] == "turn"]
    assert turn["status"] == "succeeded" and turn["document"] == {"kind": "spec", "version": 1}
    assert turn["note"].startswith("Read the product requirement") and turn["model"] == "kubbiai/demo"
    assert [(s["name"], s["status"]) for s in turn["steps"]] == [("validation", "ok")]
    # The feed tells the whole turn in order: queued, started, text, document, validation, end, applied.
    events = feed(platform, key)
    kinds = [e["type"] for e in events]
    order = ["turn.queued", "turn.started", "text.delta", "document.delta", "step.started", "step.finished"]
    order += ["turn.finished", "turn.applied", "card.updated"]
    assert [kinds.index(k) for k in order] == sorted(kinds.index(k) for k in order)
    written = "".join(e["data"]["text"] for e in events if e["type"] == "document.delta")
    spec = card(platform, ADMIN, key)["artifacts"]["spec"]["content"]
    assert (
        written.strip().splitlines()[0]
        == spec.splitlines()[0]
        == f"# {key} — Enriquecer alertas com geolocalização"
    )
    assert conversation["seq"] == events[-1]["seq"]


def test_sse_follows_the_feed_from_a_sequence(platform, monkeypatch):  # noqa: F811
    monkeypatch.setattr(conversation_routes, "STREAM_SECONDS", 0.3)
    monkeypatch.setattr(conversation_routes, "POLL_SECONDS", 0.05)
    org = organization(platform)
    key = new_card(platform, org["secops"])
    events = feed(platform, key)
    whole = platform.get(ADMIN, f"/cards/{key}/conversation/events", params={"after": 0})
    assert whole.status_code == 200 and whole.headers["content-type"].startswith("text/event-stream")
    assert whole.text.startswith("retry: ") and f"id: {events[0]['seq']}\nevent: turn.queued\n" in whole.text
    assert whole.text.count("\nevent: ") + whole.text.startswith("event: ") == len(events)
    # A reconnection (Last-Event-ID) gets only what came after; nothing is repeated.
    headers = {**platform.headers(ADMIN), "Last-Event-ID": str(events[-2]["seq"])}
    tail = platform.client.get(f"/kubbi/platform/api/cards/{key}/conversation/events", headers=headers)
    assert tail.text.count("event: ") == 1 and f"id: {events[-1]['seq']}\n" in tail.text


def test_message_in_review_revises_the_spec_in_place_and_stale_approval_is_refused(platform):  # noqa: F811
    org = organization(platform)
    key = new_card(platform, org["secops"])
    sent = say(platform, key, "Inclua o país no título do alerta.", subject=OTHER)
    assert sent.status_code == 201 and sent.json()["status"] == "sent"
    platform.settle()
    current = card(platform, ADMIN, key)
    assert current["stage"] == "revisao" and current["artifacts"]["spec"]["version"] == 2
    assert "país no título do alerta" in current["artifacts"]["spec"]["content"]
    conversation = talk(platform, key)
    kinds = [
        (i["type"], i.get("body") or (i.get("document") or {}).get("version"))
        for i in conversation["timeline"]
    ]
    assert kinds == [("turn", 1), ("message", "Inclua o país no título do alerta."), ("turn", 2)]
    revision = conversation["timeline"][-1]
    assert revision["messages"] == [sent.json()["id"]] and revision["requested_by"] == OTHER
    # A question gets an answer and no new version.
    assert say(platform, key, "Qual é o prazo estimado?").status_code == 201
    platform.settle()
    answer = talk(platform, key)["timeline"][-1]
    assert answer["note"].startswith("[Demo]") and answer["document"] is None
    assert card(platform, ADMIN, key)["artifacts"]["spec"]["version"] == 2
    # Approving the version the reviewer read, not a newer one the AI wrote meanwhile.
    assert platform.act(ADMIN, key, "approve_spec", data={"version": 1}).status_code == 409
    assert platform.act(ADMIN, key, "approve_spec", data={"version": 2}).status_code == 200


def test_messages_wait_in_the_queue_and_go_together_to_the_next_turn(platform):  # noqa: F811
    org = organization(platform)
    key = new_card(platform, org["secops"])
    conversation = platform.platform.conversation
    real, stops = conversation.turns, []
    conversation.turns = SimpleNamespace(
        active_turn=lambda _card_id: {"id": 999}, stop_turn=lambda card_id, reason: stops.append(reason)
    )
    first = say(platform, key, "Considere também IPv6.")
    second = say(platform, key, "Ignore o ASN.", subject=OTHER)
    third = say(platform, key, "Mostre a cidade.", mode="interrupt")
    assert [r.json()["status"] for r in (first, second, third)] == ["queued"] * 3
    assert stops == ["redirect"]
    queue = talk(platform, key)["queue"]
    assert [(m["body"], m["mine"]) for m in queue] == [
        ("Considere também IPv6.", True),
        ("Ignore o ASN.", False),
        ("Mostre a cidade.", True),
    ]
    # Only its author withdraws a queued message, and only while it waits.
    assert (
        platform.delete(ADMIN, f"/cards/{key}/conversation/messages/{second.json()['id']}").status_code == 403
    )
    assert (
        platform.delete(OTHER, f"/cards/{key}/conversation/messages/{second.json()['id']}").status_code == 204
    )
    conversation.turns = real
    resumed = platform.post(ADMIN, f"/cards/{key}/conversation/resume", {})
    assert resumed.json() == {"messages": [first.json()["id"], third.json()["id"]]}
    platform.settle()
    spec = card(platform, ADMIN, key)["artifacts"]["spec"]
    assert spec["version"] == 2 and "IPv6" in spec["content"] and "cidade" in spec["content"]
    assert "Ignore o ASN" not in spec["content"]
    assert talk(platform, key)["queue"] == []
    assert (
        platform.delete(ADMIN, f"/cards/{key}/conversation/messages/{first.json()['id']}").status_code == 409
    )


def test_stop_ends_the_turn_keeps_what_it_wrote_and_the_queue_waits(paced):
    org = organization(paced)
    key = new_card(paced, org["secops"])
    assert say(paced, key, "Inclua um critério para IPs internos.").status_code == 201
    active = until(lambda: (talk(paced, key)["active"] or {}).get("live_note") and talk(paced, key)["active"])
    # Nobody approves a spec the AI is rewriting.
    assert "approve_spec" not in card(paced, ADMIN, key)["allowed_actions"]
    refused = paced.post(ADMIN, f"/cards/{key}/actions", {"action": "approve_spec"})
    assert refused.status_code == 409 and refused.json()["detail"] == "ai_working"
    queued = say(paced, key, "E registre o país também.")
    assert queued.json()["status"] == "queued"
    assert (
        paced.post(ADMIN, f"/cards/{key}/conversation/stop", {"run_id": active["run_id"] + 1}).status_code
        == 409
    )
    assert (
        paced.post(OTHER, f"/cards/{key}/conversation/stop", {"run_id": active["run_id"]}).status_code == 200
    )
    paced.settle()
    conversation = talk(paced, key)
    stopped = conversation["timeline"][-1]
    assert stopped["status"] == "cancelled" and stopped["stopped"] and stopped["document"] is None
    assert stopped["note"] and stopped["error"] == "stopped"
    # Nothing it wrote was applied; the review goes on with v1, and the queue waits for a person.
    current = card(paced, ADMIN, key)
    assert current["artifacts"]["spec"]["version"] == 1 and current["stage"] == "revisao"
    assert current["status_detail"] == "Spec ready; awaiting team review."
    assert [m["body"] for m in conversation["queue"]] == ["E registre o país também."]
    assert paced.post(ADMIN, f"/cards/{key}/conversation/resume", {}).status_code == 200
    paced.settle()
    assert card(paced, ADMIN, key)["artifacts"]["spec"]["version"] == 2


def test_plan_waits_for_queued_messages_before_the_pipeline_goes_on(paced):
    org = organization(paced)
    key = new_card(paced, org["secops"])
    assert paced.post(ADMIN, f"/cards/{key}/actions", {"action": "approve_spec"}).status_code == 200
    until(lambda: (talk(paced, key)["active"] or {}).get("live_document"))
    assert say(paced, key, "Separe a migração do banco em uma tarefa.").json()["status"] == "queued"
    paced.settle()
    current = card(paced, ADMIN, key)
    plans = [a for a in current["artifact_history"] if a["kind"] == "plan"]
    assert [p["version"] for p in plans] == [2, 1]
    assert "Separe a migração do banco" in plans[0]["content"]
    # The pipeline went on only with v2 (v1 was held while the message waited): the PR step now.
    assert current["status_detail"] == "Plan ready; register the PR."
    events = [e for e in current["events"] if e["type"] == "artifact_added"]
    assert [e["data"]["version"] for e in events if e["data"]["kind"] == "plan"] == [1, 2]


def test_people_outside_the_item_neither_talk_nor_follow(platform):  # noqa: F811
    org = organization(platform)
    key = new_card(platform, org["secops"])
    for path in ("/conversation", "/conversation/events"):
        assert platform.get(THIRD, f"/cards/{key}{path}").status_code == 404
    assert say(platform, key, "Oi", subject=THIRD).status_code == 404
    assert say(platform, key, "   ").status_code == 422
    platform.act(ADMIN, key, "reject", comment="fora do roadmap")
    assert talk(platform, key)["can_send"] is False
    assert say(platform, key, "Ainda dá?").status_code == 403


# A real model through the gateway ---------------------------------------------------------------


def test_real_model_stream_is_metered_and_split(real_model):  # noqa: F811
    org = organization(real_model)
    spec = card_spec()
    reply = "Escrevi a spec com três critérios.\n<documento>\n" + spec + "\n</documento>"
    chunks = [reply[i : i + 40] for i in range(0, len(reply), 40)]
    body = "".join(f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in chunks)
    body += 'data: {"choices":[],"usage":{"prompt_tokens":900,"completion_tokens":700}}\n\ndata: [DONE]\n\n'
    real_model.model_replies.append(
        httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())
    )
    key = new_card(real_model, org["secops"])
    current = card(real_model, ADMIN, key)
    assert current["stage"] == "revisao" and current["artifacts"]["spec"]["content"].startswith("# Spec")
    run = current["runs"][0]
    assert (run["tokens_in"], run["tokens_out"]) == (900, 700)
    turn = [t for t in talk(real_model, key)["timeline"] if t["type"] == "turn"][0]
    assert turn["note"] == "Escrevi a spec com três critérios." and turn["document"]["version"] == 1


def card_spec() -> str:
    criteria = "\n".join(
        f"- **CA-0{i}** — Dado um alerta, quando chegar, então mostra o país. (verificação: {v})"
        for i, v in enumerate(("unit", "integração", "dev"), start=1)
    )
    return (
        "# Spec\n\n## Resumo\n\nMostrar o país.\n\n## Contexto\n\nAlertas.\n\n"
        "## Proposta de implementação\n\n"
        "1. Consultar o IP.\n\n## Fora de escopo\n\n- Nada.\n\n## Riscos\n\n- Latência.\n\n"
        f"## Critérios de aceite\n\n{criteria}\n\n## Teste em dev\n\n1. Rodar em dev."
    )


def test_the_chat_history_lists_the_items_conversations_latest_first(platform):  # noqa: F811
    org = organization(platform)
    first = new_card(platform, org["secops"], title="Enriquecer alertas com geolocalização")
    second = new_card(platform, org["devsec"], subject=THIRD, title="Rotacionar a chave do webhook")
    assert say(platform, first, "Inclua o país no título do alerta.", subject=OTHER).status_code == 201
    platform.settle()
    everyone = platform.get(ADMIN, "/conversations").json()["data"]
    assert [c["key"] for c in everyone][:2] == [first, second]  # the newest message first
    latest = everyone[0]
    assert latest["messages"] == 1 and latest["last"]["body"] == "Inclua o país no título do alerta."
    assert latest["last"]["author"] == OTHER and latest["stage"] == "revisao"
    # Each person sees only their teams' items; "mine" keeps what they asked for or wrote in.
    assert [c["key"] for c in platform.get(OTHER, "/conversations").json()["data"]] == [first]
    assert [c["key"] for c in platform.get(THIRD, "/conversations").json()["data"]] == [second]
    assert [c["key"] for c in platform.get(OTHER, "/conversations?mine=true").json()["data"]] == [first]
    assert platform.get(ADMIN, "/conversations?mine=true").json()["data"][0]["key"] == first
