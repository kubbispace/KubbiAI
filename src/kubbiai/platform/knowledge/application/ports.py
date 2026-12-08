"""Ports of the knowledge context: object storage, embeddings, the search index, document
conversion, block contextualization and the identity directory."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class ObjectStorage(Protocol):
    """Original files (local disk in the demo and tests; S3 behind the same port in production)."""

    def put(self, key: str, content: bytes) -> None: ...

    def get(self, key: str) -> bytes: ...


class Embeddings(Protocol):
    name: str
    # Longest input the model takes, in words; longer blocks are clipped (with a warning).
    max_words: int

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class SearchIndex(Protocol):
    """Text and vector search over `searchable` blocks that match every token group
    (`[("acl", principals), ("facets", [...]), …]`) before ranking. Returns block ids, best first."""

    vectors: bool

    def text(self, query: str, groups: list[tuple[str, list[str]]], limit: int) -> list[int]: ...

    def vector(
        self, vector: list[float], model: str, groups, limit: int, floor: float = 0.0
    ) -> list[int]: ...

    def missing(self, model: str, limit: int) -> list[dict]: ...


@dataclass
class Converted:
    markdown: str
    warnings: list[str] = field(default_factory=list)
    # Which converter produced it (`docling`, `pypdf`, `python-docx`), for `Version.pipeline`.
    converter: str = ""


class DocumentConverter(Protocol):
    """PDF and DOCX to Markdown. Docling Serve (layout, tables, OCR) when configured; the local
    pypdf/python-docx conversion otherwise, which does not rebuild PDF tables nor read scans."""

    async def convert(self, content: bytes, media_type: str, title: str, filename: str) -> Converted: ...


class Contextualizer(Protocol):
    """Optional model-written context: a sentence that places each block in its document, and a
    short summary of the version. `None` keeps the heuristic."""

    name: str

    async def summary(self, markdown: str, title: str) -> str | None: ...

    async def contexts(self, markdown: str, blocks: list[str]) -> list[str | None]: ...


class Teams(Protocol):
    """Identity: a team, its members by role, and the directory of people (name, login, photo)."""

    def team(self, team_id) -> dict | None: ...

    def team_subjects(self, team_id, roles) -> list[str]: ...

    def directory(self): ...
