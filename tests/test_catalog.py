from kubbiai.catalog import TOOLS
from kubbiai.models import HostRecord, ToolResult
from tests.conftest import claim, edit_policy, headers, submit


def test_tool_discovery_reflects_explicit_permissions(environment):
    def change(policy):
        policy["identities"]["demo-analyst"]["grants"][0]["tools"] = ["elk.logs", "inventory.host"]

    edit_policy(environment, change)
    response = environment["client"].get("/v1/tools", headers=headers(environment))
    tools = response.json()["tools"]
    assert {t["name"] for t in tools} == {"elk.logs", "inventory.host"}
    logs = next(t for t in tools if t["name"] == "elk.logs")
    assert "lookback_minutes" in logs["parameters_schema"]["properties"]
    assert logs["input_schema"]["properties"]["tool"]["const"] == "elk.logs"
    assert submit(environment, tool="crowdstrike.host").status_code == 404


def test_legacy_grants_do_not_silently_gain_new_integrations(environment):
    def change(policy):
        del policy["identities"]["demo-analyst"]["grants"][0]["tools"]

    edit_policy(environment, change)
    tools = environment["client"].get("/v1/tools", headers=headers(environment)).json()["tools"]
    assert all(t["name"].startswith("crowdstrike.") for t in tools)
    assert submit(environment, tool="elk.logs").status_code == 404


def test_asset_without_crowdstrike_is_supported(environment):
    def change(policy):
        policy["assets"][0].pop("aid")
        policy["assets"][0].pop("cid")

    edit_policy(environment, change)
    assert submit(environment, tool="inventory.host").status_code == 202
    assert submit(environment, tool="crowdstrike.host", key="another-key").status_code == 404


def test_tool_permissions_are_enforced_on_worker_claim(environment):
    edit_policy(
        environment, lambda p: p["identities"]["demo-worker"]["grants"][0].update(tools=["inventory.host"])
    )
    assert submit(environment, tool="elk.logs", key="elk-log-job").status_code == 202
    accepted = submit(environment, tool="inventory.host", key="inventory-job").json()
    assert claim(environment).json()["id"] == accepted["id"]
    assert claim(environment).status_code == 204


def test_invalid_tool_parameters_fail_before_dispatch(environment):
    for params in (
        {"query": {"match_all": {}}},
        {"lookback_minutes": 1441},
        {"indices": ["*"]},
        {"text": "x" * 129},
    ):
        assert submit(environment, tool="elk.logs", parameters=params).status_code == 422
    assert (
        submit(environment, tool="inventory.host", parameters={"hostname": "another-host"}).status_code == 422
    )
    assert submit(environment, tool="workers.job", parameters={"job_id": "unknown-job"}).status_code == 422


def test_result_from_another_connector_is_rejected(environment):
    job = submit(environment, tool="elk.logs").json()
    owned = claim(environment).json()
    result = ToolResult(source="crowdstrike", observed_at=1, records=[HostRecord(aid="a" * 32, cid="1" * 32)])
    response = environment["client"].post(
        f"/v1/worker/jobs/{job['id']}/complete",
        json={"lease_token": owned["lease_token"], "result": result.model_dump()},
        headers=headers(environment, "worker"),
    )
    assert response.status_code == 404


def test_catalog_covers_registered_integrations(environment):
    discovered = environment["client"].get("/v1/tools", headers=headers(environment)).json()["tools"]
    assert {t["name"] for t in discovered} == set(TOOLS)
