"""Pinned artifact stores: models, templates, corpus, tool tables, guardrail rulesets.

Layout under <run>/stores/:
  models.json                         {"models": {key: {repo, revision, kwargs}}, "aliases": {alias: key}}
  templates/<id>/<version>.txt        template text; templates/aliases.json {"prod": {id: version}}
  corpus/<version>/passages.jsonl     {"id", "text"}; corpus/<version>/embeddings.npy (+ ids order)
  corpus/aliases.json                 {"current": version}; corpus/manifest.json (corpus id, embedder)
  tools/catalog/<version>.json        versioned lookup table; tools/catalog/aliases.json
  tools/stock/live.json               live lookup table (no version; mutated between capture and replay)
  guardrail/<version>.json            output guardrail ruleset
Replay reads stores; it never reads raw/.
"""
from __future__ import annotations

import json
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from common.util import read_json


# lru_cache does not stop 16 capture threads from each parsing the corpus when they
# all miss at once. One lock around the corpus loaders: the first thread loads, the others wait and
# then read the cache. Reentrant, because one loader may call another. Results are unchanged.
_CORPUS_LOCK = threading.RLock()


class Stores:
    def __init__(self, stores_dir: str | Path):
        self.root = Path(stores_dir)

    # ---------------------------------------------------------------- models
    @lru_cache(maxsize=None)
    def _models(self) -> dict:
        return read_json(self.root / "models.json")

    def model_by_alias(self, alias: str) -> dict:
        m = self._models()
        key = m["aliases"][alias]
        return dict(m["models"][key], key=key)

    def model_by_revision(self, repo: str, revision: str) -> dict:
        for key, ent in self._models()["models"].items():
            if ent["repo"] == repo and ent["revision"] == revision:
                return dict(ent, key=key)
        raise KeyError(f"no model {repo}@{revision} in store")

    # ---------------------------------------------------------------- templates
    def template(self, tid: str, version: str) -> str:
        return (self.root / "templates" / tid / f"{version}.txt").read_text(encoding="utf-8")

    def template_alias(self, tid: str, alias: str = "prod") -> str:
        return read_json(self.root / "templates" / "aliases.json")[alias][tid]

    # ---------------------------------------------------------------- corpus
    @lru_cache(maxsize=None)
    def corpus_manifest(self) -> dict:
        return read_json(self.root / "corpus" / "manifest.json")

    def corpus_alias(self, alias: str = "current") -> str:
        return read_json(self.root / "corpus" / "aliases.json")[alias]

    def _corpus(self, version: str) -> dict[str, str]:
        with _CORPUS_LOCK:
            return self._corpus_load(version)

    @lru_cache(maxsize=None)
    def _corpus_load(self, version: str) -> dict[str, str]:
        out = {}
        with (self.root / "corpus" / version / "passages.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    d = json.loads(line)
                    out[d["id"]] = d["text"]
        return out

    def passages(self, version: str, ids: list[str]) -> list[str | None]:
        """Texts by id at a corpus version; None where the id was deleted."""
        c = self._corpus(version)
        return [c.get(i) for i in ids]

    def corpus_index(self, version: str):
        with _CORPUS_LOCK:
            return self._corpus_index_load(version)

    @lru_cache(maxsize=None)
    def _corpus_index_load(self, version: str):
        from shim.retrieval import ExactIndex
        d = self.root / "corpus" / version
        ids = json.loads((d / "embedding_ids.json").read_text(encoding="utf-8"))
        return ExactIndex(ids, np.load(d / "embeddings.npy"))

    # ---------------------------------------------------------------- tools
    @lru_cache(maxsize=None)
    def catalog(self, version: str) -> dict:
        return read_json(self.root / "tools" / "catalog" / f"{version}.json")

    def catalog_alias(self, alias: str = "current") -> str:
        return read_json(self.root / "tools" / "catalog" / "aliases.json")[alias]

    def stock_live(self) -> dict:
        # Read on every call: this table has no version and is mutated between stages.
        return read_json(self.root / "tools" / "stock" / "live.json")

    # ---------------------------------------------------------------- guardrail
    @lru_cache(maxsize=None)
    def guardrail(self, version: str) -> dict:
        return read_json(self.root / "guardrail" / f"{version}.json")

    def guardrail_current(self) -> str:
        return read_json(self.root / "guardrail" / "aliases.json")["current"]
