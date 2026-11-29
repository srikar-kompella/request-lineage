"""C2 companion, POST HOC. For the fields the stored record ALREADY holds, compare the value in the record of each request
(records/<capture arm>/t0/*.jsonl) with the condition the replay actually ran under (the replay engine's record and log, and the
replay row). This is a retrospective consistency check. It does not show that replay read the value from the record: the harness
code decides that (see EXTRA_ANALYSES_C.md, C2)."""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from c_common import *
import b_common
P = Tee("c20_record_vs_replay.txt")
F = engine_facts()
AT = EngineAt(F)
GEN = {}
for g in gens():
    if g["_src"] == "replay":
        k = (g["task_id"], g["share_key"])
        GEN[k] = min(GEN.get(k, 9e18), g["t_start"])
SFILES = side_files()

FIELDS = ["model repo", "model revision", "temperature", "top_p", "max_tokens", "seed", "batch-invariant flag", "GPU class", "driver"]
P("recorded value against the condition of the replay that generated the compared output; requests with a generated output")
P("arm | tier | requests | " + " | ".join(FIELDS) + " | record's layout code against replay in-flight (c=16, c1=1, a=1, d=16)")
INFL = {"a": 1, "c": 16, "c1": 1, "d": 16}
TOT = Counter()
for arm, tier in [(a, "t1") for a in T1_ARMS] + [(a, "t0u") for a in T0U_ONLY_ARMS]:
    recs = b_common.records(CAPTURE_OF[arm], "t0")
    rep = replay(arm, tier)
    eqc = Counter()
    n = 0
    for rid, rr in rep.items():
        if any(r["output_text"] is None for r in rr):
            continue
        r0 = rr[-1]
        t = r0["t_start"] if r0["shared_from"] is None else GEN[(r0["generated_by_task"], r0["share_key"])]
        e = F[AT(r0["generated_by_task"], r0["model_repo"], t)]
        rec = recs[rid][0]
        res = rec["resource"]
        c0 = next(s["attributes"] for s in rec["spans"] if s["attributes"].get("gen_ai.operation.name") == "chat")
        n += 1
        eqc["model repo"] += c0["gen_ai.request.model"] == e["model_repo"]
        eqc["model revision"] += res["lineage.model.revision"] == e["model_revision"]
        eqc["temperature"] += c0["gen_ai.request.temperature"] == r0["decoding"]["temperature"]
        eqc["top_p"] += c0["gen_ai.request.top_p"] == r0["decoding"]["top_p"]
        eqc["max_tokens"] += c0["gen_ai.request.max_tokens"] == r0["decoding"]["max_tokens"]
        eqc["seed"] += c0["gen_ai.request.seed"] == r0["seed"]
        eqc["batch-invariant flag"] += res["lineage.engine.batch_invariant"] == e["bi_actual"]
        eqc["GPU class"] += res["lineage.hardware.gpu_class"] in e["gpu_name"]
        eqc["driver"] += res["lineage.hardware.driver"] == e["driver"]
        win = {v.get("window") for (k, a, s, tk), v in SFILES.items() if k == "replay" and a == arm and tk == rr[0]["task_id"]}
        eqc["inflight"] += INFL[res["lineage.engine.layout"]] in win
    P(f"{arm} | {tier} | {n} | " + " | ".join(f"{eqc[f]}" for f in FIELDS) + f" | {eqc['inflight']}")
    for f in FIELDS + ["inflight"]:
        TOT[(f, "eq")] += eqc[f]
    TOT["n"] += n
P(f"\nall arms: requests {TOT['n']}; " + "; ".join(f"{f} equal {TOT[(f, 'eq')]}" for f in FIELDS + ["inflight"]))
