"""B3 (post hoc, not pre-registered): the metadata record completed with the replay conditions
it lacks, re-projected offline, with new byte figures. Main arm, n = 4,000.

Step 1 lists, from the stored T0 records themselves, which of the listed conditions the record holds.
Step 2 takes the value of every missing condition from the run's own engine records:
   sidecars/engine.<task>.<k>.json   engine name, vllm_version, batch_invariant_actual, prefix_caching_from_log, gpu
   sidecars/engine.<task>.<k>.log    the engine's warning line naming the generation_config.json defaults it applied
   raw/main/<shard>.engine.<task>.json  in_flight, layout, decoding sent by the client
   Two conditions are in no file of the run (the application / parser version and the chat-template
   digest). They are added with placeholders of the right length, and flagged as placeholders.
Step 3 adds them as attributes in the record's own style and re-measures: canonical JSON bytes exactly
   (re-serialised), OTLP protobuf bytes by the wire-format size function of b_common.py, which reproduces the Go
   processor's measured size on all 36,000 stored records (b00_verify.py), so the estimate is exact
   up to the encoding choice of the new attributes (stated below).
"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b03_completed_record")
RAW = raw_exports("main")
R = {t: records("main", t) for t in ("t0", "t0u", "t0u+t", "t2")}
rids = sorted(R["t0"])
B = {(r["tier"], r["request_id"]): r for r in scores("bytes_main")}

# ---------------------------------------------------------------- 1. what the record holds
res_keys, span_keys = Counter(), Counter()
for rid in rids:
    rec = R["t0"][rid][0]
    res_keys.update(rec["resource"].keys())
    for s in rec["spans"]:
        if s["attributes"].get("gen_ai.operation.name") == "chat":
            span_keys.update(s["attributes"].keys())
n_chat = span_keys["gen_ai.operation.name"]
P("1. Attributes present in the stored T0 records (4,000 records, %d chat spans)" % n_chat)
P("   resource:", ", ".join(f"{k} ({v})" for k, v in sorted(res_keys.items())))
P("   chat span:", ", ".join(f"{k} ({v})" for k, v in sorted(span_keys.items())))
ex = R["t0"][rids[0]][0]
want = [
    ("engine name", None, "missing"),
    ("engine version", None, "missing"),
    ("serving mode (batch-invariant flag)", "lineage.engine.batch_invariant", "held (resource)"),
    ("in-flight setting", "lineage.engine.layout", "held only as a harness code ('c' = batch-invariant, 16 in flight; the number is not in the record)"),
    ("prefix-cache flag", None, "missing"),
    ("temperature", "gen_ai.request.temperature", "held (chat span, value the client sent)"),
    ("top_p", "gen_ai.request.top_p", "held (chat span, value the client sent)"),
    ("max_tokens", "gen_ai.request.max_tokens", "held (chat span)"),
    ("seed", "gen_ai.request.seed", "held (chat span)"),
    ("repetition_penalty (applied by the engine from generation_config.json)", None, "missing"),
    ("top_k (applied by the engine from generation_config.json)", None, "missing"),
    ("GPU class", "lineage.hardware.gpu_class", "held (resource)"),
    ("GPU driver version", "lineage.hardware.driver", "held (resource)"),
    ("model revision", "lineage.model.revision", "held (resource)"),
    ("parser / template-engine (application) version", None, "missing, and in no file of the run"),
    ("chat-template digest", None, "missing, and in no file of the run"),
]
for name, key, status in want:
    val = ""
    if key:
        val = ex["resource"].get(key, ex["spans"][0]["attributes"].get(key))
        val = f"  [{key} = {json.dumps(val)}]"
    P(f"   - {name}: {status}{val}")

# ---------------------------------------------------------------- 2. actual values from the engine records
eng = {}
for f in glob.glob(f"{RUN}/sidecars/engine.*.json"):
    e = json.load(open(f))
    log = open(f[:-5] + ".log", encoding="utf-8", errors="replace").read()
    m = re.search(r"overridden by the model's `generation_config.json`: `(\{[^`]*\})`", log)
    e["_gen_defaults"] = json.loads(m.group(1).replace("'", '"')) if m else None
    eng[e["record_name"]] = e
task = {}
for f in glob.glob(f"{RUN}/raw/main/*.engine.*.json"):
    s = json.load(open(f))
    recs = [eng[n] for n in s["engine"]["engine_records"]]
    assert len(recs) == 1
    task[s["task_id"]] = (s, recs[0])
vals = Counter()
for tid, (s, e) in task.items():
    vals[(e["engine"], e["vllm_version"], e["batch_invariant_actual"], s["in_flight"], e["prefix_caching_from_log"],
          json.dumps(e["_gen_defaults"], sort_keys=True), json.dumps(s["decoding"], sort_keys=True), e["gpu"]["name"], e["gpu"]["driver"])] += 1
P("\n2. Values in the engine records of the main capture (one line per distinct combination; count = capture containers; 8 shards ran in these)")
for k, v in vals.items():
    P(f"   {v} containers: engine {k[0]} {k[1]}; batch_invariant_actual {k[2]}; in_flight {k[3]}; prefix caching (from log) {k[4]};")
    P(f"      generation_config.json defaults applied by the engine {k[5]}; decoding sent by the client {k[6]} plus max_tokens and seed per request;")
    P(f"      GPU {k[7]}, driver {k[8]}")
P("   Effective decoding of a main-arm call therefore: temperature 0.0, top_p 1.0, max_tokens 256, seed as sent (client values")
P("   override the defaults); top_k 20 and repetition_penalty 1.1 from the model's generation_config.json (the client sent neither).")
P("   Not in any file of this copy of the run: a version of the harness code that assembles prompts and parses tool calls")
P("   (sidecars give only python 3.11.12 and the vLLM version), the transformers / jinja2 versions, and the chat template or its digest.")

PLACE_APP = "0" * 40      # a git commit id: 40 hex characters (placeholder, value unknown)
PLACE_TPL = "0" * 64      # a SHA-256: 64 hex characters (placeholder, value unknown)


def complete(rec, variant):
    rec = json.loads(json.dumps(rec))
    s, e = task[rec["resource"]["lineage.capture.task_id"]]
    r = rec["resource"]
    r["lineage.engine.name"] = e["engine"]
    r["lineage.engine.version"] = e["vllm_version"]
    r["lineage.engine.in_flight"] = s["in_flight"]
    r["lineage.engine.prefix_caching"] = bool(e["prefix_caching_from_log"])
    r["lineage.app.version"] = PLACE_APP
    r["lineage.prompt.chat_template.sha256"] = PLACE_TPL
    d = e["_gen_defaults"]
    for sp in rec["spans"]:
        a = sp["attributes"]
        if a.get("gen_ai.operation.name") != "chat":
            continue
        a["gen_ai.request.top_k"] = int(d["top_k"])                       # registry name, type int
        a["lineage.request.repetition_penalty"] = float(d["repetition_penalty"])   # no registry name exists
        if variant == "explicit":                                          # also restate the four values the client sent,
            a["lineage.decoding.effective"] = True                         # marked as the values the engine applied
    return rec


def stats(v):
    v = sorted(v)
    return f"mean {sum(v)/len(v):7.1f}  median {statistics.median(v):7.1f}  p99 {pct(v, .99):5d}  max {v[-1]:5d}"


P("\n3. Re-projection. Added attributes (record's own style):")
P("   resource (once per request): lineage.engine.name, lineage.engine.version, lineage.engine.in_flight (int),")
P("     lineage.engine.prefix_caching (bool), lineage.app.version (40-hex placeholder), lineage.prompt.chat_template.sha256 (64-hex placeholder)")
P("   each chat span: gen_ai.request.top_k (int, the registry's name), lineage.request.repetition_penalty (double)")
ex2 = complete(R["t0"][rids[0]][0], "min")
P("   example resource after completion:", canon(ex2["resource"]).decode())
res = {}
for t in ("t0", "t0u", "t0u+t", "t2"):
    j0, j1, o0, o1, blob = [], [], [], [], []
    for rid in rids:
        rec, line = R[t][rid]
        new = complete(rec, "min")
        j0.append(len(line)); j1.append(len(canon(new)))
        o0.append(otlp_size(rec, RAW[rid][1])); o1.append(otlp_size(new, RAW[rid][1]))
        blob.append(int(B[(t, rid)]["content_blob_bytes"]))
        assert o0[-1] == int(B[(t, rid)]["otlp_proto_bytes"])
    res[t] = (j0, j1, o0, o1, blob)
    add_j = [b - a for a, b in zip(j0, j1)]; add_o = [b - a for a, b in zip(o0, o1)]
    P(f"\n   tier {t} (n = {len(rids)})")
    P(f"     canonical JSON record: before {stats(j0)}")
    P(f"                            after  {stats(j1)}")
    P(f"       added per request: mean {sum(add_j)/len(add_j):.1f}, by number of model calls: " +
      ", ".join(f"{k} bytes x {v} requests" for k, v in sorted(Counter(add_j).items())))
    P(f"     OTLP protobuf:         before {stats(o0)}")
    P(f"                            after  {stats(o1)}")
    P(f"       added per request: mean {sum(add_o)/len(add_o):.1f}, " + ", ".join(f"{k} x {v}" for k, v in sorted(Counter(add_o).items())))
    st0 = [a + b for a, b in zip(j0, blob)]; st1 = [a + b for a, b in zip(j1, blob)]
    P(f"     stored (record + blobs): before {stats(st0)}")
    P(f"                              after  {stats(st1)}")

m = lambda v: sum(v) / len(v)
t0_j, t0_o = m(res["t0"][1]), m(res["t0"][3])
tt = m([a + b for a, b in zip(res["t0u+t"][1], res["t0u+t"][4])])
t2_old = m(res["t2"][0]); t2_new = m(res["t2"][1])
P("\n4. Corrected headline figures (mean bytes per request, n = 4,000)")
P(f"   T0 canonical JSON:   {m(res['t0'][0]):.1f} -> {t0_j:.1f}   (+{t0_j - m(res['t0'][0]):.1f})")
P(f"   T0 OTLP protobuf:    {m(res['t0'][2]):.1f} -> {t0_o:.1f}   (+{t0_o - m(res['t0'][2]):.1f})")
P(f"   T0u+t stored:        {m([a+b for a,b in zip(res['t0u+t'][0],res['t0u+t'][4])]):.1f} -> {tt:.1f}")
P(f"   T2 stored:           {t2_old:.1f} as measured; {t2_new:.1f} if T2 carries the same added attributes")
P(f"   ratio T0u+t / T2:    0.488 as reported; {tt/t2_old:.3f} against T2 as measured; {tt/t2_new:.3f} with both completed (the like-for-like figure)")
P(f"   T0 at most 4,096 bytes: canonical JSON mean {t0_j:.1f} yes, p99 {pct(sorted(res['t0'][1]), .99)}, max {max(res['t0'][1])}; "
  f"OTLP mean {t0_o:.1f} yes, p99 {pct(sorted(res['t0'][3]), .99)}, max {max(res['t0'][3])}; "
  f"records over 4,096: JSON {sum(x > 4096 for x in res['t0'][1])}, OTLP {sum(x > 4096 for x in res['t0'][3])} of 4,000")

# explicit variant: per chat span restate nothing new but mark; and a fuller upper bound with engine flags as text
P("\n5. Sensitivity. If the two placeholder fields are left out (only values the run actually recorded):")
j = []
for rid in rids:
    new = complete(R["t0"][rid][0], "min")
    del new["resource"]["lineage.app.version"], new["resource"]["lineage.prompt.chat_template.sha256"]
    j.append(len(canon(new)))
P(f"   T0 canonical JSON mean {m(j):.1f} (+{m(j) - m(res['t0'][0]):.1f})")
P("   If the record also restated, per chat span, that the four client-sent values are the effective ones (one boolean")
P("   attribute lineage.decoding.effective = true):")
j = [len(canon(complete(R["t0"][rid][0], "explicit"))) for rid in rids]
P(f"   T0 canonical JSON mean {m(j):.1f} (+{m(j) - m(res['t0'][0]):.1f})")

# M-real, same completion (repetition_penalty differs)
task_real = {}
for f in glob.glob(f"{RUN}/raw/main_real/*.engine.*.json"):
    s = json.load(open(f))
    task_real[s["task_id"]] = (s, eng[s["engine"]["engine_records"][0]])
task.update(task_real)
Rr = records("main_real", "t0")
j0 = [len(l) for _, l in Rr.values()]; j1 = [len(canon(complete(r, "min"))) for r, _ in Rr.values()]
d = {json.dumps(e["_gen_defaults"], sort_keys=True) for _, e in task_real.values()}
P(f"\n6. M-real (main_real, n = {len(Rr)}): engine defaults {d}; T0 canonical JSON mean {m(j0):.1f} -> {m(j1):.1f}")
