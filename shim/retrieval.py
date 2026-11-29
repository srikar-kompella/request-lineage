"""Embedders and the exact top-k index (PREREGISTRATION section 3: bge-small, exact, top 3).

HashEmbedder is the local stand-in. BgeEmbedder runs only
on the GPU path; it imports sentence-transformers lazily so no test needs it.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading

import numpy as np

_WORD = re.compile(r"[a-z0-9]+")


def load_pinned(cls, repo: str, revision: str, **kw):
    """Load from the local Hugging Face cache only. `prepare` downloads every pinned snapshot, so a
    worker never needs the Hub: when 16 threads each load this model online, unauthenticated Hub
    calls are throttled and the load can hang. Falls back to an online load
    only if this library version has no local_files_only argument or the snapshot is missing.
    Outside the prepare job the containers run with HF_HUB_OFFLINE=1, so that fallback
    fails at once; the error then says what is missing and which job puts it there."""
    try:
        return cls(repo, revision=revision, local_files_only=True, **kw)
    except TypeError:
        return cls(repo, revision=revision, **kw)
    except Exception as exc:
        print(f"[embedder] local load of {repo}@{revision} failed ({type(exc).__name__}: {str(exc)[:200]}); "
              f"loading online", flush=True)
        try:
            return cls(repo, revision=revision, **kw)
        except Exception as exc2:
            if os.environ.get("HF_HUB_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on"):
                raise RuntimeError(
                    f"{repo}@{revision} is not in the local Hugging Face cache and this container is offline "
                    f"(HF_HUB_OFFLINE=1). Only the prepare job downloads models: run it again (its done-marker "
                    f"is _driver/done/prepare.json) and check that the hf-cache volume is mounted here. "
                    f"Local load: {type(exc).__name__}: {str(exc)[:200]}. "
                    f"Online load: {type(exc2).__name__}: {str(exc2)[:200]}") from exc2
            raise


class HashEmbedder:
    name = "hash-bow-256"
    revision = "local"

    def __init__(self, dim: int = 256):
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for w in _WORD.findall(text.lower()):
            h = hashlib.sha256(w.encode()).digest()
            idx = int.from_bytes(h[:4], "big") % self.dim
            v[idx] += 1.0 if h[4] & 1 else -1.0
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else v

    def embed(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        return np.stack([self._vec(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)


class BgeEmbedder:
    """bge-small-en-v1.5 at the pinned revision. Queries carry the model card's
    retrieval instruction; passages do not."""
    QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

    def __init__(self, repo: str, revision: str, device: str | None = None):
        from sentence_transformers import SentenceTransformer  # GPU path only
        self.name, self.revision = repo, revision
        self.model = load_pinned(SentenceTransformer, repo, revision, device=device)
        self._lock = threading.Lock()

    def embed(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        if is_query:
            texts = [self.QUERY_PREFIX + t for t in texts]
        with self._lock:                 # one encode at a time: 16 capture threads share this model
            return np.asarray(self.model.encode(texts, normalize_embeddings=True, batch_size=256),
                              dtype=np.float32)


def make_embedder(name: str, revision: str):
    if name == HashEmbedder.name:
        return HashEmbedder()
    return BgeEmbedder(name, revision)


class ExactIndex:
    """Exact inner-product search over normalised vectors. Ties break on document id."""

    def __init__(self, ids: list[str], matrix: np.ndarray):
        self.ids = list(ids)
        self.matrix = np.asarray(matrix, dtype=np.float32)
        self._rank = np.arange(len(self.ids))  # ids are stored sorted, so position orders ties by id

    def search(self, qvec: np.ndarray, k: int) -> list[tuple[str, float]]:
        scores = self.matrix @ np.asarray(qvec, dtype=np.float32)
        # Round so that tiny float noise cannot reorder near-ties differently across machines.
        rounded = np.round(scores.astype(np.float64), 6)
        order = np.lexsort((self._rank, -rounded))[:k]
        return [(self.ids[i], float(rounded[i])) for i in order]
