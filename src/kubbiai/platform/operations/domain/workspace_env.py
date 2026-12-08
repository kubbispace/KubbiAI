"""Task workspaces (docs/task-workspaces.md §4): what a repository needs to build and test, from its
own files. Pure: no I/O.

Input: the repository's paths and the content of the few files that decide the environment.
Output: toolchain versions in mise syntax (each with the file it came from), dependency installs per
lockfile (development dependencies included: the agent needs tests and linters), checks, services,
resources and warnings.

Precedence for each tool, highest first: organization overrides, `.kubbi/workspace.yaml`, the dev
container's known features, `mise.toml`/`.tool-versions`, exact pin files, ranges (resolved to the
highest version they allow, never an end-of-life floor), platform defaults.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import PurePosixPath

import yaml

from kubbiai.platform.shared.domain.errors import Invalid

MAX_FILE_BYTES = 256_000
MAX_WORKFLOWS = 10
ROOT_FILES = (
    ".kubbi/workspace.yaml",
    ".devcontainer/devcontainer.json",
    ".devcontainer.json",
    "mise.toml",
    ".mise.toml",
    ".tool-versions",
    ".nvmrc",
    ".node-version",
    "package.json",
    "go.work",
    "go.mod",
    ".go-version",
    ".python-version",
    "pyproject.toml",
    "runtime.txt",
    "Pipfile",
    ".java-version",
    ".sdkmanrc",
    "global.json",
    ".ruby-version",
    "Gemfile",
    "rust-toolchain.toml",
    "rust-toolchain",
    "Cargo.toml",
    "Makefile",
    "pom.xml",
)
# Platform defaults (organization-configurable): current releases, never an end-of-life version.
# `node_lts` is the major an open range such as `>=18` resolves to.
DEFAULTS = {
    "node": "lts",
    "node_lts": "24",
    "python": "3.14",
    "go": "1.27",
    "java": "25",
    "ruby": "3.4",
    "rust": "stable",
    "dotnet": "10",
}
MISE_TOOLS = (
    "node",
    "python",
    "go",
    "java",
    "ruby",
    "rust",
    "dotnet",
    "pnpm",
    "yarn",
    "bun",
    "maven",
    "gradle",
    "uv",
)
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
DEV_FEATURES = {
    "node": "node",
    "python": "python",
    "go": "go",
    "java": "java",
    "dotnet": "dotnet",
    "ruby": "ruby",
    "rust": "rust",
}
CHECK_TARGET = re.compile(r"^((?:test|tests|check|lint|typecheck|unit|ci)[A-Za-z0-9_-]*)\s*:(?!=)", re.M)
NO_TEST = "no test specified"
SIZES = ("small", "medium", "large")
DOMAIN = re.compile(r"^(?=.{1,253}$)(\*\.)?([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def wanted(path: str) -> bool:
    """A file the platform reads to decide the environment (root files and PR workflows)."""
    if path in ROOT_FILES:
        return True
    parts = PurePosixPath(path).parts
    return len(parts) == 3 and parts[:2] == (".github", "workflows") and path.endswith((".yml", ".yaml"))


# Small parsers --------------------------------------------------------------------------------


def _clean_version(value) -> str | None:
    text = str(value or "").strip().strip("\"'")
    if text.startswith("v") and text[1:2].isdigit():
        text = text[1:]
    return text if VERSION.fullmatch(text) else None


def _first_line(text: str) -> str:
    return next(
        (line.split("#", 1)[0].strip() for line in text.splitlines() if line.split("#", 1)[0].strip()), ""
    )


def _jsonc(text: str):
    """JSON with comments and trailing commas, as dev containers allow."""
    out, i, quote = [], 0, False
    while i < len(text):
        c = text[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                quote = False
        elif c == '"':
            quote = True
            out.append(c)
        elif text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    cleaned = re.sub(r",(\s*[}\]])", r"\1", "".join(out))
    return json.loads(cleaned)


def _toml(text: str) -> dict:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return {}


def _json(text: str) -> dict:
    try:
        found = json.loads(text)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def tool_versions(text: str) -> dict:
    found = {}
    for line in text.splitlines():
        words = line.split("#", 1)[0].split()
        if len(words) >= 2:
            version = _clean_version(words[1])
            if version:
                found[words[0].lower()] = version
    return found


def mise_tools(text: str) -> dict:
    tools = _toml(text).get("tools") or {}
    found = {}
    for name, value in tools.items():
        value = value[0] if isinstance(value, list) and value else value
        value = value.get("version") if isinstance(value, dict) else value
        version = _clean_version(value)
        if version:
            found[str(name).lower()] = version
    return found


def nvmrc(text: str) -> str | None:
    value = _first_line(text).lower()
    if value in ("lts/*", "lts") or value.startswith("lts/"):
        return "lts"
    if value in ("node", "stable", "latest", "current"):
        return "latest"
    return _clean_version(value)


def go_mod(text: str) -> tuple[str | None, bool]:
    """(version, exact): the `toolchain` line wins; a `go` line with a patch is exact."""
    toolchain = re.search(r"^toolchain\s+go(\d+\.\d+(?:\.\d+)?)\s*$", text, re.M)
    if toolchain:
        return toolchain[1], True
    line = re.search(r"^go\s+(\d+\.\d+(?:\.\d+)?)\s*$", text, re.M)
    if not line:
        return None, False
    return line[1], line[1].count(".") == 2


# Ranges -----------------------------------------------------------------------------------------


def _parts(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version)[:3])


def resolve_range(spec: str, default: str) -> str | None:
    """The highest version a range allows, in mise prefix syntax. Open floors (`>=18`) use the
    platform default when it fits, so a range never pins an end-of-life release; caps and carets
    keep their major (or minor for Python-style `X.Y` ranges)."""
    spec = str(spec or "").strip()
    if not spec or len(spec) > 120:
        return None
    best = None
    for alternative in spec.split("||"):
        found = _one_range(alternative.strip(), default)
        if found and (best is None or _parts(found) > _parts(best)):
            best = found
    return best


def _one_range(spec: str, default: str) -> str | None:
    if not spec or spec in ("*", "x", "latest"):
        return default
    exact = re.fullmatch(r"=?=?\s*v?(\d+(?:\.\d+){0,2})", spec)
    if exact:
        return exact[1]
    caret = re.fullmatch(r"[\^~]\s*v?(\d+)(?:\.(\d+))?.*", spec)
    if caret:
        return caret[1] if spec.startswith("^") or caret[2] is None else f"{caret[1]}.{caret[2]}"
    hyphen = re.fullmatch(r"v?(\d+(?:\.\d+){0,2})\s+-\s+v?(\d+(?:\.\d+){0,2})", spec)
    if hyphen:
        # npm's `A - B` (inclusive; a partial `B` covers its whole line): the default when it fits,
        # else the upper bound.
        low, high = _parts(hyphen[1])[:1], _parts(hyphen[2])[:1]
        fits = default[:1].isdigit() and low <= _parts(default)[:1] <= high
        return default if fits else hyphen[2]
    xrange = re.fullmatch(r"v?(\d+)(?:\.(\d+|x|\*))?(?:\.(?:\d+|x|\*))?", spec)
    if xrange:
        return xrange[1] if xrange[2] in (None, "x", "*") else f"{xrange[1]}.{xrange[2]}"
    floor, cap = None, None
    for clause in re.split(r"[,\s]+(?=[<>=!~])", spec.replace(" ", " ")):
        clause = clause.strip().rstrip(",")
        found = re.fullmatch(r"(>=|>|<=|<|~=|==)\s*v?(\d+(?:\.\d+){0,2})", clause)
        if not found:
            continue
        op, version = found[1], found[2]
        if op in (">=", ">", "~="):
            floor = version
        elif op == "==":
            return version
        else:
            cap = (op, version)
    if cap is None:
        if floor is None:
            return None
        return default if _parts(default) >= _parts(floor) else floor
    # A cap below the default: the highest line under the cap.
    op, version = cap
    target = _parts(version)
    if op == "<=" or (len(target) >= 2 and target[1:] != (0,) * (len(target) - 1)):
        candidate = version if op == "<=" else ".".join(str(p) for p in target[:2])
        if op == "<" and len(target) >= 2:
            candidate = f"{target[0]}.{max(target[1] - 1, 0)}" if target[1] else str(max(target[0] - 1, 0))
        return candidate
    return str(max(target[0] - 1, 0))


# The environment ------------------------------------------------------------------------------


class Environment:
    def __init__(self):
        self.tools: dict[str, dict] = {}
        self.installs: list[dict] = []
        self.checks: list[dict] = []
        self.hints: list[dict] = []
        self.services: list[dict] = []
        self.setup: str | None = None
        self.refresh: str | None = None
        self.image: str | None = None
        self.resources = "medium"
        self.container_engine = False
        self.network_requests: list[str] = []
        self.submodules = False
        self.warnings: list[str] = []

    def tool(self, name: str, version: str | None, source: str, *, replace: bool = False):
        if not version or name not in MISE_TOOLS:
            return
        if replace or name not in self.tools:
            self.tools[name] = {"version": version, "source": source}

    def view(self) -> dict:
        return {
            "tools": dict(sorted(self.tools.items())),
            "installs": self.installs,
            "setup": self.setup,
            "refresh": self.refresh,
            "checks": self.checks,
            "hints": self.hints,
            "services": self.services,
            "image": self.image,
            "resources": self.resources,
            "container_engine": self.container_engine,
            "network_requests": self.network_requests,
            "submodules": self.submodules,
            "warnings": self.warnings,
        }


def validate_workspace_file(text: str) -> dict:
    """`.kubbi/workspace.yaml`: everything optional, everything bounded; unknown keys refused."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        raise Invalid("workspace_yaml_invalid") from None
    if not isinstance(data, dict):
        raise Invalid("workspace_yaml_invalid")
    allowed = {
        "image",
        "tools",
        "setup",
        "refresh",
        "services",
        "checks",
        "resources",
        "network",
        "container_engine",
    }
    unknown = set(data) - allowed
    if unknown:
        raise Invalid("workspace_yaml_unknown:" + sorted(unknown)[0][:40])
    out: dict = {}
    if data.get("image") is not None:
        image = str(data["image"]).strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._/:@-]{0,250}", image) or image.startswith("-"):
            raise Invalid("workspace_image_invalid")
        out["image"] = image
    tools = data.get("tools") or {}
    if not isinstance(tools, dict) or len(tools) > 20:
        raise Invalid("workspace_tools_invalid")
    out["tools"] = {}
    for name, value in tools.items():
        version = _clean_version(value)
        if str(name).lower() not in MISE_TOOLS or not version:
            raise Invalid("workspace_tool_invalid:" + str(name)[:40])
        out["tools"][str(name).lower()] = version
    for key in ("setup", "refresh"):
        if data.get(key) is not None:
            if not isinstance(data[key], str) or len(data[key]) > 8000:
                raise Invalid(f"workspace_{key}_invalid")
            out[key] = data[key]
    services = data.get("services") or []
    if not isinstance(services, list) or len(services) > 5:
        raise Invalid("workspace_services_invalid")
    out["services"] = [_service(s) for s in services]
    checks = data.get("checks") or []
    if not isinstance(checks, list) or len(checks) > 10:
        raise Invalid("workspace_checks_invalid")
    out["checks"] = []
    for check in checks:
        if (
            not isinstance(check, dict)
            or not isinstance(check.get("run"), str)
            or not 0 < len(check["run"]) <= 2000
        ):
            raise Invalid("workspace_check_invalid")
        name = str(check.get("name") or check["run"].split()[0])[:60]
        out["checks"].append({"name": name, "run": check["run"]})
    if data.get("resources") is not None:
        if data["resources"] not in SIZES:
            raise Invalid("workspace_resources_invalid")
        out["resources"] = data["resources"]
    network = data.get("network") or {}
    if not isinstance(network, dict):
        raise Invalid("workspace_network_invalid")
    allow = network.get("allow") or []
    if (
        not isinstance(allow, list)
        or len(allow) > 20
        or not all(DOMAIN.fullmatch(str(d).lower()) for d in allow)
    ):
        raise Invalid("workspace_network_invalid")
    out["network_requests"] = [str(d).lower() for d in allow]
    if data.get("container_engine") is not None:
        if not isinstance(data["container_engine"], bool):
            raise Invalid("workspace_container_engine_invalid")
        out["container_engine"] = data["container_engine"]
    return out


def _service(raw) -> dict:
    if not isinstance(raw, dict):
        raise Invalid("workspace_service_invalid")
    name = str(raw.get("name") or "")
    image = str(raw.get("image") or "")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", name) or not re.fullmatch(
        r"[a-z0-9][a-z0-9._/:@-]{0,250}", image
    ):
        raise Invalid("workspace_service_invalid")
    env = raw.get("env") or {}
    ports = raw.get("ports") or []
    if (
        not isinstance(env, dict)
        or len(env) > 30
        or not all(re.fullmatch(r"[A-Z_][A-Z0-9_]{0,60}", str(k)) for k in env)
    ):
        raise Invalid("workspace_service_invalid")
    if not isinstance(ports, list) or not all(isinstance(p, int) and 1 <= p <= 65535 for p in ports):
        raise Invalid("workspace_service_invalid")
    ready = raw.get("ready")
    if ready is not None and (not isinstance(ready, str) or len(ready) > 500):
        raise Invalid("workspace_service_invalid")
    return {
        "name": name,
        "image": image,
        "env": {str(k): str(v)[:500] for k, v in env.items()},
        "ports": ports,
        "ready": ready,
    }


def detect(
    paths: list[str], files: dict[str, str], *, overrides: dict | None = None, defaults: dict | None = None
) -> dict:
    """The repository's environment (see the module docstring for the precedence)."""
    defaults = {**DEFAULTS, **(defaults or {})}
    present = set(paths)
    env = Environment()
    for name, version in (overrides or {}).items():
        env.tool(str(name).lower(), _clean_version(version), "organization")

    explicit = files.get(".kubbi/workspace.yaml")
    if explicit is not None:
        try:
            declared = validate_workspace_file(explicit)
        except Invalid as error:
            env.warnings.append(error.code)
            declared = {}
        for name, version in declared.get("tools", {}).items():
            env.tool(name, version, ".kubbi/workspace.yaml")
        env.image = declared.get("image")
        env.setup, env.refresh = declared.get("setup"), declared.get("refresh")
        env.services = declared.get("services", [])
        env.checks = [{**c, "source": ".kubbi/workspace.yaml"} for c in declared.get("checks", [])]
        env.resources = declared.get("resources", env.resources)
        env.container_engine = declared.get("container_engine", False)
        env.network_requests = declared.get("network_requests", [])

    _devcontainer(env, files)
    for name in ("mise.toml", ".mise.toml"):
        if name in files:
            for tool, version in mise_tools(files[name]).items():
                env.tool(tool, version, name)
    if ".tool-versions" in files:
        for tool, version in tool_versions(files[".tool-versions"]).items():
            env.tool(
                "node" if tool == "nodejs" else "go" if tool == "golang" else tool, version, ".tool-versions"
            )
    package = _json(files.get("package.json", "")) if "package.json" in files else {}
    _pins(env, files, package)
    _ranges(env, files, package, defaults)
    _package_managers(env, package)
    _installs(env, present, defaults)
    _hints(env, present, files, package)
    if not env.tools and env.installs:
        env.warnings.append("no_version_pinned")
    env.submodules = ".gitmodules" in present
    if any(
        p in present for p in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
    ):
        if not env.services and not env.container_engine:
            env.warnings.append("compose_without_services")
    return env.view()


def _devcontainer(env: Environment, files: dict[str, str]):
    text = files.get(".devcontainer/devcontainer.json") or files.get(".devcontainer.json")
    if not text:
        return
    try:
        config = _jsonc(text)
    except ValueError:
        env.warnings.append("devcontainer_invalid")
        return
    if not isinstance(config, dict):
        return
    for feature, options in (config.get("features") or {}).items():
        name = re.sub(r":.*$", "", str(feature)).rsplit("/", 1)[-1]
        tool = DEV_FEATURES.get(name)
        version = (
            options
            if isinstance(options, str)
            else (options or {}).get("version")
            if isinstance(options, dict)
            else None
        )
        if tool and version not in (None, "", "none"):
            env.tool(tool, "lts" if version == "lts" else _clean_version(version), "devcontainer.json")
    if env.image is None and isinstance(config.get("image"), str):
        env.warnings.append("devcontainer_image_ignored")
    for key, target in (("onCreateCommand", "setup"), ("updateContentCommand", "refresh")):
        command = config.get(key)
        if isinstance(command, list):
            command = " ".join(str(part) for part in command)
        if isinstance(command, str) and getattr(env, target) is None and len(command) <= 8000:
            setattr(env, target, command)


def _pins(env: Environment, files: dict[str, str], package: dict):
    for name in (".nvmrc", ".node-version"):
        if name in files:
            env.tool("node", nvmrc(files[name]), name)
    runtime = (
        package.get("devEngines", {}).get("runtime") if isinstance(package.get("devEngines"), dict) else None
    )
    for item in runtime if isinstance(runtime, list) else [runtime] if isinstance(runtime, dict) else []:
        if isinstance(item, dict) and item.get("name") == "node":
            exact = _clean_version(item.get("version"))
            if exact and re.fullmatch(r"\d+\.\d+\.\d+", exact):
                env.tool("node", exact, "package.json devEngines")
    for name in ("go.work", "go.mod"):
        if name in files:
            version, exact = go_mod(files[name])
            if exact:
                env.tool("go", version, name)
    if ".go-version" in files:
        env.tool("go", _clean_version(_first_line(files[".go-version"])), ".go-version")
    if ".python-version" in files:
        env.tool("python", _clean_version(_first_line(files[".python-version"])), ".python-version")
    if "runtime.txt" in files:
        found = re.search(r"python-(\d+\.\d+(?:\.\d+)?)", files["runtime.txt"])
        env.tool("python", found[1] if found else None, "runtime.txt")
    if "Pipfile" in files:
        version = (_toml(files["Pipfile"]).get("requires") or {}).get("python_version")
        env.tool("python", _clean_version(version), "Pipfile")
    if ".java-version" in files:
        env.tool("java", _clean_version(_first_line(files[".java-version"])), ".java-version")
    if ".sdkmanrc" in files:
        found = re.search(r"^java=([0-9][\w.]*?)(?:-\w+)?\s*$", files[".sdkmanrc"], re.M)
        env.tool("java", found[1] if found else None, ".sdkmanrc")
    if "global.json" in files:
        sdk = _json(files["global.json"]).get("sdk") or {}
        env.tool(
            "dotnet", _clean_version(sdk.get("version")) if isinstance(sdk, dict) else None, "global.json"
        )
    if ".ruby-version" in files:
        env.tool(
            "ruby", _clean_version(_first_line(files[".ruby-version"]).removeprefix("ruby-")), ".ruby-version"
        )
    if "Gemfile" in files:
        found = re.search(r"^\s*ruby\s+['\"](\d+\.\d+(?:\.\d+)?)['\"]", files["Gemfile"], re.M)
        env.tool("ruby", found[1] if found else None, "Gemfile")
    if "rust-toolchain.toml" in files:
        channel = (_toml(files["rust-toolchain.toml"]).get("toolchain") or {}).get("channel")
        env.tool("rust", _clean_version(channel), "rust-toolchain.toml")
    if "rust-toolchain" in files:
        env.tool("rust", _clean_version(_first_line(files["rust-toolchain"])), "rust-toolchain")


def _ranges(env: Environment, files: dict[str, str], package: dict, defaults: dict):
    engines = package.get("engines") if isinstance(package.get("engines"), dict) else {}
    if engines.get("node"):
        node = defaults["node"] if defaults["node"] != "lts" else defaults["node_lts"]
        env.tool("node", resolve_range(str(engines["node"]), node), "package.json engines")
    for name in ("go.work", "go.mod"):
        if name in files and "go" not in env.tools:
            version, _ = go_mod(files[name])
            env.tool("go", version, name)
    if "pyproject.toml" in files:
        project = _toml(files["pyproject.toml"]).get("project") or {}
        if project.get("requires-python"):
            env.tool(
                "python",
                resolve_range(str(project["requires-python"]), defaults["python"]),
                "pyproject.toml requires-python",
            )
    if "Cargo.toml" in files:
        version = (_toml(files["Cargo.toml"]).get("package") or {}).get("rust-version")
        env.tool("rust", _clean_version(version), "Cargo.toml rust-version")
    if "pom.xml" in files and "java" not in env.tools:
        found = re.search(r"<maven\.compiler\.(?:release|target)>\s*(\d+)\s*<", files["pom.xml"])
        env.tool("java", found[1] if found else None, "pom.xml")


def _package_managers(env: Environment, package: dict):
    declared = package.get("packageManager")
    manager = (
        (package.get("devEngines") or {}).get("packageManager")
        if isinstance(package.get("devEngines"), dict)
        else None
    )
    if isinstance(manager, dict) and manager.get("name") and manager.get("version"):
        declared = f"{manager['name']}@{manager['version']}"
    if isinstance(declared, str) and "@" in declared:
        name, version = declared.split("@", 1)
        if name in ("pnpm", "yarn", "bun"):
            env.tool(name, _clean_version(version.split("+", 1)[0]), "package.json packageManager")


def _installs(env: Environment, present: set[str], defaults: dict):
    def add(run: str, source: str, directory: str = "."):
        env.installs.append({"dir": directory, "run": run, "source": source})

    if "package.json" in present:
        if "pnpm-lock.yaml" in present:
            add("pnpm install --frozen-lockfile --prefer-offline", "pnpm-lock.yaml")
            env.tool("pnpm", "latest", "pnpm-lock.yaml")
        elif "bun.lock" in present or "bun.lockb" in present:
            add("bun install --frozen-lockfile", "bun.lock")
            env.tool("bun", "latest", "bun.lock")
        elif ".yarnrc.yml" in present:
            add("yarn install --immutable", ".yarnrc.yml")
            env.tool("yarn", "latest", ".yarnrc.yml")
        elif "yarn.lock" in present:
            add("yarn install --frozen-lockfile", "yarn.lock")
            env.tool("yarn", "1", "yarn.lock")
        elif "package-lock.json" in present or "npm-shrinkwrap.json" in present:
            add("npm ci", "package-lock.json")
        else:
            add("npm install --no-audit --no-fund", "package.json")
        env.tool("node", defaults["node"], "default for package.json")
    if "go.mod" in present or "go.work" in present:
        if "vendor/modules.txt" not in present:
            add("go mod download", "go.mod")
        env.tool("go", defaults["go"], "default for go.mod")
    python = None
    if "uv.lock" in present:
        python = ("uv sync --locked", "uv.lock")
    elif "poetry.lock" in present:
        python = ("poetry install --no-interaction", "poetry.lock")
    elif "pdm.lock" in present:
        python = ("pdm install --check", "pdm.lock")
    elif "Pipfile.lock" in present:
        python = ("pipenv install --dev --deploy", "Pipfile.lock")
    else:
        requirements = sorted(p for p in present if re.fullmatch(r"requirements[\w.-]*\.txt", p))
        if requirements:
            flags = " ".join(f"-r {r}" for r in requirements[:4])
            python = (f"uv venv && uv pip install {flags}", requirements[0])
        elif "pyproject.toml" in present:
            python = ("uv venv && uv pip install -e .", "pyproject.toml")
    if python:
        add(*python)
        if python[0].startswith("uv"):
            env.tool("uv", "latest", python[1])
        env.tool("python", defaults["python"], "default for " + python[1])
    if "gradlew" in present:
        add("./gradlew --no-daemon dependencies", "gradlew")
    elif "mvnw" in present:
        add("./mvnw -B -q dependency:go-offline", "mvnw")
    elif "pom.xml" in present:
        add("mvn -B -q dependency:go-offline", "pom.xml")
        env.tool("maven", "latest", "pom.xml")
    elif any(p in present for p in ("build.gradle", "build.gradle.kts")):
        add("gradle --no-daemon dependencies", "build.gradle")
        env.tool("gradle", "latest", "build.gradle")
    if any(p in present for p in ("gradlew", "mvnw", "pom.xml", "build.gradle", "build.gradle.kts")):
        env.tool("java", defaults["java"], "default for the JVM build")
    if "Gemfile.lock" in present:
        add("bundle install", "Gemfile.lock")
        env.tool("ruby", defaults["ruby"], "default for Gemfile")
    if "Cargo.lock" in present or "Cargo.toml" in present:
        add("cargo fetch", "Cargo.lock" if "Cargo.lock" in present else "Cargo.toml")
        env.tool("rust", defaults["rust"], "default for Cargo.toml")
    if any(p.endswith((".sln", ".csproj", ".fsproj")) and "/" not in p for p in present):
        add("dotnet restore", "*.csproj")
        env.tool("dotnet", defaults["dotnet"], "default for .NET")


def _hints(env: Environment, present: set[str], files: dict[str, str], package: dict):
    declared = {c["run"] for c in env.checks}

    def hint(name: str, run: str, source: str):
        if run not in declared and all(h["run"] != run for h in env.hints) and len(env.hints) < 12:
            env.hints.append({"name": name, "run": run, "source": source})

    if "Makefile" in files:
        for target in CHECK_TARGET.findall(files["Makefile"])[:5]:
            hint(target, f"make {target}", "Makefile")
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    runner = (
        "pnpm"
        if "pnpm" in env.tools
        else "yarn"
        if "yarn" in env.tools
        else "bun"
        if "bun" in env.tools
        else "npm"
    )
    for script in ("test", "lint", "typecheck", "check"):
        body = scripts.get(script)
        if isinstance(body, str) and NO_TEST not in body:
            hint(
                script,
                f"{runner} run {script}" if script != "test" else f"{runner} test",
                "package.json scripts",
            )
    if "go.mod" in present or "go.work" in present:
        hint("go test", "go test ./...", "go.mod")
        hint("go vet", "go vet ./...", "go.mod")
    if "pyproject.toml" in files:
        tool = _toml(files["pyproject.toml"]).get("tool") or {}
        prefix = "uv run " if "uv" in env.tools else ""
        if "pytest" in tool or any(p.startswith("tests/") for p in present):
            hint("pytest", f"{prefix}pytest", "pyproject.toml")
        if "ruff" in tool:
            hint("ruff", f"{prefix}ruff check .", "pyproject.toml")
    if "Cargo.toml" in present:
        hint("cargo test", "cargo test", "Cargo.toml")
    if "gradlew" in present:
        hint("gradle test", "./gradlew --no-daemon test", "gradlew")
    elif "mvnw" in present:
        hint("maven test", "./mvnw -B test", "mvnw")
    for path in sorted(p for p in files if p.startswith(".github/workflows/"))[:MAX_WORKFLOWS]:
        for run in _workflow_runs(files[path]):
            hint(run.split()[0], run, path)


def _workflow_runs(text: str) -> list[str]:
    """`run:` steps of workflows that run on pull requests: hints for the agent, never executed as
    such (they may rely on CI-only secrets and services)."""
    try:
        workflow = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    if not isinstance(workflow, dict):
        return []
    triggers = workflow.get("on", workflow.get(True))
    if not (
        triggers == "pull_request" or (isinstance(triggers, (list, dict)) and "pull_request" in triggers)
    ):
        return []
    runs = []
    for job in (workflow.get("jobs") or {}).values():
        for step in (job or {}).get("steps") or [] if isinstance(job, dict) else []:
            command = step.get("run") if isinstance(step, dict) else None
            if isinstance(command, str):
                line = command.strip().splitlines()[0].strip() if command.strip() else ""
                if re.match(
                    r"(make|npm|pnpm|yarn|go|uv|pytest|python|cargo|\./gradlew|\./mvnw|mvn|dotnet|bundle)\b",
                    line,
                ):
                    runs.append(line[:200])
    return runs[:5]
