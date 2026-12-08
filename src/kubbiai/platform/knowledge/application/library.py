"""Library use cases: create, version, promote, archive and review knowledge resources.

Every change is one unit of work with its audit event and, when there is content to process, the
`knowledge.ingest` event that hands it to the worker. Versions are immutable: an edit is a new
version; a review decides on one version.
"""

from __future__ import annotations

import hashlib

from kubbiai.platform.knowledge.application.ports import ObjectStorage, Teams
from kubbiai.platform.knowledge.domain.access import (
    Reader,
    allowed_actions,
    can_decide,
    labels,
    needs_review,
    policy,
    promotion,
    reviewers_can,
    teams_of,
    validate,
    visible,
)
from kubbiai.platform.knowledge.domain.formats import MARKDOWN, MAX_BYTES, normalize, sniff
from kubbiai.platform.knowledge.domain.guards import check_content, find_unsafe_unicode
from kubbiai.platform.knowledge.domain.ranking import plain
from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.events import KNOWLEDGE_INGEST, DomainEvent, notification
from kubbiai.platform.shared.domain.time import iso


def person_view(people, subject):
    return people.view(subject) if people is not None and subject else None


def resource_view(resource: dict, people=None) -> dict:
    return {
        **{
            k: resource[k]
            for k in ("id", "kind", "title", "description", "scope", "team_id", "owner", "status")
        },
        "owner_person": person_view(people, resource["owner"]),
        "team_ids": teams_of(resource),
        "product_id": resource.get("product_id"),
        "tags": list(resource.get("tags") or []),
        "metadata": dict(resource.get("meta") or {}),
        **{k: resource[k] for k in ("source", "source_ref", "current_version")},
        "created_at": iso(resource["created_at"]),
        "updated_at": iso(resource["updated_at"]),
    }


def version_view(version: dict, people=None, *, content=True) -> dict:
    view = {
        "number": version["number"],
        "status": version["status"],
        "media_type": version["media_type"],
        "sha256": version["sha256"],
        "author": version["author"],
        "author_person": person_view(people, version["author"]),
        "source_ref": version["source_ref"],
        "summary": version.get("summary"),
        "warnings": list(version.get("warnings") or []),
        "pipeline": version.get("pipeline"),
        "created_at": iso(version["created_at"]),
    }
    if content:
        view.update(content_md=version["content_md"], outline=version["outline"])
    return view


def review_view(review: dict, title: str | None = None, people=None, kind: str | None = None) -> dict:
    return {
        **{k: review[k] for k in ("id", "resource_id", "version", "from_scope", "to_scope", "team_id")},
        "kind": kind,
        **{k: review[k] for k in ("requested_by", "status", "decided_by", "comment")},
        "requested_by_person": person_view(people, review["requested_by"]),
        "decided_by_person": person_view(people, review["decided_by"]),
        "title": title,
        "created_at": iso(review["created_at"]),
        "decided_at": iso(review["decided_at"]),
    }


PAGE, MAX_PAGE = 50, 200
# Who asks for the review of what the AI proposed after a turn (docs/memory.md): never a person, so
# every human reviewer may decide it and nobody is notified of the outcome.
AI_REQUESTER = "kubbiai:"


class Library:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, outbox: Outbox, storage: ObjectStorage, curators):
        self.uow, self.repo, self.audit, self.outbox, self.storage = uow, repo, audit, outbox, storage
        self.curators = frozenset(curators)
        self.teams: Teams | None = None  # identity: team(id), team_subjects(team_id, roles)
        self.products = None  # work: product(id) → {"id", "team_id", "name"} | None (docs/memory.md)

    def reader(self, actor: Actor) -> Reader:
        return Reader(actor, curator=actor.subject in self.curators)

    def people(self):
        """Display name, login and photo of whoever appears in a response (never e-mail or teams)."""
        return self.teams.directory() if self.teams is not None else None

    # Reading -----------------------------------------------------------------------------

    def visible_resource(self, reader: Reader, resource_id: int) -> dict:
        resource = self.repo.resource(resource_id)
        pending = self.repo.pending_reviews([resource_id]).get(resource_id, []) if resource else []
        if resource is None or not visible(reader, resource, pending):
            raise NotFound("resource_not_found")
        return resource

    def _sees_pending(self, reader: Reader, resource: dict, version: dict, reviews: list[dict]) -> bool:
        if (
            version["status"] in ("approved", "processing")
            or reader.actor.admin
            or resource["owner"] == reader.subject
        ):
            return True
        if version["author"] == reader.subject:
            return True
        return any(r["version"] == version["number"] and reviewers_can(reader, r) for r in reviews)

    def detail(self, actor: Actor, resource_id: int) -> dict:
        reader = self.reader(actor)
        resource = self.visible_resource(reader, resource_id)
        reviews = self.repo.resource_reviews(resource_id)
        versions = [
            v for v in self.repo.versions(resource_id) if self._sees_pending(reader, resource, v, reviews)
        ]
        current = self.repo.version(resource_id, resource["current_version"])
        ingestion = self.repo.ingestion(resource_id)
        people = self.people()
        return {
            **resource_view(resource, people),
            "version": version_view(current, people) if current else None,
            "versions": [version_view(v, people, content=False) for v in versions],
            "reviews": [review_view(r, people=people) for r in reviews],
            "allowed_actions": allowed_actions(reader, resource),
            "ingestion": self._ingestion_view(ingestion),
        }

    def version(self, actor: Actor, resource_id: int, number: int) -> dict:
        reader = self.reader(actor)
        resource = self.visible_resource(reader, resource_id)
        found = self.repo.version(resource_id, number)
        if found is None or not self._sees_pending(
            reader, resource, found, self.repo.resource_reviews(resource_id)
        ):
            raise NotFound("version_not_found")
        return {"resource_id": resource_id, **version_view(found, self.people())}

    def list(
        self,
        actor: Actor,
        *,
        kind=None,
        scope=None,
        team_id=None,
        status=None,
        q=None,
        limit=None,
        offset=None,
    ) -> dict:
        reader = self.reader(actor)
        rows = [
            r
            # Memories have their own screen (docs/memory.md): the Library lists them only when asked.
            for r in self.repo.resources(
                kind=kind, scope=scope, status=status, exclude_kind=None if kind else "memory"
            )
            if team_id is None or team_id in teams_of(r)
        ]
        pending = self.repo.pending_reviews([r["id"] for r in rows if r["status"] in ("pending", "rejected")])
        needle = plain(q or "").strip()
        people = self.people()
        result = [
            resource_view(r, people)
            for r in rows
            if visible(reader, r, pending.get(r["id"], []))
            and (not needle or needle in plain(r["title"] + " " + (r["description"] or "")))
        ]
        # A page at a time: a library with thousands of documents never goes to the browser whole.
        size = min(max(int(limit or PAGE), 1), MAX_PAGE)
        start = max(int(offset or 0), 0)
        page = result[start : start + size]
        following = start + size if start + size < len(result) else None
        return {"data": page, "total": len(result), "next_offset": following}

    @staticmethod
    def _ingestion_view(row: dict | None) -> dict | None:
        if row is None:
            return None
        return {
            "resource_id": row["resource_id"],
            "version": row["version"],
            "status": row["status"],
            "reason": row["reason"],
            "updated_at": iso(row["updated_at"]),
        }

    def ingestion(self, actor: Actor, resource_id: int) -> dict:
        self.visible_resource(self.reader(actor), resource_id)
        found = self._ingestion_view(self.repo.ingestion(resource_id))
        if found is None:
            raise NotFound("ingestion_not_found")
        return found

    # Content -----------------------------------------------------------------------------

    def _content(self, content_md: str | None, file: bytes | None, filename: str, *, kind: str) -> dict:
        """What a new version stores: editor Markdown (checked now) or an uploaded file (the worker
        converts and checks it)."""
        if content_md is not None:
            text = normalize(content_md)
            refusal = check_content(text, kind)
            if refusal:
                raise Invalid(refusal)
            return {
                "content_md": text,
                "media_type": MARKDOWN,
                "sha256": hashlib.sha256(text.encode()).hexdigest(),
                "original": None,
                "source": "editor",
            }
        if not file:
            raise Invalid("content_required")
        if len(file) > MAX_BYTES:
            raise Invalid("too_large")
        media_type = sniff(file, filename)
        if media_type is None:
            raise Invalid("unsupported_type")
        return {
            "content_md": "",
            "media_type": media_type,
            "sha256": hashlib.sha256(file).hexdigest(),
            "original": file,
            "source": "upload",
        }

    def _store_original(self, resource_id: int, number: int, content: dict) -> str | None:
        if content["original"] is None:
            return None
        key = f"knowledge/{resource_id}/{number}/{content['sha256']}"
        self.storage.put(key, content["original"])
        return key

    def _add_version(self, tx, resource_id, number, content, author, *, original=None, source_ref=None):
        self.repo.insert_version(
            tx,
            {
                "resource_id": resource_id,
                "number": number,
                "status": "processing",
                "content_md": content["content_md"],
                "original_object": original,
                "media_type": content["media_type"],
                "sha256": content["sha256"],
                "author": author,
                "outline": [],
                "source_ref": source_ref,
            },
        )
        self.repo.set_ingestion(tx, resource_id, number, "queued")
        self.outbox.publish(
            tx, DomainEvent(KNOWLEDGE_INGEST, {"resource_id": resource_id, "version": number})
        )

    def _notify_reviewers(self, tx, review: dict, title: str, actor: str):
        if review["to_scope"] == "personal":
            people = [review["reviewer"]] if review.get("reviewer") else []
        elif review["to_scope"] == "team":
            people = self.teams.team_subjects(review["team_id"], ("tech_lead",))
        else:
            people = list(self.curators)
        self.outbox.publish(
            tx, notification(people, f"Revisão de conhecimento: {title}", review["to_scope"], skip=actor)
        )

    @staticmethod
    def _check_header_text(title: str, description: str | None) -> None:
        for field_text in (title, description or ""):
            bad = find_unsafe_unicode(field_text)
            if bad:
                raise Invalid(f"unsafe_unicode:line:{bad[0]}:{bad[1]}")

    def product_of(self, product_id, team_id) -> int | None:
        """A team resource may be about one product of that team (docs/memory.md)."""
        if product_id is None:
            return None
        product = self.products(product_id) if self.products is not None else None
        if product is None:
            raise NotFound("product_not_found")
        if team_id is None or product.get("team_id") != team_id:
            raise Invalid("product_not_in_team")
        return product["id"]

    def create(
        self,
        actor: Actor,
        values: dict,
        *,
        file: bytes | None = None,
        filename: str = "",
        after=None,
    ) -> dict:
        """`after(tx, resource_id)` adds what a kind keeps beside the resource (a memory's row)."""
        kind, title, scope, team_id = values["kind"], values["title"], values["scope"], values.get("team_id")
        validate(kind, title, values.get("description"), scope, team_id)
        self._check_header_text(title, values.get("description"))
        tags, meta = labels(values.get("tags"), values.get("metadata"))
        if scope == "team" and (self.teams.team(team_id) is None or not actor.member_of(team_id)):
            raise Forbidden("not_a_team_member")
        product_id = self.product_of(values.get("product_id"), team_id if scope == "team" else None)
        content = self._content(values.get("content_md"), file, filename, kind=kind)
        with self.uow.begin() as tx:
            resource_id = self.repo.insert_resource(
                tx,
                {
                    "kind": kind,
                    "title": title.strip()[:200],
                    "description": values.get("description"),
                    "scope": scope,
                    "team_id": team_id,
                    "team_ids": [team_id] if team_id else [],
                    "product_id": product_id,
                    "owner": actor.subject,
                    "status": "pending" if needs_review(scope) else "active",
                    "source": content["source"],
                    "current_version": 1,
                    "tags": tags,
                    "meta": meta,
                },
            )
            original = self._store_original(resource_id, 1, content)
            self._add_version(tx, resource_id, 1, content, actor.subject, original=original)
            if after is not None:
                after(tx, resource_id)
            if needs_review(scope):
                review = {
                    "resource_id": resource_id,
                    "version": 1,
                    "from_scope": None,
                    "to_scope": scope,
                    "team_id": team_id,
                    "requested_by": actor.subject,
                }
                self.repo.insert_review(tx, review)
                self._notify_reviewers(tx, review, title, actor.subject)
            self.audit.record(
                tx, actor.subject, "knowledge_created", {"resource_id": resource_id, "scope": scope}
            )
        return self.detail(actor, resource_id)

    def update_meta(self, actor: Actor, resource_id: int, values: dict) -> dict:
        """Updates title, description or tags of an editable resource (ADR 0018)."""
        reader = self.reader(actor)
        resource = self.visible_resource(reader, resource_id)
        if resource["source"] == "github":
            raise Conflict("managed_by_github")
        policy.require(reader, "resource.edit_meta", resource)
        title = values["title"] if "title" in values else resource["title"]
        description = values["description"] if "description" in values else resource["description"]
        tags_raw = values["tags"] if "tags" in values else resource.get("tags") or []
        validate(resource["kind"], title, description, resource["scope"], resource["team_id"])
        self._check_header_text(title, description)
        tags, _ = labels(tags_raw, resource.get("meta") or {})
        changes = {
            "title": title.strip()[:200],
            "description": description.strip()
            if isinstance(description, str) and description.strip()
            else None,
            "tags": tags,
        }
        with self.uow.begin() as tx:
            self.repo.update_resource(tx, resource_id, **changes)
            self.repo.refresh_index(tx, resource_id)
            self.audit.record(
                tx, actor.subject, "knowledge_updated", {"resource_id": resource_id, "fields": list(values)}
            )
        return self.detail(actor, resource_id)

    def new_version(self, actor: Actor, resource_id: int, *, content_md=None, file=None, filename="") -> dict:
        reader = self.reader(actor)
        resource = self.visible_resource(reader, resource_id)
        if resource["source"] == "github":
            raise Conflict("managed_by_github")
        policy.require(reader, "resource.edit", resource)
        content = self._content(content_md, file, filename, kind=resource["kind"])
        current = self.repo.version(resource_id, resource["current_version"])
        if current is not None and current["sha256"] == content["sha256"]:
            raise Conflict("no_changes")
        with self.uow.begin() as tx:
            number = self.repo.next_number(tx, resource_id)
            original = self._store_original(resource_id, number, content)
            self._add_version(tx, resource_id, number, content, actor.subject, original=original)
            if needs_review(resource["scope"]):
                review = {
                    "resource_id": resource_id,
                    "version": number,
                    "from_scope": resource["scope"],
                    "to_scope": resource["scope"],
                    "team_id": resource["team_id"],
                    "requested_by": actor.subject,
                }
                self.repo.insert_review(tx, review)
                self._notify_reviewers(tx, review, resource["title"], actor.subject)
            self.audit.record(
                tx, actor.subject, "knowledge_version", {"resource_id": resource_id, "version": number}
            )
        return self.detail(actor, resource_id)

    def promote(self, actor: Actor, resource_id: int, to_scope: str, team_id) -> dict:
        reader = self.reader(actor)
        resource = self.visible_resource(reader, resource_id)
        review = promotion(reader, resource, to_scope, team_id)
        policy.require(reader, "resource.promote", resource)
        if any(
            r["to_scope"] != r["from_scope"]
            for r in self.repo.pending_reviews([resource_id]).get(resource_id, [])
        ):
            raise Conflict("promotion_pending")
        review.update(
            resource_id=resource_id, version=resource["current_version"], requested_by=actor.subject
        )
        with self.uow.begin() as tx:
            review_id = self.repo.insert_review(tx, review)
            self._notify_reviewers(tx, review, resource["title"], actor.subject)
            self.audit.record(
                tx, actor.subject, "knowledge_promotion", {"resource_id": resource_id, "to": to_scope}
            )
        return review_view(self.repo.review(review_id), resource["title"], self.people())

    def archive(self, actor: Actor, resource_id: int) -> dict:
        reader = self.reader(actor)
        resource = self.visible_resource(reader, resource_id)
        if resource["source"] == "github":
            raise Conflict("managed_by_github")
        policy.require(reader, "resource.archive", resource)
        with self.uow.begin() as tx:
            self.repo.update_resource(tx, resource_id, status="archived")
            self.repo.refresh_index(tx, resource_id)
            self.audit.record(tx, actor.subject, "knowledge_archived", {"resource_id": resource_id})
        return self.detail(actor, resource_id)

    # Reviews -----------------------------------------------------------------------------

    def reviews(self, actor: Actor, status=None) -> dict:
        reader = self.reader(actor)
        rows = [
            r
            for r in self.repo.reviews(status)
            if r["requested_by"] == actor.subject or reviewers_can(reader, r) or actor.admin
        ]
        found = {r["resource_id"]: self.repo.resource(r["resource_id"]) or {} for r in rows}
        people = self.people()
        return {
            "data": [
                {
                    **review_view(
                        r, found[r["resource_id"]].get("title"), people, found[r["resource_id"]].get("kind")
                    ),
                    "can_decide": can_decide(reader, r),
                }
                for r in rows
            ]
        }

    def decide(self, actor: Actor, review_id: int, approve: bool, comment: str | None) -> dict:
        reader = self.reader(actor)
        review = self.repo.review(review_id)
        if review is None or not (review["requested_by"] == actor.subject or reviewers_can(reader, review)):
            raise NotFound("review_not_found")
        if review["requested_by"] == actor.subject:
            raise Forbidden("own_request")
        policy.require(reader, "review.decide", review)
        resource = self.repo.resource(review["resource_id"])
        ingestion = self.repo.ingestion(resource["id"], review["version"])
        if approve and (ingestion is None or ingestion["status"] != "ready"):
            raise Conflict("ingestion_not_ready")
        with self.uow.begin() as tx:
            self.repo.decide(tx, review_id, "approved" if approve else "rejected", actor.subject, comment)
            if approve:
                self._approved(tx, resource, review)
            else:
                self._rejected(tx, resource, review)
            self.audit.record(
                tx,
                actor.subject,
                "knowledge_review_" + ("approved" if approve else "rejected"),
                {"review_id": review_id, "resource_id": resource["id"]},
            )
            if not review["requested_by"].startswith(AI_REQUESTER):
                self.outbox.publish(
                    tx,
                    notification(
                        [review["requested_by"]],
                        f"{resource['title']}: revisão " + ("aprovada" if approve else "recusada"),
                        comment or "",
                    ),
                )
        return review_view(self.repo.review(review_id), resource["title"], self.people())

    def _approved(self, tx, resource: dict, review: dict):
        values = {"status": "active"}
        if review["from_scope"] not in (None, review["to_scope"]):
            # Promotion: the resource now lives in the wider scope.
            team_id = review["team_id"] if review["to_scope"] == "team" else None
            values.update(scope=review["to_scope"], team_id=team_id, team_ids=[team_id] if team_id else [])
        else:
            self.repo.set_version(tx, resource["id"], review["version"], status="approved")
            values["current_version"] = max(
                review["version"], resource["current_version"] if resource["status"] == "active" else 0
            )
        self.repo.update_resource(tx, resource["id"], **values)
        self.repo.refresh_index(tx, resource["id"])

    def _rejected(self, tx, resource: dict, review: dict):
        if review["from_scope"] in (None, review["to_scope"]):
            self.repo.set_version(tx, resource["id"], review["version"], status="rejected")
        if resource["status"] == "pending":
            self.repo.update_resource(tx, resource["id"], status="rejected")
        self.repo.refresh_index(tx, resource["id"])
