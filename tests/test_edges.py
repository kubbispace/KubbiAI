import pytest
from pydantic import ValidationError

from kubbiai.models import Policy


def policy(edge):
    return {
        "identities": {
            "oidc:user/analyst@example.com": {
                "kind": "human",
                "grants": [{"tenant": "client-a", "edge": edge, "roles": ["analyst"]}],
            }
        },
        "assets": [{"id": "client-a-host-01", "tenant": "client-a", "edge": edge, "label": "Host"}],
    }


@pytest.mark.parametrize("edge", ["ZONE01", "zone-a", "prod-central", "us-east-1"])
def test_policy_accepts_valid_cluster_zones(edge):
    parsed = Policy.model_validate(policy(edge))
    assert parsed.assets[0].edge == edge


@pytest.mark.parametrize("edge", ["", "-leading-dash", "zone with space", "../escape", "zone/1", "a" * 41])
def test_policy_rejects_invalid_edges(edge):
    with pytest.raises(ValidationError):
        Policy.model_validate(policy(edge))
