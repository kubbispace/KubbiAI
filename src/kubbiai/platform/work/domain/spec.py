"""Artifacts of a card: what a valid `spec.md` and `plan.md` contain (pure parsing)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SPEC_SECTIONS = (
    "Summary",
    "Context",
    "Implementation Proposal",
    "Out of Scope",
    "Risks",
    "Acceptance Criteria",
    "Dev Testing",
)
SPEC_ALIASES = {
    "Summary": ("Summary", "Resumo"),
    "Context": ("Context", "Contexto"),
    "Implementation Proposal": ("Implementation Proposal", "Proposta de implementação"),
    "Out of Scope": ("Out of Scope", "Fora de escopo"),
    "Risks": ("Risks", "Riscos"),
    "Acceptance Criteria": ("Acceptance Criteria", "Critérios de aceite"),
    "Dev Testing": ("Dev Testing", "Teste em dev"),
}
PLAN_SECTIONS = ("Code Map", "Tasks", "Verification")
PLAN_ALIASES = {
    "Code Map": ("Code Map", "Mapa do código"),
    "Tasks": ("Tasks", "Tarefas"),
    "Verification": ("Verification", "Verificação"),
}
_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*#*[ \t]*$", re.M)
_CRITERION = re.compile(r"^[ \t]*(?:[-*+][ \t]+|\d+[.)][ \t]+)?[*_`]*(CA-\d{2})\b", re.M)
_VERIFICATION = re.compile(
    r"verific(?:ation|a[çc][ãa]o)[*_`]*\s*:\s*[*_`]*(unit|integra(?:tion|[çc][ãa]o)|dev)\b", re.I
)


@dataclass
class Criterion:
    id: str
    text: str
    verification: str


@dataclass
class SpecReport:
    errors: list[str] = field(default_factory=list)
    criteria: list[Criterion] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors


def sections(text: str) -> dict[str, str]:
    """Top-level `## ` sections. Quoted requirement lines start with `>` and never match."""
    found = list(_HEADING.finditer(text))
    result = {}
    for i, heading in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        result.setdefault(heading[1].strip(), text[heading.end() : end])
    return result


def _section(parts: dict[str, str], aliases: dict[str, tuple[str, ...]], canonical: str) -> str | None:
    for name in aliases[canonical]:
        if name in parts:
            return parts[name]
    return None


def validate_spec(text: str) -> SpecReport:
    report = SpecReport()
    parts = sections(text)
    resolved = {name: _section(parts, SPEC_ALIASES, name) for name in SPEC_SECTIONS}
    report.errors.extend("missing_section:" + name for name in SPEC_SECTIONS if resolved[name] is None)
    body = resolved["Acceptance Criteria"] or ""
    starts = list(_CRITERION.finditer(body))
    if resolved["Acceptance Criteria"] is not None and not starts:
        report.errors.append("no_acceptance_criteria")
    seen = set()
    for i, start in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(body)
        block = body[start.start() : end].strip()
        identifier = start[1]
        lowered = block.lower()
        # The marker closes the item; an earlier mention inside quoted text does not count.
        verification = (list(_VERIFICATION.finditer(block)) or [None])[-1]
        if identifier in seen:
            report.errors.append("duplicate_criterion:" + identifier)
        seen.add(identifier)
        has_en = all(word in lowered for word in ("given", "when", "then"))
        has_pt = all(word in lowered for word in ("dado", "quando")) and (
            "então" in lowered or "entao" in lowered
        )
        if not (has_en or has_pt):
            report.errors.append("criterion_without_given_when_then:" + identifier)
        if verification is None:
            report.errors.append("criterion_without_verification:" + identifier)
            continue
        kind = verification[1].lower()
        kind = "integration" if kind.startswith("integra") else kind
        report.criteria.append(Criterion(identifier, block, kind))
    if resolved["Dev Testing"] is not None and not resolved["Dev Testing"].strip():
        report.errors.append("empty_section:Dev Testing")
    return report


def validate_plan(text: str) -> list[str]:
    parts = sections(text)
    errors = []
    for name in PLAN_SECTIONS:
        body = _section(parts, PLAN_ALIASES, name)
        if body is None:
            errors.append("missing_section:" + name)
        elif not body.strip():
            errors.append("empty_section:" + name)
    return errors
