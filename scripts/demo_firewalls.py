"""Demo: firewalls through the tool gateway (ADR 0010).

Connects the synthetic Palo Alto (through the edge executor of zone "zone-7") and FortiGate to SecOps
and SOC, runs a few reads, and leaves an IP block asked by an agent waiting for a person's approval
(Integrações → "Alterações aguardando aprovação"). Synthetic data only; run it again safely.

    uv run python scripts/demo_firewalls.py
"""

from __future__ import annotations

import sys

from demo_devsec_mock import API, call, login

BASE = "http://127.0.0.1:8092"
CONNECTIONS = {
    "panos": {
        "config": {"base_url": BASE + "/panos", "vsys": "vsys1", "rest_version": "v11.0", "admin": "soc-api"},
        "secrets": {"api_key": "demo-panos-sintetica"},
        "zone": "zone-7",
    },
    "fortigate": {
        "config": {"base_url": BASE + "/fortigate", "vdom": "root"},
        "secrets": {"api_key": "demo-fortigate-sintetica"},
        "zone": "",
    },
}


def main():
    client = login()
    teams = {t["name"]: t for t in call(client, "GET", "/teams")["data"]}
    targets = [teams[name] for name in ("SecOps", "SOC") if name in teams]
    if not targets:
        sys.exit("SecOps e SOC ainda não vieram do GitHub simulado.")
    sources = call(client, "GET", "/integrations/alert-sources")["sources"]
    made = {}
    for kind, body in CONNECTIONS.items():
        for team in targets:
            found = next((s for s in sources if s["kind"] == kind and s["team_id"] == team["id"]), None)
            if found is None:
                found = call(
                    client,
                    "POST",
                    "/integrations/alert-sources",
                    {"kind": kind, "team_id": team["id"], **body},
                )
                print("conectado", kind, "→", team["name"], "zona", body["zone"] or "central")
            made[(kind, team["name"])] = found
    panos = made[("panos", targets[0]["name"])]
    fortigate = made[("fortigate", targets[0]["name"])]
    info = call(client, "POST", "/integrations/tools/panos/system_info", {"source_id": panos["id"]})
    print("PAN-OS (pelo executor zone-7):", info["result"]["response.result.system"]["hostname"])
    status = call(
        client, "POST", "/integrations/tools/fortigate/system_status", {"source_id": fortigate["id"]}
    )
    print("FortiGate:", status["result"]["version"])
    pending = call(client, "GET", "/integrations/tools/calls/pending")["data"]
    if not any(p["action"] == "block_ip" for p in pending):
        asked = client.post(
            API + "/integrations/tools/panos/block_ip",
            json={"source_id": panos["id"], "params": {"ip": "203.0.113.77"}},
            headers={"X-Tool-Caller": "agent"},
        ).json()
        print("bloqueio pedido pelo agente, aguardando aprovação:", asked.get("call_id"))
    banned = call(client, "GET", "/integrations/tools/calls/pending")
    print("alterações aguardando aprovação:", len(banned["data"]))


if __name__ == "__main__":
    main()
