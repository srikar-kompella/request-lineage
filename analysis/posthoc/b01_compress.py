"""B1 (post hoc, not pre-registered): compressed sizes per tier, main arm, n = 4,000.

What is compressed:
  record   the canonical JSON record line as stored (records/main/<tier>/*.jsonl).
  content  the plaintext of each content blob the record references (re-derived from raw spans and
           checked against the stored digests in b00_verify.py). A blob is compressed on its own,
           before encryption, and keeps its 28-byte AES-GCM envelope. Encrypted blobs do not
           compress, so "compress the stored bytes" would leave them unchanged.
Two granularities:
  per record     each record (and each blob) compressed alone.
  1,000 blocks   the 4,000 records in request-id order, cut in 4 blocks of 1,000, each block
                 (records joined by newlines) compressed as one stream. Blobs stay one by one,
                 because a blob must remain individually erasable and is encrypted per tenant.
Codecs: gzip level 6 (zlib, gzip container, mtime 0), zstd level 3 and 19 (python-zstandard), and
zstd level 3 with a 16 KiB dictionary trained on the first 1,000 records of the tier and evaluated
on the other 3,000 (the usual answer for small JSON records).
Stored bytes per request = record bytes + blob bytes, each distinct blob of a request counted once
(the report's convention, scores/bytes_main.csv).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b01_compress")
zs = zstd_module()
P("zstd module:", f"python-zstandard {zs.__version__}, libzstd {'.'.join(map(str, zs.ZSTD_VERSION))}" if zs else
  "NOT AVAILABLE (no zstandard module, no zstd binary): zstd columns are empty")
RAW = raw_exports("main")
PLAIN = {rid: {(e, i): p for e, i, p in content_elements(sp)} for rid, (sp, _) in RAW.items()}


def gz(b):
    return len(gzip.compress(b, compresslevel=6, mtime=0))


def zc(level, d=None):
    c = zs.ZstdCompressor(level=level, dict_data=d)
    return lambda b: len(c.compress(b))


codecs = [("gzip-6", gz)]
if zs:
    codecs += [("zstd-3", zc(3)), ("zstd-19", zc(19))]
rows = []
P("\nBytes per request, mean over 4,000 (median in brackets). 'rec' = record only, 'stored' = record + blobs.")
for t in TIERS:
    R = records("main", t)
    rids = sorted(R)
    assert len(rids) == 4000
    blobs = {}                               # rid -> list of distinct blob plaintexts
    for rid in rids:
        seen = {}
        for c in R[rid][0].get("content", []):
            seen[c["id"]] = PLAIN[rid][(c["element"], c["index"])]
        blobs[rid] = list(seen.values())
    raw_rec = [len(R[r][1]) for r in rids]
    raw_blob = [sum(len(p) + BLOB_ENVELOPE for p in blobs[r]) for r in rids]
    line = {"tier": t, "raw_rec": sum(raw_rec) / 4000, "raw_stored": (sum(raw_rec) + sum(raw_blob)) / 4000,
            "raw_stored_med": statistics.median([a + b for a, b in zip(raw_rec, raw_blob)])}
    for name, f in codecs:
        cr = [f(R[r][1]) for r in rids]
        # a blob is stored compressed only if that is smaller (1 flag byte ignored)
        cb = [sum(min(f(p), len(p)) + BLOB_ENVELOPE for p in blobs[r]) for r in rids]
        line[name + "_rec"] = sum(cr) / 4000
        line[name + "_stored"] = (sum(cr) + sum(cb)) / 4000
        line[name + "_stored_med"] = statistics.median([a + b for a, b in zip(cr, cb)])
        blk = sum(f(b"\n".join(R[r][1] for r in rids[i:i + 1000]) + b"\n") for i in range(0, 4000, 1000))
        line[name + "_blk_rec"] = blk / 4000
        line[name + "_blk_stored"] = (blk + sum(cb)) / 4000
        line[name + "_blob"] = sum(cb) / 4000
    if zs:
        train = [R[r][1] for r in rids[:1000]]
        d = zs.train_dictionary(16384, train)
        f = zc(3, d)
        test = rids[1000:]
        cr = [f(R[r][1]) for r in test]
        cb = [sum(min(zc(3)(p), len(p)) + BLOB_ENVELOPE for p in blobs[r]) for r in test]
        line["zdict_rec"] = sum(cr) / len(test)
        line["zdict_stored"] = (sum(cr) + sum(cb)) / len(test)
        line["zdict_raw_stored_same_3000"] = sum(len(R[r][1]) + sum(len(p) + BLOB_ENVELOPE for p in blobs[r]) for r in test) / len(test)
    rows.append(line)

hdr = f"{'tier':8} {'raw rec':>8} {'raw stored':>10} |"
for name, _ in codecs:
    hdr += f" {name+' rec':>11} {name+' stored':>14} {name+' blk rec':>15} {name+' blk stored':>18} |"
P(hdr)
for l in rows:
    s = f"{l['tier']:8} {l['raw_rec']:8.1f} {l['raw_stored']:10.1f} |"
    for name, _ in codecs:
        s += f" {l[name+'_rec']:11.1f} {l[name+'_stored']:14.1f} {l[name+'_blk_rec']:15.1f} {l[name+'_blk_stored']:18.1f} |"
    P(s)
if zs:
    P("\nzstd-3 with a 16 KiB dictionary trained on the first 1,000 records, evaluated on the other 3,000 (per record):")
    P(f"{'tier':8} {'raw stored (same 3,000)':>24} {'dict rec':>9} {'dict stored':>12}")
    for l in rows:
        P(f"{l['tier']:8} {l['zdict_raw_stored_same_3000']:24.1f} {l['zdict_rec']:9.1f} {l['zdict_stored']:12.1f}")

P("\nRatios the paper quotes, raw and compressed (stored bytes per request, mean):")
L = {l["tier"]: l for l in rows}
for label, key in [("raw", "raw_stored")] + [(f"{n} per record", n + "_stored") for n, _ in codecs] + \
                  [(f"{n} 1,000-blocks", n + "_blk_stored") for n, _ in codecs] + ([("zstd-3 + dictionary", "zdict_stored")] if zs else []):
    P(f"  {label:22} t0 {L['t0'][key]:7.1f}  t0u+t {L['t0u+t'][key]:7.1f}  t1 {L['t1'][key]:7.1f}  t2 {L['t2'][key]:7.1f}  "
      f"t0u+t/t2 {L['t0u+t'][key]/L['t2'][key]:.3f}  t1/t2 {L['t1'][key]/L['t2'][key]:.3f}  t0/t2 {L['t0'][key]/L['t2'][key]:.3f}")
P("\nDoes compressed T2 undercut uncompressed T0u+t (2075.5)?")
for name, _ in codecs:
    P(f"  T2 {name}: per record {L['t2'][name+'_stored']:.1f}, 1,000-blocks {L['t2'][name+'_blk_stored']:.1f}  "
      f"-> {'yes' if L['t2'][name+'_stored'] < L['t0u+t']['raw_stored'] else 'no'} per record, "
      f"{'yes' if L['t2'][name+'_blk_stored'] < L['t0u+t']['raw_stored'] else 'no'} in blocks")
json.dump(rows, open(os.path.join(OUT, "b01_compress.json"), "w"), indent=1)
