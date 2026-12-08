import json

import httpx
import pytest

from kubbiai.connectors import inventory
from kubbiai.errors import ToolError
from kubbiai.models import JobRequest
from tests.test_integrations import ASSET, make_client


def host_frame(**relations):
    return {
        "hostname": ASSET.hostname,
        "edge": {"name": ASSET.edge},
        "cmdb_info": {"id": ASSET.inventory_id},
        **relations,
    }


def host_response(frame):
    return httpx.Response(200, json={"data": {"hosts": [frame]}})


@pytest.mark.asyncio
async def test_host_context_contains_business_context_and_source_presence(tmp_path):
    frame = host_frame(openaudit_info={"hostname": "host-1"}, edr_host=None)
    frame["cmdb_info"].update(
        team="SOC",
        datacenter="ZONE01",
        impact="critical",
        product="ERP",
        product_version="1",
        updated_at="2026-10-08T00:00:00Z",
    )
    client = make_client(tmp_path, "inventory", lambda _: host_response(frame))
    async with client.http:
        result = await inventory.lookup_host(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.host")
        )
    record = result.records[0]
    assert record.impact == "critical" and record.team == "SOC" and record.product == "ERP"
    assert record.has_openaudit is True and record.has_edr is False
    assert record.cmdb_updated_at == "2026-10-08T00:00:00Z"


@pytest.mark.asyncio
async def test_software_paginates_in_graphql_and_preserves_collection_age(tmp_path):
    def handler(request):
        body = json.loads(request.content)
        assert body["operationName"] == "HarnessSoftware"
        assert body["variables"] == {"hostname": "host-1", "offset": 5, "take": 2}
        return host_response(
            host_frame(
                openaudit_info={
                    "hostname": "host-1",
                    "last_seen": "2026-10-01",
                    "products": [
                        {"product": "P1", "vendor": "V", "version": "1", "cpe": ""},
                        {"product": "P2", "vendor": "V", "version": "2"},
                    ],
                }
            )
        )

    client = make_client(tmp_path, "inventory", handler)
    async with client.http:
        result = await inventory.software(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.software", limit=1, cursor="5")
        )
    assert len(result.records) == 1 and result.next_cursor == "6"
    assert result.records[0].collected_at == "2026-10-01"
    assert result.records[0].cpe == ""


@pytest.mark.asyncio
async def test_vulnerability_query_requires_exact_installed_product(tmp_path):
    parameters = {"product": "App", "vendor": "Vendor", "version": "1.0"}

    def handler(request):
        body = json.loads(request.content)
        assert body["operationName"] == "HarnessVulnerabilities"
        assert all(body["variables"][key] == value for key, value in parameters.items())
        return host_response(
            host_frame(
                openaudit_info={
                    "hostname": "host-1",
                    "products": [
                        {
                            **parameters,
                            "vulnerabilities": [
                                {
                                    "vulnId": "DEMO-CVE",
                                    "severity": "high",
                                    "source": "NVD",
                                    "cvssV3BaseScore": 8.1,
                                    "epssScore": 0.03,
                                }
                            ],
                        }
                    ],
                }
            )
        )

    client = make_client(tmp_path, "inventory", handler)
    async with client.http:
        result = await inventory.vulnerabilities(
            client,
            ASSET,
            JobRequest(asset_id=ASSET.id, tool="inventory.vulnerabilities", parameters=parameters),
        )
    assert result.records[0].source_catalog == "NVD"
    assert result.records[0].cvss_v3 == 8.1
    assert "não comprova" in result.notes[0]


@pytest.mark.asyncio
async def test_vulnerability_of_another_version_is_rejected(tmp_path):
    parameters = {"product": "App", "vendor": "Vendor", "version": "1.0"}
    frame = host_frame(
        openaudit_info={
            "hostname": "host-1",
            "products": [
                {**parameters, "version": "2.0", "vulnerabilities": []},
            ],
        }
    )
    client = make_client(tmp_path, "inventory", lambda _: host_response(frame))
    async with client.http:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await inventory.vulnerabilities(
                client,
                ASSET,
                JobRequest(asset_id=ASSET.id, tool="inventory.vulnerabilities", parameters=parameters),
            )


@pytest.mark.asyncio
async def test_security_distinguishes_missing_and_present_sources(tmp_path):
    frame = host_frame(
        edr_host={
            "hostname": "host-1",
            "device_id": "a" * 32,
            "status": "normal",
            "last_seen": "2026-10-07",
            "agent_version": "1",
            "groups": [{"name": "SOC"}],
            "policies": [{"name": "prevention", "enabled": False}],
        },
        openaudit_info=None,
        threatlocker_computer=None,
    )
    client = make_client(tmp_path, "inventory", lambda _: host_response(frame))
    async with client.http:
        result = await inventory.security(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.security")
        )
    assert [record.present for record in result.records] == [True, False, False]
    assert "enabled=False" in result.records[0].policies[0]
    assert result.records[0].last_seen == "2026-10-07"


@pytest.mark.asyncio
async def test_security_reports_capped_policy_context(tmp_path):
    frame = host_frame(
        edr_host={
            "hostname": "host-1",
            "device_id": "a" * 32,
            "groups": [],
            "policies": [{"name": f"P{i}", "enabled": True} for i in range(21)],
        }
    )
    client = make_client(tmp_path, "inventory", lambda _: host_response(frame))
    async with client.http:
        result = await inventory.security(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.security")
        )
    assert result.truncated and len(result.records[0].policies) == 20


def vm_frame():
    return host_frame(
        cloud_vm={
            "hostname": "host-1",
            "virtual_machine_id": "vm-1",
            "topology_id": "10",
            "c_code": "C1",
            "t_code": "T1",
            "private_ip": "192.0.2.10",
            "provider": "vmware",
            "cloudTopologiesHasCloudVm": [{"topology_id": "10", "c_code": "C1", "topology_name": "ERP"}],
        }
    )


@pytest.mark.asyncio
async def test_topology_includes_only_ancestors_of_the_host(tmp_path):
    client = make_client(tmp_path, "inventory", lambda _: host_response(vm_frame()))
    async with client.http:
        result = await inventory.topology(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.topology")
        )
    assert [r.kind for r in result.records] == ["vm", "topology"]
    assert result.records[1].id == "10" and result.records[0].provider == "vmware"


@pytest.mark.asyncio
async def test_topology_rejects_ancestor_of_another_customer(tmp_path):
    frame = vm_frame()
    frame["cloud_vm"]["cloudTopologiesHasCloudVm"][0]["c_code"] = "OTHER"
    client = make_client(tmp_path, "inventory", lambda _: host_response(frame))
    async with client.http:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await inventory.topology(client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.topology"))


@pytest.mark.asyncio
async def test_network_does_not_export_rules_of_other_edges(tmp_path):
    frame = host_frame()
    frame["cmdb_info"]["hasIpAddress"] = [
        {
            "ip": "192.0.2.10",
            "port": 443,
            "firewallRules": [
                {"name": "our-rule", "action": "allow", "disabled": "false", "edge": [{"name": "ZONE01"}]},
                {"name": "private-other-edge", "action": "allow", "edge": [{"name": "ZONE02"}]},
            ],
        }
    ]
    client = make_client(tmp_path, "inventory", lambda _: host_response(frame))
    async with client.http:
        result = await inventory.network(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.network")
        )
    assert "our-rule" in result.records[0].firewall_rules[0]
    assert "private-other-edge" not in result.model_dump_json()
    assert result.truncated and not result.records[0].rules_complete


@pytest.mark.asyncio
@pytest.mark.parametrize("customer", ["C1", "OTHER"])
async def test_exposure_checks_customer_codes_and_preserves_observation_type(tmp_path, customer):
    calls = []

    def handler(request):
        name = json.loads(request.content)["operationName"]
        calls.append(name)
        if name == "HarnessHost":
            return host_response(vm_frame())
        return httpx.Response(
            200,
            json={
                "data": {
                    "hostVulnerabilities": [
                        {
                            "hostname": "host-1",
                            "ccode": customer,
                            "tcode": "T1",
                            "nessusVulns": [
                                {
                                    "name": "Observed scanner finding",
                                    "severity": "high",
                                    "cve": "DEMO-CVE",
                                    "pluginId": "1",
                                    "ip": "192.0.2.10",
                                    "port": 443,
                                    "protocol": "tcp",
                                }
                            ],
                        }
                    ]
                }
            },
        )

    client = make_client(tmp_path, "inventory", handler)
    async with client.http:
        request = JobRequest(asset_id=ASSET.id, tool="inventory.exposure")
        if customer == "OTHER":
            with pytest.raises(ToolError, match="scope_mismatch"):
                await inventory.exposure(client, ASSET, request)
        else:
            result = await inventory.exposure(client, ASSET, request)
            assert result.records[0].type == "inventory_exposure"
            assert "Nessus" in result.notes[0]
    assert calls == ["HarnessHost", "HarnessExposure"]


@pytest.mark.asyncio
async def test_exposure_does_not_query_when_anchor_is_unauthorized(tmp_path):
    calls = []

    def handler(request):
        calls.append(json.loads(request.content)["operationName"])
        frame = vm_frame()
        frame["cmdb_info"]["id"] = "another-asset"
        return host_response(frame)

    client = make_client(tmp_path, "inventory", handler)
    async with client.http:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await inventory.exposure(client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.exposure"))
    assert calls == ["HarnessHost"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["software", "vulnerabilities", "topology", "exposure"])
async def test_missing_relations_are_explained_as_missing_evidence(tmp_path, tool):
    client = make_client(tmp_path, "inventory", lambda _: host_response(host_frame()))
    parameters = {"product": "App", "vendor": "V", "version": "1"} if tool == "vulnerabilities" else {}
    async with client.http:
        result = await getattr(inventory, tool)(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory." + tool, parameters=parameters)
        )
    assert result.records == [] and result.notes


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["software", "vulnerabilities", "security", "topology", "network"])
async def test_every_inventory_view_checks_the_cmdb_anchor(tmp_path, tool):
    frame = host_frame()
    frame["edge"]["name"] = "ZONE02"
    client = make_client(tmp_path, "inventory", lambda _: host_response(frame))
    parameters = {"product": "App", "vendor": "V", "version": "1"} if tool == "vulnerabilities" else {}
    async with client.http:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await getattr(inventory, tool)(
                client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory." + tool, parameters=parameters)
            )
