"""Run HTTP authorization probes and ZAP against an owned, disposable loopback stack."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
IMAGE = (
    "ghcr.io/zaproxy/zaproxy:2.17.1@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c"
)
GATEWAY = "http://127.0.0.1:8081"
API = "http://127.0.0.1:18080"


def login(browser: httpx.Client, origin: str, subject: str) -> str:
    start = browser.get(origin + "/kubbi/login")
    assert start.status_code == 302
    params = {k: v[0] for k, v in parse_qs(urlsplit(start.headers["location"]).query).items()}
    response = browser.post("http://127.0.0.1:8090/authorize", data={**params, "subject": subject})
    assert response.status_code == 302
    assert browser.get(response.headers["location"]).status_code == 302
    return browser.cookies.get("kubbiai_session", domain=urlsplit(origin).hostname, path="/")


def probes(root: Path) -> tuple[str, str, list[str]]:
    passed = []
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as user:
        assert user.get(GATEWAY + "/api/session").status_code == 401
        passed.append("anonymous_session_denied")
        token = login(user, GATEWAY, "demo-analyst")
        assert user.post(GATEWAY + "/api/session", json={}).status_code == 401
        assert (
            user.post(
                GATEWAY + "/api/session", json={}, headers={"Origin": "https://evil.invalid"}
            ).status_code
            == 401
        )
        passed.append("cookie_csrf_denied")
        assert user.get(GATEWAY + "/api/fs/content").status_code == 403
        passed.append("host_files_denied")
        created = user.post(GATEWAY + "/api/session", json={}, headers={"Origin": GATEWAY})
        assert created.status_code == 200, created.text
        session = created.json()["data"]["id"]
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as other:
            login(other, "http://localhost:8081", "demo-other")
            assert other.get("http://localhost:8081/api/session/" + session).status_code == 404
        passed.append("other_workspace_history_denied")
        api_token = (root / "analyst.token").read_text().strip()
        headers = {"Authorization": "Bearer " + api_token, "Idempotency-Key": "dast-synthetic-job"}
        assert user.get(API + "/v1/assets", headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert (
            user.post(
                API + "/v1/jobs", headers=headers, json={"asset_id": "demo-linux-02", "tool": "elk.logs"}
            ).status_code
            == 404
        )
        assert (
            user.post(
                API + "/v1/jobs",
                headers=headers,
                json={
                    "asset_id": "demo-linux-01",
                    "tool": "elk.logs",
                    "parameters": {"url": "https://evil.invalid"},
                },
            ).status_code
            == 422
        )
        passed.extend(["invalid_api_token_denied", "other_customer_job_denied", "arbitrary_tool_url_denied"])
        assert user.post(GATEWAY + "/kubbi/logout", headers={"Origin": GATEWAY}).status_code == 200
        assert (
            user.get(GATEWAY + "/api/session", headers={"Authorization": "Bearer " + token}).status_code
            == 401
        )
        passed.append("logout_revokes_access")
        return login(user, GATEWAY, "demo-analyst"), api_token, passed


def scan(target: str, token: str, name: str, paths: list[str], output: Path) -> list[dict]:
    # No external target parameter: scanners can only reach this synthetic fixture by construction.
    container = "harness-dast-" + uuid.uuid4().hex[:12]
    report_path = output / (name + ".json")
    report_path.unlink(missing_ok=True)
    with (
        tempfile.TemporaryDirectory(prefix="harness-zap-") as directory,
        (output / (name + ".log")).open("w") as log,
    ):
        # The CI UID need not exist in the image. Keep state, Java preferences and
        # zap.out in a writable, disposable directory owned by that same UID.
        state = Path(directory)
        command = [
            "docker",
            "run",
            "--name",
            container,
            "--rm",
            "--network",
            "host",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--workdir",
            "/zap/state",
            "-v",
            f"{state}:/zap/state:rw",
            "-v",
            f"{output}:/zap/wrk:rw",
            "-v",
            f"{ROOT / 'scripts/zap_hooks.py'}:/zap/hooks.py:ro",
            "-v",
            f"{ROOT / 'config/zap-baseline.conf'}:/zap/policy.conf:ro",
            "-e",
            "KUBBI_DAST_TOKEN",
            "-e",
            "KUBBI_DAST_PATHS",
            "-e",
            "PYTHONUNBUFFERED=1",
            "-e",
            "JAVA_TOOL_OPTIONS=-Duser.home=/zap/state",
            "-e",
            "SE_CACHE_PATH=/zap/state/selenium",
            "-e",
            "HOME=/zap/state",
            IMAGE,
            "zap-baseline.py",
            "-t",
            target,
            "-m",
            "1",
            "-T",
            "3",
            "--autooff",
            "--hook",
            "/zap/hooks.py",
            "-c",
            "/zap/policy.conf",
            "-z",
            "-dir /zap/state",
            "-J",
            name + ".json",
            "-r",
            name + ".html",
        ]
        try:
            result = subprocess.run(
                command,
                env={**os.environ, "KUBBI_DAST_TOKEN": token, "KUBBI_DAST_PATHS": ",".join(paths)},
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=300,
            )
        finally:
            subprocess.run(
                ["docker", "rm", "-f", container],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if (state / "zap.out").is_file():
                shutil.copyfile(state / "zap.out", output / (name + "-startup.log"))
    if result.returncode not in (0, 1, 2) or not report_path.is_file():
        raise RuntimeError(f"ZAP could not complete (exit {result.returncode}): {name}.log")
    report = json.loads(report_path.read_text())
    alerts = [a for site in report.get("site", []) for a in site.get("alerts", [])]
    if any(int(a["riskcode"]) >= 2 for a in alerts):
        raise RuntimeError(f"ZAP reported medium/high alerts: {name}.json")
    return [{"rule": a["pluginid"], "risk": a["riskdesc"], "name": a["name"]} for a in alerts]


def main():
    output = ROOT / ".local/quality/dast"
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").unlink(missing_ok=True)
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("KUBBI_", "KUBBIAI_"))}
    with (
        tempfile.TemporaryDirectory(prefix="harness-dast-") as directory,
        (output / "stack.log").open("w") as log,
    ):
        root = Path(directory)
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts/pi_demo_stack.py"), "--state", str(root)],
            cwd=ROOT,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(trust_env=False, timeout=1) as probe:
                for _ in range(120):
                    if process.poll() is not None:
                        raise RuntimeError(
                            "Disposable stack failed; inspect stack.log (ports may be occupied)"
                        )
                    try:
                        if all(
                            probe.get(f"http://127.0.0.1:{p}/healthz").status_code == 200
                            for p in (18080, 8081, 4098, 4099)
                        ):
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.25)
                else:
                    raise RuntimeError("Disposable stack startup timed out")
            token, api_token, passed = probes(root)
            print(f"HTTP authorization probes: {len(passed)} passed", flush=True)
            results = {}
            for target, credential, name, paths in [
                (
                    GATEWAY,
                    token,
                    "gateway",
                    ["/", "/kubbi", "/api/session", "/api/info", "/kubbi/pi.js", "/kubbi/pi.css"],
                ),
                (API, api_token, "api", ["/healthz", "/v1/assets", "/v1/tools"]),
            ]:
                print(f"ZAP baseline: {name}", flush=True)
                results[name] = scan(target, credential, name, paths, output)
            (output / "summary.json").write_text(json.dumps({"probes": passed, "zap": results}, indent=2))
            print("DAST passed; reports in .local/quality/dast", flush=True)
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
