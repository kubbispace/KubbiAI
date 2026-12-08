"""ADR 0016 — the Chat's code runs on runners that pull jobs: the cluster's pool or the person's own
computer (`kubbi ai runner`), which only ever gets that person's jobs and only runs them in a container."""

import base64
import json
import threading
import time

import pytest

from kubbiai.platform.operations.adapters import code_routes
from kubbiai.platform.operations.adapters.tables import code_jobs
from kubbiai.platform.operations.application.chat import placement_of
from tests.platform_fixtures import ADMIN, OTHER, THIRD, completion, organization, platform  # noqa: F401

R = "/code/runners"
CLAIM = "/kubbi/platform/code-runners/claim"
CONTAINER = {"isolation": "container", "runtime": "podman version 6.2.1", "version": "0.7.0", "slots": 1}
PROCESS = {**CONTAINER, "isolation": "process", "runtime": "processo"}


@pytest.fixture
def env(platform, monkeypatch):  # noqa: F811
    # The long poll holds a claim 20 s; a test runner asks again at once.
    monkeypatch.setattr(code_routes, "CLAIM_SECONDS", 0.3)
    organization(platform)
    return platform


def register(env, who, kind="pessoal", name="notebook-ana") -> dict:
    created = env.post(who, R, {"kind": kind, "name": name})
    assert created.status_code == 201, created.text
    return created.json()


def claim(env, token, body=CONTAINER):
    return env.client.post(CLAIM, json=body, headers={"Authorization": "Bearer " + token})


def report(env, token, job_id, result):
    return env.client.post(
        f"/kubbi/platform/code-runners/jobs/{job_id}",
        json=result,
        headers={"Authorization": "Bearer " + token},
    )


def job(env, subject, placement, code="print(1)"):
    return env.platform.code.submit(
        subject, None, {"language": "python", "code": code, "placement": placement, "timeout": 30}
    )


def test_each_job_goes_only_where_it_may_run(env):
    mine = register(env, OTHER)
    assert mine["token"].startswith("kbai_") and "token" not in json.dumps(env.get(OTHER, R).json())
    theirs = register(env, THIRD, name="desktop-bia")
    pool = register(env, ADMIN, kind="cluster", name="pool-zone-7")
    # Only an admin creates the cluster's pool; a person never sees someone else's computer.
    assert env.post(OTHER, R, {"kind": "cluster", "name": "x"}).json()["detail"] == "admin_only"
    assert [r["name"] for r in env.get(OTHER, R).json()["data"]] == ["notebook-ana"]
    # "Meu computador": the person's own runner, nobody else's, not the cluster.
    local = job(env, OTHER, "local")
    assert claim(env, theirs["token"]).status_code == 204
    assert claim(env, pool["token"], PROCESS).status_code == 204
    got = claim(env, mine["token"])
    assert got.status_code == 200 and got.json()["id"] == local and got.json()["code"] == "print(1)"
    done = report(
        env, mine["token"], local, {"exit_code": 0, "stdout": "1\n", "stderr": "", "duration_ms": 80}
    )
    assert done.status_code == 200
    finished = env.platform.code.repo.job(local)
    assert finished["status"] == "done" and finished["result"]["where"] == "seu computador"
    # Someone else's runner cannot answer for it.
    assert report(env, theirs["token"], local, {"exit_code": 0}).status_code == 409
    # Automatic: the cluster gets the first seconds; then the person's computer takes what waits.
    auto = job(env, OTHER, "auto")
    assert claim(env, mine["token"]).status_code == 204
    assert claim(env, pool["token"], PROCESS).json()["id"] == auto
    later = job(env, OTHER, "auto")
    with env.platform.code.uow.begin() as tx:
        tx.execute(code_jobs.update().where(code_jobs.c.id == later).values(created_at=time.time() - 10))
    assert claim(env, mine["token"]).json()["id"] == later
    # Admin's view: who is online, how many slots the cluster has and how many are busy.
    seen = env.get(ADMIN, "/code/pool").json()
    assert seen["cluster"]["online"] == 1 and seen["cluster"]["busy"] == 1
    assert env.get(OTHER, "/code/pool").json()["detail"] == "admin_only"


def test_a_personal_computer_only_runs_code_in_a_container_and_the_admin_can_turn_it_off(env):
    mine = register(env, OTHER)
    refused = claim(env, mine["token"], PROCESS)
    assert refused.status_code == 403 and refused.json()["detail"] == "container_required"
    assert claim(env, "kbai_wrong").status_code == 401
    assert env.put(OTHER, "/code/settings", {"local_allowed": False}).json()["detail"] == "admin_only"
    assert env.put(ADMIN, "/code/settings", {"local_allowed": False}).json()["local_allowed"] is False
    assert claim(env, mine["token"]).json()["detail"] == "local_runners_disabled"
    assert env.post(OTHER, R, {"name": "outro"}).json()["detail"] == "local_runners_disabled"
    env.put(ADMIN, "/code/settings", {"local_allowed": True})
    # Removing the computer on the platform stops it at once.
    assert env.delete(OTHER, f"{R}/{mine['runner']['id']}").status_code == 204
    assert claim(env, mine["token"]).status_code == 401
    # A job nobody takes fails as "no capacity" instead of hanging the conversation.
    stuck = job(env, THIRD, "local")
    with env.platform.code.uow.begin() as tx:
        tx.execute(code_jobs.update().where(code_jobs.c.id == stuck).values(created_at=time.time() - 600))
    assert env.platform.code.sweep() == 1
    assert env.platform.code.repo.job(stuck)["status"] == "expired"


def test_the_chat_runs_code_on_a_runner_with_earlier_results(env):
    pool = register(env, ADMIN, kind="cluster", name="pool-zone-7")
    seen: list[dict] = []
    stop = threading.Event()

    def runner():
        # The cluster's runner: asks for work and answers with what the "program" printed.
        while not stop.is_set():
            got = claim(env, pool["token"], PROCESS)
            if got.status_code != 200:
                continue
            work = got.json()
            seen.append(work)
            report(
                env,
                pool["token"],
                work["id"],
                {
                    "exit_code": 0,
                    "stdout": "4\n",
                    "stderr": "",
                    "duration_ms": 50,
                    "files": [
                        {"name": "grafico.png", "content": base64.b64encode(b"\x89PNG grafico").decode()}
                    ],
                },
            )

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    try:
        while not env.platform.code.available(OTHER):
            time.sleep(0.05)
        env.model_replies += [
            completion(
                tool_calls=[
                    {
                        "id": "busca1",
                        "type": "function",
                        "function": {
                            "name": "knowledge_search",
                            "arguments": json.dumps({"query": "deploy"}),
                        },
                    }
                ]
            ),
            completion(
                tool_calls=[
                    {
                        "id": "codigo1",
                        "type": "function",
                        "function": {
                            "name": "executar_codigo",
                            "arguments": json.dumps(
                                {"linguagem": "python", "codigo": "print(2 + 2)", "arquivos": ["busca1"]}
                            ),
                        },
                    }
                ]
            ),
            completion("Deu 4."),
        ]
        session = env.post(OTHER, "/chat/sessions").json()["data"]["id"]
        env.post(
            OTHER, f"/chat/sessions/{session}/prompt", {"text": "Quanto é 2 + 2?", "codigo_em": "cluster"}
        )
        env.settle()
    finally:
        stop.set()
        thread.join(timeout=5)
    assert "executar_codigo" in {t["function"]["name"] for t in env.model_requests[0]["tools"]}
    (work,) = seen
    assert work["code"] == "print(2 + 2)" and [i["name"] for i in work["inputs"]] == ["busca1.json"]
    data = env.get(OTHER, f"/chat/sessions/{session}/context").json()["data"]
    step = data["steps"][-1]
    assert (step["name"], step["status"]) == ("python", "ok")
    assert step["tool"] == "Python · cluster" and "4" in step["output"]
    assert data["messages"][-1]["text"] == "Deu 4." and data["code_placement"] == "cluster"
    tool_message = env.model_requests[-1]["messages"][-1]
    answer = json.loads(json.loads(tool_message["content"])["response"])
    assert answer["saida"] == "4\n"
    # The AI learns what the code produced; the person gets the file in the step.
    assert answer["arquivos_gerados"] == [{"nome": "grafico.png", "tamanho": 12, "tipo": "image/png"}]
    (made,) = step["files"]
    assert made["name"] == "grafico.png"
    assert env.get(OTHER, f"/code/files/{made['id']}").content == b"\x89PNG grafico"


def test_each_pod_of_the_pool_has_its_own_slots(env):
    pool = register(env, ADMIN, kind="cluster", name="pool-zone-7")
    first, second = job(env, OTHER, "cluster"), job(env, OTHER, "cluster")
    pod_a, pod_b = {**PROCESS, "instance": "pool-a"}, {**PROCESS, "instance": "pool-b"}
    assert claim(env, pool["token"], pod_a).json()["id"] == first
    # Pod A is full (one slot); pod B, with the same token, takes the next one.
    job(env, THIRD, "cluster")  # (two at a time per person: someone else's)
    assert claim(env, pool["token"], pod_a).status_code == 204
    assert claim(env, pool["token"], pod_b).json()["id"] == second
    seen = env.get(ADMIN, "/code/pool").json()["cluster"]
    assert (seen["online"], seen["slots"], seen["busy"]) == (2, 2, 2)
    assert claim(env, pool["token"], {**PROCESS, "instance": "../x"}).json()["detail"] == "invalid_instance"


def test_the_admin_approves_the_image_and_files_come_back_only_to_their_person(env):
    # A reference, never a flag: "--privileged" would become an option of `podman run`.
    for bad in ("--privileged", "ubuntu; rm -rf /", "UPPER/case"):
        refused = env.put(ADMIN, "/code/settings", {"image": bad})
        assert refused.status_code == 422 and refused.json()["detail"] == "invalid_image", bad
    approved = "registry.kubbi.example/kubbiai/sandbox:2026.12"
    assert env.put(ADMIN, "/code/settings", {"image": approved}).json()["image"] == approved
    mine = register(env, OTHER)
    work = job(env, OTHER, "local")
    got = claim(env, mine["token"]).json()
    assert got["id"] == work and got["image"] == approved and got["files"]["max"] == 8
    png = base64.b64encode(b"\x89PNG fake").decode()
    csv = base64.b64encode(b"ip,eventos\n10.0.0.1,42\n").decode()
    # Unsafe names and oversized files are refused whole.
    bad = report(env, mine["token"], work, {"exit_code": 0, "files": [{"name": "../x.png", "content": png}]})
    assert bad.status_code == 422 and bad.json()["detail"] == "invalid_files"
    big = base64.b64encode(b"x" * 1_000_001).decode()
    assert (
        report(
            env, mine["token"], work, {"exit_code": 0, "files": [{"name": "a.txt", "content": big}]}
        ).json()["detail"]
        == "files_too_large"
    )
    done = report(
        env,
        mine["token"],
        work,
        {
            "exit_code": 0,
            "stdout": "ok",
            "files": [{"name": "grafico.png", "content": png}, {"name": "eventos.csv", "content": csv}],
        },
    )
    assert done.status_code == 200, done.text
    files = env.platform.code.repo.job(work)["result"]["files"]
    assert [(f["name"], f["media_type"]) for f in files] == [
        ("grafico.png", "image/png"),
        ("eventos.csv", "text/csv"),
    ]
    assert files[1]["preview"].startswith("ip,eventos")
    image = env.get(OTHER, f"/code/files/{files[0]['id']}")
    assert image.status_code == 200 and image.content == b"\x89PNG fake"
    assert (
        image.headers["content-disposition"] == "inline"
        and "sandbox" in image.headers["content-security-policy"]
    )
    table = env.get(OTHER, f"/code/files/{files[1]['id']}")
    assert table.headers["content-disposition"].startswith("attachment")
    # Someone else's files do not exist for them (an admin included: they hold the person's data).
    assert env.get(THIRD, f"/code/files/{files[0]['id']}").status_code == 404
    assert env.get(ADMIN, f"/code/files/{files[0]['id']}").status_code == 404


def test_a_place_no_longer_offered_reads_as_automatic(env):
    # A conversation that kept a place the selector no longer has (the browser) runs as automatic.
    with pytest.raises(Exception) as refused:  # noqa: PT011 - the domain's Invalid
        env.platform.code.submit(OTHER, None, {"language": "python", "code": "1", "placement": "navegador"})
    assert getattr(refused.value, "code", "") == "invalid_placement"
    assert placement_of({"code_placement": "navegador"}) == "auto"
    assert placement_of({"code_placement": "local"}) == "local"
    assert placement_of(None) == "auto"
