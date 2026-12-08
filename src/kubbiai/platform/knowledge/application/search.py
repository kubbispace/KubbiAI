"""Search, read and navigation (ADR 0003).

- `search`: hybrid text + vector ranking fused by RRF over the blocks whose access tokens match
  the person (or the run) and the filters; the filter is in the index query, before ranking.
- `read`: a whole small document, or a section with its neighbours and a cursor to continue.
- `outline` (summary + sections), `browse` (documents for global questions) and `grep` (literal or
  bounded regular expression, for identifiers).
- Runs: what they search and read is recorded with the version (`KnowledgeUse`), and citations
  mark it.

Every result carries a stable `ref` (`k:<resource>@<version>#<anchor>`) for citations.
"""

from __future__ import annotations

import asyncio
import re

from kubbiai.platform.knowledge.application.library import Library, person_view
from kubbiai.platform.knowledge.application.ports import Embeddings, SearchIndex
from kubbiai.platform.knowledge.domain.access import (
    RunScope,
    principals,
    run_principals,
    searchable,
    seen_as,
    teams_of,
    visible_to_run,
)
from kubbiai.platform.knowledge.domain.grep import matcher, matching_lines
from kubbiai.platform.knowledge.domain.ranking import field_score, fusion_weights, rrf, snippet
from kubbiai.platform.knowledge.domain.sections import tokens
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

READ_TOKENS = 6000
CANDIDATES = 50
MODES = ("hybrid", "text", "vector")
GREP_RESOURCES = 500
_CURSOR = re.compile(r"(\d{1,6})\.(\d{1,7})")
_REF = re.compile(r"k:(\d{1,12})@(\d{1,6})(?:#([a-z0-9-]{1,200}))?")


def ref(resource_id: int, version: int, anchor: str | None = None) -> str:
    return f"k:{resource_id}@{version}" + (f"#{anchor}" if anchor else "")


def parse_ref(value: str) -> tuple[int, int, str | None]:
    found = _REF.fullmatch(value or "")
    if not found:
        raise Invalid("invalid_ref")
    return int(found[1]), int(found[2]), found[3]


def filter_groups(tokens_: list[str] | None, filters: dict) -> list[tuple[str, list[str]]]:
    """Access tokens, then one group per filter (AND between filters, OR inside one)."""
    groups = [] if tokens_ is None else [("acl", tokens_)]
    for name, prefix in (("kind", "kind"), ("scope", "scope"), ("source", "source")):
        if filters.get(name):
            groups.append(("facets", [f"{prefix}:{filters[name]}"]))
    for name, prefix in (
        ("tags", "tag"),
        ("resource_ids", "res"),
        ("team_ids", "team"),
        ("product_ids", "product"),
    ):
        if filters.get(name):
            groups.append(("facets", [f"{prefix}:{value}" for value in filters[name]]))
    return groups


class Search:
    def __init__(self, library: Library, index: SearchIndex, embeddings: Embeddings, floor: float = 0.0):
        """`floor`: the least cosine similarity for a block found only by its vector — without it
        every question "finds" something (docs/memory.md, real test of 07/12/2026)."""
        self.library, self.repo, self.index, self.embeddings = library, library.repo, index, embeddings
        self.floor = floor

    # Ranking -----------------------------------------------------------------------------

    async def _rank(self, query: str, groups, mode: str) -> tuple[list, list, list]:
        text_ids = (
            await asyncio.to_thread(self.index.text, query, groups, CANDIDATES) if mode != "vector" else []
        )
        vector_ids = []
        if mode != "text" and self.index.vectors:
            vector = (await self.embeddings.embed([query]))[0]
            vector_ids = await asyncio.to_thread(
                self.index.vector, vector, self.embeddings.name, groups, CANDIDATES, self.floor
            )
        return rrf(text_ids, vector_ids, weights=fusion_weights(query)), text_ids, vector_ids

    def _resources(self, ids) -> dict[int, dict]:
        return {i: r for i in set(ids) if (r := self.repo.resource(i)) is not None}

    async def _results(self, query, groups, limit, mode, explain=False, per_resource=False) -> list[dict]:
        """Best blocks first; `per_resource` keeps one block per document (an agent's or the Chat's
        answer should not cite the same document twice)."""
        ranked, text_ids, vector_ids = await self._rank(query, groups, mode)
        found = await asyncio.to_thread(self.repo.blocks, [chunk_id for chunk_id, _ in ranked])
        resources = await asyncio.to_thread(self._resources, [b["resource_id"] for b in found.values()])
        results, seen = [], set()
        for chunk_id, score in ranked:
            block = found.get(chunk_id)
            if block is None or not block["searchable"]:
                continue
            key = (block["resource_id"], None if per_resource else block["anchor"])
            if key in seen:
                continue
            seen.add(key)
            resource = resources[block["resource_id"]]
            item = {
                "resource_id": resource["id"],
                "kind": resource["kind"],
                "title": resource["title"],
                "scope": resource["scope"],
                "version": block["version"],
                "section_path": block["path"],
                "anchor": block["anchor"],
                "section_tokens": block["section_tokens"],
                "chunk_id": chunk_id,
                "ref": ref(resource["id"], block["version"], block["anchor"]),
                "snippet": snippet(block["text"], query),
                "score": round(score, 6),
            }
            if explain:
                item["explain"] = {
                    "text_rank": text_ids.index(chunk_id) + 1 if chunk_id in text_ids else None,
                    "vector_rank": vector_ids.index(chunk_id) + 1 if chunk_id in vector_ids else None,
                    "rrf": round(score, 6),
                }
            results.append(item)
            if len(results) >= limit:
                break
        return results

    @staticmethod
    def _check(query: str, mode: str):
        if not query.strip():
            raise Invalid("query_required")
        if mode not in MODES:
            raise Invalid("invalid_mode")

    async def search(
        self, actor: Actor, query: str, *, limit=10, mode="hybrid", explain=False, **filters
    ) -> list[dict]:
        self._check(query, mode)
        groups = filter_groups(principals(self.library.reader(actor)), filters)
        return await self._results(query, groups, max(1, min(limit, 50)), mode, explain)

    async def test(self, actor: Actor, query: str, *, mode="hybrid", filters=None, as_=None) -> dict:
        """Retrieval test with the ranking explained; "see as" only narrows what the tester finds."""
        self._check(query, mode)
        mine = principals(self.library.reader(actor))
        tokens_ = mine
        if as_ is not None:
            tokens_ = seen_as(mine, as_.get("team_ids") or [], bool(as_.get("personal")), actor.subject)
        groups = filter_groups(tokens_, filters or {})
        return {
            "principals": tokens_,
            "data": await self._results(query, groups, 20, mode, explain=True),
        }

    async def search_for_run(
        self, run: RunScope, query: str, *, limit=10, per_resource=False, **filters
    ) -> list[dict]:
        """`knowledge.search` of an agent: organization ∪ the run's teams ∪ its starter's personal."""
        self._check(query, "hybrid")
        groups = filter_groups(run_principals(run), filters)
        results = await self._results(
            query, groups, max(1, min(limit, 50)), "hybrid", per_resource=per_resource
        )
        await asyncio.to_thread(
            self._record, run, [(r["resource_id"], r["version"], r["anchor"]) for r in results], "search"
        )
        return results

    def _record(self, run: RunScope, items, tool: str):
        if run.run_id is None or not items:
            return
        rows = [
            {
                "run_id": run.run_id,
                "subject": run.subject,
                "resource_id": resource_id,
                "version": version,
                "anchor": anchor,
                "tool": tool,
                "cited": False,
            }
            for resource_id, version, anchor in items
        ]
        with self.library.uow.begin() as tx:
            self.repo.add_uses(tx, rows)

    def cite(self, run: RunScope, value: str) -> dict:
        """The agent cited `ref`: the use is marked (and recorded if it was not read before)."""
        resource_id, version, anchor = parse_ref(value)
        resource = self.repo.resource(resource_id)
        if resource is None or not visible_to_run(resource, run):
            raise NotFound("resource_not_found")
        with self.library.uow.begin() as tx:
            if not self.repo.mark_cited(tx, run.run_id, resource_id, version, anchor):
                self.repo.add_uses(
                    tx,
                    [
                        {
                            "run_id": run.run_id,
                            "subject": run.subject,
                            "resource_id": resource_id,
                            "version": version,
                            "anchor": anchor,
                            "tool": "cite",
                            "cited": True,
                        }
                    ],
                )
        return {"ref": value, "cited": True}

    # Reading -----------------------------------------------------------------------------

    def _readable(self, actor: Actor, resource_id: int, version: int | None) -> tuple[dict, int]:
        resource = self.library.visible_resource(self.library.reader(actor), resource_id)
        number = version or resource["current_version"]
        self.library.version(actor, resource_id, number)  # visibility of that version
        return resource, number

    def _run_readable(self, run: RunScope, resource_id: int, version: int | None) -> tuple[dict, int]:
        resource = self.repo.resource(resource_id)
        if resource is None or not visible_to_run(resource, run):
            raise NotFound("resource_not_found")
        number = version or resource["current_version"]
        found = self.repo.version(resource_id, number)
        if found is None or found["status"] != "approved":
            raise NotFound("version_not_found")
        return resource, number

    def _read(self, resource: dict, number: int, anchor=None, around=0, cursor=None) -> dict:
        found = self.repo.sections(resource["id"], number)
        content_md = self.repo.version(resource["id"], number)["content_md"]
        base = {"resource_id": resource["id"], "title": resource["title"], "version": number}
        match = next((s for s in found if s["anchor"] == anchor), None) if anchor else None
        if anchor and match is None:
            raise NotFound("section_not_found")
        if cursor is None and tokens(content_md) <= READ_TOKENS:
            return {
                **base,
                "ref": ref(resource["id"], number, anchor if match else None),
                "section_path": match["path"] if match else resource["title"],
                "anchor": anchor if match else None,
                "section_tokens": match["tokens"] if match else tokens(content_md),
                "content": content_md,
                "truncated": False,
                "next_cursor": None,
                "next_anchor": None,
            }
        if not found:
            raise NotFound("section_not_found")
        line = 0
        if cursor is not None:
            parsed = _CURSOR.fullmatch(cursor)
            if parsed is None or int(parsed[1]) >= len(found):
                raise Invalid("invalid_cursor")
            start, line, end = int(parsed[1]), int(parsed[2]), len(found)
        else:
            index = found.index(match) if match else 0
            around = max(0, min(around, 5))
            start, end = max(0, index - around), (index + around + 1) if match else len(found)
        kept, used, next_cursor = [], 0, None
        for position in range(start, end):
            lines = found[position]["text"].split("\n")
            for number_, text_ in enumerate(
                lines[line if position == start else 0 :], start=line if position == start else 0
            ):
                used += tokens(text_)
                if used > READ_TOKENS and kept:
                    next_cursor = f"{position}.{number_}"
                    break
                kept.append(text_)
            if next_cursor:
                break
        focus = match or found[start]
        return {
            **base,
            "ref": ref(resource["id"], number, focus["anchor"]),
            "section_path": focus["path"],
            "anchor": focus["anchor"],
            "section_tokens": focus["tokens"],
            "content": "\n".join(kept),
            "truncated": next_cursor is not None,
            "next_cursor": next_cursor,
            "next_anchor": found[end]["anchor"] if next_cursor is None and end < len(found) else None,
        }

    def read(self, actor: Actor, resource_id: int, version=None, anchor=None, around=0, cursor=None) -> dict:
        resource, number = self._readable(actor, resource_id, version)
        return self._read(resource, number, anchor, around, cursor)

    def read_for_run(self, run: RunScope, resource_id: int, version=None, anchor=None, around=0, cursor=None):
        """`knowledge.read` of an agent: recorded with the version read."""
        resource, number = self._run_readable(run, resource_id, version)
        result = self._read(resource, number, anchor, around, cursor)
        self._record(run, [(resource_id, number, result["anchor"])], "read")
        return result

    def outline(self, actor: Actor, resource_id: int, version=None) -> dict:
        resource, number = self._readable(actor, resource_id, version)
        found = self.repo.sections(resource_id, number)
        summary = self.repo.version(resource_id, number)["summary"]
        return {
            "resource_id": resource_id,
            "title": resource["title"],
            "version": number,
            "ref": ref(resource_id, number),
            "summary": summary,
            "sections": [
                {
                    "path": s["path"],
                    "anchor": s["anchor"],
                    "level": s["level"],
                    "tokens": s["tokens"],
                    "ref": ref(resource_id, number, s["anchor"]),
                }
                for s in found
            ],
        }

    # Navigation --------------------------------------------------------------------------

    def _candidates(self, actor: Actor, *, kind=None, scope=None, tags=(), resource_ids=()) -> list[dict]:
        reader = self.library.reader(actor)
        rows = [
            r
            for r in self.repo.resources(kind=kind, scope=scope, status="active")
            if searchable(reader, r)
            and (not tags or set(tags) & set(r.get("tags") or []))
            and (not resource_ids or r["id"] in resource_ids)
        ]
        return rows[:GREP_RESOURCES]

    def browse(self, actor: Actor, query: str, *, kind=None, scope=None, tags=(), limit=10) -> list[dict]:
        """Documents (not blocks) for global questions: title, description, summary and headings."""
        if not query.strip():
            raise Invalid("query_required")
        rows = self._candidates(actor, kind=kind, scope=scope, tags=tags)
        current = self.repo.current_versions({r["id"]: r["current_version"] for r in rows})
        scored = []
        for resource in rows:
            version = current.get(resource["id"]) or {}
            headings = " ".join(o["path"].rsplit(" › ", 1)[-1] for o in version.get("outline") or [])
            score = field_score(
                query,
                [
                    (resource["title"], 3.0),
                    (resource["description"] or "", 2.0),
                    (version.get("summary") or "", 2.0),
                    (headings, 1.0),
                ],
            )
            if score > 0:
                scored.append((score, resource, version))
        scored.sort(key=lambda item: (-item[0], item[1]["id"]))
        return [
            {
                "resource_id": r["id"],
                "kind": r["kind"],
                "title": r["title"],
                "scope": r["scope"],
                "team_ids": teams_of(r),
                "version": r["current_version"],
                "summary": v.get("summary"),
                "sections": len(v.get("outline") or []),
                "ref": ref(r["id"], r["current_version"]),
                "score": round(score, 4),
            }
            for score, r, v in scored[: max(1, min(limit, 50))]
        ]

    def grep(self, actor: Actor, pattern: str, *, regex=False, resource_ids=(), limit=30) -> list[dict]:
        """Lines matching a literal (case and accents ignored) or a bounded regular expression."""
        test = matcher(pattern, regex)
        rows = {r["id"]: r for r in self._candidates(actor, resource_ids=resource_ids)}
        results = []
        for section in self.repo.current_sections({i: r["current_version"] for i, r in rows.items()}):
            for line, text_ in matching_lines(section["text"], test):
                resource = rows[section["resource_id"]]
                results.append(
                    {
                        "resource_id": resource["id"],
                        "title": resource["title"],
                        "version": section["version"],
                        "section_path": section["path"],
                        "anchor": section["anchor"],
                        "ref": ref(resource["id"], section["version"], section["anchor"]),
                        "line": line,
                        "text": text_[:300],
                    }
                )
                if len(results) >= max(1, min(limit, 100)):
                    return results
        return results

    def usage(self, actor: Actor, resource_id: int) -> dict:
        """Runs that read or cited the resource, by version (from the ledger)."""
        self.library.visible_resource(self.library.reader(actor), resource_id)
        people = self.library.people()
        return {
            "data": [
                {
                    "run_id": u["run_id"],
                    "subject": u["subject"],
                    "subject_person": person_view(people, u["subject"]),
                    "version": u["version"],
                    "anchor": u["anchor"],
                    "tool": u["tool"],
                    "cited": u["cited"],
                    "at": iso(u["at"]),
                }
                for u in self.repo.uses(resource_id)
            ]
        }
