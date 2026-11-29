"""C0 POST HOC. Verification of the reading of the data: known figures reproduced with this series' own loaders
before anything new is computed. Exits non-zero if any check fails."""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from c_common import *
import itertools
P = Tee("c00_verify.txt")
OK = []


def check(name, got, want):
    ok = got == want
    OK.append(ok)
    P(f"  [{'ok' if ok else 'FAIL'}] {name}: got {got}, known {want}")


def sc(arm, tier):
    return [r for r in scores(arm) if r["tier"] == tier]


def k(rows, col="or_exact"):
    return sum(int(r[col]) for r in rows)


P("== figures of ANALYSIS_REPORT.txt, EXTRA_ANALYSES_A.md, EXTRA_ANALYSES_B.md and the draft paper ==")
check("1. main T0u OR-exact (report 0.934, 3735/4000)", (k(sc("main", "t0u")), len(sc("main", "t0u"))), (3735, 4000))
check("2. seqref_real T1 OR-exact (report 0.781)", k(sc("seqref_real", "t1")), 781)
check("3. seqref_real_nopc T1 OR-exact (report 0.785)", k(sc("seqref_real_nopc", "t1")), 785)
check("4. r_conc T1 (554) and r_conc_real T1 (569)", (k(sc("r_conc", "t1")), k(sc("r_conc_real", "t1"))), (554, 569))
h = sc("f_hardware", "t0u"); hr = sc("f_hardware_real", "t0u")
check("5. f_hardware T0u OR-exact 454, PR 927; prompt-rebuilt subset 453/927", (k(h), k(h, "pr"), sum(int(r["or_exact"]) for r in h if r["pr"] == "1")), (454, 927, 453))
check("6. f_hardware_real T0u 495/1000; prompt-rebuilt subset 495/933", (k(hr), sum(int(r["or_exact"]) for r in hr if r["pr"] == "1"), k(hr, "pr")), (495, 495, 933))
check("7. f_model T0u OR-exact 22, PR 909", (k(sc("f_model", "t0u")), k(sc("f_model", "t0u"), "pr")), (22, 909))
oc = [list(csv.DictReader(open(f"{RUN}/scores/order_control_{a}.csv"))) for a in ("r_conc", "r_conc_real")]
check("8. order control 696/1000 (1.5B) and 581/1000 (7B)", tuple(sum(int(r["output_equal"]) for r in x) for x in oc), (696, 581))
# pair table of A1(a) / RESULTS_AUDIT C1
per = []
for arm in ("seqref_real", "seqref_real_nopc"):
    cap = capture(arm)
    by = Counter()
    for r in sc(arm, "t1"):
        by[cap[r["request_id"]][0]["_shard"]] += int(r["or_exact"])
    per += [by[s] for s in sorted(by)]
check("9. per-shard default-mode 7B pair counts (A1a)", per, [250, 250, 139, 142, 250, 142, 250, 143])
# P0
p0 = {a: list(csv.DictReader(open(f"{RUN}/scores/p0_{a}.csv"))) for a in ("p0_det", "p0_real")}
check("10. P0 cross-container first-call matches 1500/1500 per model",
      tuple(sum(int(r[c]) for r in p0[a] for c in ("a1_b1", "a1_c1", "b1_c1")) for a in p0), (1500, 1500))
# Go timing of B7
g = [r["processing_ns"] / 1000 for f in glob.glob(f"{RUN}/records/main/_*.go_sizes.jsonl") for r in jl(f) if r["tier"] == "t0"]
allg = defaultdict(float)
for f in glob.glob(f"{RUN}/records/main/_*.go_sizes.jsonl"):
    for r in jl(f):
        allg[r["request_id"]] += r["processing_ns"] / 1000
check("11. Go T0 mean 40.5 us, n 4000 (B7 C4; draft section V-D)", (round(sum(g) / len(g), 1), len(g)), (40.5, 4000))
check("12. Go all nine tiers 978.9 us mean per request (B7: '0.98 ms')", round(sum(allg.values()) / len(allg), 1), 978.9)
py = [(r["t_end"] - r["t_start"]) * 1e6 for f in glob.glob(f"{RUN}/records/main/_*.timing.jsonl") for r in jl(f) if r["tier"] == "t0"]
check("13. Python reference T0 mean 126.6 us (B7)", round(sum(py) / len(py), 1), 126.6)
gp = json.load(open(f"{RUN}/scores/go_parity_main.json"))
check("14. Go parity main: 36,000 records, 13,016 blobs, 0 mismatched", (gp["records_compared"], gp["blobs_compared"], gp["mismatches"], gp["blob_mismatches"]), (36000, 13016, 0, 0))
# 38 container pairs, 10,324 shared prompts (A5), own code
cont = defaultdict(dict)
bi_tasks = {(f["task"], f["model_repo"]) for f in engine_facts().values() if f["bi_actual"] and "H100" in f["gpu_name"]}
for gname in ("p0_det", "p0_real"):
    pass
for x in gens():
    model = x.get("model_repo") or {"p0_det": "Qwen/Qwen2.5-1.5B-Instruct", "p0_real": "Qwen/Qwen2.5-7B-Instruct"}.get(x["_arm"])
    if x.get("engine_layout") not in ("c", "c1") or x.get("gpu_class") != "H100":
        continue
    dec = x.get("decoding") or {}
    key = (x["prompt_sha256"], canon(dec), x.get("seed") if dec.get("temperature", 0) else None)
    cont[(x["_gen"], model)].setdefault(key, norm(x["output_text"]))
pairs = n = kk = 0
for a, b in itertools.combinations(sorted(cont), 2):
    if a[1] != b[1] or "Qwen3" in a[1]:
        continue
    ks = cont[a].keys() & cont[b].keys()
    if len(ks) < 20:
        continue
    pairs += 1; n += len(ks); kk += sum(cont[a][x] == cont[b][x] for x in ks)
check("15. batch-invariant H100 containers sharing >= 20 prompts: 38 pairs, 10,324/10,324 (A5, draft section V-A)", (pairs, kk, n), (38, 10324, 10324))
# A3 throughput
def rate(arm):
    tot = busy = 0
    for f in glob.glob(f"{RUN}/raw/{arm}/*.outputs.jsonl"):
        rows = list(jl(f))
        tot += len({r["request_id"] for r in rows}); busy += max(r["t_end"] for r in rows) - min(r["t_start"] for r in rows)
    return round(tot / busy, 2)
check("16. requests/s main 18.83 and r_conc 41.79 (A3)", (rate("main"), rate("r_conc")), (18.83, 41.79))
check("17. reproduce.txt", open(f"{RUN}/scores/reproduce.txt").read().strip(), "ALL 37535 CHECKS PASSED")
j = Counter(json.loads(l).get("event") for l in open(f"{RUN}/_driver/journal.jsonl"))
check("18. journal: 138 job_submit, 138 job_ok, no failure or retry events (A6)", (j["job_submit"], j["job_ok"], sum(v for e, v in j.items() if e not in ("job_submit", "job_ok", "stage_start", "stage_end", "run_start", "run_end"))), (138, 138, 0))
t0 = [len(raw) for _, raw in __import__("b_common").records("main", "t0").values()]
check("19. T0 canonical JSON mean 1678.2 bytes, n 4000", (round(sum(t0) / len(t0), 1), len(t0)), (1678.2, 4000))
P(f"\n{sum(OK)} of {len(OK)} checks pass")
sys.exit(0 if all(OK) else 1)
