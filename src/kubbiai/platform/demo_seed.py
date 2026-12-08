"""Idempotent English demo showcase seeder for KubbiAI local demo mode.

Populates a realistic multi-role organization across Platform (Dev/Tech Lead), AppSec, SecOps,
and SOC personas using the real KubbiAI HTTP APIs — never touches production databases.
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from kubbiai.platform.demo import DEMO_DOCS, DEMO_MCP_DOCS, DEMO_MCP_PATH, demo_spec
from kubbiai.platform.demo_security import DEMO_SECURITY_TOOLS

log = logging.getLogger("kubbiai.demo_seed")

API = "/kubbi/platform/api"
GATEWAY = "http://127.0.0.1:8081"

PERSONAS = (
    {
        "key": "alice",
        "subject": "demo-analyst",
        "name": "Alice Chen",
        "email": "alice@demo.invalid",
        "slack_user_id": "U01ALICE001",
        "chat_email": "alice@demo.invalid",
        "github_id": 1001,
        "skills": (
            "guardrail-verification-loop",
            "guardrail-agent-hardening",
            "code-review",
            "architecture-decision-records",
        ),
    },
    {
        "key": "bob",
        "subject": "demo-other",
        "name": "Bob Silva",
        "email": "bob@demo.invalid",
        "slack_user_id": "U02BOB00002",
        "chat_email": "bob@demo.invalid",
        "github_id": 1002,
        "skills": (
            "tdd-workflow",
            "rest-api-design",
            "postgresql-patterns",
            "guardrail-verification-loop",
        ),
    },
    {
        "key": "fernanda",
        "subject": "demo-po",
        "name": "Fernanda Lima",
        "email": "fernanda@demo.invalid",
        "slack_user_id": "U05FERNAN5",
        "chat_email": "fernanda@demo.invalid",
        "github_id": 1009,
        "skills": (
            "architecture-decision-records",
            "code-review",
            "guardrail-verification-loop",
        ),
    },
    {
        "key": "diego",
        "subject": "demo-secops",
        "name": "Diego Ferraz",
        "email": "diego@demo.invalid",
        "slack_user_id": "U03DIEGO003",
        "chat_email": "diego@demo.invalid",
        "github_id": 1004,
        "skills": (
            "guardrail-owasp-perimeter",
            "operator-approval-contract",
            "guardrail-security-review",
        ),
    },
    {
        "key": "rafael",
        "subject": "demo-soc",
        "name": "Rafael Tanaka",
        "email": "rafael@demo.invalid",
        "slack_user_id": "U04RAFAEL04",
        "chat_email": "rafael@demo.invalid",
        "github_id": 1006,
        "skills": (
            "operator-approval-contract",
            "guardrail-mcp-supply-chain",
            "guardrail-agent-hardening",
        ),
    },
)


class _Session:
    """Thin authenticated httpx session for a synthetic demo persona."""

    def __init__(self, base_url: str, subject: str):
        self.base = base_url.rstrip("/")
        self.subject = subject
        self.http = httpx.Client(trust_env=False, follow_redirects=False, timeout=20.0)
        self._login()

    def _login(self):
        start = self.http.get(f"{self.base}/kubbi/login", params={"next": "/kubbi/app"})
        if start.status_code != 302:
            raise RuntimeError(f"Login start failed for {self.subject}: {start.status_code}")
        idp_url = start.headers["location"]
        params = {k: v[0] for k, v in parse_qs(urlsplit(idp_url).query).items()}
        idp_origin = f"{urlsplit(idp_url).scheme}://{urlsplit(idp_url).netloc}"
        approved = self.http.post(f"{idp_origin}/authorize", data={**params, "subject": self.subject})
        if approved.status_code != 302:
            raise RuntimeError(f"Demo IdP approve failed for {self.subject}: {approved.status_code}")
        done = self.http.get(approved.headers["location"])
        if done.status_code != 302:
            raise RuntimeError(f"Callback failed for {self.subject}: {done.status_code}")

    def _headers(self, extra: dict | None = None) -> dict:
        headers = {"Origin": self.base}
        if extra:
            headers.update(extra)
        return headers

    def get(self, path: str, **kwargs) -> httpx.Response:
        return self.http.get(f"{self.base}{API}{path}", headers=self._headers(), **kwargs)

    def post(self, path: str, json_body=None, *, headers: dict | None = None) -> httpx.Response:
        return self.http.post(f"{self.base}{API}{path}", json=json_body, headers=self._headers(headers))

    def put(self, path: str, json_body=None, *, headers: dict | None = None) -> httpx.Response:
        return self.http.put(f"{self.base}{API}{path}", json=json_body, headers=self._headers(headers))

    def patch(self, path: str, json_body=None, *, headers: dict | None = None) -> httpx.Response:
        return self.http.patch(f"{self.base}{API}{path}", json=json_body, headers=self._headers(headers))

    def connect_github(self, github_user_id: int):
        started = self.get("/github/connect")
        if started.status_code != 302:
            return
        target = started.headers["location"]
        parsed = urlsplit(target)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        gh_origin = f"{parsed.scheme}://{parsed.netloc}"
        approved = self.http.post(
            f"{gh_origin}/login/oauth/authorize", data={**params, "user": str(github_user_id)}
        )
        if approved.status_code == 302:
            self.http.get(approved.headers["location"])

    def close(self):
        self.http.close()


def _wait_for_teams(alice: _Session) -> dict[str, dict]:
    for _ in range(40):
        resp = alice.get("/teams")
        if resp.status_code == 200:
            teams = {t["github_slug"]: t for t in resp.json().get("data", []) if t.get("github_slug")}
            if {"platform", "appsec", "secops", "soc"} <= set(teams):
                return teams
        time.sleep(0.25)
    raise RuntimeError("Timed out waiting for GitHub demo teams to sync.")


def _wait_for_executors(alice: _Session):
    for _ in range(30):
        resp = alice.get("/integrations/edges")
        if resp.status_code == 200:
            edges = {e["key"]: e for e in resp.json().get("data", [])}
            if edges.get("zone-1", {}).get("online") and edges.get("zone-2", {}).get("online"):
                return
        time.sleep(0.25)


def _transition(session: _Session, key: str, to_status: str):
    resp = session.post(f"/work/items/{key}/transitions", {"to_status": to_status})
    if resp.status_code not in (200, 201):
        log.warning("Transition %s -> %s returned %s: %s", key, to_status, resp.status_code, resp.text)


def seed_demo_showcase(root: Path, base_url: str = GATEWAY) -> bool:
    """Populate the local demo instance with multi-role Dev, SecOps, and SOC data.

    Returns True if seeded fresh, False if already populated.
    """
    sessions: dict[str, _Session] = {}
    try:
        alice = _Session(base_url, "demo-analyst")
        sessions["alice"] = alice

        # Idempotent check: if PLAT product is already seeded, keep existing state intact.
        existing_products = alice.get("/products")
        if existing_products.status_code == 200 and any(
            p.get("key") == "PLAT" for p in existing_products.json().get("data", [])
        ):
            return False

        teams = _wait_for_teams(alice)
        _wait_for_executors(alice)

        # 1. Configure org Slack & Google Chat contact settings.
        alice.patch(
            "/org/contact",
            {
                "slack_team_id": "T0KUBBI01",
                "slack_workspace_url": "https://kubbiai.slack.com",
                "google_chat_enabled": True,
            },
        )

        # 2. Authenticate all 4 personas, complete profiles/onboarding, link GitHub, install role skills.
        for persona in PERSONAS:
            key = persona["key"]
            sess = sessions.get(key) or _Session(base_url, persona["subject"])
            sessions[key] = sess
            sess.put(
                "/me/profile",
                {
                    "display_name": persona["name"],
                    "email": persona["email"],
                    "slack_user_id": persona["slack_user_id"],
                    "chat_email": persona["chat_email"],
                },
            )
            sess.connect_github(persona["github_id"])
            sess.post("/me/onboarding/complete", {})
            for slug in persona["skills"]:
                sess.post(f"/knowledge/skills/catalog/{slug}/install", {})

        # Assign explicit Product Owner & SecOps team roles.
        secops_id = teams["secops"]["id"]
        soc_id = teams["soc"]["id"]
        platform_id = teams["platform"]["id"]
        appsec_id = teams["appsec"]["id"]
        alice.patch(f"/teams/{platform_id}/members/demo-po", {"role": "po"})
        alice.post(f"/teams/{secops_id}/members", {"subject": "demo-secops", "role": "secops"})
        alice.patch(f"/teams/{secops_id}/members/demo-secops", {"role": "secops"})
        alice.post(f"/teams/{secops_id}/members", {"subject": "demo-soc", "role": "secops"})
        alice.patch(f"/teams/{secops_id}/members/demo-soc", {"role": "secops"})

        # 3. Register Products & Space Presets.
        products = {}
        for spec in (
            {
                "key": "PLAT",
                "name": "KubbiAI Core Platform",
                "team_id": platform_id,
                "description": "Gateway, agent runtime, skills catalog, and Kubernetes cluster workers.",
                "repos": ["kubbiai-demo/kubbiai"],
                "dev_workflow": "deploy-dev.yml",
                "preset": "desenvolvimento",
            },
            {
                "key": "APP",
                "name": "Cluster Workers & Policies",
                "team_id": appsec_id,
                "description": "Zero-trust connector policies, sandbox images, and zone executors.",
                "repos": ["kubbiai-demo/cluster-workers"],
                "preset": "desenvolvimento",
            },
            {
                "key": "SEC",
                "name": "SecOps Containment",
                "team_id": secops_id,
                "description": "Firewall automation, Cloudflare WAF playbooks, and perimeter controls.",
                "repos": ["kubbiai-demo/soc-automations"],
                "preset": "operacao_seguranca",
            },
            {
                "key": "SOC",
                "name": "SOC 24x7 Detection",
                "team_id": soc_id,
                "description": "Continuous SIEM/EDR triage, threat hunting, and SLA-backed response.",
                "repos": ["kubbiai-demo/soc-automations"],
                "preset": "operacao_seguranca",
            },
        ):
            preset = spec.pop("preset")
            created = alice.post("/products", spec)
            if created.status_code == 201:
                products[spec["key"]] = created.json()
            alice.put(f"/work/spaces/{spec['team_id']}/types", {"preset": preset})

        # 4. Connect synthetic SIEM, EDR, Cloudflare WAF, Firewalls, OpenAPI connector & Tool Gateway.
        elk_z1 = alice.post(
            "/integrations/alert-sources",
            {
                "kind": "elk",
                "team_id": soc_id,
                "edge": "zone-1",
                "name": "Elastic Security · Zone 1 (us-east)",
                "read_alerts": True,
                "min_severity": "medium",
                "item_type": "siem_alert",
                "create_sla": True,
                "config": {
                    "base_url": DEMO_SECURITY_TOOLS["elk"]["base_url"],
                    "space": DEMO_SECURITY_TOOLS["elk"]["space"],
                    "kibana_url": DEMO_SECURITY_TOOLS["elk"]["kibana_url"],
                },
                "secrets": {"api_key": DEMO_SECURITY_TOOLS["elk"]["api_key"]},
            },
        )
        alice.post(
            "/integrations/alert-sources",
            {
                "kind": "elk",
                "team_id": secops_id,
                "edge": "zone-2",
                "name": "Elastic Security · Zone 2 (us-west)",
                "read_alerts": False,
                "min_severity": "medium",
                "config": {
                    "base_url": DEMO_SECURITY_TOOLS["elk"]["base_url"],
                    "space": DEMO_SECURITY_TOOLS["elk"]["space"],
                    "kibana_url": DEMO_SECURITY_TOOLS["elk"]["kibana_url"],
                },
                "secrets": {"api_key": DEMO_SECURITY_TOOLS["elk"]["api_key"]},
            },
        )
        falcon = alice.post(
            "/integrations/alert-sources",
            {
                "kind": "crowdstrike",
                "team_id": soc_id,
                "edge": "central",
                "name": "CrowdStrike Falcon · Global EDR",
                "read_alerts": True,
                "min_severity": "high",
                "item_type": "siem_alert",
                "create_sla": True,
                "config": {
                    "base_url": DEMO_SECURITY_TOOLS["crowdstrike"]["base_url"],
                    "client_id": DEMO_SECURITY_TOOLS["crowdstrike"]["client_id"],
                },
                "secrets": {
                    "client_secret": DEMO_SECURITY_TOOLS["crowdstrike"]["client_secret"],
                },
            },
        )
        cloudflare = alice.post(
            "/integrations/alert-sources",
            {
                "kind": "cloudflare",
                "team_id": secops_id,
                "edge": "central",
                "name": "Cloudflare WAF · Edge Perimeter",
                "config": {
                    "base_url": DEMO_SECURITY_TOOLS["cloudflare"]["base_url"],
                    "zone_id": DEMO_SECURITY_TOOLS["cloudflare"]["zone_id"],
                },
                "secrets": {"api_token": DEMO_SECURITY_TOOLS["cloudflare"]["api_token"]},
            },
        )
        artex = alice.post(
            "/integrations/alert-sources",
            {
                "kind": "artex",
                "team_id": secops_id,
                "edge": "central",
                "name": "ARTEX Security · Red Team & ASM",
                "read_alerts": True,
                "min_severity": "medium",
                "item_type": "incident",
                "create_sla": True,
                "config": {
                    "base_url": DEMO_SECURITY_TOOLS["artex"]["base_url"],
                    "username": DEMO_SECURITY_TOOLS["artex"]["username"],
                },
                "secrets": {
                    "password": DEMO_SECURITY_TOOLS["artex"]["password"],
                    "webhook_secret": DEMO_SECURITY_TOOLS["artex"]["webhook_secret"],
                },
            },
        )
        alice.post(
            "/integrations/alert-sources",
            {
                "kind": "panos",
                "team_id": secops_id,
                "edge": "zone-1",
                "name": "PAN-OS Perimeter · Zone 1",
                "config": {
                    "base_url": DEMO_SECURITY_TOOLS["panos"]["base_url"],
                    "vsys": DEMO_SECURITY_TOOLS["panos"]["vsys"],
                    "rest_version": DEMO_SECURITY_TOOLS["panos"]["rest_version"],
                    "admin": DEMO_SECURITY_TOOLS["panos"]["admin"],
                },
                "secrets": {"api_key": DEMO_SECURITY_TOOLS["panos"]["api_key"]},
            },
        )
        alice.post(
            "/integrations/alert-sources",
            {
                "kind": "fortigate",
                "team_id": secops_id,
                "edge": "zone-2",
                "name": "FortiGate Edge · Zone 2",
                "config": {
                    "base_url": DEMO_SECURITY_TOOLS["fortigate"]["base_url"],
                    "vdom": DEMO_SECURITY_TOOLS["fortigate"]["vdom"],
                },
                "secrets": {"api_key": DEMO_SECURITY_TOOLS["fortigate"]["api_key"]},
            },
        )

        # Pull real synthetic alerts into SOC immediately so SLA Queue & Board have live alerts.
        if elk_z1.status_code == 201:
            alice.post(f"/integrations/alert-sources/{elk_z1.json()['id']}/read")
        if falcon.status_code == 201:
            alice.post(f"/integrations/alert-sources/{falcon.json()['id']}/read")
        if artex.status_code == 201:
            alice.post(f"/integrations/alert-sources/{artex.json()['id']}/read")

        # Register the OpenAPI 3.x Cloudflare WAF connector with its demo key.
        demo_key_file = root / "platform-demo-api-key"
        demo_api_base = f"{base_url}/kubbi/platform/demo-api"
        conn = alice.post(
            "/connectors",
            {
                "name": "Cloudflare WAF · IP Access Rules API",
                "base_url": demo_api_base,
                "spec": demo_spec(demo_api_base),
                "docs": DEMO_DOCS,
                "auth_scheme": "header",
                "auth_header": "X-Api-Key",
                "team_id": secops_id,
            },
        )
        if conn.status_code == 201 and demo_key_file.is_file():
            alice.put(
                f"/connectors/{conn.json()['id']}/credential",
                {"scope": "team", "value": demo_key_file.read_text().strip()},
            )

        # Register the synthetic Remote MCP Server (Streamable HTTP) and discover its tools.
        demo_mcp_url = f"{base_url}{DEMO_MCP_PATH}"
        mcp_conn = alice.post(
            "/connectors",
            {
                "name": "KubbiAI SRE MCP Server",
                "kind": "mcp",
                "base_url": demo_mcp_url,
                "docs": DEMO_MCP_DOCS,
                "auth_scheme": "bearer",
                "team_id": platform_id,
            },
        )
        if mcp_conn.status_code == 201 and demo_key_file.is_file():
            mcp_id = mcp_conn.json()["id"]
            alice.put(
                f"/connectors/{mcp_id}/credential",
                {"scope": "team", "value": demo_key_file.read_text().strip()},
            )
            alice.post(f"/connectors/{mcp_id}/discover", {})

        # Configure Tool Gateway rate limits & trigger 1 pending human-in-the-loop Cloudflare WAF IP block.
        alice.put("/integrations/tool-limits/elk", {"preset": "padrao", "shadow": False})
        alice.put("/integrations/tool-limits/artex", {"preset": "conservador", "shadow": False})
        alice.put("/integrations/tool-limits/cloudflare", {"preset": "conservador", "shadow": False})
        alice.put("/integrations/tool-limits/panos", {"preset": "conservador", "shadow": False})
        if cloudflare.status_code == 201:
            sessions["diego"].post(
                "/integrations/tools/cloudflare/block_ip",
                {
                    "source_id": cloudflare.json()["id"],
                    "params": {
                        "ip": "203.0.113.45",
                        "mode": "block",
                        "notes": "SSH brute-force detected in Zone 1",
                    },
                },
                headers={"X-Tool-Caller": "agent"},
            )

        # 5. Active Sprint + Realistic Multi-Role Work Items (Platform Dev, SecOps, SOC, AppSec).
        today = date.today()
        sprint = alice.post(
            "/work/sprints",
            {
                "team_id": platform_id,
                "name": "Sprint 14 — Multi-Zone Workers & Guardrails",
                "goal": (
                    "Ship zero-downtime zone worker token rotation, fair-queue telemetry, "
                    "and skill guardrails."
                ),
                "start_date": (today - timedelta(days=5)).isoformat(),
                "end_date": (today + timedelta(days=9)).isoformat(),
            },
        )
        sprint_id = sprint.json()["id"] if sprint.status_code == 201 else None
        if sprint_id is not None:
            alice.post(f"/work/sprints/{sprint_id}/start")

        plat_pid = products.get("PLAT", {}).get("id")
        sec_pid = products.get("SEC", {}).get("id")
        soc_pid = products.get("SOC", {}).get("id")
        app_pid = products.get("APP", {}).get("id")

        work_items = [
            # Platform (Dev & Tech Lead)
            (
                alice,
                {
                    "type": "story",
                    "team_id": platform_id,
                    "product_id": plat_pid,
                    "repo": "kubbiai-demo/kubbiai",
                    "title": "Zero-downtime token rotation for Kubernetes zone workers",
                    "description_md": (
                        "Mount rotating Kubernetes Secret directories into `kubbiai tool-executor` pods "
                        "so zone tokens refresh without restarting active workers."
                    ),
                    "assignee": "demo-other",
                    "priority": 2,
                    "estimate": 5,
                    "sprint_id": sprint_id,
                    "labels": ["k8s", "workers"],
                    "fields": {"datacenter": ["zone-1", "zone-2"]},
                },
                "em_andamento",
            ),
            (
                alice,
                {
                    "type": "story",
                    "team_id": platform_id,
                    "product_id": plat_pid,
                    "repo": "kubbiai-demo/kubbiai",
                    "title": "Expose adaptive backoff & fair-queue metrics in Tool Gateway",
                    "description_md": (
                        "Publish queue wait latency, per-connector concurrency caps, and 429 backoff "
                        "counters to help platform teams tune rate limits."
                    ),
                    "assignee": "demo-analyst",
                    "priority": 2,
                    "estimate": 3,
                    "sprint_id": sprint_id,
                    "labels": ["tool-gateway", "observability"],
                },
                "em_validacao",
            ),
            (
                sessions["bob"],
                {
                    "type": "story",
                    "team_id": platform_id,
                    "product_id": plat_pid,
                    "repo": "kubbiai-demo/kubbiai",
                    "title": "Enforce prompt-injection guardrails on personal and team skills",
                    "description_md": (
                        "Block prompt overrides, secret exfiltration, and unsafe shell instructions "
                        "before any skill revision is saved or injected into Chat."
                    ),
                    "assignee": "demo-other",
                    "priority": 1,
                    "estimate": 5,
                    "sprint_id": sprint_id,
                    "labels": ["guardrails", "skills"],
                },
                "concluido",
            ),
            (
                sessions["bob"],
                {
                    "type": "bug",
                    "team_id": platform_id,
                    "product_id": plat_pid,
                    "repo": "kubbiai-demo/kubbiai",
                    "title": "Cache OIDC JWKS keys cleanly during identity provider key rollover",
                    "description_md": (
                        "Avoid spurious 401 responses during simultaneous token verification bursts "
                        "when an upstream OIDC provider rotates signing keys."
                    ),
                    "assignee": "demo-other",
                    "priority": 2,
                    "estimate": 2,
                    "sprint_id": sprint_id,
                    "labels": ["oidc", "auth"],
                },
                "priorizado",
            ),
            (
                alice,
                {
                    "type": "story",
                    "team_id": platform_id,
                    "product_id": plat_pid,
                    "repo": "kubbiai-demo/kubbiai",
                    "pipeline": True,
                    "title": "Add Prometheus exporter for per-zone tool executor latency",
                    "description_md": (
                        "Expose `/metrics` on `kubbiai tool-executor` with histograms per connector "
                        "and cluster zone so Kubernetes HPA can scale workers automatically."
                    ),
                    "assignee": "demo-analyst",
                    "priority": 3,
                    "estimate": 3,
                    "sprint_id": sprint_id,
                    "labels": ["prometheus", "k8s"],
                },
                None,
            ),
            (
                sessions["bob"],
                {
                    "type": "story",
                    "team_id": appsec_id,
                    "product_id": app_pid,
                    "repo": "kubbiai-demo/cluster-workers",
                    "title": "Enforce non-root seccomp profile on sandbox warm-pool pods",
                    "description_md": (
                        "Lock down code runner containers with `RuntimeDefault` seccomp, dropped "
                        "Linux capabilities, and zero egress NetworkPolicy."
                    ),
                    "assignee": "demo-other",
                    "priority": 2,
                    "estimate": 3,
                    "labels": ["appsec", "sandbox"],
                },
                "em_andamento",
            ),
            # SecOps (Diego)
            (
                sessions["diego"],
                {
                    "type": "incident",
                    "team_id": secops_id,
                    "product_id": sec_pid,
                    "title": "Block SSH brute-force IP 203.0.113.45 in Cloudflare WAF edge",
                    "description_md": (
                        "Correlated with Elastic Security alert on `zone-3-bastion-02`. Approval "
                        "queued in Tool Gateway before creating the Cloudflare WAF IP access rule."
                    ),
                    "assignee": "demo-secops",
                    "priority": 1,
                    "labels": ["cloudflare", "containment"],
                    "fields": {"datacenter": ["zone-1", "zone-3"]},
                },
                "em_andamento",
            ),
            (
                sessions["diego"],
                {
                    "type": "support",
                    "team_id": secops_id,
                    "product_id": sec_pid,
                    "title": "Tighten FortiGate egress allowlist for Zone 2 analytics workloads",
                    "description_md": (
                        "Restrict outbound HTTPS destinations to verified package mirrors and "
                        "internal artifact registries."
                    ),
                    "assignee": "demo-secops",
                    "priority": 2,
                    "labels": ["fortigate", "egress"],
                    "fields": {"datacenter": ["zone-2"]},
                },
                "priorizado",
            ),
            (
                alice,
                {
                    "type": "story",
                    "team_id": secops_id,
                    "product_id": sec_pid,
                    "title": "Validate OpenAPI connector approval gates for Cloudflare WAF IP API",
                    "description_md": (
                        "Confirm all `POST` and `DELETE` endpoints remain write-gated while `GET` "
                        "lookups execute immediately through the Tool Gateway."
                    ),
                    "assignee": "demo-secops",
                    "priority": 3,
                    "labels": ["cloudflare", "approvals"],
                },
                "concluido",
            ),
            # SOC (Rafael)
            (
                sessions["rafael"],
                {
                    "type": "incident",
                    "team_id": soc_id,
                    "product_id": soc_pid,
                    "title": "Investigate coordinated credential-stuffing spike across Zone 1 & Zone 3",
                    "description_md": (
                        "Multiple failed SSH logins followed by root session on `zone-3-bastion-02` "
                        "and CrowdStrike EDR telemetry on `zone-1-app-04`. Active triage in progress."
                    ),
                    "assignee": "demo-soc",
                    "priority": 1,
                    "labels": ["siem", "edr", "mitre-t1110"],
                    "fields": {"datacenter": ["zone-1", "zone-3"]},
                },
                "em_andamento",
            ),
        ]

        for actor_sess, payload, target_status in work_items:
            body = {k: v for k, v in payload.items() if v is not None}
            created = actor_sess.post("/work/items", body)
            if created.status_code == 201 and target_status:
                _transition(actor_sess, created.json()["key"], target_status)

        # Create a SecOps intake form and submit 1 pending intake request for live triage showcase.
        intake_form = alice.post(
            "/work/intake/forms",
            {
                "team_id": secops_id,
                "name": "Security Containment & Firewall Request",
                "description": "Request emergency IP blocks, WAF tuning, or egress policy updates.",
                "type": "support",
                "fields": [{"field": "description_md", "required": True}, {"field": "cf.datacenter"}],
            },
        )
        if intake_form.status_code == 201:
            sessions["bob"].post(
                f"/work/intake/forms/{intake_form.json()['id']}/submit",
                {
                    "title": "URGENT: suspicious outbound beacon detected in Zone 2 ingress",
                    "description_md": (
                        "Observed repeated DNS and HTTPS beacons to an unknown external IP from "
                        "`zone-2-ingress-04`. Requesting immediate firewall review and containment."
                    ),
                },
            )

        # 6. Publish English Knowledge Library Runbooks & Team Policies.
        for doc in (
            {
                "kind": "document",
                "scope": "organization",
                "title": "Kubernetes Zone Worker Operations Runbook",
                "description": (
                    "How to deploy, rotate tokens, and troubleshoot `kubbiai tool-executor` "
                    "across isolated zones."
                ),
                "tags": ["kubernetes", "workers", "runbook"],
                "content_md": (
                    "# Kubernetes Zone Worker Operations Runbook\n\n"
                    "## Architecture\n"
                    "Each isolated cluster or network zone runs stateless `kubbiai tool-executor` "
                    "pods that poll outbound HTTPS to the KubbiAI Platform gateway. No inbound "
                    "firewall holes are opened into private zones.\n\n"
                    "## Token Rotation\n"
                    "1. Generate a new zone token in **Integrations → Cluster zones & workers**.\n"
                    "2. Update the Kubernetes Secret mounted at `/run/executor` "
                    "(directory mount, never `subPath`).\n"
                    "3. Workers pick up the rotated token automatically within seconds.\n"
                ),
            },
            {
                "kind": "instruction",
                "scope": "team",
                "team_id": secops_id,
                "title": "SecOps Firewall Containment Approval Policy",
                "description": (
                    "Mandatory human-in-the-loop verification rules before approving Cloudflare WAF, "
                    "PAN-OS, or FortiGate blocks."
                ),
                "tags": ["secops", "cloudflare", "firewall", "approvals"],
                "content_md": (
                    "# SecOps Firewall Containment Approval Policy\n\n"
                    "- AI agents may query SIEM, EDR, Cloudflare WAF, and firewalls read-only at any time.\n"
                    "- Any mutating action (`block_ip`, `quarantine_host`, `blockIpInCloudflare`) MUST "
                    "queue for explicit human approval in KubbiAI.\n"
                    "- Before approving, verify the target IP is not a corporate egress gateway or "
                    "health-check probe and attach the correlated incident key.\n"
                ),
            },
        ):
            alice.post("/knowledge/resources", doc)

        # 7. Autonomous Agents & Heartbeats.
        agents = {}
        for agent_spec in (
            {
                "key": "refiner",
                "team_id": platform_id,
                "name": "Refinement Architect",
                "purpose": (
                    "Turns product requirements into structured engineering specs with testable "
                    "acceptance criteria."
                ),
                "stage": "refinamento",
                "instructions": (
                    "Produce concise architecture specs, edge cases, and verifiable CA-NN "
                    "acceptance criteria."
                ),
                "monthly_budget_cents": 15000,
            },
            {
                "key": "builder",
                "team_id": platform_id,
                "name": "PR Implementation Agent",
                "purpose": (
                    "Creates implementation plans, runs isolated verification suites, and links "
                    "pull requests."
                ),
                "stage": "execucao",
                "instructions": (
                    "Follow TDD workflow and verify lint, types, and unit tests before reporting ready."
                ),
                "monthly_budget_cents": 25000,
            },
            {
                "key": "soc_triage",
                "team_id": soc_id,
                "name": "SOC Alert Triage Agent",
                "purpose": "Correlates Elastic Security and CrowdStrike Falcon alerts across cluster zones.",
                "stage": None,
                "instructions": (
                    "Correlate source IP, host telemetry, and MITRE ATT&CK techniques; "
                    "never execute writes without approval."
                ),
                "monthly_budget_cents": 20000,
            },
            {
                "key": "secops_guard",
                "team_id": secops_id,
                "name": "SecOps Containment Advisor",
                "purpose": "Drafts scoped PAN-OS and FortiGate containment proposals for human review.",
                "stage": None,
                "instructions": (
                    "Always validate blast radius and require human operator approval for perimeter changes."
                ),
                "monthly_budget_cents": 15000,
            },
        ):
            akey = agent_spec.pop("key")
            created = alice.post("/agents", agent_spec)
            if created.status_code == 201:
                agents[akey] = created.json()

        if "soc_triage" in agents:
            alice.post(
                "/heartbeats",
                {
                    "agent_id": agents["soc_triage"]["id"],
                    "name": "SIEM & EDR Alert Surge Monitor",
                    "interval_minutes": 15,
                    "prompt": (
                        "Check Elastic Security and CrowdStrike Falcon for critical alerts with "
                        "SLA under 15 minutes."
                    ),
                    "enabled": True,
                },
            )
        if "secops_guard" in agents:
            alice.post(
                "/heartbeats",
                {
                    "agent_id": agents["secops_guard"]["id"],
                    "name": "Zone 1–5 Worker & Firewall Health",
                    "interval_minutes": 30,
                    "prompt": (
                        "Verify zone-1 through zone-5 tool executors and flag pending firewall "
                        "write approvals older than 10 minutes."
                    ),
                    "enabled": True,
                },
            )

        # 8. Saved Live Multi-Zone Dashboards.
        dash_soc = alice.post(
            "/dashboards",
            {
                "title": "SOC · Multi-Zone Security Events & Health",
                "description": (
                    "Live Elastic Security telemetry queried across Zone 1 and Zone 2 through "
                    "KubbiAI cluster workers."
                ),
                "team_id": soc_id,
                "saved": True,
                "spec": {
                    "filtros": [
                        {"id": "periodo", "tipo": "periodo", "opcoes": ["1h", "24h"], "padrao": "24h"},
                        {"id": "edges", "tipo": "edges"},
                    ],
                    "consultas": [
                        {
                            "id": "events",
                            "conector": "elk",
                            "acao": "search",
                            "edges": ["zone-1", "zone-2"],
                            "parametros": {
                                "index": "logs-*",
                                "start": "{{periodo}}",
                                "size": 50,
                                "aggs": {
                                    "by_hour": {
                                        "date_histogram": {
                                            "field": "@timestamp",
                                            "fixed_interval": "1h",
                                        }
                                    },
                                    "top_sources": {"terms": {"field": "source.ip", "size": 6}},
                                },
                            },
                        }
                    ],
                    "blocos": [
                        {"tipo": "numero", "titulo": "Total Security Events", "consulta": "events"},
                        {
                            "tipo": "numero",
                            "titulo": "Cluster Zones Responding",
                            "consulta": "events",
                            "linhas": "edges",
                            "y": "ok",
                        },
                        {
                            "tipo": "linha",
                            "titulo": "Events per Hour",
                            "consulta": "events",
                            "linhas": "agg:by_hour",
                            "x": "by_hour",
                            "y": "count",
                        },
                        {
                            "tipo": "colunas",
                            "titulo": "Events by Cluster Zone",
                            "consulta": "events",
                            "linhas": "edges",
                            "x": "_edge",
                            "y": "total",
                        },
                        {
                            "tipo": "tabela",
                            "titulo": "Top Source IPs",
                            "consulta": "events",
                            "linhas": "agg:top_sources",
                            "x": "top_sources",
                            "y": "count",
                        },
                        {
                            "tipo": "texto",
                            "titulo": "Zero-Trust Query Execution",
                            "texto": (
                                "Every refresh runs fresh through KubbiAI's Tool Gateway and "
                                "stateless Kubernetes zone workers using the viewer's own permissions."
                            ),
                        },
                    ],
                },
            },
        )
        if dash_soc.status_code == 201:
            did = dash_soc.json()["id"]
            alice.patch(f"/dashboards/{did}", {"keep": True, "refresh": "5min"})
            alice.put(
                f"/dashboards/{did}/shares",
                {
                    "org_view": True,
                    "shares": [
                        {"kind": "time", "ref": secops_id, "role": "editar"},
                        {"kind": "time", "ref": platform_id, "role": "ver"},
                    ],
                },
            )

        dash_secops = alice.post(
            "/dashboards",
            {
                "title": "SecOps · Perimeter Activity by Zone",
                "description": (
                    "Cross-zone source IP ranking and perimeter telemetry for firewall containment reviews."
                ),
                "team_id": secops_id,
                "saved": True,
                "spec": {
                    "filtros": [
                        {"id": "periodo", "tipo": "periodo", "opcoes": ["1h", "24h"], "padrao": "1h"},
                        {"id": "edges", "tipo": "edges"},
                    ],
                    "consultas": [
                        {
                            "id": "perimeter",
                            "conector": "elk",
                            "acao": "search",
                            "edges": ["zone-1", "zone-2"],
                            "parametros": {
                                "index": "logs-*",
                                "start": "{{periodo}}",
                                "size": 50,
                                "aggs": {
                                    "top_sources": {"terms": {"field": "source.ip", "size": 5}},
                                },
                            },
                        }
                    ],
                    "blocos": [
                        {"tipo": "numero", "titulo": "Perimeter Events", "consulta": "perimeter"},
                        {
                            "tipo": "colunas",
                            "titulo": "Volume by Zone",
                            "consulta": "perimeter",
                            "linhas": "edges",
                            "x": "_edge",
                            "y": "total",
                        },
                        {
                            "tipo": "tabela",
                            "titulo": "Top External Sources",
                            "consulta": "perimeter",
                            "linhas": "agg:top_sources",
                            "x": "top_sources",
                            "y": "count",
                        },
                    ],
                },
            },
        )
        if dash_secops.status_code == 201:
            did = dash_secops.json()["id"]
            alice.patch(f"/dashboards/{did}", {"keep": True, "refresh": "15min"})
            alice.put(
                f"/dashboards/{did}/shares",
                {
                    "org_view": True,
                    "shares": [{"kind": "time", "ref": soc_id, "role": "ver"}],
                },
            )

        # 9. Native Security Surface & Dual-Graph Engine (Scopes, Asset Graph, Evidence, Findings).
        alice.post(
            "/security/scopes",
            {
                "team_id": secops_id,
                "edge": "zone-3",
                "kind": "domain",
                "pattern": "*.kubbiai.example",
                "effect": "allow",
                "notes": "Authorized corporate & staging domains for passive ASM and retests.",
            },
        )
        alice.post(
            "/security/scopes",
            {
                "team_id": secops_id,
                "edge": "zone-3",
                "kind": "cidr",
                "pattern": "203.0.113.0/24",
                "effect": "allow",
                "notes": "Authorized Zone 3 perimeter range (TEST-NET-3).",
            },
        )
        alice.post(
            "/security/scopes",
            {
                "team_id": secops_id,
                "kind": "cidr",
                "pattern": "169.254.169.254/32",
                "effect": "deny",
                "notes": "Explicit deny guard for cloud instance metadata service.",
            },
        )
        # Hybrid sync from plugged-in ARTEX connector into KubbiAI's native Dual-Graph.
        alice.post("/security/artex/sync", {"team_id": secops_id})
        root_asset = alice.post(
            "/security/assets",
            {
                "team_id": secops_id,
                "edge": "central",
                "type": "root_domain",
                "value": "kubbiai.example",
                "source": "scope",
            },
        )
        api_asset = alice.post(
            "/security/assets",
            {
                "team_id": secops_id,
                "edge": "zone-3",
                "type": "subdomain",
                "value": "zone-3-app-api-09.kubbiai.example",
                "source": "artex",
                "parent_asset_id": root_asset.json()["id"] if root_asset.status_code == 201 else None,
                "edge_kind": "contains",
                "risk_score": 90,
            },
        )
        if api_asset.status_code == 201:
            alice.post(f"/security/assets/{api_asset.json()['id']}/enrich")
        gw_asset = alice.post(
            "/security/assets",
            {
                "team_id": secops_id,
                "edge": "zone-1",
                "type": "subdomain",
                "value": "zone-1-s3-gateway.kubbiai.example",
                "source": "elk",
                "parent_asset_id": root_asset.json()["id"] if root_asset.status_code == 201 else None,
                "edge_kind": "contains",
                "risk_score": 70,
            },
        )
        if gw_asset.status_code == 201:
            alice.post(f"/security/assets/{gw_asset.json()['id']}/enrich")

        # Seed a rich Dual-Graph SOC/AppSec Investigation with Coverage Ledger & open Side-Question.
        inv = alice.post(
            "/security/investigations",
            {
                "team_id": secops_id,
                "work_item_key": "SECOPS-1",
                "kind": "soc_incident",
                "title": "Perimeter Exposure & API Edge Correlation · zone-3-app-api-09",
                "goal": (
                    "Correlate CrowdStrike reverse-shell alert with ARTEX exposed /internal/metrics "
                    "finding, verify whether internal DB subnets were reached, and prove WAF/ingress fix."
                ),
                "asset_id": api_asset.json()["id"] if api_asset.status_code == 201 else None,
            },
        )
        if inv.status_code == 201:
            inv_id = inv.json()["id"]
            goal_node = (inv.json().get("nodes") or [{}])[0].get("id")
            ev = alice.post(
                "/security/evidence",
                {
                    "team_id": secops_id,
                    "asset_id": api_asset.json()["id"] if api_asset.status_code == 201 else None,
                    "investigation_id": inv_id,
                    "kind": "http_exchange",
                    "title": "Captured HTTP 200 on /internal/metrics (tx-101)",
                    "summary": "Unauthenticated perimeter request exposed runtime host labels.",
                    "payload": {
                        "request": {
                            "method": "GET",
                            "url": "https://zone-3-app-api-09.kubbiai.example/internal/metrics",
                            "headers": {"Host": "zone-3-app-api-09.kubbiai.example"},
                        },
                        "response": {"status": 200, "headers": {"server": "nginx"}},
                    },
                },
            )
            ev_id = ev.json()["id"] if ev.status_code == 201 else None
            hyp = alice.post(
                f"/security/investigations/{inv_id}/nodes",
                {
                    "kind": "hypothesis",
                    "status": "confirmed",
                    "title": "Exposed /internal/metrics leaked internal service topology",
                    "detail": "ARTEX finding #101 and Elastic access logs both hit /internal/metrics.",
                    "parent_node_id": goal_node,
                    "edge_kind": "decomposes",
                    "evidence_id": ev_id,
                },
            )
            hyp_id = hyp.json()["id"] if hyp.status_code == 201 else goal_node
            alice.post(
                f"/security/investigations/{inv_id}/nodes",
                {
                    "kind": "fact",
                    "status": "confirmed",
                    "title": "Passive DNS/TLS enrichment confirmed nginx edge on 203.0.113.45",
                    "detail": "Missing HSTS and CSP headers; TLSv1.3 active.",
                    "parent_node_id": hyp_id,
                    "edge_kind": "supports",
                    "evidence_id": ev_id,
                },
            )
            alice.post(
                f"/security/investigations/{inv_id}/nodes",
                {
                    "kind": "counterevidence",
                    "status": "confirmed",
                    "title": "No lateral connections to zone-2-db-pg-07 observed in ELK or CrowdStrike",
                    "detail": (
                        "Verified 24h netflow and EDR sockets; exposure remained confined to Zone 3 edge."
                    ),
                    "parent_node_id": hyp_id,
                    "edge_kind": "refutes",
                },
            )
            alice.post(
                f"/security/investigations/{inv_id}/nodes",
                {
                    "kind": "side_question",
                    "status": "pending",
                    "title": (
                        "Enforce mTLS on /internal/* immediately or stage behind Cloudflare Access first?"
                    ),
                    "detail": (
                        "Prometheus scraper in Zone 3 currently scrapes /internal/metrics over cluster IP. "
                        "Confirm whether external ingress block alone is approved before mTLS rollout."
                    ),
                    "parent_node_id": hyp_id,
                    "edge_kind": "asks",
                },
            )

        # Queue 1 pending HITL verification retest on the top critical finding so SecOps sees it live.
        findings_resp = alice.get("/security/findings")
        if findings_resp.status_code == 200:
            sec_findings = findings_resp.json().get("data") or []
            if sec_findings:
                top_f = sec_findings[0]
                alice.patch(f"/security/findings/{top_f['id']}", {"work_item_key": "SECOPS-1"})
                ver_body = {
                    "notes": (
                        "Verify ingress block on /internal/metrics and Cloudflare rule "
                        "before closing SECOPS-1"
                    )
                }
                ver_resp = sessions["diego"].post(
                    f"/security/findings/{top_f['id']}/verifications",
                    ver_body,
                    headers={"X-Tool-Caller": "agent"},
                )
                if ver_resp.status_code != 201:
                    alice.post(
                        f"/security/findings/{top_f['id']}/verifications",
                        ver_body,
                        headers={"X-Tool-Caller": "agent"},
                    )

        return True
    finally:
        for sess in sessions.values():
            sess.close()
