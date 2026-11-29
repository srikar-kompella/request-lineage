"""B5 (post hoc, not pre-registered): tool strata decomposition.
tool_live on T0u split by tool (clock, live stock lookup) and, for the lookup, by whether the looked-up
row is in inject/stores_manifest.json "live_changed_keys" (the rows the harness mutated between capture
and replay; 60 of 200 rows, design fraction 0.30). Failing cases: OR-sem at three thresholds (cos column
of the scorer's CSV, bge-base embedder) and edit similarity, i.e. how wrong a replay without the tool
result is. R-seed arm: how often the model called a tool under sampling, per stratum.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b05_tools")
W = workload()
man = json.load(open(f"{RUN}/inject/stores_manifest.json"))
changed = set(man["live_changed_keys"])
before = json.load(open(f"{RUN}/inject/live_before.json"))
P(f"live table: {len(before)} rows, {len(changed)} mutated between capture and replay ({len(changed)/len(before):.3f}; design 0.30)")


def split(arm, tier, cap_arm):
    cap = capture(cap_arm)
    rep = replay(arm, tier)
    S = {r["request_id"]: r for r in scores(arm) if r["tier"] == tier}
    groups = defaultdict(list)
    for rid, r in rep.items():
        w = W[rid]
        if w["stratum"] != "tool_live":
            continue
        row = dict(pr=prompt_match(cap[rid], r), orx=eq(r[-1]["output_text"], cap[rid][-1]["output_text"]),
                   cos=float(S[rid]["cos"]) if S[rid]["cos"] else None, ed=float(S[rid]["edit_sim"]) if S[rid]["edit_sim"] else None,
                   called=len(cap[rid]) > 1, rid=rid, cap=cap[rid][-1]["output_text"], rep=r[-1]["output_text"])
        if w["sub"] == "clock":
            groups["clock"].append(row)
        else:
            k = w["tool_spec"]["key"]
            groups["lookup, row mutated" if k in changed else "lookup, row not mutated"].append(row)
            groups["lookup (both)"].append(row)
        groups["tool_live (all)"].append(row)
    return groups


def show(groups, order):
    P(f"   {'group':26} {'n':>4} {'called':>6} {'PR':>12} {'OR-exact':>12} | failing cases (OR-exact = 0): n, OR-sem>=0.80 / 0.90 / 0.95, edit sim mean (median, min)")
    for g in order:
        v = groups.get(g, [])
        n = len(v)
        if not n:
            P(f"   {g:26} n=0")
            continue
        f = [x for x in v if not x["orx"]]
        s = f"   {g:26} {n:4d} {sum(x['called'] for x in v):6d} {sum(x['pr'] for x in v):4d} = {r3(sum(x['pr'] for x in v), n)} {sum(x['orx'] for x in v):4d} = {r3(sum(x['orx'] for x in v), n)} | "
        if f:
            ed = sorted(x["ed"] for x in f)
            s += (f"{len(f):4d}, " + " / ".join(r3(sum(x["cos"] >= t for x in f), len(f)) for t in (0.80, 0.90, 0.95)) +
                  f", {sum(ed)/len(ed):.3f} ({statistics.median(ed):.3f}, {ed[0]:.3f})")
        else:
            s += "none"
        P(s)


ORDER = ["tool_live (all)", "clock", "lookup (both)", "lookup, row not mutated", "lookup, row mutated"]
for arm, cap_arm, label in (("main", "main", "M-det, n = 400"), ("main_real", "main_real", "M-real, n = 100")):
    for tier in ("t0u", "t0u+t"):
        P(f"\n{label}: {arm}/{tier}")
        g = split(arm, tier, cap_arm)
        show(g, ORDER)
        if arm == "main" and tier == "t0u":
            G = g
n_c, n_m, n_u = len(G["clock"]), len(G["lookup, row mutated"]), len(G["lookup, row not mutated"])
P(f"\nDesign prediction for M-det tool_live on T0u: clock never reproduces (0 of {n_c}), a lookup reproduces exactly when its row was")
P(f"not mutated ({n_u} of {n_u + n_m} lookups), so predicted OR-exact = {n_u}/{n_c + n_m + n_u} = {n_u/(n_c+n_m+n_u):.3f}; measured "
  f"{sum(x['orx'] for x in G['tool_live (all)'])}/{len(G['tool_live (all)'])} = {sum(x['orx'] for x in G['tool_live (all)'])/len(G['tool_live (all)']):.3f}.")
keys_m = Counter(W[x["rid"]]["tool_spec"]["key"] in changed for x in G["lookup (both)"])
dk = {W[x["rid"]]["tool_spec"]["key"] for x in G["lookup (both)"]}
P(f"Share of lookup requests that hit a mutated row: {keys_m[True]}/{len(G['lookup (both)'])} = {keys_m[True]/len(G['lookup (both)']):.3f} "
  f"({len(dk)} distinct keys requested, {len(dk & changed)} of them mutated; the estimate 0.5 x 0 + 0.5 x 0.70 = 0.35 assumes exactly 0.30).")
P("So 0.338 is the realised share of unmutated lookups (0.675) times one half; it carries no information beyond the design table.")

P("\nExamples of failing replays (capture output | replayed output):")
for g in ("clock", "lookup, row mutated"):
    f = sorted((x for x in G[g] if not x["orx"]), key=lambda x: x["ed"])
    for x in (f[0], f[len(f) // 2], f[-1]):
        P(f"   [{g}] edit {x['ed']:.3f} cos {x['cos']:.3f}: {x['cap'][:110]!r} | {x['rep'][:110]!r}")
P("Reading: a replay without the tool result is fluent and well-formed and wrong in the one value that matters (the time, the stock level).")
P("OR-sem passes most of these at 0.80 and many at 0.90, so OR-sem is not evidence of a correct reconstruction in this stratum.")
RP = [r for r in scores("random_pairs_main") if r["stratum"] == "tool_live"]
P("Random pairs of tool_live capture outputs (null): " + " / ".join(
    f">={t}: {sum(float(r['cos']) >= t for r in RP)/len(RP):.3f}" for t in (0.80, 0.90, 0.95)) + f" (n = {len(RP)})")

# ---------------------------------------------------------------- R-seed: tool-call rate under sampling
P("\nTool-call rate at capture (requests whose first call emitted a CALL line, i.e. 2 model calls), per stratum")
P(f"   {'arm (decoding)':42} " + " ".join(f"{s:>16}" for s in STRATA))
for arm, label in (("main", "main, greedy, 4,000"), ("seqref", "seqref, greedy, S1000"), ("r_seed", "r_seed, temperature 0.7 + seed, S1000"),
                   ("main_real", "main_real, greedy, S1000")):
    cap = capture(arm)
    cells = []
    for s in STRATA:
        v = [len(c) > 1 for rid, c in cap.items() if W[rid]["stratum"] == s]
        cells.append(f"{sum(v):4d}/{len(v):<4d} {sum(v)/len(v):.3f}")
    P(f"   {label:42} " + " ".join(f"{c:>16}" for c in cells))
cap = capture("r_seed")
sub = defaultdict(list)
for rid, c in cap.items():
    if W[rid]["stratum"].startswith("tool"):
        sub[W[rid]["sub"]].append(len(c) > 1)
P("   r_seed by tool: " + ", ".join(f"{k} {sum(v)}/{len(v)}" for k, v in sorted(sub.items())))
P("\nR-seed replay (seed recorded), tool strata, n per stratum 100:")
for tier in ("t0u", "t1"):
    rep = replay("r_seed", tier)
    for s in ("tool_derivable", "tool_live"):
        v = [(rid, r) for rid, r in rep.items() if W[rid]["stratum"] == s]
        same_calls = sum(len(r) == len(cap[rid]) for rid, r in v)
        orx = sum(eq(r[-1]["output_text"], cap[rid][-1]["output_text"]) for rid, r in v)
        called_c = [(rid, r) for rid, r in v if len(cap[rid]) > 1]
        orx_c = sum(eq(r[-1]["output_text"], cap[rid][-1]["output_text"]) for rid, r in called_c)
        nocall = [(rid, r) for rid, r in v if len(cap[rid]) == 1]
        orx_n = sum(eq(r[-1]["output_text"], cap[rid][-1]["output_text"]) for rid, r in nocall)
        P(f"   r_seed/{tier} {s:15} same number of calls {same_calls}/{len(v)}; OR-exact {orx}/{len(v)}; "
          f"called a tool at capture: {orx_c}/{len(called_c)}; did not call: {orx_n}/{len(nocall)}")
