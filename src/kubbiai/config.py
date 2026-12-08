import ssl
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from kubbiai.models import Edge


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KUBBI_", extra="ignore")

    mode: Literal["demo", "production"] = "production"
    policy_file: Path = Path("config/policy.json")
    database_url: str = "sqlite:///.local/kubbiai.db"
    issuer: str = "https://id.example.invalid/"
    audience: str = "kubbiai"
    subject_claim: Literal["sub", "oid"] = "sub"
    auth_provider: Literal["oidc"] = "oidc"
    jwks_file: Path | None = None
    jwks_url: str | None = None
    api_url: str = "https://kubbiai.example.invalid"
    token_file: Path = Path("/run/secrets/kubbiai/token")
    connection_file: Path = Path("/run/secrets/kubbiai/connections.json")
    integration_file: Path = Path("/run/secrets/kubbiai/integrations.json")
    edge: Edge = "ZONE01"
    tool_backend: Literal["direct"] = "direct"
    external_concurrency: int = Field(default=100, ge=1, le=200)
    external_per_route: int = Field(default=20, ge=1, le=100)
    external_poll_seconds: float = Field(default=2, ge=0.05, le=30)
    job_wait_seconds: float = Field(default=20, ge=0.1, le=30)
    poll_seconds: float = Field(default=3, ge=0.1, le=60)
    lease_seconds: int = Field(default=90, ge=15, le=600)
    job_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    max_attempts: int = Field(default=3, ge=1, le=10)
    execution_timeout_seconds: int = Field(default=60, ge=5, le=300)
    falcon_proxy: str | None = None
    ca_bundle: Path | None = None
    client_cert_file: Path | None = None
    client_key_file: Path | None = None
    agent_runtime: Literal["disabled", "demo", "codex"] = "disabled"
    agent_model: str | None = None
    codex_binary: str = "codex"
    codex_api_key_file: Path = Path("/run/kubbiai-model/api-key")
    codex_base_url: str = "https://api.openai.com/v1"
    stream_poll_seconds: float = Field(default=0.25, ge=0.01, le=5)
    stream_heartbeat_seconds: float = Field(default=15, ge=0.05, le=30)
    stream_connection_seconds: float = Field(default=300, ge=0.1, le=1800)
    investigation_seconds: int = Field(default=900, ge=60, le=3600)
    agent_lease_seconds: int = Field(default=90, ge=15, le=600)
    agent_max_queries: int = Field(default=12, ge=1, le=30)
    stream_max_events: int = Field(default=5000, ge=100, le=20000)
    stream_max_bytes: int = Field(default=2_000_000, ge=10000, le=5_000_000)

    @model_validator(mode="after")
    def validate_urls(self):
        for value in (self.api_url, self.jwks_url, self.codex_base_url):
            if value is None:
                continue
            parsed = urlparse(value)
            if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
                raise ValueError("service URLs must not contain credentials, query or fragment")
            # In-cluster Service of the API: traffic stays inside the namespace behind NetworkPolicy.
            internal = value == self.api_url and parsed.hostname.endswith((".svc", ".svc.cluster.local"))
            if parsed.scheme != "https" and not (
                parsed.scheme == "http" and (self.mode == "demo" or internal)
            ):
                raise ValueError("HTTPS is required outside demo mode")
        if self.jwks_file and self.jwks_url:
            raise ValueError("configure either JWKS file or URL")
        if bool(self.client_cert_file) != bool(self.client_key_file):
            raise ValueError("mTLS requires both client_cert_file and client_key_file")
        if self.mode == "production" and self.agent_runtime == "demo":
            raise ValueError("demo model events are only allowed in demo mode")
        if self.agent_runtime == "codex" and not self.agent_model:
            raise ValueError("configure an approved agent_model explicitly")
        return self

    def tls_context(self, *, mtls: bool = False) -> ssl.SSLContext:
        context = ssl.create_default_context()
        if self.ca_bundle:
            context.load_verify_locations(cafile=str(self.ca_bundle))
        if mtls and self.client_cert_file and self.client_key_file:
            context.load_cert_chain(str(self.client_cert_file), str(self.client_key_file))
        return context
