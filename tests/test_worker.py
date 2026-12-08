import httpx
import pytest

from kubbiai.catalog import APPROVAL_TOOLS, TOOLS
from kubbiai.demo import demo_settings
from kubbiai.worker import Worker
from tests.conftest import headers, submit


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", TOOLS)
async def test_end_to_end_demo_worker(environment, tool):
    parameters = {
        "inventory.vulnerabilities": {"product": "demo-app", "vendor": "demo-vendor", "version": "1.0"},
        "elk.search": {"index": "demo-*"},
        "workers.read": {"module": "fortinet", "function": "health_status"},
        "workers.write": {"module": "kibana", "function": "close_signals"},
    }.get(tool, {})
    job = submit(environment, tool=tool, parameters=parameters).json()

    def no_network(_request):
        raise AssertionError("demo must not contact Falcon")

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=environment["app"]), base_url="http://test"
        ) as api,
        httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as falcon,
    ):
        worker = Worker(demo_settings(environment["root"], worker=True), api, falcon)
        if tool in APPROVAL_TOOLS:
            # A job that changes the edge is never handed to a worker before the analyst approves it.
            assert not await worker.run_once()
            approved = environment["client"].post(
                f"/v1/jobs/{job['id']}/approval", headers=headers(environment), json={"decision": "approve"}
            )
            assert approved.status_code == 200, approved.text
        assert await worker.run_once()
        assert not await worker.run_once()
    result = environment["client"].get(f"/v1/jobs/{job['id']}", headers=headers(environment)).json()
    assert result["status"] == "succeeded"
    assert result["result"]["source"] == "demo"
    assert len(result["result"]["records"]) == 1
