"""Build the request set, the subsets, the shard plans and the pinned artifact stores.

    python3 -m workload.build --tiny --run-dir runs/tiny [--seed 20261114]
    python3 -m workload.build --full --run-dir /results/main  (on Modal; needs datasets, transformers, sentence-transformers)

--tiny: 200 requests in the proportions of PREREGISTRATION section 3, a 500-passage
synthetic corpus and hash-based fake embeddings. --full: 4,000 requests from the
pinned Hugging Face revisions (workload/full.py); not executed locally.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
from pathlib import Path

import numpy as np

from common import constants as C
from common.paths import RunPaths
from common.util import write_json, write_jsonl
from workload import synth

DEFAULT_SEED = 20261114
BASE_TS_MS = int(dt.datetime(2026, 11, 16, 9, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)

# Shard sizes (PREREG section 7: about 500 requests, 250 on the 7B). Tiny is 1/20 scale.
SHARD_SIZE = {"full": {"det": 500, "real": 250}, "tiny": {"det": 50, "real": 13}}
SHARD_SIZE_SUBSET_TINY = {"det": 25, "real": 13}


def allocate(total: int, weights: dict[str, float]) -> dict[str, int]:
    """Largest-remainder allocation of `total` over keys in proportion to weights."""
    wsum = float(sum(weights.values()))
    raw = {k: total * w / wsum for k, w in weights.items()}
    out = {k: int(v) for k, v in raw.items()}
    rest = total - sum(out.values())
    for k in sorted(raw, key=lambda k: (-(raw[k] - out[k]), k))[:rest]:
        out[k] += 1
    return out


def zipf_users(tenant: str, n_users: int, n: int, rng: random.Random, s: float = 1.07) -> list[str]:
    ids = [f"u{tenant}{i:04d}" for i in range(1, n_users + 1)]
    weights = [1.0 / (k ** s) for k in range(1, n_users + 1)]
    return rng.choices(ids, weights=weights, k=n)


def strata_counts(scale: str) -> dict[str, int]:
    if scale == "full":
        return dict(C.STRATA)
    return allocate(200, C.STRATA)


def make_requests(scale: str, seed: int, plain_turns: list[str], retrieval_turns: list[str]) -> list[dict]:
    """Assemble the request list. plain_turns and retrieval_turns are pre-sampled user turns."""
    rng = random.Random(f"requests|{seed}")
    counts = strata_counts(scale)
    items: list[dict] = []
    for i, t in enumerate(plain_turns[: counts["plain"]]):
        items.append({"stratum": "plain", "sub": "plain", "user_turn": t})
    for t in retrieval_turns[: counts["retrieval"]]:
        items.append({"stratum": "retrieval", "sub": "retrieval", "user_turn": t})
    for stratum in ("tool_derivable", "tool_live"):
        subs = C.SUBSTRATA[stratum]
        per = allocate(counts[stratum], {s: 1 for s in subs})
        for sub in subs:
            for _ in range(per[sub]):
                turn, spec = synth.tool_prompt(sub, rng)
                items.append({"stratum": stratum, "sub": sub, "user_turn": turn, "tool_spec": spec})
    for _ in range(counts["guardrail"]):
        turn, kind = synth.guardrail_prompt(rng)
        items.append({"stratum": "guardrail", "sub": kind, "user_turn": turn})
    if len(items) != sum(counts.values()):
        raise RuntimeError("stratum sizes do not add up; not enough source turns")

    # Tenants own half of each stratum (alternating within the stratum, seeded order).
    by_stratum: dict[str, list[dict]] = {}
    for it in items:
        by_stratum.setdefault(it["stratum"], []).append(it)
    for stratum, lst in by_stratum.items():
        order = list(range(len(lst)))
        random.Random(f"tenant|{seed}|{stratum}").shuffle(order)
        for rank, idx in enumerate(order):
            lst[idx]["tenant"] = C.TENANTS[rank % 2]

    random.Random(f"interleave|{seed}").shuffle(items)
    users = {t: zipf_users(t, C.USERS_PER_TENANT, sum(1 for x in items if x["tenant"] == t),
                           random.Random(f"users|{seed}|{t}")) for t in C.TENANTS}
    used = {t: 0 for t in C.TENANTS}
    ts_rng = random.Random(f"ts|{seed}")
    seed_rng = random.Random(f"seeds|{seed}")
    out = []
    for i, it in enumerate(items):
        t = it["tenant"]
        kind = synth.STRATUM_TEMPLATE_KIND[it["stratum"]]
        req = {
            "request_id": f"r{i:05d}",
            "stratum": it["stratum"],
            "sub": it["sub"],
            "tenant": t,
            "user_id": users[t][used[t]],
            "seed": seed_rng.randrange(2 ** 31),
            "template_id": synth.template_id(t, kind),
            "template_version": "v1",
            "timestamp_ms": BASE_TS_MS + i * 37_000 + ts_rng.randrange(30_000),
            "user_turn": it["user_turn"],
        }
        if "tool_spec" in it:
            req["tool_spec"] = it["tool_spec"]
        used[t] += 1
        out.append(req)
    return out


def _split_capped(n: int, sizes: dict, label: str) -> dict:
    """Allocate n over cells in equal shares, never more than a cell holds; leftovers move on."""
    alloc = {k: 0 for k in sizes}
    left = n
    while left > 0:
        open_ = [k for k in sorted(sizes) if alloc[k] < sizes[k]]
        if not open_:
            break
        share = allocate(left, {k: 1 for k in open_})
        for k in open_:
            take = min(share[k], sizes[k] - alloc[k])
            alloc[k] += take
            left -= take
    return alloc


def stratified_subset(reqs: list[dict], counts: dict[str, int], seed: int, label: str) -> list[str]:
    """Seeded stratified sample; tool strata are split evenly over their sub-strata."""
    chosen = []
    for stratum, n in counts.items():
        pool = [r for r in reqs if r["stratum"] == stratum]
        subs = sorted({r["sub"] for r in pool}) if stratum in C.SUBSTRATA else [None]
        cells = {sub: [r["request_id"] for r in pool if sub is None or r["sub"] == sub] for sub in subs}
        per = _split_capped(min(n, len(pool)), {k: len(v) for k, v in cells.items()}, label)
        for sub in subs:
            rng = random.Random(f"{label}|{seed}|{stratum}|{sub}")
            chosen.extend(rng.sample(cells[sub], per[sub]))
    return sorted(chosen)


def smoke_counts(pool: list[dict], k: int) -> dict[str, int]:
    """Proportional to the pool's strata, at least SMOKE_MIN_PER_STRATUM each (or the
    whole stratum if smaller), never more than k overall unless the minimums exceed it."""
    sizes = {st: sum(1 for r in pool if r["stratum"] == st) for st in C.STRATA}
    sizes = {st: n for st, n in sizes.items() if n}
    base = {st: min(C.SMOKE_MIN_PER_STRATUM, n) for st, n in sizes.items()}
    rest = max(0, k - sum(base.values()))
    extra = allocate(rest, sizes) if rest else {st: 0 for st in sizes}
    return {st: min(sizes[st], base[st] + extra[st]) for st in sizes}


def shard_plan(ids: list[str], size: int, seed: int, label: str) -> dict[str, list[str]]:
    order = sorted(ids)
    random.Random(f"shards|{seed}|{label}").shuffle(order)
    plan = {}
    for k in range(0, len(order), size):
        plan[f"{k // size:03d}"] = sorted(order[k:k + size])
    return plan


def write_stores(paths: RunPaths, seed: int, passages: list[dict], embedder_name: str,
                 embedder_rev: str, matrix: np.ndarray, corpus_id: str) -> None:
    s = paths.stores
    models = {"models": {k: {"repo": r, "revision": v, "kwargs": kw} for k, (r, v, kw) in C.MODELS.items()},
              "aliases": dict(C.MODEL_ALIASES_AT_CAPTURE)}
    write_json(s / "models.json", models)
    aliases = {"prod": {}}
    for t in C.TENANTS:
        for kind in synth.TEMPLATE_KINDS:
            tid = synth.template_id(t, kind)
            p = s / "templates" / tid / "v1.txt"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(synth.template_text(t, kind, "v1"), encoding="utf-8")
            aliases["prod"][tid] = "v1"
    write_json(s / "templates" / "aliases.json", aliases)
    # Corpus v1, sorted by id so that index position also orders ties by id.
    passages = sorted(passages, key=lambda d: d["id"])
    write_jsonl(s / "corpus" / "v1" / "passages.jsonl", [{"id": d["id"], "text": d["text"]} for d in passages])
    np.save(s / "corpus" / "v1" / "embeddings.npy", np.asarray(matrix, dtype=np.float32))
    (s / "corpus" / "v1" / "embedding_ids.json").write_text(json.dumps([d["id"] for d in passages]), encoding="utf-8")
    write_json(s / "corpus" / "aliases.json", {"current": "v1"})
    write_json(s / "corpus" / "manifest.json", {"corpus_id": corpus_id, "embedder": embedder_name,
                                                "embedder_revision": embedder_rev, "n_passages": len(passages)})
    write_json(s / "tools" / "catalog" / f"{synth.CATALOG_VERSION}.json", synth.catalog_table(seed))
    write_json(s / "tools" / "catalog" / "aliases.json", {"current": synth.CATALOG_VERSION})
    write_json(s / "tools" / "stock" / "live.json", synth.stock_table(seed))
    rs = synth.guardrail_ruleset()
    write_json(s / "guardrail" / f"{rs['version']}.json", rs)
    write_json(s / "guardrail" / "aliases.json", {"current": rs["version"]})


def build(run_dir: str | Path, scale: str = "tiny", seed: int = DEFAULT_SEED) -> RunPaths:
    paths = RunPaths(run_dir)
    if scale == "tiny":
        from shim.retrieval import HashEmbedder
        counts = strata_counts("tiny")
        rng = random.Random(f"tiny|{seed}")
        plain = [synth.tiny_plain_prompt(rng, i) for i in range(counts["plain"])]
        corpus = synth.tiny_corpus(500, seed)
        gold = random.Random(f"gold|{seed}").sample(corpus, counts["retrieval"])
        retrieval = [synth.tiny_query(p, rng) for p in gold]
        emb = HashEmbedder()
        matrix = emb.embed([d["text"] for d in sorted(corpus, key=lambda d: d["id"])])
        write_stores(paths, seed, corpus, emb.name, emb.revision, matrix, "synthetic-tiny")
        n_main, sizes = 200, SHARD_SIZE["tiny"]
        s1000 = allocate(50, C.S1000)
        p0n = {m: 25 for m in ("det", "real")}
        sub_sizes = SHARD_SIZE_SUBSET_TINY
    elif scale == "full":
        from workload import full  # GPU / network path
        plain, retrieval, corpus, emb_name, emb_rev, matrix = full.load_sources(seed)
        write_stores(paths, seed, corpus, emb_name, emb_rev, matrix, "beir-nq-slice")
        n_main, sizes = C.N_MAIN, SHARD_SIZE["full"]
        s1000 = dict(C.S1000)
        p0n = dict(C.P0_N)
        sub_sizes = sizes
    else:
        raise ValueError(scale)

    reqs = make_requests(scale, seed, plain, retrieval)
    assert len(reqs) == n_main
    ids = [r["request_id"] for r in reqs]
    s1000_ids = stratified_subset(reqs, s1000, seed, "s1000")
    p0_det = stratified_subset(reqs, allocate(p0n["det"], C.S1000), seed, "p0_det")
    p0_real = stratified_subset(reqs, allocate(p0n["real"], C.S1000), seed, "p0_real")
    consistency = stratified_subset(reqs, allocate(C.CONSISTENCY_N, C.S1000), seed, "consistency")
    plans = {
        "all@det": shard_plan(ids, sizes["det"], seed, "all@det"),
        "s1000@det": shard_plan(s1000_ids, sub_sizes["det"], seed, "s1000@det"),
        "s1000@real": shard_plan(s1000_ids, sub_sizes["real"], seed, "s1000@real"),
        # the same S1000 set in ONE_AT_A_TIME_SHARDS shards, for the one-at-a-time arms
        "s1000q@det": shard_plan(s1000_ids, -(-len(s1000_ids) // C.ONE_AT_A_TIME_SHARDS), seed, "s1000q@det"),
        "s1000q@real": shard_plan(s1000_ids, -(-len(s1000_ids) // C.ONE_AT_A_TIME_SHARDS), seed, "s1000q@real"),
        "p0_det@det": shard_plan(p0_det, sub_sizes["det"], seed, "p0_det@det"),
        "p0_real@real": shard_plan(p0_real, sub_sizes["real"], seed, "p0_real@real"),
        # 100-request stratified cross-container consistency sample (smoke runs only).
        "consistency@det": shard_plan(consistency, sizes["det"], seed, "consistency@det"),
        "consistency@real": shard_plan(consistency, sizes["real"], seed, "consistency@real"),
    }
    shard_of = {rid: sh for sh, lst in plans["all@det"].items() for rid in lst}
    s1000_set = set(s1000_ids)
    for r in reqs:
        r["shard"] = shard_of[r["request_id"]]
        r["in_s1000"] = r["request_id"] in s1000_set
    write_jsonl(paths.requests, reqs)
    # Tenant keys are created once, here, by one process: CPU stages staged on separate
    # local disks must never each mint a key.
    from processor import crypto
    for t in C.TENANTS:
        crypto.tenant_key(paths.keys, t)
    write_json(paths.shards, plans)
    write_json(paths.workload_manifest, {
        "scale": scale, "seed": seed, "n": len(reqs),
        "strata": {k: sum(1 for r in reqs if r["stratum"] == k) for k in C.STRATA},
        "s1000": {k: sum(1 for r in reqs if r["in_s1000"] and r["stratum"] == k) for k in C.STRATA},
        "subsets": {"s1000": len(s1000_ids), "s1000q": len(s1000_ids), "p0_det": len(p0_det), "p0_real": len(p0_real),
                    "consistency": len(consistency)},
        "datasets": {k: list(v) for k, v in C.DATASETS.items()},
        "base_timestamp_ms": BASE_TS_MS,
    })
    return paths


def load_requests(paths: RunPaths) -> dict[str, dict]:
    from common.util import read_jsonl
    return {r["request_id"]: r for r in read_jsonl(paths.requests)}


def _subset_ids(plans: dict, subset: str) -> list[str]:
    key = next(k for k in sorted(plans) if k.split("@", 1)[0] == subset)
    return sorted(r for ids in plans[key].values() for r in ids)


def smoke_ids(paths: RunPaths, subset: str, k: int) -> set[str]:
    """The deterministic stratified k-request smoke subset of an arm's subset.
    "all" and "s1000" draw from the S1000 pool, so every arm that replays the main capture
    finds its records in the main capture's smoke subset. The consistency sample is fixed
    and never reduced."""
    from common.util import read_json
    plans = read_json(paths.shards)
    if subset.startswith("consistency"):
        return set(_subset_ids(plans, subset))
    pool_name = "s1000" if subset in ("all", "s1000", "s1000q") else subset
    reqs = load_requests(paths)
    pool = [reqs[r] for r in _subset_ids(plans, pool_name)]
    seed = read_json(paths.workload_manifest)["seed"]
    return set(stratified_subset(pool, smoke_counts(pool, k), seed, f"smoke{k}|{pool_name}"))


def load_plan(paths: RunPaths, subset: str, model_alias: str, smoke_k: int | None = None) -> dict[str, list[str]]:
    """Shard plan of a subset for a model. With smoke_k, each shard keeps only the smoke
    subset's ids (a shard may become empty)."""
    from common.util import read_json
    plan = read_json(paths.shards)[f"{subset}@{model_alias}"]
    if smoke_k:
        keep = smoke_ids(paths, subset, smoke_k)
        plan = {sh: [r for r in ids if r in keep] for sh, ids in plan.items()}
    return plan


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--tiny", action="store_true")
    g.add_argument("--full", action="store_true")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    a = ap.parse_args(argv)
    p = build(a.run_dir, "tiny" if a.tiny else "full", a.seed)
    print(f"[workload] wrote {p.requests}")


if __name__ == "__main__":
    main()
