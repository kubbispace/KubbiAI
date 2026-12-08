"""Work tables. Teams are referenced by id only: they belong to the identity context.

`platform_cards` holds every item (the name stays to avoid a risky rename); the v3 columns are
nullable so an existing database gains them with `ALTER TABLE` and a backfill."""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

from kubbiai.platform.shared.adapters.db import metadata

# Filterable JSON: `jsonb` with GIN indexes on PostgreSQL, JSON text on SQLite.
Document = JSON().with_variant(JSONB(), "postgresql")

products = Table(
    "platform_products",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("key", String(16), nullable=False, unique=True),
    Column("name", String(200), nullable=False),
    Column("description", Text, nullable=False, default=""),
    # A product groups repositories and belongs to a team.
    Column("team_id", Integer, index=True),
    Column("jira_project", String(32)),
    Column("repos", JSON, nullable=False),
    Column("dev_workflow", String(200)),
    Column("verify_check", String(100), nullable=False, default="verify-dev"),
    Column("created_at", Float, nullable=False),
)
cards = Table(
    "platform_cards",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("key", String(32), nullable=False, unique=True),
    Column("title", String(200), nullable=False),
    Column("requirement", Text, nullable=False),
    Column("product_id", Integer, ForeignKey("platform_products.id"), index=True),
    Column("team_id", Integer, index=True),
    Column("repo", String(200), index=True),
    Column("requester", String(256), nullable=False, index=True),
    Column("stage", String(24), nullable=False, index=True),
    Column("status_detail", String(300), nullable=False, default=""),
    Column("pr_url", String(500)),
    Column("jira_key", String(32)),
    Column("release_approved", Boolean, nullable=False, default=False),
    Column("dev_deploy_sha", String(64)),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False, index=True),
    # v3: type, team status, pipeline membership (`stage` only means something when true).
    Column("type_key", String(40)),
    Column("status", String(40)),
    Column("pipeline", Boolean),
    Column("parent_id", Integer, index=True),
    Column("ancestor_ids", Document),
    Column("priority", Integer),
    Column("assignee", String(256), index=True),
    Column("estimate", Float),
    Column("start_date", String(10)),
    Column("due_date", String(10)),
    Column("flagged", Boolean),
    Column("flag_reason", String(300)),
    Column("progress", Integer),
    Column("labels", Document),
    Column("components", Document),
    Column("fields", Document),
    Column("rank", String(128)),
    Column("version", Integer),
    Column("resolved_at", Float),
    # Onda B: current sprint, and the intake state of an item that came through a form.
    Column("sprint_id", Integer, index=True),
    Column("intake", String(10)),
    # docs/task-workspaces.md: the plan version a person approved for the AI to code, and who.
    Column("plan_approved_version", Integer),
    Column("plan_approved_by", String(256)),
)
# Columns added to `platform_cards` by the v3 (for `ALTER TABLE` on existing databases).
CARD_V3_COLUMNS = {
    "type_key": "VARCHAR(40)",
    "status": "VARCHAR(40)",
    "pipeline": "BOOLEAN",
    "parent_id": "INTEGER",
    "ancestor_ids": "JSON",
    "priority": "INTEGER",
    "assignee": "VARCHAR(256)",
    "estimate": "FLOAT",
    "start_date": "VARCHAR(10)",
    "due_date": "VARCHAR(10)",
    "flagged": "BOOLEAN",
    "flag_reason": "VARCHAR(300)",
    "progress": "INTEGER",
    "labels": "JSON",
    "components": "JSON",
    "fields": "JSON",
    "rank": "VARCHAR(128)",
    "version": "INTEGER",
    "resolved_at": "FLOAT",
    "sprint_id": "INTEGER",
    "intake": "VARCHAR(10)",
    "plan_approved_version": "INTEGER",
    "plan_approved_by": "VARCHAR(256)",
}
artifacts = Table(
    "platform_artifacts",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, ForeignKey("platform_cards.id"), nullable=False, index=True),
    Column("kind", String(16), nullable=False),
    Column("version", Integer, nullable=False),
    Column("content", Text, nullable=False),
    Column("author", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
    # The conversation turn that wrote this version (ADR 0008); NULL for older versions.
    Column("run_id", Integer),
    UniqueConstraint("card_id", "kind", "version"),
)
# ADR 0008: what people tell the item's AI. "queued" waits for the turn in progress, "sent" was
# handed to a turn (whose input lists it), "cancelled" was withdrawn before any turn read it.
card_messages = Table(
    "platform_card_messages",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, ForeignKey("platform_cards.id"), nullable=False, index=True),
    Column("author", String(256), nullable=False),
    Column("body", Text, nullable=False),
    Column("status", String(12), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("sent_at", Float),
)
checks = Table(
    "platform_checks",
    metadata,
    Column("card_id", Integer, ForeignKey("platform_cards.id"), nullable=False),
    Column("name", String(100), nullable=False),
    Column("status", String(10), nullable=False),
    Column("url", String(500)),
    Column("summary", String(1000)),
    Column("source", String(8), nullable=False, default="manual"),
    Column("head_sha", String(64)),
    # GitHub checks: part of the gate (branch protection, or every check of the head SHA).
    Column("required", Boolean, nullable=False, default=True),
    Column("updated_at", Float, nullable=False),
    PrimaryKeyConstraint("card_id", "name"),
)

# v3 configuration -------------------------------------------------------------------------------

item_types = Table(
    "platform_item_types",
    metadata,
    Column("key", String(40), primary_key=True),
    Column("name", String(60), nullable=False),
    Column("icon", String(30), nullable=False),
    Column("color", String(16), nullable=False),
    Column("level", Integer, nullable=False),
    Column("pipeline", Boolean, nullable=False),
    Column("archived", Boolean, nullable=False),
    Column("position", Integer, nullable=False),
)
workflows = Table(
    "platform_workflows",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    # 0 = the organization's default flow; otherwise a team's own flow.
    Column("team_id", Integer, nullable=False, unique=True),
    Column("name", String(80), nullable=False),
    Column("statuses", JSON, nullable=False),
    Column("transitions", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Column("updated_by", String(256), nullable=False),
    Column("updated_at", Float, nullable=False),
)
field_definitions = Table(
    "platform_field_definitions",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    # 0 = organization; a team's or a product's own fields otherwise.
    Column("team_id", Integer, nullable=False),
    Column("product_id", Integer, nullable=False),
    Column("key", String(40), nullable=False),
    Column("label", String(80), nullable=False),
    Column("kind", String(12), nullable=False),
    Column("options", JSON, nullable=False),
    Column("applies_to", JSON, nullable=False),
    Column("required_for", JSON, nullable=False),
    Column("position", Integer, nullable=False),
    Column("archived", Boolean, nullable=False),
    Column("created_at", Float, nullable=False),
    # People of the team may add an option from the item itself (Notion-style selects); archiving,
    # renaming and the rest of the definition stay with the admin or the team's tech lead.
    Column("open_options", Boolean, nullable=False, default=False),
    UniqueConstraint("team_id", "product_id", "key"),
)
team_settings = Table(
    "platform_work_team_settings",
    metadata,
    Column("team_id", Integer, primary_key=True, autoincrement=False),
    Column("key_prefix", String(10), nullable=False, unique=True),
)
# The item types a team's space uses (None row: every type); a preset name when it came from one.
space_types = Table(
    "platform_work_space_types",
    metadata,
    Column("team_id", Integer, primary_key=True, autoincrement=False),
    Column("types", JSON, nullable=False),
    Column("preset", String(40)),
    Column("updated_by", String(256), nullable=False),
    Column("updated_at", Float, nullable=False),
)
key_sequences = Table(
    "platform_key_sequences",
    metadata,
    Column("prefix", String(16), primary_key=True),
    Column("last", Integer, nullable=False),
)

# v3 collaboration and history -------------------------------------------------------------------

item_changes = Table(
    "platform_item_changes",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("batch_id", String(32), nullable=False),
    Column("actor", String(300), nullable=False),
    # ui, api, gate, github, agent, automation, bulk, migration
    Column("source", String(12), nullable=False),
    Column("field", String(60), nullable=False),
    Column("old", JSON),
    Column("new", JSON),
    Column("created_at", Float, nullable=False),
)
item_periods = Table(
    "platform_item_periods",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("dimension", String(12), nullable=False),
    Column("value", String(256)),
    Column("started_at", Float, nullable=False),
    # Open period: NULL. At most one open period per (card, dimension).
    Column("ended_at", Float),
)
comments = Table(
    "platform_comments",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("author", String(300), nullable=False),
    Column("body_md", Text, nullable=False),
    Column("mentions", JSON, nullable=False),
    Column("created_at", Float, nullable=False),
    Column("edited_at", Float),
    Column("deleted_at", Float),
)
watchers = Table(
    "platform_watchers",
    metadata,
    Column("card_id", Integer, nullable=False),
    Column("subject", String(300), nullable=False),
    # creator, assignee, mention, commenter, manual
    Column("reason", String(12), nullable=False),
    Column("created_at", Float, nullable=False),
    PrimaryKeyConstraint("card_id", "subject"),
)
item_links = Table(
    "platform_item_links",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("source_id", Integer, nullable=False, index=True),
    Column("target_id", Integer, nullable=False, index=True),
    Column("link_type", String(20), nullable=False),
    Column("created_by", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
    UniqueConstraint("source_id", "target_id", "link_type"),
)
attachments = Table(
    "platform_attachments",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("object_key", String(300), nullable=False),
    Column("filename", String(255), nullable=False),
    Column("media_type", String(120), nullable=False),
    Column("size", Integer, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("uploaded_by", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
)
views = Table(
    "platform_views",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner", String(300), nullable=False, index=True),
    Column("scope", String(8), nullable=False),
    Column("team_id", Integer, index=True),
    Column("name", String(80), nullable=False),
    Column("layout", String(8), nullable=False),
    Column("filter", JSON),
    Column("sort", JSON, nullable=False),
    Column("columns", JSON, nullable=False),
    Column("board", JSON),
    Column("version", Integer, nullable=False),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
)

# Onda B -----------------------------------------------------------------------------------------

sprints = Table(
    "platform_sprints",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("name", String(80), nullable=False),
    Column("goal", String(500), nullable=False),
    # planning → active → closed; one active sprint per team.
    Column("state", String(10), nullable=False),
    Column("start_date", String(10)),
    Column("end_date", String(10)),
    Column("capacity", Float),
    Column("committed", Float),
    Column("started_at", Float),
    Column("completed_at", Float),
    Column("snapshot", JSON),
    Column("version", Integer, nullable=False),
    Column("created_by", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
)
sprint_memberships = Table(
    "platform_sprint_memberships",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("sprint_id", Integer, nullable=False, index=True),
    Column("added_at", Float, nullable=False),
    Column("removed_at", Float),
    # done | carried | removed (NULL while open)
    Column("outcome", String(10)),
    Column("carried_to", Integer),
    Column("justification", Text),
)
intake_forms = Table(
    "platform_intake_forms",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("name", String(80), nullable=False),
    Column("description", String(1000), nullable=False),
    Column("type_key", String(40), nullable=False),
    Column("fields", JSON, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_by", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
)
intake_entries = Table(
    "platform_intake",
    metadata,
    Column("card_id", Integer, primary_key=True, autoincrement=False),
    Column("form_id", Integer, nullable=False, index=True),
    Column("suggestion", JSON),
    Column("decided_by", String(300)),
    Column("decided_at", Float),
    Column("reason", String(2000)),
    Column("merged_into", Integer),
)
rules = Table(
    "platform_work_rules",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("name", String(80), nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("trigger", JSON, nullable=False),
    Column("condition", JSON),
    Column("actions", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_by", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
)
rule_runs = Table(
    "platform_work_rule_runs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("rule_id", Integer, nullable=False, index=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("event", String(20), nullable=False),
    # ok | failed | skipped
    Column("status", String(8), nullable=False),
    Column("reason", String(300)),
    Column("actions", JSON, nullable=False),
    Column("depth", Integer, nullable=False),
    # The outbox event that triggered it: a redelivered event never runs a rule twice.
    Column("event_id", Integer),
    Column("created_at", Float, nullable=False),
    UniqueConstraint("rule_id", "event_id"),
)
sla_policies = Table(
    "platform_sla_policies",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("name", String(80), nullable=False),
    Column("types", JSON, nullable=False),
    Column("goals", JSON, nullable=False),
    Column("pause_statuses", JSON),
    Column("calendar", JSON),
    Column("warn_before_minutes", Integer, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_at", Float, nullable=False),
)
sla_timers = Table(
    "platform_sla_timers",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", Integer, nullable=False, index=True),
    Column("policy_id", Integer, nullable=False),
    # first_response | resolution
    Column("metric", String(16), nullable=False),
    Column("goal_minutes", Integer, nullable=False),
    # running | paused | met | breached
    Column("state", String(8), nullable=False, index=True),
    Column("started_at", Float, nullable=False),
    # Business seconds already counted, and since when it runs (NULL when paused or stopped).
    Column("elapsed", Float, nullable=False),
    Column("running_since", Float),
    Column("due_at", Float),
    Column("warned_at", Float),
    Column("met_at", Float),
    Column("breached_at", Float),
    UniqueConstraint("card_id", "metric"),
)
templates = Table(
    "platform_templates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("name", String(80), nullable=False),
    Column("body", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_by", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
)
recurrences = Table(
    "platform_recurrences",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False, index=True),
    Column("template_id", Integer, nullable=False),
    Column("schedule", JSON, nullable=False),
    Column("next_run_at", Float, nullable=False, index=True),
    Column("last_run_at", Float),
    Column("enabled", Boolean, nullable=False),
    Column("created_by", String(300), nullable=False),
    Column("created_at", Float, nullable=False),
)
# ADR 0009: the item an external alert opened (one per source and alert id; the unique key deduplicates
# a source read twice). The reference is written before the item, so two reads never open two items.
item_refs = Table(
    "platform_item_refs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("item_id", Integer, index=True),
    Column("source_kind", String(24), nullable=False),
    Column("source_id", Integer, nullable=False),
    Column("source_name", String(120), nullable=False),
    Column("external_id", String(200), nullable=False),
    Column("url", String(2000)),
    Column("severity", String(16)),
    Column("detected_at", Float),
    Column("created_at", Float, nullable=False),
    # The alert as last seen: its version at the source, OCSF status and severity, the source's status.
    Column("version", String(200)),
    Column("status_id", Integer),
    Column("severity_id", Integer),
    Column("external_status", String(40)),
    Column("updated_at", Float),
    UniqueConstraint("source_id", "external_id"),
)


# The team's categories (labels) and components: saved once someone uses them, offered as suggestions
# when the next person types (Jira suggests labels already used; Plane keeps labels per project).
# Archiving takes a term out of the suggestions; the items that carry it keep it.
vocabulary = Table(
    "platform_work_vocabulary",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, nullable=False),
    # "label" (Categorias) or "component" (Componentes).
    Column("kind", String(12), nullable=False),
    Column("name", String(60), nullable=False),
    Column("created_by", String(256), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("archived_at", Float),
    UniqueConstraint("team_id", "kind", "name", name="uq_platform_work_vocabulary"),
)
