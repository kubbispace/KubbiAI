"""The investigation's model per turn (ADR 0006): the gateway resolves and injects `model` with a
ticket into each `/prompt` of a Pi workspace, after `prepare_request` (which still refuses a
`model` sent by the client), and renews the ticket when the runtime asks (`ticket_required`)."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from kubbiai.demo_identity import create_demo_identity
from kubbiai.gateway import create_gateway
from kubbiai.opencode_setup import demo_gateway_settings
from tests.test_gateway import authorize, shared_pi_origin

ORIGIN = "http://127.0.0.1:8081"


@pytest.fixture
def runtime(environment):
    identity = create_demo_identity(environment["root"])
    received = []

    def upstream(request):
        received.append(request)
        if request.url.path == "/api/session" and request.method == "GET":
            return httpx.Response(
                200, json={"data": [{"id": "ses_1", "status": "running", "ticket_required": True}]}
            )
        if request.url.path == "/api/session/ses_1" and request.method == "GET":
            body = 'event: update\ndata: {"type":"status","status":"running","ticket":"required"}\n\n'
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)
        return httpx.Response(200, json={"data": {"accepted": True}})

    app = create_gateway(
        environment["settings"],
        demo_gateway_settings(environment["root"]),
        api_transport=httpx.ASGITransport(app=environment["app"]),
        oidc_transport=httpx.ASGITransport(app=identity),
        upstream_transport=httpx.MockTransport(upstream),
    )
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        with TestClient(identity, follow_redirects=False) as idp:
            entry = {
                **environment,
                "gateway": app.state.gateway,
                "browser": client,
                "idp": idp,
                "gateway_app": app,
            }
            shared_pi_origin(entry)
            assert authorize(entry).status_code == 302
            yield {**entry, "received": received}


def prompt(entry, body):
    return entry["browser"].post("/api/session/ses_1/prompt", json=body, headers={"Origin": ORIGIN})


def forwarded(entry, path):
    return [r for r in entry["received"] if r.url.path == path]


def wait(entry, path, count=1):
    for _ in range(50):
        if len(forwarded(entry, path)) >= count:
            return forwarded(entry, path)
        entry["browser"].portal.call(asyncio.sleep, 0.02)
    return forwarded(entry, path)


def test_each_prompt_carries_the_resolved_model_and_a_fresh_ticket(runtime):
    models = runtime["gateway_app"].state.platform.models
    demo = next(p for p in models.repo.providers() if p["source"] == "demo")
    assert (
        prompt(
            runtime,
            {
                "text": "Analise o alerta",
                "model_choice": {"provider_id": demo["id"], "model": "demo/alternativo"},
            },
        ).status_code
        == 200
    )
    (sent,) = forwarded(runtime, "/api/session/ses_1/prompt")
    body = json.loads(sent.content)
    assert "model_choice" not in body and body["text"] == "Analise o alerta"
    model = body["model"]
    assert (model["protocol"], model["model"]) == ("openai", "demo/alternativo")
    assert model["base_url"] == ORIGIN + "/kubbi/platform/model/openai/v1" and model["ticket"].startswith(
        "tk_"
    )
    assert model["context_window"] and model["max_output"]
    # Another prompt, another ticket; the client cannot send `model` itself.
    prompt(runtime, {"text": "De novo"})
    second = json.loads(forwarded(runtime, "/api/session/ses_1/prompt")[-1].content)["model"]
    assert second["ticket"] != model["ticket"] and second["model"] == "kubbiai/demo"
    assert prompt(runtime, {"text": "x", "model": {"model": "outro"}}).status_code == 403
    assert prompt(runtime, {"text": "x", "model_choice": {"provider_id": "1"}}).status_code == 422


def test_investigations_show_the_model_of_their_last_turn(runtime):
    listed = runtime["browser"].get("/api/session").json()["data"]
    assert listed[0]["platform_model"] is None  # no turn yet
    models = runtime["gateway_app"].state.platform.models
    demo = next(p for p in models.repo.providers() if p["source"] == "demo")
    choice = {"provider_id": demo["id"], "model": "demo/alternativo"}
    prompt(runtime, {"text": "Analise o alerta", "model_choice": choice})
    (listed,) = runtime["browser"].get("/api/session").json()["data"]
    assert listed["platform_model"] == {**choice, "provider_name": demo["name"]}
    # Another person's turns in the same session id are not theirs to see.
    assert models.session_models("demo-other", ["ses_1"]) == {}


def test_ticket_required_is_answered_with_the_same_model(runtime):
    prompt(runtime, {"text": "Analise o alerta"})
    first = json.loads(forwarded(runtime, "/api/session/ses_1/prompt")[-1].content)["model"]
    assert runtime["browser"].get("/api/session").status_code == 200
    (renewal,) = wait(runtime, "/api/session/ses_1/ticket")
    renewed = json.loads(renewal.content)["model"]
    assert {k: renewed[k] for k in ("protocol", "base_url", "model")} == {
        k: first[k] for k in ("protocol", "base_url", "model")
    }
    assert renewed["ticket"] != first["ticket"]
    # The stream asks too; renewals are spaced so a stream of cues does not flood the runtime.
    with runtime["browser"].stream("GET", "/api/session/ses_1") as stream:
        assert b"ticket" in b"".join(stream.iter_raw())
    assert len(wait(runtime, "/api/session/ses_1/ticket", 2)) == 1


def test_ticket_cues_are_found_in_lists_contexts_and_streams():
    from kubbiai.gateway import sessions_needing_ticket, watch_tickets

    listed = {"data": [{"id": "ses_1", "ticket_required": True}, {"id": "ses_2"}]}
    assert sessions_needing_ticket("api/session", listed) == ["ses_1"]
    assert sessions_needing_ticket("api/session/ses_9/context", {"ticket_required": True}) == ["ses_9"]
    assert sessions_needing_ticket("api/session/ses_9/context", {"ticket_required": False}) == []
    cues = []

    async def chunks():
        yield b'event: update\ndata: {"type": "status", "status": "running", "ticket": "required"}\n\n'
        yield b'event: update\ndata: {"type":"text"}\n\n'

    async def drain():
        return [c async for c in watch_tickets(chunks(), lambda: cues.append(1))]

    assert len(asyncio.run(drain())) == 2 and cues == [1]
