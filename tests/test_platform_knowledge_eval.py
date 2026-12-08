"""Retrieval quality on synthetic documents (runbooks, an OpenAPI spec, policies, a vulnerability
bulletin and a detection playbook): the right section must be in the top 5 for at least 90% of the
questions with the hybrid index. Text-only and vector-only are measured too, to record what the
fusion adds; SOC identifiers (CVE, MITRE, IPs, rule names) are a set of their own, measured at top 1."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from tests.platform_fixtures import API, ORIGIN, OTHER, build_env

EVAL = Path(__file__).parent / "fixtures" / "knowledge_eval"
K = "/knowledge"
MODES = ("hybrid", "text", "vector")


def correct(hit: dict, resource_id: int, path: str) -> bool:
    """The expected section, or one of its subsections."""
    found = hit["section_path"]
    return hit["resource_id"] == resource_id and (found == path or found.startswith(path + " › "))


def measure(env, spec, ids, questions, top_k=5) -> tuple[dict, dict]:
    rates, misses = {}, {}
    for mode in MODES:
        hits = 0
        for question in questions:
            path = spec["documents"][question["doc"]] + " › " + question["section"]
            top = env.get(OTHER, K + "/search", params={"q": question["q"], "limit": top_k, "mode": mode})
            if any(correct(h, ids[question["doc"]], path) for h in top.json()["data"]):
                hits += 1
            else:
                misses.setdefault(mode, []).append(question["q"])
        rates[mode] = round(hits / len(questions), 3)
    return rates, misses


def test_hybrid_search_finds_the_right_section(environment, record_property):
    spec = json.loads((EVAL / "questions.json").read_text())
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        ids = {}
        for name, title in spec["documents"].items():
            created = client.post(
                API + K + "/resources",
                files={"file": (name, (EVAL / name).read_bytes())},
                data={"kind": "document", "title": title, "scope": "personal"},
                headers=env.headers(OTHER),
            )
            assert created.status_code == 201, created.text
            ids[name] = created.json()["id"]
        env.settle()
        assert {env.get(OTHER, f"{K}/ingestion/{i}").json()["status"] for i in ids.values()} == {"ready"}
        general, missed = measure(env, spec, ids, spec["questions"])
        # An identifier names one thing: its section must come first.
        identifiers, missed_ids = measure(env, spec, ids, spec["identifiers"], top_k=1)
    record_property("knowledge_eval", {"general": general, "identifiers": identifiers})
    print(
        f"\nknowledge_eval: geral top-5 ({len(spec['questions'])}) {general}; "
        f"identificadores top-1 ({len(spec['identifiers'])}) {identifiers}; "
        f"falhas no híbrido: {missed.get('hybrid', []) + missed_ids.get('hybrid', [])}"
    )
    assert general["hybrid"] >= 0.9, missed.get("hybrid")
    assert identifiers["hybrid"] >= 0.9, missed_ids.get("hybrid")
