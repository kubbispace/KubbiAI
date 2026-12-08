import threading
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, PrivateAttr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from kubbiai.models import Model, Name


def service_url(value: str, demo=False, *, internal=False):
    url = urlsplit(value)
    if not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("invalid_service_url")
    if url.scheme != "https" and not ((demo or internal) and url.scheme == "http"):
        raise ValueError("https_required")
    return value.rstrip("/")


class Workspace(Model):
    id: Name
    subject: str = Field(min_length=1, max_length=256)
    asset_id: Name
    public_url: str
    upstream_url: str
    password_file: Path
    mcp_key_file: Path
    directory: str = "/workspace"
    model: str = Field(min_length=1, max_length=256)
    enabled: bool = True
    engine: Literal["opencode", "pi"] = "opencode"
    isolation_group: Name | None = None
    # Python sandbox of the isolation group: no network, receives only this session's job results.
    sandbox_url: str | None = None
    sandbox_key_file: Path | None = None


class GatewaySettings(BaseSettings):
    _workspace_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _workspace_signature: tuple | None = PrivateAttr(default=None)
    _workspace_checked: float = PrivateAttr(default=0)
    _workspace_cache: list[Workspace] = PrivateAttr(default_factory=list)
    model_config = SettingsConfigDict(env_prefix="KUBBI_GATEWAY_", extra="ignore")
    public_url: str = "https://ai.example.invalid"
    workspaces_file: Path = Path("/etc/kubbiai/workspaces.json")
    database_url: str = "sqlite:///.local/gateway.db"
    encryption_key_file: Path = Path("/run/kubbiai-gateway/encryption-key")
    oidc_client_id: str = ""
    oidc_client_secret_file: Path | None = None
    authorization_url: str = ""
    token_url: str = ""
    scopes: str = "openid profile email"
    mode: str = "production"
    model_enabled: bool = False
    session_seconds: int = Field(default=3600, ge=60, le=28800)
    flow_seconds: int = Field(default=300, ge=30, le=600)
    upstream_timeout: int = Field(default=120, ge=10, le=300)
    opencode_version: str = "2.4.5"
    max_sessions_per_subject: int = Field(default=20, ge=2, le=100)
    # KubbiAI Platform: the model is off until an approved endpoint is configured.
    platform_model_url: str = ""
    platform_model: str = ""
    platform_model_key_file: Path | None = None
    # Where runtimes reach the model gateway (ADR 0006); empty = the public URL.
    platform_model_proxy_url: str = ""
    # Keyless model credentials (docs/model-credentials.md): projected service account tokens with
    # each vendor's audience, exchanged for short-lived vendor tokens. Unset = that vendor is off.
    platform_anthropic_identity_token_file: Path | None = None
    platform_openai_identity_token_file: Path | None = None
    # Task workspaces (docs/task-workspaces.md): where workspace pods reach the egress proxy and the
    # default workspace image (empty = the runner's own default). Workspace pods have no DNS: set the
    # proxy Service's ClusterIP (`kubectl -n kubbiai get svc kubbiai-egress`), e.g. "10.96.12.34:3128".
    platform_workspace_proxy: str = "kubbiai-egress.kubbiai.svc:3128"
    platform_workspace_image: str = ""
    # Subjects (ext.user_id) with the platform admin role: products, teams and any team's members.
    platform_admins: list[str] = Field(default_factory=list, max_length=50)
    platform_ai_concurrency: int = Field(default=2, ge=1, le=16)
    # Demo only: seconds between the synthetic model's words, so its replies stream (ADR 0008).
    platform_demo_stream_pace: float = Field(default=0.03, ge=0, le=1)
    # GitHub App of the organization: off until the App id, key and webhook secret are configured.
    platform_github_app_id: int | None = None
    platform_github_app_slug: str = ""
    platform_github_private_key_file: Path | None = None
    platform_github_webhook_secret_file: Path | None = None
    platform_github_client_id: str = ""
    platform_github_client_secret_file: Path | None = None
    platform_github_api_url: str = "https://api.github.com"
    # ADR 0011: each edge's executor has its own token, made by the admin on the edges screen and kept
    # only as a hash. Demo only: where the demo writes its edges' tokens for its executor.
    platform_demo_executor_tokens: Path | None = None
    # ADR 0016: the demo's code runner pool token (the demo stack starts `kubbi ai runner` with it).
    platform_demo_code_runner_token: Path | None = None
    platform_github_web_url: str = "https://github.com"
    # Knowledge: organization curators, original files and the embedding model (off by default:
    # without it the index uses deterministic feature hashing).
    platform_curators: list[str] = Field(default_factory=list, max_length=50)
    platform_object_dir: Path = Path(".local/platform-objects")
    platform_embedding_url: str = ""
    platform_embedding_model: str = ""
    platform_embedding_key_file: Path | None = None
    # Longest block (in words) sent to the embedding model; longer ones are clipped with a warning.
    platform_embedding_max_words: int = Field(default=5000, ge=100, le=100_000)
    # Docling Serve (layout, tables and OCR for PDFs); off by default: pypdf, text only, with a warning.
    platform_docling_url: str = ""
    # Model-written context per block and version summary (contextual retrieval) through the
    # platform model; off by default (heuristic: section path + its first sentence).
    platform_knowledge_contextualize: bool = False
    # Least cosine similarity for a block found only by its vector: below it a question finds nothing
    # rather than unrelated documents (0 turns it off).
    platform_knowledge_vector_floor: float = Field(default=0.2, ge=0.0, lt=1.0)
    # docs/memory.md: after an item's turn (and every few messages of a Chat) one model call proposes
    # memories for review; off, memories are only what people write.
    platform_memory_learn: bool = True
    # ADR 0012: evidence snapshots of dashboards (frozen, encrypted data for 90 days). The admin's
    # one switch: off, nobody can save new ones (those kept still expire on their own).
    platform_dashboard_snapshots: bool = True
    # Google Workspace (Meet recordings & transcripts via least-privilege `drive.meet.readonly`).
    platform_google_client_id: str = ""
    platform_google_client_secret_file: Path | None = None
    platform_google_oauth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    platform_google_token_url: str = "https://oauth2.googleapis.com/token"
    platform_google_api_url: str = "https://www.googleapis.com"
    platform_google_meet_api_url: str = "https://meet.googleapis.com"
    platform_meeting_concurrency: int = Field(default=2, ge=1, le=8)

    @model_validator(mode="after")
    def urls(self):
        if self.mode not in ("demo", "production"):
            raise ValueError("invalid_mode")
        for value in (self.public_url, self.authorization_url, self.token_url):
            service_url(value, self.mode == "demo")
        if urlsplit(self.public_url).path not in ("", "/") or not self.oidc_client_id:
            raise ValueError("public_origin_and_client_required")
        self.platform_github_api_url = service_url(self.platform_github_api_url, self.mode == "demo")
        self.platform_github_web_url = service_url(self.platform_github_web_url, self.mode == "demo")
        if self.platform_github_app_id and not (
            self.platform_github_private_key_file and self.platform_github_webhook_secret_file
        ):
            raise ValueError("github_app_requires_key_and_webhook_secret")
        if self.platform_embedding_url:
            self.platform_embedding_url = service_url(self.platform_embedding_url, self.mode == "demo")
            if not self.platform_embedding_model:
                raise ValueError("platform_embedding_model_required")
        if self.platform_model_url:
            self.platform_model_url = service_url(self.platform_model_url, self.mode == "demo")
            if not self.platform_model:
                raise ValueError("platform_model_required")
        if self.platform_model_proxy_url:
            self.platform_model_proxy_url = service_url(self.platform_model_proxy_url, self.mode == "demo")
        if self.platform_docling_url:
            self.platform_docling_url = service_url(self.platform_docling_url, self.mode == "demo")
        if self.platform_knowledge_contextualize and not self.platform_model_url:
            raise ValueError("platform_knowledge_contextualize_requires_platform_model")
        for g_url in (
            self.platform_google_oauth_url,
            self.platform_google_token_url,
            self.platform_google_api_url,
            self.platform_google_meet_api_url,
        ):
            service_url(g_url, self.mode == "demo")
        return self

    def workspaces(self) -> list[Workspace]:
        with self._workspace_lock:
            return self._load_workspaces()

    def _load_workspaces(self) -> list[Workspace]:
        import json

        stat = self.workspaces_file.stat()
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if signature == self._workspace_signature and time.monotonic() - self._workspace_checked < 1:
            return self._workspace_cache

        items = self._workspace_cache
        if signature != self._workspace_signature:
            items = [Workspace.model_validate(v) for v in json.loads(self.workspaces_file.read_text())]
        if len({w.id for w in items}) != len(items):
            raise ValueError("duplicate_workspace")
        origins: dict[str, list[Workspace]] = {}
        runtimes, passwords, mcp_keys = {}, set(), set()
        for w in items:
            service_url(w.public_url, self.mode == "demo")
            service_url(w.upstream_url, internal=True)
            if urlsplit(w.public_url).path not in ("", "/"):
                raise ValueError("workspace_needs_dedicated_origin")
            origins.setdefault(w.public_url.rstrip("/"), []).append(w)
            if not w.directory.startswith("/"):
                raise ValueError("absolute_workspace_required")
            if w.sandbox_url is not None:
                service_url(w.sandbox_url, internal=True)
                if w.sandbox_key_file is None or len(w.sandbox_key_file.read_text().strip()) < 32:
                    raise ValueError("sandbox_requires_key")
            if w.enabled:
                password, mcp_key = w.password_file.read_text().strip(), w.mcp_key_file.read_text().strip()
                if (
                    len(password) < 32
                    or len(mcp_key) < 32
                    or (
                        w.upstream_url in runtimes
                        and (
                            w.engine != "pi"
                            or not w.isolation_group
                            or runtimes[w.upstream_url] != ("pi", w.isolation_group)
                        )
                    )
                    or password in passwords
                    or mcp_key in mcp_keys
                ):
                    raise ValueError("workspaces_require_distinct_runtimes_and_credentials")
                runtimes[w.upstream_url] = (w.engine, w.isolation_group)
                passwords.add(password)
                mcp_keys.add(mcp_key)
        for origin, members in origins.items():
            if len(members) > 1 and (
                origin != self.public_url.rstrip("/")
                or any(w.engine != "pi" for w in members)
                or len({w.subject for w in members}) != len(members)
            ):
                raise ValueError("shared_origin_requires_pi_and_distinct_owners")
        self._workspace_signature = signature
        self._workspace_checked = time.monotonic()
        self._workspace_cache = items
        return items
