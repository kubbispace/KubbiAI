"""Work v3 over HTTP: schema and demo seed, items with hierarchy, keys and custom fields, optimistic
versions, flows that never skip a gate, views and boards, comments and mentions, links,
attachments, bulk edit, cross-team authorization and the `/cards` facade."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from kubbiai.platform.work.adapters.migration import upgrade_items
from tests.platform_fixtures import (  # noqa: F401 - fixtures
    ADMIN,
    API,
    ORIGIN,
    OTHER,
    THIRD,
    build_env,
    organization,
    platform,
)

W = "/work"


@pytest.fixture
def work(platform):  # noqa: F811
    platform.org = organization(platform)
    return platform


def create(env, subject, **body):
    response = env.post(subject, W + "/items", {"type": "support", "title": "Liberar acesso VPN", **body})
    assert response.status_code == 201, response.text
    return response.json()


def patch(env, subject, key, body, version):
    headers = {**env.headers(subject), **({"If-Match": f'"{version}"'} if version is not None else {})}
    return env.client.patch(API + W + f"/items/{key}", json=body, headers=headers)


def move(env, subject, key, to, **body):
    return env.post(subject, W + f"/items/{key}/transitions", {"to_status": to, **body})


def search(env, subject, tree=None, **body):
    return env.post(subject, W + "/items/search", {"filter": tree, **body}).json()


def test_schema_and_demo_seed_without_items(work):
    schema = work.get(OTHER, W + "/schema").json()
    types = {t["key"]: t for t in schema["types"]}
    assert types["story"]["pipeline"] and types["bug"]["pipeline"] and not types["incident"]["pipeline"]
    assert [types[k]["level"] for k in ("project", "epic", "story", "subtask")] == [2, 1, 0, -1]
    assert [s["name"] for s in schema["workflow"]["statuses"]][-3:] == ["Done", "Rejected", "Cancelled"]
    fields = {f["key"]: f for f in schema["fields"]}
    assert set(fields) == {
        "natureza_demanda",
        "area_solicitante",
        "times_envolvidos",
        "datacenter",
        "tipo_demanda",
        "item_de_meta",
        "peso_meta",
        "justificativa_transbordo",
    }
    assert fields["natureza_demanda"]["kind"] == "cascade" and fields["peso_meta"]["kind"] == "number"
    assert schema["filter"]["fields"]["cf.datacenter"] == "list"
    # The demo has no fake work: nothing until people create it.
    assert search(work, ADMIN)["total"] == 0


def test_items_keys_hierarchy_and_custom_fields(work):
    secops = work.org["secops"]["id"]
    epic = create(work, OTHER, type="epic", title="Endurecer VPN", team_id=secops)
    assert epic["key"] == "SECOPS-1" and epic["status"] == "aberto" and epic["reporter"] == OTHER
    story = create(
        work,
        OTHER,
        type="story",
        title="MFA na VPN",
        product_id=work.org["soc"]["id"],
        parent_key=epic["key"],
        fields={
            "datacenter": ["zone-2", "zone-5"],
            "natureza_demanda": {"parent": "gateway", "child": "gateway-inovacao"},
        },
        labels=["vpn", "mfa"],
        priority=2,
    )
    assert story["key"] == "SOC-1" and story["parent_key"] == epic["key"] and not story["pipeline"]
    assert story["fields"]["datacenter"] == ["zone-2", "zone-5"]
    subtask = create(
        work, OTHER, type="subtask", title="Política no IdP", team_id=secops, parent_key=story["key"]
    )
    assert subtask["ancestor_keys"] == [epic["key"], story["key"]]
    bad = work.post(
        OTHER, W + "/items", {"type": "epic", "title": "x", "team_id": secops, "parent_key": story["key"]}
    )
    assert bad.json() == {"detail": "parent_level"}
    bad = work.post(
        OTHER,
        W + "/items",
        {"type": "support", "title": "x", "team_id": secops, "fields": {"datacenter": ["marte"]}},
    )
    assert bad.json() == {"detail": "invalid_option:datacenter"}
    assert work.post(OTHER, W + "/items", {"type": "support", "title": "x"}).json() == {
        "detail": "team_required"
    }
    # Children and progress: the epic counts its story; the story its subtask.
    assert [c["key"] for c in work.get(OTHER, W + f"/items/{epic['key']}").json()["children"]] == [
        story["key"]
    ]
    move(work, OTHER, subtask["key"], "concluido")
    assert work.get(OTHER, W + f"/items/{story['key']}").json()["progress"] == 100
    # Everything under the epic, by the subtree filter.
    under = search(work, OTHER, {"field": "ancestor", "operator": "eq", "value": epic["key"]})
    assert {i["key"] for i in under["data"]} == {story["key"], subtask["key"]}
    # The tech lead sets the team's prefix; keys already given never change.
    devsec = work.org["devsec"]["id"]
    assert (
        work.put(OTHER, W + "/config/settings", {"team_id": devsec, "key_prefix": "SEG"}).status_code == 403
    )
    assert work.put(THIRD, W + "/config/settings", {"team_id": devsec, "key_prefix": "SOC"}).json() == {
        "detail": "key_prefix_taken"
    }
    assert (
        work.put(THIRD, W + "/config/settings", {"team_id": devsec, "key_prefix": "SEG"}).status_code == 200
    )
    assert create(work, THIRD, team_id=devsec)["key"] == "SEG-1"


def test_parallel_creation_never_repeats_a_key(work):
    secops = work.org["secops"]["id"]
    with ThreadPoolExecutor(max_workers=10) as pool:
        keys = list(
            pool.map(lambda n: create(work, OTHER, team_id=secops, title=f"Item {n}")["key"], range(10))
        )
    assert sorted(keys) == sorted(f"SECOPS-{n}" for n in range(1, 11)), sorted(
        keys, key=lambda k: int(k.split("-")[1])
    )


def test_edits_need_the_version_and_are_journaled(work):
    key = create(work, OTHER, team_id=work.org["secops"]["id"])["key"]
    assert patch(work, OTHER, key, {"priority": 1}, None).status_code == 428
    first = patch(work, OTHER, key, {"priority": 1, "assignee": ADMIN, "labels": ["vpn"]}, 1)
    assert first.status_code == 200 and first.headers["etag"] == '"2"' and first.json()["version"] == 2
    stale = patch(work, ADMIN, key, {"priority": 5}, 1)
    assert stale.status_code == 412 and stale.json()["current"]["priority"] == 1
    patch(work, ADMIN, key, {"labels": ["vpn", "mfa"], "fields": {"peso_meta": 3}}, 2)
    history = work.get(OTHER, W + f"/items/{key}/history").json()
    fields = [c["field"] for c in history["changes"]]
    assert set(fields[:2]) == {"labels", "fields.peso_meta"} and {"priority", "assignee", "created"} <= set(
        fields
    )
    labels = next(c for c in history["changes"] if c["field"] == "labels")
    assert (
        labels["added"] == ["mfa"] and labels["source"] == "ui" and labels["actor_person"]["subject"] == ADMIN
    )
    assert {(p["dimension"], p["value"]) for p in history["periods"]} >= {
        ("status", "aberto"),
        ("assignee", ADMIN),
    }
    # The new assignee was told and now watches the item.
    titles = [n["title"] for n in work.get(ADMIN, "/notifications").json()["data"]]
    assert f"{key}: atribuído a você" in titles
    assert ADMIN in {w["subject"] for w in work.get(OTHER, W + f"/items/{key}/watchers").json()["data"]}


def test_flows_follow_the_team_and_never_skip_gates(work):
    devsec = work.org["devsec"]["id"]
    card = work.post(
        OTHER,
        "/cards",
        {
            "title": "Rotacionar chaves",
            "requirement": "Rotacionar as chaves do gateway a cada 90 dias.",
            "team_id": devsec,
        },
    ).json()
    work.settle()
    key = card["key"]
    item = work.get(THIRD, W + f"/items/{key}").json()
    assert item["pipeline"] and item["stage"] == "revisao" and item["status"] == "planejamento"
    blocked = {t["to"]: t for t in item["transitions"]}
    assert not blocked["em_andamento"]["allowed"] and blocked["em_andamento"]["reason"] == "gate:revisao"
    assert move(work, THIRD, key, "concluido").json() == {"detail": "gate:revisao"}
    assert move(work, THIRD, key, "blocked").status_code == 200
    assert move(work, THIRD, key, "planejamento").status_code == 200
    # The gate moves the stage; the status follows the team's flow.
    assert work.post(THIRD, W + f"/items/{key}/actions", {"action": "approve_spec"}).status_code == 200
    work.settle()
    item = work.get(THIRD, W + f"/items/{key}").json()
    assert (item["stage"], item["status"]) == ("execucao", "em_andamento")
    stages = [
        c for c in work.get(THIRD, W + f"/items/{key}/history").json()["changes"] if c["field"] == "stage"
    ]
    assert stages[0]["new"] == "execucao" and stages[0]["source"] == "gate"
    # Cancelling is the pipeline's reject: a dev cannot, the tech lead can with a comment.
    options = {t["to"]: t for t in work.get(OTHER, W + f"/items/{key}").json()["transitions"]}
    assert not options["rejeitada"]["allowed"] and options["rejeitada"]["reason"] == "transition_role"
    assert move(work, OTHER, key, "rejeitada", comment="fora").status_code == 403
    assert move(work, THIRD, key, "rejeitada").json() == {"detail": "comment_required"}
    done = move(work, THIRD, key, "rejeitada", comment="Substituído pelo cofre")
    assert (done.json()["stage"], done.json()["status"]) == ("cancelado", "rejeitada")
    assert work.get(THIRD, f"/cards/{key}").json()["stage"] == "cancelado"
    # A story outside the pipeline follows only the matrix, and enters the pipeline on request.
    story = create(work, OTHER, type="story", title="Inventário de chaves", team_id=devsec)
    assert work.get(OTHER, "/cards").json()["data"] and story["key"] not in {
        c["key"] for c in work.get(OTHER, "/cards").json()["data"]
    }
    sent = work.post(OTHER, W + f"/items/{story['key']}/actions", {"action": "send_to_pipeline"}).json()
    assert (sent["stage"], sent["status"]) == ("refinamento", "planejamento")
    assert work.post(OTHER, W + f"/items/{story['key']}/actions", {"action": "approve_spec"}).status_code in (
        403,
        409,
    )


def test_team_flows_are_validated_and_versioned(work):
    devsec = work.org["devsec"]["id"]
    flow = work.get(THIRD, W + "/config/workflow", params={"team_id": devsec}).json()
    assert not flow["own"] and flow["inherited_version"] == 1
    create(work, THIRD, team_id=devsec)  # an item in "aberto"
    statuses = [s for s in flow["statuses"] if s["key"] != "aberto"]
    statuses[0] = {**statuses[0], "default_for": ["requisito"]}
    body = {
        "team_id": devsec,
        "name": "Fluxo DevSec",
        "statuses": statuses,
        "transitions": flow["transitions"][1:],
    }
    assert work.put(THIRD, W + "/config/workflow", body).json() == {"detail": "status_in_use:aberto"}
    own = {**body, "statuses": flow["statuses"], "transitions": flow["transitions"], "name": "Fluxo DevSec"}
    assert work.put(OTHER, W + "/config/workflow", own).status_code == 403
    saved = work.put(THIRD, W + "/config/workflow", own).json()
    assert saved["own"] and saved["version"] == 1 and saved["name"] == "Fluxo DevSec"
    stale = work.client.put(
        API + W + "/config/workflow", json=own, headers={**work.headers(THIRD), "If-Match": '"7"'}
    )
    assert stale.status_code == 412
    assert work.put(THIRD, W + "/config/workflow", {**own, "team_id": None}).status_code == 403


def test_views_boards_and_drag_are_validated_transitions(work):
    secops = work.org["secops"]["id"]
    first = create(work, OTHER, team_id=secops, title="A", assignee=OTHER)["key"]
    second = create(work, OTHER, team_id=secops, title="B")["key"]
    third = create(work, OTHER, team_id=secops, title="C", assignee=OTHER)["key"]
    board = {
        "name": "Quadro SecOps",
        "scope": "team",
        "team_id": secops,
        "layout": "board",
        "filter": {"field": "team_id", "operator": "eq", "value": secops},
        "board": {
            "columns": [
                {"id": "todo", "name": "A fazer", "statuses": ["aberto", "tarefas_pendentes", "priorizado"]},
                {"id": "doing", "name": "Fazendo", "statuses": ["em_andamento", "blocked"], "wip_max": 1},
                {"id": "done", "name": "Feito", "statuses": ["concluido"]},
            ],
            "swimlane": {"by": "assignee"},
            "quick_filters": [
                {
                    "id": "mine",
                    "name": "Atribuído para mim",
                    "filter": {"field": "assignee", "operator": "eq", "value": "@me"},
                }
            ],
        },
    }
    view = work.post(OTHER, W + "/views", board).json()
    assert view["editable"] and view["layout"] == "board"
    for key in (first, third):
        assert (
            work.post(OTHER, W + f"/views/{view['id']}/move", {"key": key, "column_id": "doing"}).json()[
                "status"
            ]
            == "em_andamento"
        )
    data = work.post(OTHER, W + f"/views/{view['id']}/data", {}).json()
    doing = next(c for c in data["columns"] if c["id"] == "doing")
    assert doing["count"] == 2 and doing["over_wip"] and data["swimlanes"] == [OTHER, None]
    mine = work.post(OTHER, W + f"/views/{view['id']}/data", {"quick_filters": ["mine"]}).json()
    assert {i["key"] for c in mine["columns"] for i in c["items"]} == {first, third}
    # Rank inside the column: drop "second" above "first".
    work.post(
        OTHER, W + f"/views/{view['id']}/move", {"key": second, "column_id": "todo", "before_key": first}
    )
    ranked = search(
        work,
        OTHER,
        {"field": "team_id", "operator": "eq", "value": secops},
        sort=[{"field": "rank", "dir": "asc"}],
    )
    assert [i["key"] for i in ranked["data"]].index(second) < [i["key"] for i in ranked["data"]].index(first)
    # A pipeline card cannot be dragged past its gate.
    card = work.post(
        OTHER,
        "/cards",
        {
            "title": "Bloqueio de IP",
            "requirement": "Bloquear IPs maliciosos no edge automaticamente.",
            "team_id": secops,
        },
    ).json()
    work.settle()
    refused = work.post(OTHER, W + f"/views/{view['id']}/move", {"key": card["key"], "column_id": "done"})
    assert refused.status_code == 409 and refused.json()["detail"].startswith("gate:")
    # Team views: members see, another team does not; filters are checked on the server.
    assert work.get(THIRD, W + f"/views/{view['id']}").status_code == 404
    assert work.post(
        OTHER, W + "/views", {"name": "x", "filter": {"field": "senha", "operator": "eq", "value": 1}}
    ).json() == {"detail": "unknown_filter_field:senha"}
    private = work.post(
        OTHER,
        W + "/views",
        {"name": "Minhas", "filter": {"field": "assignee", "operator": "eq", "value": "@me"}},
    ).json()
    assert work.get(ADMIN, W + f"/views/{private['id']}").status_code == 404
    listed = work.post(OTHER, W + "/items/search", {"view_id": private["id"]}).json()
    assert {i["key"] for i in listed["data"]} == {first, third}


def test_comments_mentions_and_notifications_respect_visibility(work):
    secops = work.org["secops"]["id"]
    key = create(work, OTHER, team_id=secops)["key"]
    body = f"Olhem isto @[Ana]({ADMIN}) e @[Terceiro]({THIRD})"
    comment = work.post(OTHER, W + f"/items/{key}/comments", {"body_md": body}).json()
    # THIRD cannot see the item: not mentioned, not told, not a watcher.
    assert [m["subject"] for m in comment["mentions"]] == [ADMIN]
    titles = [n["title"] for n in work.get(ADMIN, "/notifications").json()["data"]]
    assert f"Você foi mencionado em {key}" in titles
    assert not [n for n in work.get(THIRD, "/notifications").json()["data"] if key in n["title"]]
    watchers = {
        w["subject"]: w["reason"] for w in work.get(OTHER, W + f"/items/{key}/watchers").json()["data"]
    }
    assert watchers == {OTHER: "creator", ADMIN: "mention"}
    assert work.patch(ADMIN, W + f"/comments/{comment['id']}", {"body_md": "editado"}).status_code == 403
    edited = work.patch(OTHER, W + f"/comments/{comment['id']}", {"body_md": "Corrigindo"}).json()
    assert edited["edited_at"] and edited["body_md"] == "Corrigindo"
    assert work.delete(OTHER, W + f"/comments/{comment['id']}").json()["deleted"]
    assert work.get(OTHER, W + f"/items/{key}/comments").json()["data"][0]["deleted"]
    assert work.put(ADMIN, W + f"/items/{key}/watchers/me").json()["watching"]
    assert not work.delete(ADMIN, W + f"/items/{key}/watchers/me").json()["watching"]
    # A transition tells the watchers.
    work.put(ADMIN, W + f"/items/{key}/watchers/me")
    move(work, OTHER, key, "priorizado")
    assert f"{key}: Prioritized" in [n["title"] for n in work.get(ADMIN, "/notifications").json()["data"]]


def test_links_attachments_and_bulk(work):
    secops, devsec = work.org["secops"]["id"], work.org["devsec"]["id"]
    a = create(work, OTHER, team_id=secops, title="Firewall")["key"]
    b = create(work, OTHER, team_id=secops, title="Rota")["key"]
    hidden = create(work, THIRD, team_id=devsec, title="Gateway")["key"]
    assert work.post(OTHER, W + f"/items/{a}/links", {"type": "blocks", "target_key": b}).status_code == 201
    assert work.post(OTHER, W + f"/items/{a}/links", {"type": "blocks", "target_key": b}).json() == {
        "detail": "link_exists"
    }
    inverse = work.get(OTHER, W + f"/items/{b}/links").json()["data"]
    assert [(i["label"], i["key"]) for i in inverse] == [("é bloqueado por", a)]
    assert (
        work.post(OTHER, W + f"/items/{a}/links", {"type": "relates", "target_key": hidden}).status_code
        == 404
    )
    upload = work.client.post(
        API + W + f"/items/{a}/attachments",
        files={"file": ("../regra.txt", b"deny 10.0.0.0/8\n")},
        headers=work.headers(OTHER),
    )
    assert upload.status_code == 201 and upload.json()["filename"] == ".._regra.txt"
    attachment = upload.json()
    file = work.get(OTHER, W + f"/attachments/{attachment['id']}")
    assert file.content == b"deny 10.0.0.0/8\n" and file.headers["content-disposition"].startswith(
        "attachment;"
    )
    assert file.headers["x-content-type-options"] == "nosniff" and file.headers["content-type"].startswith(
        "text/plain"
    )
    assert work.get(THIRD, W + f"/attachments/{attachment['id']}").status_code == 404
    result = work.post(OTHER, W + "/items/bulk", {"keys": [a, b, hidden], "patch": {"priority": 1}}).json()
    assert result["results"] == [
        {"key": a, "ok": True},
        {"key": b, "ok": True},
        {"key": hidden, "ok": False, "error": "item_not_found"},
    ]
    assert work.get(OTHER, W + f"/items/{b}").json()["priority"] == 1


def test_other_teams_learn_nothing(work):
    secops = work.org["secops"]["id"]
    key = create(work, OTHER, team_id=secops, title="Segredo do SOC")["key"]
    for path in ("", "/history", "/comments", "/watchers", "/links", "/attachments", "/transitions"):
        assert work.get(THIRD, W + f"/items/{key}{path}").status_code == 404, path
    assert search(work, THIRD, {"field": "text", "operator": "contains", "value": "Segredo"})["total"] == 0
    assert move(work, THIRD, key, "priorizado").status_code == 404
    assert patch(work, THIRD, key, {"title": "x"}, 1).status_code == 404
    assert (
        work.post(
            OTHER, W + "/config/fields", {"key": "cliente", "label": "Cliente", "kind": "text"}
        ).status_code
        == 403
    )
    assert (
        work.post(
            THIRD,
            W + "/config/fields",
            {"team_id": secops, "key": "cliente", "label": "Cliente", "kind": "text"},
        ).status_code
        == 403
    )
    created = work.post(
        ADMIN, W + "/config/fields", {"team_id": secops, "key": "cliente", "label": "Cliente", "kind": "text"}
    )
    assert created.status_code == 201 and created.json()["scope"] == "team"
    assert work.post(ADMIN, W + "/config/types", {"key": "tarefa", "name": "Tarefa"}).status_code == 201
    assert work.post(OTHER, W + "/config/types", {"key": "tarefa2", "name": "Tarefa"}).status_code == 403


def test_existing_cards_become_items(tmp_path):
    """An old database: cards without the v3 columns get them and a backfill."""
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as c:
        c.execute(
            text(
                "CREATE TABLE platform_cards (id INTEGER PRIMARY KEY, key VARCHAR(32), title VARCHAR(200), "
                "requirement TEXT, product_id INTEGER, team_id INTEGER, repo VARCHAR(200), "
                "requester VARCHAR(256), "
                "stage VARCHAR(24), status_detail VARCHAR(300), pr_url VARCHAR(500), jira_key VARCHAR(32), "
                "release_approved BOOLEAN, dev_deploy_sha VARCHAR(64), created_at FLOAT, updated_at FLOAT)"
            )
        )
        for n, stage in enumerate(("execucao", "concluido", "revisao"), start=1):
            c.execute(
                text(
                    "INSERT INTO platform_cards (id, key, title, requirement, team_id, requester, stage, "
                    "status_detail, release_approved, created_at, updated_at) "
                    "VALUES (:id, :key, 't', 'r', 1, 'ana', :stage, '', 0, :at, :at)"
                ),
                {"id": n, "key": f"SOC-{n}", "stage": stage, "at": float(n)},
            )
    upgrade_items(engine)
    upgrade_items(engine)  # idempotent
    with engine.connect() as c:
        rows = c.execute(
            text(
                "SELECT key, type_key, status, pipeline, version, rank, labels "
                "FROM platform_cards ORDER BY id"
            )
        ).all()
    assert [(r.key, r.type_key, r.status, bool(r.pipeline), r.version) for r in rows] == [
        ("SOC-1", "story", "em_andamento", True, 1),
        ("SOC-2", "story", "concluido", True, 1),
        ("SOC-3", "story", "planejamento", True, 1),
    ]
    assert [r.rank for r in rows] == sorted(r.rank for r in rows) and json.loads(rows[0].labels) == []


def test_new_keys_continue_after_existing_cards(environment):
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        org = organization(env)
        first = env.post(
            OTHER,
            "/cards",
            {"title": "Primeiro", "requirement": "Um requisito qualquer.", "product_id": org["soc"]["id"]},
        ).json()
        second = env.post(
            OTHER, W + "/items", {"type": "bug", "title": "Segundo", "product_id": org["soc"]["id"]}
        ).json()
        assert (first["key"], second["key"]) == ("SOC-1", "SOC-2")
