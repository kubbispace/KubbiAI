import copy
import json
import os
import time
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from kubbiai.catalog import TOOLS
from kubbiai.config import Settings
from kubbiai.store import Store

DEMO_ISSUER = "https://kubbiai.demo.invalid/"


def demo_policy() -> dict:
    policy = {
        "identities": {
            "demo-analyst": {
                "kind": "human",
                "grants": [
                    {
                        "tenant": "demo-a",
                        "edge": "ZONE01",
                        "roles": ["analyst", "auditor"],
                        "tools": list(TOOLS),
                    },
                ],
            },
            "demo-worker": {
                "kind": "worker",
                "grants": [
                    {"tenant": "demo-a", "edge": "ZONE01", "roles": ["worker"], "tools": list(TOOLS)},
                ],
            },
            "demo-other": {
                "kind": "human",
                "grants": [
                    {"tenant": "demo-b", "edge": "ZONE02", "roles": ["analyst"], "tools": list(TOOLS)},
                ],
            },
            "demo-po": {
                "kind": "human",
                "grants": [
                    {"tenant": "demo-a", "edge": "ZONE01", "roles": ["analyst"], "tools": list(TOOLS)},
                ],
            },
            "demo-secops": {
                "kind": "human",
                "grants": [
                    {"tenant": "demo-a", "edge": "ZONE01", "roles": ["analyst"], "tools": list(TOOLS)},
                ],
            },
            "demo-soc": {
                "kind": "human",
                "grants": [
                    {"tenant": "demo-b", "edge": "ZONE02", "roles": ["analyst"], "tools": list(TOOLS)},
                ],
            },
        },
        "assets": [
            {
                "id": "demo-linux-01",
                "tenant": "demo-a",
                "edge": "ZONE01",
                "aid": "a" * 32,
                "cid": "1" * 32,
                "label": "demo-linux-01",
                "hostname": "demo-linux-01",
                "inventory_id": "demo-cmdb-01",
                "ip_address": "192.0.2.10",
            },
            {
                "id": "demo-linux-02",
                "tenant": "demo-b",
                "edge": "ZONE02",
                "aid": "b" * 32,
                "cid": "2" * 32,
                "label": "demo-linux-02",
            },
        ],
    }
    policy["identities"]["demo-agent"] = {
        "kind": "agent",
        "grants": [
            {"tenant": "demo-a", "edge": "ZONE01", "roles": ["agent"], "tools": list(TOOLS)},
        ],
    }
    policy["identities"]["demo-worker-other"] = {
        "kind": "worker",
        "grants": [{"tenant": "demo-b", "edge": "ZONE02", "roles": ["worker"], "tools": list(TOOLS)}],
    }
    return policy


def demo_settings(directory: Path, *, worker: bool = False, agent: bool = False) -> Settings:
    directory = directory.resolve()
    edge = os.environ.get("KUBBI_EDGE", "ZONE01")
    return Settings(
        auth_provider="oidc",
        tool_backend="direct",
        mode="demo",
        policy_file=directory / "policy.json",
        jwks_file=directory / "jwks.json",
        jwks_url=None,
        issuer=DEMO_ISSUER,
        audience="kubbiai",
        subject_claim="sub",
        database_url=os.environ.get("KUBBI_DATABASE_URL", f"sqlite:///{directory / 'kubbiai.db'}"),
        token_file=directory
        / (
            "agent.token"
            if agent
            else "worker-other.token"
            if worker and edge == "ZONE02"
            else "worker.token"
            if worker
            else "analyst.token"
        ),
        api_url=os.environ.get("KUBBI_API_URL", "http://127.0.0.1:8080"),
        edge=edge,
        agent_runtime="demo",
    )


def create_demo(directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    key_path = directory / "private.pem"
    if key_path.exists():
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with key_path.open("xb") as handle:
            os.chmod(key_path, 0o600)
            handle.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    public.update(kid="kubbiai-demo", use="sig", alg="RS256")
    (directory / "jwks.json").write_text(json.dumps({"keys": [public]}, indent=2))
    if not (directory / "policy.json").exists():
        (directory / "policy.json").write_text(json.dumps(demo_policy(), indent=2))
    else:
        # Upgrade only exact shipped demo templates; preserve operator changes.
        legacy = copy.deepcopy(demo_policy())
        legacy["identities"].pop("demo-agent", None)
        legacy["identities"].pop("demo-worker-other", None)
        for identity in legacy["identities"].values():
            for grant in identity["grants"]:
                grant.pop("tools", None)
        for asset in legacy["assets"]:
            for field in ("hostname", "inventory_id", "ip_address"):
                asset.pop(field, None)
        prior = json.loads((directory / "policy.json").read_text())
        version_two = copy.deepcopy(demo_policy())
        version_two["identities"].pop("demo-agent", None)
        version_two["identities"].pop("demo-worker-other", None)
        old_tools = [
            name
            for name in TOOLS
            if (not name.startswith("inventory.") or name == "inventory.host")
            and name
            not in ("elk.rule_counts", "elk.case_counts", "elk.search", "workers.read", "workers.write")
        ]
        old_tools[5:5] = ["workers.modules", "workers.job"]
        for item in version_two["identities"].values():
            for grant in item["grants"]:
                grant["tools"] = old_tools
        version_two["assets"][0]["worker_job_ids"] = ["demo-upstream-job-1"]
        version_three = copy.deepcopy(demo_policy())
        version_three["identities"].pop("demo-agent", None)
        version_three["identities"].pop("demo-worker-other", None)
        version_four = copy.deepcopy(demo_policy())
        version_four["identities"].pop("demo-worker-other", None)
        version_five = copy.deepcopy(demo_policy())
        version_six = copy.deepcopy(demo_policy())
        version_seven = copy.deepcopy(demo_policy())
        version_eight = copy.deepcopy(demo_policy())
        version_nine = copy.deepcopy(demo_policy())
        # Templates three to five were shipped before elk.search existed, six before workers.read,
        # seven before workers.write, eight before demo-secops / demo-soc, and nine before demo-po.
        for version in (
            legacy,
            version_two,
            version_three,
            version_four,
            version_five,
            version_six,
            version_seven,
            version_eight,
        ):
            version["identities"].pop("demo-secops", None)
            version["identities"].pop("demo-soc", None)
        for version in (
            legacy,
            version_two,
            version_three,
            version_four,
            version_five,
            version_six,
            version_seven,
            version_eight,
            version_nine,
        ):
            version["identities"].pop("demo-po", None)
        newer = {
            id(version_six): ("workers.read", "workers.write"),
            id(version_seven): ("workers.write",),
        }
        for version in (version_three, version_four, version_five, version_six, version_seven):
            removed = newer.get(id(version), ("elk.search", "workers.read", "workers.write"))
            for item in version["identities"].values():
                for grant in item["grants"]:
                    grant["tools"] = [name for name in grant["tools"] if name not in removed]
        shipped = (
            legacy,
            version_two,
            version_three,
            version_four,
            version_five,
            version_six,
            version_seven,
            version_eight,
            version_nine,
        )
        if prior in shipped:
            (directory / "policy.json").write_text(json.dumps(demo_policy(), indent=2))
    for name in ("analyst", "worker", "other", "po", "secops", "soc", "agent", "worker-other"):
        token = jwt.encode(
            {
                "sub": f"demo-{name}",
                "iss": DEMO_ISSUER,
                "aud": "kubbiai",
                "iat": int(time.time()),
                "exp": int(time.time()) + 3600,
            },
            key,
            algorithm="RS256",
            headers={"kid": "kubbiai-demo"},
        )
        path = directory / f"{name}.token"
        path.touch(mode=0o600, exist_ok=True)
        os.chmod(path, 0o600)
        path.write_text(token)
    store = Store(demo_settings(directory))
    store.initialize()
    store.engine.dispose()
    from kubbiai.opencode_setup import setup_opencode_demo

    setup_opencode_demo(directory)
    return {"mode": "demo", "directory": str(directory.resolve()), "tokens_expire_in_seconds": 3600}
