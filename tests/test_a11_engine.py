"""Amendment A11 (D3, D4, D6): explicit engine environment, engine records, the engine-mode check,
one engine per container life, and the prefix-caching flag. No GPU, no vLLM: a short Python
process stands in for the engine where a real process is needed."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS / "modal_app"))

import stages  # noqa: E402
from common import engine_env as E  # noqa: E402


def test_engine_env_is_built_explicitly():
    parent = {"PATH": "/usr/bin", "VLLM_BATCH_INVARIANT": "1", "VLLM_SOMETHING": "x", "HF_HOME": "/h"}
    d = E.build_engine_env(False, parent)
    assert "VLLM_BATCH_INVARIANT" not in d and "VLLM_SOMETHING" not in d and d["PATH"] == "/usr/bin"
    assert E.vllm_vars(d) == E.ENGINE_VLLM_ENV
    c = E.build_engine_env(True, parent)
    assert c["VLLM_BATCH_INVARIANT"] == "1" and E.env_batch_invariant(c) is True
    assert E.env_batch_invariant(d) is False and E.env_batch_invariant(None) is None


def test_proc_environ_reads_what_the_process_really_has():
    env = E.build_engine_env(True, {"PATH": "/usr/bin:/bin"})
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"], env=env)
    try:
        time.sleep(0.3)
        got = E.proc_environ(p.pid)
        if got is None:
            pytest.skip("no /proc on this platform")
        assert E.env_batch_invariant(got) is True and E.vllm_vars(got)["VLLM_USE_FLASHINFER_SAMPLER"] == "0"
    finally:
        p.kill()


def test_build_flags_prefix_caching_only_for_the_nopc_engine():
    help_text = "--revision --served-model-name --seed --gpu-memory-utilization --max-model-len --enable-prefix-caching"
    argv, dropped, _ = stages.build_flags(help_text, "rev", 0.9)
    assert stages.PREFIX_OFF_FLAG not in argv and not dropped        # A7 (1): engine default for every other arm
    argv, dropped, _ = stages.build_flags(help_text, "rev", 0.9, prefix_caching_off=True)
    assert argv[-1] == stages.PREFIX_OFF_FLAG and not dropped
    argv, dropped, _ = stages.build_flags(help_text.replace(" --enable-prefix-caching", ""), "rev", 0.9,
                                          prefix_caching_off=True)
    assert stages.PREFIX_OFF_FLAG not in argv and dropped == [stages.PREFIX_OFF_FLAG]


def test_parse_engine_log():
    log = ("INFO non-default args: {'model': 'x', 'enable_prefix_caching': False}\n"
           "INFO Initializing a V1 LLM engine with config: model='x', enable_prefix_caching=False, seed=0\n"
           "INFO Batch invariant mode enabled\n")
    r = stages.parse_engine_log(log)
    assert r["prefix_caching_from_log"] is False and len(r["config_lines"]) == 2 and r["batch_invariant_lines"]
    assert stages.parse_engine_log("enable_prefix_caching=True")["prefix_caching_from_log"] is True
    assert stages.parse_engine_log("nothing")["prefix_caching_from_log"] is None


def test_one_engine_per_container_life():
    m = stages.EngineManager()
    a = {"models": ["qwen2.5-7b"], "batch_invariant": False}
    b = {"models": ["qwen2.5-1.5b"], "batch_invariant": False}
    r = m.ensure(a, "mock", "H100", task="t1", job_id="j1", single_engine=True)
    assert r.info["batch_invariant"] is False and r.info["batch_invariant_requested"] is False
    m.ensure(a, "mock", "H100", task="t1", job_id="j2", single_engine=True)          # the same engine: fine
    with pytest.raises(RuntimeError, match="one engine per container life"):
        m.ensure(b, "mock", "H100", task="t1", job_id="j3", single_engine=True)
    m.ensure(b, "mock", "H100", task="t2", job_id="j3", single_engine=True)          # another container
    m.ensure({"models": ["qwen2.5-7b"], "batch_invariant": True}, "mock", "H100", task="t3", job_id="j4")
    m.ensure(b, "mock", "H100", task="t3", job_id="j5")                              # not single-engine: allowed
    assert [h["job"] for h in m.history["t3"]] == ["j4", "j5"]
    rec = m.records["t1"][0]
    assert rec["batch_invariant_actual"] is False and rec["vllm_env"] == E.ENGINE_VLLM_ENV


def test_engine_for_refuses_a_mode_that_does_not_match_the_layout():
    env = stages.JobEnv(vol_root=Path("/nonexistent"), work_root=Path("/nonexistent"), task_id="tx", gpu_class="H100")
    job = {"id": "replay.seqref.all", "engine": {"models": ["qwen2.5-1.5b"], "batch_invariant": True},
           "single_engine": True}
    with pytest.raises(RuntimeError, match="needs False"):
        stages.engine_for(job, {"engine_mode": "mock"}, env, "a")


def _sidecar(root: Path, arm: str, kind: str, eng: dict) -> None:
    d = root / ("raw" if kind == "capture" else "replay") / arm
    d.mkdir(parents=True, exist_ok=True)
    name = f"000.engine.ta.json" if kind == "capture" else "_000.engine.ta.json"
    (d / name).write_text(json.dumps({"arm": arm, "engine": eng}), encoding="utf-8")


def test_engine_mode_check_fails_a_wrong_mode(tmp_path):
    _sidecar(tmp_path, "seqref", "capture", {"engine": "router", "batch_invariant": False})
    _sidecar(tmp_path, "main", "capture", {"engine": "router", "batch_invariant": True})
    _sidecar(tmp_path, "r_conc", "replay", {"engine": "router", "batch_invariant": False})
    r = E.check_engine_modes(tmp_path)
    assert r["checked"] == 3 and not r["problems"]
    _sidecar(tmp_path, "r_conc_real", "capture", {"engine": "router", "batch_invariant": True})   # layout d with BI set
    _sidecar(tmp_path, "r_seed", "replay", {"engine": "router", "batch_invariant": False})        # layout c1 without
    _sidecar(tmp_path, "seqref_real", "replay", {"engine": "router"})                             # not recorded
    r = E.check_engine_modes(tmp_path)
    assert len(r["problems"]) == 3
    assert E.main(["--run-dir", str(tmp_path)]) == 1


def test_mock_and_lazy_without_engine_are_not_checked(tmp_path):
    _sidecar(tmp_path, "main", "capture", {"engine": "mock"})
    _sidecar(tmp_path, "p4", "replay", {"engine": "lazy-router", "started": {}, "batch_invariant": None})
    r = E.check_engine_modes(tmp_path)
    assert r == {"checked": 0, "mock": 1, "no_engine": 1, "problems": []}


def test_publish_engine_files_writes_records(tmp_path):
    m = stages.EngineManager()
    saved = stages.ENGINES
    stages.ENGINES = m
    try:
        m.ensure({"models": ["qwen2.5-7b"], "batch_invariant": False, "flags": {"prefix_caching": False}},
                 "mock", "H100", task="tk", job_id="capture.seqref_real_nopc.all", single_engine=True)
        env = stages.JobEnv(vol_root=tmp_path, work_root=tmp_path / "w", task_id="tk", gpu_class="H100")
        assert stages.publish_engine_files(env, "run") >= 1
        recs = [json.loads(p.read_text()) for p in (tmp_path / "run" / "sidecars").glob("engine.tk.*.json")]
        assert recs and recs[0]["flags"] == {"prefix_caching": False} and recs[0]["batch_invariant_actual"] is False
    finally:
        stages.ENGINES = saved
