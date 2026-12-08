"""Schema entry point: every context's tables on one MetaData, for `gateway-migrate` and the demo.

Like `app.py`, this module sits above the contexts: it imports their table modules only so that
`metadata.create_all` creates them all.
"""

from sqlalchemy import inspect, text

from kubbiai.platform.automation.adapters import tables as _automation  # noqa: F401
from kubbiai.platform.identity.adapters import tables as _identity  # noqa: F401
from kubbiai.platform.integrations.adapters import tables as _integrations  # noqa: F401
from kubbiai.platform.knowledge.adapters import tables as _knowledge  # noqa: F401
from kubbiai.platform.knowledge.adapters.search_index import PostgresSearchIndex, SqliteSearchIndex
from kubbiai.platform.operations.adapters import tables as _operations  # noqa: F401
from kubbiai.platform.shared.adapters import audit as _audit  # noqa: F401
from kubbiai.platform.shared.adapters import live as _live  # noqa: F401
from kubbiai.platform.shared.adapters import outbox as _outbox  # noqa: F401
from kubbiai.platform.shared.adapters.db import metadata
from kubbiai.platform.work.adapters import tables as _work  # noqa: F401
from kubbiai.platform.work.adapters.migration import upgrade_items

# Columns added after a table first shipped (nullable, so existing rows stay valid).
ADDED_COLUMNS = {
    # docs/model-credentials.md: keyless providers, key age, and the policy on how scopes authenticate.
    "platform_model_providers": {"connection_id": "INTEGER", "target": "JSON", "credential_set_at": "FLOAT"},
    "platform_model_policy": {"auth_kinds": "JSON", "key_max_age_days": "INTEGER"},
    # docs/task-workspaces.md: the cluster runners that serve task workspaces.
    "platform_code_runners": {"workspaces_seen": "FLOAT"},
    "platform_pull_requests": {"branch_deleted": "BOOLEAN"},
    "platform_team_repos": {"source": "VARCHAR(8)"},
    # Custom fields whose options the team's people may add from the item.
    "platform_field_definitions": {"open_options": "BOOLEAN NOT NULL DEFAULT FALSE"},
    # ADR 0010: writes waiting for approval, edge executors and their answers.
    "platform_tool_calls": {
        "is_write": "BOOLEAN NOT NULL DEFAULT FALSE",
        "request": "JSON",
        "approved_by": "VARCHAR(256)",
        "zone": "VARCHAR(40)",
        "claimed_by": "VARCHAR(80)",
        "response": "JSON",
    },
    "platform_notifications": {"card_key": "VARCHAR(32)", "event_id": "INTEGER", "archived_at": "FLOAT"},
    # ADR 0011: each edge's own executor token (its hash).
    "platform_edges": {
        # Column types, not secrets.
        "token_hash": "VARCHAR(64)",  # nosec B105
        "token_created_at": "FLOAT",  # nosec B105
        "token_created_by": "VARCHAR(256)",  # nosec B105
    },
    "platform_people": {"slack_user_id": "VARCHAR(32)", "chat_email": "VARCHAR(254)"},
    "platform_repos": {"knowledge_ref": "VARCHAR(300)"},
    # docs/memory.md: the product a team resource is about; who decides a personal review; how far
    # the AI already learned from a conversation.
    "platform_knowledge_resources": {"product_id": "INTEGER"},
    "platform_knowledge_reviews": {"reviewer": "VARCHAR(256)"},
    "platform_chat_sessions": {"code_placement": "VARCHAR(10)", "learned_through": "INTEGER"},
    "platform_runs": {
        "provider_id": "INTEGER",
        "model": "VARCHAR(160)",
        "catalog_version": "VARCHAR(40)",
        # ADR 0008: the turn's note to the people, the item stage it answered in, a stop request.
        "note": "TEXT",
        "card_stage": "VARCHAR(16)",
        "alive_at": "FLOAT",
        "cancel": "VARCHAR(16)",
        "steps": "JSON",
    },
    "platform_artifacts": {"run_id": "INTEGER"},
    # ADR 0009, declarative connectors: per-stream cursors and the manifest's configuration; the
    # alert's last seen state on the item it opened.
    "platform_alert_sources": {"config": "JSON", "cursors": "JSON", "archived_at": "FLOAT"},
    "platform_item_refs": {
        "version": "VARCHAR(200)",
        "status_id": "INTEGER",
        "severity_id": "INTEGER",
        "external_status": "VARCHAR(40)",
        "updated_at": "FLOAT",
    },
    "platform_agents": {"provider_id": "INTEGER"},
    # ADR 0016: where the Chat's code runs, and each step's whole result (the code's ./dados).
    "platform_chat_steps": {"data": "TEXT", "files": "JSON", "approval_id": "INTEGER"},
    # ADR 0017: the heartbeat's last notice and how often the same notice repeats.
    "platform_heartbeats": {
        "provider_id": "INTEGER",
        "model": "VARCHAR(160)",
        "repeat_minutes": "INTEGER",
        "notified_status": "VARCHAR(8)",
        "notified_at": "FLOAT",
        "notified_text": "TEXT",
    },
}


def upgrade(engine):
    """Creates missing tables and adds the nullable columns of later versions (idempotent)."""
    metadata.create_all(engine)
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table, columns in ADDED_COLUMNS.items():
            present = {c["name"] for c in inspector.get_columns(table)}
            for name, kind in columns.items():
                if name not in present:
                    # Fixed identifiers from this module, never from input.
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {kind}"))  # nosec B608
    # Work v3: item columns on existing cards, and the backfill of those cards.
    upgrade_items(engine)
    # Text index (FTS5 or tsvector) and, on PostgreSQL, pgvector when the extension can be created.
    if engine.dialect.name == "postgresql":
        PostgresSearchIndex(None).ensure(engine)
    else:
        SqliteSearchIndex.ensure(engine)


__all__ = ["metadata", "upgrade"]
