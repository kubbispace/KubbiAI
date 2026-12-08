"""Run KubbiAI durable runtime, shared gateway, cluster tool executor, and synthetic demo services."""

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

from kubbiai.pi_demo import prepare
from kubbiai.platform.demo_seed import seed_demo_showcase


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=Path(".local/pi-demo"))
    parser.add_argument("--users", type=int, default=2)
    parser.add_argument("--model-delay", type=float, default=0.1)
    parser.add_argument("--restart-runtimes", action="store_true")
    parser.add_argument("--no-seed", action="store_true", help="Start with an empty platform database")
    args = parser.parse_args()
    if not 2 <= args.users <= 100:
        raise SystemExit("Use between 2 and 100 synthetic users.")
    for port in (18080, 8081, 8090, 8092, 8094, 4098, 4099):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
    if not Path("agent-service/dist/server.js").is_file():
        raise SystemExit(
            "Run: npm --prefix agent-service ci --ignore-scripts && npm --prefix agent-service run build"
        )
    root = args.state.resolve()
    configurations = prepare(root, args.users)
    env = {
        **os.environ,
        "KUBBI_DEMO_DIR": str(root),
        "KUBBI_API_URL": "http://127.0.0.1:18080",
        "KUBBI_DATABASE_URL": f"sqlite:///{root / 'kubbiai.db'}",
        "KUBBI_TOOL_BACKEND": "direct",
        "KUBBI_MODE": "demo",
        "KUBBI_PI_ENABLED": "true",
        "KUBBI_DEMO_MODEL_DELAY": str(args.model_delay),
    }
    children, stopped = [], False

    def stop(_sig, _frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        children.extend(
            subprocess.Popen([sys.executable, "-m", "kubbiai.cli", "--demo", *command], env=env)
            for command in (
                ["api", "--port", "18080"],
                ["gateway"],
                ["demo-idp"],
                ["demo-tools"],
                ["demo-github"],
            )
        )
        # Cluster/zone tool executor worker for remote Kubernetes zones (`central` runs in-platform).
        children.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "kubbiai.cli",
                    "--demo",
                    "tool-executor",
                    "--zone",
                    "zone-1,zone-2,zone-3,zone-4,zone-5",
                ],
                env=env,
            )
        )
        children.extend(
            subprocess.Popen(
                [sys.executable, "-m", "kubbiai.cli", "pi-runtime"],
                env={**env, "KUBBI_PI_CONFIG": str(config)},
            )
            for config in configurations
        )
        with httpx.Client(trust_env=False, timeout=1) as probe:
            for _ in range(80):
                if any(child.poll() is not None for child in children):
                    raise RuntimeError("A demo component exited during startup.")
                try:
                    ports = [18080, 8081, 8094, *[4098 + i for i in range(len(configurations))]]
                    if all(probe.get(f"http://127.0.0.1:{p}/healthz").status_code == 200 for p in ports):
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)
            else:
                raise RuntimeError("Demo stack failed to become ready.")
        runner = code_runner(root)
        if runner is not None:
            children.append(subprocess.Popen(runner, env=env))
        if not args.no_seed and args.users == 2:
            try:
                seeded = seed_demo_showcase(root)
                if seeded:
                    print(
                        "Demo showcase seeded: 5 personas (Product Owner, Platform Lead, Dev, SecOps, SOC), "
                        "SIEM/EDR/Firewalls, Sprint 14, Skills, Agents, and Live Dashboards.",
                        flush=True,
                    )
            except Exception as error:
                print(f"Warning: demo showcase seed skipped ({error})", flush=True)
        print(f"KubbiAI Supervisor: {os.getpid()}; synthetic users: {args.users}", flush=True)
        print(
            "Web: http://127.0.0.1:8081; CLI: kubbi --server http://127.0.0.1:8081 --demo --no-store",
            flush=True,
        )
        print("KubbiAI Platform: http://127.0.0.1:8081/kubbi/app (Alice Chen is admin)", flush=True)
        print("Simulated GitHub: http://127.0.0.1:8094/_demo (signed webhook events)", flush=True)
        print(
            "Demo OpenAPI connector spec: http://127.0.0.1:8081/kubbi/platform/demo-api/openapi.json "
            "(base http://127.0.0.1:8081/kubbi/platform/demo-api, header X-Api-Key, "
            f"key in {root / 'platform-demo-api-key'})",
            flush=True,
        )
        while not stopped:
            if args.restart_runtimes:
                for index, config in enumerate(configurations, start=6):
                    if children[index].poll() is not None:
                        print("Restarting synthetic Pi runtime", flush=True)
                        children[index] = subprocess.Popen(
                            [sys.executable, "-m", "kubbiai.cli", "pi-runtime"],
                            env={**env, "KUBBI_PI_CONFIG": str(config)},
                        )
            if any(child.poll() is not None for child in children):
                raise RuntimeError("A demo component exited unexpectedly.")
            time.sleep(0.25)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def code_runner(root: Path) -> list[str] | None:
    """`kubbi runner` for the demo's pool, built from ./cli; None (with a note) without Go."""
    token = root / "code-runner-token"
    go = shutil.which("go")
    if go is None or not token.is_file():
        print("Demo code execution: install Go to start the cluster runner pool.", flush=True)
        return None
    binary = root / "bin" / "kubbi"
    binary.parent.mkdir(parents=True, exist_ok=True)
    built = subprocess.run([go, "build", "-o", str(binary), "."], cwd="cli", check=False)
    if built.returncode != 0:
        print("Demo code execution: could not build the CLI binary.", flush=True)
        return None
    image = os.environ.get("KUBBIAI_DEMO_RUNNER_IMAGE")
    isolation = ["--isolation", "container", "--image", image] if image else ["--isolation", "process"]
    return [
        str(binary),
        "ai",
        "runner",
        "--server",
        "http://127.0.0.1:8081",
        "--demo",
        "--token-file",
        str(token),
        "--name",
        "pool-demo",
        "--slots",
        "2",
        *isolation,
    ]


if __name__ == "__main__":
    main()
