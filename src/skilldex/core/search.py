"""Semantic search over cached skill embeddings."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from skilldex.core.db import session
from skilldex.core.embed import Embedder, get_embedder
from skilldex.core.models import Skill


@dataclass
class SearchHit:
    skill_id: str
    score: float


def _pack(vec: np.ndarray) -> bytes:
    return vec.astype(np.float32).tobytes()


def _unpack(raw: bytes, dim: int) -> np.ndarray:
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, dim)[0]


def build_index(
    db_path: Path,
    skills: list[Skill],
    embedder: Embedder | None = None,
) -> int:
    """Embed any skill whose content_hash doesn't already have a cached embedding.

    Returns number of new embeddings computed.
    """
    embedder = embedder or get_embedder()
    to_embed: list[Skill] = []
    with session(db_path) as conn:
        cur = conn.execute("SELECT skill_id, content_hash FROM embeddings")
        cached = {row["skill_id"]: row["content_hash"] for row in cur.fetchall()}
    for s in skills:
        if cached.get(s.id) != s.content_hash:
            to_embed.append(s)

    if not to_embed:
        return 0

    vectors = embedder.embed([s.search_text for s in to_embed])
    with session(db_path) as conn:
        for skill, vec in zip(to_embed, vectors):
            conn.execute(
                "INSERT OR REPLACE INTO embeddings(skill_id, content_hash, vector, model)"
                " VALUES (?, ?, ?, ?)",
                (skill.id, skill.content_hash, _pack(vec), embedder.name),
            )
    return len(to_embed)


def search(
    db_path: Path,
    query: str,
    k: int = 10,
    embedder: Embedder | None = None,
    restrict_to: set[str] | None = None,
) -> list[SearchHit]:
    embedder = embedder or get_embedder()
    if not query.strip():
        return []
    q_vec = embedder.embed([query])[0]
    dim = q_vec.shape[0]

    with session(db_path) as conn:
        rows: list[sqlite3.Row] = conn.execute(
            "SELECT skill_id, vector FROM embeddings"
        ).fetchall()

    hits: list[SearchHit] = []
    for row in rows:
        if restrict_to is not None and row["skill_id"] not in restrict_to:
            continue
        vec = _unpack(row["vector"], dim)
        score = float(np.dot(q_vec, vec))
        hits.append(SearchHit(skill_id=row["skill_id"], score=score))

    hits.sort(key=lambda h: h.score, reverse=True)
    return hits[:k]
