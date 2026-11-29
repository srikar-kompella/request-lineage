"""C4 POST HOC, not pre-registered. Processor cost against the serving path, from timings the run already holds.
(a) Go processing time per record and tier: processing_ns of records/<arm>/_<shard>.go_sizes.jsonl (cmd/lineage-file/main.go
    lines 156 to 170: projection, blob encryption and store writes, canonical serialisation; input parsing and output write excluded).
    Python reference: t_end - t_start of records/<arm>/_<shard>.timing.jsonl (processor/reference.py lines 329 to 331: project(), with blob puts).
(b) Serving latency from the capture rows (raw/<arm>/*.outputs.jsonl): per model call t_end - t_start measured at the gateway
    around the engine call (gateway/gateway.py lines 39 to 42), and per request the sum over its calls.
(c) Ratios and implied single-core throughput against the request rates the run sustained.
Everything is OFFLINE processing of captured spans set beside ONLINE serving latency. Nothing here was measured on a live path.
"""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from c_common import *
P = Tee("c40_processor_cost.txt")
TIERS = ["t0", "t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1", "t2"]
ARMS = sorted(os.path.basename(os.path.dirname(f)) for f in glob.glob(f"{RUN}/records/*/_000.go_sizes.jsonl"))
MODEL = {"main": "1.5B", "r_conc": "1.5B", "r_seed": "1.5B", "seqref": "1.5B",
         "main_real": "7B", "r_conc_real": "7B", "seqref_real": "7B", "seqref_real_nopc": "7B"}
MODE = {"main": "batch-invariant, 16 in flight", "main_real": "batch-invariant, 16 in flight",
        "r_conc": "default, 16 in flight", "r_conc_real": "default, 16 in flight",
        "seqref": "default, 1 in flight", "seqref_real": "default, 1 in flight", "seqref_real_nopc": "default, 1 in flight, prefix cache off",
        "r_seed": "batch-invariant, 1 in flight, temperature 0.7"}

go = defaultdict(lambda: defaultdict(dict))     # arm -> tier -> rid -> microseconds
py = defaultdict(lambda: defaultdict(dict))
order = defaultdict(list)                       # arm -> [(shard, position, rid)] in file order for t0
for arm in ARMS:
    for f in sorted(glob.glob(f"{RUN}/records/{arm}/_*.go_sizes.jsonl")):
        sh = os.path.basename(f)[1:4]
        i = 0
        for r in jl(f):
            go[arm][r["tier"]][r["request_id"]] = r["processing_ns"] / 1000.0
            if r["tier"] == "t0":
                order[arm].append((sh, i, r["request_id"]))
                i += 1
    for f in sorted(glob.glob(f"{RUN}/records/{arm}/_*.timing.jsonl")):
        for r in jl(f):
            py[arm][r["tier"]][r["request_id"]] = (r["t_end"] - r["t_start"]) * 1e6


def show(title, getter, arms):
    P(f"\n{title}")
    P("  tier      |      n |    mean |     p50 |     p95 |     p99 |       max   (microseconds per record)")
    out = {}
    for t in TIERS:
        v = [x for a in arms for x in getter[a][t].values()]
        d = dist5(v)
        out[t] = d
        P(f"  {t:9s} | {d['n']:6d} | {d['mean']:7.1f} | {d['p50']:7.1f} | {d['p95']:7.1f} | {d['p99']:7.1f} | {d['max']:9.1f}")
    allt = [sum(getter[a][t][rid] for t in TIERS) for a in arms for rid in getter[a]["t0"]]
    d = dist5(allt)
    out["all nine"] = d
    P(f"  all nine  | {d['n']:6d} | {d['mean']:7.1f} | {d['p50']:7.1f} | {d['p95']:7.1f} | {d['p99']:7.1f} | {d['max']:9.1f}")
    return out


P("== (a) processing time per record ==")
GO_MAIN = show("Go processor, main arm (1.5B, n = 4,000 requests)", go, ["main"])
PY_MAIN = show("Python reference, main arm", py, ["main"])
GO_REAL = show("Go processor, main_real arm (7B, n = 1,000)", go, ["main_real"])
GO_ALL = show(f"Go processor, all {len(ARMS)} capture arms pooled ({', '.join(ARMS)})", go, ARMS)
PY_ALL = show("Python reference, all arms pooled", py, ARMS)
# where the maxima sit: first record of a shard file?
first = {(a, rid) for a in ARMS for sh, i, rid in order[a] if i == 0}
P("\n  Go T0, first record of each shard file (process start, cold caches) against the rest, all arms:")
v1 = [go[a]["t0"][rid] for a, rid in first]
v2 = [go[a]["t0"][rid] for a in ARMS for rid in go[a]["t0"] if (a, rid) not in first]
P(f"     first records n {len(v1)}: mean {sum(v1)/len(v1):.1f}, max {max(v1):.1f};  other records n {len(v2)}: mean {sum(v2)/len(v2):.1f}, p99 {dist5(v2)['p99']:.1f}, max {max(v2):.1f}")
big = sorted(((go[a]["t1"][rid], a, rid) for a in ARMS for rid in go[a]["t1"]), reverse=True)[:5]
P("     five slowest Go T1 records (microseconds, arm, request): " + "; ".join(f"{x:.0f} {a} {rid}" for x, a, rid in big))
n_rec = sum(len(go[a][t]) for a in ARMS for t in TIERS)
P(f"  records timed in Go: {n_rec}; total Go processing time over all of them: {sum(x for a in ARMS for t in TIERS for x in go[a][t].values())/1e6:.2f} s")

P("\n== (b) serving latency from capture timestamps ==")
LAT = {}
P("  arm | model | serving mode | requests | per-request latency mean / p5 / p50 / p95 / min (s) | per-call latency mean / p50 / p95 (s) | calls")
for arm in ARMS:
    cap = capture(arm)
    req = [sum(c["t_end"] - c["t_start"] for c in cc) for cc in cap.values()]
    call = [c["t_end"] - c["t_start"] for cc in cap.values() for c in cc]
    d, dc = dist5(req), dist5(call)
    LAT[arm] = (d, dc)
    P(f"  {arm} | {MODEL[arm]} | {MODE[arm]} | {d['n']} | {d['mean']:.3f} / {d['p5']:.3f} / {d['p50']:.3f} / {d['p95']:.3f} / {d['min']:.3f} | "
      f"{dc['mean']:.3f} / {dc['p50']:.3f} / {dc['p95']:.3f} | {dc['n']}")

P("\n== (c) ratio of Go processing time to serving latency ==")
P("  processing time of the same arm's records; latency of the same arm's requests")
P("  arm | tier | mean processing / mean latency | paired per-request ratio: median, p99, max | worst case: processing p99 / latency p5")
for arm in ARMS:
    cap = capture(arm)
    lat = {rid: sum(c["t_end"] - c["t_start"] for c in cc) for rid, cc in cap.items()}
    for tier in ("t0", "t0u+t", "t1", "all nine"):
        g = {rid: (sum(go[arm][t][rid] for t in TIERS) if tier == "all nine" else go[arm][tier][rid]) for rid in go[arm]["t0"]}
        gd = dist5(list(g.values()))
        ld = LAT[arm][0]
        ratios = sorted(g[rid] / 1e6 / lat[rid] for rid in g)
        rd = dist5(ratios)
        P(f"  {arm} | {tier} | {gd['mean']/1e6/ld['mean']*100:.4f}% | {rd['p50']*100:.4f}%, {rd['p99']*100:.3f}%, {rd['max']*100:.2f}% | "
          f"{gd['p99']:.1f} us / {ld['p5']*1000:.1f} ms = {gd['p99']/1e6/ld['p5']*100:.3f}%")

P("\n== (c) implied single-core throughput against the request rates the run sustained ==")
# sustained rates: per capture container (shard job busy interval) and run-wide in sliding windows
rates = []
ends = []
for arm in sorted(glob.glob(f"{RUN}/raw/*")):
    a = os.path.basename(arm)
    if a.startswith("p0"):
        continue
    for f in sorted(glob.glob(f"{arm}/*.outputs.jsonl")):
        rows = list(jl(f))
        n = len({r["request_id"] for r in rows})
        t0, t1 = min(r["t_start"] for r in rows), max(r["t_end"] for r in rows)
        rates.append((n / (t1 - t0), a, os.path.basename(f)[:3], n, t1 - t0))
        last = defaultdict(float)
        for r in rows:
            last[r["request_id"]] = max(last[r["request_id"]], r["t_end"])
        ends += list(last.values())
rates.sort(reverse=True)
P("  highest per-container request rates (requests of a shard / its busy interval): " + "; ".join(f"{a} {sh}: {r:.1f}/s ({n} in {s:.1f} s)" for r, a, sh, n, s in rates[:4]))
ends.sort()


def peak(win):
    best, j = 0, 0
    for i in range(len(ends)):
        while ends[i] - ends[j] > win:
            j += 1
        best = max(best, i - j + 1)
    return best


for w in (1, 10, 60):
    P(f"  run-wide peak, requests completed in any {w}-second window over all capture arms and containers: {peak(w)} = {peak(w)/w:.1f}/s")
top = rates[0][0]
p10 = peak(10) / 10
P(f"  rate used below: highest per-container rate {top:.1f} requests/s; run-wide 10-second peak {p10:.1f} requests/s")
P("  tier | Go mean us (all arms) | implied records/s on one core, back to back | multiple of the highest per-container rate | multiple of the run-wide 10 s peak | core share at the per-container rate")
for tier in ("t0", "t0u", "t0u+t", "t1", "t2", "all nine"):
    m = GO_ALL[tier]["mean"]
    thr = 1e6 / m
    P(f"  {tier} | {m:.1f} | {thr:,.0f} | {thr/top:,.0f}x | {thr/p10:,.0f}x | {top*m/1e6*100:.3f}%")
P("  same with the p99 in place of the mean (every record as slow as the 99th percentile):")
for tier in ("t0", "t0u+t", "t1", "all nine"):
    m = GO_ALL[tier]["p99"]
    P(f"  {tier} | p99 {m:.1f} us | {1e6/m:,.0f} records/s | {1e6/m/top:,.0f}x the highest per-container rate")

P("\n== hash-chain append cost (scores/analysis/p2_chain.csv, as the run wrote it) ==")
for r in csv.DictReader(open(f"{RUN}/scores/analysis/p2_chain.csv")):
    P("  " + "; ".join(f"{k}={v}" for k, v in r.items()))
json.dump({"go_main": GO_MAIN, "py_main": PY_MAIN, "go_all": GO_ALL, "py_all": PY_ALL, "go_real": GO_REAL}, open(os.path.join(OUT, "c40_processor_cost.json"), "w"), indent=1)
