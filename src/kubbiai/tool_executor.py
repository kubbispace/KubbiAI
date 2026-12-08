"""Cluster/zone worker of the KubbiAI Tool Gateway: runs approved connector calls inside a network zone.

Tools inside a private VPC or Kubernetes cluster (firewalls, Elasticsearch, internal APIs) may not be
reachable from the central platform, so a stateless worker runs inside that zone and only opens
connections outward: it claims the next granted call for its zone, runs it with the exact same
manifest runtime (`run_action`), and sends the result back. Queuing, fairness, rate limits, adaptive
concurrency, and human approvals remain in the central platform; the worker holds no state.

Each zone has its own token (generated on the Cluster Zones screen). The token file is reloaded
automatically when rotated in Kubernetes:

    kubbiai tool-executor --zone zone-1 --platform https://kubbiai.example --token-file /run/executor/token
    kubbiai tool-executor --zone zone-1,zone-2 --platform ... --token-dir /run/executor
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import ssl
import time
from pathlib import Path

import httpx

from kubbiai.platform.integrations.adapters.connector_runtime import ConnectorRuntime, SourceError
from kubbiai.platform.integrations.adapters.manifest_store import MANIFESTS
from kubbiai.platform.integrations.application.tool_actions import ToolFailed, run_action

log = logging.getLogger("kubbiai.tool_executor")

IDLE_SECONDS = 0.5
# A missing or refused token is tried again this often (the file may be rotated meanwhile).
REFUSED_SECONDS = 5.0
MAX_BACKOFF_SECONDS = 15.0
CONCURRENCY = 16


def refusal(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return str(body.get("detail"))[:80] if isinstance(body, dict) else None


class Token:
    """One edge's token, read from its file again whenever the file changes."""

    def __init__(self, path: Path):
        self.path, self.value, self.stamp = path, None, None

    def get(self) -> str | None:
        try:
            stat = self.path.stat()
        except OSError:
            return None
        stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if stamp != self.stamp:
            try:
                self.value = self.path.read_text().strip() or None
            except OSError:
                return None
            self.stamp = stamp
        return self.value


async def answer_for(runtime: ConnectorRuntime, work: dict) -> dict:
    """Runs one claimed call; every outcome becomes data the platform understands."""
    manifest = MANIFESTS.get(work["kind"])
    action = manifest.actions.get(work["action"]) if manifest is not None else None
    if action is None:
        return {"ok": False, "code": "unknown_action"}
    try:
        outcome = await run_action(
            runtime,
            manifest,
            action,
            int(work["source_id"]),
            work["config"],
            work["secrets"],
            work["params"],
            work["guards"],
            idempotency_key=work.get("idempotency_key"),
        )
    except ToolFailed as error:
        return {"ok": False, "tool_error": error.detail[:240]}
    except SourceError as error:
        return {
            "ok": False,
            "code": error.code[:80],
            "status": error.status,
            "retry_after": error.retry_after,
        }
    except Exception:  # noqa: BLE001 - the platform needs an answer whatever happened here
        log.exception("tool_executor_call_failed call=%s", work.get("call_id"))
        return {"ok": False, "code": "executor_error"}
    return {"ok": True, "result": outcome["result"], "partial": outcome["partial"]}


async def serve(
    zone: str, platform_url: str, token: Token, name: str, *, verify=True, stop: asyncio.Event | None = None
):
    stop = stop or asyncio.Event()
    runtime = ConnectorRuntime(verify=verify, max_connections=CONCURRENCY * 2)

    def headers() -> dict:
        return {
            "Authorization": "Bearer " + (token.get() or ""),
            "X-Executor-Name": name,
            "User-Agent": "kubbiai-tool-executor",
        }

    async def pause(seconds: float):
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), seconds)

    slots = asyncio.Semaphore(CONCURRENCY)
    tasks: set[asyncio.Task] = set()
    backoff = IDLE_SECONDS
    async with httpx.AsyncClient(
        base_url=platform_url.rstrip("/"), timeout=30, trust_env=False, verify=verify
    ) as client:

        async def run(work: dict):
            try:
                answer = await answer_for(runtime, work)
                response = await client.post(
                    f"/kubbi/platform/executors/{zone}/calls/{work['call_id']}",
                    json=answer,
                    headers=headers(),
                )
                if response.status_code >= 400:
                    log.warning(
                        "tool_executor_answer_refused call=%s status=%s",
                        work["call_id"],
                        response.status_code,
                    )
            finally:
                slots.release()

        try:
            while not stop.is_set():
                if token.get() is None:
                    log.warning("tool_executor_token_missing zone=%s file=%s", zone, token.path)
                    await pause(REFUSED_SECONDS)
                    continue
                await slots.acquire()
                try:
                    response = await client.post(f"/kubbi/platform/executors/{zone}/claim", headers=headers())
                    if response.status_code in (401, 403):
                        # A wrong or replaced token, or a disabled edge: wait for the file to change.
                        slots.release()
                        log.warning(
                            "tool_executor_refused zone=%s status=%s reason=%s",
                            zone,
                            response.status_code,
                            refusal(response),
                        )
                        await pause(REFUSED_SECONDS)
                        continue
                    response.raise_for_status()
                except (httpx.HTTPError, ValueError) as error:
                    slots.release()
                    log.warning("tool_executor_claim_failed zone=%s reason=%s", zone, type(error).__name__)
                    backoff = min(MAX_BACKOFF_SECONDS, backoff * 2)
                    await pause(backoff)
                    continue
                backoff = IDLE_SECONDS
                if response.status_code == 204:
                    slots.release()
                    await pause(IDLE_SECONDS)
                    continue
                task = asyncio.create_task(run(response.json()))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        finally:
            for task in tasks:
                task.cancel()
            await runtime.aclose()


def default_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"[:80]


def tokens_for(zones: list[str], token_file: Path | None, token_dir: Path | None) -> dict[str, Token]:
    """Each edge's token: `token_dir/<edge>` (a Kubernetes secret mounted as a folder), or the one
    `token_file` when the executor serves a single edge."""
    if token_dir is not None:
        return {z: Token(token_dir / z) for z in zones}
    if token_file is None:
        raise SystemExit("Informe --token-file (um edge) ou --token-dir (um arquivo por edge).")
    if len(zones) > 1:
        raise SystemExit("Cada edge tem o próprio token: com vários edges, use --token-dir.")
    return {zones[0]: Token(token_file)}


def _resolve_verify(verify):
    if verify is True:
        ca_bundle = os.environ.get("KUBBI_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE")
        if ca_bundle:
            return ssl.create_default_context(cafile=ca_bundle)
    return verify


def main(
    zone: str,
    platform_url: str,
    token_file: Path | None = None,
    name: str | None = None,
    verify=True,
    *,
    token_dir: Path | None = None,
):
    """`zone` may list several edges ("zone-2,zone-3"): one loop per edge, in one process."""
    zones = [z.strip().lower() for z in zone.split(",") if z.strip()]
    if not zones:
        raise SystemExit("Informe ao menos um edge em --zone.")
    tokens = tokens_for(zones, token_file, token_dir)
    resolved_verify = _resolve_verify(verify)
    log.info("tool_executor_started zones=%s platform=%s at=%s", ",".join(zones), platform_url, time.time())

    async def every():
        await asyncio.gather(
            *(
                serve(z, platform_url, tokens[z], name or default_name(), verify=resolved_verify)
                for z in zones
            )
        )

    asyncio.run(every())
