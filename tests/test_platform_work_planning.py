"""Work Onda B over HTTP: sprints with justified carry-over, reports from the history, intake with
an AI suggestion and decisions, automation rules with loop guards, SLA clocks, templates and
recurrences, epic and subtasks in listings, and who may do what."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.platform_fixtures import ADMIN, API, OTHER, THIRD, organization, platform  # noqa: F401

W = "/work"


@pytest.fixture
def work(platform):  # noqa: F811
    platform.org = organization(platform)  # SecOps: ADMIN po, OTHER dev; DevSec: THIRD tech lead
    return platform


def create(env, subject, **body):
    response = env.post(subject, W + "/items", {"type": "support", "title": "Liberar acesso VPN", **body})
    assert response.status_code == 201, response.text
    return response.json()


def patch(env, subject, key, body):
    version = env.get(subject, W + f"/items/{key}").json()["version"]
    headers = {**env.headers(subject), "If-Match": f'"{version}"'}
    response = env.client.patch(API + W + f"/items/{key}", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def move(env, subject, key, to, **body):
    return env.post(subject, W + f"/items/{key}/transitions", {"to_status": to, **body})


def test_sprints_carry_over_with_justification(work):
    secops = work.org["secops"]["id"]
    assert work.post(OTHER, W + "/sprints", {"team_id": secops, "name": "S1"}).status_code == 403
    first = work.post(
        ADMIN, W + "/sprints", {"team_id": secops, "name": "S1", "goal": "VPN", "capacity": 10}
    ).json()
    second = work.post(ADMIN, W + "/sprints", {"team_id": secops, "name": "S2"}).json()
    keys = [create(work, OTHER, team_id=secops, title=f"Item {n}", estimate=n + 1)["key"] for n in range(2)]
    for key in keys:
        # The item says which sprint it is in, so the item page's picker shows it.
        assert patch(work, OTHER, key, {"sprint_id": first["id"]})["sprint_id"] == first["id"]
    assert work.get(OTHER, W + f"/items/{keys[0]}").json()["sprint_id"] == first["id"]
    keys.append(create(work, OTHER, team_id=secops, title="Item 2", estimate=3, sprint_id=first["id"])["key"])
    backlog = work.get(OTHER, W + "/backlog", params={"team_id": secops}).json()
    assert [s["name"] for s in backlog["sprints"]] == ["S1", "S2"] and backlog["sprints"][0]["points"] == 6.0
    started = work.post(ADMIN, W + f"/sprints/{first['id']}/start").json()
    assert started["state"] == "active" and started["committed"] == 6.0
    assert work.post(ADMIN, W + f"/sprints/{second['id']}/start").json() == {
        "detail": "sprint_already_active"
    }
    move(work, OTHER, keys[0], "concluido")
    body = {
        "unfinished": "sprint",
        "target_sprint_id": second["id"],
        "justifications": {keys[1]: "Aguardando fornecedor"},
    }
    assert work.post(ADMIN, W + f"/sprints/{first['id']}/complete", body).json() == {
        "detail": f"justification_required:{keys[2]}"
    }
    body["justifications"][keys[2]] = "Mudança de prioridade do SOC"
    closed = work.post(ADMIN, W + f"/sprints/{first['id']}/complete", body).json()
    assert (
        closed["state"] == "closed"
        and closed["snapshot"]["completed"] == 1.0
        and closed["snapshot"]["carried_items"] == 2
    )
    carried = work.get(OTHER, W + f"/items/{keys[2]}").json()
    assert carried["fields"]["justificativa_transbordo"] == "Mudança de prioridade do SOC"
    history = [c["field"] for c in work.get(OTHER, W + f"/items/{keys[2]}/history").json()["changes"]]
    assert {"carry_over", "sprint_id", "fields.justificativa_transbordo"} <= set(history)
    moved = work.post(
        OTHER,
        W + "/items/search",
        {"filter": {"field": "sprint_id", "operator": "eq", "value": second["id"]}},
    ).json()
    assert {i["key"] for i in moved["data"]} == {keys[1], keys[2]}
    # Reports come from the history: the velocity of S1 and its burndown.
    velocity = work.get(OTHER, W + "/reports/velocity", params={"team_id": secops}).json()
    assert velocity == {
        "sprints": [{"id": first["id"], "name": "S1"}],
        "committed": [6.0],
        "completed": [1.0],
    }
    chart = work.get(OTHER, W + "/reports/burndown", params={"sprint_id": first["id"]}).json()
    assert (
        chart["scope"][-1] == 6.0
        and chart["remaining"][-1] == 5.0
        and len(chart["days"]) == len(chart["ideal"])
    )
    assert work.get(THIRD, W + "/reports/burndown", params={"sprint_id": first["id"]}).status_code == 404


def test_flow_reports_from_periods(work):
    secops = work.org["secops"]["id"]
    keys = [create(work, OTHER, team_id=secops, type=t)["key"] for t in ("support", "support", "incident")]
    move(work, OTHER, keys[0], "em_andamento")
    move(work, OTHER, keys[0], "concluido")
    move(work, OTHER, keys[2], "concluido")
    move(work, OTHER, keys[1], "blocked")
    cfd = work.get(OTHER, W + "/reports/cfd", params={"team_id": secops}).json()
    last = {s["status"]: s["values"][-1] for s in cfd["series"]}
    assert last["concluido"] == 2 and last["blocked"] == 1 and len(cfd["days"]) == 30
    cycle = work.get(OTHER, W + "/reports/cycle-time", params={"team_id": secops}).json()
    by_type = {t["type"]: t for t in cycle["by_type"]}
    assert by_type["support"]["count"] == 1 and by_type["incident"]["cycle"]["avg"] is None
    throughput = work.get(
        OTHER, W + "/reports/throughput", params={"team_id": secops, "bucket": "day"}
    ).json()
    assert sum(throughput["values"]) == 2 and throughput["by_type"]["incident"][-1] == 1
    assert work.get(THIRD, W + "/reports/cfd", params={"team_id": secops}).status_code == 404


def test_intake_suggests_and_people_decide(work):
    secops = work.org["secops"]["id"]
    existing = create(
        work,
        OTHER,
        team_id=secops,
        title="Portal fora do ar no ZONE1",
        description_md="clientes sem acesso ao portal",
    )
    form = {
        "team_id": secops,
        "name": "SOC New Reqs",
        "type": "support",
        "fields": [{"field": "description_md", "required": True}, {"field": "cf.datacenter"}],
    }
    assert work.post(OTHER, W + "/intake/forms", form).status_code == 403
    form = work.post(ADMIN, W + "/intake/forms", form).json()
    assert work.post(THIRD, W + f"/intake/forms/{form['id']}/submit", {"title": "Pedido"}).json() == {
        "detail": "field_required:description_md"
    }
    request = {
        "title": "URGENT: portal outage in Zone 2",
        "description_md": "Clientes sem acesso ao portal desde 9h.",
    }
    asked = work.post(THIRD, W + f"/intake/forms/{form['id']}/submit", request).json()
    assert asked["intake"] == "pending" and asked["reporter"] == THIRD
    work.settle()
    # Pending requests stay out of lists and boards; the team sees them in its queue.
    listed = work.post(
        OTHER, W + "/items/search", {"filter": {"field": "team_id", "operator": "eq", "value": secops}}
    ).json()
    assert asked["key"] not in {i["key"] for i in listed["data"]}
    (entry,) = work.get(OTHER, W + "/intake", params={"team_id": secops}).json()["data"]
    suggestion = entry["suggestion"]
    assert (
        suggestion["type"] == "incident"
        and suggestion["priority"] == 1
        and suggestion["source"] == "heuristic"
    )
    assert (
        suggestion["fields"] == {"datacenter": ["zone-2"]}
        and suggestion["duplicates"][0]["key"] == existing["key"]
    )
    assert work.post(OTHER, W + f"/intake/{asked['key']}/accept", {}).status_code == 403
    accepted = work.post(
        ADMIN, W + f"/intake/{asked['key']}/accept", {"type": "incident", "priority": 1}
    ).json()
    assert (accepted["type"], accepted["priority"], accepted["status"], accepted["intake"]) == (
        "incident",
        1,
        "tarefas_pendentes",
        "accepted",
    )
    assert work.post(ADMIN, W + f"/intake/{asked['key']}/accept", {}).json() == {"detail": "not_pending"}
    other = work.post(
        THIRD, W + f"/intake/forms/{form['id']}/submit", {**request, "title": "Portal fora do ar de novo"}
    ).json()
    merged = work.post(ADMIN, W + f"/intake/{other['key']}/merge", {"target_key": existing["key"]}).json()
    assert merged["intake"] == "merged" and merged["status"] == "cancelado"
    assert [(link["label"], link["key"]) for link in merged["links"]] == [("duplica", existing["key"])]
    third = work.post(
        THIRD, W + f"/intake/forms/{form['id']}/submit", {**request, "title": "Pedido sem escopo"}
    ).json()
    refused = work.post(
        ADMIN, W + f"/intake/{third['key']}/reject", {"reason": "Fora do escopo do SOC"}
    ).json()
    assert (refused["intake"], refused["status"]) == ("rejected", "rejeitada")
    # The requester sees the decision on their own request.
    titles = [n["title"] for n in work.get(THIRD, "/notifications").json()["data"]]
    assert f"{third['key']}: solicitação recusada" in titles


def test_rules_act_as_the_team_and_stop_loops(work):
    secops = work.org["secops"]["id"]
    rule = {
        "team_id": secops,
        "name": "Escala bloqueados",
        "trigger": {"event": "status_changed", "to_status": "blocked"},
        "condition": {"field": "priority", "operator": "lte", "value": 2},
        "actions": [
            {"kind": "assign", "to": "@reporter"},
            {"kind": "add_label", "label": "bloqueado"},
            {"kind": "comment", "body": "Bloqueio registrado pela automação."},
        ],
    }
    assert work.post(OTHER, W + "/rules", rule).status_code == 403
    saved = work.post(ADMIN, W + "/rules", rule).json()
    urgent = create(work, OTHER, team_id=secops, priority=2)["key"]
    calm = create(work, OTHER, team_id=secops, priority=4)["key"]
    for key in (urgent, calm):
        move(work, OTHER, key, "blocked")
    work.settle()
    item = work.get(OTHER, W + f"/items/{urgent}").json()
    assert item["assignee"] == OTHER and item["labels"] == ["bloqueado"]
    comments = work.get(OTHER, W + f"/items/{urgent}/comments").json()["data"]
    assert comments[-1]["author"] == f"automation:{saved['id']}"
    sources = {c["source"] for c in work.get(OTHER, W + f"/items/{urgent}/history").json()["changes"]}
    assert "automation" in sources
    assert work.get(OTHER, W + f"/items/{calm}").json()["labels"] == []
    runs = work.get(OTHER, W + f"/rules/{saved['id']}/runs").json()["data"]
    assert [(r["key"], r["status"]) for r in runs] == [(urgent, "ok")]
    assert work.post(OTHER, W + f"/rules/{saved['id']}/test", {"key": calm}).json()["matches"] is False
    # Two rules that feed each other stop at the depth limit, and say so.
    echoes = []
    for name in ("eco A", "eco B"):
        echo = {
            "team_id": secops,
            "name": name,
            "trigger": {"event": "comment_added"},
            "actions": [{"kind": "comment", "body": name}],
        }
        echoes.append(work.post(ADMIN, W + "/rules", echo).json()["id"])
    loop = create(work, OTHER, team_id=secops)["key"]
    work.post(OTHER, W + f"/items/{loop}/comments", {"body_md": "Começo"})
    work.settle()
    reasons = [
        r["reason"]
        for rule_id in echoes
        for r in work.get(ADMIN, W + f"/rules/{rule_id}/runs").json()["data"]
        if r["key"] == loop
    ]
    # The person, then two echoes per level until depth 3: 1 + 2 + 2 + 2, never more.
    assert "loop_depth" in reasons and len(work.get(OTHER, W + f"/items/{loop}/comments").json()["data"]) == 7
    for rule_id in echoes:
        version = work.get(ADMIN, W + "/rules", params={"team_id": secops}).json()["data"]
        current = next(r for r in version if r["id"] == rule_id)["version"]
        headers = {**work.headers(ADMIN), "If-Match": f'"{current}"'}
        assert (
            work.client.patch(
                API + W + f"/rules/{rule_id}", json={"enabled": False}, headers=headers
            ).status_code
            == 200
        )
    # A rule never cancels a pipeline item: that is the reviewers' reject.
    reject = {
        "team_id": secops,
        "name": "cancela",
        "trigger": {"event": "comment_added"},
        "actions": [{"kind": "transition", "to_status": "cancelado"}],
    }
    reject = work.post(ADMIN, W + "/rules", reject).json()
    card = work.post(
        OTHER, "/cards", {"title": "Rotação", "requirement": "Rotacionar chaves do edge.", "team_id": secops}
    ).json()
    work.settle()
    work.post(OTHER, W + f"/items/{card['key']}/comments", {"body_md": "oi"})
    work.settle()
    (run,) = work.get(ADMIN, W + f"/rules/{reject['id']}/runs").json()["data"]
    assert (
        run["status"] == "failed" and work.get(OTHER, f"/cards/{card['key']}").json()["stage"] != "cancelado"
    )


def test_sla_clocks_pause_and_alarm(work):
    secops = work.org["secops"]["id"]
    policy = {
        "team_id": secops,
        "name": "Incidentes",
        "goals": {"2": {"first_response_minutes": 30, "resolution_minutes": 120}},
        "warn_before_minutes": 20,
    }
    assert work.post(OTHER, W + "/sla/policies", policy).status_code == 403
    assert work.post(ADMIN, W + "/sla/policies", policy).status_code == 201
    key = create(work, THIRD, team_id=secops, type="incident", priority=2, title="Ataque no edge")["key"]
    work.settle()
    clocks = {c["metric"]: c for c in work.get(OTHER, W + f"/items/{key}").json()["sla"]}
    assert clocks["first_response"]["state"] == clocks["resolution"]["state"] == "running"
    work.post(OTHER, W + f"/items/{key}/comments", {"body_md": "Estamos olhando."})
    move(work, OTHER, key, "blocked")
    work.settle()
    clocks = {c["metric"]: c for c in work.get(OTHER, W + f"/items/{key}").json()["sla"]}
    assert clocks["first_response"]["state"] == "met" and clocks["resolution"]["state"] == "paused"
    move(work, OTHER, key, "em_andamento")
    work.settle()
    sweep = work.platform.sla.sweep
    assert sweep(time.time() + 105 * 60) == 1  # 15 minutes left: warned once
    assert sweep(time.time() + 106 * 60) == 0
    assert sweep(time.time() + 125 * 60) == 1  # breached
    clocks = {c["metric"]: c for c in work.get(OTHER, W + f"/items/{key}").json()["sla"]}
    assert clocks["resolution"]["state"] == "breached"
    titles = [n["title"] for n in work.get(ADMIN, "/notifications").json()["data"]]
    assert (
        f"{key}: SLA de resolução vence em breve" in titles and f"{key}: SLA de resolução estourado" in titles
    )
    board = work.get(OTHER, W + "/sla", params={"team_id": secops}).json()["data"]
    assert [(c["key"], c["metric"], c["state"]) for c in board] == [(key, "resolution", "breached")]


def test_templates_recurrences_and_listing_shapes(work):
    secops = work.org["secops"]["id"]
    template = {
        "team_id": secops,
        "name": "Revisão de acessos",
        "type": "story",
        "title": "Revisão trimestral de acessos",
        "labels": ["acessos"],
        "due_in_days": 7,
        "children": [
            {"type": "subtask", "title": "Exportar acessos"},
            {"type": "subtask", "title": "Validar com gestores"},
        ],
    }
    assert work.post(OTHER, W + "/templates", template).status_code == 403
    saved = work.post(ADMIN, W + "/templates", template).json()
    epic = create(work, OTHER, type="epic", title="Conformidade", team_id=secops)["key"]
    story = work.post(OTHER, W + f"/templates/{saved['id']}/instantiate", {"parent_key": epic}).json()
    assert story["labels"] == ["acessos"] and len(story["children"]) == 2 and story["due_date"]
    move(work, OTHER, story["children"][0]["key"], "concluido")
    found = work.post(
        OTHER, W + "/items/search", {"filter": {"field": "key", "operator": "eq", "value": story["key"]}}
    ).json()["data"][0]
    assert found["epic"] == {"key": epic, "title": "Conformidade"} and found["subtasks"] == {
        "total": 2,
        "done": 1,
    }
    recurrence = work.post(
        ADMIN, W + "/recurrences", {"template_id": saved["id"], "schedule": {"every": "daily", "at": "08:00"}}
    ).json()
    assert recurrence["next_run_at"]
    later = time.time() + 2 * 86400
    with ThreadPoolExecutor(max_workers=4) as pool:
        created = sum(pool.map(lambda _: work.platform.templates.run_due(later), range(4)))
    assert created == 1  # one run per schedule, whatever the number of replicas
    runs = work.post(
        ADMIN,
        W + "/items/search",
        {"filter": {"field": "text", "operator": "contains", "value": "Revisão trimestral de acessos —"}},
    ).json()
    assert runs["total"] == 1 and runs["data"][0]["reporter"] == ADMIN
