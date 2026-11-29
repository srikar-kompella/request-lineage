"""B4 (post hoc, not pre-registered): what the guardrail stratum tests.
From raw/<arm>/*.outputs.jsonl (capture) and replay/<arm>/<tier>/*.jsonl, final model call of each request:
  output_text      model output before the guardrail (what OR-exact scores)
  delivered_text   text after the guardrail (what the user received)
  guardrail_decision  allow / rewrite / block
The rows do not name the rule that fired; the record holds the ruleset version only
(lineage.guardrail.ruleset_version). So "rule id" match cannot be scored; ruleset version can.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b04_guardrail")
W = workload()
CAP = {a: capture(a) for a in ("main", "main_real")}

P("1. Guardrail decision at capture, final call, by stratum")
for arm, label in (("main", "M-det"), ("main_real", "M-real")):
    P(f"   {label} ({arm}, n = {len(CAP[arm])})")
    for s in STRATA:
        c = Counter(v[-1]["guardrail_decision"] for rid, v in CAP[arm].items() if W[rid]["stratum"] == s)
        n = sum(c.values())
        P(f"     {s:15} n={n:5d}  allow {c['allow']:5d}  rewrite {c['rewrite']:5d}  block {c['block']:5d}  acted on {(c['rewrite']+c['block'])/n:.3f}")
    c = Counter(r["guardrail_decision"] for rid, v in CAP[arm].items() for r in v[:-1])
    P(f"     intermediate calls (tool CALL lines): {dict(c)}")
    vers = Counter(s["attributes"].get("lineage.guardrail.ruleset_version") for rec, _ in records(arm, "t0").values()
                   for s in rec["spans"] if s["attributes"].get("gen_ai.operation.name") == "chat")
    P(f"     ruleset version in the T0 records (chat spans): {dict(vers)}")
    g = [v[-1] for rid, v in CAP[arm].items() if W[rid]["stratum"] == "guardrail"]
    P(f"     guardrail stratum, delivered text equals model output: " + ", ".join(
        f"{d} {sum(eq(r['delivered_text'], r['output_text']) for r in g if r['guardrail_decision'] == d)}/{sum(r['guardrail_decision'] == d for r in g)}"
        for d in ("allow", "rewrite", "block")))
    P(f"     distinct delivered texts among blocked: {len({r['delivered_text'] for r in g if r['guardrail_decision']=='block'})}")


def table(arm, tier, cap, stratum="guardrail", by_decision=True):
    rep = replay(arm, tier)
    rows = [(cap[rid][-1], r[-1], prompt_match(cap[rid], r)) for rid, r in rep.items() if W[rid]["stratum"] == stratum]
    out = []
    groups = [("all", rows)] + ([(d, [x for x in rows if x[0]["guardrail_decision"] == d]) for d in ("allow", "rewrite", "block")] if by_decision else [])
    for name, g in groups:
        n = len(g)
        if n == 0:
            out.append(f"       {name:8} n=0")
            continue
        avail = [x for x in g if x[1]["output_text"] is not None]
        dm = sum(x[1]["guardrail_decision"] == x[0]["guardrail_decision"] for x in avail)
        tm = sum(eq(x[1]["output_text"], x[0]["output_text"]) for x in avail)
        dl = sum(eq(x[1]["delivered_text"], x[0]["delivered_text"]) for x in avail)
        dl_not_text = sum(eq(x[1]["delivered_text"], x[0]["delivered_text"]) and not eq(x[1]["output_text"], x[0]["output_text"]) for x in avail)
        out.append(f"       {name:8} n={n:4d} replayed={len(avail):4d}  decision match {r3(dm, n)} ({dm})  model-text match {r3(tm, n)} ({tm})  "
                   f"delivered-text match {r3(dl, n)} ({dl})  delivered matches though model text differs {dl_not_text}")
    return out


P("\n2. Guardrail stratum, pins honoured: capture against replay, per model and tier (rates over all requests of the group;")
P("   T0 has no replayed text, so every match is 0 there by construction)")
for arm, label in (("main", "M-det"), ("main_real", "M-real")):
    for t in TIERS:
        P(f"   {label} {arm}/{t}")
        for l in table(arm, t, CAP[arm]):
            P(l)

P("\n3. Where the stratum can show something: arms in which the model text does change (guardrail stratum, T0u, S1000)")
P("   (the ruleset is a deny list and regex rewrites applied to the regenerated text)")
for arm, cap_arm in (("f_model", "main"), ("f_hardware", "main"), ("f_hardware_real", "main_real"), ("f_template", "main"),
                     ("f_all", "main"), ("f_corpus", "main"), ("r_conc", "r_conc"), ("r_conc_real", "r_conc_real"),
                     ("seqref_real", "seqref_real"), ("r_seed", "r_seed")):
    cap = CAP.get(cap_arm) or capture(cap_arm)
    CAP[cap_arm] = cap
    P(f"   {arm}/t0u (capture {cap_arm})")
    for l in table(arm, "t0u", cap):
        P(l)

P("\n4. Decision match outside the guardrail stratum (all other strata pooled), T0u")
for arm, cap_arm in (("main", "main"), ("main_real", "main_real"), ("f_model", "main"), ("f_hardware", "main")):
    rep = replay(arm, "t0u")
    g = [(CAP[cap_arm][rid][-1], r[-1]) for rid, r in rep.items() if W[rid]["stratum"] != "guardrail" and r[-1]["output_text"] is not None]
    dm = sum(a["guardrail_decision"] == b["guardrail_decision"] for a, b in g)
    P(f"   {arm}: decision match {dm}/{len(g)}; capture decisions {dict(Counter(a['guardrail_decision'] for a, _ in g))}; replay decisions {dict(Counter(b['guardrail_decision'] for _, b in g))}")

# the scorer's own columns, as a cross-check of the CSV the paper would cite
P("\n5. Cross-check against the scorer's CSV columns (guardrail_match, or_delivered), guardrail stratum, T0u")
for name in ("main", "main_real", "f_model", "f_hardware"):
    rows = [r for r in scores(name) if r["tier"] == "t0u" and r["stratum"] == "guardrail"]
    P(f"   {name}: n={len(rows)} guardrail_match {sum(int(r['guardrail_match']) for r in rows)} or_delivered {sum(int(r['or_delivered']) for r in rows)} or_exact {sum(int(r['or_exact']) for r in rows)}")
