"""Integration tables: connectors and credentials, GitHub installations, repositories, PRs,
webhook deliveries, photos and user authorizations. Teams and cards are referenced by id only."""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
)

from kubbiai.platform.shared.adapters.db import metadata

TEAM_CREDENTIAL = "team"

connectors = Table(
    "platform_connectors",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner", String(256), nullable=False, index=True),
    Column("team_id", Integer, index=True),
    Column("name", String(200), nullable=False),
    Column("base_url", String(500), nullable=False),
    Column("spec", Text, nullable=False),
    Column("docs", Text, nullable=False, default=""),
    Column("auth_scheme", String(8), nullable=False),
    Column("auth_header", String(64)),
    # Published to the whole organization (admin only); team connectors reach the team.
    Column("published", Boolean, nullable=False, default=False),
    Column("created_at", Float, nullable=False),
)
credentials = Table(
    "platform_credentials",
    metadata,
    Column("connector_id", Integer, ForeignKey("platform_connectors.id"), nullable=False),
    Column("scope", String(8), nullable=False),
    # Owner when scope is user; the fixed marker "team" otherwise.
    Column("subject", String(256), nullable=False),
    Column("secret", Text, nullable=False),
    Column("updated_at", Float, nullable=False),
    PrimaryKeyConstraint("connector_id", "scope", "subject"),
)
connector_calls = Table(
    "platform_connector_calls",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("connector_id", Integer, ForeignKey("platform_connectors.id"), nullable=False, index=True),
    Column("subject", String(256), nullable=False, index=True),
    Column("operation_id", String(96), nullable=False),
    Column("method", String(8), nullable=False),
    Column("path", String(1000), nullable=False),
    Column("request", JSON, nullable=False),
    Column("status", String(20), nullable=False),
    Column("http_status", Integer),
    Column("response", Text),
    Column("created_at", Float, nullable=False),
)
installations = Table(
    "platform_github_installations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("account", String(100), nullable=False),
    Column("account_type", String(20), nullable=False, default="Organization"),
    Column("status", String(12), nullable=False),
    Column("synced_at", Float),
    Column("sync_error", String(300)),
    Column("created_at", Float, nullable=False),
)
repos = Table(
    "platform_repos",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("github_id", Integer, index=True),
    Column("installation_id", Integer, index=True),
    Column("full_name", String(200), nullable=False, unique=True),
    Column("default_branch", String(200), nullable=False, default="main"),
    Column("private", Boolean, nullable=False, default=True),
    Column("archived", Boolean, nullable=False, default=False),
    Column("html_url", String(500)),
    # False when the installation no longer grants the repository.
    Column("present", Boolean, nullable=False, default=True),
    Column("synced_at", Float),
    # Commit and owning teams whose knowledge files were last read (skip unchanged repositories).
    Column("knowledge_ref", String(300)),
)
team_repos = Table(
    "platform_team_repos",
    metadata,
    Column("team_id", Integer, nullable=False),
    Column("repo_id", Integer, ForeignKey("platform_repos.id"), nullable=False),
    Column("permission", String(20)),
    # "github" (the team's repositories on GitHub, rewritten by each sync) or "manual" (linked in the
    # platform by the tech lead or an admin; the sync keeps them). NULL rows predate the column: github.
    Column("source", String(8)),
    PrimaryKeyConstraint("team_id", "repo_id"),
)
# The GitHub App the platform created through GitHub's manifest flow (one per platform). A server
# configuration (Helm/environment) takes precedence; the key and secrets are Fernet-encrypted.
github_app = Table(
    "platform_github_app",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("app_id", Integer, nullable=False),
    Column("slug", String(100), nullable=False),
    Column("name", String(100), nullable=False),
    Column("owner", String(100), nullable=False),
    Column("owner_type", String(20), nullable=False),
    Column("html_url", String(300)),
    Column("public", Boolean, nullable=False, default=False),
    Column("private_key", Text, nullable=False),
    Column("webhook_secret", Text, nullable=False),
    Column("client_id", String(100), nullable=False),
    Column("client_secret", Text, nullable=False),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
)
pull_requests = Table(
    "platform_pull_requests",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("repo", String(200), nullable=False),
    Column("number", Integer, nullable=False),
    Column("url", String(500)),
    Column("state", String(10), nullable=False),
    Column("draft", Boolean, nullable=False, default=False),
    Column("merged", Boolean, nullable=False, default=False),
    Column("head_ref", String(255)),
    Column("head_sha", String(64), index=True),
    Column("base_ref", String(255)),
    Column("updated_at", Float, nullable=False),
    # docs/task-workspaces.md §8: the AI's `kubbi/` head branch was deleted after the PR closed.
    Column("branch_deleted", Boolean),
    UniqueConstraint("repo", "number"),
)
deliveries = Table(
    "platform_github_deliveries",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("event", String(40), nullable=False),
    # Kept only until processed: the queue survives a restart.
    Column("payload", Text, nullable=False),
    Column("status", String(12), nullable=False, index=True),
    Column("error", String(300)),
    Column("received_at", Float, nullable=False, index=True),
    Column("processed_at", Float),
)
avatars = Table(
    "platform_avatars",
    metadata,
    # GitHub user id; served at /kubbi/platform/api/avatars/<id> from the gateway's own origin.
    Column("github_id", Integer, primary_key=True, autoincrement=False),
    Column("content", LargeBinary, nullable=False),
    Column("content_type", String(20), nullable=False),
    Column("etag", String(64), nullable=False),
    Column("source_url", String(500), nullable=False),
    Column("source_etag", String(200)),
    Column("fetched_at", Float, nullable=False),
    Column("checked_at", Float, nullable=False),
)
github_accounts = Table(
    "platform_github_accounts",
    metadata,
    # The person's GitHub user authorization; identity keeps the login and id.
    Column("subject", String(256), primary_key=True),
    Column("github_id", Integer, nullable=False, unique=True),
    # Fernet ciphertexts of the GitHub user token and its refresh token.
    Column("token", Text, nullable=False),
    Column("refresh", Text),
    Column("expires_at", Float),
    Column("linked_at", Float, nullable=False),
)

# Model providers (ADR 0006) ----------------------------------------------------------------------

model_providers = Table(
    "platform_model_providers",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    # personal | team | organization
    Column("scope", String(12), nullable=False),
    Column("team_id", Integer, index=True),
    Column("owner", String(256), nullable=False),
    Column("name", String(80), nullable=False),
    Column("kind", String(20), nullable=False),
    Column("base_url", String(300), nullable=False),
    # Fernet-encrypted key; a `config` provider reads its key file at each use instead.
    Column("credential", Text),
    Column("credential_file", String(500)),
    Column("headers_extra", JSON, nullable=False),
    Column("status", String(10), nullable=False),
    # config (the server's), manual, demo
    Column("source", String(8), nullable=False),
    Column("catalog_fetched_at", Float),
    Column("catalog_error", String(120)),
    Column("version", Integer, nullable=False),
    Column("created_at", Float, nullable=False),
    # Keyless providers (docs/model-credentials.md): the organization's connection and this
    # provider's target in it (an Anthropic workspace, an OpenAI service account).
    Column("connection_id", Integer, index=True),
    Column("target", JSON),
    # When the static key was last set, for the policy's rotation reminder.
    Column("credential_set_at", Float),
)
# How KubbiAI proves who it is to a model vendor without a stored key: workload identity federation.
# Only identifiers live here; the short-lived tokens stay in the gateway's memory.
model_connections = Table(
    "platform_model_connections",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(80), nullable=False),
    # anthropic_wif | openai_wif
    Column("kind", String(20), nullable=False),
    Column("config", JSON, nullable=False),
    Column("audience", String(300), nullable=False),
    Column("token_url", String(300), nullable=False),
    Column("base_url", String(300), nullable=False),
    # Key ids of the cluster key set the admin registered at the vendor (to notice a rotation).
    Column("kids", JSON),
    Column("status", String(10), nullable=False),
    Column("last_ok_at", Float),
    Column("last_error", String(120)),
    Column("version", Integer, nullable=False),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
)
# OpenRouter's OAuth PKCE flow in progress: the verifier (encrypted) until the callback, ten minutes.
model_oauth_states = Table(
    "platform_model_oauth_states",
    metadata,
    Column("state_hash", String(64), primary_key=True),
    Column("subject", String(256), nullable=False),
    Column("verifier", Text, nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
)
model_catalog = Table(
    "platform_model_catalog",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("provider_id", Integer, nullable=False, index=True),
    Column("model", String(160), nullable=False),
    Column("name", String(160), nullable=False),
    Column("context_window", Integer),
    Column("max_output", Integer),
    Column("input_price", Float),
    Column("output_price", Float),
    Column("capabilities", JSON, nullable=False),
    Column("hidden", Boolean, nullable=False),
    Column("is_default", Boolean, nullable=False),
    # Fields a curator set by hand: a refresh keeps them.
    Column("curated", JSON, nullable=False),
    Column("fetched_at", Float, nullable=False),
    UniqueConstraint("provider_id", "model"),
)
model_defaults = Table(
    "platform_model_defaults",
    metadata,
    # org | team:<id> | user:<subject> (a person's preference)
    Column("scope_key", String(300), primary_key=True),
    Column("provider_id", Integer, nullable=False),
    Column("model", String(160), nullable=False),
    Column("updated_at", Float, nullable=False),
)
model_policy = Table(
    "platform_model_policy",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("areas", JSON, nullable=False),
    Column("allowed_domains", JSON, nullable=False),
    Column("auth_kinds", JSON),
    Column("key_max_age_days", Integer),
    Column("version", Integer, nullable=False),
    Column("updated_by", String(256), nullable=False),
    Column("updated_at", Float, nullable=False),
)
model_tickets = Table(
    "platform_model_tickets",
    metadata,
    # sha256 of the opaque ticket: the ticket itself is never stored.
    Column("hash", String(64), primary_key=True),
    Column("subject", String(256), nullable=False),
    Column("run_ref", String(120), nullable=False),
    Column("area", String(12), nullable=False),
    Column("team_id", Integer),
    Column("provider_id", Integer, nullable=False),
    Column("model", String(160), nullable=False),
    Column("protocol", String(10), nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
    Column("created_at", Float, nullable=False),
)
model_usage = Table(
    "platform_model_usage",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_ref", String(120), nullable=False, index=True),
    Column("subject", String(256), nullable=False, index=True),
    Column("team_id", Integer, index=True),
    Column("area", String(12), nullable=False),
    Column("provider_id", Integer, nullable=False),
    Column("model", String(160), nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("status", Integer, nullable=False),
    Column("created_at", Float, nullable=False, index=True),
)
model_budgets = Table(
    "platform_model_budgets",
    metadata,
    Column("scope_key", String(300), primary_key=True),
    Column("monthly_usd", Float, nullable=False),
)

# ADR 0009: sources whose alerts open items (Elastic Security, CrowdStrike Falcon), each read by its
# declarative manifest. The secret fields are Fernet-encrypted and never listed.
alert_sources = Table(
    "platform_alert_sources",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(24), nullable=False),
    Column("name", String(120), nullable=False),
    Column("base_url", String(500), nullable=False),
    Column("team_id", Integer, nullable=False, index=True),
    Column("item_type", String(40), nullable=False),
    # `min_severity`; the manifest's non-secret configuration; the secret fields, encrypted as JSON.
    Column("settings", JSON, nullable=False),
    Column("config", JSON),
    Column("secret", Text),
    Column("enabled", Boolean, nullable=False),
    # One cursor per stream of the manifest (epoch seconds of the last record read).
    Column("cursors", JSON),
    Column("next_poll_at", Float, nullable=False, index=True),
    Column("last_poll_at", Float),
    Column("last_error", String(80)),
    Column("last_count", Integer, nullable=False, default=0),
    Column("total_count", Integer, nullable=False, default=0),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("version", Integer, nullable=False, default=1),
    # Removing a source archives it: its id is never reused, so the items it opened stay tied to it.
    Column("archived_at", Float),
)


# ADR 0010 — the tool gateway: every call to a tool waits its turn here.
# One row per call: who asked (team, person, lane), where it goes (the tool host) and how it went.
tool_calls = Table(
    "platform_tool_calls",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(24), nullable=False),
    # `kind:host:port` of the tool: limits are per tool instance (each Elasticsearch has its own).
    Column("host", String(320), nullable=False),
    Column("action", String(60), nullable=False),
    Column("lane", String(12), nullable=False),
    Column("team_id", Integer),
    Column("subject", String(256), nullable=False),
    # waiting → running → done | failed; or rejected (queue wait over), cancelled, lost (holder died).
    Column("status", String(12), nullable=False),
    Column("reason", String(80)),
    # ok | drop (the tool pushed back) | ignore (the caller's own mistake): what the ceiling learns.
    Column("outcome", String(8)),
    Column("retry_after", Float),
    Column("created_at", Float, nullable=False),
    Column("deadline", Float, nullable=False),
    # How long the holder may keep the slot (the call's timeout): past it, the slot is freed.
    Column("hold_seconds", Float, nullable=False),
    Column("granted_at", Float),
    Column("lease_until", Float),
    Column("inflight", Integer),
    Column("finished_at", Float),
    Column("rtt", Float),
    # Observation mode: the call ran at once but the limits would have held it.
    Column("shadow", Boolean, nullable=False, default=False),
    # The dispatcher already fed this finished call to the host's ceiling.
    Column("sampled", Boolean, nullable=False, default=False),
    Column("detail", JSON),
    # A change to the tool: waits for approval (status pending_approval) and a device write slot.
    Column("is_write", Boolean, nullable=False, default=False),
    # What to run once approved, or what an edge executor runs: the action and its checked params.
    Column("request", JSON),
    Column("approved_by", String(256)),
    # Edge executor (ADR 0010): the zone that runs the call, who took it, and its answer.
    Column("zone", String(40)),
    Column("claimed_by", String(80)),
    Column("response", JSON),
    Index("ix_platform_tool_calls_status_host", "status", "host"),
    Index("ix_platform_tool_calls_kind_finished", "kind", "finished_at"),
)

# The admin's values per connector, always inside the manifest's ranges.
tool_limits = Table(
    "platform_tool_limits",
    metadata,
    Column("kind", String(24), primary_key=True),
    Column("preset", String(16), nullable=False),
    Column("values", JSON, nullable=False),
    Column("shadow", Boolean, nullable=False, default=False),
    Column("version", Integer, nullable=False),
    Column("updated_by", String(256)),
    Column("updated_at", Float),
)

# Each tool host's moving ceiling, kept so a failover (or the admin screen) starts where it was.
tool_hosts = Table(
    "platform_tool_hosts",
    metadata,
    Column("host", String(320), primary_key=True),
    Column("kind", String(24), nullable=False),
    Column("current_limit", Float, nullable=False),
    Column("long_rtt", Float),
    Column("paused_until", Float),
    Column("updated_at", Float, nullable=False),
)

# One dispatcher at a time decides whose turn it is (Hatchet's single-owner scheduler).
tool_dispatch = Table(
    "platform_tool_dispatch",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("owner", String(64)),
    Column("until", Float),
)

# Answers about a closed time window, reused instead of asking the tool again (ADR 0010).
tool_cache = Table(
    "platform_tool_cache",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("kind", String(24), nullable=False),
    Column("source_id", Integer, nullable=False),
    Column("result", JSON, nullable=False),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
)

# ADR 0011 — the KubbiAI edges (datacenters): each one has its own tools (an Elasticsearch, firewalls)
# and, unless the platform reaches it directly (`central`), an executor inside its network.
edges = Table(
    "platform_edges",
    metadata,
    Column("key", String(40), primary_key=True),
    Column("name", String(60), nullable=False),
    Column("description", String(300)),
    # The platform runs here (ZONE7): its tools are called directly, with no executor.
    Column("central", Boolean, nullable=False, default=False),
    Column("enabled", Boolean, nullable=False, default=True),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
    # The executor token of this edge: only its SHA-256 is kept (the admin sees the token once).
    Column("token_hash", String(64)),
    Column("token_created_at", Float),
    Column("token_created_by", String(256)),
)

# Which executors asked for work lately, per edge: what the screen shows as online.
edge_executors = Table(
    "platform_edge_executors",
    metadata,
    Column("edge", String(40), nullable=False),
    Column("name", String(80), nullable=False),
    Column("last_seen", Float, nullable=False),
    PrimaryKeyConstraint("edge", "name"),
)

# Google Meet / Drive meeting ingestion, lightweight FFmpeg keyframes & BYO transcription fallback.

google_accounts = Table(
    "platform_google_accounts",
    metadata,
    Column("subject", String(256), primary_key=True),
    Column("email", String(254), nullable=False),
    Column("display_name", String(120), nullable=False),
    # Fernet-encrypted OAuth access and refresh tokens (least-privilege drive.meet.readonly).
    Column("access_token", Text, nullable=False),
    Column("refresh_token", Text),
    Column("expires_at", Float),
    Column("scopes", String(500), nullable=False),
    Column("connected_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
)

meeting_settings = Table(
    "platform_meeting_settings",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("transcription_enabled", Boolean, nullable=False, default=False),
    Column("transcription_base_url", String(300), nullable=False, default=""),
    Column("transcription_model", String(160), nullable=False, default=""),
    Column("transcription_language", String(16), nullable=False, default=""),
    # Fernet-encrypted optional BYO transcription provider API key.
    Column("transcription_api_key", Text),
    Column("video_mode", String(24), nullable=False, default="ffmpeg_keyframes"),
    Column("max_keyframes", Integer, nullable=False, default=20),
    Column("max_concurrency", Integer, nullable=False, default=2),
    Column("updated_by", String(256)),
    Column("updated_at", Float, nullable=False),
)

meetings = Table(
    "platform_meetings",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner", String(256), nullable=False, index=True),
    # personal | team
    Column("scope", String(12), nullable=False, default="personal"),
    Column("team_id", Integer, index=True),
    Column("title", String(240), nullable=False),
    # queued | processing | ready | partial | failed
    Column("status", String(16), nullable=False, default="queued", index=True),
    # google_native | byo_transcription | manual | none
    Column("transcript_source", String(24), nullable=False, default="none"),
    Column("drive_video_file_id", String(200)),
    Column("drive_transcript_file_id", String(200)),
    Column("meet_conference_record", String(200)),
    # Optional object-storage key for uploaded/demo recordings used by on-demand frame inspection.
    Column("video_object_key", String(300)),
    Column("duration_seconds", Float),
    Column("participants", JSON, nullable=False),
    Column("transcript_text", Text, nullable=False, default=""),
    Column("segments", JSON, nullable=False),
    Column("knowledge_resource_id", Integer, index=True),
    Column("warning", String(400)),
    Column("error", String(400)),
    Column("started_at", Float),
    Column("created_at", Float, nullable=False, index=True),
    Column("updated_at", Float, nullable=False),
)

meeting_frames = Table(
    "platform_meeting_frames",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column(
        "meeting_id",
        Integer,
        ForeignKey("platform_meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("timestamp_sec", Float, nullable=False),
    Column("object_key", String(300), nullable=False),
    Column("media_type", String(40), nullable=False),
    Column("width", Integer, nullable=False, default=0),
    Column("height", Integer, nullable=False, default=0),
    Column("size_bytes", Integer, nullable=False, default=0),
    # keyframe | on_demand
    Column("source", String(16), nullable=False, default="keyframe"),
    Column("caption", String(400)),
    Column("created_at", Float, nullable=False),
)
