"""Demo: the edges (ADR 0011) — one ELK and one Palo Alto per datacenter, and a search on all of them.

The demo serves a copy of the synthetic tools per edge at /edges/<edge>; the executor of the demo
stack serves ZONE2–ZONE6 and ZONE08, and ZONE7 is central (the platform calls its tools itself).
This script, run again safely:
- puts the connections from before the edges (zone "zone-7", or none) on ZONE7;
- connects SecOps and SOC to a search-only ELK (no alerts read: those come from ZONE7) and a Palo
  Alto on every other edge;
- runs one ELK search on every edge and prints how each one answered (`_clusters`).

    uv run python scripts/demo_edges.py
"""

from __future__ import annotations

import sys
import time

from demo_devsec_mock import call, login

BASE = "http://127.0.0.1:8092"
CENTRAL = "zone-7"
LEGACY = {"elk": BASE + "/elastic", "panos": BASE + "/panos"}


def body(kind: str, edge: str) -> dict:
    root = f"{BASE}/edges/{edge}"
    if kind == "elk":
        return {
            "config": {"base_url": root + "/elastic", "space": "default", "kibana_url": root + "/kibana"},
            "secrets": {"api_key": "demo-elastic-sintetica"},
            "read_alerts": False,
        }
    return {
        "config": {"base_url": root + "/panos", "vsys": "vsys1", "rest_version": "v11.0", "admin": "soc-api"},
        "secrets": {"api_key": "demo-panos-sintetica"},
    }


def edge_of(source: dict) -> str | None:
    settings = source.get("settings") or {}
    return settings.get("edge") or settings.get("zone")


def main():
    client = login()
    teams = {t["name"]: t for t in call(client, "GET", "/teams")["data"]}
    targets = [teams[name] for name in ("SecOps", "SOC") if name in teams]
    if not targets:
        sys.exit("SecOps e SOC ainda não vieram do GitHub simulado.")
    edges = call(client, "GET", "/integrations/edges")["data"]
    others = [e["key"] for e in edges if e["enabled"] and not e["central"]]
    sources = call(client, "GET", "/integrations/alert-sources")["sources"]
    team_ids = {t["id"] for t in targets}
    # The connections from before the edges talk to ZONE7's tools: they belong to ZONE7.
    for source in sources:
        if source["team_id"] not in team_ids or source["kind"] not in LEGACY:
            continue
        if edge_of(source) in (None, "zone-7") and source["base_url"].rstrip("/") == LEGACY[source["kind"]]:
            call(
                client,
                "PATCH",
                f"/integrations/alert-sources/{source['id']}",
                {"edge": CENTRAL, "version": source["version"]},
            )
            print("movida para", CENTRAL.upper(), "→", source["kind"], source["team_name"])
    sources = call(client, "GET", "/integrations/alert-sources")["sources"]
    for team in targets:
        for kind in ("elk", "panos"):
            have = {edge_of(s) for s in sources if s["kind"] == kind and s["team_id"] == team["id"]}
            for edge in others:
                if edge in have:
                    continue
                call(
                    client,
                    "POST",
                    "/integrations/alert-sources",
                    {"kind": kind, "team_id": team["id"], "edge": edge, **body(kind, edge)},
                )
                print("conectado", kind, edge.upper(), "→", team["name"])
    # Executors ask for work every half second: give them a moment after a restart.
    for _ in range(20):
        edges = call(client, "GET", "/integrations/edges")["data"]
        if all(e["online"] for e in edges if e["enabled"]):
            break
        time.sleep(1)
    print("edges:", ", ".join(f"{e['key']}={'online' if e['online'] else 'offline'}" for e in edges))
    started = time.time()
    answer = call(
        client,
        "POST",
        "/integrations/tools/elk/search",
        {"edges": "todos", "params": {"index": "logs-*", "start": time.time() - 900, "size": 10}},
    )
    print(f"busca em {answer['_clusters']['total']} edges em {time.time() - started:.1f} s:")
    for edge, detail in answer["_clusters"]["details"].items():
        status, error = detail["status"], detail.get("error", "")
        print(f"  {edge:6} {status:10} hits={detail['hits']} took={detail['took']} {error}")
    hits = answer["result"]["hits.hits"]
    print("mais recentes:", ", ".join(f"{h['_edge']}:{h['_source']['host.name']}" for h in hits[:5]))


if __name__ == "__main__":
    main()
