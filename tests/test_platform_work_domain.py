"""Work v3 rules without a database: rank, flows and gates, custom fields, filters, boards,
history, hierarchy and mentions."""

import random
from datetime import date

import pytest

from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid
from kubbiai.platform.work.domain import fields as custom
from kubbiai.platform.work.domain import filters, items, rank, views
from kubbiai.platform.work.domain.mentions import mentions
from kubbiai.platform.work.domain.workflows import (
    DEFAULT_WORKFLOW,
    Mover,
    check_transition,
    gate_reason,
    initial_status,
    status_for_stage,
    validate_workflow,
)

MEMBER = Mover(admin=False, role="dev", member=True, reporter=False, assignee=False)
OUTSIDER = Mover(admin=False, role=None, member=False, reporter=False, assignee=False)


def test_rank_keys_stay_ordered_and_short():
    assert rank.between("a", "b") > "a" and rank.between("a", "b") < "b"
    assert "0" < rank.between(None, "1") < "1"
    ranks = rank.spread(500)
    assert ranks == sorted(ranks) and len(set(ranks)) == 500 and all(len(r) == rank.WIDTH for r in ranks)
    # Appends at the end keep a fixed width; drops between neighbours always fit.
    tail = [rank.FIRST]
    for _ in range(200):
        tail.append(rank.after(tail[-1]))
    assert tail == sorted(tail) and max(len(r) for r in tail) == rank.WIDTH
    order = list(rank.spread(3))
    rng = random.Random(7)
    for _ in range(300):
        position = rng.randrange(len(order) + 1)
        low = order[position - 1] if position else None
        high = order[position] if position < len(order) else None
        order.insert(position, rank.place(low, high))
    assert order == sorted(order) and len(set(order)) == len(order)
    assert max(len(r) for r in order) < 40
    with pytest.raises(ValueError):
        rank.between("b", "a")


def item(status="aberto", stage="requisito", pipeline=False):
    return {"status": status, "stage": stage, "pipeline": pipeline}


def test_default_flow_is_the_seg_one_and_valid():
    checked = validate_workflow(DEFAULT_WORKFLOW)
    assert [s["key"] for s in checked["statuses"]][:3] == ["aberto", "tarefas_pendentes", "priorizado"]
    assert len(checked["statuses"]) == 13 and initial_status(checked) == "aberto"
    assert status_for_stage(checked, "blocked", "execucao") == "blocked"  # neutral stays
    assert status_for_stage(checked, "planejamento", "execucao") == "em_andamento"
    assert status_for_stage(checked, None, "dev") == "em_validacao"


def test_status_never_skips_a_gate():
    flow = validate_workflow(DEFAULT_WORKFLOW)
    in_revision = item("planejamento", "revisao", pipeline=True)
    with pytest.raises(Conflict, match="gate:revisao"):
        check_transition(flow, in_revision, "em_andamento", MEMBER)
    with pytest.raises(Conflict, match="gate:revisao"):
        check_transition(flow, in_revision, "concluido", MEMBER)
    assert "approves the spec" in gate_reason("gate:revisao")
    executing = item("em_andamento", "execucao", pipeline=True)
    with pytest.raises(Conflict, match="stage_backwards"):
        check_transition(flow, executing, "aberto", MEMBER)
    # Neutral statuses hold in any stage; a status of the same stage is free.
    assert check_transition(flow, executing, "blocked", MEMBER).kind == "status"
    assert check_transition(flow, executing, "planejado", MEMBER).kind == "status"
    # Cancelling a pipeline item is the pipeline's reject, with a comment.
    with pytest.raises(Invalid, match="comment_required"):
        check_transition(flow, executing, "rejeitada", MEMBER)
    assert check_transition(flow, executing, "rejeitada", MEMBER, comment="fora do escopo").kind == "reject"
    # Outside the pipeline only the matrix counts.
    assert check_transition(flow, item(), "concluido", MEMBER).kind == "status"
    with pytest.raises(Forbidden, match="transition_role"):
        check_transition(flow, item(), "priorizado", OUTSIDER)
    with pytest.raises(Invalid, match="field_required:peso"):
        check_transition(flow, item(), "priorizado", MEMBER, missing_fields=["peso"])
    with pytest.raises(Conflict, match="same_status"):
        check_transition(flow, item(), "aberto", MEMBER)


def test_flows_are_checked_before_they_are_saved():
    statuses = [dict(s) for s in DEFAULT_WORKFLOW["statuses"]]
    with pytest.raises(Invalid, match="status_in_use:pending"):
        validate_workflow(
            {**DEFAULT_WORKFLOW, "statuses": [s for s in statuses if s["key"] != "pending"]}, {"pending"}
        )
    no_default = [{**s, "default_for": [d for d in s["default_for"] if d != "dev"]} for s in statuses]
    with pytest.raises(Invalid, match="stage_default:dev"):
        validate_workflow({**DEFAULT_WORKFLOW, "statuses": no_default})
    early_done = [{**s, "stages": ["dev", "concluido"]} if s["key"] == "concluido" else s for s in statuses]
    with pytest.raises(Invalid, match="done_outside_conclusion"):
        validate_workflow({**DEFAULT_WORKFLOW, "statuses": early_done})
    bad_role = {**DEFAULT_WORKFLOW, "transitions": [{"from": "*", "to": "aberto", "roles": ["chefe"]}]}
    with pytest.raises(Invalid, match="invalid_transition_roles"):
        validate_workflow(bad_role)


NATUREZA = custom.validate_definition(custom.SEG_FIELDS[0])
DATACENTER = custom.validate_definition(custom.SEG_FIELDS[3])
PESO = custom.validate_definition({**custom.SEG_FIELDS[6], "required_for": {"statuses": ["priorizado"]}})


def test_custom_fields_validate_values_and_keep_option_ids():
    assert custom.validate_value(NATUREZA, {"parent": "gateway", "child": "gateway-correcao"}) == {
        "parent": "gateway",
        "child": "gateway-correcao",
    }
    with pytest.raises(Invalid, match="invalid_option:natureza_demanda"):
        custom.validate_value(NATUREZA, {"parent": "gateway", "child": "cloud-quebra"})
    assert custom.validate_value(DATACENTER, ["zone-2", "zone-2", "zone-5"]) == ["zone-2", "zone-5"]
    with pytest.raises(Invalid):
        custom.validate_value(PESO, True)
    renamed = custom.validate_definition(
        {"options": [{**o, "label": o["label"] + "!"} for o in DATACENTER["options"]]}, DATACENTER
    )
    assert [o["id"] for o in renamed["options"]] == [o["id"] for o in DATACENTER["options"]]
    with pytest.raises(Invalid, match="option_removed:all"):
        custom.validate_definition({"options": DATACENTER["options"][1:]}, DATACENTER)
    with pytest.raises(Invalid, match="field_key_and_kind_are_fixed"):
        custom.validate_definition({"kind": "text"}, DATACENTER)
    defs = {d["key"]: d for d in (NATUREZA, DATACENTER, PESO)}
    merged = custom.merge(defs, {"peso_meta": 3}, {"peso_meta": None, "datacenter": ["zone-2"]}, "story")
    assert merged == {"datacenter": ["zone-2"]}
    with pytest.raises(Invalid, match="unknown_field:nope"):
        custom.merge(defs, {}, {"nope": 1}, "story")
    assert custom.missing_required(defs, merged, "story", "priorizado") == ["peso_meta"]


CATALOG = filters.catalog([DATACENTER, NATUREZA])
CTX = filters.Context("ana", date(2026, 12, 1), {"SEG-1": 1})


def row(**values):
    return {
        "id": 10,
        "key": "SEG-10",
        "title": "Bloquear IP",
        "description_md": "",
        "assignee": "ana",
        "status_category": "in_progress",
        "priority": 2,
        "labels": ["soc"],
        "due_date": "2026-11-28",
        "parent_id": 1,
        "ancestor_ids": [1],
        "fields": {"datacenter": ["zone-2"], "natureza_demanda": {"parent": "gateway", "child": None}},
        **values,
    }


def test_filter_trees_are_validated_and_evaluated_on_the_server():
    tree = filters.validate(
        {
            "op": "and",
            "rules": [
                {"field": "assignee", "operator": "eq", "value": "@me"},
                {
                    "op": "or",
                    "rules": [
                        {"field": "cf.datacenter", "operator": "has_any", "value": ["zone-2", "zone-2"]},
                        {"field": "priority", "operator": "lte", "value": 1},
                    ],
                },
                {"field": "due_date", "operator": "lt", "value": "today"},
                {"field": "ancestor", "operator": "eq", "value": "SEG-1"},
                {"field": "cf.natureza_demanda", "operator": "in", "value": ["gateway"]},
            ],
        },
        CATALOG,
    )
    assert filters.matches(tree, row(), CATALOG, CTX)
    assert not filters.matches(tree, row(assignee="bia"), CATALOG, CTX)
    assert not filters.matches(tree, row(fields={"datacenter": ["zone-5"]}), CATALOG, CTX)
    assert filters.matches(
        {"field": "text", "operator": "contains", "value": "bloquear"}, row(), CATALOG, CTX
    )
    for bad, code in (
        ({"field": "password", "operator": "eq", "value": 1}, "unknown_filter_field"),
        ({"field": "priority", "operator": "contains", "value": 1}, "invalid_filter_operator"),
        ({"field": "due_date", "operator": "lt", "value": "ontem"}, "invalid_filter_value"),
        ({"op": "xor", "rules": []}, "invalid_filter"),
    ):
        with pytest.raises(Invalid, match=code):
            filters.validate(bad, CATALOG)
    deep = {"field": "priority", "operator": "eq", "value": 1}
    for _ in range(6):
        deep = {"op": "and", "rules": [deep]}
    with pytest.raises(Invalid, match="invalid_filter"):
        filters.validate(deep, CATALOG)
    ordered = filters.ordered(
        [row(id=1, due_date=None), row(id=2, due_date="2026-01-01")], [{"field": "due_date", "dir": "desc"}]
    )
    assert [i["id"] for i in ordered] == [2, 1]


def test_boards_group_by_columns_with_wip():
    statuses = [s["key"] for s in DEFAULT_WORKFLOW["statuses"]]
    board = views.validate_board(
        {
            "columns": [
                {"id": "todo", "name": "A fazer", "statuses": ["aberto", "priorizado"]},
                {"id": "doing", "name": "Fazendo", "statuses": ["em_andamento", "blocked"], "wip_max": 1},
            ],
            "swimlane": {"by": "assignee"},
            "quick_filters": [
                {
                    "id": "mine",
                    "name": "Atribuído a mim",
                    "filter": {"field": "assignee", "operator": "eq", "value": "@me"},
                }
            ],
        },
        statuses,
        CATALOG,
    )
    shown = views.layout(
        board,
        [
            row(status="em_andamento"),
            row(id=11, status="blocked", assignee="bia"),
            row(id=12, status="aberto"),
        ],
    )
    doing = shown["columns"][1]
    assert doing["count"] == 2 and doing["over_wip"] and shown["swimlanes"] == ["ana", "bia"]
    with pytest.raises(Invalid, match="invalid_board_column_statuses:b"):
        views.validate_board(
            {
                "columns": [
                    {"id": "a", "name": "A", "statuses": ["aberto"]},
                    {"id": "b", "name": "B", "statuses": ["aberto"]},
                ]
            },
            statuses,
            CATALOG,
        )
    assert views.quick({"board": board}, ["mine"])[0]["value"] == "@me"


def test_history_hierarchy_progress_and_mentions():
    before = {"status": "aberto", "labels": ["a"], "fields": {"peso_meta": 1}}
    after = {"status": "priorizado", "labels": ["a", "b"], "fields": {"peso_meta": 2}}
    changes = items.diff(before, after)
    assert [c["field"] for c in changes] == ["status", "labels", "fields.peso_meta"]
    assert items.change_view(changes[1])["added"] == ["b"]
    epic, story, subtask = ({"level": 1}, {"level": 0}, {"level": -1})
    with pytest.raises(Invalid, match="parent_level"):
        items.check_parent({"id": 1, "team_id": 1}, epic, {"id": 2, "team_id": 1}, story)
    with pytest.raises(Invalid, match="parent_cycle"):
        items.check_parent(
            {"id": 1, "team_id": 1}, subtask, {"id": 3, "team_id": 1, "ancestor_ids": [1]}, story
        )
    with pytest.raises(Invalid, match="parent_other_team"):
        items.check_parent({"team_id": 1}, subtask, {"id": 3, "team_id": 2}, story)
    children = [{"status_category": "done"}, {"status_category": "todo"}, {"status_category": "cancelled"}]
    assert items.derived_progress(children, 10) == 50 and items.derived_progress([], 10) == 10
    assert items.prefix_from("Segurança da Informação") == "SDI" and items.prefix_from("SecOps") == "SECOPS"
    body = "Oi @[Ana Souza](demo-analyst) e @[Bia](github:1003), veja @[Ana](demo-analyst)."
    assert mentions(body) == ["demo-analyst", "github:1003"]
