"""P3: erasure of one user (the user id with the most requests) and of one tenant (B).

    python3 -m inject.erasure --run-dir R --out-dir R_erase_user   --condition user   [--work-dir W]
    python3 -m inject.erasure --run-dir R --out-dir R_erase_tenant --condition tenant [--work-dir W]

Works on a copy of the run (workload, stores, keys, content, and the arm's records,
ledger and pre-erasure replay), so the main run is untouched.
- user: lineage.user.id is redacted from the user's metadata records, in the
  record files and in every ledger of the arm through the ledger's redaction path (the
  chain and Merkle commitments still verify from the retained record hashes), together with
  the records' content references (content is shared by plaintext, F2, so a kept blob must
  not stay reachable from an erased record); in t2, whose
  records embed content, the embedded content of those records is stripped the same way;
  the user id is also removed from the copy's workload file. Content blobs referenced by the user's
  requests are deleted, except a blob that a surviving request of any arm in the source
  run also references (content is shared by plaintext digest within a tenant);
  such blobs are counted as kept-shared. Blobs that only the user's requests reference in
  other arms of the source run (their records are not copied, but the content store is) are
  deleted too and reported as `other_arms`, so no blob of the erased user stays in the copy
  unless a surviving request needs the same plaintext.
- tenant: the tenant's key is destroyed (content unreadable, blobs stay) and all its
  records are tombstoned. Metadata records stay.
Writes erasure.json in the copy: per tier, records touched and bytes removed; time to
complete; ledger verification; a readability check after key destruction; and, per tier,
`record_content_bytes_readable_after`: content bytes the erased requests' metadata records
still carry in clear (non-zero only for t2 under tenant erasure, whose records embed content
and are not covered by key destruction).
With work_dir the copy is built in work_dir/erased_copy and then copied to out_dir.
The P3 replays then run on the copy: `--arm p3 --generate share_only` (CPU check over all
survivors) and `--arm p3_user` / `--arm p3_tenant` (generation, S1000 survivors).
"""
from __future__ import annotations

import argparse
import json
import shutil
from collections import Counter
from pathlib import Path

from common.constants import ALL_TIERS
from common.paths import RunPaths
from common.util import canonical_bytes, iter_jsonl, read_jsonl, wall_time, write_json, write_jsonl
from common.workdir import copy_tree
from ledger.ledger import Ledger
from processor import crypto
from replay.replay import load_records

COPY = ["workload", "stores", "keys", "content"]


def copy_run(src: RunPaths, dst: RunPaths, arm: str) -> None:
    if dst.root.exists():
        shutil.rmtree(dst.root)
    for d in COPY:
        shutil.copytree(src.root / d, dst.root / d)
    for d in (f"records/{arm}", f"ledger/{arm}", f"replay/{arm}"):
        if (src.root / d).exists():
            shutil.copytree(src.root / d, dst.root / d)


def top_user(requests: list[dict]) -> str:
    c = Counter(r["user_id"] for r in requests)
    return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def _rid(rec: dict) -> str:
    return rec.get("resource", {}).get("lineage.request.id") or rec.get("correlation_id")


def refs_by_fate(src: RunPaths, erased: set[str]) -> tuple[set, set]:
    """(survivor refs, erased refs): (tenant, content id) referenced by any record of any arm
    of the source run whose request survives, and by any record of an erased request."""
    keep, gone = set(), set()
    for f in sorted((src.root / "records").glob("*/*/*.jsonl")):
        for rec in iter_jsonl(f):
            if not rec.get("content"):
                continue
            tenant = rec["resource"]["lineage.tenant.id"]
            (gone if _rid(rec) in erased else keep).update((tenant, ref["id"]) for ref in rec["content"])
    return keep, gone


def surviving_refs(src: RunPaths, erased: set[str]) -> set[tuple[str, str]]:
    """(tenant, content id) referenced by any record of any arm whose request survives."""
    return refs_by_fate(src, erased)[0]


def embedded_content_bytes(raw: bytes) -> int:
    """Bytes of a record that are content in clear (the record minus its content-stripped form)."""
    from processor.reference import strip_content
    rec = json.loads(raw)
    stripped = dict(rec, spans=[strip_content(sp) for sp in rec.get("spans", [])])
    return len(raw.rstrip(b"\n")) - len(canonical_bytes(stripped))


def drop_user_id(payload: bytes) -> bytes:
    """Redact the user id and the record's content references. Dropping the references
    matters because content is shared by plaintext: a blob kept for a surviving request
    with the same text must not stay reachable from the erased request's record."""
    rec = json.loads(payload)
    rec.get("resource", {}).pop("lineage.user.id", None)
    rec.pop("content", None)
    return canonical_bytes(rec)


def drop_user_id_and_content(payload: bytes) -> bytes:
    """t2 embeds content in the metadata record, so erasing a user also strips it there."""
    from processor.reference import strip_content
    rec = json.loads(drop_user_id(payload))
    rec["spans"] = [strip_content(sp) for sp in rec["spans"]]
    return canonical_bytes(rec)


def redactor(tier: str):
    return drop_user_id_and_content if tier == "t2" else drop_user_id


def erase(run_dir, out_dir, condition: str, arm: str = "main", tenant: str = "B", work_dir=None) -> dict:
    """With work_dir the copy is built and erased on local disk, then copied to out_dir."""
    src = RunPaths(run_dir)
    dst = RunPaths(Path(work_dir) / "erased_copy" if work_dir is not None else out_dir)
    copy_run(src, dst, arm)
    out = _erase(src, dst, condition, arm, tenant)
    if work_dir is not None:
        if Path(out_dir).exists():
            shutil.rmtree(out_dir)
        copy_tree(dst.root, Path(out_dir))
    return out


def _erase(src: RunPaths, dst: RunPaths, condition: str, arm: str, tenant: str) -> dict:
    reqs = read_jsonl(dst.requests)
    if condition == "user":
        target = top_user(reqs)
        ids = {r["request_id"] for r in reqs if r["user_id"] == target}
        scope = "user"            # the scope must not name the user: tombstones are kept
    elif condition == "tenant":
        ids = {r["request_id"] for r in reqs if r["tenant"] == tenant}
        scope = f"tenant:{tenant}"
    else:
        raise ValueError(condition)
    tiers = [t for t in ALL_TIERS if dst.records_dir(arm, t).exists()]
    # What P3 reports as the time to complete an erasure. erasure.json t_start/t_end
    # span the erasure itself: from the scan for references that survivors still hold, to the last
    # ledger tombstone. They exclude building the erased copy (copy_run, before) and the verification
    # (after). `phases` gives each step its own t_start/t_end, the only wall-clock fields allowed.
    phases: dict[str, dict] = {}

    def phase(name: str, t_start: float) -> float:
        t_end = wall_time()
        phases[name] = {"t_start": t_start, "t_end": t_end}
        return t_end

    t0 = wall_time()
    keep, gone = refs_by_fate(src, ids) if condition == "user" else (set(), set())
    tp = phase("scan_surviving_refs", t0)
    per_tier, deleted = {}, {}
    for t in tiers:
        touched = rbytes = refs = cdel = ckept = readable = 0
        seen = set()
        for f in sorted(dst.records_dir(arm, t).glob("*.jsonl")):
            lines = f.read_bytes().splitlines(keepends=True)
            new_lines, changed = [], False
            for raw in lines:
                rec = json.loads(raw)
                if _rid(rec) not in ids:
                    new_lines.append(raw)
                    continue
                touched += 1
                rtenant = rec["resource"]["lineage.tenant.id"]
                for ref in rec.get("content", []):
                    refs += 1
                    key = (rtenant, ref["id"])
                    if key in seen:
                        continue
                    seen.add(key)
                    p = crypto.blob_path(dst.content, rtenant, ref["id"])
                    size = p.stat().st_size if p.exists() else deleted.get(key, 0)
                    if condition != "user":
                        cdel += size          # unreadable after key destruction
                    elif key in keep:
                        ckept += size
                    else:
                        cdel += size
                        if p.exists():
                            deleted[key] = size
                            p.unlink()
                if condition == "user":
                    new = redactor(t)(raw.rstrip(b"\n")) + b"\n"
                    rbytes += len(raw) - len(new)
                    readable += embedded_content_bytes(new)
                    new_lines.append(new)
                    changed = True
                else:
                    readable += embedded_content_bytes(raw)
                    new_lines.append(raw)
            if changed:
                with f.open("wb") as fh:          # plain rewrite, no rename
                    fh.write(b"".join(new_lines))
        per_tier[t] = {"records_touched": touched, "records_redacted": touched if condition == "user" else 0,
                       "record_bytes_removed": rbytes, "content_refs": refs,
                       "content_bytes_removed": cdel, "content_bytes_kept_shared": ckept,
                       "record_content_bytes_readable_after": readable, "records_removed": 0}
    tp = phase("records_and_content", tp)
    other = {"blobs_removed": 0, "content_bytes_removed": 0}
    if condition == "user":
        # Blobs only erased requests reference, in arms whose records were not copied.
        for key in sorted(gone - keep):
            p = crypto.blob_path(dst.content, *key)
            if p.exists():
                size = p.stat().st_size
                p.unlink()
                deleted[key] = size
                other["blobs_removed"] += 1
                other["content_bytes_removed"] += size
    tp = phase("other_arms_blobs", tp)
    key_destroyed = False
    if condition == "tenant":
        kp = crypto.key_path(dst.keys, tenant)
        if kp.exists():
            kp.unlink()
            key_destroyed = True
    tp = phase("key_destruction", tp)
    if condition == "user":
        rows = read_jsonl(dst.requests)
        for r in rows:
            if r["request_id"] in ids:
                r["user_id"] = None
        write_jsonl(dst.requests, rows)
    tp = phase("workload_redaction", tp)
    ledger_results = {}
    for t in tiers:
        d = dst.ledger_dir(arm, t)
        for db in sorted(d.glob("*.sqlite")) if d.exists() else []:
            lg = Ledger(db)
            if condition == "user":
                r = lg.redact(ids, redactor(t), scope, "erasure")
                ledger_results[f"{t}/{db.stem}"] = {"tombstoned": r["records"], "payload_bytes_removed": r["bytes_removed"]}
            else:
                ledger_results[f"{t}/{db.stem}"] = {"tombstoned": lg.tombstone(ids, scope, "erasure"),
                                                    "payload_bytes_removed": 0}
            lg.close(write_head=False)
    t1 = phase("ledger_tombstones", tp)
    for t in tiers:
        d = dst.ledger_dir(arm, t)
        for db in sorted(d.glob("*.sqlite")) if d.exists() else []:
            lg = Ledger(db)
            v = lg.verify()
            lg.close(write_head=False)
            ledger_results[f"{t}/{db.stem}"].update(verify_ok=v["ok"], n=v["n"])
    readable = None
    if condition == "tenant":
        recs = load_records(dst, arm, "t1")
        sample = [ref for rid, r in sorted(recs.items()) if rid in ids for ref in r.get("content", [])][:50]
        statuses = Counter(crypto.get(dst.content, dst.keys, tenant, ref["id"])[1] for ref in sample)
        readable = {"sampled": len(sample), "statuses": dict(statuses)}
    captured = set()
    for t in tiers[:1]:
        for f in sorted(dst.records_dir(arm, t).glob("*.jsonl")):
            captured |= {_rid(r) for r in iter_jsonl(f)} & ids
    out = {"condition": condition, "scope": scope, "n_requests": len(ids), "request_ids": sorted(ids),
           "n_requests_in_arm": len(captured), "other_arms": other,
           "key_destroyed": key_destroyed, "unique_blob_bytes_deleted": sum(deleted.values()),
           "per_tier": per_tier, "ledgers": ledger_results, "readability_after": readable,
           "phases": phases, "t_start": t0, "t_end": t1}
    write_json(dst.root / "erasure.json", out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--condition", choices=["user", "tenant"], required=True)
    ap.add_argument("--arm", default="main")
    ap.add_argument("--work-dir")
    a = ap.parse_args(argv)
    out = erase(a.run_dir, a.out_dir, a.condition, a.arm, work_dir=a.work_dir)
    print(f"[inject.erasure] {out['scope']}: {out['n_requests']} requests")


if __name__ == "__main__":
    main()
