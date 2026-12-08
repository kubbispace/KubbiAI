"""Linux-only process memory sample of the synthetic two-workspace demo.

This is a small functional workload, not a production or 100-user load test.
Start scripts/demo_stack.py first and pass its reported supervisor PID.
"""

import argparse
import json
import platform
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx
from smoke_live import browser_login


def process_groups(supervisor):
    parents = {}
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            # comm can contain spaces; ppid is the second field after its closing ')'.
            parents[int(path.parent.name)] = int(path.read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
    descendants = {supervisor}
    while True:
        children = {pid for pid, parent in parents.items() if parent in descendants}
        if children <= descendants:
            break
        descendants |= children
    groups = {}
    for pid in sorted(descendants - {supervisor}):
        args = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
        if "--workspace analyst" in args:
            groups["runtime_a"] = [pid]
        elif "--workspace other" in args:
            groups["runtime_b"] = [pid]
        elif "kubbiai.cli --demo gateway" in args:
            groups["gateway"] = [pid]
        elif "kubbiai.cli --demo api" in args:
            groups["api"] = [pid]
        elif "kubbiai.cli --demo worker" in args:
            groups.setdefault("workers", []).append(pid)
    for name in ("runtime_a", "runtime_b"):
        wrapper = groups[name][0]
        groups[name] += [pid for pid, parent in parents.items() if parent == wrapper]
        if len(groups[name]) != 2:
            raise RuntimeError("Expected one launcher and one native OpenCode per workspace")
    return groups


def sample(groups):
    result = {}
    for name, pids in groups.items():
        totals = {"rss_mib": 0, "pss_mib": 0, "private_mib": 0}
        for pid in pids:
            fields = {}
            for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
                key, _, value = line.partition(":")
                if key in ("Rss", "Pss", "Private_Clean", "Private_Dirty"):
                    fields[key] = int(value.split()[0]) / 1024
            totals["rss_mib"] += fields["Rss"]
            totals["pss_mib"] += fields["Pss"]
            totals["private_mib"] += fields["Private_Clean"] + fields["Private_Dirty"]
        result[name] = totals
    return result


def summarize(samples):
    return {
        name: {
            metric: {
                "median": round(statistics.median(row[name][metric] for row in samples), 1),
                "max": round(max(row[name][metric] for row in samples), 1),
            }
            for metric in samples[0][name]
        }
        for name in samples[0]
    }


def prompt(client, base):
    headers = {"Origin": base}
    response = client.post("/api/session", json={}, headers=headers)
    response.raise_for_status()
    session_id = response.json()["data"]["id"]
    client.post(
        f"/api/session/{session_id}/prompt",
        json={"text": "Consulte uma evidência permitida e cite o job ID sintético."},
        headers=headers,
    ).raise_for_status()
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        context = client.get(f"/api/session/{session_id}/context")
        context.raise_for_status()
        if "diagnóstico de produção" in context.text:
            return session_id
        time.sleep(0.2)
    raise RuntimeError("Synthetic conversation did not finish")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--supervisor", required=True, type=int)
    parser.add_argument("--output", default=".local/validation/memory.json")
    args = parser.parse_args()
    supervisor_args = Path(f"/proc/{args.supervisor}/cmdline").read_bytes()
    if b"scripts/demo_stack.py" not in supervisor_args:
        raise SystemExit("Only the local synthetic demo supervisor can be measured")
    groups = process_groups(args.supervisor)
    idle = []
    for _ in range(20):
        idle.append(sample(groups))
        time.sleep(0.25)
    clients = [
        (httpx.Client(base_url=base, timeout=30, trust_env=False), base, subject)
        for base, subject in (
            ("http://127.0.0.1:8081", "demo-analyst"),
            ("http://localhost:8081", "demo-other"),
        )
    ]
    active, errors, stopped = [], [], threading.Event()

    def sampler():
        try:
            while not stopped.is_set():
                active.append(sample(groups))
                stopped.wait(0.1)
        except Exception as error:
            errors.append(type(error).__name__)

    monitor = threading.Thread(target=sampler, daemon=True)
    session_ids = []
    try:
        for client, _, subject in clients:
            browser_login(client, "/kubbi/login", subject)
        monitor.start()
        with ThreadPoolExecutor(max_workers=10) as pool:
            futures = [pool.submit(prompt, client, base) for client, base, _ in clients for _ in range(5)]
            session_ids = [future.result() for future in futures]
        # Include a brief post-response period; native GC and caches can lag responses.
        time.sleep(3)
    finally:
        stopped.set()
        if monitor.ident:
            monitor.join(timeout=5)
        for client, base, _ in clients:
            client.post("/kubbi/logout", headers={"Origin": base})
            client.close()
    if errors:
        raise RuntimeError(f"Memory sampler failed: {errors}")
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "runtime_version": "2.0.25",
        "workload_description": (
            "2 isolated runtimes; 5 concurrent short conversations each; synthetic remote model"
        ),
        "runtime_metrics_include": "native OpenCode plus Python launcher",
        "units": "MiB (1024 ** 2 bytes)",
        "sampling": "idle 5 seconds at 250 ms; workload + 3 seconds at 100 ms",
        "limitations": "No real LLM, long histories, SSE clients, container/cgroup memory, or 100-user test",
        "completed_conversations": len(session_ids),
        "idle": summarize(idle),
        "workload": summarize(active),
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
