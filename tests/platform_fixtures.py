"""Shared fixtures for the platform tests: a demo gateway with mock model and connector APIs."""

import json
import time
from dataclasses import dataclass, field

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from kubbiai.demo import DEMO_ISSUER
from kubbiai.demo_identity import create_demo_identity
from kubbiai.gateway import create_gateway
from kubbiai.opencode_setup import demo_gateway_settings
from tests.conftest import edit_policy

ORIGIN = "http://127.0.0.1:8081"
API = "/kubbi/platform/api"
ADMIN, OTHER, THIRD = "demo-analyst", "demo-other", "demo-third"


@dataclass
class Env:
    root: object
    app: object
    client: TestClient
    model_requests: list = field(default_factory=list)
    catalog_requests: list = field(default_factory=list)
    model_calls: list = field(default_factory=list)
    api_requests: list = field(default_factory=list)
    # Keyless model credentials: vendor token exchanges and OpenRouter's key exchange.
    token_requests: list = field(default_factory=list)
    token_reply: object = None
    model_replies: list = field(default_factory=list)
    connector_reply: object = None
    users: dict = field(default_factory=dict)
    identity: object = None
    fake_app: object = None

    @property
    def fake(self):
        return self.fake_app.state.github

    @property
    def platform(self):
        return self.app.state.platform

    @property
    def gateway(self):
        return self.app.state.gateway

    def headers(self, subject):
        if subject not in self.users:
            key = (self.root / "private.pem").read_text()
            now = int(time.time())
            token = jwt.encode(
                {"sub": subject, "iss": DEMO_ISSUER, "aud": "kubbiai", "iat": now, "exp": now + 3600},
                key,
                algorithm="RS256",
                headers={"kid": "kubbiai-demo"},
            )
            session, _ = self.gateway.new_session(
                token, caller={"source_ip": "127.0.0.1", "user_agent": "test"}
            )
            self.users[subject] = {"Authorization": "Bearer " + session}
        return self.users[subject]

    def get(self, subject, path, **kwargs):
        return self.client.get(API + path, headers=self.headers(subject), **kwargs)

    def post(self, subject, path, body=None, **kwargs):
        return self.client.post(API + path, json=body, headers=self.headers(subject), **kwargs)

    def put(self, subject, path, body=None):
        return self.client.put(API + path, json=body, headers=self.headers(subject))

    def delete(self, subject, path):
        return self.client.delete(API + path, headers=self.headers(subject))

    def patch(self, subject, path, body=None):
        return self.client.patch(API + path, json=body, headers=self.headers(subject))

    def settle(self):
        """Waits for AI runs, webhooks, syncs and PR openings in flight."""
        self.client.portal.call(self.platform.settle)

    def act(self, subject, key, action, comment=None, data=None):
        body = {
            "action": action,
            **({"comment": comment} if comment else {}),
            **({"data": data} if data else {}),
        }
        response = self.post(subject, f"/cards/{key}/actions", body)
        self.settle()
        return response


def completion(content="", tool_calls=None, prompt=100, output=50):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [
            {"index": 0, "message": message, "finish_reason": "tool_calls" if tool_calls else "stop"}
        ],
        "usage": {"prompt_tokens": prompt, "completion_tokens": output},
    }


def build_env(environment, model="kubbiai/demo", mode="demo", github_app=None, **settings):
    root = environment["root"]

    def add_third(policy):
        policy["identities"][THIRD] = json.loads(json.dumps(policy["identities"][OTHER]))

    edit_policy(environment, add_third)
    env = Env(root=root, app=None, client=None, identity=create_demo_identity(root))

    def model_handler(request):
        if request.url.path.endswith(("/oauth/token", "/auth/keys")):
            env.token_requests.append(request)
            if env.token_reply is None:
                return httpx.Response(400, json={"error": "no token reply"})
            return env.token_reply(request)
        if request.method == "GET" and request.url.path.endswith("/models"):
            # The catalog worker reads the provider's own list (ADR 0006).
            env.catalog_requests.append(request)
            return httpx.Response(200, json={"data": [{"id": model, "context_window": 64_000}]})
        env.model_calls.append(request)
        env.model_requests.append(json.loads(request.content))
        if not env.model_replies:
            return httpx.Response(500, json={"error": "no reply queued"})
        reply = env.model_replies.pop(0)
        if isinstance(reply, Exception):
            raise reply  # the provider unreachable or too slow
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    def connector_handler(request):
        env.api_requests.append(request)
        if env.connector_reply is not None:
            return env.connector_reply(request)
        return httpx.Response(200, json={"data": [{"ip": "203.0.113.10", "severity": "low"}]})

    (root / "platform-model-key").write_text("model-key-not-a-secret-for-tests")
    config = demo_gateway_settings(root).model_copy(
        update={
            "mode": mode,
            "platform_model": model,
            "platform_model_key_file": root / "platform-model-key",
            "platform_object_dir": root / "objects",
            # The synthetic model writes at once in tests (the demo paces it to stream visibly).
            "platform_demo_stream_pace": 0.0,
            **settings,
        }
    )
    env.app = create_gateway(
        environment["settings"],
        config,
        oidc_transport=httpx.ASGITransport(app=env.identity),
        platform_model_transport=httpx.MockTransport(model_handler),
        platform_connector_transport=httpx.MockTransport(connector_handler),
        platform_github_transport=httpx.ASGITransport(app=github_app) if github_app else None,
    )
    env.fake_app = github_app
    return env


@pytest.fixture
def platform(environment):
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        yield env


@pytest.fixture
def real_model(environment):
    """Same gateway, but the model is a non-synthetic name served by the mock transport."""
    env = build_env(environment, model="proxy/test-model")
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        yield env


def organization(env):
    """Manual teams (people without GitHub): SecOps (analyst po, other dev) and DevSec (third
    tech_lead), each with one product, created by the admin."""
    secops = env.post(ADMIN, "/teams", {"name": "SecOps", "description": "alertas"}).json()
    devsec = env.post(ADMIN, "/teams", {"name": "DevSec", "description": "gateway"}).json()
    for team, subject, role in (
        (secops, ADMIN, "po"),
        (secops, OTHER, "dev"),
        (devsec, THIRD, "tech_lead"),
    ):
        added = env.post(
            ADMIN, f"/teams/{team['id']}/members", {"subject": subject, "display_name": subject, "role": role}
        )
        assert added.status_code == 201, added.text
    soc = env.post(
        ADMIN,
        "/products",
        {
            "key": "SOC",
            "name": "SOC Automations",
            "description": "alertas e playbooks",
            "team_id": secops["id"],
        },
    )
    har = env.post(
        ADMIN,
        "/products",
        {"key": "HAR", "name": "Harness", "description": "gateway e conectores", "team_id": devsec["id"]},
    )
    assert soc.status_code == har.status_code == 201, soc.text
    return {"soc": soc.json(), "har": har.json(), "secops": secops, "devsec": devsec}


def new_card(env, team, subject=ADMIN, title="Enriquecer alertas com geolocalização"):
    created = env.post(
        subject,
        "/cards",
        {
            "title": title,
            "requirement": "Quando um alerta de força bruta chegar, consultar a geolocalização do IP. "
            "Mostrar país e ASN no caso.",
            "team_id": team["id"],
        },
    )
    assert created.status_code == 201, created.text
    env.settle()
    return created.json()["key"]
