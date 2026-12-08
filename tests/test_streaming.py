import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy import update

from kubbiai.agent import AgentWorker
from kubbiai.auth import Authenticator
from kubbiai.client_stream import parse_sse
from kubbiai.codex_stream import CodexEventMapper
from kubbiai.demo import demo_settings
from kubbiai.policy import PolicyStore
from kubbiai.sse import event_stream
from kubbiai.stream_store import runs
from kubbiai.worker import Worker
from tests.conftest import edit_policy, headers


def start(env, key="stream-test-1"):
    response = env["client"].post(
        "/v1/investigations",
        headers={**headers(env), "Idempotency-Key": key},
        json={
            "asset_id": "demo-linux-01",
            "question": "Investigue o contexto do ativo",
            "tools": ["inventory.host"],
        },
    )
    assert response.status_code == 202, response.text
    return response.json()


def own(env):
    response = env["client"].post("/v1/agent/claim", headers=headers(env, "agent"), json={"edge": "ZONE01"})
    assert response.status_code == 200, response.text
    return response.json()


def publish(env, owned, key="event-1", text="Resumo público."):
    return env["client"].post(
        f"/v1/agent/{owned['id']}/events",
        headers=headers(env, "agent"),
        json={
            "lease_token": owned["lease_token"],
            "event_key": key,
            "event": {"kind": "reasoning.summary.delta", "text": text, "item_id": "r1", "summary_index": 0},
        },
    )


def finish(env, owned):
    env["client"].post(
        f"/v1/agent/{owned['id']}/events",
        headers=headers(env, "agent"),
        json={
            "lease_token": owned["lease_token"],
            "event_key": "final",
            "event": {"kind": "message.delta", "text": "Conclusão.", "phase": "final_answer"},
        },
    )
    return env["client"].post(
        f"/v1/agent/{owned['id']}/finish",
        headers=headers(env, "agent"),
        json={"lease_token": owned["lease_token"], "status": "completed"},
    )


def test_events_are_durable_ordered_and_replayed_after_cursor(environment):
    run = start(environment)
    assert start(environment)["id"] == run["id"]
    owned = own(environment)
    assert publish(environment, owned).status_code == 200
    assert publish(environment, owned).status_code == 200
    assert publish(environment, owned, text="Different event under same key").status_code == 409
    assert finish(environment, owned).status_code == 200
    response = environment["client"].get(
        f"/v1/investigations/{run['id']}/events", headers=headers(environment)
    )
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    events = list(parse_sse(response.text.splitlines()))
    assert [e["id"] for e in events] == [1, 2, 3, 4, 5]
    assert events[-1]["event"] == "run.completed"
    replay = environment["client"].get(
        f"/v1/investigations/{run['id']}/events", headers={**headers(environment), "Last-Event-ID": "2"}
    )
    assert [e["id"] for e in parse_sse(replay.text.splitlines())] == [3, 4, 5]


def test_completion_without_answer_is_reported_as_failure(environment):
    owned = own_after_start(environment)
    response = environment["client"].post(
        f"/v1/agent/{owned['id']}/finish",
        headers=headers(environment, "agent"),
        json={"lease_token": owned["lease_token"], "status": "completed"},
    )
    assert response.json()["status"] == "failed"
    assert response.json()["error"] == "runtime_no_answer"
    assert owned["lease_token"] not in response.text


def test_stream_access_is_scoped_and_worker_cannot_publish(environment):
    run = start(environment)
    owned = own(environment)
    assert (
        environment["client"]
        .get(f"/v1/investigations/{run['id']}/events", headers=headers(environment, "other"))
        .status_code
        == 404
    )
    assert environment["client"].get(f"/v1/investigations/{run['id']}/events").status_code == 401
    assert (
        environment["client"]
        .post("/v1/agent/claim", headers=headers(environment, "worker"), json={"edge": "ZONE01"})
        .status_code
        == 404
    )
    response = environment["client"].post(
        f"/v1/agent/{run['id']}/events",
        headers=headers(environment),
        json={
            "lease_token": owned["lease_token"],
            "event_key": "fake",
            "event": {"kind": "message.delta", "text": "fake"},
        },
    )
    assert response.status_code == 404


def test_raw_reasoning_event_is_rejected_without_echoing_payload(environment):
    owned = own_after_start(environment)
    response = environment["client"].post(
        f"/v1/agent/{owned['id']}/events",
        headers=headers(environment, "agent"),
        json={
            "lease_token": owned["lease_token"],
            "event_key": "raw",
            "event": {"kind": "reasoning.raw", "text": "PRIVATE-TEXT"},
        },
    )
    assert response.status_code == 422
    assert "PRIVATE-TEXT" not in response.text and owned["lease_token"] not in response.text


def own_after_start(env):
    start(env)
    return own(env)


def test_cancel_blocks_new_model_events_and_queries(environment):
    owned = own_after_start(environment)
    response = environment["client"].post(
        f"/v1/investigations/{owned['id']}/cancel", headers=headers(environment)
    )
    assert response.json()["status"] == "cancelled"
    assert publish(environment, owned).status_code == 409
    assert (
        environment["client"]
        .post(
            f"/v1/agent/{owned['id']}/query",
            headers=headers(environment, "agent"),
            json={"lease_token": owned["lease_token"], "call_id": "q1", "tool": "inventory.host"},
        )
        .status_code
        == 409
    )


def test_concurrent_producer_claim_has_one_winner(environment):
    start(environment)
    settings = environment["settings"]
    principal = Authenticator(settings).verify((environment["root"] / "agent.token").read_text())
    policy = PolicyStore(settings.policy_file).load()
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(
            pool.map(lambda _: environment["app"].state.streams.claim(policy, principal, "ZONE01"), range(4))
        )
    assert sum(c is not None for c in claims) == 1


def test_model_queries_cannot_expand_scope_and_are_idempotent(environment):
    owned = own_after_start(environment)
    url = f"/v1/agent/{owned['id']}/query"
    body = {"lease_token": owned["lease_token"], "call_id": "q1", "tool": "inventory.host"}
    first = environment["client"].post(url, json=body, headers=headers(environment, "agent"))
    assert first.status_code == 200
    assert (
        environment["client"].post(url, json=body, headers=headers(environment, "agent")).json()
        == first.json()
    )
    assert (
        environment["client"]
        .post(url, json={**body, "asset_id": "demo-linux-02"}, headers=headers(environment, "agent"))
        .status_code
        == 422
    )
    assert (
        environment["client"]
        .post(url, json={**body, "tool": "elk.logs"}, headers=headers(environment, "agent"))
        .status_code
        == 404
    )


def test_expired_lease_fails_run_without_reexecuting_model(environment):
    owned = own_after_start(environment)
    with environment["app"].state.store.engine.begin() as connection:
        connection.execute(
            update(runs).where(runs.c.id == owned["id"]).values(lease_expires_at=time.time() - 1)
        )
    state = (
        environment["client"].get(f"/v1/investigations/{owned['id']}", headers=headers(environment)).json()
    )
    assert state["status"] == "failed" and state["error"] == "producer_lost"
    assert (
        environment["client"]
        .post("/v1/agent/claim", headers=headers(environment, "agent"), json={"edge": "ZONE01"})
        .status_code
        == 204
    )
    assert publish(environment, owned).status_code == 409


def test_invalid_resume_cursor_is_rejected(environment):
    run = start(environment)
    for cursor in ("-1", "abc", "999"):
        assert (
            environment["client"]
            .get(
                f"/v1/investigations/{run['id']}/events",
                headers={**headers(environment), "Last-Event-ID": cursor},
            )
            .status_code
            == 422
        )


@pytest.mark.asyncio
async def test_sse_heartbeat_and_revocation_during_connection(environment):
    run = start(environment)
    settings = environment["settings"].model_copy(
        update={"stream_poll_seconds": 0.01, "stream_heartbeat_seconds": 0.02}
    )
    streams = environment["app"].state.streams
    policy = PolicyStore(settings.policy_file)
    principal = Authenticator(settings).verify((environment["root"] / "analyst.token").read_text())

    def read(seq):
        return streams.read(policy.load(), principal, run["id"], seq)

    def authorize():
        return streams.authorize_reader(policy.load(), principal, run["id"])

    generator = event_stream(read, settings, 0, read(0), authorize)
    assert (await anext(generator)).startswith("retry:")
    assert "run.created" in await anext(generator)
    assert "heartbeat" in await anext(generator)
    edit_policy(environment, lambda p: p["identities"]["demo-analyst"].update(enabled=False))
    assert "access_revoked" in await anext(generator)
    with pytest.raises(StopAsyncIteration):
        await anext(generator)


@pytest.mark.asyncio
async def test_full_demo_agent_worker_and_stream(environment):
    run = start(environment)
    no_network = httpx.MockTransport(lambda _: pytest.fail("demo must not call external APIs"))
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=environment["app"]), base_url="http://test"
        ) as api,
        httpx.AsyncClient(transport=no_network) as upstream,
    ):
        agent = AgentWorker(demo_settings(environment["root"], agent=True), api)
        worker = Worker(demo_settings(environment["root"], worker=True), api, upstream)
        task = asyncio.create_task(agent.run_once())
        async with asyncio.timeout(5):
            while not task.done():
                await worker.run_once()
                await asyncio.sleep(0.01)
            assert await task
    response = environment["client"].get(
        f"/v1/investigations/{run['id']}/events", headers=headers(environment)
    )
    events = list(parse_sse(response.text.splitlines()))
    kinds = [e["event"] for e in events]
    assert "reasoning.summary.delta" in kinds and "message.delta" in kinds and "tool.progress" in kinds
    assert kinds[-1] == "run.completed"
    progress = [e["data"]["status"] for e in events if e["event"] == "tool.progress"]
    assert progress[0] == "pending" and progress[-1] == "succeeded"


def test_codex_mapper_streams_summaries_and_drops_raw_reasoning_and_wrong_thread():
    mapper = CodexEventMapper("thread-1", "turn-1")
    base = {"threadId": "thread-1", "turnId": "turn-1", "itemId": "reason-1"}
    events = mapper.map(
        {
            "method": "item/reasoning/summaryTextDelta",
            "params": {**base, "delta": "Resumo", "summaryIndex": 0},
        }
    )
    assert events[0].text == "Resumo"
    assert mapper.map({"method": "item/reasoning/textDelta", "params": {**base, "delta": "PRIVATE"}}) == []
    assert (
        mapper.map(
            {
                "method": "item/completed",
                "params": {**base, "item": {"id": "reason-1", "type": "reasoning", "content": ["PRIVATE"]}},
            }
        )
        == []
    )
    assert (
        mapper.map(
            {"method": "item/agentMessage/delta", "params": {**base, "threadId": "other", "delta": "PRIVATE"}}
        )
        == []
    )


def test_codex_mapper_preserves_stream_order_without_duplicating_completed_text():
    mapper = CodexEventMapper("t", "u")
    base = {"threadId": "t", "turnId": "u", "itemId": "m"}
    mapper.map(
        {
            "method": "item/started",
            "params": {**base, "item": {"type": "agentMessage", "id": "m", "phase": "final_answer"}},
        }
    )
    parts = []
    for text in ("Parte 1", " parte 2"):
        parts.extend(mapper.map({"method": "item/agentMessage/delta", "params": {**base, "delta": text}}))
    assert "".join(p.text for p in parts) == "Parte 1 parte 2"
    assert all(p.phase == "final_answer" for p in parts)
    assert (
        mapper.map(
            {
                "method": "item/completed",
                "params": {**base, "item": {"type": "agentMessage", "id": "m", "text": "Parte 1 parte 2"}},
            }
        )
        == []
    )
