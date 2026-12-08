"""Tables of operations: saved dashboards (ADR 0012), their versions, shares, snapshots and cache.

Only definitions are kept in the clear. Query results never are: the short cache and the evidence
snapshots hold Fernet ciphertexts (the platform's key) and expire on their own.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    Integer,
    LargeBinary,
    String,
    Table,
    Text,
    UniqueConstraint,
)

from kubbiai.platform.shared.adapters.db import metadata

dashboards = Table(
    "platform_dashboards",
    metadata,
    Column("id", String(32), primary_key=True),
    # The team that owns it: it does not break or vanish when its author leaves.
    Column("team_id", Integer, index=True),
    Column("title", String(120), nullable=False),
    Column("description", String(500)),
    Column("spec", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Column("refresh", String(10), nullable=False, default="manual"),
    Column("org_view", Boolean, nullable=False, default=False),
    # Where it was made: {"kind": "item" | "chat" | "investigacao", "ref", "title"}.
    Column("origin", JSON),
    Column("created_by", String(256), nullable=False, index=True),
    Column("created_at", Float, nullable=False),
    Column("updated_by", String(256), nullable=False),
    Column("updated_at", Float, nullable=False),
    # Temporary (made in a chat, not saved yet) until this moment; NULL once saved.
    Column("expires_at", Float, index=True),
    Column("deleted_at", Float),
)

dashboard_versions = Table(
    "platform_dashboard_versions",
    metadata,
    Column("dashboard_id", String(32), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("title", String(120), nullable=False),
    Column("spec", JSON, nullable=False),
    Column("author", String(256), nullable=False),
    # Changed by the AI at someone's request (the author is that person).
    Column("via_agent", Boolean, nullable=False, default=False),
    Column("note", String(300)),
    Column("created_at", Float, nullable=False),
)

dashboard_shares = Table(
    "platform_dashboard_shares",
    metadata,
    Column("dashboard_id", String(32), primary_key=True),
    Column("kind", String(10), primary_key=True),  # "pessoa" | "time"
    Column("ref", String(256), primary_key=True),  # subject or team id
    Column("role", String(10), nullable=False),  # "ver" | "editar"
)

dashboard_snapshots = Table(
    "platform_dashboard_snapshots",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("dashboard_id", String(32), nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("title", String(120), nullable=False),
    Column("note", String(300)),
    Column("filters", JSON, nullable=False),
    # The connections whose data it holds, per connector: who may open it must reach them all.
    Column("sources", JSON, nullable=False),
    Column("payload", Text, nullable=False),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
)

dashboard_cache = Table(
    "platform_dashboard_cache",
    metadata,
    # sha256 of dashboard, version, query, filters and the asker's permission scope.
    Column("key", String(64), primary_key=True),
    Column("dashboard_id", String(32), nullable=False, index=True),
    Column("payload", Text, nullable=False),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
)


# The Chat (ADR 0015): each conversation belongs to the person who started it.
chat_sessions = Table(
    "platform_chat_sessions",
    metadata,
    Column("id", String(40), primary_key=True),
    Column("subject", String(256), nullable=False, index=True),
    Column("title", String(120), nullable=False),
    Column("status", String(10), nullable=False, default="idle"),
    # The model of the last turn: {"provider_id", "provider_name", "model"}.
    Column("model", JSON),
    Column("turn_started_at", Float),
    # ADR 0016: where the AI's code runs for this conversation (auto | cluster | local).
    Column("code_placement", String(10)),
    # docs/memory.md: the last message the AI already learned from (memory proposals).
    Column("learned_through", Integer),
    # "Interromper" asked for the running turn (seen by whichever replica runs it).
    Column("cancel", Boolean, nullable=False, default=False),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False, index=True),
)

chat_messages = Table(
    "platform_chat_messages",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("session_id", String(40), nullable=False, index=True),
    Column("role", String(10), nullable=False),  # user | assistant | note
    Column("text", Text, nullable=False),
    # The screen's id for a prompt: the same prompt sent twice is taken once.
    Column("request_id", String(64)),
    Column("created_at", Float, nullable=False),
)

chat_steps = Table(
    "platform_chat_steps",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("session_id", String(40), nullable=False, index=True),
    Column("call_id", String(64), nullable=False),
    Column("name", String(64), nullable=False),
    Column("tool", String(200), nullable=False),
    Column("args", JSON),
    Column("status", String(10), nullable=False),  # running | ok | error | pending
    Column("output", Text),
    # ADR 0016: files the step's code produced ([{id, name, size, media_type}]).
    Column("files", JSON),
    # A change the step asked for (the gateway's call waiting for approval): shown in this conversation.
    Column("approval_id", Integer),
    # The whole result the model received (ADR 0016: the code may read it as ./dados/<call_id>.json).
    Column("data", Text),
    Column("duration_ms", Integer),
    # How many messages came before it: the screen places it after them.
    Column("anchor", Integer, nullable=False),
    Column("started_at", Float, nullable=False),
)


# ADR 0016: the runners that run the AI's code and the jobs they pull.
code_runners = Table(
    "platform_code_runners",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(10), nullable=False),  # cluster | pessoal
    # The person whose computer it is (pessoal); NULL for the cluster's pool.
    Column("subject", String(256), index=True),
    Column("name", String(80), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("isolation", String(10)),
    Column("runtime", String(80)),
    Column("version", String(40)),
    Column("slots", Integer, nullable=False, default=1),
    # The processes that share this token (the pool's pods): {instance: [last_seen, slots]}.
    Column("instances", JSON),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("last_seen", Float),
    Column("revoked_at", Float),
    # Last claim for task workspaces (docs/task-workspaces.md): the pool serves them now.
    Column("workspaces_seen", Float),
)

code_jobs = Table(
    "platform_code_jobs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("subject", String(256), nullable=False, index=True),
    Column("session_id", String(40), index=True),
    Column("language", String(10), nullable=False),
    Column("code", Text, nullable=False),
    # [{"name", "content"}]: earlier results of the conversation, read in ./dados.
    Column("inputs", JSON),
    Column("timeout_seconds", Integer, nullable=False),
    Column("placement", String(10), nullable=False),
    # queued | running | done | failed | expired
    Column("status", String(10), nullable=False, index=True),
    Column("runner_id", Integer),
    Column("runner_kind", String(10)),
    Column("runner_instance", String(80)),
    Column("claimed_at", Float),
    Column("lease_until", Float),
    Column("result", JSON),
    Column("created_at", Float, nullable=False),
    Column("finished_at", Float),
)

code_settings = Table(
    "platform_code_settings",
    metadata,
    Column("key", String(40), primary_key=True),
    Column("value", JSON, nullable=False),
    Column("updated_by", String(256)),
    Column("updated_at", Float),
)

# What the code left in ./saida (charts, CSV): kept FILE_DAYS, shown only to the job's person.
code_files = Table(
    "platform_code_files",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("job_id", Integer, nullable=False, index=True),
    Column("subject", String(256), nullable=False, index=True),
    Column("name", String(80), nullable=False),
    Column("media_type", String(80), nullable=False),
    Column("size", Integer, nullable=False),
    Column("content", LargeBinary, nullable=False),
    Column("created_at", Float, nullable=False, index=True),
)


# Task workspaces' network allowlist (docs/task-workspaces.md §6.1) ---------------------------

# The organization's frame (one row): registries preset, agent-phase mode, team rules, deny list.
egress_policy = Table(
    "platform_egress_policy",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("policy", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Column("updated_by", String(256), nullable=False),
    Column("updated_at", Float, nullable=False),
)
# Rules per layer: organization, team, or one repository of a team.
egress_rules = Table(
    "platform_egress_rules",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("scope", String(12), nullable=False),
    Column("team_id", Integer, index=True),
    Column("repo", String(201), index=True),
    Column("host", String(253), nullable=False),
    Column("subdomains", Boolean, nullable=False),
    Column("path_prefix", String(301)),
    # read (GET/HEAD/OPTIONS) | all
    Column("methods", String(4), nullable=False),
    # prepare | agent | both
    Column("phase", String(8), nullable=False),
    Column("reason", String(300), nullable=False),
    Column("expires_at", Float, index=True),
    Column("request_id", Integer),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
)
# Access requests from blocked connections, waiting for whoever can grant the scope.
egress_requests = Table(
    "platform_egress_requests",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("requested_by", String(256), nullable=False, index=True),
    Column("scope", String(12), nullable=False),
    Column("team_id", Integer, index=True),
    Column("repo", String(201)),
    Column("host", String(253), nullable=False),
    Column("subdomains", Boolean, nullable=False),
    Column("path_prefix", String(301)),
    Column("methods", String(4), nullable=False),
    Column("phase", String(8), nullable=False),
    Column("duration", String(10), nullable=False),
    Column("days", Integer),
    Column("reason", String(300), nullable=False),
    # pending | approved | denied | cancelled
    Column("status", String(10), nullable=False, index=True),
    Column("decided_by", String(256)),
    Column("decided_at", Float),
    Column("note", String(300)),
    Column("rule_id", Integer),
    Column("created_at", Float, nullable=False),
)
# Connections the egress proxy refused, aggregated per repository, host, phase and method.
egress_blocked = Table(
    "platform_egress_blocked",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, index=True),
    Column("repo", String(201), nullable=False),
    Column("host", String(253), nullable=False),
    Column("port", Integer, nullable=False),
    Column("method", String(10), nullable=False),
    Column("path", String(301)),
    Column("phase", String(8), nullable=False),
    Column("step", String(200)),
    Column("count", Integer, nullable=False),
    Column("first_seen", Float, nullable=False),
    Column("last_seen", Float, nullable=False, index=True),
    UniqueConstraint("repo", "host", "phase", "method", name="uq_egress_blocked"),
)


# Task workspaces (docs/task-workspaces.md §3, §8): one per agent turn, and the tool calls the
# cluster runner relays to its pod. Tokens are never stored: the proxy secret only as its hash.
workspaces = Table(
    "platform_workspaces",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    # plan | code
    Column("kind", String(8), nullable=False),
    Column("card_id", Integer, index=True),
    Column("team_id", Integer, index=True),
    Column("repo", String(201), nullable=False),
    Column("ref", String(255), nullable=False),
    Column("env", JSON, nullable=False),
    Column("image", String(300)),
    # requested | preparing | ready | closing | closed | failed
    Column("state", String(10), nullable=False, index=True),
    Column("error", String(200)),
    Column("requested_by", String(256), nullable=False),
    Column("runner_id", Integer, index=True),
    Column("instance", String(80)),
    Column("pod", String(120)),
    Column("proxy_secret_hash", String(64)),
    Column("head_sha", String(40)),
    Column("deadline_at", Float, nullable=False),
    Column("last_activity_at", Float),
    Column("created_at", Float, nullable=False),
    Column("ready_at", Float),
    Column("closed_at", Float),
)
workspace_calls = Table(
    "platform_workspace_calls",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("workspace_id", Integer, nullable=False, index=True),
    Column("tool", String(10), nullable=False),
    Column("args", JSON, nullable=False),
    # queued | running | done | failed
    Column("status", String(8), nullable=False, index=True),
    Column("result", JSON),
    Column("created_at", Float, nullable=False),
    Column("lease_until", Float),
    Column("finished_at", Float),
)


# Security Surface & Dual-Graph Engine (Asset Graph + Investigation Graph + Evidence Store) --------
asset_scopes = Table(
    "platform_asset_scopes",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("edge", String(40)),
    # domain | cidr | host | url_prefix
    Column("kind", String(16), nullable=False),
    Column("pattern", String(300), nullable=False),
    # allow | deny
    Column("effect", String(8), nullable=False),
    Column("notes", String(300)),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
    UniqueConstraint("team_id", "kind", "pattern", "effect", name="uq_asset_scope"),
)

security_assets = Table(
    "platform_security_assets",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("edge", String(40)),
    # root_domain | subdomain | host | ip | port | url | service | repo
    Column("type", String(16), nullable=False, index=True),
    Column("value", String(500), nullable=False),
    Column("fingerprint", String(64), nullable=False, unique=True),
    Column("source", String(40), nullable=False),
    Column("attrs", JSON, nullable=False),
    Column("risk_score", Integer, nullable=False, default=0),
    Column("first_seen_at", Float, nullable=False),
    Column("last_seen_at", Float, nullable=False, index=True),
)

security_asset_edges = Table(
    "platform_security_asset_edges",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("src_asset_id", Integer, nullable=False, index=True),
    Column("dst_asset_id", Integer, nullable=False, index=True),
    # resolves | exposes | contains | serves | related
    Column("kind", String(16), nullable=False),
    Column("attrs", JSON, nullable=False),
    Column("created_at", Float, nullable=False),
    UniqueConstraint("src_asset_id", "dst_asset_id", "kind", name="uq_security_asset_edge"),
)

evidence_receipts = Table(
    "platform_evidence_receipts",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("asset_id", Integer, index=True),
    Column("investigation_id", Integer, index=True),
    Column("finding_id", Integer, index=True),
    # http_exchange | dns_tls_snapshot | siem_query | edr_telemetry | waf_rule | code_diff | note
    Column("kind", String(24), nullable=False),
    Column("title", String(200), nullable=False),
    Column("summary", String(500)),
    Column("payload", JSON, nullable=False),
    Column("content_sha256", String(64), nullable=False),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False, index=True),
)

security_findings = Table(
    "platform_security_findings",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("asset_id", Integer, index=True),
    Column("investigation_id", Integer, index=True),
    Column("work_item_key", String(32), index=True),
    Column("external_source", String(40)),
    Column("external_id", String(200)),
    Column("title", String(240), nullable=False),
    Column("vuln_class", String(120)),
    # critical | high | medium | low | info
    Column("severity", String(16), nullable=False, index=True),
    # open | confirmed | in_progress | mitigated | verified_fixed | false_positive | risk_accepted
    Column("status", String(20), nullable=False, index=True),
    # 0=unverified, 1=passive, 2=correlated, 3=receipt-backed
    Column("poe_level", Integer, nullable=False, default=1),
    Column("summary", Text, nullable=False),
    Column("counterevidence", Text),
    Column("remediation_md", Text),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False, index=True),
    Column("updated_at", Float, nullable=False),
)

finding_verifications = Table(
    "platform_finding_verifications",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("finding_id", Integer, nullable=False, index=True),
    Column("requested_by", String(256), nullable=False),
    Column("by_agent", Boolean, nullable=False, default=False),
    # pending_approval | running | verified_fixed | still_exposed | rejected
    Column("status", String(20), nullable=False, index=True),
    Column("approved_by", String(256)),
    Column("notes", String(500)),
    Column("evidence_id", Integer),
    Column("artex_call_id", Integer),
    Column("created_at", Float, nullable=False),
    Column("decided_at", Float),
)

investigations = Table(
    "platform_investigations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("work_item_key", String(32), index=True),
    # soc_incident | host_triage | appsec_review | redteam_assessment
    Column("kind", String(24), nullable=False),
    Column("title", String(200), nullable=False),
    Column("goal", Text, nullable=False),
    # open | in_progress | waiting_operator | verified | closed
    Column("status", String(20), nullable=False, index=True),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False, index=True),
)

investigation_nodes = Table(
    "platform_investigation_nodes",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("investigation_id", Integer, nullable=False, index=True),
    # goal | hypothesis | check | fact | finding | counterevidence | side_question | mitigation
    Column("kind", String(20), nullable=False),
    # pending | running | confirmed | refuted | blocked | done
    Column("status", String(16), nullable=False),
    Column("title", String(200), nullable=False),
    Column("detail", Text),
    Column("asset_id", Integer),
    Column("evidence_id", Integer),
    Column("answer", Text),
    Column("answered_by", String(256)),
    Column("answered_at", Float),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
)

investigation_edges = Table(
    "platform_investigation_edges",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("investigation_id", Integer, nullable=False, index=True),
    Column("src_node_id", Integer, nullable=False, index=True),
    Column("dst_node_id", Integer, nullable=False, index=True),
    Column("kind", String(20), nullable=False),
    Column("created_at", Float, nullable=False),
    UniqueConstraint("src_node_id", "dst_node_id", "kind", name="uq_investigation_edge"),
)
