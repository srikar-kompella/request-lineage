"""modal_app/modal_exec.py, the executor the driver uses on Modal, with fake call handles
standing in for modal.FunctionCall: completion detection, failure classification, the
driver deadline, orphan reaping, and a whole smoke-sized run on the mock engine whose calls
finish out of order, compared with the in-process executor's run. No modal, no network."""
import json
import random
import sys
from collections import Counter
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS / "modal_app"))

import plan as P  # noqa: E402
import stages  # noqa: E402
from local_exec import LocalExecutor, local_ctx, run_local_driver  # noqa: E402
from modal_exec import BAD_POLL_LIMIT, CANCEL_GRACE_S, DEADLINE_MARGIN_S, ModalExecutor  # noqa: E402
from orchestrate import DirState, orchestrate  # noqa: E402

# Exceptions named as Modal names them: get(timeout=0) on a running call raises TimeoutError;
# a call that hit its own timeout raises FunctionTimeoutError (a subclass).
ModalTimeoutError = type("TimeoutError", (Exception,), {})
FunctionTimeoutError = type("FunctionTimeoutError", (ModalTimeoutError,), {})


class Call:
    def __init__(self, outcomes, object_id="fc-1"):
        self.outcomes = list(outcomes)
        self.object_id = object_id
        self.cancelled = False
        self.terminated = False
        self.gets = 0

    def get(self, timeout=None):
        self.gets += 1
        o = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(o, BaseException):
            raise o
        return o

    def cancel(self, terminate_containers=False):
        self.cancelled = True
        self.terminated = terminate_containers


class OldCall(Call):
    """A client whose cancel() has no terminate_containers argument."""

    def cancel(self):
        self.cancelled = True


class DeadCall(Call):
    def cancel(self, terminate_containers=False):
        raise RuntimeError("call is gone")


class Fn:
    def __init__(self, calls):
        self.calls = list(calls)

    def spawn(self, job, ctx):
        return self.calls.pop(0)


def job(jid="j", fn="f"):
    return {"id": jid, "function": fn, "gpu": "H100"}


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_running_then_done():
    c = Call([ModalTimeoutError(), ModalTimeoutError(), {"status": "ok", "task_ids": ["T"]}])
    ex = ModalExecutor({"f": Fn([c])}, "/nonexistent", sleep=lambda s: None)
    h = ex.submit(job(), {})
    assert ex.call_id(h) == "fc-1"
    assert ex.poll(0) == []
    assert ex.poll(0) == []
    assert ex.poll(0) == [(h, {"status": "ok", "task_ids": ["T"]}, None)]
    assert ex.running == {}


def test_poll_waits_for_the_first_result():
    c = Call([ModalTimeoutError()] * 3 + [{"status": "ok"}])
    sleeps = []
    clock = Clock()

    def sleep(s):
        sleeps.append(s)
        clock.t += s
    ex = ModalExecutor({"f": Fn([c])}, "/x", clock=clock, sleep=sleep, poll_every_s=5)
    ex.submit(job(), {})
    out = ex.poll(60)
    assert len(out) == 1 and sleeps == [5, 5, 5]


@pytest.mark.parametrize("exc", [FunctionTimeoutError("function timed out"), RuntimeError("input lost"),
                                 type("OutputExpiredError", (ModalTimeoutError,), {})("gone")])
def test_failures_are_errors_not_running(exc):
    """A failed call raises its error on every get(); it is tolerated BAD_POLL_LIMIT
    times and reported, with that error, on the next poll. The call is then cancelled."""
    c = Call([exc])
    ex = ModalExecutor({"f": Fn([c])}, "/x", sleep=lambda s: None)
    h = ex.submit(job(), {})
    for _ in range(BAD_POLL_LIMIT):
        assert ex.poll(0) == [] and h in ex.running
    (hh, res, err), = ex.poll(0)
    assert hh == h and res is None and type(exc).__name__ in err and str(exc) in err
    assert c.gets == BAD_POLL_LIMIT + 1 and c.cancelled and c.terminated
    assert ex.running == {} and ex._bad == {}


def test_a_failure_is_reported_within_one_waiting_poll():
    """poll(timeout) keeps asking, so a real failure is not delayed past one driver poll."""
    clock = Clock()

    def sleep(s):
        clock.t += s
    ex = ModalExecutor({"f": Fn([Call([RuntimeError("remote error")])])}, "/x", clock=clock, sleep=sleep,
                       poll_every_s=5)
    ex.submit(job(), {})
    (_, res, err), = ex.poll(60)
    assert res is None and "remote error" in err and clock.t == 5 * BAD_POLL_LIMIT


def test_passing_get_errors_are_tolerated():
    """Two unclassified errors, then the call is seen running (the count starts again), two more,
    then the result: never reported as a failure, never cancelled."""
    glitch = ConnectionError("control plane hiccup")
    c = Call([glitch, glitch, ModalTimeoutError(), glitch, glitch, {"status": "ok"}])
    ex = ModalExecutor({"f": Fn([c])}, "/x", sleep=lambda s: None)
    h = ex.submit(job(), {})
    for _ in range(5):
        assert ex.poll(0) == []
    assert ex.poll(0) == [(h, {"status": "ok"}, None)]
    assert not c.cancelled and ex._bad == {}


def test_bad_polls_are_counted_per_call():
    a = Call([ConnectionError("x"), {"status": "ok", "n": 1}], "fc-a")
    b = Call([RuntimeError("boom")], "fc-b")
    ex = ModalExecutor({"f": Fn([a, b])}, "/x", sleep=lambda s: None)
    ha, hb = ex.submit(job("a"), {}), ex.submit(job("b"), {})
    assert ex.poll(0) == []
    assert ex.poll(0) == [(ha, {"status": "ok", "n": 1}, None)]
    (h, res, err), = ex.poll(0)
    assert h == hb and res is None and "boom" in err and b.cancelled and not a.cancelled


def test_cancel_helper_falls_back_and_never_raises():
    new, old, dead = Call([{}]), OldCall([{}]), DeadCall([{}])
    assert ModalExecutor._cancel(new) is True and new.cancelled and new.terminated
    assert ModalExecutor._cancel(old) is True and old.cancelled
    assert ModalExecutor._cancel(dead) is False


def test_non_dict_result_is_an_error():
    ex = ModalExecutor({"f": Fn([Call([None])])}, "/x", sleep=lambda s: None)
    ex.submit(job(), {})
    (_, res, err), = ex.poll(0)
    assert res is None and "expected dict" in err


def test_driver_deadline_fails_a_call_that_never_ends():
    clock = Clock()
    c = Call([ModalTimeoutError()])
    ex = ModalExecutor({"f": Fn([c])}, "/x", timeouts={"f": 100}, clock=clock, sleep=lambda s: None)
    ex.submit(job(), {})
    clock.t = 100 + DEADLINE_MARGIN_S - 1
    assert ex.poll(0) == [] and not c.cancelled
    clock.t = 100 + DEADLINE_MARGIN_S + 1
    (_, res, err), = ex.poll(0)
    assert res is None and "driver deadline" in err
    assert c.cancelled and c.terminated          # The hung container is stopped


def test_unknown_function_fails_loudly():
    ex = ModalExecutor({}, "/x")
    with pytest.raises(KeyError, match="no Modal function"):
        ex.submit(job(fn="nope"), {})


def test_reap_cancels_only_running_calls():
    calls = {"a": Call([ModalTimeoutError()]), "b": Call([{"status": "ok"}]), "c": Call([RuntimeError("x")])}
    slept = []
    ex = ModalExecutor({}, "/x", from_id=lambda cid: calls[cid], sleep=slept.append)
    out = ex.reap(["a", "b", "c"])
    assert out == {"finished": 2, "cancelled": 1, "unknown": 0}
    assert calls["a"].cancelled and not calls["b"].cancelled and not calls["c"].cancelled
    assert calls["a"].terminated                 # The dead driver's containers are stopped
    assert slept == [CANCEL_GRACE_S]
    calls = {"old": OldCall([ModalTimeoutError()]), "dead": DeadCall([ModalTimeoutError()])}
    out = ModalExecutor({}, "/x", from_id=lambda cid: calls[cid], sleep=slept.append).reap(["old", "dead"])
    assert out == {"finished": 0, "cancelled": 1, "unknown": 1} and calls["old"].cancelled
    assert ModalExecutor({}, "/x", sleep=slept.append).reap(["z"]) == {"finished": 0, "cancelled": 0, "unknown": 1}


# ------------------------------------------------------------------ a whole smoke run through ModalExecutor
class StageCall:
    """Runs the stage (mock engine) when first asked after `hold` polls; out-of-order finish."""

    def __init__(self, owner, fn_name, job_, ctx, hold, n):
        self.owner, self.fn_name, self.job, self.ctx, self.hold = owner, fn_name, job_, ctx, hold
        self.object_id = f"fc-{n}"
        self.result = None

    def get(self, timeout=None):
        if self.hold > 0:
            self.hold -= 1
            raise ModalTimeoutError("still running")
        if self.result is None:
            self.owner.attempts[self.job["id"]] += 1
            task = f"local-{self.job['id']}-{self.owner.attempts[self.job['id']]}"
            env = stages.JobEnv(vol_root=self.owner.vol, work_root=self.owner.work, task_id=task,
                                gpu_class=P.FUNCTIONS[self.fn_name]["gpu"])
            self.result = stages.run_job_safe(self.job, self.ctx, env)
            self.owner.outstanding.discard(self.object_id)
        return self.result


class StageFns:
    def __init__(self, vol, work, seed=7):
        self.vol, self.work = vol, work
        self.rng = random.Random(seed)
        self.attempts = Counter()
        self.outstanding: set[str] = set()
        self.n = 0

    def function(self, name):
        owner = self

        class F:
            def spawn(self, job_, ctx):
                owner.n += 1
                c = StageCall(owner, name, job_, ctx, owner.rng.randint(0, 4), owner.n)
                owner.outstanding.add(c.object_id)
                return c
        return F()


def test_whole_smoke_run_through_modal_executor(tmp_path, monkeypatch):
    monkeypatch.setenv("LINEAGE_FIXED_TIME", "1")
    for k in ("MOCK_MODE", "MOCK_DRIFT_SALT", "LINEAGE_GPU_CLASS", "LINEAGE_TASK_ID"):
        monkeypatch.delenv(k, raising=False)
    from test_driver_local import RUN, assert_same_results

    # reference: the in-process executor
    ref_vol = tmp_path / "ref" / "vol"
    ref = run_local_driver(ref_vol, RUN, True, executor=LocalExecutor(ref_vol, tmp_path / "ref" / "work", RUN, P.SMOKE_K))
    assert ref["status"] == "complete"

    vol = tmp_path / "modal" / "vol"
    fns = StageFns(vol, tmp_path / "modal" / "work")
    functions = {name: fns.function(name) for name in P.FUNCTIONS}
    plan = P.build_plan(smoke=True)
    ex = ModalExecutor(functions, vol / RUN, smoke_k=plan.smoke_k, sleep=lambda s: None)
    gpu_seen = []
    real_submit = ex.submit

    def submit(job_, ctx):
        h = real_submit(job_, ctx)
        gpu_seen.append(sum(1 for _, j, _ in ex.running.values() if j["gpu"]))
        return h
    ex.submit = submit
    s = orchestrate(plan, ex, DirState(vol / RUN), local_ctx(RUN, plan.smoke_k), poll_s=0, log=lambda *_: None)
    assert s["status"] == "complete", s
    assert max(gpu_seen) <= P.GPU_LIMIT and not fns.outstanding
    ev = [json.loads(x) for x in (vol / RUN / "_driver" / "journal.jsonl").read_text().splitlines()]
    assert all(e.get("call_id") for e in ev if e["event"] == "job_submit")
    assert_same_results(ref_vol / RUN, vol / RUN)
