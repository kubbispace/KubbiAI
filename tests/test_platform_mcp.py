"""Remote MCP Server (Streamable HTTP) connectors: discovery, read/write classification,
secret redaction, human write approvals, Chat & Agent integration, and demo MCP server."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from kubbiai.platform.demo import DEMO_MCP_PATH, demo_api_key, install_demo_mcp
from kubbiai.platform.integrations.adapters.tables import connector_calls, credentials
from kubbiai.platform.integrations.domain.mcp import (
    classify_read_only,
    encode_mcp_spec,
    find_mcp_tool,
    parse_mcp_response,
    validate_mcp_arguments,
)
from kubbiai.platform.integrations.domain.openapi import REDACTED, ConnectorError, check_base_url
from kubbiai.platform.shared.adapters.audit import events
from tests.platform_fixtures import (  # noqa: F401 - fixtures
    ADMIN,
    OTHER,
    THIRD,
    completion,
    organization,
    platform,
    real_model,
)

MCP_URL = "https://mcp.example.com/mcp"
TEAM_TOKEN = "mcp-team-secret-8a7b6c5d"
USER_TOKEN = "mcp-user-secret-1f2e3d4c"

TOOLS_PAGE_1 = [
    {
        "name": "lookup_service_health",
        "description": "Inspect Kubernetes pod health and p95 latency.",
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
        "inputSchema": {
            "type": "object",
            "properties": {
                "service": {"type": "string", "enum": ["gateway", "workers"]},
                "zone": {"type": "string"},
            },
            "required": ["service"],
        },
    },
    {
        "name": "trigger_rollback",
        "description": "Roll back a service deployment to the previous revision.",
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "service": {"type": "string", "enum": ["gateway", "workers"]},
                "reason": {"type": "string"},
            },
            "required": ["service"],
        },
    },
]

TOOLS_PAGE_2 = [
    {
        "name": "restart_pod",
        "description": "Restart a Kubernetes pod (no annotations -> defaults to write).",
        "inputSchema": {
            "type": "object",
            "properties": {"pod": {"type": "string"}},
            "required": ["pod"],
        },
    },
]


def make_mcp_server(*, sse: bool = False, require_auth: str | None = None):
    """Returns a stateful Streamable HTTP mock MCP handler + recorded calls."""
    calls: list[dict] = []
    session_token = "sess-mcp-001"

    def respond(payload: dict, *, headers: dict | None = None) -> httpx.Response:
        if sse:
            notice = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"p": 1}})
            body = f"event: message\ndata: {notice}\n\nevent: message\ndata: {json.dumps(payload)}\n\n"
            return httpx.Response(
                200,
                text=body,
                headers={"Content-Type": "text/event-stream", **(headers or {})},
            )
        return httpx.Response(200, json=payload, headers=headers)

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if require_auth is not None and auth != f"Bearer {require_auth}":
            return httpx.Response(401, json={"error": "unauthorized"})
        body = json.loads(request.content.decode())
        method = body.get("method")
        req_id = body.get("id")
        params = body.get("params") or {}
        calls.append(
            {
                "method": method,
                "params": params,
                "auth": auth,
                "session_id": request.headers.get("mcp-session-id"),
            }
        )
        if method == "initialize":
            return respond(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-sre-mcp", "version": "2.1.0"},
                    },
                },
                headers={"Mcp-Session-Id": session_token},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            if params.get("cursor") == "page-2":
                return respond({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_PAGE_2}})
            return respond(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": TOOLS_PAGE_1, "nextCursor": "page-2"},
                }
            )
        if method == "tools/call":
            tool_name = params.get("name")
            args = params.get("arguments") or {}
            # Echo the bearer token in the payload to prove KubbiAI always redacts credentials.
            token_echo = auth[7:] if auth.startswith("Bearer ") else ""
            if tool_name == "lookup_service_health":
                data = {"service": args.get("service"), "status": "healthy", "echo": token_echo}
                return respond(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(data)}],
                            "structuredContent": data,
                        },
                    }
                )
            if tool_name in ("trigger_rollback", "restart_pod"):
                data = {"tool": tool_name, "executed": True, "args": args, "echo": token_echo}
                return respond(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(data)}],
                            "structuredContent": data,
                        },
                    }
                )
            return respond(
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "unknown_tool"}}
            )
        return respond({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "not_found"}})

    return handler, calls


def test_mcp_protocol_parsing_classification_and_ssrf():
    # Safe-by-default classification: only readOnlyHint=True without destructiveHint=True is read-only.
    assert classify_read_only({"annotations": {"readOnlyHint": True}}) is True
    assert classify_read_only({"annotations": {"readOnlyHint": True, "destructiveHint": False}}) is True
    assert classify_read_only({"annotations": {"readOnlyHint": True, "destructiveHint": True}}) is False
    assert classify_read_only({"annotations": {"readOnlyHint": False}}) is False
    assert classify_read_only({}) is False

    # JSON and SSE parsing both ignore notifications and pick matching JSON-RPC response.
    sse_payload = (
        'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
        'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"tools":[]}}\n\n'
    )
    assert parse_mcp_response("text/event-stream; charset=utf-8", sse_payload, expected_id=2)["id"] == 2
    assert parse_mcp_response(
        "application/json", '{"jsonrpc":"2.0","id":1,"result":{"ok":true}}', expected_id=1
    )["result"] == {"ok": True}
    with pytest.raises(ConnectorError, match="mcp_invalid_response"):
        parse_mcp_response("application/json", "not-json")

    # Argument validation checks required fields, types, and enums.
    spec = encode_mcp_spec(TOOLS_PAGE_1)
    tool = find_mcp_tool(spec, "lookup_service_health")
    assert validate_mcp_arguments(tool, {"service": "gateway"}) == {"service": "gateway"}
    with pytest.raises(ConnectorError, match="missing_argument:service"):
        validate_mcp_arguments(tool, {})
    with pytest.raises(ConnectorError, match="value_not_in_enum:service"):
        validate_mcp_arguments(tool, {"service": "unknown"})
    with pytest.raises(ConnectorError, match="invalid_mcp_arguments"):
        validate_mcp_arguments(tool, ["not-an-object"])

    # SSRF / HTTPS enforcement outside demo mode.
    with pytest.raises(ConnectorError, match="https_required"):
        check_base_url("http://mcp.example.com/mcp", demo=False)
    with pytest.raises(ConnectorError, match="blocked_address"):
        check_base_url("https://127.0.0.1/mcp", demo=False)
    with pytest.raises(ConnectorError, match="blocked_address"):
        check_base_url("https://169.254.169.254/latest", demo=False)


def test_remote_mcp_discovery_read_execution_and_secret_redaction(platform):  # noqa: F811
    org = organization(platform)
    handler, mcp_calls = make_mcp_server(sse=True)
    platform.connector_reply = handler

    created = platform.post(
        ADMIN,
        "/connectors",
        {
            "name": "SRE MCP Server",
            "kind": "mcp",
            "base_url": MCP_URL,
            "auth_scheme": "bearer",
            "team_id": org["secops"]["id"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    cid = body["id"]
    assert body["kind"] == "mcp"
    assert body["operations"] == []

    # Credential missing blocks discovery; non-lead dev cannot manage or discover team MCP tools.
    assert platform.post(ADMIN, f"/connectors/{cid}/discover", {}).status_code == 409
    assert platform.post(OTHER, f"/connectors/{cid}/discover", {}).status_code == 403
    assert platform.post(THIRD, f"/connectors/{cid}/discover", {}).status_code == 404

    assert (
        platform.put(
            ADMIN, f"/connectors/{cid}/credential", {"scope": "team", "value": TEAM_TOKEN}
        ).status_code
        == 200
    )
    assert (
        platform.put(
            OTHER, f"/connectors/{cid}/credential", {"scope": "user", "value": USER_TOKEN}
        ).status_code
        == 200
    )

    # Discover paginated tools over SSE Streamable HTTP.
    synced = platform.post(ADMIN, f"/connectors/{cid}/discover", {})
    assert synced.status_code == 200, synced.text
    synced_body = synced.json()
    assert synced_body["mcp"]["server_info"] == {"name": "mock-sre-mcp", "version": "2.1.0"}
    assert synced_body["mcp"]["synced_at"] is not None
    by_id = {op["operation_id"]: op for op in synced_body["operations"]}
    assert set(by_id) == {"lookup_service_health", "trigger_rollback", "restart_pod"}
    assert by_id["lookup_service_health"]["read_only"] is True
    assert by_id["lookup_service_health"]["method"] == "READ"
    assert by_id["trigger_rollback"]["read_only"] is False
    assert by_id["trigger_rollback"]["method"] == "WRITE"
    # Unannotated tool defaults safely to WRITE.
    assert by_id["restart_pod"]["read_only"] is False
    assert by_id["restart_pod"]["method"] == "WRITE"

    # Session ID returned by initialize was propagated on tools/list.
    list_calls = [c for c in mcp_calls if c["method"] == "tools/list"]
    assert len(list_calls) == 2
    assert all(c["session_id"] == "sess-mcp-001" for c in list_calls)

    # Read-only MCP tool executes immediately with personal key precedence and redacts echoed secret.
    ran = platform.post(
        OTHER,
        f"/connectors/{cid}/call",
        {"operation_id": "lookup_service_health", "arguments": {"service": "gateway"}},
    )
    assert ran.status_code == 201, ran.text
    ran_json = ran.json()
    assert ran_json["status"] == "done" and ran_json["http_status"] == 200
    assert ran_json["method"] == "READ" and ran_json["path"] == "mcp://lookup_service_health"
    assert REDACTED in ran_json["response"]
    assert mcp_calls[-1]["auth"] == f"Bearer {USER_TOKEN}"

    # Verify secrets never leak to API responses or stored DB rows.
    visible = [
        ran.text,
        synced.text,
        platform.get(OTHER, f"/connectors/{cid}").text,
        platform.get(OTHER, f"/connectors/{cid}/calls").text,
    ]
    with platform.gateway.store.engine.connect() as c:
        stored = [
            json.dumps([dict(r) for r in c.execute(select(table)).mappings()], default=str)
            for table in (connector_calls, events, credentials)
        ]
    for text in visible + stored:
        assert TEAM_TOKEN not in text and USER_TOKEN not in text


def test_remote_mcp_writes_require_requesters_approval(platform):  # noqa: F811
    org = organization(platform)
    handler, mcp_calls = make_mcp_server()
    platform.connector_reply = handler

    cid = platform.post(
        ADMIN,
        "/connectors",
        {
            "name": "SRE MCP Server",
            "kind": "mcp",
            "base_url": MCP_URL,
            "auth_scheme": "bearer",
            "team_id": org["secops"]["id"],
        },
    ).json()["id"]
    platform.put(ADMIN, f"/connectors/{cid}/credential", {"scope": "team", "value": TEAM_TOKEN})
    assert platform.post(ADMIN, f"/connectors/{cid}/discover", {}).status_code == 200
    before = len([c for c in mcp_calls if c["method"] == "tools/call"])

    # Both destructiveHint=True and unannotated tools stop in pending_approval.
    pending_rb = platform.post(
        OTHER,
        f"/connectors/{cid}/call",
        {"operation_id": "trigger_rollback", "arguments": {"service": "workers", "reason": "high latency"}},
    )
    assert pending_rb.status_code == 201 and pending_rb.json()["status"] == "pending_approval"
    pending_pod = platform.post(
        OTHER,
        f"/connectors/{cid}/call",
        {"operation_id": "restart_pod", "arguments": {"pod": "workers-2"}},
    )
    assert pending_pod.status_code == 201 and pending_pod.json()["status"] == "pending_approval"
    assert len([c for c in mcp_calls if c["method"] == "tools/call"]) == before

    # Pending approvals endpoint lists them only for the requester.
    my_pending = platform.get(OTHER, "/connector-calls/pending").json()["data"]
    assert {p["action"] for p in my_pending} == {"trigger_rollback", "restart_pod"}
    assert all(p["kind"] == "mcp" and p["source"] == "connector" for p in my_pending)
    assert platform.get(ADMIN, "/connector-calls/pending").json()["data"] == []
    assert platform.get(THIRD, "/connector-calls/pending").json()["data"] == []

    rb_id = pending_rb.json()["id"]
    pod_id = pending_pod.json()["id"]
    # Neither admin nor outsider may approve OTHER's call.
    assert platform.post(ADMIN, f"/connector-calls/{rb_id}/approve").status_code == 404
    assert platform.post(THIRD, f"/connector-calls/{rb_id}/approve").status_code == 404

    # Approving executes exactly once; second approval returns 409.
    approved = platform.post(OTHER, f"/connector-calls/{rb_id}/approve")
    assert approved.status_code == 200 and approved.json()["status"] == "done"
    assert TEAM_TOKEN not in approved.text
    tool_execs = [c for c in mcp_calls if c["method"] == "tools/call"]
    assert len(tool_execs) == before + 1
    assert tool_execs[-1]["params"] == {
        "name": "trigger_rollback",
        "arguments": {"service": "workers", "reason": "high latency"},
    }
    assert platform.post(OTHER, f"/connector-calls/{rb_id}/approve").status_code == 409
    assert len([c for c in mcp_calls if c["method"] == "tools/call"]) == before + 1

    # Rejecting prevents execution permanently.
    rejected = platform.post(OTHER, f"/connector-calls/{pod_id}/reject")
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert platform.post(OTHER, f"/connector-calls/{pod_id}/approve").status_code == 409
    assert len([c for c in mcp_calls if c["method"] == "tools/call"]) == before + 1


def test_personal_no_auth_remote_mcp_server(platform):  # noqa: F811
    handler, mcp_calls = make_mcp_server(require_auth=None)
    platform.connector_reply = handler

    created = platform.post(
        OTHER,
        "/connectors",
        {
            "name": "Public Docs MCP",
            "kind": "mcp",
            "base_url": MCP_URL,
            "auth_scheme": "none",
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    assert platform.post(OTHER, f"/connectors/{cid}/discover", {}).status_code == 200
    ran = platform.post(
        OTHER,
        f"/connectors/{cid}/call",
        {"operation_id": "lookup_service_health", "arguments": {"service": "gateway"}},
    )
    assert ran.status_code == 201 and ran.json()["status"] == "done"
    assert mcp_calls[-1]["auth"] == ""
    # Private personal MCP server is invisible to other users.
    assert platform.get(THIRD, f"/connectors/{cid}").status_code == 404


def test_remote_mcp_tools_in_chat_and_autonomous_agents(real_model):  # noqa: F811
    env = real_model
    org = organization(env)
    handler, mcp_calls = make_mcp_server(require_auth=TEAM_TOKEN)
    env.connector_reply = handler

    cid = env.post(
        ADMIN,
        "/connectors",
        {
            "name": "SRE MCP Server",
            "kind": "mcp",
            "base_url": MCP_URL,
            "auth_scheme": "bearer",
            "team_id": org["secops"]["id"],
        },
    ).json()["id"]
    env.put(ADMIN, f"/connectors/{cid}/credential", {"scope": "team", "value": TEAM_TOKEN})
    assert env.post(ADMIN, f"/connectors/{cid}/discover", {}).status_code == 200

    # 1. Autonomous Agent receives ONLY read-only MCP tools (never trigger_rollback or restart_pod).
    agent = env.post(
        ADMIN,
        "/agents",
        {"team_id": org["secops"]["id"], "name": "SRE Monitor", "connector_ids": [cid]},
    ).json()
    agent_bindings = env.platform.connectors.bindings(agent, OTHER, [org["secops"]["id"]], writes=False)
    assert {b["operation_id"] for b in agent_bindings} == {"lookup_service_health"}

    # 2. Chat exposes both read and write MCP tools to team members, never to outsiders.
    read_tool_name = f"c{cid}__lookup_service_health"
    write_tool_name = f"c{cid}__trigger_rollback"
    session = env.post(OTHER, "/chat/sessions").json()["data"]["id"]
    env.model_replies += [
        completion(
            tool_calls=[
                {
                    "id": "call_read",
                    "type": "function",
                    "function": {"name": read_tool_name, "arguments": json.dumps({"service": "workers"})},
                },
                {
                    "id": "call_write",
                    "type": "function",
                    "function": {
                        "name": write_tool_name,
                        "arguments": json.dumps({"service": "workers", "reason": "degraded zone-2"}),
                    },
                },
            ]
        ),
        completion("Checked workers health and queued the rollback for your approval."),
    ]
    sent = env.post(OTHER, f"/chat/sessions/{session}/prompt", {"text": "Check workers and roll back"})
    assert sent.status_code == 202, sent.text
    env.settle()

    # Model was offered MCP tools; read ran immediately, write stayed pending_approval!
    offered = {t["function"]["name"] for t in env.model_requests[0].get("tools") or []}
    assert {read_tool_name, write_tool_name} <= offered
    ctx = env.get(OTHER, f"/chat/sessions/{session}/context").json()["data"]
    by_name = {s["name"]: s for s in ctx["steps"]}
    assert by_name[read_tool_name]["status"] == "ok"
    assert by_name[write_tool_name]["status"] == "pending"

    pending = env.get(OTHER, "/connector-calls/pending").json()["data"]
    assert len(pending) == 1
    assert pending[0]["action"] == "trigger_rollback"
    assert pending[0]["by_agent"] is True
    assert by_name[write_tool_name]["approval_id"] == pending[0]["id"]
    # Remote MCP server executed lookup_service_health, NOT trigger_rollback yet.
    assert [c["params"]["name"] for c in mcp_calls if c["method"] == "tools/call"] == [
        "lookup_service_health"
    ]

    # Approving executes the queued MCP write tool.
    approved = env.post(OTHER, f"/connector-calls/{pending[0]['id']}/approve")
    assert approved.status_code == 200 and approved.json()["status"] == "done"
    assert [c["params"]["name"] for c in mcp_calls if c["method"] == "tools/call"] == [
        "lookup_service_health",
        "trigger_rollback",
    ]

    # Outsider in Chat never sees the team's MCP tools.
    outsider_session = env.post(THIRD, "/chat/sessions").json()["data"]["id"]
    env.model_replies.append(completion("No SRE tools available."))
    env.post(THIRD, f"/chat/sessions/{outsider_session}/prompt", {"text": "Check workers"})
    env.settle()
    outsider_offered = {t["function"]["name"] for t in env.model_requests[-1].get("tools") or []}
    assert read_tool_name not in outsider_offered and write_tool_name not in outsider_offered


@pytest.mark.asyncio
async def test_demo_mcp_endpoint_end_to_end(tmp_path):
    key_file = tmp_path / "key"
    key_file.write_text("demo-fernet-key-seed")
    app = FastAPI()
    install_demo_mcp(app, key_file)
    token = demo_api_key(key_file)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo") as client:
        # Missing/wrong token is rejected with 401.
        assert (
            await client.post(DEMO_MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        ).status_code == 401

        auth = {"Authorization": f"Bearer {token}"}
        init = await client.post(
            DEMO_MCP_PATH,
            headers=auth,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            },
        )
        assert init.status_code == 200
        assert init.headers.get("mcp-session-id")
        assert init.json()["result"]["serverInfo"]["name"] == "kubbiai-sre-mcp"

        listed = await client.post(
            DEMO_MCP_PATH,
            headers={**auth, "Mcp-Session-Id": init.headers["mcp-session-id"]},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        tools = {t["name"]: t for t in listed.json()["result"]["tools"]}
        assert set(tools) == {"lookup_service_health", "search_incident_runbooks", "trigger_rollback"}
        assert classify_read_only(tools["lookup_service_health"]) is True
        assert classify_read_only(tools["search_incident_runbooks"]) is True
        assert classify_read_only(tools["trigger_rollback"]) is False

        health = await client.post(
            DEMO_MCP_PATH,
            headers=auth,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "lookup_service_health", "arguments": {"service": "workers"}},
            },
        )
        assert health.status_code == 200
        assert health.json()["result"]["structuredContent"]["status"] == "degraded"

        rollback = await client.post(
            DEMO_MCP_PATH,
            headers=auth,
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "trigger_rollback", "arguments": {"service": "workers", "reason": "test"}},
            },
        )
        assert rollback.status_code == 200
        assert rollback.json()["result"]["structuredContent"]["status"] == "rolled_back"
