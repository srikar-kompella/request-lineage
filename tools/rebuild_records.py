"""Rebuild the tier records of a run from its raw spans, and check them against the published digests.

    python3 tools/rebuild_records.py --run-dir RUN [--scratch DIR] [--keep-scratch]

The data archive holds the raw spans (raw/) but not the record lines, because the records are a
function of the raw spans: the reference processor writes the same bytes on every run. This tool
runs `processor.reference` over every capture shard and `inject.split` for the control-split
records, in a scratch directory, and then copies into RUN

    records/<arm>/<tier>/<shard>.jsonl      the record lines
    content/<tenant>/<content id>.bin       the content the records reference, encrypted
    keys/<tenant>.key                       new tenant keys, made by this rebuild

It never writes records/<arm>/_<shard>.timing.jsonl, _<shard>.go_sizes.jsonl or
_<shard>.go_parity.json in RUN: those are measurements of the original run.

Every rebuilt record file is compared with RUN/records.sha256, the SHA-256 list of the record
files of the original run (shipped in this repository under results/). Exit code 0 if all match.
The content blobs differ from the original run's in their bytes, because the nonce is derived
from the tenant key; their plaintext and their sizes are the same.
Needs numpy and cryptography. No GPU, no network. A few minutes for the main run.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--scratch", help="work directory (default: a new temporary directory)")
    ap.add_argument("--keep-scratch", action="store_true")
    a = ap.parse_args(argv)
    run = os.path.abspath(a.run_dir)
    want = {}
    listing = os.path.join(run, "records.sha256")
    if not os.path.exists(listing):
        print(f"{listing} is missing; copy it from results/main_2026-11-16_143003/ of the repository")
        return 2
    with open(listing, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                digest, rel = line.split(None, 1)
                want[rel.strip()] = digest
    raw = os.path.join(run, "raw")
    arms = sorted({rel.split("/")[1] for rel in want} - {"p4"})
    missing = [arm for arm in arms if not os.path.isdir(os.path.join(raw, arm))]
    if missing:
        print(f"raw spans are missing for {missing}; unpack the raw part of the data archive into {run}")
        return 2
    scratch = os.path.abspath(a.scratch) if a.scratch else tempfile.mkdtemp(prefix="lineage_rebuild_")
    os.makedirs(scratch, exist_ok=True)
    for sub in ("raw", "workload"):
        if not os.path.exists(os.path.join(scratch, sub)):
            shutil.copytree(os.path.join(run, sub), os.path.join(scratch, sub))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for arm in arms:
        shards = sorted(f[:-len(".spans.jsonl")] for f in os.listdir(os.path.join(scratch, "raw", arm)) if f.endswith(".spans.jsonl"))
        for shard in shards:
            r = subprocess.run([sys.executable, "-m", "processor.reference", "--run-dir", scratch, "--arm", arm, "--shard", shard],
                               cwd=REPO, env=env, capture_output=True, text=True)
            if r.returncode != 0:
                print(f"processor.reference failed on {arm}/{shard}:\n{r.stderr[-800:]}")
                return 1
        print(f"rebuilt {arm}: {len(shards)} shards")
    if any(rel.split("/")[1] == "p4" for rel in want):
        r = subprocess.run([sys.executable, "-m", "inject.split", "--run-dir", scratch], cwd=REPO, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"inject.split failed:\n{r.stderr[-800:]}")
            return 1
        print("rebuilt p4 (control split)")
    same, bad = 0, []
    for rel, digest in sorted(want.items()):
        p = os.path.join(scratch, rel)
        if os.path.exists(p) and sha256(p) == digest:
            same += 1
            dst = os.path.join(run, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(p, dst)
        else:
            bad.append(rel)
    n_blobs = 0
    for sub in ("content", "keys"):
        for root, _, files in os.walk(os.path.join(scratch, sub)):
            for f in files:
                src = os.path.join(root, f)
                dst = os.path.join(run, os.path.relpath(src, scratch))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
                n_blobs += sub == "content"
    print(f"record files identical to the original run: {same} of {len(want)}; different or absent: {len(bad)}")
    for rel in bad[:10]:
        print(f"  DIFFERENT {rel}")
    print(f"content blobs written: {n_blobs} (under new keys in {os.path.join(run, 'keys')})")
    if not a.keep_scratch and not a.scratch:
        shutil.rmtree(scratch, ignore_errors=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
