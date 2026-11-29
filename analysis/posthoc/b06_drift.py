"""B6 (post hoc, not pre-registered): drift arms per stratum, T0u, S1000 (n = 1,000; strata 400/300/100/100/100).
Per arm and stratum: PR, OR-exact, OR-sem at cosine 0.80 / 0.90 / 0.95 with the random-pair null of the
same stratum and model beside each threshold (scores/random_pairs_<arm>.csv, written by the scorer), mean
edit similarity, and the gap to the pins-honoured arm on the same requests (main/t0u for M-det arms,
main_real/t0u for f_hardware_real). PR and OR-exact are recomputed from raw/ and replay/; cos and edit_sim
are the scorer's columns.
Second part: whether corpus-drift PR follows from the share of edited documents.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b06_drift")
W = workload()
CAP = {"main": capture("main"), "main_real": capture("main_real")}
NULL = {}
for a in ("main", "main_real"):
    d = defaultdict(list)
    for r in scores("random_pairs_" + a):
        d[r["stratum"]].append(float(r["cos"]))
    NULL[a] = d
TH = (0.80, 0.90, 0.95)


def rows_of(arm, tier, cap_arm):
    rep = replay(arm, tier)
    S = {r["request_id"]: r for r in scores(arm) if r["tier"] == tier}
    out = {}
    for rid, r in rep.items():
        c = CAP[cap_arm][rid]
        gen = r[-1]["output_text"] is not None and "@" not in tier
        out[rid] = dict(pr=prompt_match(c, r), orx=eq(r[-1]["output_text"], c[-1]["output_text"]) if gen else None,
                        cos=float(S[rid]["cos"]) if S[rid]["cos"] else None,
                        ed=float(S[rid]["edit_sim"]) if S[rid]["edit_sim"] else None, stratum=W[rid]["stratum"])
    return out


BASE = {"main": rows_of("main", "t0u", "main"), "main_real": rows_of("main_real", "t0u", "main_real")}
ARMS = [("f_model", "t0u", "main"), ("f_corpus", "t0u", "main"), ("f_corpus", "t0u@e05", "main"), ("f_corpus", "t0u@e20", "main"),
        ("f_template", "t0u", "main"), ("f_all", "t0u", "main"), ("f_hardware", "t0u", "main"), ("f_hardware_real", "t0u", "main_real")]
table = []
for arm, tier, cap_arm in ARMS:
    R = rows_of(arm, tier, cap_arm)
    pr_only = "@" in tier
    P(f"\n{arm}/{tier}  (pins-honoured reference: {cap_arm}/t0u on the same {len(R)} requests){'  PR only: this level was not generated' if pr_only else ''}")
    P(f"  {'stratum':15} {'n':>4} | {'PR':>6} {'ref':>6} {'gap':>7} | {'OR-ex':>6} {'ref':>6} {'gap':>7} | "
      + " | ".join(f"sem>={t:.2f} {'ref':>5} {'gap':>6} {'null':>5}" for t in TH) + f" | {'edit':>5} {'ref':>5}")
    for s in ["all"] + STRATA:
        ids = [rid for rid, x in R.items() if s == "all" or x["stratum"] == s]
        n = len(ids)
        b = [BASE[cap_arm][rid] for rid in ids]
        v = [R[rid] for rid in ids]
        pr, prb = sum(x["pr"] for x in v) / n, sum(x["pr"] for x in b) / n
        line = f"  {s:15} {n:4d} | {pr:6.3f} {prb:6.3f} {pr-prb:+7.3f} | "
        rec = dict(arm=arm, tier=tier, stratum=s, n=n, pr=pr, pr_ref=prb)
        if pr_only:
            line += "(not generated)"
        else:
            o, ob = sum(x["orx"] for x in v) / n, sum(x["orx"] for x in b) / n
            line += f"{o:6.3f} {ob:6.3f} {o-ob:+7.3f} | "
            cells = []
            for t in TH:
                a_, b_ = sum(x["cos"] >= t for x in v) / n, sum(x["cos"] >= t for x in b) / n
                nul = "  n/a" if s == "all" else f"{sum(c >= t for c in NULL[cap_arm][s]) / len(NULL[cap_arm][s]):5.3f}"
                cells.append(f"{a_:9.3f} {b_:5.3f} {a_-b_:+6.3f} {nul}")
                rec[f"sem{t}"] = a_
            line += " | ".join(cells) + f" | {sum(x['ed'] for x in v)/n:5.3f} {sum(x['ed'] for x in b)/n:5.3f}"
            rec.update(or_exact=o, or_ref=ob)
        table.append(rec)
        P(line)
P("\nNull = share of 1,000 random pairs of capture outputs from the same stratum and model that pass the threshold; no pooled null exists for 'all'.")
P("Reading the null: in tool_live and guardrail, M-det, a random pair passes 0.80 at 0.272 and 0.203, so OR-sem at 0.80 says little there;")
P("at 0.95 the null is at most 0.040 (M-det) and 0.102 (M-real guardrail).")
json.dump(table, open(os.path.join(OUT, "b06_drift.json"), "w"), indent=1)

# ---------------------------------------------------------------- corpus drift: does PR follow from the share of edited documents?
man = json.load(open(f"{RUN}/inject/stores_manifest.json"))["corpus"]
deleted = set(man["deleted"])
T0 = records("main", "t0")
P("\nCorpus drift. Each retrieval request holds the ids of its 3 retrieved passages in the T0 record. A request's prompt can be rebuilt")
P("under a drifted corpus only if none of its 3 passages was edited or deleted. Edited sets: " +
  ", ".join(f"{k} {len(v)}" for k, v in man["edited"].items()) + f"; deleted {len(deleted)}; corpus slice 100,000 passages.")
P(f"  {'level':5} {'retrieval n':>11} {'touched (pred. fail)':>21} {'PR fail measured':>17} {'request-level agreement':>24} | "
  f"{'PR all measured':>15} {'predicted from ids':>18} {'closed formula':>17} {'diff formula':>12}")
base = {rid: BASE["main"][rid] for rid in rows_of("f_corpus", "t0u", "main")}
n_all = len(base)
for lvl, tier, frac in (("e05", "t0u@e05", 0.05), ("e10", "t0u", 0.10), ("e20", "t0u@e20", 0.20)):
    R = rows_of("f_corpus", tier, "main")
    edited = set(man["edited"][lvl])
    ret = [rid for rid in R if W[rid]["stratum"] == "retrieval"]
    touched, agree, fail = 0, 0, 0
    pred_ok = 0
    for rid in R:
        ids = [d["id"] for s in T0[rid][0]["spans"] if s["attributes"].get("gen_ai.operation.name") == "retrieval"
               for d in s["attributes"]["gen_ai.retrieval.documents"]]
        t = any(i in edited or i in deleted for i in ids)
        pred = base[rid]["pr"] and not t
        pred_ok += pred
        if W[rid]["stratum"] == "retrieval":
            touched += t
            fail += 1 - R[rid]["pr"]
            agree += (R[rid]["pr"] == int(not t))
    meas = sum(x["pr"] for x in R.values()) / n_all
    formula = 0.933 - 0.3 * (1 - (1 - frac - 0.02) ** 3)
    P(f"  {lvl:5} {len(ret):11d} {touched:21d} {fail:17d} {agree:20d}/{len(ret)} | {meas:15.3f} {pred_ok/n_all:18.3f} {formula:17.3f} {meas-formula:+12.3f}")
P("  predicted from ids = share of requests whose pins-honoured PR is 1 and none of whose retrieved passages is in the edited or deleted set.")
P("  closed formula     = 0.933 - 0.3 x (1 - (1 - e - 0.02)^3), independent draws of 3 passages; retrieval is 0.3 of S1000.")
P("  Verdict: it does. The formula is within one point at every level, and the prediction from the stored ids")
P("  reproduces the measured PR request by request. F-corpus PR is arithmetic on the edit fraction, not a finding.")
# what is not arithmetic: OR-exact under corpus drift
R = rows_of("f_corpus", "t0u", "main")
ret = [rid for rid in R if W[rid]["stratum"] == "retrieval"]
f = [rid for rid in ret if not R[rid]["pr"]]
ok = sum(R[rid]["orx"] for rid in f)
ed = sorted(R[rid]["ed"] for rid in f if not R[rid]["orx"])
P(f"\n  What is not arithmetic (e10, generated): of the {len(f)} retrieval requests whose prompt changed, {ok} still gave the identical output")
P(f"  ({ok/len(f):.3f}); of the other {len(ed)}, OR-sem passes " + " / ".join(
    f"{sum(R[rid]['cos'] >= t for rid in f if not R[rid]['orx'])}/{len(ed)} at {t}" for t in TH) +
  f"; edit similarity mean {sum(ed)/len(ed):.3f}, median {statistics.median(ed):.3f}.")
P(f"  So OR-exact under corpus drift (0.871) exceeds PR (0.839): a one-sentence edit in a retrieved passage left the answer unchanged in {ok} of {len(f)} cases.")

# ---------------------------------------------------------------- hardware: OR-exact conditional on PR = 1
P("\nOR-exact conditional on the prompt being rebuilt (PR = 1), per arm, all strata pooled:")
for arm, tier, cap_arm in ARMS:
    if "@" in tier:
        continue
    R = rows_of(arm, tier, cap_arm)
    v = [x for x in R.values() if x["pr"]]
    b = [BASE[cap_arm][rid] for rid, x in R.items() if BASE[cap_arm][rid]["pr"]]
    P(f"  {arm:16} PR = 1 on {len(v):4d}: OR-exact {rate(sum(x['orx'] for x in v), len(v))}   | pins honoured, PR = 1: {rate(sum(x['orx'] for x in b), len(b))}")
