import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import update

from kubbiai.auth import Authenticator
from kubbiai.models import Asset, HostRecord, ToolResult
from kubbiai.policy import PolicyStore
from kubbiai.store import jobs
from tests.conftest import claim, headers, submit


def outcome(owned):
    asset = Asset.model_validate(owned["asset"])
    return {
        "lease_token": owned["lease_token"],
        "result": ToolResult(
            source="demo",
            observed_at=time.time(),
            records=[HostRecord(aid=asset.aid, cid=asset.cid)],
        ).model_dump(),
    }


def test_idempotency_reuses_same_job_and_rejects_conflicting_payload(environment):
    first = submit(environment)
    second = submit(environment)
    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert submit(environment, tool="crowdstrike.alerts").status_code == 409


def test_completed_job_and_completion_retry(environment):
    job = submit(environment).json()
    owned = claim(environment).json()
    endpoint = f"/v1/worker/jobs/{job['id']}/complete"
    body = outcome(owned)
    assert (
        environment["client"].post(endpoint, json=body, headers=headers(environment, "worker")).status_code
        == 200
    )
    assert (
        environment["client"].post(endpoint, json=body, headers=headers(environment, "worker")).status_code
        == 200
    )
    assert claim(environment).status_code == 204
    result = environment["client"].get(f"/v1/jobs/{job['id']}", headers=headers(environment)).json()
    assert result["status"] == "succeeded"
    body["result"]["observed_at"] += 1
    assert (
        environment["client"].post(endpoint, json=body, headers=headers(environment, "worker")).status_code
        == 409
    )


def test_stale_lease_cannot_complete_new_attempt(environment):
    job = submit(environment).json()
    first = claim(environment).json()
    assert claim(environment).status_code == 204
    with environment["app"].state.store.engine.begin() as connection:
        connection.execute(
            update(jobs).where(jobs.c.id == job["id"]).values(lease_expires_at=time.time() - 1)
        )
    second = claim(environment).json()
    assert second["lease_token"] != first["lease_token"]
    endpoint = f"/v1/worker/jobs/{job['id']}/complete"
    assert (
        environment["client"]
        .post(endpoint, json=outcome(first), headers=headers(environment, "worker"))
        .status_code
        == 409
    )
    assert (
        environment["client"]
        .post(endpoint, json=outcome(second), headers=headers(environment, "worker"))
        .status_code
        == 200
    )


def test_mismatched_result_cannot_be_persisted(environment):
    job = submit(environment).json()
    owned = claim(environment).json()
    body = outcome(owned)
    body["result"]["records"][0]["cid"] = "f" * 32
    response = environment["client"].post(
        f"/v1/worker/jobs/{job['id']}/complete", json=body, headers=headers(environment, "worker")
    )
    assert response.status_code == 404


def test_expired_jobs_do_not_execute(environment):
    job = submit(environment).json()
    with environment["app"].state.store.engine.begin() as connection:
        connection.execute(update(jobs).where(jobs.c.id == job["id"]).values(expires_at=time.time() - 1))
    assert claim(environment).status_code == 204
    assert (
        environment["client"].get(f"/v1/jobs/{job['id']}", headers=headers(environment)).json()["status"]
        == "expired"
    )


def test_max_attempts_is_bounded(environment):
    job = submit(environment).json()
    for _ in range(3):
        assert claim(environment).status_code == 200
        with environment["app"].state.store.engine.begin() as connection:
            connection.execute(
                update(jobs).where(jobs.c.id == job["id"]).values(lease_expires_at=time.time() - 1)
            )
    assert claim(environment).status_code == 204
    assert (
        environment["client"].get(f"/v1/jobs/{job['id']}", headers=headers(environment)).json()["status"]
        == "expired"
    )


def test_concurrent_claims_have_one_owner(environment):
    submit(environment)
    settings = environment["settings"]
    principal = Authenticator(settings).verify((environment["root"] / "worker.token").read_text())
    policy = PolicyStore(settings.policy_file).load()
    store = environment["app"].state.store
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: store.claim(policy, principal, "ZONE01"), range(4)))
    assert sum(result is not None for result in results) == 1
