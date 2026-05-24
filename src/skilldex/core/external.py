"""External plugin + skill catalog.

Two sources:

1. **Local marketplaces** — ``~/.claude/plugins/marketplaces/<mkt>/``. No network.
2. **ClawHub** (https://clawhub.ai) — public registry with real popularity signals
   (downloads, stars, installs, trending). Hits ``/api/v1/search`` and
   ``/api/v1/skills/{slug}``. Results are cached in-memory for 10 minutes so a
   dashboard refresh doesn't spam the API.
"""
from __future__ import annotations

import hashlib
import json
import ssl
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


def _ssl_context() -> ssl.SSLContext:
    """SSL context that works on macOS framework Python (which lacks system CA roots).

    Uses certifi's bundled CA chain so HTTPS calls to clawhub.ai succeed even on
    machines where ``/etc/ssl/cert.pem`` isn't visible to Python.
    """
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


_SSL_CTX = _ssl_context()

from skilldex.core.config import Config
from skilldex.core.db import session
from skilldex.core.embed import Embedder, get_embedder


@dataclass(frozen=True)
class ExternalPlugin:
    name: str
    description: str
    marketplace: str
    category: str | None
    homepage: str | None
    source_url: str | None

    @property
    def id(self) -> str:
        return f"{self.marketplace}/{self.name}"

    @property
    def content_hash(self) -> str:
        h = hashlib.blake2b(
            f"{self.name}\0{self.description or ''}\0{self.category or ''}".encode(),
            digest_size=8,
        )
        return h.hexdigest()

    @property
    def search_text(self) -> str:
        parts = [self.name, self.description or ""]
        if self.category:
            parts.append(self.category)
        return "\n".join(parts)

    @property
    def install_cmd(self) -> str:
        return f"/plugin install {self.name}@{self.marketplace}"


@dataclass
class DiscoverResult:
    """A ranked external recommendation."""

    plugin: ExternalPlugin
    score: float
    reason: str


# ---------- catalog readers -------------------------------------------------


def _load_marketplace(mp_dir: Path) -> list[ExternalPlugin]:
    """Parse one marketplace.json. Silent on failure — missing or malformed = empty."""
    mf = mp_dir / ".claude-plugin" / "marketplace.json"
    if not mf.exists():
        return []
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
    except Exception:
        return []

    out: list[ExternalPlugin] = []
    marketplace_label = mp_dir.name.strip()
    for p in data.get("plugins", []):
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()
        if not name:
            continue
        source = p.get("source")
        src_url = (
            source.get("url") if isinstance(source, dict) and source.get("source") == "url" else None
        )
        out.append(
            ExternalPlugin(
                name=name,
                description=(p.get("description") or "").strip(),
                marketplace=marketplace_label,
                category=(p.get("category") or None),
                homepage=(p.get("homepage") or None),
                source_url=src_url,
            )
        )
    return out


def load_catalog(cfg: Config) -> list[ExternalPlugin]:
    """Every plugin listed across every marketplace on this machine."""
    root = cfg.claude_home / "plugins" / "marketplaces"
    if not root.exists():
        return []
    catalog: list[ExternalPlugin] = []
    seen_ids: set[str] = set()
    for mp_dir in sorted(root.iterdir()):
        if not mp_dir.is_dir():
            continue
        for p in _load_marketplace(mp_dir):
            if p.id in seen_ids:
                continue
            seen_ids.add(p.id)
            catalog.append(p)
    return catalog


def load_installed_ids(cfg: Config) -> set[str]:
    """IDs (``<name>@<marketplace>``) the user has installed."""
    p = cfg.claude_home / "plugins" / "installed_plugins.json"
    if not p.exists():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return set()

    if isinstance(data, dict):
        plugins = data.get("plugins")
        if isinstance(plugins, dict):
            return set(plugins.keys())  # keys already "<name>@<marketplace>"
    return set()


def available(cfg: Config) -> list[ExternalPlugin]:
    """Plugins that show up in marketplaces but aren't installed yet."""
    installed = load_installed_ids(cfg)
    # Also shape them as `<marketplace>/<name>` to compare against id form
    # installed keys look like "skill-creator@claude-plugins-official"
    installed_pairs: set[tuple[str, str]] = set()
    for key in installed:
        if "@" in key:
            name, _, mkt = key.partition("@")
            installed_pairs.add((mkt.strip(), name.strip()))

    out = []
    for p in load_catalog(cfg):
        if (p.marketplace, p.name) in installed_pairs:
            continue
        out.append(p)
    return out


# ---------- embedding cache -------------------------------------------------


_EXTERNAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS external_embeddings (
    plugin_id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    vector BLOB NOT NULL,
    model TEXT NOT NULL
);
"""


def _pack(v: np.ndarray) -> bytes:
    return v.astype(np.float32).tobytes()


def _unpack(raw: bytes, dim: int) -> np.ndarray:
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, dim)[0]


def ensure_external_table(db_path: Path) -> None:
    with session(db_path) as conn:
        conn.execute(_EXTERNAL_SCHEMA)


def index_external(
    db_path: Path,
    plugins: list[ExternalPlugin],
    embedder: Embedder | None = None,
) -> int:
    """Embed any plugin whose hash isn't cached. Returns new-embedding count."""
    ensure_external_table(db_path)
    embedder = embedder or get_embedder()
    with session(db_path) as conn:
        cached = {
            row["plugin_id"]: row["content_hash"]
            for row in conn.execute(
                "SELECT plugin_id, content_hash FROM external_embeddings"
            ).fetchall()
        }
    to_embed = [p for p in plugins if cached.get(p.id) != p.content_hash]
    if not to_embed:
        return 0
    vectors = embedder.embed([p.search_text for p in to_embed])
    with session(db_path) as conn:
        for p, v in zip(to_embed, vectors):
            conn.execute(
                "INSERT OR REPLACE INTO external_embeddings"
                "(plugin_id, content_hash, vector, model) VALUES (?,?,?,?)",
                (p.id, p.content_hash, _pack(v), embedder.name),
            )
    return len(to_embed)


def load_external_vectors(db_path: Path) -> dict[str, np.ndarray]:
    ensure_external_table(db_path)
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT plugin_id, vector FROM external_embeddings"
        ).fetchall()
    out: dict[str, np.ndarray] = {}
    for r in rows:
        raw = r["vector"]
        out[r["plugin_id"]] = np.frombuffer(raw, dtype=np.float32)
    return out


# ---------- recommendation --------------------------------------------------


def _reason_for(p: ExternalPlugin, score: float, user_topics: list[str]) -> str:
    """A short human-readable 'why this is recommended' line."""
    bits: list[str] = []
    if p.category:
        bits.append(f"{p.category} plugin")
    if user_topics:
        topic = user_topics[0]
        bits.append(f"similar to skills you use for {topic}")
    elif score > 0.3:
        bits.append("strong match to your library")
    else:
        bits.append("popular in the marketplace")
    return " · ".join(bits)


def recommend(
    cfg: Config,
    user_interest_texts: list[str],
    k: int = 6,
    user_topics: list[str] | None = None,
    embedder: Embedder | None = None,
) -> list[DiscoverResult]:
    """Rank uninstalled marketplace plugins by semantic match to the user's interests.

    ``user_interest_texts`` is a short list of search-text snippets from the user's
    top-used skills. We average their embeddings to form an "interest vector" and
    cosine-rank candidates.
    """
    embedder = embedder or get_embedder()
    candidates = available(cfg)
    if not candidates:
        return []

    # Ensure embeddings are cached; compute the ones that aren't.
    index_external(cfg.db_path, candidates, embedder=embedder)
    cached = load_external_vectors(cfg.db_path)

    # Build interest vector
    if user_interest_texts:
        uvec = embedder.embed(user_interest_texts).mean(axis=0)
        norm = np.linalg.norm(uvec) or 1.0
        uvec = uvec / norm
    else:
        # No usage yet — fall back to a generic "Claude Code skill" query.
        uvec = embedder.embed(["agentic skill for claude code"])[0]

    scored: list[tuple[ExternalPlugin, float]] = []
    missing: list[ExternalPlugin] = []
    for p in candidates:
        vec = cached.get(p.id)
        if vec is None:
            missing.append(p)
            continue
        score = float(np.dot(uvec, vec))
        scored.append((p, score))

    # Embed missing in one shot (shouldn't happen after index_external, but defensive)
    if missing:
        vectors = embedder.embed([m.search_text for m in missing])
        for m, v in zip(missing, vectors):
            scored.append((m, float(np.dot(uvec, v))))

    scored.sort(key=lambda x: -x[1])
    topics = user_topics or []
    return [
        DiscoverResult(plugin=p, score=s, reason=_reason_for(p, s, topics))
        for p, s in scored[:k]
    ]


# ---------- ClawHub adapter -------------------------------------------------

CLAWHUB_BASE = "https://clawhub.ai/api/v1"
_UA = "skilldex/0.1 (+https://github.com/MinuteMighty/skilldex)"


@dataclass(frozen=True)
class ClawhubHit:
    slug: str
    display_name: str
    summary: str
    score: float
    updated_at_ms: int
    stats: dict[str, int] = field(default_factory=dict)

    @property
    def homepage(self) -> str:
        return f"https://clawhub.ai/skills/{self.slug}"

    @property
    def install_cmd(self) -> str:
        return f"clawhub install {self.slug}"

    @property
    def downloads(self) -> int:
        return int(self.stats.get("downloads", 0))

    @property
    def stars(self) -> int:
        return int(self.stats.get("stars", 0))

    @property
    def installs(self) -> int:
        return int(self.stats.get("installsAllTime", self.stats.get("installsCurrent", 0)))


# Simple process-local TTL cache keyed by (endpoint, params tuple).
_CACHE: dict[tuple, tuple[float, Any]] = {}
_CACHE_TTL_SECONDS = 600  # 10 minutes


def _cached_get(url: str, timeout: float = 5.0) -> Any | None:
    """GET a JSON endpoint with a 10-min in-memory cache and graceful failure."""
    now = time.time()
    hit = _CACHE.get(url)
    if hit and now - hit[0] < _CACHE_TTL_SECONDS:
        return hit[1]
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as r:
            data = json.load(r)
    except Exception:
        # Cache the failure briefly so we don't retry on every request.
        _CACHE[url] = (now, None)
        return None
    _CACHE[url] = (now, data)
    return data


def clawhub_search(query: str, limit: int = 10) -> list[ClawhubHit]:
    """Hit ClawHub's public ``/api/v1/search``. Returns [] on failure."""
    qs = urllib.parse.urlencode(
        {"q": query or "agentic skill", "limit": str(limit), "nonSuspiciousOnly": "true"}
    )
    data = _cached_get(f"{CLAWHUB_BASE}/search?{qs}")
    if not isinstance(data, dict):
        return []
    out: list[ClawhubHit] = []
    for r in data.get("results", []):
        slug = r.get("slug")
        if not slug:
            continue
        out.append(
            ClawhubHit(
                slug=str(slug),
                display_name=str(r.get("displayName") or slug),
                summary=str(r.get("summary") or ""),
                score=float(r.get("score") or 0.0),
                updated_at_ms=int(r.get("updatedAt") or 0),
            )
        )
    return out


def clawhub_detail(slug: str) -> dict | None:
    """Fetch a single skill's stats (downloads, stars, installs). None on failure."""
    data = _cached_get(f"{CLAWHUB_BASE}/skills/{urllib.parse.quote(slug)}")
    if not isinstance(data, dict):
        return None
    return data


def clawhub_enrich(hits: list[ClawhubHit], max_details: int = 6) -> list[ClawhubHit]:
    """Fetch detail stats for the top ``max_details`` hits.

    One HTTP call per skill is expensive, so only enrich the visible window.
    """
    out: list[ClawhubHit] = []
    for i, hit in enumerate(hits):
        if i >= max_details:
            out.append(hit)
            continue
        detail = clawhub_detail(hit.slug)
        if detail and isinstance(detail.get("skill"), dict):
            stats = detail["skill"].get("stats") or {}
            out.append(
                ClawhubHit(
                    slug=hit.slug,
                    display_name=hit.display_name,
                    summary=hit.summary,
                    score=hit.score,
                    updated_at_ms=hit.updated_at_ms,
                    stats={k: int(v) for k, v in stats.items() if isinstance(v, int)},
                )
            )
        else:
            out.append(hit)
    return out


def clawhub_recommend(
    user_interest_texts: list[str],
    k: int = 6,
    enrich: bool = True,
) -> list[ClawhubHit]:
    """Use the user's top-used skills as a ClawHub search query.

    ClawHub's own search already combines embedding similarity with a popularity
    prior, so we only need to form a decent query string — no client-side
    re-ranking required.
    """
    if user_interest_texts:
        query = "  ".join(user_interest_texts[:3])
    else:
        query = "agentic skill for claude code"
    hits = clawhub_search(query=query, limit=k)
    if enrich:
        hits = clawhub_enrich(hits, max_details=k)
    return hits
