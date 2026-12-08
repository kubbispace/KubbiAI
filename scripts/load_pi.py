"""Real HTTP/SSE load against the local synthetic Pi stack; no production destinations."""

import argparse
import asyncio
import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import jwt

from kubbiai.demo import DEMO_ISSUER, demo_settings
from kubbiai.gateway import Gateway
from kubbiai.opencode_setup import demo_gateway_settings


def memory(pid):
    data = {}
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
        field, _, value = line.partition(":")
        if field in ("Rss", "Pss", "Private_Clean", "Private_Dirty"):
            data[field] = int(value.split()[0]) / 1024
    return data


async def main(args):
    root = args.state.resolve()
    if not (root / "worker-api.token").is_file():
        raise SystemExit("Requires synthetic pi_demo_stack fixtures")
    settings = demo_settings(root).model_copy(update={"tool_backend": "direct"})
    gateway = Gateway(settings, demo_gateway_settings(root))
    sessions = []
    private_key = (root / "private.pem").read_text()
    for workspace in gateway.config.workspaces():
        token = jwt.encode(
            {
                "sub": workspace.subject,
                "iss": DEMO_ISSUER,
                "aud": "kubbiai",
                "iat": int(time.time()),
                "exp": int(time.time()) + 3600,
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "kubbiai-demo"},
        )
        ticket, _ = gateway.new_session(token, workspace.id)
        sessions.append(
            {
                "workspace": workspace.id,
                "headers": {
                    "Authorization": "Bearer " + ticket,
                    "Host": urlsplit(workspace.public_url).netloc,
                },
            }
        )
    for client in (gateway.api, gateway.oidc, gateway.upstream, gateway.upstream_streams):
        await client.aclose()
    gateway.store.engine.dispose()
    samples, latencies, deltas, tools = [], [], [], []
    other_pids = {value.split("=", 1)[0]: int(value.split("=", 1)[1]) for value in args.component_pid}
    other_samples = {name: [] for name in other_pids}
    stop = asyncio.Event()

    async def sample():
        while not stop.is_set():
            samples.append(memory(args.pid))
            for name, pid in other_pids.items():
                other_samples[name].append(memory(pid))
            await asyncio.sleep(0.1)

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8081",
        timeout=90,
        trust_env=False,
        limits=httpx.Limits(max_connections=320, max_keepalive_connections=120),
    ) as client:
        # Warm each isolated workspace's storage and tool catalogue before measuring generation.
        gate = asyncio.Semaphore(10)

        async def create(item):
            async with gate:
                result = await client.post("/api/session", headers=item["headers"], json={})
                result.raise_for_status()
                item["id"] = result.json()["data"]["id"]

        await asyncio.gather(*(create(item) for item in sessions))
        idle = memory(args.pid)
        monitor = asyncio.create_task(sample())

        async def run(item, round_id):
            ready = asyncio.Event()
            count, calls, running, text_updates = 0, 0, False, 0
            started = time.monotonic()

            async def watch():
                nonlocal count, calls, running, text_updates
                async with client.stream(
                    "GET", "/api/event", params={"session": item["id"]}, headers=item["headers"]
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        event = json.loads(line[6:])
                        if event["type"] == "snapshot":
                            ready.set()
                        if event.get("status") == "running":
                            running = True
                        if event["type"] == "text_delta":
                            count += 1
                        if event["type"] in ("text_delta", "text_replace"):
                            text_updates += 1
                        if event["type"] == "snapshot" and running and event.get("partial"):
                            text_updates += 1
                        if event["type"] == "tool_start":
                            calls += 1
                        if running and event.get("status") in ("idle", "error"):
                            assert event["status"] == "idle", "agent execution failed"
                            return
                raise RuntimeError("SSE ended before completion")

            watcher = asyncio.create_task(watch())
            try:
                await asyncio.wait_for(ready.wait(), 60)
                response = await client.post(
                    "/api/session/" + item["id"] + "/prompt",
                    headers=item["headers"],
                    json={
                        "text": "Consulte os logs autorizados e cite o job ID.",
                        "id": f"load-{round_id}-{item['workspace']}",
                    },
                )
                response.raise_for_status()
                await asyncio.wait_for(watcher, 90)
                result = await client.get("/api/session/" + item["id"] + "/context", headers=item["headers"])
                result.raise_for_status()
                text = json.dumps(result.json(), ensure_ascii=False)
                assert "Evidência sintética consultada" in text
                # Pi may replace a lagging event batch with a snapshot. Verify text
                # delivery without requiring every transient delta/tool-start event.
                assert text_updates > 0, f"{item['workspace']}: no text delivered through SSE"
                latencies.append(time.monotonic() - started)
                deltas.append(count)
                tools.append(calls)
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        started = time.monotonic()
        try:
            for round_id in range(args.rounds):
                await asyncio.gather(*(run(item, round_id) for item in sessions))
                print(f"round {round_id + 1}: {len(sessions)} conversations + SSE completed", flush=True)
            info = (await client.get("/api/info", headers=sessions[0]["headers"])).json()
            model = (await client.get("http://127.0.0.1:8090/_demo/model-status")).json()
            workers = (await client.get("http://127.0.0.1:8092/_demo/stats")).json()
            # One public conversation ID must remain inaccessible from another workspace.
            forbidden = await client.get(
                "/api/session/" + sessions[0]["id"] + "/context", headers=sessions[1]["headers"]
            )
            assert forbidden.status_code == 404
            assert info["data"]["peakActive"] == len(sessions)
            assert workers["jobs"] == len(sessions) * args.rounds
            assert len(workers["edges"]) == 5
            report = {
                "timestamp": datetime.now(UTC).isoformat(),
                "users": len(sessions),
                "rounds": args.rounds,
                "completed": len(latencies),
                "duration_seconds": round(time.monotonic() - started, 2),
                "peak_active_investigations": info["data"]["peakActive"],
                "peak_model_calls": model["peak_model_calls"],
                "tool_calls": sum(tools),
                "streaming_deltas": sum(deltas),
                "runs_with_text_deltas": sum(n > 0 for n in deltas),
                "runs_with_tool_start": sum(n > 0 for n in tools),
                "worker_jobs": workers,
                "latency_seconds": {
                    "median": round(statistics.median(latencies), 2),
                    "p95": round(sorted(latencies)[int(len(latencies) * 0.95) - 1], 2),
                    "max": round(max(latencies), 2),
                },
                "pi_memory_mib": {
                    "idle": idle,
                    "peak": {k: round(max(s[k] for s in samples), 1) for k in samples[0]},
                },
                "other_server_peak_mib": {
                    name: {key: round(max(row[key] for row in rows), 1) for key in rows[0]}
                    for name, rows in other_samples.items()
                },
                "limits": (
                    "Synthetic model and Security Workers responses. Single Pi process, one tenant, "
                    "separately authenticated users/workspaces, five logical edges. No real Entra, "
                    "Kubernetes, production model, or long-duration soak. Gateway/API/model/worker fixture "
                    "and load generator excluded from Pi memory."
                ),
            }
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps(report, indent=2))
        finally:
            stop.set()
            await monitor
            for item in sessions:
                await client.post("/kubbi/logout", headers=item["headers"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument(
        "--component-pid", action="append", default=[], help="Optional label=PID for another server component"
    )
    parser.add_argument("--output", type=Path, default=Path(".local/validation/pi-load-100.json"))
    asyncio.run(main(parser.parse_args()))
