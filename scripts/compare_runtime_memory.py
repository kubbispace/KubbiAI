"""Compare Pi RPC and OpenCode on the same local synthetic MCP/model workload.

Install pinned Pi 1.1.0 in .local/pi-runtime, then start demo_stack.py with fresh
state. This benchmark grants no production access and changes no runtime choice.
"""

import argparse
import json
import os
import platform
import queue
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx
from measure_demo_memory import process_groups, prompt, sample, summarize
from smoke_live import browser_login


class Pi:
    def __init__(self, binary, root, state, name):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.workspace = root / "workspace"
        self.workspace.mkdir(exist_ok=True)
        settings = {
            "enableInstallTelemetry": False,
            "enableAnalytics": False,
            "cacheWarming": {"enabled": False},
            "compaction": {"enabled": False},
        }
        models = {
            "providers": {
                "kubbiai": {
                    "baseUrl": "http://127.0.0.1:8090/v1",
                    "api": "openai-completions",
                    "apiKey": "synthetic",
                    "models": [
                        {
                            "id": "demo",
                            "name": "Synthetic demo",
                            "reasoning": False,
                            "input": ["text"],
                            "contextWindow": 32000,
                            "maxTokens": 2048,
                        }
                    ],
                }
            }
        }
        mcp = {
            "autoEnableCodemode": False,
            "mcpServers": {
                "kubbiai": {
                    "url": f"http://127.0.0.1:8081/kubbi/mcp/{name}",
                    "headers": {"Authorization": "Bearer ${PI_HARNESS_MCP_TOKEN}"},
                    "exposure": "direct",
                }
            },
        }
        for filename, value in (("settings.json", settings), ("models.json", models), ("mcp.json", mcp)):
            (root / filename).write_text(json.dumps(value))
        env = {
            "PATH": os.environ["PATH"],
            "LANG": "C.UTF-8",
            "PI_CODING_AGENT_DIR": str(root),
            "PI_OFFLINE": "1",
            "PI_SKIP_VERSION_CHECK": "1",
            "PI_HARNESS_MCP_TOKEN": (state / "opencode" / name / "mcp-key").read_text().strip(),
        }
        self.errors = (root / "stderr.log").open("w")
        self.events = queue.Queue()
        self.process = subprocess.Popen(
            [
                "node",
                str(binary),
                "--mode",
                "rpc",
                "--provider",
                "kubbiai",
                "--model",
                "demo",
                "--thinking",
                "off",
                "--no-extensions",
                "-e",
                "builtin:mcp",
                "--no-skills",
                "--no-prompt-templates",
                "--no-themes",
                "--tools",
                "mcp__harness__context,mcp__harness__query",
                "--session-dir",
                str(root / "sessions"),
            ],
            cwd=self.workspace,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.errors,
        )

        def reader():
            for line in self.process.stdout:
                try:
                    self.events.put(json.loads(line))
                except ValueError:
                    self.events.put({"type": "invalid_record"})
            self.events.put({"type": "process_exited"})

        self.reader = threading.Thread(target=reader, daemon=True)
        self.reader.start()
        self.sequence = 0
        self.streaming_deltas = 0
        self.tool_successes = 0

    def event(self, timeout=45):
        event = self.events.get(timeout=timeout)
        if event.get("type") in ("invalid_record", "process_exited"):
            raise RuntimeError(f"Pi stopped or wrote invalid JSON; inspect {self.root / 'stderr.log'}")
        if event.get("type") == "message_update":
            if event.get("assistantMessageEvent", {}).get("type") == "text_delta":
                self.streaming_deltas += 1
        if event.get("type") == "tool_execution_end" and not event.get("isError"):
            self.tool_successes += 1
        return event

    def command(self, kind, **values):
        self.sequence += 1
        request_id = str(self.sequence)
        self.process.stdin.write(json.dumps({"id": request_id, "type": kind, **values}).encode() + b"\n")
        self.process.stdin.flush()
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            event = self.event(timeout=max(0.1, deadline - time.monotonic()))
            if event.get("type") == "response" and event.get("id") == request_id:
                if not event.get("success"):
                    raise RuntimeError(f"Pi command failed: {kind}")
                return event.get("data")
        raise TimeoutError(kind)

    def conversation(self):
        self.command("new_session")
        self.command("prompt", message="Consulte uma evidência permitida e cite o job ID sintético.")
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if self.event(timeout=max(0.1, deadline - time.monotonic())).get("type") == "agent_settled":
                break
        else:
            raise TimeoutError("Pi conversation")
        result = self.command("get_last_assistant_text")
        text = json.dumps(result, ensure_ascii=False)
        if "diagnóstico de produção" not in text or not re.search(r"[0-9a-f]{8}-[0-9a-f-]{27,}", text):
            raise RuntimeError("Pi did not return synthetic evidence with a job ID")
        return self.command("get_state")["sessionFile"]

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=5)
        self.reader.join(timeout=2)
        self.errors.close()


def phase(groups, action=None):
    samples, stop, errors = [], threading.Event(), []

    def monitor():
        try:
            while not stop.is_set():
                samples.append(sample(groups))
                stop.wait(0.1)
        except Exception as error:
            errors.append(type(error).__name__)

    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        if action:
            action()
        time.sleep(3 if action else 5)
    finally:
        stop.set()
        thread.join(timeout=3)
    if errors:
        raise RuntimeError(f"Memory sampling failed: {errors}")
    return summarize(samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--supervisor", type=int, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--pi-root", type=Path, default=Path(".local/pi-comparison"))
    parser.add_argument("--output", type=Path, default=Path(".local/validation/runtime-comparison.json"))
    args = parser.parse_args()
    if b"scripts/demo_stack.py" not in Path(f"/proc/{args.supervisor}/cmdline").read_bytes():
        raise SystemExit("Requires the local synthetic demo supervisor")
    state, pi_root = args.state.resolve(), args.pi_root.resolve()
    pi_binary = Path(
        ".local/pi-runtime/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"
    ).resolve()
    if subprocess.check_output(["node", str(pi_binary), "--version"], text=True).strip() != "1.1.0":
        raise SystemExit("Requires Pi 1.1.0")
    stack_groups = process_groups(args.supervisor)
    pis, browsers = [], []
    sessions = []
    try:
        for base, subject, name in (
            ("http://127.0.0.1:8081", "demo-analyst", "analyst"),
            ("http://localhost:8081", "demo-other", "other"),
        ):
            client = httpx.Client(base_url=base, timeout=30, trust_env=False)
            browsers.append((client, base))
            browser_login(client, "/kubbi/login", subject)
            pi = Pi(pi_binary, pi_root / name, state, name)
            pis.append(pi)
            initial = pi.command("get_state")
            if initial.get("model", {}).get("id") != "demo":
                raise RuntimeError("Unexpected Pi model")
        # Discovery is asynchronous; the first prompt also waits for direct MCP tools.
        time.sleep(2)
        groups = {f"pi_{i}": [pi.process.pid] for i, pi in enumerate(pis)}
        for name in ("runtime_a", "runtime_b"):
            wrapper, native = stack_groups[name]
            groups["opencode_" + name[-1]] = [native]
            groups["launcher_" + name[-1]] = [wrapper]
        report = {
            "timestamp": datetime.now(UTC).isoformat(),
            "platform": platform.platform(),
            "node": subprocess.check_output(["node", "--version"], text=True).strip(),
            "versions": {"pi": "1.1.0", "opencode": "2.0.25"},
            "workload": "2 instances per engine; 5 sequential conversations each, 2 concurrently active",
            "model": "same synthetic HTTP model; short streaming answers and read-only MCP jobs",
            "measurement": "smaps_rollup every 100ms; engine PIDs and OpenCode launchers separated; MiB",
            "idle": phase(groups),
        }

        def pi_work():
            def run(pi):
                return [pi.conversation() for _ in range(5)]

            with ThreadPoolExecutor(max_workers=2) as pool:
                sessions.extend(pool.map(run, pis))

        report["pi_workload"] = phase(groups, pi_work)

        def opencode_work():
            def run(item):
                client, base = item
                return [prompt(client, base) for _ in range(5)]

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(run, browsers))
                if sum(map(len, results)) != 10:
                    raise RuntimeError("OpenCode did not complete ten conversations")

        report["opencode_workload"] = phase(groups, opencode_work)
        for pi, session_files in zip(pis, sessions, strict=True):
            assert len(set(session_files)) == 5
            pi.command("switch_session", sessionPath=session_files[0])
            text = json.dumps(pi.command("get_last_assistant_text"), ensure_ascii=False)
            assert "Evidência sintética" in text
            assert pi.streaming_deltas > 0 and pi.tool_successes >= 5
        report["verification"] = {
            "conversations_per_engine": 10,
            "pi_streaming_deltas": [p.streaming_deltas for p in pis],
            "pi_successful_tool_calls": [p.tool_successes for p in pis],
            "pi_session_switch_restores_text": True,
        }
        report["limits"] = (
            "No real LLM, long histories, sustained load or 100-user test. Pi RPC does not supply the "
            "OpenCode web UI, HTTP gateway or enterprise auth; driver and shared services excluded. "
            "This does not measure a Pi Durable multi-session server. RSS double counts shared pages."
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
    finally:
        for pi in pis:
            pi.close()
        for client, base in browsers:
            client.post("/kubbi/logout", headers={"Origin": base})
            client.close()


if __name__ == "__main__":
    main()
