"""ARTEX Security integration tests: manifest, OCSF polling, real-time webhook, READ/HITL WRITE tools,
remote edge execution, and curated SOC/Red Team skills."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from kubbiai.platform.demo_security import DEMO_SECURITY_TOOLS
from kubbiai.platform.integrations.adapters.manifest_store import MANIFESTS
from kubbiai.platform.integrations.application.agent_tools import AgentTools
from kubbiai.platform.integrations.domain.actions import ActionError, parse_actions
from kubbiai.platform.integrations.domain.artex_webhook import (
    MAX_WEBHOOK_ITEMS,
    parse_artex_webhook,
    verify_webhook_secret,
)
from kubbiai.platform.shared.domain.errors import Invalid
from kubbiai.tool_executor import answer_for
from tests.platform_fixtures import ADMIN, OTHER, organization, platform  # noqa: F401
from tests.test_platform_alert_sources import tools

S = "/integrations/alert-sources"
T = "/integrations/tools"
API = "/kubbi/platform/api"

ARTEX_CONNECT = {
    "kind": "artex",
    "config": {
        "base_url": DEMO_SECURITY_TOOLS["artex"]["base_url"],
        "username": DEMO_SECURITY_TOOLS["artex"]["username"],
    },
    "secrets": {
        "password": DEMO_SECURITY_TOOLS["artex"]["password"],
        "webhook_secret": DEMO_SECURITY_TOOLS["artex"]["webhook_secret"],
    },
}


# Pure domain ----------------------------------------------------------------------------------------


def test_patch_action_requires_write_flag():
    with pytest.raises(ActionError, match="actions.mutate.write"):
        parse_actions(
            {
                "mutate": {
                    "label": "Unsafe read PATCH",
                    "request": {"method": "PATCH", "path": "/api/exploration/findings/1"},
                }
            },
            set(),
        )
    parsed = parse_actions(
        {
            "mutate": {
                "label": "Safe write PATCH",
                "write": True,
                "request": {"method": "PATCH", "path": "/api/exploration/findings/1"},
            }
        },
        set(),
    )
    assert parsed["mutate"].write is True and parsed["mutate"].method == "PATCH"


def test_artex_webhook_secret_and_payload_parsing():
    assert verify_webhook_secret("top-secret", header_secret="top-secret", authorization=None)
    assert verify_webhook_secret("top-secret", header_secret=None, authorization="Bearer top-secret")
    assert not verify_webhook_secret("top-secret", header_secret="wrong", authorization=None)
    assert not verify_webhook_secret(None, header_secret="top-secret", authorization=None)
    assert not verify_webhook_secret("top-secret", header_secret=None, authorization="Basic abc")

    batch = parse_artex_webhook(
        {
            "title": "ARTEX findings batch",
            "batch": True,
            "count": 2,
            "sent_at": "2026-12-08T12:00:00Z",
            "items": [
                {
                    "finding_id": 701,
                    "name": "Exposed admin route",
                    "vulnclass": "Broken Access Control",
                    "severity": "critical",
                    "summary": "Unauthenticated access to /admin.",
                    "assets": ["https://zone-3-app-api-09.kubbiai.example/admin"],
                    "detail_url": "https://artex.internal/findings/701",
                },
                {
                    "finding_id": 702,
                    "vulnclass": "Security Misconfiguration",
                    "severity": "medium",
                    "from_status": "confirmed",
                    "to_status": "fixed",
                    "status_label": "Confirmed -> Fixed",
                    "assets": [{"label": "zone-1-s3-gateway.kubbiai.example"}],
                },
            ],
        },
        base_url="https://artex.internal",
    )
    assert len(batch) == 2
    assert (batch[0].uid, batch[0].severity_id, batch[0].status_id, batch[0].device_hostname) == (
        "701",
        5,
        1,
        "zone-3-app-api-09.kubbiai.example",
    )
    assert (batch[1].uid, batch[1].severity_id, batch[1].status_id, batch[1].closed) == (
        "702",
        3,
        4,
        True,
    )
    assert batch[1].src_url == "https://artex.internal/findings/702"

    with pytest.raises(Invalid, match="webhook_too_many_items"):
        parse_artex_webhook({"items": [{"finding_id": i, "name": "x"} for i in range(MAX_WEBHOOK_ITEMS + 1)]})
    with pytest.raises(Invalid, match="webhook_no_findings"):
        parse_artex_webhook({"items": []})


def test_artex_manifest_declares_stream_reads_and_hitl_writes():
    m = MANIFESTS["artex"]
    assert m.available and m.edges is True and m.auth.type == "login_token"
    assert [s.id for s in m.streams] == ["findings"]
    reads = {k for k, a in m.actions.items() if not a.write}
    writes = {k for k, a in m.actions.items() if a.write}
    assert reads == {
        "list_assets",
        "asset_counts",
        "list_findings",
        "get_finding",
        "get_finding_lineage",
        "finding_asset_tree",
        "list_finding_retests",
        "search_traffic",
        "get_traffic_exchange",
        "list_tasks",
        "get_task_outcome",
        "list_pending_approvals",
    }
    assert writes == {
        "start_finding_retest",
        "update_finding_status",
        "create_task",
        "control_task",
        "decide_intercept",
    }


# End-to-end platform integration --------------------------------------------------------------------


@pytest.fixture
def artex_env(platform):  # noqa: F811
    platform.platform.alert_runtime.http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=tools(time.time))
    )
    org = organization(platform)
    platform.secops = org["secops"]["id"]
    return platform


def connect_artex(env, *, with_webhook_secret: bool = True, **extra) -> dict:
    secrets = {"password": DEMO_SECURITY_TOOLS["artex"]["password"]}
    if with_webhook_secret:
        secrets["webhook_secret"] = DEMO_SECURITY_TOOLS["artex"]["webhook_secret"]
    res = env.post(
        ADMIN,
        S,
        {
            "kind": "artex",
            "team_id": env.secops,
            "config": ARTEX_CONNECT["config"],
            "secrets": secrets,
            **extra,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_optional_webhook_secret_test_and_ocsf_polling(artex_env):
    env = artex_env
    # Creating without optional webhook_secret succeeds and tests cleanly via login_token JWT.
    source = connect_artex(env, with_webhook_secret=False, min_severity="medium", create_sla=True)
    assert source["kind"] == "artex" and source["item_type"] == "incident"
    assert source["webhook_url"] == f"{API}{S}/{source['id']}/webhook"

    probe = env.post(ADMIN, S + "/test", {"source_id": source["id"]}).json()
    assert probe["ok"] is True and probe["count"] == 3
    assert any("metrics" in item["title"].lower() for item in probe["sample"])

    # Polling opens OCSF Work Items on the SecOps board.
    polled = env.post(ADMIN, f"{S}/{source['id']}/read")
    assert polled.status_code == 200, polled.text
    env.settle()
    items = env.post(ADMIN, "/work/items/search", {"limit": 200}).json()["data"]
    artex_items = [i for i in items if i.get("team_id") == env.secops and "artex" in (i.get("labels") or [])]
    assert len(artex_items) == 3
    assert any("zone-3-app-api-09.kubbiai.example" in i["title"] for i in artex_items)

    # Without a configured webhook_secret, inbound webhook calls are refused (401).
    denied = env.client.post(
        source["webhook_url"],
        json={"finding_id": 999, "name": "Test", "severity": "high"},
        headers={"X-Webhook-Secret": "anything"},
    )
    assert denied.status_code == 401


def test_realtime_webhook_opens_updates_closes_and_deduplicates(artex_env):
    env = artex_env
    source = connect_artex(env, with_webhook_secret=True, min_severity="low", create_sla=True)
    hook_url = source["webhook_url"]
    secret = DEMO_SECURITY_TOOLS["artex"]["webhook_secret"]

    # Invalid secret -> 401.
    bad = env.client.post(
        hook_url,
        json={"finding_id": 888, "name": "SQLi probe", "severity": "critical"},
        headers={"X-Webhook-Secret": "wrong-secret"},
    )
    assert bad.status_code == 401

    # Valid secret opens a new item immediately.
    created = env.client.post(
        hook_url,
        json={
            "title": "New finding",
            "batch": False,
            "count": 1,
            "sent_at": "2026-12-08T12:00:00Z",
            "items": [
                {
                    "finding_id": 888,
                    "name": "SSRF on webhook preview service",
                    "vulnclass": "SSRF",
                    "severity": "critical",
                    "summary": "Unvalidated egress request reached metadata endpoint.",
                    "assets": ["https://zone-3-app-api-09.kubbiai.example/preview"],
                }
            ],
        },
        headers={"X-Webhook-Secret": secret},
    )
    assert created.status_code == 200 and created.json() == {"ok": True, "received": 1}
    env.settle()

    items = env.post(ADMIN, "/work/items/search", {"limit": 200}).json()["data"]
    matched = [
        i for i in items if i.get("team_id") == env.secops and "SSRF on webhook preview service" in i["title"]
    ]
    assert len(matched) == 1
    item_key = matched[0]["key"]
    assert matched[0]["priority"] == 1  # critical -> highest priority

    # Status change webhook (via Authorization: Bearer) closes the same item cleanly without duplicating.
    closed = env.client.post(
        hook_url,
        json={
            "items": [
                {
                    "finding_id": 888,
                    "name": "SSRF on webhook preview service",
                    "vulnclass": "SSRF",
                    "severity": "critical",
                    "from_status": "confirmed",
                    "to_status": "fixed",
                    "status_label": "Confirmed -> Fixed",
                }
            ]
        },
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert closed.status_code == 200
    env.settle()

    items_after = env.post(ADMIN, "/work/items/search", {"limit": 200}).json()["data"]
    assert (
        len(
            [
                i
                for i in items_after
                if i.get("team_id") == env.secops and "SSRF on webhook preview service" in i["title"]
            ]
        )
        == 1
    )
    detail = env.get(ADMIN, f"/work/items/{item_key}").json()
    assert detail["status"] == "concluido" and detail["origin"]["status"] == "fixed"


def test_artex_read_and_hitl_write_actions_via_tool_gateway(artex_env):
    env = artex_env
    source = connect_artex(env)
    sid = source["id"]

    # 1. All 12 READ actions execute immediately through Tool Gateway.
    assets = env.post(OTHER, T + "/artex/list_assets", {"source_id": sid, "params": {"dsl": "zone-3"}}).json()
    assert assets["result"]["count"] >= 1
    assert any("zone-3-app-api-09" in str(a) for a in assets["result"]["assets"])

    counts = env.post(OTHER, T + "/artex/asset_counts", {"source_id": sid}).json()
    assert counts["result"]["subdomain"] == 3

    findings = env.post(
        OTHER, T + "/artex/list_findings", {"source_id": sid, "params": {"severity": "critical"}}
    ).json()
    assert findings["result"]["total"] == 1 and findings["result"]["items"][0]["id"] == "101"

    detail = env.post(
        OTHER, T + "/artex/get_finding", {"source_id": sid, "params": {"finding_id": "101"}}
    ).json()
    assert "## Remediation" in detail["result"]["report"]

    lineage = env.post(
        OTHER, T + "/artex/get_finding_lineage", {"source_id": sid, "params": {"finding_id": "101"}}
    ).json()
    assert len(lineage["result"]["nodes"]) == 3 and len(lineage["result"]["edges"]) == 2

    tree = env.post(OTHER, T + "/artex/finding_asset_tree", {"source_id": sid}).json()
    assert tree["result"]["total"] >= 3

    retests = env.post(
        OTHER, T + "/artex/list_finding_retests", {"source_id": sid, "params": {"finding_id": "101"}}
    ).json()
    assert len(retests["result"]["retests"]) == 1

    traffic = env.post(
        OTHER, T + "/artex/search_traffic", {"source_id": sid, "params": {"host": "zone-3-app-api-09"}}
    ).json()
    assert traffic["result"]["total"] == 1 and traffic["result"]["exchanges"][0]["id"] == "tx-101"

    exch = env.post(
        OTHER, T + "/artex/get_traffic_exchange", {"source_id": sid, "params": {"id": "tx-101"}}
    ).json()
    assert exch["result"]["resp"]["status"] == 200

    tasks = env.post(OTHER, T + "/artex/list_tasks", {"source_id": sid}).json()
    assert tasks["result"]["active"] == "12"

    outcome = env.post(
        OTHER, T + "/artex/get_task_outcome", {"source_id": sid, "params": {"task_id": "12"}}
    ).json()
    assert outcome["result"]["task_id"] == "12"

    pending_ic = env.post(OTHER, T + "/artex/list_pending_approvals", {"source_id": sid}).json()
    assert len(pending_ic["result"]["pending"]) == 1

    # 2. WRITE actions always wait for explicit human approval; agents cannot self-approve.
    retest_req = env.client.post(
        API + T + "/artex/start_finding_retest",
        json={"source_id": sid, "params": {"finding_id": "101", "notes": "Verify Cloudflare block + PR #42"}},
        headers={**env.headers(OTHER), "X-Tool-Caller": "agent"},
    ).json()
    assert retest_req["status"] == "pending_approval"

    self_approve = env.client.post(
        API + T + f"/calls/{retest_req['call_id']}/approve",
        headers={**env.headers(OTHER), "X-Tool-Caller": "agent"},
    )
    assert self_approve.status_code == 403 and self_approve.json()["detail"] == "agents_cannot_approve"

    approved_retest = env.post(OTHER, T + f"/calls/{retest_req['call_id']}/approve")
    assert approved_retest.status_code == 200, approved_retest.text
    retests_after = env.post(
        OTHER, T + "/artex/list_finding_retests", {"source_id": sid, "params": {"finding_id": "101"}}
    ).json()
    assert len(retests_after["result"]["retests"]) == 2

    # 3. PATCH update_finding_status via HITL approval.
    patch_req = env.post(
        OTHER,
        T + "/artex/update_finding_status",
        {"source_id": sid, "params": {"finding_id": "101", "status": "fixed"}},
    ).json()
    assert patch_req["status"] == "pending_approval"
    assert env.post(OTHER, T + f"/calls/{patch_req['call_id']}/approve").status_code == 200
    updated = env.post(
        OTHER, T + "/artex/get_finding", {"source_id": sid, "params": {"finding_id": "101"}}
    ).json()
    assert updated["result"]["status"] == "fixed"

    # 4. create_task (enforces target_gate=True), control_task, and decide_intercept via HITL.
    task_req = env.post(
        OTHER,
        T + "/artex/create_task",
        {
            "source_id": sid,
            "params": {
                "name": "SOC CVE verification · zone-3",
                "description": "Authorized scope: zone-3-app-api-09.kubbiai.example",
                "goal": "Confirm /internal/metrics returns 403 after ingress hardening",
                "timeout_seconds": 600,
            },
        },
    ).json()
    created_task = env.post(OTHER, T + f"/calls/{task_req['call_id']}/approve").json()
    assert created_task["result"]["target_gate"] is True

    pause_req = env.post(
        OTHER, T + "/artex/control_task", {"source_id": sid, "params": {"task_id": "12", "action": "pause"}}
    ).json()
    paused = env.post(OTHER, T + f"/calls/{pause_req['call_id']}/approve").json()
    assert paused["result"]["paused"] is True

    decide_req = env.post(
        OTHER,
        T + "/artex/decide_intercept",
        {"source_id": sid, "params": {"pending_id": "501", "decision": "denied"}},
    ).json()
    decided = env.post(OTHER, T + f"/calls/{decide_req['call_id']}/approve").json()
    assert decided["result"]["ok"] is True
    assert (
        env.post(OTHER, T + "/artex/list_pending_approvals", {"source_id": sid}).json()["result"]["pending"]
        == []
    )


def test_artex_agent_tools_and_remote_edge_execution(artex_env):
    env = artex_env
    assert (
        env.post(
            ADMIN, "/integrations/edges", {"key": "zone-red", "name": "Red Team Private Zone"}
        ).status_code
        == 201
    )
    source = connect_artex(env, edge="zone-red")
    sid = source["id"]

    # AgentTools exposes READ tools for autonomous runs and adds HITL-gated WRITE tools for Chat.
    agent_tools = AgentTools(env.platform.connectors, env.platform.tool_gateway)
    read_bindings = agent_tools.bindings({"id": 1}, OTHER, [env.secops], writes=False)
    write_bindings = agent_tools.bindings({"id": 1}, OTHER, [env.secops], writes=True)
    read_ops = {
        b["operation_id"] for b in read_bindings if (b.get("gateway_action") or {}).get("kind") == "artex"
    }
    all_ops = {
        b["operation_id"] for b in write_bindings if (b.get("gateway_action") or {}).get("kind") == "artex"
    }
    assert "list_assets" in read_ops and "start_finding_retest" not in read_ops
    assert "start_finding_retest" in all_ops and "create_task" in all_ops

    # Edge executor claims and executes an ARTEX call in a private zone without exposing ARTEX publicly.
    token = env.post(ADMIN, "/integrations/edges/zone-red/token").json()["token"]
    exec_headers = {"Authorization": f"Bearer {token}", "X-Executor-Name": "artex-edge-1"}
    # Mark executor online before queuing.
    poll = env.client.post("/kubbi/platform/executors/zone-red/claim", headers=exec_headers)
    assert poll.status_code == 204

    # Queue the remote read asynchronously while the edge executor claims & answers it.
    import threading

    holder: dict = {}

    def invoke():
        holder["res"] = env.post(
            OTHER, T + "/artex/list_assets", {"source_id": sid, "params": {"type": "subdomain"}}
        )

    worker = threading.Thread(target=invoke)
    worker.start()
    job = None
    for _ in range(50):
        claimed = env.client.post("/kubbi/platform/executors/zone-red/claim", headers=exec_headers)
        if claimed.status_code == 200:
            job = claimed.json()
            break
        time.sleep(0.05)
    assert job is not None and job["kind"] == "artex" and job["action"] == "list_assets"
    runtime = env.platform.alert_runtime
    answer = asyncio.run(answer_for(runtime, job))
    done = env.client.post(
        f"/kubbi/platform/executors/zone-red/calls/{job['call_id']}", json=answer, headers=exec_headers
    )
    assert done.status_code == 200
    worker.join(timeout=10)
    assert holder["res"].status_code == 200, holder["res"].text
    assert holder["res"].json()["result"]["count"] == 3
