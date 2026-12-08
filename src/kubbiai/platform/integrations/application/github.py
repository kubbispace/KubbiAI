"""GitHub automation: webhook intake, installation sync, pull requests, checks and the draft PR.

The webhook answers fast: the signature is checked in constant time, the delivery is stored once
(X-GitHub-Delivery is the key, a redelivery is a no-op) and an outbox event in the same
transaction hands it to the worker. Effects on cards are published as domain events (`pr.linked`,
`checks.updated`, `review.submitted`, `deploy.finished`, `dev.verified`, `pr.closed`); the work
context reacts to them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time

from kubbiai.errors import reason
from kubbiai.platform.integrations.application.avatars import Avatars
from kubbiai.platform.integrations.application.ports import Cards, GitHubError, Teams
from kubbiai.platform.integrations.domain.github import (
    BRANCH_GRACE_SECONDS,
    BRANCH_SWEEP_SECONDS,
    HANDLED,
    PASSING,
    PR_ACTIONS,
    SYNC_EVENTS,
    card_key,
    delivery_valid,
    deploy_matches,
    links_to,
    pr_values,
    push_refusal,
    signature_valid,
)
from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.application.viewer import background
from kubbiai.platform.shared.domain.errors import Conflict
from kubbiai.platform.shared.domain.events import (
    CHECKS_UPDATED,
    DEPLOY_FINISHED,
    DEV_VERIFIED,
    KNOWLEDGE_REPO_FILES,
    PR_CLOSED,
    PR_FAILED,
    PR_LINKED,
    REVIEW_SUBMITTED,
    DomainEvent,
)

log = logging.getLogger("kubbiai.platform")
WEBHOOK_BYTES = 5_000_000
DELIVERY_SECONDS = 30 * 86400
GITHUB_DELIVERY = "github.delivery"


class GitHubAutomation:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, outbox: Outbox, client, avatars: Avatars):
        self.uow, self.repo, self.audit, self.outbox = uow, repo, audit, outbox
        self.github, self.avatars = client, avatars
        self.cards: Cards | None = None
        self.teams: Teams | None = None
        # Which repository files are knowledge, and the limits (wired by the composition root).
        self.knowledge = None
        self.syncing: dict[int, asyncio.Task] = {}
        self.dirty: set[int] = set()
        self.branches_swept_at = 0.0
        self.tasks: set[asyncio.Task] = set()

    @property
    def configured(self) -> bool:
        return self.github.configured

    def start(self):
        if self.github.configured:
            self._spawn(self.discover())

    async def stop(self):
        pending = [*self.syncing.values(), *self.tasks]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine, context=background())
        self.tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("platform_github_task_failed reason=%s", reason(task.exception()))

    async def settle(self):
        """Waits for syncs and background GitHub work in flight (tests, demo)."""
        while self.syncing or self.tasks:
            await asyncio.gather(*self.syncing.values(), *self.tasks, return_exceptions=True)

    # Installations and sync --------------------------------------------------------------

    async def discover(self):
        """Registers every installation of the App (the demo org is already installed)."""
        try:
            found = await self.github.installations()
        except GitHubError as error:
            log.warning("platform_github_discovery_failed reason=%s", error.code)
            return
        for item in found:
            await self.register(item)

    def record_installation(self, item, status="active"):
        account = item.get("account") or {}
        with self.uow.begin() as tx:
            self.repo.put_installation(
                tx, item["id"], account.get("login", "?"), account.get("type", "Organization"), status
            )
            self.audit.record(
                tx, "github", "github_installation", {"installation_id": item["id"], "status": status}
            )

    async def register(self, item: dict, status="active"):
        await asyncio.to_thread(self.record_installation, item, status)
        if status == "active":
            self.request_sync(item["id"])

    async def register_id(self, installation_id: int):
        await self.register(await self.github.installation(installation_id))

    def request_sync(self, installation_id: int):
        if installation_id in self.syncing:
            self.dirty.add(installation_id)
            return
        self.syncing[installation_id] = asyncio.create_task(self._sync(installation_id), context=background())

    async def _sync(self, installation_id: int):
        try:
            while True:
                self.dirty.discard(installation_id)
                installation = await asyncio.to_thread(self.repo.installation, installation_id)
                if installation is None or installation["status"] != "active":
                    return
                repos, teams = await self.github.snapshot(
                    installation_id,
                    installation["account"],
                    installation.get("account_type") or "Organization",
                )
                await asyncio.to_thread(
                    self.apply_snapshot, installation_id, installation["account"], repos, teams
                )
                await self.enrich(installation_id, teams)
                await self.sync_knowledge(installation_id)
                if installation_id not in self.dirty:
                    return
        except GitHubError as error:
            log.warning("platform_github_sync_failed installation=%s reason=%s", installation_id, error.code)
            await asyncio.to_thread(self.repo.installation_failed, installation_id, error.code)
        except Exception as error:  # noqa: BLE001 - recorded; the next event or request retries
            log.error("platform_github_sync_failed installation=%s reason=%s", installation_id, reason(error))
        finally:
            self.syncing.pop(installation_id, None)

    def apply_snapshot(
        self, installation_id: int, org: str, repo_items: list[dict], team_items: list[dict]
    ) -> dict:
        """Repositories here, teams and members in identity, then each team's repositories.
        Applying the same snapshot twice changes nothing."""
        with self.uow.begin() as tx:
            added = self.repo.apply_repos(tx, installation_id, repo_items)
        teams = self.teams.apply_github_teams(installation_id, org, team_items)
        granted = {item["full_name"] for item in repo_items}
        changes = {"installation_id": installation_id, "repos": added, **teams["changes"]}
        with self.uow.begin() as tx:
            for item in team_items:
                self.repo.set_team_repos(tx, teams["ids"][item["slug"]], item.get("repos", []), granted)
            self.repo.drop_team_repos(tx, teams["archived"])
            self.repo.installation_synced(tx, installation_id)
            self.audit.record(tx, "github", "github_sync", changes)
        return changes

    async def sync_knowledge(self, installation_id: int):
        """Knowledge files of each repository's default branch go to the knowledge context as an
        event; a repository whose commit and owning teams did not change is skipped."""
        if self.knowledge is None:
            return
        for repo in await asyncio.to_thread(self.repo.repos_for):
            if repo["installation_id"] != installation_id or repo["archived"]:
                continue
            try:
                sha = await self.github.branch_head(
                    installation_id, repo["full_name"], repo["default_branch"]
                )
                team_ids = sorted(await asyncio.to_thread(self.repo.repo_teams, repo["id"]))
                ref = f"{sha}:{','.join(map(str, team_ids))}"
                if ref == repo.get("knowledge_ref"):
                    continue
                files = {}
                for item in await self.github.tree(installation_id, repo["full_name"], sha):
                    if len(files) >= self.knowledge.max_files:
                        break
                    if (
                        self.knowledge.wanted(item["path"])
                        and (item.get("size") or 0) <= self.knowledge.max_bytes
                    ):
                        files[item["path"]] = await self.github.file(
                            installation_id, repo["full_name"], item["path"], sha
                        )
            except GitHubError as error:
                log.warning(
                    "platform_github_knowledge_failed repo=%s reason=%s", repo["full_name"], error.code
                )
                continue
            await asyncio.to_thread(
                self._knowledge_event, repo["id"], ref, repo["full_name"], sha, team_ids, files
            )

    def _knowledge_event(self, repo_id, ref, full_name, sha, team_ids, files):
        with self.uow.begin() as tx:
            self.outbox.publish(
                tx,
                DomainEvent(
                    KNOWLEDGE_REPO_FILES,
                    {"repo": full_name, "sha": sha, "team_ids": team_ids, "files": files},
                ),
            )
            self.repo.set_knowledge_ref(tx, repo_id, ref)

    async def enrich(self, installation_id: int, teams: list[dict]):
        """Names of guests (team lists carry only logins) and everyone's photo; both are optional."""
        try:
            for github_id, login in await asyncio.to_thread(self.teams.unnamed_guests):
                profile = await self.github.user_profile(installation_id, login)
                if isinstance(profile.get("name"), str) and profile["name"].strip():
                    await asyncio.to_thread(self.teams.name_guest, github_id, profile["name"].strip())
        except GitHubError as error:
            log.info("platform_github_names_skipped reason=%s", error.code)
        await self.avatars.refresh_many([(m["id"], m.get("avatar_url")) for t in teams for m in t["members"]])

    # Webhook -----------------------------------------------------------------------------

    async def accept(self, event: str, delivery: str, signature: str, body: bytes) -> tuple[int, dict]:
        """(HTTP status, body) for a webhook delivery."""
        if not self.github.configured:
            return 404, {"detail": "github_not_configured"}
        if len(body) > WEBHOOK_BYTES:
            return 413, {"detail": "request_too_large"}
        if not signature_valid(await self.github.webhook_secret(), body, signature):
            return 401, {"detail": "invalid_signature"}
        if not delivery_valid(delivery, event):
            return 422, {"detail": "invalid_delivery"}
        if event not in HANDLED:
            return 202, {"status": "ignored"}
        try:
            json.loads(body)
        except ValueError:
            return 422, {"detail": "invalid_json"}
        try:
            stored = await asyncio.to_thread(self._store_delivery, delivery, event, body.decode())
        except Conflict:
            stored = False
        return (202, {"status": "queued"}) if stored else (200, {"status": "duplicate"})

    def _store_delivery(self, delivery: str, event: str, payload: str) -> bool:
        with self.uow.begin() as tx:
            if not self.repo.add_delivery(tx, delivery, event, payload):
                return False
            self.outbox.publish(tx, DomainEvent(GITHUB_DELIVERY, {"delivery_id": delivery}))
        return True

    async def process_delivery(self, event):
        """Outbox handler: a delivery that fails is recorded as failed, not retried (GitHub resends)."""
        delivery = await asyncio.to_thread(self.repo.delivery, event.data["delivery_id"])
        if delivery is None or delivery["status"] != "queued":
            return
        try:
            await self.handle(delivery["event"], json.loads(delivery["payload"]))
        except GitHubError as error:
            log.warning("platform_webhook_failed event=%s reason=%s", delivery["event"], error.code)
            await asyncio.to_thread(self.repo.finish_delivery, delivery["id"], "failed", error.code)
        except Exception as error:  # noqa: BLE001 - a bad delivery must not block the queue
            log.error("platform_webhook_failed event=%s reason=%s", delivery["event"], reason(error))
            await asyncio.to_thread(self.repo.finish_delivery, delivery["id"], "failed", "internal_error")
        else:
            await asyncio.to_thread(self.repo.finish_delivery, delivery["id"], "processed")

    async def prune(self):
        await asyncio.to_thread(self.repo.prune_deliveries, DELIVERY_SECONDS)
        if self.github.configured and time.time() - self.branches_swept_at > BRANCH_SWEEP_SECONDS:
            self.branches_swept_at = time.time()
            await self.sweep_branches()

    async def sweep_branches(self) -> int:
        """docs/task-workspaces.md §8: the AI's branches whose pull request closed go away (merged at
        once, unmerged after BRANCH_GRACE_SECONDS); one an open pull request still uses stays."""
        deleted = 0
        for pr in await asyncio.to_thread(self.repo.stale_agent_branches, time.time() - BRANCH_GRACE_SECONDS):
            found = await asyncio.to_thread(self.repo.managed, pr["repo"])
            if found is None or await asyncio.to_thread(self.repo.head_open, pr["repo"], pr["head_ref"]):
                continue
            try:
                await self.github.delete_branch(found["installation_id"], pr["repo"], pr["head_ref"])
            except GitHubError as error:
                log.warning("platform_github_branch_delete_failed repo=%s reason=%s", pr["repo"], error.code)
                continue
            await asyncio.to_thread(self.repo.branch_deleted, pr["repo"], pr["head_ref"])
            deleted += 1
        return deleted

    async def _installation_of(self, payload) -> int | None:
        installation_id = (payload.get("installation") or {}).get("id")
        if installation_id is None:
            return None
        known = await asyncio.to_thread(self.repo.installation, installation_id)
        return installation_id if known and known["status"] == "active" else None

    async def _repo(self, payload, installation_id) -> str | None:
        """The repository, when it belongs to the installation that signed the event."""
        name = (payload.get("repository") or {}).get("full_name")
        found = await asyncio.to_thread(self.repo.repo, name) if name else None
        return name if found and found["installation_id"] == installation_id else None

    async def handle(self, event: str, payload: dict):
        if event == "installation":
            item = payload["installation"]
            action = payload.get("action")
            if action in ("created", "new_permissions_accepted", "unsuspend"):
                await self.register(item)
            elif action in ("deleted", "suspend"):
                await self.register(item, "removed" if action == "deleted" else "suspended")
            return
        installation_id = await self._installation_of(payload)
        if installation_id is None:
            return
        if event in SYNC_EVENTS:
            self.request_sync(installation_id)
            return
        repo = await self._repo(payload, installation_id)
        if repo is None:
            return
        if event == "push":
            # A commit on the default branch may change the repository's skills and instructions.
            found = await asyncio.to_thread(self.repo.repo, repo)
            if payload.get("ref") == f"refs/heads/{found['default_branch']}":
                self.request_sync(installation_id)
            return
        actor = "github:" + str((payload.get("sender") or {}).get("login", "github"))
        if event == "pull_request":
            await self._pull_request(payload, repo, installation_id, actor)
        elif event == "pull_request_review":
            await self._review(payload, repo)
        elif event in ("check_run", "check_suite", "status"):
            await self._checks(event, payload, repo, installation_id)
        elif event == "workflow_run" and payload.get("action") == "completed":
            await self._workflow_run(payload["workflow_run"], payload.get("workflow") or {}, repo)

    def _publish(self, kind: str, data: dict):
        with self.uow.begin() as tx:
            self.outbox.publish(tx, DomainEvent(kind, data))

    async def _pull_request(self, payload, repo, installation_id, actor):
        pr = payload["pull_request"]
        if payload.get("action") == "closed":
            await asyncio.to_thread(self._closed, repo, pr["number"], bool(pr.get("merged")), actor)
            if pr.get("merged") and str((pr.get("head") or {}).get("ref") or "").startswith("kubbi/"):
                # A merged AI branch goes at once (when the repository does not delete it itself).
                self.branches_swept_at = 0.0
            return
        if payload.get("action") not in PR_ACTIONS:
            return
        await self.link(repo, installation_id, pr, actor)

    def _closed(self, repo, number, merged, actor):
        found = self.repo.pr(repo, number)
        if found is None:
            return
        with self.uow.begin() as tx:
            self.repo.upsert_pr(
                tx, found["card_id"], {"repo": repo, "number": number, "state": "closed", "merged": merged}
            )
            self.outbox.publish(
                tx,
                DomainEvent(
                    PR_CLOSED,
                    {
                        "card_id": found["card_id"],
                        "repo": repo,
                        "number": number,
                        "merged": merged,
                        "actor": actor,
                    },
                ),
            )

    async def link(self, repo, installation_id, pr, actor):
        key = card_key((pr.get("head") or {}).get("ref"), pr.get("title"))
        card_id = await asyncio.to_thread(self._link, repo, pr_values(pr), key, actor)
        if card_id is not None and pr.get("state") != "closed":
            await self.refresh(card_id, repo, installation_id, pr["base"]["ref"], pr["head"]["sha"])

    def _link(self, repo: str, values: dict, key: str | None, actor: str) -> int | None:
        """Links a PR to the card named in its branch or title, in that card's repository."""
        card = self.cards.card_ref(key) if key else None
        found = self.repo.repo(repo)
        if card is None or found is None or not links_to(card, repo, self.repo.repo_teams(found["id"])):
            return None
        # The webhook and the execution run may link the same new PR at once; the unique
        # (repo, number) turns the second insert into an update on the retry.
        for attempt in range(2):
            try:
                with self.uow.begin() as tx:
                    created = self.repo.upsert_pr(tx, card["id"], {"repo": repo, **values})
                    self.outbox.publish(
                        tx,
                        DomainEvent(
                            PR_LINKED,
                            {
                                "card_id": card["id"],
                                "repo": repo,
                                "number": values["number"],
                                "url": values["url"],
                                "draft": values["draft"],
                                "state": values["state"],
                                "created": created,
                                "actor": actor,
                            },
                        ),
                    )
                break
            except Conflict:
                if attempt:
                    raise
        return card["id"]

    async def refresh(self, card_id, repo, installation_id, base, sha):
        required = await self.github.required_checks(installation_id, repo, base)
        rows = await self.github.head_checks(installation_id, repo, sha)
        settings = await asyncio.to_thread(self.cards.product_settings, card_id)
        await asyncio.to_thread(
            self._publish,
            CHECKS_UPDATED,
            {
                "card_id": card_id,
                "sha": sha,
                "rows": rows,
                "required": required,
                "verify": settings["verify_check"],
            },
        )

    async def _review(self, payload, repo):
        found = await asyncio.to_thread(self.repo.pr, repo, payload["pull_request"]["number"])
        review = payload.get("review") or {}
        if found is None or payload.get("action") not in ("submitted", "dismissed"):
            return
        state = "dismissed" if payload["action"] == "dismissed" else str(review.get("state", "")).lower()
        await asyncio.to_thread(
            self._publish,
            REVIEW_SUBMITTED,
            {
                "card_id": found["card_id"],
                "state": state,
                "reviewer": (review.get("user") or {}).get("login", "?"),
                "url": review.get("html_url"),
                # What the reviewer asked and on which branch: an AI branch gets a follow-up turn.
                "body": str(review.get("body") or "")[:4000],
                "head_ref": str((payload["pull_request"].get("head") or {}).get("ref") or "")[:255],
            },
        )

    async def _checks(self, event, payload, repo, installation_id):
        item = payload.get(event) or {}
        sha = payload.get("sha") if event == "status" else item.get("head_sha")
        if not sha:
            return
        for pr in await asyncio.to_thread(self.repo.prs_by_sha, repo, sha):
            if pr["state"] != "open":
                continue
            await self.refresh(pr["card_id"], repo, installation_id, pr["base_ref"], sha)
            verify = (await asyncio.to_thread(self.cards.product_settings, pr["card_id"]))["verify_check"]
            if event == "check_run" and item.get("name") == verify and item.get("status") == "completed":
                output = item.get("output") or {}
                await asyncio.to_thread(
                    self._publish,
                    DEV_VERIFIED,
                    {
                        "card_id": pr["card_id"],
                        "sha": sha,
                        "conclusion": item.get("conclusion") or "",
                        "text": output.get("text"),
                        "url": item.get("html_url"),
                    },
                )

    async def _workflow_run(self, run: dict, workflow: dict, repo: str):
        sha = run.get("head_sha")
        names = {run.get("name"), workflow.get("name"), run.get("path"), workflow.get("path")}
        for pr in await asyncio.to_thread(self.repo.prs_by_sha, repo, sha or ""):
            configured = (await asyncio.to_thread(self.cards.product_settings, pr["card_id"]))["dev_workflow"]
            if not deploy_matches(configured, names):
                continue
            conclusion = run.get("conclusion") or ""
            await asyncio.to_thread(
                self._publish,
                DEPLOY_FINISHED,
                {
                    "card_id": pr["card_id"],
                    "sha": sha,
                    "conclusion": "success" if conclusion in PASSING else conclusion,
                    "url": run.get("html_url"),
                    "workflow": configured,
                },
            )

    # Execution: branch, plan file and draft PR -------------------------------------------

    # The AI's code (docs/task-workspaces.md §6) -----------------------------------------------

    async def prepare_branch(self, repo: str, branch: str) -> dict:
        """What the code workspace checks out: the item's branch when it exists, else the default."""
        found = await asyncio.to_thread(self.repo.managed, repo)
        if found is None or not self.github.configured:
            raise GitHubError("repository_not_managed", 404)
        base = found.get("default_branch") or "main"
        head = await self.github.ref_head(found["installation_id"], repo, branch)
        return {"ref": branch if head else base, "base": base, "exists": head is not None}

    async def publish_code(
        self,
        *,
        card_id: int,
        run_id: int,
        repo: str,
        branch: str,
        base: str,
        parent: str,
        files: list[dict],
        message: str,
        title: str,
        body: str,
        approval: dict,
    ) -> dict:
        """One commit on the item's `kubbi/` branch (fast-forward only) and its draft pull request,
        audited with the plan approval that authorized it."""
        found = await asyncio.to_thread(self.repo.managed, repo)
        if found is None or not self.github.configured:
            raise GitHubError("repository_not_managed", 404)
        refused = push_refusal(branch, found.get("default_branch") or base, files)
        if refused:
            raise GitHubError(refused, 422)
        installation = found["installation_id"]
        commit = await self.github.push_files(installation, repo, branch, parent, files, message)
        with self.uow.begin() as tx:
            self.audit.record(
                tx,
                "agent:implementacao",
                "code_pushed",
                {
                    "repo": repo,
                    "branch": branch,
                    "commit": commit,
                    "files": len(files),
                    "run_id": run_id,
                    "plan_version": approval.get("version"),
                    "approved_by": approval.get("approved_by"),
                },
                card_id=card_id,
            )
        pr = await self.github.draft_pull_request(installation, repo, branch, base, title, body)
        with contextlib.suppress(GitHubError):
            await self.link(repo, installation, pr, "agent:implementacao")
        return {"commit": commit, "pr_url": pr.get("html_url"), "number": pr.get("number")}

    async def open_pr(self, event):
        """Handler of `plan.ready` (work): a token restricted to the card's repository opens it."""
        data = event.data
        found = await asyncio.to_thread(self.repo.managed, data["repo"])
        if found is None or not self.github.configured:
            return
        try:
            pr = await self.github.open_draft_pr(
                found["installation_id"],
                found["full_name"],
                data["key"],
                data["title"],
                data["plan"],
                data["spec"],
            )
        except GitHubError as error:
            log.warning("platform_github_pr_failed card=%s reason=%s", data["key"], error.code)
            await asyncio.to_thread(
                self._publish, PR_FAILED, {"card_id": data["card_id"], "code": error.code}
            )
            return
        with contextlib.suppress(GitHubError):
            await self.link(found["full_name"], found["installation_id"], pr, "agent:execucao")
