"""Synthetic Elastic Security and CrowdStrike Falcon for the demo (ADR 0009). Only built by --demo.

Served by the demo's security tools app (port 8092) with the same contracts the manifests read:
- Elasticsearch: `POST /elastic/{alias}/_pit`, `POST /elastic/_search` (point in time, `search_after`,
  `range`/`exists` filters and sort, as the manifest sends them), `DELETE /elastic/_pit`; alert
  documents with flat `kibana.alert.*` keys, building block alerts mixed in, statuses changed over
  time (`workflow_status_updated_at`).
- Falcon: `POST /falcon/oauth2/token` (201) and `POST /falcon/alerts/combined/alerts/v1` filtered by
  `updated_timestamp`, paginated by `after`, nanosecond timestamps, `errors[]` and rate-limit headers.
Alerts are deterministic from when the app started: a few in the past (so the SLA is already at risk)
and a new one every few minutes; some are acknowledged and closed later, so items follow them.
Hosts, users and IPs are invented (TEST-NET ranges).
"""

from __future__ import annotations

import asyncio
import base64
import re
import secrets
import time
import xml.etree.ElementTree as ElementTree  # noqa: S405 - synthetic demo device  # nosec B405
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from kubbiai.platform import demo_logs

BASE = "http://127.0.0.1:8092"
# What the connect form offers in the demo: only synthetic values (keys are the manifests' fields).
DEMO_SECURITY_TOOLS = {
    "elk": {
        "base_url": BASE + "/elastic",
        "space": "default",
        "kibana_url": BASE + "/kibana",
        "api_key": "demo-elastic-synthetic",
    },
    "crowdstrike": {
        "base_url": BASE + "/falcon",
        "client_id": "demofalcon01",
        "client_secret": "demo-falcon-synthetic",  # nosec B105
    },
    "artex": {
        "base_url": BASE + "/artex",
        "username": "ARTEX",
        "password": "demo-artex-password-123",  # nosec B105
        "webhook_secret": "demo-artex-webhook-secret",  # nosec B105
    },
    "cloudflare": {
        "base_url": BASE + "/cloudflare",
        "zone_id": "zone-kubbiai-edge-01",
        "api_token": "demo-cloudflare-synthetic",  # nosec B105
    },
    "panos": {
        "base_url": BASE + "/panos",
        "vsys": "vsys1",
        "rest_version": "v11.0",
        "admin": "soc-api",
        "api_key": "demo-panos-synthetic",
    },
    "fortigate": {
        "base_url": BASE + "/fortigate",
        "vdom": "root",
        "api_key": "demo-fortigate-synthetic",
    },
}

ELK_SCENARIOS = [
    (
        "SSH brute force followed by successful login",
        "critical",
        91,
        "zone-3-bastion-02",
        "root",
        "203.0.113.45",
        ("TA0006", "Credential Access", "T1110", "Brute Force"),
    ),
    (
        "Encoded PowerShell execution",
        "high",
        73,
        "zone-5-win-ad-01",
        "svc-backup",
        "198.51.100.23",
        ("TA0002", "Execution", "T1059", "Command and Scripting Interpreter"),
    ),
    (
        "External port scan detected",
        "medium",
        47,
        "zone-1-edge-fw-03",
        None,
        "203.0.113.200",
        ("TA0007", "Discovery", "T1046", "Network Service Discovery"),
    ),
    (
        "After-hours admin account creation",
        "high",
        78,
        "zone-2-db-pg-07",
        "dba.temp",
        None,
        ("TA0003", "Persistence", "T1136", "Create Account"),
    ),
    (
        "Backup bucket accessed from new IP",
        "medium",
        52,
        "zone-1-s3-gateway",
        "app-reports",
        "198.51.100.77",
        ("TA0009", "Collection", "T1530", "Data from Cloud Storage"),
    ),
    (
        "Log forwarding agent disabled",
        "critical",
        88,
        "zone-4-k8s-node-12",
        "ops.oncall",
        None,
        ("TA0005", "Defense Evasion", "T1562", "Impair Defenses"),
    ),
]
ELK_PAST_MINUTES = (42, 25, 12, 4)
ELK_EVERY_SECONDS = 240

FALCON_SCENARIOS = [
    (
        "Ransomware: mass encryption blocked",
        95,
        "zone-2-file-srv-02",
        "claire.park",
        ("TA0040", "Impact", "T1486", "Data Encrypted for Impact"),
    ),
    (
        "Credential dumping via LSASS",
        82,
        "zone-5-win-ad-01",
        "svc-monitor",
        ("TA0006", "Credential Access", "T1003", "OS Credential Dumping"),
    ),
    (
        "Suspicious process opening reverse shell",
        64,
        "zone-3-app-api-09",
        "api-runner",
        ("TA0011", "Command and Control", "T1105", "Ingress Tool Transfer"),
    ),
    (
        "Document macro spawning script",
        45,
        "wkst-finance-114",
        "carla.nunes",
        ("TA0002", "Execution", "T1204", "User Execution"),
    ),
]
FALCON_PAST_MINUTES = (35, 18, 6)
FALCON_EVERY_SECONDS = 360
# ADR 0010: the synthetic cluster's search capacity. Above it, a real Elasticsearch whose search thread
# pool queue is full answers 429 es_rejected_execution_exception; the gateway must back off.
ELK_SEARCH_CAPACITY = 4
LOG_ACTIONS = ("logon", "logon-failed", "process-start", "network-connection", "dns-query")
SEVERITY_NAMES = ((80, "Critical"), (60, "High"), (40, "Medium"), (20, "Low"), (0, "Informational"))


def _iso(epoch: float, nanos: bool = False) -> str:
    moment = datetime.fromtimestamp(epoch, UTC)
    if nanos:
        return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond:06d}123Z"
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _epoch(text) -> float | None:
    if not isinstance(text, str):
        return None
    text = re.sub(r"\.(\d{6})\d+", r".\1", text).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _times(started: float, past: tuple, every: int, now: float) -> list[float]:
    times = [started - minutes * 60 for minutes in past]
    k = 1
    while started + k * every <= now:
        times.append(started + k * every)
        k += 1
    return times


def create_fake_security_tools(clock=time.time, edge: str | None = None) -> APIRouter:
    """`edge`: the copy of one datacenter's tools (ADR 0011), mounted at /edges/<edge>; its hosts and
    event times are its own, so a search on several edges shows where each hit came from."""
    router = APIRouter()
    # Hosts are named after their datacenter ("zone-2-db-oracle-07"): on an edge's copy they are
    # that edge's own ("zone-8-db-oracle-07"), so the hits of each edge are told apart.
    site = edge or "central"

    def local(host: str) -> str:
        return re.sub(r"^zone-\d+", site, host) if edge else host

    offset = sum(map(ord, edge)) % 30 if edge else 0
    started = clock()
    tokens: set[str] = set()
    pits: dict[str, str] = {}

    # Elastic Security ------------------------------------------------------------------------

    def elk_documents(now: float) -> list[dict]:
        docs = []
        for n, at in enumerate(_times(started, ELK_PAST_MINUTES, ELK_EVERY_SECONDS, now)):
            rule, severity, risk, host, user, ip, attack = ELK_SCENARIOS[n % len(ELK_SCENARIOS)]
            tactic_id, tactic, technique_id, technique = attack
            uuid = f"demo-elk-{n + 1:04d}"
            source = {
                "@timestamp": _iso(at),
                "kibana.alert.uuid": uuid,
                "kibana.alert.original_time": _iso(at - 20),
                "kibana.alert.rule.name": rule,
                "kibana.alert.rule.uuid": f"rule-{n % len(ELK_SCENARIOS)}",
                "kibana.alert.rule.rule_id": f"demo-rule-{n % len(ELK_SCENARIOS):02d}",
                "kibana.alert.rule.type": "query",
                "kibana.alert.severity": severity,
                "kibana.alert.risk_score": risk,
                "kibana.alert.reason": f"Synthetic demo event on {host}: {rule.lower()}.",
                "kibana.alert.workflow_status": "open",
                "kibana.alert.rule.threat": [
                    {
                        "framework": "MITRE ATT&CK",
                        "tactic": {"id": tactic_id, "name": tactic},
                        "technique": [{"id": technique_id, "name": technique, "subtechnique": []}],
                    }
                ],
                "kibana.alert.url": f"{BASE}/kibana/s/default/app/security/alerts/redirect/{uuid}"
                f"?index=.alerts-security.alerts-default&timestamp={_iso(at)}",
                "kibana.space_ids": ["default"],
                "host.name": host,
                "host.ip": [f"10.20.{n % 250}.{10 + n % 200}"],
            }
            if user:
                source["user.name"] = user
            if ip:
                source["source.ip"] = ip
            # Every other alert is acknowledged after 2 minutes and closed after 6 (in Kibana).
            if n % 2 == 1:
                for delay, status in ((120, "acknowledged"), (360, "closed")):
                    if at + delay <= now:
                        source["kibana.alert.workflow_status"] = status
                        source["kibana.alert.workflow_status_updated_at"] = _iso(at + delay)
            docs.append(source)
            if n % 3 == 0:
                # A building block alert of the same detection: Kibana hides it, so must the platform.
                docs.append(
                    {
                        **{k: v for k, v in source.items() if k != "kibana.alert.url"},
                        "kibana.alert.uuid": f"{uuid}-bb",
                        "kibana.alert.rule.name": "Evento de sequência (building block)",
                        "kibana.alert.building_block_type": "default",
                    }
                )
        return docs

    def require_api_key(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("ApiKey ") or not auth[7:].strip():
            raise HTTPException(401)

    @router.post("/elastic/{alias}/_pit")
    def elk_open_pit(alias: str, request: Request):
        require_api_key(request)
        if not re.fullmatch(r"\.alerts-security\.alerts-[a-z0-9_-]+", alias):
            raise HTTPException(404)
        pit = base64.urlsafe_b64encode(secrets.token_bytes(12)).decode()
        pits[pit] = alias
        return {"id": pit}

    @router.delete("/elastic/_pit")
    async def elk_close_pit(request: Request):
        require_api_key(request)
        pit = (await request.json()).get("id")
        return {"succeeded": pits.pop(pit, None) is not None, "num_freed": 1}

    def sort_value(doc: dict, field: str):
        value = doc.get(field)
        moment = _epoch(value)
        return int(moment * 1000) if moment is not None else value

    @router.post("/elastic/_search")
    async def elk_search(request: Request):
        require_api_key(request)
        body = await request.json()
        pit = (body.get("pit") or {}).get("id")
        if pit not in pits:
            return JSONResponse({"error": {"type": "search_phase_execution_exception"}}, status_code=404)
        docs = elk_documents(clock())
        bool_query = (body.get("query") or {}).get("bool") or {}
        for clause in bool_query.get("filter") or []:
            for name, bounds in (clause.get("range") or {}).items():
                floor = _epoch(bounds.get("gte"))
                docs = [d for d in docs if _epoch(d.get(name)) is not None and _epoch(d.get(name)) >= floor]
        for clause in bool_query.get("must_not") or []:
            missing = (clause.get("exists") or {}).get("field")
            docs = [d for d in docs if missing not in d]
        names = [next(iter(s)) for s in body.get("sort") or []]
        keyed = sorted(((tuple(sort_value(d, f) for f in names), d) for d in docs), key=lambda item: item[0])
        after = body.get("search_after")
        if after:
            keyed = [(key, d) for key, d in keyed if list(key) > list(after)]
        size = min(int(body.get("size") or 10), 1000)
        hits = [
            {
                "_index": ".internal.alerts-security.alerts-default-000001",
                "_id": d["kibana.alert.uuid"],
                "_score": None,
                "_source": d,
                "sort": list(key),
            }
            for key, d in keyed[:size]
        ]
        return {"pit_id": pit, "took": 2, "timed_out": False, "hits": {"hits": hits}}

    searching = {"now": 0}

    salt = sum(map(ord, edge or "zone-7"))

    def log_doc(n: int, at: float) -> dict:
        """Synthetic log event of slot n (one every 30 s), varied by edge and hour (demo_logs)."""
        host = local(ELK_SCENARIOS[n % len(ELK_SCENARIOS)][3])
        return {
            "_index": "logs-demo-000001",
            "_id": f"log-{n}",
            "_source": demo_logs.event(n, at, site, salt, host),
        }

    @router.post("/elastic/{index}/_search")
    async def elk_index_search(index: str, request: Request):
        require_api_key(request)
        if not re.fullmatch(r"[a-zA-Z0-9*][a-zA-Z0-9.*_,-]{0,255}", index):
            raise HTTPException(404)
        body = await request.json()
        if searching["now"] >= ELK_SEARCH_CAPACITY:
            reason = "rejected execution of search (queue capacity reached) on synthetic node"
            error = {"type": "es_rejected_execution_exception", "reason": reason}
            return JSONResponse({"error": {"root_cause": [error], **error}, "status": 429}, status_code=429)
        searching["now"] += 1
        started = time.time()
        try:
            # Slower under load, like a real cluster: the gateway's latency signal sees it.
            await asyncio.sleep(0.25 + 0.12 * searching["now"])
            window = {}
            for clause in ((body.get("query") or {}).get("bool") or {}).get("filter") or []:
                window.update((clause.get("range") or {}).get("@timestamp") or {})
            end = _epoch(window.get("lte")) or clock()
            start = _epoch(window.get("gte")) or end - 900
            try:
                total, hits, aggregations = await asyncio.to_thread(
                    demo_logs.search, (start, end), body, offset=offset, make=log_doc
                )
            except (demo_logs.QueryError, TypeError, ValueError, KeyError) as error:
                failure = {"type": "parsing_exception", "reason": str(error)[:200]}
                return JSONResponse(
                    {"error": {"root_cause": [failure], **failure}, "status": 400}, status_code=400
                )
            answer = {
                "took": round((time.time() - started) * 1000),
                "timed_out": False,
                "_shards": {"total": 3, "successful": 3, "skipped": 0, "failed": 0},
                "hits": {"total": {"value": total, "relation": "eq"}, "hits": hits},
            }
            if aggregations is not None:
                answer["aggregations"] = aggregations
            return answer
        finally:
            searching["now"] -= 1

    @router.get("/kibana/s/{space}/app/security/alerts/redirect/{alert_id}", response_class=HTMLResponse)
    def kibana_page(space: str, alert_id: str):
        return _page("Kibana (demonstração)", f"Alerta sintético {alert_id} no espaço {space}")

    # CrowdStrike Falcon ---------------------------------------------------------------------

    def falcon_alerts(now: float) -> list[dict]:
        found = []
        for n, at in enumerate(_times(started, FALCON_PAST_MINUTES, FALCON_EVERY_SECONDS, now)):
            name, score, host, user, attack = FALCON_SCENARIOS[n % len(FALCON_SCENARIOS)]
            tactic_id, tactic, technique_id, technique = attack
            composite = f"demo-cid:ind:demo-device-{n % 7}:demo-{n + 1:04d}"
            status, updated = "new", at
            # Every third detection is taken (3 min) and closed (9 min) by the analyst in Falcon.
            if n % 3 == 0:
                for delay, change in ((180, "in_progress"), (540, "closed")):
                    if at + delay <= now:
                        status, updated = change, at + delay
            found.append(
                {
                    "composite_id": composite,
                    "id": f"ind:demo-device-{n % 7}:demo-{n + 1:04d}",
                    "cid": "demo-cid",
                    "product": "epp",
                    "type": "ldt",
                    "display_name": name,
                    "name": name.split(":")[0],
                    "description": f"Detecção sintética de demonstração: {name.lower()} em {host}.",
                    "severity": score,
                    "severity_name": next(label for floor, label in SEVERITY_NAMES if score >= floor),
                    "status": status,
                    "created_timestamp": _iso(at, nanos=True),
                    "timestamp": _iso(at - 15, nanos=True),
                    "updated_timestamp": _iso(updated, nanos=True),
                    "device": {
                        "hostname": host,
                        "local_ip": f"10.30.{n % 250}.{20 + n % 200}",
                        "platform_name": "Windows",
                    },
                    "user_name": user,
                    "tactic_id": "CSTA0001",
                    "tactic": "Malware",
                    "technique_id": "CST0007",
                    "technique": "Machine Learning",
                    "mitre_attack": [
                        {
                            "tactic_id": tactic_id,
                            "tactic": tactic,
                            "technique_id": technique_id,
                            "technique": technique,
                        }
                    ],
                    "pattern_id": 50000 + n % len(FALCON_SCENARIOS),
                    "cmdline": f"C:\\Windows\\System32\\cmd.exe /c demo-{n + 1:04d}.bat",
                    "filepath": f"\\Device\\HarddiskVolume3\\Users\\{user}\\demo-{n + 1:04d}.bat",
                    "sha256": f"{n + 1:064x}",
                    "falcon_host_link": f"{BASE}/falcon/console/demo-{n + 1:04d}",
                }
            )
        return found

    @router.post("/falcon/oauth2/token", status_code=201)
    async def falcon_token(request: Request):
        form = dict(await request.form())
        if not form.get("client_id") or not form.get("client_secret"):
            raise HTTPException(401)
        token = secrets.token_urlsafe(24)
        tokens.add(token)
        return {"access_token": token, "token_type": "bearer", "expires_in": 1799}  # nosec B105

    @router.post("/falcon/alerts/combined/alerts/v1")
    async def falcon_combined(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] not in tokens:
            return JSONResponse(
                {"errors": [{"code": 401, "message": "access denied, invalid bearer token"}]}, status_code=401
            )
        body = await request.json()
        found = re.search(r"updated_timestamp:>='((?:[^'\\]|\\.)*)'", str(body.get("filter") or ""))
        since = _epoch(found[1]) if found else None
        alerts = [
            a for a in falcon_alerts(clock()) if since is None or _epoch(a["updated_timestamp"]) >= since
        ]
        alerts.sort(key=lambda a: (_epoch(a["updated_timestamp"]), a["composite_id"]))
        offset = int(base64.urlsafe_b64decode(body["after"]).decode()) if body.get("after") else 0
        limit = min(int(body.get("limit") or 100), 1000)
        page = alerts[offset : offset + limit]
        pagination = {"total": len(alerts), "limit": limit}
        if offset + limit < len(alerts):
            pagination["after"] = base64.urlsafe_b64encode(str(offset + limit).encode()).decode()
        return JSONResponse(
            {
                "meta": {"query_time": 0.01, "pagination": pagination, "trace_id": "demo"},
                "resources": page,
                "errors": [],
            },
            headers={"X-RateLimit-Limit": "6000", "X-RateLimit-Remaining": "5999"},
        )

    @router.get("/falcon/console/{detection}", response_class=HTMLResponse)
    def falcon_page(detection: str):
        return _page("Falcon (demonstração)", f"Detecção sintética {detection}")

    # Palo Alto PAN-OS (ADR 0010) -------------------------------------------------------------
    # XML API answers `<response status="…">`; REST answers JSON with "@status". A commit starts a job
    # that runs for a few seconds; registered IP tags take effect at once.
    registered: dict[str, set[str]] = {}
    jobs: dict[int, float] = {}

    def pan_xml(body: str, status: str = "success", code: int = 200) -> Response:
        text = f'<response status="{status}">{body}</response>'
        return Response(text, status_code=code, media_type="application/xml")

    def pan_key(request: Request) -> bool:
        return bool(request.headers.get("x-pan-key", "").strip())

    @router.get("/panos/api/")
    def panos_api(request: Request, type: str = "", cmd: str = "", action: str = ""):
        if not pan_key(request):
            return pan_xml("<result><msg>Invalid credentials.</msg></result>", "error", 403)
        if type == "op" and "<system><info>" in cmd:
            return pan_xml(
                f"<result><system><hostname>fw01-{site}-demo</hostname><model>PA-3410</model>"
                "<serial>0123456789DEMO</serial><sw-version>11.1.4</sw-version>"
                "<ha-state>active</ha-state></system></result>"
            )
        if type == "op" and "<registered-ip>" in cmd:
            entries = "".join(
                f'<entry ip="{ip}"><tag>'
                + "".join(f"<member>{t}</member>" for t in sorted(tags))
                + "</tag></entry>"
                for ip, tags in sorted(registered.items())
                if tags
            )
            return pan_xml(f"<result>{entries}<count>{len(registered)}</count></result>")
        if type == "op" and "<jobs>" in cmd:
            found = re.search(r"<id>(\d+)</id>", cmd)
            job = int(found[1]) if found else 0
            if job not in jobs:
                return pan_xml("<msg>job not found</msg>", "error")
            finished = clock() - jobs[job] >= 4
            state = "FIN" if finished else "ACT"
            progress = 100 if finished else 40
            return pan_xml(
                f"<result><job><id>{job}</id><type>Commit</type><status>{state}</status>"
                f"<result>{'OK' if finished else 'PEND'}</result>"
                f"<progress>{progress}</progress></job></result>"
            )
        if type == "user-id":
            try:
                message = ElementTree.fromstring(cmd)  # noqa: S314 - synthetic demo device  # nosec B314
            except ElementTree.ParseError:
                return pan_xml("<msg>malformed uid-message</msg>", "error")
            for verb in ("register", "unregister"):
                for entry in message.iter(verb):
                    for item in entry.iter("entry"):
                        tags = {m.text for m in item.iter("member") if m.text}
                        current = registered.setdefault(item.get("ip", ""), set())
                        current.update(tags) if verb == "register" else current.difference_update(tags)
            return pan_xml("<result><uid-response><version>2.0</version><payload/></uid-response></result>")
        if type == "commit" and action == "partial":
            job = max(jobs, default=40) + 1
            jobs[job] = clock()
            return pan_xml(
                f"<result><msg><line>Commit job enqueued with jobid {job}</line></msg>"
                f"<job>{job}</job></result>"
            )
        return pan_xml("<msg>unsupported in the synthetic firewall</msg>", "error")

    @router.get("/panos/restapi/{version}/{folder}/{name}")
    def panos_rest(version: str, folder: str, name: str, request: Request):
        if not pan_key(request):
            return JSONResponse({"@status": "error", "@code": "403", "message": "Invalid credentials"}, 403)
        catalog = {
            ("Objects", "Addresses"): [
                {"@name": "srv-erp-01", "ip-netmask": "10.20.3.13/32", "tag": {"member": ["erp"]}},
                {"@name": "bastion-02", "ip-netmask": "10.20.1.2/32"},
            ],
            ("Policies", "SecurityRules"): [
                {
                    "@name": "soc-block-policy",
                    "action": "deny",
                    "source": {"member": ["dag-soc-blocklist"]},
                    "destination": {"member": ["any"]},
                },
                {"@name": "lan-to-internet", "action": "allow", "source": {"member": ["lan"]}},
            ],
        }
        entries = catalog.get((folder, name))
        if entries is None:
            return JSONResponse({"@status": "error", "@code": "7", "message": "Object not present"}, 404)
        count = str(len(entries))
        return {
            "@status": "success",
            "@code": "19",
            "result": {"@total-count": count, "@count": count, "entry": entries},
        }

    # Fortinet FortiGate (ADR 0010) --------------------------------------------------------------
    banned: dict[str, dict] = {}

    def fgt_token(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or not auth[7:].strip():
            raise HTTPException(401)

    @router.get("/fortigate/api/v2/monitor/system/status")
    def fgt_status(request: Request, vdom: str = "root"):
        fgt_token(request)
        return {
            "http_method": "GET",
            "results": {"model_name": "FortiGate", "model": "FGT60F", "hostname": f"fgt01-{site}-demo"},
            "vdom": vdom,
            "status": "success",
            "serial": "FGT60FDEMO000001",
            "version": "v7.4.4",
            "build": 2662,
        }

    @router.get("/fortigate/api/v2/cmdb/firewall/policy")
    def fgt_policies(request: Request, vdom: str = "root"):
        fgt_token(request)
        return {
            "http_method": "GET",
            "results": [
                {"policyid": 1, "name": "lan-to-wan", "action": "accept", "srcintf": [{"name": "lan"}]},
                {
                    "policyid": 9,
                    "name": "soc-block-policy",
                    "action": "deny",
                    "srcaddr": [{"name": "soc-blocklist"}],
                },
            ],
            "vdom": vdom,
            "status": "success",
        }

    @router.get("/fortigate/api/v2/monitor/user/banned")
    def fgt_banned(request: Request, vdom: str = "root"):
        fgt_token(request)
        now = clock()
        live = [b for b in banned.values() if b["expires"] > now]
        return {"http_method": "GET", "results": live, "vdom": vdom, "status": "success"}

    @router.post("/fortigate/api/v2/monitor/user/banned/{verb}")
    async def fgt_ban(verb: str, request: Request, vdom: str = "root"):
        fgt_token(request)
        body = await request.json()
        ips = [str(ip) for ip in body.get("ip_addresses") or []]
        if verb == "add_users":
            expiry = int(body.get("expiry") or 0)
            now = clock()
            for ip in ips:
                banned[ip] = {
                    "ip_address": ip,
                    "source": "api",
                    "created": int(now),
                    "expires": int(now + expiry),
                }
        elif verb == "clear_users":
            for ip in ips:
                banned.pop(ip, None)
        else:
            raise HTTPException(404)
        return {"http_method": "POST", "results": {}, "vdom": vdom, "status": "success"}

    # Cloudflare WAF (ADR 0010) ------------------------------------------------------------------
    cf_rules: dict[str, dict] = {
        "cf-rule-001": {
            "id": "cf-rule-001",
            "mode": "block",
            "configuration": {"target": "ip", "value": "203.0.113.10"},
            "notes": "SSH brute-force against cluster zone-1",
            "created_on": "2026-12-06T00:00:00Z",
        },
        "cf-rule-002": {
            "id": "cf-rule-002",
            "mode": "managed_challenge",
            "configuration": {"target": "ip", "value": "198.51.100.23"},
            "notes": "Automated scanner activity observed by SOC",
            "created_on": "2026-12-06T02:15:00Z",
        },
    }

    def cf_token(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or not auth[7:].strip():
            raise HTTPException(401)

    @router.get("/cloudflare/client/v4/zones/{zone_id}")
    def cf_zone_status(zone_id: str, request: Request):
        cf_token(request)
        return {
            "success": True,
            "errors": [],
            "result": {
                "id": zone_id,
                "name": "edge.kubbiai.example",
                "status": "active",
                "plan": {"name": "Enterprise Website"},
            },
        }

    @router.get("/cloudflare/client/v4/zones/{zone_id}/firewall/access_rules/rules")
    def cf_list_ip_rules(zone_id: str, request: Request):
        cf_token(request)
        items = list(cf_rules.values())
        return {
            "success": True,
            "errors": [],
            "result": items,
            "result_info": {"page": 1, "per_page": 50, "total_count": len(items)},
        }

    @router.post("/cloudflare/client/v4/zones/{zone_id}/firewall/access_rules/rules")
    async def cf_block_ip(zone_id: str, request: Request):
        cf_token(request)
        body = await request.json()
        cfg = body.get("configuration") or {}
        ip = str(cfg.get("value") or "")
        mode = str(body.get("mode") or "block")
        notes = str(body.get("notes") or "Blocked by KubbiAI SecOps")[:180]
        rule_id = "cf-rule-" + secrets.token_hex(4)
        rule = {
            "id": rule_id,
            "mode": mode,
            "configuration": {"target": "ip", "value": ip},
            "notes": notes,
            "created_on": datetime.fromtimestamp(clock(), UTC).isoformat().replace("+00:00", "Z"),
        }
        cf_rules[rule_id] = rule
        return {"success": True, "errors": [], "result": rule}

    @router.delete("/cloudflare/client/v4/zones/{zone_id}/firewall/access_rules/rules/{rule_id}")
    def cf_delete_ip_rule(zone_id: str, rule_id: str, request: Request):
        cf_token(request)
        removed = cf_rules.pop(rule_id, None)
        if removed is None:
            return JSONResponse(
                {"success": False, "errors": [{"code": 10000, "message": "Rule not found"}], "result": None},
                404,
            )
        return {"success": True, "errors": [], "result": {"id": rule_id}}

    # ARTEX Security (BaaRai/ARTEX synthetic REST contract — ADR 0009/0010) -----------------------
    artex_tokens: set[str] = set()
    artex_now = datetime.fromtimestamp(clock(), UTC).isoformat().replace("+00:00", "Z")
    artex_assets: list[dict] = [
        {
            "id": 1,
            "type": "root_domain",
            "root_domain": "kubbiai.example",
            "domain": "kubbiai.example",
            "company_id": 1,
            "attrs": {"source": "scope"},
        },
        {
            "id": 2,
            "type": "subdomain",
            "domain": "zone-3-app-api-09.kubbiai.example",
            "ip": "203.0.113.45",
            "port": 443,
            "company_id": 1,
            "attrs": {"http": {"status": 200, "server": "nginx"}},
        },
        {
            "id": 3,
            "type": "subdomain",
            "domain": "zone-1-s3-gateway.kubbiai.example",
            "ip": "198.51.100.77",
            "port": 443,
            "company_id": 1,
            "attrs": {"http": {"status": 200, "server": "envoy"}},
        },
        {
            "id": 4,
            "type": "subdomain",
            "domain": "zone-2-db-pg-07.kubbiai.example",
            "ip": "192.0.2.20",
            "port": 8443,
            "company_id": 1,
            "attrs": {"http": {"status": 403, "server": "caddy"}},
        },
        {
            "id": 5,
            "type": "url",
            "url": "https://zone-3-app-api-09.kubbiai.example/internal/metrics",
            "method": "GET",
            "domain": "zone-3-app-api-09.kubbiai.example",
            "company_id": 1,
        },
        {
            "id": 6,
            "type": "ip",
            "ip": "203.0.113.45",
            "port": 443,
            "domain": "zone-3-app-api-09.kubbiai.example",
            "company_id": 1,
        },
    ]
    artex_findings: dict[str, dict] = {
        "101": {
            "id": "101",
            "finding_id": "101",
            "name": "Unauthenticated internal metrics endpoint exposed on API edge",
            "vulnclass": "Broken Access Control",
            "severity": "critical",
            "status": "confirmed",
            "report_state": "none",
            "summary": (
                "GET /internal/metrics on zone-3-app-api-09.kubbiai.example responds 200 OK "
                "without authentication, exposing runtime memory and upstream host labels."
            ),
            "evidence": "HTTP/1.1 200 OK; Content-Type: text/plain; exchange_id=tx-101",
            "report": (
                "## Finding\n\n`GET https://zone-3-app-api-09.kubbiai.example/internal/metrics` "
                "is reachable from the perimeter without authentication.\n\n"
                "## Remediation\n\nRestrict `/internal/*` to cluster-internal ingress and require mTLS."
            ),
            "ts": artex_now,
            "task_id": "12",
            "task_description": "Authorized perimeter exposure audit · Zone 3 APIs",
            "poe_level": 3,
            "verification_status": "verified",
            "verification_note": "Confirmed via recorded MITM exchange tx-101.",
            "evidence_version": 1,
            "traffic_count": 1,
            "traffic_bindings": [{"exchange_id": "tx-101", "role": "proof"}],
            "assets": [
                {"id": "2", "type": "subdomain", "label": "zone-3-app-api-09.kubbiai.example"},
                {
                    "id": "5",
                    "type": "url",
                    "label": "GET https://zone-3-app-api-09.kubbiai.example/internal/metrics",
                },
            ],
        },
        "102": {
            "id": "102",
            "finding_id": "102",
            "name": "Missing rate limiting and permissive redirect on object gateway",
            "vulnclass": "Security Misconfiguration",
            "severity": "high",
            "status": "in_progress",
            "report_state": "none",
            "summary": (
                "zone-1-s3-gateway.kubbiai.example accepts unthrottled requests and returns "
                "unvalidated redirect targets on /download."
            ),
            "evidence": "HTTP/1.1 302 Found; exchange_id=tx-102",
            "report": "## Finding\n\nAdd strict allowlist validation on redirect targets and rate limits.",
            "ts": artex_now,
            "task_id": "12",
            "task_description": "Authorized perimeter exposure audit · Zone 3 APIs",
            "poe_level": 2,
            "verification_status": "verified",
            "verification_note": "Observed in exchange tx-102.",
            "evidence_version": 1,
            "traffic_count": 1,
            "traffic_bindings": [{"exchange_id": "tx-102", "role": "proof"}],
            "assets": [
                {"id": "3", "type": "subdomain", "label": "zone-1-s3-gateway.kubbiai.example"},
            ],
        },
        "103": {
            "id": "103",
            "finding_id": "103",
            "name": "Verbose server version banner exposed on database admin proxy",
            "vulnclass": "Information Disclosure",
            "severity": "medium",
            "status": "pending",
            "report_state": "none",
            "summary": "zone-2-db-pg-07.kubbiai.example returns detailed proxy build headers on 403.",
            "evidence": "HTTP/1.1 403 Forbidden; X-Backend-Build: pg-admin-1.9",
            "report": "## Finding\n\nStrip internal proxy version headers at the ingress controller.",
            "ts": artex_now,
            "task_id": "12",
            "task_description": "Authorized perimeter exposure audit · Zone 3 APIs",
            "poe_level": 1,
            "verification_status": "unverified",
            "verification_note": "",
            "evidence_version": 1,
            "traffic_count": 0,
            "traffic_bindings": [],
            "assets": [
                {"id": "4", "type": "subdomain", "label": "zone-2-db-pg-07.kubbiai.example"},
            ],
        },
    }
    artex_retests: dict[str, list[dict]] = {
        "101": [
            {
                "id": 1,
                "finding_id": 101,
                "status": "vulnerable",
                "notes": "Baseline verification before ingress policy update.",
                "created_at": artex_now,
            }
        ]
    }
    artex_traffic: dict[str, dict] = {
        "tx-101": {
            "id": "tx-101",
            "ts": artex_now,
            "host": "zone-3-app-api-09.kubbiai.example",
            "method": "GET",
            "url": "https://zone-3-app-api-09.kubbiai.example/internal/metrics",
            "status": 200,
            "content_type": "text/plain",
            "resp_len": 1480,
            "rewritten": False,
            "req": {
                "method": "GET",
                "url": "https://zone-3-app-api-09.kubbiai.example/internal/metrics",
                "headers": {"Host": "zone-3-app-api-09.kubbiai.example", "User-Agent": "artex-probe/1.0"},
                "body": "",
            },
            "resp": {
                "status": 200,
                "headers": {"Content-Type": "text/plain", "Server": "nginx"},
                "body": "# HELP process_cpu_seconds_total Total user and system CPU time\n",
            },
        },
        "tx-102": {
            "id": "tx-102",
            "ts": artex_now,
            "host": "zone-1-s3-gateway.kubbiai.example",
            "method": "GET",
            "url": "https://zone-1-s3-gateway.kubbiai.example/download?next=https://example.invalid",
            "status": 302,
            "content_type": "text/html",
            "resp_len": 142,
            "rewritten": False,
            "req": {
                "method": "GET",
                "url": "https://zone-1-s3-gateway.kubbiai.example/download?next=https://example.invalid",
                "headers": {"Host": "zone-1-s3-gateway.kubbiai.example"},
                "body": "",
            },
            "resp": {
                "status": 302,
                "headers": {"Location": "https://example.invalid"},
                "body": "",
            },
        },
    }
    artex_tasks: dict[str, dict] = {
        "12": {
            "id": "12",
            "exploration_id": 12,
            "name": "Authorized Perimeter Exposure Audit · Zone 3",
            "description": "Authorized exposure review for zone-3-app-api-09 and zone-1-s3-gateway.",
            "goal": "Verify exposed HTTP routes, authentication boundaries, and security headers.",
            "status": "running",
            "paused": False,
            "queued": False,
            "target_gate": True,
            "created_at": artex_now,
            "goals_total": 3,
            "goals_met": 2,
            "findings_total": 3,
        }
    }
    artex_pending: dict[str, dict] = {
        "501": {
            "id": 501,
            "task_id": "12",
            "tool": "httpx",
            "summary": "Verify TLS certificate chain and headers on zone-2-db-pg-07.kubbiai.example:8443",
            "host": "zone-2-db-pg-07.kubbiai.example",
            "risk": "medium",
            "created_at": artex_now,
        }
    }

    def artex_auth(request: Request):
        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        if not token or token not in artex_tokens:
            raise HTTPException(401, "Unauthorized")

    @router.post("/artex/api/auth/login")
    async def artex_login(request: Request):
        body = await request.json()
        username = str(body.get("username") or "")
        password = str(body.get("password") or "")
        if username != "ARTEX" or password != DEMO_SECURITY_TOOLS["artex"]["password"]:
            raise HTTPException(401, "Incorrect username or password")
        tok = "artex-demo-" + secrets.token_hex(12)
        artex_tokens.add(tok)
        return {"token": tok}

    @router.get("/artex/api/assets")
    def artex_list_assets(
        request: Request,
        type: str | None = None,
        dsl: str | None = None,
        company_id: int = 0,
        limit: int = 50,
        offset: int = 0,
    ):
        artex_auth(request)
        matched = list(artex_assets)
        if type:
            matched = [a for a in matched if a.get("type") == type]
        if company_id:
            matched = [a for a in matched if a.get("company_id") == company_id]
        if dsl:
            needle = re.sub(r"[^a-z0-9._-]", " ", dsl.lower()).split()
            terms = [w for w in needle if w not in ("domain", "ip", "url", "contains", "and", "or")]
            if terms:
                matched = [a for a in matched if any(t in str(a).lower() for t in terms)]
        page = matched[offset : offset + max(1, min(limit, 200))]
        return {"count": len(page), "total": len(matched), "assets": page}

    @router.get("/artex/api/assets/counts")
    def artex_asset_counts(request: Request):
        artex_auth(request)
        counts: dict[str, int] = {}
        for asset in artex_assets:
            kind = str(asset["type"])
            counts[kind] = counts.get(kind, 0) + 1
        return counts

    @router.get("/artex/api/exploration/findings")
    def artex_list_findings(
        request: Request,
        severity: str | None = None,
        status: str | None = None,
        vulnclass: str | None = None,
        q: str | None = None,
        asset_scope: str | None = None,
        task_id: str | None = None,
        page: int = 1,
        limit: int = 20,
    ):
        artex_auth(request)
        rows = list(artex_findings.values())
        if severity:
            rows = [r for r in rows if r["severity"].lower() == severity.lower()]
        if status:
            rows = [r for r in rows if r["status"].lower() == status.lower()]
        if vulnclass:
            rows = [r for r in rows if vulnclass.lower() in r["vulnclass"].lower()]
        if task_id:
            rows = [r for r in rows if r.get("task_id") == task_id]
        if asset_scope:
            scope_l = asset_scope.lower()
            rows = [r for r in rows if any(scope_l in a["label"].lower() for a in r.get("assets") or [])]
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in f"{r['name']} {r['summary']} {r['evidence']}".lower()]
        size = max(1, min(limit, 200))
        start = max(0, (page - 1) * size)
        return {"items": rows[start : start + size], "total": len(rows), "page": page, "page_size": size}

    @router.get("/artex/api/exploration/findings/asset-tree")
    def artex_finding_asset_tree(request: Request, severity: str | None = None, status: str | None = None):
        artex_auth(request)
        by_asset: dict[str, dict] = {}
        for finding in artex_findings.values():
            if severity and finding["severity"].lower() != severity.lower():
                continue
            if status and finding["status"].lower() != status.lower():
                continue
            for asset in finding.get("assets") or []:
                node = by_asset.setdefault(
                    asset["label"],
                    {"asset": asset["label"], "type": asset["type"], "finding_ids": [], "count": 0},
                )
                node["finding_ids"].append(finding["id"])
                node["count"] += 1
        return {"roots": list(by_asset.values()), "total": len(by_asset)}

    @router.get("/artex/api/exploration/findings/{finding_id}")
    def artex_get_finding(finding_id: str, request: Request):
        artex_auth(request)
        found = artex_findings.get(finding_id)
        if found is None:
            raise HTTPException(404, "finding not found")
        return found

    @router.patch("/artex/api/exploration/findings/{finding_id}")
    async def artex_patch_finding(finding_id: str, request: Request):
        artex_auth(request)
        found = artex_findings.get(finding_id)
        if found is None:
            raise HTTPException(404, "finding not found")
        body = await request.json()
        if body.get("status"):
            found["status"] = str(body["status"])
            found["evidence_version"] = int(found.get("evidence_version") or 1) + 1
        return found

    @router.get("/artex/api/exploration/findings/{finding_id}/lineage")
    def artex_finding_lineage(finding_id: str, request: Request):
        artex_auth(request)
        if finding_id not in artex_findings:
            raise HTTPException(404, "finding not found")
        return {
            "nodes": [
                {"id": "n-goal", "type": "goal", "payload": "Verify HTTP auth boundaries"},
                {"id": "n-intent", "type": "intent", "payload": "Probe perimeter endpoints via httpx"},
                {
                    "id": f"n-finding-{finding_id}",
                    "type": "finding",
                    "payload": artex_findings[finding_id]["name"],
                },
            ],
            "edges": [
                {"from": "n-goal", "to": "n-intent", "kind": "decomposes"},
                {"from": "n-intent", "to": f"n-finding-{finding_id}", "kind": "discovered"},
            ],
        }

    @router.get("/artex/api/exploration/findings/{finding_id}/retests")
    def artex_list_retests(finding_id: str, request: Request):
        artex_auth(request)
        if finding_id not in artex_findings:
            raise HTTPException(404, "finding not found")
        return {"retests": list(artex_retests.get(finding_id) or [])}

    @router.post("/artex/api/exploration/findings/{finding_id}/retests", status_code=201)
    async def artex_start_retest(finding_id: str, request: Request):
        artex_auth(request)
        if finding_id not in artex_findings:
            raise HTTPException(404, "finding not found")
        body = await request.json()
        rows = artex_retests.setdefault(finding_id, [])
        entry = {
            "id": len(rows) + 1,
            "finding_id": int(finding_id),
            "status": "queued",
            "notes": str(body.get("notes") or "")[:400],
            "created_at": datetime.fromtimestamp(clock(), UTC).isoformat().replace("+00:00", "Z"),
        }
        rows.append(entry)
        return entry

    @router.get("/artex/api/traffic")
    def artex_list_traffic(
        request: Request,
        host: str | None = None,
        q: str | None = None,
        method: str | None = None,
        status: int | None = None,
        page: int = 0,
        size: int = 20,
    ):
        artex_auth(request)
        rows = list(artex_traffic.values())
        if host:
            rows = [r for r in rows if host.lower() in r["host"].lower()]
        if method:
            rows = [r for r in rows if r["method"].upper() == method.upper()]
        if status:
            rows = [r for r in rows if r["status"] == status]
        if q:
            rows = [r for r in rows if q.lower() in str(r).lower()]
        exchanges = [
            {
                k: r[k]
                for k in (
                    "id",
                    "ts",
                    "host",
                    "method",
                    "url",
                    "status",
                    "content_type",
                    "resp_len",
                    "rewritten",
                )
            }
            for r in rows[page * size : (page + 1) * size]
        ]
        return {
            "enabled": True,
            "proxy": "127.0.0.1:8788",
            "count": len(artex_traffic),
            "total": len(rows),
            "page": page,
            "exchanges": exchanges,
        }

    @router.get("/artex/api/traffic/exchange")
    def artex_get_traffic_exchange(request: Request, id: str = ""):
        artex_auth(request)
        found = artex_traffic.get(id)
        if found is None:
            raise HTTPException(404, "exchange not found")
        return {
            "id": found["id"],
            "ts": found["ts"],
            "req": found["req"],
            "resp": found["resp"],
            "stream_count": 0,
            "stream_kind": "",
        }

    @router.get("/artex/api/tasks")
    def artex_list_tasks(request: Request):
        artex_auth(request)
        return {"tasks": list(artex_tasks.values()), "active": "12"}

    @router.post("/artex/api/tasks", status_code=201)
    async def artex_create_task(request: Request):
        artex_auth(request)
        body = await request.json()
        new_id = str(max((int(k) for k in artex_tasks), default=12) + 1)
        task = {
            "id": new_id,
            "exploration_id": int(new_id),
            "name": str(body.get("name") or "Scoped Assessment")[:120],
            "description": str(body.get("description") or "")[:500],
            "goal": str(body.get("goal") or "")[:500],
            "status": "running",
            "paused": False,
            "queued": False,
            "target_gate": bool(body.get("target_gate", True)),
            "timeout_seconds": int(body.get("timeout_seconds") or 1800),
            "created_at": datetime.fromtimestamp(clock(), UTC).isoformat().replace("+00:00", "Z"),
        }
        artex_tasks[new_id] = task
        return task

    @router.get("/artex/api/tasks/{task_id}/outcome")
    def artex_task_outcome(task_id: str, request: Request):
        artex_auth(request)
        task = artex_tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "task not found")
        return {
            "task_id": task_id,
            "status": task["status"],
            "findings_count": len(artex_findings),
            "assets_count": len(artex_assets),
            "summary": f"Assessment '{task['name']}' active with target_gate={task['target_gate']}.",
        }

    @router.post("/artex/api/tasks/{task_id}/control")
    async def artex_control_task(task_id: str, request: Request):
        artex_auth(request)
        task = artex_tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "task not found")
        body = await request.json()
        action = str(body.get("action") or "")
        if action not in ("pause", "resume", "resume_planning"):
            raise HTTPException(400, "invalid action")
        task["paused"] = action == "pause"
        task["status"] = "paused" if action == "pause" else "running"
        return {"id": task_id, "paused": task["paused"], "queued": False, "status": task["status"]}

    @router.get("/artex/api/intercept/pending")
    def artex_list_pending(request: Request):
        artex_auth(request)
        return {"pending": list(artex_pending.values())}

    @router.post("/artex/api/intercept/pending/{pending_id}/decide")
    async def artex_decide_pending(pending_id: str, request: Request):
        artex_auth(request)
        if pending_id not in artex_pending:
            raise HTTPException(404, "not found")
        body = await request.json()
        decision = str(body.get("decision") or "")
        if decision not in ("allowed", "denied"):
            raise HTTPException(400, "decision must be allowed or denied")
        artex_pending.pop(pending_id, None)
        return {"ok": True, "decision": decision}

    return router


def _page(title: str, text: str) -> HTMLResponse:
    safe = re.sub(r"[^\w .:-]", "", text)
    return HTMLResponse(
        f"<!doctype html><meta charset=utf-8><title>{title}</title>"
        f"<body style='font-family:sans-serif;padding:2rem'><h1>{title}</h1><p>{safe}</p>"
        "<p>Local demo environment: synthetic data only.</p></body>",
        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
    )
