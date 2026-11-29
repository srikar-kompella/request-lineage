"""Text similarity for scoring: Levenshtein edit similarity and embedding cosine.

levenshtein() is Hyyro's bit-parallel algorithm over characters (exact, fast in pure
Python because Python integers are arbitrary width). FakeEmbedder is the local
hash-based stand-in; BgeEmbedder (bge-base-en-v1.5 at the pinned revision) is for
the real run and imports sentence-transformers lazily.
"""
from __future__ import annotations

import numpy as np

from shim.retrieval import HashEmbedder


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    m = len(b)
    if m == 0:
        return len(a)
    full = (1 << m) - 1
    last = 1 << (m - 1)
    peq: dict[str, int] = {}
    for i, ch in enumerate(b):
        peq[ch] = peq.get(ch, 0) | (1 << i)
    pv, mv, score = full, 0, m
    for ch in a:
        eq = peq.get(ch, 0)
        xv = eq | mv
        xh = ((((eq & pv) + pv) & full) ^ pv) | eq
        ph = (mv | ~(xh | pv)) & full
        mh = pv & xh
        if ph & last:
            score += 1
        elif mh & last:
            score -= 1
        ph = ((ph << 1) | 1) & full
        mh = (mh << 1) & full
        pv = (mh | ~(xv | ph)) & full
        mv = ph & xv
    return score


def edit_similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return 1.0 - levenshtein(a, b) / max(len(a), len(b))


class FakeEmbedder(HashEmbedder):
    name = "hash-bow-256 (local stand-in)"


class BgeEmbedder:
    def __init__(self, repo: str, revision: str):
        from sentence_transformers import SentenceTransformer  # real run only
        self.name = f"{repo}@{revision}"
        from shim.retrieval import load_pinned
        self.model = load_pinned(SentenceTransformer, repo, revision)

    def embed(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        return np.asarray(self.model.encode(texts, normalize_embeddings=True, batch_size=64), dtype=np.float32)


def make_scoring_embedder(name: str):
    if name == "fake":
        return FakeEmbedder()
    if name == "bge":
        from common.constants import EMBEDDER_SCORING
        return BgeEmbedder(*EMBEDDER_SCORING)
    raise ValueError(name)


def cosines(emb, pairs: list[tuple[str, str]]) -> list[float]:
    if not pairs:
        return []
    a = emb.embed([p[0] for p in pairs])
    b = emb.embed([p[1] for p in pairs])
    return [round(float(x), 6) for x in np.sum(a * b, axis=1)]
