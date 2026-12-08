"""Reaching a person by Slack or Google Chat: the organization's settings (admin), the person's own
IDs (profile and onboarding) and the `contact` in the PersonView, shown only to members of the
organization reading through their session."""

import asyncio
from contextvars import copy_context

import pytest

from kubbiai.platform.identity.domain import contact
from kubbiai.platform.shared.application.viewer import VIEWER, background, member_viewing
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Invalid
from tests.platform_fixtures import (  # noqa: F401 - fixtures
    ADMIN,
    API,
    OTHER,
    new_card,
    organization,
    platform,
)

SETTINGS = {
    "slack_team_id": "T0FR96NBV",
    "slack_workspace_url": "https://kubbi.slack.com/",
    "google_chat_enabled": True,
}


def test_slack_ids_chat_addresses_and_workspace_are_validated():
    assert contact.slack_user_id(" u0abc123 ") == "U0ABC123"
    assert contact.slack_user_id("W012ABCDE") == "W012ABCDE" and contact.slack_user_id("") is None
    for bad in ("X0ABC123", "U", "U0AB-123", "U0AB 123", "U" + "A" * 40):
        with pytest.raises(Invalid, match="invalid_slack_user_id"):
            contact.slack_user_id(bad)
    assert contact.chat_email(" ana@example.com ") == "ana@example.com" and contact.chat_email(" ") is None
    with pytest.raises(Invalid, match="invalid_chat_email"):
        contact.chat_email("ana@local")
    assert contact.organization(SETTINGS) == {**SETTINGS, "slack_workspace_url": "https://kubbi.slack.com"}
    assert contact.organization({}) == contact.NO_CONTACT
    for field, bad in (
        ("slack_team_id", "U0FR96NBV"),
        ("slack_team_id", "T0FR-96"),
        ("slack_workspace_url", "http://kubbi.slack.com"),
        ("slack_workspace_url", "https://kubbi.slack.com.evil.io"),
        ("slack_workspace_url", "https://evil.io/kubbi.slack.com"),
        ("slack_workspace_url", "https://user@kubbi.slack.com"),
    ):
        with pytest.raises(Invalid, match="invalid_" + field):
            contact.organization({field: bad})


def test_contact_needs_both_the_organization_and_the_person():
    settings = contact.organization(SETTINGS)
    person = {"email": "ana@example.com", "chat_email": None, "slack_user_id": "U0ABC123"}
    assert contact.contact(settings, person) == {
        "slack": {"team_id": "T0FR96NBV", "user_id": "U0ABC123"},
        "google_chat": {"email": "ana@example.com"},
    }
    own = contact.contact(settings, {**person, "chat_email": "ana.chat@example.com"})
    assert own["google_chat"] == {"email": "ana.chat@example.com"}
    assert contact.contact(contact.NO_CONTACT, person) == {"slack": None, "google_chat": None}
    assert contact.contact(settings, None) == {"slack": None, "google_chat": None}  # guests, agents


def test_the_viewer_never_reaches_background_work():
    async def started_by_a_request():
        VIEWER.set(Actor("ana", False, {}, "Ana"))
        assert copy_context().run(member_viewing)
        return await asyncio.create_task(asyncio.to_thread(member_viewing), context=background())

    assert copy_context().run(asyncio.run, started_by_a_request()) is False
    assert not member_viewing()


def test_only_admins_set_the_organization_contact(platform):  # noqa: F811
    env = platform
    assert env.client.get(API + "/org/contact").status_code == 401
    assert env.get(OTHER, "/org/contact").json() == contact.NO_CONTACT
    assert env.put(OTHER, "/org/contact", SETTINGS).status_code == 403
    refused = env.put(ADMIN, "/org/contact", {**SETTINGS, "slack_workspace_url": "https://slack.evil.io"})
    assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_slack_workspace_url"})
    saved = env.put(ADMIN, "/org/contact", {**SETTINGS, "slack_team_id": "t0fr96nbv"})
    assert saved.status_code == 200
    assert saved.json() == {**SETTINGS, "slack_workspace_url": "https://kubbi.slack.com"}
    assert env.get(OTHER, "/org/contact").json() == saved.json()
    # PATCH changes only what it carries; PUT replaces the whole setting.
    assert env.patch(OTHER, "/org/contact", {"google_chat_enabled": False}).status_code == 403
    patched = env.patch(ADMIN, "/org/contact", {"google_chat_enabled": False}).json()
    assert patched == {**saved.json(), "google_chat_enabled": False}
    assert env.patch(ADMIN, "/org/contact", {"slack_team_id": "x"}).json() == {
        "detail": "invalid_slack_team_id"
    }
    assert env.put(ADMIN, "/org/contact", {"slack_team_id": "T0FR96NBV"}).json() == {
        **contact.NO_CONTACT,
        "slack_team_id": "T0FR96NBV",
    }


def test_people_set_their_own_ids_and_members_see_how_to_reach_them(platform):  # noqa: F811
    env = platform
    teams = organization(env)
    profile = {"display_name": "Bruno", "email": "bruno@example.com"}
    refused = env.put(OTHER, "/me/profile", {**profile, "slack_user_id": "X123"})
    assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_slack_user_id"})
    assert env.put(OTHER, "/me/profile", {**profile, "chat_email": "bruno@"}).status_code == 422
    me = env.put(OTHER, "/me/profile", {**profile, "slack_user_id": "u0bruno1"}).json()
    assert (me["slack_user_id"], me["chat_email"]) == ("U0BRUNO1", None)
    # Not set up for the organization yet: nobody can be reached.
    assert me["contact"] == {"slack": None, "google_chat": None}
    env.put(ADMIN, "/org/contact", SETTINGS)
    # A profile saved without the contact fields keeps them (the onboarding step sends only the name).
    assert env.put(OTHER, "/me/profile", profile).json()["slack_user_id"] == "U0BRUNO1"
    reach = {
        "slack": {"team_id": "T0FR96NBV", "user_id": "U0BRUNO1"},
        "google_chat": {"email": "bruno@example.com"},
    }
    key = new_card(env, teams["secops"], subject=OTHER)
    assert env.get(ADMIN, f"/cards/{key}").json()["requester_person"]["contact"] == reach
    members = [m for t in env.get(ADMIN, "/teams").json()["data"] for m in t.get("members", [])]
    assert [m["contact"] for m in members if m["subject"] == OTHER] == [reach]
    assert "bruno@example.com" in env.get(ADMIN, "/org").text  # the chart too
    env.put(OTHER, "/me/profile", {**profile, "chat_email": "bruno.chat@example.com", "slack_user_id": ""})
    again = env.get(ADMIN, f"/cards/{key}").json()["requester_person"]["contact"]
    assert again == {"slack": None, "google_chat": {"email": "bruno.chat@example.com"}}
    # Outside a member's session (runner, outbox, agents) the view carries no contact at all.
    outside = env.platform.identity.directory().view(OTHER)
    assert "contact" not in outside and outside["display_name"] == "Bruno"
