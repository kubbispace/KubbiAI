"""Demo: saved dashboards (ADR 0012) on the edges' ELKs, made through the platform's API.

Run after `scripts/demo_edges.py` (SecOps and SOC need an ELK on each edge). Run again safely: a
dashboard with the same title is left alone. It creates, as Analista A:
- "Logins falhos por edge", saved in SecOps, shared with SOC, refreshing every 15 min;
- "Tráfego por tipo de evento", saved in SecOps, visible to the whole organization;
- "Origens de logon falho no ZONE3", temporary (what the AI leaves after a chat, until saved).

    uv run python scripts/demo_dashboards.py
"""

from __future__ import annotations

import sys

from demo_devsec_mock import call, login

PERIOD = {"id": "periodo", "tipo": "periodo", "opcoes": ["1h", "6h", "24h", "7d"], "padrao": "24h"}
EDGES = {"id": "edges", "tipo": "edges"}
FAILED = {"term": {"event.action": "logon-failed"}}


def failed_logons() -> dict:
    return {
        "filtros": [PERIOD, EDGES],
        "consultas": [
            {
                "id": "falhas",
                "conector": "elk",
                "acao": "search",
                "edges": "todos",
                "parametros": {
                    "index": "logs-*",
                    "start": "{{periodo}}",
                    "query": FAILED,
                    "size": 0,
                    "aggs": {
                        "por_hora": {"date_histogram": {"field": "@timestamp", "fixed_interval": "1h"}},
                        "origens": {"terms": {"field": "source.ip", "size": 10}},
                        "contas": {"terms": {"field": "user.name", "size": 10}},
                    },
                },
            }
        ],
        "blocos": [
            {"tipo": "numero", "titulo": "Logins falhos", "consulta": "falhas"},
            {
                "tipo": "numero",
                "titulo": "Edges que responderam",
                "consulta": "falhas",
                "linhas": "edges",
                "y": "ok",
            },
            {
                "tipo": "numero",
                "titulo": "Contas atacadas",
                "consulta": "falhas",
                "linhas": "agg:contas",
                "y": "contas",
                "agregacao": "distintos",
            },
            {
                "tipo": "numero",
                "titulo": "Origens distintas (top 10 por edge)",
                "consulta": "falhas",
                "linhas": "agg:origens",
                "y": "origens",
                "agregacao": "distintos",
            },
            {
                "tipo": "linha",
                "titulo": "Logins falhos por hora",
                "subtitulo": "Somando os edges escolhidos.",
                "consulta": "falhas",
                "linhas": "agg:por_hora",
                "x": "por_hora",
                "y": "count",
            },
            {
                "tipo": "colunas",
                "titulo": "Logins falhos por edge",
                "subtitulo": "Cada edge respondeu pelo próprio ELK.",
                "consulta": "falhas",
                "linhas": "edges",
                "x": "_edge",
                "y": "total",
            },
            {
                "tipo": "tabela",
                "titulo": "Origens com mais falhas",
                "consulta": "falhas",
                "linhas": "agg:origens",
                "x": "origens",
                "y": "count",
                "limite": 10,
                "largura": 1,
            },
            {
                "tipo": "tabela",
                "titulo": "Contas com mais falhas",
                "consulta": "falhas",
                "linhas": "agg:contas",
                "x": "contas",
                "y": "count",
                "limite": 10,
                "largura": 1,
            },
        ],
    }


def traffic() -> dict:
    return {
        "filtros": [PERIOD, EDGES],
        "consultas": [
            {
                "id": "eventos",
                "conector": "elk",
                "acao": "search",
                "edges": "todos",
                "parametros": {
                    "index": "logs-*",
                    "start": "{{periodo}}",
                    "size": 0,
                    "aggs": {
                        "por_hora": {
                            "date_histogram": {"field": "@timestamp", "fixed_interval": "1h"},
                            "aggs": {"acoes": {"terms": {"field": "event.action", "size": 5}}},
                        },
                        "acoes": {"terms": {"field": "event.action", "size": 5}},
                    },
                },
            }
        ],
        "blocos": [
            {"tipo": "numero", "titulo": "Eventos", "consulta": "eventos"},
            {
                "tipo": "linha",
                "titulo": "Eventos por hora e tipo",
                "consulta": "eventos",
                "linhas": "agg:por_hora",
                "x": "por_hora",
                "y": "count",
                "serie": "acoes",
                "largura": 2,
            },
            {
                "tipo": "colunas",
                "titulo": "Eventos por tipo",
                "consulta": "eventos",
                "linhas": "agg:acoes",
                "x": "acoes",
                "y": "count",
            },
            {
                "tipo": "texto",
                "titulo": "Como ler",
                "texto": "Os logins falhos sobem no horário comercial e no **ZONE3**. "
                "Os números vêm do ELK de cada edge, com o acesso de quem abre o dashboard.",
            },
        ],
    }


def zone3_sources() -> dict:
    return {
        "filtros": [{**PERIOD, "padrao": "6h"}],
        "consultas": [
            {
                "id": "zone-3",
                "conector": "elk",
                "acao": "search",
                "edges": ["zone-3"],
                "parametros": {
                    "index": "logs-*",
                    "start": "{{periodo}}",
                    "query": FAILED,
                    "size": 20,
                    "aggs": {"origens": {"terms": {"field": "source.ip", "size": 8}}},
                },
            }
        ],
        "blocos": [
            {"tipo": "numero", "titulo": "Logins falhos no ZONE3", "consulta": "zone-3"},
            {
                "tipo": "colunas",
                "titulo": "Por origem",
                "consulta": "zone-3",
                "linhas": "agg:origens",
                "x": "origens",
                "y": "count",
            },
            {
                "tipo": "tabela",
                "titulo": "Últimos eventos",
                "consulta": "zone-3",
                "colunas": ["@timestamp", "host.name", "user.name", "source.ip"],
                "limite": 20,
            },
        ],
    }


def main():
    client = login()
    teams = {t["name"]: t for t in call(client, "GET", "/teams")["data"]}
    if "SecOps" not in teams or "SOC" not in teams:
        sys.exit("SecOps e SOC ainda não vieram do GitHub simulado.")
    secops, soc = teams["SecOps"]["id"], teams["SOC"]["id"]
    have = {d["title"] for d in call(client, "GET", "/dashboards")["data"]}

    def make(title: str, description: str, spec: dict) -> dict | None:
        if title in have:
            print("já existe:", title)
            return None
        made = call(
            client,
            "POST",
            "/dashboards",
            {"title": title, "description": description, "spec": spec, "team_id": secops},
        )
        print("criado:", title, made["url"])
        return made

    first = make(
        "Logins falhos por edge",
        "Falhas de autenticação em todos os edges, por hora, origem e conta.",
        failed_logons(),
    )
    if first:
        call(client, "PATCH", f"/dashboards/{first['id']}", {"keep": True, "refresh": "15min"})
        call(
            client,
            "PUT",
            f"/dashboards/{first['id']}/shares",
            {"shares": [{"kind": "time", "ref": soc, "role": "ver"}], "org_view": False},
        )
    second = make(
        "Tráfego por tipo de evento",
        "Volume de eventos dos edges por tipo, para a reunião diária.",
        traffic(),
    )
    if second:
        call(client, "PATCH", f"/dashboards/{second['id']}", {"keep": True, "refresh": "1h"})
        call(client, "PUT", f"/dashboards/{second['id']}/shares", {"shares": [], "org_view": True})
    make(
        "Origens de logon falho no ZONE3",
        "Feito numa conversa: quem está errando senha no ZONE3.",
        zone3_sources(),
    )
    for dashboard in call(client, "GET", "/dashboards")["data"]:
        data = call(client, "POST", f"/dashboards/{dashboard['id']}/data", {})
        states = ", ".join(f"{q['id']}={q['status']}" for q in data["queries"])
        print(f"  {dashboard['title']}: {len(data['blocks'])} blocos, {states}")


if __name__ == "__main__":
    main()
