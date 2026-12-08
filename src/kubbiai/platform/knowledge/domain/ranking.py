"""Hybrid ranking: one text normalization for the index and the query, SOC identifiers kept whole,
reciprocal rank fusion and snippets.

The index stores `index_text(body)` (no accents, lower case, punctuation as spaces) in both the
SQLite FTS5 and the PostgreSQL `tsvector`; a query goes through the same normalization, so an
accented question matches an accented document on either database. An identifier such as
`CVE-2024-3094`, `10.0.0.0/24`, `T1059.001` or `rule-ddos-07` becomes one phrase term (its parts in
order), never loose words joined by OR.
"""

from __future__ import annotations

import re
import unicodedata

RRF_K = 60
STOPWORDS = frozenset(
    """a o as os um uma uns umas de do da dos das no na nos nas em por para com sem sob sobre e ou que
    se como qual quais quando onde quem cujo é são ser foi está estão há tem ter mais menos muito
    the of to in for on and or is are be what how which when where who""".split()
)
# Parts joined by - . / : _ (at least one digit or two separators): CVE ids, IPs and CIDRs, MITRE
# technique ids, rule and template names, versions.
_IDENTIFIER = re.compile(r"(?<![a-z0-9])[a-z0-9]+(?:[-./:_][a-z0-9]+)+(?![a-z0-9])")
_WORD = re.compile(r"[a-z0-9]{2,}")
_NOT_ALNUM = re.compile(r"[^a-z0-9]+")


def plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


_STOP = frozenset(plain(s) for s in STOPWORDS)


def index_text(text: str) -> str:
    """What both text indexes store: accents removed, lower case, every other character a space."""
    return _NOT_ALNUM.sub(" ", plain(text)).strip()


def _is_identifier(token: str) -> bool:
    return any(c.isdigit() for c in token) or len(re.findall(r"[-./:_]", token)) >= 2


def identifiers(text: str) -> list[str]:
    """Identifiers in a text, normalized (`cve-2024-3094`)."""
    found = (m.group(0).strip(".:/-_") for m in _IDENTIFIER.finditer(plain(text)))
    return list(dict.fromkeys(t for t in found if _is_identifier(t)))


def terms(query: str, limit=16) -> list[str]:
    """Meaningful words of a text, without accents and stopwords."""
    words = _WORD.findall(plain(query))
    return list(dict.fromkeys(w for w in words if w not in _STOP))[:limit]


def query_terms(query: str, limit=16) -> list[tuple[str, ...]]:
    """Terms of a question for the text index: each identifier is one phrase (its parts in order,
    single digits included), the other words are single terms."""
    text = plain(query)
    phrases = []
    for identifier in identifiers(text):
        phrases.append(tuple(index_text(identifier).split()))
        text = text.replace(identifier, " ")
    words = [(w,) for w in terms(text, limit=limit)]
    return list(dict.fromkeys([*phrases, *words]))[:limit]


def fts_query(query: str) -> str | None:
    """FTS5 `OR` of quoted terms and phrases: user text never becomes query syntax."""
    found = query_terms(query)
    return " OR ".join('"' + " ".join(term) + '"' for term in found) if found else None


def ts_query(query: str) -> str | None:
    """PostgreSQL `to_tsquery` text: `|` of terms, phrases with `<->`. Parts are `[a-z0-9]+` only."""
    found = query_terms(query)
    if not found:
        return None
    return " | ".join(term[0] if len(term) == 1 else "(" + " <-> ".join(term) + ")" for term in found)


def rrf(
    *rankings: list, k: int = RRF_K, weights: tuple[float, ...] | None = None
) -> list[tuple[object, float]]:
    """(Weighted) reciprocal rank fusion of ranked lists of ids."""
    scores: dict = {}
    for index, ranking in enumerate(rankings):
        weight = weights[index] if weights else 1.0
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + weight / (k + rank)
    return sorted(scores.items(), key=lambda pair: (-pair[1], str(pair[0])))


def fusion_weights(query: str) -> tuple[float, float]:
    """(text, vector) weights: an identifier in the question makes the exact match the stronger
    evidence; otherwise both count the same."""
    return (2.0, 1.0) if identifiers(query) else (1.0, 1.0)


def snippet(text: str, query: str, width=240) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    lowered = plain(flat)
    needles = [*identifiers(query), *terms(query)]
    positions = [lowered.find(t) for t in needles if lowered.find(t) >= 0]
    start = max(0, min(positions) - width // 4) if positions else 0
    piece = flat[start : start + width]
    return ("…" if start else "") + piece + ("…" if start + width < len(flat) else "")


def field_score(query: str, fields: list[tuple[str, float]]) -> float:
    """How well weighted fields (title, description, summary, headings) cover a question's words
    and identifiers: the global questions of `browse` rank documents, not blocks."""
    wanted = {*terms(query, limit=32), *identifiers(query)}
    if not wanted:
        return 0.0
    score = 0.0
    for text, weight in fields:
        score += weight * len(wanted & {*terms(text, limit=4000), *identifiers(text)})
    return score / len(wanted)
