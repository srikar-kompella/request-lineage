"""A2 POST HOC, not pre-registered. Hardware arm: capture on H100, replay on L4, batch-invariant mode on both sides.
Call-level comparison on identical prompts (tool_live second calls whose live tool result changed are excluded, since
their prompt differs). Also the log and engine-record differences between the L4 engines and the H100 batch-invariant engines."""
from a_common import *
import csv
P = Tee("a20_hardware.txt")
W = workload()
for cap_arm, rep_arm, name in (("main", "f_hardware", "small model (1.5B)"), ("main_real", "f_hardware_real", "7B model")):
    rows = calls(cap_arm, rep_arm, W)
    describe(P, W, f"{name}: {cap_arm} capture (H100) vs {rep_arm} replay (L4), identical prompts", rows)
    mm = [x for x in rows if not x["same"]]
    P("  near-tie flips (common prefix >= 20 chars) by stratum, of mismatches: " + "; ".join(
        f"{s} {sum(x['lcp'] >= 20 for x in mm if x['stratum'] == s)}/{sum(1 for x in mm if x['stratum'] == s)}"
        for s in ("plain", "retrieval", "tool_derivable", "tool_live", "guardrail")))
    P("  median first-divergence position (chars) by stratum: " + "; ".join(
        f"{s} {pct([x['lcp'] for x in mm if x['stratum'] == s], .5)}" for s in ("plain", "retrieval", "tool_derivable", "tool_live", "guardrail")))
    P("  containers: capture " + ", ".join(sorted({short(x['cap_task']) for x in rows})) + "; replay " + ", ".join(sorted({short(x['rep_task']) for x in rows})))
    by = defaultdict(lambda: [0, 0])
    for x in rows:
        by[x["cap_task"]][0] += x["same"]
        by[x["cap_task"]][1] += 1
    P("  by capture container (exact/n calls): " + "; ".join(f"{short(t)} {k}/{n}" for t, (k, n) in sorted(by.items())))

P("\n== engine records and logs: L4 engines vs H100 batch-invariant engines of the same model ==")
F = list(csv.DictReader(open(os.path.join(OUT, "a11_engine_features.csv"))))
skip = {"task", "k", "job", "first_ts", "start_seconds", "dynamo_s", "graph_compile_s", "compile_total_s", "weights_s", "init_s",
        "n_post_chat", "prefix_hit_last", "ram_gib", "engines_before", "cache_before_files", "cache_before_bytes", "n_warning_lines"}
for model in ("Qwen2.5-1.5B-Instruct", "Qwen2.5-7B-Instruct"):
    l4 = [r for r in F if r["model"] == model and "L4" in r["gpu"]]
    h = [r for r in F if r["model"] == model and "H100" in r["gpu"] and r["bi"] == "True"]
    P(f"  {model}: L4 engines {len(l4)} ({l4[0]['job']}, task {short(l4[0]['task'])}, engine k={l4[0]['k']}); H100 batch-invariant engines {len(h)}")
    for c in F[0].keys():
        if c in skip:
            continue
        hv = sorted({r[c] for r in h})
        lv = sorted({r[c] for r in l4})
        if hv != lv:
            P(f"     {c}: H100 {hv if len(hv) < 4 else hv[:3] + ['...']} | L4 {lv}")
# template-level log diff
def templ(task, k):
    out = set()
    for l in engine_log(task, k):
        if "Application startup complete" in l:
            break
        if "it/s]" in l or "s/it]" in l or "Capturing CUDA graphs" in l or not l.strip():
            continue
        s = re.sub(r"\(\w+ pid=\d+\)", "(PROC)", l)
        s = re.sub(r"vllm_dist_\w+", "vllm_dist_X", s)
        s = re.sub(r"\d+(?:[.,:]\d+)*", "N", s)
        out.add(s.strip())
    return out
for model in ("Qwen2.5-1.5B-Instruct", "Qwen2.5-7B-Instruct"):
    l4 = [r for r in F if r["model"] == model and "L4" in r["gpu"]][0]
    hs = [r for r in F if r["model"] == model and "H100" in r["gpu"] and r["bi"] == "True"]
    tl = templ(l4["task"], int(l4["k"]))
    th_all = [templ(r["task"], int(r["k"])) for r in hs]
    union = set().union(*th_all)
    inter = set.intersection(*th_all)
    P(f"  {model}: startup log line templates (numbers masked): only in the L4 engine {len(tl - union)}; in every H100 engine but not L4 {len(inter - tl)}")
    for l in sorted(tl - union):
        P("     L4 only:   " + l[:260])
    for l in sorted(inter - tl):
        P("     H100 only: " + l[:260])
