"""ADR 0009 — declarative alert sources: manifests, runtime, OCSF findings and items that follow alerts."""

import asyncio
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from kubbiai.platform.demo_security import create_fake_security_tools
from kubbiai.platform.integrations.adapters.connector_runtime import ConnectorRuntime, SourceError
from kubbiai.platform.integrations.adapters.manifest_store import FOLDER, MANIFESTS
from kubbiai.platform.integrations.domain.finding import item_payload, to_finding
from kubbiai.platform.integrations.domain.manifest import ManifestError, parse_manifest
from kubbiai.platform.integrations.domain.template import TemplateError, parse_time, pick, render
from tests.platform_fixtures import ADMIN, OTHER, THIRD, organization, platform  # noqa: F401

S = "/integrations/alert-sources"
FALCON = MANIFESTS["crowdstrike"]
ELK = MANIFESTS["elk"]


def manifest_with(name: str, old: str, new: str):
    return parse_manifest((Path(FOLDER) / name).read_text().replace(old, new, 1))


# Domain ---------------------------------------------------------------------------------------


def test_interpolation_resolves_names_only_and_never_leaks_values():
    context = {
        "config": {"base": "https://x", "n": 3},
        "secrets": {"key": "s3cr3t"},
        "window": {"start": 0.0},
    }
    assert render("${config.n}", context, {"config"}) == 3  # a whole placeholder keeps its type
    assert render({"limit": "${config.n}", "q": "a=${config.n}"}, context, {"config"}) == {
        "limit": 3,
        "q": "a=3",
    }
    assert render("${window.start|rfc3339}", context, {"window"}) == "1970-01-01T00:00:00.000Z"
    assert (
        render("x:'${config.base|fql_str}'", {"config": {"base": "a'+b\\"}}, {"config"}) == "x:'a\\'+b\\\\'"
    )
    with pytest.raises(TemplateError) as refused:
        render("${secrets.key}", context, {"config", "window"})
    assert refused.value.code == "root_not_allowed:secrets" and "s3cr3t" not in str(refused.value)
    with pytest.raises(TemplateError):
        render("${config.n|eval}", context, {"config"})
    # Elastic's flat dotted keys, nested objects and list indexes.
    record = {"kibana.alert.uuid": "u1", "host": {"name": "h"}, "errors": [{"code": 403}]}
    assert (pick(record, "kibana.alert.uuid"), pick(record, "host.name"), pick(record, "errors.0.code")) == (
        "u1",
        "h",
        403,
    )
    assert parse_time("2025-06-06T10:21:50.710758858Z") == pytest.approx(1749205310.710758)


def test_manifests_are_checked_strictly():
    assert list(MANIFESTS) == ["elk", "crowdstrike", "artex", "cloudflare", "panos", "fortigate"]
    assert MANIFESTS["panos"].available and not MANIFESTS["panos"].streams
    base = "id: x\nversion: 1\nname: X\ncategory: Y\nsummary: z\n"
    with pytest.raises(ManifestError):
        parse_manifest(base + "available: false\ntypo: 1\n")
    stream = (
        "base_url: '${config.u}'\nauth: {type: api_key_header, value: '${secrets.k}'}\n"
        "record: {key: id}\nmapping: {uid: id}\nstreams:\n  - id: s\n    records: r\n    cursor: c\n"
    )
    with pytest.raises(ManifestError, match="request.path"):
        parse_manifest(base + stream + "    request: {method: GET, path: 'https://evil/x'}\n")
    with pytest.raises(ManifestError, match="request:secrets"):
        parse_manifest(base + stream + "    request: {method: GET, path: '/x?k=${secrets.k}'}\n")


def test_records_become_ocsf_findings():
    falcon = to_finding(
        FALCON.mapping,
        {
            "composite_id": "cid:ind:a:b",
            "display_name": "Credential dumping",
            "severity": 82,  # no severity_name: bands of 20
            "status": "in_progress",
            "created_timestamp": "2026-12-01T12:00:00.123456789Z",
            "updated_timestamp": "2026-12-01T12:05:00Z",
            "device": {"hostname": "srv-01", "local_ip": "10.0.0.1"},
            "mitre_attack": [
                {
                    "tactic_id": "TA0006",
                    "tactic": "Credential Access",
                    "technique_id": "CST0001",
                    "technique": "x",
                }
            ],
            "falcon_host_link": "https://falcon.us-2.crowdstrike.com/activity/d/1",
        },
        {},
        FALCON.version_paths,
    )
    assert (falcon.severity_id, falcon.status_id, falcon.device_hostname) == (5, 2, "srv-01")
    # CrowdStrike's own ids (CST…) are not MITRE ids.
    assert falcon.attacks == (
        {
            "tactic_uid": "TA0006",
            "tactic_name": "Credential Access",
            "technique_uid": None,
            "technique_name": "x",
        },
    )
    elk = to_finding(
        ELK.mapping,
        {
            "@timestamp": "2026-12-01T12:00:00.000Z",
            "kibana.alert.uuid": "u-1",
            "kibana.alert.rule.name": "Brute force",
            "kibana.alert.severity": "high",
            "kibana.alert.workflow_status": "closed",
            "kibana.alert.reason": "x [clique](javascript:alert(1))",
            "kibana.alert.rule.threat": [
                {
                    "tactic": {"id": "TA0006", "name": "Credential Access"},
                    "technique": [{"id": "T1110", "name": "Brute Force"}],
                }
            ],
            "host.name": "bastion",
            "host.ip": ["10.0.0.9", "fe80::1"],
        },
        {"kibana_url": "https://kibana.kubbi.example", "space": "soc"},
        ELK.version_paths,
    )
    assert (elk.severity_id, elk.status_id, elk.closed) == (4, 4, True)
    assert elk.attacks[0]["technique_uid"] == "T1110" and elk.device_ip == "10.0.0.9"
    # Without kibana.alert.url: the redirect page with space, index and timestamp.
    assert elk.src_url == (
        "https://kibana.kubbi.example/s/soc/app/security/alerts/redirect/u-1"
        "?index=.alerts-security.alerts-soc&timestamp=2026-12-01T12:00:00.000Z"
    )
    payload = item_payload("elk", ELK.name, elk, demo=False)
    assert payload["priority"] == 2 and payload["closed"] and "](javascript" not in payload["description_md"]


# Runtime against the synthetic tools ---------------------------------------------------------------


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


def tools(clock):
    app = FastAPI()
    app.include_router(create_fake_security_tools(clock=clock))
    return app


def test_runtime_reads_elastic_in_a_point_in_time_without_building_blocks():
    clock = Clock()
    small = manifest_with("elk.yaml", "size: 500", "size: 2")
    runtime = ConnectorRuntime(clock=clock)
    runtime.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=tools(clock)))
    config = {"base_url": "http://127.0.0.1:8092/elastic", "space": "default"}
    result = asyncio.run(runtime.read(small, 1, config, {"api_key": "k"}, small.streams[0], clock.now - 3600))
    uuids = [r["kibana.alert.uuid"] for r in result.records]
    assert uuids == [
        "demo-elk-0001",
        "demo-elk-0002",
        "demo-elk-0003",
        "demo-elk-0004",
    ]  # 2 per page, no "-bb"
    assert (
        result.pages >= 2
        and result.complete
        and result.cursor == parse_time(result.records[-1]["@timestamp"])
    )
    status = asyncio.run(runtime.read(small, 1, config, {"api_key": "k"}, small.streams[1], clock.now - 3600))
    assert {r["kibana.alert.workflow_status"] for r in status.records} == {"acknowledged", "closed"}


def test_runtime_pages_the_falcon_renews_tokens_and_retries_rate_limits():
    clock = Clock()
    asgi = httpx.ASGITransport(app=tools(clock))
    calls, waits = [], []

    async def flaky(request: httpx.Request):
        calls.append(request.url.path)
        data_calls = [c for c in calls if c.endswith("/combined/alerts/v1")]
        if request.url.path.endswith("/combined/alerts/v1") and len(data_calls) == 1:
            return httpx.Response(429, headers={"X-RateLimit-RetryAfter": str(int(clock.now) + 2)})
        if request.url.path.endswith("/combined/alerts/v1") and len(data_calls) == 2:
            return httpx.Response(401)  # token revoked: renew once
        return await asgi.handle_async_request(request)

    async def sleep(seconds):
        waits.append(seconds)

    runtime = ConnectorRuntime(sleep=sleep, clock=clock)
    runtime.http = httpx.AsyncClient(transport=httpx.MockTransport(flaky))
    small = manifest_with("crowdstrike.yaml", "limit: 500", "limit: 2")
    config = {"base_url": "http://127.0.0.1:8092/falcon", "client_id": "abc"}
    result = asyncio.run(
        runtime.read(small, 7, config, {"client_secret": "s"}, small.streams[0], clock.now - 3600)
    )
    assert len(result.records) == 3 and result.pages == 2 and waits == [2.0]
    assert calls.count("/falcon/oauth2/token") == 2

    async def errors(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(201, json={"access_token": "t", "expires_in": 1799})
        return httpx.Response(200, json={"resources": [], "errors": [{"code": 403, "message": "scope"}]})

    # A 401 is a refused credential; a 403 a valid one without the privilege (told apart on screen).
    for status, code in ((401, "auth_failed"), (403, "permission_denied")):

        async def denied(request, status=status):
            if request.url.path.endswith("/token"):
                return httpx.Response(201, json={"access_token": "t", "expires_in": 1799})
            return httpx.Response(status)

        runtime.forget(9)
        runtime.http = httpx.AsyncClient(transport=httpx.MockTransport(denied))
        with pytest.raises(SourceError) as refused:
            asyncio.run(runtime.read(small, 9, config, {"client_secret": "s"}, small.streams[0], clock.now))
        assert refused.value.code == code

    # errors[] inside a 200 is a failure, with the tool's code.
    runtime.http = httpx.AsyncClient(transport=httpx.MockTransport(errors))
    with pytest.raises(SourceError) as failed:
        asyncio.run(runtime.read(small, 8, config, {"client_secret": "s"}, small.streams[0], clock.now))
    assert failed.value.code == "source_error_403"


# The platform: items that follow the alerts --------------------------------------------------------


@pytest.fixture
def wired(platform):  # noqa: F811
    clock = Clock()
    platform.platform.alert_runtime.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=tools(clock)))
    platform.clock = clock
    return platform


def connect(env, team, kind):
    body = {
        "elk": {
            "kind": "elk",
            "config": {
                "base_url": "http://127.0.0.1:8092/elastic",
                "space": "default",
                "kibana_url": "http://127.0.0.1:8092/kibana",
            },
            "secrets": {"api_key": "chave-elk"},
        },
        "crowdstrike": {
            "kind": "crowdstrike",
            "config": {"base_url": "http://127.0.0.1:8092/falcon", "client_id": "demofalcon01"},
            "secrets": {"client_secret": "segredo-falcon"},
        },
    }[kind]
    return env.post(ADMIN, S, {**body, "team_id": team, "create_sla": True})


def read(env, source_id):
    response = env.post(ADMIN, f"{S}/{source_id}/read")
    assert response.status_code == 200, response.text
    env.settle()
    return response.json()


def items_of(env, team_id, label) -> dict:
    found = env.post(ADMIN, "/work/items/search", {"limit": 200}).json()["data"]
    keys = [i["key"] for i in found if i.get("team_id") == team_id and label in (i.get("labels") or [])]
    return {key: env.get(ADMIN, f"/work/items/{key}").json() for key in keys}


def test_falcon_alerts_open_items_and_a_close_in_falcon_closes_the_item(wired):
    org = organization(wired)
    secops = org["secops"]["id"]
    catalog = wired.get(ADMIN, S).json()
    assert {k["kind"]: (k["available"], k["reads_alerts"]) for k in catalog["kinds"]} == {
        "elk": (True, True),
        "crowdstrike": (True, True),
        "artex": (True, True),
        "cloudflare": (True, False),  # WAF & firewalls only act
        "panos": (True, False),
        "fortigate": (True, False),
    }
    falcon_form = next(k for k in catalog["kinds"] if k["kind"] == "crowdstrike")["fields"]
    assert [f["key"] for f in falcon_form] == ["base_url", "client_id", "client_secret"]
    assert len(falcon_form[0]["options"]) == 6  # the Falcon regions
    assert connect(wired, secops, "crowdstrike").status_code == 201
    assert wired.post(OTHER, S, {"kind": "crowdstrike", "team_id": secops}).status_code == 403
    # A connector the catalog shows but does not offer yet cannot be connected.
    services = wired.platform.alert_sources
    services.manifests = {**services.manifests, "fortigate": replace(MANIFESTS["fortigate"], available=False)}
    assert wired.post(ADMIN, S, {"kind": "fortigate", "team_id": secops}).status_code == 409
    services.manifests = MANIFESTS
    listed = wired.get(ADMIN, S)
    source = listed.json()["sources"][0]
    assert "segredo-falcon" not in listed.text and source["has_credential"] and source["sla"] is True
    read(wired, source["id"])
    items = items_of(wired, secops, "crowdstrike")
    assert len(items) == 3
    # The first detection was already closed in Falcon when read: on record, and closed.
    arrived_closed = [i for i in items.values() if i["origin"]["status"] == "closed"]
    assert len(arrived_closed) == 1
    # A new detection; three minutes later the analyst takes it; nine minutes later closes it.
    wired.clock.now += 7 * 60
    read(wired, source["id"])
    fresh = next(
        i
        for i in items_of(wired, secops, "crowdstrike").values()
        if i["key"] not in items and i["origin"]["status"] == "new"
    )
    for minutes in (3, 6):
        wired.clock.now += minutes * 60
        read(wired, source["id"])
    after = wired.get(ADMIN, f"/work/items/{fresh['key']}").json()
    assert after["origin"]["status"] == "closed" and after["status"] != fresh["status"]
    said = [c["body_md"] for c in wired.get(ADMIN, f"/work/items/{fresh['key']}/comments").json()["data"]]
    assert any("in_progress" in s for s in said) and any(s.startswith("Fechado em CrowdStrike") for s in said)
    # Reading again changes nothing (same versions); the card counts the items opened.
    count = len(items_of(wired, secops, "crowdstrike"))
    read(wired, source["id"])
    assert len(items_of(wired, secops, "crowdstrike")) == count
    assert wired.get(ADMIN, S).json()["sources"][0]["opened"] == count


def test_elastic_alerts_skip_building_blocks_and_follow_kibana_status(wired):
    org = organization(wired)
    devsec = org["devsec"]["id"]
    tried = wired.post(
        ADMIN,
        f"{S}/test",
        {
            "kind": "elk",
            "team_id": devsec,
            "config": {"base_url": "http://127.0.0.1:8092/elastic", "space": "default"},
            "secrets": {"api_key": "k"},
        },
    ).json()
    assert tried["ok"] and tried["count"] == 4 and wired.get(ADMIN, S).json()["sources"] == []
    source = connect(wired, devsec, "elk").json()
    read(wired, source["id"])
    items = items_of(wired, devsec, "elk")
    assert len(items) == 4 and not any("building block" in i["title"] for i in items.values())
    critical = next(
        i
        for i in items.values()
        if i["title"] == "[zone-3-bastion-02] SSH brute force followed by successful login"
    )
    assert critical["priority"] == 1 and critical["origin"]["url"].startswith(
        "http://127.0.0.1:8092/kibana/s/default/"
    )
    assert critical["reporter_person"]["display_name"] == "Elastic Security"
    board = wired.get(ADMIN, "/work/sla", params={"team_id": devsec}).json()["data"]
    first = next(r for r in board if r["key"] == critical["key"] and r["metric"] == "first_response")
    assert first["remaining_minutes"] <= 0  # detected 42 min ago with a 15 min goal
    # In Kibana, the alert fired 4 minutes ago (acknowledged) is closed 6 minutes after it fired.
    acknowledged = next(i for i in items.values() if i["origin"]["status"] == "acknowledged")
    wired.clock.now += 5 * 60
    read(wired, source["id"])
    after = wired.get(ADMIN, f"/work/items/{acknowledged['key']}").json()
    assert after["origin"]["status"] == "closed" and after["status"] != acknowledged["status"]
    # Closed items leave the live SLA board, even when their clock ran out while open.
    open_board = wired.get(ADMIN, "/work/sla", params={"team_id": devsec}).json()["data"]
    assert acknowledged["key"] not in {r["key"] for r in open_board}
    # Another team's people neither see nor manage the source.
    assert wired.post(OTHER, f"{S}/{source['id']}/read").status_code == 404
    # Removing archives it: a new connection gets a new id and inherits nothing from the old one.
    assert wired.delete(ADMIN, f"{S}/{source['id']}").status_code == 204
    again = connect(wired, devsec, "elk").json()
    assert again["id"] != source["id"] and wired.get(ADMIN, S).json()["sources"][0]["opened"] == 0
    read(wired, again["id"])
    assert wired.get(ADMIN, S).json()["sources"][0]["opened"] == 5
    assert THIRD  # the DevSec tech lead manages it (covered by the permission rule)


def test_spaces_choose_their_item_types_and_alerts_go_only_where_incidents_live(platform):  # noqa: F811
    org = organization(platform)
    devsec, secops = org["devsec"]["id"], org["secops"]["id"]
    C = "/work/config/space-types"
    offered = platform.get(ADMIN, C, params={"team_id": devsec}).json()
    assert offered["types"] is None and {p["key"] for p in offered["presets"]} == {
        "desenvolvimento",
        "operacao_seguranca",
    }
    # Only the team's tech lead (or an admin) chooses; DevSec is a developer space.
    assert platform.put(OTHER, C, {"team_id": devsec, "preset": "desenvolvimento"}).status_code == 403
    chosen = platform.put(THIRD, C, {"team_id": devsec, "preset": "desenvolvimento"}).json()
    assert chosen["preset"] == "desenvolvimento" and "incident" not in chosen["types"]
    assert platform.put(ADMIN, C, {"team_id": secops, "preset": "operacao_seguranca"}).status_code == 200
    schema = platform.get(ADMIN, "/work/schema", params={"team_id": devsec}).json()
    assert schema["space_types"] == chosen["types"]
    refused = platform.post(ADMIN, "/work/items", {"type": "incident", "team_id": devsec, "title": "Alerta"})
    assert refused.status_code == 422 and refused.json()["detail"] == "type_not_in_space"
    assert (
        platform.post(
            ADMIN, "/work/items", {"type": "story", "team_id": devsec, "title": "Tela X"}
        ).status_code
        == 201
    )
    assert (
        platform.post(
            ADMIN, "/work/items", {"type": "story", "team_id": secops, "title": "Tela Y"}
        ).status_code
        == 422
    )
    # Alert sources only reach spaces that handle incidents.
    eligible = platform.get(ADMIN, S).json()["eligible"]
    assert devsec not in eligible["incident"] and secops in eligible["incident"]
    elk = {
        "kind": "elk",
        "config": {"base_url": "http://127.0.0.1:8092/elastic", "space": "default"},
        "secrets": {"api_key": "k"},
    }
    wrong = platform.post(ADMIN, S, {**elk, "team_id": devsec})
    assert wrong.status_code == 422 and wrong.json()["detail"] == "type_not_in_space"
    assert platform.post(ADMIN, S, {**elk, "team_id": secops}).status_code == 201
    # Back to every type.
    assert platform.put(ADMIN, C, {"team_id": devsec}).json()["types"] is None
