from typing import Annotated, Literal

from pydantic import Field, SecretStr, model_validator

from kubbiai.models import Model, Name, Tool


class InvestigationRequest(Model):
    asset_id: Name
    question: Annotated[str, Field(min_length=1, max_length=8000)]
    tools: Annotated[list[Tool], Field(min_length=1, max_length=30)] | None = None


class RunLease(Model):
    lease_token: SecretStr


class PlanStep(Model):
    step: Annotated[str, Field(max_length=512)]
    status: Literal["pending", "inProgress", "completed"]


class ModelEvent(Model):
    kind: Literal["reasoning.summary.delta", "message.delta", "message.completed", "plan.updated"]
    text: Annotated[str, Field(max_length=8192)] | None = None
    item_id: Annotated[str, Field(max_length=128)] | None = None
    summary_index: Annotated[int, Field(ge=0)] | None = None
    phase: Literal["commentary", "final_answer", "response"] | None = None
    plan: Annotated[list[PlanStep], Field(max_length=30)] | None = None

    @model_validator(mode="after")
    def shape(self):
        if self.kind == "plan.updated":
            if self.plan is None or self.text is not None:
                raise ValueError("plan events require plan steps")
        elif self.text is None or self.plan is not None:
            raise ValueError("text events require text")
        return self


class PublishEvent(RunLease):
    event_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
    event: ModelEvent


class FinishRun(RunLease):
    status: Literal["completed", "failed", "interrupted"]
    error: Literal["runtime_error", "runtime_unavailable", "runtime_policy_violation", "timeout"] | None = (
        None
    )


class QueryTool(RunLease):
    call_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
    tool: Tool
    limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 25
    cursor: Annotated[str, Field(max_length=2048)] | None = None
    parameters: dict = Field(default_factory=dict)
