"""Embedding backends.

Two backends, selected at runtime:

- ``sentence-transformers`` (``all-MiniLM-L6-v2``, 384-dim) when installed.
- ``hash`` — a deterministic bag-of-words hashing embedder used as a fallback so the MVP
  runs without downloading a model. Quality is lower but ranking is still useful for
  keyword-ish queries.

The backend is chosen transparently unless overridden via SKILLDEX_EMBED=hash|st.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from typing import Protocol

import numpy as np

_TOKEN = re.compile(r"[a-zA-Z0-9_]+")


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> np.ndarray: ...


@dataclass
class HashEmbedder:
    """Cheap deterministic embedder: L2-normalized hashed bag of tokens + bigrams."""

    dim: int = 256
    name: str = "hash-v1"

    def _vectorize(self, text: str) -> np.ndarray:
        tokens = [t.lower() for t in _TOKEN.findall(text)]
        if not tokens:
            return np.zeros(self.dim, dtype=np.float32)
        vec = np.zeros(self.dim, dtype=np.float32)
        features = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
        for feat in features:
            h = int.from_bytes(
                hashlib.blake2b(feat.encode(), digest_size=8).digest(), "big", signed=False
            )
            idx = h % self.dim
            sign = 1.0 if (h >> 63) & 1 else -1.0
            vec[idx] += sign
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec /= norm
        return vec

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.vstack([self._vectorize(t) for t in texts]) if texts else np.zeros((0, self.dim))


class SentenceTransformerEmbedder:
    name: str = "st-all-MiniLM-L6-v2"

    def __init__(self) -> None:
        from sentence_transformers import SentenceTransformer  # type: ignore

        self._model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
        self.dim: int = int(self._model.get_sentence_embedding_dimension())

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        arr = self._model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(arr, dtype=np.float32)


def get_embedder() -> Embedder:
    choice = (os.environ.get("SKILLDEX_EMBED") or "").lower()
    if choice == "hash":
        return HashEmbedder()
    if choice in ("st", "sentence-transformers"):
        return SentenceTransformerEmbedder()
    try:
        return SentenceTransformerEmbedder()
    except Exception:
        return HashEmbedder()
