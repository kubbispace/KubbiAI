"""ADR 0006 over HTTP: providers by scope, catalog, resolution, policy per area, the proxy (tickets,
streaming, usage, budget), keys that never leave the gateway, and platform agents through it."""

import json
import logging
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from kubbiai.platform.automation.adapters.tables import runs as run_table
from kubbiai.platform.integrations.adapters.tables import model_tickets, model_usage
from kubbiai.platform.integrations.application.models import ProxyError
from kubbiai.platform.shared.adapters.audit import events
from tests.platform_fixtures import ADMIN, API, ORIGIN, OTHER, THIRD, build_env, completion, organization

M = "/models"
PROXY = "/kubbi/platform/model"
SECRET = "sk-live-NAO-PODE-VAZAR-123"


@pytest.fixture
def env(environment):
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.org = organization(env)
        yield env


def personal_provider(env, subject=OTHER, kind="openai_compatible", base="https://llm.example.test/v1"):
    created = env.post(
        subject,
        M + "/providers",
        {"scope": "personal", "name": "Meu", "kind": kind, "base_url": base, "credential": SECRET},
    )
    assert created.status_code == 201, created.text
    provider = created.json()
    refreshed = env.post(subject, M + f"/providers/{provider['id']}/refresh").json()
    assert refreshed["ok"] and refreshed["models"] == 1
    return provider


def ticket_for(env, subject, provider_id, area="personal", run="run:teste"):
    service = env.platform.models
    resolved = service.resolve(subject, area, choice={"provider_id": provider_id, "model": "kubbiai/demo"})
    return service.issue(subject, run, area, resolved)


def chat(env, ticket, body=None, header="authorization", path="/openai/v1/chat/completions"):
    auth = {"authorization": "Bearer " + ticket} if header == "authorization" else {"x-api-key": ticket}
    payload = body or {"model": "kubbiai/demo", "messages": [{"role": "user", "content": "oi"}]}
    return env.client.post(PROXY + path, json=payload, headers=auth)


def reply(tokens=(12, 5), content="ok"):
    return {
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]},
    }


def test_server_provider_is_the_organization_default(env):
    providers = env.get(OTHER, M + "/providers").json()["data"]
    server = next(p for p in providers if p["source"] == "config")
    assert (server["scope"], server["name"], server["has_credential"]) == ("organization", "Server", True)
    assert all("credential" not in p and "credential_file" not in p for p in providers)
    catalog = {
        (c["provider_id"], c["model"]): c
        for c in env.get(OTHER, M + "/catalog", params={"area": "soc"}).json()["data"]
    }
    assert (
        catalog[(server["id"], "kubbiai/demo")]["default"]
        and catalog[(server["id"], "kubbiai/demo")]["policy"]["allowed"]
    )
    example = next(p for p in providers if p["source"] == "demo")
    assert (example["id"], "demo/alternativo") in catalog
    resolved = env.post(OTHER, M + "/resolve", {"area": "soc"}).json()
    assert (resolved["source"], resolved["provider_id"], resolved["model"]) == (
        "organization",
        server["id"],
        "kubbiai/demo",
    )


def test_a_refresh_keeps_the_window_and_soc_skips_a_model_without_one(env):
    # An OpenAI-compatible `/models` says nothing about windows: the hourly refresh used to erase the
    # window the server model started with, and every investigation turn was refused from then on.
    service = env.platform.models
    server = next(p for p in env.get(ADMIN, M + "/providers").json()["data"] if p["source"] == "config")
    before = service.repo.entry(server["id"], "kubbiai/demo")
    known = (before["context_window"], before["max_output"])
    assert all(known)
    silent = {
        "model": "kubbiai/demo",
        "name": "kubbiai/demo",
        "context_window": None,
        "max_output": None,
        "input_price": None,
        "output_price": None,
        "capabilities": [],
    }
    with service.uow.begin() as tx:
        service.repo.merge_catalog(tx, server["id"], [silent], time.time())
    after = service.repo.entry(server["id"], "kubbiai/demo")
    assert (after["context_window"], after["max_output"]) == known
    turn = service.prompt_model(OTHER, "ses_teste", None)
    assert (turn["context_window"], turn["max_output"]) == known
    # A model nobody knows the window of cannot run an investigation (the runtime needs it): it is
    # skipped like a disallowed one, and with nothing else the person is told why.
    cleared = env.patch(ADMIN, M + f"/providers/{server['id']}/models/kubbiai/demo", {"context_window": None})
    assert cleared.status_code == 200, cleared.text
    refused = env.post(OTHER, M + "/resolve", {"area": "soc"})
    assert refused.status_code == 409 and refused.json()["detail"] == "model_not_available"
    assert env.post(OTHER, M + "/resolve", {"area": "personal"}).json()["model"] == "kubbiai/demo"


def test_keys_never_reach_responses_logs_or_events(env, caplog):
    caplog.set_level(logging.INFO)
    provider = personal_provider(env)
    assert all(SECRET not in json.dumps(p) for p in env.get(OTHER, M + "/providers").json()["data"])
    ticket = ticket_for(env, OTHER, provider["id"])
    env.model_replies.append(reply())
    answer = chat(env, ticket)
    assert answer.status_code == 200 and answer.json()["choices"][0]["message"]["content"] == "ok"
    upstream = env.model_calls[-1]
    assert (
        upstream.headers["authorization"] == "Bearer " + SECRET
        and str(upstream.url) == "https://llm.example.test/v1/chat/completions"
    )
    assert ticket not in json.dumps(dict(upstream.headers))
    logged = caplog.text
    assert SECRET not in logged and ticket not in logged and '"oi"' not in logged
    with env.gateway.store.engine.connect() as c:
        audit = json.dumps([e for e in c.execute(select(events.c.data)).scalars()])
        stored = c.execute(select(model_tickets.c.hash)).scalars().all()
    assert SECRET not in audit and ticket not in audit and ticket not in stored
    # A wrong ticket is never echoed back (the runtime keeps error messages).
    refused = chat(env, ticket + "x")
    assert refused.status_code == 401 and ticket not in refused.text


def test_tickets_are_bound_to_model_protocol_and_time(env):
    provider = personal_provider(env)
    ticket = ticket_for(env, OTHER, provider["id"])
    other = chat(env, ticket, {"model": "gpt-qualquer", "messages": []})
    assert (other.status_code, other.json()["error"]["code"]) == (403, "model_not_allowed")
    anthropic = env.client.post(
        PROXY + "/anthropic/v1/messages", json={"model": "kubbiai/demo"}, headers={"x-api-key": ticket}
    )
    assert anthropic.status_code == 403 and anthropic.json() == {
        "type": "error",
        "error": {"type": "permission_error", "message": "protocol_mismatch"},
    }
    assert chat(env, "tk_inventado").json()["error"]["code"] == "invalid_ticket"
    listed = env.client.get(PROXY + "/openai/v1/models", headers={"x-api-key": ticket}).json()
    assert [m["id"] for m in listed["data"]] == ["kubbiai/demo"]
    env.model_replies.append(reply())
    assert chat(env, ticket, header="x-api-key").status_code == 200
    with env.gateway.store.engine.begin() as c:
        c.execute(update(model_tickets).values(expires_at=time.time() - 1))
    assert chat(env, ticket).json()["error"]["code"] == "ticket_expired"
    # Renewal is for the same person and session only.
    with pytest.raises(Exception, match="session_model_not_found"):
        env.platform.models.renew_model(THIRD, "teste")


def test_soc_policy_keeps_personal_providers_out_and_policy_changes_cut_at_once(env):
    provider = personal_provider(env)
    choice = {"provider_id": provider["id"], "model": "kubbiai/demo"}
    soc = env.post(OTHER, M + "/resolve", {"area": "soc", "choice": choice}).json()
    assert soc["source"] == "organization" and soc["provider_id"] != provider["id"]
    assert (
        env.post(OTHER, M + "/resolve", {"area": "personal", "choice": choice}).json()["source"] == "choice"
    )
    entry = next(
        c
        for c in env.get(OTHER, M + "/catalog", params={"area": "soc"}).json()["data"]
        if c["provider_id"] == provider["id"]
    )
    assert entry["policy"] == {"allowed": False, "reason": "policy_blocked"}
    # A ticket forced onto SOC with a personal provider is refused by the proxy itself.
    service = env.platform.models
    resolved = service.resolve(OTHER, "personal", choice=choice)
    forced = service.issue(OTHER, "session:x", "soc", resolved)
    assert chat(env, forced).json()["error"]["code"] == "policy_blocked"
    ticket = ticket_for(env, OTHER, provider["id"])
    env.model_replies.append(reply())
    assert chat(env, ticket).status_code == 200
    assert env.put(OTHER, M + "/policy", {"areas": {"personal": ["organization"]}}).status_code == 403
    changed = env.put(ADMIN, M + "/policy", {"areas": {"personal": ["organization"]}})
    assert changed.status_code == 200 and changed.json()["areas"]["personal"] == ["organization"]
    assert chat(env, ticket).json()["error"]["code"] == "policy_blocked"  # the same ticket, cut right away


def test_streaming_is_relayed_and_usage_recorded(env):
    provider = personal_provider(env)
    assert (
        env.client.patch(
            API + M + f"/providers/{provider['id']}/models/kubbiai/demo",
            json={"input_price": 2.0, "output_price": 10.0},
            headers=env.headers(OTHER),
        ).json()["input_price"]
        == 2.0
    )
    ticket = ticket_for(env, OTHER, provider["id"], run="run:stream")
    parts = [
        b'data: {"choices":[{"delta":{"content":"ol"}}]}\n\n',
        b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":100}}\n\ndata: [DONE]\n\n',
    ]

    async def chunks():
        for part in parts:
            yield part

    env.model_replies.append(
        httpx.Response(200, headers={"content-type": "text/event-stream"}, content=chunks())
    )
    with env.client.stream(
        "POST",
        PROXY + "/openai/v1/chat/completions",
        json={"model": "kubbiai/demo", "messages": [], "stream": True},
        headers={"authorization": "Bearer " + ticket},
    ) as streamed:
        assert streamed.headers["content-type"].startswith("text/event-stream")
        assert b"".join(streamed.iter_raw()) == b"".join(parts)
    assert env.model_requests[-1]["stream_options"] == {"include_usage": True}
    with env.gateway.store.engine.connect() as c:
        used = c.execute(select(model_usage).where(model_usage.c.run_ref == "run:stream")).mappings().one()
    assert (used["input_tokens"], used["output_tokens"], used["cost_usd"]) == (1000, 100, 0.003)
    usage = env.get(OTHER, M + "/usage").json()
    assert usage["total_usd"] == 0.003 and usage["data"][0]["run_ref"] == "run:stream"


def test_anthropic_messages_with_beta_query_and_headers(env):
    provider = personal_provider(env, kind="anthropic", base="https://anthropic.example.test/v1")
    service = env.platform.models
    resolved = service.resolve(
        OTHER, "personal", choice={"provider_id": provider["id"], "model": "kubbiai/demo"}
    )
    ticket = service.issue(OTHER, "session:a", "personal", resolved)
    assert service.turn(resolved, ticket)["base_url"].endswith("/kubbi/platform/model/anthropic")
    env.model_replies.append(
        {
            "type": "message",
            "content": [{"type": "text", "text": "ok"}],
            "usage": {"input_tokens": 30, "output_tokens": 4},
        }
    )
    answer = env.client.post(
        PROXY + "/anthropic/v1/messages?beta=true",
        json={"model": "kubbiai/demo", "max_tokens": 10, "messages": []},
        headers={
            "x-api-key": ticket,
            "anthropic-beta": "tools-2024",
            "anthropic-version": "2023-06-01",
            "cookie": "x=1",
        },
    )
    assert answer.status_code == 200
    upstream = env.model_calls[-1]
    assert str(upstream.url) == "https://anthropic.example.test/v1/messages?beta=true"
    assert upstream.headers["x-api-key"] == SECRET and upstream.headers["anthropic-beta"] == "tools-2024"
    assert "cookie" not in upstream.headers and "authorization" not in upstream.headers
    with env.gateway.store.engine.connect() as c:
        used = c.execute(
            select(model_usage.c.input_tokens, model_usage.c.output_tokens).where(
                model_usage.c.run_ref == "session:a"
            )
        ).one()
    assert tuple(used) == (30, 4)


def test_budget_stops_the_next_call(env):
    provider = personal_provider(env)
    env.client.patch(
        API + M + f"/providers/{provider['id']}/models/kubbiai/demo",
        json={"input_price": 1000.0},
        headers=env.headers(OTHER),
    )
    assert (
        env.put(OTHER, M + "/budgets", {"scope_key": f"user:{OTHER}", "monthly_usd": 0.01}).status_code == 403
    )
    assert (
        env.put(ADMIN, M + "/budgets", {"scope_key": f"user:{OTHER}", "monthly_usd": 0.01}).status_code == 200
    )
    ticket = ticket_for(env, OTHER, provider["id"])
    env.model_replies.append(reply(tokens=(100, 0)))
    assert chat(env, ticket).status_code == 200
    blocked = chat(env, ticket)
    assert (blocked.status_code, blocked.json()["error"]["code"]) == (429, "budget_exceeded")


def test_who_manages_and_who_sees_providers(env):
    secops = env.org["secops"]["id"]
    mine = personal_provider(env, subject=THIRD)
    assert mine["id"] not in {p["id"] for p in env.get(OTHER, M + "/providers").json()["data"]}
    assert env.post(OTHER, M + f"/providers/{mine['id']}/test").status_code == 404
    body = {
        "scope": "team",
        "team_id": secops,
        "name": "Time",
        "kind": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
    }
    assert env.post(OTHER, M + "/providers", body).status_code == 403  # a dev is not the tech lead
    org = {"scope": "organization", "name": "Org", "kind": "openai", "base_url": "https://api.openai.com/v1"}
    assert env.post(OTHER, M + "/providers", org).status_code == 403
    assert env.post(ADMIN, M + "/providers", org).status_code == 201
    choice = {"provider_id": mine["id"], "model": "kubbiai/demo"}
    assert env.put(OTHER, M + "/preferences/me", {"choice": choice}).json() == {"detail": "unknown_model"}
    assert env.put(OTHER, M + "/defaults", {"team_id": secops, "choice": None}).status_code == 403
    assert env.put(THIRD, M + "/preferences/me", {"choice": choice}).json()["choice"] == choice
    assert env.post(THIRD, M + "/resolve", {"area": "personal"}).json()["source"] == "preference"
    assert (
        env.client.patch(
            API + M + f"/providers/{mine['id']}/models/kubbiai/demo",
            json={"hidden": True},
            headers=env.headers(OTHER),
        ).status_code
        == 404
    )
    assert env.put(OTHER, M + f"/providers/{mine['id']}/credential", {"credential": "x"}).status_code == 404
    assert env.get(OTHER, M + "/budgets").status_code == 403


def test_platform_agents_resolve_record_and_measure(environment):
    env = build_env(environment, model="proxy/test-model")
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        org = organization(env)
        env.model_replies += [
            completion("x" * 10, prompt=300, output=40),
            completion("y" * 10, prompt=310, output=50),
        ]
        card = env.post(
            OTHER,
            "/cards",
            {
                "title": "Rotação de chaves",
                "requirement": "Rotacionar as chaves do gateway.",
                "team_id": org["devsec"]["id"],
            },
        ).json()
        env.settle()
        runs = env.get(OTHER, f"/cards/{card['key']}").json()["runs"]
        with env.gateway.store.engine.connect() as c:
            recorded = c.execute(select(run_table.c.id, run_table.c.provider_id, run_table.c.model)).all()
            used = c.execute(select(model_usage.c.run_ref, model_usage.c.input_tokens)).all()
        assert recorded and recorded[0].model == "proxy/test-model" and recorded[0].provider_id
        assert {u.run_ref for u in used} == {f"run:{recorded[0].id}"} and sum(
            u.input_tokens for u in used
        ) == 610
        assert runs[0]["tokens_in"] == 610
        assert env.model_calls[-1].headers["authorization"] == "Bearer model-key-not-a-secret-for-tests"


def test_agents_heartbeats_and_triage_keep_a_checked_model(env):
    providers = {p["source"]: p for p in env.get(ADMIN, M + "/providers").json()["data"]}
    example, personal = providers["demo"], personal_provider(env, ADMIN)
    secops = env.org["secops"]["id"]

    def agent(body):
        return env.post(ADMIN, "/agents", {"team_id": secops, "name": "Operação", **body})

    # Operation agents are SOC: a personal provider is out; card agents (engineering) may use it.
    blocked = agent({"model": "kubbiai/demo", "provider_id": personal["id"]})
    assert (blocked.status_code, blocked.json()) == (422, {"detail": "policy_blocked"})
    staged = agent({"stage": "refinamento", "model": "kubbiai/demo", "provider_id": personal["id"]})
    assert staged.status_code == 201 and staged.json()["provider_id"] == personal["id"]
    assert agent({"model": "nao/existe"}).json() == {"detail": "model_not_in_catalog"}
    assert agent({"provider_id": example["id"]}).json() == {"detail": "model_required"}
    assert agent({"model": "demo/alternativo", "provider_id": 999}).json() == {"detail": "unknown_provider"}
    # A model without its provider takes the first one offering it.
    operation = agent({"model": "demo/alternativo"}).json()
    assert (operation["provider_id"], operation["model"]) == (example["id"], "demo/alternativo")
    moved = env.patch(ADMIN, f"/agents/{staged.json()['id']}", {"stage": None})
    assert moved.json() == {"detail": "policy_blocked"}  # the same model, now in the SOC area
    cleared = env.patch(ADMIN, f"/agents/{staged.json()['id']}", {"stage": None, "model": None}).json()
    assert (cleared["model"], cleared["provider_id"]) == (None, None)

    heartbeat = {"agent_id": operation["id"], "name": "Fila", "prompt": "Veja a fila"}
    refused = env.post(
        ADMIN, "/heartbeats", {**heartbeat, "model": "kubbiai/demo", "provider_id": personal["id"]}
    )
    assert refused.json() == {"detail": "policy_blocked"}
    server = providers["config"]
    created = env.post(
        ADMIN, "/heartbeats", {**heartbeat, "model": "kubbiai/demo", "provider_id": server["id"]}
    )
    assert created.status_code == 201 and created.json()["provider_id"] == server["id"]
    env.post(ADMIN, f"/heartbeats/{created.json()['id']}/run")
    env.settle()
    (run,) = env.get(ADMIN, "/runs", params={"heartbeat_id": created.json()["id"]}).json()["data"]
    assert (run["provider_id"], run["provider_name"], run["model"]) == (
        server["id"],
        "Server",
        "kubbiai/demo",
    )
    assert run["status"] == "succeeded"

    # Triage: the refinement of an accepted request runs on the model chosen there.
    form = env.post(
        ADMIN, "/work/intake/forms", {"team_id": secops, "name": "Pedidos", "type": "story"}
    ).json()
    asked = env.post(OTHER, f"/work/intake/forms/{form['id']}/submit", {"title": "Rotação de chaves"}).json()
    accept = f"/work/intake/{asked['key']}/accept"
    assert env.post(ADMIN, accept, {"model": "demo/alternativo"}).json() == {
        "detail": "model_requires_pipeline"
    }
    assert env.post(
        ADMIN, accept, {"send_to_pipeline": True, "model": "kubbiai/demo", "provider_id": 999}
    ).json() == {"detail": "unknown_provider"}
    sent = env.post(ADMIN, accept, {"send_to_pipeline": True, "model": "demo/alternativo"})
    assert sent.status_code == 200, sent.text
    env.settle()
    (refinement,) = env.get(ADMIN, f"/cards/{asked['key']}").json()["runs"]
    assert (refinement["model"], refinement["provider_id"]) == ("demo/alternativo", example["id"])
    assert refinement["provider_name"] == example["name"]


def test_a_thinking_model_gets_a_bounded_budget_and_says_when_it_runs_out(env):
    """Reasoning models count their thinking in `max_tokens`: an agent's call asks for a large budget,
    lowered to the model's own maximum, and an answer cut before any text is a clear error instead
    of an empty document."""
    service = env.platform.models
    server = next(p for p in env.get(ADMIN, M + "/providers").json()["data"] if p["source"] == "config")
    limit = service.repo.entry(server["id"], "kubbiai/demo")["max_output"]
    context = {"subject": OTHER, "area": "engineering", "run_ref": "run:budget"}
    messages = [{"role": "user", "content": "oi"}]

    async def ask():
        return await service.complete(context, messages, max_tokens=limit * 4)

    async def streamed():
        return [item async for item in service.complete_stream(context, messages, max_tokens=limit * 4)]

    env.model_replies.append(completion("ok"))
    assert env.client.portal.call(ask)["content"] == "ok"
    assert env.model_requests[-1]["max_tokens"] == limit

    thinking_only = completion("")
    thinking_only["choices"][0]["finish_reason"] = "length"
    thinking_only["choices"][0]["message"]["reasoning_content"] = "hmm " * 50
    env.model_replies.append(thinking_only)
    with pytest.raises(ProxyError) as refused:
        env.client.portal.call(ask)
    assert refused.value.code == "model_output_limit"

    parts = [
        b'data: {"choices":[{"delta":{"reasoning_content":"hmm"}}]}\n\n',
        b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":20}}\n\ndata: [DONE]\n\n',
    ]

    async def chunks():
        for part in parts:
            yield part

    env.model_replies.append(
        httpx.Response(200, headers={"content-type": "text/event-stream"}, content=chunks())
    )
    with pytest.raises(ProxyError) as cut:
        env.client.portal.call(streamed)
    assert cut.value.code == "model_output_limit" and env.model_requests[-1]["max_tokens"] == limit
    # A provider that answers too slowly is the model's error, with its code (not an internal one).
    env.model_replies.append(httpx.ReadTimeout("slow"))
    with pytest.raises(ProxyError) as slow:
        env.client.portal.call(ask)
    assert slow.value.code == "model_upstream_timeout"
    # What it used is still recorded.
    with env.gateway.store.engine.connect() as c:
        used = c.execute(
            select(model_usage.c.output_tokens).where(model_usage.c.run_ref == "run:budget")
        ).all()
    assert 20 in {u.output_tokens for u in used}


def test_the_stale_sweep_fails_silent_runs_not_long_ones(env):
    """A code turn may run for longer than the sweep's window (it prepares a workspace first): its
    process says it is alive every minute, and only a run silent for the whole window is failed."""
    from kubbiai.platform.automation.domain.budget import STALE_RUN_SECONDS

    long_ago = time.time() - STALE_RUN_SECONDS - 60
    with env.gateway.store.engine.begin() as c:
        ids = [
            c.execute(
                run_table.insert().values(
                    kind="implementation",
                    status="running",
                    input="",
                    requested_by=OTHER,
                    started_at=long_ago,
                    alive_at=alive,
                )
            ).inserted_primary_key[0]
            for alive in (time.time() - 30, long_ago, None)
        ]
    env.platform.automation_repo.alive(ids[2], time.time())  # the third one beats now
    env.platform.automation.fail_stale_runs()
    with env.gateway.store.engine.connect() as c:
        found = dict(
            c.execute(select(run_table.c.id, run_table.c.status).where(run_table.c.id.in_(ids))).all()
        )
    assert [found[i] for i in ids] == ["running", "failed", "running"]
