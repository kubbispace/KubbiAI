"""Approval of jobs that change the edge, by the analyst and never by the model.

The routes take only the analyst's own session: the web cookie (with its Origin check) or the
CLI ticket. The model's paths (the MCP key of the runtime and the sandbox execution ticket) are
other credentials and never reach them, so a prompt in a log or an alert cannot approve a change.
"""

import asyncio

from fastapi import Request
from fastapi.responses import JSONResponse

from kubbiai.models import ApprovalDecision
from kubbiai.policy import Denied


def install_approvals(app, gateway):
    def analyst(request: Request):
        _, data = gateway.session(request)
        if not data.get("workspace"):
            raise Denied()
        workspace, _ = gateway.workspace(data["workspace"], data["subject"])
        if gateway.origin(request) != workspace.public_url.rstrip("/"):
            raise Denied()
        return workspace, {"Authorization": "Bearer " + data["access_token"]}

    @app.get("/kubbi/approvals")
    async def approvals(request: Request):
        workspace, headers = await asyncio.to_thread(analyst, request)
        response = await gateway.api.get("/v1/approvals", headers=headers)
        response.raise_for_status()
        return {"data": [j for j in response.json()["data"] if j["asset_id"] == workspace.asset_id]}

    @app.post("/kubbi/approvals/{job_id}")
    async def decide(job_id: str, body: ApprovalDecision, request: Request):
        _, headers = await asyncio.to_thread(analyst, request)
        response = await gateway.api.post(
            "/v1/jobs/" + job_id + "/approval", json=body.model_dump(), headers=headers
        )
        if response.status_code in (404, 409, 422):
            # Unknown, someone else's, already decided or no longer pending.
            return JSONResponse({"error": "decision_not_accepted"}, status_code=response.status_code)
        response.raise_for_status()
        return response.json()
