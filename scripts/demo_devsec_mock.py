"""Demo mock: DevSec as a software team at work, SecOps and SOC handling incidents.

Only for the demo (synthetic data). Everything goes through the platform's and the simulated GitHub's
own APIs, the way people and tools would:
- DevSec's space is a developer space; SecOps and SOC are security operations spaces;
- alert-type items that landed in DevSec by mistake are cancelled with a note;
- DevSec gets stories and bugs at every stage of the AI pipeline: the AI writes the spec and the plan,
  the spec is approved, the plan opens a PR in `kubbiai-demo/kubbiai`, CI runs (one SAST failure),
  review, deploy to dev, verification, release approval and merge;
- plus an epic and day-to-day tasks with people, points and labels.
Run it again: what already exists (by title) is left alone.

    uv run python scripts/demo_devsec_mock.py
"""

from __future__ import annotations

import re
import sys
import time
from html.parser import HTMLParser

import httpx

GATEWAY = "http://127.0.0.1:8081"
API = GATEWAY + "/kubbi/platform/api"
GITHUB = "http://127.0.0.1:8094"
REPO = "kubbiai-demo/kubbiai"

# Pipeline cards: where each one stops, who owns it, points and labels.
CARDS = [
    {
        "title": "Exportar casos do SOC em CSV pela API",
        "requirement": "O analista do SOC precisa exportar os casos filtrados em CSV pela API do Harness, "
        "com data, severidade, host e responsável. Respeitar os filtros aplicados e no máximo 50 mil linhas.",
        "stop": "revisao",
        "owner": "fernanda-produto",
        "points": 5,
        "labels": ["backend", "api"],
    },
    {
        "title": "Paginação por search_after no conector do Elastic",
        "requirement": "O conector do Elastic Security deve paginar "
        "com point in time e search_after, ordenando "
        "por @timestamp e kibana.alert.uuid, para não perder alertas quando mais de 500 chegam no mesmo "
        "segundo.",
        "stop": "ci",
        "owner": "carla-devsec",
        "points": 5,
        "labels": ["backend", "conectores"],
        "epic": True,
    },
    {
        "title": "Limitar tentativas de login no portal por IP",
        "requirement": "Após 5 falhas de login seguidas do mesmo "
        "IP, bloquear novas tentativas por 15 minutos "
        "e registrar o bloqueio na auditoria. O suporte precisa conseguir liberar o IP manualmente.",
        "stop": "sast_falhou",
        "owner": "juliana-devsec",
        "points": 3,
        "labels": ["backend", "seguranca"],
    },
    {
        "title": "Cache do catálogo de modelos com expiração de 1 hora",
        "requirement": "O catálogo de modelos de cada provedor deve ficar "
        "em cache por 1 hora, com renovação em "
        "segundo plano e indicação de quando foi lido pela última vez na tela de Integrações.",
        "stop": "dev",
        "owner": "analista-b",
        "points": 3,
        "labels": ["backend", "frontend"],
    },
    {
        "title": "Renovar o token do Falcon 120 segundos antes de expirar",
        "requirement": "O conector do CrowdStrike Falcon deve renovar o "
        "token OAuth2 120 segundos antes do fim "
        "da validade e renovar uma vez ao receber 401, sem perder a leitura em andamento.",
        "stop": "aprovacao",
        "owner": "carla-devsec",
        "points": 2,
        "labels": ["backend", "conectores"],
        "epic": True,
    },
    {
        "title": "Corrigir timeout no proxy de modelos com stream longo",
        "requirement": "Respostas em stream acima de 2 minutos são "
        "cortadas pelo proxy de modelos. O proxy deve "
        "manter o stream enquanto houver dados, respeitando o limite total configurado.",
        "stop": "concluido",
        "owner": "juliana-devsec",
        "points": 2,
        "labels": ["bug", "backend"],
    },
]
EPIC = {
    "type": "epic",
    "title": "Conectores declarativos v2",
    "description_md": "Manifestos YAML para as fontes de alerta e ferramentas: paginação, tokens, regiões e "
    "testes de contrato para cada conector.",
    "status": "em_andamento",
    "owner": "analista-a",
    "labels": ["conectores"],
}
TASKS = [
    {
        "type": "bug",
        "title": "Aviso de erro some antes de dar tempo de ler",
        "description_md": "O toast de erro fecha em 3 s; mensagens longas não dão tempo de leitura.",
        "status": "em_andamento",
        "owner": "analista-b",
        "points": 1,
        "labels": ["frontend"],
    },
    {
        "type": "story",
        "title": "Documentar o contrato do runtime de conectores",
        "description_md": "Explicar no guia os blocos do manifesto, a interpolação e os limites.",
        "status": "priorizado",
        "owner": "fernanda-produto",
        "points": 3,
        "labels": ["docs"],
    },
    {
        "type": "story",
        "title": "Atualizar dependências com CVE alta apontada pelo npm audit",
        "description_md": "Três pacotes do front com CVE alta; aguardando a versão corrigida do fornecedor.",
        "status": "blocked",
        "owner": "juliana-devsec",
        "points": 1,
        "labels": ["seguranca", "frontend"],
    },
]
STEPS = {
    "revisao": [],
    "ci": ["approve"],
    "sast_falhou": ["approve", "check:tests:success", "check:sast:failure"],
    "dev": ["approve", "check:tests:success", "check:sast:success", "review:approved", "deploy:success"],
    "aprovacao": [
        "approve",
        "check:tests:success",
        "check:sast:success",
        "review:approved",
        "deploy:success",
        "verify",
    ],
    "concluido": [
        "approve",
        "check:tests:success",
        "check:sast:success",
        "review:approved",
        "deploy:success",
        "verify",
        "release",
        "merge",
    ],
}


class Fields(HTMLParser):
    """The hidden fields of the demo sign-in page."""

    def __init__(self):
        super().__init__()
        self.values: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "input" and data.get("type") == "hidden":
            self.values[data["name"]] = data.get("value", "")


def login() -> httpx.Client:
    client = httpx.Client(timeout=30, headers={"Origin": GATEWAY})
    start = client.get(GATEWAY + "/kubbi/login", params={"next": "/kubbi/app"})
    page = client.get(start.headers["location"])
    form = Fields()
    form.feed(page.text)
    back = client.post("http://127.0.0.1:8090/authorize", data={**form.values, "subject": "demo-analyst"})
    client.get(back.headers["location"])
    if client.get(API + "/me").status_code != 200:
        sys.exit("Não consegui entrar na demo como Analista A.")
    return client


def call(client: httpx.Client, method: str, path: str, body=None, **kwargs):
    response = client.request(method, API + path, json=body, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path}: {response.status_code} {response.text[:300]}")
    return response.json() if response.content else None


def wait(client, key: str, ready, what: str, seconds: float = 180):
    deadline = time.time() + seconds
    while time.time() < deadline:
        card = call(client, "GET", f"/cards/{key}")
        if ready(card):
            return card
        time.sleep(1.5)
    raise RuntimeError(f"{key}: esperei demais por {what}")


def github(client: httpx.Client, card: dict, action: str):
    pr = card["prs"][0]
    name = re.search(r"/([^/]+)/pull/\d+", pr["url"])[1]
    client.post(GITHUB + "/_demo/event", data={"repo": name, "number": pr["number"], "action": action})


def item(client, key: str) -> dict:
    return call(client, "GET", f"/work/items/{key}")


def patch(client, key: str, body: dict):
    current = item(client, key)
    call(client, "PATCH", f"/work/items/{key}", body, headers={"If-Match": f'"{current["version"]}"'})


def main():
    client = login()
    teams = {t["name"]: t for t in call(client, "GET", "/teams")["data"]}
    devsec = teams.get("DevSec")
    if devsec is None:
        sys.exit("O time DevSec ainda não veio do GitHub: conclua a instalação do GitHub App na demo.")
    people = {m.get("github_login"): m["subject"] for t in teams.values() for m in t.get("members") or []}

    # Spaces: DevSec develops; SecOps and SOC handle incidents.
    call(client, "PUT", "/work/config/space-types", {"team_id": devsec["id"], "preset": "desenvolvimento"})
    for name in ("SecOps", "SOC"):
        if name in teams:
            call(
                client,
                "PUT",
                "/work/config/space-types",
                {"team_id": teams[name]["id"], "preset": "operacao_seguranca"},
            )

    found = call(client, "POST", "/work/items/search", {"limit": 200})["data"]
    mine = [i for i in found if i.get("team_id") == devsec["id"]]
    for misplaced in [
        i
        for i in mine
        if i.get("type") in ("siem_alert", "incident")
        and i.get("status_category") not in ("done", "cancelled")
    ]:
        call(
            client,
            "POST",
            f"/work/items/{misplaced['key']}/transitions",
            {
                "to_status": "cancelado",
                "comment": "Alerta de teste aberto no DevSec por engano: alertas são do SOC e da SecOps.",
            },
        )
        print("cancelado", misplaced["key"])
    titles = {i["title"]: i for i in mine}

    epic = titles.get(EPIC["title"])
    if epic is None:
        epic = call(
            client,
            "POST",
            "/work/items",
            {
                "type": EPIC["type"],
                "team_id": devsec["id"],
                "title": EPIC["title"],
                "description_md": EPIC["description_md"],
                "labels": EPIC["labels"],
                "assignee": people.get(EPIC["owner"]),
            },
        )
        call(client, "POST", f"/work/items/{epic['key']}/transitions", {"to_status": EPIC["status"]})
        print("épico", epic["key"])

    for task in TASKS:
        if task["title"] in titles:
            continue
        created = call(
            client,
            "POST",
            "/work/items",
            {
                "type": task["type"],
                "team_id": devsec["id"],
                "title": task["title"],
                "description_md": task["description_md"],
                "labels": task["labels"],
                "estimate": task["points"],
                "assignee": people.get(task["owner"]),
            },
        )
        call(client, "POST", f"/work/items/{created['key']}/transitions", {"to_status": task["status"]})
        print("tarefa", created["key"], task["status"])

    pending = []
    for spec in CARDS:
        if spec["title"] in titles:
            continue
        card = call(
            client,
            "POST",
            "/cards",
            {
                "title": spec["title"],
                "requirement": spec["requirement"],
                "team_id": devsec["id"],
                "repo": REPO,
            },
        )
        pending.append((spec, card["key"]))
        print("card", card["key"], "→", spec["stop"])

    for spec, key in pending:
        patch(
            client,
            key,
            {
                "assignee": people.get(spec["owner"]),
                "estimate": spec["points"],
                "labels": spec["labels"],
                **({"parent_key": epic["key"]} if spec.get("epic") else {}),
            },
        )
        card = wait(client, key, lambda c: c["stage"] == "revisao", "a spec da IA")
        for step in STEPS[spec["stop"]]:
            if step == "approve":
                version = card["artifacts"]["spec"]["version"]
                call(
                    client,
                    "POST",
                    f"/cards/{key}/actions",
                    {"action": "approve_spec", "data": {"version": version}},
                )
                card = wait(client, key, lambda c: bool(c.get("prs")), "o PR do plano")
            elif step == "release":
                card = wait(client, key, lambda c: c["stage"] == "aprovacao", "a etapa de aprovação")
                call(client, "POST", f"/cards/{key}/actions", {"action": "approve_release"})
                card = call(client, "GET", f"/cards/{key}")
            else:
                github(client, card, step)
                time.sleep(1.5)
                card = call(client, "GET", f"/cards/{key}")
        print(key, "parou em", card["stage"], "·", card.get("status_detail") or "")


if __name__ == "__main__":
    main()
