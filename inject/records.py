"""P6: seeded in-place edits to stored ledger records, and their detection by the commitments.

    python3 -m inject.records --run-dir R [--arm main --tier t0u --n 1000 --seed N]

Each edit is applied to a fresh copy of one tenant's ledger by an attacker with file
access (the triggers are dropped first), then verify() runs. Three edit kinds:
  payload            change one JSON value of the stored record
  payload+digest     also rewrite the stored payload digest
  payload+chain      also recompute the chain from that record to the head
An edit is detected if verify() flags its record directly, through its Merkle block
(against the external witness) or through the head commitment.
Writes inject/p6_mutations.jsonl (one row per edit) and inject/p6_summary.json.
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sqlite3
import tempfile
from pathlib import Path

from common.constants import P6_MUTATIONS
from common.paths import RunPaths
from common.workdir import staged
from common.util import canonical_bytes, sha256_hex, write_json, write_jsonl
from ledger.ledger import TRIGGERS, Ledger, chain, implicates

KINDS = ["payload", "payload+digest", "payload+chain"]


def _leaves(obj, path=()):
    if isinstance(obj, dict):
        for k in sorted(obj):
            yield from _leaves(obj[k], path + (k,))
    elif isinstance(obj, list):
        for i, x in enumerate(obj):
            yield from _leaves(x, path + (i,))
    else:
        yield path, obj


def _set(obj, path, value):
    for p in path[:-1]:
        obj = obj[p]
    obj[path[-1]] = value


def mutate_value(v):
    if isinstance(v, bool):
        return not v
    if isinstance(v, int):
        return v + 1
    if isinstance(v, float):
        return v + 1.0
    if v is None:
        return "x"
    return str(v) + "x"


def edit_payload(payload: bytes, rng: random.Random) -> tuple[bytes, str]:
    obj = json.loads(payload)
    leaves = list(_leaves(obj))
    path, v = leaves[rng.randrange(len(leaves))]
    _set(obj, path, mutate_value(v))
    return canonical_bytes(obj), "/".join(map(str, path))


def apply_edit(db_path: Path, seq: int, kind: str, rng: random.Random) -> str:
    db = sqlite3.connect(db_path)
    for t in TRIGGERS:
        db.execute(f"DROP TRIGGER IF EXISTS {t}")
    payload = db.execute("SELECT payload FROM payloads WHERE seq=?", (seq,)).fetchone()[0]
    new, field = edit_payload(payload, rng)
    db.execute("UPDATE payloads SET payload=? WHERE seq=?", (new, seq))
    if kind in ("payload+digest", "payload+chain"):
        db.execute("UPDATE records SET payload_sha256=? WHERE seq=?", (sha256_hex(new), seq))
    if kind == "payload+chain":
        rows = db.execute("SELECT seq, payload_sha256 FROM records WHERE seq>=? ORDER BY seq", (seq,)).fetchall()
        prev = db.execute("SELECT prev_hash FROM records WHERE seq=?", (seq,)).fetchone()[0]
        for s, psha in rows:
            c = chain(prev, s, psha)
            db.execute("UPDATE records SET prev_hash=?, chain_hash=? WHERE seq=?", (prev, c, s))
            prev = c
    db.commit()
    db.close()
    return field


def run(run_dir, arm: str = "main", tier: str = "t0u", n: int = P6_MUTATIONS, seed: int = 20261114,
        work_dir=None) -> dict:
    """With work_dir the ledgers are read on local disk."""
    with staged(run_dir, work_dir, [f"ledger/{arm}/{tier}"], ["inject/p6_mutations.jsonl", "inject/p6_summary.json"]) as root:
        return _run(root, arm, tier, n, seed)


def _run(run_dir, arm, tier, n, seed) -> dict:
    paths = RunPaths(run_dir)
    dbs = sorted(paths.ledger_dir(arm, tier).glob("*.sqlite"))
    sizes = {}
    for db in dbs:
        lg = Ledger(db)
        sizes[db] = lg.head()[0]
        base = lg.verify()
        lg.close(write_head=False)
        if not base["ok"]:
            raise RuntimeError(f"{db} does not verify before mutation")
    rng = random.Random(f"p6|{seed}")
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for k in range(n):
            db = dbs[rng.randrange(len(dbs))]
            seq = rng.randint(1, sizes[db])
            kind = KINDS[k % len(KINDS)]
            work = Path(tmp) / f"m{k}.sqlite"
            shutil.copy(db, work)
            shutil.copy(db.with_suffix(".witness.jsonl"), work.with_suffix(".witness.jsonl"))
            field = apply_edit(work, seq, kind, rng)
            lg = Ledger(work)
            res = lg.verify()
            lg.close(write_head=False)
            rows.append({"edit": k, "tenant": db.stem, "seq": seq, "kind": kind, "field": field,
                         "verify_ok": res["ok"], "detected": implicates(res, seq)})
            work.unlink()
            work.with_suffix(".witness.jsonl").unlink()
    write_jsonl(paths.inject / "p6_mutations.jsonl", rows)
    summary = {"arm": arm, "tier": tier, "n": len(rows), "detected": sum(r["detected"] for r in rows),
               "by_kind": {kd: {"n": sum(r["kind"] == kd for r in rows),
                                "detected": sum(r["detected"] for r in rows if r["kind"] == kd)} for kd in KINDS}}
    write_json(paths.inject / "p6_summary.json", summary)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", default="main")
    ap.add_argument("--tier", default="t0u")
    ap.add_argument("--n", type=int, default=P6_MUTATIONS)
    ap.add_argument("--seed", type=int, default=20261114)
    ap.add_argument("--work-dir")
    a = ap.parse_args(argv)
    s = run(a.run_dir, a.arm, a.tier, a.n, a.seed, work_dir=a.work_dir)
    print(f"[inject.records] detected {s['detected']}/{s['n']}")


if __name__ == "__main__":
    main()
