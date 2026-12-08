"""ADR 0012 — saved dashboards: a definition the AI writes, run as whoever looks at it, kept by a team."""

import asyncio
import json
import time

import pytest
from sqlalchemy import select, update

from kubbiai.platform.integrations.adapters.tables import tool_calls
from kubbiai.platform.integrations.application.agent_tools import AgentTools
from kubbiai.platform.operations.adapters.tables import dashboard_cache, dashboard_snapshots, dashboards
from kubbiai.platform.operations.domain import dashboards as rules
from kubbiai.platform.shared.adapters.audit import events
from kubbiai.platform.shared.domain.errors import Invalid
from tests.platform_fixtures import ADMIN, OTHER, THIRD, platform  # noqa: F401
from tests.test_platform_edges import edges, elk  # noqa: F401

D = "/dashboards"


def spec(edges_list=("c1", "c2")) -> dict:
    """Failed logons per hour and per edge, with a period filter and a ranking of sources."""
    return {
        "filtros": [
            {"id": "periodo", "tipo": "periodo", "opcoes": ["1h", "24h"], "padrao": "1h"},
            {"id": "edges", "tipo": "edges"},
        ],
        "consultas": [
            {
                "id": "falhas",
                "conector": "elk",
                "acao": "search",
                "edges": list(edges_list),
                "parametros": {
                    "index": "logs-*",
                    "start": "{{periodo}}",
                    "size": 50,
                    "aggs": {
                        "por_hora": {"date_histogram": {"field": "@timestamp", "fixed_interval": "1h"}},
                        "origens": {"terms": {"field": "source.ip", "size": 5}},
                    },
                },
            }
        ],
        "blocos": [
            {"tipo": "numero", "titulo": "Eventos", "consulta": "falhas"},
            {
                "tipo": "numero",
                "titulo": "Edges que responderam",
                "consulta": "falhas",
                "linhas": "edges",
                "y": "ok",
            },
            {
                "tipo": "linha",
                "titulo": "Por hora",
                "consulta": "falhas",
                "linhas": "agg:por_hora",
                "x": "por_hora",
                "y": "count",
            },
            {
                "tipo": "colunas",
                "titulo": "Por edge",
                "consulta": "falhas",
                "linhas": "edges",
                "x": "_edge",
                "y": "total",
            },
            {
                "tipo": "tabela",
                "titulo": "Origens",
                "consulta": "falhas",
                "linhas": "agg:origens",
                "x": "origens",
                "y": "count",
            },
            {"tipo": "texto", "titulo": "Leia", "texto": "Contagem por edge."},
        ],
    }


@pytest.fixture
def board(edges):  # noqa: F811
    for edge in ("c1", "c2"):
        elk(edges, edge)
    return edges


def create(env, subject=ADMIN, **extra):
    body = {"title": "Logins falhos", "spec": spec(), **extra}
    made = env.post(subject, D, body)
    assert made.status_code == 201, made.text
    return made.json()


# The definition --------------------------------------------------------------------------------


def test_the_definition_is_checked_and_only_declared_filter_values_run():
    clean = rules.parse_spec(spec())
    assert [b["linhas"] for b in clean["blocos"][:2]] == ["total", "edges"]
    bad = [
        ({**spec(), "blocos": []}, "invalid_dashboard:blocos"),
        (
            {**spec(), "consultas": [{**spec()["consultas"][0], "conexao": 3}]},
            "invalid_dashboard:consultas.0.edges_ou_conexao",
        ),
        (
            {**spec(), "blocos": [{"tipo": "colunas", "titulo": "x", "consulta": "nada"}]},
            "invalid_dashboard:blocos.0.consulta",
        ),
        (
            {**spec(), "blocos": [{"tipo": "linha", "titulo": "x", "consulta": "falhas"}]},
            "invalid_dashboard:blocos.0.x",
        ),
    ]
    unknown = spec()
    unknown["consultas"][0]["parametros"]["start"] = "{{janela}}"
    bad.append((unknown, "invalid_dashboard:consultas.0.parametros.janela"))
    for raw, code in bad:
        with pytest.raises(Invalid) as error:
            rules.parse_spec(raw)
        assert error.value.code == code
    universe = ["c1", "c2"]
    assert rules.resolve_filters(clean, None, universe) == {"periodo": "1h", "edges": ["c1", "c2"]}
    assert rules.resolve_filters(clean, {"periodo": "24h", "edges": ["c2"]}, universe)["edges"] == ["c2"]
    for given in ({"periodo": "90d"}, {"edges": ["c9"]}):
        with pytest.raises(Invalid):
            rules.resolve_filters(clean, given, universe)
    call = rules.call_for(clean, clean["consultas"][0], {"periodo": "1h", "edges": ["c2"]}, 10_000.0)
    assert call["params"]["start"] == 10_000.0 - 3600 and call["edges"] == ["c2"]


def test_an_answer_becomes_the_numbers_of_each_block():
    answer = {
        "result": {
            "hits.hits": [{"_source": {"source": {"ip": "1.1.1.1"}}, "_edge": "c1"}],
            "hits.total": {"value": 12},
            "aggregations_by_edge": {
                "c1": {"por_hora": {"buckets": [{"key": 3_600_000, "key_as_string": "x", "doc_count": 4}]}},
                "c2": {"por_hora": {"buckets": [{"key": 3_600_000, "key_as_string": "x", "doc_count": 6}]}},
            },
        },
        "_clusters": {"details": {"c1": {"status": "successful", "total": 4}, "c2": {"status": "skipped"}}},
    }
    assert rules.rows_of(answer, "hits") == [{"source.ip": "1.1.1.1", "_edge": "c1"}]
    assert rules.shape({"tipo": "numero", "linhas": "total"}, rules.rows_of(answer, "total")) == {"valor": 12}
    edge_rows = rules.rows_of(answer, "edges")
    assert rules.shape({"tipo": "numero", "linhas": "edges", "y": "ok"}, edge_rows) == {"valor": 1}
    line = rules.shape(
        {"tipo": "linha", "titulo": "t", "x": "por_hora", "y": "count", "serie": "_edge"},
        rules.rows_of(answer, "agg:por_hora"),
    )
    assert line["x"] == [3600.0] and [s["valores"] for s in line["series"]] == [[4], [6]]


# Through the API --------------------------------------------------------------------------------


def test_a_dashboard_runs_as_whoever_looks_at_it_and_sharing_never_opens_data(board):
    env = board
    made = create(env, OTHER)
    assert (made["saved"], made["access"], made["version"]) == (False, "dono", 1)
    assert made["expires_at"] and made["team_id"] == env.secops
    # Temporary: only its author sees it.
    assert env.get(THIRD, D + "/" + made["id"]).status_code == 404
    assert [d["id"] for d in env.get(OTHER, D).json()["data"]] == [made["id"]]

    data = env.post(OTHER, f"{D}/{made['id']}/data", {}).json()
    by_title = {b["titulo"]: b for b in data["blocks"]}
    assert by_title["Eventos"]["dados"]["valor"] == 2 * 120  # 1 h on two edges, one event every 30 s
    assert by_title["Edges que responderam"]["dados"]["valor"] == 2
    assert sum(sum(s["valores"]) for s in by_title["Por hora"]["dados"]["series"]) == 240
    assert by_title["Por edge"]["dados"]["x"] == ["c1", "c2"] or by_title["Por edge"]["dados"]["x"] == [
        "c2",
        "c1",
    ]
    assert len(by_title["Origens"]["dados"]["linhas"]) == 5 and by_title["Leia"]["dados"]["texto"]
    assert data["queries"][0]["status"] == "ok" and data["queries"][0]["cached"] is False
    assert "connections" not in data["queries"][0]
    # The gateway ran it in the dashboard lane, below what a person asks now.
    with env.platform.db.read() as c:
        lanes = {r[0] for r in c.execute(select(tool_calls.c.lane))}
    assert lanes == {"dashboard"}
    # Asked again: the encrypted cache answers; nothing readable is stored.
    again = env.post(OTHER, f"{D}/{made['id']}/data", {}).json()
    assert again["queries"][0]["cached"] is True
    with env.platform.db.read() as c:
        payloads = [r[0] for r in c.execute(select(dashboard_cache.c.payload))]
    assert payloads and all("source.ip" not in p and "hits" not in p for p in payloads)
    assert env.post(OTHER, f"{D}/{made['id']}/data", {"filters": {"periodo": "90d"}}).json()["detail"] == (
        "invalid_filter:periodo"
    )

    # Shared before saving: refused. Saved by its author, then shared with THIRD (another team).
    assert env.put(OTHER, f"{D}/{made['id']}/shares", {"shares": []}).json()["detail"] == "save_first"
    kept = env.patch(OTHER, f"{D}/{made['id']}", {"keep": True, "refresh": "15min"}).json()
    assert (kept["saved"], kept["expires_at"], kept["refresh"]) == (True, None, "15min")
    shared = env.put(
        OTHER, f"{D}/{made['id']}/shares", {"shares": [{"kind": "pessoa", "ref": THIRD, "role": "ver"}]}
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["shares"] == [{"kind": "pessoa", "ref": THIRD, "role": "ver", "name": THIRD}]
    seen = env.get(THIRD, D + "/" + made["id"]).json()
    assert (seen["access"], seen["can_edit"]) == ("ver", False)
    # THIRD has no ELK connection: every block of that query says so, no other credential is used.
    theirs = env.post(THIRD, f"{D}/{made['id']}/data", {}).json()
    assert theirs["queries"][0]["status"] == "sem_acesso"
    assert {b.get("erro") for b in theirs["blocks"] if b["tipo"] != "texto"} == {"sem_acesso"}
    assert (
        env.patch(THIRD, f"{D}/{made['id']}", {"description": "x"}).json()["detail"] == "dashboard_read_only"
    )
    assert env.put(THIRD, f"{D}/{made['id']}/shares", {"shares": []}).status_code == 403
    # A share target must exist.
    unknown = env.put(
        OTHER, f"{D}/{made['id']}/shares", {"shares": [{"kind": "pessoa", "ref": "nobody", "role": "ver"}]}
    )
    assert unknown.json()["detail"] == "invalid_share_person"
    with env.platform.db.read() as c:
        kinds = [r[0] for r in c.execute(select(events.c.type).where(events.c.type.like("dashboard_%")))]
    assert {"dashboard_created", "dashboard_updated", "dashboard_shared"} <= set(kinds)


def test_only_reads_go_into_a_dashboard(board):
    env = board
    writes = spec()
    writes["consultas"][0].update(conector="panos", acao="block_ip")
    refused = env.post(OTHER, D, {"title": "Bloquear", "spec": writes})
    assert refused.status_code == 422 and refused.json()["detail"] == "invalid_dashboard:consultas.0.acao"


def test_every_change_is_a_version_and_an_old_one_comes_back_as_a_new_one(board):
    env = board
    made = create(env, OTHER)
    changed = spec()
    changed["blocos"] = changed["blocos"][:1]
    second = env.put(
        OTHER, f"{D}/{made['id']}/definition", {"spec": changed, "note": "Só o total", "version": 1}
    )
    assert second.status_code == 200 and second.json()["version"] == 2
    stale = env.put(OTHER, f"{D}/{made['id']}/definition", {"spec": changed, "version": 1})
    assert stale.status_code == 409 and stale.json()["detail"] == "dashboard_changed"
    renamed = env.patch(OTHER, f"{D}/{made['id']}", {"title": "Falhas de logon"}).json()
    assert (renamed["title"], renamed["version"]) == ("Falhas de logon", 3)
    restored = env.post(OTHER, f"{D}/{made['id']}/versions/1/restore").json()
    assert (
        restored["version"] == 4
        and len(restored["spec"]["blocos"]) == 6
        and restored["title"] == "Logins falhos"
    )
    notes = [v["note"] for v in env.get(OTHER, f"{D}/{made['id']}/versions").json()["data"]]
    assert notes == ["Restaurou a versão 1", "Renomeou", "Só o total", "Criado"]
    copy = env.post(OTHER, f"{D}/{made['id']}/duplicate").json()
    assert (
        copy["title"] == "Cópia de Logins falhos"
        and copy["origin"]["ref"] == made["id"]
        and not copy["saved"]
    )
    assert env.delete(THIRD, f"{D}/{made['id']}").status_code == 404
    assert env.delete(OTHER, f"{D}/{made['id']}").status_code == 204
    assert env.get(OTHER, f"{D}/{made['id']}").status_code == 404


def test_an_evidence_snapshot_is_encrypted_and_opens_only_for_who_reaches_its_connections(board):
    env = board
    made = create(env, OTHER)
    env.patch(OTHER, f"{D}/{made['id']}", {"keep": True})
    env.put(OTHER, f"{D}/{made['id']}/shares", {"shares": [{"kind": "pessoa", "ref": THIRD, "role": "ver"}]})
    snap = env.post(OTHER, f"{D}/{made['id']}/snapshots", {"note": "Incidente SEG-1902"})
    assert snap.status_code == 201, snap.text
    with env.platform.db.read() as c:
        stored = c.execute(select(dashboard_snapshots)).mappings().one()
    assert "source.ip" not in stored["payload"] and stored["expires_at"] - stored[
        "created_at"
    ] == pytest.approx(90 * 86400)
    assert stored["sources"]["elk"]
    opened = env.get(OTHER, f"/dashboard-snapshots/{snap.json()['id']}").json()
    assert opened["note"] == "Incidente SEG-1902" and opened["data"]["blocks"][0]["dados"]["valor"] == 240
    # THIRD sees the dashboard but reaches none of its connections: no snapshot for them.
    assert env.get(THIRD, f"{D}/{made['id']}/snapshots").json()["data"] == []
    assert env.get(THIRD, f"/dashboard-snapshots/{snap.json()['id']}").status_code == 404
    # The admin's inventory lists it, without the data.
    inventory = env.get(ADMIN, "/dashboard-snapshots").json()
    assert (
        inventory["enabled"] and "data" not in inventory["data"][0] and "payload" not in inventory["data"][0]
    )
    assert env.get(OTHER, "/dashboard-snapshots").status_code == 403
    env.platform.dashboards.snapshots_enabled = False
    assert env.post(OTHER, f"{D}/{made['id']}/snapshots", {}).json()["detail"] == "snapshots_disabled"


def test_temporary_dashboards_expire_and_the_export_is_audited(board):
    env = board
    made = create(env, OTHER)
    exported = env.post(OTHER, f"{D}/{made['id']}/export", {})
    assert exported.status_code == 200 and exported.headers["content-type"].startswith("text/csv")
    assert "Eventos" in exported.text and "attachment" in exported.headers["content-disposition"]
    with env.platform.db.begin() as tx:
        tx.execute(update(dashboards).values(expires_at=time.time() - 1))
    assert env.platform.dashboards.prune() == 1
    assert env.get(OTHER, D).json()["data"] == []


def test_the_agent_writes_a_temporary_dashboard_and_hears_how_each_block_came_out(board):
    env = board
    platform_ = env.platform
    tools = AgentTools(platform_.connectors, platform_.tool_gateway)
    tools.dashboards = type("P", (), {"publish": platform_._publish_dashboard})()
    bindings = tools.bindings({"id": 1, "connector_ids": []}, OTHER, [env.secops])
    binding = next(b for b in bindings if b["name"] == "dashboard")
    broken = spec()
    broken["blocos"].append({"tipo": "tabela", "titulo": "Sem consulta"})
    run = {"requested_by": OTHER, "card_id": None, "id": 1, "kind": "conversa"}
    refused = asyncio.run(tools.call(run, [env.secops], binding, {"titulo": "X", "definicao": broken}))
    assert refused == {"error": "invalid_dashboard:blocos.6.consulta"}
    answer = env.client.portal.call(
        tools.call,
        run,
        [env.secops],
        binding,
        {"titulo": "Falhas por edge", "definicao": spec(), "nota": "1ª"},
    )
    body = json.loads(answer["response"])
    assert body["salvo"] is False and body["url"].startswith("/kubbi/app/dashboards/")
    assert [q["status"] for q in body["consultas"]] == ["ok"]
    assert all("erro" not in b for b in body["blocos"])
    made = env.get(OTHER, D + "/" + body["id"]).json()
    versions = env.get(OTHER, f"{D}/{body['id']}/versions").json()["data"]
    assert versions[0]["via_agent"] is True and made["access"] == "dono"
    # Asked again with the id: a new version, still by the AI; only a person saves or shares.
    again = env.client.portal.call(
        tools.call,
        run,
        [env.secops],
        binding,
        {"id": body["id"], "titulo": "Falhas", "definicao": spec(["c1"])},
    )
    assert json.loads(again["response"])["versao"] == 2


def test_lanes_can_only_be_lowered():
    from kubbiai.platform.integrations.application.tool_gateway import _lane

    assert (_lane(True, "dashboard"), _lane(False, None), _lane(False, "dashboard")) == (
        "agente",
        "analista",
        "dashboard",
    )
    with pytest.raises(Invalid):
        _lane(False, "deteccao")
