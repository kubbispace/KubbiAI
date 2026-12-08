import asyncio
import logging
import signal
import time

import httpx

from kubbiai.auth import Authenticator
from kubbiai.codex_stream import CodexRuntime, DemoRuntime, RuntimeFailure
from kubbiai.models import Principal
from kubbiai.policy import Denied, PolicyStore, identity

log = logging.getLogger("kubbiai.agent")


class AgentWorker:
    def __init__(self, settings, api: httpx.AsyncClient, runtime=None):
        self.settings, self.api = settings, api
        self.policy = PolicyStore(settings.policy_file)
        self.auth = Authenticator(settings)
        self.runtime = runtime or (
            DemoRuntime() if settings.agent_runtime == "demo" else CodexRuntime(settings)
        )

    def headers(self):
        token = self.settings.token_file.read_text().strip()
        principal: Principal = self.auth.verify(token)
        if identity(self.policy.load(), principal.subject).kind != "agent":
            raise Denied()
        return {"Authorization": "Bearer " + token}

    async def post(self, path, body):
        # Server keys make all retryable mutations idempotent.
        attempts = 1 if path == "/v1/agent/claim" else 3
        for attempt in range(attempts):
            try:
                response = await self.api.post(path, json=body, headers=self.headers())
                response.raise_for_status()
                return response
            except httpx.HTTPStatusError as error:
                if error.response.status_code < 500 or attempt == attempts - 1:
                    raise
            except httpx.TransportError:
                if attempt == attempts - 1:
                    raise
            await asyncio.sleep(attempt + 1)

    async def run_once(self, stop: asyncio.Event | None = None):
        response = await self.post("/v1/agent/claim", {"edge": self.settings.edge})
        if response.status_code == 204:
            return False
        run = response.json()
        prefix = f"/v1/agent/{run['id']}"
        lease = {"lease_token": run["lease_token"]}
        sequence = 0

        async def publish(event):
            nonlocal sequence
            sequence += 1
            await self.post(
                prefix + "/events",
                {
                    **lease,
                    "event_key": str(sequence),
                    "event": event.model_dump(mode="json", exclude_none=True),
                },
            )

        async def query(call_id, arguments):
            if not isinstance(arguments, dict):
                raise RuntimeFailure("runtime_policy_violation")
            if any(key not in ("tool", "limit", "cursor", "parameters") for key in arguments):
                raise RuntimeFailure("runtime_policy_violation")
            submitted = await self.post(prefix + "/query", {**arguments, **lease, "call_id": call_id})
            job_id = submitted.json()["job_id"]
            while True:
                state = (await self.post(prefix + f"/jobs/{job_id}", lease)).json()
                if state["status"] not in ("pending", "running"):
                    return state
                await asyncio.sleep(self.settings.stream_poll_seconds)

        async def heartbeat():
            while True:
                await asyncio.sleep(max(1, self.settings.agent_lease_seconds / 3))
                await self.post(prefix + "/heartbeat", lease)

        tasks = []
        status, error = "failed", None
        try:
            async with asyncio.timeout(max(0, run["expires_at"] - time.time())):
                driver = asyncio.create_task(self.runtime.run(run, publish, query))
                pulse = asyncio.create_task(heartbeat())
                tasks = [driver, pulse]
                if stop is not None:
                    tasks.append(asyncio.create_task(stop.wait()))
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                if driver in done:
                    status = driver.result()
                elif pulse in done:
                    pulse.result()
                else:
                    status = "interrupted"
        except TimeoutError:
            error = "timeout"
        except RuntimeFailure as failure:
            error = failure.code
        except Exception:
            # Never emit exception text containing provider credentials, inputs or raw stdout.
            error = "runtime_error"
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await self.post(prefix + "/finish", {**lease, "status": status, "error": error})
        except httpx.HTTPError:
            log.warning("run_finish_unavailable id=%s", run["id"])
        return True


async def serve_agent(settings, *, once=False):
    if settings.agent_runtime == "disabled":
        raise ValueError("agent_runtime_disabled")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    async with httpx.AsyncClient(
        base_url=settings.api_url,
        timeout=15,
        follow_redirects=False,
        trust_env=False,
        verify=settings.tls_context(mtls=True),
    ) as api:
        worker = AgentWorker(settings, api)
        while not stop.is_set():
            try:
                worked = await worker.run_once(stop)
            except Exception:
                log.error("agent_cycle_failed")
                if once:
                    raise RuntimeError("agent_cycle_failed") from None
                worked = False
            if once:
                return
            if not worked:
                try:
                    await asyncio.wait_for(stop.wait(), settings.poll_seconds)
                except TimeoutError:
                    pass
