"""Synthetic OIDC provider and deterministic model. Only constructed by --demo."""

import asyncio
import json
import os
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode

import jwt
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, StreamingResponse

from kubbiai.demo import DEMO_ISSUER
from kubbiai.demo_identity_page import ACCOUNTS, account_chooser, avatar, font
from kubbiai.gateway import challenge


def demo_tool_choice(tools: list[dict], asked: str) -> tuple[str, dict] | None:
    """The synthetic model's pick among plain function tools: the one whose name and description
    share most words with the question, among those whose required parameters it can fill."""

    import unicodedata

    common = {"dos", "das", "nos", "nas", "uma", "para", "com", "que", "por", "the", "and", "mais", "esta"}

    def words(text: str) -> set[str]:
        plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
        return {w for w in re.findall(r"[a-z0-9]{3,}", plain) if w not in common}

    wanted = words(asked)
    if wanted & {"python", "codigo", "code", "calcule", "calculate", "rode", "run", "script", "bash"}:
        runner = next((t for t in tools if t.get("name") == "executar_codigo"), None)
        if runner is not None and "bash" in wanted:
            program = 'echo "Data files: $(ls dados | wc -l)"; echo "System: $(uname -s)"; id -u\n'
            return "executar_codigo", {"linguagem": "bash", "codigo": program}
        if runner is not None:
            # A fixed, harmless program: the demo shows the runner, it never runs model-written code.
            program = (
                "import pathlib\n"
                'dados = sorted(pathlib.Path("dados").glob("*.json"))\n'
                'print("Data files:", len(dados))\n'
                'print("2 + 2 =", 2 + 2)\n'
            )
            return "executar_codigo", {"linguagem": "python", "codigo": program}
    best, best_score = None, 0
    for tool in tools:
        schema = tool.get("parameters") or {}
        properties = schema.get("properties") or {}
        arguments, ok = {}, True
        for key in schema.get("required") or []:
            spec = properties.get(key) or {}
            if key in ("consulta", "query", "q"):
                arguments[key] = asked[:200]
            elif key in ("start", "since"):
                arguments[key] = time.time() - 3600
            elif key in ("end", "until"):
                arguments[key] = time.time() - 60
            elif key == "index":
                arguments[key] = "logs-*"
            elif spec.get("enum"):
                arguments[key] = spec["enum"][0]
            else:
                ok = False
                break
        if not ok:
            continue
        score = len(wanted & words(str(tool.get("name", "")) + " " + str(tool.get("description", ""))))
        if score > best_score:
            best, best_score = (str(tool.get("name")), arguments), score
    return best


def create_demo_identity(directory):
    app = FastAPI(docs_url=None, openapi_url=None)
    codes = {}
    app.state.last_tool_names = []
    app.state.active_model_calls = 0
    app.state.peak_model_calls = 0

    @app.get("/_demo/model-status")
    def model_status():
        return {
            "last_tool_names": app.state.last_tool_names,
            "active_model_calls": app.state.active_model_calls,
            "peak_model_calls": app.state.peak_model_calls,
        }

    @app.get("/authorize")
    async def authorize(request: Request):
        fields = dict(request.query_params)
        if fields.get("client_id") != "kubbiai-demo" or fields.get("code_challenge_method") != "S256":
            raise HTTPException(400)
        if fields.get("redirect_uri") not in (
            "http://127.0.0.1:8081/kubbi/callback",
            "http://localhost:8081/kubbi/callback",
        ):
            raise HTTPException(400)
        return account_chooser(fields)

    @app.get("/avatar/{name}.jpg")
    async def demo_avatar(name: str):
        return avatar(name)

    @app.get("/fonts/nunito-{weight}.woff2")
    async def demo_font(weight: str):
        return font(weight)

    accounts_by_subject = {a["subject"]: a for a in ACCOUNTS}

    @app.post("/authorize")
    async def approve(request: Request):
        data = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        if data.get("subject") not in accounts_by_subject:
            raise HTTPException(400)
        if (
            data.get("redirect_uri")
            not in (
                "http://127.0.0.1:8081/kubbi/callback",
                "http://localhost:8081/kubbi/callback",
            )
            or data.get("client_id") != "kubbiai-demo"
        ):
            raise HTTPException(400)
        code = secrets.token_urlsafe(32)
        codes[code] = {**data, "expires_at": time.time() + 60}
        return RedirectResponse(
            data["redirect_uri"] + "?" + urlencode({"code": code, "state": data["state"]}), 302
        )

    @app.post("/token")
    async def token(request: Request):
        data = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        item = codes.pop(data.get("code", ""), None)
        if (
            item is None
            or item["expires_at"] <= time.time()
            or data.get("client_id") != "kubbiai-demo"
            or data.get("redirect_uri") != item["redirect_uri"]
            or challenge(data.get("code_verifier", "")) != item["code_challenge"]
        ):
            raise HTTPException(400, "invalid_grant")
        account = accounts_by_subject.get(item["subject"])
        claims = {
            "sub": item["subject"],
            # Synthetic profile: the platform pre-fills the onboarding with it.
            "name": account["name"] if account else item["subject"],
            "email": account["email"] if account else item["subject"] + "@demo.invalid",
            "iss": DEMO_ISSUER,
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
        }
        key = (directory / "private.pem").read_text()

        def sign(values):
            return jwt.encode(values, key, algorithm="RS256", headers={"kid": "kubbiai-demo"})

        return {
            # OAuth scheme name, not a credential.
            "token_type": "Bearer",  # nosec B105
            "expires_in": 3600,
            "access_token": sign({**claims, "aud": "kubbiai"}),
            "id_token": sign({**claims, "aud": "kubbiai-demo", "nonce": item["nonce"]}),
        }

    @app.get("/v1/models")
    async def models():
        # The synthetic model's own list, for the platform's model catalog (ADR 0006).
        return {"object": "list", "data": [{"id": "kubbiai/demo", "object": "model", "owned_by": "demo"}]}

    @app.post("/v1/chat/completions")
    async def model(request: Request):
        data = await request.json()
        messages = data.get("messages", [])
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
        prior = next((m for m in reversed(messages[last_user + 1 :]) if m.get("role") == "tool"), None)
        tools = [t.get("function", t) for t in data.get("tools", [])]
        app.state.last_tool_names = [t.get("name", t.get("type")) for t in tools]
        query = next((t for t in tools if "query" in t.get("name", "")), None)
        title_request = query is None and any(
            m.get("role") == "system" and "title" in str(m.get("content", "")).lower() for m in messages
        )
        asked = str(messages[last_user].get("content", "")) if last_user >= 0 else ""
        # The platform's Chat (ADR 0015) offers gateway tools, not the runtime's `query`.
        picked = demo_tool_choice(tools, asked) if query is None and not prior else None
        if picked is not None:
            delta = {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_" + secrets.token_hex(8),
                        "type": "function",
                        "function": {"name": picked[0], "arguments": json.dumps(picked[1])},
                    }
                ]
            }
            finish = "tool_calls"
        elif prior and query is None:
            content = str(prior.get("content", ""))
            ran = None
            if "codigo_saida" in content:
                try:
                    ran = json.loads(json.loads(content)["response"])
                except (ValueError, KeyError, TypeError):
                    ran = None
            if ran is not None:
                text = (
                    f"[DEMO] Ran code on {ran.get('onde')} (exit {ran.get('codigo_saida')}):\n\n"
                    f"```\n{str(ran.get('saida', '')).strip()}\n```"
                )
            elif "pending_approval" in content:
                text = "[DEMO] Submitted the change request. It is awaiting human approval before executing."
            elif '"error"' in content:
                text = "[DEMO] The tool rejected the query. Check the parameters and try again."
            else:
                text = (
                    f"[DEMO] Queried the tool and received {len(content)} bytes of synthetic data. "
                    "This demo output is not a production diagnosis."
                )
            delta = {"content": text}
            finish = "stop"
        elif prior or query is None:
            text = "[DEMO] "
            if prior:
                import re

                found = re.search(r"[0-9a-f]{8}-[0-9a-f-]{27,}", str(prior.get("content", "")))
                if found:
                    text += "Synthetic evidence queried. Job: " + found[0] + ". "
                else:
                    text += "The query did not return a valid job ID. "
            else:
                text += "No query tool is available in this call. "
            text += "This demo output is not a production diagnosis."
            if title_request:
                text = "Demo investigation"
            delta = {"content": text}
            finish = "stop"
        else:
            allowed = query.get("parameters", {}).get("properties", {}).get("tool", {}).get("enum", [])
            selected = (
                "elk.logs"
                if "elk.logs" in allowed
                else "inventory.host"
                if "inventory.host" in allowed
                else allowed[0]
                if allowed
                else "inventory.host"
            )
            delta = {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_" + secrets.token_hex(8),
                        "type": "function",
                        "function": {
                            "name": query["name"],
                            "arguments": json.dumps({"tool": selected}),
                        },
                    }
                ]
            }
            finish = "tool_calls"

        async def chunks():
            def chunk(value, stop=None):
                return (
                    "data: "
                    + json.dumps(
                        {
                            "id": "chatcmpl-demo",
                            "object": "chat.completion.chunk",
                            "created": int(time.time()),
                            "model": "demo",
                            "choices": [{"index": 0, "delta": value, "finish_reason": stop}],
                        }
                    )
                    + "\n\n"
                )

            yield chunk({"role": "assistant"})
            if "content" in delta:
                for part in delta["content"].split(" "):
                    yield chunk({"content": part + " "})
                    await asyncio.sleep(0.015)
            else:
                yield chunk(delta)
            yield chunk({}, finish)
            yield "data: [DONE]\n\n"

        async def stream():
            app.state.active_model_calls += 1
            app.state.peak_model_calls = max(app.state.peak_model_calls, app.state.active_model_calls)
            try:
                await asyncio.sleep(min(30, max(0, float(os.environ.get("KUBBI_DEMO_MODEL_DELAY", "0")))))
                async for part in chunks():
                    yield part
            finally:
                app.state.active_model_calls -= 1

        if data.get("stream"):
            return StreamingResponse(stream(), media_type="text/event-stream")
        return {
            "id": "chatcmpl-demo",
            "object": "chat.completion",
            "model": "demo",
            "choices": [{"index": 0, "message": {"role": "assistant", **delta}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }

    return app
