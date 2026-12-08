"""Request bodies of the knowledge routes."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.shared.adapters.schema import Text

Kind = Literal["document", "skill", "instruction"]
Scope = Literal["personal", "team", "organization"]
Markdown = Annotated[str, Field(min_length=1, max_length=5_000_000)]


Tag = Annotated[str, Field(min_length=1, max_length=40)]
MetaValue = Annotated[str, Field(max_length=300)] | list[Annotated[str, Field(max_length=300)]]


class ResourceMeta(Model):
    kind: Kind
    title: Text
    description: Annotated[str, Field(max_length=300)] | None = None
    scope: Scope
    team_id: int | None = None
    product_id: int | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=20)
    metadata: dict[str, MetaValue] = Field(default_factory=dict, max_length=30)


class ResourceIn(ResourceMeta):
    content_md: Markdown


class VersionIn(Model):
    content_md: Markdown


class ResourcePatchIn(Model):
    title: Text | None = None
    description: Annotated[str, Field(max_length=300)] | None = None
    tags: list[Tag] | None = Field(default=None, max_length=20)


class SkillStateIn(Model):
    enabled: bool


class PromoteIn(Model):
    to_scope: Literal["team", "organization"]
    team_id: int | None = None


class DecisionIn(Model):
    comment: Annotated[str, Field(max_length=2000)] | None = None


class SearchFilters(Model):
    kind: Kind | None = None
    scope: Scope | None = None
    source: Literal["upload", "editor", "github"] | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=20)
    resource_ids: list[int] = Field(default_factory=list, max_length=50)
    team_ids: list[int] = Field(default_factory=list, max_length=50)
    product_ids: list[int] = Field(default_factory=list, max_length=50)


class SeeAs(Model):
    team_ids: list[int] = Field(default_factory=list, max_length=50)
    personal: bool = False


class SearchTestIn(Model):
    q: Annotated[str, Field(min_length=1, max_length=1000)]
    mode: Literal["hybrid", "text", "vector"] = "hybrid"
    filters: SearchFilters = Field(default_factory=SearchFilters)
    as_: SeeAs | None = Field(default=None, alias="as")


MemoryText = Annotated[str, Field(min_length=1, max_length=600)]


class MemoryIn(Model):
    """docs/memory.md: a memory someone writes (personal now; team, product or organization after a
    review)."""

    text: MemoryText
    category: Literal["fact", "decision", "lesson", "preference"] = "fact"
    scope: Scope = "personal"
    team_id: int | None = None
    product_id: int | None = None


class MemoryEditIn(Model):
    text: MemoryText
