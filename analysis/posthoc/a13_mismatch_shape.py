"""A1(c) POST HOC, not pre-registered. Shape of the mismatches in the inexact default-mode pairs of the 7B model,
with the exact-artifact cross-cache pairs and the small model's order control as contrasts.
Unit: model call (first and second calls of tool requests counted separately), capture output vs the replay container's
output for the identical prompt. Positions are in characters; token positions are estimated as
char position x (engine-reported output tokens / output characters) of the capture output (no tokenizer offline)."""
from a_common import *
import csv
from collections import defaultdict, Counter
P = Tee("a13_mismatch_shape.txt")
W = workload()


def inexact_only(rows):
    bad = {x["cap_task"] for x in rows if not x["same"]}
    return [x for x in rows if x["cap_task"] in bad]


A = calls("seqref_real", "seqref_real")
B = calls("seqref_real_nopc", "seqref_real_nopc")
describe(P, W, "seqref_real, inexact pairs (shards 002, 003): capture vs same-order replay", inexact_only(A))
describe(P, W, "seqref_real_nopc, inexact pairs (shards 001, 003): capture vs same-order replay", inexact_only(B))
describe(P, W, "both arms pooled, inexact pairs", inexact_only(A) + inexact_only(B))

# similarity of mismatched outputs from the scores CSVs (request level, T1)
for arm in ("seqref_real", "seqref_real_nopc"):
    S = [r for r in scores(arm) if r["tier"] == "t1" and r["or_exact"] == "0"]
    cos = [float(r["cos"]) for r in S if r["cos"]]
    ed = [float(r["edit_sim"]) for r in S if r["edit_sim"]]
    P(f"\n  {arm} T1 mismatched requests (n = {len(S)}): embedding cosine median {pct(cos, .5):.3f}, p10 {pct(cos, .1):.3f}, "
      f"share >= 0.90 {sum(c >= .9 for c in cos)/len(cos):.3f}; edit similarity median {pct(ed, .5):.3f}, p10 {pct(ed, .1):.3f}")

# same request ids in both arms? only shard 003 is inexact in both
P("\n== do the same calls diverge in seqref_real and in seqref_real_nopc? ==")
ka = {(x["rid"], x["call"]): x for x in A}
kb = {(x["rid"], x["call"]): x for x in B}
for sh in ("000", "001", "002", "003"):
    keys = [k for k in ka if k in kb and ka[k]["shard"] == sh]
    a = [not ka[k]["same"] for k in keys]
    b = [not kb[k]["same"] for k in keys]
    both = sum(x and y for x, y in zip(a, b))
    P(f"  shard {sh}: calls {len(keys)}; diverge in seqref_real {sum(a)}; in nopc {sum(b)}; in both {both}"
      + (f"; expected if independent {sum(a)*sum(b)/len(keys):.1f}; of those in both, same first-divergence position "
         f"{sum(1 for k in keys if not ka[k]['same'] and not kb[k]['same'] and ka[k]['lcp'] == kb[k]['lcp'])}" if sum(a) and sum(b) else ""))
# divergence-prone calls: union over all four inexact pairs vs output length
P("  calls that diverge are the long ones in every pair (see quartiles above); the overlap in shard 003 above the")
P("  independence expectation is what a shared length effect produces.")

# shard 003: four containers, same order. capture outputs of the two arms compared with each other etc.
P("\n== contrasts ==")
C = calls("seqref_real", "seqref_real_nopc")      # seqref_real capture vs the nopc replay container, identical prompts
c000 = [x for x in C if x["shard"] in ("000", "001")]
describe(P, W, "same artifact variant (base), same order, prefix cache on (seqref_real capture, shards 000 and 001) vs off "
         "(nopc replay containers JY3ZNR, 3NVPJR)", c000)
S = calls("seqref", "r_conc")
describe(P, W, "small model: seqref capture vs r_conc one-at-a-time replay (order control; same artifact variant, different order)", S)
