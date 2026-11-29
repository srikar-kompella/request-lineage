"""B7 (post hoc, not pre-registered as analyses; they compute what the pre-registration promised to
report): seven reporting commitments of the plan that the analysis report leaves unmet. One table each.
  C1  OR-sem at 0.80 and 0.95 and edit similarity beside 0.90 (PRE section 4, Metrics)
  C2  drift gaps per stratum (PRE P5)                       -> b06_drift.py; summarised here
  C3  delivered output and guardrail-decision match beside OR-exact (A8(5))
  C4  Go processing time per record (A9(3))
  C5  records and bytes removed per tier in P3 (PRE P3)
  C6  which figures share a replay (A4(1))
  C7  additions after seeing data labelled exploratory (PRE section 5)
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b07_commitments")
W = workload()
CAPS = {}


def cap_of(a):
    if a not in CAPS:
        CAPS[a] = capture(a)
    return CAPS[a]


ARMS = [("main", "t0u", "main"), ("main", "t0u+t", "main"), ("main", "t1", "main"), ("main", "t2", "main"),
        ("main_real", "t0u", "main_real"), ("main_real", "t0u+t", "main_real"), ("main_real", "t1", "main_real"),
        ("f_model", "t0u", "main"), ("f_corpus", "t0u", "main"), ("f_template", "t0u", "main"), ("f_all", "t0u", "main"),
        ("f_hardware", "t0u", "main"), ("f_hardware_real", "t0u", "main_real"),
        ("seqref", "t0u", "seqref"), ("seqref", "t1", "seqref"), ("r_conc", "t0u", "r_conc"), ("r_conc", "t1", "r_conc"),
        ("seqref_real", "t0u", "seqref_real"), ("seqref_real", "t1", "seqref_real"),
        ("seqref_real_nopc", "t1", "seqref_real_nopc"), ("r_conc_real", "t0u", "r_conc_real"), ("r_conc_real", "t1", "r_conc_real"),
        ("r_seed", "t0u", "r_seed"), ("r_seed", "t1", "r_seed"),
        ("p4", "prov_gkeep", "main"), ("p4", "dep_gdigest", "main"), ("p4", "joint_gdigest", "main"), ("p4", "joint_gkeep", "main")]
SC = {}


def sc(arm):
    if arm not in SC:
        d = defaultdict(dict)
        for r in scores(arm):
            d[r["tier"]][r["request_id"]] = r
        SC[arm] = d
    return SC[arm]


# ---------------------------------------------------------------- C1 + C3
P("C1 and C3. Per arm and tier, all strata pooled: PR, OR-exact (model output before the guardrail), delivered-text match (after the")
P("guardrail), guardrail-decision match (every call), OR-sem at 0.80 / 0.90 / 0.95, mean edit similarity. PR, OR-exact, delivered and")
P("decision are recomputed from raw/ and replay/; cosine and edit similarity are the scorer's columns.")
P(f"  {'arm/tier':28} {'n':>5} {'PR':>6} {'OR-ex':>6} {'deliv':>6} {'decis':>6} | {'sem.80':>6} {'sem.90':>6} {'sem.95':>6} {'edit':>6}")
rows_c1 = []
for arm, tier, cap_arm in ARMS:
    cap, rep, S = cap_of(cap_arm), replay(arm, tier), sc(arm)[tier]
    n = len(rep)
    pr = sum(prompt_match(cap[rid], r) for rid, r in rep.items())
    orx = sum(eq(r[-1]["output_text"], cap[rid][-1]["output_text"]) for rid, r in rep.items())
    dl = sum(eq(r[-1]["delivered_text"], cap[rid][-1]["delivered_text"]) for rid, r in rep.items())
    dm = sum(len(r) == len(cap[rid]) and all(a["guardrail_decision"] == b["guardrail_decision"] for a, b in zip(r, cap[rid])) for rid, r in rep.items())
    cs = [float(S[rid]["cos"]) if S[rid]["cos"] else -1.0 for rid in rep]
    ed = [float(S[rid]["edit_sim"]) for rid in rep if S[rid]["edit_sim"]]
    P(f"  {arm+'/'+tier:28} {n:5d} {pr/n:6.3f} {orx/n:6.3f} {dl/n:6.3f} {dm/n:6.3f} | " +
      " ".join(f"{sum(c >= t for c in cs)/n:6.3f}" for t in (0.80, 0.90, 0.95)) + f" {sum(ed)/len(ed) if ed else float('nan'):6.3f}")
    rows_c1.append((arm, tier, n, pr, orx, dl, dm))
P("  Check against the scorer's columns (or_delivered, guardrail_match): " + ("all equal" if all(
    (dl, dm) == (sum(int(r["or_delivered"] or 0) for r in sc(a)[t].values()), sum(int(r["guardrail_match"] or 0) for r in sc(a)[t].values()))
    for a, t, n, pr, orx, dl, dm in rows_c1) else "DIFFERENCES FOUND"))
P("\n  Main arm, T0u, per stratum (M-det, n = 4,000) with the random-pair null:")
NULL = defaultdict(list)
for r in scores("random_pairs_main"):
    NULL[r["stratum"]].append(float(r["cos"]))
cap, rep, S = cap_of("main"), replay("main", "t0u"), sc("main")["t0u"]
P(f"  {'stratum':15} {'n':>5} {'OR-ex':>6} {'deliv':>6} {'decis':>6} | {'sem.80':>6} {'null':>5} | {'sem.90':>6} {'null':>5} | {'sem.95':>6} {'null':>5} | {'edit':>6}")
for s in STRATA:
    ids = [rid for rid in rep if W[rid]["stratum"] == s]
    n = len(ids)
    orx = sum(eq(rep[rid][-1]["output_text"], cap[rid][-1]["output_text"]) for rid in ids)
    dl = sum(eq(rep[rid][-1]["delivered_text"], cap[rid][-1]["delivered_text"]) for rid in ids)
    dm = sum(all(a["guardrail_decision"] == b["guardrail_decision"] for a, b in zip(rep[rid], cap[rid])) and len(rep[rid]) == len(cap[rid]) for rid in ids)
    cs = [float(S[rid]["cos"]) for rid in ids]
    P(f"  {s:15} {n:5d} {orx/n:6.3f} {dl/n:6.3f} {dm/n:6.3f} | " + " | ".join(
        f"{sum(c >= t for c in cs)/n:6.3f} {sum(c >= t for c in NULL[s])/len(NULL[s]):5.3f}" for t in (0.80, 0.90, 0.95)) +
      f" | {sum(float(S[rid]['edit_sim']) for rid in ids)/n:6.3f}")

# ---------------------------------------------------------------- C2
P("\nC2. Drift gaps per stratum: full table in out/b06_drift.txt. OR-exact gap to pins honoured, per stratum (S1000, T0u):")
d6 = json.load(open(os.path.join(OUT, "b06_drift.json"))) if os.path.exists(os.path.join(OUT, "b06_drift.json")) else []
P(f"  {'arm':22} " + " ".join(f"{s:>15}" for s in ["all"] + STRATA))
for arm, tier in sorted({(r["arm"], r["tier"]) for r in d6 if "or_exact" in r}, key=lambda x: x[0]):
    cells = {r["stratum"]: r for r in d6 if r["arm"] == arm and r["tier"] == tier}
    P(f"  {arm+'/'+tier:22} " + " ".join(f"{cells[s]['or_exact']-cells[s]['or_ref']:+15.3f}" for s in ["all"] + STRATA))
P("  PR gap:")
for arm, tier in sorted({(r["arm"], r["tier"]) for r in d6}, key=lambda x: x):
    cells = {r["stratum"]: r for r in d6 if r["arm"] == arm and r["tier"] == tier}
    P(f"  {arm+'/'+tier:22} " + " ".join(f"{cells[s]['pr']-cells[s]['pr_ref']:+15.3f}" for s in ["all"] + STRATA))

# ---------------------------------------------------------------- C4
P("\nC4. Go processor time per record (processing_ns in records/<arm>/_<shard>.go_sizes.jsonl: projection, blob encryption and")
P("writes, record serialisation; excludes reading the input line and computing the OTLP size; offline file run, not on a request path).")
P("Beside it the Python reference processor (t_end - t_start in _<shard>.timing.jsonl). Microseconds per record.")
for arm in ("main", "main_real"):
    go, py = defaultdict(list), defaultdict(list)
    for f in glob.glob(f"{RUN}/records/{arm}/_*.go_sizes.jsonl"):
        for r in jl(f):
            go[r["tier"]].append(r["processing_ns"] / 1000)
    for f in glob.glob(f"{RUN}/records/{arm}/_*.timing.jsonl"):
        for r in jl(f):
            py[r["tier"]].append((r["t_end"] - r["t_start"]) * 1e6)
    P(f"  {arm}: {'tier':8} {'n':>5} | Go mean {'median':>7} {'p99':>7} | Python mean {'median':>7} {'p99':>7}")
    for t in TIERS:
        g, p = sorted(go[t]), sorted(py[t])
        P(f"  {'':{len(arm)+1}} {t:8} {len(g):5d} | {sum(g)/len(g):7.1f} {statistics.median(g):7.1f} {pct(g, .99):7.1f} | "
          f"{sum(p)/len(p):11.1f} {statistics.median(p):7.1f} {pct(p, .99):7.1f}")
    allg = [x for t in TIERS for x in go[t]]
    P(f"  {'':{len(arm)+1}} all nine tiers of one request, Go: mean {sum(allg)/len(go['t0']):.1f} microseconds per request ({len(allg)} records)")
par = json.load(open(f"{RUN}/scores/go_parity_main.json"))
P("  go_parity_main.json:", json.dumps({k: par[k] for k in list(par)[:8]})[:400])
P("  Caveat: first records of each shard include file-system warm-up; the mean is pulled up by them (compare median).")

# ---------------------------------------------------------------- C5
P("\nC5. P3, records and bytes removed per tier. The erased copies, stores and ledgers are not in this copy of the run, so this table")
P("is the analysis output scores/analysis/p3_tiers.csv as written by the run, not recomputed. Cross-check below for what can be checked.")
with open(f"{RUN}/scores/analysis/p3_tiers.csv") as fh:
    T = list(csv.DictReader(fh))
P(f"  {'condition':9} {'tier':8} {'records':>8} {'redacted':>9} {'removed':>8} {'record bytes removed':>21} {'content refs':>13} {'content bytes removed':>22} {'kept (shared)':>14} {'content readable after':>23}")
order = {t: i for i, t in enumerate(TIERS)}
for r in sorted(T, key=lambda r: (r["condition"] != "user", order[r["tier"]])):
    P(f"  {r['condition']:9} {r['tier']:8} {r['records_touched']:>8} {r['records_redacted']:>9} {r['records_removed']:>8} {r['record_bytes_removed']:>21} "
      f"{r['content_refs']:>13} {r['content_bytes_removed']:>22} {r['content_bytes_kept_shared']:>14} {r['record_content_bytes_readable_after']:>23}")
with open(f"{RUN}/scores/analysis/p3_conditions.csv") as fh:
    for r in csv.DictReader(fh):
        P(f"  {r['condition']}: requests {r['n_requests']}, metadata records removed {r['metadata_records_removed']}, unique blob bytes deleted {r['unique_blob_bytes_deleted']}, "
          f"blobs of other arms removed {r['other_arms_blobs_removed']} ({r['other_arms_content_bytes_removed']} bytes), ledgers verifying {r['ledgers_verify_ok']}/{r['n_ledgers']}")
# cross-check from records in this copy: the erased user, refs per tier, content bytes referenced
users = Counter(w["user_id"] for w in W.values())
uid, cnt = users.most_common(1)[0]
P(f"  Cross-check from this copy: the user with most requests is {uid} with {cnt} requests (report: 436); tenant B has "
  f"{sum(w['tenant'] == 'B' for w in W.values())} requests (report: 2000).")
RAW = raw_exports("main")
PL = {rid: {(e, i): p for e, i, p in content_elements(sp)} for rid, (sp, _) in RAW.items()}
# every blob id referenced by a surviving request, in any arm and tier whose records are in this copy
P("  Content columns recomputed for the user condition (blob = plaintext + 28; a blob is kept when a surviving request of any arm")
P("  whose records are in this copy references the same id). Record bytes removed are not recomputed: the redacted records are in")
P("  the erased copy, which is not here.")
surv_ids = set()
for arm_dir in sorted(glob.glob(f"{RUN}/records/*")):
    arm = os.path.basename(arm_dir)
    for tdir in sorted(glob.glob(arm_dir + "/*/")):
        for f in glob.glob(tdir + "*.jsonl"):
            for rec in jl(f):
                rid = rec.get("resource", {}).get("lineage.request.id") or rec.get("correlation_id")
                if rid is None or W[rid]["user_id"] == uid:
                    continue
                for c in rec.get("content", []):
                    surv_ids.add((W[rid]["tenant"], c["id"]))
P(f"  {'tier':8} {'records':>8} {'content refs':>13} {'removed (mine)':>15} {'removed (run)':>14} {'kept (mine)':>12} {'kept (run)':>11}")
run = {(r["condition"], r["tier"]): r for r in T}
for t in TIERS:
    R = records("main", t)
    refs = 0
    rem, kept = {}, {}
    nrec = 0
    for rid, (rec, line) in R.items():
        if W[rid]["user_id"] != uid:
            continue
        nrec += 1
        for c in rec.get("content", []):
            refs += 1
            key = (W[rid]["tenant"], c["id"])
            size = len(PL[rid][(c["element"], c["index"])]) + BLOB_ENVELOPE
            (kept if key in surv_ids else rem)[key] = size
    r = run[("user", t)]
    P(f"  {t:8} {nrec:8d} {refs:13d} {sum(rem.values()):15d} {r['content_bytes_removed']:>14} {sum(kept.values()):12d} {r['content_bytes_kept_shared']:>11}")
P("  Bytes per erased request, user condition (run's table / 436): " + ", ".join(
    f"{t} {(int(run[('user', t)]['record_bytes_removed']) + int(run[('user', t)]['content_bytes_removed']))/436:.0f}" for t in TIERS))

# ---------------------------------------------------------------- C6
P("\nC6. Which figures share a replay. From the replay rows themselves (shared_from, generated_by_task): per arm and tier, model calls")
P("generated for that arm and tier by a model call of its own, and calls whose output was copied from another arm or tier with the")
P("same share key (model revision, decoding, seed, layout, GPU class, prompt digest).")
P(f"  {'arm/tier':28} {'requests':>8} {'calls':>6} {'own generation':>15} {'copied':>7}  copied from")
for arm in sorted(os.path.basename(p) for p in glob.glob(f"{RUN}/replay/*")):
    for tdir in sorted(glob.glob(f"{RUN}/replay/{arm}/*/")):
        tier = os.path.basename(tdir.rstrip("/"))
        c = Counter()
        reqs = set()
        calls = 0
        for f in glob.glob(tdir + "*.jsonl"):
            for r in jl(f):
                reqs.add(r["request_id"])
                if r["output_text"] is None and r["status"] != "ok":
                    c["(no generation: " + r["status"] + ")"] += 1
                    continue
                calls += 1
                c[r["shared_from"] or "own"] += 1
        own = c.pop("own", 0)
        P(f"  {arm+'/'+tier:28} {len(reqs):8d} {calls:6d} {own:15d} {sum(v for k, v in c.items() if not k.startswith('(')):7d}  " +
          ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
P("  Consequences for the paper's captions: (a) every 4,000-of-4,000 figure of the main arm on T0u+t, T1 and T2 is the T0u replay plus")
P("  the 265 tool-live answers regenerated once for T0u+t; (b) every P4 cell reuses main/t0u, main/t0u+t or f_model/t0u; (c) the three")
P("  F-corpus levels share one generation per unchanged prompt; (d) each T1 figure of P5b reuses that arm's T0u replay.")

# ---------------------------------------------------------------- C7
P("\nC7. Results added after seeing data, which PRE section 5 requires to be labelled exploratory. Recomputed here so the label")
P("sits beside a number:")
for arm in ("seqref", "seqref_real", "seqref_real_nopc"):
    cap, rep = cap_of(arm), replay(arm, "t1")
    pairs = defaultdict(lambda: [0, 0])
    for rid, r in rep.items():
        k = (cap[rid][0]["task_id"], r[0]["task_id"])
        pairs[k][1] += 1
        pairs[k][0] += eq(r[-1]["output_text"], cap[rid][-1]["output_text"])
    P(f"  [exploratory] {arm}/t1, default mode, one in flight: container pairs (capture, replay) " +
      ", ".join(f"{k}/{n}" for k, n in sorted(pairs.values(), reverse=True)) + f"; exact pairs {sum(k == n for k, n in pairs.values())} of {len(pairs)}")
tot = 0
for arm in ("seqref", "seqref_real", "seqref_real_nopc"):
    cap, rep = cap_of(arm), replay(arm, "t1")
    pairs = defaultdict(lambda: [0, 0])
    for rid, r in rep.items():
        k = (cap[rid][0]["task_id"], r[0]["task_id"])
        pairs[k][1] += 1; pairs[k][0] += eq(r[-1]["output_text"], cap[rid][-1]["output_text"])
    tot += sum(k == n for k, n in pairs.values())
P(f"  [exploratory] exact same-order default-mode container pairs: {tot} of 12 (the '8 of 12' of the audit)")
P("  [exploratory] hardware per-stratum pattern (f_hardware plain 0.200, retrieval 0.720, guardrail 0.340): out/b06_drift.txt")
P("  [exploratory] every analysis in EXTRA_ANALYSES_A.md and EXTRA_ANALYSES_B.md, including compressed sizes, the T1 decomposition,")
P("  the completed record, the tool-kind split by mutated row, and conditional-on-PR figures.")
P("  [exploratory] the audit's 24-request trace and its compiled-artifact-size predictor: not recomputed here (audit only).")
P("  Pre-registered and therefore not exploratory: the called / not-called split of tool strata (A8(3), A11 D2), the random-pair null (PRE section 4, Metrics), the order control (A12 D1).")
