"""Shard plan and cost estimate for one run of the lineage experiment on Modal.

Pure Python: no modal import, nothing here touches the network. The driver on Modal
and the local tests build the plan with the same code.

    python3 plan.py            # main run: every job, its dependencies and the estimate
    python3 plan.py --smoke    # smoke run (40-request smoke subsets plus the consistency check)

A plan is a list of jobs. A job is one unit of work for one container: a capture
shard, a P0 group, a CPU pass, a replay shard, the P3 chain for one erasure
condition, or scoring. Jobs carry their dependencies, a priority (amendment A3) and
the Modal function that runs them. Before the workload exists the shard lists are
synthetic (sizes from common/constants.py and workload/build.py); after the prepare
job the driver rebuilds the plan from the run's own shards.json.

Priority order (A3): (1) P0 and the M-det capture,
(2) the M-det pins-honoured replay with the ladder, (3) M-real, (4) floating arms,
(5) realism arms, (6) P4, (7) P3 and P6, then scoring.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent
for _p in (str(HARNESS), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from common import constants as C  # noqa: E402
from common.arms import CAPTURE_ARMS, REPLAY_ARMS, REPLAY_ORDER, SHARE_FROM, default_mode, engine_flags  # noqa: E402

DEFAULT_SEED = 20261114
SMOKE_K = 40                      # PREREGISTRATION section 7: 40 stratified requests per arm
GPU_LIMIT = 10                    # A2: Starter plan, 10 GPUs at once
CPU_LIMIT = 5                     # CPU containers in flight. Was 20; fewer concurrent volume writers
LEDGER_TIERS = ["t0", "t0u", "t1", "t2"]   # as run_local.py

# ------------------------------------------------------------------ Modal functions
# gpu None = CPU container. max_containers per function: the functions that can be busy in
# one stage sum to at most GPU_LIMIT, and the driver also never has more than GPU_LIMIT GPU
# jobs in flight across all functions (orchestrate.py), which is the binding guard.
# gpu is the GPU class (the core's LINEAGE_GPU_CLASS, the nvidia-smi check, the price); modal_gpu is the
# string given to Modal. A10 (D6): H100 work asks for "H100!", which forbids Modal's automatic
# substitution of another class (an H200); every engine job still checks nvidia-smi.
# A11 (D3): the default-mode arms (seqref, seqref_real, seqref_real_nopc, r_conc, r_conc_real; capture and
# replay) run in cap_h100_dflt and rep_h100_dflt, used for nothing else, with single-use containers (one
# job, so one engine, per container life). A11 (D7): every P0 group has its own A, B and C containers:
# groups A, B and C run in single-use functions of their own.
FUNCTIONS = {
    "aux_l4":        {"gpu": "L4",   "modal_gpu": "L4",    "max_containers": 1, "single_use": False, "role": "prepare (workload, embeddings, model download) and scoring"},
    "cap_h100":      {"gpu": "H100", "modal_gpu": "H100!", "max_containers": 3, "single_use": False, "role": "stage 1 capture, batch-invariant arms"},
    "cap_h100_a":    {"gpu": "H100", "modal_gpu": "H100!", "max_containers": 1, "single_use": True,  "role": "P0 group A (single-use: each group its own container)"},
    "cap_h100_b":    {"gpu": "H100", "modal_gpu": "H100!", "max_containers": 1, "single_use": True,  "role": "P0 group B (own function, so never A's container; single-use)"},
    "cap_h100_c":    {"gpu": "H100", "modal_gpu": "H100!", "max_containers": 1, "single_use": True,  "role": "P0 group C (own function, so never A's or B's container; single-use)"},
    "cap_h100_dflt": {"gpu": "H100", "modal_gpu": "H100!", "max_containers": 3, "single_use": True,  "role": "stage 1 capture, default-mode arms only (A11 D3)"},
    "rep_h100":      {"gpu": "H100", "modal_gpu": "H100!", "max_containers": 4, "single_use": False, "role": "stage 2 replay on H100, batch-invariant arms, and the P3 chains"},
    "rep_h100_dflt": {"gpu": "H100", "modal_gpu": "H100!", "max_containers": 3, "single_use": True,  "role": "stage 2 replay, default-mode arms only (A11 D3)"},
    "rep_l4":        {"gpu": "L4",   "modal_gpu": "L4",    "max_containers": 2, "single_use": False, "role": "stage 2 replay on L4 (F-hardware)"},
    "cpu":           {"gpu": None,   "modal_gpu": None,    "max_containers": CPU_LIMIT, "single_use": False, "role": "stage 1.5 and CPU passes"},
}
STAGE_FUNCTIONS = {           # functions that may be busy at the same time within one stage
    "stage1": ["aux_l4", "cap_h100", "cap_h100_a", "cap_h100_b", "cap_h100_c", "cap_h100_dflt"],
    "stage2": ["aux_l4", "rep_h100", "rep_h100_dflt", "rep_l4"],
}
ROLE_FUNCTION = {("cap", "H100"): "cap_h100", ("rep", "H100"): "rep_h100", ("rep", "L4"): "rep_l4",
                 ("cap", "H100", "default"): "cap_h100_dflt", ("rep", "H100", "default"): "rep_h100_dflt"}
P0_GROUP_FUNCTION = {"A": "cap_h100_a", "B": "cap_h100_b", "C": "cap_h100_c"}

# ------------------------------------------------------------------ priorities (A3)
CAPTURE_PRIORITY = {"main": 1, "p0_det": 1, "consistency_det": 1,
                    "main_real": 3, "p0_real": 3, "consistency_real": 3,
                    "r_conc": 5, "r_conc_real": 5, "r_seed": 5, "seqref": 5, "seqref_real": 5, "seqref_real_nopc": 5}
REPLAY_PRIORITY = {"main": 2, "main_real": 3,
                   "f_model": 4, "f_corpus": 4, "f_template": 4, "f_all": 4, "f_hardware": 4, "f_hardware_real": 4,
                   "seqref": 5, "r_conc": 5, "r_conc_real": 5, "seqref_real": 5, "seqref_real_nopc": 5, "r_seed": 5,
                   "p4": 6}
P_INJECT_STORES, P_LEDGER, P_SPLIT, P_P3, P_P6, P_SCORE = 1, 2, 6, 7, 7, 8

# ------------------------------------------------------------------ prices and timings
PRICES = {"L4": 0.80, "L40S": 1.95, "H100": 3.95}       # dollars per GPU-hour used by the estimate
CPU_PRICE_PER_HOUR = 0.16                               # ASSUMPTION: 2 cores and 8 GiB (app.py); check on the bill
# Seconds per request, vLLM 0.33.0, from the engine probe's table (probe.py; throughput at the layout's requests
# in flight). c1 = batch-invariant engine, one in flight = the probe's c_seq row.
S_PER_REQ = {
    ("qwen2.5-1.5b", "c", "H100"): 0.09, ("qwen2.5-1.5b", "c1", "H100"): 1.22,
    ("qwen2.5-1.5b", "a", "H100"): 0.43, ("qwen2.5-1.5b", "d", "H100"): 0.04,
    ("qwen2.5-7b", "c", "H100"): 0.32, ("qwen2.5-7b", "c1", "H100"): 3.77,
    ("qwen2.5-7b", "a", "H100"): 1.28, ("qwen2.5-7b", "d", "H100"): 0.11,
    ("qwen2.5-1.5b", "c", "L4"): 0.26, ("qwen2.5-7b", "c", "L4"): 1.24,
}
# Start-up and per-job figures were measured in a smoke run on 2026-11-15 (its sidecars and
# journal); per-request generation keeps the probe's timings (S_PER_REQ), because the smoke
# shards (40 requests) never filled a 16-wide window.
QWEN3_FACTOR = 1.15            # ASSUMPTION: Qwen3-1.7B generation was not probed; taken as 1.15 x Qwen2.5-1.5B
# Calls per request at capture: 20 % of S1000 and of the 4,000 are tool requests with two model calls.
# MEASURED in the smoke on M-real (tools called 12/12): 1.3 on its 30 %-tool smoke subset, i.e. 1 + tool share.
# M-det called a tool 3/12 under the old template; under A11 D1 the CPU proxy called every tool 72/72.
CALLS_PER_REQUEST = 1.2
WINDOW_FACTOR = 1.3            # ASSUMPTION: replay runs in barrier windows of 16, slower than free flow (not measurable at n = 40)
# Distinct generations of a replay arm per (request x CALLS_PER_REQUEST), after sharing (A4 (1)).
# Derived from the smoke's share logs (scores/analysis/shares.csv): every tier of a request shares call 0
# and a derivable tool's call 1; a live tool's call 1 differs between tiers that hold the tool result and
# tiers that do not in 4 of 6 smoke requests. So 1 + 0.2 + 0.1 x 0.67 = 1.27 calls per request, 1.06 x 1.2.
# f_corpus generated 3 of 40 (the rest shared main/t0u); p4 started no engine. A11 (D3): the default-mode
# arms no longer share, so r_conc, r_conc_real and seqref_real generate their own (were 0.3, 1.1, 0.3).
GEN_FACTOR = {"main": 1.06, "main_real": 1.06, "f_model": 1.0, "f_corpus": 0.1, "f_template": 1.0, "f_all": 1.0,
              "f_hardware": 1.0, "f_hardware_real": 1.0, "seqref": 1.06, "r_conc": 1.06, "r_conc_real": 1.06,
              "seqref_real": 1.06, "seqref_real_nopc": 1.06, "r_seed": 1.06, "p4": 0.0}
CONTAINER_BOOT_S = 5           # MEASURED: submit to job start of a container's first job, H100, median 4.1 s (2.9 to 6.9)
ENGINE_START_S = {             # MEASURED: engine start to healthy, medians over the smoke's engine starts
    ("qwen2.5-1.5b", "H100"): 110, ("qwen2.5-7b", "H100"): 112, ("qwen3-1.7b", "H100"): 110,
    ("qwen2.5-1.5b", "L4"): 200, ("qwen2.5-7b", "L4"): 224}
JOB_OVERHEAD_S = 20            # MEASURED: per GPU job beyond engine start and probe-timed generation, median 18 s
PREPARE_S = 370                # MEASURED: prepare job 368 s (datasets, 100k bge-small embeddings, model download, cached)
SCORE_S_PER_ROW = 0.033        # MEASURED: score job 109 s over 3,295 score rows (bge-base cosines and CSVs)
SCORE_MIN_S = 110              # MEASURED: the smoke's score job
P3_CPU_S = 400                 # ASSUMPTION: erasure copy and share-only replay per condition at 4,000 requests
                               # (the smoke's CPU part, about 5 to 90 s at 50 requests, does not scale cleanly)
CPU_JOB_S = {"process": 15, "ledger": 10, "inject_stores": 20, "inject_split": 10, "p6": 15}   # MEASURED (smoke)
PROCESS_S_PER_REQ = 0.3        # MEASURED: process jobs 6 to 15 s per 40-request shard


def model_key(alias: str, floated: bool = False) -> str:
    return (C.MODEL_ALIAS_FLOAT if floated else C.MODEL_ALIASES_AT_CAPTURE)[alias]


def s_per_req(mkey: str, layout: str, gpu: str) -> float:
    base = "qwen2.5-1.5b" if mkey == "qwen3-1.7b" else mkey
    s = S_PER_REQ.get((base, layout, gpu))
    if s is None:
        raise KeyError(f"no probe timing for model {mkey} layout {layout} on {gpu}; add it to plan.S_PER_REQ")
    return s * (QWEN3_FACTOR if mkey == "qwen3-1.7b" else 1.0)


def lazy_engine(arm: str) -> bool:
    """P4 needs both the capture model and the floating replacement, yet by design every one of
    its generations is shared from `main` or `f_model` (A4 (1)); on the mock it makes no engine
    call at all. Its engines therefore start only on first use, which also avoids two vLLM
    engines on one GPU (layout b never started in the probe) unless a call really needs them."""
    return len(replay_models(arm)) > 1


def replay_models(arm: str) -> list[str]:
    """Model keys the engine of a replay arm must serve (capture model, floated model, or both for P4)."""
    cfg = REPLAY_ARMS[arm]
    alias = CAPTURE_ARMS[cfg["capture"]]["model"]
    if "model" in cfg.get("float", []):
        return [model_key(alias, floated=True)]
    if any(str(t).startswith("dep_") for t in cfg["tiers"]):
        return sorted({model_key(alias), model_key(alias, floated=True)})
    return [model_key(alias)]


def function_for(role: str, gpu: str, default: bool = False) -> str:
    """The Modal function of a capture or replay job. A11 (D3): default-mode arms (layouts a and d) get
    functions of their own, used for nothing else."""
    fn = ROLE_FUNCTION.get((role, gpu, "default") if default else (role, gpu))
    if fn is None:
        raise KeyError(f"no Modal function for role {role} on {gpu}"
                       f"{' (default mode)' if default else ''}; add one to plan.FUNCTIONS and app.py")
    return fn


def plan_engine(models: list[str], layout: str, cfg: dict) -> dict:
    """The engine a job needs: models, batch-invariant flag of the layout, and (A11 D6) any engine flags."""
    e = {"models": list(models), "batch_invariant": C.LAYOUTS[layout]["batch_invariant"]}
    fl = engine_flags(cfg)
    if fl:
        e["flags"] = fl
    return e


# ------------------------------------------------------------------ shard lists
def smoke_size(smoke_k: int = SMOKE_K) -> int:
    """Requests per arm in a smoke run: workload.build.smoke_counts over the S1000 strata (A8 (11),
    A11 (D8): proportional to the strata, at least 10 per stratum, so 50 for k = 40)."""
    from workload.build import smoke_counts
    pool = [{"stratum": st} for st, n in C.S1000.items() for _ in range(n)]
    return sum(smoke_counts(pool, smoke_k).values())


def synthetic_shard_lists(smoke: bool, smoke_k: int = SMOKE_K) -> dict[str, dict[str, int]]:
    """Shard sizes as workload/build.py makes them at full scale, for the estimate only."""
    def split(n: int, size: int) -> dict[str, int]:
        return {f"{k:03d}": min(size, n - k * size) for k in range(math.ceil(n / size))}
    det, real = 500, 250
    n_s1000 = sum(C.S1000.values())
    quarter = math.ceil(n_s1000 / C.ONE_AT_A_TIME_SHARDS)
    full = {"all@det": split(C.N_MAIN, det), "s1000@det": split(n_s1000, det), "s1000@real": split(n_s1000, real),
            "s1000q@det": split(n_s1000, quarter), "s1000q@real": split(n_s1000, quarter),
            "p0_det@det": split(C.P0_N["det"], det), "p0_real@real": split(C.P0_N["real"], real),
            "consistency@det": split(C.CONSISTENCY_N, det), "consistency@real": split(C.CONSISTENCY_N, real)}
    if not smoke:
        return full
    n = smoke_size(smoke_k)
    out = {k: {"000": n} for k in full}
    out["consistency@det"] = dict(full["consistency@det"])
    out["consistency@real"] = dict(full["consistency@real"])
    return out


# ------------------------------------------------------------------ jobs
def _job(jid, stage, kind, priority, function, **kw) -> dict:
    j = {"id": jid, "stage": stage, "kind": kind, "priority": priority, "function": function,
         "gpu": FUNCTIONS[function]["gpu"], "arm": None, "shards": [], "n_requests": 0, "depends_on": [],
         "distinct_from": [], "engine": None, "params": {}, "rule": "", "est_gpu_s": 0.0, "est_cpu_s": 0.0,
         "soft_deps": False,
         # A11 (D3): a job in a single-use function refuses a container that started another engine
         "single_engine": bool(FUNCTIONS[function].get("single_use"))}
    j.update(kw)
    return j


def _groups(shards: dict[str, int], smoke: bool) -> list[tuple[str, list[str], int]]:
    """(label, shard ids, requests). Main run: one job per shard. Smoke: one job per arm, so a
    40-request arm spread over several shards still costs one container."""
    items = sorted((s, n) for s, n in shards.items() if n > 0)
    if not items:
        return []
    if smoke:
        return [("all", [s for s, _ in items], sum(n for _, n in items))]
    return [(s, [s], n) for s, n in items]


class Plan:
    def __init__(self, jobs: list[dict], smoke: bool, smoke_k: int | None, seed: int, estimated: bool):
        self.jobs, self.smoke, self.smoke_k, self.seed, self.estimated = jobs, smoke, smoke_k, seed, estimated
        self.by_id = {j["id"]: j for j in jobs}
        if len(self.by_id) != len(jobs):
            raise ValueError("duplicate job ids in plan")
        for j in jobs:
            for d in j["depends_on"] + j["distinct_from"]:
                if d not in self.by_id:
                    raise ValueError(f"job {j['id']} refers to unknown job {d}")

    def job(self, jid: str) -> dict:
        return self.by_id[jid]

    def resolve(self, shard_lists: dict) -> "Plan":
        return build_plan(self.smoke, shard_lists, self.seed, self.smoke_k or SMOKE_K)

    def to_dict(self) -> dict:
        return {"smoke": self.smoke, "smoke_k": self.smoke_k, "seed": self.seed, "estimated": self.estimated,
                "jobs": self.jobs, "estimate": estimate(self)}


def build_plan(smoke: bool = False, shard_lists: dict | None = None, seed: int = DEFAULT_SEED,
               smoke_k: int = SMOKE_K) -> Plan:
    estimated = shard_lists is None
    if estimated:
        shard_lists = synthetic_shard_lists(smoke, smoke_k)
    jobs: list[dict] = []
    add = jobs.append

    add(_job("prepare", "prepare", "prepare", 0, "aux_l4", rule="PREREG section 3 (workload, stores)",
             est_gpu_s=PREPARE_S))

    # ---------------------------------------------------------- stage 1: capture, P0, processing
    capture_jobs: dict[str, list[str]] = {}
    process_jobs: dict[str, list[str]] = {}
    for arm, cfg in CAPTURE_ARMS.items():
        if cfg.get("smoke_only") and not smoke:
            continue
        if arm not in CAPTURE_PRIORITY:
            raise KeyError(f"capture arm {arm} has no priority; add it to plan.CAPTURE_PRIORITY")
        prio = CAPTURE_PRIORITY[arm]
        key = f"{cfg['subset']}@{cfg['model']}"
        if key not in shard_lists:
            raise KeyError(f"shards.json has no {key} for capture arm {arm}")
        mkey = model_key(cfg["model"])
        engine = plan_engine([mkey], cfg["layout"], cfg)
        spr = s_per_req(mkey, cfg["layout"], cfg["gpu"])
        capture_jobs[arm] = []
        for label, shards, n in _groups(shard_lists[key], smoke):
            if cfg.get("p0"):
                ids = {g: f"p0.{arm}.{label}.{g}" for g in "ABC"}
                for g in "ABC":
                    runs = 3 if g == "A" else 1
                    # A11 (D7): distinct from every other P0 job of this arm, earlier groups included,
                    # so each group has its own A, B and C containers
                    add(_job(ids[g], "capture", "p0", prio, P0_GROUP_FUNCTION[g], arm=arm, shards=shards,
                             n_requests=n, depends_on=["prepare"], engine=engine, params={"group": g},
                             distinct_from=[ids[x] for x in "ABC" if x < g] + list(capture_jobs[arm]),
                             rule=cfg["rule"], est_gpu_s=JOB_OVERHEAD_S + runs * n * spr))
                capture_jobs[arm] += [ids[g] for g in "ABC"]
                continue
            fn = function_for("cap", cfg["gpu"], default_mode(cfg["layout"]))
            cid = f"capture.{arm}.{label}"
            add(_job(cid, "capture", "capture", prio, fn, arm=arm, shards=shards, n_requests=n,
                     depends_on=["prepare"], engine=engine, rule=cfg["rule"],
                     est_gpu_s=JOB_OVERHEAD_S + n * spr * CALLS_PER_REQUEST))
            capture_jobs[arm].append(cid)
            pid = f"process.{arm}.{label}"
            add(_job(pid, "cpu", "process", prio, "cpu", arm=arm, shards=shards, n_requests=n,
                     depends_on=[cid], rule="stage 1.5 processor (tiers, content tier)",
                     est_cpu_s=CPU_JOB_S["process"] + n * PROCESS_S_PER_REQ))
            process_jobs.setdefault(arm, []).append(pid)

    add(_job("inject_stores", "cpu", "inject_stores", P_INJECT_STORES, "cpu", depends_on=["prepare"],
             rule="section 2 unversioned changes, P5 drift stores", est_cpu_s=CPU_JOB_S["inject_stores"]))
    ledger_ids = []
    for tier in LEDGER_TIERS:
        lid = f"ledger.main.{tier}"
        add(_job(lid, "cpu", "ledger", P_LEDGER, "cpu", arm="main", depends_on=list(process_jobs.get("main", [])),
                 params={"tier": tier}, rule="P2 hash chain, P3, P6", est_cpu_s=CPU_JOB_S["ledger"]))
        ledger_ids.append(lid)
    add(_job("inject_split", "cpu", "inject_split", P_SPLIT, "cpu", depends_on=list(process_jobs.get("main", [])),
             rule="P4 partitions", est_cpu_s=CPU_JOB_S["inject_split"]))

    # ---------------------------------------------------------- stage 2: replay
    replay_jobs: dict[str, list[str]] = {}
    covered = set()
    for arm in REPLAY_ORDER:
        cfg = REPLAY_ARMS[arm]
        if arm not in REPLAY_PRIORITY:
            raise KeyError(f"replay arm {arm} has no priority; add it to plan.REPLAY_PRIORITY")
        cap = cfg["capture"]
        if cap not in capture_jobs:
            raise KeyError(f"replay arm {arm} reads capture arm {cap}, which the plan does not capture")
        alias = CAPTURE_ARMS[cap]["model"]
        key = f"{cfg['subset']}@{alias}"
        if key not in shard_lists:
            raise KeyError(f"shards.json has no {key} for replay arm {arm}")
        models = replay_models(arm)
        engine = plan_engine(models, cfg["layout"], cfg)
        if lazy_engine(arm):
            engine["lazy"] = True
        spr = max(s_per_req(m, cfg["layout"], cfg["gpu"]) for m in models)
        window = WINDOW_FACTOR if C.LAYOUTS[cfg["layout"]]["in_flight"] > 1 else 1.0
        deps = ["inject_stores"] + process_jobs.get(cap, [])
        if cfg.get("records") == "p4":
            deps.append("inject_split")
        for src in SHARE_FROM.get(arm, []):
            if src not in replay_jobs:
                raise KeyError(f"replay arm {arm} shares from {src}, which is not planned before it")
            deps += replay_jobs[src]
        fn = function_for("rep", cfg["gpu"], default_mode(cfg["layout"]))
        if default_mode(cfg["layout"]) and SHARE_FROM.get(arm):
            raise ValueError(f"A11 D3: default-mode arm {arm} may not share replays ({SHARE_FROM[arm]})")
        replay_jobs[arm] = []
        for label, shards, n in _groups(shard_lists[key], smoke):
            rid = f"replay.{arm}.{label}"
            add(_job(rid, "replay", "replay", REPLAY_PRIORITY[arm], fn, arm=arm, shards=shards, n_requests=n,
                     depends_on=list(deps), distinct_from=list(capture_jobs[cap]), engine=engine, rule=cfg["rule"],
                     est_gpu_s=JOB_OVERHEAD_S + n * spr * CALLS_PER_REQUEST * window * GEN_FACTOR.get(arm, 1.0)))
            replay_jobs[arm].append(rid)
        covered.add(arm)

    # ---------------------------------------------------------- P3 chains, one per erasure condition
    p3_arms = {a: c for a, c in REPLAY_ARMS.items() if c.get("survivors_of")}
    conds = sorted({c["survivors_of"] for c in p3_arms.values()})
    if "p3" in REPLAY_ARMS and not conds:
        conds = ["tenant", "user"]
    p3_ids = []
    for cond in conds:
        gen = [a for a, c in p3_arms.items() if c["survivors_of"] == cond]
        arms = (["p3"] if "p3" in REPLAY_ARMS else []) + gen
        n = 0
        if gen:
            g = REPLAY_ARMS[gen[0]]
            n = sum(shard_lists[f"{g['subset']}@{CAPTURE_ARMS[g['capture']]['model']}"].values())
        gcfg = REPLAY_ARMS[gen[0]] if gen else REPLAY_ARMS["p3"]
        mkey = model_key(CAPTURE_ARMS[gcfg["capture"]]["model"])
        pid = f"p3.{cond}"
        # The erasure keeps a blob that any surviving record of any arm references, so every
        # arm's records (and the P4 partitions) must exist first, as in run_local.py.
        all_records = [x for ids in process_jobs.values() for x in ids] + ["inject_split"]
        add(_job(pid, "post", "p3", P_P3, function_for("rep", gcfg["gpu"]), arm=",".join(arms), n_requests=n,
                 depends_on=["inject_stores"] + ledger_ids + replay_jobs.get("main", []) + all_records,
                 distinct_from=list(capture_jobs.get(gcfg["capture"], [])),
                 engine={"models": [mkey], "batch_invariant": C.LAYOUTS[gcfg["layout"]]["batch_invariant"]},
                 params={"condition": cond, "arms": arms}, rule="P3 erasure",
                 est_gpu_s=P3_CPU_S + n * s_per_req(mkey, gcfg["layout"], gcfg["gpu"]) * CALLS_PER_REQUEST * WINDOW_FACTOR))
        p3_ids.append(pid)
        covered.update(arms)
    missing = sorted(set(REPLAY_ARMS) - covered)
    if missing:
        raise KeyError(f"replay arms with no rule in the plan: {missing}")

    add(_job("p6", "post", "p6", P_P6, "cpu", depends_on=list(ledger_ids), rule="P6 tamper evidence",
             est_cpu_s=CPU_JOB_S["p6"]))
    others = [j["id"] for j in jobs]
    rows = sum(j["n_requests"] * len(REPLAY_ARMS[j["arm"]]["tiers"]) for j in jobs if j["kind"] == "replay")
    add(_job("score", "score", "score", P_SCORE, "aux_l4", depends_on=others, soft_deps=True,
             rule="scores, P0 tables, byte tables, summary", est_gpu_s=max(SCORE_MIN_S, rows * SCORE_S_PER_ROW)))
    return Plan(jobs, smoke, smoke_k if smoke else None, seed, estimated)


# ------------------------------------------------------------------ estimate
def engine_label(engine: dict | None) -> str:
    if not engine:
        return "-"
    return ("+".join(engine["models"]) + (" BI" if engine["batch_invariant"] else " default")
            + (" nopc" if (engine.get("flags") or {}).get("prefix_caching") is False else "")
            + (" lazy" if engine.get("lazy") else ""))


def estimate(plan: Plan) -> dict:
    """GPU-seconds and dollars. Generation from the probe timings, plus one container boot and
    one engine start per container a (function, engine) group can occupy."""
    gpu_s: dict[str, float] = {}
    gen_s = 0.0
    groups: dict[tuple, int] = {}
    cpu_s = 0.0
    for j in plan.jobs:
        if j["gpu"]:
            gpu_s[j["gpu"]] = gpu_s.get(j["gpu"], 0.0) + j["est_gpu_s"]
            gen_s += j["est_gpu_s"]
            k = (j["function"], engine_label(j["engine"]))
            groups[k] = groups.get(k, 0) + 1
        cpu_s += j["est_cpu_s"]
    start_s: dict[str, float] = {}
    for (fn, label), n in groups.items():
        # a single-use function (A11 D3, D7) starts a container, and an engine, for every job
        containers = n if FUNCTIONS[fn].get("single_use") else min(n, FUNCTIONS[fn]["max_containers"])
        models = [] if label == "-" or label.endswith(" lazy") else label.split(" ")[0].split("+")
        g = FUNCTIONS[fn]["gpu"]
        per = CONTAINER_BOOT_S + sum(ENGINE_START_S.get((m, g), 200) for m in models)
        start_s[g] = start_s.get(g, 0.0) + containers * per
    total_gpu = {g: gpu_s.get(g, 0.0) + start_s.get(g, 0.0) for g in set(gpu_s) | set(start_s)}
    dollars_gpu = {g: s / 3600 * PRICES[g] for g, s in total_gpu.items()}
    dollars = sum(dollars_gpu.values()) + cpu_s / 3600 * CPU_PRICE_PER_HOUR
    all_gpu = sum(total_gpu.values())
    serial = PREPARE_S + plan.job("score")["est_gpu_s"]
    work_bound = (serial + (all_gpu - serial) / GPU_LIMIT) / 60
    crit = critical_path_s(plan) / 60
    return {"gpu_seconds_by_class": {g: round(s) for g, s in sorted(total_gpu.items())},
            "generation_gpu_seconds": round(gen_s), "startup_gpu_seconds": round(sum(start_s.values())),
            "cpu_seconds": round(cpu_s), "dollars_by_class": {g: round(d, 2) for g, d in sorted(dollars_gpu.items())},
            "dollars": round(dollars, 2),
            "wall_minutes_work_bound": round(work_bound, 1), "critical_path_minutes": round(crit, 1),
            "wall_minutes_lower_bound": round(max(work_bound, crit), 1),
            "jobs": len(plan.jobs), "gpu_jobs": sum(1 for j in plan.jobs if j["gpu"])}


def critical_path_s(plan: Plan) -> float:
    """Longest dependency chain of estimated job durations (generation or CPU seconds; container
    and engine start are left out, so this stays a lower bound). Splitting a one-at-a-time arm into
    shards shortens it; the work bound (all GPU-seconds over GPU_LIMIT) does not see that."""
    done: dict[str, float] = {}

    def finish(jid: str) -> float:
        if jid not in done:
            j = plan.by_id[jid]
            done[jid] = max((finish(d) for d in j["depends_on"]), default=0.0) + (j["est_gpu_s"] or j["est_cpu_s"])
        return done[jid]
    return max((finish(j["id"]) for j in plan.jobs), default=0.0)


def format_plan(plan: Plan) -> str:
    lines = [f"PLAN {'smoke (k = ' + str(plan.smoke_k) + ')' if plan.smoke else 'main'}"
             f"{'  [shard lists synthetic until the workload exists]' if plan.estimated else ''}",
             f"{'job':<34} {'pri':>3} {'function':<11} {'gpu':<5} {'engine':<32} {'n':>5} {'est s':>7} {'deps':>4}"]
    for j in sorted(plan.jobs, key=lambda j: (j["priority"], j["stage"] != "capture", j["id"])):
        est = j["est_gpu_s"] or j["est_cpu_s"]
        lines.append(f"{j['id']:<34} {j['priority']:>3} {j['function']:<11} {j['gpu'] or 'cpu':<5} "
                     f"{engine_label(j['engine']):<32} {j['n_requests']:>5} {est:>7.0f} {len(j['depends_on']):>4}")
    e = estimate(plan)
    lines += ["", "ESTIMATE (generation from the probe timings; start-up and per-job figures measured in the dress rehearsal; plan.py labels each figure MEASURED or ASSUMPTION)",
              f"  jobs {e['jobs']} ({e['gpu_jobs']} on GPU), at most {GPU_LIMIT} GPU jobs in flight",
              f"  GPU seconds by class: {e['gpu_seconds_by_class']}  (generation {e['generation_gpu_seconds']}, "
              f"container and engine start {e['startup_gpu_seconds']})",
              f"  CPU seconds: {e['cpu_seconds']}",
              f"  dollars by class: {e['dollars_by_class']}   total about ${e['dollars']:.2f}",
              f"  wall time lower bound: {e['wall_minutes_lower_bound']} min (work over {GPU_LIMIT} GPUs "
              f"{e['wall_minutes_work_bound']} min; critical path {e['critical_path_minutes']} min)"]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args(argv)
    print(format_plan(build_plan(smoke=a.smoke)))


if __name__ == "__main__":
    main()
