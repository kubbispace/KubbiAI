"""Exercise an already-running demo stack over real HTTP; never accepts a production URL."""

import argparse
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx


def browser_login(client, url, subject):
    response = client.get(url, follow_redirects=False)
    assert response.status_code == 302, response.status_code
    authorize = response.headers["location"]
    assert urlsplit(authorize).netloc == "127.0.0.1:8090"
    values = {k: v[0] for k, v in parse_qs(urlsplit(authorize).query).items()}
    approved = client.post(
        authorize.split("?")[0], data={**values, "subject": subject}, follow_redirects=False
    )
    assert approved.status_code == 302, approved.status_code
    callback = client.get(approved.headers["location"], follow_redirects=False)
    assert callback.status_code == 302, callback.status_code
    return callback.headers["location"]


def smoke_cli(binary, opencode):
    command = [
        str(binary),
        "ai",
        "doctor",
        "--server",
        "http://127.0.0.1:8081",
        "--demo",
        "--no-browser",
        "--no-store",
        "--opencode",
        str(opencode),
    ]
    temporary = tempfile.TemporaryDirectory(prefix="kubbi-cli-smoke-")
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "KUBBIAI_CONFIG": str(Path(temporary.name) / "config.json")},
    )
    lines = queue.Queue()

    def reader():
        for line in process.stdout:
            lines.put(line)

    threading.Thread(target=reader, daemon=True).start()
    deadline, output = time.monotonic() + 30, []
    try:
        with httpx.Client(timeout=15, trust_env=False) as browser:
            while time.monotonic() < deadline:
                try:
                    line = lines.get(timeout=0.2)
                except queue.Empty:
                    if process.poll() is not None:
                        break
                    continue
                if not line:
                    break
                if line.startswith("http://127.0.0.1:8081/kubbi/login?"):
                    callback = browser_login(browser, line.strip(), "demo-analyst")
                    assert urlsplit(callback).hostname == "127.0.0.1"
                    assert browser.get(callback).status_code == 200
                else:
                    output.append(line)
        assert process.wait(timeout=5) == 0, process.stderr.read()
        assert "Identidade e gateway OK" in "".join(output)
        return "Go CLI: PKCE browser login, scoped connection and native version check PASS"
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        temporary.cleanup()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", default=".local/bin/linux-amd64/kubbi")
    parser.add_argument("--opencode", default=".local/tools/opencode")
    args = parser.parse_args()
    base = "http://127.0.0.1:8081"
    with httpx.Client(base_url=base, timeout=15, trust_env=False, follow_redirects=False) as browser:
        browser_login(browser, "/kubbi/login", "demo-analyst")
        web = browser.get("/")
        assert web.status_code == 200 and "text/html" in web.headers["content-type"]
        assert "opencode" in web.text.lower()
        browser.get("/api/location").raise_for_status()
        ready_until = time.monotonic() + 15
        while time.monotonic() < ready_until:
            mcp = browser.get("/api/mcp").json().get("data", [])
            agents = browser.get("/api/agent").json().get("data", [])
            if any(x.get("status", {}).get("status") == "connected" for x in mcp) and any(
                x.get("id") == "kubbi" for x in agents
            ):
                break
            time.sleep(0.1)
        else:
            raise AssertionError("OpenCode tools did not become ready")
        model = browser.get("/api/model/default")
        assert "apiKey" not in model.text and "synthetic" not in model.text
        headers = {"Origin": base}
        session = browser.post("/api/session", headers=headers, json={})
        session.raise_for_status()
        session_id = session.json()["data"]["id"]
        response = browser.post(
            f"/api/session/{session_id}/prompt",
            headers=headers,
            json={"text": "Consulte inventory.host e cite o job ID da evidência sintética."},
        )
        response.raise_for_status()
        deadline = time.monotonic() + 45
        context = ""
        while time.monotonic() < deadline:
            current = browser.get(f"/api/session/{session_id}/context")
            current.raise_for_status()
            context = json.dumps(current.json(), ensure_ascii=False)
            if "diagnóstico de produção" in context:
                break
            time.sleep(0.2)
        assert "diagnóstico de produção" in context, context[:1800]
        assert re.search(r"[0-9a-f]{8}-[0-9a-f-]{27,}", context), "evidence job ID missing"
        assert browser.post(f"/api/session/{session_id}/shell", headers=headers, json={}).status_code == 403
        assert browser.post("/kubbi/logout", headers=headers).status_code == 200
        assert browser.get("/api/session").status_code == 401
        print("Native OpenCode web/session → mock model → MCP → Harness → worker, and logout: PASS")
    print(smoke_cli(Path(args.cli).resolve(), Path(args.opencode).resolve()))


if __name__ == "__main__":
    main()
