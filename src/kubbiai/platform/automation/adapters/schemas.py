"""Request bodies of the automation routes."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.shared.adapters.schema import LongText, Text

ModelName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:@-]{0,159}$")]


class AgentFields(Model):
    name: Text | None = None
    purpose: Annotated[str, Field(max_length=1000)] | None = None
    stage: Literal["refinamento", "execucao"] | None = None
    instructions: LongText | None = None
    model: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:@-]{0,119}$")] | None = None
    provider_id: Annotated[int, Field(ge=1)] | None = None
    connector_ids: Annotated[list[int], Field(max_length=10)] | None = None
    monthly_budget_cents: Annotated[int, Field(ge=0, le=10_000_000)] | None = None
    enabled: bool | None = None


class AgentIn(AgentFields):
    team_id: int
    name: Text
    purpose: Annotated[str, Field(max_length=1000)] = ""
    instructions: LongText = ""
    connector_ids: Annotated[list[int], Field(max_length=10)] = []
    monthly_budget_cents: Annotated[int, Field(ge=0, le=10_000_000)] = 1000
    enabled: bool = True


class RunIn(Model):
    input: Annotated[str, Field(min_length=1, max_length=10_000)]


class HeartbeatFields(Model):
    name: Text | None = None
    interval_minutes: Annotated[int, Field(ge=5, le=1440)] | None = None
    prompt: Annotated[str, Field(min_length=1, max_length=10_000)] | None = None
    enabled: bool | None = None
    # ADR 0017: how long the same open notice waits before it is sent again.
    repeat_minutes: Annotated[int, Field(ge=60, le=10080)] | None = None
    model: ModelName | None = None
    provider_id: Annotated[int, Field(ge=1)] | None = None


class HeartbeatIn(HeartbeatFields):
    agent_id: int
    name: Text
    interval_minutes: Annotated[int, Field(ge=5, le=1440)] = 60
    prompt: Annotated[str, Field(min_length=1, max_length=10_000)]
    enabled: bool = True
    repeat_minutes: Annotated[int, Field(ge=60, le=10080)] = 240
