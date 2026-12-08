"""Task workspaces' network allowlist (docs/task-workspaces.md §6.1), pure rules.

Layers merge downwards (organization → team → repository); a deny at any level wins and nothing set
above can be removed below. A rule names a host (with an explicit choice about subdomains), an
optional URL prefix, methods (read-only by default), a phase (prepare, agent or both), a scope and an
optional expiry. The prepare phase may reach the package registries preset; the agent phase has no
network unless a rule says so.
"""

from __future__ import annotations

import ipaddress
import re

from kubbiai.platform.shared.domain.errors import Invalid

SCOPES = ("organization", "team", "repository")
PHASES = ("prepare", "agent", "both")
METHODS = ("read", "all")
READ_METHODS = ("GET", "HEAD", "OPTIONS")
HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
PATH = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@/%-]{0,300}$")
REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}$")
REASON_CHARS = 300
MAX_DAYS = 365
DURATIONS = ("run", "days", "permanent")

# The package registries preset (versioned with KubbiAI): what installing toolchains and dependencies
# needs for the common ecosystems, read-only.
PRESET_VERSION = "2026.12"
REGISTRIES = (
    ("registry.npmjs.org", False, None),
    ("registry.yarnpkg.com", False, None),
    ("repo.yarnpkg.com", False, None),
    ("nodejs.org", False, "/dist/"),
    ("pypi.org", False, None),
    ("files.pythonhosted.org", False, None),
    ("proxy.golang.org", False, None),
    ("sum.golang.org", False, None),
    ("storage.googleapis.com", False, "/proxy-golang-org-prod/"),
    ("dl.google.com", False, "/go/"),
    ("go.dev", False, "/dl/"),
    ("repo.maven.apache.org", False, None),
    ("repo1.maven.org", False, None),
    ("plugins.gradle.org", False, None),
    ("services.gradle.org", False, None),
    ("downloads.gradle.org", False, None),
    ("crates.io", False, None),
    ("index.crates.io", False, None),
    ("static.crates.io", False, None),
    ("static.rust-lang.org", False, None),
    ("rubygems.org", False, None),
    ("index.rubygems.org", False, None),
    ("api.nuget.org", False, None),
    ("dotnetcli.azureedge.net", False, None),
    ("builds.dotnet.microsoft.com", False, None),
    ("github.com", False, None),
    ("objects.githubusercontent.com", False, None),
    ("release-assets.githubusercontent.com", False, None),
    ("mise-versions.jdx.dev", False, None),
    ("mise.jdx.dev", False, None),
    ("astral.sh", False, None),
)
# Never reachable without an admin: paste, file sharing, request capture and tunnel services.
BUILT_IN_DENY = (
    "pastebin.com",
    "paste.ee",
    "hastebin.com",
    "ghostbin.com",
    "transfer.sh",
    "file.io",
    "0x0.st",
    "anonfiles.com",
    "webhook.site",
    "requestbin.net",
    "pipedream.net",
    "requestcatcher.com",
    "ngrok.io",
    "ngrok-free.app",
    "ngrok.app",
    "trycloudflare.com",
    "serveo.net",
    "localtunnel.me",
    "loca.lt",
    "interact.sh",
    "oast.fun",
    "burpcollaborator.net",
)
# Suffixes where anyone can create a subdomain or bucket: no team wildcard on them.
SHARED_SUFFIXES = (
    "amazonaws.com",
    "blob.core.windows.net",
    "r2.cloudflarestorage.com",
    "workers.dev",
    "pages.dev",
    "herokuapp.com",
    "vercel.app",
    "netlify.app",
    "github.io",
    "githubusercontent.com",
    "storage.googleapis.com",
    "appspot.com",
    "firebaseapp.com",
    "web.app",
    "azurewebsites.net",
    "cloudfront.net",
    "fly.dev",
    "onrender.com",
    "repl.co",
    "glitch.me",
)
DEFAULT_POLICY = {
    "preset": True,  # the registries preset in the prepare phase
    "agent": "admin",  # off | admin (only admins add agent-phase rules) | teams (tech leads too)
    "team_rules": "yes",  # yes | approval | no
    "deny": [],
    "max_days": 30,
    "learning": False,
}


def _bounded(value, kind) -> str:
    text = str(value or "").strip()
    if len(text) > REASON_CHARS:
        raise Invalid(f"{kind}_too_long")
    return text


def validate_host(raw: str) -> str:
    """A public DNS name (a leading `*.` is the subdomains choice, handled by the rule)."""
    host = str(raw or "").strip().lower().rstrip(".").removeprefix("*.")
    try:
        ipaddress.ip_address(host)
        raise Invalid("ip_not_allowed")
    except ValueError:
        pass
    if host in ("localhost",) or host.endswith(
        (".local", ".internal", ".localhost", ".svc", ".cluster.local")
    ):
        raise Invalid("private_host_not_allowed")
    if not HOST.fullmatch(host) or "." not in host:
        raise Invalid("invalid_host")
    return host


def is_shared(host: str) -> bool:
    return any(host == s or host.endswith("." + s) for s in SHARED_SUFFIXES)


def denied_by_default(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in BUILT_IN_DENY)


def validate_rule(values: dict, *, admin: bool) -> dict:
    """One allowlist rule. Teams cannot open shared hosting with a wildcard or without a URL prefix,
    nor the built-in deny list; those need an admin."""
    scope = values.get("scope")
    if scope not in SCOPES:
        raise Invalid("invalid_rule_scope")
    subdomains = bool(values.get("subdomains"))
    host = validate_host(values.get("host"))
    subdomains = subdomains or str(values.get("host") or "").strip().startswith("*.")
    path = values.get("path_prefix") or None
    if path is not None and not PATH.fullmatch(str(path)):
        raise Invalid("invalid_path_prefix")
    methods = values.get("methods") or "read"
    phase = values.get("phase") or "prepare"
    if methods not in METHODS:
        raise Invalid("invalid_methods")
    if phase not in PHASES:
        raise Invalid("invalid_phase")
    if not admin:
        if denied_by_default(host):
            raise Invalid("host_denied")
        if is_shared(host) and (subdomains or path is None):
            raise Invalid("shared_host_needs_prefix")
    reason = _bounded(values.get("reason"), "reason")
    if not reason:
        raise Invalid("reason_required")
    repo = values.get("repo") if scope == "repository" else None
    if scope == "repository" and not REPO.fullmatch(str(repo or "")):
        raise Invalid("invalid_repo")
    return {
        "scope": scope,
        "team_id": values.get("team_id") if scope in ("team", "repository") else None,
        "repo": repo,
        "host": host,
        "subdomains": subdomains,
        "path_prefix": path,
        "methods": methods,
        "phase": phase,
        "reason": reason,
    }


def expiry(duration: str | None, days: int | None, now: float, policy: dict) -> float | None:
    """When a rule stops applying: this run (an hour), N days within the policy, or never."""
    duration = duration or "permanent"
    if duration not in DURATIONS:
        raise Invalid("invalid_duration")
    if duration == "run":
        return now + 3600
    if duration == "days":
        if (
            not isinstance(days, int)
            or isinstance(days, bool)
            or not 1 <= days <= min(policy["max_days"], MAX_DAYS)
        ):
            raise Invalid("invalid_days")
        return now + days * 86400
    return None


def validate_policy(values: dict, current: dict) -> dict:
    merged = {**current, **{k: v for k, v in values.items() if v is not None}}
    if not isinstance(merged["preset"], bool) or not isinstance(merged["learning"], bool):
        raise Invalid("invalid_network_policy")
    if merged["agent"] not in ("off", "admin", "teams"):
        raise Invalid("invalid_agent_mode")
    if merged["team_rules"] not in ("yes", "approval", "no"):
        raise Invalid("invalid_team_rules")
    days = merged["max_days"]
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        raise Invalid("invalid_max_days")
    deny = [validate_host(entry) for entry in merged["deny"] or []]
    if len(deny) > 200:
        raise Invalid("too_many_denied")
    merged["deny"] = sorted(set(deny))
    return {k: merged[k] for k in DEFAULT_POLICY}


def preset_rules() -> list[dict]:
    return [
        {
            "id": f"preset:{host}",
            "scope": "preset",
            "host": host,
            "subdomains": subdomains,
            "path_prefix": path,
            "methods": "read",
            "phase": "prepare",
            "expires_at": None,
            "reason": f"Package registries preset {PRESET_VERSION}",
        }
        for host, subdomains, path in REGISTRIES
    ]


def applies(rule: dict, now: float) -> bool:
    return rule.get("expires_at") is None or rule["expires_at"] > now


def effective(
    policy: dict, rules: list[dict], now: float, *, team_id=None, repo: str | None = None
) -> list[dict]:
    """What a workspace of this team and repository may reach, each entry with its source. Agent-phase
    rules count only where the organization lets them."""
    found = preset_rules() if policy["preset"] else []
    for rule in rules:
        if not applies(rule, now):
            continue
        if rule["scope"] == "team" and rule.get("team_id") != team_id:
            continue
        if rule["scope"] == "repository" and (rule.get("repo") != repo or rule.get("team_id") != team_id):
            continue
        if rule["phase"] in ("agent", "both") and policy["agent"] == "off":
            if rule["phase"] == "agent":
                continue
            rule = {**rule, "phase": "prepare"}
        found.append(rule)
    return found


def host_matches(rule: dict, host: str) -> bool:
    return host == rule["host"] or (rule["subdomains"] and host.endswith("." + rule["host"]))


def decide(policy: dict, rules: list[dict], *, host: str, method: str, path: str, phase: str) -> dict | None:
    """The rule that lets this request through, or None. Deny (organization or built-in) wins."""
    host = host.lower().rstrip(".")
    if denied_by_default(host) or any(host == d or host.endswith("." + d) for d in policy["deny"]):
        return None
    for rule in rules:
        if rule["phase"] not in (phase, "both") or not host_matches(rule, host):
            continue
        if rule.get("path_prefix") and not (path or "/").startswith(rule["path_prefix"]):
            continue
        if rule["methods"] == "read" and method.upper() not in READ_METHODS:
            continue
        return rule
    return None


def narrowest(host: str, path: str | None, method: str) -> dict:
    """The suggestion for a blocked connection: exact host, its first path segment, read-only."""
    segment = None
    if path and path.startswith("/") and len(path) > 1:
        segment = "/" + path.strip("/").split("/", 1)[0] + "/"
    return {
        "host": host.lower(),
        "subdomains": False,
        "path_prefix": segment if is_shared(host.lower()) else None,
        "methods": "read" if method.upper() in READ_METHODS else "all",
    }


def approver(scope: str) -> str:
    """Who grants a request: tech lead for team and repository rules, admin for the organization."""
    return "admin" if scope == "organization" else "tech_lead"
