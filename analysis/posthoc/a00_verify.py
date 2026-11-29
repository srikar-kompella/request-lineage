"""Verification: reproduce ANALYSIS_REPORT.txt figures from raw/ and replay/ with own code
before any new number is trusted. Prints PASS/FAIL per figure."""
from lib import *
import statistics
W = workload()
checks = []


def chk(name, got, want):
    ok = got == want
    checks.append(ok)
    print(("PASS" if ok else "FAIL"), name, "got", got, "report", want)


def rate(arm, tier, strat=None, cap_arm=None, s1000=False):
    cap = capture(cap_arm or arm)
    rep = replay(arm, tier)
    k_pr = k_or = n = 0
    for rid, r in rep.items():
        if strat and W[rid]["stratum"] != strat:
            continue
        n += 1
        k_pr += pr(cap[rid], r)
        k_or += eq(r[-1]["output_text"], cap[rid][-1]["output_text"])
    return k_pr, k_or, n


chk("main t0u all PR,OR,n", rate("main", "t0u"), (3735, 3735, 4000))
chk("main t0u tool_live", rate("main", "t0u", "tool_live"), (135, 135, 400))
chk("main t0u+t tool_live", rate("main", "t0u+t", "tool_live")[1:], (400, 400))
chk("main t1 all OR", rate("main", "t1")[1:], (4000, 4000))
chk("main_real t0u", rate("main_real", "t0u"), (933, 933, 1000))
chk("f_hardware t0u (PR 0.927, OR 0.454)", rate("f_hardware", "t0u", cap_arm="main"), (927, 454, 1000))
chk("f_hardware_real t0u (0.933, 0.495)", rate("f_hardware_real", "t0u", cap_arm="main_real"), (933, 495, 1000))
chk("f_model t0u (0.909, 0.022)", rate("f_model", "t0u", cap_arm="main"), (909, 22, 1000))
chk("f_template t0u (0, 0.183)", rate("f_template", "t0u", cap_arm="main"), (0, 183, 1000))
chk("f_corpus t0u (0.839, 0.871)", rate("f_corpus", "t0u", cap_arm="main"), (839, 871, 1000))
chk("f_all t0u (0, 0.030)", rate("f_all", "t0u", cap_arm="main"), (0, 30, 1000))
chk("r_conc t1 OR 0.554", rate("r_conc", "t1")[1:], (554, 1000))
chk("r_conc t0u OR 0.483", rate("r_conc", "t0u")[1:], (483, 1000))
chk("r_conc_real t1 OR 0.569", rate("r_conc_real", "t1")[1:], (569, 1000))
chk("seqref t1 OR 1.000", rate("seqref", "t1")[1:], (1000, 1000))
chk("seqref_real t1 OR 0.781", rate("seqref_real", "t1")[1:], (781, 1000))
chk("seqref_real_nopc t1 OR 0.785", rate("seqref_real_nopc", "t1")[1:], (785, 1000))
chk("r_seed t1 OR 1.000", rate("r_seed", "t1")[1:], (1000, 1000))

# P2 bytes: T0 canonical JSON mean / median / p99 from the record files themselves
sizes = []
for f in sorted(glob.glob(f"{RUN}/records/main/t0/*.jsonl")):
    with open(f, "rb") as fh:
        sizes += [len(l) - 1 for l in fh]
sizes.sort()
p99 = sizes[math.ceil(0.99 * len(sizes)) - 1]
chk("T0 JSON mean (1678.2), n", (round(sum(sizes) / len(sizes), 1), len(sizes)), (1678.2, 4000))
chk("T0 JSON median (1524.5)", statistics.median(sizes), 1524.5)
print("     T0 p99 nearest-rank", p99, "(report 2532)")
B = scores("bytes_main")
for tier, want in [("t0u+t", 2075.5), ("t2", 4252.9), ("t1", 5455.8), ("t0u", 2022.0)]:
    v = [int(r["record_bytes"]) + int(r["content_blob_bytes"]) for r in B if r["tier"] == tier]
    chk(f"stored mean {tier}", round(sum(v) / len(v), 1), want)
o = [int(r["otlp_proto_bytes"]) for r in B if r["tier"] == "t0"]
chk("T0 OTLP mean (1797.0)", round(sum(o) / len(o), 1), 1797.0)
# OR-sem from the CSV cos column
M = [r for r in scores("main") if r["tier"] == "t0u"]
chk("OR-sem 0.90 main t0u all (0.979 = 3916)", sum(float(r["cos"]) >= 0.90 for r in M if r["cos"]), 3916)
chk("capped main all (0.232 = 929)", sum(int(r["capped"]) for r in M), 929)
# order control
cs, cr = capture("seqref"), replay("r_conc", "t1")
k = sum(eq(cs[rid][0]["output_text"], cr[rid][0]["output_text"]) for rid in cr if cs[rid][0]["prompt_sha256"] == cr[rid][0]["prompt_sha256"])
chk("order control M-det (0.696)", k, 696)
cs, cr = capture("seqref_real"), replay("r_conc_real", "t1")
k = sum(eq(cs[rid][0]["output_text"], cr[rid][0]["output_text"]) for rid in cr if cs[rid][0]["prompt_sha256"] == cr[rid][0]["prompt_sha256"])
chk("order control M-real (0.581)", k, 581)
print(f"\n{sum(checks)} of {len(checks)} checks passed")
