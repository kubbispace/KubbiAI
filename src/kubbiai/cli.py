import argparse
import asyncio
import json
import logging
import os
import sys
import time
import uuid
from pathlib import Path

import httpx
import uvicorn
from sqlalchemy.exc import OperationalError

from kubbiai.agent import serve_agent
from kubbiai.catalog import TOOLS, tool_definition
from kubbiai.client_stream import follow
from kubbiai.config import Settings
from kubbiai.demo import create_demo, demo_settings
from kubbiai.models import JobRequest
from kubbiai.store import Store
from kubbiai.worker import serve_worker


def _retry_db(operation, *, attempts: int = 8, delay: float = 1.5):
    """Tolerates brief CNI/NetworkPolicy convergence or PostgreSQL startup races in K8s Jobs."""
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except OperationalError:
            if attempt >= attempts:
                raise
            logging.getLogger("kubbiai.cli").info(
                "db_connect_retry attempt=%d/%d wait=%.1fs", attempt, attempts, delay
            )
            time.sleep(delay)


def output(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="KubbiAI: agent platform with skills, tool gateway, and cluster workers"
    )
    root.add_argument("--demo", action="store_true", help="Synthetic data and local credentials only")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("init-demo", help="Create local keys and database; refresh demo tokens")
    commands.add_parser("migrate", help="Create missing tables in the configured database")
    commands.add_parser("gateway-migrate", help="Create gateway login tables")
    gateway = commands.add_parser("gateway", help="OIDC SSO gateway, Platform API, and Web UI")
    gateway.add_argument("--host", default="127.0.0.1")
    gateway.add_argument("--port", type=int, default=8081)
    commands.add_parser("demo-idp", help="Synthetic OIDC identity provider and model for local demos")
    commands.add_parser("demo-tools", help="Synthetic connector endpoints for local demos")
    commands.add_parser("demo-github", help="Simulated GitHub App for local demos")
    commands.add_parser("opencode-runtime", help="Dedicated OpenCode runtime for an authorized scope")
    commands.add_parser("pi-runtime", help="Durable agent runtime service with bounded concurrency")
    executor = commands.add_parser(
        "tool-executor", help="Cluster/zone worker executing Platform Tool Gateway calls"
    )
    executor.add_argument(
        "--zone", required=True, help="Zone (or comma-separated zones) served by this worker"
    )
    executor.add_argument("--platform", help="KubbiAI Platform gateway URL")
    executor.add_argument("--token-file", type=Path, help="File containing the zone worker token")
    executor.add_argument("--token-dir", type=Path, help="Directory containing one token file per zone")
    executor.add_argument("--name", help="Worker instance name (default: host and PID)")
    sandbox = commands.add_parser(
        "sandbox", help="Isolated Python/shell sandbox for agents without credentials"
    )
    sandbox.add_argument("--host", default="127.0.0.1")
    sandbox.add_argument("--port", default=8095, type=int)
    sandbox.add_argument("--key-file", type=Path, default=Path("/run/sandbox/sandbox-key"))
    sandbox.add_argument("--work", type=Path, default=Path(".local/sandbox"))
    sandbox.add_argument("--data", type=Path, help="Pasta persistente do dono do workspace (o /tmp do pod)")
    sandbox.add_argument("--retention-days", type=float, default=7)
    sandbox.add_argument("--gateway-url", help="Internal gateway URL for the kubbi sandbox SDK")
    sandbox.add_argument(
        "--reap-strays",
        action="store_true",
        help="Encerra os demais processos do usuário após cada execução; use só no pod dedicado",
    )
    native = commands.add_parser("opencode-demo", help="OpenCode real com modelo e identidade sintéticos")
    native.add_argument("--workspace", choices=("analyst", "other"), default="analyst")
    native.add_argument("--binary", default=".local/tools/opencode")
    api = commands.add_parser("api", help="Inicia o serviço central")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", default=8080, type=int)
    worker = commands.add_parser("worker", help="Busca tarefas do seu edge por HTTPS")
    worker.add_argument("--once", action="store_true")
    agent = commands.add_parser("agent", help="Executa investigações e publica eventos do runtime")
    agent.add_argument("--once", action="store_true")
    investigation = commands.add_parser("investigate", help="Inicia uma investigação com streaming")
    investigation.add_argument("--asset", required=True)
    investigation.add_argument("--question", required=True)
    investigation.add_argument("--tool", choices=TOOLS, action="append")
    investigation.add_argument("--idempotency-key")
    investigation.add_argument("--follow", action="store_true")
    investigation.add_argument("--json", action="store_true")
    watcher = commands.add_parser("follow", help="Acompanha SSE com retomada por sequência")
    watcher.add_argument("id")
    watcher.add_argument("--after", type=int, default=0)
    watcher.add_argument("--json", action="store_true")
    cancel = commands.add_parser("cancel-investigation", help="Interrompe uma investigação")
    cancel.add_argument("id")
    commands.add_parser("assets", help="Lista ativos autorizados")
    commands.add_parser("tools", help="Lista ferramentas disponíveis")
    get = commands.add_parser("job", help="Consulta uma tarefa")
    get.add_argument("id")
    get.add_argument("--events", action="store_true")
    call = commands.add_parser("call", help="Solicita uma ferramenta do catálogo")
    call.add_argument("tool", choices=TOOLS)
    call.add_argument("--asset", required=True)
    call.add_argument("--limit", type=int, default=25)
    call.add_argument("--cursor")
    call.add_argument("--params", default="{}", help="Parâmetros JSON conforme o schema da ferramenta")
    call.add_argument("--idempotency-key", default=None)
    call.add_argument("--wait", action="store_true")
    call.add_argument("--timeout", type=int, default=120)
    return root


def run_client(args, settings: Settings) -> int:
    def headers():
        return {"Authorization": "Bearer " + settings.token_file.read_text().strip()}

    with httpx.Client(
        base_url=settings.api_url,
        timeout=15,
        follow_redirects=False,
        trust_env=False,
        verify=settings.tls_context(mtls=True),
    ) as client:
        match args.command:
            case "investigate":
                response = client.post(
                    "/v1/investigations",
                    json={"asset_id": args.asset, "question": args.question, "tools": args.tool},
                    headers={**headers(), "Idempotency-Key": args.idempotency_key or str(uuid.uuid4())},
                )
            case "cancel-investigation":
                response = client.post(f"/v1/investigations/{uuid.UUID(args.id)}/cancel", headers=headers())
            case "assets" | "tools":
                response = client.get(f"/v1/{args.command}", headers=headers())
            case "job":
                # Validate path input independently of shell parsing.
                job_id = str(uuid.UUID(args.id))
                suffix = "/events" if args.events else ""
                response = client.get(f"/v1/jobs/{job_id}{suffix}", headers=headers())
            case "call":
                request = JobRequest(
                    asset_id=args.asset,
                    tool=args.tool,
                    limit=args.limit,
                    cursor=args.cursor,
                    parameters=json.loads(args.params),
                )
                tool_definition(request.tool).parameters.model_validate(request.parameters)
                key = args.idempotency_key or str(uuid.uuid4())
                response = client.post(
                    "/v1/jobs", json=request.model_dump(), headers={**headers(), "Idempotency-Key": key}
                )
            case _:
                raise ValueError("unsupported command")
        response.raise_for_status()
        result = response.json()
        if args.command == "investigate" and args.follow:
            if args.json:
                print(json.dumps({"investigation": result["id"]}), flush=True)
            else:
                output(result)
            return follow(settings, result["id"], json_output=args.json)
        if args.command == "call" and args.wait:
            deadline = time.monotonic() + max(1, min(args.timeout, 3600))
            while result["status"] in ("pending", "running") and time.monotonic() < deadline:
                time.sleep(0.5)
                response = client.get(f"/v1/jobs/{result['id']}", headers=headers())
                response.raise_for_status()
                result = response.json()
            output(result)
            return 0 if result["status"] == "succeeded" else 2
        output(result)
    return 0


def main():
    args = parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        directory = Path(os.environ.get("KUBBI_DEMO_DIR", ".local"))
        if args.command == "init-demo":
            if not args.demo:
                raise ValueError("demo mode required")
            output(create_demo(directory))
            return
        if args.command == "tool-executor":
            from kubbiai.tool_executor import main as executor_main

            platform = args.platform or ("http://127.0.0.1:8081" if args.demo else None)
            # The demo platform writes its edges' tokens to the demo folder, one file per edge.
            token_dir = args.token_dir or (
                directory / "executor-tokens" if args.demo and not args.token_file else None
            )
            if not platform or (args.token_file is None and token_dir is None):
                raise ValueError(
                    "--platform e --token-file (ou --token-dir) são obrigatórios fora da demonstração"
                )
            executor_main(args.zone, platform, args.token_file, args.name, token_dir=token_dir)
            return
        if args.command == "sandbox":
            from kubbiai.sandbox import create_sandbox

            app = create_sandbox(
                args.key_file,
                args.work,
                data=args.data,
                retention_days=args.retention_days,
                gateway_url=args.gateway_url,
                reap=args.reap_strays,
            )
            uvicorn.run(app, host=args.host, port=args.port, access_log=False)
            return
        settings = (
            demo_settings(directory, worker=args.command == "worker", agent=args.command == "agent")
            if args.demo
            else Settings()
        )
        if args.command in ("gateway", "gateway-migrate"):
            from kubbiai.gateway_config import GatewaySettings
            from kubbiai.gateway_store import GatewayStore
            from kubbiai.opencode_setup import demo_gateway_settings

            config = demo_gateway_settings(directory) if args.demo else GatewaySettings()
            if args.command == "gateway-migrate":
                state = GatewayStore(config)
                _retry_db(state.initialize)
                state.engine.dispose()
                output({"gateway_schema": "0.1.0", "status": "ready"})
            else:
                from kubbiai.gateway import create_gateway

                uvicorn.run(
                    create_gateway(settings, config), host=args.host, port=args.port, access_log=False
                )
        elif args.command == "opencode-runtime":
            from kubbiai.opencode_runtime import RuntimeSettings, serve_runtime

            serve_runtime(RuntimeSettings())
        elif args.command == "pi-runtime":
            from kubbiai.pi_runtime import serve_pi

            serve_pi()
        elif args.command in ("demo-idp", "opencode-demo", "demo-tools", "demo-github"):
            if not args.demo:
                raise ValueError("demo mode required")
            if args.command == "demo-github":
                from kubbiai.platform.demo_github import create_fake_github

                app = create_fake_github(
                    directory.resolve(), webhook_url="http://127.0.0.1:8081/kubbi/platform/github/webhook"
                )
                uvicorn.run(app, host="127.0.0.1", port=8094, access_log=False)
            elif args.command == "demo-tools":
                from kubbiai.pi_demo import create_worker_demo

                uvicorn.run(create_worker_demo(directory), host="127.0.0.1", port=8092, access_log=False)
            elif args.command == "demo-idp":
                from kubbiai.demo_identity import create_demo_identity

                uvicorn.run(create_demo_identity(directory), host="127.0.0.1", port=8090, access_log=False)
            else:
                from kubbiai.opencode_setup import serve_demo_opencode

                serve_demo_opencode(directory, args.workspace, args.binary)
        elif args.command == "migrate":
            store = Store(settings)
            _retry_db(store.initialize)
            store.engine.dispose()
            output({"schema": "0.3.0", "status": "ready"})
        elif args.command == "api":
            from kubbiai.api import create_app

            uvicorn.run(create_app(settings), host=args.host, port=args.port, access_log=False)
        elif args.command == "worker":
            asyncio.run(serve_worker(settings, once=args.once))
        elif args.command == "agent":
            asyncio.run(serve_agent(settings, once=args.once))
        elif args.command == "follow":
            sys.exit(follow(settings, str(uuid.UUID(args.id)), after=args.after, json_output=args.json))
        else:
            sys.exit(run_client(args, settings))
    except KeyboardInterrupt:
        return
    except httpx.HTTPStatusError as error:
        output({"error": "http_error", "status": error.response.status_code})
        sys.exit(1)
    except (OSError, ValueError, RuntimeError, httpx.HTTPError):
        # Avoid rendering exceptions containing URLs, credentials, or raw validation input.
        output({"error": "configuration_or_connection_error"})
        sys.exit(1)


if __name__ == "__main__":
    main()
