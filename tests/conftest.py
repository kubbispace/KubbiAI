import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kubbiai.api import create_app
from kubbiai.demo import create_demo, demo_settings


@pytest.fixture
def environment(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("KUBBI_DATABASE_URL", raising=False)
    monkeypatch.delenv("KUBBI_API_URL", raising=False)
    create_demo(tmp_path)
    settings = demo_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        yield {"root": tmp_path, "settings": settings, "app": app, "client": client}


def headers(env, name="analyst"):
    return {"Authorization": "Bearer " + (env["root"] / f"{name}.token").read_text()}


def submit(
    env,
    *,
    asset="demo-linux-01",
    tool="crowdstrike.host",
    key="test-job-001",
    name="analyst",
    parameters=None,
):
    return env["client"].post(
        "/v1/jobs",
        json={"asset_id": asset, "tool": tool, "parameters": parameters or {}},
        headers={**headers(env, name), "Idempotency-Key": key},
    )


def claim(env, edge="ZONE01"):
    return env["client"].post("/v1/worker/claim", json={"edge": edge}, headers=headers(env, "worker"))


def edit_policy(env, edit):
    path = env["root"] / "policy.json"
    policy = json.loads(path.read_text())
    edit(policy)
    path.write_text(json.dumps(policy))
