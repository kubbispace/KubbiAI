"""docs/model-credentials.md over HTTP: keyless connections (workload identity), team providers on
the organization's connection, the vendor token exchanged once and kept only in memory, failures,
the auth policy, key age, and OpenRouter's PKCE flow for a person's own key."""

import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from kubbiai.platform.integrations.adapters.tables import model_providers
from kubbiai.platform.shared.adapters.audit import events
from tests.platform_fixtures import ADMIN, ORIGIN, OTHER, THIRD, build_env, organization

M = "/models"
PROXY = "/kubbi/platform/model"
ORG = "1b4e28ba-2fa1-11d2-883f-0016d3cca427"
VENDOR_TOKEN = "sk-ant-oat01-NAO-PODE-VAZAR"
OPENROUTER_KEY = "sk-or-v1-NAO-PODE-VAZAR"


def pod_token(audience: str, kid: str = "k1") -> str:
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    claims = {
        "iss": "https://kubernetes.default.svc.cluster.local",
        "sub": "system:serviceaccount:kubbiai:kubbiai",
        "aud": [audience],
        "exp": int(time.time()) + 3600,
    }
    return f"{part({'alg': 'RS256', 'kid': kid})}.{part(claims)}.c2lnbmF0dXJh"


@pytest.fixture
def env(environment):
    root = environment["root"]
    (root / "anthropic-token").write_text(pod_token("https://api.anthropic.com"))
    (root / "openai-token").write_text(pod_token("https://api.openai.com/v1"))
    env = build_env(
        environment,
        platform_anthropic_identity_token_file=root / "anthropic-token",
        platform_openai_identity_token_file=root / "openai-token",
        public_url=ORIGIN,
    )
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.org = organization(env)
        yield env


def vendor(status=200, lifetime=3600, token=VENDOR_TOKEN):
    def reply(_request):
        if status != 200:
            return httpx.Response(
                status, json={"type": "error", "error": {"message": "Authentication failed"}}
            )
        return httpx.Response(
            200, json={"access_token": token, "token_type": "Bearer", "expires_in": lifetime}
        )

    return reply


def anthropic_connection(env, **extra):
    created = env.post(
        ADMIN,
        M + "/connections",
        {
            "name": "Anthropic (cluster)",
            "kind": "anthropic_wif",
            "config": {"organization_id": ORG, "federation_rule_id": "fdrl_01kubbi"},
            "base_url": "https://anthropic.example.test/v1",
            "token_url": "https://anthropic.example.test/v1/oauth/token",
            **extra,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def team_provider(env, connection, workspace="wrkspc_devsec"):
    created = env.post(
        THIRD,
        M + "/providers",
        {
            "scope": "team",
            "team_id": env.org["devsec"]["id"],
            "name": "Claude do time",
            "connection_id": connection["id"],
            "target": {"workspace_id": workspace},
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def messages(env, provider, run="session:wif"):
    service = env.platform.models
    resolved = service.resolve(
        THIRD,
        "engineering",
        team_id=env.org["devsec"]["id"],
        choice={"provider_id": provider["id"], "model": "kubbiai/demo"},
    )
    ticket = service.issue(THIRD, run, "engineering", resolved, env.org["devsec"]["id"])
    env.model_replies.append(
        {
            "type": "message",
            "content": [{"type": "text", "text": "ok"}],
            "usage": {"input_tokens": 3, "output_tokens": 1},
        }
    )
    return env.client.post(
        PROXY + "/anthropic/v1/messages",
        json={"model": "kubbiai/demo", "max_tokens": 10, "messages": []},
        headers={"x-api-key": ticket, "anthropic-version": "2023-06-01"},
    )


def test_a_team_uses_the_organizations_keyless_connection(env):
    # Only the admin registers how KubbiAI proves itself to a vendor; tech leads may pick it.
    assert (
        env.post(THIRD, M + "/connections", {"name": "x", "kind": "anthropic_wif", "config": {}}).status_code
        == 403
    )
    connection = anthropic_connection(env)
    assert connection["config"] == {"organization_id": ORG, "federation_rule_id": "fdrl_01kubbi"}
    assert [c["name"] for c in env.get(THIRD, M + "/connections").json()["data"]] == ["Anthropic (cluster)"]
    assert "config" not in env.get(THIRD, M + "/connections").json()["data"][0]
    assert env.get(OTHER, M + "/connections").status_code == 403
    # What the admin copies to the vendor comes from the pod's token, never the token itself.
    setup = env.get(ADMIN, M + "/identity").json()["data"]["anthropic_wif"]
    assert setup["subject"] == "system:serviceaccount:kubbiai:kubbiai"
    assert setup["issuer"] == "https://kubernetes.default.svc.cluster.local" and setup["kid"] == "k1"
    assert env.get(THIRD, M + "/identity").status_code == 403

    env.token_reply = vendor()
    provider = team_provider(env, connection)
    assert provider["auth"] == "anthropic_wif" and provider["kind"] == "anthropic"
    assert provider["target"] == {"workspace_id": "wrkspc_devsec"} and provider["has_credential"]
    refreshed = env.post(THIRD, M + f"/providers/{provider['id']}/refresh").json()
    assert refreshed["ok"], refreshed
    exchange = json.loads(env.token_requests[0].content)
    assert exchange == {
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": (env.root / "anthropic-token").read_text(),
        "federation_rule_id": "fdrl_01kubbi",
        "organization_id": ORG,
        "workspace_id": "wrkspc_devsec",
    }
    catalog = env.catalog_requests[-1]
    assert catalog.headers["authorization"] == "Bearer " + VENDOR_TOKEN and "x-api-key" not in catalog.headers

    # The proxy sends the vendor token as Bearer and exchanges once per connection and target.
    for _ in range(2):
        answer = messages(env, provider)
        assert answer.status_code == 200, answer.text
    upstream = env.model_calls[-1]
    assert (
        upstream.headers["authorization"] == "Bearer " + VENDOR_TOKEN and "x-api-key" not in upstream.headers
    )
    assert len(env.token_requests) == 1
    # Near the expiry it is exchanged again.
    env.platform.model_identity.clock = lambda: time.time() + 3600
    assert messages(env, provider).status_code == 200
    assert len(env.token_requests) == 2

    # The token never leaves the gateway: not in responses, not in the audit trail.
    for subject, path in ((ADMIN, "/connections"), (THIRD, "/providers"), (ADMIN, "/identity")):
        assert VENDOR_TOKEN not in env.get(subject, M + path).text
    with env.gateway.store.engine.connect() as c:
        trail = json.dumps([dict(r) for r in c.execute(select(events.c.data)).mappings()], default=str)
    assert VENDOR_TOKEN not in trail
    # A keyless provider has no key to set, and a connection in use cannot go.
    assert (
        env.put(THIRD, M + f"/providers/{provider['id']}/credential", {"credential": "x"}).status_code == 409
    )
    assert (
        env.client.delete(
            "/kubbi/platform/api" + M + f"/connections/{connection['id']}", headers=env.headers(ADMIN)
        ).status_code
        == 409
    )


def test_a_failed_exchange_is_a_clear_upstream_error(env):
    connection = anthropic_connection(env)
    env.token_reply = vendor()
    provider = team_provider(env, connection)
    assert env.post(THIRD, M + f"/providers/{provider['id']}/refresh").json()["ok"]
    # The vendor starts refusing once the cached token is gone.
    env.platform.model_identity.tokens.clear()
    env.token_reply = vendor(status=401)
    answer = messages(env, provider)
    assert answer.status_code == 502 and answer.json()["error"]["message"] == "exchange_http_401"
    listed = env.get(ADMIN, M + "/connections").json()["data"][0]
    assert listed["last_error"] == "exchange_http_401"
    tested = env.post(
        ADMIN, M + f"/connections/{connection['id']}/test", {"target": {"workspace_id": "wrkspc_devsec"}}
    )
    assert tested.json() == {"ok": False, "error": "exchange_http_401", "expires_in": None}
    env.token_reply = vendor(lifetime=900)
    tested = env.post(ADMIN, M + f"/connections/{connection['id']}/test", {}).json()
    assert tested["ok"] and 0 < tested["expires_in"] <= 900
    assert env.get(ADMIN, M + "/connections").json()["data"][0]["last_error"] is None


def test_the_cluster_key_set_and_a_rotation(env):
    connection = anthropic_connection(env)
    keys = {"keys": [{"kty": "RSA", "kid": "k0", "n": "abc", "e": "AQAB"}]}
    saved = env.put(ADMIN, M + f"/connections/{connection['id']}/keys", {"jwks": json.dumps(keys)})
    assert saved.status_code == 200 and json.loads(saved.json()["document"]) == keys["keys"]
    # The pod now signs with k1, which the vendor was never given.
    assert env.get(ADMIN, M + "/connections").json()["data"][0]["key_changed"] is True
    keys["keys"].append({"kty": "RSA", "kid": "k1", "n": "def", "e": "AQAB"})
    env.put(ADMIN, M + f"/connections/{connection['id']}/keys", {"jwks": json.dumps(keys)})
    assert env.get(ADMIN, M + "/connections").json()["data"][0]["key_changed"] is False
    private = {"keys": [{"kty": "RSA", "kid": "k2", "n": "a", "e": "AQAB", "d": "x"}]}
    assert (
        env.put(ADMIN, M + f"/connections/{connection['id']}/keys", {"jwks": json.dumps(private)}).status_code
        == 422
    )


def test_who_may_use_a_connection_and_the_auth_policy(env):
    connection = anthropic_connection(env)
    # A person's own provider never uses the organization's identity.
    personal = env.post(
        OTHER, M + "/providers", {"scope": "personal", "name": "x", "connection_id": connection["id"]}
    )
    assert personal.status_code == 422 and personal.json()["detail"] == "connection_not_allowed"
    # The admin can require keyless providers for teams, which also blocks a pasted team key.
    current = env.get(ADMIN, M + "/policy").json()
    put = env.client.put(
        "/kubbi/platform/api" + M + "/policy",
        json={"auth_kinds": {"team": ["anthropic_wif"]}, "key_max_age_days": 30},
        headers={**env.headers(ADMIN), "if-match": str(current["version"])},
    )
    assert put.status_code == 200, put.text
    assert put.json()["areas"] == current["areas"]  # what was not sent is kept
    keyed = env.post(
        THIRD,
        M + "/providers",
        {
            "scope": "team",
            "team_id": env.org["devsec"]["id"],
            "name": "chave",
            "kind": "anthropic",
            "base_url": "https://anthropic.example.test/v1",
            "credential": "sk-ant-api-x",
        },
    )
    assert keyed.status_code == 422 and keyed.json()["detail"] == "auth_kind_not_allowed"
    env.token_reply = vendor()
    assert team_provider(env, connection)["auth"] == "anthropic_wif"
    # Old static keys are flagged for rotation.
    mine = env.post(
        OTHER,
        M + "/providers",
        {
            "scope": "personal",
            "name": "meu",
            "kind": "openai_compatible",
            "base_url": "https://llm.example.test/v1",
            "credential": "sk-1",
        },
    ).json()
    with env.gateway.store.engine.begin() as c:
        c.execute(
            update(model_providers)
            .where(model_providers.c.id == mine["id"])
            .values(credential_set_at=time.time() - 40 * 86400)
        )
    listed = {p["id"]: p for p in env.get(OTHER, M + "/providers").json()["data"]}
    assert listed[mine["id"]]["credential_old"] is True and listed[mine["id"]]["credential_age_days"] == 40


def test_openai_connection_exchanges_for_the_teams_service_account(env):
    created = env.post(
        ADMIN,
        M + "/connections",
        {
            "name": "OpenAI (cluster)",
            "kind": "openai_wif",
            "config": {"identity_provider_id": "idp_cluster", "service_account_id": "sa_org"},
            "base_url": "https://openai.example.test/v1",
            "token_url": "https://auth.openai.example.test/oauth/token",
        },
    ).json()
    env.token_reply = vendor(token="openai-short-token")
    provider = env.post(
        THIRD,
        M + "/providers",
        {
            "scope": "team",
            "team_id": env.org["devsec"]["id"],
            "name": "GPT do time",
            "connection_id": created["id"],
            "target": {"service_account_id": "sa_devsec"},
        },
    ).json()
    assert env.post(THIRD, M + f"/providers/{provider['id']}/refresh").json()["ok"]
    exchange = json.loads(env.token_requests[0].content)
    assert exchange["grant_type"] == "urn:ietf:params:oauth:grant-type:token-exchange"
    assert exchange["subject_token"] == (env.root / "openai-token").read_text()
    assert exchange["identity_provider_id"] == "idp_cluster" and exchange["service_account_id"] == "sa_devsec"
    assert env.catalog_requests[-1].headers["authorization"] == "Bearer openai-short-token"


def test_connect_openrouter_creates_the_persons_own_key(env):
    started = env.post(OTHER, M + "/openrouter/start").json()["url"]
    query = parse_qs(urlsplit(started).query)
    assert started.startswith("https://openrouter.ai/auth?")
    assert query["callback_url"] == [ORIGIN + "/kubbi/platform/api/models/openrouter/callback"]
    assert query["code_challenge_method"] == ["S256"] and query["expiration"] == ["90-days"]
    state = query["state"][0]

    def openrouter(request):
        body = json.loads(request.content)
        digest = base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"].encode()).digest()).rstrip(
            b"="
        )
        assert digest.decode() == query["code_challenge"][0] and body["code"] == "the-code"
        return httpx.Response(200, json={"key": OPENROUTER_KEY})

    env.token_reply = openrouter
    callback = M + "/openrouter/callback"
    # Someone else's browser cannot finish the flow.
    stolen = env.get(THIRD, callback, params={"code": "the-code", "state": state})
    assert stolen.status_code == 303 and stolen.headers["location"].endswith("openrouter=oauth_state_invalid")
    # The state was single-use even for that refused attempt: start again.
    query.update(parse_qs(urlsplit(env.post(OTHER, M + "/openrouter/start").json()["url"]).query))
    state = query["state"][0]
    done = env.get(OTHER, callback, params={"code": "the-code", "state": state})
    assert done.status_code == 303, done.text
    providers = env.get(OTHER, M + "/providers").json()["data"]
    own = [p for p in providers if p["auth"] == "openrouter_oauth"]
    assert len(own) == 1 and own[0]["scope"] == "personal" and own[0]["kind"] == "openrouter"
    assert OPENROUTER_KEY not in json.dumps(providers)
    again = env.get(OTHER, callback, params={"code": "the-code", "state": state})
    assert again.headers["location"].endswith("openrouter=oauth_state_invalid")
