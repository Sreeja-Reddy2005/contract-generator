"""Local embedding provider — no OpenAI required (dev / quota fallback)."""

from __future__ import annotations

import hashlib
import re
from typing import Protocol


class EmbeddingProvider(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class LocalHashEmbeddings:
    """
    Deterministic local embeddings using hashed token buckets.
    Good enough for dev/demo when OpenAI quota is unavailable.
    """

    def __init__(self, dimensions: int = 384):
        self.dimensions = dimensions

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = _tokenize(text)
        if not tokens:
            return vec

        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            for i in range(0, min(len(digest), 8), 2):
                idx = int.from_bytes(digest[i : i + 2], "big") % self.dimensions
                sign = 1.0 if digest[i] % 2 == 0 else -1.0
                vec[idx] += sign

        # Bigrams for slightly better semantic overlap
        for a, b in zip(tokens, tokens[1:]):
            bigram = f"{a}_{b}"
            digest = hashlib.sha256(bigram.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:2], "big") % self.dimensions
            vec[idx] += 1.5

        norm = sum(v * v for v in vec) ** 0.5
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)
