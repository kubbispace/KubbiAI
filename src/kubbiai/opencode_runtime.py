"""Run a pinned, dedicated OpenCode instance with only the Harness MCP enabled."""

import json
import logging
import os
import signal

# Fixed argv, no shell; operator-selected executable only.
import subprocess  # nosec B404
import time
from pathlib import Path

import httpx
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from kubbiai.gateway_config import service_url
from kubbiai.opencode_setup import OPENCODE_VERSION, runtime_config

log = logging.getLogger("kubbiai.opencode")


class RuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KUBBI_OPENCODE_", extra="ignore")
    enabled: bool = False
    binary: str = "opencode"
    mode: str = "production"
    workspace_id: str
    asset_id: str
    state_dir: Path = Path("/var/lib/harness-opencode")
    workspace_dir: Path = Path("/workspace")
    password_file: Path = Path("/run/opencode/server-password")
    mcp_key_file: Path = Path("/run/opencode/mcp-key")
    model_key_file: Path = Path("/run/opencode/model-key")
    mcp_url: str
    model_url: str
    model: str
    ca_bundle: Path | None = None
    # Private pod listener, authenticated and network-isolated.
    host: str = "0.0.0.0"  # nosec B104
    port: int = Field(default=4096, ge=1, le=65535)

    @model_validator(mode="after")
    def configured(self):
        if self.mode not in ("demo", "production"):
            raise ValueError("invalid_runtime_mode")
        service_url(self.model_url, self.mode == "demo")
        service_url(self.mcp_url, internal=True)
        if "/" not in self.model or not self.workspace_dir.is_absolute() or not self.state_dir.is_absolute():
            raise ValueError("invalid_runtime_configuration")
        return self


def serve_runtime(settings: RuntimeSettings):
    if not settings.enabled:
        raise ValueError("opencode_not_enabled")
    password = settings.password_file.read_text().strip()
    mcp_key = settings.mcp_key_file.read_text().strip()
    model_key = settings.model_key_file.read_text().strip()
    if min(len(password), len(mcp_key)) < 32 or not model_key:
        raise ValueError("runtime_credentials_invalid")
    root = settings.state_dir
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    settings.workspace_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    config_dir = root / "config"
    config_dir.mkdir(exist_ok=True, mode=0o700)
    profile = config_dir / "opencode.json"
    profile.touch(mode=0o600)
    profile.chmod(0o600)
    profile.write_text(
        json.dumps(
            runtime_config(
                model=settings.model,
                base_url=settings.model_url,
                api_key=model_key,
                mcp_url=settings.mcp_url,
                mcp_key=mcp_key,
                asset_id=settings.asset_id,
            )
        )
    )
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "OPENCODE_CONFIG_DIR": str(config_dir),
        "OPENCODE_TEST_HOME": str(root),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_STATE_HOME": str(root / "state"),
        "OPENCODE_DB": str(root / "opencode.db"),
        "OPENCODE_PASSWORD": password,
        "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "OPENCODE_FILEWATCHER_DISABLE": "1",
        "OPENCODE_DISABLE_FFF": "1",
    }
    if settings.ca_bundle:
        env["NODE_EXTRA_CA_CERTS"] = str(settings.ca_bundle)
        env["SSL_CERT_FILE"] = str(settings.ca_bundle)
    # Even --version initializes OpenCode logging; use the writable isolated state
    # for every invocation so the container's home can remain read-only.
    # Operator path, constant args; no user/model input.
    version = subprocess.check_output(  # nosec B603
        [settings.binary, "--version"], env=env, timeout=10, text=True, stderr=subprocess.DEVNULL
    ).strip()
    if version != "opencode v" + OPENCODE_VERSION:
        raise ValueError("opencode_version_mismatch")
    ready = root / "ready"
    ready.unlink(missing_ok=True)
    # Operator configuration, argv array, shell disabled.
    child = subprocess.Popen(  # nosec B603
        [settings.binary, "serve", "--hostname", settings.host, "--port", str(settings.port)],
        cwd=settings.workspace_dir,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    stopping = False

    def stop(_sig, _frame):
        nonlocal stopping
        stopping = True
        child.terminate()

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{settings.port}",
            auth=("opencode", password),
            trust_env=False,
            timeout=3,
        ) as probe:
            for _ in range(120):
                if child.poll() is not None:
                    raise RuntimeError("opencode_start_failed")
                try:
                    location = probe.get("/api/location", params={"directory": str(settings.workspace_dir)})
                    mcp = probe.get("/api/mcp", params={"directory": str(settings.workspace_dir)})
                    if location.status_code == 200 and any(
                        item.get("status", {}).get("status") == "connected"
                        for item in mcp.json().get("data", [])
                    ):
                        # OpenCode (2.0.25 through 2.4.5) registers MCP changes through a 100 ms debounce.
                        time.sleep(0.3)
                        ready.touch(mode=0o600)
                        log.info("runtime_ready workspace=%s", settings.workspace_id)
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(0.25)
            else:
                raise RuntimeError("opencode_readiness_timeout")
        if child.wait() not in (0, -signal.SIGTERM) and not stopping:
            raise RuntimeError("opencode_stopped")
    finally:
        ready.unlink(missing_ok=True)
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
