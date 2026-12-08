---
slug: meeting-to-spec
title: Meeting Recording & Transcript to Engineering Spec
description: Converts Google Meet transcripts and extracted video frames (Figma, diagrams, screen shares) into structured PRDs and engineering specs with citations, decisions, acceptance criteria, and open questions.
category: quality
tags:
  - meetings
  - specs
  - prd
  - discovery
  - google-meet
origin: kubbispace/KubbiAI (meeting-to-spec curated skill)
license: Apache-2.0
order: 150
---
# Meeting Recording & Transcript to Engineering Spec

Use when turning a product discovery call, architecture review, sprint refinement, or incident postmortem into a verifiable specification or Work Item draft.

## Investigation workflow (read-only first)

1. **Locate the meeting:** call `list_meetings` with a title or topic keyword to find the relevant `meeting_id`, confirm whether a transcript and video frames exist, and check who participated.
2. **Read transcript with timestamps:** call `read_meeting_transcript` (filter by `query` or `start_time`/`end_time` for long calls) so every requirement is grounded in actual statements and `[mm:ss]` citations.
3. **Inspect visual screens on demand:** whenever speakers reference a Figma screen, UI state, architecture diagram, table, or error log (e.g. *"look at this screen at 14:20"*), call `inspect_meeting_frame(meeting_id, timestamp)` to verify exact field names, states, and visual details instead of guessing.
4. **Cross-check existing context:** search the Knowledge Library for related ADRs, existing APIs, or team conventions before proposing architecture changes.

## Required specification structure

Produce clear Markdown separated into explicit sections so a Product Owner and engineers can review quickly:

1. **Objective & Context:** concise problem statement and participants/meeting reference (`meeting_id` + date).
2. **Confirmed Decisions:** bullet list of explicitly agreed decisions, each citing `[mm:ss]` and speaker.
3. **Functional Requirements & Acceptance Criteria:** testable requirements (`Given / When / Then` or explicit checklist) incorporating details confirmed in both speech and inspected video frames.
4. **Visual References:** list each inspected `[mm:ss]` frame and the concrete UI/architecture constraints observed.
5. **Technical Plan & Risks:** impacted modules, API/data constraints, non-functional targets (SLAs, idempotency, security).
6. **Out of Scope & Open Questions:** items explicitly deferred and unresolved questions with owner names.

## Guardrails

- **Never fabricate consensus:** if a topic was debated without closure, place it under *Open Questions* rather than *Confirmed Decisions*.
- **Respect human approval gates:** present the specification draft to the Product Owner or team for review before creating or mutating Work Items or triggering external write actions.
- **Handle missing transcripts transparently:** if `transcript_source` is `none`, report the warning clearly and guide the operator to enable Google Meet transcription or configure an optional BYO transcription model in Integrations.
