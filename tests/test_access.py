import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization

from tests.conftest import claim, edit_policy, headers, submit


def test_requires_authentication(environment):
    client = environment["client"]
    assert client.get("/healthz").status_code == 200
    for path in ("/v1/assets", "/v1/tools", "/v1/jobs/unknown"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer fake"}).status_code == 401


@pytest.mark.parametrize(
    "change",
    [
        {"aud": "another-service"},
        {"iss": "https://attacker.invalid"},
        {"exp": 1},
        {"iat": int(time.time()) + 3600},
        {"sub": "missing-user"},
    ],
)
def test_invalid_jwt_claims_are_rejected(environment, change):
    token = (environment["root"] / "analyst.token").read_text()
    data = jwt.decode(token, options={"verify_signature": False})
    data.update(change)
    key = serialization.load_pem_private_key((environment["root"] / "private.pem").read_bytes(), None)
    token = jwt.encode(data, key, algorithm="RS256", headers={"kid": "kubbiai-demo"})
    response = environment["client"].get("/v1/assets", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert token not in response.text


def test_wrong_algorithm_rejected(environment):
    token = jwt.encode({"sub": "demo-analyst"}, "x" * 40, algorithm="HS256", headers={"kid": "kubbiai-demo"})
    assert (
        environment["client"].get("/v1/assets", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )


def test_tenant_and_edge_isolation(environment):
    result = environment["client"].get("/v1/assets", headers=headers(environment)).json()
    assert [a["id"] for a in result["assets"]] == ["demo-linux-01"]
    assert submit(environment, asset="demo-linux-02").status_code == 404
    created = submit(environment).json()
    assert (
        environment["client"]
        .get(f"/v1/jobs/{created['id']}", headers=headers(environment, "other"))
        .status_code
        == 404
    )
    assert claim(environment, "ZONE02").status_code == 404
    assert submit(environment, name="worker").status_code == 404
    assert (
        environment["client"]
        .post("/v1/worker/claim", json={"edge": "ZONE01"}, headers=headers(environment))
        .status_code
        == 404
    )


def test_no_caller_supplied_scope_or_commands(environment):
    base = {"asset_id": "demo-linux-01", "tool": "crowdstrike.host"}
    auth = {**headers(environment), "Idempotency-Key": "validation-test"}
    for extra in (
        {"tenant": "demo-b"},
        {"command": "id"},
        {"url": "http://example.invalid"},
        {"filter": "*"},
        {"lease_token": "secret-example"},
    ):
        response = environment["client"].post("/v1/jobs", json={**base, **extra}, headers=auth)
        assert response.status_code == 422
        assert "secret-example" not in response.text
    for tool in ("crowdstrike.rtr", "shell", "crowdstrike.delete"):
        assert submit(environment, tool=tool).status_code == 422


def test_corrupted_policy_fails_closed(environment):
    (environment["root"] / "policy.json").write_text("bad json")
    assert environment["client"].get("/v1/assets", headers=headers(environment)).status_code == 503


def test_revoked_requester_cannot_trigger_queued_work(environment):
    created = submit(environment).json()
    edit_policy(environment, lambda p: p["identities"]["demo-analyst"].update(enabled=False))
    assert claim(environment).status_code == 204
    with environment["app"].state.store.engine.connect() as connection:
        from sqlalchemy import select

        from kubbiai.store import jobs

        row = connection.execute(select(jobs).where(jobs.c.id == created["id"])).mappings().one()
        assert row["status"] == "failed"
        assert row["error"] == "policy_denied"


def test_changed_asset_mapping_invalidates_job(environment):
    submit(environment)
    edit_policy(environment, lambda p: p["assets"][0].update(aid="c" * 32))
    assert claim(environment).status_code == 204


def test_claim_grants_do_not_form_cross_product(environment):
    def change(policy):
        policy["identities"]["demo-worker"]["grants"].append(
            {"tenant": "demo-b", "edge": "ZONE02", "roles": ["worker"]}
        )
        policy["identities"]["demo-other"]["grants"].append(
            {"tenant": "demo-b", "edge": "ZONE01", "roles": ["analyst"]}
        )
        policy["assets"].append(
            {
                "id": "cross",
                "tenant": "demo-b",
                "edge": "ZONE01",
                "aid": "c" * 32,
                "cid": "2" * 32,
                "label": "cross",
            }
        )

    edit_policy(environment, change)
    assert submit(environment, asset="cross", name="other").status_code == 202
    assert claim(environment).status_code == 204


def test_client_roles_are_not_authority(environment):
    path = environment["root"]
    claims = jwt.decode((path / "other.token").read_text(), options={"verify_signature": False})
    claims.update(roles=["admin"], tenant="demo-a", edges=["ZONE01"])
    token = jwt.encode(
        claims, (path / "private.pem").read_bytes(), algorithm="RS256", headers={"kid": "kubbiai-demo"}
    )
    result = environment["client"].get("/v1/assets", headers={"Authorization": f"Bearer {token}"}).json()
    assert result["assets"][0]["tenant"] == "demo-b"


def test_audit_and_public_job_exclude_lease_and_tokens(environment):
    created = submit(environment).json()
    owned = claim(environment).json()
    public = environment["client"].get(f"/v1/jobs/{created['id']}", headers=headers(environment))
    audit = environment["client"].get(f"/v1/jobs/{created['id']}/events", headers=headers(environment))
    assert [e["event"] for e in audit.json()["events"]] == ["job.created", "job.claimed"]
    data = public.text + audit.text
    assert owned["lease_token"] not in data
    assert (environment["root"] / "analyst.token").read_text() not in data
    assert "Authorization" not in json.dumps(created)


def test_plain_http_api_url_only_for_in_cluster_service():
    from kubbiai.config import Settings

    base = {"mode": "production"}
    assert Settings(**base, api_url="http://harness-api.harness-dev.svc:8080").api_url.startswith("http://")
    for url in (
        "http://harness-api.example.com",
        "http://169.254.169.254",
        "http://harness-api.svc.evil.com",
    ):
        with pytest.raises(ValueError, match="HTTPS is required"):
            Settings(**base, api_url=url)
