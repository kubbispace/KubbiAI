import json

import httpx
import pytest
from pydantic import ValidationError

from kubbiai.connectors import cloudflare, elk, inventory
from kubbiai.connectors.http import ServiceClient, ServiceConnection, ServiceFactory
from kubbiai.errors import ToolError
from kubbiai.models import Asset, JobRequest

ASSET = Asset(
    id="asset-1",
    tenant="tenant-a",
    edge="ZONE01",
    label="host-1",
    hostname="host-1",
    inventory_id="cmdb-001",
    ip_address="192.0.2.10",
)


def make_client(tmp_path, provider, handler):
    credential_file = tmp_path / f"{provider}-credentials.json"
    credential_file.write_text(json.dumps({"scheme": "Bearer", "value": f"{provider}-private-token"}))
    connection = ServiceConnection(
        provider=provider,
        tenant=ASSET.tenant,
        edge=ASSET.edge,
        base_url="https://service.example.invalid/base",
        credential_file=credential_file,
        indices=["tenant-a-logs"],
        space="tenant-a",
        scope_tag="tenant-a:ZONE01",
    )
    return ServiceClient(
        connection, httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    )


def hit(*, tenant="tenant-a", edge="ZONE01", host="host-1", flattened=False):
    source = {
        "labels": {"tenant_id": tenant, "edge": edge},
        "host": {"name": host},
        "@timestamp": "2026-10-08T12:00:00Z",
        "message": "Failed login",
        "log": {"level": "warning"},
        "authorization": "should-not-leave-connector",
    }
    if flattened:
        source["labels.tenant_id"] = source.pop("labels")["tenant_id"]
        source["labels.edge"] = edge
        source["host.name"] = source.pop("host")["name"]
    return {"_id": "event-1", "_source": source}


@pytest.mark.asyncio
async def test_inventory_uses_fixed_query_variables_and_checks_cmdb(tmp_path):
    def handler(request):
        assert request.url.path == "/base/graphql"
        body = json.loads(request.content)
        assert body["query"] == inventory.HOST_QUERY
        assert body["variables"] == {"hostname": "host-1"}
        assert request.headers["Authorization"] == "Bearer inventory-private-token"
        return httpx.Response(
            200,
            json={
                "data": {
                    "hosts": [
                        {
                            "hostname": "host-1",
                            "edge": {"name": "ZONE01"},
                            "cmdb_info": {"id": "cmdb-001", "company_name": "Synthetic", "team": "soc"},
                            "edr_host": None,
                        }
                    ]
                }
            },
        )

    client = make_client(tmp_path, "inventory", handler)
    async with client.http:
        result = await inventory.lookup_host(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.host")
        )
    assert result.records[0].inventory_id == "cmdb-001"
    assert result.records[0].team == "soc"


@pytest.mark.asyncio
async def test_inventory_rejects_hostname_collision(tmp_path):
    client = make_client(
        tmp_path,
        "inventory",
        lambda _: httpx.Response(
            200,
            json={
                "data": {
                    "hosts": [
                        {
                            "hostname": "host-1",
                            "edge": {"name": "ZONE01"},
                            "cmdb_info": {"id": "other-customer-asset"},
                        },
                    ]
                }
            },
        ),
    )
    async with client.http:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await inventory.lookup_host(client, ASSET, JobRequest(asset_id=ASSET.id, tool="inventory.host"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data,found",
    [
        (None, False),
        ({}, False),
        (
            {"ip_address": "192.0.2.10", "mode": "block", "blocked_zones": ["ZONE01", "ZONE02"]},
            True,
        ),
    ],
)
async def test_cloudflare_projects_only_requested_zone(tmp_path, data, found):
    def handler(request):
        assert request.url.path == "/base/v4/zones/firewall/access_rules/rules/192.0.2.10"
        return httpx.Response(200, json={"error": False, "data": data})

    client = make_client(tmp_path, "cloudflare", handler)
    async with client.http:
        result = await cloudflare.lookup_ip_rule(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="cloudflare.ip_rule")
        )
    assert result.records[0].found is found
    assert "ZONE02" not in result.model_dump_json()
    if found:
        assert result.records[0].blocked_on_zone is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool,provider,path",
    [
        ("elk.logs", "elasticsearch", "/base/tenant-a-logs/_search"),
        ("elk.alerts", "kibana", "/base/s/tenant-a/api/detection_engine/signals/search"),
    ],
)
async def test_elk_search_goes_direct_with_mandatory_scope(tmp_path, tool, provider, path):
    def handler(request):
        assert request.url.path == path
        assert request.headers["Authorization"] == f"Bearer {provider}-private-token"
        body = json.loads(request.content)
        filters = body["query"]["bool"]["filter"]
        assert {"term": {"host.name": "host-1"}} in filters
        assert {"term": {"labels.tenant_id": "tenant-a"}} in filters
        assert {"term": {"labels.edge": "ZONE01"}} in filters
        assert {"match_phrase": {"message": "failed login"}} in filters
        assert body["size"] == 1
        assert body["timeout"] == "10s"
        assert "authorization" not in body["_source"]
        return httpx.Response(
            200,
            json={
                "timed_out": False,
                "_shards": {"failed": 0},
                "hits": {"total": {"value": 2, "relation": "eq"}, "hits": [hit(flattened=True)]},
            },
        )

    client = make_client(tmp_path, provider, handler)
    async with client.http:
        result = await elk.search_logs(
            client,
            ASSET,
            JobRequest(asset_id=ASSET.id, tool=tool, limit=1, parameters={"text": "failed login"}),
        )
    assert result.source == provider
    assert result.next_cursor == "1"
    assert result.records[0].message == "Failed login"
    assert "should-not-leave-connector" not in result.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("overrides", [{"tenant": "another"}, {"edge": "ZONE02"}, {"host": "another"}])
async def test_elk_rechecks_document_scope_even_if_upstream_ignores_filter(tmp_path, overrides):
    client = make_client(
        tmp_path,
        "elasticsearch",
        lambda _: httpx.Response(
            200,
            json={
                "hits": {"total": 1, "hits": [hit(**overrides)]},
            },
        ),
    )
    async with client.http:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await elk.search_logs(client, ASSET, JobRequest(asset_id=ASSET.id, tool="elk.logs"))


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [{"timed_out": True}, {"_shards": {"failed": 1}}])
async def test_elk_partial_failure_is_not_reported_as_complete(tmp_path, extra):
    client = make_client(
        tmp_path,
        "elasticsearch",
        lambda _: httpx.Response(
            200,
            json={
                "hits": {"hits": [hit()]},
                **extra,
            },
        ),
    )
    async with client.http:
        with pytest.raises(ToolError, match="upstream_timeout"):
            await elk.search_logs(client, ASSET, JobRequest(asset_id=ASSET.id, tool="elk.logs"))


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["elk.rules", "elk.cases"])
async def test_kibana_lists_use_space_and_scope_tag(tmp_path, tool):
    def handler(request):
        assert request.url.path.startswith("/base/s/tenant-a/api/")
        if tool == "elk.rules":
            assert request.url.params["filter"] == 'alert.attributes.tags:"tenant-a:ZONE01"'
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "data": [
                        {"id": "r1", "name": "Example", "enabled": True, "tags": ["tenant-a:ZONE01"]},
                    ],
                },
            )
        assert request.url.path.endswith("/cases/_find")
        assert request.url.params["tags"] == "tenant-a:ZONE01"
        return httpx.Response(
            200,
            json={
                "total": 1,
                "cases": [
                    {"id": "c1", "title": "Example", "status": "open", "tags": ["tenant-a:ZONE01"]},
                ],
            },
        )

    client = make_client(tmp_path, "kibana", handler)
    async with client.http:
        function = elk.list_rules if tool == "elk.rules" else elk.list_cases
        result = await function(client, ASSET, JobRequest(asset_id=ASSET.id, tool=tool))
    assert len(result.records) == 1


@pytest.mark.asyncio
async def test_kibana_refuses_unscoped_rules(tmp_path):
    client = make_client(
        tmp_path,
        "kibana",
        lambda _: httpx.Response(
            200,
            json={
                "total": 1,
                "data": [
                    {"id": "r1", "name": "Other tenant", "enabled": True, "tags": []},
                ],
            },
        ),
    )
    async with client.http:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await elk.list_rules(client, ASSET, JobRequest(asset_id=ASSET.id, tool="elk.rules"))


@pytest.mark.asyncio
async def test_integration_binding_does_not_fall_back_to_another_edge(tmp_path):
    client = make_client(tmp_path, "inventory", lambda _: pytest.fail("must not call network"))
    path = tmp_path / "integrations.json"
    binding = client.connection.model_dump(mode="json")
    binding["edge"] = "ZONE02"
    path.write_text(json.dumps({"bindings": [binding]}))
    async with client.http:
        with pytest.raises(ToolError, match="policy_denied"):
            ServiceFactory(path, client.http).for_asset("inventory", ASSET)


@pytest.mark.parametrize("indices", [["*"], ["_all"], ["logs*,secret*"], ["../other"]])
def test_elasticsearch_index_targets_are_explicit(tmp_path, indices):
    with pytest.raises(ValidationError):
        ServiceConnection(
            provider="elasticsearch",
            tenant="tenant-a",
            edge="ZONE01",
            base_url="https://example.invalid",
            credential_file=tmp_path / "token",
            indices=indices,
        )


@pytest.mark.asyncio
async def test_service_redirect_does_not_forward_credentials(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://untrusted.example.invalid"})

    client = make_client(tmp_path, "cloudflare", handler)
    async with client.http:
        with pytest.raises(ToolError, match="upstream_error"):
            await client.read("GET", "/v4/zones/firewall/access_rules/rules/192.0.2.10")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_service_token_rotation_and_graphql_errors_are_not_leaked(tmp_path):
    observed = []

    def handler(request):
        observed.append(request.headers["Authorization"])
        return httpx.Response(200, json={"errors": [{"message": "private upstream diagnostic"}]})

    client = make_client(tmp_path, "inventory", handler)
    async with client.http:
        for token in ("first", "rotated"):
            client.connection.credential_file.write_text(json.dumps({"scheme": "Bearer", "value": token}))
            with pytest.raises(ToolError, match="upstream_error") as error:
                await client.read("POST", "/graphql", json={"query": inventory.HOST_QUERY})
            assert "private" not in str(error.value)
    assert observed == ["Bearer first", "Bearer rotated"]


@pytest.mark.asyncio
async def test_elk_reports_window_limit_instead_of_claiming_complete_results(tmp_path):
    client = make_client(
        tmp_path,
        "elasticsearch",
        lambda _: httpx.Response(
            200,
            json={
                "hits": {"total": {"value": 10000, "relation": "gte"}, "hits": [hit() for _ in range(100)]},
            },
        ),
    )
    async with client.http:
        result = await elk.search_logs(
            client, ASSET, JobRequest(asset_id=ASSET.id, tool="elk.logs", limit=100, cursor="9900")
        )
    assert result.truncated is True
    assert result.next_cursor is None


@pytest.mark.asyncio
async def test_missing_cloudflare_payload_is_not_an_absent_rule(tmp_path):
    client = make_client(tmp_path, "cloudflare", lambda _: httpx.Response(200, json={"error": False}))
    async with client.http:
        with pytest.raises(ToolError, match="invalid_response"):
            await cloudflare.lookup_ip_rule(
                client, ASSET, JobRequest(asset_id=ASSET.id, tool="cloudflare.ip_rule")
            )
