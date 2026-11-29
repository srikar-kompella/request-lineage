"""Stage 1.5 check: the Go lineage processor against the reference records.

    python3 -m processor.go_parity --run-dir R --arm main --shard 000 [--tiers ...] [--binary PATH] [--work-dir W]

The pipeline's records come from processor/reference.py. This stage runs the static Go
command `lineage-file` (processor/go/cmd/lineage-file, the Collector processor's projection,
content store and OTLP encoding) over the same raw spans for every tier and compares, for every
request, its record line with the reference's, byte for byte, and every content blob it wrote
with the reference's blob of the same id (when that blob is in the run directory). It writes

    records/<arm>/_<shard>.go_parity.json   status, records compared, mismatches, first mismatch,
                                            blobs compared and mismatched, binary used
    records/<arm>/_<shard>.go_sizes.jsonl   per request and tier: otlp_proto_bytes (the record as
                                            the processor emits it, an OTLP-protobuf
                                            ExportTraceServiceRequest, which includes trace and span
                                            ids, the instrumentation scope and service.name),
                                            canonical_json_bytes, processing_ns, match

It never changes a record. If the binary is absent, cannot run on this machine, fails, or any
record differs, the run continues on the reference records and the report says so (status
binary_absent, binary_unusable, binary_failed or mismatch). The binary is copied to a temporary
directory and marked executable before it runs, because some mounts drop execute bits. Go writes
its blobs and any key it creates under a temporary directory, never into the run.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from common.constants import ALL_TIERS
from common.paths import RunPaths
from common.util import write_json

HARNESS = Path(__file__).resolve().parents[1]
DEFAULT_BINARY = HARNESS / "processor" / "go" / "bin" / "lineage-file-linux-amd64"
ENV_BINARY = "LINEAGE_GO_BIN"
GO_TIMEOUT_S = 900.0      # One tier of one shard; a hung binary must not hang the job


def FIXED_TIME() -> bool:
    return os.environ.get("LINEAGE_FIXED_TIME") == "1"


def parity_path(paths: RunPaths, arm: str, shard: str) -> Path:
    return paths.root / "records" / arm / f"_{shard}.go_parity.json"


def sizes_path(paths: RunPaths, arm: str, shard: str) -> Path:
    return paths.root / "records" / arm / f"_{shard}.go_sizes.jsonl"


def find_binary(binary=None) -> Path | None:
    p = Path(binary or os.environ.get(ENV_BINARY) or DEFAULT_BINARY)
    return p if p.is_file() else None


def runnable_copy(binary: Path, into: Path) -> tuple[Path | None, str]:
    """(path of an executable copy, "") or (None, reason) when it cannot run here."""
    dst = into / binary.name
    shutil.copyfile(binary, dst)
    dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    try:
        r = subprocess.run([str(dst), "--tier", "t0"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:    # wrong architecture, noexec mount, a hang, ...
        return None, f"{type(exc).__name__}: {exc}"[:300]
    if r.returncode != 2 or "lineage-file" not in r.stderr:   # usage error expected: --in/--out missing
        return None, f"unexpected self-test exit {r.returncode}: {r.stderr[-200:]}"
    return dst, ""


def _first_diff(a: bytes, b: bytes) -> int:
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return i
    return n


def check_shard(run_dir, arm: str, shard: str, tiers: list[str] | None = None, binary=None,
                work_dir=None) -> dict:
    """Run the Go binary over raw/<arm>/<shard>.spans.jsonl for every tier, compare with
    records/<arm>/<tier>/<shard>.jsonl and write the parity report and the size rows. With
    work_dir Go's temporary output goes there instead of the system temp dir."""
    paths = RunPaths(run_dir)
    tiers = tiers or ALL_TIERS
    spans = paths.raw(arm, shard, "spans")
    report = {"arm": arm, "shard": shard, "tiers": tiers, "records_compared": 0, "mismatches": 0,
              "first_mismatch": None, "blobs_compared": 0, "blob_mismatches": 0, "binary": None, "status": None,
              "note": "", "records_used": "reference (processor/reference.py)"}
    out_sizes: list[dict] = []
    bin_path = find_binary(binary)
    if bin_path is None:
        asked = Path(binary or os.environ.get(ENV_BINARY) or DEFAULT_BINARY)
        shown = asked.relative_to(HARNESS) if asked.is_relative_to(HARNESS) else asked.name
        report.update(status="binary_absent", note=f"no Go binary at {shown}")
    elif not spans.exists():
        report.update(status="no_spans", note=f"raw/{arm}/{shard}.spans.jsonl is missing")
    else:
        base = Path(work_dir) if work_dir else None
        if base:
            base.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="go_parity_", dir=str(base) if base else None))
        try:
            exe, why = runnable_copy(bin_path, tmp)
            report["binary"] = bin_path.name
            if exe is None:
                report.update(status="binary_unusable", note=why)
            else:
                _compare(paths, arm, shard, tiers, exe, tmp, spans, report, out_sizes)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if report["status"] is None:
        report["status"] = "ok" if not (report["mismatches"] or report["blob_mismatches"]) else "mismatch"
    if report["status"] != "ok":
        report["note"] = (report["note"] + "; " if report["note"] else "") + \
            "the run continues on the reference records; OTLP sizes are reported only for records that match"
    p = sizes_path(paths, arm, shard)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmpf = p.with_name(p.name + ".tmp")
    tmpf.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in out_sizes), encoding="utf-8")
    os.replace(tmpf, p)
    write_json(parity_path(paths, arm, shard), report)
    return report


def _compare(paths, arm, shard, tiers, exe, tmp, spans, report, out_sizes) -> None:
    keys, content = tmp / "keys", tmp / "content"
    if paths.keys.exists():
        shutil.copytree(paths.keys, keys)
    for tier in tiers:
        out, sizes = tmp / f"{tier}.jsonl", tmp / f"{tier}.sizes.jsonl"
        try:
            r = subprocess.run([str(exe), "--tier", tier, "--in", str(spans), "--out", str(out), "--content-dir",
                                str(content), "--tenant-key-dir", str(keys), "--sizes", str(sizes)],
                               capture_output=True, text=True, timeout=GO_TIMEOUT_S)
        except subprocess.TimeoutExpired:      # A hung binary is a failed parity check, not a crash
            report.update(status="binary_failed", note=f"tier {tier}: timed out after {GO_TIMEOUT_S:.0f} s")
            return
        if r.returncode != 0:
            report.update(status="binary_failed", note=f"tier {tier}: exit {r.returncode}: {r.stderr.strip()[-300:]}")
            return
        want = paths.records(arm, tier, shard).read_bytes().splitlines() if paths.records(arm, tier, shard).exists() else []
        got = out.read_bytes().splitlines()
        rows = [json.loads(x) for x in sizes.read_text(encoding="utf-8").splitlines() if x.strip()]
        for i in range(max(len(want), len(got))):
            a = got[i] if i < len(got) else None
            b = want[i] if i < len(want) else None
            match = a is not None and a == b
            report["records_compared"] += 1
            if not match:
                report["mismatches"] += 1
                if report["first_mismatch"] is None:
                    rid = rows[i]["request_id"] if i < len(rows) else json.loads(b)["resource"]["lineage.request.id"]
                    report["first_mismatch"] = {
                        "tier": tier, "line": i + 1, "request_id": rid,
                        "kind": "missing in Go" if a is None else ("extra in Go" if b is None else "differs"),
                        "byte_offset": None if (a is None or b is None) else _first_diff(a, b)}
            if i < len(rows):
                s = rows[i]
                out_sizes.append({"request_id": s["request_id"], "tier": tier, "otlp_proto_bytes": s["otlp_proto_bytes"],
                                  "canonical_json_bytes": s["canonical_json_bytes"],
                                  # a measured duration: pinned to 0 under LINEAGE_FIXED_TIME=1, like t_start/t_end,
                                  # so that files compare byte for byte in tests
                                  "processing_ns": 0 if FIXED_TIME() else s["processing_ns"], "match": match})
    for f in sorted(content.rglob("*.bin")) if content.exists() else []:
        ref = paths.content / f.relative_to(content)
        if ref.exists():
            report["blobs_compared"] += 1
            if ref.read_bytes() != f.read_bytes():
                report["blob_mismatches"] += 1


def summarise(run_dir, arm: str) -> dict:
    """All parity reports of an arm in one dictionary (used by analysis.score and run_local)."""
    paths = RunPaths(run_dir)
    reports = []
    for f in sorted((paths.root / "records" / arm).glob("_*.go_parity.json")):
        reports.append(json.loads(f.read_text(encoding="utf-8")))
    statuses = sorted({r["status"] for r in reports})
    first = next((dict(r["first_mismatch"], shard=r["shard"]) for r in reports if r["first_mismatch"]), None)
    return {"arm": arm, "shards": len(reports), "statuses": statuses,
            "status": "missing" if not reports else ("ok" if statuses == ["ok"] else ",".join(statuses)),
            "records_compared": sum(r["records_compared"] for r in reports),
            "mismatches": sum(r["mismatches"] for r in reports), "first_mismatch": first,
            "blobs_compared": sum(r["blobs_compared"] for r in reports),
            "blob_mismatches": sum(r["blob_mismatches"] for r in reports),
            "notes": sorted({r["note"] for r in reports if r["note"]})}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--shard", required=True)
    ap.add_argument("--tiers", default=",".join(ALL_TIERS))
    ap.add_argument("--binary", help=f"Go binary (default ${ENV_BINARY} or processor/go/bin/...)")
    ap.add_argument("--work-dir", help="temporary output on this local directory")
    a = ap.parse_args(argv)
    r = check_shard(a.run_dir, a.arm, a.shard, a.tiers.split(","), a.binary, a.work_dir)
    print(f"[go parity] {a.arm}/{a.shard}: {r['status']}, {r['records_compared']} records compared, "
          f"{r['mismatches']} mismatched, {r['blobs_compared']} blobs compared, {r['blob_mismatches']} mismatched"
          + (f" ({r['note']})" if r["note"] else ""))


if __name__ == "__main__":
    main()
