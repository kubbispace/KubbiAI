import copy
import json

from kubbiai.demo import create_demo, demo_policy


def previous_policy():
    policy = copy.deepcopy(demo_policy())
    policy["identities"].pop("demo-agent", None)
    policy["identities"].pop("demo-worker-other", None)
    policy["identities"].pop("demo-po", None)
    policy["identities"].pop("demo-secops", None)
    policy["identities"].pop("demo-soc", None)
    old_tools = [
        "crowdstrike.host",
        "crowdstrike.alerts",
        "crowdstrike.vulnerabilities",
        "inventory.host",
        "cloudflare.ip_rule",
        "workers.modules",
        "workers.job",
        "elk.logs",
        "elk.alerts",
        "elk.rules",
        "elk.cases",
    ]
    for identity in policy["identities"].values():
        for grant in identity["grants"]:
            grant["tools"] = old_tools
    policy["assets"][0]["worker_job_ids"] = ["demo-upstream-job-1"]
    return policy


def test_unmodified_previous_demo_is_upgraded(tmp_path):
    (tmp_path / "policy.json").write_text(json.dumps(previous_policy()))
    create_demo(tmp_path)
    assert json.loads((tmp_path / "policy.json").read_text()) == demo_policy()


def test_operator_changes_are_preserved(tmp_path):
    old = previous_policy()
    old["assets"][0]["label"] = "Edited by operator"
    (tmp_path / "policy.json").write_text(json.dumps(old))
    create_demo(tmp_path)
    assert json.loads((tmp_path / "policy.json").read_text()) == old
