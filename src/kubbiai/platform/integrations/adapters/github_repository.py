"""SQL for GitHub installations, repositories, team repositories, pull requests, webhook deliveries,
photos and user authorizations (tokens Fernet-encrypted)."""

from __future__ import annotations

import hashlib
import time

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from kubbiai.platform.integrations.adapters.tables import (
    avatars,
    deliveries,
    github_accounts,
    github_app,
    installations,
    pull_requests,
    repos,
    team_repos,
)
from kubbiai.platform.shared.adapters.db import Database, insert_new, row, upsert
from kubbiai.platform.shared.domain.errors import Conflict


class SqlGitHubRepository:
    def __init__(self, db: Database):
        self.db = db

    # Installations -----------------------------------------------------------------------

    def installations(self) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r) for r in c.execute(select(installations).order_by(installations.c.account)).mappings()
            ]

    def installation(self, installation_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(installations).where(installations.c.id == installation_id))
                .mappings()
                .first()
            )

    def put_installation(self, tx, installation_id: int, account: str, account_type: str, status: str):
        values = {"id": installation_id, "account": account, "account_type": account_type, "status": status}
        if not insert_new(tx, installations, {**values, "created_at": time.time()}, ["id"]):
            tx.execute(update(installations).where(installations.c.id == installation_id).values(**values))

    def installation_failed(self, installation_id: int, error: str):
        with self.db.begin() as tx:
            tx.execute(
                update(installations)
                .where(installations.c.id == installation_id)
                .values(sync_error=error[:300])
            )

    def installation_synced(self, tx, installation_id: int):
        tx.execute(
            update(installations)
            .where(installations.c.id == installation_id)
            .values(synced_at=time.time(), sync_error=None, status="active")
        )

    # Repositories ------------------------------------------------------------------------

    def repos_for(self, team_ids=None, *, q: str | None = None, limit: int | None = None, offset: int = 0):
        """Present repositories (of these teams) of active installations, by name; `limit` pages
        them and answers with the total too: `(rows, total)`."""
        active = select(installations.c.id).where(installations.c.status == "active")
        query = select(repos).where(repos.c.present.is_(True), repos.c.installation_id.in_(active))
        if team_ids is not None:
            query = query.where(
                repos.c.id.in_(select(team_repos.c.repo_id).where(team_repos.c.team_id.in_(list(team_ids))))
            )
        if q:
            escaped = q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.where(func.lower(repos.c.full_name).like(f"%{escaped}%", escape="\\"))
        with self.db.read() as c:
            if limit is None:
                return [dict(r) for r in c.execute(query.order_by(repos.c.full_name)).mappings()]
            total = c.execute(select(func.count()).select_from(query.subquery())).scalar_one()
            page = query.order_by(repos.c.full_name).limit(limit).offset(offset)
            return [dict(r) for r in c.execute(page).mappings()], total

    def repo(self, full_name: str | None) -> dict | None:
        if not full_name:
            return None
        with self.db.read() as c:
            return row(c.execute(select(repos).where(repos.c.full_name == full_name)).mappings().first())

    def managed(self, full_name: str | None) -> dict | None:
        """The repository when present in an active installation."""
        if not full_name:
            return None
        with self.db.read() as c:
            found = (
                c.execute(
                    select(repos, installations.c.status.label("installation_status"))
                    .join(installations, installations.c.id == repos.c.installation_id)
                    .where(repos.c.full_name == full_name, repos.c.present.is_(True))
                )
                .mappings()
                .first()
            )
        return dict(found) if found and found["installation_status"] == "active" else None

    def set_knowledge_ref(self, tx, repo_id: int, ref: str):
        tx.execute(update(repos).where(repos.c.id == repo_id).values(knowledge_ref=ref))

    def repo_teams(self, repo_id: int) -> list[int]:
        with self.db.read() as c:
            return list(
                c.execute(select(team_repos.c.team_id).where(team_repos.c.repo_id == repo_id)).scalars()
            )

    def team_repo_names(self, team_id: int) -> list[str]:
        with self.db.read() as c:
            return list(
                c.execute(
                    select(repos.c.full_name)
                    .join(team_repos, team_repos.c.repo_id == repos.c.id)
                    .where(team_repos.c.team_id == team_id, repos.c.present.is_(True))
                    .order_by(repos.c.full_name)
                ).scalars()
            )

    def apply_repos(self, tx, installation_id: int, items: list[dict]) -> int:
        """Repositories granted to the installation; the others of it are marked not present."""
        now, added = time.time(), 0
        known = {r["full_name"] for r in tx.execute(select(repos.c.full_name)).mappings()}
        for item in items:
            values = {
                "github_id": item["id"],
                "installation_id": installation_id,
                "default_branch": item.get("default_branch") or "main",
                "private": bool(item.get("private", True)),
                "archived": bool(item.get("archived", False)),
                "html_url": item.get("html_url"),
                "present": True,
                "synced_at": now,
            }
            upsert(tx, repos, {"full_name": item["full_name"], **values}, ["full_name"])
            added += item["full_name"] not in known
        granted = {item["full_name"] for item in items}
        tx.execute(
            update(repos)
            .where(repos.c.installation_id == installation_id, repos.c.full_name.not_in(granted or {""}))
            .values(present=False)
        )
        return added

    def set_team_repos(self, tx, team_id: int, items: list[dict], granted: set[str]):
        """The team's repositories on GitHub; the ones people linked in the platform stay."""
        ids = {r.full_name: r.id for r in tx.execute(select(repos.c.id, repos.c.full_name))}
        tx.execute(
            delete(team_repos).where(
                team_repos.c.team_id == team_id,
                (team_repos.c.source.is_(None)) | (team_repos.c.source != "manual"),
            )
        )
        rows = [
            {
                "team_id": team_id,
                "repo_id": ids[r["full_name"]],
                "permission": r.get("permission"),
                "source": "github",
            }
            for r in items
            if r["full_name"] in ids and r["full_name"] in granted
        ]
        for item in rows:
            insert_new(tx, team_repos, item, ["team_id", "repo_id"])

    # Repositories linked by people (docs/github.md) ---------------------------------------

    def team_repo_links(self, team_id: int) -> list[dict]:
        with self.db.read() as c:
            found = c.execute(
                select(repos.c.id, repos.c.full_name, repos.c.installation_id, team_repos.c.source)
                .join(team_repos, team_repos.c.repo_id == repos.c.id)
                .where(team_repos.c.team_id == team_id, repos.c.present.is_(True))
                .order_by(repos.c.full_name)
            ).mappings()
            return [{**dict(r), "source": r["source"] or "github"} for r in found]

    def linkable_repos(self, team_id: int, installation_ids, q: str | None, limit: int, offset: int):
        """Present repositories not yet linked to the team, in these installations (None: all), of
        installations still active (an uninstalled or suspended App reaches none of them)."""
        linked = select(team_repos.c.repo_id).where(team_repos.c.team_id == team_id)
        active = select(installations.c.id).where(installations.c.status == "active")
        query = select(repos.c.id, repos.c.full_name, repos.c.installation_id, repos.c.private).where(
            repos.c.present.is_(True), repos.c.id.not_in(linked), repos.c.installation_id.in_(active)
        )
        if installation_ids is not None:
            query = query.where(repos.c.installation_id.in_(list(installation_ids) or [-1]))
        if q:
            escaped = q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.where(func.lower(repos.c.full_name).like(f"%{escaped}%", escape="\\"))
        with self.db.read() as c:
            total = c.execute(select(func.count()).select_from(query.subquery())).scalar_one()
            page = query.order_by(repos.c.full_name).limit(limit).offset(offset)
            return [dict(r) for r in c.execute(page).mappings()], total

    def link_team_repo(self, tx, team_id: int, repo_id: int) -> bool:
        exists = tx.execute(
            select(team_repos.c.repo_id).where(
                team_repos.c.team_id == team_id, team_repos.c.repo_id == repo_id
            )
        ).first()
        if exists:
            return False
        tx.execute(insert(team_repos).values(team_id=team_id, repo_id=repo_id, source="manual"))
        return True

    def unlink_team_repo(self, tx, team_id: int, repo_id: int) -> bool:
        """Only a link made in the platform: GitHub's own team repositories come from GitHub."""
        done = tx.execute(
            delete(team_repos).where(
                team_repos.c.team_id == team_id,
                team_repos.c.repo_id == repo_id,
                team_repos.c.source == "manual",
            )
        )
        return bool(done.rowcount)

    # The GitHub App created through the platform -------------------------------------------

    def app(self) -> dict | None:
        """The stored App, its secrets decrypted (only the GitHub client reads them)."""
        with self.db.read() as c:
            found = c.execute(select(github_app).where(github_app.c.id == 1)).mappings().first()
        if found is None:
            return None
        return {
            **dict(found),
            "private_key": self.db.decrypt(found["private_key"]),
            "webhook_secret": self.db.decrypt(found["webhook_secret"]),
            "client_secret": self.db.decrypt(found["client_secret"]),
        }

    def app_stamp(self) -> float | None:
        with self.db.read() as c:
            return c.execute(select(github_app.c.created_at).where(github_app.c.id == 1)).scalar()

    def save_app(self, tx, values: dict):
        secret = {k: self.db.encrypt(values[k]) for k in ("private_key", "webhook_secret", "client_secret")}
        if tx.execute(select(github_app.c.id).where(github_app.c.id == 1)).first():
            raise Conflict("github_app_exists")
        tx.execute(insert(github_app).values(id=1, **{**values, **secret}))

    def drop_team_repos(self, tx, team_ids: list[int]):
        if team_ids:
            tx.execute(delete(team_repos).where(team_repos.c.team_id.in_(team_ids)))

    # Pull requests -----------------------------------------------------------------------

    def card_prs(self, card_id: int) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(pull_requests)
                    .where(pull_requests.c.card_id == card_id)
                    .order_by(pull_requests.c.number)
                ).mappings()
            ]

    def prs_by_sha(self, repo: str, sha: str) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(pull_requests).where(pull_requests.c.repo == repo, pull_requests.c.head_sha == sha)
                ).mappings()
            ]

    def pr(self, repo: str, number: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(
                    select(pull_requests).where(
                        pull_requests.c.repo == repo, pull_requests.c.number == number
                    )
                )
                .mappings()
                .first()
            )

    def upsert_pr(self, tx, card_id: int, values: dict) -> bool:
        found = tx.execute(
            select(pull_requests.c.id).where(
                pull_requests.c.repo == values["repo"], pull_requests.c.number == values["number"]
            )
        ).scalar()
        try:
            if found is None:
                tx.execute(insert(pull_requests).values(card_id=card_id, updated_at=time.time(), **values))
            else:
                tx.execute(
                    update(pull_requests)
                    .where(pull_requests.c.id == found)
                    .values(updated_at=time.time(), **values)
                )
        except IntegrityError:
            raise Conflict("pr_link_race") from None
        return found is None

    # Webhook deliveries ------------------------------------------------------------------

    def add_delivery(self, tx, delivery_id: str, event: str, payload: str) -> bool:
        """False for a redelivery, also when two replicas receive it at the same time."""
        values = {"id": delivery_id, "event": event, "payload": payload, "status": "queued"}
        return insert_new(tx, deliveries, {**values, "received_at": time.time()}, ["id"])

    def delivery(self, delivery_id: str) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(deliveries).where(deliveries.c.id == delivery_id)).mappings().first())

    def finish_delivery(self, delivery_id: str, status: str, error: str | None = None):
        with self.db.begin() as tx:
            tx.execute(
                update(deliveries)
                .where(deliveries.c.id == delivery_id)
                .values(status=status, error=error, payload="", processed_at=time.time())
            )

    # The AI's branches (docs/task-workspaces.md §8) ----------------------------------------

    def stale_agent_branches(self, closed_before: float, limit: int = 50) -> list[dict]:
        """Closed pull requests on `kubbi/` branches not deleted yet: merged ones at once, the
        others once closed before `closed_before`."""
        with self.db.read() as c:
            found = c.execute(
                select(pull_requests)
                .where(
                    pull_requests.c.head_ref.like("kubbi/%"),
                    pull_requests.c.state == "closed",
                    pull_requests.c.branch_deleted.is_not(True),
                    (pull_requests.c.merged.is_(True)) | (pull_requests.c.updated_at < closed_before),
                )
                .order_by(pull_requests.c.updated_at)
                .limit(limit)
            ).mappings()
            return [dict(r) for r in found]

    def head_open(self, repo: str, head_ref: str) -> bool:
        with self.db.read() as c:
            return (
                c.execute(
                    select(pull_requests.c.id).where(
                        pull_requests.c.repo == repo,
                        pull_requests.c.head_ref == head_ref,
                        pull_requests.c.state == "open",
                    )
                ).first()
                is not None
            )

    def branch_deleted(self, repo: str, head_ref: str):
        with self.db.begin() as tx:
            tx.execute(
                update(pull_requests)
                .where(pull_requests.c.repo == repo, pull_requests.c.head_ref == head_ref)
                .values(branch_deleted=True)
            )

    def prune_deliveries(self, older_than: float):
        with self.db.begin() as tx:
            tx.execute(
                delete(deliveries).where(
                    deliveries.c.status != "queued", deliveries.c.received_at < time.time() - older_than
                )
            )

    # Photos ------------------------------------------------------------------------------

    def avatar(self, github_id: int) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(avatars).where(avatars.c.github_id == github_id)).mappings().first())

    def avatar_meta(self, github_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(
                    select(
                        avatars.c.github_id, avatars.c.source_url, avatars.c.source_etag, avatars.c.checked_at
                    ).where(avatars.c.github_id == github_id)
                )
                .mappings()
                .first()
            )

    def avatar_ids(self) -> set[int]:
        with self.db.read() as c:
            return set(c.execute(select(avatars.c.github_id)).scalars())

    def put_avatar(self, github_id: int, source_url: str, content: bytes, content_type: str, source_etag):
        now = time.time()
        values = {
            "content": content,
            "content_type": content_type,
            "etag": hashlib.sha256(content).hexdigest()[:32],
            "source_url": source_url[:500],
            "source_etag": (source_etag or "")[:200] or None,
            "fetched_at": now,
            "checked_at": now,
        }
        with self.db.begin() as tx:
            upsert(tx, avatars, {"github_id": github_id, **values}, ["github_id"])

    def avatar_checked(self, github_id: int):
        with self.db.begin() as tx:
            tx.execute(update(avatars).where(avatars.c.github_id == github_id).values(checked_at=time.time()))

    # User authorizations -----------------------------------------------------------------

    def save_account(
        self, subject: str, github_id: int, token: str, refresh: str | None, expires_at: float | None
    ):
        values = {
            "github_id": github_id,
            "token": self.db.encrypt(token),
            "refresh": self.db.encrypt(refresh) if refresh else None,
            "expires_at": expires_at,
            "linked_at": time.time(),
        }
        with self.db.begin() as tx:
            # One GitHub account links one person: a previous link of it is replaced.
            tx.execute(
                delete(github_accounts).where(
                    github_accounts.c.github_id == github_id, github_accounts.c.subject != subject
                )
            )
            upsert(tx, github_accounts, {"subject": subject, **values}, ["subject"])

    def account_tokens(self, subject: str) -> tuple[str, str | None, float | None] | None:
        with self.db.read() as c:
            found = (
                c.execute(select(github_accounts).where(github_accounts.c.subject == subject))
                .mappings()
                .first()
            )
        if found is None:
            return None
        return (
            self.db.decrypt(found["token"]),
            self.db.decrypt(found["refresh"]) if found["refresh"] else None,
            found["expires_at"],
        )

    def delete_account(self, subject: str):
        with self.db.begin() as tx:
            tx.execute(delete(github_accounts).where(github_accounts.c.subject == subject))

    def count_accounts(self) -> int:
        with self.db.read() as c:
            return c.scalar(select(func.count()).select_from(github_accounts))
