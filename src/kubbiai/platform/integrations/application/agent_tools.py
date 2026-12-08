"""What an agent run may call (ADR 0010): registered APIs and the connectors' read actions.

Both reach the tools through the gateway, in the agents' lane and as the person who started the run:
the same fair queue, ceilings and guards as everyone else. Agent runs get reads only (a write of a
manifest action, like a connector's, waits for a person's approval and no model path can give it).
"""

from __future__ import annotations

import json

from kubbiai.platform.integrations.domain.openapi import TOOL_RESULT_CHARS
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import DomainError

TYPES = {"string": "string", "integer": "integer", "time": "string", "object": "object", "list": "array"}


def _schema(params: list[dict]) -> dict:
    properties, required = {}, []
    for p in params:
        schema: dict = {"type": TYPES.get(p["type"], "string")}
        if p["type"] == "time":
            schema["description"] = "Data e hora em RFC 3339 (ou epoch em segundos)."
        if p.get("hint"):
            schema["description"] = (schema.get("description", "") + " " + p["hint"]).strip()
        properties[p["key"]] = schema
        if p["required"]:
            required.append(p["key"])
    return {"type": "object", "properties": properties, "required": required}


def person(subject: str, team_ids) -> Actor:
    """The run's requester as the gateway sees them: a member of the run's teams, never an admin."""
    return Actor(subject, False, dict.fromkeys(team_ids, "dev"), subject)


DASHBOARD_DESCRIPTION = (
    "Cria ou muda um dashboard na Plataforma (ADR 0012). Ele nasce temporário (7 dias) e só uma pessoa "
    "salva, compartilha ou exclui, na tela Dashboards. A definição guarda filtros, consultas e blocos, "
    "nunca dados: cada abertura roda as consultas com o acesso de quem abre. "
    "Consulta: uma ação de leitura do gateway (conector e acao, como elk e search) com edges (lista ou "
    '"todos") ou conexao, e os parametros da ação. Use "{{periodo}}" no start para o filtro de período '
    'e "{{<id>}}" para um filtro de opções. Para contar, use agregações do Elasticsearch em '
    "parametros.aggs (date_histogram, terms) e, no bloco, linhas agg:<nome> com x=<nome> e y=count. "
    "Outras linhas: total (total de eventos), edges (uma linha por edge: _edge, total, ok) e hits (os "
    "eventos, campos do _source). Blocos: numero, colunas, linha (x no tempo), tabela (com x vira um "
    "ranking) e texto. Para mudar um dashboard, passe o id que aparece em [Dashboard <id> · …]. A "
    "resposta diz como cada bloco saiu: corrija os que vierem com erro."
)

_FILTER = {
    "type": "object",
    "required": ["id", "tipo"],
    "properties": {
        "id": {"type": "string"},
        "tipo": {"type": "string", "enum": ["periodo", "edges", "opcoes"]},
        "rotulo": {"type": "string"},
        "opcoes": {
            "type": "array",
            "items": {"type": "string"},
            "description": "periodo: 15m, 1h, 6h, 24h, 7d, 30d",
        },
        "padrao": {"type": "string"},
    },
}
_QUERY = {
    "type": "object",
    "required": ["id", "conector", "acao", "parametros"],
    "properties": {
        "id": {"type": "string"},
        "conector": {"type": "string"},
        "acao": {"type": "string"},
        "edges": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"const": "todos"}]},
        "conexao": {"type": "integer"},
        "parametros": {"type": "object"},
    },
}
_BLOCK = {
    "type": "object",
    "required": ["tipo", "titulo"],
    "properties": {
        "tipo": {"type": "string", "enum": ["numero", "colunas", "linha", "tabela", "texto"]},
        "titulo": {"type": "string"},
        "subtitulo": {"type": "string"},
        "consulta": {"type": "string"},
        "linhas": {"type": "string", "description": "hits, total, edges ou agg:<nome>"},
        "x": {"type": "string"},
        "y": {"type": "string"},
        "serie": {"type": "string"},
        "agregacao": {"type": "string", "enum": ["contar", "soma", "media", "max", "min", "distintos"]},
        "intervalo": {"type": "string", "description": "Para linha sobre hits: 5m, 1h, 1d"},
        "colunas": {"type": "array", "items": {"type": "string"}},
        "limite": {"type": "integer"},
        "ordem": {"type": "string", "enum": ["asc", "desc"]},
        "largura": {"type": "integer", "enum": [1, 2]},
        "texto": {"type": "string"},
    },
}
DASHBOARD_BINDING = {
    "name": "dashboard",
    "label": "Dashboard",
    "definition": {
        "type": "function",
        "function": {
            "name": "dashboard",
            "description": DASHBOARD_DESCRIPTION,
            "parameters": {
                "type": "object",
                "required": ["titulo", "definicao"],
                "properties": {
                    "id": {"type": "string", "description": "Só para mudar um dashboard que já existe."},
                    "titulo": {"type": "string"},
                    "descricao": {"type": "string"},
                    "nota": {"type": "string", "description": "O que mudou, para o histórico de versões."},
                    "definicao": {
                        "type": "object",
                        "required": ["blocos"],
                        "properties": {
                            "filtros": {"type": "array", "items": _FILTER},
                            "consultas": {"type": "array", "items": _QUERY},
                            "blocos": {"type": "array", "items": _BLOCK},
                        },
                    },
                },
            },
        },
    },
    "connector_name": "Plataforma · dashboards",
    "operation_id": "dashboard",
    "required_params": True,
    "dashboard": True,
}

MEETING_BINDINGS = (
    {
        "name": "list_meetings",
        "label": "Meetings · list",
        "definition": {
            "type": "function",
            "function": {
                "name": "list_meetings",
                "description": (
                    "Lists ingested Google Meet recordings and transcripts visible to the requester "
                    "(personal and team scope). Read-only."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Optional search text matching title or transcript content.",
                        },
                    },
                    "required": [],
                },
            },
        },
        "connector_name": "Google Meet · recordings",
        "operation_id": "list_meetings",
        "required_params": False,
        "meeting_action": "list",
    },
    {
        "name": "read_meeting_transcript",
        "label": "Meetings · read transcript",
        "definition": {
            "type": "function",
            "function": {
                "name": "read_meeting_transcript",
                "description": (
                    "Reads timestamped transcript excerpts and available video keyframes for a meeting. "
                    "Supports keyword search or time window filtering "
                    "(`start_time`, `end_time` as MM:SS or HH:MM:SS). Read-only."
                ),
                "parameters": {
                    "type": "object",
                    "required": ["meeting_id"],
                    "properties": {
                        "meeting_id": {
                            "type": "integer",
                            "description": "Meeting ID returned by list_meetings.",
                        },
                        "query": {
                            "type": "string",
                            "description": "Optional keyword filter inside the transcript.",
                        },
                        "start_time": {
                            "type": "string",
                            "description": "Optional window start (MM:SS or HH:MM:SS).",
                        },
                        "end_time": {
                            "type": "string",
                            "description": "Optional window end (MM:SS or HH:MM:SS).",
                        },
                    },
                },
            },
        },
        "connector_name": "Google Meet · recordings",
        "operation_id": "read_meeting_transcript",
        "required_params": True,
        "meeting_action": "read_transcript",
    },
    {
        "name": "inspect_meeting_frame",
        "label": "Meetings · inspect video frame",
        "definition": {
            "type": "function",
            "function": {
                "name": "inspect_meeting_frame",
                "description": (
                    "Extracts and attaches the video screenshot at a specific timestamp "
                    "(e.g. '00:14:22' or '14:22') using lightweight FFmpeg fast-seek so you can visually "
                    "inspect shared screens, Figma mockups, diagrams, or errors discussed in the meeting. "
                    "Read-only."
                ),
                "parameters": {
                    "type": "object",
                    "required": ["meeting_id", "timestamp"],
                    "properties": {
                        "meeting_id": {
                            "type": "integer",
                            "description": "Meeting ID returned by list_meetings.",
                        },
                        "timestamp": {
                            "type": "string",
                            "description": (
                                "Exact timestamp to inspect (e.g. '00:02', '14:22', or '01:05:10')."
                            ),
                        },
                    },
                },
            },
        },
        "connector_name": "Google Meet · recordings",
        "operation_id": "inspect_meeting_frame",
        "required_params": True,
        "meeting_action": "inspect_frame",
    },
)

SECURITY_READ_BINDINGS = (
    {
        "name": "security_query_assets",
        "label": "Security Surface · query Asset Graph",
        "definition": {
            "type": "function",
            "function": {
                "name": "security_query_assets",
                "description": (
                    "Queries KubbiAI's unified Asset Graph (domains, subdomains, hosts, IPs, ports, URLs, "
                    "services, repos) populated from SOC alerts, enrichment, and ARTEX. Read-only."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": [
                                "root_domain",
                                "subdomain",
                                "host",
                                "ip",
                                "port",
                                "url",
                                "service",
                                "repo",
                            ],
                            "description": "Optional asset type filter.",
                        },
                        "edge": {"type": "string", "description": "Optional zone/edge key filter."},
                        "query": {
                            "type": "string",
                            "description": "Optional substring matching value or attrs.",
                        },
                    },
                    "required": [],
                },
            },
        },
        "connector_name": "KubbiAI · Security Surface",
        "operation_id": "security_query_assets",
        "required_params": False,
        "security_action": "query_assets",
    },
    {
        "name": "security_list_findings",
        "label": "Security Surface · list findings",
        "definition": {
            "type": "function",
            "function": {
                "name": "security_list_findings",
                "description": (
                    "Lists evidence-backed findings in KubbiAI's Security Surface registry with PoE level, "
                    "anchored asset, counterevidence, and verification history. Read-only."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "severity": {"type": "string", "enum": ["critical", "high", "medium", "low", "info"]},
                        "status": {"type": "string"},
                        "query": {"type": "string"},
                    },
                    "required": [],
                },
            },
        },
        "connector_name": "KubbiAI · Security Surface",
        "operation_id": "security_list_findings",
        "required_params": False,
        "security_action": "list_findings",
    },
    {
        "name": "security_get_investigation",
        "label": "Security Surface · read Investigation Graph",
        "definition": {
            "type": "function",
            "function": {
                "name": "security_get_investigation",
                "description": (
                    "Reads a Dual-Graph Investigation (Exploration Graph nodes, edges, Coverage Ledger, "
                    "anchored Evidence Receipts, counterevidence, and open side-questions). Read-only."
                ),
                "parameters": {
                    "type": "object",
                    "required": ["investigation_id"],
                    "properties": {
                        "investigation_id": {"type": "integer", "description": "Investigation ID."},
                    },
                },
            },
        },
        "connector_name": "KubbiAI · Security Surface",
        "operation_id": "security_get_investigation",
        "required_params": True,
        "security_action": "get_investigation",
    },
)

SECURITY_WRITE_BINDINGS = (
    {
        "name": "security_record_investigation_node",
        "label": "Security Surface · add Investigation node",
        "definition": {
            "type": "function",
            "function": {
                "name": "security_record_investigation_node",
                "description": (
                    "Records a structured Exploration Graph node (hypothesis, check, fact, counterevidence, "
                    "mitigation, or operator side_question) on an active KubbiAI Investigation."
                ),
                "parameters": {
                    "type": "object",
                    "required": ["investigation_id", "kind", "title"],
                    "properties": {
                        "investigation_id": {"type": "integer"},
                        "kind": {
                            "type": "string",
                            "enum": [
                                "goal",
                                "hypothesis",
                                "check",
                                "fact",
                                "finding",
                                "counterevidence",
                                "side_question",
                                "mitigation",
                            ],
                        },
                        "title": {"type": "string"},
                        "detail": {"type": "string"},
                        "parent_node_id": {"type": "integer"},
                        "edge_kind": {"type": "string"},
                    },
                },
            },
        },
        "connector_name": "KubbiAI · Security Surface",
        "operation_id": "security_record_investigation_node",
        "required_params": True,
        "security_action": "record_node",
    },
    {
        "name": "security_record_evidence",
        "label": "Security Surface · store Evidence Receipt",
        "definition": {
            "type": "function",
            "function": {
                "name": "security_record_evidence",
                "description": (
                    "Stores an immutable SHA-256 Evidence Receipt (with automatic secret header redaction) "
                    "anchored to an Asset, Finding, or Investigation."
                ),
                "parameters": {
                    "type": "object",
                    "required": ["title", "kind", "payload"],
                    "properties": {
                        "title": {"type": "string"},
                        "kind": {
                            "type": "string",
                            "enum": [
                                "http_exchange",
                                "dns_tls_snapshot",
                                "siem_query",
                                "edr_telemetry",
                                "waf_rule",
                                "code_diff",
                                "note",
                            ],
                        },
                        "summary": {"type": "string"},
                        "asset_id": {"type": "integer"},
                        "finding_id": {"type": "integer"},
                        "investigation_id": {"type": "integer"},
                        "payload": {"type": "object"},
                    },
                },
            },
        },
        "connector_name": "KubbiAI · Security Surface",
        "operation_id": "security_record_evidence",
        "required_params": True,
        "security_action": "record_evidence",
    },
    {
        "name": "security_request_verification",
        "label": "Security Surface · request HITL verification retest",
        "definition": {
            "type": "function",
            "function": {
                "name": "security_request_verification",
                "description": (
                    "Queues a human-in-the-loop verification retest for a finding after a patch or WAF rule. "
                    "Always waits for explicit human approval before executing."
                ),
                "parameters": {
                    "type": "object",
                    "required": ["finding_id", "notes"],
                    "properties": {
                        "finding_id": {"type": "integer"},
                        "notes": {
                            "type": "string",
                            "description": "Context such as PR number or WAF rule ID.",
                        },
                    },
                },
            },
        },
        "connector_name": "KubbiAI · Security Surface",
        "operation_id": "security_request_verification",
        "required_params": True,
        "security_action": "request_verification",
    },
)


class AgentTools:
    def __init__(self, connectors, gateway):
        self.connectors, self.gateway = connectors, gateway
        # ADR 0012 (composition): publish(run, team_ids, arguments) -> dict.
        self.dashboards = None
        # Google Meet / Drive tools (composition): has_visible(subject, team_ids), call(...).
        self.meetings = None
        # Native Security Surface & Dual-Graph tools (composition): call(action, subject, team_ids, args).
        self.security = None

    def bindings(self, agent: dict, subject: str, team_ids, *, writes: bool = False) -> list[dict]:
        """The agent's tools. `writes` (the Chat, ADR 0015) adds the write actions: calling one only
        records a request that waits for a person's approval — no model path approves it."""
        result = self.connectors.bindings(agent, subject, team_ids, writes=writes)
        if self.meetings is not None and self.meetings.has_visible(subject, team_ids):
            result.extend(MEETING_BINDINGS)
        if self.security is not None and team_ids:
            result.extend(SECURITY_READ_BINDINGS)
            if writes:
                result.extend(SECURITY_WRITE_BINDINGS)
        reads = self.gateway.actions_for(person(subject, team_ids), reads_only=not writes)
        if self.dashboards is not None and any(item["connections"] for item in reads):
            result.append(DASHBOARD_BINDING)
        for item in reads:
            connections = item["connections"]
            if item.get("fanout") and item.get("edges"):
                # ADR 0011: one tool for every edge — the model picks one, some or all of them.
                result.append(self._edges_binding(item))
                # A connection without a zone (the platform calls it directly) is on no edge: it
                # keeps its own tool, or the search across edges would silently leave it out.
                connections = [c for c in connections if not c.get("edge")]
            for connection in connections:
                name = f"{item['kind']}_{item['id']}_{connection['id']}"[:64]
                description = (
                    f"{item['label']} em {item['connector']} ({connection['name']}). "
                    f"{item.get('description') or ''} A chamada entra na fila do gateway de ferramentas; "
                    "janela, tempo e tamanho máximos são os do admin."
                )
                if item.get("write"):
                    description += " É uma mudança: só pede, e ela espera a aprovação de uma pessoa."
                result.append(
                    {
                        "name": name,
                        "label": f"{item['label']} · {connection['name']}",
                        "definition": {
                            "type": "function",
                            "function": {
                                "name": name,
                                "description": " ".join(description.split())[:600],
                                "parameters": _schema(item["params"]),
                            },
                        },
                        "connector_name": f"{item['connector']} · {connection['name']}",
                        "operation_id": item["id"],
                        "required_params": any(p["required"] for p in item["params"]),
                        "gateway_action": {
                            "kind": item["kind"],
                            "action": item["id"],
                            "source_id": connection["id"],
                        },
                    }
                )
        return result

    @staticmethod
    def _edges_binding(item: dict) -> dict:
        name = f"{item['kind']}_{item['id']}_edges"[:64]
        schema = _schema(item["params"])
        schema["properties"]["edges"] = {
            "type": "array",
            "items": {"type": "string", "enum": item["edges"]},
            "description": "Edges (datacenters) onde rodar; vazio = todos. Cada edge responde pelo próprio "
            "ELK e o resultado vem junto, com o estado de cada edge em _clusters.",
        }
        description = (
            f"{item['label']} em {item['connector']}, em um ou vários edges ao mesmo tempo "
            f"({', '.join(e.upper() for e in item['edges'])}). {item.get('description') or ''} "
            "Escolha só os edges que importam para a pergunta; cada edge entra na própria fila."
        )
        return {
            "name": name,
            "label": f"{item['label']} · edges",
            "definition": {
                "type": "function",
                "function": {
                    "name": name,
                    "description": " ".join(description.split())[:600],
                    "parameters": schema,
                },
            },
            "connector_name": f"{item['connector']} · edges",
            "operation_id": item["id"],
            "required_params": any(p["required"] for p in item["params"]),
            "gateway_action": {"kind": item["kind"], "action": item["id"], "edges": True},
        }

    def decided(self, subject: str, pending: dict) -> dict | None:
        """What became of a change the Chat asked for (ADR 0015): None while it still waits for a
        person; else `{"status": "ok"|"error", "response": text}` — the approved call's answer, or
        why it did not run. Only the requester's own calls are followed."""
        call_id = pending.get("call_id")
        if not isinstance(call_id, int) or isinstance(call_id, bool):
            return None
        if "connector" in pending:
            row = self.connectors.pending_call(call_id)
            if row is None or row["subject"] != subject:
                return {"status": "error", "response": json.dumps({"status": "not_found"})}
            if row["status"] == "pending_approval":
                return None
            if row["status"] == "done":
                return {"status": "ok", "response": str(row.get("response") or "")[:TOOL_RESULT_CHARS]}
            outcome = {"status": row["status"], "http_status": row.get("http_status")}
            if row.get("response"):
                outcome["detail"] = str(row["response"])[:500]
            return {"status": "error", "response": json.dumps(outcome, ensure_ascii=False)}
        state = self.gateway.call_state(call_id)
        if state is None or state["subject"] != subject:
            return {"status": "error", "response": json.dumps({"status": "not_found"})}
        if state["status"] in ("pending_approval", "waiting", "running", "granted"):
            return None
        response = state["response"]
        if not isinstance(response, str):
            response = json.dumps(response, ensure_ascii=False, default=str)
        text = response
        if state["status"] == "done":
            return {"status": "ok", "response": (text or "")[:TOOL_RESULT_CHARS]}
        outcome = {"status": state["status"], "reason": state["reason"]}
        return {"status": "error", "response": json.dumps(outcome, ensure_ascii=False)}

    async def call(self, run: dict, team_ids, binding: dict, arguments: dict) -> dict:
        if binding.get("dashboard"):
            try:
                outcome = await self.dashboards.publish(run, team_ids, arguments)
            except DomainError as error:
                return {"error": error.code}
            return {"response": json.dumps(outcome, ensure_ascii=False, default=str)[:TOOL_RESULT_CHARS]}
        meeting_action = binding.get("meeting_action")
        if meeting_action and self.meetings is not None:
            try:
                outcome = await self.meetings.call(meeting_action, run["requested_by"], team_ids, arguments)
            except DomainError as error:
                return {"error": error.code}
            image_data_url = outcome.pop("image_data_url", None) if isinstance(outcome, dict) else None
            text = json.dumps(outcome, ensure_ascii=False, default=str)
            result = {"response": text[:TOOL_RESULT_CHARS], "truncated": len(text) > TOOL_RESULT_CHARS}
            if image_data_url:
                result["image_data_url"] = image_data_url
                frame = outcome.get("frame") or {}
                result["image_label"] = (
                    f"Meeting #{outcome.get('meeting_id')} frame at {frame.get('timestamp', '00:00')}"
                )
            return result
        security_action = binding.get("security_action")
        if security_action and self.security is not None:
            try:
                outcome = await self.security.call(security_action, run["requested_by"], team_ids, arguments)
            except DomainError as error:
                return {"error": error.code}
            text = json.dumps(outcome, ensure_ascii=False, default=str)
            return {"response": text[:TOOL_RESULT_CHARS], "truncated": len(text) > TOOL_RESULT_CHARS}
        target = binding.get("gateway_action")
        if target is None:
            return await self.connectors.tool_call(run, team_ids, binding, arguments)
        try:
            if target.get("edges"):
                params = {k: v for k, v in arguments.items() if k != "edges"}
                outcome = await self.gateway.call_edges(
                    person(run["requested_by"], team_ids),
                    target["kind"],
                    target["action"],
                    {"edges": arguments.get("edges") or "todos", "params": params},
                    agent=True,
                )
            else:
                outcome = await self.gateway.call(
                    person(run["requested_by"], team_ids),
                    target["kind"],
                    target["action"],
                    {"source_id": target["source_id"], "params": arguments},
                    agent=True,
                )
        except DomainError as error:
            # Busy tools and refused queries go back to the model as data it can act on.
            return {"error": error.code, "retry_after": getattr(error, "retry_after", None)}
        text = json.dumps(outcome, ensure_ascii=False, default=str)
        return {"response": text[:TOOL_RESULT_CHARS], "truncated": len(text) > TOOL_RESULT_CHARS}
