"""Knowledge and first access against a real PostgreSQL (the production database).

Runs when `KUBBI_TEST_POSTGRES_URL` points to a server where it may create and drop databases,
e.g. `postgresql+psycopg://postgres:<senha>@127.0.0.1:5432/postgres`; each test gets its own
database. Without pgvector the index is text only, and this is checked too.
"""

import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url, select

from kubbiai.platform.shared.adapters.audit import events
from tests.conftest import edit_policy
from tests.platform_fixtures import API, ORIGIN, OTHER, THIRD, build_env
from tests.test_platform_knowledge_eval import EVAL, measure

SERVER = os.environ.get("KUBBI_TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not SERVER, reason="KUBBI_TEST_POSTGRES_URL not set")
K = "/knowledge"
DOC = """# Runbook Ransomware

Resposta a incidentes de ransomware.

## Contenção

Isolar o host pelo EDR; não desligar a máquina.

## Erradicação

Fechar o vetor (CVE-2024-3400 no GlobalProtect) e remover persistências.

## Exceções

O scanner 172.16.40.10 fica fora das regras.
"""


@pytest.fixture
def database():
    admin = create_engine(SERVER, isolation_level="AUTOCOMMIT")
    name = "kubbiai_test_" + secrets.token_hex(4)
    with admin.connect() as c:
        c.exec_driver_sql(f"CREATE DATABASE {name}")
    yield make_url(SERVER).set(database=name).render_as_string(hide_password=False)
    with admin.connect() as c:
        c.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
    admin.dispose()


@pytest.fixture
def pg(environment, database):
    env = build_env(environment, database_url=database)
    env.gateway.store.initialize()  # what `gateway-migrate` does in production
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        yield env


def hits(env, subject, q, mode="hybrid"):
    found = env.get(subject, K + "/search", params={"q": q, "mode": mode, "limit": 5}).json()["data"]
    return [h["section_path"] for h in found]


def test_accents_and_identifiers_match_on_postgres(pg):
    created = pg.post(
        OTHER,
        K + "/resources",
        {"kind": "document", "title": "Runbook Ransomware", "scope": "personal", "content_md": DOC},
    )
    assert created.status_code == 201
    pg.settle()
    # The same normalization on both sides: with or without accents, the section is found.
    for question in ("Como é a contenção?", "contencao", "CONTENÇÃO do host"):
        assert hits(pg, OTHER, question, "text")[0] == "Runbook Ransomware › Contenção", question
    assert hits(pg, OTHER, "erradicação", "text")[0] == "Runbook Ransomware › Erradicação"
    # Identifiers are phrases: the parts in order, single digits included.
    assert hits(pg, OTHER, "CVE-2024-3400", "text") == ["Runbook Ransomware › Erradicação"]
    assert hits(pg, OTHER, "172.16.40.10", "text") == ["Runbook Ransomware › Exceções"]
    assert hits(pg, OTHER, "CVE-2024-3401", "text") == []
    # Access tokens filter before ranking; GIN indexes back them.
    assert hits(pg, THIRD, "contenção", "text") == []
    with pg.gateway.store.engine.connect() as c:
        indexes = set(
            c.exec_driver_sql(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'platform_knowledge_chunks'"
            ).scalars()
        )
    assert {
        "platform_knowledge_chunks_acl",
        "platform_knowledge_chunks_facets",
        "platform_knowledge_chunks_tsv",
    } <= indexes
    grep = pg.get(OTHER, K + "/grep", params={"q": "cve-2024-3400"}).json()["data"]
    assert [g["anchor"] for g in grep] == ["erradicacao"]
    if not pg.platform.knowledge_index.vectors:
        # Without pgvector: text only, and the vector mode answers nothing instead of failing.
        assert hits(pg, OTHER, "contenção", "vector") == []
        assert hits(pg, OTHER, "contenção")[0] == "Runbook Ransomware › Contenção"


def test_first_access_in_parallel_on_postgres(environment, database):
    fresh = [f"demo-first-{n}" for n in range(3)]

    def add(policy):
        for subject in fresh:
            policy["identities"][subject] = json.loads(json.dumps(policy["identities"][OTHER]))

    edit_policy(environment, add)
    env = build_env(environment, database_url=database)
    env.gateway.store.initialize()
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        calls = [(s, p) for s in fresh for p in ["/teams", "/me", "/cards", "/org"] * 3]
        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            statuses = list(pool.map(lambda call: env.get(*call).status_code, calls))
        assert set(statuses) == {200}, statuses
        with env.gateway.store.engine.connect() as c:
            created = c.execute(select(events.c.actor).where(events.c.type == "person_created")).scalars()
            assert sorted(created) == fresh


def test_evaluation_on_postgres(pg, record_property):
    spec = json.loads((EVAL / "questions.json").read_text())
    ids = {}
    for name, title in spec["documents"].items():
        created = pg.client.post(
            API + K + "/resources",
            files={"file": (name, (EVAL / name).read_bytes())},
            data={"kind": "document", "title": title, "scope": "personal"},
            headers=pg.headers(OTHER),
        )
        ids[name] = created.json()["id"]
    pg.settle()
    general, _ = measure(pg, spec, ids, spec["questions"])
    identifiers, _ = measure(pg, spec, ids, spec["identifiers"], top_k=1)
    record_property("knowledge_eval_postgres", {"general": general, "identifiers": identifiers})
    print(
        f"\nknowledge_eval postgres (vetores={pg.platform.knowledge_index.vectors}): {general} {identifiers}"
    )
    assert general["text"] >= 0.8 and identifiers["text"] >= 0.9


def test_work_items_on_postgres(pg):
    """Keys from the sequence under parallel creation, transitions, history and search."""
    from tests.platform_fixtures import ADMIN, organization

    org = organization(pg)
    secops = org["secops"]["id"]

    def create(n):
        body = {
            "type": "support",
            "title": f"Item {n}",
            "team_id": secops,
            "fields": {"datacenter": ["zone-2"]},
        }
        return pg.post(OTHER, "/work/items", body).json()["key"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        keys = list(pool.map(create, range(8)))
    assert sorted(keys) == sorted(f"SECOPS-{n}" for n in range(1, 9))
    moved = pg.post(OTHER, f"/work/items/{keys[0]}/transitions", {"to_status": "priorizado"})
    assert moved.status_code == 200 and moved.json()["status"] == "priorizado"
    history = pg.get(OTHER, f"/work/items/{keys[0]}/history").json()
    assert history["changes"][0]["field"] == "status" and history["periods"][-1]["value"] == "priorizado"
    tree = {"field": "cf.datacenter", "operator": "has_any", "value": ["zone-2"]}
    found = pg.post(ADMIN, "/work/items/search", {"filter": tree, "limit": 5}).json()
    assert found["total"] == 8 and len(found["data"]) == 5 and found["next_cursor"] == "5"


def test_work_onda_b_on_postgres(pg):
    """Sprint carry-over, intake, a rule, an SLA clock and a recurrence, on PostgreSQL."""
    import time

    from tests.platform_fixtures import ADMIN, API, organization

    org = organization(pg)
    secops = org["secops"]["id"]
    sprint = pg.post(ADMIN, "/work/sprints", {"team_id": secops, "name": "S1"}).json()
    key = pg.post(
        OTHER, "/work/items", {"type": "incident", "title": "Edge fora", "team_id": secops, "priority": 2}
    ).json()["key"]
    version = pg.get(OTHER, f"/work/items/{key}").json()["version"]
    headers = {**pg.headers(OTHER), "If-Match": f'"{version}"'}
    assert (
        pg.client.patch(
            API + f"/work/items/{key}", json={"sprint_id": sprint["id"]}, headers=headers
        ).status_code
        == 200
    )
    pg.post(ADMIN, f"/work/sprints/{sprint['id']}/start")
    closed = pg.post(
        ADMIN, f"/work/sprints/{sprint['id']}/complete", {"justifications": {key: "Depende do fornecedor"}}
    ).json()
    assert closed["snapshot"]["carried_items"] == 1
    rule = {
        "team_id": secops,
        "name": "rotula",
        "trigger": {"event": "comment_added"},
        "actions": [{"kind": "add_label", "label": "visto"}],
    }
    pg.post(ADMIN, "/work/rules", rule)
    policy = {"team_id": secops, "name": "Inc", "goals": {"2": {"resolution_minutes": 60}}}
    pg.post(ADMIN, "/work/sla/policies", policy)
    other = pg.post(
        OTHER, "/work/items", {"type": "incident", "title": "Edge lento", "team_id": secops, "priority": 2}
    ).json()["key"]
    pg.post(OTHER, f"/work/items/{other}/comments", {"body_md": "olhando"})
    pg.settle()
    detail = pg.get(OTHER, f"/work/items/{other}").json()
    assert detail["labels"] == ["visto"] and detail["sla"][0]["state"] == "running"
    assert pg.platform.sla.sweep(time.time() + 3601) == 1
    template = pg.post(
        ADMIN,
        "/work/templates",
        {"team_id": secops, "name": "T", "type": "reminder", "title": "Rodar backup"},
    ).json()
    pg.post(
        ADMIN,
        "/work/recurrences",
        {"template_id": template["id"], "schedule": {"every": "daily", "at": "06:00"}},
    )
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(lambda _: pg.platform.templates.run_due(time.time() + 2 * 86400), range(3))) == 1
