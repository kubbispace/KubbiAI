"""How to reach a person by Slack or Google Chat: the organization's settings, the person's IDs and
the `contact` shown to members of the organization."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from kubbiai.platform.shared.domain.errors import Invalid

SLACK_TEAM = re.compile(r"[TE][A-Z0-9]{2,30}")
SLACK_USER = re.compile(r"[UW][A-Z0-9]{2,30}")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
NO_CONTACT = {"slack_team_id": None, "slack_workspace_url": None, "google_chat_enabled": False}


def _upper(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip().upper() or None


def slack_user_id(value: str | None) -> str | None:
    """`U…`/`W…` plus letters and digits (Slack writes them in upper case); empty clears it."""
    found = _upper(value)
    if found is not None and not SLACK_USER.fullmatch(found):
        raise Invalid("invalid_slack_user_id")
    return found


def chat_email(value: str | None) -> str | None:
    """The Google Chat address; empty means the person's corporate e-mail."""
    found = value.strip() if isinstance(value, str) else None
    if found and (len(found) > 254 or not EMAIL.fullmatch(found)):
        raise Invalid("invalid_chat_email")
    return found or None


def organization(values: dict) -> dict:
    team_id = _upper(values.get("slack_team_id"))
    if team_id is not None and not SLACK_TEAM.fullmatch(team_id):
        raise Invalid("invalid_slack_team_id")
    url = (values.get("slack_workspace_url") or "").strip().rstrip("/") or None
    if url is not None:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if (
            parts.scheme != "https"
            or parts.username
            or parts.password
            or parts.port
            or not (host == "slack.com" or host.endswith(".slack.com"))
            or parts.path.strip("/")
            or parts.query
            or parts.fragment
        ):
            raise Invalid("invalid_slack_workspace_url")
    return {
        "slack_team_id": team_id,
        "slack_workspace_url": url,
        "google_chat_enabled": bool(values.get("google_chat_enabled")),
    }


def contact(settings: dict, person: dict | None) -> dict:
    """Slack needs the workspace and the person's ID; Google Chat needs it enabled and an e-mail."""
    person = person or {}
    email = person.get("chat_email") or person.get("email")
    return {
        "slack": (
            {"team_id": settings["slack_team_id"], "user_id": person["slack_user_id"]}
            if settings["slack_team_id"] and person.get("slack_user_id")
            else None
        ),
        "google_chat": {"email": email} if settings["google_chat_enabled"] and email else None,
    }
