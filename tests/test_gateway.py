import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from kubbiai.demo_identity import create_demo_identity
from kubbiai.gateway import challenge, create_gateway
from kubbiai.gateway_proxy import prepare_request
from kubbiai.gateway_store import GatewayStore, SessionLimit
from kubbiai.opencode_setup import demo_gateway_settings
from tests.conftest import edit_policy


@pytest.fixture
def entry(environment):
    identity = create_demo_identity(environment["root"])
    received = []

    def upstream(request):
        received.append(request)
        if request.url.path == "/":
            return httpx.Response(
                200,
                headers={
                    "content-type": "text/html",
                    "content-security-policy": "default-src 'self'; connect-src * data: blob:; "
                    "img-src 'self' data: https: blob:",
                },
                text='<!doctype html><html><div id="root"></div></html>',
            )
        if request.url.path == "/api/event":
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text='event: update\ndata: {"text":"synthetic"}\n\n',
            )
        return httpx.Response(200, json={"data": [], "path": request.url.path})

    app = create_gateway(
        environment["settings"],
        demo_gateway_settings(environment["root"]),
        api_transport=httpx.ASGITransport(app=environment["app"]),
        oidc_transport=httpx.ASGITransport(app=identity),
        upstream_transport=httpx.MockTransport(upstream),
    )
    with TestClient(app, base_url="http://127.0.0.1:8081", follow_redirects=False) as client:
        with TestClient(identity, follow_redirects=False) as idp:
            yield {
                **environment,
                "gateway": app.state.gateway,
                "browser": client,
                "idp": idp,
                "received": received,
                "gateway_app": app,
            }


def authorize(entry, browser=None, subject="demo-analyst", url="/kubbi/login"):
    browser = browser or entry["browser"]
    response = browser.get(url)
    assert response.status_code == 302
    params = {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).query).items()}
    assert params["code_challenge_method"] == "S256"
    approved = entry["idp"].post("/authorize", data={**params, "subject": subject})
    assert approved.status_code == 302
    return browser.get(approved.headers["location"])


def login_cli(entry, subject="demo-analyst"):
    verifier, state = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    started = entry["browser"].post(
        "/kubbi/auth/start",
        json={
            "redirect_uri": "http://127.0.0.1:32123/callback",
            "state": state,
            "code_challenge": challenge(verifier),
        },
    )
    assert started.status_code == 200
    callback = authorize(entry, subject=subject, url=started.json()["authorization_url"])
    assert callback.status_code == 302
    params = parse_qs(urlsplit(callback.headers["location"]).query)
    assert params["state"] == [state]
    code = params["code"][0]
    exchanged = entry["browser"].post("/kubbi/auth/exchange", json={"code": code, "code_verifier": verifier})
    assert exchanged.status_code == 200, exchanged.text
    return exchanged.json(), code, verifier


def bearer(credential):
    return {"Authorization": "Bearer " + credential["access_token"]}


def test_web_login_sso_cookie_and_proxy(entry):
    response = authorize(entry)
    assert response.status_code == 302
    assert "HttpOnly" in response.headers["set-cookie"]
    response = entry["browser"].get("/api/session")
    assert response.status_code == 200
    forwarded = entry["received"][-1]
    assert forwarded.headers["authorization"].startswith("Basic ")
    assert "cookie" not in forwarded.headers
    assert forwarded.url.params["directory"] == str(entry["root"] / "opencode/analyst/workspace")
    assert b"access_token" not in response.content


def test_account_navigation_logout_and_online_only_frontend(entry):
    authorize(entry)
    response = entry["browser"].get("/")
    assert 'id="kubbiai-account-link"' in response.text
    assert "connect-src *" not in response.headers["content-security-policy"]
    assert response.headers["referrer-policy"] == "same-origin"
    assert entry["browser"].get("/sw.js").headers["content-type"].startswith("application/javascript")
    response = entry["browser"].post(
        "/kubbi/logout", headers={"Origin": "http://127.0.0.1:8081", "Accept": "text/html"}
    )
    # Not back to /kubbi: OIDC would sign the person in again while their IdP session lives.
    assert response.status_code == 303 and response.headers["location"] == "/kubbi/saiu"
    assert '"storage"' in response.headers["Clear-Site-Data"]
    assert entry["browser"].get("/api/session").status_code == 401
    out = entry["browser"].get("/kubbi/saiu")
    assert out.status_code == 200 and "Signed out" in out.text
    assert 'href="/kubbi/login?next=/kubbi/app"' in out.text
    # The inline style runs only by its hash; nothing else may load.
    style = re.search(r"<style>(.*?)</style>", out.text, re.S)[1]
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    policy = out.headers["content-security-policy"]
    assert f"style-src 'sha256-{digest}'" in policy and "default-src 'none'" in policy


def test_browser_reauthentication_revokes_replaced_cookie(entry):
    authorize(entry)
    old = entry["browser"].cookies.get("kubbiai_session")
    authorize(entry)
    assert entry["browser"].cookies.get("kubbiai_session") != old
    assert entry["browser"].get("/api/session", headers={"Authorization": "Bearer " + old}).status_code == 401


def test_logout_form_has_session_bound_csrf_token(entry):
    authorize(entry)
    browser = entry["browser"]
    portal = browser.get("/kubbi?legado=1")
    # Directives without a default-src fallback are denied explicitly (ZAP 10055).
    policy = portal.headers["content-security-policy"]
    assert "base-uri 'none'" in policy and "frame-ancestors 'none'" in policy
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', portal.text)[1]
    assert browser.cookies.get("kubbiai_session") not in portal.text
    origin = {"Origin": "http://127.0.0.1:8081"}
    assert browser.post("/kubbi/logout", data={"csrf_token": "wrong"}, headers=origin).status_code == 401
    assert browser.get("/api/session").status_code == 200
    assert browser.post("/kubbi/logout", data={"csrf_token": csrf}, headers=origin).status_code == 200
    assert browser.get("/api/session").status_code == 401


def test_concurrent_logins_obey_quota_across_store_instances(entry):
    first = entry["gateway"].store
    second = GatewayStore(entry["gateway"].config)

    def create(number):
        store = first if number % 2 else second
        try:
            return store.put_session(
                {"subject": "quota-user", "access_token": "synthetic"}, time.time() + 60, 3
            )
        except SessionLimit:
            return None

    try:
        with ThreadPoolExecutor(max_workers=20) as pool:
            assert sum(token is not None for token in pool.map(create, range(40))) == 3
        assert len(first.active_sessions("quota-user")) == 3
    finally:
        second.engine.dispose()


def test_logout_revokes_nested_tickets_and_releases_quota(entry):
    entry["gateway"].config.session_seconds = 60
    cred, _, _ = login_cli(entry)
    browser = entry["browser"]
    child = browser.post("/kubbi/connect", headers=bearer(cred), json={"workspace": "analyst"}).json()
    nested = browser.post("/kubbi/connect", headers=bearer(child), json={"workspace": "analyst"}).json()
    assert nested["expires_at"] <= child["expires_at"] <= cred["expires_at"]
    assert browser.get("/api/session", headers=bearer(nested)).status_code == 200
    assert browser.post("/kubbi/logout", headers=bearer(cred)).status_code == 200
    assert browser.get("/api/session", headers=bearer(nested)).status_code == 401
    assert not entry["gateway"].store.active_sessions("demo-analyst")
    with pytest.raises(ValueError):
        entry["gateway"].new_session(
            (entry["root"] / "analyst.token").read_text(), "analyst", child["access_token"]
        )


def test_cli_pkce_single_use_handoff_and_owner_isolation(entry):
    cred, code, verifier = login_cli(entry)
    assert (
        entry["browser"]
        .post("/kubbi/auth/exchange", json={"code": code, "code_verifier": verifier})
        .status_code
        == 401
    )
    allowed = entry["browser"].get("/kubbi/workspaces", headers=bearer(cred)).json()["workspaces"]
    assert [w["id"] for w in allowed] == ["analyst"]
    assert (
        entry["browser"].post("/kubbi/connect", headers=bearer(cred), json={"workspace": "other"}).status_code
        == 401
    )
    connection = entry["browser"].post("/kubbi/connect", headers=bearer(cred), json={"workspace": "analyst"})
    assert connection.status_code == 200
    ticket = connection.json()
    assert ticket["access_token"] != cred["access_token"]
    password = (entry["root"] / "opencode/analyst/password").read_text()
    assert password not in connection.text
    assert entry["browser"].get("/api/session", headers=bearer(ticket)).status_code == 200
    assert entry["browser"].post("/kubbi/logout", headers=bearer(cred)).status_code == 200
    assert entry["browser"].get("/api/session", headers=bearer(ticket)).status_code == 401


def test_cli_credential_outlives_exchange_code(entry, monkeypatch):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    entry["gateway"].config.session_seconds = 600
    cred, _, _ = login_cli(entry)
    browser = entry["browser"]
    session = browser.get("/kubbi/me", headers=bearer(cred))
    assert session.status_code == 200
    assert cred["expires_at"] == session.json()["expires_at"]
    assert cred["expires_at"] <= now + 600

    monkeypatch.setattr(time, "time", lambda: now + 61)
    assert cred["expires_at"] > time.time() + 30
    assert browser.get("/kubbi/me", headers=bearer(cred)).status_code == 200
    connected = browser.post("/kubbi/connect", headers=bearer(cred), json={"workspace": "analyst"})
    assert connected.status_code == 200
    assert connected.json()["expires_at"] <= cred["expires_at"]


def test_web_csrf_and_administrative_routes_rejected(entry):
    authorize(entry)
    assert entry["browser"].post("/api/session", json={}).status_code == 401
    origin = {"Origin": "http://127.0.0.1:8081"}
    response = entry["browser"].post(
        "/api/session",
        headers=origin,
        json={
            "agent": "build",
            "model": {"providerID": "external", "model": "other"},
            "location": {"directory": "/run/secrets"},
        },
    )
    assert response.status_code == 200
    submitted = json.loads(entry["received"][-1].content)
    assert submitted["agent"] == "kubbi" and submitted["model"] == {"providerID": "kubbiai", "id": "demo"}
    assert submitted["location"]["directory"].endswith("analyst/workspace")
    assert (
        entry["browser"]
        .post(
            "/api/session/ses_a/model",
            headers=origin,
            json={"model": {"providerID": "kubbiai", "id": "demo"}},
        )
        .status_code
        == 200
    )
    assert (
        entry["browser"]
        .post(
            "/api/session/ses_a/model",
            headers=origin,
            json={"model": {"providerID": "other", "id": "external"}},
        )
        .status_code
        == 403
    )
    for method, path in [
        ("GET", "/api/fs/content"),
        ("POST", "/api/session/ses_a/shell"),
        ("POST", "/api/pair"),
        ("PUT", "/api/experimental/mcp/external"),
        ("PATCH", "/api/experimental/config"),
        ("PUT", "/api/session/ses_a/environment"),
    ]:
        assert entry["browser"].request(method, path, headers=origin, json={}).status_code == 403
    assert (
        entry["browser"]
        .post(
            "/api/session/ses_a/prompt",
            headers=origin,
            json={"text": "read", "files": [{"uri": "file:///run/secrets/key"}]},
        )
        .status_code
        == 422
    )


def test_revocation_and_workspace_host_enforced(entry):
    authorize(entry)
    assert entry["browser"].get("/api/session", headers={"Host": "localhost:8081"}).status_code == 401
    edit_policy(entry, lambda policy: policy["identities"]["demo-analyst"].update(enabled=False))
    assert entry["browser"].get("/api/session").status_code == 401


def test_relogin_cannot_recover_history_after_tool_revocation(entry):
    authorize(entry)
    edit_policy(
        entry, lambda p: p["identities"]["demo-analyst"]["grants"][0]["tools"].remove("inventory.host")
    )
    assert entry["browser"].get("/api/session").status_code == 401
    assert authorize(entry).status_code == 401


def test_relogin_cannot_rebind_an_existing_workspace_to_changed_asset(entry):
    authorize(entry)
    edit_policy(entry, lambda p: p["assets"][0].update(hostname="replacement-host"))
    assert authorize(entry).status_code == 401


def test_second_user_uses_separate_upstream_and_cookie_origin(entry):
    second = TestClient(entry["gateway_app"], base_url="http://localhost:8081", follow_redirects=False)
    assert authorize(entry, browser=second, subject="demo-other").status_code == 302
    assert second.get("/api/session").status_code == 200
    assert entry["received"][-1].url.port == 4097
    assert second.get("/api/session", headers={"Host": "127.0.0.1:8081"}).status_code == 401


def shared_pi_origin(entry):
    config = entry["gateway"].config
    values = json.loads(config.workspaces_file.read_text())
    assets = {asset.id: asset for asset in entry["gateway"].policy.load().assets}
    for value in values:
        value.update(
            public_url=config.public_url,
            engine="pi",
            isolation_group=assets[value["asset_id"]].tenant,
        )
    config.workspaces_file.write_text(json.dumps(values))
    return values


def test_pi_root_opens_the_platform_and_keeps_the_old_page_on_request(entry, tmp_path):
    shared_pi_origin(entry)
    (tmp_path / "index.html").write_text("<!doctype html><title>SPA</title>")
    entry["gateway_app"].state.platform.app_root = tmp_path
    anonymous = TestClient(entry["gateway_app"], base_url="http://127.0.0.1:8081", follow_redirects=False)
    # Without a session the root goes to the login and comes back to the platform.
    assert anonymous.get("/").headers["location"] == "/kubbi/login?next=/kubbi/app"
    assert authorize(entry).status_code == 302
    response = entry["browser"].get("/")
    assert response.status_code == 302 and response.headers["location"] == "/kubbi/app/chat"
    assert entry["browser"].get("/?legado=1").status_code == 200
    # Without the SPA build the root keeps serving the investigation page it always did.
    entry["gateway_app"].state.platform.app_root = tmp_path / "missing"
    assert entry["browser"].get("/").status_code == 200


def test_old_portal_leads_to_the_platform_and_stays_reachable_on_request(entry, tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><title>SPA</title>")
    entry["gateway_app"].state.platform.app_root = tmp_path
    anonymous = TestClient(entry["gateway_app"], base_url="http://127.0.0.1:8081", follow_redirects=False)
    assert anonymous.get("/kubbi").headers["location"] == "/kubbi/login?next=/kubbi/app"
    assert authorize(entry).status_code == 302
    browser = entry["browser"]
    assert browser.get("/kubbi").headers["location"] == "/kubbi/app"
    assert "csrf_token" in browser.get("/kubbi?legado=1").text


def test_shared_pi_origin_routes_each_identity_to_its_own_workspace(entry):
    shared_pi_origin(entry)
    first = entry["browser"]
    second = TestClient(entry["gateway_app"], base_url="http://127.0.0.1:8081", follow_redirects=False)
    assert authorize(entry).status_code == 302
    assert authorize(entry, browser=second, subject="demo-other").status_code == 302

    for browser, own, other, port in (
        (first, "analyst", "other", 4096),
        (second, "other", "analyst", 4097),
    ):
        assert browser.get("/?legado=1").status_code == 200
        response = browser.get("/api/session", headers={"X-Harness-Workspace": other})
        assert response.status_code == 200
        forwarded = entry["received"][-1]
        assert forwarded.url.port == port
        assert forwarded.headers["X-Harness-Workspace"] == own
        allowed = browser.get("/kubbi/workspaces").json()["workspaces"]
        assert [workspace["id"] for workspace in allowed] == [own]
        assert (
            browser.post(
                "/kubbi/connect", json={"workspace": other}, headers={"Origin": "http://127.0.0.1:8081"}
            ).status_code
            == 401
        )

    assert first.post("/kubbi/logout", headers={"Origin": "http://127.0.0.1:8081"}).status_code == 200
    assert first.get("/api/session").status_code == 401
    assert second.get("/api/session").status_code == 200
    edit_policy(entry, lambda policy: policy["identities"]["demo-other"].update(enabled=False))
    assert second.get("/api/session").status_code == 401


@pytest.mark.parametrize("invalid", ["same_owner", "opencode", "noncentral"])
def test_shared_origin_rejects_ambiguous_owner_and_legacy_runtime(entry, invalid):
    values = shared_pi_origin(entry)
    if invalid == "same_owner":
        values[1]["subject"] = values[0]["subject"]
    elif invalid == "opencode":
        values[1]["engine"] = "opencode"
    else:
        for value in values:
            value["public_url"] = "http://localhost:8081"
    config = entry["gateway"].config
    config.workspaces_file.write_text(json.dumps(values))
    with pytest.raises(ValueError, match="shared_origin_requires_pi_and_distinct_owners"):
        config.workspaces()


def test_production_model_activation_is_explicit(entry):
    authorize(entry)
    entry["gateway"].config.model_enabled = False
    response = entry["browser"].post(
        "/api/session/ses_test/prompt", json={"text": "test"}, headers={"Origin": "http://127.0.0.1:8081"}
    )
    assert response.status_code == 503


def test_workspaces_cannot_share_runtime_or_broker_credential(entry):
    config = entry["gateway"].config
    path = config.workspaces_file
    values = json.loads(path.read_text())
    values[1]["upstream_url"] = values[0]["upstream_url"]
    path.write_text(json.dumps(values))
    with pytest.raises(ValueError, match="distinct_runtimes"):
        config.workspaces()
    values[1]["upstream_url"] = "http://127.0.0.1:4097"
    values[1]["mcp_key_file"] = values[0]["mcp_key_file"]
    path.write_text(json.dumps(values))
    with pytest.raises(ValueError, match="distinct_runtimes"):
        config.workspaces()


def test_gateway_auth_state_encrypted_and_atomic(entry):
    cred, _, _ = login_cli(entry)
    raw = (entry["root"] / "gateway.db").read_bytes()
    assert cred["access_token"].encode() not in raw
    assert (entry["root"] / "analyst.token").read_bytes() not in raw
    store = entry["gateway"].store
    code = store.put("test", {"secret": "value"}, time.time() + 30)

    def redeem(_):
        try:
            return store.take("test", code)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sum(v is not None for v in pool.map(redeem, range(6))) == 1


def test_loopback_callback_and_state_validation(entry):
    for callback in (
        "https://attacker.invalid/callback",
        "http://127.0.0.1.evil:45/callback",
        "http://user@127.0.0.1:45/callback",
        "http://127.0.0.1:45/elsewhere",
    ):
        response = entry["browser"].post(
            "/kubbi/auth/start",
            json={
                "redirect_uri": callback,
                "state": secrets.token_urlsafe(32),
                "code_challenge": challenge(secrets.token_urlsafe(32)),
            },
        )
        assert response.status_code == 401
    response = entry["browser"].get("/kubbi/login")
    params = {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).query).items()}
    approved = entry["idp"].post("/authorize", data={**params, "subject": "demo-analyst"})
    entry["browser"].cookies.clear()
    assert entry["browser"].get(approved.headers["location"]).status_code == 401


def test_mcp_only_fixed_authorized_asset_and_no_administration(entry):
    key = (entry["root"] / "opencode/analyst/mcp-key").read_text().strip()
    headers = {"Authorization": "Bearer " + key}

    def rpc(method, params=None):
        return entry["browser"].post(
            "/kubbi/mcp/analyst",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        )

    schema = rpc("tools/list").json()["result"]["tools"][1]["inputSchema"]
    assert "asset_id" not in schema["properties"] and schema["additionalProperties"] is False
    assert rpc("tools/call", {"name": "query", "arguments": {"tool": "inventory.host"}}).json()["result"][
        "isError"
    ]
    authorize(entry)
    assert rpc(
        "tools/call", {"name": "query", "arguments": {"tool": "inventory.host", "asset_id": "demo-linux-02"}}
    ).json()["result"]["isError"]
    assert rpc("tools/call", {"name": "shell", "arguments": {}}).json()["result"]["isError"]
    assert rpc("anything").json()["error"]["code"] == -32601


def test_mcp_tells_the_model_how_to_fix_rejected_parameters(entry):
    key = (entry["root"] / "opencode/analyst/mcp-key").read_text().strip()
    authorize(entry)

    def call(arguments):
        return (
            entry["browser"]
            .post(
                "/kubbi/mcp/analyst",
                headers={"Authorization": "Bearer " + key},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "query", "arguments": arguments},
                },
            )
            .json()["result"]
        )

    # The model once nested limit inside parameters and, told only that the query failed, repeated it.
    rejected = call({"tool": "elk.logs", "parameters": {"limit": 1}})
    denied = call({"tool": "shell"})
    assert rejected["isError"] and denied["isError"]
    assert "fora de parameters" in rejected["content"][0]["text"]
    assert "fora de parameters" not in denied["content"][0]["text"]


def test_python_sends_only_jobs_the_session_can_read_to_the_sandbox(entry):
    from kubbiai.demo import demo_settings
    from kubbiai.worker import Worker
    from tests.conftest import submit

    key = (entry["root"] / "opencode/analyst/mcp-key").read_text().strip()
    (entry["root"] / "sandbox-key").write_text("s" * 40)
    path = entry["root"] / "workspaces.json"
    workspaces = json.loads(path.read_text())
    workspaces[0].update(
        sandbox_url="http://sandbox.test:8095", sandbox_key_file=str(entry["root"] / "sandbox-key")
    )
    path.write_text(json.dumps(workspaces))
    received = []

    def sandbox(request):
        assert request.headers["authorization"] == "Bearer " + "s" * 40
        received.append(json.loads(request.content))
        return httpx.Response(
            200, json={"exit_code": 0, "timed_out": False, "output": "1", "truncated": False}
        )

    entry["gateway"].sandbox = httpx.AsyncClient(transport=httpx.MockTransport(sandbox))
    job = submit(entry, tool="crowdstrike.host").json()

    async def complete():
        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=entry["app"]), base_url="http://t") as api,
            httpx.AsyncClient(transport=httpx.MockTransport(lambda r: pytest.fail("no Falcon"))) as falcon,
        ):
            await Worker(demo_settings(entry["root"], worker=True), api, falcon).run_once()

    asyncio.run(complete())
    authorize(entry)

    def call(arguments, name="python"):
        return (
            entry["browser"]
            .post(
                "/kubbi/mcp/analyst",
                headers={"Authorization": "Bearer " + key},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                },
            )
            .json()["result"]
        )

    listed = (
        entry["browser"]
        .post(
            "/kubbi/mcp/analyst",
            headers={"Authorization": "Bearer " + key},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        .json()["result"]["tools"]
    )
    assert "python" in [t["name"] for t in listed]
    assert "isError" not in call({"code": "print(1)", "jobs": [job["id"]]})
    files = received[0]["files"]
    assert [f["name"] for f in files] == [job["id"] + ".json"]
    assert json.loads(base64.b64decode(files[0]["content"]))["source"] == "demo"
    # A job the session cannot read never reaches the sandbox.
    assert call({"code": "print(1)", "jobs": ["00000000-0000-4000-8000-000000000000"]})["isError"]
    assert len(received) == 1
    assert "bash" in [t["name"] for t in listed]
    assert "isError" not in call({"command": "ls jobs", "timeout": 120}, "bash")
    assert {k: received[-1][k] for k in ("language", "code", "timeout")} == {
        "language": "bash",
        "code": "ls jobs",
        "timeout": 120,
    }
    # Each run is recorded for the workspace owner.
    from sqlalchemy import select

    from kubbiai.gateway_store import records

    with entry["gateway"].store.engine.connect() as db:
        owners = (
            db.execute(select(records.c.workspace).where(records.c.kind == "sandbox_run")).scalars().all()
        )
    assert owners == ["analyst", "analyst"]
    # Each execution gets its own SDK ticket, which stops working when the run ends.
    ended = {"Authorization": "Bearer " + received[-1]["token"]}
    assert entry["browser"].get("/kubbi/sandbox/context", headers=ended).status_code == 401
    owner = entry["gateway"].config.workspaces()[0].subject
    live = entry["gateway"].store.put(
        "sandbox_ticket", {"subject": owner, "workspace": "analyst"}, time.time() + 60
    )
    running = {"Authorization": "Bearer " + live}
    tools = entry["browser"].get("/kubbi/sandbox/context", headers=running).json()["tools"]
    assert "crowdstrike.host" in [t["name"] for t in tools]
    fetched = entry["browser"].get("/kubbi/sandbox/jobs/" + job["id"], headers=running).json()
    assert fetched["status"] == "succeeded"
    # Through the ingress the ticket is refused, and a tool outside the binding never runs.
    forwarded = {**running, "X-Forwarded-For": "203.0.113.9"}
    assert entry["browser"].get("/kubbi/sandbox/context", headers=forwarded).status_code == 401
    refused = entry["browser"].post("/kubbi/sandbox/query", headers=running, json={"tool": "shell.exec"})
    assert refused.status_code == 401
    # A dashboard the script publishes is served to its owner only, isolated and offline.
    html = "<h1>Alertas</h1><script>document.title = 'ok'</script>"
    published = entry["browser"].post(
        "/kubbi/sandbox/dashboards", headers=running, json={"title": "Alertas", "html": html}
    )
    assert published.status_code == 200, published.text
    board = published.json()["id"]
    assert published.json()["url"].endswith("/kubbi/dashboards/" + board)
    assert [b["title"] for b in entry["browser"].get("/kubbi/dashboards").json()["data"]] == ["Alertas"]
    shown = entry["browser"].get("/kubbi/dashboards/" + board)
    assert shown.text == html
    policy = shown.headers["content-security-policy"]
    assert policy.startswith("sandbox allow-scripts;") and "connect-src 'none'" in policy
    assert entry["browser"].get("/kubbi/dashboards/" + "x" * 32).status_code == 401
    assert (
        entry["browser"].get("/kubbi/dashboards/" + board, cookies={"kubbiai_session": "x"}).status_code
        == 401
    )
    untitled = entry["browser"].post(
        "/kubbi/sandbox/dashboards", headers=running, json={"title": "", "html": html}
    )
    assert untitled.status_code == 422


def test_sse_stream_is_preserved(entry):
    authorize(entry)
    response = entry["browser"].get("/api/event")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    data = next(line[5:] for line in response.text.splitlines() if line.startswith("data:"))
    assert json.loads(data) == {"text": "synthetic"}


def test_proxy_normalizes_directory_and_rejects_unknown_paths(entry):
    w = entry["gateway"].config.workspaces()[0]
    _, query = prepare_request(
        "GET",
        "/api/session",
        "directory=/run/secrets&workspace=foreign&location[directory]=/run/secrets",
        b"",
        w,
    )
    assert parse_qs(query)["directory"] == [w.directory]
    assert "workspace" not in parse_qs(query)
    assert parse_qs(query)["location[directory]"] == [w.directory]


def test_browser_workspace_picker_never_enumerates_host_files(entry):
    authorize(entry)
    assert entry["browser"].get("/api/fs/list").json()["data"] == []
    assert entry["browser"].get("/api/fs/list?path=/run/secrets").status_code == 403
    for path in ("/api/shell", "/api/reference", "/api/integration", "/api/form"):
        assert entry["browser"].get(path).json()["data"] == []
    assert entry["browser"].get("/api/vcs").json()["data"] == {"branch": {}}


def test_model_credentials_are_removed_from_json_and_sse():
    from kubbiai.gateway_proxy import public_json

    data = {
        "data": {
            "id": "demo",
            "settings": {"apiKey": "model-key"},
            "headers": {"Authorization": "mcp-key"},
            "tokens": {"input": 3},
        },
        "access_token": "user-token",
    }
    cleaned = public_json(data)
    assert cleaned["data"]["tokens"]["input"] == 3
    assert "key" not in json.dumps(cleaned) and "user-token" not in json.dumps(cleaned)


@pytest.mark.asyncio
async def test_sse_inventory_redaction_and_midstream_revocation():
    from kubbiai.gateway_proxy import stream_upstream
    from kubbiai.policy import Denied

    response = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=b'id: 1\nevent: model.updated\ndata: {"settings":{"apiKey":"private"},"text":"ok"}\n\n',
    )
    output = b"".join([part async for part in stream_upstream(response, lambda: None)])
    assert b'"text": "ok"' in output and b"private" not in output

    def revoked():
        raise Denied()

    response = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"data: {}\n\n")
    assert not [part async for part in stream_upstream(response, revoked)]


def test_pi_page_assets_load_markdown_before_the_client(entry):
    from kubbiai.pi_web import HTML

    order = re.findall(r'<script defer src="(/kubbi/[^"]+)"', HTML)
    assert order == ["/kubbi/marked.js", "/kubbi/markdown.js", "/kubbi/pi.js"]
    for path in order:
        response = entry["browser"].get(path)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/javascript")
    assert "renderMarkdown" in entry["browser"].get("/kubbi/markdown.js").text
    assert entry["browser"].get("/kubbi/marked.js").text.lstrip().startswith("/**\n * marked v")


def test_only_the_analyst_session_approves_an_edge_change(entry):
    from tests.conftest import submit

    change = {"module": "kibana", "function": "close_signals", "parameters": {"signal_ids": ["a"]}}
    job = submit(entry, tool="workers.write", key="write-approval-1", parameters=change).json()
    authorize(entry)
    browser = entry["browser"]
    waiting = browser.get("/kubbi/approvals").json()["data"]
    assert [(j["id"], j["request"]["parameters"]["function"]) for j in waiting] == [
        (job["id"], "close_signals")
    ]
    # The agent holds only the runtime MCP key: it cannot approve its own change.
    key = (entry["root"] / "opencode/analyst/mcp-key").read_text().strip()
    agent = {"Authorization": "Bearer " + key}
    decide = "/kubbi/approvals/" + job["id"]
    assert browser.post(decide, headers=agent, json={"decision": "approve"}, cookies={}).status_code == 401
    # A cookie session must come from the workspace origin (CSRF).
    assert browser.post(decide, json={"decision": "approve"}).status_code == 401
    origin = {"Origin": "http://127.0.0.1:8081"}
    approved = browser.post(decide, headers=origin, json={"decision": "approve"})
    assert approved.status_code == 200, approved.text
    assert browser.get("/kubbi/approvals").json()["data"] == []
    assert browser.post(decide, headers=origin, json={"decision": "reject"}).status_code == 409


def test_demo_sign_in_is_an_account_chooser_without_passwords(environment):
    client = TestClient(create_demo_identity(environment["root"]))
    query = {
        "client_id": "kubbiai-demo",
        "response_type": "code",
        "redirect_uri": "http://127.0.0.1:8081/kubbi/callback",
        "state": "s",
        "nonce": "n",
        "code_challenge": challenge("v" * 43),
        "code_challenge_method": "S256",
    }
    page = client.get("/authorize", params=query)
    assert page.status_code == 200
    # One button per synthetic account, the flow fields carried as hidden inputs, and no password field.
    assert page.text.count('name="subject"') == 5 and 'type="password"' not in page.text
    assert 'name="state" value="s"' in page.text
    policy = page.headers["content-security-policy"]
    assert "script-src" not in policy and "default-src 'none'" in policy
    assert "form-action 'self' http://127.0.0.1:8081 http://localhost:8081" in policy
    assert client.get("/avatar/alice-chen.jpg").headers["content-type"] == "image/jpeg"
    # Only the chooser's own photos and font weights are served.
    assert client.get("/avatar/carla-devsec.jpg").status_code == 404
    assert client.get("/avatar/..%2Fdemo.jpg").status_code == 404
    assert client.get("/fonts/nunito-500.woff2").status_code == 404
    assert (
        client.get("/authorize", params={**query, "redirect_uri": "https://example.com/cb"}).status_code
        == 400
    )
