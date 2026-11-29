"""B0 (post hoc, not pre-registered): check the reading of the data before any new number.
1. Reproduce figures of ANALYSIS_REPORT.txt from raw/, replay/, records/ and scores/.
2. Check that the re-derivation of content plaintext matches every sha256 the stored records hold,
   and that plaintext + 28 bytes reproduces the stored blob sizes of the bytes CSV.
3. Check the protobuf size estimator against the measured otlp_proto_bytes of the Go processor.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b00_verify")
W = workload()
ok_all = []


def chk(name, got, want):
    ok = got == want
    ok_all.append(ok)
    P("PASS" if ok else "FAIL", name, "| got", got, "| report", want)


# ---- 1. report figures
B = scores("bytes_main")
by_tier = defaultdict(list)
for r in B:
    by_tier[r["tier"]].append(r)
stored = {t: [int(r["record_bytes"]) + int(r["content_blob_bytes"]) for r in by_tier[t]] for t in TIERS}
recs0 = records("main", "t0")
chk("T0 canonical JSON mean from the record files (1678.2), n", (round(sum(len(b) for _, b in recs0.values()) / len(recs0), 1), len(recs0)), (1678.2, 4000))
chk("t0u+t stored mean (2075.5)", round(sum(stored["t0u+t"]) / 4000, 1), 2075.5)
chk("T2 stored mean (4252.9, the 4253 headline)", round(sum(stored["t2"]) / 4000, 1), 4252.9)
chk("T1 stored mean (5455.8)", round(sum(stored["t1"]) / 4000, 1), 5455.8)
chk("headline ratio t0u+t / T2 (0.488)", round(sum(stored["t0u+t"]) / sum(stored["t2"]), 3), 0.488)
chk("T0 OTLP protobuf mean (1797.0)", round(sum(int(r["otlp_proto_bytes"]) for r in by_tier["t0"]) / 4000, 1), 1797.0)
ft = sum(int(r["record_free_text_bytes"]) for r in by_tier["t0"])
idn = sum(int(r["record_ident_num_bytes"]) for r in by_tier["t0"])
chk("T0 free-text share of leaf bytes (0.072)", round(ft / (ft + idn), 3), 0.072)

cap = capture("main")


def arm_rate(arm, tier, stratum=None, cap_rows=cap):
    rep = replay(arm, tier)
    kp = ko = n = 0
    for rid, r in rep.items():
        if stratum and W[rid]["stratum"] != stratum:
            continue
        n += 1
        kp += prompt_match(cap_rows[rid], r)
        ko += eq(r[-1]["output_text"], cap_rows[rid][-1]["output_text"])
    return kp, ko, n


chk("tool_live T0u PR, OR-exact, n (0.338 = 135/400)", arm_rate("main", "t0u", "tool_live"), (135, 135, 400))
chk("main T0u all (0.934 = 3735/4000)", arm_rate("main", "t0u"), (3735, 3735, 4000))
chk("f_corpus T0u PR, OR-exact (0.839, 0.871)", arm_rate("f_corpus", "t0u"), (839, 871, 1000))
chk("f_hardware T0u PR, OR-exact (0.927, 0.454)", arm_rate("f_hardware", "t0u"), (927, 454, 1000))
chk("f_model T0u PR, OR-exact (0.909, 0.022)", arm_rate("f_model", "t0u"), (909, 22, 1000))
chk("f_corpus T0u@e05 / @e20 PR (0.881, 0.773)", (arm_rate("f_corpus", "t0u@e05")[0], arm_rate("f_corpus", "t0u@e20")[0]), (881, 773))
gd = Counter(c[-1]["guardrail_decision"] for rid, c in cap.items() if W[rid]["stratum"] == "guardrail")
chk("guardrail stratum M-det decisions at capture (audit F2: 88 allow, 135 block, 177 rewrite)",
    (gd["allow"], gd["block"], gd["rewrite"]), (88, 135, 177))
M = [r for r in scores("main") if r["tier"] == "t0u" and r["stratum"] == "tool_live"]
chk("tool_live T0u OR-sem 0.80/0.90/0.95 (0.975, 0.790, 0.605)",
    tuple(round(sum(float(r["cos"]) >= t for r in M) / len(M), 3) for t in (0.80, 0.90, 0.95)), (0.975, 0.790, 0.605))

# ---- 2. content plaintext against the stored records
RAW = raw_exports("main")
bad = n_ref = 0
blob_diff = 0
t1 = records("main", "t1")
csv_blob = {(r["tier"], r["request_id"]): int(r["content_blob_bytes"]) for r in B}
for rid, (rec, _) in t1.items():
    mine = content_elements(RAW[rid][0])
    refs = rec.get("content", [])
    if [(e, i, sha(p)) for e, i, p in mine] != [(c["element"], c["index"], c["sha256"]) for c in refs]:
        bad += 1
    n_ref += len(refs)
    sizes = {}
    for (e, i, p), c in zip(mine, refs):
        sizes[c["id"]] = len(p) + BLOB_ENVELOPE
    if sum(sizes.values()) != csv_blob[("t1", rid)]:
        blob_diff += 1
chk("T1 records whose references (element, index, sha256) differ from the re-derived plaintext", bad, 0)
chk("T1 requests whose blob bytes (plaintext + 28 per distinct id) differ from the bytes CSV", blob_diff, 0)
P(f"     ({n_ref} references checked over {len(t1)} T1 records)")
for t in ("t0u", "t0u+t", "t0u+vpt"):
    d = 0
    for rid, (rec, _) in records("main", t).items():
        mine = {(e, i): p for e, i, p in content_elements(RAW[rid][0])}
        s = {c["id"]: len(mine[(c["element"], c["index"])]) + BLOB_ENVELOPE for c in rec.get("content", [])}
        d += sum(s.values()) != csv_blob[(t, rid)]
    chk(f"{t}: requests whose blob bytes differ from the bytes CSV", d, 0)

# ---- 3. protobuf estimator against the Go processor's measured sizes
go = {(r["tier"], r["request_id"]): int(r["otlp_proto_bytes"]) for r in B}
for t in TIERS:
    diffs = Counter()
    for rid, (rec, _) in records("main", t).items():
        diffs[otlp_size(rec, RAW[rid][1]) - go[(t, rid)]] += 1
    chk(f"OTLP estimator, tier {t}: records where estimate != measured", sum(v for k, v in diffs.items() if k != 0), 0)
    if any(k != 0 for k in diffs):
        P("     difference histogram (estimate - measured):", dict(diffs.most_common(6)))
P(f"\n{sum(ok_all)} of {len(ok_all)} checks passed")
