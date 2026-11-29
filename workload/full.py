"""--full sources from the pinned Hugging Face revisions (PREREGISTRATION section 3).

Written for the Modal CPU/GPU path and NOT executed locally: it needs `datasets`,
`transformers` and `sentence-transformers`, and network access to the Hub.

- plain 1,600: OpenAssistant/oasst1 @ pinned revision, train split, English root
  prompter turns (parent_id is None), at most 512 tokens under the M-det tokenizer,
  de-duplicated, ordered by message_id, then a seeded sample.
- retrieval 1,200: BeIR/nq queries @ pinned revision that have at least one positive
  qrel; corpus slice of 100,000 = gold passages of the sampled queries plus a seeded
  random fill; passage text is "title. text" when a title exists.
- embeddings: BAAI/bge-small-en-v1.5 @ pinned revision, normalised, exact index.
The qrels live in a separate repository, BeIR/nq-qrels, pinned in constants.DATASETS
(amendment A8 (1)).
"""
from __future__ import annotations

import random

from common import constants as C


def _plain(seed: int, n: int) -> list[str]:
    from datasets import load_dataset
    from transformers import AutoTokenizer
    repo, rev = C.DATASETS["oasst1"]
    mrepo, mrev, _ = C.MODELS["qwen2.5-1.5b"]
    tok = AutoTokenizer.from_pretrained(mrepo, revision=mrev)
    ds = load_dataset(repo, split="train", revision=rev)
    rows = [r for r in ds if r["role"] == "prompter" and r["lang"] == "en" and r["parent_id"] is None]
    rows.sort(key=lambda r: r["message_id"])
    seen, keep = set(), []
    for r in rows:
        t = r["text"].strip()
        if not t or t in seen:
            continue
        if len(tok(t)["input_ids"]) > 512:
            continue
        seen.add(t)
        keep.append(t)
    if len(keep) < n:
        raise RuntimeError(f"oasst1 yields {len(keep)} eligible turns, need {n}")
    return random.Random(f"oasst1|{seed}").sample(keep, n)


def _nq(seed: int, n_queries: int, n_corpus: int):
    from datasets import load_dataset
    repo, rev = C.DATASETS["nq"]
    qrepo, qrev = C.DATASETS["nq_qrels"]
    queries = load_dataset(repo, "queries", split="queries", revision=rev)
    corpus = load_dataset(repo, "corpus", split="corpus", revision=rev)
    qrels = load_dataset(qrepo, split="test", revision=qrev)
    pos: dict[str, list[str]] = {}
    for r in qrels:
        if int(r["score"]) > 0:
            pos.setdefault(str(r["query-id"]), []).append(str(r["corpus-id"]))
    qtext = {str(r["_id"]): r["text"] for r in queries}
    eligible = sorted(q for q in pos if q in qtext)
    sampled = random.Random(f"nq-queries|{seed}").sample(eligible, n_queries)
    gold = sorted({d for q in sampled for d in pos[q]})
    all_ids = [str(x) for x in corpus["_id"]]
    gold_set = set(gold)
    rest = sorted(set(all_ids) - gold_set)
    fill = random.Random(f"nq-fill|{seed}").sample(rest, n_corpus - len(gold))
    keep = gold_set | set(fill)
    passages = []
    for r in corpus:
        i = str(r["_id"])
        if i in keep:
            text = f"{r['title']}. {r['text']}" if r.get("title") else r["text"]
            passages.append({"id": i, "text": text})
    passages.sort(key=lambda d: d["id"])
    return [qtext[q] for q in sampled], passages


def load_sources(seed: int):
    from shim.retrieval import BgeEmbedder
    plain = _plain(seed, C.STRATA["plain"])
    retrieval, passages = _nq(seed, C.STRATA["retrieval"], C.CORPUS_SLICE)
    repo, rev = C.EMBEDDER_RETRIEVAL
    emb = BgeEmbedder(repo, rev)
    matrix = emb.embed([d["text"] for d in passages], is_query=False)
    return plain, retrieval, passages, repo, rev, matrix
