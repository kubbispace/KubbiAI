"""docs/task-workspaces.md §4: the environment of any repository, from its own files. Cases mirror
real repositories: a Python service with Node tooling and a private submodule, Go modules, a pnpm
monorepo, a Maven build, an explicit `.kubbi/workspace.yaml`, a dev container."""

import json

import pytest

from kubbiai.platform.operations.domain.workspace_env import (
    detect,
    resolve_range,
    validate_workspace_file,
    wanted,
)
from kubbiai.platform.shared.domain.errors import Invalid


def versions(env: dict) -> dict:
    return {name: tool["version"] for name, tool in env["tools"].items()}


def test_a_python_service_with_node_tooling_a_submodule_and_compose():
    paths = [
        ".nvmrc",
        ".python-version",
        "package.json",
        "pyproject.toml",
        "uv.lock",
        "Makefile",
        ".gitmodules",
        "docker-compose.yml",
        "tests/unit/test_x.py",
    ]
    files = {
        ".nvmrc": "v20.11.1\n",
        ".python-version": "3.14\n",
        "package.json": json.dumps(
            {"scripts": {"offline": "serverless offline"}, "devDependencies": {"jest": "29"}}
        ),
        "pyproject.toml": (
            '[project]\nname = "svc"\nrequires-python = ">=3.14"\n[tool.ruff]\nline-length = 110\n'
        ),
        "Makefile": (
            "init: deps\n\ntest_ws_unit: build_all_dep_test\n\tpytest\nlint:\n\truff check .\nX := 1\n"
        ),
    }
    env = detect(paths, files)
    assert versions(env) == {"node": "20.11.1", "python": "3.14", "uv": "latest"}
    assert (
        env["tools"]["node"]["source"] == ".nvmrc" and env["tools"]["python"]["source"] == ".python-version"
    )
    # No npm lockfile: plain install; uv's lockfile: a locked sync with the dev dependencies.
    assert [i["run"] for i in env["installs"]] == ["npm install --no-audit --no-fund", "uv sync --locked"]
    runs = [h["run"] for h in env["hints"]]
    assert (
        "make test_ws_unit" in runs
        and "make lint" in runs
        and "uv run pytest" in runs
        and "uv run ruff check ." in runs
    )
    assert not any(r.startswith("make X") for r in runs)
    assert env["submodules"] is True and "compose_without_services" in env["warnings"]


def test_go_toolchain_lines_and_ranges():
    exact = detect(["go.mod"], {"go.mod": "module x\n\ngo 1.25.0\n"})
    assert versions(exact) == {"go": "1.25.0"} and exact["installs"] == [
        {"dir": ".", "run": "go mod download", "source": "go.mod"}
    ]
    toolchain = detect(["go.mod"], {"go.mod": "module x\n\ngo 1.22\n\ntoolchain go1.25.3\n"})
    assert versions(toolchain)["go"] == "1.25.3"
    minimum = detect(["go.mod"], {"go.mod": "module x\ngo 1.22\n"})
    assert minimum["tools"]["go"] == {"version": "1.22", "source": "go.mod"}
    vendored = detect(["go.mod", "vendor/modules.txt"], {"go.mod": "go 1.25.0\n"})
    assert vendored["installs"] == []
    assert [h["run"] for h in exact["hints"]] == ["go test ./...", "go vet ./..."]


def test_a_pnpm_monorepo_with_an_engines_range():
    package = {
        "packageManager": "pnpm@9.15.0+sha512.abc",
        "engines": {"node": ">=18"},
        "scripts": {"test": "vitest run", "lint": "eslint .", "typecheck": "tsc -b"},
    }
    env = detect(
        ["package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml"], {"package.json": json.dumps(package)}
    )
    # The open range takes the current LTS, never 18; the package manager is the declared one.
    assert versions(env) == {"node": "24", "pnpm": "9.15.0"}
    assert env["tools"]["node"]["source"] == "package.json engines"
    assert env["installs"][0]["run"] == "pnpm install --frozen-lockfile --prefer-offline"
    assert [h["run"] for h in env["hints"]] == ["pnpm test", "pnpm run lint", "pnpm run typecheck"]


def test_jvm_builds_and_sdkman():
    env = detect(
        ["pom.xml", "mvnw", ".sdkmanrc"], {".sdkmanrc": "java=21.0.2-tem\n", "pom.xml": "<project/>"}
    )
    assert versions(env) == {"java": "21.0.2"}
    assert env["installs"][0]["run"] == "./mvnw -B -q dependency:go-offline"
    from_pom = detect(
        ["pom.xml"],
        {"pom.xml": "<properties><maven.compiler.release>17</maven.compiler.release></properties>"},
    )
    assert versions(from_pom) == {"java": "17", "maven": "latest"}


def test_the_explicit_file_wins_and_is_validated():
    explicit = """
tools:
  node: 22.12.0
setup: make deps
refresh: pnpm install --prefer-offline
services:
  - name: postgres
    image: postgres:17
    env: {POSTGRES_PASSWORD: test}
    ports: [5432]
    ready: pg_isready -h 127.0.0.1
checks:
  - name: unit
    run: make test
resources: large
network:
  allow: [downloads.example.com]
container_engine: true
"""
    env = detect(
        [".kubbi/workspace.yaml", ".nvmrc", "Makefile"],
        {".kubbi/workspace.yaml": explicit, ".nvmrc": "20\n", "Makefile": "test:\n\tgo test\n"},
    )
    assert env["tools"]["node"] == {"version": "22.12.0", "source": ".kubbi/workspace.yaml"}
    assert env["setup"] == "make deps" and env["resources"] == "large" and env["container_engine"] is True
    assert env["services"][0]["name"] == "postgres" and env["network_requests"] == ["downloads.example.com"]
    assert env["checks"] == [{"name": "unit", "run": "make test", "source": ".kubbi/workspace.yaml"}]
    assert env["hints"] == []  # the declared check already covers `make test`
    # The organization's override beats the repository.
    assert (
        detect([".nvmrc"], {".nvmrc": "20\n"}, overrides={"node": "20.18.1"})["tools"]["node"]["source"]
        == "organization"
    )
    for bad, code in (
        ("unknown: 1", "workspace_yaml_unknown:unknown"),
        ("tools: {cobol: 1}", "workspace_tool_invalid:cobol"),
        ("network: {allow: ['*']}", "workspace_network_invalid"),
        ("services: [{name: db, image: '-x'}]", "workspace_service_invalid"),
        ("resources: huge", "workspace_resources_invalid"),
    ):
        with pytest.raises(Invalid) as raised:
            validate_workspace_file(bad)
        assert raised.value.code == code
    broken = detect([".kubbi/workspace.yaml"], {".kubbi/workspace.yaml": "tools: [1"})
    assert broken["warnings"] == ["workspace_yaml_invalid"]


def test_a_dev_container_with_comments():
    devcontainer = """{
      // Node and Python for the app
      "image": "mcr.microsoft.com/devcontainers/base:ubuntu",
      "features": {
        "ghcr.io/devcontainers/features/node:1": {"version": "20.11.0"},
        "ghcr.io/devcontainers/features/python:1": "3.12", /* short form */
      },
      "onCreateCommand": ["make", "deps"],
    }"""
    env = detect([".devcontainer/devcontainer.json"], {".devcontainer/devcontainer.json": devcontainer})
    assert versions(env) == {"node": "20.11.0", "python": "3.12"}
    assert env["setup"] == "make deps" and "devcontainer_image_ignored" in env["warnings"]


def test_pull_request_workflows_become_hints():
    workflow = """
on:
  pull_request:
jobs:
  test:
    steps:
      - uses: actions/checkout@v4
      - run: make test_unit
      - run: echo done
"""
    push_only = "on: push\njobs: {a: {steps: [{run: make release}]}}\n"
    files = {".github/workflows/pr.yml": workflow, ".github/workflows/release.yml": push_only}
    env = detect(list(files), files)
    assert [h["run"] for h in env["hints"]] == ["make test_unit"]
    assert wanted(".github/workflows/pr.yml") and wanted(".nvmrc") and not wanted("src/main.go")


@pytest.mark.parametrize(
    ("spec", "default", "expected"),
    [
        (">=18", "24", "24"),
        (">=26", "24", "26"),
        ("^20.1.0", "24", "20"),
        ("~3.12", "3.14", "3.12"),
        (">=3.10,<3.13", "3.14", "3.12"),
        (">=3.10, <4", "3.14", "3"),
        ("<=3.11", "3.14", "3.11"),
        ("18 || 20", "24", "20"),
        ("20 - 24", "24", "24"),
        ("18 - 22", "24", "22"),
        ("20 - 26.1", "24", "24"),
        ("26 - 28", "24", "28"),
        ("20.x", "24", "20"),
        ("==3.11.4", "3.14", "3.11.4"),
        ("*", "24", "24"),
        ("not-a-range", "24", None),
    ],
)
def test_ranges_resolve_to_the_highest_allowed(spec, default, expected):
    assert resolve_range(spec, default) == expected
