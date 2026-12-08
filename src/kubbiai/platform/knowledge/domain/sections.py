"""Structure of a document (ADR 0003): outline, sections with path and anchor, and blocks with a
context header. Cuts follow the structure; a table up to the block size goes whole, a larger one is
split by rows with its header repeated; long sections become overlapping blocks."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

BLOCK_TOKENS = 380
OVERLAP_TOKENS = 60
PATH_SEPARATOR = " › "
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")


def tokens(text: str) -> int:
    """A cheap estimate (words × 1.3), stable across runs."""
    return int(len(text.split()) * 1.3) + 1


def slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or "secao"


@dataclass
class Section:
    path: str
    anchor: str
    level: int
    text: str

    @property
    def tokens(self) -> int:
        return tokens(self.text)


@dataclass
class Block:
    section: int
    context_header: str
    text: str
    # Where the block is (path, part, document), without the sentence: a generated sentence
    # replaces the heuristic one after it.
    place: str = ""
    # `heuristic` (path + first sentence of the section) or `generated` (by the model, optional).
    context_source: str = "heuristic"


def sections(markdown: str, title: str) -> list[Section]:
    """Sections by heading; the document title is the root of every path. Fenced code is not parsed
    for headings."""
    stack: list[tuple[int, str]] = []
    result: list[Section] = []
    anchors: dict[str, int] = {}
    current = Section(title, slug(title), 0, "")
    fenced = False
    lines: list[str] = []

    def close():
        current.text = "\n".join(lines).strip()
        if current.text or current.level:
            result.append(current)

    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        found = None if fenced else _HEADING.match(line)
        if found is None:
            lines.append(line)
            continue
        close()
        level, heading = len(found[1]), found[2].strip()
        if level == 1 and not stack and not result and heading.strip() == title.strip():
            current, lines = Section(title, slug(title), 0, ""), []
            continue
        stack = [s for s in stack if s[0] < level] + [(level, heading)]
        base = slug(heading)
        anchors[base] = anchors.get(base, 0) + 1
        anchor = base if anchors[base] == 1 else f"{base}-{anchors[base]}"
        current = Section(PATH_SEPARATOR.join([title, *(h for _, h in stack)]), anchor, level, "")
        lines = [line]
    close()
    return result


def outline(found: list[Section]) -> list[dict]:
    return [{"path": s.path, "anchor": s.anchor, "level": s.level} for s in found]


def _split_table(table: str) -> list[str]:
    """A table larger than a block, cut between rows; every part repeats the header row (and the
    separator row under it)."""
    lines = table.split("\n")
    head = lines[:2] if len(lines) > 1 and re.fullmatch(r"\|?[\s:|-]+\|?", lines[1].strip()) else lines[:1]
    parts, current = [], []
    budget = BLOCK_TOKENS - tokens("\n".join(head))
    for line in lines[len(head) :]:
        if current and tokens("\n".join([*current, line])) > budget:
            parts.append("\n".join([*head, *current]))
            current = []
        current.append(line)
    if current or not parts:
        parts.append("\n".join([*head, *current]))
    return parts


def _pieces(text: str) -> list[str]:
    """Paragraphs, keeping each table (consecutive `|` lines) and fenced block whole; a table larger
    than a block is split by rows."""
    pieces, current, kind = [], [], None
    fenced = False

    def flush():
        if not current:
            return
        piece = "\n".join(current)
        pieces.extend(_split_table(piece) if kind == "table" and tokens(piece) > BLOCK_TOKENS else [piece])

    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            current.append(line)
            kind = "code"
            continue
        if fenced:
            current.append(line)
            continue
        line_kind = "table" if line.lstrip().startswith("|") else ("blank" if not line.strip() else "text")
        if line_kind == "blank" or (kind == "table") != (line_kind == "table"):
            flush()
            current, kind = (
                ([] if line_kind == "blank" else [line]),
                (None if line_kind == "blank" else line_kind),
            )
            continue
        current.append(line)
        kind = line_kind
    flush()
    return [p for p in pieces if p.strip()]


def _overlap(piece: str) -> list[str]:
    """What the next block repeats of the previous one: the last paragraph, or its last words
    when it is long. Tables, code and headings are not repeated."""
    if piece.lstrip().startswith(("|", "```", "#")):
        return []
    if tokens(piece) <= OVERLAP_TOKENS:
        return [piece]
    return ["… " + " ".join(piece.split()[-int(OVERLAP_TOKENS / 1.3) :])]


def _sentences(text: str) -> list[str]:
    """Prose of a section (no headings, tables or code fences), sentence by sentence."""
    prose = " ".join(line for line in text.splitlines() if not line.lstrip().startswith(("#", "|", "```")))
    prose = re.sub(r"\s+", " ", prose).strip()
    return [s for s in re.split(r"(?<=[.!?])\s", prose) if s] if prose else []


def first_sentence(text: str, limit=180) -> str:
    found = _sentences(text)
    return found[0][:limit] if found else ""


def place(title: str, kind: str, section: Section, part: int, parts: int) -> str:
    where = f" (parte {part} de {parts})" if parts > 1 else ""
    return f"{section.path}{where}. Trecho de “{title}” ({kind})."


def context_header(title: str, kind: str, section: Section, about: str, part: int, parts: int) -> str:
    """Path plus one sentence that places the block (contextual retrieval): the first sentence of
    the block's own section, or of the document when the section has no prose."""
    where = place(title, kind, section, part, parts)
    return f"{where} {about}" if about else where


def summary(found: list[Section], limit_words=60) -> str:
    """A short heuristic summary: the opening sentences of the document, up to `limit_words`."""
    words: list[str] = []
    for section in found:
        for sentence in _sentences(section.text):
            words += sentence.split()
            if len(words) >= limit_words // 2:
                return " ".join(words[:limit_words])
    return " ".join(words[:limit_words])


def blocks(found: list[Section], title: str, kind: str) -> list[Block]:
    opening = next((first_sentence(s.text) for s in found if first_sentence(s.text)), "")
    result = []
    for index, section in enumerate(found):
        about = first_sentence(section.text) or opening
        groups, current, size = [], [], 0
        for piece in _pieces(section.text) or [section.path]:
            piece_tokens = tokens(piece)
            # A heading alone never makes a block: it stays with what follows it.
            if current and size + piece_tokens > BLOCK_TOKENS and not all(p.startswith("#") for p in current):
                groups.append(current)
                carry = _overlap(current[-1])
                current, size = carry, sum(tokens(p) for p in carry)
            current.append(piece)
            size += piece_tokens
        groups.append(current)
        for part, group in enumerate(groups, start=1):
            result.append(
                Block(
                    index,
                    context_header(title, kind, section, about, part, len(groups)),
                    "\n\n".join(group),
                    place(title, kind, section, part, len(groups)),
                )
            )
    return result
