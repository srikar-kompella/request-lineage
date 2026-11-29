"""What each container runs for one job. No modal import: the Modal functions in app.py and
the local executor both call run_job(job, ctx, env).

Storage model. The run lives on the results volume at <vol>/<run_id>/. A job never writes
there directly while it works: it builds a local view of the run under /tmp in which the
inputs it reads are symlinks into the volume and the outputs it writes are real local
directories (pre-filled with this job's own earlier files, for resume). A pusher copies
changed output files back to the volume and commits, after every shard and at least every
60 seconds. A push reads the `.done` commit files first and writes them last, after
the data files, so the volume never holds a commit line whose data is missing, whether the
writer goes on during the push or the container dies in the middle of it; common.ckpt.ShardWriter
also drops, on open, any commit whose rows are not in the data files. SQLite files are only
opened on local disk.

Stalls. On Modal, the capture, replay and P3 stages run under a watchdog (Pusher,
stall_s). If the job's output files do not change for STALL_S seconds the container prints every
thread's stack, kills its engines and exits with code 86, so Modal runs the input again in a new
container instead of waiting out the function timeout.

Stores. Captures read the pristine stores at <run>/stores. inject.stores is applied to a
local copy and published as <run>/stores_injected, which every replay, P3 and scoring view
mounts as its `stores`. This lets the M-det replay start before the realism captures finish
(amendment A3 priority) without a capture ever seeing a moved alias.

Engines. One engine set per container, keyed by (models, batch-invariant flag, flags), started once
and reused by every later job of the same key (A2). Amendment A11 (D3): the default-mode arms run in
functions used for nothing else, with single-use containers, and a job marked `single_engine`
refuses to start an engine in a container that already started a different one, so a container
never mixes engine modes or models there. Every engine's environment is built explicitly
(common/engine_env.py). D4: every engine start leaves on the volume, under sidecars/, a record with
the full command line, every VLLM_* variable of the engine process, the vLLM version, the GPU name
and driver, the server's help text, and the engine's whole log file. The core receives, through its `engine`
keyword, a router that serves exactly the planned models and
fails loudly on any other: a mis-planned engine can never silently answer for the wrong model. A
plan engine marked `lazy` (P4) starts each model's engine on its first call only.

Errors. run_job raises; run_job_safe (what the Modal functions call) returns
{"status": "error", ...} instead, so that Modal's own retries fire only when a container is
lost (preemption), and the driver's single retry (PREREGISTRATION section 5) handles the rest.

Nothing here depends on Modal's logs: engine config, vLLM version, GPU name and driver, task
id, timings and any error go to <run>/sidecars/ on the volume.
"""
from __future__ import annotations

import contextlib
import dataclasses
import faulthandler
import fnmatch
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent
for _p in (str(HARNESS), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from common import constants as C  # noqa: E402
from common.arms import CAPTURE_ARMS, REPLAY_ARMS, REPLAY_ORDER, SHARE_FROM  # noqa: E402
from common.util import wall_time  # noqa: E402

COMMIT_EVERY_S = 60.0
STALL_S = 900.0                      # No change in a job's output files for this long is a stall
STALL_CHECK_S = 30.0                 # how often the stall watchdog looks
STALL_EXIT_CODE = 86
PREFIX_OFF_FLAG = "--no-enable-prefix-caching"
VLLM_CACHE_DIR = Path.home() / ".cache" / "vllm"   # vLLM's compile cache (container disk, not a volume)
ENGINE_PORT0 = 8000
ENGINE_MEM = {1: 0.90, 2: 0.42}      # gpu-memory-utilization per engine, by engines per GPU
ENGINE_STOP = threading.Event()


@dataclass
class JobEnv:
    vol_root: Path                       # where run directories live (the volume mount)
    work_root: Path                      # local scratch for views (container disk)
    task_id: str                         # MODAL_TASK_ID on Modal
    gpu_class: str | None                # the GPU this function was given, None on CPU
    commit: Callable[[], None] = lambda: None
    reload: Callable[[], None] = lambda: None
    hf_commit: Callable[[], None] = lambda: None
    commit_every_s: float = COMMIT_EVERY_S
    extra: dict = field(default_factory=dict)


# ====================================================================== core calls
def call_core(fn, *args, required: dict | None = None, optional: dict | None = None):
    """Call a core function. `required` keywords must be in its signature (fail loudly if the
    core lacks them); `optional` keywords are passed only when the signature has them."""
    params = inspect.signature(fn).parameters
    kw = {}
    for k, v in (required or {}).items():
        if v is None:
            continue
        if k not in params:
            raise TypeError(f"{fn.__module__}.{fn.__name__} has no keyword {k}; the driver needs it "
                            f"(see modal_app/README.md, keyword contract)")
        kw[k] = v
    for k, v in (optional or {}).items():
        if v is not None and k in params:
            kw[k] = v
    return fn(*args, **kw)


def plan_shards(run_root: Path, subset: str, model_alias: str, smoke_k: int | None) -> dict[str, list[str]]:
    from common.paths import RunPaths
    from workload.build import load_plan
    return call_core(load_plan, RunPaths(run_root), subset, model_alias, required={"smoke_k": smoke_k})


def shard_lists(run_root: Path, smoke_k: int | None) -> dict[str, dict[str, int]]:
    """{"<subset>@<model>": {shard: n}} with empty shards dropped, as the plan needs it."""
    from common.util import read_json
    plans = read_json(Path(run_root) / "workload" / "shards.json")
    out = {}
    for key in sorted(plans):
        subset, model = key.split("@", 1)
        sh = plan_shards(run_root, subset, model, smoke_k)
        out[key] = {s: len(ids) for s, ids in sorted(sh.items()) if ids}
    return out


def count_committed(run_root: Path) -> int:
    """Commit lines in every .done file of the run (requests, or run/request pairs for P0)."""
    n = 0
    root = Path(run_root)
    if not root.exists():
        return 0
    for p in root.rglob("*.done"):
        if "_driver" in p.parts:
            continue
        try:
            n += sum(1 for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip())
        except OSError:
            pass
    return n


# ====================================================================== local views
def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)          # open, write, close: no rename, no link on the volume


def _matches(rel: str, patterns) -> bool:
    return patterns is None or any(fnmatch.fnmatch(rel, p) for p in patterns)


class View:
    """A local run directory. spec maps a path relative to the run root to one of:
        ("link", vol_rel)                       symlink into the volume (read only by contract)
        ("copy", vol_rel)                       local copy, never pushed
        ("out", vol_rel, patterns, pull_from)   local directory, files matching patterns pulled
                                                from vol_rel (or pull_from) first, pushed back
    Paths not in the spec do not exist in the view, so a stage reading something it did not
    declare fails here and in the local tests, not on a GPU."""

    def __init__(self, vol_run: Path, local: Path, spec: dict[str, tuple], reset: bool = False):
        self.vol_run, self.local, self.spec = Path(vol_run), Path(local), spec
        if self.local.exists():
            shutil.rmtree(self.local)
        self.local.mkdir(parents=True)
        self.outs: list[tuple[Path, Path]] = []
        self._pushed: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()
        for rel, entry in sorted(spec.items(), key=lambda kv: kv[0].count("/")):
            dst = self.local / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            kind = entry[0]
            src = self.vol_run / entry[1]
            if kind == "link":
                if dst.exists() or dst.is_symlink():
                    raise ValueError(f"view path {rel} declared twice")
                os.symlink(src, dst, target_is_directory=not src.is_file())
            elif kind == "copy":
                if src.is_file():
                    _copy_file(src, dst)
                elif src.exists():
                    shutil.copytree(src, dst, symlinks=False)
            elif kind == "out":
                patterns = entry[2] if len(entry) > 2 else None
                pull_src = self.vol_run / (entry[3] if len(entry) > 3 and entry[3] else entry[1])
                dst.mkdir(parents=True, exist_ok=True)
                if reset:
                    self._delete_on_volume(src, patterns)
                elif pull_src.exists() and patterns != []:
                    for f in sorted(pull_src.rglob("*")):
                        r = f.relative_to(pull_src).as_posix()
                        if f.is_file() and _matches(r, patterns):
                            _copy_file(f, dst / r)
                            if pull_src == src:
                                st = (dst / r).stat()
                                self._pushed[str(dst / r)] = (st.st_size, st.st_mtime_ns)
                self.outs.append((dst, src))
            else:
                raise ValueError(kind)

    @classmethod
    def publisher(cls, vol_run: Path, local: Path, outs: list[tuple[str, str]]) -> "View":
        """A view over an existing local tree that only pushes: (local rel, volume rel) pairs."""
        v = cls.__new__(cls)
        v.vol_run, v.local, v.spec = Path(vol_run), Path(local), {}
        v._pushed, v._lock = {}, threading.Lock()
        v.outs = [(v.local / a, v.vol_run / b) for a, b in outs]
        for d, _ in v.outs:
            d.mkdir(parents=True, exist_ok=True)
        return v

    @staticmethod
    def _delete_on_volume(src: Path, patterns) -> None:
        if not src.exists():
            return
        for f in sorted(src.rglob("*")):
            if f.is_file() and _matches(f.relative_to(src).as_posix(), patterns):
                f.unlink()

    def push(self) -> int:
        """Copy changed output files to the volume. Returns files copied.

        The changed .done files are read into memory first and written to the volume
        last, after the data files in spec order. Read first: the stage keeps writing during a
        push, and a data file copied later holds at least the rows of every commit line read
        earlier. Written last: a container killed in the middle of a push leaves the volume with
        the previous commit lines and newer data, never commit lines ahead of their data."""
        with self._lock:
            todo = []
            for dst, src in self.outs:
                for f in sorted(dst.rglob("*")):
                    if f.is_file() and not f.name.endswith(".tmp"):
                        todo.append((f, src / f.relative_to(dst)))
            snap = {}
            for f, _ in todo:
                st = f.stat()
                snap[str(f)] = (st.st_size, st.st_mtime_ns)
            changed = [(f, target) for f, target in todo if self._pushed.get(str(f)) != snap[str(f)]]
            markers = [(f, target, f.read_bytes()) for f, target in changed if f.name.endswith(".done")]
            n = 0
            for f, target in changed:
                if f.name.endswith(".done"):
                    continue
                _copy_file(f, target)
                self._pushed[str(f)] = snap[str(f)]
                n += 1
            for f, target, data in markers:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)        # open, write, close, as _copy_file does
                self._pushed[str(f)] = snap[str(f)]
                n += 1
            return n

    def output_state(self) -> tuple[int, int, int]:
        """(files, bytes, newest modification time) of the local output files: what the stall
        watchdog compares. Files that vanish while it looks are skipped."""
        n = size = newest = 0
        for dst, _ in self.outs:
            for f in dst.rglob("*"):
                try:
                    st = f.stat()
                except OSError:
                    continue
                if f.is_file():
                    n, size, newest = n + 1, size + st.st_size, max(newest, st.st_mtime_ns)
        return n, size, newest


WATCHED: set = set()                 # pushers whose stall watchdog is running (see touch_watchdogs)


def touch_watchdogs() -> None:
    """Restart the stall clock of every running watchdog. Called around steps that are known to be
    long and to write no output: an engine start (also a lazy one, in the middle of a stage)."""
    for p in list(WATCHED):
        p.touch()


def stall_settings(ctx: dict, env: JobEnv) -> dict:
    """Pusher keywords for the stages that run under the stall watchdog. On only with real engines
    (Modal); the local executor and the mock engine never have it unless a test puts stall_s into
    env.extra (with stall_exit, a callable that replaces os._exit, and stall_check_s)."""
    x = env.extra
    stall = x["stall_s"] if "stall_s" in x else (STALL_S if ctx.get("engine_mode") == "vllm" else None)
    return {"stall_s": stall, "check_s": x.get("stall_check_s", STALL_CHECK_S),
            "exit_fn": x.get("stall_exit", os._exit)}


def _kill_engines() -> None:
    import signal
    for proc in list(ENGINES.procs):
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass


class Pusher:
    """Pushes a view and commits the volume every `every_s` seconds while a job runs.

    With stall_s, a second daemon thread looks at the view's local output files every
    check_s seconds. When nothing has changed for stall_s seconds it prints a line and every
    thread's stack, kills the engine process groups and calls exit_fn(STALL_EXIT_CODE) (os._exit:
    the container dies and Modal runs the input again). The clock starts when the job enters the
    pusher and is restarted by touch() (touch_watchdogs() around engine starts), so a long step
    that writes nothing by design is not taken for a stall. The periodic push does not restart it:
    a job that only pushes is stalled."""

    def __init__(self, view: View, env: JobEnv, stall_s: float | None = None, check_s: float = STALL_CHECK_S,
                 exit_fn: Callable[[int], None] = os._exit):
        self.view, self.env = view, env
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self.errors: list[str] = []
        self.stall_s, self.check_s, self.exit_fn = stall_s, check_s, exit_fn
        self.stalled = False
        self._last_change = time.monotonic()
        self._w = threading.Thread(target=self._watch, daemon=True) if stall_s else None

    def touch(self) -> None:
        self._last_change = time.monotonic()

    def _watch(self):
        seen = self.view.output_state()
        while not self._stop.wait(self.check_s):
            now = self.view.output_state()
            if now != seen:
                seen = now
                self.touch()
                continue
            quiet = time.monotonic() - self._last_change
            if quiet < self.stall_s:
                continue
            if self._stop.is_set():          # the job ended while this thread was looking
                return
            self.stalled = True
            print(f"[stall] no output written for {quiet:.0f} s (limit {self.stall_s:.0f} s) under "
                  f"{self.view.local}; stacks follow, then the container exits with code {STALL_EXIT_CODE} "
                  f"so that the input runs again", flush=True)
            try:
                faulthandler.dump_traceback(file=sys.__stderr__ or sys.stderr, all_threads=True)
            except Exception:
                pass
            _kill_engines()
            self.exit_fn(STALL_EXIT_CODE)
            return

    def _loop(self):
        while not self._stop.wait(self.env.commit_every_s):
            try:
                self.sync()
            except Exception as exc:   # keep working; the final sync raises if the volume is gone
                self.errors.append(str(exc)[:300])

    def sync(self) -> None:
        self.view.push()
        self.env.commit()

    def __enter__(self):
        self._t.start()
        if self._w is not None:
            self.touch()
            WATCHED.add(self)
            self._w.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        WATCHED.discard(self)
        self._t.join(timeout=30)
        self.sync()


# ====================================================================== engines
class Router:
    """Engine interface of gateway/engine_client.py over one engine per model identity. `info` may be
    a callable returning the facts at the time of the call (an engine started later is included)."""

    def __init__(self, routes: dict[str, object], info):
        self.routes, self._info = routes, info

    @property
    def info(self) -> dict:
        return self._info() if callable(self._info) else dict(self._info)

    def describe(self) -> dict:
        return {"engine": "router", "routes": {m: e.describe() for m, e in sorted(self.routes.items())}, **self.info}

    def chat(self, model: str, messages, *args, **kwargs):
        eng = self.routes.get(model)
        if eng is None:
            raise RuntimeError(f"model {model} is not served in this container (planned: {sorted(self.routes)}); "
                               f"the plan's engine for this job is wrong")
        return eng.chat(model, messages, *args, **kwargs)


class LazyRouter(Router):
    """Starts the engine of a model on its first call (thread-safe), via starter(mkey)."""

    def __init__(self, models: list[str], starter, info):
        super().__init__({}, info)
        self.planned = {model_identity(m): m for m in models}
        self.starter = starter
        self._lock = threading.Lock()

    def describe(self) -> dict:
        return {"engine": "lazy-router", "planned": sorted(self.planned),
                "started": {m: e.describe() for m, e in sorted(self.routes.items())}, **self.info}

    def chat(self, model: str, messages, *args, **kwargs):
        if model not in self.routes:
            if model not in self.planned:
                raise RuntimeError(f"model {model} is not served in this container (planned: {sorted(self.planned)}); "
                                   f"the plan's engine for this job is wrong")
            with self._lock:
                if model not in self.routes:
                    self.routes[model] = self.starter(self.planned[model])
        return self.routes[model].chat(model, messages, *args, **kwargs)


def model_identity(mkey: str) -> str:
    repo, rev, _ = C.MODELS[mkey]
    return f"{repo}@{rev}"


# --- copied from probe.py (ran on Modal 2026-11-14); keep in step with it -------------------
def _help_text():
    """The server's own --help. Flags get renamed between releases, so every flag
    except --model and --port is passed only if this build lists it. A11 (D4, D6): when the help
    points to --help=all (recent vLLM prints grouped help), that output is appended, since it is
    the same server's help; the text is stored on the volume with the engine records."""
    def run(arg):
        try:
            return subprocess.run([sys.executable, "-m", "vllm.entrypoints.openai.api_server", arg],
                                  capture_output=True, text=True, timeout=240).stdout
        except Exception:
            return ""
    text = run("--help")
    if "--help=all" in text:
        text += "\n" + run("--help=all")
    return text


def build_flags(help_text, rev, mem, prefix_caching_off: bool = False):
    """Returns (argv tail, flags dropped, served model name or None). A7 (1): prefix caching stays at
    the engine default, so no prefix-caching flag is passed. A11 (D6): for an engine that must run
    with prefix caching disabled, --no-enable-prefix-caching is passed when the server's help
    mentions "enable-prefix-caching", and listed as dropped otherwise."""
    wanted = [("--revision", rev), ("--served-model-name", "m"), ("--seed", str(C.ENGINE_SEED)),
              ("--gpu-memory-utilization", str(mem)), ("--max-model-len", "4096")]
    argv, dropped, served = [], [], None
    for flag, val in wanted:
        if help_text and flag not in help_text:
            dropped.append(flag)
            continue
        argv.append(flag)
        if val is not None:
            argv.append(val)
        if flag == "--served-model-name":
            served = val
    if prefix_caching_off:
        if help_text and "enable-prefix-caching" in help_text:
            argv.append(PREFIX_OFF_FLAG)
        else:
            dropped.append(PREFIX_OFF_FLAG)
    return argv, dropped, served


def engine_command(model, port, flag_argv) -> list[str]:
    return [sys.executable, "-m", "vllm.entrypoints.openai.api_server", "--model", model, "--port", str(port)] + flag_argv


def start_engine(model, port, invariant, log_path, flag_argv, env: dict | None = None):
    """A11 (D3): the engine's environment is built explicitly (common.engine_env.build_engine_env):
    no VLLM_* variable is inherited from this process."""
    from common.engine_env import build_engine_env
    cmd = engine_command(model, port, flag_argv)
    env = env if env is not None else build_engine_env(invariant, dict(os.environ))
    print("[engine] start:", " ".join(cmd), "| invariant =", invariant, flush=True)
    return subprocess.Popen(cmd, stdout=open(log_path, "w"), stderr=subprocess.STDOUT,
                            start_new_session=True, env=env)


def wait_healthy(port, proc, timeout_s=600):     # Was 1200; measured starts take 110 to 224 s
    import urllib.request
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(4)
    return False


def stop_engine(proc):
    import signal
    if proc.poll() is None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
            proc.wait(timeout=45)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass
    time.sleep(4)
# --- end of the probe copy ------------------------------------------------------------------


def gpu_facts() -> dict:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                              "--format=csv,noheader"], capture_output=True, text=True, timeout=60).stdout.strip()
    except Exception as exc:
        return {"name": "unknown", "driver": "unknown", "raw": f"nvidia-smi failed: {exc}"}
    first = out.splitlines()[0] if out else ""
    parts = [p.strip() for p in first.split(",")]
    return {"name": parts[0] if parts else "unknown", "driver": parts[1] if len(parts) > 1 else "unknown",
            "memory": parts[2] if len(parts) > 2 else "unknown", "raw": out}


def vllm_version() -> str:
    r = subprocess.run([sys.executable, "-c", "import vllm; print(vllm.__version__)"],
                       capture_output=True, text=True, timeout=300)
    return r.stdout.strip() or f"unavailable: {r.stderr.strip()[-300:]}"


def parse_engine_log(text: str) -> dict:
    """What the engine's own log says about the settings A11 tests (D4, D6): the prefix-caching
    setting in its resolved configuration, any line naming batch-invariant mode, and the lines that
    print the resolved configuration or the non-default arguments."""
    import re
    pc = re.findall(r"enable_prefix_caching['\"]?\s*[=:]\s*(True|False)", text)
    lines = text.splitlines()
    bi = [ln.strip()[:400] for ln in lines if re.search(r"batch[ _-]?invariant", ln, re.I)][:20]
    cfg = [ln.strip()[:2000] for ln in lines if ("non-default args" in ln or "with config:" in ln)][:5]
    return {"prefix_caching_from_log": (pc[-1] == "True") if pc else None, "batch_invariant_lines": bi,
            "config_lines": cfg}


def cache_listing(d: Path) -> dict:
    """Files and bytes in vLLM's compile cache before an engine starts (a cache carried over from an
    engine of the other mode could affect a default-mode engine)."""
    if not d.exists():
        return {"exists": False, "files": 0, "bytes": 0}
    files = [f for f in d.rglob("*") if f.is_file()]
    return {"exists": True, "files": len(files), "bytes": sum(f.stat().st_size for f in files)}


class EngineManager:
    """At most one engine set per container. mode "vllm" starts servers; mode "mock" builds an
    in-process MockEngine per job (its mode comes from the environment, as in run_local.py).

    A11 (D3, D4). `history[task]` lists the engine keys a container started, in order, and
    `records[task]` one record per engine start (written to the volume by publish_engine_files). A
    job with single_engine=True refuses to start an engine in a container that already started a
    different one ("one engine per container life"). Keyed by task id, so the local executor, which
    gives each job its own task id, behaves as Modal's containers do."""

    def __init__(self):
        self.key = None
        self.procs: list = []
        self.router: Router | None = None
        self.config: dict = {}
        self._help = None
        self._facts: dict | None = None
        self.log_dir = Path("/tmp/lineage_engine")
        self.history: dict[str, list] = {}
        self.records: dict[str, list[dict]] = {}
        self.cache_dir = VLLM_CACHE_DIR

    def facts(self, gpu_class: str) -> dict:
        if self._facts is None:
            g = gpu_facts()
            v = vllm_version()
            if v != C.VLLM_VERSION:
                raise RuntimeError(f"vLLM {v} in the image, the pin is {C.VLLM_VERSION}")
            if gpu_class not in g["name"]:
                raise RuntimeError(f"function asked for {gpu_class}, container has {g['name']}")
            self._facts = {"gpu": g, "vllm": v}
        return self._facts

    def stop(self) -> None:
        for p in self.procs:
            stop_engine(p)
        self.procs, self.router, self.key, self.config = [], None, None, {}

    def alive(self) -> bool:
        return bool(self.procs) and all(p.poll() is None for p in self.procs)

    @staticmethod
    def engine_key(engine: dict) -> tuple:
        flags = tuple(sorted((engine.get("flags") or {}).items()))
        return (tuple(engine["models"]), bool(engine["batch_invariant"]), bool(engine.get("lazy")), flags)

    def _claim(self, task: str, key: tuple, single_engine: bool, job_id: str | None) -> None:
        """Refuse a second, different engine in a single-engine container (A11 D3)."""
        hist = self.history.setdefault(task, [])
        if single_engine and any(h["key"] != list(key) for h in hist):
            raise RuntimeError(f"A11 D3: one engine per container life; container {task} already started "
                               f"{[h['key'] for h in hist]}, job {job_id} needs {list(key)}")
        if not hist or hist[-1]["key"] != list(key):
            hist.append({"key": list(key), "job": job_id})

    def ensure(self, engine: dict, mode: str, gpu_class: str | None, *, task: str = "", job_id: str | None = None,
               single_engine: bool = False) -> Router:
        from common.engine_env import build_engine_env, env_batch_invariant, vllm_vars
        models = list(engine["models"])
        bi = bool(engine["batch_invariant"])
        lazy = bool(engine.get("lazy"))
        flags = dict(engine.get("flags") or {})
        key = self.engine_key(engine)
        if mode == "mock":
            from mock.engine import MockEngine
            self._claim(task, key, single_engine, job_id)
            eng = MockEngine()
            env = build_engine_env(bi, dict(os.environ))
            actual = env_batch_invariant(env)
            info = {"batch_invariant": actual, "batch_invariant_requested": bi, "flags": flags,
                    "engine_vllm_env": vllm_vars(env)}
            self.config = {"engine": "mock", "models": models, "batch_invariant": bi, "lazy": lazy,
                           "mock": eng.describe(), "flags": flags}
            if not any(r.get("key") == list(key) for r in self.records.get(task, [])):
                self.records.setdefault(task, []).append({
                    "key": list(key), "job": job_id, "engine": "mock", "models": models,
                    "batch_invariant_requested": bi, "batch_invariant_actual": actual, "vllm_env": vllm_vars(env),
                    "flags": flags, "ran_as_specified": True, "container_engines_before": len(self.history[task]) - 1})
            if lazy:
                return LazyRouter(models, lambda mkey: eng, info)
            return Router({model_identity(m): eng for m in models}, info)
        if mode != "vllm":
            raise ValueError(f"engine mode {mode}")
        if key == self.key and (lazy or self.alive()):
            return self.router
        self._claim(task, key, single_engine, job_id)
        touch_watchdogs()                # Stopping, probing and starting engines writes no output
        self.stop()
        touch_watchdogs()
        facts = self.facts(gpu_class)
        touch_watchdogs()
        if self._help is None:
            self._help = _help_text()
        touch_watchdogs()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        mem = ENGINE_MEM.get(len(models))
        if mem is None:
            raise RuntimeError(f"{len(models)} engines per GPU are not supported")
        self.key = key
        self.config = {"engines": [], "batch_invariant": bi, "lazy": lazy, "help_read": bool(self._help),
                       "flags": flags, **facts}
        ports = {m: ENGINE_PORT0 + k for k, m in enumerate(models)}
        start = lambda mkey: self._start_one(mkey, ports[mkey], bi, mem, flags=flags, task=task, job_id=job_id)  # noqa: E731
        info = lambda: self._info(bi, flags, task)  # noqa: E731
        if lazy:
            self.router = LazyRouter(models, start, info)
            return self.router
        routes = {}
        for mkey in models:                          # one at a time: the probe's simultaneous starts failed
            routes[model_identity(mkey)] = start(mkey)
        self.router = Router(routes, info)
        return self.router

    def _info(self, bi: bool, flags: dict, task: str) -> dict:
        """Router facts written into every capture and replay sidecar. batch_invariant is the value
        actually set in the engine processes' environment (D4), None until an engine has started or
        when the engines disagree."""
        recs = [r for r in self.records.get(task, []) if r.get("key") == list(self.key or ())]
        acts = {r["batch_invariant_actual"] for r in recs}
        return {"batch_invariant": acts.pop() if len(acts) == 1 else None, "batch_invariant_requested": bi,
                "flags": flags, "engine_records": [r["record_name"] for r in recs if r.get("record_name")],
                "ran_as_specified": all(r.get("ran_as_specified", True) for r in recs) if recs else None,
                "prefix_caching_from_log": [r.get("prefix_caching_from_log") for r in recs]}

    def _start_one(self, mkey: str, port: int, bi: bool, mem: float, flags: dict | None = None, task: str = "",
                   job_id: str | None = None):
        from common.engine_env import build_engine_env, env_batch_invariant, proc_environ, vllm_vars
        flags = flags or {}
        repo, rev, _ = C.MODELS[mkey]
        prefix_off = flags.get("prefix_caching") is False
        argv, dropped, served = build_flags(self._help, rev, mem, prefix_caching_off=prefix_off)
        recs = self.records.setdefault(task, [])
        k = len(recs)
        log = self.log_dir / f"engine{port - ENGINE_PORT0}.{k}.log"
        env = build_engine_env(bi, dict(os.environ))
        cache_before = cache_listing(self.cache_dir)
        t0 = time.time()
        touch_watchdogs()                # Also a lazy start, in the middle of a stage (P4)
        proc = start_engine(repo, port, bi, log, argv, env=env)
        self.procs.append(proc)
        ok = wait_healthy(port, proc)
        touch_watchdogs()
        refused = None
        if not ok and prefix_off and PREFIX_OFF_FLAG in argv:
            # D6: the flag was refused; start without it and record that the arm did not run as specified
            refused = log.read_text(errors="replace")[-3000:] if log.exists() else ""
            stop_engine(proc)
            self.procs.remove(proc)
            argv = [a for a in argv if a != PREFIX_OFF_FLAG]
            dropped = dropped + [PREFIX_OFF_FLAG]
            log = self.log_dir / f"engine{port - ENGINE_PORT0}.{k}.retry.log"
            touch_watchdogs()
            proc = start_engine(repo, port, bi, log, argv, env=env)
            self.procs.append(proc)
            ok = wait_healthy(port, proc)
            touch_watchdogs()
        penv = proc_environ(proc.pid) if proc.poll() is None else None
        actual = env_batch_invariant(penv) if penv is not None else env_batch_invariant(env)
        logtxt = log.read_text(errors="replace") if log.exists() else ""
        parsed = parse_engine_log(logtxt)
        spec_ok = True
        if prefix_off:
            spec_ok = PREFIX_OFF_FLAG in argv and parsed["prefix_caching_from_log"] is False
        rec = {"key": list(self.engine_key({"models": [mkey], "batch_invariant": bi, "flags": flags})), "job": job_id,
               "engine": "vllm", "model": repo, "revision": rev, "port": port, "k": k,
               "cmd": engine_command(repo, port, argv), "argv": argv, "flags_dropped": dropped, "served_name": served,
               "flags": flags, "gpu_memory_utilization": mem, "start_seconds": round(time.time() - t0, 1),
               "healthy": ok, "vllm_env": vllm_vars(env), "vllm_env_from_proc": None if penv is None else vllm_vars(penv),
               "env_source": "proc" if penv is not None else "built", "batch_invariant_requested": bi,
               "batch_invariant_actual": actual, "help_mentions_prefix_caching": "enable-prefix-caching" in (self._help or ""),
               "prefix_flag_refused_log_tail": refused, "ran_as_specified": spec_ok, **parsed,
               "vllm_version": (self._facts or {}).get("vllm"), "gpu": (self._facts or {}).get("gpu"),
               "vllm_cache_before": cache_before, "container_engines_before": max(0, len(self.history.get(task, [])) - 1),
               "log_path": str(log), "record_name": f"engine.{task}.{k}"}
        # the key of a record is the container's engine-set key, so _info finds every engine of the set
        rec["key"] = list(self.key) if self.key is not None else rec["key"]
        recs.append(rec)
        self.config["engines"].append({x: rec[x] for x in ("model", "revision", "port", "argv", "flags_dropped",
                                                           "served_name", "gpu_memory_utilization", "start_seconds",
                                                           "healthy", "batch_invariant_actual", "ran_as_specified",
                                                           "prefix_caching_from_log", "record_name")})
        if not ok:
            tail = logtxt[-3000:]
            cfg = self.config
            self.stop()
            self.config = cfg
            raise RuntimeError(f"engine {repo} did not start (batch_invariant={bi}); log tail:\n{tail}")
        if actual != bi:
            cfg = self.config
            self.stop()
            self.config = cfg
            raise RuntimeError(f"A11 D4: engine {repo} was asked for batch_invariant={bi} but its environment "
                               f"has batch_invariant={actual}")
        from gateway.engine_client import HttpEngine
        return HttpEngine(f"http://127.0.0.1:{port}", served_name=served or repo)

    def logs(self) -> list[Path]:
        return sorted(self.log_dir.glob("engine*.log")) if self.log_dir.exists() else []


def publish_engine_files(env: "JobEnv", run_id: str) -> int:
    """A11 (D4): every engine record of this container, its whole log file so far and the server's
    help text, to <run>/sidecars/ on the volume. Called after every job that uses an engine, so the
    files grow to the engine's whole life. Returns files written."""
    d = env.vol_root / run_id / "sidecars"
    d.mkdir(parents=True, exist_ok=True)
    n = 0
    for rec in ENGINES.records.get(env.task_id, []):
        name = rec.get("record_name") or f"engine.{env.task_id}.mock{ENGINES.records[env.task_id].index(rec)}"
        body = {k: v for k, v in rec.items() if k != "log_path"}
        lp = Path(rec["log_path"]) if rec.get("log_path") else None
        if lp is not None and lp.exists():
            text = lp.read_text(errors="replace")
            body.update(parse_engine_log(text))       # the log keeps growing after the start
            _copy_file(lp, d / f"{name}.log")
            n += 1
        (d / f"{name}.json").write_text(json.dumps(body, sort_keys=True, indent=1, default=str) + "\n",
                                        encoding="utf-8")
        n += 1
    if ENGINES._help and env.task_id in ENGINES.records:
        (d / f"engine_help.{env.task_id}.txt").write_text(ENGINES._help, encoding="utf-8")
        n += 1
    return n


ENGINES = EngineManager()


@contextlib.contextmanager
def job_environ(values: dict):
    """Set environment variables for one job (the core reads LINEAGE_GPU_CLASS, the mock reads
    MOCK_MODE and MOCK_DRIFT_SALT), restoring them afterwards."""
    saved = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def mock_env(kind: str, arm: str) -> dict:
    """The mock's drift settings, exactly as run_local.py sets them per stage."""
    import run_local
    if kind in ("capture", "p0"):
        return {"MOCK_MODE": run_local.DRIFT.get(arm, "exact"), "MOCK_DRIFT_SALT": "default-16-in-flight"}
    if kind == "replay":
        return {"MOCK_MODE": run_local.REPLAY_DRIFT.get(arm, "exact"), "MOCK_DRIFT_SALT": C.HARDWARE_FLOAT_GPU}
    return {"MOCK_MODE": "exact", "MOCK_DRIFT_SALT": None}


def engine_environ(job: dict, ctx: dict, env: JobEnv, arm_gpu: str) -> dict:
    """LINEAGE_GPU_CLASS is the GPU this container really has; it must be the arm's class."""
    if env.gpu_class != arm_gpu:
        raise RuntimeError(f"job {job['id']} needs {arm_gpu}, function has {env.gpu_class}")
    vals = {"LINEAGE_GPU_CLASS": env.gpu_class}
    if ctx["engine_mode"] == "vllm":
        vals["LINEAGE_GPU_DRIVER"] = ENGINES.facts(env.gpu_class)["gpu"]["driver"]
    else:
        vals["LINEAGE_GPU_DRIVER"] = "mock"
        vals.update(mock_env(job["kind"], job["arm"]))
    return vals


def engine_for(job: dict, ctx: dict, env: "JobEnv", layout: str) -> Router:
    """The job's engine (A2 reuse), claimed for this container (A11 D3), and checked against the
    arm's layout (A11 D4): a layout a or d engine must not have batch-invariant mode set in its
    environment, a layout c or c1 engine must have it."""
    want = C.LAYOUTS[layout]["batch_invariant"]
    if bool(job["engine"]["batch_invariant"]) != want:
        raise RuntimeError(f"job {job['id']}: plan engine batch_invariant={job['engine']['batch_invariant']} but layout "
                           f"{layout} needs {want}")
    router = ENGINES.ensure(job["engine"], ctx["engine_mode"], env.gpu_class, task=env.task_id, job_id=job["id"],
                            single_engine=bool(job.get("single_engine")))
    got = router.info.get("batch_invariant")
    if got is not None and bool(got) != want:
        raise RuntimeError(f"A11 D4: job {job['id']} (layout {layout}) got an engine with batch_invariant={got}")
    return router


# ====================================================================== helpers
def _done_lines(path: Path) -> list[str]:
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()] if path.exists() else []


def _row_tasks(paths: list[Path]) -> set[str]:
    tasks = set()
    for p in paths:
        if p.exists():
            with p.open(encoding="utf-8") as fh:
                for line in fh:
                    if line.endswith("\n") and line.strip():
                        t = json.loads(line).get("task_id")
                        if t:
                            tasks.add(t)
    return tasks


def _expect(got: int, want: int, what: str) -> None:
    if got != want:
        raise RuntimeError(f"{what}: {got} committed, {want} planned")


def _work_dir(env: JobEnv, job: dict, name: str = "work") -> Path:
    p = env.work_root / f"{job['id']}.{name}"
    if p.exists():
        shutil.rmtree(p)
    return p


def write_sidecar(env: JobEnv, run_id: str, job: dict, body: dict) -> None:
    d = env.vol_root / run_id / "sidecars"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{job['id']}.{env.task_id}.json").write_text(json.dumps(body, sort_keys=True, indent=1, default=str) + "\n",
                                                       encoding="utf-8")


def _stores_link() -> tuple:
    return ("link", "stores_injected")


# ====================================================================== stages
def stage_prepare(job, ctx, env, run_id) -> dict:
    """Workload (--full on Modal, --tiny locally), stores, tenant keys, model download. Idempotent:
    an existing workload with the same seed and scale is kept, existing keys are never replaced."""
    from common.util import read_json
    from processor import crypto
    from workload.build import build
    vol_run = env.vol_root / run_id
    man = vol_run / "workload" / "manifest.json"
    built = False
    if man.exists():
        m = read_json(man)
        if m.get("seed") != ctx["seed"] or m.get("scale") != ctx["scale"]:
            raise RuntimeError(f"run {run_id} holds a workload with seed {m.get('seed')} scale {m.get('scale')}; "
                               f"this launch wants seed {ctx['seed']} scale {ctx['scale']}")
    else:
        view = View(vol_run, env.work_root / "prepare", {"workload": ("out", "workload", []),
                                                         "stores": ("out", "stores", [])})
        call_core(build, view.local, ctx["scale"], ctx["seed"])
        view.push()
        env.commit()
        built = True
    keys = View(vol_run, env.work_root / "prepare_keys", {"keys": ("out", "keys", None)})
    for t in C.TENANTS:
        crypto.tenant_key(keys.local / "keys", t, create=True)
    keys.push()
    env.commit()                         # never reload a volume with uncommitted writes
    downloaded = []
    if ctx["engine_mode"] == "vllm":
        from huggingface_hub import snapshot_download
        for repo, rev in [(r, v) for (r, v, _) in C.MODELS.values()] + [C.EMBEDDER_RETRIEVAL, C.EMBEDDER_SCORING]:
            snapshot_download(repo, revision=rev)
            downloaded.append(f"{repo}@{rev}")
        env.hf_commit()
    lists = shard_lists(vol_run, ctx["smoke_k"])
    needed = set()
    for arm, cfg in CAPTURE_ARMS.items():
        if not cfg.get("smoke_only") or ctx["smoke_k"]:
            needed.add(f"{cfg['subset']}@{cfg['model']}")
    for arm, cfg in REPLAY_ARMS.items():
        needed.add(f"{cfg['subset']}@{CAPTURE_ARMS[cfg['capture']]['model']}")
    missing = sorted(k for k in needed if not lists.get(k))
    if missing:
        raise RuntimeError(f"workload has no requests for {missing}")
    m = read_json(man)
    env.commit()
    return {"status": "ok", "built": built, "n_requests": m["n"], "models_downloaded": downloaded,
            "shard_lists": lists}


def stage_capture(job, ctx, env, run_id) -> dict:
    from common.paths import RunPaths
    from shim.capture import capture_p0, capture_shard
    arm = job["arm"]
    cfg = CAPTURE_ARMS[arm]
    group = job["params"].get("group")
    pats = [f"{s}.{group}.*" for s in job["shards"]] if group else [f"{s}.*" for s in job["shards"]]
    vol_run = env.vol_root / run_id
    view = View(vol_run, env.work_root / job["id"], {
        "workload": ("link", "workload"), "stores": ("link", "stores"),
        f"raw/{arm}": ("out", f"raw/{arm}", pats)}, reset=ctx.get("reset", False))
    if ctx.get("reset"):
        env.commit()
    paths = RunPaths(view.local)
    plans = plan_shards(view.local, cfg["subset"], cfg["model"], ctx["smoke_k"])
    n_new, n_req, files = 0, 0, []
    with job_environ(engine_environ(job, ctx, env, cfg["gpu"])):
        router = engine_for(job, ctx, env, cfg["layout"])
    with job_environ(engine_environ(job, ctx, env, cfg["gpu"])), \
            Pusher(view, env, **stall_settings(ctx, env)) as pusher:
        for sh in job["shards"]:
            ids = plans[sh]
            if group:
                n_new += call_core(capture_p0, view.local, arm, sh, group, "router", env.task_id,
                                   required={"smoke_k": ctx["smoke_k"], "engine": router})
                runs = 3 if group == "A" else 1
                _expect(len(_done_lines(paths.raw_done(arm, sh, group))), runs * len(ids), f"{arm}/{sh}.{group}")
                files.append(paths.raw(arm, f"{sh}.{group}", "outputs"))
            else:
                n_new += call_core(capture_shard, view.local, arm, sh, "router", env.task_id,
                                   required={"smoke_k": ctx["smoke_k"], "engine": router})
                _expect(len(_done_lines(paths.raw_done(arm, sh))), len(ids), f"{arm}/{sh}")
                files.append(paths.raw(arm, sh, "outputs"))
            n_req += len(ids)
            pusher.sync()                    # commit after every shard
            pusher.touch()
    return {"status": "ok", "n_requests": n_req, "n_new": n_new, "task_ids": sorted(_row_tasks(files)),
            "engine": router.describe()}


def stage_process(job, ctx, env, run_id) -> dict:
    """Stage 1.5 for one capture shard: the reference processor writes the records and content,
    then the Go binary (in the image under processor/go/bin) runs over the same raw spans and
    every tier; its parity report and per-record OTLP size go beside the records. A missing,
    unusable or disagreeing binary is reported and never stops the run: the records used are the
    reference's either way."""
    from common.paths import RunPaths
    from processor.go_parity import check_shard
    from processor.reference import process_shard
    arm = job["arm"]
    cfg = CAPTURE_ARMS[arm]
    pats = []
    for s in job["shards"]:
        pats += [f"*/{s}.jsonl", f"_{s}.done", f"_{s}.timing.jsonl", f"_{s}.go_parity.json", f"_{s}.go_sizes.jsonl"]
    view = View(env.vol_root / run_id, env.work_root / job["id"], {
        "workload": ("link", "workload"), "keys": ("link", "keys"), f"raw/{arm}": ("link", f"raw/{arm}"),
        f"records/{arm}": ("out", f"records/{arm}", pats), "content": ("out", "content", [])})
    plans = plan_shards(view.local, cfg["subset"], cfg["model"], ctx["smoke_k"])
    paths = RunPaths(view.local)
    n_new, parity = 0, {}
    with Pusher(view, env) as pusher:
        for sh in job["shards"]:
            n_new += call_core(process_shard, view.local, arm, sh, required={"work_dir": _work_dir(env, job, sh)})
            _expect(len(_done_lines(paths.records_done(arm, sh))), len(plans[sh]), f"records {arm}/{sh}")
            r = call_core(check_shard, view.local, arm, sh, required={"work_dir": _work_dir(env, job, f"go{sh}")})
            parity[sh] = {k: r[k] for k in ("status", "records_compared", "mismatches", "blob_mismatches", "note")}
            pusher.sync()
            pusher.touch()
    return {"status": "ok", "n_requests": sum(len(plans[s]) for s in job["shards"]), "n_new": n_new,
            "go_parity": parity}


def _ledger_complete(vol_run: Path, tier: str) -> dict | None:
    """The tenants entry of an ingest_cost.json that already covers every record of the tier."""
    cost = vol_run / "ledger" / "main" / tier / "ingest_cost.json"
    if not cost.exists():
        return None
    tenants = json.loads(cost.read_text(encoding="utf-8")).get("tenants", {})
    n_rec = 0
    for f in sorted((vol_run / "records" / "main" / tier).glob("*.jsonl")):
        n_rec += sum(1 for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip())
    return tenants if n_rec and sum(t.get("records", 0) for t in tenants.values()) == n_rec else None


def stage_ledger(job, ctx, env, run_id) -> dict:
    from ledger.ledger import ingest
    tier = job["params"]["tier"]
    vol_run = env.vol_root / run_id
    done = _ledger_complete(vol_run, tier)
    if done is not None:     # a rerun would add a head line and overwrite ingest_cost with n_appends 0
        return {"status": "ok", "skipped": "already ingested", "n_new": 0, "tenants": done}
    view = View(vol_run, env.work_root / job["id"], {
        "workload": ("link", "workload"), f"records/main/{tier}": ("link", f"records/main/{tier}"),
        f"ledger/main/{tier}": ("out", f"ledger/main/{tier}", None)})
    with Pusher(view, env):
        out = call_core(ingest, view.local, "main", tier, required={"work_dir": _work_dir(env, job)})
    return {"status": "ok", "n_new": out.get("n_appends"), "tenants": out.get("tenants")}


def stage_inject_stores(job, ctx, env, run_id) -> dict:
    from inject.stores import apply
    vol_run = env.vol_root / run_id
    if (vol_run / "inject" / "stores_manifest.json").exists() and (vol_run / "stores_injected" / "models.json").exists():
        return {"status": "ok", "skipped": "already applied"}
    view = View(vol_run, env.work_root / job["id"], {
        "stores": ("out", "stores_injected", None, "stores"), "inject": ("out", "inject", [])})
    man = call_core(apply, view.local, ctx["seed"], required={"work_dir": _work_dir(env, job)})
    view.push()           # stores_injected first, the manifest (in inject/) after it
    env.commit()
    return {"status": "ok", "live_rows_changed": len(man.get("live_changed_keys", []))}


def stage_inject_split(job, ctx, env, run_id) -> dict:
    from inject.split import build
    view = View(env.vol_root / run_id, env.work_root / job["id"], {
        "workload": ("link", "workload"), "records/main": ("link", "records/main"),
        "records/p4": ("out", "records/p4", [])})
    with Pusher(view, env):
        out = call_core(build, view.local, "main", "s1000",
                        required={"smoke_k": ctx["smoke_k"], "work_dir": _work_dir(env, job)})
    return {"status": "ok", "rows": out}


def replay_view_spec(arm: str, shards: list[str]) -> dict:
    cfg = REPLAY_ARMS[arm]
    rarm = cfg.get("records", cfg["capture"])
    pats = []
    for s in shards:
        pats += [f"*/{s}.jsonl", f"_{s}.*"]
    spec = {"workload": ("link", "workload"), "stores": _stores_link(), "keys": ("link", "keys"),
            "content": ("link", "content"), f"records/{rarm}": ("link", f"records/{rarm}"),
            f"replay/{arm}": ("out", f"replay/{arm}", pats)}
    for src in SHARE_FROM.get(arm, []):
        spec[f"replay/{src}"] = ("link", f"replay/{src}")
    return spec


def stage_replay(job, ctx, env, run_id) -> dict:
    from common.paths import RunPaths
    from replay.replay import replay_shard
    arm = job["arm"]
    cfg = REPLAY_ARMS[arm]
    alias = CAPTURE_ARMS[cfg["capture"]]["model"]
    view = View(env.vol_root / run_id, env.work_root / job["id"], replay_view_spec(arm, job["shards"]),
                reset=ctx.get("reset", False))
    if ctx.get("reset"):
        env.commit()
    plans = plan_shards(view.local, cfg["subset"], alias, ctx["smoke_k"])
    paths = RunPaths(view.local)
    n_new, files = 0, []
    with job_environ(engine_environ(job, ctx, env, cfg["gpu"])):
        router = engine_for(job, ctx, env, cfg["layout"])
    with job_environ(engine_environ(job, ctx, env, cfg["gpu"])), \
            Pusher(view, env, **stall_settings(ctx, env)) as pusher:
        for sh in job["shards"]:
            n_new += call_core(replay_shard, view.local, arm, sh, "router", env.task_id,
                               required={"smoke_k": ctx["smoke_k"], "engine": router})
            _expect(len(_done_lines(paths.replay_done(arm, sh))), len(plans[sh]), f"replay {arm}/{sh}")
            files += sorted((paths.replay_dir(arm)).glob(f"*/{sh}.jsonl"))
            pusher.sync()
            pusher.touch()
    return {"status": "ok", "n_requests": sum(len(plans[s]) for s in job["shards"]), "n_new": n_new,
            "task_ids": sorted(_row_tasks(files)), "engine": router.describe()}


def stage_p3(job, ctx, env, run_id) -> dict:
    """P3 for one condition: erase a local copy of the run, replay share-only over every
    survivor (arm p3), then replay the generation arm on the engine, and push the copy's
    results to <run>/erase_<cond>/. The erased copy is rebuilt on every attempt; replay rows
    already on the volume are pulled back so a retry resumes."""
    from common.paths import RunPaths
    from inject.erasure import erase
    from replay.replay import replay_shard
    cond = job["params"]["condition"]
    arms = job["params"]["arms"]
    vol_run = env.vol_root / run_id
    src = View(vol_run, env.work_root / f"{job['id']}.src", {
        "workload": ("link", "workload"), "stores": _stores_link(), "keys": ("link", "keys"),
        "content": ("link", "content"), "records": ("link", "records"),     # surviving_refs scans every arm
        "ledger/main": ("link", "ledger/main"), "replay/main": ("link", "replay/main"), "raw/main": ("link", "raw/main")})
    copy = env.work_root / "erased_copy"
    if copy.exists():
        shutil.rmtree(copy)
    er = call_core(erase, src.local, copy, cond)
    out_rel = f"erase_{cond}"
    for a in arms:                       # resume: this condition's replay rows already on the volume
        prev = vol_run / out_rel / "replay" / a
        if prev.exists():
            shutil.copytree(prev, copy / "replay" / a, dirs_exist_ok=True)
    pub = View.publisher(vol_run, copy, [(f"replay/{a}", f"{out_rel}/replay/{a}") for a in arms]
                         + [("ledger/main", f"{out_rel}/ledger/main")])
    _copy_file(copy / "erasure.json", vol_run / out_rel / "erasure.json")
    erased = set(er["request_ids"])
    paths = RunPaths(copy)
    n_new, files, router = 0, [], None
    # The erasure copy above is done before the watchdog starts; the engine start inside the
    # loop restarts its clock (touch_watchdogs in EngineManager)
    with Pusher(pub, env, **stall_settings(ctx, env)) as pusher:
        for a in arms:
            cfg = REPLAY_ARMS[a]
            alias = CAPTURE_ARMS[cfg["capture"]]["model"]
            share_only = bool(cfg.get("cpu_only"))
            plans = plan_shards(copy, cfg["subset"], alias, ctx["smoke_k"])
            if share_only:
                envv = {"LINEAGE_GPU_CLASS": None, "MOCK_MODE": None, "MOCK_DRIFT_SALT": None}
            else:
                envv = engine_environ(dict(job, kind="p3", arm=a), ctx, env, cfg["gpu"])
            with job_environ(envv):
                if not share_only:
                    router = engine_for(job, ctx, env, cfg["layout"])
                # share-only: an engine that refuses every call, so this CPU check can never generate
                no_engine = Router({}, {"share_only": True})
                for sh, ids in sorted(plans.items()):
                    if not ids:
                        continue
                    if share_only:
                        n_new += call_core(replay_shard, copy, a, sh, "router", env.task_id,
                                           required={"smoke_k": ctx["smoke_k"], "generate": "share_only",
                                                     "engine": no_engine})
                        want = len(ids)
                    else:
                        n_new += call_core(replay_shard, copy, a, sh, "router", env.task_id,
                                           required={"smoke_k": ctx["smoke_k"], "engine": router})
                        files += sorted(paths.replay_dir(a).glob(f"*/{sh}.jsonl"))
                        want = len([r for r in ids if r not in erased]) if cfg.get("survivors_of") else len(ids)
                    _expect(len(_done_lines(paths.replay_done(a, sh))), want, f"P3 {cond} {a}/{sh}")
                    pusher.sync()
                    pusher.touch()
    return {"status": "ok", "condition": cond, "n_erased": er["n_requests"], "n_new": n_new,
            "task_ids": sorted(_row_tasks(files)), "engine": router.describe() if router else None}


def stage_p6(job, ctx, env, run_id) -> dict:
    from inject.records import run
    view = View(env.vol_root / run_id, env.work_root / job["id"], {
        "workload": ("link", "workload"), "ledger/main": ("copy", "ledger/main"), "inject": ("out", "inject", [])})
    with Pusher(view, env):
        out = call_core(run, view.local, "main", "t0u", C.P6_MUTATIONS, ctx["seed"],
                        required={"work_dir": _work_dir(env, job)})
    return {"status": "ok", "detected": out.get("detected"), "n": out.get("n")}


def score_arms(smoke_k) -> dict:
    from common.arms import BYTE_TABLE_ARMS, ORDER_CONTROL, RANDOM_PAIR_ARMS
    p0 = [a for a, c in CAPTURE_ARMS.items() if c.get("p0") and (smoke_k or not c.get("smoke_only"))]
    return {"scores": list(REPLAY_ORDER), "p0": p0, "bytes": list(BYTE_TABLE_ARMS),
            "random_pairs": list(RANDOM_PAIR_ARMS), "order_control": list(ORDER_CONTROL)}


def stage_score(job, ctx, env, run_id) -> dict:
    """Per-request CSVs for every arm, P0 tables, byte tables, the P3 copies' CSVs, the run
    summary (run_local.summarise) and, where the modules exist, analyse_lineage and reproduce."""
    from analysis.random_pairs import run as random_pairs
    from analysis.score import bytes_table, order_control, score_arm, score_p0
    vol_run = env.vol_root / run_id
    base = env.work_root / "score"
    if base.exists():
        shutil.rmtree(base)
    spec = {"workload": ("link", "workload"), "stores": _stores_link(), "keys": ("link", "keys"),
            "content": ("link", "content"), "records": ("link", "records"), "raw": ("link", "raw"),
            "replay": ("link", "replay"), "inject": ("link", "inject"), "ledger": ("copy", "ledger"),
            "scores": ("out", "scores", [])}
    view = View(vol_run, base / run_id, spec)
    arms = score_arms(ctx["smoke_k"])
    copies = {}
    for d in sorted(vol_run.glob("erase_*")):
        cond = d.name.split("_", 1)[1]
        cspec = {"workload": ("link", "workload"), "records": ("link", "records"),
                 "replay/main": ("link", "replay/main"), "erasure.json": ("link", f"{d.name}/erasure.json"),
                 "scores": ("out", f"{d.name}/scores", [])}
        for a in sorted(p.name for p in (d / "replay").iterdir() if p.is_dir()) if (d / "replay").exists() else []:
            cspec[f"replay/{a}"] = ("link", f"{d.name}/replay/{a}")
        cv = View(vol_run, base / f"{run_id}_erase_{cond}", cspec)
        copies[cond] = cv
    emb = ctx["embedder"]
    done, problems = [], []

    def attempt(label, fn, *args, **kw):
        """One table. A failure is recorded and the next table is still written."""
        try:
            call_core(fn, *args, **kw)
            done.append(label)
        except Exception:
            problems.append(f"{label}: " + traceback.format_exc()[-1500:])

    with Pusher(view, env):
        for a in arms["scores"]:
            attempt(f"scores:{a}", score_arm, view.local, a, emb)
        for a in arms["p0"]:
            attempt(f"p0:{a}", score_p0, view.local, a)
        for a in arms["bytes"]:
            attempt(f"bytes:{a}", bytes_table, view.local, a)
        for a in arms["order_control"]:          # A12 (D1): the order control of P5b, before analyse_lineage
            attempt(f"order_control:{a}", order_control, view.local, a)
        # OR-sem chance baseline (PREREG section 4), before analyse_lineage, same embedder as the scores
        for a in arms["random_pairs"]:
            attempt(f"random_pairs:{a}", random_pairs, view.local, a, emb)
        for cond, cv in sorted(copies.items()):
            for a in sorted(p.name for p in (cv.local / "replay").iterdir() if p.is_dir() and p.name != "main"):
                attempt(f"scores:{cond}:{a}", score_arm, cv.local, a, emb, required={"truth_run_dir": view.local})
                cv.push()
        env.commit()
        summary = {}
        try:
            import run_local
            summary = run_local.summarise(view.local, ctx["smoke_k"])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                run_local.print_summary(summary)
            (view.local / "scores" / "summary.txt").write_text(buf.getvalue(), encoding="utf-8")
            (view.local / "scores" / "summary.json").write_text(
                json.dumps(summary, sort_keys=True, indent=1, default=str) + "\n", encoding="utf-8")
        except Exception:
            problems.append("summary: " + traceback.format_exc()[-1500:])
        for mod, extra in (("analysis.analyse_lineage", []), ("analysis.reproduce", ["--quiet"])):
            try:
                m = __import__(mod, fromlist=["main"])
            except ImportError:
                problems.append(f"{mod}: not present in the harness")
                continue
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    m.main(["--run-dir", str(view.local)] + extra)
            except SystemExit as exc:
                if exc.code not in (0, None):
                    problems.append(f"{mod}: exit {exc.code}")
            except Exception:
                problems.append(f"{mod}: " + traceback.format_exc()[-1500:])
            (view.local / "scores" / f"{mod.split('.')[-1]}.txt").write_text(buf.getvalue(), encoding="utf-8")
        # A11 (D4): every engine ran in its layout's mode, from the engine environments the capture and
        # replay sidecars record; a wrong mode fails the run (the score job ends in error)
        try:
            from common.engine_env import check_engine_modes
            modes = check_engine_modes(vol_run)
            (view.local / "scores" / "engine_modes.json").write_text(
                json.dumps(modes, sort_keys=True, indent=1) + "\n", encoding="utf-8")
            for prob in modes["problems"]:
                problems.append("engine mode: " + prob)
        except Exception:
            problems.append("engine mode check: " + traceback.format_exc()[-1500:])
        (view.local / "scores" / "score_job.json").write_text(
            json.dumps({"done": done, "problems": problems, "embedder": emb}, sort_keys=True, indent=1) + "\n",
            encoding="utf-8")
    hard = [p for p in problems if "not present" not in p]
    if hard:
        raise RuntimeError("scoring finished with problems (CSVs are on the volume):\n" + "\n".join(hard))
    return {"status": "ok", "scored": len(done), "notes": problems}


STAGES = {"prepare": stage_prepare, "capture": stage_capture, "p0": stage_capture, "process": stage_process,
          "ledger": stage_ledger, "inject_stores": stage_inject_stores, "inject_split": stage_inject_split,
          "replay": stage_replay, "p3": stage_p3, "p6": stage_p6, "score": stage_score}


def run_job(job: dict, ctx: dict, env: JobEnv) -> dict:
    """Entry point of every container. Refuses (without doing any work) a job whose forbidden
    task ids include this container's; records a sidecar on the volume whatever happens."""
    run_id = ctx["run_id"]
    if not env.task_id:
        raise RuntimeError("no task id: MODAL_TASK_ID is not set")
    if env.task_id in set(ctx.get("forbid_tasks") or []):
        return {"status": "refused", "task_id": env.task_id, "reason": "container already handled these requests"}
    env.reload()                                   # see other containers' committed output
    env = dataclasses.replace(env, work_root=env.work_root / job["id"])
    if env.work_root.exists():
        shutil.rmtree(env.work_root)
    env.work_root.mkdir(parents=True)
    side = {"job": job["id"], "kind": job["kind"], "arm": job["arm"], "shards": job["shards"], "task_id": env.task_id,
            "function_gpu": env.gpu_class, "attempt": ctx.get("attempt"), "reset": ctx.get("reset"),
            "engine_mode": ctx["engine_mode"], "python": sys.version.split()[0], "t_start": wall_time()}
    write_sidecar(env, run_id, job, dict(side, status="running"))   # a lost container still leaves a trace
    env.commit()
    try:
        try:
            result = STAGES[job["kind"]](job, ctx, env, run_id)
        finally:
            if job.get("engine"):
                try:                    # A11 (D4): engine records and whole logs, success or failure
                    publish_engine_files(env, run_id)
                except Exception:
                    pass
        result.setdefault("task_id", env.task_id)
        if job["kind"] in ("capture", "p0", "replay", "p3") and env.task_id not in result.get("task_ids", [env.task_id]):
            result["task_ids"] = sorted(set(result.get("task_ids", [])) | {env.task_id})
        side.update(status="ok", result=result, engine_config=ENGINES.config if job.get("engine") else None,
                    container_engines=ENGINES.history.get(env.task_id) if job.get("engine") else None,
                    t_end=wall_time())
        write_sidecar(env, run_id, job, side)
        env.commit()
        return result
    except Exception:
        side.update(status="error", error=traceback.format_exc()[-4000:], t_end=wall_time(),
                    engine_config=ENGINES.config if job.get("engine") else None)
        try:
            write_sidecar(env, run_id, job, side)
            env.commit()
        except Exception:
            pass
        raise
    finally:
        shutil.rmtree(env.work_root, ignore_errors=True)


def run_job_safe(job: dict, ctx: dict, env: JobEnv) -> dict:
    """What the Modal functions call: a stage exception becomes a result with status "error"
    (the sidecar on the volume holds the traceback), so it is never retried by Modal; only a
    lost container (preemption) is."""
    try:
        return run_job(job, ctx, env)
    except Exception:
        return {"status": "error", "task_id": env.task_id, "error": traceback.format_exc()[-4000:]}


# ====================================================================== read side (fetch, status)
FETCH_GLOBS = ["_driver/*.json", "_driver/journal.jsonl", "_driver/done/*.json", "sidecars/*", "scores/*",
               "erase_*/scores/*", "erase_*/erasure.json", "inject/*.json", "inject/*.jsonl", "workload/manifest.json",
               "raw/*/*.engine.*.json", "replay/*/_*.engine.*.json", "replay/*/_*.shares.jsonl",
               "records/*/_*.timing.jsonl", "records/*/_*.go_parity.json", "records/*/_*.go_sizes.jsonl",
               "ledger/*/*/ingest_cost.json", "ledger/*/*/*.witness.jsonl"]
NEVER_FETCH = ("keys/", "content/")


def list_run_files(run_root: Path, everything: bool = False) -> list[tuple[str, int]]:
    root = Path(run_root)
    out = []
    for f in sorted(root.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(root).as_posix()
        if rel.startswith(NEVER_FETCH) or rel.endswith(".tmp"):
            continue
        if everything or any(fnmatch.fnmatch(rel, g) for g in FETCH_GLOBS):
            out.append((rel, f.stat().st_size))
    return out


def read_chunk(run_root: Path, rel: str, offset: int, length: int) -> bytes:
    p = (Path(run_root) / rel).resolve()
    if Path(run_root).resolve() not in p.parents:
        raise ValueError(f"{rel} is outside the run")
    with p.open("rb") as fh:
        fh.seek(offset)
        return fh.read(length)


def latest_run(vol_root: Path) -> str:
    runs = []
    for d in Path(vol_root).iterdir() if Path(vol_root).exists() else []:
        rj = d / "_driver" / "run.json"
        if rj.exists():
            runs.append((json.loads(rj.read_text()).get("t_start", 0), d.name))
    return sorted(runs)[-1][1] if runs else ""


def run_status(run_root: Path) -> dict:
    root = Path(run_root)
    drv = root / "_driver"
    if not (drv / "run.json").exists():
        return {"exists": False}
    plan = json.loads((drv / "plan.json").read_text()) if (drv / "plan.json").exists() else None
    done = {p.stem for p in (drv / "done").glob("*.json")} if (drv / "done").exists() else set()
    by_stage: dict = {}
    for j in (plan or {}).get("jobs", []):
        s = by_stage.setdefault(j["stage"], {"jobs": 0, "done": 0})
        s["jobs"] += 1
        s["done"] += j["id"] in done
    events = [json.loads(x) for x in (drv / "journal.jsonl").read_text().splitlines() if x.strip()] \
        if (drv / "journal.jsonl").exists() else []
    failed = sorted({e["job"] for e in events if e["event"] == "job_failed"} - done)
    return {"exists": True, "run": json.loads((drv / "run.json").read_text()), "plan_resolved": bool(plan and not plan["estimated"]),
            "stages": by_stage, "done": len(done), "total": len((plan or {}).get("jobs", [])), "failed": failed,
            "retries": sum(1 for e in events if e["event"] == "job_retry"),
            "halts": [e for e in events if e["event"] == "halt"],
            "requests_committed": count_committed(root), "journal_tail": events[-25:],
            "driver_done": json.loads((drv / "driver_done.json").read_text()) if (drv / "driver_done.json").exists() else None,
            "estimate": (plan or {}).get("estimate")}
