"""Domain events published to the outbox in the same transaction as the change they describe."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DomainEvent:
    type: str
    data: dict = field(default_factory=dict)


# Event names (contract between contexts).
NOTIFICATION_REQUESTED = "notification.requested"
RUN_REQUESTED = "run.requested"
RUN_FINISHED = "run.finished"
PR_LINKED = "pr.linked"
PR_CLOSED = "pr.closed"
CHECKS_UPDATED = "checks.updated"
REVIEW_SUBMITTED = "review.submitted"
DEPLOY_FINISHED = "deploy.finished"
DEV_VERIFIED = "dev.verified"
PR_FAILED = "pr.failed"
PLAN_READY = "plan.ready"
KNOWLEDGE_INGEST = "knowledge.ingest"
KNOWLEDGE_REPO_FILES = "knowledge.repo_files"
# docs/memory.md: what a finished turn or a conversation may teach (proposals for review).
MEMORY_LEARN = "memory.learn"
# Work: something happened to an item (automations and SLA react); an intake request to triage.
WORK_ITEM_EVENT = "work.item_event"
WORK_INTAKE_SUBMITTED = "work.intake_submitted"
CONNECTOR_CALL_REQUESTED = "connector.call_requested"
# ADR 0009: a batch of alerts read from a source (Elastic Security, CrowdStrike), as items to open.
ALERTS_RECEIVED = "integrations.alerts_received"
# Google Meet / Drive meeting ingestion (transcript + lightweight FFmpeg keyframes).
MEETING_INGEST = "integrations.meeting_ingest"


def notification(
    subjects, title: str, body: str, *, card_id=None, card_key=None, actor=None, skip=None
) -> DomainEvent:
    """Recipients minus whoever acted; identity's inbox stores one notification per person."""
    recipients = sorted({s for s in subjects if s and s != skip})
    return DomainEvent(
        NOTIFICATION_REQUESTED,
        {
            "subjects": recipients,
            "title": title[:200],
            "body": body,
            "card_id": card_id,
            "card_key": card_key,
            "actor": actor or skip,
        },
    )
