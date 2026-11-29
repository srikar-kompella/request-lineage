"""Operational failure modes of the Modal driver. Nothing here changes what the experiment
measures. The sections below cover:

-   a restarted driver of a fresh launch resumes its own run; a different launch is still refused
-   the Hugging Face Hub is reachable only in the prepare job
-   shorter function timeouts, the stall watchdog (cancel on the driver deadline is in
    test_driver_modal_exec.py)
-   engine health wait of 600 s
-   commit lines never ahead of their data (push order, ShardWriter on open)
-   a job submit is committed at once
-   five CPU containers
-   one corpus parse for 16 threads
-   a hung Go binary is a failed parity check
No modal, no network, no GPU."""
import ast
import importlib
import inspect
import json
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS / "modal_app"))

import orchestrate as O  # noqa: E402
import plan as P  # noqa: E402
import stages  # noqa: E402
from common.ckpt import ShardWriter  # noqa: E402
from orchestrate import DirState, KillRun, LaunchRefused, LeaseHeld, orchestrate  # noqa: E402
from test_driver_app import _App, _Fn, make_stub  # noqa: E402
from test_driver_orchestrate import FakeExecutor, FakePlan, J  # noqa: E402

APP = HARNESS / "modal_app" / "app.py"


def load_app(monkeypatch, stub):
    monkeypatch.setitem(sys.modules, "modal", stub)
    sys.modules.pop("app", None)
    return importlib.import_module("app")


@pytest.fixture
def app(monkeypatch):
    mod = load_app(monkeypatch, make_stub())
    yield mod
    sys.modules.pop("app", None)


# ====================================================================== restarted driver
def test_b1_restarted_launch_rule():
    running = {"state": "running", "launch_id": "fc-A"}
    assert O.restarted_launch(running, False, "fc-A") is True
    assert O.restarted_launch(running, False, None) is True                 # this client cannot tell: state decides
    assert O.restarted_launch({"state": "running"}, False, "fc-A") is True  # record of an older driver
    assert O.restarted_launch(running, False, "fc-B") is False              # a different launch, same run id
    assert O.restarted_launch({"state": "ended", "launch_id": "fc-A"}, False, "fc-A") is False
    assert O.restarted_launch(None, False, "fc-A") is False                 # no record: a new run
    assert O.restarted_launch(running, True, "fc-B") is False               # a resume needs no help


def test_b1_launch_id_is_kept_in_the_run_record(tmp_path):
    state = DirState(tmp_path / "run", launch_id="fc-A")
    orchestrate(FakePlan([J("a")]), FakeExecutor(), state, {"run_id": "r"}, poll_s=0, log=lambda *_: None)
    assert state.read_run()["launch_id"] == "fc-A"
    plain = DirState(tmp_path / "run2")
    orchestrate(FakePlan([J("a")]), FakeExecutor(), plain, {"run_id": "r"}, poll_s=0, log=lambda *_: None)
    assert "launch_id" not in plain.read_run()


def test_b1_restarted_fresh_driver_resumes_through_orchestrate(tmp_path):
    """A fresh launch dies mid-run (run.json says running). Without the fix the restarted driver is
    refused ("already exists"); with it the run is resumed, after the dead driver's lease."""
    class Dying(FakeExecutor):
        def poll(self, timeout):
            raise KillRun("container preempted")
    jobs = [J("a"), J("b")]
    root = tmp_path / "run"
    with pytest.raises(KillRun):
        orchestrate(FakePlan(jobs), Dying(), DirState(root, driver_id="ta-1", launch_id="fc-A"), {"run_id": "r"},
                    poll_s=0, log=lambda *_: None, expect_existing=False)
    second = DirState(root, driver_id="ta-2", launch_id="fc-A")
    with pytest.raises(LaunchRefused, match="already exists"):               # what happened before the fix
        orchestrate(FakePlan(jobs), FakeExecutor(), second, {"run_id": "r"}, poll_s=0, log=lambda *_: None,
                    expect_existing=False)
    assert O.restarted_launch(second.read_run(), False, second.launch_id)
    with pytest.raises(LeaseHeld):                                           # the heartbeat is still fresh
        orchestrate(FakePlan(jobs), FakeExecutor(), second, {"run_id": "r"}, poll_s=0, log=lambda *_: None,
                    expect_existing=True)
    rj = root / "_driver" / "run.json"
    rj.write_text(json.dumps(dict(json.loads(rj.read_text()), t_end=time.time() - 10_000)))
    s = orchestrate(FakePlan(jobs), FakeExecutor(), second, {"run_id": "r"}, poll_s=0, log=lambda *_: None,
                    expect_existing=True)
    assert s["status"] == "complete" and second.read_run()["sessions"] == 2
    assert [e["event"] for e in second.events()].count("resume") == 1


def _record(vol: Path, run_id: str, **fields) -> Path:
    d = vol / run_id / "_driver"
    d.mkdir(parents=True)
    rec = {"run_id": run_id, "smoke": False, "state": "running", "driver_id": "ta-old", "sessions": 1,
           "t_start": 1.0, "t_end": time.time() - 10_000}
    rec.update(fields)
    (d / "run.json").write_text(json.dumps(rec))
    return d / "run.json"


def test_b1_driver_resumes_its_own_fresh_launch(app, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "VOL_ROOT", tmp_path)
    seen = []

    def fake_orchestrate(plan, ex, state, ctx, **kw):
        seen.append(kw["expect_existing"])
        return {"status": "complete"}
    monkeypatch.setattr(O, "orchestrate", fake_orchestrate)
    drv = app.app.functions["driver"]
    _record(tmp_path, "main_restarted")
    assert drv.local("main_restarted", False, False) == {"status": "complete"}
    assert drv.local("main_new", False, False) == {"status": "complete"}     # no record: still a new run
    assert drv.local("main_restarted", False, True) == {"status": "complete"}
    assert seen == [True, False, True]


def test_b1_driver_still_refuses_a_different_launch(app, tmp_path, monkeypatch):
    """Same run id, but not our run: an ended run, a run of another launch id, or a smoke run
    launched as main. Nothing is written."""
    monkeypatch.setattr(app, "VOL_ROOT", tmp_path)
    drv = app.app.functions["driver"]
    _record(tmp_path, "main_ended", state="ended", status="complete")
    r = drv.local("main_ended", False, False)
    assert r["status"] == "refused" and "already exists" in r["reason"]

    sys.modules["modal"].current_function_call_id = lambda: "fc-B"
    assert app.launch_id() == "fc-B"
    _record(tmp_path, "main_other", launch_id="fc-A")
    r = drv.local("main_other", False, False)
    assert r["status"] == "refused" and "already exists" in r["reason"]

    _record(tmp_path, "main_issmoke", smoke=True, launch_id="fc-B")          # ours by id, wrong entrypoint
    r = drv.local("main_issmoke", False, False)
    assert r["status"] == "refused" and "smoke run" in r["reason"]
    for rid in ("main_ended", "main_other", "main_issmoke"):
        assert sorted(p.name for p in (tmp_path / rid / "_driver").iterdir()) == ["run.json"]


def test_b1_live_other_driver_is_refused_after_the_lease_wait(app, tmp_path, monkeypatch):
    """Launch id unknown on both sides and the first driver alive: the lease wait ends in a refusal."""
    monkeypatch.setattr(app, "VOL_ROOT", tmp_path)
    monkeypatch.setattr(app, "LEASE_WAIT_S", 0)
    rj = _record(tmp_path, "main_live", t_end=time.time())
    before = rj.read_bytes()
    r = app.app.functions["driver"].local("main_live", False, False)
    assert r["status"] == "refused" and "live driver" in r["reason"]
    assert rj.read_bytes() == before


def test_b1_launch_id_is_none_without_client_support(app):
    assert not hasattr(sys.modules["modal"], "current_function_call_id")
    assert app.launch_id() is None


def test_b1_nonpreemptible_only_where_the_client_names_it(monkeypatch):
    plain = load_app(monkeypatch, make_stub())                   # function(**kw): the parameter is not named
    assert "nonpreemptible" not in plain.app.functions["driver"].kw
    assert plain.driver_kwargs() == {}

    class NewApp(_App):
        def function(self, nonpreemptible=False, **kw):
            def deco(fn):
                f = _Fn(fn, dict(kw, nonpreemptible=nonpreemptible))
                self.functions[fn.__name__] = f
                return f
            return deco
    stub = make_stub()
    stub.App = NewApp
    new = load_app(monkeypatch, stub)
    assert new.app.functions["driver"].kw["nonpreemptible"] is True
    for name in P.FUNCTIONS:                                     # the workers stay as they were
        assert new.app.functions[name].kw["nonpreemptible"] is False
    sys.modules.pop("app", None)


# ====================================================================== Hub access
def test_b2_image_is_offline(app):
    envs = [c for c in sys.modules["modal"].image_calls if c[0] == "env"]
    assert len(envs) == 1 and envs[0][1][0]["HF_HUB_OFFLINE"] == "1"
    assert "PYTHONPATH" in envs[0][1][0]


def test_b2_only_prepare_goes_online(app, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    fake = types.ModuleType("huggingface_hub.constants")
    fake.HF_HUB_OFFLINE = True
    monkeypatch.setitem(sys.modules, "huggingface_hub.constants", fake)
    import os
    assert app.set_hf_offline("prepare") == "0" and os.environ["HF_HUB_OFFLINE"] == "0"
    assert fake.HF_HUB_OFFLINE is False                          # a warm container that imported it offline
    for kind in sorted(set(stages.STAGES) - {"prepare"}) + [None]:
        assert app.set_hf_offline(kind) == "1" and os.environ["HF_HUB_OFFLINE"] == "1", kind
        assert fake.HF_HUB_OFFLINE is True


def test_b2_worker_sets_the_mode_before_the_stage_runs(app, monkeypatch):
    import os
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    seen = {}

    def fake_run(job, ctx, env):
        seen[job["kind"]] = os.environ.get("HF_HUB_OFFLINE")
        return {"status": "ok"}
    monkeypatch.setattr(stages, "run_job_safe", fake_run)
    app._work("aux_l4", {"id": "prepare", "kind": "prepare", "function": "aux_l4"}, {})
    app._work("aux_l4", {"id": "score", "kind": "score", "function": "aux_l4"}, {})
    app._work("cap_h100", {"id": "c", "kind": "capture", "function": "cap_h100"}, {})
    assert seen == {"prepare": "0", "score": "1", "capture": "1"}


def test_b2_mode_is_set_before_any_import_in_the_worker():
    """In _work the call to set_hf_offline comes before the first import, and app.py imports no
    Hugging Face library at module level."""
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    work = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_work")
    body = [n for n in work.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    first = body[0]
    assert isinstance(first, ast.Expr) and first.value.func.id == "set_hf_offline"
    assert isinstance(body[1], ast.Import) and body[1].names[0].name == "stages"
    top = [a.name for n in tree.body if isinstance(n, ast.Import) for a in n.names] + \
          [n.module for n in tree.body if isinstance(n, ast.ImportFrom)]
    assert set(top) == {"datetime", "inspect", "os", "re", "sys", "pathlib", "modal", "plan"}, top


def test_b2_nothing_imports_the_hub_before_the_stage():
    """Importing everything a worker has loaded when its job starts (plan, stages and what they
    import) loads no Hugging Face library, so the variable set in _work is the one they read."""
    code = ("import sys; sys.path[:0] = [%r, %r]; import plan, stages, orchestrate, modal_exec; "
            "bad = sorted(m for m in sys.modules if m.split('.')[0] in "
            "('huggingface_hub', 'transformers', 'datasets', 'sentence_transformers', 'vllm', 'torch')); "
            "print(bad); sys.exit(1 if bad else 0)") % (str(HARNESS), str(HARNESS / "modal_app"))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_b2_engine_processes_inherit_the_mode():
    from common.engine_env import build_engine_env
    env = build_engine_env(True, {"HF_HUB_OFFLINE": "1", "VLLM_X": "dropped", "PATH": "/bin"})
    assert env["HF_HUB_OFFLINE"] == "1" and "VLLM_X" not in env and env["PATH"] == "/bin"
    assert "build_engine_env(invariant, dict(os.environ))" in inspect.getsource(stages.start_engine)


def test_b2_hub_is_used_only_by_prepare():
    """The two places that need the Hub (workload.full through workload.build.build, and
    snapshot_download) are reached from stage_prepare alone, and only kind "prepare" runs it."""
    assert [k for k, fn in stages.STAGES.items() if fn is stages.stage_prepare] == ["prepare"]
    src = (HARNESS / "modal_app" / "stages.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    users = set()
    for fn in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
        seg = ast.get_source_segment(src, fn)
        if "snapshot_download" in seg or "workload.build import build" in seg:
            users.add(fn.name)
    assert users == {"stage_prepare"}
    kinds = {j["kind"] for smoke in (True, False) for j in P.build_plan(smoke=smoke).jobs if j["id"] != "prepare"}
    assert "prepare" not in kinds


def test_b2_offline_miss_says_what_to_do(monkeypatch):
    from shim.retrieval import load_pinned

    class Missing:
        def __init__(self, repo, revision=None, local_files_only=False, **kw):
            raise OSError("snapshot not found" if local_files_only else "offline mode is enabled")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    with pytest.raises(RuntimeError) as ei:
        load_pinned(Missing, "org/model", "abc123")
    msg = str(ei.value)
    for part in ("org/model@abc123", "HF_HUB_OFFLINE=1", "prepare", "snapshot not found", "offline mode is enabled"):
        assert part in msg, part
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")                    # online (prepare): the library's own error
    with pytest.raises(OSError, match="offline mode is enabled"):
        load_pinned(Missing, "org/model", "abc123")

    class Present:
        def __init__(self, repo, revision=None, local_files_only=False, **kw):
            self.local = local_files_only
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    assert load_pinned(Present, "org/model", "abc123").local is True


# ====================================================================== function timeouts
def test_b3b_timeouts_and_headroom(app):
    want = {n: 3600 for n in P.FUNCTIONS}
    want.update(aux_l4=4 * 3600, rep_h100=5400)
    assert app.TIMEOUTS == want
    plan = P.build_plan(smoke=False)
    longest: dict = {}
    for j in plan.jobs:
        start = sum(P.ENGINE_START_S.get((m, j["gpu"]), 200) for m in (j["engine"] or {}).get("models", []))
        s = j["est_gpu_s"] + j["est_cpu_s"] + start + P.CONTAINER_BOOT_S
        longest[j["function"]] = max(longest.get(j["function"], 0), s)
    assert set(longest) == set(app.TIMEOUTS)
    for fn, s in longest.items():
        assert s <= app.TIMEOUTS[fn] / 2, (fn, s)                # no main-run job is estimated near its limit
    # two engine health waits (the no-prefix-caching retry) still fit
    assert 2 * inspect.signature(stages.wait_healthy).parameters["timeout_s"].default < min(app.TIMEOUTS.values())


# ====================================================================== stall watchdog
def _pub(tmp_path):
    vol, local = tmp_path / "vol", tmp_path / "local"
    view = stages.View.publisher(vol, local, [("out", "out")])
    env = stages.JobEnv(vol_root=tmp_path, work_root=tmp_path / "w", task_id="T", gpu_class=None, commit_every_s=3600)
    return view, env, local / "out"


def _wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_b3c_watchdog_fires_on_a_stall(tmp_path, monkeypatch, capfd):
    view, env, out = _pub(tmp_path)
    codes, killed = [], []
    monkeypatch.setattr(stages, "_kill_engines", lambda: killed.append(True))
    (out / "a.jsonl").write_text("row\n")
    with stages.Pusher(view, env, stall_s=0.2, check_s=0.02, exit_fn=codes.append) as p:
        assert p in stages.WATCHED
        assert _wait(lambda: codes)
        assert p.stalled
    assert codes == [stages.STALL_EXIT_CODE] == [86] and killed == [True]
    assert p not in stages.WATCHED
    cap = capfd.readouterr()
    assert "[stall] no output written" in cap.out
    assert "Thread" in cap.err or "thread" in cap.err            # every thread's stack


def test_b3c_watchdog_is_quiet_while_output_grows(tmp_path):
    view, env, out = _pub(tmp_path)
    codes = []
    with stages.Pusher(view, env, stall_s=0.3, check_s=0.02, exit_fn=codes.append):
        with (out / "a.jsonl").open("a") as fh:
            for _ in range(20):                                  # 1 s of work, a row every 50 ms
                fh.write("row\n")
                fh.flush()
                time.sleep(0.05)
    time.sleep(0.4)                                              # and nothing after the job has ended
    assert codes == []


def test_b3c_touch_covers_a_long_quiet_step(tmp_path):
    """An engine start in the middle of a stage writes nothing: touch_watchdogs() restarts the clock."""
    view, env, _ = _pub(tmp_path)
    codes = []
    with stages.Pusher(view, env, stall_s=0.3, check_s=0.02, exit_fn=codes.append):
        for _ in range(8):                                       # 0.8 s without output, touched every 0.1 s
            time.sleep(0.1)
            stages.touch_watchdogs()
        assert codes == []
        assert _wait(lambda: codes)                              # then a real stall is still caught
    assert codes == [86]


def test_b3c_engine_starts_touch_the_watchdog():
    src = inspect.getsource(stages.EngineManager)
    start = inspect.getsource(stages.EngineManager._start_one)
    assert start.count("touch_watchdogs()") == 4 and start.count("wait_healthy(") == 2
    for a, b in zip(start.split("wait_healthy(")[:-1], start.split("wait_healthy(")[1:]):
        assert "touch_watchdogs()" in a.split("start_engine(")[0] and "touch_watchdogs()" in b
    assert inspect.getsource(stages.EngineManager.ensure).count("touch_watchdogs()") == 4
    assert src.count("touch_watchdogs()") == 8


def test_b3c_off_locally_on_with_real_engines(tmp_path):
    env = stages.JobEnv(vol_root=tmp_path, work_root=tmp_path, task_id="T", gpu_class=None)
    assert stages.stall_settings({"engine_mode": "mock"}, env)["stall_s"] is None
    on = stages.stall_settings({"engine_mode": "vllm"}, env)
    assert on == {"stall_s": 900.0, "check_s": 30.0, "exit_fn": __import__("os")._exit}
    fn = lambda code: None  # noqa: E731
    env.extra.update(stall_s=5, stall_exit=fn, stall_check_s=1)
    assert stages.stall_settings({"engine_mode": "mock"}, env) == {"stall_s": 5, "check_s": 1, "exit_fn": fn}
    env.extra["stall_s"] = None
    assert stages.stall_settings({"engine_mode": "vllm"}, env)["stall_s"] is None
    view, penv, _ = _pub(tmp_path / "p")
    p = stages.Pusher(view, penv)
    assert p._w is None
    with p:
        assert p not in stages.WATCHED


def test_b3c_only_capture_replay_and_p3_are_watched():
    src = (HARNESS / "modal_app" / "stages.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    watched = {fn.name for fn in tree.body if isinstance(fn, ast.FunctionDef)
               and "stall_settings(ctx, env)" in ast.get_source_segment(src, fn) and fn.name != "stall_settings"}
    assert watched == {"stage_capture", "stage_replay", "stage_p3"}


def test_b3c_watched_stage_runs_to_the_end_on_the_mock(tmp_path, monkeypatch):
    """A whole smoke run with the watchdog on in every capture, replay and P3 job (limit far above
    any quiet period of the mock): it never fires and the run completes."""
    from local_exec import LocalExecutor, run_local_driver
    monkeypatch.setenv("LINEAGE_FIXED_TIME", "1")
    for k in ("MOCK_MODE", "MOCK_DRIFT_SALT", "LINEAGE_GPU_CLASS", "LINEAGE_TASK_ID"):
        monkeypatch.delenv(k, raising=False)
    codes, watched = [], []
    real = stages.stall_settings

    def settings(ctx, env):
        env.extra.update(stall_s=120.0, stall_check_s=0.05, stall_exit=codes.append)
        out = real(ctx, env)
        watched.append(out["stall_s"])
        return out
    monkeypatch.setattr(stages, "stall_settings", settings)
    vol = tmp_path / "vol"
    s = run_local_driver(vol, "wd", True, executor=LocalExecutor(vol, tmp_path / "work", "wd", P.SMOKE_K))
    assert s["status"] == "complete", s
    assert codes == [] and len(watched) > 10 and set(watched) == {120.0}
    assert stages.WATCHED == set()


# ====================================================================== engine health wait
def test_h2_engine_health_wait():
    assert inspect.signature(stages.wait_healthy).parameters["timeout_s"].default == 600


# ====================================================================== commit order
def test_h3_commits_without_data_are_dropped(tmp_path):
    a, done = tmp_path / "a.jsonl", tmp_path / "a.done"
    a.write_text('{"request_id":"a","x":1}\n')
    done.write_text("a\nb\nc\n")
    w = ShardWriter({"a": a}, done)
    assert w.completed == {"a"} and w.completed_list == ["a"] and w.dropped == ["b", "c"]
    assert done.read_text() == "a\n"
    w.write("b", {"a": [{"request_id": "b", "x": 2}]})
    w.close()
    assert done.read_text() == "a\nb\n" and len(a.read_text().splitlines()) == 2
    w = ShardWriter({"a": a}, done)                              # nothing to drop: the file is not rewritten
    assert w.dropped == [] and w.completed_list == ["a", "b"]
    w.close()


def test_h3_any_data_file_decides_side_files_do_not(tmp_path):
    f = {"t0": tmp_path / "t0.jsonl", "t1": tmp_path / "t1.jsonl", "_shares": tmp_path / "_s.jsonl"}
    done = tmp_path / "x.done"
    with ShardWriter(f, done) as w:
        for rid in ("a", "b", "c"):
            w.write(rid, {"t0": [{"request_id": rid}], "t1": [{"request_id": rid}, {"request_id": rid, "k": 1}],
                          "_shares": [{"request_id": rid}] if rid == "a" else []})
    whole = {k: p.read_bytes() for k, p in f.items()}
    w = ShardWriter(f, done)                                     # b and c have no share rows: still commits
    assert w.completed_list == ["a", "b", "c"] and w.dropped == []
    w.close()
    # the copy of t1 to the volume was cut inside c's second row; t0 arrived whole
    f["t1"].write_bytes(whole["t1"][:-5])
    w = ShardWriter(f, done)
    assert w.completed_list == ["a", "b"] and w.dropped == ["c"]
    assert f["t0"].read_bytes() == whole["t0"][: len(whole["t0"]) * 2 // 3]      # c's row cut from t0 too
    assert len(f["t1"].read_bytes().splitlines()) == 4
    w.write("c", {"t0": [{"request_id": "c"}], "t1": [{"request_id": "c"}, {"request_id": "c", "k": 1}]})
    w.close()
    assert {k: p.read_bytes() for k, p in f.items()} == whole    # byte-identical to the uninterrupted run


def test_h3_key_functions_and_missing_file(tmp_path):
    out, done = tmp_path / "o.jsonl", tmp_path / "o.done"
    key = lambda row: f"{row['run']}/{row['request_id']}"  # noqa: E731
    out.write_text('{"request_id":"r1","run":"A1"}\n{"request_id":"r1","run":"A2"}\n')
    done.write_text("A1/r1\nA2/r1\nA3/r1\n")
    w = ShardWriter({"outputs": out}, done, key_fns={"outputs": key})
    assert w.completed_list == ["A1/r1", "A2/r1"]
    w.close()
    gone = tmp_path / "gone.jsonl"                               # commit lines, and no data file at all
    (tmp_path / "g.done").write_text("a\nb\n")
    w = ShardWriter({"a": gone}, tmp_path / "g.done")
    assert w.completed == set() and (tmp_path / "g.done").read_text() == ""
    w.close()


def test_h3_a_commit_needs_a_row_in_every_data_file(tmp_path):
    w = ShardWriter({"a": tmp_path / "a.jsonl", "_side": tmp_path / "_s.jsonl"}, tmp_path / "a.done")
    with pytest.raises(ValueError, match="no rows"):
        w.write("r1", {"_side": [{"request_id": "r1"}]})
    w.write("r1", {"a": [{"request_id": "r1"}]})
    w.close()
    assert (tmp_path / "a.done").read_text() == "r1\n"


def test_h3_push_writes_commit_files_last(tmp_path, monkeypatch):
    view, env, out = _pub(tmp_path)
    (out / "a.jsonl").write_text('{"request_id":"a"}\n')
    (out / "a.done").write_text("a\n")
    order = []
    real_copy = stages._copy_file
    monkeypatch.setattr(stages, "_copy_file", lambda s, d: (order.append(Path(s).name), real_copy(s, d)))
    assert view.push() == 2
    assert order == ["a.jsonl"]                                  # the commit file is written after it, from memory
    vol = tmp_path / "vol" / "out"
    assert (vol / "a.done").read_text() == "a\n" and (vol / "a.jsonl").read_text() == '{"request_id":"a"}\n'
    assert view.push() == 0


def test_h3_container_killed_in_the_middle_of_a_push(tmp_path, monkeypatch):
    """The container dies while the data file is being copied: the volume keeps the old commit
    lines, so it never holds a commit whose rows are missing."""
    view, env, out = _pub(tmp_path)
    vol = tmp_path / "vol" / "out"
    with ShardWriter({"a": out / "a.jsonl"}, out / "a.done") as w:
        w.write("a", {"a": [{"request_id": "a"}]})
        view.push()
        w.write("b", {"a": [{"request_id": "b"}]})
        w.write("c", {"a": [{"request_id": "c"}]})

        def dies(src, dst):
            Path(dst).write_bytes(Path(src).read_bytes()[:30])   # a partial copy, then the kill
            raise KillRun("container killed")
        monkeypatch.setattr(stages, "_copy_file", dies)
        with pytest.raises(KillRun):
            view.push()
    assert (vol / "a.done").read_text() == "a\n"          # not "a b c": those rows never arrived whole
    # the copy was cut inside b's row. A torn row may belong to the request before it, so that
    # request runs again as well: one request redone, nothing wrong kept.
    w = ShardWriter({"a": vol / "a.jsonl"}, vol / "a.done")
    assert w.completed_list == [] and w.dropped == ["a"] and (vol / "a.jsonl").read_text() == ""
    w.close()


def test_h3_old_push_order_would_have_left_commits_ahead(tmp_path):
    """What the audit described: commit lines a, b, c on the volume, data cut on a row boundary
    after a. The writer now opens with a alone."""
    a, done = tmp_path / "a.jsonl", tmp_path / "a.done"
    a.write_text('{"request_id":"a"}\n')
    done.write_text("a\nb\nc\n")
    w = ShardWriter({"a": a}, done)
    assert w.completed == {"a"}
    w.close()


def test_h3_writer_keeps_going_during_a_push(tmp_path, monkeypatch):
    """The stage commits another request while the push is under way. The commit lines were read
    before the data was copied, so the volume's commits are all covered by its data."""
    view, env, out = _pub(tmp_path)
    vol = tmp_path / "vol" / "out"
    w = ShardWriter({"a": out / "a.jsonl", "b": out / "b.jsonl"}, out / "x.done")
    w.write("r1", {"a": [{"request_id": "r1"}], "b": [{"request_id": "r1"}]})
    real_copy = stages._copy_file
    n = [1]

    def racing(src, dst):
        real_copy(src, dst)
        n[0] += 1                                                # a request lands after every file copied
        w.write(f"r{n[0]}", {"a": [{"request_id": f"r{n[0]}"}], "b": [{"request_id": f"r{n[0]}"}]})
    monkeypatch.setattr(stages, "_copy_file", racing)
    view.push()
    w.close()
    assert (out / "x.done").read_text().split() == ["r1", "r2", "r3"]
    committed = (vol / "x.done").read_text().split()
    assert committed == ["r1"]
    for name in ("a.jsonl", "b.jsonl"):
        have = [json.loads(x)["request_id"] for x in (vol / name).read_text().splitlines()]
        assert set(committed) <= set(have), name
    r = ShardWriter({"a": vol / "a.jsonl", "b": vol / "b.jsonl"}, vol / "x.done")
    assert r.dropped == [] and r.completed_list == ["r1"]
    r.close()


# ====================================================================== submit commit
def test_h4_every_submit_is_committed_before_the_driver_can_die(tmp_path):
    root = tmp_path / "run"
    commits = []

    def commit():
        j = root / "_driver" / "journal.jsonl"
        ev = [json.loads(x) for x in j.read_text().splitlines()] if j.exists() else []
        commits.append([e["job"] for e in ev if e["event"] == "job_submit"])

    class Dying(FakeExecutor):
        def call_id(self, h):
            return f"fc-{h}"

        def poll(self, timeout):
            raise KillRun("preempted right after the submits")
    state = DirState(root, commit=commit, commit_every_s=3600)
    with pytest.raises(KillRun):
        orchestrate(FakePlan([J("a"), J("b"), J("c")]), Dying(), state, {"run_id": "r"}, poll_s=0,
                    log=lambda *_: None)
    assert commits[-1] == ["a", "b", "c"]                        # on the volume, although nothing flushed later
    assert [c for c in commits if c][:3] == [["a"], ["a", "b"], ["a", "b", "c"]]
    assert O.open_calls(state.events()) == ["fc-h1", "fc-h2", "fc-h3"]


# ====================================================================== CPU containers
def test_h5_cpu_limit(app):
    assert P.CPU_LIMIT == 5 and P.FUNCTIONS["cpu"]["max_containers"] == 5
    assert app.app.functions["cpu"].kw["max_containers"] == 5
    assert "cpu_limit=planmod.CPU_LIMIT" in inspect.getsource(app.app.functions["driver"].fn)

    class Counting(FakeExecutor):
        max_cpu = 0

        def submit(self, job, ctx):
            h = super().submit(job, ctx)
            Counting.max_cpu = max(Counting.max_cpu, sum(1 for j, _, _ in self.running.values() if not j["gpu"]))
            return h
    jobs = [J(f"c{k}", gpu=None) for k in range(23)]
    s = orchestrate(FakePlan(jobs), Counting(hold=2), DirState(tmp_path_of(jobs)), {"run_id": "r"},
                    cpu_limit=P.CPU_LIMIT, poll_s=0, log=lambda *_: None)
    assert s["status"] == "complete" and Counting.max_cpu == 5


def tmp_path_of(_jobs) -> Path:
    import tempfile
    return Path(tempfile.mkdtemp(prefix="lineage_cpu_limit_")) / "run"


# ====================================================================== corpus parse
def test_l1_corpus_is_parsed_once_for_16_threads(tmp_path, monkeypatch):
    import numpy as np
    import shim.stores as S
    d = tmp_path / "corpus" / "v1"
    d.mkdir(parents=True)
    ids = [f"d{k:02d}" for k in range(20)]
    (d / "passages.jsonl").write_text("".join(json.dumps({"id": i, "text": f"text {i}"}) + "\n" for i in ids))
    (d / "embedding_ids.json").write_text(json.dumps(ids))
    np.save(d / "embeddings.npy", np.eye(20, 4, dtype=np.float32))
    parsed, loads = [], []
    real_loads, real_load = json.loads, np.load

    def slow_loads(s, *a, **kw):
        parsed.append(1)
        time.sleep(0.002)
        return real_loads(s, *a, **kw)

    def slow_load(*a, **kw):
        loads.append(1)
        time.sleep(0.05)
        return real_load(*a, **kw)
    monkeypatch.setattr(S.json, "loads", slow_loads)
    monkeypatch.setattr(S.np, "load", slow_load)
    st = S.Stores(tmp_path)
    gate = threading.Barrier(16)
    got, idx, errors = [], [], []

    def work():
        try:
            gate.wait()
            got.append(st.passages("v1", ["d03", "nope", "d19"]))
            idx.append(st.corpus_index("v1"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=work) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors and len(got) == 16
    assert all(g == ["text d03", None, "text d19"] for g in got)                 # results unchanged
    assert len(parsed) == 20 + 1                 # 20 passages once, the id list once: not 16 times each
    assert len(loads) == 1 and all(i is idx[0] for i in idx)
    assert idx[0].search(np.array([1, 0, 0, 0], dtype=np.float32), 1)[0][0] == "d00"


# ====================================================================== Go binary timeout
def test_l5_hung_go_binary_is_a_failed_parity_check(tmp_path, monkeypatch):
    from processor import go_parity as G
    assert G.GO_TIMEOUT_S == 900
    run = tmp_path / "run"
    (run / "raw" / "main").mkdir(parents=True)
    (run / "raw" / "main" / "000.spans.jsonl").write_text("")
    binary = tmp_path / "lineage-file-fake"
    binary.write_bytes(b"not a real binary")
    timeouts = []

    def fake_run(cmd, **kw):
        timeouts.append(kw.get("timeout"))
        if "--in" not in cmd:                                    # the self-test: a usage error
            return subprocess.CompletedProcess(cmd, 2, "", "usage: lineage-file --in ...")
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    monkeypatch.setattr(G.subprocess, "run", fake_run)
    r = G.check_shard(run, "main", "000", binary=binary, work_dir=tmp_path / "w")
    assert r["status"] == "binary_failed" and "timed out after 900 s" in r["note"]
    assert "the run continues on the reference records" in r["note"]
    assert timeouts == [60, 900]
    rep = json.loads((run / "records" / "main" / "_000.go_parity.json").read_text())
    assert rep["status"] == "binary_failed" and rep["mismatches"] == 0
    assert (run / "records" / "main" / "_000.go_sizes.jsonl").read_text() == ""

    def hung_self_test(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    monkeypatch.setattr(G.subprocess, "run", hung_self_test)
    r = G.check_shard(run, "main", "000", binary=binary, work_dir=tmp_path / "w")
    assert r["status"] == "binary_unusable" and "TimeoutExpired" in r["note"]
