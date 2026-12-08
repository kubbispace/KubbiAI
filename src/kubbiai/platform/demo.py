"""Demo-only: a fake Cloudflare WAF IP Access Rules API served by the gateway, with its OpenAPI spec.

Nothing here is installed outside `mode=demo`, and nothing is registered on the platform until
seeded or configured by an admin. The fake API checks a key derived from the demo gateway's Fernet
key (`demo_api_key`).
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import ipaddress
import json
import secrets
from pathlib import Path

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse

DEMO_API_PATH = "/kubbi/platform/demo-api"
DEMO_MCP_PATH = "/kubbi/platform/demo-mcp"
DEMO_ADMIN = "demo-analyst"
ANALYSTS = {
    "demo-analyst": "Alice Chen",
    "demo-other": "Bob Silva",
    "demo-po": "Fernanda Lima",
    "demo-secops": "Diego Ferraz",
    "demo-soc": "Rafael Tanaka",
}
IP_RULES = [
    {
        "ip": "203.0.113.10",
        "mode": "block",
        "severity": "high",
        "notes": "SSH brute-force against cluster zone-1",
        "source": "SOC",
        "expires_at": "2026-12-07T00:00:00Z",
    },
    {
        "ip": "198.51.100.23",
        "mode": "challenge",
        "severity": "medium",
        "notes": "Port scan during business hours",
        "source": "SecOps",
        "expires_at": None,
    },
    {
        "ip": "192.0.2.44",
        "mode": "whitelist",
        "severity": "low",
        "notes": "Approved partner egress (synthetic)",
        "source": "AppSec",
        "expires_at": None,
    },
]


def demo_api_key(encryption_key_file: Path) -> str:
    return hmac.new(
        encryption_key_file.read_bytes().strip(), b"kubbiai-platform-demo-api", hashlib.sha256
    ).hexdigest()


def demo_spec(base_url: str) -> str:
    ip_rule = {
        "type": "object",
        "properties": {
            "ip": {"type": "string"},
            "mode": {"type": "string", "enum": ["block", "challenge", "whitelist"]},
            "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
            "notes": {"type": "string"},
            "source": {"type": "string"},
            "expires_at": {"type": "string", "nullable": True},
        },
    }
    ip = {
        "name": "ip",
        "in": "path",
        "required": True,
        "schema": {"type": "string"},
        "description": "IPv4/IPv6 address",
    }
    return json.dumps(
        {
            "openapi": "3.0.3",
            "info": {"title": "Cloudflare WAF OpenAPI (demo)", "version": "4.0.0"},
            "servers": [{"url": base_url}],
            "components": {
                "securitySchemes": {"apiKey": {"type": "apiKey", "in": "header", "name": "X-Api-Key"}},
                "schemas": {"IpAccessRule": ip_rule},
            },
            "security": [{"apiKey": []}],
            "paths": {
                "/v4/zones/demo/firewall/access_rules/rules": {
                    "get": {
                        "operationId": "listIpAccessRules",
                        "summary": "List Cloudflare WAF IP access rules",
                        "parameters": [
                            {
                                "name": "mode",
                                "in": "query",
                                "required": False,
                                "schema": {"type": "string", "enum": ["block", "challenge", "whitelist"]},
                            }
                        ],
                        "responses": {"200": {"description": "IP access rules"}},
                    },
                    "post": {
                        "operationId": "blockIpInCloudflare",
                        "summary": "Block an IP address in Cloudflare WAF",
                        "requestBody": {
                            "required": True,
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["ip", "notes"],
                                        "properties": {
                                            "ip": {"type": "string"},
                                            "notes": {"type": "string"},
                                            "mode": {"type": "string"},
                                            "ttl_hours": {"type": "integer"},
                                        },
                                    }
                                }
                            },
                        },
                        "responses": {"201": {"description": "Rule created"}},
                    },
                },
                "/v4/zones/demo/firewall/access_rules/rules/{ip}": {
                    "parameters": [ip],
                    "get": {
                        "operationId": "getIpAccessRule",
                        "summary": "Inspect a single Cloudflare WAF IP rule",
                        "responses": {
                            "200": {"description": "IP access rule"},
                            "404": {"description": "Not found"},
                        },
                    },
                    "delete": {
                        "operationId": "deleteIpAccessRule",
                        "summary": "Remove a Cloudflare WAF IP access rule",
                        "responses": {"204": {"description": "Removed"}},
                    },
                },
            },
        },
        ensure_ascii=False,
        indent=2,
    )


DEMO_DOCS = """# Cloudflare WAF OpenAPI (demo)

Synthetic Cloudflare WAF IP Access Rules API served by the gateway **only in demo mode**.
Simulates querying and blocking IP addresses via an OpenAPI 3.x connector.

- `GET /v4/zones/demo/firewall/access_rules/rules` and `GET .../{ip}` execute immediately.
- `POST` and `DELETE` stay pending until explicitly approved by a human operator.
- The demo API key is stored in `platform-demo-api-key` inside the demo runtime directory.
"""


def install_demo_api(app, encryption_key_file: Path):
    expected = demo_api_key(encryption_key_file)
    rules = {item["ip"]: copy.deepcopy(item) for item in IP_RULES}

    def authorize(request: Request):
        if not secrets.compare_digest(request.headers.get("x-api-key", ""), expected):
            raise HTTPException(401, "invalid_api_key")

    def address(value: str) -> str:
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            raise HTTPException(422, "invalid_ip") from None

    @app.get(DEMO_API_PATH + "/openapi.json")
    async def spec(request: Request):
        # Public spec (no data): the admin pastes this URL or its content when registering.
        base = str(request.base_url).rstrip("/") + DEMO_API_PATH
        return Response(demo_spec(base), media_type="application/json")

    @app.get(DEMO_API_PATH + "/v4/zones/demo/firewall/access_rules/rules")
    async def list_ip_rules(request: Request, mode: str | None = None):
        authorize(request)
        return {"data": [r for r in rules.values() if mode in (None, r["mode"])]}

    @app.get(DEMO_API_PATH + "/v4/zones/demo/firewall/access_rules/rules/{ip}")
    async def get_ip_rule(ip: str, request: Request):
        authorize(request)
        found = rules.get(address(ip))
        if found is None:
            raise HTTPException(404, "rule_not_found")
        return found

    @app.post(DEMO_API_PATH + "/v4/zones/demo/firewall/access_rules/rules", status_code=201)
    async def block_ip_in_cloudflare(request: Request):
        authorize(request)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("notes"), str):
            raise HTTPException(422, "invalid_body")
        ip = address(str(body.get("ip", "")))
        rules[ip] = {
            "ip": ip,
            "mode": str(body.get("mode") or "block"),
            "severity": "high",
            "notes": body["notes"][:200],
            "source": "KubbiAI Platform",
            "expires_at": None,
        }
        return rules[ip]

    @app.delete(DEMO_API_PATH + "/v4/zones/demo/firewall/access_rules/rules/{ip}")
    async def delete_ip_rule(ip: str, request: Request):
        authorize(request)
        if rules.pop(address(ip), None) is None:
            raise HTTPException(404, "rule_not_found")
        return Response(status_code=204)

    install_demo_mcp(app, encryption_key_file)


DEMO_MCP_DOCS = """# KubbiAI SRE MCP Server (demo)

Synthetic **Remote MCP Server** (Streamable HTTP / JSON-RPC 2.0) served by the gateway **only in demo mode**.
Demonstrates connecting an external MCP server to KubbiAI with governed credentials, tool discovery,
and human-in-the-loop write approvals.

- `lookup_service_health` and `search_incident_runbooks` carry `readOnlyHint: true` and run immediately.
- `trigger_rollback` carries `destructiveHint: true` and waits for explicit human approval.
- Available in **Chat**, **Connectors**, and (read-only tools only) autonomous **Agents**.
"""

_MCP_SERVICES = {
    "gateway": {
        "service": "gateway",
        "status": "healthy",
        "revision": "rev-142",
        "replicas": {"zone-1": "4/4 ready", "zone-2": "4/4 ready"},
        "p95_latency_ms": 38,
        "error_rate_pct": 0.04,
    },
    "workers": {
        "service": "workers",
        "status": "degraded",
        "revision": "rev-87",
        "replicas": {"zone-1": "6/6 ready", "zone-2": "4/6 ready"},
        "p95_latency_ms": 214,
        "error_rate_pct": 1.82,
        "note": "Elevated queue retry rate in zone-2 after rev-87 rollout.",
    },
    "auth-api": {
        "service": "auth-api",
        "status": "healthy",
        "revision": "rev-59",
        "replicas": {"zone-1": "3/3 ready", "zone-2": "3/3 ready"},
        "p95_latency_ms": 29,
        "error_rate_pct": 0.01,
    },
    "billing-api": {
        "service": "billing-api",
        "status": "healthy",
        "revision": "rev-103",
        "replicas": {"zone-1": "3/3 ready", "zone-2": "3/3 ready"},
        "p95_latency_ms": 61,
        "error_rate_pct": 0.08,
    },
}

_MCP_RUNBOOKS = (
    {
        "id": "RB-104",
        "title": "Zone worker queue saturation and rollback",
        "tags": ["workers", "rollback", "zone-2", "latency", "queue", "kubernetes"],
        "summary": (
            "Verify worker pod restarts and p95 latency; roll back to previous revision if error rate > 1%."
        ),
    },
    {
        "id": "RB-209",
        "title": "Cloudflare WAF brute-force containment",
        "tags": ["cloudflare", "waf", "ssh", "brute-force", "ip", "block"],
        "summary": (
            "Correlate SIEM source IPs, verify allowlist, and request a human-approved Cloudflare WAF block."
        ),
    },
    {
        "id": "RB-312",
        "title": "OIDC token rotation and gateway session recovery",
        "tags": ["auth", "oidc", "gateway", "token", "rotation"],
        "summary": (
            "Confirm JWKS cache freshness and rotate Kubernetes worker secrets without stopping active runs."
        ),
    },
)

_MCP_TOOLS = [
    {
        "name": "lookup_service_health",
        "description": "Inspect Kubernetes pod health, error rates, and p95 latency for a platform service.",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "service": {
                    "type": "string",
                    "enum": ["gateway", "workers", "auth-api", "billing-api"],
                    "description": "Target Kubernetes service name.",
                },
                "zone": {
                    "type": "string",
                    "enum": ["zone-1", "zone-2", "all"],
                    "description": "Optional cluster zone filter.",
                },
            },
            "required": ["service"],
        },
    },
    {
        "name": "search_incident_runbooks",
        "description": "Search SRE and security incident runbooks for remediation playbooks.",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Incident keyword, service name, or symptom to search.",
                }
            },
            "required": ["query"],
        },
    },
    {
        "name": "trigger_rollback",
        "description": "Roll back a Kubernetes deployment to the previous verified release revision.",
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False},
        "inputSchema": {
            "type": "object",
            "properties": {
                "service": {
                    "type": "string",
                    "enum": ["gateway", "workers", "auth-api", "billing-api"],
                    "description": "Service deployment to roll back.",
                },
                "reason": {
                    "type": "string",
                    "description": "Incident or change reason for audit trail.",
                },
            },
            "required": ["service"],
        },
    },
]


def install_demo_mcp(app, encryption_key_file: Path):
    """Installs a synthetic Streamable HTTP Remote MCP Server (demo mode only)."""
    expected = demo_api_key(encryption_key_file)
    services = copy.deepcopy(_MCP_SERVICES)
    rollbacks: list[dict] = []

    def authorize(request: Request):
        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not token or not secrets.compare_digest(token, expected):
            raise HTTPException(401, "invalid_mcp_token")

    @app.post(DEMO_MCP_PATH)
    async def demo_mcp_endpoint(request: Request):
        authorize(request)
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                status_code=400,
            )
        if not isinstance(body, dict):
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}},
                status_code=400,
            )
        req_id = body.get("id")
        method = body.get("method")
        params = body.get("params") if isinstance(body.get("params"), dict) else {}

        if method == "initialize":
            session_id = request.headers.get("mcp-session-id") or ("mcp-demo-" + secrets.token_hex(8))
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "kubbiai-sre-mcp", "version": "1.0.0"},
                    },
                },
                headers={"Mcp-Session-Id": session_id},
            )
        if method == "notifications/initialized":
            return Response(status_code=202)
        if method == "tools/list":
            return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": {"tools": _MCP_TOOLS}})
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if name == "lookup_service_health":
                svc = str(args.get("service") or "")
                found = services.get(svc)
                if found is None:
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "isError": True,
                                "content": [{"type": "text", "text": f"Unknown service: {svc}"}],
                            },
                        }
                    )
                zone = str(args.get("zone") or "all")
                data = copy.deepcopy(found)
                if zone in ("zone-1", "zone-2"):
                    data["replicas"] = {zone: found["replicas"][zone]}
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(data, indent=2)}],
                            "structuredContent": data,
                        },
                    }
                )
            if name == "search_incident_runbooks":
                query = str(args.get("query") or "").lower().strip()
                terms = [t for t in query.split() if len(t) >= 2]
                hits = [
                    rb
                    for rb in _MCP_RUNBOOKS
                    if not terms
                    or any(
                        term in rb["title"].lower()
                        or term in rb["summary"].lower()
                        or any(term in tag for tag in rb["tags"])
                        for term in terms
                    )
                ] or list(_MCP_RUNBOOKS[:2])
                payload = {"query": query, "count": len(hits), "runbooks": hits}
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                            "structuredContent": payload,
                        },
                    }
                )
            if name == "trigger_rollback":
                svc = str(args.get("service") or "")
                found = services.get(svc)
                if found is None:
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "isError": True,
                                "content": [{"type": "text", "text": f"Unknown service: {svc}"}],
                            },
                        }
                    )
                reason = str(args.get("reason") or "Approved rollback from KubbiAI")[:200]
                previous = found["revision"]
                found["revision"] = previous + "-prev"
                found["status"] = "healthy"
                found["error_rate_pct"] = 0.03
                found["p95_latency_ms"] = 42
                event = {
                    "service": svc,
                    "rolled_back_from": previous,
                    "active_revision": found["revision"],
                    "status": "rolled_back",
                    "reason": reason,
                }
                rollbacks.append(event)
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(event, indent=2)}],
                            "structuredContent": event,
                        },
                    }
                )
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {name}"},
                }
            )
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        )
