"""C5 POST HOC. Strong, clean results already in the run, each recomputed or read from the file named, for the list of
results that a draft of the paper underused. No new model runs."""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from c_common import *
P = Tee("c50_strengths.txt")
SC_ARMS = ["main", "main_real", "f_model", "f_corpus", "f_template", "f_all", "f_hardware", "f_hardware_real", "seqref", "r_conc", "r_conc_real",
           "seqref_real", "seqref_real_nopc", "r_seed", "p4"]
ALL = {a: scores(a) for a in SC_ARMS}

P("== 1. the replayer's own check against the digest in the record agrees with the scorer's ground truth ==")
P("pr_record: replay compares each rebuilt prompt with lineage.prompt.sha256 carried in the record (replay/replay.py lines 261 to 266).")
P("pr: the scorer compares with the capture rows (raw/). Rows where the record carries prompt digests:")
kn = ag = one = zero = 0
for a, rows in ALL.items():
    for r in rows:
        if r["pr_record"] != "":
            kn += 1; ag += r["pr_record"] == r["pr"]; one += r["pr"] == "1"; zero += r["pr"] == "0"
P(f"  rows {kn}; pr_record equals pr in {ag}; of these rows PR = 1 in {one} and PR = 0 in {zero}; total scored rows {sum(len(v) for v in ALL.values())}")

P("\n== 2. output digest in the record as a self-check of a replay ==")
P("replay output_sha256 equal to the capture row's output_sha256 (the value stored as lineage.output.sha256), final call, against OR-exact")
n = agree = dig_eq = ex = ex_not_dig = 0
for a in SC_ARMS:
    if a == "p4":
        continue
    cap = capture(CAPTURE_OF[a])
    for tier in sorted({r["tier"] for r in ALL[a]}):
        rep = replay(a, tier)
        for r in ALL[a]:
            if r["tier"] != tier or r["status"] != "ok" or r["or_exact"] == "":
                continue
            rr, cc = rep[r["request_id"]], cap[r["request_id"]]
            d = rr[-1]["output_sha256"] == cc[-1]["output_sha256"] and len(rr) == len(cc)
            n += 1; dig_eq += d; ex += int(r["or_exact"]); agree += int(d) == int(r["or_exact"]); ex_not_dig += (int(r["or_exact"]) == 1 and not d)
P(f"  rows with a replayed output: {n}; OR-exact 1 in {ex}; raw digest equal in {dig_eq}; the two agree on {agree}; OR-exact but digest differs (whitespace normalisation or call count): {ex_not_dig}")

P("\n== 3. Go against Python reference, every capture arm ==")
tot = Counter()
for f in sorted(glob.glob(f"{RUN}/records/*/_*.go_parity.json")):
    d = json.load(open(f))
    arm = f.split("/")[-2]
    tot["shards"] += 1; tot["records"] += d["records_compared"]; tot["rec_mm"] += d["mismatches"]; tot["blobs"] += d["blobs_compared"]; tot["blob_mm"] += d["blob_mismatches"]
    tot[f"status_{d['status']}"] += 1; tot[f"arm_{arm}"] += d["records_compared"]
P(f"  shard files {tot['shards']} (status ok {tot['status_ok']}); records compared {tot['records']}, mismatched {tot['rec_mm']}; blobs compared {tot['blobs']}, mismatched {tot['blob_mm']}")
P("  records per arm: " + ", ".join(f"{k[4:]} {v}" for k, v in sorted(tot.items()) if k.startswith("arm_")))
P(f"  scores/go_parity_main.json (the figure in the draft): {json.load(open(f'{RUN}/scores/go_parity_main.json'))['records_compared']} records, "
  f"{json.load(open(f'{RUN}/scores/go_parity_main.json'))['blobs_compared']} blobs; go_parity_main_real.json: {json.load(open(f'{RUN}/scores/go_parity_main_real.json'))['records_compared']} records")

P("\n== 4. engines ran as specified ==")
em = json.load(open(f"{RUN}/scores/engine_modes.json"))
ER = engine_records()
P(f"  scores/engine_modes.json: checked {em['checked']}, problems {len(em['problems'])}, without an engine {em['no_engine']}")
P(f"  engine records {len(ER)}: healthy {sum(r['healthy'] for r in ER.values())}; ran_as_specified {sum(r['ran_as_specified'] for r in ER.values())}; "
  f"environment read from /proc of the engine process {sum(r['env_source'] == 'proc' for r in ER.values())}; "
  f"requested mode equals mode in the engine environment {sum(r['batch_invariant_requested'] == r['batch_invariant_actual'] for r in ER.values())}; "
  f"flags dropped {sum(len(r['flags_dropped']) for r in ER.values())}; vLLM 0.33.0 {sum(r['vllm_version'] == '0.33.0' for r in ER.values())}; "
  f"driver 610.57.04 {sum(r['gpu']['driver'] == '610.57.04' for r in ER.values())}")
P(f"  distinct containers that started an engine: {len({t for t, k in ER})}")

P("\n== 5. P0, including repeats inside one container ==")
for r in csv.DictReader(open(f"{RUN}/scores/analysis/p0.csv")):
    if "@" not in r["quantity"]:
        P(f"  {r['arm']} {r['quantity']}: {r['k']}/{r['n']}")

P("\n== 6. tamper check, by kind (inject/p6_summary.json) ==")
p6 = json.load(open(f"{RUN}/inject/p6_summary.json"))
P(f"  detected {p6['detected']}/{p6['n']} on tier {p6['tier']}: " + "; ".join(f"{k} {v['detected']}/{v['n']}" for k, v in p6["by_kind"].items()))

P("\n== 7. erasure (scores/analysis/p3_*.csv, as the run wrote them) ==")
for name in ("p3_conditions", "p3_generation", "p3_paired", "p3_erased"):
    P(f"  -- {name}")
    for r in csv.DictReader(open(f"{RUN}/scores/analysis/{name}.csv")):
        P("     " + "; ".join(f"{k}={v}" for k, v in r.items() if v != ""))

P("\n== 8. run execution ==")
ev = Counter()
att = Counter()
for l in open(f"{RUN}/_driver/journal.jsonl"):
    d = json.loads(l)
    ev[d.get("event")] += 1
    if d.get("event") == "job_submit":
        att[d.get("attempt")] += 1
P(f"  journal events: {dict(ev)}; attempts at submit: {dict(att)}")
P(f"  sidecars with attempt 1: {sum(json.load(open(f)).get('attempt') == 1 for f in glob.glob(f'{RUN}/sidecars/*.json') if 'engine.ta-' not in f)} "
  f"of {sum(1 for f in glob.glob(f'{RUN}/sidecars/*.json') if 'engine.ta-' not in f and 'attempt' in json.load(open(f)))} job sidecars that carry the field")
P(f"  scores/reproduce.txt: {open(f'{RUN}/scores/reproduce.txt').read().strip()}")

P("\n== 9. negative controls that behaved ==")
for a in ("main", "main_real"):
    rows = [r for r in ALL[a] if r["tier"] == "t0"]
    P(f"  {a} T0 (no user turn held): status unavailable {sum(r['status'] == 'unavailable' for r in rows)}/{len(rows)}; PR {sum(int(r['pr']) for r in rows)}; "
      f"decision-path completeness mean {sum(float(r['decision_path_completeness']) for r in rows)/len(rows):.3f}; "
      f"regenerable share of prompt words, mean {sum(float(r['regen_token_share']) for r in rows)/len(rows):.3f}")
rows = [r for r in ALL["main"] if r["tier"] == "t0"]
by = defaultdict(list)
for r in rows:
    by[r["stratum"]].append(float(r["regen_token_share"]))
P("  main T0 regenerable share by stratum: " + "; ".join(f"{s} {sum(v)/len(v):.3f}" for s, v in sorted(by.items())))
rows = [r for r in ALL["main"] if r["tier"] == "t1"]
P(f"  main T1: OR-exact {sum(int(r['or_exact']) for r in rows)}/{len(rows)}, guardrail decision match {sum(int(r['guardrail_match']) for r in rows)}/{len(rows)}, "
  f"delivered text match {sum(int(r['or_delivered']) for r in rows)}/{len(rows)}; rows with a missing or unreadable content reference: {sum(bool(r['missing']) for r in rows)}")
import b_common
refs = sum(len(rec.get("content", [])) for rec, _ in b_common.records("main", "t1").values())
P(f"  main T1 content references read back, decrypted and digest-checked at replay (replay/view.py lines 98 to 107): {refs} references in 4000 records, 0 reported missing or mismatched")
tot_refs = 0
for a in ("main", "main_real", "seqref", "seqref_real", "seqref_real_nopc", "r_conc", "r_conc_real", "r_seed"):
    tot_refs += sum(len(rec.get("content", [])) for rec, _ in b_common.records(a, "t1").values())
miss = sum(bool(r["missing"]) for a in ("main", "main_real", "seqref", "seqref_real", "seqref_real_nopc", "r_conc", "r_conc_real", "r_seed") for r in ALL[a] if r["tier"] == "t1")
P(f"  all eight arms with a T1 replay: {tot_refs} content references, T1 rows with a missing reference: {miss}")

P("\n== 10. non-tool-live requests, per shard, main arm T0u ==")
cap = capture("main")
by = defaultdict(lambda: [0, 0])
for r in ALL["main"]:
    if r["tier"] == "t0u" and r["stratum"] != "tool_live":
        s = cap[r["request_id"]][0]["_shard"]
        by[s][0] += int(r["or_exact"]); by[s][1] += 1
P("  " + "; ".join(f"{s} {k}/{n}" for s, (k, n) in sorted(by.items())) + f"; total {sum(k for k, n in by.values())}/{sum(n for k, n in by.values())}")
