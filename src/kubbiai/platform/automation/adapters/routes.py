"""HTTP routes of automation: agents, runs and heartbeats."""

from __future__ import annotations

from fastapi import Request

from kubbiai.platform.automation.adapters.schemas import (
    AgentFields,
    AgentIn,
    HeartbeatFields,
    HeartbeatIn,
    RunIn,
)
from kubbiai.platform.automation.application.service import AutomationService
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse


def install_automation_routes(app, web: Web, service: AutomationService):
    runner = service.runner

    @app.get(API + "/agents")
    async def list_agents(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        return {"data": await call(service.agents, actor, team_id)}

    @app.post(API + "/agents", status_code=201)
    async def create_agent(request: Request):
        actor = await web.actor(request)
        body = await parse(request, AgentIn)
        return await call(service.create_agent, actor, body.model_dump())

    @app.patch(API + "/agents/{agent_id}")
    async def update_agent(agent_id: str, request: Request):
        actor = await web.actor(request)
        agent_id = number(agent_id)
        body = await parse(request, AgentFields)
        return await call(service.update_agent, actor, agent_id, body.model_dump(exclude_unset=True))

    @app.post(API + "/agents/{agent_id}/run", status_code=201)
    async def run_agent(agent_id: str, request: Request):
        actor = await web.actor(request)
        agent_id = number(agent_id)
        body = await parse(request, RunIn)
        run_id = await call(service.run_agent, actor, agent_id, body.input)
        runner.launch([run_id])
        return await call(service.run, run_id)

    @app.get(API + "/runs")
    async def list_runs(request: Request):
        actor = await web.actor(request)
        query = request.query_params
        return await call(
            service.runs,
            actor,
            agent_id=number(query.get("agent_id"), "agent_id"),
            card_key=query.get("card_key") or None,
            heartbeat_id=number(query.get("heartbeat_id"), "heartbeat_id"),
        )

    @app.get(API + "/heartbeats")
    async def list_heartbeats(request: Request):
        actor = await web.actor(request)
        return await call(service.heartbeats, actor)

    @app.post(API + "/heartbeats", status_code=201)
    async def create_heartbeat(request: Request):
        actor = await web.actor(request)
        body = await parse(request, HeartbeatIn)
        return await call(service.create_heartbeat, actor, body.model_dump())

    @app.patch(API + "/heartbeats/{heartbeat_id}")
    async def update_heartbeat(heartbeat_id: str, request: Request):
        actor = await web.actor(request)
        heartbeat_id = number(heartbeat_id)
        body = await parse(request, HeartbeatFields)
        return await call(service.update_heartbeat, actor, heartbeat_id, body.model_dump(exclude_unset=True))

    @app.post(API + "/heartbeats/{heartbeat_id}/run", status_code=201)
    async def run_heartbeat(heartbeat_id: str, request: Request):
        actor = await web.actor(request)
        run_id = await call(service.run_heartbeat, actor, number(heartbeat_id))
        runner.launch([run_id])
        return await call(service.run, run_id)
