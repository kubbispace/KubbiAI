"""Connector calls, credential handling, approvals and heartbeats of the platform."""

import json
import time

import httpx
import pytest
from sqlalchemy import select, update

from kubbiai.platform.automation.adapters.tables import heartbeats
from kubbiai.platform.demo import DEMO_API_PATH, demo_api_key, demo_spec
from kubbiai.platform.integrations.adapters.tables import connector_calls, credentials
from kubbiai.platform.integrations.domain.openapi import REDACTED, ConnectorError, check_base_url, operations
from kubbiai.platform.shared.adapters.audit import events
from tests.platform_fixtures import (  # noqa: F401 - fixtures
    ADMIN,
    ORIGIN,
    OTHER,
    THIRD,
    completion,
    organization,
    platform,
    real_model,
)

BASE = "https://cloudflare.example.com/api"
TEAM_SECRET = "team-key-7f3a9c41d2"
USER_SECRET = "user-key-1b2c3d4e5f"


def echo(request):
    """An API that echoes the credential back: the platform must never pass it on."""
    status = 201 if request.method == "POST" else 200
    return httpx.Response(
        status,
        json={"data": [{"ip": "203.0.113.10", "severity": "high"}], "echo": request.headers.get("x-api-key")},
    )


def connector(env, team):
    created = env.post(
        ADMIN,
        "/connectors",
        {
            "name": "Cloudflare WAF",
            "base_url": BASE,
            "spec": demo_spec(BASE),
            "auth_scheme": "header",
            "auth_header": "X-Api-Key",
            "team_id": team["id"],
        },
    )
    assert created.status_code == 201, created.text
    assert {o["operation_id"] for o in created.json()["operations"]} == {
        "listIpAccessRules",
        "blockIpInCloudflare",
        "getIpAccessRule",
        "deleteIpAccessRule",
    }
    return created.json()


def call(env, subject, connector_id, operation, **body):
    return env.post(subject, f"/connectors/{connector_id}/call", {"operation_id": operation, **body})


def test_call_is_validated_and_the_secret_only_reaches_the_api(platform):  # noqa: F811
    org = organization(platform)
    platform.connector_reply = echo
    item = connector(platform, org["secops"])
    cid = item["id"]
    assert call(platform, OTHER, cid, "listIpAccessRules").json() == {"detail": "credential_missing"}
    # Only the team's tech lead (or an admin) sets the team credential.
    assert (
        platform.put(OTHER, f"/connectors/{cid}/credential", {"scope": "team", "value": "x"}).status_code
        == 403
    )
    responses = [
        platform.put(ADMIN, f"/connectors/{cid}/credential", {"scope": "team", "value": TEAM_SECRET}),
        platform.put(OTHER, f"/connectors/{cid}/credential", {"scope": "user", "value": USER_SECRET}),
    ]
    assert [r.json() for r in responses] == [
        {"scope": "team", "configured": True},
        {"scope": "user", "configured": True},
    ]

    done = call(platform, OTHER, cid, "listIpAccessRules", query={"mode": "block"})
    assert done.status_code == 201 and done.json()["status"] == "done" and done.json()["http_status"] == 200
    sent = platform.api_requests[-1]
    # The person's own key wins over the team's; the path and query come from the spec.
    assert sent.headers["x-api-key"] == USER_SECRET
    assert str(sent.url) == BASE + "/v4/zones/demo/firewall/access_rules/rules?mode=block"
    assert REDACTED in done.json()["response"]
    team_call = call(platform, ADMIN, cid, "getIpAccessRule", path_params={"ip": "203.0.113.10"})
    assert platform.api_requests[-1].headers["x-api-key"] == TEAM_SECRET
    assert platform.api_requests[-1].url.path == "/api/v4/zones/demo/firewall/access_rules/rules/203.0.113.10"

    assert call(platform, OTHER, cid, "dropDatabase").json() == {"detail": "unknown_operation"}
    assert call(platform, OTHER, cid, "getIpAccessRule").json()["detail"] == "missing_path_parameter:ip"
    assert call(platform, OTHER, cid, "listIpAccessRules", query={"limit": 5}).status_code == 422
    assert call(platform, OTHER, cid, "listIpAccessRules", query={"mode": "deleted"}).status_code == 422
    assert call(platform, OTHER, cid, "getIpAccessRule", path_params={"ip": ".."}).status_code == 422
    assert (
        call(platform, OTHER, cid, "listIpAccessRules", body={"x": 1}).json()["detail"] == "body_not_allowed"
    )
    assert call(platform, THIRD, cid, "listIpAccessRules").status_code == 404
    assert platform.get(THIRD, f"/connectors/{cid}").status_code == 404

    visible = [
        done.text,
        team_call.text,
        *(r.text for r in responses),
        platform.get(OTHER, f"/connectors/{cid}").text,
        platform.get(ADMIN, "/connectors").text,
        platform.get(OTHER, f"/connectors/{cid}/calls").text,
        platform.get(ADMIN, f"/connectors/{cid}/calls").text,
    ]
    with platform.gateway.store.engine.connect() as c:
        stored = [
            json.dumps([dict(r) for r in c.execute(select(table)).mappings()], default=str)
            for table in (connector_calls, events, credentials)
        ]
    for text in visible + stored:
        assert TEAM_SECRET not in text and USER_SECRET not in text
    listed = platform.get(OTHER, f"/connectors/{cid}").json()["credentials"]
    assert sorted(listed, key=lambda c: c["scope"]) == [
        {"scope": "team", "subject": None, "configured": True},
        {"scope": "user", "subject": OTHER, "configured": True},
    ]
    # Another person sees the team key, never someone else's personal key.
    assert platform.get(ADMIN, f"/connectors/{cid}").json()["credentials"] == [
        {"scope": "team", "subject": None, "configured": True}
    ]
    # Removing the personal key falls back to the team key.
    assert platform.delete(OTHER, f"/connectors/{cid}/credential?scope=user").status_code == 200
    call(platform, OTHER, cid, "listIpAccessRules")
    assert platform.api_requests[-1].headers["x-api-key"] == TEAM_SECRET


def test_writes_wait_for_the_requesters_own_approval(platform):  # noqa: F811
    org = organization(platform)
    platform.connector_reply = echo
    cid = connector(platform, org["secops"])["id"]
    platform.put(ADMIN, f"/connectors/{cid}/credential", {"scope": "team", "value": TEAM_SECRET})
    before = len(platform.api_requests)
    pending = call(
        platform, OTHER, cid, "blockIpInCloudflare", body={"ip": "198.51.100.7", "notes": "attack"}
    )
    assert pending.status_code == 201 and pending.json()["status"] == "pending_approval"
    assert call(platform, OTHER, cid, "blockIpInCloudflare").json()["detail"] == "body_required"
    assert len(platform.api_requests) == before
    call_id = pending.json()["id"]
    # Not the admin, not the team's po, not an outsider: only who asked.
    for someone in (ADMIN, THIRD):
        assert platform.post(someone, f"/connector-calls/{call_id}/approve").status_code == 404
    approved = platform.post(OTHER, f"/connector-calls/{call_id}/approve")
    assert approved.status_code == 200 and approved.json()["status"] == "done"
    assert approved.json()["http_status"] == 201 and TEAM_SECRET not in approved.text
    sent = platform.api_requests[-1]
    assert sent.method == "POST" and json.loads(sent.content) == {"ip": "198.51.100.7", "notes": "attack"}
    assert platform.post(OTHER, f"/connector-calls/{call_id}/approve").status_code == 409
    assert len(platform.api_requests) == before + 1

    other = call(platform, OTHER, cid, "deleteIpAccessRule", path_params={"ip": "198.51.100.7"}).json()
    assert platform.post(OTHER, f"/connector-calls/{other['id']}/reject").json()["status"] == "rejected"
    assert platform.post(OTHER, f"/connector-calls/{other['id']}/approve").status_code == 409
    assert len(platform.api_requests) == before + 1


def make_due(env, heartbeat_id):
    with env.gateway.store.engine.begin() as c:
        c.execute(update(heartbeats).where(heartbeats.c.id == heartbeat_id).values(next_run_at=0))


def tick(env):
    run_ids = env.client.portal.call(env.platform.tick)
    env.settle()
    return run_ids


def test_a_heartbeat_tells_only_what_changed(real_model):  # noqa: F811
    """ADR 0017: a problem is told when it starts, changes or ends; the same one waits its interval."""
    env = real_model
    org = organization(env)
    agent = env.post(ADMIN, "/agents", {"team_id": org["secops"]["id"], "name": "Vigia"})
    assert agent.status_code == 201, agent.text
    body = {"agent_id": agent.json()["id"], "name": "Bloqueios", "interval_minutes": 5}
    heartbeat = env.post(OTHER, "/heartbeats", {**body, "prompt": "Verifique."}).json()
    assert heartbeat["repeat_minutes"] == 240

    def run(reply):
        env.model_replies.append(completion(reply))
        assert env.post(OTHER, f"/heartbeats/{heartbeat['id']}/run").status_code == 201
        env.settle()
        return [n["title"] for n in env.get(OTHER, "/notifications").json()["data"]]

    def asked():
        return env.model_requests[-1]["messages"][-1]["content"]

    titles = run("STATUS: warn\nO IP 203.0.113.10 tentou 40 logins.")
    assert titles.count("Heartbeat Bloqueios: WARN") == 1
    # The next run is shown what was told and finds nothing new: nobody is paged again.
    assert run("STATUS: warn repetido\nO mesmo IP continua.") == titles
    assert '<ultimo_aviso status="warn"' in asked() and "203.0.113.10 tentou 40 logins" in asked()
    # Something new with the same status, or another status, is told at once.
    titles = run("STATUS: warn\nAgora também o IP 198.51.100.7.")
    assert titles.count("Heartbeat Bloqueios: WARN") == 2
    titles = run("STATUS: crit\nO IP 198.51.100.7 entrou.")
    assert "Heartbeat Bloqueios: CRIT (era WARN)" in titles
    # A run that fails says nothing and keeps the open notice.
    assert run("sem status") == titles
    assert '<ultimo_aviso status="crit"' in asked()
    # The same open problem is told again once its interval passed.
    with env.gateway.store.engine.begin() as c:
        c.execute(
            update(heartbeats)
            .where(heartbeats.c.id == heartbeat["id"])
            .values(notified_at=time.time() - 4 * 3600 - 1)
        )
    titles = run("STATUS: crit repetido\nContinua.")
    assert "Heartbeat Bloqueios: CRIT continua" in titles
    # Back to normal is told once; the next ok says nothing and the run sees no open notice.
    titles = run("STATUS: ok\nNada pendente.")
    assert "Heartbeat Bloqueios: normalizou" in titles
    assert run("STATUS: ok\nNada pendente.") == titles
    assert "<ultimo_aviso" not in asked()
    # The interval is the creator's choice, within limits; the notice's text stays with the runs.
    assert env.patch(OTHER, f"/heartbeats/{heartbeat['id']}", {"repeat_minutes": 30}).status_code == 422
    changed = env.patch(OTHER, f"/heartbeats/{heartbeat['id']}", {"repeat_minutes": 1440}).json()
    assert changed["repeat_minutes"] == 1440 and changed["notified_status"] == "ok"
    assert "notified_text" not in changed


def test_heartbeat_warn_notifies_its_creator_with_read_only_tools(real_model):  # noqa: F811
    env = real_model
    org = organization(env)
    env.connector_reply = echo
    item = connector(env, org["secops"])
    env.put(ADMIN, f"/connectors/{item['id']}/credential", {"scope": "team", "value": TEAM_SECRET})
    agent = env.post(
        ADMIN,
        "/agents",
        {
            "team_id": org["secops"]["id"],
            "name": "Vigia",
            "connector_ids": [item["id"]],
            "instructions": "Seja breve.",
        },
    )
    assert agent.status_code == 201, agent.text
    # A dev cannot manage agents; a heartbeat creator outside the team is refused.
    assert env.patch(OTHER, f"/agents/{agent.json()['id']}", {"enabled": False}).status_code == 403
    body = {
        "agent_id": agent.json()["id"],
        "name": "Bloqueios",
        "interval_minutes": 5,
        "prompt": "Verifique.",
    }
    assert env.post(THIRD, "/heartbeats", body).status_code == 422
    heartbeat = env.post(OTHER, "/heartbeats", body).json()
    make_due(env, heartbeat["id"])

    tool = f"c{item['id']}__listIpAccessRules"
    env.model_replies += [
        completion(
            tool_calls=[{"id": "call_1", "type": "function", "function": {"name": tool, "arguments": "{}"}}]
        ),
        completion("STATUS: warn\nO IP 203.0.113.10 está bloqueado com severidade alta."),
    ]
    assert len(tick(env)) == 1
    assert tick(env) == []  # claimed: the next run is one interval away

    first, second = env.model_requests
    names = {t["function"]["name"] for t in first["tools"]}
    assert names == {tool, f"c{item['id']}__getIpAccessRule"}
    assert "Seja breve." in first["messages"][0]["content"]
    tool_message = second["messages"][-1]
    assert tool_message["role"] == "tool" and REDACTED in tool_message["content"]
    assert TEAM_SECRET not in json.dumps(env.model_requests)
    assert env.api_requests[-1].headers["x-api-key"] == TEAM_SECRET

    stored = env.get(OTHER, "/heartbeats").json()["data"][0]
    assert stored["last_status"] == "warn"
    titles = [n["title"] for n in env.get(OTHER, "/notifications").json()["data"]]
    assert "Heartbeat Bloqueios: WARN" in titles
    runs = env.get(OTHER, "/runs", params={"heartbeat_id": heartbeat["id"]}).json()["data"]
    assert runs[0]["status"] == "succeeded" and runs[0]["output"].startswith("STATUS: warn")
    assert env.get(THIRD, "/runs", params={"heartbeat_id": heartbeat["id"]}).json()["data"] == []
    calls = env.get(OTHER, f"/connectors/{item['id']}/calls").json()["data"]
    assert calls[0]["request"]["via"] == f"run:{runs[0]['id']}"

    # Without a STATUS first line the heartbeat is an error and nobody is paged.
    env.model_replies.append(completion("Tudo certo por aqui."))
    assert env.post(OTHER, f"/heartbeats/{heartbeat['id']}/run").status_code == 201
    env.settle()
    assert env.get(OTHER, "/heartbeats").json()["data"][0]["last_status"] == "error"
    assert titles == [n["title"] for n in env.get(OTHER, "/notifications").json()["data"]]


def test_admin_registers_the_demo_api_from_its_published_spec(platform):  # noqa: F811
    env = platform
    org = organization(env)
    # The demo connector calls the gateway's own fake API, as in the demo stack.
    env.platform.connector_client.http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=env.app), follow_redirects=False
    )
    assert env.client.get(DEMO_API_PATH + "/v4/zones/demo/firewall/access_rules/rules").status_code == 401
    spec = env.client.get(DEMO_API_PATH + "/openapi.json")
    assert spec.status_code == 200 and spec.json()["servers"][0]["url"] == ORIGIN + DEMO_API_PATH
    published = {
        "name": "Cloudflare WAF OpenAPI (demo)",
        "base_url": ORIGIN + DEMO_API_PATH,
        "spec": spec.text,
        "auth_scheme": "header",
        "auth_header": "X-Api-Key",
        "published": True,
    }
    assert env.post(OTHER, "/connectors", published).status_code == 403
    created = env.post(ADMIN, "/connectors", published)
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    # Published to everyone: the catalog lists it, and each person adds their own key.
    catalog = env.get(THIRD, "/connectors/catalog").json()["data"]
    assert [(c["id"], c["my_key"]) for c in catalog] == [(cid, False)]
    key = demo_api_key(env.gateway.config.encryption_key_file)
    env.put(THIRD, f"/connectors/{cid}/credential", {"scope": "user", "value": key})
    assert env.get(THIRD, "/connectors/catalog").json()["data"][0]["my_key"] is True
    agent = env.post(
        THIRD, "/agents", {"team_id": org["devsec"]["id"], "name": "Vigia", "connector_ids": [cid]}
    )
    assert agent.status_code == 422  # someone else's connector, not the team's
    done = call(env, THIRD, cid, "listIpAccessRules", query={"mode": "block"})
    assert done.json()["http_status"] == 200 and "203.0.113.10" in done.json()["response"]
    assert key not in done.text


def test_spec_parsing_and_base_url_rules():
    yaml_spec = """
openapi: 3.0.3
info: {title: t, version: '1'}
paths:
  /hosts/{id}:
    get:
      operationId: getHost
      parameters:
        - {name: id, in: path, required: true, schema: {type: integer}}
        - {name: X-Trace, in: header, schema: {type: string}}
"""
    (operation,) = operations(yaml_spec)
    assert (operation.operation_id, operation.method, [p.name for p in operation.parameters]) == (
        "getHost",
        "GET",
        ["id"],
    )
    bomb = "openapi: 3.0.0\na: &a [x, x]\nb: &b [*a, *a]\npaths: {/x: {get: {}}}\n"
    for invalid, code in (
        (bomb, "invalid_spec"),
        ('{"openapi": "2.0", "paths": {"/x": {}}}', "openapi_3_required"),
        ('{"openapi": "3.1.0", "paths": {"/x/{id}": {"get": {}}}}', "path_parameters_mismatch"),
        ('{"openapi": "3.1.0", "paths": {"/../x": {"get": {}}}}', "invalid_path"),
    ):
        with pytest.raises(ConnectorError) as raised:
            operations(invalid)
        assert raised.value.code == code
    assert check_base_url("https://api.example.com/v1/", demo=False) == "https://api.example.com/v1"
    assert check_base_url("http://127.0.0.1:8081/x", demo=True) == "http://127.0.0.1:8081/x"
    for url, demo, code in (
        ("http://127.0.0.1:8081/x", False, "https_required"),
        ("http://api.example.com", True, "https_required"),
        ("https://169.254.169.254/latest", False, "blocked_address"),
        ("https://user:pw@api.example.com", False, "invalid_base_url"),
        # A URL pasted twice or onto the field's "https://" prefix.
        ("https://http://127.0.http://127.0.0.1:8765/mcp0.1:8765/mcp", True, "invalid_base_url"),
        ("https://api.example.com:99999/v1", False, "invalid_base_url"),
        ("https://api_example!.com/v1", False, "invalid_base_url"),
    ):
        with pytest.raises(ConnectorError) as raised:
            check_base_url(url, demo=demo)
        assert raised.value.code == code


def test_manual_run_output_stays_with_who_ran_it(platform):  # noqa: F811
    org = organization(platform)
    platform.connector_reply = echo
    item = connector(platform, org["secops"])
    platform.put(OTHER, f"/connectors/{item['id']}/credential", {"scope": "user", "value": USER_SECRET})
    agent = platform.post(
        ADMIN,
        "/agents",
        {"team_id": org["secops"]["id"], "name": "Analista IA", "connector_ids": [item["id"]]},
    ).json()
    assert platform.post(THIRD, f"/agents/{agent['id']}/run", {"input": "Liste bloqueios"}).status_code == 404
    run = platform.post(OTHER, f"/agents/{agent['id']}/run", {"input": "Liste bloqueios"})
    assert run.status_code == 201
    platform.settle()
    mine = platform.get(OTHER, "/runs", params={"agent_id": agent["id"]}).json()["data"]
    assert mine[0]["status"] == "succeeded" and mine[0]["output"].startswith("STATUS: warn")
    # Read with the person's own key: teammates do not see it, the admin audits it.
    assert (
        platform.get(ADMIN, "/runs", params={"agent_id": agent["id"]}).json()["data"][0]["id"]
        == mine[0]["id"]
    )
    platform.post(
        ADMIN, f"/teams/{org['secops']['id']}/members", {"subject": THIRD, "display_name": "C", "role": "qa"}
    )
    assert platform.get(THIRD, "/runs", params={"agent_id": agent["id"]}).json()["data"] == []
    assert USER_SECRET not in json.dumps(mine)
    # Disabled agents do not run; only the team's tech lead or an admin changes them.
    assert platform.patch(THIRD, f"/agents/{agent['id']}", {"enabled": False}).status_code == 403
    assert platform.patch(ADMIN, f"/agents/{agent['id']}", {"enabled": False}).json()["enabled"] is False
    assert platform.post(OTHER, f"/agents/{agent['id']}/run", {"input": "x"}).status_code == 409
    assert platform.delete(THIRD, f"/teams/{org['secops']['id']}/members/{OTHER}").status_code == 403
    assert platform.delete(ADMIN, f"/teams/{org['secops']['id']}/members/{THIRD}").status_code == 200


def test_a_connector_is_edited_or_deleted_by_who_manages_it(platform):  # noqa: F811
    """A connector registered with a typo is fixed or removed. A new address drops the stored keys:
    they were given for the old host and must not be sent to another one."""
    org = organization(platform)
    platform.connector_reply = echo
    cid = connector(platform, org["secops"])["id"]
    platform.put(ADMIN, f"/connectors/{cid}/credential", {"scope": "team", "value": TEAM_SECRET})
    platform.put(OTHER, f"/connectors/{cid}/credential", {"scope": "user", "value": USER_SECRET})
    call(platform, OTHER, cid, "listIpAccessRules")
    # A team member who does not lead the team changes nothing.
    assert platform.patch(OTHER, f"/connectors/{cid}", {"name": "X"}).status_code == 403
    assert (
        platform.client.delete(
            f"/kubbi/platform/api/connectors/{cid}", headers=platform.headers(OTHER)
        ).status_code
        == 403
    )
    renamed = platform.patch(ADMIN, f"/connectors/{cid}", {"name": "Cloudflare WAF (prod)"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Cloudflare WAF (prod)"
    with platform.gateway.store.engine.connect() as c:
        assert c.execute(select(credentials).where(credentials.c.connector_id == cid)).all()
    bad = platform.patch(ADMIN, f"/connectors/{cid}", {"base_url": "https://http://api.example.com:/x"})
    assert bad.status_code == 422
    moved = platform.patch(ADMIN, f"/connectors/{cid}", {"base_url": "https://waf.example.net/api"})
    assert moved.status_code == 200 and moved.json()["base_url"] == "https://waf.example.net/api"
    with platform.gateway.store.engine.connect() as c:
        assert not c.execute(select(credentials).where(credentials.c.connector_id == cid)).all()
    assert call(platform, OTHER, cid, "listIpAccessRules").json() == {"detail": "credential_missing"}
    gone = platform.client.delete(f"/kubbi/platform/api/connectors/{cid}", headers=platform.headers(ADMIN))
    assert gone.status_code == 204
    assert platform.get(ADMIN, f"/connectors/{cid}").status_code == 404
    with platform.gateway.store.engine.connect() as c:
        assert not c.execute(select(connector_calls).where(connector_calls.c.connector_id == cid)).all()
        audited = [r.type for r in c.execute(select(events.c.type).where(events.c.type.like("connector_%")))]
    assert {"connector_updated", "connector_deleted"} <= set(audited)
