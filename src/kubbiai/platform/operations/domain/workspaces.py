"""Task workspaces (docs/task-workspaces.md §3, §8), pure rules: one workspace per agent turn.

A workspace is requested by the platform, claimed by a cluster runner (which creates the pod: clone,
prepare, then the workspace server), used through tool calls the runner relays, and closed at the
end of the turn. The branch is the durable state; the workspace is always disposable.

States: requested → preparing → ready → closing → closed, or failed from any live state.
Kinds: `plan` (clone only; read, glob and grep) and `code` (toolchain and dependencies prepared;
every tool, including commands and the changes since HEAD).
"""

from __future__ import annotations

from kubbiai.platform.shared.domain.errors import Invalid

KINDS = ("plan", "code")
STATES = ("requested", "preparing", "ready", "closing", "closed", "failed")
LIVE = ("requested", "preparing", "ready", "closing")
TOOLS = {
    "plan": ("read", "glob", "grep"),
    "code": ("exec", "read", "write", "edit", "glob", "grep", "changes"),
}
# Defaults (docs/task-workspaces.md §8): a turn's hard deadline and its idle limit.
DEADLINE_SECONDS = 60 * 60
IDLE_SECONDS = 30 * 60
# A requested workspace no runner took in this long fails ("no capacity now").
QUEUE_SECONDS = 10 * 60
# A closing workspace whose runner never confirmed is ended (the runner's orphan sweep deletes it).
CLOSING_SECONDS = 15 * 60
CALL_SECONDS = 15 * 60
# A cluster runner that claimed workspaces this recently serves them (its claims long-poll for 20 s).
SERVING_SECONDS = 90
# How long a turn waits for its workspace: a plan workspace only clones; a code one also installs.
READY_SECONDS = {"plan": 5 * 60, "code": 20 * 60}
RESULT_BYTES = 12_000_000
ARG_BYTES = 4_000_000
TRANSITIONS = {
    "requested": ("preparing", "failed", "closing"),
    "preparing": ("ready", "failed", "closing"),
    "ready": ("closing", "failed"),
    "closing": ("closed", "failed"),
}


def check_transition(current: str, target: str) -> None:
    if target not in TRANSITIONS.get(current, ()):
        raise Invalid(f"invalid_transition:{current}->{target}")


def phase(state: str) -> str:
    """What the egress proxy applies: the prepare phase until the workspace is ready."""
    return "agent" if state == "ready" else "prepare"


def check_call(kind: str, tool: str, args) -> None:
    if tool not in TOOLS.get(kind, ()):
        raise Invalid("tool_not_allowed")
    if not isinstance(args, dict):
        raise Invalid("invalid_arguments")
    for key, value in args.items():
        if not isinstance(key, str) or len(key) > 40:
            raise Invalid("invalid_arguments")
        if isinstance(value, str) and len(value) > ARG_BYTES:
            raise Invalid("argument_too_large")


def deadline(now: float, seconds: int | None) -> float:
    seconds = DEADLINE_SECONDS if seconds is None else seconds
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 15 * 60 <= seconds <= 4 * 3600:
        raise Invalid("invalid_deadline")
    return now + seconds


def due_to_close(workspace: dict, now: float) -> str | None:
    """Why a live workspace must close now (None = keep it)."""
    state = workspace["state"]
    if state == "requested" and now - workspace["created_at"] > QUEUE_SECONDS:
        return "no_capacity"
    if state in ("preparing", "ready") and now > workspace["deadline_at"]:
        return "deadline"
    if state == "ready" and now - (workspace["last_activity_at"] or workspace["created_at"]) > IDLE_SECONDS:
        return "idle"
    return None


# Java ignores SSL_CERT_FILE: a truststore with the egress CA, used through JAVA_TOOL_OPTIONS (the
# runner sets it in the workspace container too when `java_truststore` is on).
JAVA_TRUSTSTORE = "/home/kubbi/.kubbi/cacerts"
JAVA_OPTIONS = f"-Djavax.net.ssl.trustStore={JAVA_TRUSTSTORE} -Djavax.net.ssl.trustStorePassword=changeit"


def java_truststore(env: dict) -> bool:
    return "java" in (env.get("tools") or {})


def prepare_script(env: dict, *, kind: str) -> str:
    """The shell the prepare step runs in the pod: the CA bundle for the egress proxy, the toolchain
    through mise, the dependency installs and the repository's own setup. Nothing secret is in it."""
    lines = [
        "set -euo pipefail",
        'cat /etc/ssl/certs/ca-certificates.crt /run/egress-ca/ca.crt > "$HOME/ca-bundle.crt"',
        'mkdir -p "$HOME/.config/mise"',
    ]
    if kind == "plan":
        return "\n".join([*lines, "echo 'plan workspace: nothing to install'"]) + "\n"
    tools = env.get("tools") or {}
    if tools:
        toml = "\n".join(f'{name} = "{spec["version"]}"' for name, spec in sorted(tools.items()))
        lines += [
            "cat > \"$HOME/.config/mise/config.toml\" <<'MISE'",
            "[tools]",
            toml,
            "MISE",
            "mise install --yes",
        ]
    lines.append('export PATH="$HOME/.local/share/mise/shims:$PATH"')
    if java_truststore(env):
        lines += [
            "# Java trusts the egress proxy through its own truststore",
            'mkdir -p "$HOME/.kubbi"',
            'cp "$(mise where java)/lib/security/cacerts" ' + JAVA_TRUSTSTORE,
            "chmod u+w " + JAVA_TRUSTSTORE,
            "keytool -importcert -noprompt -alias kubbi-egress -file /run/egress-ca/ca.crt "
            f"-keystore {JAVA_TRUSTSTORE} -storepass changeit",
            f'export JAVA_TOOL_OPTIONS="{JAVA_OPTIONS}"',
        ]
    for install in env.get("installs") or []:
        directory = install.get("dir") or "."
        lines.append(f"(cd /workspace/{_quote_dir(directory)} && {install['run']})")
    for key in ("setup", "refresh"):
        if env.get(key):
            lines += [f"# {key} (from the repository)", f"(cd /workspace && {env[key]})"]
    return "\n".join(lines) + "\n"


def _quote_dir(directory: str) -> str:
    if directory in (".", ""):
        return "."
    if not all(c.isalnum() or c in "/._-" for c in directory) or ".." in directory.split("/"):
        raise Invalid("invalid_install_dir")
    return directory
