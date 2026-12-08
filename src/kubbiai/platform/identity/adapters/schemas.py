"""Request bodies of the identity routes."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.shared.adapters.schema import Role, Subject, Text


class TeamIn(Model):
    """Manual team, for people who do not use GitHub (admin only)."""

    name: Text
    description: Annotated[str, Field(max_length=4000)] = ""


class MemberIn(Model):
    subject: Subject
    display_name: Text
    role: Role


class RoleIn(Model):
    role: Role


class JoinIn(Model):
    message: Annotated[str, Field(max_length=1000)] = ""


class JoinDecision(Model):
    role: Role = "dev"


class ProfileIn(Model):
    """Profile (also the onboarding step). Contact fields left out of the body stay as they are."""

    display_name: Text
    email: Annotated[str, Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")] | None = None
    slack_user_id: Annotated[str, Field(max_length=40)] | None = None
    chat_email: Annotated[str, Field(max_length=254)] | None = None

    def reach(self) -> dict:
        return {k: getattr(self, k) for k in ("slack_user_id", "chat_email") if k in self.model_fields_set}


class OrgContactIn(Model):
    slack_team_id: Annotated[str, Field(max_length=40)] | None = None
    slack_workspace_url: Annotated[str, Field(max_length=200)] | None = None
    google_chat_enabled: bool = False


class OnboardingIn(Model):
    step: Literal["profile", "github", "teams", "keys"]
    done: bool = True
