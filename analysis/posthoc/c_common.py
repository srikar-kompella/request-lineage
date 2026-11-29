"""Shared helpers for the C series of POST HOC analyses (not pre-registered). No new model runs.
Read-only on the run directory. Reuses lib.py and a_common.py. Nothing is imported from the harness.
Usage of every c_*.py:  python3 -I c_XX.py [--run-dir DIR]   (else the RUN environment variable).
HARNESS (environment variable) is the directory of the harness code read by c40; default: this repository.
"""
import sys, os
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from a_common import *          # noqa  (RUN, OUT, jl, norm, eq, capture, replay, scores, engine_records, engine_log, Tee, pct, short, ...)
import bisect, calendar, csv, time
from collections import defaultdict, Counter

HARNESS = os.environ.get("HARNESS") or REPO

# ------------------------------------------------------------------ engine facts
RXC = {
    "log_engine_version": r"Initializing a V1 LLM engine \(v([\d.]+)\)",
    "log_model_path": r"with config: model='([^']+)'",
    "log_tokenizer_path": r"tokenizer='([^']+)'",
    "log_revision": r" revision=(\w+),",
    "log_tokenizer_revision": r"tokenizer_revision=(\w+)",
    "dtype": r"dtype=(torch\.\w+)",
    "max_seq_len": r"max_seq_len=(\d+)",
    "engine_seed": r" seed=(\d+)",
    "prefix_caching": r"enable_prefix_caching=(\w+)",
    "chunked_prefill": r"enable_chunked_prefill=(\w+)",
    "enforce_eager": r"enforce_eager=(\w+)",
    "attn_backend": r"Using (\S+) attention backend",
    "attn_candidates": r"out of potential backends: (\[.*?\])",
    "flashattn_ver": r"Using FlashAttention version (\d+)",
    "gen_config": r"overridden by the model's `generation_config.json`: `(\{.*?\})`",
    "chat_template_format": r"chat template content format to be '(\w+)'",
    "artifact_bytes": r"collected artifacts: \d+ entries, \d+ artifacts, (\d+) bytes",
    "compile_cache_dir": r"torch_compile_cache/(\w+)/rank",
    "first_ts": r"INFO (\d\d-\d\d \d\d:\d\d:\d\d) \[startup",
}


def variant(model, nbytes):
    """Compiled-artifact size class (EXTRA_ANALYSES_A, A1b). 7B: base 3,889,40x plus A (+31,160) and/or B (+55,476).
    1.5B: one class 3,952,45x. Batch-invariant engines log no artifact line."""
    if not nbytes:
        return "not logged"
    n = int(nbytes)
    if "7B" in model:
        d = n - 3889402
        if 0 <= d <= 8:
            return "base"
        if 31155 <= d <= 31170:
            return "A"
        if 55470 <= d <= 55484:
            return "B"
        if 86630 <= d <= 86644:
            return "A+B"
        return f"other({n})"
    if "1.5B" in model:
        return "single" if 3952450 <= n <= 3952462 else f"other({n})"
    return f"other({n})"


def _epoch(ts, year=2026):
    """'11-16 19:37:54' (UTC, as the engine logs print it) -> epoch seconds"""
    return calendar.timegm(time.strptime(f"{year}-{ts}", "%Y-%m-%d %H:%M:%S"))


def engine_facts():
    """One dict per engine record, keyed by record name 'engine.<task>.<k>'. Every value says where it came from:
    rec = sidecars/engine.<task>.<k>.json (written by the harness from /proc and nvidia-smi), log = the engine's own log."""
    out = {}
    for (task, k), rec in sorted(engine_records().items()):
        txt = "\n".join(engine_log(task, k))
        f = {"task": task, "k": k, "name": f"engine.{task}.{k}", "job": rec.get("job"),
             "engine_name": rec["engine"],                                  # rec
             "engine_version": rec["vllm_version"],                         # rec (pip metadata of the image)
             "bi_requested": rec["batch_invariant_requested"],              # rec (plan)
             "bi_actual": rec["batch_invariant_actual"],                    # rec (/proc/<pid>/environ of the engine)
             "env_source": rec.get("env_source"),
             "vllm_env": canon(rec.get("vllm_env_from_proc")),              # rec (/proc)
             "argv": " ".join(rec["argv"]),                                 # rec
             "model_repo": rec["model"], "model_revision": rec["revision"],   # rec
             "gpu_name": rec["gpu"]["name"], "gpu_mem": rec["gpu"].get("memory"), "driver": rec["gpu"]["driver"],   # rec (nvidia-smi)
             "prefix_caching_rec": rec.get("prefix_caching_from_log"),
             "engines_before": rec["container_engines_before"],
             "ran_as_specified": rec["ran_as_specified"]}
        for name, rx in RXC.items():
            m = re.search(rx, txt)
            f[name] = m.group(1) if m else ""
        gc = eval(f["gen_config"], {"__builtins__": {}}) if f["gen_config"] else {}
        f["top_k"] = gc.get("top_k", "engine default (none logged)")
        f["repetition_penalty"] = gc.get("repetition_penalty", "engine default (none logged)")
        f["default_temperature"] = gc.get("temperature")
        f["default_top_p"] = gc.get("top_p")
        f["variant"] = variant(rec["model"], f["artifact_bytes"])
        f["t0"] = _epoch(f["first_ts"]) if f["first_ts"] else None
        f["n_post"] = txt.count("POST /v1/chat/completions")
        out[f["name"]] = f
    return out


class EngineAt:
    """Which engine record generated a row: the engine of the row's task and model whose log starts last before the row."""
    def __init__(self, facts):
        self.by = defaultdict(list)
        for f in facts.values():
            self.by[(f["task"], f["model_repo"])].append((f["t0"], f["name"]))
        for v in self.by.values():
            v.sort()

    def __call__(self, task, repo, t):
        v = self.by.get((task, repo))
        if not v:
            return None
        if len(v) == 1:
            return v[0][1]
        i = bisect.bisect_right([x[0] for x in v], t) - 1
        return v[max(i, 0)][1]


def side_files():
    """(kind, arm, shard, task) -> per-shard engine sidecar written by capture / replay
    (raw/<arm>/<shard>.engine.<task>.json, replay/<arm>/_<shard>.engine.<task>.json)."""
    d = {}
    for f in glob.glob(f"{RUN}/raw/*/*.engine.*.json"):
        arm = f.split("/")[-2]
        b = os.path.basename(f)
        sh, task = b.split(".engine.")[0], b.split(".engine.")[1][:-5]
        d[("capture", arm, sh, task)] = json.load(open(f))
    for f in glob.glob(f"{RUN}/replay/*/_*.engine.*.json"):
        arm = f.split("/")[-2]
        b = os.path.basename(f)
        sh, task = b.split(".engine.")[0][1:], b.split(".engine.")[1][:-5]
        d[("replay", arm, sh, task)] = json.load(open(f))
    return d


def in_flight_of(kind, arm, task, SF):
    """client-side requests in flight of a job: capture sidecar field in_flight, replay sidecar field window"""
    vals = {(v.get("in_flight") if kind == "capture" else v.get("window")) for (k, a, s, t), v in SF.items()
            if k == kind and a == arm and t == task}
    return vals.pop() if len(vals) == 1 else sorted(vals)


CAPTURE_OF = {"main": "main", "main_real": "main_real", "f_model": "main", "f_corpus": "main", "f_template": "main", "f_all": "main",
              "f_hardware": "main", "f_hardware_real": "main_real", "r_conc": "r_conc", "r_conc_real": "r_conc_real",
              "r_seed": "r_seed", "seqref": "seqref", "seqref_real": "seqref_real", "seqref_real_nopc": "seqref_real_nopc"}
T1_ARMS = ["main", "main_real", "seqref", "seqref_real", "seqref_real_nopc", "r_conc", "r_conc_real", "r_seed"]
T0U_ONLY_ARMS = ["f_hardware", "f_hardware_real", "f_model", "f_template", "f_corpus", "f_all"]


def rows_by_req(arm, tier):
    """request id -> replay rows of a tier, with shard"""
    return replay(arm, tier)


def dist5(v):
    v = sorted(v)
    n = len(v)
    q = lambda p: v[max(0, math.ceil(p * n) - 1)]     # nearest rank
    return dict(n=n, mean=sum(v) / n, p5=q(.05), p50=q(.5), p95=q(.95), p99=q(.99), max=v[-1], min=v[0])
