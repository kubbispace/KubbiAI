"""Request bodies of the work v3 routes (`/kubbi/platform/api/work`). Shapes and bounds only; the
domain checks the meaning (flows, field definitions, filters)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, JsonValue

from kubbiai.models import Model
from kubbiai.platform.shared.adapters.schema import RepoName, Subject, Text
from kubbiai.platform.work.adapters.schemas import ACTIONS

Key = Annotated[str, Field(min_length=3, max_length=32, pattern=r"^[A-Z][A-Z0-9]{0,15}-\d{1,9}$")]
StatusKey = Annotated[str, Field(min_length=2, max_length=40)]
Label = Annotated[str, Field(min_length=1, max_length=50)]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Description = Annotated[str, Field(max_length=100_000)]
Comment = Annotated[str, Field(max_length=20_000)]
Tree = dict[str, JsonValue]


class ItemFields(Model):
    title: Text | None = None
    description_md: Description | None = None
    assignee: Subject | None = None
    priority: Annotated[int, Field(ge=1, le=5)] | None = None
    estimate: Annotated[float, Field(ge=0, le=10_000)] | None = None
    start_date: Day | None = None
    due_date: Day | None = None
    labels: Annotated[list[Label], Field(max_length=30)] | None = None
    components: Annotated[list[Label], Field(max_length=30)] | None = None
    flagged: bool | None = None
    flag_reason: Annotated[str, Field(max_length=300)] | None = None
    progress: Annotated[int, Field(ge=0, le=100)] | None = None
    parent_key: Key | None = None
    sprint_id: int | None = None
    fields: dict[Annotated[str, Field(max_length=40)], JsonValue] | None = None


class ItemIn(ItemFields):
    type: Annotated[str, Field(min_length=2, max_length=40)]
    title: Text
    team_id: int | None = None
    product_id: int | None = None
    repo: RepoName | None = None
    pipeline: bool = False


class TransitionIn(Model):
    to_status: StatusKey
    comment: Comment | None = None
    fields: dict[Annotated[str, Field(max_length=40)], JsonValue] | None = None


class ItemActionIn(Model):
    action: Literal[(*ACTIONS, "send_to_pipeline")]
    comment: Comment | None = None
    data: JsonValue = None


class RankIn(Model):
    before_key: Key | None = None
    after_key: Key | None = None


class SearchIn(Model):
    filter: Tree | None = None
    sort: Annotated[list[dict[str, str]], Field(max_length=3)] | None = None
    view_id: int | None = None
    quick_filters: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list)
    cursor: Annotated[str, Field(max_length=12)] | None = None
    limit: Annotated[int, Field(ge=1, le=200)] = 50


class BulkIn(Model):
    keys: Annotated[list[Key], Field(min_length=1, max_length=100)]
    patch: ItemFields | None = None
    to_status: StatusKey | None = None
    comment: Comment | None = None


class CommentBody(Model):
    body_md: Annotated[str, Field(min_length=1, max_length=20_000)]


class LinkIn(Model):
    type: Literal["blocks", "relates", "duplicates", "causes"]
    target_key: Key
    direction: Literal["outward", "inward"] = "outward"


class ViewIn(Model):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    scope: Literal["private", "team", "org"] = "private"
    team_id: int | None = None
    layout: Literal["list", "board"] = "list"
    filter: Tree | None = None
    sort: Annotated[list[dict[str, str]], Field(max_length=3)] | None = None
    columns: Annotated[list[Annotated[str, Field(max_length=60)]], Field(max_length=30)] = Field(
        default_factory=list
    )
    board: dict[str, JsonValue] | None = None


class ViewPatch(Model):
    name: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    filter: Tree | None = None
    sort: Annotated[list[dict[str, str]], Field(max_length=3)] | None = None
    columns: Annotated[list[Annotated[str, Field(max_length=60)]], Field(max_length=30)] | None = None
    board: dict[str, JsonValue] | None = None


class ViewDataIn(Model):
    quick_filters: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list)
    cursor: Annotated[str, Field(max_length=12)] | None = None
    limit: Annotated[int, Field(ge=1, le=200)] = 50


class MoveIn(Model):
    key: Key
    column_id: Annotated[str, Field(min_length=1, max_length=40)]
    before_key: Key | None = None
    after_key: Key | None = None


class TypeIn(Model):
    key: Annotated[str, Field(min_length=2, max_length=40)]
    name: Annotated[str, Field(min_length=1, max_length=60)]
    icon: Annotated[str, Field(max_length=30)] | None = None
    color: Annotated[str, Field(max_length=16)] | None = None
    level: Annotated[int, Field(ge=-1, le=3)] = 0
    pipeline: bool = False


class TypePatch(Model):
    name: Annotated[str, Field(min_length=1, max_length=60)] | None = None
    icon: Annotated[str, Field(max_length=30)] | None = None
    color: Annotated[str, Field(max_length=16)] | None = None
    archived: bool | None = None


class WorkflowIn(Model):
    team_id: int | None = None
    name: Annotated[str, Field(min_length=1, max_length=80)]
    statuses: Annotated[list[dict[str, JsonValue]], Field(min_length=1, max_length=40)]
    transitions: Annotated[list[dict[str, JsonValue]], Field(min_length=1, max_length=400)]


class FieldIn(Model):
    team_id: int | None = None
    product_id: int | None = None
    key: Annotated[str, Field(min_length=2, max_length=40)]
    label: Annotated[str, Field(min_length=1, max_length=80)]
    kind: str
    options: Annotated[list[dict[str, JsonValue]], Field(max_length=300)] = Field(default_factory=list)
    applies_to: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list)
    required_for: dict[str, list[str]] = Field(default_factory=dict)
    position: Annotated[int, Field(ge=0, le=10_000)] = 0
    open_options: bool = False


class OptionIn(Model):
    label: Annotated[str, Field(min_length=1, max_length=80)]


class FieldPatch(Model):
    label: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    options: Annotated[list[dict[str, JsonValue]], Field(max_length=300)] | None = None
    applies_to: Annotated[list[str], Field(max_length=20)] | None = None
    required_for: dict[str, list[str]] | None = None
    position: Annotated[int, Field(ge=0, le=10_000)] | None = None
    archived: bool | None = None
    open_options: bool | None = None


class SpaceTypesIn(Model):
    team_id: int
    # None with no preset: the space uses every type again.
    types: (
        Annotated[list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")]], Field(max_length=40)] | None
    ) = None
    preset: Annotated[str, Field(pattern=r"^[a-z_]{1,40}$")] | None = None


class SettingsIn(Model):
    team_id: int
    key_prefix: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]{1,9}$")]
