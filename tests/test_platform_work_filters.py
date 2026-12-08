"""The filter tree compiled to SQL answers exactly what the reference evaluator answers, on random
items and random trees (SQLite always; PostgreSQL when `KUBBI_TEST_POSTGRES_URL` is set)."""

import os
import random
import secrets
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url

from kubbiai.platform.work.domain import filters, rank
from tests.platform_fixtures import ADMIN, ORIGIN, OTHER, build_env, organization

SERVER = os.environ.get("KUBBI_TEST_POSTGRES_URL", "")
STATUSES = ["aberto", "priorizado", "em_andamento", "blocked", "concluido", "cancelado", "fantasma"]
LABELS = ["vpn", "mfa", "edge", "SOC", "Ação", "x_y"]
DATACENTERS = ["todos", "zone-8", "zone-1", "zone-2"]
TEXTS = ["Bloquear IP", "bloquear ip no EDGE", "Ação de contenção", "100% verde", "linha_um", ""]


def items(team_ids, rng):
    """Raw rows with every kind of value, including the empty ones."""
    rows = []
    ranks = rank.spread(60)
    for n in range(60):
        fields = {}
        if rng.random() < 0.7:
            fields["datacenter"] = rng.sample(DATACENTERS, rng.randint(0, 3))
        if rng.random() < 0.6:
            fields["peso_meta"] = rng.choice([0, 1, 2.5, 7])
        if rng.random() < 0.5:
            fields["item_de_meta"] = rng.random() < 0.5
        if rng.random() < 0.5:
            fields["area_solicitante"] = rng.choice(["security", "infra", "produto"])
        if rng.random() < 0.5:
            child = rng.choice([None, "gateway-correcao", "gateway-inovacao"])
            fields["natureza_demanda"] = {"parent": "gateway", "child": child}
        rows.append(
            {
                "key": f"EQ-{n + 1}",
                "title": rng.choice(TEXTS[:-1]) + f" {n}",
                "requirement": rng.choice(TEXTS),
                "team_id": rng.choice(team_ids),
                "requester": rng.choice([ADMIN, OTHER]),
                "stage": rng.choice(["requisito", "execucao", "dev"]),
                "type_key": rng.choice(["story", "bug", "support", "incident"]),
                "status": rng.choice(STATUSES),
                "pipeline": rng.random() < 0.3,
                "ancestor_ids": [],
                "priority": rng.choice([None, 1, 2, 3, 5]),
                "assignee": rng.choice([None, ADMIN, OTHER, ""]),
                "estimate": rng.choice([None, 0, 1, 3, 8]),
                "start_date": rng.choice([None, "2026-11-01", "2026-12-01"]),
                "due_date": rng.choice([None, "2026-11-20", "2026-12-15", "2027-01-10"]),
                "flagged": rng.choice([None, True, False]),
                "labels": rng.sample(LABELS, rng.randint(0, 3)),
                "components": rng.choice([[], ["firewall"], ["firewall", "vpn"]]),
                "fields": fields,
                "rank": ranks[n],
                "sprint_id": rng.choice([None, 1, 2]),
                "intake": rng.choice([None, None, "pending", "accepted"]),
            }
        )
    return rows


def rule(rng, team_ids):
    choice = rng.randrange(18)
    if choice == 0:
        return {"field": "status", "operator": rng.choice(["eq", "neq"]), "value": rng.choice(STATUSES)}
    if choice == 1:
        return {
            "field": "status_category",
            "operator": rng.choice(["in", "nin"]),
            "value": rng.sample(["todo", "done", "in_progress", "triage", "cancelled"], 2),
        }
    if choice == 2:
        return {
            "field": "assignee",
            "operator": rng.choice(["eq", "neq", "is_empty", "is_not_empty"]),
            "value": rng.choice(["@me", OTHER]),
        }
    if choice == 3:
        return {
            "field": "priority",
            "operator": rng.choice(["gt", "lte", "in", "nin", "is_empty"]),
            "value": [1, 3] if rng.random() < 0.5 else 2,
        }
    if choice == 4:
        return {
            "field": "labels",
            "operator": rng.choice(["has_any", "has_all", "is_empty", "is_not_empty"]),
            "value": rng.sample(LABELS, 2),
        }
    if choice == 5:
        return {
            "field": "text",
            "operator": "contains",
            "value": rng.choice(["bloquear", "EDGE", "ação", "100%", "_um", "ip "]),
        }
    if choice == 6:
        return {
            "field": "due_date",
            "operator": rng.choice(["lt", "gte", "is_empty"]),
            "value": rng.choice(["today", "-10d", "+30d", "2026-12-15"]),
        }
    if choice == 7:
        return {
            "field": "cf.datacenter",
            "operator": rng.choice(["has_any", "has_all", "is_empty", "is_not_empty"]),
            "value": rng.sample(DATACENTERS, 2),
        }
    if choice == 8:
        return {
            "field": "cf.peso_meta",
            "operator": rng.choice(["gt", "lte", "eq", "neq", "is_empty"]),
            "value": rng.choice([0, 1, 2.5]),
        }
    if choice == 9:
        return {"field": "cf.item_de_meta", "operator": "eq", "value": rng.random() < 0.5}
    if choice == 10:
        return {
            "field": "cf.area_solicitante",
            "operator": rng.choice(["eq", "neq", "in", "nin", "is_empty"]),
            "value": ["security", "infra"] if rng.random() < 0.5 else "infra",
        }
    if choice == 11:
        return {
            "field": "cf.natureza_demanda",
            "operator": rng.choice(["eq", "in", "is_empty"]),
            "value": rng.choice(["gateway", "gateway-correcao", ["gateway-inovacao", "cloud"]]),
        }
    if choice == 12:
        return {
            "field": "team_id",
            "operator": rng.choice(["eq", "neq", "in"]),
            "value": team_ids if rng.random() < 0.3 else rng.choice(team_ids),
        }
    if choice == 13:
        return {"field": "flagged", "operator": "eq", "value": rng.random() < 0.5}
    if choice == 14:
        return {"field": "estimate", "operator": rng.choice(["gte", "lt", "is_not_empty"]), "value": 3}
    if choice == 15:
        return {
            "field": "intake",
            "operator": rng.choice(["nin", "eq", "is_empty"]),
            "value": ["pending"] if rng.random() < 0.5 else "accepted",
        }
    if choice == 16:
        return {
            "field": "key",
            "operator": rng.choice(["in", "contains"]),
            "value": ["EQ-1", "EQ-7"] if rng.random() < 0.5 else "q-1",
        }
    return {
        "field": "sprint_id",
        "operator": rng.choice(["eq", "is_empty", "nin"]),
        "value": [1] if rng.random() < 0.5 else 2,
    }


def shaped(found: dict) -> dict:
    """Lists for the set operators, one value for the others."""
    value = found["value"]
    if found["operator"] in ("in", "nin", "has_any", "has_all"):
        return {**found, "value": value if isinstance(value, list) else [value]}
    return {**found, "value": value[0] if isinstance(value, list) else value}


def tree(rng, team_ids, depth=0):
    if depth < 2 and rng.random() < 0.5:
        return {
            "op": rng.choice(["and", "or"]),
            "rules": [tree(rng, team_ids, depth + 1) for _ in range(rng.randint(1, 3))],
        }
    return shaped(rule(rng, team_ids))


def check(env):
    org = organization(env)
    team_ids = [org["secops"]["id"], org["devsec"]["id"]]
    service = env.platform.items
    rng = random.Random(20261201)
    # One team with its own flow: `status_category` must follow each team's statuses.
    flow = env.get(ADMIN, "/work/config/workflow", params={"team_id": team_ids[1]}).json()
    statuses = [{**s, "category": "done"} if s["key"] == "blocked" else s for s in flow["statuses"]]
    body = {
        "team_id": team_ids[1],
        "name": "Próprio",
        "statuses": statuses,
        "transitions": flow["transitions"],
    }
    assert env.put(ADMIN, "/work/config/workflow", body).status_code == 200
    with env.platform.db.begin() as tx:
        for values in items(team_ids, rng):
            service.repo.insert_item(tx, values)
    rows = service.repo.visible_items(ADMIN, True, [])
    catalog = service.catalog()
    ctx = service.context(rows)
    evaluated = {r["id"]: service.evaluated(r, ctx) for r in rows}
    context = filters.Context(ADMIN, datetime.now(UTC).date(), {"EQ-1": rows[0]["id"]})
    categories = service.categories()
    partial = 0
    for _ in range(300):
        checked = filters.validate(tree(rng, team_ids), catalog)
        expected = {i for i, e in evaluated.items() if filters.matches(checked, e, catalog, context)}
        partial += 0 < len(expected) < len(evaluated)
        found, total = service.repo.search(
            subject=ADMIN,
            admin=True,
            team_ids=[],
            tree=checked,
            catalog=catalog,
            ctx=context,
            categories=categories,
            sort=[{"field": "rank", "dir": "asc"}],
        )
        assert {r["id"] for r in found} == expected and total == len(expected), checked
    assert partial > 150  # the trees really split the items, the comparison is not vacuous
    for sort in (
        [{"field": "due_date", "dir": "desc"}, {"field": "priority", "dir": "asc"}],
        [{"field": "title", "dir": "asc"}],
    ):
        order = filters.validate_sort(sort)
        found, _ = service.repo.search(
            subject=ADMIN,
            admin=True,
            team_ids=[],
            tree=None,
            catalog=catalog,
            ctx=context,
            categories=categories,
            sort=order,
        )
        assert [r["id"] for r in found] == [e["id"] for e in filters.ordered(list(evaluated.values()), order)]
    assert date.today()  # keeps the import honest for the relative-date rules


def test_sql_filters_match_the_reference_evaluator(environment):
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        check(env)


@pytest.mark.skipif(not SERVER, reason="KUBBI_TEST_POSTGRES_URL not set")
def test_sql_filters_match_on_postgres(environment):
    admin = create_engine(SERVER, isolation_level="AUTOCOMMIT")
    name = "harness_eq_" + secrets.token_hex(4)
    with admin.connect() as c:
        c.exec_driver_sql(f"CREATE DATABASE {name}")
    try:
        env = build_env(
            environment,
            database_url=make_url(SERVER).set(database=name).render_as_string(hide_password=False),
        )
        env.gateway.store.initialize()
        with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
            env.client = client
            check(env)
        env.gateway.store.engine.dispose()
    finally:
        with admin.connect() as c:
            c.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
        admin.dispose()
