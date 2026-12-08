import json

import httpx
import pytest

from kubbiai.falcon import Connection, FalconClient, ToolError
from kubbiai.models import Asset, JobRequest

ASSET = Asset(id="host-1", tenant="client-a", edge="ZONE01", aid="a" * 32, cid="1" * 32, label="host-1")


def client_for(tmp_path, handler):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"client_id": "demo-client", "client_secret": "never-log-this"}))
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    return FalconClient(Connection(region="us-1", cid=ASSET.cid, credential_file=path), client)


def response_host():
    return httpx.Response(
        200,
        json={
            "resources": [
                {"device_id": ASSET.aid, "cid": ASSET.cid, "hostname": "host-1", "api_key": "exclude-this"}
            ]
        },
    )


def oauth_response():
    return httpx.Response(201, json={"access_token": "token-not-for-output", "expires_in": 1800})


@pytest.mark.asyncio
async def test_oauth_cache_and_reduced_host_output(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/oauth2/token":
            assert b"client_secret=never-log-this" in request.content
            return oauth_response()
        assert request.headers["Authorization"] == "Bearer token-not-for-output"
        assert request.url.params["ids"] == ASSET.aid
        return response_host()

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        for _ in range(2):
            result = await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.host"))
            assert result.records[0].hostname == "host-1"
            assert "exclude-this" not in result.model_dump_json()
    assert calls.count("/oauth2/token") == 1


@pytest.mark.asyncio
async def test_credentials_rotation_invalidates_cached_token(tmp_path):
    count = 0

    def handler(request):
        nonlocal count
        if request.url.path == "/oauth2/token":
            count += 1
            return oauth_response()
        return response_host()

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.host"))
        falcon.connection.credential_file.write_text(
            json.dumps({"client_id": "demo-client", "client_secret": "rotated"})
        )
        await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.host"))
    assert count == 2


@pytest.mark.asyncio
async def test_host_from_other_cid_is_rejected(tmp_path):
    def handler(request):
        if request.url.path == "/oauth2/token":
            return oauth_response()
        return httpx.Response(200, json={"resources": [{"device_id": ASSET.aid, "cid": "2" * 32}]})

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.alerts"))


@pytest.mark.asyncio
async def test_alert_query_is_scoped_and_pagination_preserved(tmp_path):
    def handler(request):
        match request.url.path:
            case "/oauth2/token":
                return oauth_response()
            case "/devices/entities/devices/v2":
                return response_host()
            case "/alerts/queries/alerts/v2":
                assert request.url.params["filter"] == f"device.device_id:'{ASSET.aid}'"
                assert request.url.params["offset"] == "0"
                return httpx.Response(
                    200, json={"resources": ["alert-1"], "meta": {"pagination": {"total": 2}}}
                )
            case "/alerts/entities/alerts/v2":
                assert request.method == "POST"
                assert json.loads(request.content) == {"composite_ids": ["alert-1"]}
                return httpx.Response(
                    200,
                    json={
                        "resources": [
                            {
                                "composite_id": "alert-1",
                                "cid": ASSET.cid,
                                "device": {"device_id": ASSET.aid},
                                "name": "Example",
                                "cmdline": "do not return",
                            }
                        ]
                    },
                )
        raise AssertionError(request.url.path)

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        result = await falcon.execute(
            ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.alerts", limit=1)
        )
    assert result.next_cursor == "1"
    assert result.records[0].id == "alert-1"
    assert "cmdline" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_vulnerability_scope_is_checked_for_each_record(tmp_path):
    def handler(request):
        if request.url.path == "/oauth2/token":
            return oauth_response()
        if request.url.path == "/devices/entities/devices/v2":
            return response_host()
        assert request.url.params["filter"] == f"aid:'{ASSET.aid}'"
        return httpx.Response(200, json={"resources": [{"id": "v1", "aid": "b" * 32, "cid": ASSET.cid}]})

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        with pytest.raises(ToolError, match="scope_mismatch"):
            await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.vulnerabilities"))


@pytest.mark.asyncio
async def test_single_401_refresh(tmp_path):
    count = {"token": 0, "host": 0}

    def handler(request):
        if request.url.path == "/oauth2/token":
            count["token"] += 1
            return oauth_response()
        count["host"] += 1
        return httpx.Response(401) if count["host"] == 1 else response_host()

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.host"))
    assert count == {"token": 2, "host": 2}


@pytest.mark.asyncio
async def test_rate_limit_retries_are_bounded(tmp_path):
    count = 0

    def handler(request):
        nonlocal count
        if request.url.path == "/oauth2/token":
            return oauth_response()
        count += 1
        return httpx.Response(429, headers={"Retry-After": "0"}, text="secret upstream detail")

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        with pytest.raises(ToolError, match="rate_limited") as error:
            await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.host"))
    assert count == 3
    assert "secret" not in str(error.value)


@pytest.mark.asyncio
async def test_redirect_is_not_followed(tmp_path):
    def handler(request):
        if request.url.path == "/oauth2/token":
            return oauth_response()
        return httpx.Response(302, headers={"Location": "https://untrusted.example.invalid/"})

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        with pytest.raises(ToolError, match="upstream_error"):
            await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.host"))


@pytest.mark.asyncio
async def test_response_size_is_bounded(tmp_path):
    def handler(request):
        return (
            oauth_response()
            if request.url.path == "/oauth2/token"
            else httpx.Response(200, content=b"x" * 2_000_001)
        )

    falcon = client_for(tmp_path, handler)
    async with falcon.client:
        with pytest.raises(ToolError, match="invalid_response"):
            await falcon.execute(ASSET, JobRequest(asset_id=ASSET.id, tool="crowdstrike.host"))
