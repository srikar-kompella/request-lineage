"""Parity of the Go lineage processor with the reference processor (processor/reference.py).

The Go command `lineage-file` (processor/go/cmd/lineage-file) runs the same projection,
content store and OTLP encoding as the Go Collector processor. For every tier these tests
assert that its records are byte-identical to the reference's, that its content blobs are
byte-identical to the reference's under the same tenant keys (the nonce is derived from the
key and content id, so blobs are deterministic), and that every blob it wrote decrypts with
the reference's crypto.get to the plaintext whose digest the record holds.

Two corpora: the golden requests in tests/golden, and the raw spans of every arm of a tiny
mock run (`python3 run_local.py --tiny --run-dir R`). Set LINEAGE_PARITY_RUN_DIR to reuse an
existing tiny run instead of generating one, and LINEAGE_GO_BIN to test another binary.
Skipped when the binary is absent or cannot run on this machine.
"""
from __future__ import annotations

import functools
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from common.constants import ALL_TIERS
from common.util import sha256_hex
from conftest import HARNESS, read_jsonl
from gateway.otlp import spans_of
from processor import crypto
from processor.reference import process_shard, project

GOLDEN = HARNESS / "tests" / "golden"
DEFAULT_BIN = HARNESS / "processor" / "go" / "bin" / "lineage-file-linux-amd64"
BIN = Path(os.environ.get("LINEAGE_GO_BIN", DEFAULT_BIN))


def _skip_reason() -> str | None:
    if not BIN.is_file():
        return f"Go binary not built: {BIN} (make -C processor/go static)"
    if BIN == DEFAULT_BIN and not (sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")):
        return "the static Go binary is linux/amd64"
    return None


pytestmark = pytest.mark.skipif(_skip_reason() is not None, reason=_skip_reason() or "")


@functools.lru_cache(maxsize=1)
def _runnable_bin() -> Path:
    """The binary, copied to a local temporary directory and marked executable, because
    some mounts do not keep execute bits."""
    dst = Path(tempfile.mkdtemp(prefix="lineage_go_")) / BIN.name
    shutil.copyfile(BIN, dst)
    dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return dst


def run_go(tier: str, inp: Path, out: Path, content: Path, keys: Path, sizes: Path | None = None) -> None:
    cmd = [str(_runnable_bin()), "--tier", tier, "--in", str(inp), "--out", str(out),
           "--content-dir", str(content), "--tenant-key-dir", str(keys)]
    if sizes is not None:
        cmd += ["--sizes", str(sizes)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, f"lineage-file {tier} {inp} failed:\n{r.stderr}"


def blob_files(content: Path) -> dict[str, bytes]:
    return {str(p.relative_to(content)): p.read_bytes() for p in sorted(content.rglob("*.bin"))}


def check_go_blobs_decrypt(records: list[dict], content: Path, keys: Path) -> int:
    """Every reference in Go's records resolves, through the reference's crypto.get, to a
    plaintext whose SHA-256 is the record's digest. Returns the number of references."""
    n = 0
    for rec in records:
        tenant = rec["resource"].get("lineage.tenant.id")
        for ref in rec.get("content", []):
            plain, status = crypto.get(content, keys, tenant, ref["id"])
            assert status == "ok", (ref, status)
            assert sha256_hex(plain) == ref["sha256"], ref
            assert ref["uri"] == crypto.uri(tenant, ref["id"])
            n += 1
    return n


# ---------------------------------------------------------------------------- golden corpus

@pytest.mark.parametrize("tier", ALL_TIERS)
def test_golden_records_byte_identical(tier, tmp_path):
    out = tmp_path / f"{tier}.jsonl"
    run_go(tier, GOLDEN / "input.spans.jsonl", out, tmp_path / "content", tmp_path / "keys",
           sizes=tmp_path / "sizes.jsonl")
    assert out.read_bytes() == (GOLDEN / f"{tier}.jsonl").read_bytes()
    sizes = read_jsonl(tmp_path / "sizes.jsonl")
    lines = out.read_bytes().splitlines()
    assert [s["canonical_json_bytes"] for s in sizes] == [len(x) for x in lines]
    assert all(s["tier"] == tier and s["otlp_proto_bytes"] > 0 and s["processing_ns"] >= 0 for s in sizes)


@pytest.mark.parametrize("tier", ALL_TIERS)
def test_edge_golden_records_byte_identical(tier, tmp_path):
    """The edge corpus (tests/golden/edge.*)."""
    out = tmp_path / f"edge.{tier}.jsonl"
    run_go(tier, GOLDEN / "edge.spans.jsonl", out, tmp_path / "content", tmp_path / "keys")
    assert out.read_bytes() == (GOLDEN / f"edge.{tier}.jsonl").read_bytes()
    assert check_go_blobs_decrypt(read_jsonl(out), tmp_path / "content", tmp_path / "keys") >= 0


def test_golden_content_matches_reference(tmp_path):
    """Go's blobs, under the same keys, equal the reference's byte for byte, and each
    decrypts to the reference's plaintext for that content id."""
    keys, go_c, py_c = tmp_path / "keys", tmp_path / "go_content", tmp_path / "py_content"
    plain_by_id: dict[tuple[str, str], bytes] = {}

    def put(tenant, cid, plain):
        plain_by_id[(tenant, cid)] = plain
        crypto.put(py_c, keys, tenant, cid, plain)

    exports = read_jsonl(GOLDEN / "input.spans.jsonl")
    for tier in ALL_TIERS:
        for e in exports:
            project(spans_of(e), tier, "golden", put)
    refs = 0
    for tier in ALL_TIERS:
        out = tmp_path / f"{tier}.jsonl"
        run_go(tier, GOLDEN / "input.spans.jsonl", out, go_c, keys)
        refs += check_go_blobs_decrypt(read_jsonl(out), go_c, keys)
    assert refs > 0
    go_blobs, py_blobs = blob_files(go_c), blob_files(py_c)
    assert go_blobs.keys() == py_blobs.keys() and len(go_blobs) == len(plain_by_id)
    assert go_blobs == py_blobs
    for (tenant, cid), plain in plain_by_id.items():
        assert crypto.get(go_c, keys, tenant, cid) == (plain, "ok")


def test_go_creates_a_missing_tenant_key_that_the_reference_can_use(tmp_path):
    keys, go_c = tmp_path / "keys", tmp_path / "content"
    out = tmp_path / "t1.jsonl"
    run_go("t1", GOLDEN / "input.spans.jsonl", out, go_c, keys)
    assert sorted(p.name for p in keys.iterdir()) == ["A.key", "B.key"]
    assert all(len(p.read_bytes()) == 32 for p in keys.iterdir())
    assert check_go_blobs_decrypt(read_jsonl(out), go_c, keys) > 0


# ---------------------------------------------------------------------------- edge cases

def _attr(span: dict, key: str) -> dict | None:
    return next((a for a in span["attributes"] if a["key"] == key), None)


def _get_any(span, key):
    return json.loads(_attr(span, key)["value"]["stringValue"])


def _set_any(span, key, value):
    _attr(span, key)["value"] = {"stringValue": json.dumps(value, ensure_ascii=False)}


def _spans(export):
    return export["resourceSpans"][0]["scopeSpans"][0]["spans"]


def _edge_exports() -> list[dict]:
    """Golden requests mutated to reach the reference's less travelled paths
    (the edge cases listed in processor/PROFILE.md). Each keeps its own request id."""
    plain, retrieval, tool = read_jsonl(GOLDEN / "input.spans.jsonl")
    out = []

    def variant(base, n, fn):
        e = json.loads(json.dumps(base))
        for s in _spans(e):
            _attr(s, "lineage.request.id")["value"] = {"stringValue": f"edge{n}"}
        fn(_spans(e))
        out.append(e)

    def empty_docs(sp):
        _set_any(sp[0], "gen_ai.retrieval.documents", [])

    def one_doc_without_content(sp):
        docs = _get_any(sp[0], "gen_ai.retrieval.documents")
        del docs[1]["content"]
        docs[0]["score"] = 1e-05
        _set_any(sp[0], "gen_ai.retrieval.documents", docs)

    def two_part_user_message(sp):
        m = _get_any(sp[0], "gen_ai.input.messages")
        m[1]["parts"].append({"type": "text", "content": "second part é\U0001F600 \x01"})
        _set_any(sp[0], "gen_ai.input.messages", m)

    def non_text_user_part(sp):
        m = _get_any(sp[0], "gen_ai.input.messages")
        m[1]["parts"] = [{"type": "uri", "modality": "image", "uri": "file:///x.png"}]
        _set_any(sp[0], "gen_ai.input.messages", m)

    def int_equals_bool_across_spans(sp):
        _attr(sp[-1], "lineage.engine.batch_invariant")["value"] = {"intValue": "1"}

    def other_operation_and_system_instructions(sp):
        _attr(sp[0], "gen_ai.operation.name")["value"] = {"stringValue": "text_completion"}
        sp[0]["attributes"].append({"key": "gen_ai.system_instructions",
                                    "value": {"stringValue": '[{"type":"text","content":"be brief"}]'}})

    def no_end_user_on_first_chat(sp):
        _attr(sp[1], "lineage.evidence.origin")["value"] = {
            "arrayValue": {"values": [{"stringValue": "template"}, {"stringValue": "template"}]}}

    for n, (base, fn) in enumerate([
        (retrieval, empty_docs), (retrieval, one_doc_without_content), (plain, two_part_user_message),
        (plain, non_text_user_part), (tool, int_equals_bool_across_spans),
        (plain, other_operation_and_system_instructions), (retrieval, no_end_user_on_first_chat),
    ]):
        variant(base, n, fn)
    return out


def test_edge_cases_match_reference(tmp_path):
    inp = tmp_path / "edge.spans.jsonl"
    exports = _edge_exports()
    inp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in exports), encoding="utf-8")
    from common.util import canonical_json
    for tier in ALL_TIERS:
        want = "".join(canonical_json(project(spans_of(e), tier, "edge", lambda *a: None)) + "\n" for e in exports)
        out = tmp_path / f"{tier}.jsonl"
        run_go(tier, inp, out, tmp_path / "content", tmp_path / "keys")
        assert out.read_text(encoding="utf-8") == want, tier


# ---------------------------------------------------------------------------- tiny-run corpus

@pytest.fixture(scope="module")
def tiny_raw(tmp_path_factory) -> Path:
    """A tiny mock run's directory (raw spans of every arm and its tenant keys)."""
    given = os.environ.get("LINEAGE_PARITY_RUN_DIR")
    if given:
        run = Path(given)
        assert (run / "raw").is_dir(), f"{run} has no raw/"
        return run
    run = tmp_path_factory.mktemp("go_parity") / "tiny"
    r = subprocess.run([sys.executable, "run_local.py", "--tiny", "--run-dir", str(run)],
                       cwd=HARNESS, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return run


def test_tiny_run_parity_every_arm_and_tier(tiny_raw, tmp_path):
    """Run reference.py and the Go binary on the raw spans of every arm and shard, for
    every tier, and compare records and blobs."""
    shards = sorted(tiny_raw.glob("raw/*/*.spans.jsonl"))
    assert shards
    ref_run = tmp_path / "ref_run"
    shutil.copytree(tiny_raw / "keys", ref_run / "keys")
    keys = ref_run / "keys"
    go_c = tmp_path / "go_content"
    compared = mismatched = refs = 0
    per_arm: dict[str, list[int]] = {}
    for spans_file in shards:
        arm, shard = spans_file.parent.name, spans_file.name.split(".")[0]
        dst = ref_run / "raw" / arm / spans_file.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(spans_file, dst)
        process_shard(ref_run, arm, shard, ALL_TIERS)
        for tier in ALL_TIERS:
            want = (ref_run / "records" / arm / tier / f"{shard}.jsonl").read_bytes().splitlines()
            out = tmp_path / "go" / arm / tier / f"{shard}.jsonl"
            out.parent.mkdir(parents=True, exist_ok=True)
            run_go(tier, spans_file, out, go_c, keys)
            got = out.read_bytes().splitlines()
            assert len(got) == len(want), (arm, shard, tier, len(got), len(want))
            bad = sum(1 for a, b in zip(got, want) if a != b)
            compared += len(want)
            mismatched += bad
            c = per_arm.setdefault(arm, [0, 0])
            c[0] += len(want)
            c[1] += bad
            refs += check_go_blobs_decrypt([json.loads(x) for x in got], go_c, keys)
    go_blobs, py_blobs = blob_files(go_c), blob_files(ref_run / "content")
    blob_mismatch = sum(1 for k in py_blobs if go_blobs.get(k) != py_blobs[k]) + len(go_blobs.keys() - py_blobs.keys())
    summary = (f"[go parity] {len(shards)} shards, {compared} records compared, {mismatched} mismatched; "
               f"{refs} references decrypted; {len(py_blobs)} reference blobs, {len(go_blobs)} Go blobs, "
               f"{blob_mismatch} blob mismatches; per arm (records, mismatched): {per_arm}")
    print(summary)
    assert mismatched == 0, summary
    assert blob_mismatch == 0 and go_blobs.keys() == py_blobs.keys(), summary


# ---------------------------------------------------------------------------- the pipeline stage

def _stage_copy(tiny_raw: Path, dst: Path) -> Path:
    """A run directory with the main arm's raw spans, records, keys and content of the tiny run."""
    for rel in ("workload", "keys", "raw/main", "records/main", "content"):
        shutil.copytree(tiny_raw / rel, dst / rel)
    for f in (dst / "records" / "main").glob("_*.go_*"):
        f.unlink()
    return dst


def test_pipeline_stage_reports_parity_and_sizes(tiny_raw, tmp_path):
    from analysis.score import bytes_table
    from processor.go_parity import check_shard
    run = _stage_copy(tiny_raw, tmp_path / "run")
    shards = sorted(p.name.split(".")[0] for p in (run / "raw" / "main").glob("*.spans.jsonl"))
    for sh in shards:
        r = check_shard(run, "main", sh, work_dir=tmp_path / "w")
        n = sum(len((run / "records" / "main" / t / f"{sh}.jsonl").read_bytes().splitlines()) for t in ALL_TIERS)
        assert r["status"] == "ok" and r["records_compared"] == n and r["mismatches"] == 0, r
        assert r["blobs_compared"] > 0 and r["blob_mismatches"] == 0
        sizes = read_jsonl(run / "records" / "main" / f"_{sh}.go_sizes.jsonl")
        assert len(sizes) == n and all(s["match"] and s["otlp_proto_bytes"] > s["canonical_json_bytes"] > 0 for s in sizes)
    rows = list(__import__("csv").DictReader(open(bytes_table(run, "main"), encoding="utf-8")))
    assert rows and all(r["otlp_proto_bytes"] != "" for r in rows)
    summary = json.loads((run / "scores" / "go_parity_main.json").read_text())
    assert summary["status"] == "ok" and summary["shards"] == len(shards)


def test_pipeline_stage_reports_a_differing_record_and_withholds_its_size(tiny_raw, tmp_path):
    from analysis.score import bytes_table
    from processor.go_parity import check_shard
    run = _stage_copy(tiny_raw, tmp_path / "run")
    f = run / "records" / "main" / "t0" / "000.jsonl"
    lines = f.read_bytes().splitlines(keepends=True)
    rec = json.loads(lines[1])
    rec["resource"]["lineage.tenant.policy_version"] = "tampered"
    lines[1] = (json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    f.write_bytes(b"".join(lines))
    for sh in sorted(p.name.split(".")[0] for p in (run / "raw" / "main").glob("*.spans.jsonl")):
        if sh != "000":
            assert check_shard(run, "main", sh)["status"] == "ok"
    r = check_shard(run, "main", "000")
    assert r["status"] == "mismatch" and r["mismatches"] == 1
    fm = r["first_mismatch"]
    assert fm["tier"] == "t0" and fm["line"] == 2 and fm["request_id"] == rec["resource"]["lineage.request.id"]
    assert fm["kind"] == "differs" and fm["byte_offset"] > 0
    assert "continues on the reference records" in r["note"]
    rows = list(__import__("csv").DictReader(open(bytes_table(run, "main"), encoding="utf-8")))
    blank = [x for x in rows if x["otlp_proto_bytes"] == ""]
    assert [(x["tier"], x["request_id"]) for x in blank] == [("t0", fm["request_id"])]
