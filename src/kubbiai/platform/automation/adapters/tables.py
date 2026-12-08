"""Automation tables: agents, runs and heartbeats. Teams and cards are referenced by id only."""

from __future__ import annotations

from sqlalchemy import JSON, Boolean, Column, Float, ForeignKey, Integer, String, Table, Text

from kubbiai.platform.shared.adapters.db import metadata

agents = Table(
    "platform_agents",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("name", String(200), nullable=False),
    Column("purpose", Text, nullable=False, default=""),
    Column("stage", String(16)),
    Column("instructions", Text, nullable=False, default=""),
    Column("model", String(120)),
    # The provider of `model` (ADR 0006); NULL = the first provider offering it.
    Column("provider_id", Integer),
    Column("connector_ids", JSON, nullable=False),
    Column("monthly_budget_cents", Integer, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
)
runs = Table(
    "platform_runs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("agent_id", Integer, ForeignKey("platform_agents.id"), index=True),
    Column("card_id", Integer, index=True),
    Column("heartbeat_id", Integer, ForeignKey("platform_heartbeats.id"), index=True),
    Column("kind", String(16), nullable=False),
    Column("status", String(16), nullable=False, index=True),
    Column("input", Text, nullable=False, default=""),
    Column("output", Text, nullable=False, default=""),
    Column("tokens_in", Integer, nullable=False, default=0),
    Column("tokens_out", Integer, nullable=False, default=0),
    Column("cost_cents", Float, nullable=False, default=0),
    Column("error", String(300)),
    # Who asked for it: the card actor, the heartbeat creator or the person of a manual run.
    Column("requested_by", String(256), nullable=False),
    Column("started_at", Float, nullable=False),
    Column("finished_at", Float),
    # The model resolved at the start (ADR 0006): provider, model and catalog version.
    Column("provider_id", Integer),
    Column("model", String(160)),
    Column("catalog_version", String(40)),
    # ADR 0008 — an item conversation turn: the note to the people (`output` holds the document),
    # the item stage the turn answered in, and a stop asked for by a person ("stop" | "redirect").
    Column("note", Text),
    Column("card_stage", String(16)),
    Column("cancel", String(16)),
    # The turn's steps as they ended ({name, label, status, detail, duration_ms}).
    Column("steps", JSON),
    # The process running it is alive (written every minute): the stale-run sweep fails only runs
    # whose process went silent, not long ones.
    Column("alive_at", Float),
)
heartbeats = Table(
    "platform_heartbeats",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("agent_id", Integer, ForeignKey("platform_agents.id"), nullable=False, index=True),
    Column("name", String(200), nullable=False),
    Column("interval_minutes", Integer, nullable=False),
    Column("prompt", Text, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("last_run_at", Float),
    Column("last_status", String(8)),
    Column("next_run_at", Float, nullable=False, index=True),
    Column("created_by", String(256), nullable=False),
    # Model of this heartbeat's runs (ADR 0006); NULL = the agent's.
    Column("provider_id", Integer),
    Column("model", String(160)),
    # ADR 0017: the last notice sent to the creator (shown to the next run) and how long the same
    # open notice waits before it is repeated (NULL = the default).
    Column("repeat_minutes", Integer),
    Column("notified_status", String(8)),
    Column("notified_at", Float),
    Column("notified_text", Text),
)
