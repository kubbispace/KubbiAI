"""Request bodies of the work routes, and the validation of an action's `data`."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, JsonValue, ValidationError, field_validator

from kubbiai.models import Model
from kubbiai.platform.shared.adapters.schema import RepoName, Text, https_url
from kubbiai.platform.shared.domain.errors import Invalid

ProductKey = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]{1,9}$")]
ACTIONS = (
    "approve_spec",
    "request_changes",
    "run_execution",
    "approve_plan",
    "set_pr",
    "record_check",
    "record_dev_evidence",
    "approve_release",
    "reject",
    "retry",
)


class ProductIn(Model):
    key: ProductKey
    name: Text
    team_id: int
    description: Annotated[str, Field(max_length=4000)] = ""
    jira_project: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,19}$")] | None = None
    repos: Annotated[list[RepoName], Field(max_length=20)] = []
    # Workflow (name or file) that deploys to dev, and the check that carries the dev evidence.
    dev_workflow: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    verify_check: Annotated[str, Field(min_length=1, max_length=100)] = "verify-dev"

    @field_validator("key")
    @classmethod
    def reserved(cls, value):
        # Cards without a product use REQ-<n>.
        if value == "REQ":
            raise ValueError("reserved_key")
        return value


class CardIn(Model):
    title: Annotated[str, Field(min_length=3, max_length=200)]
    requirement: Annotated[str, Field(min_length=10, max_length=20_000)]
    product_id: int | None = None
    team_id: int | None = None
    repo: RepoName | None = None


class ActionIn(Model):
    action: Literal[ACTIONS]  # type: ignore[valid-type]
    comment: Annotated[str, Field(max_length=5000)] | None = None
    data: dict[str, JsonValue] | None = None


class PullRequest(Model):
    pr_url: Annotated[str, Field(max_length=500)]

    @field_validator("pr_url")
    @classmethod
    def secure(cls, value):
        return https_url(value)


class CheckIn(Model):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]
    status: Literal["pending", "pass", "fail"]
    url: Annotated[str, Field(max_length=500)] | None = None
    summary: Annotated[str, Field(max_length=1000)] | None = None

    @field_validator("url")
    @classmethod
    def secure(cls, value):
        return https_url(value) if value is not None else None


class CriterionResult(Model):
    criterion: Annotated[str, Field(pattern=r"^CA-\d{2}$")]
    status: Literal["pass", "fail"]
    detail: Annotated[str, Field(max_length=2000)] = ""


class DevEvidence(Model):
    sha: Annotated[str, Field(pattern=r"^[0-9a-f]{7,40}$")] | None = None
    results: Annotated[list[CriterionResult], Field(min_length=1, max_length=100)]


class CommentIn(Model):
    body: Annotated[str, Field(min_length=1, max_length=5000)]


class PydanticActionData:
    """`ActionData` port: validates `data` only after the action was authorized."""

    @staticmethod
    def _parse(model, data):
        try:
            return model.model_validate(data or {})
        except ValidationError:
            raise Invalid("invalid_action_data") from None

    def pull_request(self, data) -> str:
        return self._parse(PullRequest, data).pr_url

    def check(self, data) -> dict:
        return self._parse(CheckIn, data).model_dump()

    def evidence(self, data) -> dict:
        return self._parse(DevEvidence, data).model_dump(mode="json", exclude_none=True)
