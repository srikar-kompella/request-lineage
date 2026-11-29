"""A1(b) POST HOC, not pre-registered. Engine records and full engine logs of every container, compared.
1. One feature row per engine (76): values parsed from sidecars/engine.<task>.<k>.json and .log.
2. For the default-mode same-order pairs: which features differ within exact pairs and within inexact pairs.
3. Line-by-line diff of the startup part of the logs after normalising timestamps, pids, ports, temp names and durations."""
from a_common import *
from collections import defaultdict, Counter
import csv
P = Tee("a11_engine_features.txt")
ER = engine_records()

RX = {
    "ram_gib": r"Available RAM: ([\d.]+) GiB",
    "ckpt_gib": r"Checkpoint size: ([\d.]+) GiB",
    "fs": r"Filesystem type for checkpoints: (\S+)\.",
    "attn": r"Using (\S+) attention backend",
    "attn_candidates": r"out of potential backends: (\[.*?\])",
    "flashattn_ver": r"Using FlashAttention version (\d+)",
    "runner": r"Using (V\d) Model Runner",
    "kv_layout": r"Using (\S+) KV cache layout",
    "artifact_entries": r"collected artifacts: (\d+) entries",
    "artifact_n": r"collected artifacts: \d+ entries, (\d+) artifacts",
    "artifact_bytes": r"collected artifacts: \d+ entries, \d+ artifacts, (\d+) bytes",
    "compile_cache_dir": r"torch_compile_cache/(\w+)/rank",
    "aot_hash": r"torch_aot_compile/(\w+)/rank",
    "dynamo_s": r"Dynamo bytecode transform time: ([\d.]+) s",
    "graph_compile_s": r"Compiling a graph for compile range \(1, 8192\) takes ([\d.]+) s",
    "compile_total_s": r"torch.compile (?:and initial profiling/warmup run together )?took ([\d.]+) s",
    "kv_mem_gib": r"Available KV cache memory: ([\d.]+) GiB",
    "kv_tokens": r"GPU KV cache size: ([\d,]+) tokens",
    "free_gib": r"Free memory on device \(([\d.]+)/",
    "total_gib": r"Free memory on device \([\d.]+/([\d.]+) GiB",
    "consumed_gib": r"Actual usage is ([\d.]+) GiB for consumed",
    "peak_act_gib": r"([\d.]+) GiB for peak activation",
    "cudagraph_gib": r"and ([\d.]+) GiB for CUDAGraph memory",
    "equiv_util": r"is equivalent to --gpu-memory-utilization=([\d.]+)",
    "model_mem_gib": r"Model loading took ([\d.]+) GiB",
    "weights_s": r"Loading weights took ([\d.]+) seconds",
    "init_s": r"init engine \(profile, create kv cache, warmup model\) took ([\d.]+) s",
    "max_batched_tokens": r"max_num_batched_tokens=(\d+)",
    "dtype": r"dtype=(torch\.\w+)",
    "enforce_eager": r"enforce_eager=(\w+)",
    "prefix_caching": r"enable_prefix_caching=(\w+)",
    "chunked_prefill": r"enable_chunked_prefill=(\w+)",
    "seed_cfg": r" seed=(\d+)",
    "cudagraph_mode": r"'cudagraph_mode': <CUDAGraphMode\.(\w+)",
    "combo_kernels": r"'combo_kernels': (\w+)",
    "benchmark_combo_kernel": r"'benchmark_combo_kernel': (\w+)",
    "chat_template_fmt": r"chat template content format to be '(\w+)'",
    "gen_config_override": r"overridden by the model's `generation_config.json`: `(\{.*?\})`",
    "jit_warmup_s": r"JIT kernel warmup finished in ([\d.]+)s",
    "blas_warning": r"(preferred_blas_library)",
    "first_ts": r"INFO (\d\d-\d\d \d\d:\d\d:\d\d) \[startup",
}
NUM_TOL = {"dynamo_s", "graph_compile_s", "compile_total_s", "weights_s", "init_s", "start_seconds", "first_ts", "jit_warmup_s"}

rows = {}
for (task, k), rec in sorted(ER.items()):
    lines = engine_log(task, k)
    txt = "\n".join(lines)
    r = {"task": task, "k": k, "job": rec.get("job"), "model": rec["model"].split("/")[-1],
         "bi": rec["batch_invariant_actual"], "gpu": rec["gpu"]["name"], "gpu_mem": rec["gpu"].get("memory"),
         "driver": rec["gpu"]["driver"], "vllm": rec["vllm_version"], "revision": rec["revision"][:8],
         "argv": " ".join(rec["argv"]), "env": canon(rec.get("vllm_env_from_proc")), "engines_before": rec["container_engines_before"],
         "cache_before_files": rec["vllm_cache_before"]["files"], "cache_before_bytes": rec["vllm_cache_before"]["bytes"],
         "start_seconds": rec["start_seconds"], "ran_as_specified": rec["ran_as_specified"]}
    for name, rx in RX.items():
        m = re.search(rx, txt)
        r[name] = m.group(1) if m else ""
    r["n_post_chat"] = sum("POST /v1/chat/completions" in l for l in lines)
    r["n_jit_warn"] = sum(("jit_monitor" in l and "WARNING" in l) for l in lines)
    r["n_warning_lines"] = sum(" WARNING " in l for l in lines)
    hit = re.findall(r"Prefix cache hit rate: ([\d.]+)%", txt)
    r["prefix_hit_last"] = hit[-1] if hit else ""
    r["cudagraph_captures"] = len(re.findall(r"Graph capturing finished", txt))
    r["cudagraph_gib_list"] = "/".join(re.findall(r"Graph capturing finished in \d+ secs, took ([\d.]+) GiB", txt))
    rows[(task, k)] = r
cols = list(next(iter(rows.values())).keys())
with open(os.path.join(OUT, "a11_engine_features.csv"), "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=cols)
    w.writeheader()
    w.writerows(rows.values())
P(f"engines: {len(rows)}; feature table: out/a11_engine_features.csv")

P("\n== features with a single value across all 76 engines ==")
for c in cols:
    vals = Counter(str(r[c]) for r in rows.values())
    if len(vals) == 1:
        P(f"  {c} = {next(iter(vals))[:160]}")
P("\n== features that vary, by (model, batch-invariant) ==")
for c in cols:
    if c in ("task", "k", "job", "first_ts"):
        continue
    vals = Counter(str(r[c]) for r in rows.values())
    if len(vals) > 1:
        by = defaultdict(Counter)
        for r in rows.values():
            by[(r["model"], "BI" if r["bi"] else "default", r["gpu"].replace("NVIDIA ", ""))][str(r[c])[:70]] += 1
        P(f"  {c}:")
        for g in sorted(by):
            s = sorted(by[g].items())
            P(f"      {g}: " + ("; ".join(f"{v} x{n}" for v, n in s) if len(s) <= 8 else f"{len(s)} distinct, range {s[0][0]} .. {s[-1][0]}"))

# ---- pair analysis
PAIRS = []
for arm in ("seqref", "seqref_real", "seqref_real_nopc"):
    cap, rep = capture(arm), replay(arm, "t1")
    by = defaultdict(lambda: [0, 0, None, None])
    for rid, r in rep.items():
        c = cap[rid]
        k = by[c[0]["_shard"]]
        k[0] += eq(r[-1]["output_text"], c[-1]["output_text"])
        k[1] += 1
        k[2], k[3] = c[0]["task_id"], r[0]["task_id"]
    for sh in sorted(by):
        PAIRS.append((arm, sh, by[sh][2], by[sh][3], by[sh][0], by[sh][1]))
SHOW = ["ram_gib", "artifact_bytes", "aot_hash", "compile_cache_dir", "kv_mem_gib", "kv_tokens", "free_gib", "consumed_gib",
        "peak_act_gib", "cudagraph_gib_list", "equiv_util", "model_mem_gib", "start_seconds", "compile_total_s", "weights_s",
        "first_ts", "n_post_chat", "prefix_hit_last", "n_jit_warn", "n_warning_lines"]
P("\n== default-mode same-order pairs: capture value | replay value ==")
for arm, sh, ct, rt, k, n in PAIRS:
    a, b = rows[(ct, 0)], rows[(rt, 0)]
    P(f"\n{arm} {sh}: {k}/{n} {'EXACT' if k == n else 'INEXACT'}  capture {short(ct)}  replay {short(rt)}")
    for c in SHOW:
        P(f"     {c:20s} {str(a[c]):>24s} | {str(b[c]):<24s} {'same' if a[c] == b[c] else 'DIFF'}")

P("\n== alignment of each varying feature with the exact / inexact split ==")
P("A feature that differs within an exact pair cannot be the cause on its own. A candidate is equal within every exact pair")
P("and different within every inexact pair. Counts: pairs where capture and replay values are equal.")


def cls_ram(v):
    v = float(v)
    return "1015-1018" if v > 1000 else "839-844" if v > 800 else "406" if v > 400 else "333"


def cls_art(v):
    return str(round(int(v) / 1000)) if v else ""


def comp(v):
    """7B artifact sizes decompose as base 3,889,40x plus A (+31,160) and/or B (+55,476); see a12."""
    if not v:
        return (None, None)
    d = int(v) - 3889402
    return (d in range(31150, 31170) or d in range(86630, 86640), d in range(55470, 55480) or d in range(86630, 86640))


def cpu_class(r):
    return "fast" if float(r["dynamo_s"]) < 4.0 else "slow"


derived = {"ram_class": lambda r: cls_ram(r["ram_gib"]), "artifact_class(kB)": lambda r: cls_art(r["artifact_bytes"]),
           "artifact_has_A(7B)": lambda r: comp(r["artifact_bytes"])[0], "artifact_has_B(7B)": lambda r: comp(r["artifact_bytes"])[1],
           "cpu_speed_class(dynamo<4s)": cpu_class,
           "start_hour": lambda r: r["first_ts"][6:8]}
for scope, sel in (("7B pairs (seqref_real, seqref_real_nopc; 4 exact, 4 inexact)", lambda a: a != "seqref"),
                   ("1.5B pairs (seqref; 4 exact)", lambda a: a == "seqref")):
    P(f"\n  -- {scope}")
    feats = [c for c in cols if c not in ("task", "k", "job")] + list(derived)
    for c in feats:
        get = derived.get(c, lambda r, c=c: r[c])
        ex = [(get(rows[(ct, 0)]), get(rows[(rt, 0)])) for arm, sh, ct, rt, k, n in PAIRS if sel(arm) and k == n]
        ix = [(get(rows[(ct, 0)]), get(rows[(rt, 0)])) for arm, sh, ct, rt, k, n in PAIRS if sel(arm) and k != n]
        if all(x == y for x, y in ex + ix):
            continue
        e_same, i_same = sum(x == y for x, y in ex), sum(x == y for x, y in ix)
        verdict = ("CANDIDATE (perfect split)" if e_same == len(ex) and i_same == 0 and ix else
                   "ruled out as sole cause (differs within an exact pair)" if e_same < len(ex) else
                   "not sufficient (equal within some inexact pair)")
        P(f"     {c:22s} equal in exact pairs {e_same}/{len(ex)}; equal in inexact pairs {i_same}/{len(ix)}: {verdict}")

# ---- normalised line diff of the startup section
def normalise(line):
    s = line
    s = re.sub(r"\(\w+ pid=\d+\)", "(PROC)", s)
    s = re.sub(r"\d\d-\d\d \d\d:\d\d:\d\d", "TS", s)
    s = re.sub(r"^\[?W\d{4} [\d:.]+ \d+", "W TS", s)
    s = re.sub(r"\[W\d{4} [\d:.]+ ", "[W TS ", s)
    s = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:PORT", s)
    s = re.sub(r"vllm_dist_\w+", "vllm_dist_X", s)
    s = re.sub(r"process \[\d+\]", "process [PID]", s)
    s = re.sub(r"'port': \d+", "'port': PORT", s)
    s = re.sub(r"http://0\.0\.0\.0:\d+", "http://0.0.0.0:PORT", s)
    return s.rstrip()


def startup(task, k=0):
    out = []
    for l in engine_log(task, k):
        if "Application startup complete" in l:
            break
        if "it/s]" in l or "s/it]" in l or "Capturing CUDA graphs" in l or not l.strip():
            continue      # progress bars
        out.append(normalise(l))
    return out


def mask_numbers(s):
    return re.sub(r"\d+(?:[.,]\d+)*", "N", s)


for title, sel in (("7B default-mode one-in-flight containers (16 seqref_real* + 4 r_conc_real replays)",
                    lambda j: j.split(".")[1] in ("seqref_real", "seqref_real_nopc") or j.startswith("replay.r_conc_real")),
                   ("1.5B default-mode one-in-flight containers (8 seqref + 2 r_conc replays)",
                    lambda j: j.split(".")[1] == "seqref" or j.startswith("replay.r_conc."))):
    tasks = [(t, k) for (t, k), r in rows.items() if r["job"] and sel(r["job"])]
    P(f"\n== startup log diff: {title}: {len(tasks)} engines ==")
    S = {tk: startup(*tk) for tk in tasks}
    P("  startup lines per engine (after dropping progress bars):", sorted(Counter(len(v) for v in S.values()).items()))
    # exact normalised lines
    allv = Counter()
    for v in S.values():
        for l in set(v):
            allv[l] += 1
    common = sum(1 for l, n in allv.items() if n == len(tasks))
    P(f"  distinct normalised lines: {len(allv)}; identical in every engine: {common}")
    # after masking numbers: template-level differences
    T = {tk: [mask_numbers(l) for l in v] for tk, v in S.items()}
    tv = Counter()
    for v in T.values():
        for l in set(v):
            tv[l] += 1
    odd = {l: n for l, n in tv.items() if n != len(tasks)}
    P(f"  line templates (numbers masked): {len(tv)}; templates not present in every engine: {len(odd)}")
    for l, n in sorted(odd.items(), key=lambda kv: -kv[1]):
        who = sorted(rows[tk]["job"] for tk in tasks if l in T[tk])
        P(f"     in {n}/{len(tasks)}: {l[:230]}")
        P(f"        engines: {who}")
    P("  line order: templates sequence identical across engines:", len({tuple(v) for v in T.values()}) == 1,
      f"({len({tuple(v) for v in T.values()})} distinct sequences)")
    # lines that differ only in numbers: list the varying numeric lines
    P("  templates whose numbers vary across engines (first 60 chars) and the number of distinct renderings:")
    rend = defaultdict(set)
    for tk, v in S.items():
        for l in v:
            rend[mask_numbers(l)].add(l)
    for t, s in sorted(rend.items(), key=lambda kv: -len(kv[1])):
        if len(s) > 1:
            P(f"     {len(s):3d} renderings: {t[:150]}")
json.dump({f"{t}.{k}": r for (t, k), r in rows.items()}, open(os.path.join(OUT, "a11_engine_features.json"), "w"), indent=1)
