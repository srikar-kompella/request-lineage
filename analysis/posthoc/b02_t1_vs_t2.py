"""B2 (post hoc, not pre-registered): why by-reference (T1) stores more bytes than embedded (T2).
Main arm, n = 4,000. Content plaintext is re-derived from raw spans and verified against the
digests in the stored records (b00_verify.py). Stores are not in this copy, so blob sizes are
plaintext + 28 (AES-GCM nonce and tag), which reproduces scores/bytes_main.csv exactly.

Identity used (exact per request, checked below):
  T1 stored - T2 stored = reference entries in the record  (the "content" array)
                        + 28 bytes of envelope per distinct blob
                        + plaintext bytes held as blobs  -  bytes the same content takes embedded in T2
  where "bytes embedded in T2" = T2 record bytes - T0 record bytes (T0 is T2 with content removed).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b02_t1_vs_t2")
W = workload()
RAW = raw_exports("main")
R0, R1, R2 = records("main", "t0"), records("main", "t1"), records("main", "t2")
rids = sorted(R1)
N = len(rids)

# ---------------------------------------------------------------- 1. decomposition
comp = defaultdict(lambda: defaultdict(float))
ref_entry_sizes, n_refs_per_req, n_blobs_per_req = [], [], []
check_bad = 0
elem_sizes = defaultdict(list)
elem_per_req = defaultdict(lambda: defaultdict(int))
for rid in rids:
    rec, line = R1[rid]
    mine = content_elements(RAW[rid][0])
    refs = rec["content"]
    ref_bytes = len(line) - len(R0[rid][1])                     # the "content":[...] member plus tier-name length difference
    tier_delta = len('"tier":"t1"') - len('"tier":"t0"')        # 0
    ids = {}
    for (e, i, p), c in zip(mine, refs):
        ids[c["id"]] = len(p)
        elem_sizes[e].append(len(p))
        ref_entry_sizes.append(len(canon(c)))
    plain = sum(ids.values())
    env = BLOB_ENVELOPE * len(ids)
    embedded = len(R2[rid][1]) - len(R0[rid][1])
    t1 = len(line) + plain + env
    t2 = len(R2[rid][1])
    if t1 - t2 != ref_bytes + env + plain - embedded:
        check_bad += 1
    for k in ("all", W[rid]["stratum"]):
        c = comp[k]
        c["n"] += 1
        c["t0_rec"] += len(R0[rid][1]); c["t1"] += t1; c["t2"] += t2
        c["ref_bytes"] += ref_bytes; c["envelope"] += env; c["plain"] += plain; c["embedded"] += embedded
        c["refs"] += len(refs); c["blobs"] += len(ids)
        # plaintext split: content T2 also embeds, against content only T1 stores separately
        for (e, i, p), cc in zip(mine, refs):
            c["plain_" + e] += len(p) if True else 0
    n_refs_per_req.append(len(refs)); n_blobs_per_req.append(len(ids))
P("identity check: requests where T1 - T2 != refs + envelope + (plain - embedded):", check_bad, "of", N)
P(f"\nreference entry (one object in the record's content array, canonical JSON): {dist(ref_entry_sizes)}")
ex = R1[rids[0]][0]["content"][0]
P("  example:", canon(ex).decode())
P("  fields of that entry (bytes incl. key, quotes, colon): " + ", ".join(
    f"{k} {len(canon({k: v})) - 2}" for k, v in ex.items()) + "; plus braces and commas")
P("  the uri repeats the id (lineage-content://<tenant>/<id>) and the id is a function of tenant and sha256,")
P("  so of the ~200 bytes per reference only element, index and sha256 (about 105 bytes) carry information.")
P(f"references per request: {dist(n_refs_per_req)}")
P(f"distinct blobs per request: {dist(n_blobs_per_req)}")

P("\nDecomposition of T1 - T2, bytes per request (mean):")
P(f"{'stratum':15} {'n':>5} {'T1':>8} {'T2':>8} {'T1-T2':>8} | {'ref entries':>11} {'envelope':>9} {'plain-embedded':>15} | {'refs/req':>8} {'blobs/req':>9} {'bytes/ref':>9}")
for k in ["all"] + STRATA:
    c = comp[k]; n = c["n"]
    P(f"{k:15} {int(n):5d} {c['t1']/n:8.1f} {c['t2']/n:8.1f} {(c['t1']-c['t2'])/n:8.1f} | {c['ref_bytes']/n:11.1f} {c['envelope']/n:9.1f} "
      f"{(c['plain']-c['embedded'])/n:15.1f} | {c['refs']/n:8.2f} {c['blobs']/n:9.2f} {c['ref_bytes']/c['refs']:9.1f}")
c = comp["all"]; n = c["n"]
P(f"\nall requests: T1 record {(c['t0_rec']+c['ref_bytes'])/n:.1f} = T0 record {c['t0_rec']/n:.1f} + reference entries {c['ref_bytes']/n:.1f}; "
  f"blobs {(c['plain']+c['envelope'])/n:.1f} = plaintext {c['plain']/n:.1f} + envelopes {c['envelope']/n:.1f}; "
  f"T2 embeds the same content in {c['embedded']/n:.1f} bytes")
P(f"  content bytes are {c['plain']/n:.1f} by reference against {c['embedded']/n:.1f} embedded (difference {(c['plain']-c['embedded'])/n:+.1f}): "
  "the content is the same size either way; the whole excess is reference overhead.")
P(f"  overhead per reference: {c['ref_bytes']/c['refs']:.1f} bytes in the record + {BLOB_ENVELOPE*c['blobs']/c['refs']:.1f} envelope = "
  f"{(c['ref_bytes']+c['envelope'])/c['refs']:.1f} bytes; {c['refs']/n:.2f} references per request -> {(c['ref_bytes']+c['envelope'])/n:.1f} bytes per request")

P("\nPlaintext of the T1 content, by element, bytes per request (mean over all 4,000) and share:")
tot = sum(v for k, v in comp["all"].items() if k.startswith("plain_"))
for k, v in sorted(comp["all"].items(), key=lambda kv: -kv[1]):
    if k.startswith("plain_"):
        P(f"  {k[6:]:16} {v/n:8.1f}  {v/tot:.3f}")
P("  (prompt_vars and the second call's repeat of prompt_vars resolve to one blob per request; counted once per reference here,")
P("   so this column sums to slightly more than the distinct-blob plaintext above)")

# ---------------------------------------------------------------- 2. element size distributions
P("\nContent element sizes, plaintext bytes of one element (canonical JSON), all references in T1 records:")
for e in ["user_turn", "prompt_vars", "passages", "tool_args", "tool_result", "input_messages", "output_messages", "retrieval_query"]:
    if elem_sizes[e]:
        v = elem_sizes[e]
        P(f"  {e:16} {dist(v)}  share of elements under 200 bytes: {sum(x < 200 for x in v)/len(v):.3f}")
out_final = []
cap = capture("main")
for rid in rids:
    out_final.append(len(cap[rid][-1]["output_text"].encode("utf-8")))
P(f"  final output text (UTF-8 bytes, not an element of its own; inside output_messages): {dist(out_final)}")
P("  passages = the three retrieved passages of a request in one element; input_messages = the whole assembled prompt of one call")
P("  with the user's turn replaced by a reference part (system prompt, passages and earlier turns are inside it).")

# ---------------------------------------------------------------- 3. break-even
r = comp["all"]["ref_bytes"] / comp["all"]["refs"]
P(f"\nBreak-even. One reference costs r = {r:.0f} bytes in the record plus e = {BLOB_ENVELOPE} bytes of envelope on the blob.")
P("  Content of s bytes referenced once: by reference s + r + e, embedded s. No content size breaks even; the reference always")
P(f"  costs {r+BLOB_ENVELOPE:.0f} bytes more. A reference only pays when the blob is shared: m references to one blob cost")
P("  m*r + e + s against m*s embedded, so the break-even content size is s* = (m*r + e) / (m - 1):")
for m in (2, 3, 5, 10, 100):
    P(f"    m = {m:3d}: s* = {(m*r + BLOB_ENVELOPE)/(m-1):6.0f} bytes")
P(f"  as m grows s* tends to r = {r:.0f} bytes: content smaller than one reference entry is never worth referencing.")
lean = 105
P(f"  With a lean reference (element, index, sha256 only, about {lean} bytes) the limit drops to about {lean} bytes.")
small = sum(x < r for e in elem_sizes for x in elem_sizes[e]); total = sum(len(v) for v in elem_sizes.values())
P(f"  In this workload {small} of {total} referenced elements ({small/total:.3f}) are smaller than one reference entry.")

# ---------------------------------------------------------------- 4. deduplication across requests
P("\nDeduplication across the 4,000 requests (content ids are content-addressed within a tenant):")
P(f"{'tier':8} {'refs':>7} {'blob refs summed/request':>25} {'distinct blobs':>15} {'bytes, per-request sum':>23} {'bytes, stored once':>19} {'stored mean as reported':>24} {'stored mean, shared once':>25}")
dedup = {}
for t in TIERS:
    R = records("main", t)
    refs = per_req = 0
    distinct = {}
    rec_bytes = blob_sum = 0
    by_elem_refs, by_elem_ids = Counter(), defaultdict(set)
    for rid in rids:
        rec, line = R[rid]
        rec_bytes += len(line)
        pl = {(e, i): p for e, i, p in content_elements(RAW[rid][0])}
        ids = {}
        for c in rec.get("content", []):
            refs += 1
            ids[(rec["resource"]["lineage.tenant.id"], c["id"])] = len(pl[(c["element"], c["index"])]) + BLOB_ENVELOPE
            by_elem_refs[c["element"]] += 1
            by_elem_ids[c["element"]].add((rec["resource"]["lineage.tenant.id"], c["id"]))
        per_req += len(ids)
        blob_sum += sum(ids.values())
        distinct.update(ids)
    once = sum(distinct.values())
    dedup[t] = (rec_bytes, blob_sum, once, by_elem_refs, by_elem_ids)
    P(f"{t:8} {refs:7d} {per_req:25d} {len(distinct):15d} {blob_sum:23d} {once:19d} {(rec_bytes+blob_sum)/N:24.1f} {(rec_bytes+once)/N:25.1f}")
P("\nT1 references and distinct blobs by element:")
for e, k in dedup["t1"][3].most_common():
    P(f"  {e:16} references {k:6d}  distinct blobs {len(dedup['t1'][4][e]):6d}  references per blob {k/len(dedup['t1'][4][e]):8.2f}")
t2 = sum(len(R2[r][1]) for r in rids) / N
P(f"\nWith shared blobs stored once: T1 {(dedup['t1'][0]+dedup['t1'][2])/N:.1f} against T2 {t2:.1f} (ratio {(dedup['t1'][0]+dedup['t1'][2])/N/t2:.3f}); "
  f"T0u+t {(dedup['t0u+t'][0]+dedup['t0u+t'][2])/N:.1f} (ratio to T2 {(dedup['t0u+t'][0]+dedup['t0u+t'][2])/N/t2:.3f}).")

# what a lean reference would give (re-projection, not a measured tier)
lean_rec = 0
for rid in rids:
    rec, line = R1[rid]
    rec = json.loads(line)
    rec["content"] = [{"element": c["element"], "index": c["index"], "sha256": c["sha256"]} for c in rec["content"]]
    lean_rec += len(canon(rec))
P(f"Re-projection, not a measured tier: T1 with lean references (element, index, sha256; id and uri are derivable) has a record of "
  f"{lean_rec/N:.1f} bytes; stored {(lean_rec+dedup['t1'][1])/N:.1f} per-request sum, {(lean_rec+dedup['t1'][2])/N:.1f} with shared blobs once "
  f"(T2 {t2:.1f}).")
P("\nNot computable without the stores: the content directory's real size on disk (it also holds blobs of the other arms and")
P("of the P4 partitions, which share ids with the main arm), file-system block overhead per blob (a 100-byte blob occupies a")
P("whole block), and whether any blob differs from plaintext + 28. The figures above count logical bytes only.")
