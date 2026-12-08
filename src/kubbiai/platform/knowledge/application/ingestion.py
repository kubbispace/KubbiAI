"""Ingestion worker (outbox `knowledge.ingest`, leased): convert, refuse secrets, cut by structure,
place each block (heuristic, or model-written when configured), embed and index. Also the GitHub
repository knowledge sync (`knowledge.repo_files`, idempotent per commit) and the vector backfill
after an embedding model change.

The index, the version's Markdown and the event's "processed" mark commit together, so a replay
changes nothing. Embeddings that fail leave the version searchable by text; the backfill adds the
vectors later.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging

from kubbiai.errors import reason
from kubbiai.platform.knowledge.application.ports import (
    Contextualizer,
    DocumentConverter,
    Embeddings,
    ObjectStorage,
)
from kubbiai.platform.knowledge.domain.formats import DOCX, PDF, normalize, to_markdown
from kubbiai.platform.knowledge.domain.guards import check_content
from kubbiai.platform.knowledge.domain.repository_files import knowledge_items
from kubbiai.platform.knowledge.domain.sections import blocks, outline, sections, summary
from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.events import KNOWLEDGE_INGEST, DomainEvent

log = logging.getLogger("kubbiai.platform")
CUT = "cut=v2"
BACKFILL_BATCH = 64


class IngestionRefused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def refuse_unsafe(text: str, kind: str) -> None:
    refusal = check_content(text, kind)
    if refusal:
        raise IngestionRefused(refusal)


def clip(text: str, max_words: int) -> tuple[str, bool]:
    words = text.split()
    return (" ".join(words[:max_words]), True) if len(words) > max_words else (text, False)


class Ingestion:
    def __init__(
        self,
        uow: UnitOfWork,
        repo,
        audit: Audit,
        outbox: Outbox,
        storage: ObjectStorage,
        converter: DocumentConverter,
        embeddings: Embeddings,
        contextualizer: Contextualizer | None = None,
    ):
        self.uow, self.repo, self.audit, self.outbox = uow, repo, audit, outbox
        self.storage, self.converter, self.embeddings = storage, converter, embeddings
        self.contextualizer = contextualizer

    def _load(self, resource_id: int, number: int):
        resource = self.repo.resource(resource_id)
        version = self.repo.version(resource_id, number)
        if resource is None or version is None or version["status"] != "processing":
            return None
        with self.uow.begin() as tx:
            self.repo.set_ingestion(tx, resource_id, number, "processing")
        content = self.storage.get(version["original_object"]) if version["original_object"] else None
        return resource, version, content

    async def _markdown(self, resource: dict, version: dict, content: bytes | None):
        """(Markdown, warnings, converter) of a version."""
        if content is None:
            return version["content_md"], [], "editor"
        if version["media_type"] in (PDF, DOCX):
            try:
                converted = await self.converter.convert(
                    content, version["media_type"], resource["title"], ""
                )
            except Exception as error:  # noqa: BLE001 - a broken file is refused, with the reason
                raise IngestionRefused("conversion_failed:" + type(error).__name__) from None
            return converted.markdown, list(converted.warnings), converted.converter
        # A text file is checked as uploaded, so the line points into the person's own file.
        refuse_unsafe(content.decode("utf-8-sig", errors="replace"), resource["kind"])
        return to_markdown(content, version["media_type"], resource["title"]), [], "text"

    @staticmethod
    def _cut(resource: dict, markdown: str):
        markdown = normalize(markdown)
        refuse_unsafe(markdown, resource["kind"])
        found = sections(markdown, resource["title"])
        if not any(s.text.strip() for s in found):
            raise IngestionRefused("empty_document")
        return markdown, found, blocks(found, resource["title"], resource["kind"]), summary(found)

    async def _context(self, markdown: str, title: str, cut, heuristic: str, kind: str = "document"):
        """Model-written sentences and summary when a contextualizer is configured (a memory is one
        sentence already: nothing to situate)."""
        if self.contextualizer is None or kind == "memory":
            return heuristic, "heuristic"
        generated = await self.contextualizer.contexts(markdown, [b.text for b in cut])
        for block, sentence in zip(cut, generated, strict=True):
            if sentence:
                block.context_header, block.context_source = f"{block.place} {sentence}", "generated"
        return (await self.contextualizer.summary(markdown, title)) or heuristic, self.contextualizer.name

    async def _vectors(self, texts: list[str], warnings: list[str]):
        clipped = [clip(t, self.embeddings.max_words) for t in texts]
        if any(cut for _, cut in clipped):
            warnings.append("block_clipped_for_embedding")
        try:
            return await self.embeddings.embed([t for t, _ in clipped])
        except Exception as error:  # noqa: BLE001 - searchable by text now, vectors by the backfill
            log.warning("platform_knowledge_embeddings_failed reason=%s", reason(error))
            warnings.append("embeddings_pending")
            return None

    async def ingest(self, event):
        resource_id, number = event.data["resource_id"], event.data["version"]
        try:
            loaded = await asyncio.to_thread(self._load, resource_id, number)
            if loaded is None:
                return
            resource, version, content = loaded
            markdown, warnings, converter = await self._markdown(resource, version, content)
            markdown, found, cut, heuristic = await asyncio.to_thread(self._cut, resource, markdown)
            about, context = await self._context(
                markdown, resource["title"], cut, heuristic, resource["kind"]
            )
            vectors = await self._vectors([b.context_header + "\n" + b.text for b in cut], warnings)
        except IngestionRefused as refusal:
            await asyncio.to_thread(self._refuse, event, resource_id, number, refusal.code)
            return
        except Exception as error:  # noqa: BLE001 - recorded on the ingestion, never lost silently
            log.warning(
                "platform_knowledge_ingestion_failed resource=%s reason=%s", resource_id, reason(error)
            )
            await asyncio.to_thread(self._refuse, event, resource_id, number, "ingestion_error")
            return
        pipeline = f"conv={converter}|{CUT}|ctx={context}|emb={self.embeddings.name}"
        indexed = {"markdown": markdown, "sections": found, "blocks": cut, "vectors": vectors}
        meta = {"summary": about, "warnings": warnings, "pipeline": pipeline}
        await asyncio.to_thread(self._ready, event, resource, number, indexed, meta)

    def _ready(self, event, resource, number, indexed: dict, meta: dict):
        resource_id = resource["id"]
        reviews = self.repo.pending_reviews([resource_id]).get(resource_id, [])
        status = "pending" if any(r["version"] == number for r in reviews) else "approved"
        found = indexed["sections"]
        with self.uow.begin() as tx:
            self.outbox.done(tx, event)
            self.repo.replace_index(
                tx, resource, number, found, indexed["blocks"], self.embeddings.name, indexed["vectors"]
            )
            self.repo.set_version(
                tx,
                resource_id,
                number,
                content_md=indexed["markdown"],
                outline=outline(found),
                status=status,
                **meta,
            )
            self.repo.set_ingestion(tx, resource_id, number, "ready")
            current = self.repo.resource(resource_id, tx)
            if (
                status == "approved"
                and current["status"] == "active"
                and number >= current["current_version"]
            ):
                self.repo.update_resource(tx, resource_id, current_version=number)
            self.repo.refresh_index(tx, resource_id)
            self.audit.record(
                tx,
                "system",
                "knowledge_ingested",
                {"resource_id": resource_id, "version": number, "blocks": len(indexed["blocks"])},
            )

    def _refuse(self, event, resource_id: int, number: int, code: str):
        resource = self.repo.resource(resource_id)
        with self.uow.begin() as tx:
            self.outbox.done(tx, event)
            self.repo.set_version(tx, resource_id, number, status="rejected")
            self.repo.set_ingestion(tx, resource_id, number, "failed", code[:300])
            for review in self.repo.pending_reviews([resource_id]).get(resource_id, []):
                if review["version"] == number:
                    self.repo.decide(tx, review["id"], "rejected", "system", code[:300])
            # The first version refused: the resource never became knowledge.
            if resource["current_version"] == number and resource["status"] in ("active", "pending"):
                self.repo.update_resource(tx, resource_id, status="rejected")
            self.repo.refresh_index(tx, resource_id)
            self.audit.record(
                tx, "system", "knowledge_ingestion_failed", {"resource_id": resource_id, "reason": code}
            )

    async def backfill(self, limit: int = BACKFILL_BATCH) -> int:
        """Vectors of the configured model for searchable blocks that lack them (a new model, or
        embeddings that failed at ingestion). Called by the periodic sweep; returns blocks embedded."""
        if not self.repo.index.vectors:
            return 0
        rows = await asyncio.to_thread(self.repo.index.missing, self.embeddings.name, limit)
        if not rows:
            return 0
        texts = [clip(r["context_header"] + "\n" + r["text"], self.embeddings.max_words)[0] for r in rows]
        try:
            vectors = await self.embeddings.embed(texts)
        except Exception as error:  # noqa: BLE001 - tried again on the next sweep
            log.warning("platform_knowledge_backfill_failed reason=%s", reason(error))
            return 0
        items = [(r["id"], v) for r, v in zip(rows, vectors, strict=True)]
        await asyncio.to_thread(self.repo.add_vectors, self.embeddings.name, items)
        return len(items)

    # GitHub repositories -----------------------------------------------------------------

    def sync_repository(self, event):
        """Handler of `knowledge.repo_files`: one resource per file, a new version only when the
        content changed (idempotent per commit), archived when the file left the branch."""
        data = event.data
        repo, sha, team_ids = data["repo"], data["sha"], sorted(data["team_ids"])
        counts = {"created": 0, "versions": 0, "archived": 0}
        with self.uow.begin() as tx:
            self.outbox.done(tx, event)
            seen = set()
            for item in knowledge_items(data["files"]):
                key = f"{repo}:{item['path']}"
                seen.add(key)
                content = normalize(item["content"])
                digest = hashlib.sha256(content.encode()).hexdigest()
                ref = f"{repo}@{sha}:{item['path']}"
                values = {
                    "kind": item["kind"],
                    "title": item["title"][:200],
                    "description": item["description"],
                    "team_id": team_ids[0] if team_ids else None,
                    "team_ids": team_ids,
                    "source_ref": ref,
                }
                found = self.repo.by_source_key(tx, key)
                if found is None:
                    resource_id = self.repo.insert_resource(
                        tx,
                        {
                            **values,
                            "scope": "team",
                            "owner": "github",
                            "status": "active",
                            "source": "github",
                            "source_key": key,
                            "current_version": 1,
                        },
                    )
                    number = 1
                    counts["created"] += 1
                else:
                    resource_id = found["id"]
                    # A file back on the branch comes back from the archive.
                    status = "active" if found["status"] == "archived" else found["status"]
                    changes = {k: v for k, v in {**values, "status": status}.items() if found[k] != v}
                    if changes:
                        self.repo.update_resource(tx, resource_id, **changes)
                        self.repo.refresh_index(tx, resource_id)
                    latest = self.repo.version(resource_id, self.repo.next_number(tx, resource_id) - 1, tx)
                    if latest is not None and latest["sha256"] == digest:
                        continue
                    number = self.repo.next_number(tx, resource_id)
                    counts["versions"] += 1
                self._queue(tx, resource_id, number, content, digest, ref)
            for resource in self.repo.source_keys(tx, f"{repo}:"):
                if resource["source_key"] not in seen and resource["status"] != "archived":
                    self.repo.update_resource(tx, resource["id"], status="archived")
                    self.repo.refresh_index(tx, resource["id"])
                    counts["archived"] += 1
            self.audit.record(tx, "github", "knowledge_github_sync", {"repo": repo, "sha": sha, **counts})
        return counts

    def _queue(self, tx, resource_id, number, content, digest, ref):
        self.repo.insert_version(
            tx,
            {
                "resource_id": resource_id,
                "number": number,
                "status": "processing",
                "content_md": content,
                "original_object": None,
                "media_type": "text/markdown",
                "sha256": digest,
                "author": "github",
                "outline": [],
                "source_ref": ref,
            },
        )
        self.repo.set_ingestion(tx, resource_id, number, "queued")
        self.outbox.publish(
            tx, DomainEvent(KNOWLEDGE_INGEST, {"resource_id": resource_id, "version": number})
        )
