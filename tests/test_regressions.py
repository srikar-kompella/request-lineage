"""Regression tests: erasure and redaction, single storage of the user's turn, the P3 generation
path, smoke subsets, local-disk staging, failure attribution and score metadata."""
import json
import random
import re
import shutil
from pathlib import Path

import pytest

from analysis.schema import SCORE_COLUMNS
from conftest import HARNESS, read_csv, read_jsonl
from ledger.ledger import Ledger, implicates, verify_all
from processor import crypto

F5_COLUMNS = ["tool_called_capture", "tool_kind", "n_calls_capture", "finish_reason_capture", "capped",
              "guardrail_decision", "model_floated", "gpu_class_capture", "gpu_class_replay",
              "engine_layout_capture", "engine_layout_replay", "shared_replay_from"]


# ---------------------------------------------------------------- F1 user erasure
def _erased_copy(tiny_run, cond):
    run, _ = tiny_run
    copy = run.parent / f"{run.name}_erase_{cond}"
    return run, copy, json.loads((copy / "erasure.json").read_text())


def test_user_erasure_leaves_no_user_id_in_records_ledgers_blobs_or_workload(tiny_run):
    from inject.erasure import top_user
    run, copy, er = _erased_copy(tiny_run, "user")
    uid = top_user(read_jsonl(run / "workload" / "requests.jsonl"))
    assert re.fullmatch(r"u[AB]\d{4}", uid) and er["scope"] == "user"
    assert uid in (run / "workload" / "requests.jsonl").read_text()        # the main run is untouched
    for f in list(copy.rglob("*.jsonl")) + list(copy.rglob("*.json")):
        if f.name != "erasure.json" and "scores" not in f.parts:
            assert uid not in f.read_text(encoding="utf-8"), f
    for f in copy.rglob("*.sqlite"):
        assert uid.encode() not in f.read_bytes(), f
    for tenant_dir in (copy / "content").iterdir():
        for blob in tenant_dir.iterdir():
            plain, status = crypto.get(copy / "content", copy / "keys", tenant_dir.name, blob.stem)
            assert status == "ok" and uid.encode() not in plain


def test_user_erasure_strips_t2_content_and_reports_per_tier(tiny_run):
    _, copy, er = _erased_copy(tiny_run, "user")
    erased = set(er["request_ids"])
    for f in (copy / "records" / "main" / "t2").glob("*.jsonl"):
        for rec in read_jsonl(f):
            if rec["resource"]["lineage.request.id"] in erased:
                keys = {k for s in rec["spans"] for k in s["attributes"]}
                assert "gen_ai.input.messages" not in keys and "gen_ai.output.messages" not in keys
    pt = er["per_tier"]
    assert all(v["records_touched"] == len(erased) for v in pt.values())
    assert all(v["record_bytes_removed"] > 0 for v in pt.values())
    assert pt["t2"]["record_bytes_removed"] > 10 * pt["t0"]["record_bytes_removed"]
    assert pt["t1"]["content_bytes_removed"] > pt["t0u"]["content_bytes_removed"] > 0 == pt["t0"]["content_bytes_removed"]


def test_user_erasure_ledgers_verify_and_edits_are_still_detected(tiny_run, tmp_path):
    from inject.records import apply_edit
    _, copy, er = _erased_copy(tiny_run, "user")
    for tier in ("t0", "t0u", "t1", "t2"):
        assert all(v["ok"] for v in verify_all(copy, "main", tier).values()), tier
    erased = set(er["request_ids"])
    tenant = next(r["tenant"] for r in read_jsonl(tiny_run[0] / "workload" / "requests.jsonl")
                  if r["request_id"] in erased)
    src = copy / "ledger" / "main" / "t0u" / f"{tenant}.sqlite"
    lg = Ledger(src)
    seqs = dict(lg.db.execute("SELECT request_id, seq FROM records"))
    lg.close(write_head=False)
    kept = next(s for r, s in sorted(seqs.items()) if r not in erased)
    red = next(s for r, s in sorted(seqs.items()) if r in erased)
    for seq, kind in ((kept, "payload"), (kept, "payload+chain"), (red, "redacted")):
        work = tmp_path / f"{seq}{kind}.sqlite"
        shutil.copy(src, work)
        shutil.copy(src.with_suffix(".witness.jsonl"), work.with_suffix(".witness.jsonl"))
        if kind == "redacted":
            import sqlite3
            db = sqlite3.connect(work)
            db.execute("DROP TRIGGER redacted_no_update")
            db.execute("UPDATE redacted SET payload=? WHERE seq=?", (b'{"edited":true}', seq))
            db.commit()
            db.close()
        else:
            apply_edit(work, seq, kind, random.Random(3))
        w = Ledger(work)
        res = w.verify()
        w.close(write_head=False)
        assert not res["ok"] and implicates(res, seq), kind


def test_shared_blobs_survive_user_erasure(tiny_run):
    """Content is shared by plaintext; a blob another request uses must not be deleted."""
    run, copy, er = _erased_copy(tiny_run, "user")
    s = tiny_run[1]["p3_user"]
    assert s["survivors_changed"] == 0
    assert sum(v["content_bytes_kept_shared"] for v in er["per_tier"].values()) > 0


def test_user_erasure_removes_blobs_that_only_erased_requests_reference_in_any_arm(tiny_run):
    """The copy carries the whole content store, so blobs of the user's requests in other arms
    (main_real, r_conc, ...) must go too, unless a surviving request references the same text."""
    run, copy, er = _erased_copy(tiny_run, "user")
    erased = set(er["request_ids"])
    keep, gone = set(), set()
    for f in (run / "records").glob("*/*/*.jsonl"):
        for rec in read_jsonl(f):
            rid = rec.get("resource", {}).get("lineage.request.id") or rec.get("correlation_id")
            for ref in rec.get("content", []):
                (gone if rid in erased else keep).add((rec["resource"]["lineage.tenant.id"], ref["id"]))
    assert gone - keep
    assert not [k for k in gone - keep if crypto.blob_path(copy / "content", *k).exists()]
    assert all(crypto.blob_path(copy / "content", *k).exists() for k in keep
               if crypto.blob_path(run / "content", *k).exists())
    assert er["other_arms"]["blobs_removed"] > 0 and er["n_requests_in_arm"] == len(erased)


def test_tenant_erasure_reports_t2_content_left_in_clear(tiny_run):
    """Key destruction does not reach content embedded in t2 metadata records; the report says so."""
    _, copy, er = _erased_copy(tiny_run, "tenant")
    left = {t: v["record_content_bytes_readable_after"] for t, v in er["per_tier"].items()}
    assert left["t2"] > 0 and all(v == 0 for t, v in left.items() if t != "t2")
    _, ucopy, uer = _erased_copy(tiny_run, "user")
    assert all(v["record_content_bytes_readable_after"] == 0 for v in uer["per_tier"].values())


def test_erasure_work_dir_keeps_the_callers_directory_and_matches(tiny_run, tmp_path):
    from inject.erasure import erase
    run, copy, er = _erased_copy(tiny_run, "user")
    wd = tmp_path / "work"
    wd.mkdir()
    (wd / "sentinel").write_text("keep")
    out = erase(run, tmp_path / "out", "user", work_dir=wd)
    assert (wd / "sentinel").read_text() == "keep"
    assert out["per_tier"] == er["per_tier"] and out["other_arms"] == er["other_arms"]
    assert sorted(p.name for p in (tmp_path / "out" / "content" / "A").iterdir()) == \
        sorted(p.name for p in (copy / "content" / "A").iterdir())


def test_forged_tombstones_and_rewritten_redactions_are_detected(tmp_path):
    """Tombstones are witnessed externally (F1 hardening): deleting a payload under a forged
    tombstone, or rewriting a redacted payload together with its tombstone digest, is flagged."""
    import sqlite3
    from common.util import sha256_hex
    src = tmp_path / "a.sqlite"
    lg = Ledger(src, commit_every=10)
    for i in range(1, 26):
        lg.append(f"r{i:03d}", json.dumps({"i": i, "s": "text value"}, sort_keys=True).encode())
    lg.redact({"r010"}, lambda p: b'{"i":10}', "user", "erasure")
    lg.tombstone({"r020"}, "tenant:B", "erasure")
    assert lg.verify()["ok"]
    lg.close()
    for seq, kind in ((7, "forged_tombstone"), (10, "redaction_rewrite")):
        work = tmp_path / f"{kind}.sqlite"
        shutil.copy(src, work)
        shutil.copy(src.with_suffix(".witness.jsonl"), work.with_suffix(".witness.jsonl"))
        db = sqlite3.connect(work)
        for t in ("redacted_no_update", "tombstones_no_update", "payloads_delete_tombstoned"):
            db.execute(f"DROP TRIGGER {t}")
        if kind == "forged_tombstone":
            db.execute("INSERT INTO tombstones(record_seq, request_id, scope, reason) VALUES (7,'r007','x','x')")
            db.execute("DELETE FROM payloads WHERE seq=7")
        else:
            new = b'{"i":10,"edited":1}'
            db.execute("UPDATE redacted SET payload=? WHERE seq=10", (new,))
            db.execute("UPDATE tombstones SET redacted_sha256=? WHERE record_seq=10", (sha256_hex(new),))
        db.commit()
        db.close()
        w = Ledger(work)
        res = w.verify()
        w.close(write_head=False)
        assert not res["ok"] and implicates(res, seq), kind


# ---------------------------------------------------------------- F2 byte tables
def test_t1_and_t2_bytes_hold_the_user_turn_once(tiny_run):
    run, _ = tiny_run
    reqs = {r["request_id"]: r for r in read_jsonl(run / "workload" / "requests.jsonl")}
    for f in (run / "records" / "main" / "t1").glob("*.jsonl"):
        for rec in read_jsonl(f):
            rid = rec["resource"]["lineage.request.id"]
            needle = json.dumps(reqs[rid]["user_turn"], ensure_ascii=False)[1:-1].encode()
            ids = {r["id"] for r in rec["content"]}
            hits = [cid for cid in ids
                    if needle in crypto.get(run / "content", run / "keys", rec["resource"]["lineage.tenant.id"], cid)[0]]
            assert len(hits) == 1, rid
    for f in (run / "records" / "main" / "t2").glob("*.jsonl"):
        for line in f.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            turn = json.dumps(reqs[rec["resource"]["lineage.request.id"]]["user_turn"], ensure_ascii=False)[1:-1]
            assert line.count(turn) == 1
    b = read_csv(run / "scores" / "bytes_main.csv")
    for r in b:
        if r["tier"] == "t1":
            assert int(r["content_refs"]) >= 1 and int(r["content_plain_bytes"]) > 0


def test_retrieval_query_dropped_by_value_and_no_unlisted_attribute():
    """Single storage of the user's turn without an extra attribute: the processor drops the
    retrieval query from t1 and t2 because its text equals the user's turn, and keeps a query
    that differs."""
    import copy as _copy
    from gateway.otlp import spans_of
    from processor.reference import extract_content, project
    exports = read_jsonl(HARNESS / "tests" / "golden" / "input.spans.jsonl")
    spans = next(sp for sp in map(spans_of, exports) if any(s["attributes"].get("gen_ai.operation.name") == "retrieval"
                                                            for s in sp))
    assert not any(k == "lineage.retrieval.query_source" for s in spans for k in s["attributes"])
    elements = lambda sp: {e for e, _, _ in extract_content(sp, dedupe=True)}
    assert "retrieval_query" not in elements(spans)
    t2 = project(spans, "t2", "x")
    assert not any("gen_ai.retrieval.query.text" in s["attributes"] for s in t2["spans"])
    other = _copy.deepcopy(spans)
    ret = next(s for s in other if s["attributes"].get("gen_ai.operation.name") == "retrieval")
    ret["attributes"]["gen_ai.retrieval.query.text"] = "a rewritten query"
    assert "retrieval_query" in elements(other)
    t2o = project(other, "t2", "x")
    assert any(s["attributes"].get("gen_ai.retrieval.query.text") == "a rewritten query" for s in t2o["spans"])


# ---------------------------------------------------------------- F3 P3 generation path
@pytest.mark.parametrize("cond", ["user", "tenant"])
def test_p3_generation_path(tiny_run, cond):
    run, copy, er = _erased_copy(tiny_run, cond)
    rows = read_csv(copy / "scores" / f"p3_{cond}.csv")
    erased = set(er["request_ids"])
    s1000 = {r["request_id"] for r in read_jsonl(run / "workload" / "requests.jsonl") if r["in_s1000"]}
    assert {r["request_id"] for r in rows} == s1000 - erased and rows
    assert all(r["paired_pr_equal"] == "1" and r["paired_or_equal"] == "1" for r in rows)
    assert all(r["generated_by_task"].startswith("rep-p3_") and r["shared_replay_from"] == "" for r in rows)
    assert all(r["replay_task_id"] != r["capture_task_id"] for r in rows)


# ---------------------------------------------------------------- F4 smoke subsets
@pytest.fixture(scope="session")
def smoke_run(tmp_path_factory):
    import run_local
    run = tmp_path_factory.mktemp("smoke") / "tiny"
    return run, run_local.run_all(run, inproc=True, smoke_k=40)


def test_smoke_runs_every_arm_on_the_subset(smoke_run):
    from common.arms import REPLAY_ORDER
    from common.paths import RunPaths
    from workload.build import smoke_ids
    run, s = smoke_run
    paths = RunPaths(run)
    keep = smoke_ids(paths, "s1000", 40)
    reqs = {r["request_id"]: r for r in read_jsonl(run / "workload" / "requests.jsonl")}
    assert len(keep) <= 40
    for st in ("plain", "retrieval", "tool_derivable", "tool_live", "guardrail"):
        avail = sum(1 for r in reqs.values() if r["in_s1000"] and r["stratum"] == st)
        assert sum(1 for r in keep if reqs[r]["stratum"] == st) >= min(4, avail)
    for arm in REPLAY_ORDER:
        ids = {r["request_id"] for r in read_csv(run / "scores" / f"{arm}.csv")}
        assert ids and ids <= keep, arm
    assert s["consistency_det"]["n"] == 100 and s["consistency_real"]["n"] == 100
    assert smoke_ids(paths, "s1000", 40) == keep                 # deterministic
    assert s["p6"]["detected"] == s["p6"]["n"]
    assert s["p3_user"]["survivors_changed"] == 0 and s["p3_tenant"]["survivors_changed"] == 0


# ---------------------------------------------------------------- F5, F7, F8 columns
def test_per_request_columns(tiny_run):
    run, _ = tiny_run
    assert set(F5_COLUMNS) <= set(SCORE_COLUMNS) and "or_failure_attribution" in SCORE_COLUMNS
    rows = read_csv(run / "scores" / "main.csv")
    assert set(F5_COLUMNS) <= set(rows[0])
    reqs = {r["request_id"]: r for r in read_jsonl(run / "workload" / "requests.jsonl")}
    kind = {"calculator": "calculator", "catalog_lookup": "versioned_lookup", "stock_lookup": "live_lookup", "clock": "clock"}
    for r in rows:
        sub = reqs[r["request_id"]]["sub"]
        assert r["tool_kind"] == (kind[sub] if r["tool_called_capture"] == "1" else "")
        assert r["capped"] == str(int(r["finish_reason_capture"] == "length"))
        assert r["model_floated"] == "0" and r["gpu_class_capture"] == r["gpu_class_replay"] == "H100"
    assert all(r["model_floated"] == "1" for r in read_csv(run / "scores" / "f_model.csv"))
    # A11 (D3): the default-mode arms have their own replays; a share may only come from the arm itself
    for arm in ("r_conc", "r_conc_real", "seqref", "seqref_real", "seqref_real_nopc"):
        rows = read_csv(run / "scores" / f"{arm}.csv")
        assert rows and all(r["shared_replay_from"] in ("", arm) for r in rows), arm


@pytest.mark.parametrize("arm,tier,label", [("f_model", "t0u", "model"), ("p4", "dep_gdigest", "model"),
                                            ("f_hardware", "t0u", "hardware"), ("f_hardware_real", "t0u", "hardware"),
                                            ("r_conc", "t1", "engine_condition"), ("r_conc_real", "t1", "engine_condition")])
def test_or_failure_attribution(tiny_run, arm, tier, label):
    run, _ = tiny_run
    rows = [r for r in read_csv(run / "scores" / f"{arm}.csv") if r["tier"] == tier]
    fails = [r for r in rows if r["pr"] == "1" and r["or_exact"] == "0"]
    assert fails and all(r["or_failure_attribution"] == label for r in fails)
    assert all(r["or_failure_attribution"] == "" for r in rows if r not in fails)


def test_main_has_no_or_failure_with_pr_one_and_labels_are_written(tiny_run):
    run, _ = tiny_run
    assert all(r["or_failure_attribution"] == "" for r in read_csv(run / "scores" / "main.csv"))
    meta = json.loads((run / "scores" / "main.meta.json").read_text())
    assert "by construction" in meta["labels"]["decision_path_completeness"]
    assert "word-count based" in meta["labels"]["regen_token_share"]


# ---------------------------------------------------------------- F6 local-disk staging
def test_cpu_stages_with_work_dir_match_and_need_no_links_or_locks(fresh_run, tmp_path):
    from analysis.score import bytes_table
    from inject.split import build as split
    from inject.stores import apply as inject
    from ledger.ledger import ingest
    from processor.reference import process_shard
    from shim.capture import capture_shard
    for sh in ("000", "001", "002", "003"):
        capture_shard(fresh_run, "main", sh, task="cap-w")
    other = tmp_path / "other"
    shutil.copytree(fresh_run, other)
    for sh in ("000", "001", "002", "003"):
        process_shard(fresh_run, "main", sh)
        process_shard(other, "main", sh, work_dir=tmp_path / f"w{sh}")
    for run, wd in ((fresh_run, None), (other, tmp_path / "wl")):
        ingest(run, "main", "t0u", work_dir=wd)
        inject(run, work_dir=wd and tmp_path / "wi")
        split(run, work_dir=wd and tmp_path / "ws")
        bytes_table(run, "main", work_dir=wd and tmp_path / "wb")
    def snap(d, sub):
        return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted((d / sub).rglob("*"))
                if p.is_file() and p.suffix in (".jsonl", ".csv", ".bin")}
    for sub in ("records", "content", "stores", "scores"):
        assert snap(fresh_run, sub) == snap(other, sub), sub
    assert all(v["ok"] for v in verify_all(other, "main", "t0u", work_dir=tmp_path / "wv").values())
    code = [p for p in HARNESS.rglob("*.py") if "modal_app" not in p.parts and "tests" not in p.parts]
    for p in code:
        t = p.read_text()
        assert not re.search(r"os\.link\(|fcntl|flock\(|lockf\(", t), p
