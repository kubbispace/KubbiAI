import asyncio
import logging
import signal
import time

import httpx

from kubbiai.auth import AuthenticationError, Authenticator
from kubbiai.config import Settings
from kubbiai.errors import ToolError
from kubbiai.models import Asset, JobRequest
from kubbiai.policy import Denied, PolicyStore, asset_by_id, fingerprint, identity, permits
from kubbiai.runtime import ToolRuntime

log = logging.getLogger("kubbiai.worker")


class Worker:
    def __init__(
        self,
        settings: Settings,
        api: httpx.AsyncClient,
        falcon_http: httpx.AsyncClient,
        service_http: httpx.AsyncClient | None = None,
    ):
        self.settings = settings
        self.api = api
        self.policy = PolicyStore(settings.policy_file)
        self.auth = Authenticator(settings)
        self.runtime = ToolRuntime(settings, falcon_http, service_http or falcon_http)

    def _headers(self):
        token = self.settings.token_file.read_text().strip()
        principal = self.auth.verify(token)
        policy = self.policy.load()
        if identity(policy, principal.subject).kind != "worker":
            raise Denied()
        return {"Authorization": f"Bearer {token}"}, principal

    async def run_once(self) -> bool:
        headers, principal = self._headers()
        response = await self.api.post("/v1/worker/claim", headers=headers, json={"edge": self.settings.edge})
        if response.status_code == 204:
            return False
        response.raise_for_status()
        claim = response.json()
        body = {"lease_token": claim["lease_token"]}
        try:
            asset = Asset.model_validate(claim["asset"])
            request = JobRequest.model_validate(claim["request"])
            policy = self.policy.load()
            local_asset = asset_by_id(policy, request.asset_id)
            if asset.edge != self.settings.edge or fingerprint(local_asset) != fingerprint(asset):
                raise Denied()
            if not permits(policy, principal.subject, asset.tenant, asset.edge, "worker", request.tool):
                raise Denied()
            budget = min(
                self.settings.execution_timeout_seconds, claim["lease_expires_at"] - time.time() - 10
            )
            if budget <= 0:
                raise ToolError("execution_timeout")
            async with asyncio.timeout(budget):
                result = await self.runtime.execute(asset, request)
            body["result"] = result.model_dump(mode="json")
        except ToolError as error:
            body["error"] = error.code
        except TimeoutError:
            body["error"] = "execution_timeout"
        except Denied:
            body["error"] = "policy_denied"
        except (ValueError, KeyError, OSError, TypeError):
            body["error"] = "invalid_response"
        # Completion is idempotent and fenced by a per-attempt lease token.
        for attempt in range(3):
            headers, _ = self._headers()  # A mounted service token can rotate while running.
            try:
                response = await self.api.post(
                    f"/v1/worker/jobs/{claim['id']}/complete",
                    headers=headers,
                    json=body,
                )
                response.raise_for_status()
                log.info("job_finished id=%s outcome=%s", claim["id"], body.get("error", "succeeded"))
                return True
            except httpx.HTTPStatusError as error:
                if error.response.status_code < 500 or attempt == 2:
                    raise
            except httpx.TransportError:
                if attempt == 2:
                    raise
            await asyncio.sleep(attempt + 1)
        return True


async def serve_worker(settings: Settings, *, once: bool = False):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    async with (
        httpx.AsyncClient(
            base_url=settings.api_url,
            timeout=15,
            follow_redirects=False,
            trust_env=False,
            verify=settings.tls_context(mtls=True),
        ) as api,
        httpx.AsyncClient(
            timeout=15,
            follow_redirects=False,
            trust_env=False,
            proxy=settings.falcon_proxy,
            verify=settings.tls_context(),
        ) as falcon,
        httpx.AsyncClient(
            timeout=15, follow_redirects=False, trust_env=False, verify=settings.tls_context()
        ) as services,
    ):
        worker = Worker(settings, api, falcon, services)
        while not stop.is_set():
            try:
                worked = await worker.run_once()
            except (httpx.HTTPError, AuthenticationError, Denied, OSError, ValueError, KeyError):
                log.error("worker_cycle_failed")
                if once:
                    raise RuntimeError("worker_cycle_failed") from None
                worked = False
            if once:
                return
            if not worked:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=settings.poll_seconds)
                except TimeoutError:
                    pass
