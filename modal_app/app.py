"""
Modal app for the request lineage experiment: the smoke run (dress rehearsal) and the
main run, each from one detached command, plus read-only fetch and status.

    python3 -m modal run --detach app.py::smoke            # dress rehearsal (PREREGISTRATION section 7)
    python3 -m modal run --detach app.py::main             # main run
    python3 -m modal run --detach app.py::main --run-id R  # resume run R from its done-markers
    python3 -m modal run app.py::status [--run-id R]       # progress, from the volume
    python3 -m modal run app.py::fetch  [--run-id R]       # CSVs, journal, sidecars into ../../runs/R/
    python3 plan.py [--smoke]                              # plan and estimate, no Modal contact at all

Detached by construction (DESIGN.md invariant 7b): every launch entrypoint makes exactly
one remote call, a .spawn() of `driver`, a CPU function that runs orchestrate() on Modal
and spawns every GPU and CPU job itself. Nothing after launch depends on the local
process. fetch and status make exactly one call each, to a small CPU function that reads
the volume. All sequencing logic is in plan.py, orchestrate.py and stages.py, which never
import modal and are tested locally on the mock engine.
"""

import datetime
import inspect
import os
import re
import sys
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
REMOTE_HARNESS = "/root/harness"
# Locally app.py sits in harness/modal_app/; in a container the harness is at /root/harness.
HARNESS = HERE.parent if (HERE.parent / "common" / "arms.py").exists() else Path(REMOTE_HARNESS)
for _p in (str(HARNESS), str(HARNESS / "modal_app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import plan as planmod  # noqa: E402  (pure Python)

APP_NAME = "lineage-experiment"
VLLM_VERSION = "0.33.0"
VOL_ROOT = Path("/results")
RUNS_DIR = HERE.parent.parent / "runs"           # ../../runs relative to modal_app/, as probe.py writes
CHUNK = 4 * 1024 * 1024                           # fetch chunk size
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")

IGNORE = ["runs", "runs/**", "tests", "tests/**", "**/__pycache__", "**/__pycache__/**",
          ".pytest_cache", ".pytest_cache/**", "**/*.pyc"]

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(f"vllm=={VLLM_VERSION}", "sentence-transformers", "datasets", "huggingface_hub",
                 "cryptography", "numpy")
    # No container reaches the Hugging Face Hub at job time. Only the prepare job goes
    # online (set_hf_offline in _work); every other job, and every engine process started from it,
    # loads from the hf-cache volume or fails at once.
    .env({"PYTHONPATH": f"{REMOTE_HARNESS}:{REMOTE_HARNESS}/modal_app", "HF_HUB_OFFLINE": "1"})
    # A11 (D3): no VLLM_* variable in the image; every engine's VLLM_* variables are set explicitly
    # (common/engine_env.py ENGINE_VLLM_ENV, plus VLLM_BATCH_INVARIANT for layouts c and c1)
    .add_local_dir(str(HARNESS), REMOTE_HARNESS, ignore=IGNORE)
)
app = modal.App(APP_NAME, image=image)
results_vol = modal.Volume.from_name("lineage-results", create_if_missing=True)
hf_cache = modal.Volume.from_name("hf-cache", create_if_missing=True)
VOLS = {str(VOL_ROOT): results_vol, "/root/.cache/huggingface": hf_cache}

# Modal retries a call only when its container is lost (preemption): stage errors come back
# as {"status": "error"} results (stages.run_job_safe), and the driver retries those once.
RETRIES = modal.Retries(max_retries=2, backoff_coefficient=1.0, initial_delay=10.0)
SCALEDOWN_S = 60          # idle GPU containers release their GPU quickly (10-GPU account limit)
# Shorter function timeouts, so a hung container is ended by Modal within the hour.
# The longest job the main plan estimates per function (plan.py, engine start included) is 12 min
# (rep_l4), 11 min (rep_h100, a P3 chain) and under 9 min elsewhere; aux_l4 keeps 4 h (prepare
# downloads, scoring estimated at 38 min).
TIMEOUTS = {"aux_l4": 4 * 3600, "cap_h100": 3600, "cap_h100_a": 3600, "cap_h100_b": 3600,
            "cap_h100_c": 3600, "cap_h100_dflt": 3600, "rep_h100": 5400, "rep_h100_dflt": 3600,
            "rep_l4": 3600, "cpu": 3600}
DRIVER_TIMEOUT = 24 * 3600
LEASE_WAIT_S = 420           # a restarted driver waits this long for a dead driver's heartbeat to go stale
FN = planmod.FUNCTIONS


def single_use(name: str) -> dict:
    """A11 (D3, D7): keyword that makes a function's containers shut down after one input, so a
    default-mode or P0 container serves one job and starts one engine in its life. Modal 1.x names it
    single_use_containers (max_inputs=1 is the older, now deprecated spelling)."""
    if not FN[name].get("single_use"):
        return {}
    params = inspect.signature(app.function).parameters
    if "single_use_containers" in params or any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return {"single_use_containers": True}
    return {"max_inputs": 1}


def modal_ctx(run_id: str, smoke_k) -> dict:
    return {"run_id": run_id, "smoke_k": smoke_k, "engine_mode": "vllm", "scale": "full", "embedder": "bge"}


def set_hf_offline(kind) -> str:
    """The Hub is reachable only while a prepare job runs. Sets HF_HUB_OFFLINE for this
    process and for every engine process started from it (common.engine_env.build_engine_env passes
    it on: it drops VLLM_* variables only). huggingface_hub reads the variable once, when it is
    first imported, so this runs before anything imports it; nothing app.py imports at module level
    does (modal, plan, common.constants, common.arms). A warm container may have imported it under
    an earlier job of the other kind (aux_l4 serves prepare and scoring), so the value the library
    holds is set as well. Returns the value set."""
    val = "0" if kind == "prepare" else "1"
    os.environ["HF_HUB_OFFLINE"] = val
    consts = sys.modules.get("huggingface_hub.constants")
    if consts is not None and hasattr(consts, "HF_HUB_OFFLINE"):
        consts.HF_HUB_OFFLINE = val == "1"
    return val


def driver_kwargs() -> dict:
    """Keep the driver off preemptible capacity where this modal client can ask for it.
    Only when app.function names the parameter itself: a client without it would fail at import."""
    if "nonpreemptible" in inspect.signature(app.function).parameters:
        return {"nonpreemptible": True}
    return {}


def launch_id():
    """The Modal call id of the running function (the driver's own call): the same in every
    container Modal starts for that call. None when this client cannot tell."""
    try:
        return modal.current_function_call_id() or None
    except Exception:  # noqa: BLE001 - an older client, or not inside a container
        return None


def _work(fn_name: str, job: dict, ctx: dict) -> dict:
    """Body of every worker function: one job, in this container."""
    set_hf_offline(job.get("kind"))       # before stages, and so before any Hugging Face import
    import stages
    if job.get("function") != fn_name:
        return {"status": "error", "error": f"job {job.get('id')} is planned for {job.get('function')}, "
                                            f"was sent to {fn_name}"}
    env = stages.JobEnv(vol_root=VOL_ROOT, work_root=Path("/tmp/lineage_work"),
                        task_id=os.environ.get("MODAL_TASK_ID", ""), gpu_class=FN[fn_name]["gpu"],
                        commit=results_vol.commit, reload=results_vol.reload, hf_commit=hf_cache.commit)
    return stages.run_job_safe(job, ctx, env)


# ------------------------------------------------------------------ worker functions
# Modal binds the GPU at decoration time, so one function per GPU class and role. GPU strings come
# from plan.FUNCTIONS: "H100!" for H100 work (A10 D6: no automatic substitution), "L4" for L4. The
# Go binary processor/go/bin/lineage-file-linux-amd64 is part of the harness directory added to the
# image; the CPU stage copies it to local disk and marks it executable before it runs. The
# max_containers of the functions that can be busy within one stage sum to at most 10
# (plan.STAGE_FUNCTIONS); the driver also never has more than 10 GPU jobs in flight. A11 (D3, D7): the
# default-mode functions (cap_h100_dflt, rep_h100_dflt) and the P0 group functions (cap_h100_a, _b, _c)
# have single-use containers.
@app.function(gpu=FN["aux_l4"]["modal_gpu"], max_containers=FN["aux_l4"]["max_containers"], timeout=TIMEOUTS["aux_l4"],
              volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S)
def aux_l4(job: dict, ctx: dict) -> dict:
    return _work("aux_l4", job, ctx)


@app.function(gpu=FN["cap_h100"]["modal_gpu"], max_containers=FN["cap_h100"]["max_containers"], timeout=TIMEOUTS["cap_h100"],
              volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S)
def cap_h100(job: dict, ctx: dict) -> dict:
    return _work("cap_h100", job, ctx)


@app.function(gpu=FN["cap_h100_a"]["modal_gpu"], max_containers=FN["cap_h100_a"]["max_containers"], timeout=TIMEOUTS["cap_h100_a"],
              volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S, **single_use("cap_h100_a"))
def cap_h100_a(job: dict, ctx: dict) -> dict:
    return _work("cap_h100_a", job, ctx)


@app.function(gpu=FN["cap_h100_b"]["modal_gpu"], max_containers=FN["cap_h100_b"]["max_containers"], timeout=TIMEOUTS["cap_h100_b"],
              volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S, **single_use("cap_h100_b"))
def cap_h100_b(job: dict, ctx: dict) -> dict:
    return _work("cap_h100_b", job, ctx)


@app.function(gpu=FN["cap_h100_c"]["modal_gpu"], max_containers=FN["cap_h100_c"]["max_containers"], timeout=TIMEOUTS["cap_h100_c"],
              volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S, **single_use("cap_h100_c"))
def cap_h100_c(job: dict, ctx: dict) -> dict:
    return _work("cap_h100_c", job, ctx)


@app.function(gpu=FN["cap_h100_dflt"]["modal_gpu"], max_containers=FN["cap_h100_dflt"]["max_containers"],
              timeout=TIMEOUTS["cap_h100_dflt"], volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S,
              **single_use("cap_h100_dflt"))
def cap_h100_dflt(job: dict, ctx: dict) -> dict:
    return _work("cap_h100_dflt", job, ctx)


@app.function(gpu=FN["rep_h100"]["modal_gpu"], max_containers=FN["rep_h100"]["max_containers"], timeout=TIMEOUTS["rep_h100"],
              volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S)
def rep_h100(job: dict, ctx: dict) -> dict:
    return _work("rep_h100", job, ctx)


@app.function(gpu=FN["rep_h100_dflt"]["modal_gpu"], max_containers=FN["rep_h100_dflt"]["max_containers"],
              timeout=TIMEOUTS["rep_h100_dflt"], volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S,
              **single_use("rep_h100_dflt"))
def rep_h100_dflt(job: dict, ctx: dict) -> dict:
    return _work("rep_h100_dflt", job, ctx)


@app.function(gpu=FN["rep_l4"]["modal_gpu"], max_containers=FN["rep_l4"]["max_containers"], timeout=TIMEOUTS["rep_l4"],
              volumes=VOLS, retries=RETRIES, scaledown_window=SCALEDOWN_S)
def rep_l4(job: dict, ctx: dict) -> dict:
    return _work("rep_l4", job, ctx)


@app.function(cpu=2.0, memory=8192, max_containers=FN["cpu"]["max_containers"], timeout=TIMEOUTS["cpu"],
              volumes={str(VOL_ROOT): results_vol}, retries=RETRIES, scaledown_window=SCALEDOWN_S)
def cpu(job: dict, ctx: dict) -> dict:
    return _work("cpu", job, ctx)


WORKERS = {"aux_l4": aux_l4, "cap_h100": cap_h100, "cap_h100_a": cap_h100_a, "cap_h100_b": cap_h100_b,
           "cap_h100_c": cap_h100_c, "cap_h100_dflt": cap_h100_dflt, "rep_h100": rep_h100,
           "rep_h100_dflt": rep_h100_dflt, "rep_l4": rep_l4, "cpu": cpu}


# ------------------------------------------------------------------ driver (CPU, on Modal)
@app.function(cpu=1.0, memory=2048, timeout=DRIVER_TIMEOUT, volumes={str(VOL_ROOT): results_vol},
              **driver_kwargs())
def driver(run_id: str, smoke: bool, expect_existing: bool = False) -> dict:
    """Runs on Modal, not on the laptop: orchestrate() over the whole plan, then returns the
    summary (also in <run>/_driver/driver_done.json). Refuses, writing nothing, when the run is
    driven by another live driver or does not match the launch."""
    from modal_exec import ModalExecutor
    import orchestrate as orch
    from orchestrate import DirState, LaunchRefused, LeaseHeld
    if not RUN_ID_RE.match(run_id):
        return {"status": "refused", "reason": f"bad run id {run_id!r}"}
    results_vol.reload()
    p = planmod.build_plan(smoke=smoke)
    root = VOL_ROOT / run_id
    state = DirState(root, commit=results_vol.commit, reload=results_vol.reload,
                     driver_id=os.environ.get("MODAL_TASK_ID") or "modal-driver", launch_id=launch_id())
    ex = ModalExecutor(WORKERS, root, smoke_k=p.smoke_k, timeouts=TIMEOUTS, commit=results_vol.commit,
                       reload=results_vol.reload, from_id=modal.FunctionCall.from_id)
    # Modal can preempt the driver's container and start it again; the new container then meets
    # its predecessor's still-fresh heartbeat, and a plain refusal would end the app with jobs
    # unscheduled (seen in a practice run). A driver that meets a fresh heartbeat now waits for
    # it to go stale (a dead driver stops beating) before it gives up. A driver that is truly
    # alive keeps beating, so the refusal still stands after the wait.
    import time as _time
    # Modal can also restart the driver of a FRESH launch (expect_existing False). The
    # new container then finds the run record its predecessor wrote; that is our own run, so it is
    # resumed instead of refused as "already exists". A genuinely different launch on the same run
    # id is still refused: fresh run ids carry the launch time to the second, the record's launch id
    # must match ours when both are known, check_launch still compares the smoke flag, and the
    # lease wait below still applies (a live first driver keeps its heartbeat fresh).
    if orch.restarted_launch(state.read_run(), expect_existing, state.launch_id):
        print(f"[driver] run {run_id} was started by this launch and its driver was restarted; resuming",
              flush=True)
        expect_existing = True
    deadline = _time.monotonic() + LEASE_WAIT_S
    while True:
        try:
            return orch.orchestrate(p, ex, state, modal_ctx(run_id, p.smoke_k), gpu_limit=planmod.GPU_LIMIT,
                               cpu_limit=planmod.CPU_LIMIT, poll_s=5.0, expect_existing=expect_existing)
        except LaunchRefused as exc:
            return {"status": "refused", "reason": str(exc)}
        except LeaseHeld as exc:
            if _time.monotonic() >= deadline:
                return {"status": "refused", "reason": str(exc)}
            print(f"[driver] {exc} Checking again in 30 s.", flush=True)
            _time.sleep(30)
            results_vol.reload()


# ------------------------------------------------------------------ read side (CPU, read-only)
@app.function(timeout=600, volumes={str(VOL_ROOT): results_vol})
def read_status(run_id: str = "") -> dict:
    import stages
    results_vol.reload()
    rid = run_id or stages.latest_run(VOL_ROOT)
    if not rid:
        return {"run_id": "", "exists": False}
    return dict(stages.run_status(VOL_ROOT / rid), run_id=rid)


@app.function(timeout=3600, volumes={str(VOL_ROOT): results_vol})
def read_files(run_id: str = "", everything: bool = False):
    """Generator: a manifest, then every fetched file in chunks of CHUNK bytes, then "end"."""
    import stages
    results_vol.reload()
    rid = run_id or stages.latest_run(VOL_ROOT)
    if not rid or not (VOL_ROOT / rid).exists():
        yield {"kind": "none", "run_id": rid}
        return
    root = VOL_ROOT / rid
    files = stages.list_run_files(root, everything)
    yield {"kind": "manifest", "run_id": rid, "files": files}
    for rel, size in files:
        off = 0
        while True:
            data = stages.read_chunk(root, rel, off, CHUNK)
            yield {"kind": "chunk", "rel": rel, "offset": off, "data": data}
            off += len(data)
            if off >= size or not data:
                break
    yield {"kind": "end", "run_id": rid}


# ------------------------------------------------------------------ local helpers (no Modal calls)
def _run_id(kind: str, run_id: str) -> tuple[str, bool]:
    """(run id, resume?). An empty run_id starts a new run with a timestamped id."""
    if run_id:
        if not RUN_ID_RE.match(run_id):
            raise SystemExit(f"bad run id {run_id!r}")
        return run_id, True
    return datetime.datetime.now().strftime(f"{kind}_%Y-%m-%d_%H%M%S"), False


def _announce(call, run_id: str, kind: str, resume: bool) -> None:
    print(f"\n{'RESUMED' if resume else 'LAUNCHED'} {kind} run {run_id}  (driver call {getattr(call, 'object_id', '?')})")
    print("A driver running on Modal schedules every job; nothing depends on this terminal.")
    print("If you launched with --detach you can close this terminal and the laptop now.")
    print(f"Progress:  python3 -m modal run app.py::status --run-id {run_id}")
    print(f"Results:   python3 -m modal run app.py::fetch --run-id {run_id}")
    print(f"Resume:    python3 -m modal run --detach app.py::{kind} --run-id {run_id}")
    print(f"Stop:      python3 -m modal app stop {APP_NAME}   (then resume later with the line above)")
    print("Waiting here for the driver's summary is optional (Ctrl-C stops waiting, not the run, under --detach).\n",
          flush=True)  # stdout is block-buffered under nohup: without the flush the run id never reaches the log


def _wait(call) -> None:
    try:
        out = call.get()
    except KeyboardInterrupt:
        print("\nStopped waiting. The run continues on Modal if it was launched with --detach.")
        return
    if out.get("status") == "refused":
        print(f"REFUSED: {out.get('reason')}")
        return
    keys = ("status", "done", "total", "failed", "blocked", "halted", "requests_committed_before",
            "requests_committed_after")
    for k in keys:
        if k in out:
            print(f"  {k}: {out[k]}")


def _print_status(st: dict) -> None:
    if not st.get("exists"):
        print(f"no run {st.get('run_id') or '(none on the volume)'}")
        return
    run = st.get("run") or {}
    print(f"run {st['run_id']}  ({'smoke' if run.get('smoke') else 'main'}, sessions {run.get('sessions')}, "
          f"driver {run.get('state')}, last status {run.get('status', '-')})")
    print(f"jobs done {st['done']} / {st['total']}   requests committed {st['requests_committed']}   "
          f"retries {st['retries']}   failed {st['failed']}")
    for stage, c in sorted((st.get("stages") or {}).items()):
        print(f"  {stage:<8} {c['done']:>4} / {c['jobs']:<4}")
    for h in st.get("halts") or []:
        print(f"  HALT: {h.get('reason')}")
    if st.get("driver_done"):
        print(f"driver finished: {st['driver_done'].get('status')}")
    if st.get("estimate"):
        e = st["estimate"]
        print(f"plan estimate: about ${e.get('dollars')} , wall time lower bound {e.get('wall_minutes_lower_bound')} min")
    print("journal tail:")
    for e in (st.get("journal_tail") or [])[-10:]:
        print("  " + " ".join(f"{k}={v}" for k, v in sorted(e.items()) if k not in ("t_start", "error")))


def _safe_rel(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"refusing to write {rel!r} outside the run directory")
    return p


# ------------------------------------------------------------------ local entrypoints
@app.local_entrypoint()
def smoke(run_id: str = ""):
    """Dress rehearsal: every arm on its 40-request stratified subset plus the 100-request
    consistency check, both stages, scoring. One remote call."""
    rid, resume = _run_id("smoke", run_id)
    call = driver.spawn(rid, True, resume)
    _announce(call, rid, "smoke", resume)
    _wait(call)


@app.local_entrypoint()
def main(run_id: str = ""):
    """Main run. With run_id, resumes that run from its done-markers. One remote call."""
    rid, resume = _run_id("main", run_id)
    call = driver.spawn(rid, False, resume)
    _announce(call, rid, "main", resume)
    _wait(call)


@app.local_entrypoint()
def status(run_id: str = ""):
    """Read-only progress from the volume (latest run if run_id is empty). One remote call."""
    _print_status(read_status.remote(run_id))


@app.local_entrypoint()
def fetch(run_id: str = "", everything: bool = False):
    """Read-only: per-request CSVs, journal, sidecars and summary tables into ../../runs/<run_id>/.
    One remote call (a generator streaming the files in chunks). --everything also fetches raw
    spans, records and replay rows (never keys or content blobs)."""
    dest, n_files, n_bytes, fh = None, 0, 0, None
    for item in read_files.remote_gen(run_id, everything):
        kind = item["kind"]
        if kind == "none":
            print(f"no run {item.get('run_id') or '(none on the volume)'}")
            return
        if kind == "manifest":
            dest = RUNS_DIR / item["run_id"]
            dest.mkdir(parents=True, exist_ok=True)
            total = sum(s for _, s in item["files"])
            print(f"{item['run_id']}: {len(item['files'])} files, {total / 1e6:.1f} MB -> {dest}")
        elif kind == "chunk":
            target = dest / _safe_rel(item["rel"])
            if item["offset"] == 0:
                if fh:
                    fh.close()
                target.parent.mkdir(parents=True, exist_ok=True)
                fh = open(target, "wb")
                n_files += 1
            fh.write(item["data"])
            n_bytes += len(item["data"])
        elif kind == "end":
            if fh:
                fh.close()
                fh = None
    if fh:
        fh.close()
    print(f"written {n_files} files, {n_bytes / 1e6:.1f} MB")
    summary = dest / "scores" / "summary.txt" if dest else None
    if summary and summary.exists():
        print(summary.read_text())
    driver_done = dest / "_driver" / "driver_done.json" if dest else None
    if driver_done and not driver_done.exists():
        print("the driver has not finished: these files are partial")


@app.local_entrypoint()
def plan(smoke: bool = False):
    """Print the plan and the cost estimate. No remote call (python3 plan.py does the same
    without contacting Modal at all)."""
    print(planmod.format_plan(planmod.build_plan(smoke=smoke)))
