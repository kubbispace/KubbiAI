"""Memory use cases (docs/memory.md).

- People write memories: personal ones count at once; team, product and organization ones wait for
  the same review as any shared knowledge (the team's tech lead, a curator for the organization).
- Every AI turn gets the core block: the memories in its reach (the person who asked, the item's
  team and product, the organization) under a character budget, plus the instruction files of the
  item's repository. What a run received is recorded in the knowledge ledger.
- After a turn (and every few messages of a conversation) the AI proposes what to keep. A proposal
  is never active on its own: a person approves it, the owner for a personal one. A proposal that
  repeats an existing memory only counts one more sighting; one that contradicts a memory becomes a
  new version of it, under review.
"""

from __future__ import annotations

import asyncio
import logging
import time

from kubbiai.errors import reason
from kubbiai.platform.knowledge.application.library import AI_REQUESTER, Library, person_view
from kubbiai.platform.knowledge.domain.access import RunScope, can_decide, policy, visible_to_run
from kubbiai.platform.knowledge.domain.guards import check_content
from kubbiai.platform.knowledge.domain.memory import (
    CORE_CHARS,
    LEARN_SYSTEM,
    add_source,
    category_of,
    clean,
    duplicate_of,
    learn_prompt,
    parse_learned,
    render,
    similarity,
    title_of,
)
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger("kubbiai.platform")
PAGE, MAX_PAGE = 30, 100
CANDIDATES = 500
EXISTING_SHOWN = 40
INSTRUCTION_CHARS = 6000
# Room for reasoning models, which spend output tokens before answering (the answer is small).
LEARN_TOKENS = 4000
REACH_STATUSES = ("active", "pending")


def instructions_block(repo: str, files: list[dict], budget: int = INSTRUCTION_CHARS) -> str:
    """The repository's own instruction files, whole when they fit, cut at the budget otherwise."""
    parts, used = [], 0
    for found in files:
        path = (found.get("source_key") or "").split(":", 1)[-1]
        body = (found.get("content_md") or "").strip()
        room = budget - used
        if not body or room <= 200:
            continue
        if len(body) > room:
            body = body[: room - 1].rsplit("\n", 1)[0] + "\n…"
        parts.append(f'<file path="{path}">\n{body}\n</file>')
        used += len(body)
    if not parts:
        return ""
    return (
        "# Repository instructions\n\n"
        f"Instruction files of {repo}, synchronized from its default branch. They describe how this "
        "repository is built and checked; follow them unless they conflict with the platform's rules "
        "or this turn's request.\n\n" + "\n".join(parts)
    )


class Memory:
    def __init__(self, library: Library, clock=time.time):
        self.library, self.repo, self.uow = library, library.repo, library.uow
        self.audit, self.outbox, self.clock = library.audit, library.outbox, clock
        # integrations: `await complete(context, messages, max_tokens=)` → {"content": ...}; None in
        # the demo without a model (nothing is learned then).
        self.complete = None

    # Views -----------------------------------------------------------------------------------

    def _view(self, row: dict, actor: Actor | None = None, people=None) -> dict:
        resource = {
            "owner": row["owner"],
            "scope": row["scope"],
            "status": row["status"],
            "source": "editor",
            "team_id": row["team_id"],
            "team_ids": [row["team_id"]] if row["team_id"] else [],
        }
        reader = self.library.reader(actor) if actor is not None else None
        actions = []
        if reader is not None:
            if policy.can(reader, "resource.edit", resource):
                actions.append("edit")
            if policy.can(reader, "resource.archive", resource):
                actions.append("forget")
        view = {
            "id": row["resource_id"],
            "text": row["text"],
            "category": row["category"],
            "scope": row["scope"],
            "team_id": row["team_id"],
            "product_id": row["product_id"],
            "status": row["status"],
            "origin": row["origin"],
            "seen": row["seen"],
            "sources": list(row["sources"] or []),
            "owner": row["owner"],
            "owner_person": person_view(people, row["owner"]),
            "version": row["version"],
            "created_at": iso(row["created_at"]),
            "updated_at": iso(row["updated_at"]),
            "last_used_at": iso(row["last_used_at"]) if row["last_used_at"] else None,
            "allowed_actions": actions,
        }
        if "review_id" in row:
            current = self.repo.version(row["resource_id"], row["current_version"])
            view.update(
                review_id=row["review_id"],
                proposed_by=row["requested_by"],
                proposed_by_person=person_view(people, row["requested_by"]),
                proposed_at=iso(row["proposed_at"]),
                replaces=current["content_md"].strip()
                if current and row["status"] == "active" and row["version"] != row["current_version"]
                else None,
                can_decide=reader is not None
                and can_decide(
                    reader,
                    {
                        "status": "pending",
                        "requested_by": row["requested_by"],
                        "reviewer": row["reviewer"],
                        "to_scope": row["to_scope"],
                        "team_id": row["review_team_id"],
                    },
                ),
            )
        return view

    def _row(self, resource_id: int) -> dict:
        found = self.repo.memory(resource_id)
        if found is None:
            raise NotFound("memory_not_found")
        return found

    # People ----------------------------------------------------------------------------------

    def list(
        self,
        actor: Actor,
        *,
        status="active",
        scope=None,
        team_id=None,
        product_id=None,
        q=None,
        limit=None,
        offset=None,
    ) -> dict:
        """Active memories in the person's reach, or the proposals they may see (their own, the
        ones they decide)."""
        size = min(max(int(limit or PAGE), 1), MAX_PAGE)
        start = max(int(offset or 0), 0)
        subject = None if actor.admin else actor.subject
        people = self.library.people()
        if status == "proposed":
            reader = self.library.reader(actor)
            rows = [
                r
                for r in self.repo.memory_proposals(subject=subject, team_ids=actor.team_ids)
                if actor.admin
                or r["owner"] == actor.subject
                or r["requested_by"] == actor.subject
                or self._decides(reader, r)
            ]
            rows = [
                r
                for r in rows
                if (scope is None or r["scope"] == scope)
                and (team_id is None or r["team_id"] == team_id)
                and (product_id is None or r["product_id"] == product_id)
                and (not q or q.lower() in r["text"].lower())
            ]
            total, page = len(rows), rows[start : start + size]
        elif status == "active":
            page, total = self.repo.memories(
                subject=subject,
                team_ids=actor.team_ids,
                scope=scope,
                team_id=team_id,
                product_id=product_id,
                q=q,
                limit=size,
                offset=start,
            )
        else:
            raise Invalid("invalid_status")
        following = start + size if start + size < total else None
        return {
            "data": [self._view(r, actor, people) for r in page],
            "total": total,
            "next_offset": following,
        }

    @staticmethod
    def _decides(reader, row: dict) -> bool:
        return can_decide(
            reader,
            {
                "status": "pending",
                "requested_by": row["requested_by"],
                "reviewer": row["reviewer"],
                "to_scope": row["to_scope"],
                "team_id": row["review_team_id"],
            },
        )

    def _candidates(self, subject: str, scope: str, team_id, product_id=None) -> list[dict]:
        """Memories a new one could repeat: same scope (and team), active or under review."""
        rows, _ = self.repo.memories(
            subject=None,
            statuses=REACH_STATUSES,
            scope=scope,
            team_id=team_id if scope == "team" else None,
            limit=CANDIDATES,
        )
        if scope == "personal":
            rows = [r for r in rows if r["owner"] == subject]
        if product_id is not None:
            rows = [r for r in rows if r["product_id"] in (None, product_id)]
        return rows

    def remember(self, actor: Actor, values: dict, source: dict | None = None) -> dict:
        """A memory someone writes (or asks the Chat to keep). A repeat counts one more sighting."""
        text = clean(values.get("text"))
        category = category_of(values.get("category"))
        scope = values.get("scope") or "personal"
        team_id, product_id = values.get("team_id"), values.get("product_id")
        if product_id is not None:
            # A product's memory belongs to the product's team.
            scope = "team"
            product = self.library.products(product_id) if self.library.products is not None else None
            if product is None:
                raise NotFound("product_not_found")
            if team_id is not None and team_id != product["team_id"]:
                raise Invalid("product_not_in_team")
            team_id = product["team_id"]
        refusal = check_content(text, "memory")
        if refusal:
            raise Invalid(refusal)
        repeated = duplicate_of(text, self._candidates(actor.subject, scope, team_id, product_id))
        if repeated is not None and (scope != "team" or actor.member_of(team_id) or actor.admin):
            with self.uow.begin() as tx:
                self.repo.bump_memory(tx, repeated["resource_id"], source)
                self.audit.record(
                    tx, actor.subject, "memory_repeated", {"resource_id": repeated["resource_id"]}
                )
            return {**self._view(self._row(repeated["resource_id"]), actor), "duplicate": True}

        def row(tx, resource_id):
            self.repo.insert_memory(
                tx,
                {
                    "resource_id": resource_id,
                    "category": category,
                    "seen": 1,
                    "sources": add_source([], source),
                    "origin": "person",
                },
            )

        created = self.library.create(
            actor,
            {
                "kind": "memory",
                "title": title_of(text),
                "content_md": text,
                "scope": scope,
                "team_id": team_id if scope == "team" else None,
                "product_id": product_id,
            },
            after=row,
        )
        return {**self._view(self._row(created["id"]), actor), "duplicate": False}

    def edit(self, actor: Actor, resource_id: int, text: str) -> dict:
        """A new version of the memory (reviewed like the first one in a shared scope)."""
        text = clean(text)
        found = self._row(resource_id)
        self.library.new_version(actor, resource_id, content_md=text)
        if found["scope"] == "personal":
            with self.uow.begin() as tx:
                self.repo.update_resource(tx, resource_id, title=title_of(text))
        return self._view(self._row(resource_id), actor)

    def forget(self, actor: Actor, resource_id: int) -> dict:
        """Archived, never deleted: the history and what runs read stay."""
        self._row(resource_id)
        self.library.archive(actor, resource_id)
        return self._view(self._row(resource_id), actor)

    # Runs ------------------------------------------------------------------------------------

    def core(self, run: RunScope, product_id=None, budget: int = CORE_CHARS) -> str:
        """The memories a turn starts with; recorded as read by the run."""
        rows, _ = self.repo.memories(subject=run.subject, team_ids=run.team_ids, limit=CANDIDATES)
        now = self.clock()
        rows = [
            r
            for r in rows
            if (not r["valid_until"] or r["valid_until"] > now)
            and (r["product_id"] is None or r["product_id"] == product_id)
        ]
        text, kept = render(rows, budget)
        if kept:
            with self.uow.begin() as tx:
                self.repo.touch_memories(tx, [m["resource_id"] for m in kept], now)
                if run.run_id is not None:
                    self.repo.add_uses(
                        tx,
                        [
                            {
                                "run_id": run.run_id,
                                "subject": run.subject,
                                "resource_id": m["resource_id"],
                                "version": m["version"],
                                "anchor": None,
                                "tool": "memory",
                                "cited": False,
                            }
                            for m in kept
                        ],
                    )
        return text

    def repository_instructions(self, run: RunScope, repo: str | None) -> str:
        if not repo:
            return ""
        files = [f for f in self.repo.repository_instructions(repo) if visible_to_run(f, run)]
        return instructions_block(repo, files)

    def context(self, subject: str, team_ids, *, product_id=None, repo=None, run_id=None) -> str:
        """What an AI turn adds to its system prompt: memories, then the repository's instructions."""
        run = RunScope(subject, frozenset(t for t in team_ids if t is not None), run_id)
        parts = [self.core(run, product_id), self.repository_instructions(run, repo)]
        return "\n\n".join(p for p in parts if p)

    # Learning --------------------------------------------------------------------------------

    def _reach(self, data: dict) -> list[dict]:
        """The memories the person reaches (their own, their teams', the organization's), active or
        under review: what a proposal may repeat or contradict."""
        team_ids = data.get("team_ids") or ([data["team_id"]] if data.get("team_id") else [])
        rows, _ = self.repo.memories(
            subject=data["subject"], team_ids=team_ids, statuses=REACH_STATUSES, limit=CANDIDATES
        )
        return rows

    async def learn(self, event):
        """Outbox `memory.learn`: one model call over what a turn did; proposals for review."""
        data = event.data
        turn = str(data.get("turn") or "")[:12000]
        proposals = []
        reach = await asyncio.to_thread(self._reach, data)
        # The model sees the ones most like this turn; the repeat check below uses them all.
        existing = sorted(reach, key=lambda r: -similarity(r["text"], turn))[:EXISTING_SHOWN]
        if self.complete is not None and turn.strip():
            context = {
                "subject": data["subject"],
                "team_id": data.get("team_id"),
                "area": data.get("area") or "engineering",
                "run_ref": f"memory:{data['source']['kind']}:{data['source']['id']}",
                "choice": data.get("model_choice"),
            }
            messages = [
                {"role": "system", "content": LEARN_SYSTEM},
                {"role": "user", "content": learn_prompt(turn, existing)},
            ]
            try:
                answer = await self.complete(context, messages, max_tokens=LEARN_TOKENS)
                content = answer.get("content") or ""
                proposals = parse_learned(content)
                log.info(
                    "platform_memory_learned source=%s answer_chars=%d proposals=%d",
                    data["source"]["kind"],
                    len(content),
                    len(proposals),
                )
            except Exception as error:  # noqa: BLE001 - nothing learned this time; the turn stands
                log.info("platform_memory_learn_failed source=%s reason=%s", data["source"], reason(error))
        await asyncio.to_thread(self._apply, event, proposals, reach)

    def _target(self, data: dict, proposal: dict) -> tuple[str, int | None, int | None]:
        """(scope, team, product) of a proposal: a product or team memory needs the turn's team."""
        team_id, product_id = data.get("team_id"), data.get("product_id")
        if proposal["scope"] == "personal" or team_id is None:
            return "personal", None, None
        if proposal["scope"] == "product" and product_id is not None:
            return "team", team_id, product_id
        return "team", team_id, None

    def _apply(self, event, proposals: list[dict], reach: list[dict]):
        data = event.data
        subject, source = data["subject"], {**data["source"]}
        requester = AI_REQUESTER + f"{source['kind']}:{source['id']}"
        known = {m["resource_id"]: m for m in reach}
        under_review = set(self.repo.pending_reviews(list(known)))
        counts = {"proposed": 0, "repeated": 0, "replacing": 0, "refused": 0}
        with self.uow.begin() as tx:
            self.outbox.done(tx, event)
            for proposal in proposals:
                if check_content(proposal["text"], "memory"):
                    counts["refused"] += 1
                    continue
                scope, team_id, product_id = self._target(data, proposal)
                cited = {**source, **({"why": proposal["evidence"]} if proposal["evidence"] else {})}
                same = [
                    m
                    for m in known.values()
                    if m["scope"] == scope
                    and (scope != "team" or m["team_id"] == team_id)
                    and (scope != "personal" or m["owner"] == subject)
                ]
                # A repeat of anything the person reaches, in any scope, only counts again (a team's
                # memory already covers its people); a contradiction is judged within its scope.
                repeated = known.get(proposal["duplicate_of"]) if proposal["duplicate_of"] else None
                if repeated is None:
                    repeated = duplicate_of(proposal["text"], list(known.values()))
                if repeated is not None:
                    self.repo.bump_memory(tx, repeated["resource_id"], cited)
                    counts["repeated"] += 1
                    continue
                replaced = known.get(proposal["replaces"]) if proposal["replaces"] else None
                if replaced is not None and replaced in same and replaced["status"] == "active":
                    # One open review per memory: a second contradiction waits for the first decision.
                    if replaced["resource_id"] not in under_review:
                        self._propose_version(tx, replaced, proposal, requester, cited)
                        under_review.add(replaced["resource_id"])
                        counts["replacing"] += 1
                    continue
                created = self._propose_new(
                    tx, proposal, subject, scope, team_id, product_id, requester, cited
                )
                # Two proposals of one turn that say the same thing become one.
                known[created] = {
                    "resource_id": created,
                    "text": proposal["text"],
                    "scope": scope,
                    "team_id": team_id,
                    "owner": subject,
                    "status": "pending",
                }
                counts["proposed"] += 1
            if any(counts.values()):
                self.audit.record(tx, requester, "memory_learned", {"subject": subject, **counts})
        return counts

    def _content(self, text: str) -> dict:
        return self.library._content(text, None, "", kind="memory")

    def _propose_new(self, tx, proposal, subject, scope, team_id, product_id, requester, source):
        text = proposal["text"]
        resource_id = self.repo.insert_resource(
            tx,
            {
                "kind": "memory",
                "title": title_of(text),
                "description": None,
                "scope": scope,
                "team_id": team_id,
                "team_ids": [team_id] if team_id else [],
                "product_id": product_id,
                "owner": subject,
                "status": "pending",
                "source": "editor",
                "current_version": 1,
                "tags": [],
                "meta": {},
            },
        )
        self.library._add_version(tx, resource_id, 1, self._content(text), requester)
        self.repo.insert_memory(
            tx,
            {
                "resource_id": resource_id,
                "category": proposal["category"],
                "seen": 1,
                "sources": add_source([], source),
                "origin": "learned",
            },
        )
        review = {
            "resource_id": resource_id,
            "version": 1,
            "from_scope": None,
            "to_scope": scope,
            "team_id": team_id,
            "requested_by": requester,
            "reviewer": subject if scope == "personal" else None,
        }
        self.repo.insert_review(tx, review)
        self.library._notify_reviewers(tx, review, title_of(text), requester)
        return resource_id

    def _propose_version(self, tx, memory: dict, proposal, requester, source):
        """The memory a turn contradicted gets a new version under review."""
        resource_id = memory["resource_id"]
        number = self.repo.next_number(tx, resource_id)
        self.library._add_version(tx, resource_id, number, self._content(proposal["text"]), requester)
        found = self.repo.memory(resource_id, tx)
        self.repo.update_memory(tx, resource_id, sources=add_source(found["sources"], source))
        review = {
            "resource_id": resource_id,
            "version": number,
            "from_scope": memory["scope"],
            "to_scope": memory["scope"],
            "team_id": memory["team_id"],
            "requested_by": requester,
            "reviewer": memory["owner"] if memory["scope"] == "personal" else None,
        }
        self.repo.insert_review(tx, review)
        self.library._notify_reviewers(tx, review, title_of(proposal["text"]), requester)
