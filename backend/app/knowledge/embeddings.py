"""Embedding providers and vector encoding for knowledge chunks.

The default provider is a local, deterministic hashing embedder so retrieval works without
external services or API keys. Swapping in a neural model means implementing
``EmbeddingProvider`` and returning it from ``get_embedding_provider``; stored embeddings
record provider, model and dimension so mixed corpora stay traceable.
"""

from __future__ import annotations

import hashlib
import math
import sys
from array import array
from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings, get_settings
from app.knowledge.text import expand_terms

LOCAL_PROVIDER = "local-hash"
LOCAL_MODEL = "hashing-ngrams-runtime-v1"


class EmbeddingError(Exception):
    pass


class EmbeddingProvider(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class LocalHashingEmbedder:
    """Feature-hashing embedder over word tokens, synonym features and character n-grams."""

    dimension: int = 384
    provider: str = LOCAL_PROVIDER
    model: str = LOCAL_MODEL

    def _features(self, text: str) -> list[tuple[str, float]]:
        features: list[tuple[str, float]] = []
        terms = expand_terms(text)
        for term in terms:
            weight = 0.6 if term.startswith("syn:") else 1.0
            features.append((term, weight))
        for token in [t for t in {x for x in terms if x.startswith("w:")}]:
            word = token[2:]
            if len(word) >= 4:
                for i in range(len(word) - 3):
                    features.append((f"c:{word[i : i + 4]}", 0.2))
        return features

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for feature, weight in self._features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "little")
            index = value % self.dimension
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[index] += sign * weight
        norm = math.sqrt(sum(component * component for component in vector))
        if norm > 0:
            vector = [component / norm for component in vector]
        return vector

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]


def get_embedding_provider(settings: Settings | None = None) -> EmbeddingProvider:
    settings = settings or get_settings()
    name = settings.knowledge_embedding_provider.strip().lower()
    if name in {"", LOCAL_PROVIDER, "local"}:
        return LocalHashingEmbedder(dimension=settings.knowledge_embedding_dimension)
    raise EmbeddingError(
        f"Unsupported KNOWLEDGE_EMBEDDING_PROVIDER '{settings.knowledge_embedding_provider}'. "
        "Supported providers: local-hash."
    )


def encode_vector(vector: list[float]) -> bytes:
    values = array("f", vector)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def decode_vector(raw: bytes | None) -> list[float]:
    if not raw:
        return []
    values = array("f")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return list(values)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / math.sqrt(norm_a * norm_b)
