"""Who sees, edits, promotes and reviews knowledge (ADR 0002 and docs/arquitetura/contratos/conhecimento.md).

- Visible: organization (active) ∪ the person's teams (active) ∪ their own personal resources;
  admins see everything; a pending or rejected resource only to its author and its reviewers.
- Personal resources are active at once; team and organization ones wait for a review.
- A team review is decided by the team's tech lead, an organization review by a curator
  (`platform_curators` or admin). Nobody decides their own request.
- Resources synchronized from GitHub are edited in the repository, never on the platform.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Invalid
from kubbiai.platform.shared.domain.policy import Policy

KINDS = ("document", "skill", "instruction", "memory")
SCOPES = ("personal", "team", "organization")
STATUSES = ("active", "pending", "rejected", "archived")
SOURCES = ("upload", "editor", "github")
DESCRIPTION_CHARS = 300


@dataclass(frozen=True)
class Reader:
    """A person as knowledge sees them: their actor plus whether they curate the organization."""

    actor: Actor
    curator: bool = False

    @property
    def subject(self) -> str:
        return self.actor.subject

    def member_of(self, team_ids) -> bool:
        return any(self.actor.member_of(t) for t in team_ids if t is not None)

    def leads(self, team_id) -> bool:
        return self.actor.role(team_id) == "tech_lead"


@dataclass(frozen=True)
class RunScope:
    """Who a run acts for: the person who started it and the teams of its card or investigation."""

    subject: str
    team_ids: frozenset[int] = field(default_factory=frozenset)
    run_id: int | None = None


# Access tokens (ADR 0003): every indexed block carries the tokens of who may find it, and a search
# keeps only blocks sharing a token with the searcher, before any ranking.
ORG = "org"


def acl(resource: dict) -> list[str]:
    """Who finds a resource's blocks: `org`, `team:<id>` (each owning team) or `user:<owner>`."""
    if resource["scope"] == "organization":
        return [ORG]
    if resource["scope"] == "team":
        return [f"team:{t}" for t in teams_of(resource)]
    return [f"user:{resource['owner']}"]


def facets(resource: dict) -> list[str]:
    """Filter tokens of a resource's blocks (AND between filters, OR inside one)."""
    tags = [f"tag:{t}" for t in resource.get("tags") or []]
    return [
        f"res:{resource['id']}",
        f"kind:{resource['kind']}",
        f"scope:{resource['scope']}",
        f"source:{resource['source']}",
        *(f"team:{t}" for t in teams_of(resource)),
        *([f"product:{resource['product_id']}"] if resource.get("product_id") else []),
        *tags,
    ]


def principals(reader: Reader) -> list[str] | None:
    """The searcher's tokens; None for an admin (no access filter)."""
    if reader.actor.admin:
        return None
    return [ORG, f"user:{reader.subject}", *(f"team:{t}" for t in reader.actor.team_ids)]


def run_principals(run: RunScope) -> list[str]:
    """A run: organization ∪ the teams of its card or investigation ∪ its starter's personal."""
    return [ORG, f"user:{run.subject}", *(f"team:{t}" for t in sorted(run.team_ids))]


def seen_as(mine: list[str] | None, team_ids, personal: bool, subject: str) -> list[str]:
    """ "See as" for a retrieval test: only narrows what the tester already finds, never widens."""
    wanted = [ORG, *(f"team:{t}" for t in team_ids), *([f"user:{subject}"] if personal else [])]
    return wanted if mine is None else [t for t in wanted if t in mine]


def teams_of(resource: dict) -> list[int]:
    """A GitHub resource belongs to every team owning its repository; others to their one team."""
    return list(resource.get("team_ids") or ([resource["team_id"]] if resource.get("team_id") else []))


def validate(kind: str, title: str, description: str | None, scope: str, team_id) -> None:
    if kind not in KINDS:
        raise Invalid("invalid_kind")
    if scope not in SCOPES:
        raise Invalid("invalid_scope")
    if not title.strip():
        raise Invalid("title_required")
    if kind == "skill" and not (description or "").strip():
        raise Invalid("description_required")
    if description and len(description) > DESCRIPTION_CHARS:
        raise Invalid("description_too_long")
    if (scope == "team") != (team_id is not None):
        raise Invalid("team_required" if scope == "team" else "team_not_allowed")


MAX_TAGS, MAX_META_KEYS = 20, 30
_TAG = re.compile(r"[\w][\w .:/-]{0,39}")


def labels(tags, metadata) -> tuple[list[str], dict]:
    """Tags (≤ 20, short) and free metadata ({key: text | [text]}, ≤ 30 keys) of a resource."""
    tags = list(dict.fromkeys(t.strip().lower() for t in tags or [] if t and t.strip()))
    if len(tags) > MAX_TAGS or not all(_TAG.fullmatch(t) for t in tags):
        raise Invalid("invalid_tags")
    metadata = dict(metadata or {})
    if len(metadata) > MAX_META_KEYS:
        raise Invalid("invalid_metadata")
    for key, value in metadata.items():
        values = value if isinstance(value, list) else [value]
        if not _TAG.fullmatch(str(key)) or not all(isinstance(v, str) and len(v) <= 300 for v in values):
            raise Invalid("invalid_metadata")
    return tags, metadata


def reviewers_can(reader: Reader, review: dict) -> bool:
    """The tech lead of the team for a team review, a curator for an organization review, and the
    owner for a memory the AI proposed in their personal scope (docs/memory.md)."""
    if review["to_scope"] == "personal":
        return bool(review.get("reviewer")) and review.get("reviewer") == reader.subject
    if review["to_scope"] == "team":
        return reader.leads(review["team_id"])
    return review["to_scope"] == "organization" and (reader.curator or reader.actor.admin)


def can_decide(reader: Reader, review: dict) -> bool:
    return (
        review["status"] == "pending"
        and review["requested_by"] != reader.subject
        and reviewers_can(reader, review)
    )


def visible(reader: Reader, resource: dict, pending_reviews: list[dict] = ()) -> bool:
    """`pending_reviews` are the resource's open reviews: their reviewers may read it."""
    if reader.actor.admin or resource["owner"] == reader.subject:
        return True
    if any(reviewers_can(reader, r) for r in pending_reviews):
        return True
    if resource["status"] in ("pending", "rejected"):
        return False
    if resource["scope"] == "personal":
        return False
    if resource["scope"] == "team":
        return reader.member_of(teams_of(resource))
    return True


def searchable(reader: Reader, resource: dict) -> bool:
    """What the search ranks: only active resources the person may see (filter before ranking)."""
    return resource["status"] == "active" and visible(reader, resource)


def visible_to_run(resource: dict, run: RunScope) -> bool:
    """A run sees organization ∪ the teams of its card or investigation ∪ its starter's personal."""
    if resource["status"] != "active":
        return False
    if resource["scope"] == "personal":
        return resource["owner"] == run.subject
    if resource["scope"] == "team":
        return any(t in run.team_ids for t in teams_of(resource))
    return True


def needs_review(scope: str) -> bool:
    return scope != "personal"


def _editable(reader: Reader, resource: dict) -> bool:
    if resource["source"] == "github" or resource["status"] in ("archived", "rejected"):
        return False
    if resource["scope"] == "personal":
        return resource["owner"] == reader.subject
    if resource["scope"] == "team":
        return reader.member_of(teams_of(resource))
    return resource["owner"] == reader.subject or reader.curator or reader.actor.admin


def _archivable(reader: Reader, resource: dict) -> bool:
    if resource["source"] == "github" or resource["status"] == "archived":
        return False
    if resource["owner"] == reader.subject or reader.actor.admin:
        return True
    if resource["scope"] == "team":
        return any(reader.leads(t) for t in teams_of(resource))
    return resource["scope"] == "organization" and reader.curator


def _promotable(reader: Reader, resource: dict) -> bool:
    if resource["source"] == "github" or resource["status"] != "active":
        return False
    if resource["scope"] == "personal":
        return resource["owner"] == reader.subject
    return resource["scope"] == "team" and reader.member_of(teams_of(resource))


def _meta_editable(reader: Reader, resource: dict) -> bool:
    """In-place metadata edits bypass review, so shared scopes require a reviewer."""
    if resource["source"] == "github" or resource["status"] in ("archived", "rejected"):
        return False
    if resource["scope"] == "personal":
        return resource["owner"] == reader.subject
    if resource["scope"] == "team":
        return reader.actor.admin or any(reader.leads(t) for t in teams_of(resource))
    return reader.curator or reader.actor.admin


class KnowledgePolicy(Policy):
    rules = {
        "resource.edit": lambda reader, resource: _editable(reader, resource),
        "resource.edit_meta": lambda reader, resource: _meta_editable(reader, resource),
        "resource.archive": lambda reader, resource: _archivable(reader, resource),
        "resource.promote": lambda reader, resource: _promotable(reader, resource),
        "review.decide": lambda reader, review: can_decide(reader, review),
    }


policy = KnowledgePolicy()


def allowed_actions(reader: Reader, resource: dict) -> list[str]:
    return [
        action
        for action, rule in (
            ("new_version", "resource.edit"),
            ("promote", "resource.promote"),
            ("archive", "resource.archive"),
        )
        if policy.can(reader, rule, resource)
    ]


def promotion(reader: Reader, resource: dict, to_scope: str, team_id) -> dict:
    """The review a promotion opens: personal → team (one of the owner's teams) or team → organization."""
    if resource["source"] == "github":
        raise Conflict("managed_by_github")
    if (resource["scope"], to_scope) not in (("personal", "team"), ("team", "organization")):
        raise Invalid("invalid_promotion")
    if to_scope == "team" and not reader.actor.member_of(team_id):
        raise Invalid("not_a_team_member")
    return {
        "from_scope": resource["scope"],
        "to_scope": to_scope,
        "team_id": team_id if to_scope == "team" else None,
    }
