"""API connectors described by OpenAPI 3: operations, call validation, credential headers (pure).

The gateway makes every call (adapter). Here: what an operation is, how a call is checked against
the spec, how the credential becomes a header and how it is removed from anything echoed back.
"""

from __future__ import annotations

import base64
import functools
import ipaddress
import json
import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from kubbiai.platform.shared.domain.errors import Invalid

SPEC_BYTES = 1_000_000
RESPONSE_BYTES = 65_536
TOOL_RESULT_CHARS = 8_000
BODY_BYTES = 65_536
CALL_SECONDS = 30
MAX_OPERATIONS = 300
READ_METHODS = ("GET", "HEAD")
METHODS = ("get", "head", "post", "put", "patch", "delete")
LOOPBACK = ("127.0.0.1", "localhost", "::1")
# A DNS name: dot-separated labels of letters, digits and inner hyphens.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOSTNAME = re.compile(rf"(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*")
REDACTED = "[credencial removida]"
_SPEC_PATH = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/{}-]*$")
_OPERATION_ID = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")


class ConnectorError(Invalid):
    """A spec, base URL or call that does not hold; answered as 422 with its code."""


@dataclass(frozen=True)
class Parameter:
    name: str
    location: str
    required: bool
    type: str
    enum: tuple | None
    description: str

    def public(self) -> dict:
        return {
            "name": self.name,
            "in": self.location,
            "required": self.required,
            "type": self.type,
            **({"enum": list(self.enum)} if self.enum else {}),
            **({"description": self.description} if self.description else {}),
        }


@dataclass(frozen=True)
class Operation:
    operation_id: str
    method: str
    path: str
    summary: str
    parameters: tuple[Parameter, ...]
    body: str  # none, optional or required

    @property
    def read_only(self) -> bool:
        return self.method in READ_METHODS

    def public(self) -> dict:
        return {
            "operation_id": self.operation_id,
            "method": self.method,
            "path": self.path,
            "summary": self.summary,
            "parameters": [p.public() for p in self.parameters],
            "body": self.body,
            "read_only": self.read_only,
        }


def _load(text: str):
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        import yaml
    except ImportError:  # pragma: no cover - PyYAML is a runtime dependency
        raise ConnectorError("yaml_unavailable") from None

    class NoAliases(yaml.SafeLoader):
        # Aliases let a small document expand into a huge one; OpenAPI specs do not need them.
        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent):
                raise yaml.YAMLError("aliases_not_allowed")
            return super().compose_node(parent, index)

    try:
        return yaml.load(text, Loader=NoAliases)  # nosec B506 - SafeLoader subclass without aliases
    except yaml.YAMLError:
        raise ConnectorError("invalid_spec") from None


def _resolve(document: dict, item):
    if isinstance(item, dict) and "$ref" in item:
        reference = item["$ref"]
        if not isinstance(reference, str) or not reference.startswith("#/components/parameters/"):
            raise ConnectorError("unsupported_reference")
        found = document.get("components", {}).get("parameters", {}).get(reference.rsplit("/", 1)[1])
        if not isinstance(found, dict):
            raise ConnectorError("unresolved_reference")
        return found
    if not isinstance(item, dict):
        raise ConnectorError("invalid_parameter")
    return item


def _parameters(document, *groups) -> tuple[Parameter, ...]:
    merged: dict[tuple[str, str], Parameter] = {}
    for group in groups:
        if group is None:
            continue
        if not isinstance(group, list):
            raise ConnectorError("invalid_parameters")
        for raw in group:
            item = _resolve(document, raw)
            name, location = item.get("name"), item.get("in")
            if (
                not isinstance(name, str)
                or not 1 <= len(name) <= 96
                or location not in ("path", "query", "header", "cookie")
            ):
                raise ConnectorError("invalid_parameter")
            schema = item.get("schema") if isinstance(item.get("schema"), dict) else {}
            kind = (
                schema.get("type")
                if schema.get("type") in ("string", "integer", "number", "boolean", "array")
                else "string"
            )
            enum = tuple(schema["enum"]) if isinstance(schema.get("enum"), list) else None
            description = item.get("description") if isinstance(item.get("description"), str) else ""
            merged[(location, name)] = Parameter(
                name,
                location,
                bool(item.get("required")) or location == "path",
                kind,
                enum,
                description[:300],
            )
    # Header and cookie parameters belong to the gateway (credential, session), never to the caller.
    return tuple(p for p in merged.values() if p.location in ("path", "query"))


@functools.lru_cache(maxsize=64)
def operations(spec: str) -> tuple[Operation, ...]:
    """Parsed once per distinct spec text; the cache key is the content, so edits invalidate it."""
    if len(spec.encode()) > SPEC_BYTES:
        raise ConnectorError("spec_too_large")
    document = _load(spec)
    if not isinstance(document, dict) or not str(document.get("openapi", "")).startswith("3."):
        raise ConnectorError("openapi_3_required")
    paths = document.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise ConnectorError("spec_without_paths")
    result, seen = [], set()
    for path, item in paths.items():
        if (
            not isinstance(path, str)
            or not _SPEC_PATH.fullmatch(path)
            or ".." in path
            or not isinstance(item, dict)
        ):
            raise ConnectorError("invalid_path")
        for method in METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            if not isinstance(operation, dict):
                raise ConnectorError("invalid_operation")
            identifier = operation.get("operationId")
            if not isinstance(identifier, str) or not _OPERATION_ID.fullmatch(identifier):
                identifier = (method + "_" + re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_"))[:96]
            if identifier in seen:
                raise ConnectorError("duplicate_operation_id")
            seen.add(identifier)
            parameters = _parameters(document, item.get("parameters"), operation.get("parameters"))
            placeholders = set(re.findall(r"{([^{}]+)}", path))
            if placeholders != {p.name for p in parameters if p.location == "path"}:
                raise ConnectorError("path_parameters_mismatch")
            request_body = operation.get("requestBody")
            body = "none"
            if isinstance(request_body, dict):
                body = "required" if request_body.get("required") else "optional"
            summary = operation.get("summary") or operation.get("description") or ""
            result.append(
                Operation(
                    identifier,
                    method.upper(),
                    path,
                    summary[:300] if isinstance(summary, str) else "",
                    parameters,
                    body,
                )
            )
            if len(result) > MAX_OPERATIONS:
                raise ConnectorError("too_many_operations")
    return tuple(result)


def find(spec: str, operation_id: str) -> Operation:
    found = next((o for o in operations(spec) if o.operation_id == operation_id), None)
    if found is None:
        raise ConnectorError("unknown_operation")
    return found


def check_base_url(value: str, demo: bool) -> str:
    url = urlsplit(value)
    try:
        url.port  # noqa: B018 - raises on a port that is not a number in range
    except ValueError:
        raise ConnectorError("invalid_base_url") from None
    if (
        not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        # "https://http://host/..." parses as host "http" with an empty port and "//" in the path.
        or url.netloc.endswith(":")
        or "//" in url.path
    ):
        raise ConnectorError("invalid_base_url")
    try:
        literal = ipaddress.ip_address(url.hostname)
    except ValueError:
        literal = None
    if literal is None and not HOSTNAME.fullmatch(url.hostname):
        raise ConnectorError("invalid_base_url")
    loopback = url.hostname in LOOPBACK or (literal is not None and literal.is_loopback)
    if url.scheme == "http" and demo and loopback:
        return value.rstrip("/")
    if url.scheme != "https":
        raise ConnectorError("https_required")
    # Literal internal addresses (metadata service, the gateway itself) are not API endpoints.
    if not demo and (
        loopback
        or (literal is not None and (literal.is_link_local or literal.is_unspecified or literal.is_multicast))
    ):
        raise ConnectorError("blocked_address")
    return value.rstrip("/")


def _value(parameter: Parameter, value) -> str:
    if isinstance(value, bool):
        text = "true" if value else "false"
        valid = parameter.type in ("boolean", "string")
    elif isinstance(value, int | float):
        text = str(value)
        valid = parameter.type in ("integer", "number", "string") and not (
            parameter.type == "integer" and isinstance(value, float)
        )
    else:
        text = str(value)
        valid = (
            parameter.type == "string"
            or (parameter.type == "integer" and re.fullmatch(r"-?\d{1,18}", text) is not None)
            or (parameter.type == "number" and re.fullmatch(r"-?\d{1,18}(\.\d{1,18})?", text) is not None)
        )
    if not valid or len(text) > 512 or re.search(r"[\x00-\x1f\x7f]", text):
        raise ConnectorError("invalid_parameter_value:" + parameter.name)
    if parameter.enum and value not in parameter.enum and text not in parameter.enum:
        raise ConnectorError("value_not_in_enum:" + parameter.name)
    return text


@dataclass(frozen=True)
class Prepared:
    operation: Operation
    path: str
    query: tuple[tuple[str, str], ...]
    body: object

    def record(self) -> dict:
        """What is stored and shown: no headers, so no credential."""
        return {
            "path": self.path,
            "query": [list(q) for q in self.query],
            **({"body": self.body} if self.body is not None else {}),
        }


def prepare(operation: Operation, path_params: dict, query: dict, body) -> Prepared:
    declared = {(p.location, p.name): p for p in operation.parameters}
    path = operation.path
    for name in path_params:
        if ("path", name) not in declared:
            raise ConnectorError("unknown_path_parameter:" + name)
    for parameter in operation.parameters:
        if parameter.location != "path":
            continue
        if parameter.name not in path_params:
            raise ConnectorError("missing_path_parameter:" + parameter.name)
        text = _value(parameter, path_params[parameter.name])
        if text in ("", ".", ".."):
            raise ConnectorError("invalid_parameter_value:" + parameter.name)
        path = path.replace("{" + parameter.name + "}", quote(text, safe=""))
    pairs = []
    for name, value in query.items():
        parameter = declared.get(("query", name))
        if parameter is None:
            raise ConnectorError("unknown_query_parameter:" + name)
        values = value if isinstance(value, list) else [value]
        if len(values) > 50:
            raise ConnectorError("too_many_values:" + name)
        pairs.extend((name, _value(parameter, v)) for v in values)
    missing = [
        p.name for p in operation.parameters if p.location == "query" and p.required and p.name not in query
    ]
    if missing:
        raise ConnectorError("missing_query_parameter:" + missing[0])
    if body is not None and operation.body == "none":
        raise ConnectorError("body_not_allowed")
    if body is None and operation.body == "required":
        raise ConnectorError("body_required")
    if body is not None and len(json.dumps(body).encode()) > BODY_BYTES:
        raise ConnectorError("body_too_large")
    return Prepared(operation, path, tuple(pairs), body)


def auth_headers(connector: dict, secret: str) -> dict[str, str]:
    if connector["auth_scheme"] == "none":
        return {}
    if connector["auth_scheme"] == "bearer":
        return {"Authorization": "Bearer " + secret}
    if connector["auth_scheme"] == "basic":
        return {"Authorization": "Basic " + base64.b64encode(secret.encode()).decode()}
    return {connector["auth_header"]: secret}


def redact(text: str, secret: str) -> str:
    if not secret:
        return text
    for form in (secret, base64.b64encode(secret.encode()).decode(), quote(secret, safe="")):
        if len(form) >= 4:
            text = text.replace(form, REDACTED)
    return text


def tool_name(connector_id: int, operation: Operation) -> str:
    return ("c" + str(connector_id) + "__" + re.sub(r"[^A-Za-z0-9_-]", "_", operation.operation_id))[:64]


def tool_definition(connector: dict, operation: Operation) -> dict:
    properties, required = {}, []
    for p in operation.parameters:
        schema = {"type": p.type if p.type != "array" else "string"}
        if p.enum:
            schema["enum"] = list(p.enum)
        if p.description:
            schema["description"] = p.description
        properties[p.name] = schema
        if p.required:
            required.append(p.name)
    if operation.body != "none":
        properties["body"] = {"type": "object", "description": "JSON request body."}
        if operation.body == "required":
            required.append("body")
    description = connector["name"] + ": " + (operation.summary or operation.operation_id)
    if not operation.read_only:
        description += " Write action: requires explicit human approval before executing."
    return {
        "type": "function",
        "function": {
            "name": tool_name(connector["id"], operation),
            "description": description[:300],
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }
