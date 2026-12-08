"""Around an item: comments with structured mentions, watchers, typed links, attachments and the
history. Nobody learns about an item they cannot see: mentions, notifications and links stop at
the item's visibility."""

from __future__ import annotations

import hashlib
import time
import uuid

from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.items import ItemService
from kubbiai.platform.work.application.ports import ObjectStorage
from kubbiai.platform.work.domain import links as link_rules
from kubbiai.platform.work.domain.items import change_view
from kubbiai.platform.work.domain.mentions import mentions
from kubbiai.platform.work.domain.policy import policy

MAX_ATTACHMENT = 20 * 1024 * 1024
MAX_COMMENT = 20_000
HISTORY_PAGE = 100
SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
)


def media_type(content: bytes) -> str:
    """From the bytes, never from the name or the browser: a short allowlist, else binary."""
    for signature, kind in SIGNATURES:
        if content.startswith(signature):
            return kind
    try:
        content[:65536].decode("utf-8")
    except UnicodeDecodeError:
        return "application/octet-stream"
    return "text/plain"


class Collaboration:
    def __init__(self, uow: UnitOfWork, items: ItemService, audit: Audit, storage: ObjectStorage):
        self.uow, self.items, self.repo, self.audit, self.storage = uow, items, items.repo, audit, storage
        self.sla = None  # Sla: clocks shown on the item page

    def _people(self):
        return self.items.teams.directory()

    # Comments ----------------------------------------------------------------------------

    def comment_view(self, comment: dict, people) -> dict:
        deleted = comment["deleted_at"] is not None
        return {
            "id": comment["id"],
            "author": comment["author"],
            "author_person": people.view(comment["author"]),
            "body_md": "" if deleted else comment["body_md"],
            "mentions": [] if deleted else [people.view(s) for s in comment["mentions"]],
            "created_at": iso(comment["created_at"]),
            "edited_at": iso(comment["edited_at"]),
            "deleted": deleted,
        }

    def comments(self, actor: Actor, key: str) -> dict:
        item = self.items.visible(actor, key)
        people = self._people()
        return {"data": [self.comment_view(c, people) for c in self.repo.comments(item["id"])]}

    @staticmethod
    def _body(body: str) -> str:
        text = (body or "").strip()
        if not 1 <= len(text) <= MAX_COMMENT:
            raise Invalid("invalid_comment")
        return text

    def _mentioned(self, item, body) -> list[str]:
        """Mentioned people who can see the item; the others are left out silently."""
        return [s for s in mentions(body) if self.items.can_view(s, item)]

    def add_comment(self, actor: Actor, key: str, body: str, *, also=(), origin: dict | None = None) -> dict:
        """`also`: people told besides the watchers (the reviewers of a pipeline card)."""
        item = self.items.visible(actor, key)
        text = self._body(body)
        mentioned = self._mentioned(item, text)
        with self.uow.begin() as tx:
            comment_id = self.repo.add_comment(tx, item["id"], actor.subject, text, mentioned)
            # The pipeline timeline keeps showing comments.
            self.audit.record(tx, actor.subject, "comment", {"body": text}, card_id=item["id"])
            self.repo.watch(tx, item["id"], actor.subject, "commenter")
            for subject in mentioned:
                self.repo.watch(tx, item["id"], subject, "mention")
            if mentioned:
                self.items.notify(
                    tx,
                    mentioned,
                    item,
                    f"Você foi mencionado em {item['key']}",
                    text[:500],
                    skip=actor.subject,
                )
            others = [s for s in [*self.items.watcher_subjects(item, tx), *also] if s not in mentioned]
            self.items.notify(
                tx, others, item, f"Comentário em {item['key']}", text[:500], skip=actor.subject
            )
            self.items.emit(tx, item["id"], "comment_added", actor.subject, origin)
        return self.comment_view(self.repo.comment(comment_id), self._people())

    def _own_comment(self, actor: Actor, comment_id: int, rule: str) -> tuple[dict, dict]:
        comment = self.repo.comment(comment_id)
        item = self.repo.item(comment["card_id"]) if comment else None
        if comment is None or item is None or not policy.can(actor, "item.view", item):
            raise NotFound("comment_not_found")
        if comment["deleted_at"] is not None:
            raise Conflict("comment_deleted")
        policy.require(actor, rule, comment)
        return comment, item

    def edit_comment(self, actor: Actor, comment_id: int, body: str) -> dict:
        comment, item = self._own_comment(actor, comment_id, "comment.edit")
        text = self._body(body)
        mentioned = self._mentioned(item, text)
        added = [s for s in mentioned if s not in comment["mentions"]]
        with self.uow.begin() as tx:
            self.repo.update_comment(tx, comment_id, body_md=text, mentions=mentioned, edited_at=time.time())
            for subject in added:
                self.repo.watch(tx, item["id"], subject, "mention")
            if added:
                self.items.notify(
                    tx, added, item, f"Você foi mencionado em {item['key']}", text[:500], skip=actor.subject
                )
        return self.comment_view(self.repo.comment(comment_id), self._people())

    def delete_comment(self, actor: Actor, comment_id: int) -> dict:
        comment, item = self._own_comment(actor, comment_id, "comment.delete")
        with self.uow.begin() as tx:
            self.repo.update_comment(tx, comment_id, deleted_at=time.time(), body_md="", mentions=[])
            self.audit.record(
                tx, actor.subject, "comment_deleted", {"comment_id": comment_id}, card_id=item["id"]
            )
        return {"id": comment_id, "deleted": True}

    # Watchers ----------------------------------------------------------------------------

    def watchers(self, actor: Actor, key: str) -> dict:
        item = self.items.visible(actor, key)
        people = self._people()
        rows = self.repo.watchers(item["id"])
        return {
            "data": [{**people.view(w["subject"]), "reason": w["reason"]} for w in rows],
            "watching": any(w["subject"] == actor.subject for w in rows),
        }

    def watch(self, actor: Actor, key: str, on: bool) -> dict:
        item = self.items.visible(actor, key)
        with self.uow.begin() as tx:
            if on:
                self.repo.watch(tx, item["id"], actor.subject, "manual")
            else:
                self.repo.unwatch(tx, item["id"], actor.subject)
        return self.watchers(actor, key)

    # Links -------------------------------------------------------------------------------

    def links(self, actor: Actor, key: str) -> dict:
        item = self.items.visible(actor, key)
        rows = self.repo.links(item["id"])
        others = self.repo.items([link_rules.describe(r, item["id"])[1] for r in rows])
        result = []
        for link in rows:
            label, other_id = link_rules.describe(link, item["id"])
            other = others.get(other_id)
            # A link to an item this person cannot see is not shown at all.
            if other is None or not policy.can(actor, "item.view", other):
                continue
            result.append(
                {
                    "id": link["id"],
                    "type": link["link_type"],
                    "direction": "outward" if link["source_id"] == item["id"] else "inward",
                    "label": label,
                    "key": other["key"],
                    "title": other["title"],
                    "status": other["status"],
                    "type_key": other["type_key"],
                }
            )
        return {"data": result}

    def add_link(self, actor: Actor, key: str, link_type: str, target_key: str, direction: str) -> dict:
        item = self.items.visible(actor, key)
        policy.require(actor, "item.edit", item)
        other = self.items.visible(actor, target_key)
        source, target = link_rules.oriented(link_type, direction, item["id"], other["id"])
        with self.uow.begin() as tx:
            self.repo.add_link(tx, source, target, link_type, actor.subject)
            change = {
                "field": "links",
                "old": None,
                "new": {"type": link_type, "direction": direction, "key": other["key"]},
            }
            self.repo.add_changes(tx, item["id"], actor.subject, "ui", uuid.uuid4().hex, [change])
        return self.links(actor, key)

    def delete_link(self, actor: Actor, link_id: int) -> dict:
        link = self.repo.link(link_id)
        ends = self.repo.items([link["source_id"], link["target_id"]]) if link else {}
        visible = [i for i in ends.values() if policy.can(actor, "item.view", i)]
        if link is None or len(visible) != len(ends):
            raise NotFound("link_not_found")
        if not any(policy.can(actor, "item.edit", i) for i in visible):
            raise Forbidden()
        with self.uow.begin() as tx:
            self.repo.delete_link(tx, link_id)
        return {"id": link_id, "deleted": True}

    # Attachments -------------------------------------------------------------------------

    def attachment_view(self, row: dict, people) -> dict:
        return {
            "id": row["id"],
            "filename": row["filename"],
            "media_type": row["media_type"],
            "size": row["size"],
            "sha256": row["sha256"],
            "uploaded_by": row["uploaded_by"],
            "uploaded_by_person": people.view(row["uploaded_by"]),
            "created_at": iso(row["created_at"]),
        }

    def attachments(self, actor: Actor, key: str) -> dict:
        item = self.items.visible(actor, key)
        people = self._people()
        return {"data": [self.attachment_view(a, people) for a in self.repo.attachments(item["id"])]}

    def add_attachment(self, actor: Actor, key: str, filename: str, content: bytes) -> dict:
        item = self.items.visible(actor, key)
        policy.require(actor, "item.edit", item)
        if not content:
            raise Invalid("file_required")
        if len(content) > MAX_ATTACHMENT:
            raise Invalid("too_large")
        name = (filename or "anexo").replace("/", "_").replace("\\", "_").strip()[:255] or "anexo"
        digest = hashlib.sha256(content).hexdigest()
        object_key = f"work/{item['id']}/{uuid.uuid4().hex}"
        self.storage.put(object_key, content)
        with self.uow.begin() as tx:
            attachment_id = self.repo.add_attachment(
                tx,
                {
                    "card_id": item["id"],
                    "object_key": object_key,
                    "filename": name,
                    "media_type": media_type(content),
                    "size": len(content),
                    "sha256": digest,
                    "uploaded_by": actor.subject,
                },
            )
            change = {"field": "attachments", "old": None, "new": name}
            self.repo.add_changes(tx, item["id"], actor.subject, "ui", uuid.uuid4().hex, [change])
        return self.attachment_view(self.repo.attachment(attachment_id), self._people())

    def _attachment(self, actor: Actor, attachment_id: int) -> tuple[dict, dict]:
        row = self.repo.attachment(attachment_id)
        item = self.repo.item(row["card_id"]) if row else None
        if row is None or item is None or not policy.can(actor, "item.view", item):
            raise NotFound("attachment_not_found")
        return row, item

    def download(self, actor: Actor, attachment_id: int) -> tuple[dict, bytes]:
        row, _item = self._attachment(actor, attachment_id)
        return row, self.storage.get(row["object_key"])

    def delete_attachment(self, actor: Actor, attachment_id: int) -> dict:
        row, item = self._attachment(actor, attachment_id)
        if not (actor.admin or row["uploaded_by"] == actor.subject):
            raise Forbidden()
        with self.uow.begin() as tx:
            self.repo.delete_attachment(tx, attachment_id)
            change = {"field": "attachments", "old": row["filename"], "new": None}
            self.repo.add_changes(tx, item["id"], actor.subject, "ui", uuid.uuid4().hex, [change])
        self.storage.delete(row["object_key"])
        return {"id": attachment_id, "deleted": True}

    # History -----------------------------------------------------------------------------

    def history(self, actor: Actor, key: str, cursor: str | None = None) -> dict:
        item = self.items.visible(actor, key)
        if cursor is not None and not cursor.isdigit():
            raise Invalid("invalid_cursor")
        rows = self.repo.changes(item["id"], int(cursor) if cursor else None, HISTORY_PAGE + 1)
        people = self._people()
        page = rows[:HISTORY_PAGE]
        return {
            "changes": [
                {
                    **change_view({"field": r["field"], "old": r["old"], "new": r["new"]}),
                    "id": r["id"],
                    "batch_id": r["batch_id"],
                    "actor": r["actor"],
                    "actor_person": people.view(r["actor"]),
                    "source": r["source"],
                    "at": iso(r["created_at"]),
                }
                for r in page
            ],
            "periods": [
                {
                    "dimension": p["dimension"],
                    "value": p["value"],
                    "started_at": iso(p["started_at"]),
                    "ended_at": iso(p["ended_at"]),
                }
                for p in self.repo.periods(item["id"])
            ],
            "next_cursor": str(page[-1]["id"]) if len(rows) > HISTORY_PAGE else None,
        }

    # Detail ------------------------------------------------------------------------------

    def detail(self, actor: Actor, key: str) -> dict:
        """Everything the item page shows, for this person."""
        item = self.items.visible(actor, key)
        view = self.items.view(item, actor)
        ctx = self.items.context(self.repo.children(item["id"]), actor)
        children = [self.items.summary(c, ctx) for c in self.repo.children(item["id"])]
        watchers = self.watchers(actor, key)
        pipeline = None
        if item.get("pipeline"):
            flow = self.items.pipeline
            pipeline = {
                "stage": item["stage"],
                "status_detail": item["status_detail"],
                "pr_url": item["pr_url"],
                "release_approved": item["release_approved"],
                "allowed_actions": flow.actions_for(actor, item),
                "card": f"/cards/{item['key']}",
            }
        return {
            **view,
            "description_md": item["requirement"],
            "children": [
                c for c in children if policy.can(actor, "item.view", {**c, "requester": c["reporter"]})
            ],
            "links": self.links(actor, key)["data"],
            "watchers": watchers["data"],
            "watching": watchers["watching"],
            "transitions": self.items.transitions(actor, item),
            "attachments": self.attachments(actor, key)["data"],
            "pipeline_info": pipeline,
            "sla": self.sla.of_item(item) if self.sla else [],
            # The alert that opened the item, when a source did (ADR 0009).
            "origin": self.sla.origin_of(item) if self.sla else None,
            "intake": item.get("intake"),
            "can_edit": policy.can(actor, "item.edit", item),
        }
