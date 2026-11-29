"""orchestrate.py on a synthetic plan with fake executors: retries, blocking, placement
refusals, the GPU limit, halts and done-marker skipping. No core stage runs here."""
import json
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS / "modal_app"))

from orchestrate import DirState, error_signature, orchestrate  # noqa: E402


def J(jid, deps=(), gpu="H100", prio=1, distinct=(), stage="s"):
    return {"id": jid, "stage": stage, "kind": "fake", "priority": prio, "function": "f", "gpu": gpu, "arm": None,
            "shards": [], "n_requests": 1, "depends_on": list(deps), "distinct_from": list(distinct), "engine": None,
            "params": {}, "rule": "test", "est_gpu_s": 0, "est_cpu_s": 0}


class FakePlan:
    def __init__(self, jobs):
        self.jobs, self.smoke, self.smoke_k, self.seed, self.estimated = jobs, False, None, 1, False
        self.by_id = {j["id"]: j for j in jobs}

    def job(self, jid):
        return self.by_id[jid]

    def to_dict(self):
        return {"jobs": self.jobs, "estimated": False}


class FakeExecutor:
    """Jobs finish `hold` polls after submission. behaviour: {job: [outcome, ...]} consumed per
    attempt, outcome in ok, fail, refuse, or ("task", id) for an ok result with that task id."""

    def __init__(self, behaviour=None, hold=1):
        self.behaviour = {k: list(v) for k, v in (behaviour or {}).items()}
        self.hold = hold
        self.running = {}
        self.n = 0
        self.max_gpu = 0
        self.submitted = []

    def submit(self, job, ctx):
        self.n += 1
        h = f"h{self.n}"
        self.running[h] = [job, ctx, self.hold]
        self.submitted.append((job["id"], ctx))
        self.max_gpu = max(self.max_gpu, sum(1 for j, _, _ in self.running.values() if j["gpu"]))
        return h

    def poll(self, timeout):
        out = []
        for h in list(self.running):
            job, ctx, left = self.running[h]
            if left > 1:
                self.running[h][2] -= 1
                continue
            del self.running[h]
            seq = self.behaviour.get(job["id"]) or ["ok"]
            o = seq.pop(0) if len(seq) > 1 else seq[0]
            task = f"t-{job['id']}-{ctx['attempt']}"
            if isinstance(o, tuple):
                task, o = o[1], "ok"
            if o == "ok":
                out.append((h, {"status": "ok", "task_ids": [task]}, None))
            elif o == "refuse":
                out.append((h, {"status": "refused", "task_id": task}, None))
            else:
                out.append((h, None, f"Traceback\nRuntimeError: boom in {job['id']}"))
        return out

    def shard_lists(self):
        return {}

    def committed_requests(self):
        return 0


def run(tmp_path, jobs, ex, **kw):
    state = DirState(tmp_path / "run")
    s = orchestrate(FakePlan(jobs), ex, state, {"run_id": "r"}, poll_s=0, log=lambda *_: None, **kw)
    return s, state.events()


def test_failure_retried_once_and_logged(tmp_path):
    ex = FakeExecutor({"b": ["fail", "ok"]})
    s, ev = run(tmp_path, [J("a"), J("b", ["a"]), J("c", ["b"])], ex)
    assert s["status"] == "complete"
    retries = [e for e in ev if e["event"] == "job_retry"]
    assert [e["job"] for e in retries] == ["b"] and "boom" in retries[0]["error"]
    assert [jid for jid, _ in ex.submitted].count("b") == 2


def test_permanent_failure_blocks_only_dependants(tmp_path):
    ex = FakeExecutor({"b": ["fail", "fail"]})
    jobs = [J("a"), J("b", ["a"]), J("c", ["b"]), J("d", ["a"]), J("e")]
    s, ev = run(tmp_path, jobs, ex)
    assert s["status"] == "incomplete"
    assert set(s["failed"]) == {"b"} and s["blocked"] == ["c"]
    done = {p.stem for p in (tmp_path / "run" / "_driver" / "done").glob("*.json")}
    assert done == {"a", "d", "e"}


def test_done_markers_are_skipped_on_resume(tmp_path):
    jobs = [J("a"), J("b", ["a"])]
    s1, _ = run(tmp_path, jobs, FakeExecutor())
    ex2 = FakeExecutor()
    s2, ev = run(tmp_path, jobs, ex2)
    assert s1["status"] == s2["status"] == "complete"
    assert ex2.submitted == []
    assert [e["event"] for e in ev].count("resume") == 1
    end = [e for e in ev if e["event"] == "run_end"]
    assert len(end) == 2 and "requests_committed_after" in end[-1]


def test_replay_refused_in_capture_container_is_requeued(tmp_path):
    # the replay's first placement lands in the capture's container: the stage refuses
    ex = FakeExecutor({"cap": [("task", "T1")], "rep": ["refuse", "ok"]})
    s, ev = run(tmp_path, [J("cap"), J("rep", ["cap"], distinct=["cap"])], ex)
    assert s["status"] == "complete"
    ctxs = [c for jid, c in ex.submitted if jid == "rep"]
    assert all(c["forbid_tasks"] == ["T1"] for c in ctxs) and len(ctxs) == 2
    assert [e["job"] for e in ev if e["event"] == "job_refused"] == ["rep"]


def test_result_in_forbidden_container_is_discarded_and_reset(tmp_path):
    # P0 B ran concurrently with A and reported A's container: discard, rerun with reset
    ex = FakeExecutor({"A": [("task", "T9")], "B": [("task", "T9"), "ok"]})
    s, ev = run(tmp_path, [J("A"), J("B", distinct=["A"])], ex)
    assert s["status"] == "complete"
    b = [c for jid, c in ex.submitted if jid == "B"]
    assert b[-1]["reset"] is True and "T9" in b[-1]["forbid_tasks"]
    assert any(e["event"] == "job_refused" and e["kind"] == "collision" for e in ev)
    marker = json.loads((tmp_path / "run" / "_driver" / "done" / "B.json").read_text())
    assert marker["task_ids"] != ["T9"]


def test_repeated_refusal_becomes_failure(tmp_path):
    ex = FakeExecutor({"cap": [("task", "T1")], "rep": ["refuse"]})
    s, _ = run(tmp_path, [J("cap"), J("rep", ["cap"], distinct=["cap"])], ex)
    assert "rep" in s["failed"]


def test_never_more_than_ten_gpu_jobs_in_flight(tmp_path):
    jobs = [J(f"g{i}") for i in range(25)] + [J(f"c{i}", gpu=None) for i in range(30)]
    ex = FakeExecutor(hold=3)
    s, _ = run(tmp_path, jobs, ex)
    assert s["status"] == "complete"
    assert ex.max_gpu == 10


def test_priority_orders_submission(tmp_path):
    jobs = [J("low", prio=5), J("high", prio=1), J("mid", prio=3)]
    ex = FakeExecutor()
    run(tmp_path, jobs, ex, gpu_limit=1)
    assert [jid for jid, _ in ex.submitted] == ["high", "mid", "low"]


def test_same_error_on_three_jobs_halts(tmp_path):
    jobs = [J(f"g{i}") for i in range(8)] + [J("later", [f"g{i}" for i in range(8)])]
    ex = FakeExecutor({f"g{i}": ["fail"] for i in range(8)}, hold=1)
    s, ev = run(tmp_path, jobs, ex, gpu_limit=2)
    assert s["status"] == "halted"
    halts = [e for e in ev if e["event"] == "halt"]
    assert len(halts) == 1
    assert len([jid for jid, _ in ex.submitted]) < 16     # it stopped instead of burning every retry


def test_error_signature_masks_ids():
    assert error_signature("x\nRuntimeError: shard 004 task ta-01abcdef99") == error_signature(
        "y\nRuntimeError: shard 007 task ta-01fedcba11")


# ------------------------------------------------------------------ added with app.py
def test_stage_error_result_is_retried_once(tmp_path):
    """run_job_safe returns {"status": "error"} instead of raising; the driver retries it."""
    class ErrEx(FakeExecutor):
        def poll(self, timeout):
            out = super().poll(timeout)
            fixed = []
            for h, res, err in out:
                if err is not None:
                    res, err = {"status": "error", "error": err}, None
                fixed.append((h, res, err))
            return fixed
    ex = ErrEx({"b": ["fail", "ok"]})
    s, ev = run(tmp_path, [J("a"), J("b", ["a"])], ex)
    assert s["status"] == "complete"
    assert [e["job"] for e in ev if e["event"] == "job_retry"] == ["b"]
    assert json.loads((tmp_path / "run" / "_driver" / "done" / "b.json").read_text())["status"] == "ok"


def test_soft_dependency_runs_after_a_failure(tmp_path):
    """Scoring (soft_deps) still runs when a shard failed for good; hard dependants are blocked."""
    jobs = [J("a"), J("b", ["a"]), J("c", ["b"]), J("d"), dict(J("score", ["a", "b", "c", "d"]), soft_deps=True)]
    ex = FakeExecutor({"b": ["fail", "fail"]})
    s, ev = run(tmp_path, jobs, ex)
    assert s["status"] == "incomplete" and set(s["failed"]) == {"b"} and s["blocked"] == ["c"]
    assert (tmp_path / "run" / "_driver" / "done" / "score.json").exists()
    order = [jid for jid, _ in ex.submitted]
    assert order.index("score") > max(i for i, j in enumerate(order) if j == "b")


def test_live_lease_refuses_and_writes_nothing(tmp_path):
    from orchestrate import LeaseHeld
    jobs = [J("a")]
    run(tmp_path, jobs, FakeExecutor())
    rj = tmp_path / "run" / "_driver" / "run.json"
    r = json.loads(rj.read_text())
    assert r["state"] == "ended" and r["sessions"] == 1 and r["status"] == "complete"
    r.update(state="running", driver_id="other-driver", t_end=__import__("time").time())
    rj.write_text(json.dumps(r))
    before = {p: p.read_bytes() for p in (tmp_path / "run").rglob("*") if p.is_file()}
    state = DirState(tmp_path / "run", driver_id="me")
    with pytest.raises(LeaseHeld):
        orchestrate(FakePlan(jobs), FakeExecutor(), state, {"run_id": "r"}, poll_s=0, log=lambda *_: None)
    after = {p: p.read_bytes() for p in (tmp_path / "run").rglob("*") if p.is_file()}
    assert before == after
    r.update(t_end=__import__("time").time() - 10_000)        # a dead driver: the lease expired
    rj.write_text(json.dumps(r))
    s = orchestrate(FakePlan(jobs), FakeExecutor(), DirState(tmp_path / "run", driver_id="me"), {"run_id": "r"},
                    poll_s=0, log=lambda *_: None)
    assert s["status"] == "complete"
    assert json.loads(rj.read_text())["sessions"] == 2


def test_launch_must_match_the_volume(tmp_path):
    from orchestrate import LaunchRefused
    jobs = [J("a")]
    with pytest.raises(LaunchRefused, match="no run"):
        orchestrate(FakePlan(jobs), FakeExecutor(), DirState(tmp_path / "run"), {}, poll_s=0,
                    log=lambda *_: None, expect_existing=True)
    assert not (tmp_path / "run").exists()
    run(tmp_path, jobs, FakeExecutor())
    with pytest.raises(LaunchRefused, match="already exists"):
        orchestrate(FakePlan(jobs), FakeExecutor(), DirState(tmp_path / "run"), {}, poll_s=0,
                    log=lambda *_: None, expect_existing=False)
    smoke = FakePlan(jobs)
    smoke.smoke = True
    with pytest.raises(LaunchRefused, match="main run"):
        orchestrate(smoke, FakeExecutor(), DirState(tmp_path / "run"), {}, poll_s=0, log=lambda *_: None)


def test_interrupted_session_and_orphans_are_journalled(tmp_path):
    """A session that died mid-run (no run_end) is named on resume, and calls it left open are
    handed to the executor's reap() before anything is scheduled."""
    from orchestrate import KillRun

    class Dying(FakeExecutor):
        def call_id(self, h):
            return f"fc-{h}"

        def poll(self, timeout):
            raise KillRun("platform stopped the app")
    jobs = [J("a"), J("b")]
    with pytest.raises(KillRun):
        run(tmp_path, jobs, Dying())

    class Reaper(FakeExecutor):
        reaped = None

        def reap(self, ids):
            Reaper.reaped = list(ids)
            return {"finished": 0, "cancelled": len(ids), "unknown": 0}
    s, ev = run(tmp_path, jobs, Reaper())
    assert s["status"] == "complete"
    names = [e["event"] for e in ev]
    assert names.index("session_interrupted") < names.index("resume") < names.index("orphans_reaped")
    assert Reaper.reaped == ["fc-h1", "fc-h2"]
    assert names.index("orphans_reaped") < max(i for i, n in enumerate(names) if n == "job_submit")
