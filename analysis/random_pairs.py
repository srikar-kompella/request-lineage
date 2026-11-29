"""Random-pair cosines per stratum, the chance baseline for OR-sem (PREREGISTRATION section 4:
OR-sem is "reported also at 0.80 and 0.95, with the rate at which random pairs of outputs
from the same stratum pass each threshold").

    python3 -m analysis.random_pairs --run-dir R --arm main [--embedder fake|bge] [--pairs 1000] [--seed N]

Reads the capture's final model outputs (before the guardrail, the same text OR-exact
scores) from raw/<arm>/<shard>.outputs.jsonl, and per stratum embeds a seeded sample of
unordered pairs of distinct requests: every pair when the stratum has at most --pairs
pairs, otherwise --pairs distinct pairs drawn without replacement. Writes
scores/random_pairs_<arm>.csv (arm, stratum, request_a, request_b, cos) and
scores/random_pairs_<arm>.meta.json. Like analysis.score this is a scoring step and may
read raw/; analyse_lineage.py reads only the CSV. Use the same embedder as analysis.score.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from analysis.textsim import cosines, make_scoring_embedder
from common.util import iter_jsonl, read_jsonl

DEFAULT_PAIRS = 1000
DEFAULT_SEED = 20261114
COLUMNS = ["arm", "stratum", "request_a", "request_b", "cos"]


def final_outputs(run: Path, arm: str) -> dict[str, str]:
    """request id -> output text of the last model call at capture."""
    last: dict[str, tuple[int, str]] = {}
    for f in sorted((run / "raw" / arm).glob("*.outputs.jsonl")):
        if f.name.count(".") != 2:          # P0 files are <shard>.<group>.outputs.jsonl
            continue
        for r in iter_jsonl(f):
            rid, ci = r["request_id"], r["call_index"]
            if rid not in last or ci > last[rid][0]:
                last[rid] = (ci, r["output_text"] or "")
    return {rid: v[1] for rid, v in last.items()}


def sample_pairs(ids: list[str], n_pairs: int, seed: int) -> list[tuple[str, str]]:
    ids = sorted(ids)
    n = len(ids)
    total = n * (n - 1) // 2
    if total <= n_pairs:
        return [(ids[i], ids[j]) for i in range(n) for j in range(i + 1, n)]
    rng = np.random.default_rng(seed)
    chosen: set[tuple[int, int]] = set()
    while len(chosen) < n_pairs:
        i, j = (int(x) for x in rng.integers(0, n, size=2))
        if i == j:
            continue
        chosen.add((min(i, j), max(i, j)))
    return [(ids[i], ids[j]) for i, j in sorted(chosen)]


def stratum_seed(seed: int, stratum: str) -> int:
    return seed + sum((k + 1) * ord(c) for k, c in enumerate(stratum))


def run(run_dir, arm: str, embedder: str = "fake", n_pairs: int = DEFAULT_PAIRS, seed: int = DEFAULT_SEED) -> Path:
    run_dir = Path(run_dir)
    reqs = {r["request_id"]: r for r in read_jsonl(run_dir / "workload" / "requests.jsonl")}
    outs = final_outputs(run_dir, arm)
    by_stratum: dict[str, list[str]] = defaultdict(list)
    for rid in outs:
        by_stratum[reqs[rid]["stratum"]].append(rid)
    emb = make_scoring_embedder(embedder)
    rows = []
    for st in sorted(by_stratum):
        pairs = sample_pairs(by_stratum[st], n_pairs, stratum_seed(seed, st))
        cs = cosines(emb, [(outs[a], outs[b]) for a, b in pairs])
        rows.extend({"arm": arm, "stratum": st, "request_a": a, "request_b": b, "cos": c}
                    for (a, b), c in zip(pairs, cs))
    out = run_dir / "scores" / f"random_pairs_{arm}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    (run_dir / "scores" / f"random_pairs_{arm}.meta.json").write_text(json.dumps(
        {"embedder": emb.name, "pairs_per_stratum_max": n_pairs, "seed": seed,
         "text": "final model output at capture, before the guardrail"}, sort_keys=True, indent=1) + "\n",
        encoding="utf-8")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--embedder", default="fake")
    ap.add_argument("--pairs", type=int, default=DEFAULT_PAIRS)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    a = ap.parse_args(argv)
    print(f"[random_pairs] wrote {run(a.run_dir, a.arm, a.embedder, a.pairs, a.seed)}")


if __name__ == "__main__":
    main()
