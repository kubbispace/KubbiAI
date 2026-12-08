"""ADR 0006 rules without I/O: providers, policy, resolution order, catalog parsing, cost and the
stream meter."""

import json

import pytest

from kubbiai.platform.integrations.domain import models
from kubbiai.platform.shared.domain.errors import Invalid

POLICY = models.validate_policy({})


def test_providers_need_https_allowed_domains_and_no_secret_headers():
    found = models.validate_provider(
        {
            "name": "OpenRouter",
            "kind": "openrouter",
            "base_url": "https://openrouter.ai/api/v1/",
            "headers_extra": {"HTTP-Referer": "https://kubbiai.dev"},
        },
        POLICY,
    )
    assert found["base_url"] == "https://openrouter.ai/api/v1" and found["headers_extra"] == {
        "HTTP-Referer": "https://kubbiai.dev"
    }
    for bad, code in (
        ({"base_url": "http://openrouter.ai/v1"}, "https_base_url_required"),
        ({"base_url": "https://user:pw@openrouter.ai/v1"}, "https_base_url_required"),
        ({"headers_extra": {"Authorization": "Bearer x"}}, "header_not_allowed"),
        ({"headers_extra": {"X-Api-Token": "x"}}, "header_not_allowed"),
        ({"kind": "bedrock"}, "invalid_provider_kind"),
    ):
        with pytest.raises(Invalid, match=code):
            models.validate_provider(
                {"name": "x", "kind": "openrouter", "base_url": "https://openrouter.ai/api/v1", **bad}, POLICY
            )
    narrow = models.validate_policy({"allowed_domains": ["*.kubbiai.dev", "openrouter.ai"]})
    models.validate_provider(
        {"name": "dta", "kind": "openai_compatible", "base_url": "https://proxy.dta.kubbiai.dev/v1"}, narrow
    )
    with pytest.raises(Invalid, match="domain_not_allowed"):
        models.validate_provider(
            {"name": "x", "kind": "openai", "base_url": "https://api.openai.com/v1"}, narrow
        )
    assert models.validate_provider(
        {"name": "d", "kind": "openai_compatible", "base_url": "http://127.0.0.1:8090/v1"}, POLICY, demo=True
    )


def test_policy_keeps_customer_data_on_organization_providers():
    personal = {"scope": "personal", "base_url": "https://openrouter.ai/api/v1", "source": "manual"}
    organization = {**personal, "scope": "organization"}
    assert models.policy_allows(POLICY, "soc", personal) == "policy_blocked"
    assert models.policy_allows(POLICY, "soc", organization) is None
    assert models.policy_allows(POLICY, "engineering", personal) is None
    opened = models.validate_policy({"areas": {"soc": ["organization", "team"]}})
    assert opened["areas"]["personal"] == POLICY["areas"]["personal"]
    with pytest.raises(Invalid):
        models.validate_policy({"areas": {"soc": ["everyone"]}})


def test_resolution_takes_the_first_acceptable_candidate():
    accepted = {"b"}
    candidates = [
        ("choice", {"m": "a"}),
        ("preference", None),
        ("team", {"m": "b"}),
        ("organization", {"m": "c"}),
    ]
    assert models.resolve(candidates, lambda c: c["m"] in accepted) == ("team", {"m": "b"})
    assert models.resolve(candidates, lambda c: False) is None


def test_catalog_from_each_provider_list():
    openrouter = models.parse_catalog(
        "openrouter",
        {
            "data": [
                {
                    "id": "anthropic/claude-sonnet-4.5",
                    "name": "Claude Sonnet 4.5",
                    "context_length": 1_000_000,
                    "pricing": {"prompt": "0.000003", "completion": "0.000015"},
                    "top_provider": {"max_completion_tokens": 64000},
                    "supported_parameters": ["tools", "reasoning"],
                    "architecture": {"input_modalities": ["text", "image"]},
                }
            ]
        },
    )[0]
    assert (openrouter["context_window"], openrouter["max_output"]) == (1_000_000, 64000)
    assert (openrouter["input_price"], openrouter["output_price"]) == (3.0, 15.0)
    assert openrouter["capabilities"] == ["reasoning", "tools", "vision"]
    anthropic = models.parse_catalog(
        "anthropic", {"data": [{"id": "claude-opus-4-1", "display_name": "Claude Opus 4.1"}]}
    )[0]
    assert anthropic["name"] == "Claude Opus 4.1" and anthropic["context_window"] == 200_000
    assert (
        models.parse_catalog("openai_compatible", {"data": [{"id": 3}, "x", {"id": "m"}]})[0]["model"] == "m"
    )
    assert models.cost(1_000_000, 500_000, openrouter) == 10.5 and models.cost(10, 10, None) == 0.0
    entry = models.curated(
        {"hidden": False, "context_window": None}, {"context_window": 32000, "hidden": True}
    )
    assert entry == {"hidden": True, "context_window": 32000}
    with pytest.raises(Invalid):
        models.curated({}, {"capabilities": ["telepathy"]})


def test_stream_meter_reads_usage_across_chunks():
    openai = models.StreamMeter("openai")
    final = json.dumps({"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 7}}).encode()
    stream = b'data: {"choices":[{"delta":{"content":"oi"}}]}\n\ndata: ' + final + b"\n\ndata: [DONE]\n\n"
    for i in range(0, len(stream), 7):  # any split, even in the middle of a line
        openai.feed(stream[i : i + 7])
    assert (openai.input_tokens, openai.output_tokens) == (120, 7)
    anthropic = models.StreamMeter("anthropic")
    anthropic.feed(
        b"event: message_start\n"
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":90,"output_tokens":1}}}\n\n'
    )
    anthropic.feed(b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":42}}\n\n')
    assert (anthropic.input_tokens, anthropic.output_tokens) == (90, 42)
    assert models.ticket_hash("tk_a") != models.ticket_hash("tk_b") and len(models.ticket_hash("tk_a")) == 64
