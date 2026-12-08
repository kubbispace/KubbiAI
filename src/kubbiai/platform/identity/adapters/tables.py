"""Identity tables. Only this context's repository reads or writes them."""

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

from kubbiai.platform.shared.adapters.db import metadata

people = Table(
    "platform_people",
    metadata,
    Column("subject", String(256), primary_key=True),
    Column("display_name", String(200), nullable=False),
    Column("email", String(254)),
    Column("tenant", String(256)),
    Column("iam_role", String(256)),
    Column("onboarding", JSON, nullable=False),
    Column("onboarding_completed", Boolean, nullable=False, default=False),
    # The person's GitHub identity; the user token lives with the integrations context.
    Column("github_id", Integer, unique=True),
    Column("github_login", String(100)),
    # How to reach the person (identity/domain/contact.py); chat_email NULL = the corporate e-mail.
    Column("slack_user_id", String(32)),
    Column("chat_email", String(254)),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
)
# Organization-wide identity settings by key (today `contact`: Slack workspace and Google Chat).
org_settings = Table(
    "platform_org_settings",
    metadata,
    Column("key", String(40), primary_key=True),
    Column("value", JSON, nullable=False),
    Column("updated_by", String(256)),
    Column("updated_at", Float, nullable=False),
)
teams = Table(
    "platform_teams",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(200), nullable=False),
    Column("description", Text, nullable=False, default=""),
    Column("source", String(8), nullable=False, default="manual"),
    Column("github_org", String(100)),
    Column("github_slug", String(100)),
    Column("github_id", Integer),
    Column("installation_id", Integer, index=True),
    # A team removed from GitHub keeps its cards but loses members and repositories.
    Column("archived", Boolean, nullable=False, default=False),
    Column("created_at", Float, nullable=False),
    UniqueConstraint("github_org", "github_slug"),
)
members = Table(
    "platform_members",
    metadata,
    Column("team_id", Integer, ForeignKey("platform_teams.id"), nullable=False),
    # The person's IAM subject, or github:<id> for a GitHub member without an account (guest).
    Column("subject", String(256), nullable=False, index=True),
    Column("display_name", String(200), nullable=False),
    Column("role", String(16), nullable=False),
    Column("source", String(8), nullable=False, default="manual"),
    Column("github_id", Integer, index=True),
    Column("github_login", String(100)),
    # Set when a tech lead chose the role on the platform; the sync keeps it.
    Column("role_locked", Boolean, nullable=False, default=False),
    PrimaryKeyConstraint("team_id", "subject"),
)
join_requests = Table(
    "platform_join_requests",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("team_id", Integer, ForeignKey("platform_teams.id"), nullable=False, index=True),
    Column("subject", String(256), nullable=False, index=True),
    Column("message", String(1000), nullable=False, default=""),
    Column("status", String(10), nullable=False),
    Column("decided_by", String(256)),
    Column("created_at", Float, nullable=False),
    Column("decided_at", Float),
)
notifications = Table(
    "platform_notifications",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("subject", String(256), nullable=False, index=True),
    # The card it is about (a reference, not a join: cards belong to the work context).
    Column("card_id", Integer),
    Column("card_key", String(32)),
    Column("title", String(200), nullable=False),
    Column("body", Text, nullable=False),
    # Who caused it (subject, github:<login> or agent:<id>), when known.
    Column("actor", String(300)),
    # The outbox event that created it: a replayed event does not notify twice.
    Column("event_id", Integer, index=True),
    Column("read", Boolean, nullable=False, default=False),
    # Archived out of the inbox (independent of `read`); NULL while in the inbox.
    Column("archived_at", Float),
    Column("created_at", Float, nullable=False),
)
