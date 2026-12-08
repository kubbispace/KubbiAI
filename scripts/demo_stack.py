"""Start only synthetic identity/model/data services and two dedicated OpenCode runtimes."""

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

from kubbiai.demo import create_demo


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default=".local/tools/opencode")
    parser.add_argument("--state", default=".local/demo-stack")
    args = parser.parse_args()
    binary = Path(args.binary).resolve()
    if not binary.is_file():
        raise SystemExit("Instale o OpenCode 2.4.5 indicado em docs/opencode.md.")
    for port in (18080, 8081, 8090, 4096, 4097):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                raise SystemExit(
                    f"A porta local {port} está em uso; nenhum processo foi interrompido."
                ) from None
    root = Path(args.state).resolve()
    create_demo(root)
    env = {**os.environ, "KUBBI_DEMO_DIR": str(root), "KUBBI_API_URL": "http://127.0.0.1:18080"}
    commands = [
        ["api", "--port", "18080"],
        ["demo-idp"],
        ["gateway"],
        ["worker"],
        ["worker-other"],
        ["opencode-demo", "--workspace", "analyst", "--binary", str(binary)],
        ["opencode-demo", "--workspace", "other", "--binary", str(binary)],
    ]
    processes = []
    stopped = False

    def stop(_sig, _frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        for command in commands:
            child_env = dict(env)
            if command == ["worker-other"]:
                command = ["worker"]
                child_env["KUBBI_EDGE"] = "ZONE02"
            if command == ["worker"]:
                for _ in range(40):
                    try:
                        if httpx.get("http://127.0.0.1:18080/readyz", timeout=1).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
            processes.append(
                subprocess.Popen(
                    [sys.executable, "-m", "kubbiai.cli", "--demo", *command],
                    env=child_env,
                    start_new_session=True,
                )
            )
        for _ in range(60):
            if any(p.poll() is not None for p in processes):
                raise RuntimeError("Um componente da demonstração terminou durante a inicialização.")
            try:
                if httpx.get("http://127.0.0.1:8081/healthz", timeout=1).status_code == 200 and all(
                    (root / "opencode" / name / "state" / "ready").exists() for name in ("analyst", "other")
                ):
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError("Os componentes não ficaram prontos no prazo.")
        print(f"Supervisor da demonstração: {os.getpid()}", flush=True)
        print("Web: http://127.0.0.1:8081 (Analista A) ou http://localhost:8081 (Analista B)", flush=True)
        print("CLI: kubbi ai --server http://127.0.0.1:8081 --demo --no-store", flush=True)
        print("Somente identidade, modelo e dados sintéticos. Ctrl+C encerra os componentes.", flush=True)
        while not stopped:
            if any(p.poll() is not None for p in processes):
                raise RuntimeError("Um componente terminou; encerrando a demonstração.")
            time.sleep(0.25)
    finally:
        for process in processes:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


if __name__ == "__main__":
    main()
