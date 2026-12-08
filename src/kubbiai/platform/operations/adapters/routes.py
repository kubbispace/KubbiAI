"""HTTP routes of operations: approve or reject one's own pending connector write."""

from __future__ import annotations

from fastapi import Request

from kubbiai.platform.operations.application.approvals import WriteApprovals
from kubbiai.platform.shared.adapters.http import API, Web, call, number


def install_operations_routes(app, web: Web, approvals: WriteApprovals):
    @app.post(API + "/connector-calls/{call_id}/approve")
    async def approve_call(call_id: str, request: Request):
        actor = await web.actor(request)
        return await approvals.approve(actor, number(call_id))

    @app.post(API + "/connector-calls/{call_id}/reject")
    async def reject_call(call_id: str, request: Request):
        actor = await web.actor(request)
        return await call(approvals.reject, actor, number(call_id))
