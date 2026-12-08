"""Dependency rules of the modular monolith (ADR 0001), checked on the imports of every module.

- `domain/` is pure: no web, SQL, HTTP-client or validation framework, no application/adapters.
- `application/` uses ports: no web, SQL or HTTP-client framework, no adapters.
- A context imports only itself and `shared`; it never reads another context's tables, which
  live in that context's adapters.
- `shared` imports no context.
Only the composition root (`app.py`), the schema entry point (`store.py`) and the demo fixtures
sit above the contexts.
"""

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "src" / "kubbiai" / "platform"
CONTEXTS = ("identity", "work", "automation", "knowledge", "integrations", "operations", "shared")
FRAMEWORKS = ("fastapi", "starlette", "sqlalchemy", "httpx", "pydantic", "uvicorn", "jwt", "cryptography")
# Pure third-party helpers the domain may use (YAML parsing of OpenAPI specs).
DOMAIN_LIBRARIES = ("yaml",)


def imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def modules():
    for path in sorted(ROOT.rglob("*.py")):
        parts = path.relative_to(ROOT).parts
        if parts[0] in CONTEXTS:
            layer = parts[1] if len(parts) > 2 and parts[1] in ("domain", "application", "adapters") else None
            yield path, parts[0], layer


def top(name: str) -> str:
    return name.split(".")[0]


def violations() -> list[str]:
    found = []
    for path, context, layer in modules():
        where = str(path.relative_to(ROOT))
        for name in imports(path):
            platform = name.startswith("kubbiai.platform.")
            other = name.split(".")[2] if platform else None
            if platform and other in CONTEXTS and other not in (context, "shared"):
                found.append(f"{where}: context {context} imports context {other} ({name})")
            if platform and other not in CONTEXTS:
                found.append(f"{where}: context module imports the composition layer ({name})")
            if context == "shared" and platform and other != "shared":
                found.append(f"{where}: shared imports a context ({name})")
            if layer == "domain":
                stdlib = top(name) in sys.stdlib_module_names or name == "__future__"
                allowed_platform = platform and name.split(".")[3:4] == ["domain"]
                if not (stdlib or allowed_platform or top(name) in DOMAIN_LIBRARIES):
                    found.append(f"{where}: domain imports {name}")
            if layer == "application":
                if top(name) in FRAMEWORKS:
                    found.append(f"{where}: application imports framework {name}")
                if platform and name.split(".")[3:4] == ["adapters"]:
                    found.append(f"{where}: application imports adapters ({name})")
    return found


def test_contexts_follow_the_dependency_rules():
    assert violations() == []


def test_every_context_has_the_three_layers_and_a_pure_domain_with_rules():
    for context in CONTEXTS:
        for layer in ("domain", "application", "adapters"):
            assert (ROOT / context / layer / "__init__.py").is_file(), (context, layer)
    domain_modules = [p for p, _, layer in modules() if layer == "domain" and p.name != "__init__.py"]
    assert {p.parts[-3] for p in domain_modules} == set(CONTEXTS)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import fastapi\n", "domain imports fastapi"),
        ("from sqlalchemy import select\n", "domain imports sqlalchemy"),
        ("from kubbiai.platform.work.adapters.tables import cards\n", "imports context work"),
    ],
)
def test_the_rules_catch_a_violation(tmp_path, monkeypatch, source, expected):
    """The check itself works: a domain module that imports a framework or another context fails."""
    fake = tmp_path / "platform"
    (fake / "identity" / "domain").mkdir(parents=True)
    (fake / "identity" / "domain" / "bad.py").write_text(source)
    monkeypatch.setattr(sys.modules[__name__], "ROOT", fake)
    assert any(expected in v for v in violations())
