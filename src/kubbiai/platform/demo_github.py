"""Simulated GitHub for the demo (`kubbiai.cli --demo demo-github`, port 8094). Only built by --demo.

It serves the API subset the platform uses (App JWT, installation and user tokens, repos, teams,
members, refs, contents, pulls, checks), a user authorization page with fictitious accounts and
`/_demo`, which fires signed webhook events (check_run, workflow_run, review, merge) at the
gateway. Everything is synthetic and lives in memory.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import html
import json
import secrets
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from kubbiai.platform.integrations.domain.github import challenge
from kubbiai.platform.work.domain.spec import validate_spec

ORG = "kubbiai-demo"
APP_ID = 4040
APP_SLUG = "kubbiai-demo"
CLIENT_ID = "Iv1.kubbiaidemo"
INSTALLATION_ID = 4242
REFRESH_SECONDS = 15_811_200
GATEWAY_CALLBACKS = ("http://127.0.0.1:8081", "http://localhost:8081")
# Fictitious people; alice and bob are the accounts of the demo logins A and B.
USERS = {
    1001: {"login": "alice-chen", "name": "Alice Chen", "email": "alice@demo.invalid"},
    1002: {"login": "bob-silva", "name": "Bob Silva", "email": "bob@demo.invalid"},
    1003: {"login": "carla-devsec", "name": "Carla Nunes", "email": None},
    1004: {"login": "diego-secops", "name": "Diego Ferraz", "email": "diego@demo.invalid"},
    1005: {"login": "beatriz-appsec", "name": "Beatriz Moura", "email": None},
    1006: {"login": "rafael-secops", "name": "Rafael Tanaka", "email": "rafael@demo.invalid"},
    1007: {"login": "juliana-platform", "name": "Juliana Santos", "email": None},
    1008: {"login": "marcos-appsec", "name": "Marcos Albuquerque", "email": None},
    1009: {"login": "fernanda-product", "name": "Fernanda Lima", "email": "fernanda@demo.invalid"},
    1010: {"login": "thiago-secops", "name": "Thiago Ribeiro", "email": None},
}
LOGINS = {u["login"]: i for i, u in USERS.items()}
AVATARS = Path(__file__).resolve().parent / "demo_assets" / "avatars"
# Skills and instructions kept in the demo repositories (synchronized into the platform library).
KNOWLEDGE = json.loads(
    (Path(__file__).resolve().parent / "demo_assets" / "repos" / "knowledge.json").read_text()
)
# Typical project files per repository (Node with Compose, Go, Python with uv and .kubbi/workspace.yaml),
# so the Environments page and the task workspaces' detection have something to show.
PROJECT_FILES = json.loads(
    (Path(__file__).resolve().parent / "demo_assets" / "repos" / "project_files.json").read_text()
)
REPOS = {
    "soc-automations": {"id": 9001, "protected": None},
    "cluster-workers": {"id": 9002, "protected": None},
    "kubbiai": {"id": 9003, "protected": ["tests", "sast"]},
}
TEAMS = {
    "appsec": {
        "id": 501,
        "name": "AppSec",
        "description": "Application security: connector policies, cluster workers, and review gates.",
        "maintainers": [1008, 1002],
        "members": [1005, 1001],
        "repos": ["cluster-workers"],
    },
    "platform": {
        "id": 502,
        "name": "Platform",
        "description": "KubbiAI platform engineering: gateway, agent runtime, connectors, and UI.",
        "maintainers": [1001, 1007],
        "members": [1003, 1002, 1009],
        "repos": ["kubbiai", "cluster-workers"],
    },
    "secops": {
        "id": 503,
        "name": "SecOps",
        "description": "Security operations: alerts, response playbooks, IP blocking, and containment.",
        "maintainers": [1010, 1001],
        "members": [1004, 1006, 1002],
        "repos": ["soc-automations"],
    },
    "soc": {
        "id": 504,
        "name": "SOC",
        "description": "Security Operations Center: 24x7 SIEM and EDR monitoring, triage, and response.",
        "maintainers": [1006, 1001],
        "members": [1004, 1010, 1002],
        "repos": ["soc-automations"],
    },
}
# A saved state from another team layout keeps its PRs but takes the teams of this version.
TEAMS_VERSION = hashlib.sha256(json.dumps(TEAMS, sort_keys=True).encode()).hexdigest()[:16]


def now_iso(offset=0) -> str:
    return datetime.fromtimestamp(time.time() + offset, UTC).isoformat().replace("+00:00", "Z")


def sign(secret: bytes, body: bytes) -> str:
    return "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()


class FakeGitHub:
    def __init__(self, base_url: str, public_key, webhook_secret: bytes, client_secret: str):
        self.base_url, self.public_key = base_url.rstrip("/"), public_key
        self.webhook_secret, self.client_secret = webhook_secret, client_secret
        self.installation_tokens: dict[str, tuple[float, tuple]] = {}
        self.user_tokens: dict[str, tuple[int, float]] = {}
        self.refresh_tokens: dict[str, int] = {}
        self.codes: dict[str, dict] = {}
        self.teams = copy.deepcopy(TEAMS)
        self.refs = {name: {"main": self._sha(name + ":main")} for name in REPOS}
        self.contents: dict[tuple, dict] = {}
        self.seed_knowledge()
        self.pulls: dict[str, dict[int, dict]] = {name: {} for name in REPOS}
        # Git Data API objects (the AI's commits, docs/task-workspaces.md): blobs, trees, commits.
        self.blobs: dict[str, str] = {}
        self.trees: dict[str, dict] = {}
        self.commits: dict[str, dict] = {}
        # Manifests waiting for their conversion (GitHub's App manifest flow): code -> manifest.
        self.manifests: dict[str, dict] = {}
        self.check_runs: dict[tuple, list] = {}
        self.statuses: dict[tuple, list] = {}
        # Tests read deliveries here instead of posting them; the demo posts to the gateway.
        self.outbox: list | None = None
        self.webhook_url = None
        self.sent: list[dict] = []
        self.avatar_hits = 0

    # The demo restarts often; keep what GitHub would keep so PR numbers never repeat.
    PERSISTED = (
        "teams",
        "refs",
        "contents",
        "pulls",
        "check_runs",
        "statuses",
        "user_tokens",
        "refresh_tokens",
    )

    def dump(self) -> str:
        def pack(value):
            if isinstance(value, dict) and any(isinstance(k, (tuple, int)) for k in value):
                return {
                    "__pairs__": [[list(k) if isinstance(k, tuple) else k, pack(v)] for k, v in value.items()]
                }
            if isinstance(value, dict):
                return {k: pack(v) for k, v in value.items()}
            if isinstance(value, tuple):
                return list(value)
            return value

        return json.dumps(
            {"teams_version": TEAMS_VERSION, **{name: pack(getattr(self, name)) for name in self.PERSISTED}}
        )

    def load(self, text: str):
        def unpack(value):
            if isinstance(value, dict) and "__pairs__" in value:
                return {(tuple(k) if isinstance(k, list) else k): unpack(v) for k, v in value["__pairs__"]}
            if isinstance(value, dict):
                return {k: unpack(v) for k, v in value.items()}
            return value

        data = json.loads(text)
        if data.get("teams_version") != TEAMS_VERSION:
            data.pop("teams", None)
        for name in self.PERSISTED:
            if name in data:
                setattr(self, name, unpack(data[name]))
        self.user_tokens = {k: tuple(v) for k, v in self.user_tokens.items()}

    def seed_knowledge(self):
        """The repositories' skills, instructions and project files on main (kept when a saved state
        exists)."""
        for seeded in (KNOWLEDGE, PROJECT_FILES):
            for name, files in seeded.items():
                for path, text in files.items():
                    self.contents.setdefault((name, "main", path), self.blob(name, path, text))

    def blob(self, name: str, path: str, text: str) -> dict:
        encoded = base64.b64encode(text.encode()).decode()
        return {"sha": self._sha(name + path + encoded), "content": encoded}

    def commit(self, name: str, path: str, text: str | None, branch="main") -> tuple:
        """A commit that changes (or, with `None`, removes) one file: a new head for the branch and
        the `push` event GitHub sends for it."""
        before = self.refs[name].get(branch) or self.refs[name]["main"]
        if text is None:
            self.contents.pop((name, branch, path), None)
        else:
            self.contents[(name, branch, path)] = self.blob(name, path, text)
        self.refs[name][branch] = self._sha(before + path + (text or ""))
        return "push", self.envelope(
            name, {"ref": f"refs/heads/{branch}", "before": before, "after": self.refs[name][branch]}
        )

    def branch_of(self, name: str, ref: str) -> str:
        return next((b for b, sha in self.refs[name].items() if sha == ref), ref)

    def files_at(self, name: str, sha: str) -> dict[str, dict]:
        """The files of a commit: a branch head, or a commit made through the Git Data API."""
        if sha in self.commits:
            return dict(self.trees[self.commits[sha]["tree"]])
        branch = self.branch_of(name, sha)
        return {
            path: item for (repo, ref, path), item in self.contents.items() if repo == name and ref == branch
        }

    def move_branch(self, name: str, branch: str, sha: str) -> tuple:
        """The branch points at a Git Data commit: its files become the branch's, and GitHub's push."""
        before = self.refs[name].get(branch, "0" * 40)
        for key in [k for k in self.contents if k[0] == name and k[1] == branch]:
            del self.contents[key]
        for path, item in self.trees[self.commits[sha]["tree"]].items():
            self.contents[(name, branch, path)] = item
        self.refs[name][branch] = sha
        return "push", self.envelope(name, {"ref": f"refs/heads/{branch}", "before": before, "after": sha})

    @staticmethod
    def _sha(seed: str) -> str:
        return hashlib.sha1(seed.encode(), usedforsecurity=False).hexdigest()

    def repo_json(self, name: str) -> dict:
        return {
            "id": REPOS[name]["id"],
            "name": name,
            "full_name": f"{ORG}/{name}",
            "private": True,
            "archived": False,
            "default_branch": "main",
            "html_url": f"{self.base_url}/{ORG}/{name}",
            "owner": {"login": ORG},
        }

    def avatar_url(self, user_id: int) -> str:
        return f"{self.base_url}/avatars/{USERS[user_id]['login']}.jpg"

    def user_json(self, user_id: int) -> dict:
        user = USERS[user_id]
        return {
            "id": user_id,
            "login": user["login"],
            "name": user["name"],
            "email": user["email"],
            "avatar_url": self.avatar_url(user_id),
        }

    def installation_json(self) -> dict:
        return {"id": INSTALLATION_ID, "app_id": APP_ID, "account": {"login": ORG, "type": "Organization"}}

    # Authentication ----------------------------------------------------------------------

    def bearer(self, request: Request) -> str:
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer "):
            raise HTTPException(401, "Requires authentication")
        return header[7:]

    def app_jwt(self, request: Request):
        try:
            claims = jwt.decode(self.bearer(request), self.public_key, algorithms=["RS256"])
        except jwt.PyJWTError:
            raise HTTPException(401, "A JSON web token could not be decoded") from None
        if str(claims.get("iss")) != str(APP_ID):
            raise HTTPException(401, "Integration not found")

    def installation_scope(self, request: Request, repo: str | None = None):
        found = self.installation_tokens.get(self.bearer(request))
        if found is None or found[0] < time.time():
            raise HTTPException(401, "Bad credentials")
        if repo is not None and found[1] and repo not in found[1]:
            raise HTTPException(404, "Not Found")

    def user_of(self, request: Request) -> int:
        found = self.user_tokens.get(self.bearer(request))
        if found is None or found[1] < time.time():
            raise HTTPException(401, "Bad credentials")
        return found[0]

    # Webhooks ----------------------------------------------------------------------------

    def envelope(self, name: str, extra: dict) -> dict:
        return {
            "repository": self.repo_json(name),
            "installation": {"id": INSTALLATION_ID},
            "sender": {"login": "github-actions[bot]"},
            **extra,
        }

    async def deliver(self, event: str, payload: dict):
        body = json.dumps(payload).encode()
        headers = {
            "Content-Type": "application/json",
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": str(uuid.uuid4()),
            "X-Hub-Signature-256": sign(self.webhook_secret, body),
        }
        self.sent.append({"event": event, "action": payload.get("action")})
        if self.outbox is not None:
            self.outbox.append((headers, body))
            return
        if self.webhook_url:
            async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
                try:
                    await client.post(self.webhook_url, content=body, headers=headers)
                except httpx.HTTPError:
                    pass

    def pr_json(self, name: str, pr: dict) -> dict:
        return {
            "number": pr["number"],
            "title": pr["title"],
            "body": pr["body"],
            "state": pr["state"],
            "draft": pr["draft"],
            "merged": pr["merged"],
            "html_url": f"{self.base_url}/{ORG}/{name}/pull/{pr['number']}",
            "head": {"ref": pr["head"], "sha": self.refs[name].get(pr["head"], pr.get("sha"))},
            "base": {"ref": pr["base"]},
        }

    def check_run(self, name: str, sha: str, check: str, conclusion: str, text: str | None = None) -> tuple:
        runs = [r for r in self.check_runs.get((name, sha), []) if r["name"] != check]
        run = {
            "id": secrets.randbelow(10**9),
            "name": check,
            "head_sha": sha,
            "status": "completed",
            "conclusion": conclusion,
            "html_url": f"{self.base_url}/{ORG}/{name}/runs/{check}",
            "output": {"title": f"{check}: {conclusion}", "text": text},
        }
        self.check_runs[(name, sha)] = [*runs, run]
        return "check_run", self.envelope(name, {"action": "completed", "check_run": run})

    def verify(self, name: str, number: int) -> tuple:
        pr = self.pulls[name][number]
        sha = self.refs[name][pr["head"]]
        criteria = [c for c in validate_spec(pr["body"] or "").criteria if c.verification == "dev"]
        results = [
            {"criterion": c.id, "status": "pass", "detail": "Verified in dev (simulated)."} for c in criteria
        ]
        return self.check_run(name, sha, "verify-dev", "success", json.dumps({"results": results}))

    def review(self, name: str, number: int, state: str, reviewer=1002, body: str = "") -> tuple:
        pr = self.pulls[name][number]
        return "pull_request_review", self.envelope(
            name,
            {
                "action": "submitted",
                "review": {
                    "state": state,
                    "body": body,
                    "user": {"login": USERS[reviewer]["login"]},
                    "html_url": f"{self.base_url}/{ORG}/{name}/pull/{number}#review",
                },
                "pull_request": self.pr_json(name, pr),
            },
        )

    def workflow_run(self, name: str, number: int, workflow="deploy-dev", conclusion="success") -> tuple:
        pr = self.pulls[name][number]
        sha = self.refs[name][pr["head"]]
        run = {
            "name": workflow,
            "path": f".github/workflows/{workflow}.yml",
            "head_sha": sha,
            "head_branch": pr["head"],
            "status": "completed",
            "conclusion": conclusion,
            "html_url": f"{self.base_url}/{ORG}/{name}/actions/runs/1",
        }
        return "workflow_run", self.envelope(
            name,
            {"action": "completed", "workflow_run": run, "workflow": {"name": workflow, "path": run["path"]}},
        )

    def merge(self, name: str, number: int) -> tuple:
        pr = self.pulls[name][number]
        pr.update(state="closed", merged=True)
        return "pull_request", self.envelope(
            name, {"action": "closed", "pull_request": self.pr_json(name, pr)}
        )


def create_fake_github(directory: Path, *, base_url="http://127.0.0.1:8094", webhook_url=None) -> FastAPI:
    key = serialization.load_pem_private_key((directory / "github-app.pem").read_bytes(), password=None)
    state = FakeGitHub(
        base_url,
        key.public_key(),
        (directory / "github-webhook-secret").read_bytes().strip(),
        (directory / "github-client-secret").read_text().strip(),
    )
    state.webhook_url = webhook_url
    saved = directory / "github-state.json"
    if saved.is_file():
        state.load(saved.read_text())
        state.seed_knowledge()
    app = FastAPI(docs_url=None, openapi_url=None)
    app.state.github = state

    @app.middleware("http")
    async def persist(request: Request, call_next):
        response = await call_next(request)
        if request.method != "GET":
            temporary = saved.with_suffix(".tmp")
            temporary.write_text(state.dump())
            temporary.replace(saved)
        return response

    api = "/api"

    @app.exception_handler(HTTPException)
    async def github_error(_request, error: HTTPException):
        return JSONResponse({"message": error.detail}, status_code=error.status_code)

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/avatars/{name}")
    def avatar(name: str, request: Request):
        # Public, like avatars.githubusercontent.com: fixed file names, never a path from the request.
        login = name.removesuffix(".jpg")
        if login not in LOGINS or name != login + ".jpg":
            raise HTTPException(404, "Not Found")
        state.avatar_hits += 1
        content = (AVATARS / name).read_bytes()
        etag = '"' + hashlib.sha256(content).hexdigest()[:32] + '"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(content, media_type="image/jpeg", headers={"ETag": etag})

    # App and installation --------------------------------------------------------------------

    @app.get(api + "/app/installations")
    def installations(request: Request):
        state.app_jwt(request)
        return [state.installation_json()]

    @app.get(api + "/app/installations/{installation_id}")
    def installation(installation_id: int, request: Request):
        state.app_jwt(request)
        if installation_id != INSTALLATION_ID:
            raise HTTPException(404, "Not Found")
        return state.installation_json()

    @app.post(api + "/app/installations/{installation_id}/access_tokens", status_code=201)
    async def access_token(installation_id: int, request: Request):
        state.app_jwt(request)
        if installation_id != INSTALLATION_ID:
            raise HTTPException(404, "Not Found")
        body = await request.json() if (await request.body()) else {}
        scope = tuple(body.get("repositories") or ())
        if any(name not in REPOS for name in scope):
            raise HTTPException(422, "Repository not accessible")
        token = "ghs_" + secrets.token_urlsafe(30)
        state.installation_tokens[token] = (time.time() + 3600, scope)
        return {
            "token": token,
            "expires_at": now_iso(3600),
            "repository_selection": "selected" if scope else "all",
        }

    @app.get(api + "/installation/repositories")
    def installation_repositories(request: Request):
        state.installation_scope(request)
        return {"total_count": len(REPOS), "repositories": [state.repo_json(n) for n in REPOS]}

    # Organization --------------------------------------------------------------------------

    def org_check(org: str, request: Request):
        state.installation_scope(request)
        if org != ORG:
            raise HTTPException(404, "Not Found")

    @app.get(api + "/orgs/{org}/teams")
    def teams(org: str, request: Request):
        org_check(org, request)
        return [
            {"id": t["id"], "slug": slug, "name": t["name"], "description": t["description"]}
            for slug, t in state.teams.items()
        ]

    @app.get(api + "/orgs/{org}/teams/{slug}/members")
    def team_members(org: str, slug: str, request: Request, role: str = "all"):
        org_check(org, request)
        team = state.teams.get(slug)
        if team is None:
            raise HTTPException(404, "Not Found")
        ids = {"maintainer": team["maintainers"], "member": team["members"]}.get(
            role, team["maintainers"] + team["members"]
        )
        return [{"id": i, "login": USERS[i]["login"], "avatar_url": state.avatar_url(i)} for i in ids]

    @app.get(api + "/orgs/{org}/teams/{slug}/repos")
    def team_repositories(org: str, slug: str, request: Request):
        org_check(org, request)
        team = state.teams.get(slug)
        if team is None:
            raise HTTPException(404, "Not Found")
        return [{**state.repo_json(n), "permissions": {"push": True}} for n in team["repos"]]

    # User authorization --------------------------------------------------------------------

    @app.get("/login/oauth/authorize")
    def authorize(request: Request):
        fields = dict(request.query_params)
        if fields.get("client_id") != CLIENT_ID or fields.get("code_challenge_method") != "S256":
            raise HTTPException(400, "bad_request")
        if not str(fields.get("redirect_uri", "")).startswith(GATEWAY_CALLBACKS):
            raise HTTPException(400, "redirect_uri_mismatch")
        hidden = "".join(
            f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">'
            for k, v in fields.items()
        )
        buttons = "".join(
            f'<button name="user" value="{i}">{html.escape(u["login"])} — '
            f"{html.escape(u['name'])}</button><br>"
            for i, u in USERS.items()
        )
        return HTMLResponse(
            '<!doctype html><meta charset="utf-8"><title>GitHub (demonstração)</title>'
            "<h1>Autorizar KubbiAI (GitHub simulado)</h1><p>Contas fictícias; nenhuma senha é pedida.</p>"
            f'<form method="post" action="/login/oauth/authorize">{hidden}{buttons}</form>'
        )

    @app.post("/login/oauth/authorize")
    async def approve(request: Request):
        data = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        user = int(data.get("user", 0))
        if user not in USERS or not str(data.get("redirect_uri", "")).startswith(GATEWAY_CALLBACKS):
            raise HTTPException(400, "bad_request")
        code = secrets.token_urlsafe(20)
        state.codes[code] = {
            "user": user,
            "challenge": data.get("code_challenge"),
            "redirect_uri": data["redirect_uri"],
            "expires_at": time.time() + 600,
        }
        return RedirectResponse(
            data["redirect_uri"] + "?" + urlencode({"code": code, "state": data["state"]}), 302
        )

    @app.post("/login/oauth/access_token")
    async def access(request: Request):
        data = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        if data.get("client_id") != CLIENT_ID or not secrets.compare_digest(
            data.get("client_secret", ""), state.client_secret
        ):
            return {"error": "incorrect_client_credentials"}
        if data.get("grant_type") == "refresh_token":
            user = state.refresh_tokens.pop(data.get("refresh_token", ""), None)
        else:
            item = state.codes.pop(data.get("code", ""), None)
            valid = (
                item
                and item["expires_at"] > time.time()
                and item["redirect_uri"] == data.get("redirect_uri")
                and challenge(data.get("code_verifier", "")) == item["challenge"]
            )
            user = item["user"] if valid else None
        if user is None:
            return {"error": "bad_verification_code"}
        token, refresh = "ghu_" + secrets.token_urlsafe(30), "ghr_" + secrets.token_urlsafe(30)
        state.user_tokens[token] = (user, time.time() + 28800)
        state.refresh_tokens[refresh] = user
        return {
            "access_token": token,
            "expires_in": 28800,
            "refresh_token": refresh,
            "refresh_token_expires_in": REFRESH_SECONDS,
            # OAuth scheme name, not a credential.
            "token_type": "bearer",  # nosec B105
        }

    @app.get(api + "/user")
    def user(request: Request):
        return state.user_json(state.user_of(request))

    @app.get(api + "/users/{login}")
    def public_user(login: str, request: Request):
        state.installation_scope(request)
        if login not in LOGINS:
            raise HTTPException(404, "Not Found")
        return state.user_json(LOGINS[login])

    @app.get(api + "/user/teams")
    def user_teams(request: Request):
        me = state.user_of(request)
        return [
            {"slug": slug, "name": t["name"], "organization": {"login": ORG}}
            for slug, t in state.teams.items()
            if me in t["maintainers"] + t["members"]
        ]

    # Creating an App from a manifest (docs/github.md) -----------------------------------------

    async def manifest_page(request: Request, state_value: str, org: str | None):
        form = parse_qs((await request.body()).decode())
        try:
            manifest = json.loads(form["manifest"][0])
            redirect = str(manifest["redirect_url"])
        except (KeyError, IndexError, ValueError, TypeError):
            raise HTTPException(422, "invalid manifest") from None
        code = secrets.token_urlsafe(16)
        state.manifests[code] = {"manifest": manifest, "org": org}
        target = redirect + "?" + urlencode({"code": code, "state": state_value})
        permissions = ", ".join(
            f"{k}: {v}" for k, v in sorted((manifest.get("default_permissions") or {}).items())
        )
        return HTMLResponse(
            '<!doctype html><meta charset="utf-8"><h1>GitHub simulado: criar GitHub App</h1>'
            f"<p><b>{html.escape(str(manifest.get('name', '')))}</b> em {html.escape(org or 'sua conta')}</p>"
            f"<p>Permissões: {html.escape(permissions)}</p>"
            f'<p><a id="create" href="{html.escape(target)}">Create GitHub App</a></p>'
        )

    @app.post("/settings/apps/new")
    async def new_app(request: Request, state: str = ""):
        return await manifest_page(request, state, None)

    @app.post("/organizations/{org}/settings/apps/new")
    async def new_org_app(org: str, request: Request, state: str = ""):
        return await manifest_page(request, state, org)

    @app.post(api + "/app-manifests/{code}/conversions", status_code=201)
    def manifest_conversion(code: str):
        found = state.manifests.pop(code, None)
        if found is None:
            raise HTTPException(404, "Not Found")
        manifest = found["manifest"]
        owner = (
            {"login": found["org"], "type": "Organization"}
            if found["org"]
            else {"login": ORG, "type": "User"}
        )
        return {
            "id": APP_ID,
            "slug": "kubbiai-demo",
            "name": manifest.get("name", "kubbiai-demo"),
            "owner": owner,
            "html_url": f"{state.base_url}/apps/kubbiai-demo",
            "pem": (directory / "github-app.pem").read_text(),
            "webhook_secret": state.webhook_secret.decode(),
            "client_id": "Iv1.kubbiaidemo",
            "client_secret": state.client_secret,
        }

    @app.get("/apps/{slug}/installations/new")
    def install_page(slug: str):
        return HTMLResponse(
            '<!doctype html><meta charset="utf-8"><h1>GitHub simulado</h1>'
            f"<p>O App {html.escape(slug)} já está instalado no org {ORG}.</p>"
            '<p><a href="http://127.0.0.1:8081/kubbi/app/integracoes">Voltar para a plataforma</a></p>'
        )

    # Repositories ---------------------------------------------------------------------------

    def repo_of(owner: str, name: str, request: Request) -> str:
        if owner != ORG or name not in REPOS:
            raise HTTPException(404, "Not Found")
        state.installation_scope(request, name)
        return name

    @app.get(api + "/repos/{owner}/{name}")
    def repository(owner: str, name: str, request: Request):
        return state.repo_json(repo_of(owner, name, request))

    @app.get(api + "/repos/{owner}/{name}/branches/{branch:path}")
    def branch(owner: str, name: str, branch: str, request: Request):
        name = repo_of(owner, name, request)
        if branch not in state.refs[name]:
            raise HTTPException(404, "Branch not found")
        required = REPOS[name]["protected"] if branch == "main" else None
        return {
            "name": branch,
            "commit": {"sha": state.refs[name][branch]},
            "protected": bool(required),
            "protection": {"enabled": bool(required), "required_status_checks": {"contexts": required or []}},
        }

    @app.get(api + "/repos/{owner}/{name}/git/ref/heads/{branch:path}")
    def ref(owner: str, name: str, branch: str, request: Request):
        name = repo_of(owner, name, request)
        if branch not in state.refs[name]:
            raise HTTPException(404, "Not Found")
        return {"ref": "refs/heads/" + branch, "object": {"sha": state.refs[name][branch], "type": "commit"}}

    @app.post(api + "/repos/{owner}/{name}/git/refs", status_code=201)
    async def create_ref(owner: str, name: str, request: Request):
        name = repo_of(owner, name, request)
        body = await request.json()
        branch = str(body.get("ref", "")).removeprefix("refs/heads/")
        if branch in state.refs[name]:
            raise HTTPException(422, "Reference already exists")
        if body["sha"] in state.commits:
            await state.deliver(*state.move_branch(name, branch, body["sha"]))
        else:
            state.refs[name][branch] = body["sha"]
        return {"ref": body["ref"], "object": {"sha": body["sha"]}}

    @app.patch(api + "/repos/{owner}/{name}/git/refs/heads/{branch:path}")
    async def update_ref(owner: str, name: str, branch: str, request: Request):
        name = repo_of(owner, name, request)
        body = await request.json()
        commit = state.commits.get(body.get("sha"))
        if branch not in state.refs[name] or commit is None:
            raise HTTPException(422, "Reference does not exist")
        if not body.get("force") and state.refs[name][branch] not in commit["parents"]:
            raise HTTPException(422, "Update is not a fast forward")
        await state.deliver(*state.move_branch(name, branch, body["sha"]))
        return {"ref": "refs/heads/" + branch, "object": {"sha": body["sha"]}}

    @app.delete(api + "/repos/{owner}/{name}/git/refs/heads/{branch:path}", status_code=204)
    def delete_ref(owner: str, name: str, branch: str, request: Request):
        name = repo_of(owner, name, request)
        if branch not in state.refs[name] or branch == "main":
            raise HTTPException(422, "Reference does not exist")
        del state.refs[name][branch]
        for key in [k for k in state.contents if k[0] == name and k[1] == branch]:
            del state.contents[key]

    @app.get(api + "/repos/{owner}/{name}/git/commits/{sha}")
    def get_commit(owner: str, name: str, sha: str, request: Request):
        name = repo_of(owner, name, request)
        if sha not in state.commits and state.branch_of(name, sha) not in state.refs[name]:
            raise HTTPException(404, "Not Found")
        return {"sha": sha, "tree": {"sha": state.commits[sha]["tree"] if sha in state.commits else sha}}

    @app.post(api + "/repos/{owner}/{name}/git/blobs", status_code=201)
    async def create_blob(owner: str, name: str, request: Request):
        repo_of(owner, name, request)
        body = await request.json()
        base64.b64decode(body["content"], validate=True)
        sha = state._sha("blob" + body["content"])
        state.blobs[sha] = body["content"]
        return {"sha": sha}

    @app.post(api + "/repos/{owner}/{name}/git/trees", status_code=201)
    async def create_tree(owner: str, name: str, request: Request):
        name = repo_of(owner, name, request)
        body = await request.json()
        base = body.get("base_tree")
        files = dict(state.trees[base]) if base in state.trees else state.files_at(name, base) if base else {}
        for entry in body["tree"]:
            if entry.get("sha") is None:
                files.pop(entry["path"], None)
            elif entry["sha"] not in state.blobs:
                raise HTTPException(422, "Blob not found")
            else:
                files[entry["path"]] = {"sha": entry["sha"], "content": state.blobs[entry["sha"]]}
        sha = state._sha("tree" + json.dumps(sorted((p, f["sha"]) for p, f in files.items())))
        state.trees[sha] = files
        return {"sha": sha}

    @app.post(api + "/repos/{owner}/{name}/git/commits", status_code=201)
    async def create_commit(owner: str, name: str, request: Request):
        repo_of(owner, name, request)
        body = await request.json()
        if body["tree"] not in state.trees:
            raise HTTPException(422, "Tree not found")
        sha = state._sha("commit" + body["tree"] + "".join(body.get("parents") or []) + body["message"])
        state.commits[sha] = {
            "tree": body["tree"],
            "parents": list(body.get("parents") or []),
            "message": body["message"],
        }
        return {"sha": sha}

    @app.get(api + "/repos/{owner}/{name}/git/trees/{sha}")
    def tree(owner: str, name: str, sha: str, request: Request, recursive: str = ""):
        name = repo_of(owner, name, request)
        branch = state.branch_of(name, sha)
        if branch not in state.refs[name]:
            raise HTTPException(404, "Not Found")
        entries = [
            {"path": path, "type": "blob", "sha": item["sha"], "size": len(base64.b64decode(item["content"]))}
            for (repo, ref, path), item in sorted(state.contents.items())
            if repo == name and ref == branch
        ]
        return {"sha": sha, "tree": entries, "truncated": False}

    @app.get(api + "/repos/{owner}/{name}/contents/{path:path}")
    def get_content(owner: str, name: str, path: str, request: Request, ref: str = "main"):
        name = repo_of(owner, name, request)
        found = state.contents.get((name, state.branch_of(name, ref), path))
        if found is None:
            raise HTTPException(404, "Not Found")
        return {"path": path, "sha": found["sha"], "content": found["content"], "encoding": "base64"}

    @app.put(api + "/repos/{owner}/{name}/contents/{path:path}", status_code=201)
    async def put_content(owner: str, name: str, path: str, request: Request):
        name = repo_of(owner, name, request)
        body = await request.json()
        branch = body.get("branch", "main")
        if branch not in state.refs[name]:
            raise HTTPException(404, "Branch not found")
        existing = state.contents.get((name, branch, path))
        if existing and body.get("sha") != existing["sha"]:
            raise HTTPException(409, "sha does not match")
        base64.b64decode(body["content"], validate=True)
        blob = state._sha(name + path + body["content"])
        state.contents[(name, branch, path)] = {"sha": blob, "content": body["content"]}
        state.refs[name][branch] = state._sha(state.refs[name][branch] + blob)
        return {"content": {"path": path, "sha": blob}, "commit": {"sha": state.refs[name][branch]}}

    @app.post(api + "/repos/{owner}/{name}/pulls", status_code=201)
    async def create_pull(owner: str, name: str, request: Request):
        name = repo_of(owner, name, request)
        body = await request.json()
        if body["head"] not in state.refs[name]:
            raise HTTPException(422, "head not found")
        if any(p["head"] == body["head"] and p["state"] == "open" for p in state.pulls[name].values()):
            raise HTTPException(422, "A pull request already exists")
        number = max(state.pulls[name], default=0) + 1
        pr = {
            "number": number,
            "title": body["title"],
            "body": body.get("body") or "",
            "state": "open",
            "draft": bool(body.get("draft")),
            "merged": False,
            "head": body["head"],
            "base": body.get("base", "main"),
        }
        state.pulls[name][number] = pr
        payload = state.envelope(name, {"action": "opened", "pull_request": state.pr_json(name, pr)})
        await state.deliver("pull_request", payload)
        return state.pr_json(name, pr)

    @app.patch(api + "/repos/{owner}/{name}/pulls/{number}")
    async def update_pull(owner: str, name: str, number: int, request: Request):
        name = repo_of(owner, name, request)
        if number not in state.pulls[name]:
            raise HTTPException(404, "Not Found")
        body = await request.json()
        state.pulls[name][number].update({k: body[k] for k in ("title", "body") if k in body})
        return state.pr_json(name, state.pulls[name][number])

    @app.get(api + "/repos/{owner}/{name}/pulls")
    def list_pulls(owner: str, name: str, request: Request, head: str = "", state_filter: str = "open"):
        name = repo_of(owner, name, request)
        branch = head.split(":", 1)[-1]
        return [
            state.pr_json(name, p) for p in state.pulls[name].values() if not branch or p["head"] == branch
        ]

    @app.get(api + "/repos/{owner}/{name}/commits/{sha}/check-runs")
    def check_runs(owner: str, name: str, sha: str, request: Request):
        name = repo_of(owner, name, request)
        runs = state.check_runs.get((name, sha), [])
        return {"total_count": len(runs), "check_runs": runs}

    @app.get(api + "/repos/{owner}/{name}/commits/{sha}/status")
    def combined_status(owner: str, name: str, sha: str, request: Request):
        name = repo_of(owner, name, request)
        statuses = state.statuses.get((name, sha), [])
        return {"state": "success" if statuses else "pending", "statuses": statuses}

    # Demo page: signed events at the gateway --------------------------------------------------

    @app.get("/_demo")
    def demo_page(message: str = ""):
        rows = []
        for name, pulls in state.pulls.items():
            for pr in pulls.values():
                sha = state.refs[name].get(pr["head"], "")
                actions = [
                    ("check:tests:success", "tests ✓"),
                    ("check:sast:success", "sast ✓"),
                    ("check:sast:failure", "sast ✗"),
                    ("review:approved", "review approved"),
                    ("review:changes_requested", "request changes"),
                    ("deploy:success", "deploy-dev ✓"),
                    ("verify", "verify-dev ✓"),
                    ("merge", "merge"),
                ]
                buttons = "".join(
                    f'<button name="action" value="{a}">{html.escape(label)}</button>' for a, label in actions
                )
                rows.append(
                    f"<tr><td>{html.escape(name)}#{pr['number']}</td><td>{html.escape(pr['title'])}</td>"
                    f"<td>{html.escape(pr['state'])}{' (merged)' if pr['merged'] else ''}</td>"
                    f"<td><code>{sha[:7]}</code></td>"
                    '<td><form method="post" action="/_demo/event">'
                    f'<input type="hidden" name="repo" value="{name}">'
                    f'<input type="hidden" name="number" value="{pr["number"]}">{buttons}</form></td></tr>'
                )
        table = "".join(rows) or '<tr><td colspan="5">No PRs yet: approve a spec in the platform.</td></tr>'
        notice = f"<p><strong>{html.escape(message)}</strong></p>" if message else ""
        return HTMLResponse(
            '<!doctype html><meta charset="utf-8"><title>Simulated GitHub — events</title>'
            f"<h1>Simulated GitHub ({ORG})</h1>{notice}"
            f"<p>Signed webhook events are delivered to {html.escape(state.webhook_url or '-')}"
            "</p><table border=1 cellpadding=4><tr><th>PR</th><th>Title</th><th>State</th><th>Head</th>"
            f"<th>Event</th></tr>{table}</table>"
        )

    @app.post("/_demo/event")
    async def demo_event(request: Request):
        data = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        name, number, action = data.get("repo", ""), int(data.get("number", "0") or 0), data.get("action", "")
        if name not in REPOS or number not in state.pulls[name]:
            raise HTTPException(404, "Not Found")
        sha = state.refs[name][state.pulls[name][number]["head"]]
        kind, _, rest = action.partition(":")
        if kind == "check":
            check, _, conclusion = rest.partition(":")
            event = state.check_run(name, sha, check, conclusion)
        elif kind == "review":
            event = state.review(name, number, rest)
        elif kind == "deploy":
            event = state.workflow_run(name, number, conclusion=rest)
        elif kind == "verify":
            event = state.verify(name, number)
        elif kind == "merge":
            event = state.merge(name, number)
        else:
            raise HTTPException(422, "unknown action")
        await state.deliver(*event)
        return RedirectResponse(
            "/_demo?" + urlencode({"message": f"{action} enviado para {name}#{number}"}), 303
        )

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response: Response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    return app
