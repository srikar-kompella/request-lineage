"""The whole driver on the mock engine: plan, orchestrate, stage code, local views and pushes,
with a local directory standing in for the Modal volume (modal_app/local_exec.py).

- a smoke-sized plan completes and produces every file the analysis needs;
- killing the driver at the end of every stage (and inside a capture and a replay job) and
  relaunching yields the same result files as an uninterrupted run;
- a failing job is retried once and logged; a replay placed in the capture container is
  refused and requeued; neither changes any result;
- never more than 10 GPU jobs in flight;
- the driver reproduces run_local.py's scores.
No modal import, no network, no GPU."""
import csv
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS / "modal_app"))

import plan as P  # noqa: E402
import stages  # noqa: E402
from local_exec import LocalExecutor, run_local_driver  # noqa: E402
from orchestrate import KillRun  # noqa: E402

RUN = "drv"
TASK = re.compile(r"local-([A-Za-z0-9_.]+)-\d+")


@pytest.fixture(autouse=True)
def _fixed(monkeypatch):
    monkeypatch.setenv("LINEAGE_FIXED_TIME", "1")
    for k in ("MOCK_MODE", "MOCK_DRIFT_SALT", "LINEAGE_GPU_CLASS", "LINEAGE_TASK_ID"):
        monkeypatch.delenv(k, raising=False)


def launch(root: Path, smoke=True, **ex_kw):
    vol = root / "vol"
    ex = LocalExecutor(vol, root / "work", RUN, P.SMOKE_K if smoke else None, **ex_kw)
    return run_local_driver(vol, RUN, smoke, executor=ex), ex


@pytest.fixture(scope="module")
def baseline(tmp_path_factory):
    os.environ["LINEAGE_FIXED_TIME"] = "1"
    root = tmp_path_factory.mktemp("baseline")
    summary, ex = launch(root)
    return root / "vol" / RUN, summary, ex


# ------------------------------------------------------------------ comparison
SKIP_PARTS = ("_driver", "sidecars", "keys", "content")


def result_files(run: Path) -> dict[str, bytes]:
    out = {}
    for f in sorted(run.rglob("*")):
        rel = f.relative_to(run)
        if not f.is_file() or rel.parts[0] in SKIP_PARTS or f.suffix == ".sqlite":
            continue
        out[TASK.sub(r"local-\1", rel.as_posix())] = TASK.sub(r"local-\1", f.read_bytes().decode("utf-8", "replace"))
    return out


def content_plaintexts(run: Path) -> dict[str, bytes]:
    from processor import crypto
    out = {}
    for f in sorted((run / "content").rglob("*.bin")):
        tenant, cid = f.parent.name, f.stem
        plain, status = crypto.get(run / "content", run / "keys", tenant, cid)
        assert status == "ok", (f, status)
        out[f"{tenant}/{cid}"] = plain
    return out


def assert_same_results(a: Path, b: Path) -> None:
    fa, fb = result_files(a), result_files(b)
    assert sorted(fa) == sorted(fb), sorted(set(fa) ^ set(fb))[:10]
    diff = [k for k in fa if fa[k] != fb[k]]
    assert not diff, diff[:10]
    assert content_plaintexts(a) == content_plaintexts(b)


# ------------------------------------------------------------------ tests
def test_smoke_plan_completes(baseline):
    run, summary, ex = baseline
    assert summary["status"] == "complete", summary
    assert summary["done"] == summary["total"] and not summary["failed"]
    plan = json.loads((run / "_driver" / "plan.json").read_text())
    assert not plan["estimated"]
    for name in ["main.csv", "main_real.csv", "f_hardware.csv", "p4.csv", "p0_p0_det.csv", "p0_consistency_det.csv",
                 "bytes_main.csv", "summary.txt", "summary.json", "score_job.json"]:
        assert (run / "scores" / name).exists(), name
    for cond in ("user", "tenant"):
        assert (run / f"erase_{cond}" / "erasure.json").exists()
        assert (run / f"erase_{cond}" / "scores" / f"p3_{cond}.csv").exists()
    assert (run / "inject" / "p6_summary.json").exists()
    assert (run / "stores" / "templates" / "aliases.json").read_text() != \
        (run / "stores_injected" / "templates" / "aliases.json").read_text()      # captures saw pristine stores
    p4 = json.loads((run / "_driver" / "done" / "replay.p4.all.json").read_text())
    assert p4["engine"]["engine"] == "lazy-router" and p4["engine"]["started"] == {}   # every P4 output shared
    # A11 (D4): sidecars/ also holds one engine record per engine start (engine.<task>.<k>.json)
    side = [f for f in (run / "sidecars").glob("*.json") if not f.name.startswith("engine")]
    assert len(side) == summary["total"]
    engines = [json.loads(f.read_text()) for f in (run / "sidecars").glob("engine.*.json")]
    assert engines and all(e["batch_invariant_actual"] == e["batch_invariant_requested"] for e in engines)
    modes = json.loads((run / "scores" / "engine_modes.json").read_text())
    assert modes["checked"] > 0 and modes["problems"] == []
    assert all(json.loads(s.read_text())["status"] == "ok" for s in side)
    ev = [json.loads(x) for x in (run / "_driver" / "journal.jsonl").read_text().splitlines()]
    assert ev[0]["event"] == "run_start" and ev[-1]["event"] == "run_end"
    assert ev[-1]["requests_committed_after"] > 0


def test_capture_and_replay_never_share_a_task(baseline):
    run, _, _ = baseline
    for f in (run / "scores").glob("*.csv"):
        rows = list(csv.DictReader(f.open()))
        if rows and "replay_task_id" in rows[0]:
            assert all(r["replay_task_id"] != r["capture_task_id"] for r in rows), f.name


def test_never_more_than_ten_gpu_jobs_in_flight(baseline):
    _, _, ex = baseline
    assert ex.max_gpu_outstanding == P.GPU_LIMIT


def test_kill_after_every_stage_then_resume(baseline, tmp_path):
    run, _, base_ex = baseline
    order = [h["job"] for h in base_ex.history]
    plan = json.loads((run / "_driver" / "plan.json").read_text())
    stage_of = {j["id"]: j["stage"] for j in plan["jobs"]} | {"prepare": "prepare"}
    ends = sorted({max(i for i, jid in enumerate(order) if stage_of[jid] == st) + 1
                   for st in set(stage_of.values())})[:-1]          # the last stage's end is the run's end
    done_so_far, kills = 0, 0
    for k in ends:
        with pytest.raises(KillRun):
            launch(tmp_path, kill_after=k - done_so_far)
        kills += 1
        done_so_far = len(list((tmp_path / "vol" / RUN / "_driver" / "done").glob("*.json")))
    summary, _ = launch(tmp_path)
    assert summary["status"] == "complete" and kills >= 4
    ev = [json.loads(x) for x in (tmp_path / "vol" / RUN / "_driver" / "journal.jsonl").read_text().splitlines()]
    resumes = [e for e in ev if e["event"] == "resume"]
    assert len(resumes) == kills and all("requests_committed_before" in e for e in resumes)
    assert_same_results(run, tmp_path / "vol" / RUN)


def test_kill_inside_a_capture_and_a_replay_job(baseline, tmp_path, monkeypatch):
    """The driver dies part-way through a shard; the relaunch resumes the shard from the
    rows the dead container had pushed."""
    run, _, _ = baseline
    real = stages.call_core
    hits = {"capture_shard": 0, "replay_shard": 0}

    def dying(fn, *args, **kw):
        name = fn.__name__
        if name in hits and args[1] == "main" and hits[name] == 0:
            hits[name] += 1
            kw = dict(kw, optional=dict(kw.get("optional") or {}, limit=3))
            real(fn, *args, **kw)
            raise KillRun(f"killed inside {name}")
        return real(fn, *args, **kw)
    monkeypatch.setattr(stages, "call_core", dying)
    for _ in range(2):
        with pytest.raises(KillRun):
            launch(tmp_path)
    assert hits == {"capture_shard": 1, "replay_shard": 1}
    partial = tmp_path / "vol" / RUN / "replay" / "main"
    assert any(partial.glob("_*.done"))
    summary, _ = launch(tmp_path)
    assert summary["status"] == "complete"
    assert_same_results(run, tmp_path / "vol" / RUN)


def test_retry_and_refusal_do_not_change_results(baseline, tmp_path):
    run, _, _ = baseline
    summary, ex = launch(tmp_path, fail={"replay.main.all": 1, "process.main_real.all": 1},
                         task_ids={"replay.f_model.all": ["local-capture.main.all-1"]})
    assert summary["status"] == "complete"
    ev = [json.loads(x) for x in (tmp_path / "vol" / RUN / "_driver" / "journal.jsonl").read_text().splitlines()]
    assert sorted(e["job"] for e in ev if e["event"] == "job_retry") == ["process.main_real.all", "replay.main.all"]
    refused = [e for e in ev if e["event"] == "job_refused"]
    assert [e["job"] for e in refused] == ["replay.f_model.all"]
    ran = [h for h in ex.history if h["job"] == "replay.f_model.all"]
    assert ran[0]["result"] == "refused" and "local-capture.main.all-1" in ran[0]["ctx"]["forbid_tasks"]
    assert_same_results(run, tmp_path / "vol" / RUN)


def test_stage_refuses_without_touching_the_volume(tmp_path):
    env = stages.JobEnv(vol_root=tmp_path / "vol", work_root=tmp_path / "work", task_id="T1", gpu_class="H100")
    job = P.build_plan(smoke=True).job("replay.main.all")
    res = stages.run_job(job, {"run_id": RUN, "forbid_tasks": ["T1"], "smoke_k": 40, "engine_mode": "mock"}, env)
    assert res["status"] == "refused"
    assert not (tmp_path / "vol").exists()


def test_driver_reproduces_run_local(baseline, tmp_path):
    """Same seed, same mock: every per-request score equals run_local.py --smoke-k 40, except
    the task-id columns, record_bytes and otlp_proto_bytes (the capture task id is part of each record)."""
    import run_local
    run, _, _ = baseline
    ref = tmp_path / "tiny"
    run_local.run_all(ref, inproc=True, smoke_k=P.SMOKE_K)
    skip = {"capture_task_id", "replay_task_id", "generated_by_task", "task_a", "task_b", "task_c",
            "record_bytes", "otlp_proto_bytes", "record_ident_num_bytes"}
    pairs = [(ref / "scores", run / "scores")]
    pairs += [(tmp_path / f"tiny_erase_{c}" / "scores", run / f"erase_{c}" / "scores") for c in ("user", "tenant")]
    n = 0
    for a, b in pairs:
        for f in sorted(a.glob("*.csv")):
            ra = [{k: v for k, v in r.items() if k not in skip} for r in csv.DictReader(f.open())]
            rb = [{k: v for k, v in r.items() if k not in skip} for r in csv.DictReader((b / f.name).open())]
            assert ra == rb, f.name
            n += 1
    assert n >= 20
    for c in ("user", "tenant"):           # the erasure saw every arm's records, as in run_local
        ea = json.loads((tmp_path / f"tiny_erase_{c}" / "erasure.json").read_text())
        eb = json.loads((run / f"erase_{c}" / "erasure.json").read_text())
        for k in ("condition", "request_ids", "n_requests", "key_destroyed", "readability_after",
                  "unique_blob_bytes_deleted"):
            assert ea[k] == eb[k], (c, k)
        strip = lambda pt: {t: {k: v for k, v in d.items() if "record_bytes" not in k} for t, d in pt.items()}
        assert strip(ea["per_tier"]) == strip(eb["per_tier"]), c
    for c in ("user", "tenant"):
        shutil.rmtree(tmp_path / f"tiny_erase_{c}", ignore_errors=True)


def test_a_shard_failing_for_good_voids_nothing_else(tmp_path):
    """replay.f_template fails on both attempts: only it is lost; scoring still runs (soft
    dependencies) and writes every other arm's tables, naming the missing one."""
    summary, ex = launch(tmp_path, fail={"replay.f_template.all": 2})
    run = tmp_path / "vol" / RUN
    assert summary["status"] == "incomplete"
    assert "replay.f_template.all" in summary["failed"] and not summary["blocked"]
    for name in ["main.csv", "main_real.csv", "f_model.csv", "p4.csv", "p0_p0_det.csv", "bytes_main.csv"]:
        assert (run / "scores" / name).exists(), name
    sj = json.loads((run / "scores" / "score_job.json").read_text())
    assert "scores:main" in sj["done"] and any("f_template" in p for p in sj["problems"])
    ev = [json.loads(x) for x in (run / "_driver" / "journal.jsonl").read_text().splitlines()]
    assert [e["job"] for e in ev if e["event"] == "job_failed"][0] == "replay.f_template.all"
    assert not any(e["event"] == "halt" for e in ev)
