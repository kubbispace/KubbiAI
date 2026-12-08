"""Optional integration against a disposable PostgreSQL database named kubbiai_test*."""

import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy.engine import make_url

from kubbiai.config import Settings
from kubbiai.demo import demo_policy
from kubbiai.models import Completion, HostRecord, JobRequest, Policy, Principal, ToolResult
from kubbiai.store import Store, metadata

URL = os.environ.get("KUBBI_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set KUBBI_TEST_DATABASE_URL for disposable PostgreSQL")


def test_postgres_concurrent_claim_and_persistence():
    assert make_url(URL).database.startswith("kubbiai_test"), "integration DB must be disposable"
    settings = Settings(database_url=URL, mode="production")
    store = Store(settings)
    store.initialize()
    policy = Policy.model_validate(demo_policy())
    analyst = Principal(subject="demo-analyst", expires_at=time.time() + 3600)
    worker = Principal(subject="demo-worker", expires_at=time.time() + 3600)
    asset = policy.assets[0]
    request = JobRequest(asset_id=asset.id, tool="crowdstrike.host")
    try:
        job = store.create(analyst, asset, request, "postgres-integration")
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(pool.map(lambda _: store.claim(policy, worker, "ZONE01"), range(8)))
        owned = [claim for claim in claims if claim]
        assert len(owned) == 1
        outcome = Completion(
            lease_token=owned[0]["lease_token"],
            result=ToolResult(
                source="crowdstrike",
                observed_at=time.time(),
                records=[HostRecord(aid=asset.aid, cid=asset.cid)],
            ),
        )
        store.complete(policy, worker, job["id"], outcome)
        store.engine.dispose()

        restarted = Store(settings)
        assert restarted.get(policy, analyst, job["id"])["status"] == "succeeded"
        assert restarted.create(analyst, asset, request, "postgres-integration")["id"] == job["id"]
        assert len(restarted.get(policy, analyst, job["id"], audit=True)) == 3
        restarted.engine.dispose()
    finally:
        metadata.drop_all(store.engine)
        store.engine.dispose()


def test_postgres_stream_events_are_serialized_under_concurrent_publication():
    from kubbiai.stream_models import FinishRun, InvestigationRequest, ModelEvent, PublishEvent
    from kubbiai.stream_store import StreamStore

    assert make_url(URL).database.startswith("kubbiai_test")
    settings = Settings(database_url=URL, mode="production", agent_runtime="codex", agent_model="test-model")
    store = Store(settings)
    store.initialize()
    streams = StreamStore(store)
    policy = Policy.model_validate(demo_policy())
    analyst = Principal(subject="demo-analyst", expires_at=time.time() + 3600)
    agent = Principal(subject="demo-agent", expires_at=time.time() + 3600)
    try:
        run = streams.create(
            policy,
            analyst,
            InvestigationRequest(asset_id="demo-linux-01", question="Test", tools=["inventory.host"]),
            "pg-stream-test",
        )
        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(lambda _: streams.claim(policy, agent, "ZONE01"), range(4)))
        owned = [c for c in claims if c]
        assert len(owned) == 1
        lease = owned[0]["lease_token"]

        def publish(number):
            return streams.publish(
                policy,
                agent,
                run["id"],
                PublishEvent(
                    lease_token=lease,
                    event_key=f"p{number}",
                    event=ModelEvent(kind="message.delta", text=str(number), phase="final_answer"),
                ),
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(publish, range(20)))
        streams.finish(policy, agent, run["id"], FinishRun(lease_token=lease, status="completed"))
        _, events = streams.read(policy, analyst, run["id"])
        assert [e["seq"] for e in events] == list(range(1, 24))
        assert len(streams.read(policy, analyst, run["id"], after=20)[1]) == 3
    finally:
        metadata.drop_all(store.engine)
        store.engine.dispose()


def test_postgres_gateway_code_redemption_and_persistence(tmp_path):
    from cryptography.fernet import Fernet

    from kubbiai.gateway_store import GatewayStore, SessionLimit, hashed
    from kubbiai.gateway_store import metadata as gateway_metadata
    from kubbiai.opencode_setup import demo_gateway_settings

    assert make_url(URL).database.startswith("kubbiai_test")
    (tmp_path / "gateway-key").write_bytes(Fernet.generate_key())
    settings = demo_gateway_settings(tmp_path).model_copy(update={"database_url": URL})
    store = GatewayStore(settings)
    store.initialize()
    try:
        code = store.put("exchange", {"value": "synthetic"}, time.time() + 60)

        def redeem(_):
            try:
                return store.take("exchange", code)
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            assert sum(value is not None for value in pool.map(redeem, range(8))) == 1
        token = store.put("session", {"subject": "analyst", "access_token": "synthetic"}, time.time() + 60)
        store.engine.dispose()
        restarted = GatewayStore(settings)
        assert restarted.read("session", token)["subject"] == "analyst"

        def login(number):
            selected = store if number % 2 else restarted
            try:
                return selected.put_session({"subject": "quota-user"}, time.time() + 60, 3)
            except SessionLimit:
                return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            assert sum(value is not None for value in pool.map(login, range(30))) == 3
        child = restarted.put_session({"subject": "analyst", "parent": hashed(token)}, time.time() + 60, 5)
        nested = restarted.put_session({"subject": "analyst", "parent": hashed(child)}, time.time() + 60, 5)
        store.revoke(token)
        with pytest.raises(ValueError):
            restarted.read("session", nested)
        with pytest.raises(ValueError, match="parent_session_revoked"):
            restarted.put_session({"subject": "analyst", "parent": hashed(child)}, time.time() + 60, 5)
        restarted.engine.dispose()
    finally:
        gateway_metadata.drop_all(store.engine)
        store.engine.dispose()
