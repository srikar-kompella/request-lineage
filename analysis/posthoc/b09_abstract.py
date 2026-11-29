"""B9 (post hoc, not pre-registered): populations behind the headline figures. For each headline figure of an earlier draft of the abstract:
arm, tier, model, population, n, and the like-for-like comparison. All counts recomputed from raw/ and replay/.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b09_abstract")
W = workload()
C = {}


def cap(a):
    if a not in C:
        C[a] = capture(a)
    return C[a]


def kn(arm, tier, cap_arm, pred=lambda rid: True, cond_pr=False):
    c, rep = cap(cap_arm), replay(arm, tier)
    k = n = kp = 0
    for rid, r in rep.items():
        if not pred(rid):
            continue
        p = prompt_match(c[rid], r)
        if cond_pr and not p:
            continue
        n += 1; kp += p
        k += eq(r[-1]["output_text"], c[rid][-1]["output_text"])
    return k, n, kp


S1000 = lambda rid: W[rid]["in_s1000"]
NOTL = lambda rid: W[rid]["stratum"] != "tool_live"
B = defaultdict(list)
for r in scores("bytes_main"):
    B[r["tier"]].append(int(r["record_bytes"]) + int(r["content_blob_bytes"]))

P("1. Headline figures of an earlier draft of the abstract, each with its population")
P(f"  {'figure':44} {'value':>18}  arm/tier, model, population, n")
k, n, _ = kn("main", "t0u", "main", lambda rid: W[rid]["stratum"] in ("plain", "retrieval", "tool_derivable", "guardrail"))
P(f"  {'every prompt and output in four of five strata':44} {f'{k}/{n}':>18}  main/t0u, M-det (Qwen2.5-1.5B), plain+retrieval+tool_derivable+guardrail of the 4,000, batch-invariant, H100 both sides")
k, n, _ = kn("main", "t0u", "main", lambda rid: W[rid]["stratum"] == "tool_live")
P(f"  {'live tools reproduced at 0.338':44} {f'{k}/{n} = {k/n:.3f}':>18}  main/t0u, M-det, tool_live stratum of the 4,000")
P(f"  {'2,076 bytes per request':44} {sum(B['t0u+t'])/4000:18.1f}  main, tier t0u+t, record + encrypted blobs, mean over all 4,000 (M-det), uncompressed")
P(f"  {'4,253 for full content':44} {sum(B['t2'])/4000:18.1f}  main, tier t2 (embedded), mean over all 4,000, uncompressed")
P(f"  {'metadata tier averaged 1,678 bytes':44} {sum(B['t0'])/4000:18.1f}  main, tier t0, canonical JSON, mean over all 4,000 (OTLP protobuf 1,797.0)")
k, n, kp = kn("f_hardware", "t0u", "main")
P(f"  {'another GPU class reproduced 0.454':44} {f'{k}/{n} = {k/n:.3f}':>18}  f_hardware/t0u, M-det, S1000 subsample (all five strata, incl. 100 tool_live), capture H100, replay one L4 container; PR {kp}/{n}")
P(f"  {'default mode exact in 8 of 12 container pairs':44} {'8/12':>18}  seqref/t1 (M-det, 4 pairs), seqref_real/t1 and seqref_real_nopc/t1 (M-real, 4 pairs each; same requests, prefix cache on and off); 250 requests per pair, S1000; tier T1, one in flight")
k, n, kp = kn("f_model", "t0u", "main")
P(f"  {'a swapped model reproduced 0.022':44} {f'{k}/{n} = {k/n:.3f}':>18}  f_model/t0u, M-det capture replayed on Qwen3-1.7B, S1000, all five strata; PR {kp}/{n}")

P("\n2. The baseline problem. The 0.933 that the report sets beside 0.454 and 0.022 is main/t0u restricted to S1000:")
k, n, _ = kn("main", "t0u", "main", S1000)
P(f"     main/t0u on S1000: {k}/{n} = {k/n:.3f}   (it is below 1 only because 67 of the 100 tool_live requests cannot rebuild their prompt on T0u)")
k, n, _ = kn("main", "t0u", "main")
P(f"     main/t0u on all 4,000: {k}/{n} = {k/n:.3f}   (that draft states neither; it states 'every prompt and output in four of five strata')")
P("   So a reader of that draft compares 0.454 and 0.022 (S1000, five strata, T0u, tool_live failures inside) with '1.000 in four strata' (4,000, four strata).")
P("   The populations differ in n (1,000 against 3,600), in strata (five against four) and the hardware figure also in PR (0.927, not 1).")

P("\n3. Like-for-like comparisons the paper should use (M-det, S1000 unless stated)")
P(f"  {'comparison':58} {'pins honoured':>22} {'drift arm':>22}")


def line(label, a, b):
    P(f"  {label:58} {f'{a[0]}/{a[1]} = {a[0]/a[1]:.3f}':>22} {f'{b[0]}/{b[1]} = {b[0]/b[1]:.3f}':>22}")


for arm, name in (("f_hardware", "GPU class H100 -> L4"), ("f_model", "model alias floats to Qwen3-1.7B")):
    line(f"{name}: T0u, all five strata (as reported)", kn("main", "t0u", "main", S1000), kn(arm, "t0u", "main"))
    line(f"{name}: T0u, four strata without tool_live", kn("main", "t0u", "main", lambda r: S1000(r) and NOTL(r)), kn(arm, "t0u", "main", NOTL))
    line(f"{name}: T0u, requests whose prompt was rebuilt", kn("main", "t0u", "main", S1000, True), kn(arm, "t0u", "main", cond_pr=True))
    ids = {rid for rid, r in replay(arm, "t0u").items() if prompt_match(cap("main")[rid], r)}
    line(f"{name}: same requests (PR = 1 in the drift arm)", kn("main", "t0u", "main", lambda r: r in ids), kn(arm, "t0u", "main", lambda r: r in ids))
line("M-real, GPU class H100 -> L4: T0u, all five strata", kn("main_real", "t0u", "main_real"), kn("f_hardware_real", "t0u", "main_real"))
line("M-real, GPU class: T0u, prompt rebuilt", kn("main_real", "t0u", "main_real", cond_pr=True), kn("f_hardware_real", "t0u", "main_real", cond_pr=True))
P("  Serving mode (each arm against its own capture; T1 holds the prompt, so only the engine condition differs):")
line("default mode, 16 in flight at capture (r_conc) vs seqref: T1", kn("seqref", "t1", "seqref"), kn("r_conc", "t1", "r_conc"))
line("default mode, 16 in flight at capture: T0u", kn("seqref", "t0u", "seqref"), kn("r_conc", "t0u", "r_conc"))
line("M-real default mode: seqref_real vs r_conc_real, T1", kn("seqref_real", "t1", "seqref_real"), kn("r_conc_real", "t1", "r_conc_real"))
line("batch-invariant, main (S1000) vs default seqref (M-det), T1", kn("main", "t1", "main", S1000), kn("seqref", "t1", "seqref"))
line("batch-invariant main_real vs default seqref_real (M-real), T1", kn("main_real", "t1", "main_real"), kn("seqref_real", "t1", "seqref_real"))
P("  No T1 replay exists for f_hardware or f_model, so a prompt-held hardware figure cannot be computed; 'prompt rebuilt' above is the nearest.")

P("\n4. Recommended wording, with the figures that go together")
k1, n1, _ = kn("f_hardware", "t0u", "main", cond_pr=True)
k2, n2, _ = kn("f_model", "t0u", "main", cond_pr=True)
k3, n3, _ = kn("main", "t0u", "main", S1000, True)
P(f"   'On a 1,000-request subsample, with the prompt rebuilt exactly, replay on another GPU class reproduced {k1} of {n1} outputs ({k1/n1:.3f})")
P(f"    and a swapped model {k2} of {n2} ({k2/n2:.3f}), against {k3} of {n3} with pins honoured.'")
P("   The 8 of 12 figure pools two models and counts the M-real pairs twice (prefix cache on and off, same requests): say")
P("   '4 of 4 container pairs on the small model and 2 of 4 on the larger one, the latter with and without prefix caching'.")
P("   Byte figures: add 'uncompressed, excluding the pinned corpus, tables and weights'; see B1 and B3 for the compressed and completed figures.")
