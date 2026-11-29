"""C3 POST HOC, not pre-registered. Natural single-field experiments already in the run.
Each row: an existing comparison that amounts to "everything in the completed record honoured except X", its exact-match
rate with the prompt held fixed, and the all-honoured rate on the SAME request ids.
Request level. A request counts when every model-call prompt is identical on both sides (prompt_sha256) and is exact when the
final model output is equal after the scorer's normalisation (strip trailing whitespace, normalise line endings).
"""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from c_common import *
P = Tee("c30_single_field.txt")
F = engine_facts()
AT = EngineAt(F)


def src(kind, arm, tier="t1"):
    """request id -> list of call rows; replay rows that carry no output are dropped"""
    d = capture(arm) if kind == "capture" else replay(arm, tier)
    return {rid: rr for rid, rr in d.items() if all(r.get("output_text") is not None for r in rr)}


def cmp(A, B, ids=None):
    """-> (n same-prompt requests, exact, n common requests, set of same-prompt ids, set of exact ids)"""
    ids = set(A) & set(B) if ids is None else set(ids) & set(A) & set(B)
    same, ex = set(), set()
    for rid in ids:
        a, b = A[rid], B[rid]
        if len(a) == len(b) and all(x["prompt_sha256"] == y["prompt_sha256"] for x, y in zip(a, b)):
            same.add(rid)
            if eq(a[-1]["output_text"], b[-1]["output_text"]):
                ex.add(rid)
    return len(same), len(ex), len(ids), same, ex


def sc(arm, tier):
    return {r["request_id"]: r for r in scores(arm) if r["tier"] == tier}


def line(label, k, n, base_label, bk, bn, note):
    P(f"  {label}: {k}/{n} = {k/n:.3f}   |   all honoured, same ids ({base_label}): {bk}/{bn} = {bk/bn:.3f}   |   {note}")


P("== 1. GPU class (hardware arm): batch-invariant, H100 capture, L4 replay, T0u, requests whose prompt was rebuilt ==")
for arm, base in (("f_hardware", "main"), ("f_hardware_real", "main_real")):
    s, b = sc(arm, "t0u"), sc(base, "t0u")
    ids = [r for r in s if s[r]["pr"] == "1"]
    k = sum(int(s[r]["or_exact"]) for r in ids)
    bk = sum(int(b[r]["or_exact"]) for r in ids)
    bpr = sum(int(b[r]["pr"]) for r in ids)
    line(arm, k, len(ids), f"{base} T0u, H100 to H100", bk, len(ids), f"baseline PR on these ids {bpr}/{len(ids)}")
    # all 1000
    P(f"      all 1000 requests: {arm} OR-exact {sum(int(x['or_exact']) for x in s.values())}/1000, PR {sum(int(x['pr']) for x in s.values())}/1000; "
      f"{base} T0u on S1000 ids OR-exact {sum(int(b[r]['or_exact']) for r in s)}/1000")
    bt1 = sc(base, "t1")
    P(f"      same ids on {base} T1: {sum(int(bt1[r]['or_exact']) for r in ids)}/{len(ids)}")

P("\n== 2. In-flight number (concurrent arm): default mode, capture 16 in flight, replay 1 in flight, T1 ==")
for arm, ref, bi in (("r_conc", "seqref", "main"), ("r_conc_real", "seqref_real", "main_real")):
    s, r_, m = sc(arm, "t1"), sc(ref, "t1"), sc(bi, "t1")
    ids = list(s)
    k = sum(int(s[r]["or_exact"]) for r in ids)
    line(arm, k, len(ids), f"{ref} T1, default 1 to 1 same order", sum(int(r_[r]["or_exact"]) for r in ids), len(ids),
         f"batch-invariant 16 to 16 on the same ids ({bi} T1): {sum(int(m[r]['or_exact']) for r in ids)}/{len(ids)}")
    by = defaultdict(lambda: [0, 0])
    cap, rep = capture(arm), replay(arm, "t1")
    for rid in ids:
        ce = AT(cap[rid][0]["task_id"], cap[rid][0]["model_repo"], cap[rid][0]["t_start"])
        re_ = AT(rep[rid][0]["generated_by_task"], rep[rid][0]["model_repo"], rep[rid][0]["t_start"])
        by[(ce, re_)][0] += int(s[rid]["or_exact"]); by[(ce, re_)][1] += 1
    for (ce, re_), (k_, n_) in sorted(by.items()):
        P(f"      pair ...{ce[-8:]} ({F[ce]['variant']}) -> ...{re_[-8:]} ({F[re_]['variant']}): {k_}/{n_}"
          f"{'   component B equal' if (F[ce]['variant'] in ('B', 'A+B')) == (F[re_]['variant'] in ('B', 'A+B')) else '   component B DIFFERS'}")

P("\n== 3. Prefix-cache flag: default mode, 1 in flight, same request order, 7B; cache-on engine against cache-off engine (cross-arm) ==")
ON = {"cap": src("capture", "seqref_real"), "rep": src("replay", "seqref_real")}
OFF = {"cap": src("capture", "seqref_real_nopc"), "rep": src("replay", "seqref_real_nopc")}
WL = workload()
shard_of = {rid: rr[0]["_shard"] for rid, rr in capture("seqref_real").items()}
assert shard_of == {rid: rr[0]["_shard"] for rid, rr in capture("seqref_real_nopc").items()}, "shard split differs"
order_same = all([r["request_id"] for r in jl(f"{RUN}/raw/seqref_real/{sh}.outputs.jsonl")] == [r["request_id"] for r in jl(f"{RUN}/raw/seqref_real_nopc/{sh}.outputs.jsonl")]
                 for sh in ("000", "001", "002", "003"))
P(f"  same shard split: True; same request order inside every shard: {order_same}")


def eng_of(rows, rid, kind):
    r = rows[rid][0]
    return AT(r["task_id"] if kind == "cap" else r["generated_by_task"], r["model_repo"], r["t_start"])


tot = defaultdict(lambda: [0, 0, 0])
P("  shard | cache-on engine (variant) | cache-off engine (variant) | exact / same-prompt requests | component B")
for sh in ("000", "001", "002", "003"):
    ids = [r for r in shard_of if shard_of[r] == sh]
    for ka, A in ON.items():
        for kb, B in OFF.items():
            n, k, _, same, _ = cmp(A, B, ids)
            ea, eb = eng_of(A, ids[0], ka), eng_of(B, ids[0], kb)
            beq = (F[ea]["variant"] in ("B", "A+B")) == (F[eb]["variant"] in ("B", "A+B"))
            veq = F[ea]["variant"] == F[eb]["variant"]
            P(f"  {sh} | {ka} ...{ea[-8:]} ({F[ea]['variant']}) | {kb} ...{eb[-8:]} ({F[eb]['variant']}) | {k}/{n} = {k/n:.3f} | {'equal' if beq else 'DIFFERS'}{'' if veq else ' (variant differs)'}")
            key = "variant equal" if veq else ("B equal, A differs" if beq else "B differs")
            tot[key][0] += k; tot[key][1] += n; tot[key][2] += 1
for key, (k, n, p) in sorted(tot.items()):
    P(f"  pooled, {key}: {k}/{n} = {k/n:.3f} over {p} engine pairs")
# all-honoured on the same ids, same shards
for arm in ("seqref_real", "seqref_real_nopc"):
    s = sc(arm, "t1")
    by = defaultdict(lambda: [0, 0])
    for rid in s:
        by[shard_of[rid]][0] += int(s[rid]["or_exact"]); by[shard_of[rid]][1] += 1
    P(f"  all honoured, {arm} T1 by shard: " + ", ".join(f"{sh} {by[sh][0]}/{by[sh][1]}" for sh in sorted(by)))

P("\n== 4. Request order (order control, pre-registered A12 D1): all completed-record fields equal, default mode, 1 in flight both sides ==")
for arm, ref in (("r_conc", "seqref"), ("r_conc_real", "seqref_real")):
    rows = list(csv.DictReader(open(f"{RUN}/scores/order_control_{arm}.csv")))
    k = sum(int(r["output_equal"]) for r in rows)
    pe = sum(int(r["prompt_equal"]) for r in rows)
    s = sc(ref, "t1")
    P(f"  {ref} capture against {arm} replay, first-call outputs: {k}/{len(rows)} (prompt equal {pe}/{len(rows)})   |   "
      f"all honoured and same order ({ref} T1 same ids): {sum(int(s[r['request_id']]['or_exact']) for r in rows)}/{len(rows)}")
    by = defaultdict(lambda: [0, 0])
    cap, rep = capture(ref), replay(arm, "t1")
    for r in rows:
        rid = r["request_id"]
        ce = AT(cap[rid][0]["task_id"], cap[rid][0]["model_repo"], cap[rid][0]["t_start"])
        re_ = AT(rep[rid][0]["generated_by_task"], rep[rid][0]["model_repo"], rep[rid][0]["t_start"])
        by[(ce, re_)][0] += int(r["output_equal"]); by[(ce, re_)][1] += 1
    P("      per engine pair: " + "; ".join(f"...{ce[-8:]}({F[ce]['variant']})->...{re_[-8:]}({F[re_]['variant']}) {k_}/{n_}" for (ce, re_), (k_, n_) in sorted(by.items())))

P("\n== 5. Batch-invariant flag (cross-arm, capture against capture, 16 in flight both, H100): main (flag on) against r_conc (flag off) ==")
for a, b in (("main", "r_conc"), ("main_real", "r_conc_real")):
    A, B = src("capture", a), src("capture", b)
    n, k, c, same, ex = cmp(A, B)
    P(f"  {a} capture against {b} capture: {k}/{n} exact on same-prompt requests ({c} common ids)")
    # reference: the two flag-on captures of the same ids do not exist; nearest all-honoured rate is the arm's own replay
    s = sc(a, "t1")
    P(f"      all honoured on these ids ({a} T1, flag on both sides): {sum(int(s[r]['or_exact']) for r in same)}/{len(same)}")
for a, b in (("main", "seqref"), ("main_real", "seqref_real")):
    n, k, c, *_ = cmp(src("capture", a), src("capture", b))
    P(f"  two fields (flag and in-flight 16 against 1): {a} capture against {b} capture: {k}/{n} ({c} common ids)")

P("\n== 6. Model (model swap, F-model): T0u, requests whose prompt was rebuilt ==")
s, b = sc("f_model", "t0u"), sc("main", "t0u")
ids = [r for r in s if s[r]["pr"] == "1"]
line("f_model", sum(int(s[r]["or_exact"]) for r in ids), len(ids), "main T0u", sum(int(b[r]["or_exact"]) for r in ids), len(ids),
     "replacement model also drops the repetition penalty and has its own chat template; request adds chat_template_kwargs")
P(f"      all 1000: OR-exact {sum(int(x['or_exact']) for x in s.values())}/1000, PR {sum(int(x['pr']) for x in s.values())}/1000")

P("\n== 7. Template version (F-template) and corpus version (F-corpus): the prompt changes, so no prompt-fixed subset exists ==")
for arm in ("f_template", "f_corpus", "f_all"):
    s = sc(arm, "t0u")
    ids = list(s)
    P(f"  {arm}: OR-exact {sum(int(s[r]['or_exact']) for r in ids)}/{len(ids)}, PR {sum(int(s[r]['pr']) for r in ids)}/{len(ids)}   |   "
      f"all honoured, same ids (main T0u): OR-exact {sum(int(b[r]['or_exact']) for r in ids)}/{len(ids)}, PR {sum(int(b[r]['pr']) for r in ids)}/{len(ids)}")
s = sc("f_corpus", "t0u")
ch = [r for r in s if s[r]["stratum"] == "retrieval" and s[r]["pr"] == "0"]
P(f"  f_corpus, retrieval requests whose prompt changed: {len(ch)}; identical output anyway: {sum(int(s[r]['or_exact']) for r in ch)}; "
  f"main T0u on these ids: {sum(int(b[r]['or_exact']) for r in ch)}/{len(ch)}")
s = sc("f_corpus", "t0u")
st = [r for r in s if s[r]["pr"] == "1"]
P(f"  f_corpus, prompt unchanged: {sum(int(s[r]['or_exact']) for r in st)}/{len(st)} (these are copies of the main T0u generation, not new evidence)")

P("\n== 8. Recorded seed (R-seed): temperature 0.7, seed honoured on both sides; NO arm replays with a different seed ==")
s0, s1 = sc("r_seed", "t0u"), sc("r_seed", "t1")
P(f"  r_seed T1: {sum(int(x['or_exact']) for x in s1.values())}/{len(s1)}; T0u: {sum(int(x['or_exact']) for x in s0.values())}/{len(s0)} (PR {sum(int(x['pr']) for x in s0.values())})")
A, B = src("capture", "r_seed"), src("capture", "main")
n, k, c, *_ = cmp(A, B)
P(f"  for scale only (temperature differs, not the seed): r_seed capture (temperature 0.7) against main capture (temperature 0), same ids, same prompts: {k}/{n}")
# sampled outputs really differ from greedy: shows the 1000/1000 is not a degenerate case
dif = sum(1 for rid in A if rid in B and not eq(A[rid][0]["output_text"], B[rid][0]["output_text"]))
P(f"  first-call output differs between temperature 0.7 and temperature 0 in {dif}/{len(set(A) & set(B))} requests")

P("\n== 9. Tool results held (content, not a field): main T0u against T0u+t, tool_live stratum ==")
s0, s1 = sc("main", "t0u"), sc("main", "t0u+t")
tl = [r for r in s0 if s0[r]["stratum"] == "tool_live"]
P(f"  tool_live: T0u {sum(int(s0[r]['or_exact']) for r in tl)}/{len(tl)}; T0u+t {sum(int(s1[r]['or_exact']) for r in tl)}/{len(tl)}")
