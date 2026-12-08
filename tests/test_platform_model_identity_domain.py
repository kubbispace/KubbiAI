"""docs/model-credentials.md, pure rules: connections, targets, the vendors' token requests and
answers, the pod token's facts, the cluster key set in each vendor's format, and the auth policy."""

import base64
import json

import pytest

from kubbiai.platform.integrations.domain import model_identity as rules
from kubbiai.platform.integrations.domain import models as model_rules
from kubbiai.platform.shared.domain.errors import Invalid

ORG = "1b4e28ba-2fa1-11d2-883f-0016d3cca427"


def jwt(claims: dict, kid: str = "k1") -> str:
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'RS256', 'kid': kid})}.{part(claims)}.c2ln"


def code_of(call) -> str:
    with pytest.raises(Invalid) as raised:
        call()
    return raised.value.code


def test_connections_take_only_vendor_identifiers_with_safe_urls():
    anthropic = rules.validate_connection(
        {
            "name": "Anthropic",
            "kind": "anthropic_wif",
            "config": {"organization_id": ORG, "federation_rule_id": "fdrl_01ab"},
        }
    )
    assert anthropic["base_url"] == "https://api.anthropic.com/v1"
    assert anthropic["token_url"] == "https://api.anthropic.com/v1/oauth/token"
    assert anthropic["audience"] == "https://api.anthropic.com"
    assert anthropic["config"] == {"organization_id": ORG, "federation_rule_id": "fdrl_01ab"}
    openai = rules.validate_connection(
        {
            "name": "OpenAI",
            "kind": "openai_wif",
            "config": {"identity_provider_id": "idp_1", "service_account_id": "sa_1"},
        }
    )
    assert openai["token_url"] == "https://auth.openai.com/oauth/token"
    base = {
        "name": "x",
        "kind": "anthropic_wif",
        "config": {"organization_id": ORG, "federation_rule_id": "fdrl_1"},
    }
    assert code_of(lambda: rules.validate_connection({**base, "kind": "aws"})) == "invalid_connection_kind"
    assert code_of(lambda: rules.validate_connection({**base, "config": {"organization_id": "nope"}})) == (
        "invalid_organization_id"
    )
    assert code_of(lambda: rules.validate_connection({**base, "token_url": "http://evil.test/token"})) == (
        "https_url_required"
    )
    assert (
        code_of(lambda: rules.validate_connection({**base, "base_url": "https://u:p@api.test"}))
        == "invalid_url"
    )
    # Loopback over HTTP only in the demo.
    assert rules.validate_connection({**base, "token_url": "http://127.0.0.1:9/t"}, demo=True)["token_url"]


def test_targets_and_the_token_requests_of_each_vendor():
    anthropic = rules.validate_connection(
        {
            "name": "A",
            "kind": "anthropic_wif",
            "config": {
                "organization_id": ORG,
                "federation_rule_id": "fdrl_1",
                "service_account_id": "svac_9",
            },
        }
    )
    target = rules.validate_target("anthropic_wif", {"workspace_id": "wrkspc_team"})
    body = rules.exchange_body(anthropic, target, "jwt-here")
    assert body == {
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": "jwt-here",
        "federation_rule_id": "fdrl_1",
        "organization_id": ORG,
        "service_account_id": "svac_9",
        "workspace_id": "wrkspc_team",
    }
    assert (
        code_of(lambda: rules.validate_target("anthropic_wif", {"workspace_id": "team"}))
        == "invalid_workspace_id"
    )
    assert rules.validate_target("anthropic_wif", None) == {}
    openai = rules.validate_connection(
        {
            "name": "O",
            "kind": "openai_wif",
            "config": {"identity_provider_id": "idp", "service_account_id": "org-sa"},
        }
    )
    body = rules.exchange_body(openai, {"service_account_id": "team-sa"}, "jwt-here")
    assert body["grant_type"] == "urn:ietf:params:oauth:grant-type:token-exchange"
    assert body["subject_token"] == "jwt-here" and body["service_account_id"] == "team-sa"
    assert rules.exchange_body(openai, {}, "j")["service_account_id"] == "org-sa"
    assert rules.target_key({"b": 1, "a": 2}) == rules.target_key({"a": 2, "b": 1})


def test_vendor_answers_become_a_token_with_a_safe_expiry():
    token, expires = rules.parse_exchange(
        {"access_token": "sk-ant-oat01-x", "token_type": "Bearer", "expires_in": 3600}, 100
    )
    assert token == "sk-ant-oat01-x" and expires == 3700
    assert rules.parse_exchange({"access_token": "abcdefgh", "expires_at": 1000}, 100)[1] == 1000
    # Never trusted past a day, never shorter than half a minute, never anything but a bearer token.
    assert rules.parse_exchange({"access_token": "abcdefgh", "expires_in": 10**9}, 0)[1] == rules.MAX_LIFETIME
    assert code_of(lambda: rules.parse_exchange({"access_token": "abcdefgh", "expires_in": 5}, 0)) == (
        "exchange_short_lived"
    )
    for bad in (
        {},
        {"access_token": "a b c d e"},
        {"access_token": "abcdefgh", "token_type": "mac", "expires_in": 60},
    ):
        assert code_of(lambda bad=bad: rules.parse_exchange(bad, 0)) == "exchange_invalid"
    assert rules.fresh(1000, 1000 - rules.REFRESH_EARLY - 1) and not rules.fresh(
        1000, 1000 - rules.REFRESH_EARLY
    )


def test_the_pod_token_and_the_cluster_keys():
    facts = rules.token_facts(
        jwt(
            {
                "iss": "https://kubernetes.default.svc",
                "sub": "system:serviceaccount:kubbi:api",
                "aud": "https://api.anthropic.com",
                "exp": 99,
            }
        )
    )
    assert facts == {
        "issuer": "https://kubernetes.default.svc",
        "subject": "system:serviceaccount:kubbi:api",
        "audience": ["https://api.anthropic.com"],
        "kid": "k1",
        "expires_at": 99,
    }
    assert code_of(lambda: rules.token_facts("not-a-jwt")) == "invalid_token"
    keys = {"keys": [{"kty": "RSA", "kid": "k1", "n": "abc", "e": "AQAB", "use": "sig", "alg": "RS256"}]}
    formats = rules.jwks_formats(json.dumps(keys))
    # Anthropic takes the `keys` array, OpenAI the whole document.
    assert json.loads(formats["anthropic"]) == keys["keys"] and json.loads(formats["openai"]) == keys
    assert formats["kids"] == ["k1"]
    private = {"keys": [{**keys["keys"][0], "d": "secret"}]}
    assert code_of(lambda: rules.jwks_formats(json.dumps(private))) == "jwks_private_key"
    assert code_of(lambda: rules.jwks_formats("{}")) == "invalid_jwks"
    assert (
        rules.key_changed("k2", ["k1"])
        and not rules.key_changed("k1", ["k1"])
        and not rules.key_changed("k2", None)
    )


def test_the_policy_says_how_each_scope_authenticates():
    policy = model_rules.validate_policy({})
    assert policy["auth_kinds"]["personal"] == ["api_key", "openrouter_oauth"]
    assert "anthropic_wif" in policy["auth_kinds"]["team"]
    keyless = model_rules.validate_policy(
        {"auth_kinds": {"organization": ["anthropic_wif"]}, "key_max_age_days": 90}
    )
    assert keyless["auth_kinds"]["organization"] == ["anthropic_wif"] and keyless["key_max_age_days"] == 90
    assert code_of(lambda: model_rules.validate_policy({"auth_kinds": {"personal": ["openai_wif"]}})) == (
        "personal_identity_not_allowed"
    )
    assert (
        code_of(lambda: model_rules.validate_policy({"auth_kinds": {"team": ["magic"]}}))
        == "invalid_auth_kind"
    )
    assert code_of(lambda: model_rules.validate_policy({"key_max_age_days": 0})) == "invalid_key_max_age"
    provider = {"scope": "organization", "source": "manual", "base_url": "https://api.anthropic.com/v1"}
    assert model_rules.policy_allows(keyless, "engineering", provider) == "auth_blocked"
    assert (
        model_rules.policy_allows(
            keyless, "engineering", {**provider, "connection_id": 1, "connection_kind": "anthropic_wif"}
        )
        is None
    )
    assert rules.auth_kind({"source": "oauth"}, None) == "openrouter_oauth"
