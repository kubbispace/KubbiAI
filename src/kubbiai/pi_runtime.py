"""Validate a tenant's Pi service configuration, lock state, then replace Python with Node."""

import fcntl
import os
import shutil
from pathlib import Path

from pydantic import ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from kubbiai.gateway_config import service_url
from kubbiai.models import Model, Name


class PiWorkspace(Model):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)
    id: Name
    asset_id: Name
    password_file: Path
    mcp_key_file: Path
    mcp_url: str


class PiConfiguration(Model):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)
    host: str = "127.0.0.1"
    port: int = Field(default=4098, ge=1, le=65535)
    state_dir: Path
    model_url: str
    model: str
    model_key_file: Path
    max_active: int = Field(default=100, ge=1, le=100)
    max_per_workspace: int = Field(default=10, ge=1, le=100)
    workspaces: list[PiWorkspace] = Field(min_length=1, max_length=1000)
    # Context of the approved model (agent-service/src/context.ts checks the combination);
    # unset values are derived from the window.
    context_window: int | None = Field(default=None, ge=8192, le=10_000_000)
    max_output_tokens: int | None = Field(default=None, ge=256, le=1_000_000)
    compact_at_tokens: int | None = Field(default=None, ge=1024, le=10_000_000)
    compact_to_tokens: int | None = Field(default=None, ge=256, le=10_000_000)

    @model_validator(mode="after")
    def valid(self):
        provider, separator, model = self.model.partition("/")
        if len({w.id for w in self.workspaces}) != len(self.workspaces) or not (
            provider and separator and model
        ):
            raise ValueError("invalid_pi_workspaces_or_model")
        if not self.state_dir.is_absolute():
            raise ValueError("absolute_state_required")
        return self


def serve_pi():
    if os.environ.get("KUBBI_PI_ENABLED", "false").lower() != "true":
        raise ValueError("pi_not_enabled")
    config = PiConfiguration.model_validate_json(Path(os.environ["KUBBI_PI_CONFIG"]).read_text())
    demo = os.environ.get("KUBBI_MODE") == "demo"
    service_url(config.model_url, demo)
    passwords, mcp_keys = set(), set()
    for workspace in config.workspaces:
        service_url(workspace.mcp_url, internal=True)
        password, key = (
            workspace.password_file.read_text().strip(),
            workspace.mcp_key_file.read_text().strip(),
        )
        if min(len(password), len(key)) < 32 or password in passwords or key in mcp_keys:
            raise ValueError("pi_workspaces_require_unique_credentials")
        passwords.add(password)
        mcp_keys.add(key)
    if not config.model_key_file.read_text().strip():
        raise ValueError("model_key_required")
    config.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = os.open(config.state_dir / "owner.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.set_inheritable(lock, True)
    resolved = config.state_dir / "runtime.json"
    resolved.touch(mode=0o600)
    resolved.chmod(0o600)
    resolved.write_text(config.model_dump_json(by_alias=True))
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "KUBBI_PI_CONFIG": str(resolved),
        "KUBBI_PI_LOCK_FD": str(lock),
    }
    if os.environ.get("KUBBI_PI_CA_FILE"):
        env["NODE_EXTRA_CA_CERTS"] = os.environ["KUBBI_PI_CA_FILE"]
    entry = Path(os.environ.get("KUBBI_PI_ENTRY", "agent-service/dist/server.js")).resolve()
    node = shutil.which("node")
    if node is None:
        raise ValueError("node_not_found")
    # Fixed entrypoint, filtered env, no shell.
    os.execve(node, [node, str(entry)], env)  # nosec B606
