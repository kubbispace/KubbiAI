"""Request bodies of work's Onda B routes (sprints, intake, rules, SLA, templates)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, JsonValue

from kubbiai.models import Model
from kubbiai.platform.work.adapters.item_schemas import Day, Key, Tree

Name = Annotated[str, Field(min_length=1, max_length=80)]
Document = dict[str, JsonValue]


class SprintIn(Model):
    team_id: int
    name: Name
    goal: Annotated[str, Field(max_length=500)] = ""
    start_date: Day | None = None
    end_date: Day | None = None
    capacity: Annotated[float, Field(ge=0, le=10_000)] | None = None


class SprintPatch(Model):
    name: Name | None = None
    goal: Annotated[str, Field(max_length=500)] | None = None
    start_date: Day | None = None
    end_date: Day | None = None
    capacity: Annotated[float, Field(ge=0, le=10_000)] | None = None


class CompleteIn(Model):
    unfinished: Literal["backlog", "sprint"] = "backlog"
    target_sprint_id: int | None = None
    justifications: dict[Key, Annotated[str, Field(max_length=2000)]] = Field(default_factory=dict)


class FormIn(Model):
    team_id: int
    name: Name
    description: Annotated[str, Field(max_length=1000)] = ""
    type: Annotated[str, Field(min_length=2, max_length=40)]
    fields: Annotated[list[Document], Field(max_length=30)] = Field(default_factory=list)
    enabled: bool = True


class FormPatch(Model):
    name: Name | None = None
    description: Annotated[str, Field(max_length=1000)] | None = None
    type: Annotated[str, Field(min_length=2, max_length=40)] | None = None
    fields: Annotated[list[Document], Field(max_length=30)] | None = None
    enabled: bool | None = None


class SubmitIn(Model):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    description_md: Annotated[str, Field(max_length=100_000)] | None = None
    priority: Annotated[int, Field(ge=1, le=5)] | None = None
    due_date: Day | None = None
    labels: Annotated[list[Annotated[str, Field(max_length=50)]], Field(max_length=30)] | None = None
    components: Annotated[list[Annotated[str, Field(max_length=50)]], Field(max_length=30)] | None = None
    fields: Document = Field(default_factory=dict)


class AcceptIn(Model):
    type: Annotated[str, Field(min_length=2, max_length=40)] | None = None
    team_id: int | None = None
    priority: Annotated[int, Field(ge=1, le=5)] | None = None
    fields: Document | None = None
    send_to_pipeline: bool = False
    # Model of the AI refinement when sent to the pipeline (ADR 0006); without it, the usual resolution.
    model: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:@-]{0,159}$")] | None = None
    provider_id: Annotated[int, Field(ge=1)] | None = None


class RejectIn(Model):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class MergeIn(Model):
    target_key: Key
    comment: Annotated[str, Field(max_length=2000)] | None = None


class RuleIn(Model):
    team_id: int
    name: Name
    enabled: bool = True
    trigger: Document
    condition: Tree | None = None
    actions: Annotated[list[Document], Field(min_length=1, max_length=10)]


class RulePatch(Model):
    name: Name | None = None
    enabled: bool | None = None
    trigger: Document | None = None
    condition: Tree | None = None
    actions: Annotated[list[Document], Field(min_length=1, max_length=10)] | None = None


class RuleTestIn(Model):
    key: Key


class PolicyIn(Model):
    team_id: int
    name: Name
    types: Annotated[list[str], Field(max_length=20)] | None = None
    goals: Document
    pause_statuses: Annotated[list[str], Field(max_length=40)] | None = None
    calendar: Document | None = None
    warn_before_minutes: Annotated[int, Field(ge=0, le=10_080)] = 30
    enabled: bool = True


class PolicyPatch(Model):
    name: Name | None = None
    types: Annotated[list[str], Field(max_length=20)] | None = None
    goals: Document | None = None
    pause_statuses: Annotated[list[str], Field(max_length=40)] | None = None
    calendar: Document | None = None
    warn_before_minutes: Annotated[int, Field(ge=0, le=10_080)] | None = None
    enabled: bool | None = None


class TemplateIn(Model):
    team_id: int
    name: Name
    type: Annotated[str, Field(min_length=2, max_length=40)]
    title: Annotated[str, Field(min_length=1, max_length=200)]
    description_md: Annotated[str, Field(max_length=100_000)] = ""
    priority: Annotated[int, Field(ge=1, le=5)] | None = None
    labels: Annotated[list[Annotated[str, Field(max_length=50)]], Field(max_length=30)] = Field(
        default_factory=list
    )
    fields: Document = Field(default_factory=dict)
    due_in_days: Annotated[int, Field(ge=0, le=365)] | None = None
    children: Annotated[list[Document], Field(max_length=30)] = Field(default_factory=list)


class TemplatePatch(Model):
    name: Name | None = None
    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    description_md: Annotated[str, Field(max_length=100_000)] | None = None
    priority: Annotated[int, Field(ge=1, le=5)] | None = None
    labels: Annotated[list[Annotated[str, Field(max_length=50)]], Field(max_length=30)] | None = None
    fields: Document | None = None
    due_in_days: Annotated[int, Field(ge=0, le=365)] | None = None
    children: Annotated[list[Document], Field(max_length=30)] | None = None


class InstantiateIn(Model):
    parent_key: Key | None = None


class RecurrenceIn(Model):
    template_id: int
    schedule: Document
    enabled: bool = True


class RecurrencePatch(Model):
    schedule: Document | None = None
    enabled: bool | None = None
