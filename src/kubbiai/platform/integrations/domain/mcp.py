"""Remote MCP (Model Context Protocol) servers over Streamable HTTP: tool discovery, safe read/write
classification, argument validation, and JSON/SSE JSON-RPC 2.0 response parsing (pure).

Security model:
- Only remote Streamable HTTP MCP servers are supported (never local stdio execution on the gateway).
- A discovered MCP tool is treated as read-only ONLY when its annotations explicitly declare
  `readOnlyHint: true` and do NOT set `destructiveHint: true`. All other tools default to writes
  and therefore require explicit human approval before executing.
"""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass

from kubbiai.platform.integrations.domain.openapi import (
    BODY_BYTES,
    SPEC_BYTES,
    ConnectorError,
    Parameter,
    tool_name,
)
from kubbiai.platform.shared.domain.time import iso

MCP_SPEC_MARKER = "kubbiai_mcp"
MCP_SPEC_VERSION = "1"
MCP_PROTOCOL_VERSION = "2025-03-26"
MAX_MCP_TOOLS = 200
MAX_MCP_PAGES = 10
MCP_DISCOVERY_BYTES = 262_144
MCP_METHOD_READ = "READ"
MCP_METHOD_WRITE = "WRITE"

_TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
_ALLOWED_SCHEMA_TYPES = ("string", "integer", "number", "boolean", "array", "object")
_ANNOTATION_KEYS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


def _clean_text(value, *, max_len: int) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", value).strip()
    return cleaned[:max_len]


def classify_read_only(raw_tool: dict) -> bool:
    """Safe-by-default: only explicitly readOnlyHint=True and non-destructive tools run without approval."""
    annotations = raw_tool.get("annotations")
    if not isinstance(annotations, dict):
        return False
    return annotations.get("readOnlyHint") is True and annotations.get("destructiveHint") is not True


def _sanitize_schema(raw) -> dict:
    if not isinstance(raw, dict):
        return {"type": "object", "properties": {}, "required": []}
    raw_props = raw.get("properties")
    properties: dict[str, dict] = {}
    if isinstance(raw_props, dict):
        for name, prop in list(raw_props.items())[:100]:
            if not isinstance(name, str) or not 1 <= len(name) <= 96 or not isinstance(prop, dict):
                continue
            item: dict = {}
            prop_type = prop.get("type")
            if isinstance(prop_type, str) and prop_type in _ALLOWED_SCHEMA_TYPES:
                item["type"] = prop_type
            else:
                item["type"] = "string"
            if isinstance(prop.get("enum"), list) and len(prop["enum"]) <= 100:
                scalars = [v for v in prop["enum"] if isinstance(v, str | int | float | bool)]
                if scalars:
                    item["enum"] = scalars
            desc = _clean_text(prop.get("description"), max_len=300)
            if desc:
                item["description"] = desc
            if item["type"] == "array" and isinstance(prop.get("items"), dict):
                item_type = prop["items"].get("type")
                if isinstance(item_type, str) and item_type in _ALLOWED_SCHEMA_TYPES:
                    item["items"] = {"type": item_type}
            properties[name] = item
    raw_required = raw.get("required")
    required = (
        [r for r in raw_required if isinstance(r, str) and r in properties]
        if isinstance(raw_required, list)
        else []
    )
    schema: dict = {"type": "object", "properties": properties, "required": required}
    if isinstance(raw.get("additionalProperties"), bool):
        schema["additionalProperties"] = raw["additionalProperties"]
    return schema


def _sanitize_annotations(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k in _ANNOTATION_KEYS if isinstance(raw.get(k), bool)}


def _sanitize_server_info(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = _clean_text(raw.get("name"), max_len=120)
    version = _clean_text(raw.get("version"), max_len=64)
    if not name and not version:
        return None
    return {
        **({"name": name} if name else {}),
        **({"version": version} if version else {}),
    }


def _parameters_from_schema(schema: dict) -> tuple[Parameter, ...]:
    required = set(schema.get("required") or [])
    result = []
    for name, prop in (schema.get("properties") or {}).items():
        if not isinstance(prop, dict):
            continue
        p_type = prop.get("type") if prop.get("type") in _ALLOWED_SCHEMA_TYPES else "string"
        enum = tuple(prop["enum"]) if isinstance(prop.get("enum"), list) else None
        result.append(
            Parameter(
                name=name,
                location="body",
                required=name in required,
                type=p_type,
                enum=enum,
                description=prop.get("description", "")[:300],
            )
        )
    return tuple(result)


@dataclass(frozen=True)
class McpTool:
    operation_id: str
    summary: str
    read_only: bool
    input_schema: dict
    annotations: dict
    parameters: tuple[Parameter, ...]

    @property
    def method(self) -> str:
        return MCP_METHOD_READ if self.read_only else MCP_METHOD_WRITE

    @property
    def path(self) -> str:
        return "mcp://" + self.operation_id

    @property
    def body(self) -> str:
        return "required" if self.input_schema.get("required") else "optional"

    def public(self) -> dict:
        return {
            "operation_id": self.operation_id,
            "method": self.method,
            "path": self.path,
            "summary": self.summary,
            "parameters": [p.public() for p in self.parameters],
            "body": self.body,
            "read_only": self.read_only,
            "input_schema": self.input_schema,
            **({"annotations": self.annotations} if self.annotations else {}),
        }


def is_mcp_spec(spec: str) -> bool:
    if not isinstance(spec, str):
        return False
    stripped = spec.lstrip()
    if not stripped.startswith("{") or MCP_SPEC_MARKER not in stripped[:200]:
        return False
    try:
        doc = json.loads(spec)
    except ValueError:
        return False
    return isinstance(doc, dict) and doc.get(MCP_SPEC_MARKER) == MCP_SPEC_VERSION


def empty_mcp_spec() -> str:
    return json.dumps(
        {
            MCP_SPEC_MARKER: MCP_SPEC_VERSION,
            "protocol_version": MCP_PROTOCOL_VERSION,
            "server_info": None,
            "synced_at": None,
            "tools": [],
        },
        ensure_ascii=False,
    )


def encode_mcp_spec(
    raw_tools: list[dict],
    *,
    server_info: dict | None = None,
    protocol_version: str = MCP_PROTOCOL_VERSION,
    synced_at: float | None = None,
) -> str:
    if not isinstance(raw_tools, list):
        raise ConnectorError("mcp_invalid_tools")
    if len(raw_tools) > MAX_MCP_TOOLS:
        raise ConnectorError("too_many_operations")
    sanitized, seen = [], set()
    for raw in raw_tools:
        if not isinstance(raw, dict):
            raise ConnectorError("mcp_invalid_tools")
        name = raw.get("name")
        if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
            raise ConnectorError("invalid_operation")
        if name in seen:
            raise ConnectorError("duplicate_operation_id")
        seen.add(name)
        annotations = _sanitize_annotations(raw.get("annotations"))
        schema = _sanitize_schema(raw.get("inputSchema") or raw.get("input_schema"))
        sanitized.append(
            {
                "name": name,
                "description": _clean_text(raw.get("description") or raw.get("title"), max_len=300),
                "inputSchema": schema,
                "read_only": classify_read_only({"annotations": annotations}),
                **({"annotations": annotations} if annotations else {}),
            }
        )
    document = {
        MCP_SPEC_MARKER: MCP_SPEC_VERSION,
        "protocol_version": _clean_text(protocol_version, max_len=32) or MCP_PROTOCOL_VERSION,
        "server_info": _sanitize_server_info(server_info),
        "synced_at": synced_at if isinstance(synced_at, int | float) else None,
        "tools": sanitized,
    }
    encoded = json.dumps(document, ensure_ascii=False)
    if len(encoded.encode()) > SPEC_BYTES:
        raise ConnectorError("spec_too_large")
    return encoded


def mcp_metadata(spec: str) -> dict:
    if not is_mcp_spec(spec):
        return {}
    doc = json.loads(spec)
    return {
        "protocol_version": doc.get("protocol_version") or MCP_PROTOCOL_VERSION,
        "server_info": doc.get("server_info"),
        "synced_at": iso(doc.get("synced_at")),
    }


@functools.lru_cache(maxsize=64)
def mcp_tools(spec: str) -> tuple[McpTool, ...]:
    if len(spec.encode()) > SPEC_BYTES:
        raise ConnectorError("spec_too_large")
    try:
        doc = json.loads(spec)
    except ValueError:
        raise ConnectorError("invalid_spec") from None
    if not isinstance(doc, dict) or doc.get(MCP_SPEC_MARKER) != MCP_SPEC_VERSION:
        raise ConnectorError("invalid_spec")
    raw_tools = doc.get("tools")
    if not isinstance(raw_tools, list):
        raise ConnectorError("invalid_spec")
    if len(raw_tools) > MAX_MCP_TOOLS:
        raise ConnectorError("too_many_operations")
    result, seen = [], set()
    for raw in raw_tools:
        if not isinstance(raw, dict):
            raise ConnectorError("invalid_operation")
        name = raw.get("name")
        if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
            raise ConnectorError("invalid_operation")
        if name in seen:
            raise ConnectorError("duplicate_operation_id")
        seen.add(name)
        annotations = _sanitize_annotations(raw.get("annotations"))
        schema = _sanitize_schema(raw.get("inputSchema") or raw.get("input_schema"))
        read_only = classify_read_only({"annotations": annotations})
        result.append(
            McpTool(
                operation_id=name,
                summary=_clean_text(raw.get("description"), max_len=300),
                read_only=read_only,
                input_schema=schema,
                annotations=annotations,
                parameters=_parameters_from_schema(schema),
            )
        )
    return tuple(result)


def find_mcp_tool(spec: str, operation_id: str) -> McpTool:
    found = next((t for t in mcp_tools(spec) if t.operation_id == operation_id), None)
    if found is None:
        raise ConnectorError("unknown_operation")
    return found


def _check_value(name: str, prop: dict, value):
    expected = prop.get("type")
    if expected == "string":
        if not isinstance(value, str) or "\x00" in value:
            raise ConnectorError("invalid_parameter_value:" + name)
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConnectorError("invalid_parameter_value:" + name)
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ConnectorError("invalid_parameter_value:" + name)
    elif expected == "boolean":
        if not isinstance(value, bool):
            raise ConnectorError("invalid_parameter_value:" + name)
    elif expected == "array":
        if not isinstance(value, list):
            raise ConnectorError("invalid_parameter_value:" + name)
    elif expected == "object":
        if not isinstance(value, dict):
            raise ConnectorError("invalid_parameter_value:" + name)
    enum = prop.get("enum")
    if isinstance(enum, list) and enum and value not in enum:
        raise ConnectorError("value_not_in_enum:" + name)


def validate_mcp_arguments(tool: McpTool, arguments) -> dict:
    if arguments is None:
        checked: dict = {}
    elif isinstance(arguments, dict):
        checked = dict(arguments)
    else:
        raise ConnectorError("invalid_mcp_arguments")
    if len(json.dumps(checked, ensure_ascii=False).encode()) > BODY_BYTES:
        raise ConnectorError("body_too_large")
    properties = tool.input_schema.get("properties") or {}
    required = tool.input_schema.get("required") or []
    for key in required:
        if key not in checked or checked[key] is None:
            raise ConnectorError("missing_argument:" + key)
    if tool.input_schema.get("additionalProperties") is False:
        for key in checked:
            if key not in properties:
                raise ConnectorError("unknown_argument:" + key)
    for key, value in checked.items():
        if value is None:
            continue
        prop = properties.get(key)
        if isinstance(prop, dict):
            _check_value(key, prop, value)
    return checked


def mcp_tool_definition(connector: dict, tool: McpTool) -> dict:
    description = f"{connector['name']} (MCP): {tool.summary or tool.operation_id}"
    if not tool.read_only:
        description += " Write action: requires explicit human approval before executing."
    return {
        "type": "function",
        "function": {
            "name": tool_name(connector["id"], tool),
            "description": description[:300],
            "parameters": tool.input_schema,
        },
    }


def _extract_sse_messages(body: str) -> list[dict]:
    messages: list[dict] = []
    data_lines: list[str] = []

    def flush():
        if not data_lines:
            return
        raw = "\n".join(data_lines).strip()
        data_lines.clear()
        if not raw:
            return
        try:
            parsed = json.loads(raw)
        except ValueError:
            return
        if isinstance(parsed, dict):
            messages.append(parsed)
        elif isinstance(parsed, list):
            messages.extend(item for item in parsed if isinstance(item, dict))

    for line in body.splitlines():
        if not line.strip():
            flush()
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    flush()
    return messages


def parse_mcp_response(content_type: str, body: str, *, expected_id: int | str | None = None) -> dict:
    """Parses a Streamable HTTP MCP response (`application/json` or `text/event-stream`)."""
    ctype = (content_type or "").lower()
    messages: list[dict] = []
    if "text/event-stream" in ctype:
        messages = _extract_sse_messages(body)
    else:
        try:
            parsed = json.loads(body)
        except ValueError:
            if "data:" in body:
                messages = _extract_sse_messages(body)
            else:
                raise ConnectorError("mcp_invalid_response") from None
        else:
            if isinstance(parsed, dict):
                messages = [parsed]
            elif isinstance(parsed, list):
                messages = [item for item in parsed if isinstance(item, dict)]
    candidates = [m for m in messages if "result" in m or "error" in m]
    if expected_id is not None:
        for message in candidates:
            if message.get("id") == expected_id:
                return message
    if candidates:
        return candidates[-1]
    raise ConnectorError("mcp_invalid_response")


def format_mcp_result(payload: dict) -> tuple[str, bool]:
    """Formats a JSON-RPC 2.0 `tools/call` response into `(text, succeeded)`."""
    if "error" in payload and payload["error"] is not None:
        return json.dumps({"error": payload["error"]}, ensure_ascii=False), False
    result = payload.get("result")
    if not isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False), True
    ok = not bool(result.get("isError"))
    if "structuredContent" in result and result["structuredContent"] is not None:
        return json.dumps(result["structuredContent"], ensure_ascii=False), ok
    content = result.get("content")
    if isinstance(content, list) and content:
        if all(
            isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
            for block in content
        ):
            return "\n".join(block["text"] for block in content), ok
        return json.dumps(content, ensure_ascii=False), ok
    return json.dumps(result, ensure_ascii=False), ok
