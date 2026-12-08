import asyncio
import json
import logging
import re
import secrets

import httpx
from fastapi import HTTPException, Request, Response

from kubbiai.catalog import tool_definition
from kubbiai.errors import reason
from kubbiai.policy import Denied

log = logging.getLogger("kubbiai.mcp")
JOB_ID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
# ADR 0010: the platform's connector actions, called through its tool gateway as the workspace owner.
TOOL_ACTION = {
    "name": "ferramenta",
    "description": (
        "Chama uma ação de conector da Plataforma (por exemplo ELK search, Palo Alto, FortiGate) pelo "
        "gateway de ferramentas: a chamada entra numa fila justa, com os limites do admin. Leituras "
        "voltam com o resultado; alterações ficam aguardando a aprovação do analista na Plataforma. "
        'Buscas no ELK podem ir a vários edges de uma vez (edges: lista ou "todos"): cada edge responde '
        "pelo próprio ELK e _clusters diz como foi em cada um. "
        "Veja em context as ações, os edges e as conexões."
    ),
    "inputSchema": {
        "type": "object",
        "required": ["conector", "acao"],
        "additionalProperties": False,
        "properties": {
            "conector": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,23}$"},
            "acao": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,59}$"},
            "conexao": {"type": "integer", "minimum": 1},
            # ADR 0011: one, some or every edge ("todos") at once, for the actions that allow it.
            "edges": {
                "anyOf": [
                    {
                        "type": "array",
                        "items": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,39}$"},
                        "maxItems": 20,
                    },
                    {"const": "todos"},
                ]
            },
            "parametros": {"type": "object"},
        },
    },
}


def dashboard_tool() -> dict:
    """ADR 0012: the platform's dashboard tool, with the same contract its own agents get."""
    from kubbiai.platform.integrations.application.agent_tools import (  # noqa: PLC0415 - optional
        DASHBOARD_BINDING,
    )

    function = DASHBOARD_BINDING["definition"]["function"]
    return {
        "name": "dashboard",
        "description": function["description"],
        "inputSchema": function["parameters"],
    }


async def publish_dashboard(platform, actor, workspace, arguments: dict) -> dict:
    """The owner's agent writes a dashboard definition; it stays temporary until a person saves it."""
    from kubbiai.platform.shared.domain.actor import Actor  # noqa: PLC0415 - the platform is optional
    from kubbiai.platform.shared.domain.errors import DomainError  # noqa: PLC0415

    # Like the platform's own agents: the person's teams, never admin rights.
    agent = Actor(actor.subject, False, dict.fromkeys(actor.team_ids, "dev"), actor.name)
    origin = {"kind": "investigacao", "ref": workspace.id, "title": "Investigação"}
    try:
        return await platform.dashboards.publish(agent, arguments, origin)
    except DomainError as error:
        return {"error": error.code}


async def platform_actor(request, workspace):
    platform = getattr(request.app.state, "platform", None)
    if platform is None:
        return None, None
    return platform, await asyncio.to_thread(platform.identity.actor, workspace.subject)


async def call_action(platform, actor, arguments: dict) -> dict:
    """The owner's agent calls a platform action (lane agente); errors come back as their code."""
    from kubbiai.platform.shared.domain.errors import (
        DomainError,  # noqa: PLC0415 - the platform is optional here
    )

    kind, action = str(arguments.get("conector", "")), str(arguments.get("acao", ""))
    if arguments.get("edges") is not None:
        try:
            return await platform.tool_gateway.call_edges(
                actor,
                kind,
                action,
                {"edges": arguments["edges"], "params": arguments.get("parametros") or {}},
                agent=True,
            )
        except DomainError as error:
            return {"error": error.code, "retry_after": getattr(error, "retry_after", None)}
    connection = arguments.get("conexao")
    if connection is None:
        offered = await asyncio.to_thread(platform.tool_gateway.actions_for, actor)
        match = next((a for a in offered if a["kind"] == kind and a["id"] == action), None)
        if match is None or not match["connections"]:
            return {"error": "tool_action_not_found"}
        connection = match["connections"][0]["id"]
    try:
        return await platform.tool_gateway.call(
            actor,
            kind,
            action,
            {"source_id": connection, "params": arguments.get("parametros") or {}},
            agent=True,
        )
    except DomainError as error:
        return {"error": error.code, "retry_after": getattr(error, "retry_after", None)}


def install_mcp(app, gateway):
    @app.api_route("/kubbi/mcp/{workspace_id}", methods=["GET", "DELETE"])
    async def no_standalone_stream(workspace_id: str, request: Request):
        workspace = next((w for w in gateway.config.workspaces() if w.id == workspace_id and w.enabled), None)
        if workspace is None or not secrets.compare_digest(
            request.headers.get("authorization", ""), "Bearer " + workspace.mcp_key_file.read_text().strip()
        ):
            raise Denied()
        # Stateless Streamable HTTP: notifications use request responses, no standalone SSE channel.
        return Response(status_code=405, headers={"Allow": "POST"})

    @app.post("/kubbi/mcp/{workspace_id}")
    async def mcp(workspace_id: str, request: Request):
        workspace = next((w for w in gateway.config.workspaces() if w.id == workspace_id and w.enabled), None)
        if workspace is None:
            raise Denied()
        expected = "Bearer " + workspace.mcp_key_file.read_text().strip()
        if not secrets.compare_digest(request.headers.get("authorization", ""), expected):
            raise Denied()
        workspace, asset = gateway.workspace(workspace_id, workspace.subject)
        body = await request.json()
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
            raise HTTPException(400, "invalid_rpc")
        method, params = body.get("method"), body.get("params", {})
        if "id" not in body:
            return Response(status_code=202)
        allowed = gateway.tools(workspace, asset)
        match method:
            case "initialize":
                result = {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "kubbiai", "version": "0.1.0"},
                    "instructions": (
                        "Consultas de leitura para um ativo autorizado. Cite os job IDs e a consulta "
                        "executada (result.query: função, spaces ou índices e filtro), para o analista "
                        "saber onde a busca foi feita e pedir outro escopo se precisar."
                    ),
                }
            case "ping":
                result = {}
            case "tools/list":
                result = {
                    "tools": [
                        {
                            "name": "context",
                            "description": "Ativo do workspace e contratos das consultas disponíveis.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {},
                                "additionalProperties": False,
                            },
                        },
                        {
                            "name": "query",
                            "description": "Executa uma consulta de leitura autorizada para o workspace.",
                            "inputSchema": {
                                "type": "object",
                                "required": ["tool"],
                                "additionalProperties": False,
                                "properties": {
                                    "tool": {"type": "string", "enum": allowed},
                                    "parameters": {"type": "object"},
                                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                                    "cursor": {"type": ["string", "null"]},
                                },
                            },
                        },
                        {
                            "name": "job",
                            "description": "Acompanha um job já criado (por exemplo, depois que o analista "
                            "aprovou uma alteração) e devolve o resultado quando terminar.",
                            "inputSchema": {
                                "type": "object",
                                "required": ["id"],
                                "additionalProperties": False,
                                "properties": {"id": {"type": "string", "pattern": JOB_ID}},
                            },
                        },
                    ]
                }
                platform, actor = await platform_actor(request, workspace)
                if platform is not None and await asyncio.to_thread(platform.tool_gateway.actions_for, actor):
                    result["tools"].append(TOOL_ACTION)
                    result["tools"].append(dashboard_tool())
                if workspace.sandbox_url:
                    for language, field in (("python", "code"), ("bash", "command")):
                        result["tools"].append(
                            {
                                "name": language,
                                "description": (
                                    f"{language} no sandbox do dono do workspace, sobre o /tmp persistente "
                                    "dele e os resultados de jobs desta sessão."
                                ),
                                "inputSchema": {
                                    "type": "object",
                                    "required": [field],
                                    "additionalProperties": False,
                                    "properties": {
                                        field: {"type": "string", "maxLength": 20_000},
                                        "jobs": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                                        "timeout": {"type": "integer", "minimum": 1, "maximum": 300},
                                    },
                                },
                            }
                        )
            case "resources/list":
                result = {"resources": []}
            case "resources/templates/list":
                result = {"resourceTemplates": []}
            case "prompts/list":
                result = {"prompts": []}
            case "tools/call":
                name = None
                try:
                    if not gateway.config.model_enabled:
                        raise Denied()
                    await asyncio.to_thread(gateway.active_access, workspace)
                    name, arguments = params.get("name"), params.get("arguments", {})
                    if not isinstance(arguments, dict):
                        raise ValueError()
                    if name == "context" and not arguments:
                        value = {
                            "asset": asset.model_dump(),
                            "tools": [tool_definition(n).describe() for n in allowed],
                        }
                        platform, actor = await platform_actor(request, workspace)
                        if platform is not None:
                            value["acoes_da_plataforma"] = await asyncio.to_thread(
                                platform.tool_gateway.actions_for, actor
                            )
                    elif name == "ferramenta":
                        platform, actor = await platform_actor(request, workspace)
                        if platform is None:
                            raise Denied()
                        value = await call_action(platform, actor, arguments)
                    elif name == "dashboard":
                        platform, actor = await platform_actor(request, workspace)
                        if platform is None:
                            raise Denied()
                        value = await publish_dashboard(platform, actor, workspace, arguments)
                    elif name == "query" and arguments.get("tool") in allowed:
                        operation_id = params.get("_meta", {}).get("operation_id")
                        if operation_id is not None and (
                            not isinstance(operation_id, str)
                            or not re.fullmatch(r"[a-f0-9]{64}", operation_id)
                        ):
                            raise ValueError()
                        value = await gateway.query(workspace, arguments, operation_id=operation_id)
                    elif name == "job" and re.fullmatch(JOB_ID, str(arguments.get("id", ""))):
                        # The API authorizes the read as for the analyst; another owner's job is refused.
                        value = await gateway.wait_job(workspace, arguments["id"])
                    elif name in ("python", "bash") and workspace.sandbox_url:
                        value = await gateway.run_code(workspace, name, arguments)
                    else:
                        raise Denied()
                    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
                    if name in ("python", "bash") and (value.get("timed_out") or value.get("exit_code") != 0):
                        result["isError"] = True
                    if name in ("ferramenta", "dashboard") and value.get("error"):
                        result["isError"] = True
                    waiting = (value.get("execution") or {}).get("status") == "awaiting_approval"
                    if name in ("query", "job") and value.get("status") != "succeeded" and not waiting:
                        result["isError"] = True
                        log.warning(
                            "mcp_query_unsuccessful workspace=%s tool=%s job=%s status=%s error=%s",
                            workspace_id,
                            arguments.get("tool"),
                            value.get("id"),
                            value.get("status"),
                            value.get("error"),
                        )
                except Exception as error:
                    log.warning(
                        "mcp_tool_failed workspace=%s call=%s reason=%s",
                        workspace_id,
                        name,
                        reason(error),
                        exc_info=log.isEnabledFor(logging.DEBUG),
                    )
                    text = (
                        "Consulta não concluída. Verifique autenticação, escopo, parâmetros "
                        "e disponibilidade."
                    )
                    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 422:
                        # The API rejected the model's arguments: say which contract to follow so
                        # the retry changes them instead of repeating the same call.
                        text = (
                            "Parâmetros rejeitados pela validação da consulta. Em parameters use somente "
                            "os campos do parameters_schema da ferramenta (veja context); limit e cursor "
                            "ficam no nível da chamada, fora de parameters."
                        )
                    result = {"isError": True, "content": [{"type": "text", "text": text}]}
            case _:
                return {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "error": {"code": -32601, "message": "Method not available"},
                }
        return {"jsonrpc": "2.0", "id": body["id"], "result": result}
