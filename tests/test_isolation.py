"""DESIGN.md invariants 1, 2 and 8: replay never reads raw/; capture and replay containers
differ on every row; a stage resumed over a partly written shard is byte-identical."""
import glob
import shutil

import pytest

from conftest import read_jsonl
from inject.split import build as split_build
from inject.stores import apply as inject_apply
from processor.reference import process_shard
from replay.replay import replay_shard
from shim.capture import capture_shard
from workload.build import load_plan
from common.paths import RunPaths


def _capture_and_process(run, arm="main", task="cap-x"):
    paths = RunPaths(run)
    for sh in load_plan(paths, "all", "det"):
        capture_shard(run, arm, sh, task=task)
        process_shard(run, arm, sh)
    return paths


def _snapshot(d):
    return {f: open(f, "rb").read() for f in sorted(glob.glob(str(d / "**" / "*.jsonl"), recursive=True))}


def test_replay_passes_with_raw_deleted(fresh_run):
    paths = _capture_and_process(fresh_run)
    inject_apply(fresh_run)
    split_build(fresh_run)
    # replay twice: with raw/ present, then on a copy with raw/ deleted; results must match
    copy = fresh_run.parent / "noraw"
    shutil.copytree(fresh_run, copy)
    shutil.rmtree(copy / "raw")
    assert not (copy / "raw").exists()
    for run in (fresh_run, copy):
        for arm in ("main", "f_corpus", "f_template"):
            for sh in load_plan(RunPaths(run), "all" if arm == "main" else "s1000", "det"):
                replay_shard(run, arm, sh, task="rep-x")
    a, b = _snapshot(fresh_run / "replay"), _snapshot(copy / "replay")
    assert a and [k.replace(str(fresh_run), "") for k in a] == [k.replace(str(copy), "") for k in b]
    assert list(a.values()) == list(b.values())
    assert not (copy / "raw").exists()


def test_replay_refuses_the_capture_container(fresh_run):
    _capture_and_process(fresh_run, task="same-id")
    with pytest.raises(RuntimeError, match="capture task id"):
        replay_shard(fresh_run, "main", "000", task="same-id")


def test_capture_and_replay_task_ids_differ_on_every_row(tiny_run):
    run, _ = tiny_run
    n = 0
    for f in glob.glob(str(run / "replay" / "*" / "*" / "*.jsonl")):
        for r in read_jsonl(f):
            assert r["task_id"] and r["capture_task_id"] and r["task_id"] != r["capture_task_id"]
            if r["generated_by_task"]:
                assert r["generated_by_task"] != r["capture_task_id"]
            n += 1
    assert n > 1000
    for f in glob.glob(str(run / "raw" / "*" / "*.outputs.jsonl")):
        assert all(r["task_id"].startswith("cap-") for r in read_jsonl(f))


def test_p0_group_a_shares_one_container(tiny_run):
    run, _ = tiny_run
    for f in glob.glob(str(run / "raw" / "p0_*" / "*.A.outputs.jsonl")):
        rows = read_jsonl(f)
        assert {r["run"] for r in rows} == {"A1", "A2", "A3"}
        assert len({r["task_id"] for r in rows}) == 1


def _interrupt(fn, path_glob, run, **kw):
    """Run fn with a limit (a kill mid-shard), tear the last line of every file, then resume."""
    fn(limit=7, **kw)
    for f in glob.glob(str(run / path_glob), recursive=True):
        data = open(f, "rb").read()
        if data:
            with open(f, "ab") as fh:
                fh.write(b'{"request_id": "torn')      # a partial line from the kill
    fn(**kw)


def test_capture_resume_is_byte_identical(fresh_run, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(fresh_run, other)
    capture_shard(fresh_run, "main", "000", task="cap-r")
    _interrupt(lambda **k: capture_shard(other, "main", "000", task="cap-r", **k), "raw/**/000*", other)
    a, b = _snapshot(fresh_run / "raw"), _snapshot(other / "raw")
    assert a and list(a.values()) == list(b.values())


def test_processor_and_replay_resume_are_byte_identical(fresh_run, tmp_path):
    _capture_and_process(fresh_run, task="cap-r")
    inject_apply(fresh_run)
    split_build(fresh_run)
    other = tmp_path / "other"
    shutil.copytree(fresh_run, other)
    # processor: redo shard 001 in `other` with an interruption
    shutil.rmtree(other / "records")
    for sh in load_plan(RunPaths(other), "all", "det"):
        if sh == "001":
            _interrupt(lambda **k: process_shard(other, "main", sh, **k), "records/**/*001*", other)
        else:
            process_shard(other, "main", sh)
    split_build(other)
    ra = {k.replace(str(fresh_run), ""): v for k, v in _snapshot(fresh_run / "records").items()}
    rb = {k.replace(str(other), ""): v for k, v in _snapshot(other / "records").items()}
    assert ra == rb
    # replay: uninterrupted in one, interrupted and resumed in the other
    replay_shard(fresh_run, "main", "002", task="rep-r")
    _interrupt(lambda **k: replay_shard(other, "main", "002", task="rep-r", **k), "replay/**/*002*", other)
    pa = {k.replace(str(fresh_run), ""): v for k, v in _snapshot(fresh_run / "replay").items()}
    pb = {k.replace(str(other), ""): v for k, v in _snapshot(other / "replay").items()}
    assert pa and pa == pb


def test_p0_group_a_resumed_in_another_container_is_requeued(fresh_run):
    from shim.capture import capture_p0
    sh = load_plan(RunPaths(fresh_run), "p0_det", "det")
    sh = sorted(sh)[0]
    out = fresh_run / "raw" / "p0_det" / f"{sh}.A.outputs.jsonl"
    capture_p0(fresh_run, "p0_det", sh, "A", task="cA1")
    full = out.read_bytes()
    # simulate a crash after A1: drop the A2/A3 commits, then resume in a new container
    done = fresh_run / "raw" / "p0_det" / f"{sh}.A.done"
    keep = [x for x in done.read_text().splitlines() if x.startswith("A1/")]
    done.write_text("\n".join(keep) + "\n")
    capture_p0(fresh_run, "p0_det", sh, "A", task="cA2")
    rows = read_jsonl(out)
    assert {r["task_id"] for r in rows} == {"cA2"} and len(rows) * 1 == len(full.splitlines())
    assert (fresh_run / "raw" / "p0_det" / f"{sh}.A.requeue.jsonl").exists()


def test_concurrent_replay_is_deterministic_and_matches_sequential(fresh_run, tmp_path):
    _capture_and_process(fresh_run, task="cap-c")
    inject_apply(fresh_run)
    runs = {}
    for label, conc in (("c16a", 16), ("c16b", 16), ("c1", 1)):
        d = tmp_path / label
        shutil.copytree(fresh_run, d)
        replay_shard(d, "main", "000", task="rep-c", concurrency=conc)
        runs[label] = {k.replace(str(d), ""): v for k, v in _snapshot(d / "replay").items()}
    assert runs["c16a"] == runs["c16b"]
    def core(snap):
        out = {}
        for k, v in snap.items():
            if "_000.shares" in k:
                continue
            for line in v.decode().splitlines():
                r = __import__("json").loads(line)
                out[(k, r["request_id"], r["call_index"])] = (r["prompt_sha256"], r["output_text"])
        return out
    assert core(runs["c16a"]) == core(runs["c1"])
