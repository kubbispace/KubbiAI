"""Stage instructions (`automation/skills/*.md`), read once at import."""

from __future__ import annotations

from pathlib import Path

SKILLS = {
    name: (Path(__file__).resolve().parents[1] / "skills" / (name + ".md")).read_text(encoding="utf-8")
    for name in ("refinamento", "execucao", "operacao", "implementacao")
}
