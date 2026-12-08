"""Domain rules of each context, without database, HTTP or framework."""

import hashlib
import hmac
import json
from datetime import UTC, datetime

import pytest

from kubbiai.platform.automation.domain.budget import exceeded, month_start
from kubbiai.platform.automation.domain.drafts import CardBrief, assess, operation_report, synthetic_plan
from kubbiai.platform.automation.domain.heartbeat import (
    NOTICE_CHARS,
    alerts,
    already_notified,
    notice,
    read,
    remembered,
    status_of,
    title,
)
from kubbiai.platform.automation.domain.policy import policy as automation
from kubbiai.platform.identity.domain.membership import plan_members
from kubbiai.platform.identity.domain.organization import visible_teams
from kubbiai.platform.identity.domain.people import member_status, onboarding, prefill
from kubbiai.platform.identity.domain.policy import policy as identity
from kubbiai.platform.integrations.domain.avatars import allowed_hosts, permitted, sniff
from kubbiai.platform.integrations.domain.github import (
    card_key,
    check_rows,
    deploy_matches,
    links_to,
    required_contexts,
    signature_valid,
)
from kubbiai.platform.integrations.domain.openapi import REDACTED, auth_headers, redact
from kubbiai.platform.integrations.domain.policy import policy as integrations
from kubbiai.platform.operations.domain.approvals import decidable
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.policy import Policy
from kubbiai.platform.work.domain.actions import CardState, allowed_actions, check_action
from kubbiai.platform.work.domain.cards import assignment, placement, replace_team_line, suggest_team
from kubbiai.platform.work.domain.gates import (
    dev_gate,
    gate_waiting,
    github_gate,
    merge_rows,
    quality_gate_passed,
    verify_results,
)
from kubbiai.platform.work.domain.policy import policy as work
from kubbiai.platform.work.domain.spec import Criterion, validate_plan

ADMIN = Actor("admin", True, {}, "Admin")
PO = Actor("po", False, {1: "po"}, "PO")
LEAD = Actor("lead", False, {1: "tech_lead", 2: "dev"}, "Lead")
DEV = Actor("dev", False, {1: "dev"}, "Dev")
OUTSIDER = Actor("out", False, {2: "tech_lead"}, "Fora")


def state(stage, **flags):
    return CardState(stage, 1, "requester", **flags)


# Work ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("actor", "stage", "expected"),
    [
        (PO, "revisao", ["approve_spec", "request_changes", "reject"]),
        (DEV, "revisao", []),
        (DEV, "execucao", ["run_execution", "set_pr", "record_check"]),
        (DEV, "quality_gate", ["set_pr", "record_check"]),
        (DEV, "dev", ["record_dev_evidence"]),
        (LEAD, "aprovacao", ["approve_release", "reject"]),
        (ADMIN, "aprovacao", ["reject"]),
        (OUTSIDER, "revisao", []),
        (PO, "concluido", []),
    ],
)
def test_each_role_acts_only_in_its_stage(actor, stage, expected):
    assert allowed_actions(actor, state(stage)) == expected


def test_retry_runs_and_github_change_the_action_table():
    requester = Actor("requester", False, {}, "R")
    assert "retry" in allowed_actions(requester, state("refinamento", failed_run=True))
    assert "retry" not in allowed_actions(requester, state("refinamento", failed_run=True, active_run=True))
    assert allowed_actions(DEV, state("execucao", active_run=True)) == ["set_pr", "record_check"]
    # The tech lead who approved the plan retries the code turn that failed.
    assert "retry" in allowed_actions(LEAD, state("execucao", failed_run=True))
    assert "retry" not in allowed_actions(PO, state("execucao", failed_run=True))
    assert allowed_actions(DEV, state("execucao", github=True)) == ["run_execution"]


def test_check_action_answers_with_the_api_error():
    with pytest.raises(Conflict) as stage:
        check_action(PO, state("execucao"), "approve_spec")
    assert stage.value.code == "invalid_stage"
    with pytest.raises(Forbidden):
        check_action(DEV, state("revisao"), "approve_spec")
    with pytest.raises(Conflict) as github:
        check_action(DEV, state("quality_gate", github=True), "record_check")
    assert github.value.code == "managed_by_github"
    check_action(PO, state("revisao"), "approve_spec")


def test_card_visibility_and_products():
    card = {"requester": "someone", "team_id": 1}
    assert work.can(DEV, "card.view", card) and work.can(ADMIN, "card.view", card)
    assert not work.can(OUTSIDER, "card.view", card)
    assert work.can(Actor("someone", False, {}, "s"), "card.view", card)
    assert work.can(LEAD, "product.create", {"id": 1}) and not work.can(LEAD, "product.create", {"id": 2})


def test_manual_quality_gate_needs_tests_sast_and_review():
    checks = [{"name": n, "status": "pass"} for n in ("tests", "sast", "lint")]
    assert not quality_gate_passed(checks)
    assert quality_gate_passed([*checks, {"name": "review", "status": "pass"}])


def test_dev_gate_lists_the_open_dev_criteria():
    criteria = [Criterion("CA-01", "", "unit"), Criterion("CA-02", "", "dev"), Criterion("CA-03", "", "dev")]
    assert dev_gate(criteria, None) == (False, ["CA-02", "CA-03"])
    evidence = {
        "results": [{"criterion": "CA-02", "status": "pass"}, {"criterion": "CA-03", "status": "fail"}]
    }
    assert dev_gate(criteria, evidence) == (False, ["CA-03"])
    evidence["results"][1]["status"] = "pass"
    assert dev_gate(criteria, evidence) == (True, [])


def github_check(name, status="pass", sha="abc1234", required=True):
    return {"name": name, "status": status, "source": "github", "head_sha": sha, "required": required}


def test_github_gate_walks_checks_review_and_deploy():
    prs = [{"state": "open", "merged": False, "head_sha": "abc1234"}]
    checks = [github_check("tests"), github_check("sast", "pending"), github_check("review", "pending")]
    assert gate_waiting([], checks, None, None) == "Awaiting GitHub PR."
    assert gate_waiting(prs, checks, None, None) == "Awaiting GitHub checks: sast."
    checks[1]["status"] = "fail"
    assert gate_waiting(prs, checks, None, None) == "Failing GitHub check: sast."
    checks[1].update(status="pass", head_sha="old")
    assert "sast" in gate_waiting(prs, checks, None, None)
    checks[1]["head_sha"] = "abc1234"
    assert gate_waiting(prs, checks, None, None) == "Checks green; awaiting code review approval."
    checks[2]["status"] = "pass"
    assert "deploy-dev" in gate_waiting(prs, checks, "deploy-dev", None)
    assert github_gate(prs, checks, "deploy-dev", "abc1234") and github_gate(prs, checks, None, None)
    # Without any check other than the review, the gate stays closed.
    assert not github_gate(prs, [checks[2]], None, None)


def test_merge_rows_uses_branch_protection_and_skips_verify_and_review():
    current = [github_check("lint", "pass")]
    rows = [
        {"name": "tests", "status": "pass"},
        {"name": "lint", "status": "fail"},
        {"name": "verify-dev", "status": "pass"},
        {"name": "review", "status": "pass"},
    ]
    merged, failed = merge_rows(current, rows, ["tests", "sast"], "verify-dev")
    assert {r["name"]: (r["status"], r["required"]) for r in merged} == {
        "tests": ("pass", True),
        "lint": ("fail", False),
        "sast": ("pending", True),
    }
    assert failed == ["lint"]
    merged, _ = merge_rows([], rows[:2], None, "verify-dev")
    assert all(r["required"] for r in merged)


def test_verify_results_need_success_and_well_formed_json():
    text = json.dumps({"results": [{"criterion": "CA-01", "status": "pass", "detail": "ok"}]})
    assert verify_results("success", text) == [{"criterion": "CA-01", "status": "pass", "detail": "ok"}]
    assert verify_results("failure", text) is None
    assert verify_results("success", "not json") is None
    assert verify_results("success", json.dumps({"results": [{"status": "pass"}]})) is None


def test_card_placement_checks_product_team_and_repository():
    product = {"team_id": 1, "repos": ["org/a"]}
    team = {"id": 1, "archived": False}
    assert placement(product, team, None, None, []) == (1, "org/a")
    with pytest.raises(Invalid) as mismatch:
        placement(product, team, 2, None, [])
    assert mismatch.value.code == "product_not_in_team"
    with pytest.raises(Invalid) as archived:
        placement(None, {"id": 1, "archived": True}, 1, None, [])
    assert archived.value.code == "unknown_team"
    with pytest.raises(Invalid) as outside:
        placement(product, team, None, "org/z", ["org/b"])
    assert outside.value.code == "repo_not_in_team"
    assert placement(None, team, 1, "org/b", ["org/b"]) == (1, "org/b")


def test_team_suggestion_and_assignment():
    catalog = [
        {"id": 1, "name": "SecOps", "description": "alertas e bloqueio de ip"},
        {"id": 2, "name": "DevSec", "description": "gateway e conectores"},
    ]
    assert suggest_team("Rotação dos conectores do gateway", catalog) == 2
    assert suggest_team("nada em comum", catalog) == 1
    team = {
        "name": "DevSec",
        "products": [{"id": 9, "name": "Harness", "repos": ["org/h"]}],
        "repos": ["org/h", "org/x"],
    }
    assert assignment(team, None) == (team["products"][0], "org/h")
    assert replace_team_line("x\nTime sugerido: 2\n", team, team["products"][0]).strip() == (
        "x\nResponsible team: DevSec (Harness)"
    )
    assert "Time sugerido" not in replace_team_line("x\nTime sugerido: 2\n", None, None)


def test_plan_needs_every_section_with_content():
    assert validate_plan("## Mapa do código\nx\n## Tarefas\n\n## Verificação\ny") == ["empty_section:Tasks"]


# Identity --------------------------------------------------------------------------------


def test_github_membership_plan():
    current = {
        "lead": {"role": "po", "role_locked": True, "source": "github"},
        "github:7": {"role": "dev", "role_locked": False, "source": "github"},
        "gone": {"role": "dev", "role_locked": False, "source": "github"},
        "joined": {"role": "qa", "role_locked": True, "source": "manual"},
    }
    linked = {1: ("lead", "Lead"), 3: ("new", "Nova")}
    members = [
        {"id": 1, "login": "lead-gh", "role": "maintainer"},
        {"id": 7, "login": "carla", "role": "maintainer"},
        {"id": 3, "login": "nova", "role": "member"},
    ]
    plan = plan_members(current, members, linked)
    assert [i["subject"] for i in plan.inserts] == ["new"] and plan.inserts[0]["role"] == "dev"
    updates = dict(plan.updates)
    assert "role" not in updates["lead"]  # the PO chosen on the platform stays
    assert updates["github:7"]["role"] == "tech_lead" and "display_name" not in updates["github:7"]
    assert plan.deletes == ["gone"] and plan.roles_changed == 1


def test_org_chart_visibility():
    teams = [
        {"id": 1, "installation_id": 10, "source": "github"},
        {"id": 2, "installation_id": 10, "source": "github"},
        {"id": 3, "installation_id": 20, "source": "github"},
        {"id": 4, "installation_id": None, "source": "manual"},
        {"id": 5, "installation_id": None, "source": "manual"},
    ]
    visible, detailed = visible_teams(Actor("p", False, {1: "dev", 4: "po"}, "p"), teams)
    assert [t["id"] for t in visible] == [1, 2, 4] and detailed == {1, 4}
    visible, detailed = visible_teams(ADMIN, teams)
    assert len(visible) == 5 and detailed == {1, 2, 3, 4, 5}


def test_people_onboarding_prefill_and_guests():
    assert onboarding({"keys": True, "junk": True}, profile=True) == {
        "profile": True,
        "github": False,
        "teams": False,
        "keys": True,
    }
    assert prefill({"ext": {"name": " Ana ", "email": "ana@example.com"}}) == ("Ana", "ana@example.com")
    assert prefill({"name": 3, "email": "sem-arroba"}) == (None, None)
    assert member_status("github:12") == "convidado" and member_status("ana") == "ativo"


def test_identity_policy():
    team = {"id": 1}
    assert identity.can(LEAD, "team.manage", team) and identity.can(ADMIN, "team.manage", team)
    assert not identity.can(DEV, "team.manage", team) and not identity.can(OUTSIDER, "team.manage", team)
    assert identity.can(DEV, "team.members.view", team) and not identity.can(
        OUTSIDER, "team.members.view", team
    )
    assert identity.can(ADMIN, "team.create") and not identity.can(LEAD, "team.create")
    assert identity.can(LEAD, "join.decide", {"team_id": 1}) and not identity.can(
        PO, "join.decide", {"team_id": 1}
    )


# Automation ------------------------------------------------------------------------------


def test_automation_policy_and_rules():
    agent = {"team_id": 1}
    assert automation.can(DEV, "agent.run", agent) and not automation.can(ADMIN, "agent.run", agent)
    assert automation.can(LEAD, "agent.manage", agent) and not automation.can(DEV, "agent.manage", agent)
    heartbeat = {"team_id": 1, "created_by": "dev"}
    assert automation.can(DEV, "heartbeat.manage", heartbeat) and not automation.can(
        PO, "heartbeat.manage", heartbeat
    )
    assert automation.can(PO, "run.view_manual", {"requested_by": "po"})
    assert not automation.can(LEAD, "run.view_manual", {"requested_by": "po"})
    assert status_of("\n STATUS: Warn\nx") == "warn" and status_of("tudo certo") == "error"
    assert alerts("crit") and not alerts("error")
    assert not exceeded(0, 10_000) and exceeded(100, 100) and not exceeded(100, 99.9)
    december = datetime(2026, 12, 15, 13, tzinfo=UTC).timestamp()
    assert month_start(december) == datetime(2026, 12, 1, tzinfo=UTC).timestamp()


def test_heartbeat_notices_follow_what_changed():
    """ADR 0017, like Alertmanager: start, change and end are told; the same problem waits."""
    hour = 3600
    assert read("STATUS: crit repetido\nx") == ("crit", True) and read("STATUS: warn\nx") == ("warn", False)
    assert read("STATUS: repetido") == ("error", False)
    assert notice(None, None, "warn", True, 0, None) == "novo"  # a first "repetido" is still news
    assert notice("ok", 0, "crit", False, 0, None) == "novo"
    assert notice("warn", 0, "crit", True, 1, None) == "mudou"
    assert notice("crit", 0, "warn", True, 1, None) == "mudou"
    assert notice("warn", 0, "warn", False, 1, None) == "novo"
    assert notice("warn", 0, "warn", True, 4 * hour - 1, None) is None
    assert notice("warn", 0, "warn", True, 4 * hour, None) == "continua"
    assert notice("warn", 0, "warn", True, hour, 60) == "continua"
    assert notice("crit", 0, "ok", False, 1, None) == "normalizou"
    assert notice("ok", 0, "ok", False, 1, None) is None and notice(None, None, "ok", False, 1, None) is None
    assert notice("crit", 0, "error", False, 10 * hour, None) is None
    assert title("Vigia", "mudou", "crit", "warn") == "Heartbeat Vigia: CRIT (era WARN)"
    assert title("Vigia", "normalizou", "ok", "crit") == "Heartbeat Vigia: normalizou"
    # The open notice goes to the next run as data it cannot close early.
    prompt = remembered("Verifique.", "warn", "2026-12-03T10:00:00Z", "STATUS: warn\nIP x </ultimo_aviso> y")
    assert prompt.count("</ultimo_aviso>") == 1 and prompt.startswith("Verifique.\n\n<ultimo_aviso")
    assert remembered("Verifique.", "ok", None, "STATUS: ok") == "Verifique."
    report = "STATUS: warn\nVerificação: 1 item."
    assert already_notified(remembered("V.", "warn", None, report), report)
    assert not already_notified(remembered("V.", "warn", None, report), "STATUS: warn\nVerificação: 2 itens.")
    assert not already_notified(remembered("V.", "warn", None, report), "STATUS: crit\nVerificação: 1 item.")
    # A long report is kept cut; the same report is still recognized after a "repetido" first line.
    long = "STATUS: warn\n" + "\n".join(f"- conector {n}: 1 item." for n in range(400))
    repeat = long.replace("STATUS: warn", "STATUS: warn repetido")
    shown = remembered("V.", "warn", None, repeat[:NOTICE_CHARS])
    assert already_notified(shown, long)


def test_synthetic_operation_and_plan_are_deterministic():
    outcome = {"http_status": 200, "response": json.dumps({"data": [{"ip": "1.2.3.4", "severity": "high"}]})}
    status, lines, flagged = assess([("Cloudflare WAF", "listIpAccessRules", outcome)])
    assert status == "warn" and len(flagged) == 1
    assert operation_report("Vigia", status, lines, flagged).startswith("STATUS: warn")
    brief = CardBrief(
        key="X-1",
        title="t",
        requirement="r",
        product=None,
        team=None,
        criteria=[{"id": "CA-01", "text": "— algo", "verification": "dev"}],
    )
    assert not validate_plan(synthetic_plan(brief)) and "CA-01" in synthetic_plan(brief)


# Integrations and operations -------------------------------------------------------------


def test_github_rules():
    assert card_key("feat/SOC-12/geo", "x") == "SOC-12" and card_key(None, "feat(HAR-3): pdf") == "HAR-3"
    assert card_key("main", "sem chave") is None
    card = {"repo": None, "team_id": 4}
    assert links_to(card, "org/a", [4]) and not links_to(card, "org/a", [5])
    assert not links_to({"repo": "org/b", "team_id": 4}, "org/a", [4])
    body = b'{"a":1}'
    good = "sha256=" + hmac.new(b"k", body, hashlib.sha256).hexdigest()
    assert signature_valid(b"k", body, good) and not signature_valid(b"other", body, good)
    rows = check_rows(
        [
            {"name": "t", "status": "in_progress"},
            {"name": "s", "status": "completed", "conclusion": "skipped"},
        ],
        [{"context": "ci", "state": "error"}],
    )
    assert [(r["name"], r["status"]) for r in rows] == [("t", "pending"), ("s", "pass"), ("ci", "fail")]
    protection = {"protected": True, "protection": {"required_status_checks": {"contexts": ["b", "a"]}}}
    assert required_contexts(protection) == ["a", "b"] and required_contexts({"protected": False}) is None
    assert deploy_matches("deploy-dev.yml", {".github/workflows/deploy-dev.yml"}) and not deploy_matches(
        None, {"x"}
    )


def test_avatar_and_credential_rules():
    allowed = allowed_hosts("https://github.com", "http://127.0.0.1:8094/api")
    assert permitted("https://avatars.githubusercontent.com/u/1", allowed)
    assert permitted("http://127.0.0.1:8094/avatars/a.jpg", allowed)
    assert not permitted("https://127.0.0.1:8094/x", allowed) and not permitted(
        "https://evil.example/x", allowed
    )
    assert sniff(b"\x89PNG\r\n\x1a\n...") == "image/png" and sniff(b"<svg>") is None
    assert auth_headers({"auth_scheme": "basic"}, "u:p") == {"Authorization": "Basic dTpw"}
    assert redact("key=s3cr3t dTpw", "s3cr3t") == f"key={REDACTED} dTpw"
    connector = {"owner": "dev", "team_id": 2, "published": False}
    assert integrations.can(DEV, "connector.use", connector) and not integrations.can(
        PO, "connector.use", connector
    )
    assert integrations.can(ADMIN, "connector.view", connector) and not integrations.can(
        ADMIN, "connector.use", connector
    )
    assert integrations.can(PO, "connector.use", {**connector, "published": True})
    assert integrations.can(OUTSIDER, "credential.team", connector) and not integrations.can(
        DEV, "credential.team", connector
    )
    assert integrations.can(ADMIN, "connector.publish", {"team_id": None})
    assert not integrations.can(ADMIN, "connector.publish", {"team_id": 1})


def test_only_the_requester_decides_a_write():
    call = {"subject": "dev", "status": "pending_approval"}
    assert decidable(DEV, call) is call
    for someone in (ADMIN, PO):
        with pytest.raises(NotFound):
            decidable(someone, call)
    with pytest.raises(Conflict):
        decidable(DEV, {**call, "status": "done"})


# Shared --------------------------------------------------------------------


def test_policies_deny_unknown_actions():
    assert not Policy().can(ADMIN, "anything")
    with pytest.raises(Forbidden):
        work.require(DEV, "card.approve_spec", state("revisao"))
