"""GitHub rules (pure): webhook signature, card key in branch/title, PR values, checks, PKCE, slug."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import unicodedata
from datetime import datetime
from urllib.parse import urlsplit

CARD_KEY = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9}-\d{1,9})(?![0-9])")
PASSING = ("success", "neutral", "skipped")
SYNC_EVENTS = ("installation_repositories", "team", "membership", "member", "organization", "team_add")
PR_ACTIONS = ("opened", "reopened", "synchronize", "ready_for_review", "edited", "converted_to_draft")
HANDLED = (
    "installation",
    *SYNC_EVENTS,
    "push",
    "pull_request",
    "check_run",
    "check_suite",
    "status",
    "pull_request_review",
    "workflow_run",
)


def signature_valid(secret: bytes, body: bytes, header: str) -> bool:
    """`X-Hub-Signature-256`, compared in constant time."""
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), header.encode())


def delivery_valid(delivery: str, event: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9-]{1,64}", delivery) and re.fullmatch(r"[a-z_]{1,40}", event))


def card_key(*texts: str | None) -> str | None:
    """The first card key in the branch (`feat/SOC-12/...`) or the title (`feat(SOC-12): ...`)."""
    for text in texts:
        found = CARD_KEY.search(text or "")
        if found:
            return found[1]
    return None


def links_to(card: dict, repo: str, team_repos: list[int]) -> bool:
    """A PR links to the card of its repository; a card without one accepts its team's repositories."""
    if card["repo"] == repo:
        return True
    return card["repo"] is None and card["team_id"] in team_repos


def pr_values(pr: dict) -> dict:
    return {
        "number": pr["number"],
        "url": pr.get("html_url"),
        "state": "closed" if pr.get("state") == "closed" else "open",
        "draft": bool(pr.get("draft")),
        "merged": bool(pr.get("merged")),
        "head_ref": (pr.get("head") or {}).get("ref"),
        "head_sha": (pr.get("head") or {}).get("sha"),
        "base_ref": (pr.get("base") or {}).get("ref"),
    }


def check_rows(runs: list[dict], statuses: list[dict]) -> list[dict]:
    """Check runs and commit statuses of a head SHA as pass / fail / pending rows."""
    rows = []
    for run in runs:
        if run.get("status") != "completed":
            state = "pending"
        elif run.get("conclusion") in PASSING:
            state = "pass"
        else:
            state = "fail"
        output = run.get("output") or {}
        rows.append(
            {"name": run["name"], "status": state, "url": run.get("html_url"), "summary": output.get("title")}
        )
    for status in statuses:
        state = {"success": "pass", "pending": "pending"}.get(status.get("state"), "fail")
        rows.append(
            {
                "name": status["context"],
                "status": state,
                "url": status.get("target_url"),
                "summary": status.get("description"),
            }
        )
    return rows


def required_contexts(branch: dict) -> list[str] | None:
    """Required status checks of a protected branch, or None when it is not protected."""
    rules = (branch.get("protection") or {}).get("required_status_checks") or {}
    if not branch.get("protected") or not rules:
        return None
    names = list(rules.get("contexts") or []) + [c["context"] for c in rules.get("checks") or []]
    return sorted(set(names)) or None


def deploy_matches(configured: str | None, names) -> bool:
    """The product's `dev_workflow`, by name or by file path."""
    return bool(configured) and any(
        n and (n == configured or str(n).endswith("/" + configured)) for n in names
    )


def challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def epoch(value: str | None) -> float | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def slug(text: str, limit=40) -> str:
    # Decompose accents first so "investigação" becomes "investigacao", not "investigao".
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    value = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    return value[:limit].strip("-") or "card"


# Publishing the AI's code (docs/task-workspaces.md §6) ------------------------------------------

AGENT_BRANCH = re.compile(r"kubbi/[A-Za-z0-9._-]{1,80}")
# An unmerged AI branch stays this long after its PR closed (GitHub does nothing on close); a
# merged one goes at once. The sweep runs at most this often.
BRANCH_GRACE_SECONDS = 7 * 86400
BRANCH_SWEEP_SECONDS = 6 * 3600
PUSH_FILES = 1000
PUSH_BYTES = 20_000_000
MODES = ("100644", "100755")
STATUSES = ("added", "modified", "deleted")
# CI workflows run with the repository's secrets: the AI never changes them (people do).
WORKFLOW_PREFIX = ".github/workflows/"


def push_refusal(branch: str, base: str, files) -> str | None:
    """Why a push of the AI's changes is refused, or None. The files come from the task workspace,
    so every path, mode and content is checked again here."""
    if (
        not AGENT_BRANCH.fullmatch(branch or "")
        or branch == base
        or ".." in branch
        or branch.endswith(".lock")
    ):
        return "branch_not_allowed"
    if not isinstance(files, list) or not files or len(files) > PUSH_FILES:
        return "invalid_changes"
    total, seen = 0, set()
    for item in files:
        if not isinstance(item, dict):
            return "invalid_changes"
        path, status = item.get("path"), item.get("status")
        if not isinstance(path, str) or not _safe_path(path) or path in seen:
            return "invalid_path"
        seen.add(path)
        if path.startswith(WORKFLOW_PREFIX):
            return "workflow_files_refused"
        if status not in STATUSES:
            return "invalid_changes"
        if status == "deleted":
            continue
        if item.get("mode") not in MODES or not isinstance(item.get("content_b64"), str):
            return "invalid_changes"
        try:
            total += len(base64.b64decode(item["content_b64"], validate=True))
        except ValueError:
            return "invalid_changes"
        if total > PUSH_BYTES:
            return "changes_too_large"
    return None


def _safe_path(path: str) -> bool:
    if not path or len(path) > 1000 or path.startswith("/") or "\\" in path or "\x00" in path:
        return False
    parts = path.split("/")
    return all(p not in ("", ".", "..") for p in parts) and parts[0] != ".git"


def granted_permissions(wanted: dict, granted: dict | None) -> dict:
    """The token permissions to ask for: what is wanted, within what the installation granted
    (`write` lowers to `read` when only read was granted). Unknown grants keep what is wanted."""
    if granted is None:
        return dict(wanted)
    result = {}
    for name, level in wanted.items():
        if name not in granted:
            continue
        result[name] = level if granted[name] == "write" or level == "read" else "read"
    return result


# Creating the GitHub App from the platform (GitHub's manifest flow) -------------------------------
#
# The admin confirms a manifest on GitHub; GitHub hands the App's id, private key and secrets back to
# the platform once (`/app-manifests/{code}/conversions`), so nobody downloads or copies a key.

APP_PERMISSIONS = {
    "contents": "write",
    "pull_requests": "write",
    "metadata": "read",
    "checks": "read",
    "statuses": "read",
    "actions": "read",
    # Organization teams and their members (ignored on a personal account).
    "members": "read",
}
APP_EVENTS = (
    "check_run",
    "check_suite",
    "pull_request",
    "pull_request_review",
    "push",
    "status",
    "workflow_run",
    "team",
    "membership",
    "member",
    "organization",
)
APP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{1,33}")
ACCOUNT_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
OWNERS = ("personal", "organization")


def webhook_reachable(origin: str) -> bool:
    """GitHub delivers webhooks only to a public HTTPS address; a local platform has an App without a
    webhook (installations and PRs still work through the API and the periodic sync)."""
    parts = urlsplit(origin)
    host = (parts.hostname or "").lower()
    local = host in ("localhost", "127.0.0.1", "::1") or host.endswith((".localhost", ".test", ".local"))
    return parts.scheme == "https" and bool(host) and not local


def app_manifest(origin: str, name: str, *, public: bool) -> dict:
    origin = origin.rstrip("/")
    hooks = webhook_reachable(origin)
    manifest = {
        "name": name,
        "url": origin + "/kubbi/app",
        "redirect_url": origin + "/kubbi/platform/github/app/created",
        "callback_urls": [origin + "/kubbi/platform/github/callback"],
        "setup_url": origin + "/kubbi/platform/github/setup",
        "setup_on_update": True,
        "public": public,
        "default_permissions": dict(APP_PERMISSIONS),
        "default_events": list(APP_EVENTS) if hooks else [],
        "request_oauth_on_install": False,
    }
    if hooks:
        # GitHub refuses a manifest whose hook URL is not public, even an inactive one.
        manifest["hook_attributes"] = {"url": origin + "/kubbi/platform/github/webhook", "active": True}
    return manifest


def manifest_target(web_url: str, owner: str, org: str | None, state: str) -> str:
    """Where the browser posts the manifest: the person's account or an organization they own."""
    base = web_url.rstrip("/")
    if owner == "organization":
        return f"{base}/organizations/{org}/settings/apps/new?state={state}"
    return f"{base}/settings/apps/new?state={state}"


def app_request_errors(owner, org, name) -> str | None:
    if owner not in OWNERS:
        return "invalid_owner"
    if owner == "organization" and not (isinstance(org, str) and ACCOUNT_LOGIN.fullmatch(org)):
        return "invalid_organization"
    if not (isinstance(name, str) and APP_NAME.fullmatch(name.strip())):
        return "invalid_app_name"
    return None


def may_link_repo(
    admin: bool, leads_team: bool, person_login: str | None, repo: dict, installation: dict
) -> bool:
    """Who links a repository to a team: an admin, any repository the App reaches; the team's tech
    lead, the repositories of their own personal account (an organization's repositories reach its
    teams through GitHub's own teams, which the sync follows)."""
    if admin:
        return True
    if not leads_team or not person_login:
        return False
    return (
        installation.get("account_type") == "User"
        and installation.get("account", "").lower() == person_login.lower()
        and repo.get("installation_id") == installation.get("id")
    )
