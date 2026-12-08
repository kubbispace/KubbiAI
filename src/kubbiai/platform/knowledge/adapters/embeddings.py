"""Embeddings: deterministic feature hashing (demo, tests, and when no model is configured) and an
OpenAI-compatible `/embeddings` endpoint behind the approved proxy (`platform_embedding_*`)."""

from __future__ import annotations

import asyncio
import hashlib
import math
from pathlib import Path

import httpx

from kubbiai.platform.knowledge.domain.ranking import identifiers, terms

SUFFIXES = (
    "amentos",
    "imentos",
    "amento",
    "imento",
    "ações",
    "acoes",
    "ções",
    "coes",
    "ção",
    "cao",
    "mente",
    "idades",
    "idade",
    "ismos",
    "ismo",
    "istas",
    "ista",
    "ores",
    "ados",
    "idos",
    "ando",
    "endo",
    "indo",
    "ado",
    "ido",
    "ar",
    "er",
    "ir",
    "es",
    "as",
    "os",
    "a",
    "o",
    "e",
    "s",
)


def stem(word: str) -> str:
    for suffix in SUFFIXES:
        if len(word) - len(suffix) >= 4 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


class HashingEmbeddings:
    """Stems, stem bigrams, character 4-grams and whole identifiers hashed into a signed,
    L2-normalized vector."""

    max_words = 4000

    def __init__(self, dimensions: int = 512):
        self.dimensions = dimensions
        self.name = f"hashing-v2-{dimensions}"

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        stems = [stem(t) for t in terms(text, limit=4000)]
        features = [(s, 1.0) for s in stems]
        features += [(a + "_" + b, 0.5) for a, b in zip(stems, stems[1:], strict=False)]
        features += [(s[i : i + 4], 0.25) for s in stems if len(s) > 4 for i in range(len(s) - 3)]
        # Identifiers (CVE ids, IPs, technique ids) count as one feature each, whole.
        features += [("id:" + t, 1.0) for t in identifiers(text)]
        for feature, weight in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimensions
            vector[index] += weight if digest[4] & 1 else -weight
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


class OpenAIEmbeddings:
    def __init__(
        self, url: str, model: str, key_file: Path | None, *, max_words=5000, transport=None, verify=True
    ):
        self.url, self.name, self.key_file, self.max_words = url.rstrip("/"), model, key_file, max_words
        self.http = httpx.AsyncClient(
            transport=transport, verify=verify, timeout=httpx.Timeout(15, read=60), trust_env=False
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        headers = {}
        if self.key_file is not None:
            headers["Authorization"] = "Bearer " + (await asyncio.to_thread(self.key_file.read_text)).strip()
        result = []
        for start in range(0, len(texts), 64):
            batch = texts[start : start + 64]
            response = await self.http.post(
                self.url + "/embeddings", json={"model": self.name, "input": batch}, headers=headers
            )
            response.raise_for_status()
            data = sorted(response.json()["data"], key=lambda item: item["index"])
            for item in data:
                vector = [float(v) for v in item["embedding"]]
                norm = math.sqrt(sum(v * v for v in vector)) or 1.0
                result.append([v / norm for v in vector])
        return result

    async def aclose(self):
        await self.http.aclose()
