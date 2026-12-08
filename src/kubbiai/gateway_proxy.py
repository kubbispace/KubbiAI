"""The public workspace exposes the conversation API, not server administration."""

import asyncio
import json
import re
import time
from urllib.parse import parse_qsl, urlencode

import anyio
from fastapi import HTTPException

SESSION = r"/api/session/[A-Za-z0-9_-]{1,160}"
READ = re.compile(
    r"^(/api/(info|event|location|project|agent|model|provider|mcp|skill|command|permission|question|config)"
    r"(/[A-Za-z0-9_.-]+)?|/api/session|/api/session/active|"
    + SESSION
    + r"(/(context|diff|inbox|form|message|permission)(/[A-Za-z0-9_-]+)?)?|"
    r"/api/experimental/session/[A-Za-z0-9_-]+/log|/api/experimental/migration/v1)$"
)
WRITE = re.compile(
    r"^(" + SESSION + r"/(prompt|interrupt|compact|generate|view|fork|model|agent)|/api/session)$"
)


def prepare_request(method, path, query, body, workspace):
    if "\\" in path or ".." in path or "%" in path or "//" in path:
        raise HTTPException(403, "route_not_available")
    if not path.startswith("/api/"):
        if method not in ("GET", "HEAD") or path.startswith(("/auth", "/kubbi")):
            raise HTTPException(403, "route_not_available")
        return b"", query
    if method in ("GET", "HEAD"):
        if not READ.fullmatch(path):
            raise HTTPException(403, "route_not_available")
    elif method == "DELETE" and re.fullmatch(SESSION, path):
        pass
    elif method == "PATCH" and re.fullmatch(SESSION, path):
        data = json.loads(body)
        if any(k not in ("title", "time") for k in data):
            raise HTTPException(403, "session_change_not_available")
        if "time" in data and any(k != "archived" for k in data["time"]):
            raise HTTPException(403, "session_change_not_available")
    elif method == "POST" and WRITE.fullmatch(path):
        data = json.loads(body or b"{}")
        provider, model = workspace.model.split("/", 1)
        approved_model = {"providerID": provider, "id": model}
        if path == "/api/session":
            data = {
                "agent": "kubbi",
                "model": approved_model,
                "location": {"directory": workspace.directory},
                **({"id": data["id"]} if "id" in data else {}),
            }
        elif path.endswith("/model"):
            if data != {"model": approved_model}:
                raise HTTPException(403, "model_not_available")
        elif path.endswith("/agent"):
            if data != {"agent": "kubbi"}:
                raise HTTPException(403, "agent_not_available")
        elif path.endswith("/prompt"):
            if set(data) - {"id", "text", "files", "agents", "skills", "metadata", "delivery", "resume"}:
                raise HTTPException(403, "prompt_option_not_available")
            if (
                any(data.get(k) for k in ("files", "agents", "skills"))
                or not isinstance(data.get("text"), str)
                or len(data["text"]) > 8000
            ):
                raise HTTPException(422, "text_prompt_required")
            data.pop("metadata", None)
        elif path.endswith("/fork"):
            if set(data) - {"messageID", "boundary", "title"}:
                raise HTTPException(403, "fork_option_not_available")
        elif data:
            # View metadata is harmless; other administrative overrides are not forwarded.
            if not path.endswith("/view"):
                raise HTTPException(403, "operation_option_not_available")
        body = json.dumps(data).encode()
    else:
        raise HTTPException(403, "route_not_available")
    params = dict(parse_qsl(query, keep_blank_values=True))
    for key in list(params):
        if key.startswith("location"):
            del params[key]
    params.pop("workspace", None)
    params.pop("workspaceID", None)
    params["directory"] = workspace.directory
    params["location[directory]"] = workspace.directory
    return body, urlencode(params)


def public_json(value):
    if isinstance(value, list):
        return [public_json(v) for v in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, child in value.items():
        normalized = key.lower().replace("_", "").replace("-", "")
        if normalized in ("headers", "settings", "environment", "credentials"):
            result[key] = {}
        elif normalized in (
            "apikey",
            "password",
            "authorization",
            "clientsecret",
            "accesstoken",
            "refreshtoken",
            "idtoken",
            "cookie",
            "setcookie",
            "token",
        ):
            continue
        else:
            result[key] = public_json(child)
    return result


async def stream_upstream(response, authorize):
    pending = None
    sse = response.headers.get("content-type", "").startswith("text/event-stream")
    buffer = b""
    checked_at = float("-inf")

    async def revalidate():
        nonlocal checked_at
        if time.monotonic() - checked_at >= 0.25:
            await asyncio.to_thread(authorize)
            checked_at = time.monotonic()

    try:
        iterator = response.aiter_bytes().__aiter__()
        while True:
            await revalidate()
            if pending is None:
                pending = asyncio.create_task(anext(iterator))
            done, _ = await asyncio.wait([pending], timeout=1)
            if not done:
                continue
            try:
                chunk = pending.result()
            except StopAsyncIteration:
                return
            pending = None
            await revalidate()
            if not sse:
                yield chunk
                continue
            buffer += chunk
            if len(buffer) > 2_000_000:
                return
            # Upstream SSE JSON carries inventory events as well as model output. In particular,
            # provider inventories must not expose model keys via a second, streaming path.
            while b"\n\n" in buffer:
                frame, buffer = buffer.split(b"\n\n", 1)
                lines = frame.decode().splitlines()
                data = [line[5:].lstrip() for line in lines if line.startswith("data:")]
                if data:
                    clean = public_json(json.loads("\n".join(data)))
                    lines = [line for line in lines if not line.startswith("data:")]
                    lines.append("data: " + json.dumps(clean, ensure_ascii=False))
                yield ("\n".join(lines) + "\n\n").encode()
    except Exception:
        # Headers may already be sent; terminate without exposing upstream/auth details.
        return
    finally:
        # Starlette cancels the response task when its client disconnects. Shield
        # cleanup so a cancelled SSE cannot retain a slot in the upstream pool.
        with anyio.CancelScope(shield=True):
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await response.aclose()
