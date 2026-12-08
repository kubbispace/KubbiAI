"""Synthetic connectors API and fixtures for the KubbiAI end-to-end demo."""

import hashlib
import json
import os
import secrets
from pathlib import Path

from fastapi import FastAPI

from kubbiai.catalog import WORKER_TOOLS
from kubbiai.demo import create_demo
from kubbiai.opencode_setup import secret_file
from kubbiai.platform.demo_security import create_fake_security_tools


def prepare(directory: Path, users=2):
    directory = directory.resolve()
    previous_database = os.environ.get("KUBBI_DATABASE_URL")
    try:
        os.environ["KUBBI_DATABASE_URL"] = f"sqlite:///{directory / 'kubbiai.db'}"
        create_demo(directory)
    finally:
        if previous_database is None:
            os.environ.pop("KUBBI_DATABASE_URL", None)
        else:
            os.environ["KUBBI_DATABASE_URL"] = previous_database
    policy = json.loads((directory / "policy.json").read_text())
    if users != 2:
        policy = {"identities": {}, "assets": []}
        for i in range(users):
            edge = f"ZONE0{i % 5 + 1}"
            subject, asset_id = f"load-user-{i:03}", f"load-host-{i:03}"
            policy["identities"][subject] = {
                "kind": "human",
                "grants": [
                    {
                        "tenant": "load-tenant",
                        "edge": edge,
                        "roles": ["analyst"],
                        "tools": sorted(WORKER_TOOLS),
                    }
                ],
            }
            policy["assets"].append(
                {
                    "id": asset_id,
                    "tenant": "load-tenant",
                    "edge": edge,
                    "label": asset_id,
                    "hostname": asset_id,
                    "aid": hashlib.sha256(asset_id.encode()).hexdigest()[:32],
                    "cid": "3" * 32,
                }
            )
    else:
        policy["assets"][1]["hostname"] = "demo-linux-02"
        for person in policy["identities"].values():
            for grant in person["grants"]:
                grant["tools"] = sorted(WORKER_TOOLS)
    (directory / "policy.json").write_text(json.dumps(policy))
    token = directory / "worker-api.token"
    secret_file(token, lambda: secrets.token_urlsafe(32))
    secret_file(directory / "model-key", lambda: "synthetic")
    routes = {
        "routes": [
            {"id": f"zone-{i}", "base_url": f"http://127.0.0.1:8092/edges/zone-{i}", "token_file": str(token)}
            for i in range(1, 6)
        ],
        "bindings": [],
    }
    workspaces, groups = [], {}
    for asset in policy["assets"]:
        tenant, edge = asset["tenant"], asset["edge"]
        if (tenant, edge) not in {(b["tenant"], b["edge"]) for b in routes["bindings"]}:
            routes["bindings"].append(
                {
                    "tenant": tenant,
                    "edge": edge,
                    "route": edge.lower(),
                    "environment": edge.lower(),
                    "tools": sorted(WORKER_TOOLS),
                    "indices": ["logs-" + tenant],
                    "space": tenant,
                    "scope_tag": "tenant:" + tenant,
                    "exclusive_space": True,
                    "cid": asset["cid"],
                }
            )
    people = [(s, p) for s, p in policy["identities"].items() if p["kind"] == "human"]
    default_names = {
        "demo-analyst": ("analyst", "http://127.0.0.1:8081"),
        "demo-other": ("other", "http://localhost:8081"),
        "demo-po": ("po", "http://po.localhost:8081"),
        "demo-secops": ("secops", "http://secops.localhost:8081"),
        "demo-soc": ("soc", "http://soc.localhost:8081"),
    }
    for i, (subject, person) in enumerate(people):
        grant = person["grants"][0]
        asset = policy["assets"][i % len(policy["assets"])]
        if users == 2 and subject in default_names:
            name, public = default_names[subject]
        else:
            name = f"user-{i:03}"
            public = f"http://u{i:03}.localhost:8081"
        root = directory / "pi" / name
        password, mcp_key = root / "password", root / "mcp-key"
        secret_file(password, lambda: secrets.token_urlsafe(32))
        secret_file(mcp_key, lambda: secrets.token_urlsafe(32))
        group = groups.setdefault(
            grant["tenant"],
            {
                "host": "127.0.0.1",
                "port": 4098 + len(groups),
                "stateDir": str(directory / "pi-state" / grant["tenant"]),
                "modelUrl": "http://127.0.0.1:8090/v1",
                "model": "kubbiai/demo",
                "modelKeyFile": str(directory / "model-key"),
                "maxActive": 100,
                "maxPerWorkspace": 10,
                "workspaces": [],
            },
        )
        group["workspaces"].append(
            {
                "id": name,
                "assetId": asset["id"],
                "passwordFile": str(password),
                "mcpKeyFile": str(mcp_key),
                "mcpUrl": "http://127.0.0.1:8081/kubbi/mcp/" + name,
            }
        )
        workspaces.append(
            {
                "id": name,
                "subject": subject,
                "asset_id": asset["id"],
                "public_url": public,
                "upstream_url": f"http://127.0.0.1:{group['port']}",
                "password_file": str(password),
                "mcp_key_file": str(mcp_key),
                "model": "kubbiai/demo",
                "engine": "pi",
                "isolation_group": grant["tenant"],
            }
        )
    (directory / "routes.json").write_text(json.dumps(routes))
    (directory / "workspaces.json").write_text(json.dumps(workspaces))
    if users == 2:
        prepare_platform(directory)
    paths = []
    for name, config in groups.items():
        path = directory / ("pi-" + name + ".json")
        path.write_text(json.dumps(config))
        paths.append(path)
    return paths


def prepare_platform(directory: Path):
    """Keys of the simulated GitHub App. The platform itself starts empty: teams, members and
    repositories come from the GitHub sync, and people go through the onboarding."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from sqlalchemy import inspect

    from kubbiai.gateway_store import GatewayStore
    from kubbiai.opencode_setup import demo_gateway_settings
    from kubbiai.platform.demo import demo_api_key
    from kubbiai.platform.store import metadata

    secret_file(
        directory / "github-app.pem",
        lambda: (
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
            .private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
            .decode()
        ),
    )
    secret_file(directory / "github-webhook-secret", lambda: secrets.token_urlsafe(32))
    secret_file(directory / "github-client-secret", lambda: secrets.token_urlsafe(32))
    config = demo_gateway_settings(directory)
    secret_file(directory / "platform-demo-api-key", lambda: demo_api_key(config.encryption_key_file))
    state = GatewayStore(config)
    try:
        # A state directory from the first platform version has other columns: start it over (demo only).
        columns = {c["name"] for c in inspect(state.engine).get_columns("platform_teams")}
        if "source" not in columns:
            metadata.drop_all(state.engine)
            metadata.create_all(state.engine)
    finally:
        state.engine.dispose()


def create_worker_demo(_directory=None):
    """Synthetic tool endpoints (ELK, CrowdStrike, PAN-OS, FortiGate) across demo zones."""
    app = FastAPI(docs_url=None, openapi_url=None)
    app.include_router(create_fake_security_tools())
    for edge in ("zone-1", "zone-2", "zone-3", "zone-4", "zone-5"):
        app.include_router(create_fake_security_tools(edge=edge), prefix=f"/edges/{edge}")

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    return app
