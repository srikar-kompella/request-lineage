# EXTRA ANALYSES B (post hoc, not pre-registered)

Note for readers. This file is a working analysis record. Where it speaks of "the paper", of a draft or of section numbers, it means the draft current when this file was written (2026-11-17); such statements may not hold for the published version. Statements about the data are unaffected.

Run: `main_2026-11-16_143003`. Date of analysis: 2026-11-17. No new model calls. Everything below was computed from files the finished run already holds.

**Status of every result in this file: post hoc, not pre-registered, exploratory.** None of it may be presented as a pre-registered outcome. Section B7 computes numbers the pre-registration promised to report; the computation is still post hoc.

Scripts: `analysis/posthoc/b_common.py` (helpers) and `b00` to `b09`. Each script is run as `python3 -I analysis/posthoc/b0X_name.py --run-dir <run directory>` (or with `RUN=`), writes nothing into the run directory, and saves its full printout to `analysis/posthoc/out/b0X_name.txt`. Own code throughout; nothing is imported from the harness or from `lib.py`.

What was not in the copy of the run these analyses read, and what that blocks: the content stores, the sqlite ledgers and the erased copies. Blob sizes are therefore rebuilt as plaintext plus 28 bytes (checked, see B0). Real size on disk, file-system overhead per blob, ledger contents and the redacted records of P3 cannot be recomputed. Each section says where this bites.

zstd: the figures in B1 used the Python module `zstandard` 0.25.0 (libzstd 1.5.7), installed with pip. To rerun B1, `pip install zstandard` or set `ZSTD_PATH` to a directory that holds the module. Without it the script still runs and prints gzip only.

---

## B0. Verification of the reading of the data

Script: `b00_verify.py`. Output: `out/b00_verify.txt`. 29 of 29 checks pass.

Figures of `ANALYSIS_REPORT.txt` reproduced exactly:

| Figure in the report | Recomputed | Source used |
|---|---|---|
| T0 canonical JSON mean 1678.2, n 4000 | 1678.2, 4000 | record files `records/main/t0` |
| t0u+t stored mean 2075.5 | 2075.5 | `scores/bytes_main.csv` |
| T2 stored mean 4252.9 (the 4253 headline) | 4252.9 | same |
| T1 stored mean 5455.8 | 5455.8 | same |
| Headline ratio 0.488 | 0.488 | same |
| T0 OTLP protobuf mean 1797.0 | 1797.0 | same |
| T0 free-text share 0.072 | 0.072 | same |
| tool_live T0u PR and OR-exact 0.338 | 135/400 both | `raw/` and `replay/` |
| main T0u all 0.934 | 3735/4000 | `raw/` and `replay/` |
| f_corpus T0u PR 0.839, OR-exact 0.871 | 839, 871 of 1000 | `raw/` and `replay/` |
| f_corpus PR at e05 0.881, e20 0.773 | 881, 773 of 1000 | `raw/` and `replay/` |
| f_hardware T0u PR 0.927, OR-exact 0.454 | 927, 454 of 1000 | `raw/` and `replay/` |
| f_model T0u PR 0.909, OR-exact 0.022 | 909, 22 of 1000 | `raw/` and `replay/` |
| Guardrail stratum M-det: 88 allow, 135 block, 177 rewrite (audit F2) | 88, 135, 177 | `raw/main` |
| tool_live T0u OR-sem 0.975 / 0.790 / 0.605 | same | `scores/main.csv` cos column |

Two further checks that later sections depend on:

1. **Content plaintext.** Every content element was re-derived from the raw spans. For all 4,000 T1 records the list of (element, index, SHA-256 of the re-derived plaintext) equals the record's reference list: 21,200 references, 0 differences. Plaintext plus 28 bytes per distinct blob equals `content_blob_bytes` of the bytes CSV for every request in T0u, T0u+t, T0u+vpt and T1 (0 differences).
2. **Protobuf size function.** The wire-format size function written for this analysis for the `ExportTraceServiceRequest` the Go processor emits equals the measured `otlp_proto_bytes` on all 36,000 stored records (9 tiers by 4,000), 0 differences. B3's protobuf figures are therefore exact for the encoding stated, not a rough estimate.

---

## B1. Compressed sizes per tier

Script: `b01_compress.py`. Output: `out/b01_compress.txt`, `out/b01_compress.json`. Main arm, M-det, n = 4,000 per tier.

Method. The record is the canonical JSON line as stored. Content blobs are compressed one by one before encryption and keep their 28-byte envelope (an encrypted blob does not compress, so compressing the stored bytes would change nothing). A blob is stored compressed only when that is smaller. "Per record" compresses each record alone. "1,000 blocks" sorts the 4,000 records by request id, cuts 4 blocks of 1,000 and compresses each block as one stream; blobs stay one by one, because each must remain erasable and is encrypted per tenant. Codecs: gzip level 6, zstd level 3, zstd level 19, and zstd level 3 with a 16 KiB dictionary trained on the first 1,000 records of the tier and evaluated on the other 3,000.

Mean bytes per request. "rec" is the record alone; "stored" is record plus blobs (the report's convention).

| Tier | Raw rec | Raw stored | gzip-6 rec | gzip-6 stored | zstd-3 stored | zstd-19 stored | gzip-6, 1,000 blocks, stored | zstd-19, 1,000 blocks, stored | zstd-3 + dictionary, stored (3,000) |
|---|---|---|---|---|---|---|---|---|---|
| t0 | 1678.2 | 1678.2 | 742.9 | 742.9 | 768.4 | 746.6 | 144.3 | 114.6 | 167.9 |
| t0u | 1902.2 | 2022.0 | 853.4 | 961.0 | 987.3 | 965.8 | 317.1 | 271.7 | 330.0 |
| t0u+v | 2159.8 | 2328.6 | 936.8 | 1093.4 | 1120.8 | 1099.1 | 371.1 | 322.0 | 433.6 |
| t0u+p | 1967.2 | 2594.4 | 879.8 | 1253.1 | 1287.9 | 1259.1 | 603.2 | 556.2 | 618.7 |
| t0u+t | 1946.8 | 2075.5 | 871.7 | 988.1 | 1015.1 | 993.7 | 339.2 | 291.3 | 351.9 |
| t0u+vp | 2223.8 | 2900.0 | 960.4 | 1382.6 | 1418.0 | 1389.4 | 657.2 | 606.7 | 726.3 |
| t0u+vpt | 2267.4 | 2952.5 | 976.4 | 1407.7 | 1442.7 | 1413.9 | 679.4 | 626.4 | 749.7 |
| t1 | 2824.2 | 5455.8 | 1161.7 | 2739.7 | 2790.9 | 2730.3 | 1958.8 | 1856.1 | 2057.8 |
| t2 | 4252.9 | 4252.9 | 1594.7 | 1594.7 | 1640.6 | 1589.9 | 720.9 | 512.9 | 753.6 |

Ratios under each treatment:

| Treatment | t0u+t / t2 | t1 / t2 | t0 / t2 | t2 minus t0u+t, bytes |
|---|---|---|---|---|
| Raw (as reported) | 0.488 | 1.283 | 0.395 | 2177.4 |
| gzip-6 per record | 0.620 | 1.718 | 0.466 | 606.6 |
| zstd-3 per record | 0.619 | 1.701 | 0.468 | 625.5 |
| zstd-19 per record | 0.625 | 1.717 | 0.470 | 596.2 |
| gzip-6, 1,000 blocks | 0.471 | 2.717 | 0.200 | 381.7 |
| zstd-19, 1,000 blocks | 0.568 | 3.619 | 0.223 | 221.6 |
| zstd-3 + dictionary | 0.467 | 2.731 | 0.223 | 401.7 |

Findings.

- **Compressed full content is smaller than the uncompressed minimal record.** T2 after gzip-6 per record is 1,594.7 bytes against 2,075.5 for uncompressed T0u+t. Compressed full content does undercut the uncompressed minimal record.
- Like for like, the minimal tier stays smaller than full content under every codec, with a ratio between 0.47 and 0.63. The absolute saving falls from 2,177 bytes per request to about 600 per record and 220 to 400 in blocks or with a dictionary.
- T1 gets relatively worse under compression (1.7 to 3.6 times T2), because its reference entries are random hex that does not compress and each blob pays its envelope and its own compression header.
- T0 compresses to about 745 bytes alone and to 115 to 170 bytes per request in blocks or with a dictionary. Most of the metadata record is repeated attribute names.

Caveats. One workload with two templates, one date and synthetic tool prompts, so block and dictionary figures are flattered by repetition that production traffic will not have. Block compression of T2 mixes many users' content in one stream, which defeats per-user erasure; the per-record T2 figure is the fair baseline for a design that must erase. The dictionary was trained on 1,000 records of the same run. One flag byte per blob (compressed or not) is ignored.

---

## B2. Why by-reference (T1) costs more than embedded (T2)

Script: `b02_t1_vs_t2.py`. Output: `out/b02_t1_vs_t2.txt`. Main arm, n = 4,000; 21,200 references.

Method. Exact identity per request (checked, 0 of 4,000 violations): T1 minus T2 = bytes of the reference entries in the record + 28 bytes of envelope per distinct blob + (plaintext held as blobs minus the bytes the same content takes embedded in T2). "Embedded bytes" is T2 record minus T0 record.

Decomposition, mean bytes per request:

| Stratum | n | T1 | T2 | T1 minus T2 | Reference entries | Envelopes | Plaintext minus embedded | References per request | Distinct blobs per request |
|---|---|---|---|---|---|---|---|---|---|
| all | 4000 | 5455.8 | 4252.9 | 1202.9 | 1146.0 | 142.8 | -85.9 | 5.30 | 5.10 |
| plain | 1600 | 3815.1 | 2881.1 | 934.0 | 869.0 | 112.0 | -47.0 | 4.00 | 4.00 |
| retrieval | 1200 | 7019.8 | 5876.8 | 1143.0 | 1079.0 | 140.0 | -76.0 | 5.00 | 5.00 |
| tool_derivable | 400 | 7601.5 | 5636.5 | 1965.0 | 1939.0 | 224.0 | -198.0 | 9.00 | 8.00 |
| tool_live | 400 | 7466.4 | 5501.4 | 1965.0 | 1939.0 | 224.0 | -198.0 | 9.00 | 8.00 |
| guardrail | 400 | 3170.5 | 2236.5 | 934.0 | 869.0 | 112.0 | -47.0 | 4.00 | 4.00 |

- T1 record 2,824.2 = T0 record 1,678.2 + reference entries 1,146.0. T1 blobs 2,631.7 = plaintext 2,488.9 + envelopes 142.8. T2 embeds the same content in 2,574.8 bytes.
- **The content is the same size either way** (2,488.9 by reference, 2,574.8 embedded; by reference is 85.9 smaller because attribute names are not repeated). The whole excess is reference overhead: 216.2 bytes per reference in the record plus 26.9 of envelope, 243.2 per reference, times 5.30 references, 1,288.8 bytes per request.
- One reference entry is 209 to 216 bytes (mean 213.0): `element` 21, `id` 39, `index` 9, `sha256` 75, `uri` 60, plus punctuation. The `uri` repeats the `id`, and the `id` is a function of tenant and `sha256`. Only about 105 bytes carry information.

Content element sizes (plaintext bytes of one element, canonical JSON):

| Element | n | Mean | Median | p90 | p99 | Min | Max | Share under 200 bytes |
|---|---|---|---|---|---|---|---|---|
| user_turn | 4000 | 91.9 | 59 | 165 | 534 | 4 | 1801 | 0.926 |
| prompt_vars (template variables) | 4800 | 21.0 | 21 | 21 | 21 | 21 | 21 | 1.000 |
| passages (three per request, one element) | 1200 | 1663.3 | 1599 | 2517 | 3570 | 246 | 4752 | 0.000 |
| tool_args | 800 | 15.7 | 15 | 31 | 31 | 2 | 31 | 1.000 |
| tool_result | 800 | 16.6 | 18 | 22 | 22 | 5 | 22 | 1.000 |
| input_messages (whole prompt of one call, user turn as a reference part) | 4800 | 1035.0 | 1150 | 2089 | 3388 | 254 | 5101 | 0.000 |
| output_messages | 4800 | 523.8 | 264 | 1353 | 1551 | 89 | 1688 | 0.457 |
| final output text (inside output_messages) | 4000 | 510.6 | 310 | 1277 | 1460 | 5 | 1588 | n/a |

Share of T1 plaintext by element: input_messages 0.498, output_messages 0.252, passages 0.200, user_turn 0.037, prompt_vars 0.010, tool_result 0.001, tool_args 0.001.

Break-even. Content of s bytes referenced once costs s + 216 + 28 by reference and s embedded. No content size breaks even. A reference pays only when a blob is shared: with m references to one blob the break-even size is s* = (216 m + 28) / (m - 1), that is 460 bytes at m = 2, 338 at m = 3, 277 at m = 5, 243 at m = 10, and it tends to 216. Content smaller than one reference entry is never worth referencing. In this workload 12,379 of 21,200 referenced elements (0.584) are smaller than one reference entry. With a lean reference (element, index, sha256, about 105 bytes) the limit drops to about 105 bytes.

Deduplication across the 4,000 requests (content ids are content-addressed within a tenant; the bytes CSV counts each request's blobs separately):

| Tier | References | Distinct blobs | Blob bytes, per-request sum | Blob bytes, each blob once | Stored mean as reported | Stored mean, shared blobs once |
|---|---|---|---|---|---|---|
| t0u | 4000 | 3624 | 479,422 | 445,134 | 2022.0 | 2013.5 |
| t0u+v | 8800 | 3630 | 675,422 | 445,428 | 2328.6 | 2271.1 |
| t0u+p | 5200 | 4824 | 2,509,016 | 2,474,728 | 2594.4 | 2585.8 |
| t0u+t | 4800 | 4318 | 515,074 | 475,823 | 2075.5 | 2065.7 |
| t0u+vp | 10000 | 4830 | 2,705,016 | 2,475,022 | 2900.0 | 2842.5 |
| t0u+vpt | 10800 | 5524 | 2,740,668 | 2,505,711 | 2952.5 | 2893.8 |
| t1 | 21200 | 12312 | 10,526,632 | 8,594,072 | 5455.8 | 4972.7 |

T1 by element: prompt_vars 4,800 references to 6 blobs; input_messages 4,800 to 1,975; output_messages 4,800 to 4,302; user_turn 4,000 to 3,624; passages 1,200 to 1,200; tool_args 800 to 511; tool_result 800 to 694.

- **With shared blobs stored once, T1 is 4,972.7 against T2 4,252.9 (ratio 1.169, was 1.283).** It is still larger. The headline T0u+t becomes 2,065.7 (ratio to T2 0.486, was 0.488), so the headline barely moves.
- Re-projection, not a measured tier: T1 with lean references has a record of 2,288.9 bytes, stored 4,920.5 per-request, 4,437.4 with shared blobs once. Still above T2 (4,252.9).
- So "T1 costs more than T2" is an encoding property of this profile on small content, fully explained, and not a finding about by-reference storage in general.

Not computable without the stores: the content directory's real size (it also holds blobs of other arms and of the P4 partitions, which share ids with the main arm), file-system block overhead per blob (a 100-byte blob occupies a whole block), and whether any stored blob differs from plaintext plus 28.

Caveats. Content here is small (256-token cap, top-3 passages, tool results of about 17 bytes). With large content the fixed 243 bytes per reference matter less, and sharing matters more. The dedup figures depend on this workload's repetition (two templates, synthetic tool questions).

---

## B3. The completed record

Script: `b03_completed_record.py`. Output: `out/b03_completed_record.txt`. Main arm, n = 4,000 (4,800 chat spans); M-real n = 1,000 as a side check.

**What the stored T0 record already holds** (inspected on all 4,000 records):

| Condition exact replay depended on | In the record as measured | Where |
|---|---|---|
| Engine name | no | |
| Engine version | no | |
| Serving mode (batch-invariant flag) | yes | `lineage.engine.batch_invariant` (resource) |
| In-flight setting | only as a harness code | `lineage.engine.layout = "c"`; the number 16 is not in the record |
| Prefix-cache flag | no | |
| temperature, top_p, max_tokens, seed | yes, the values the client sent | `gen_ai.request.*` on each chat span |
| repetition_penalty applied by the engine | no | |
| top_k applied by the engine | no | |
| GPU class | yes | `lineage.hardware.gpu_class` |
| GPU driver version | yes | `lineage.hardware.driver` |
| Model revision | yes | `lineage.model.revision` |
| Parser / template-engine (application) version | no, and in no file of the run | |
| Chat-template digest | no, and in no file of the run | |

**Actual values taken from the run's engine records** (main capture, 3 containers serving 8 shards, all identical): engine `vllm` version `0.33.0`; `batch_invariant_actual` true; `in_flight` 16; prefix caching true (from the engine log); GPU NVIDIA H100 80GB HBM3, driver 610.57.04; client sent temperature 0.0, top_p 1.0, max_tokens 256 and the per-request seed; the engine log states it applied the model's `generation_config.json` defaults `repetition_penalty 1.1, top_k 20` (and temperature 0.7, top_p 0.8, which the client values override). M-real: `repetition_penalty 1.05, top_k 20`. Sources: `sidecars/engine.<task>.<k>.json`, `sidecars/engine.<task>.<k>.log`, `raw/main/<shard>.engine.<task>.json`.

The application version and the chat-template digest are not recorded anywhere in the run (sidecars give only Python 3.11.12 and the vLLM version). They were added with placeholders of the right length (40 hex characters, 64 hex characters). Their byte cost is exact; their values are unknown. This is itself a finding: the run cannot say which version of the prompt-assembly and tool-call parser code produced it.

**Attributes added, in the record's own style.** Resource, once per request: `lineage.engine.name`, `lineage.engine.version`, `lineage.engine.in_flight` (int), `lineage.engine.prefix_caching` (bool), `lineage.app.version` (placeholder), `lineage.prompt.chat_template.sha256` (placeholder). Each chat span: `gen_ai.request.top_k` (int, a name the GenAI registry already defines) and `lineage.request.repetition_penalty` (double, no registry name exists).

**Added bytes per request.** Canonical JSON: 367 bytes for one-call requests (3,200), 434 for two-call requests (800), mean 380.4. OTLP protobuf: 387 and 464, mean 402.4. Protobuf method: resource attributes as `KeyValue` on the resource, span attributes on each chat span, sizes from the wire format by the function validated in B0 (exact on 36,000 stored records). Length prefixes of the enclosing messages are included.

**Corrected headline figures** (mean bytes per request, n = 4,000):

| Figure | As reported | Completed |
|---|---|---|
| T0, canonical JSON | 1678.2 (median 1524.5, p99 2532) | **2058.6** (median 1891.5, p99 2966, max 2966) |
| T0, OTLP protobuf | 1797.0 (p99 2678) | **2199.4** (median 2024.5, p99 3142, max 3142) |
| T0u, stored | 2022.0 | 2402.4 |
| T0u+t, stored | 2075.5 | **2455.9** (median 2382.0, p99 3538) |
| T2, stored | 4252.9 | 4633.3 if T2 carries the same attributes |
| Ratio T0u+t / T2 | 0.488 | **0.530** with both completed (like for like); 0.577 against T2 as measured |

**T0 stays under 4,096 bytes**: both means, both p99 and both maxima; 0 of 4,000 records exceed 4,096 in either form. The P2 sentence survives on its own threshold.

Sensitivity. Without the two placeholder fields T0 is 1,888.6 (+210.4). M-real T0 goes from 1,671.1 to 2,052.7.

Caveats. The attribute names were chosen for this analysis; shorter or longer names move the figure by tens of bytes. The stored tiers were not re-run through the Go processor; the JSON size is a re-serialisation and the protobuf size is computed. Completing the record does not show that the completed record is sufficient: no replay was driven from these fields, and conditions the run did not vary (engine version, driver, library versions) remain untested. The in-flight number is a property of the capture client, so a production record would carry the configured limit, not the momentary batch.

---

## B4. What the guardrail stratum tests

Script: `b04_guardrail.py`. Output: `out/b04_guardrail.txt`.

Method. Final model call of each request, capture against replay: `guardrail_decision`, `output_text` (model output before the guardrail, what OR-exact scores) and `delivered_text` (after the guardrail). The counts equal the scorer's `guardrail_match` and `or_delivered` columns wherever both exist. **The rows do not name the rule that fired**, so a match on rule id cannot be scored. The ruleset version is in the record and is `gr-2026-11-01` on all 4,800 chat spans (1,200 for M-real).

Decisions at capture:

| Model | Stratum | n | Allow | Rewrite | Block | Acted on |
|---|---|---|---|---|---|---|
| M-det | guardrail | 400 | 88 | 177 | 135 | 0.780 |
| M-det | plain | 1600 | 1596 | 4 | 0 | 0.003 |
| M-det | retrieval, both tool strata | 2000 | 2000 | 0 | 0 | 0.000 |
| M-real | guardrail | 100 | 0 | 67 | 33 | 1.000 |
| M-real | tool_live | 100 | 99 | 1 | 0 | 0.010 |
| M-real | plain, retrieval, tool_derivable | 800 | 800 | 0 | 0 | 0.000 |

Delivered text differs from model output on all 312 acted-on M-det requests and equals it on the 88 allowed ones. All blocked requests deliver one fixed message.

Pins honoured, guardrail stratum, per tier (T0u, T0u+v, T0u+p, T0u+t, T0u+vp, T0u+vpt, T1, T2 all identical; T0 has no replayed text):

| Model | n | Decision match | Model-text match | Delivered-text match |
|---|---|---|---|---|
| M-det, all | 400 | 400 | 400 | 400 |
| M-det, allow / rewrite / block | 88 / 177 / 135 | 88 / 177 / 135 | 88 / 177 / 135 | 88 / 177 / 135 |
| M-real, all | 100 | 100 | 100 | 100 |
| M-real, rewrite / block | 67 / 33 | 67 / 33 | 67 / 33 | 67 / 33 |

This is no independent test. The ruleset is a deny list plus regex rewrites applied to the model text. Once the model text is identical (OR-exact 1.000) and the ruleset version is the same, an identical decision and delivered text follow. Under honoured pins the stratum is a second plain-prompt stratum, with 312 M-det requests on which the guardrail acted and 88 on which it did not.

Where the stratum does show something: arms in which the model text changes (guardrail stratum, T0u, S1000, n = 100 each):

| Arm | Model-text match | Decision match | Delivered-text match | Delivered matches although model text differs | Block decisions kept |
|---|---|---|---|---|---|
| f_model | 0 | 72 | 33 | 33 | 33 of 33 |
| f_hardware | 34 | 84 | 48 | 14 | 33 of 33 |
| f_hardware_real (M-real) | 71 | 99 | 79 | 8 | 33 of 33 |
| f_template | 9 | 79 | 33 | 24 | 33 of 33 |
| f_all | 0 | 74 | 33 | 33 | 33 of 33 |
| f_corpus | 100 | 100 | 100 | 0 | 33 of 33 |
| r_conc (default mode, 16 in flight) | 48 | 89 | 55 | 7 | 33 of 33 |
| r_conc_real | 70 | 100 | 83 | 13 | 33 of 33 |
| seqref_real (default mode, one in flight) | 83 | 100 | 89 | 6 | 33 of 33 |
| r_seed | 100 | 100 | 100 | 0 | 27 of 27 |

- The decision is more stable than the text. Under a GPU-class change M-det text matched on 34 of 100 and the decision on 84; under a model swap text matched on 0 and the decision on 72.
- Every block decision was reproduced in every arm, including the model swap. The deny list keys on terms the prompt forces into the answer, so this says more about the synthetic prompts than about guardrails.
- Decisions did change in a minority of cases when the text changed: f_hardware 16 of 100 (allow 8 of 26, rewrite 8 of 41), f_model 28 of 100 (all 26 allowed requests became acted-on, 2 of 41 rewrites changed). So a recorded decision is not regenerated reliably once the text drifts; the recorded decision is evidence in its own right.
- Outside the guardrail stratum the decision matched on 3,600 of 3,600 (M-det) and 899 of 900 (M-real; one tool_live answer was rewritten at capture and allowed at replay because the clock value differed).

What the paper can say: the stratum checks that a regex ruleset pinned by version reproduces its decision and delivered text when the model output is reproduced, on 312 M-det and 100 M-real acted-on requests. It does not test a classifier guardrail, and it does not test rule-level attribution because the rule id was not recorded.

Caveats. n = 100 per drift arm, one container per arm. Regex guardrail, synthetic prompts written to trigger it.

---

## B5. Tool strata decomposition

Script: `b05_tools.py`. Output: `out/b05_tools.txt`.

Method. tool_live on T0u split by tool and, for the live lookup, by whether the looked-up key is in `inject/stores_manifest.json` `live_changed_keys` (60 of 200 rows mutated between capture and replay, 0.300, the design fraction). OR-sem and edit similarity are the scorer's columns.

| Model, tier | Group | n | Called a tool | PR | OR-exact | Failing: n | Failing: OR-sem at 0.80 / 0.90 / 0.95 | Failing: edit similarity mean (median, min) |
|---|---|---|---|---|---|---|---|---|
| M-det, T0u | tool_live, all | 400 | 400 | 135 = 0.338 | 135 = 0.338 | 265 | 0.962 / 0.683 / 0.404 | 0.832 (0.854, 0.161) |
| | clock | 200 | 200 | 0 | 0 | 200 | 0.950 / 0.595 / 0.420 | 0.792 (0.833, 0.161) |
| | lookup, both | 200 | 200 | 135 = 0.675 | 135 = 0.675 | 65 | 1.000 / 0.954 / 0.354 | 0.956 (0.962, 0.679) |
| | lookup, row not mutated | 135 | 135 | 135 | 135 | 0 | | |
| | lookup, row mutated | 65 | 65 | 0 | 0 | 65 | 1.000 / 0.954 / 0.354 | 0.956 (0.962, 0.679) |
| M-det, T0u+t | every group | 400 | 400 | 400 | 400 | 0 | | |
| M-real, T0u | tool_live, all | 100 | 100 | 33 | 33 | 67 | 1.000 / 0.776 / 0.478 | 0.888 (0.875, 0.778) |
| | clock | 50 | 50 | 0 | 0 | 50 | 1.000 / 0.720 / 0.540 | 0.867 (0.854, 0.778) |
| | lookup, row not mutated | 33 | 33 | 33 | 33 | 0 | | |
| | lookup, row mutated | 17 | 17 | 0 | 0 | 17 | 1.000 / 0.941 / 0.294 | 0.953 (0.962, 0.814) |
| M-real, T0u+t | every group | 100 | 100 | 100 | 100 | 0 | | |

- **0.338 decomposes exactly as the design predicts.** Clock never reproduces (0 of 200). A lookup reproduces if and only if its row was not mutated (135 of 135 against 0 of 65). Predicted 135/400 = 0.338, measured 135/400. The realised share of lookups that hit a mutated row is 65/200 = 0.325 (128 distinct keys requested, 43 mutated), which is why the figure is 0.338 and not the 0.35 that an exact 30 % share would give. The number carries no information beyond the design table.
- **How wrong is a replay without the tool result.** Fluent, well-formed and wrong in the one value that matters. Example: capture "There are currently 266 units of item S0138 in stock." against replay "There are currently 273 units of item S0138 in stock." (edit similarity 0.962, cosine 0.945). Clock example: "...2026-11-16T22:25:45Z." against "...2026-12-17T05:39:14Z." (0.833, 0.953).
- OR-sem passes 96 percent of these wrong answers at 0.80 and 68 percent at 0.90 (95 percent of the wrong lookups at 0.90). The random-pair null for tool_live is 0.272 / 0.049 / 0.040. **OR-sem is not evidence of correct reconstruction in this stratum**, and the paper should say so wherever it quotes tool_live OR-sem.

R-seed arm (temperature 0.7 with recorded seed, engine top_k 20 and repetition penalty 1.1, one in flight, S1000). Tool-call rate at capture:

| Arm | plain | retrieval | tool_derivable | tool_live | guardrail |
|---|---|---|---|---|---|
| main, greedy, 4,000 | 0/1600 | 0/1200 | 400/400 | 400/400 | 0/400 |
| seqref, greedy, S1000 | 0/400 | 0/300 | 100/100 | 100/100 | 0/100 |
| r_seed, sampled, S1000 | 0/400 | 0/300 | **76/100** | 100/100 | 0/100 |
| main_real, greedy, S1000 | 0/400 | 0/300 | 100/100 | 100/100 | 0/100 |

By tool under sampling: calculator 39/50, catalog_lookup 37/50, clock 50/50, stock_lookup 50/50. Under sampling 24 of 100 derivable-tool requests answered without calling the tool. The recorded seed reproduced that choice every time: same number of calls 100/100 in both tool strata on T0u and T1; OR-exact on T1 100/100 in both; on T0u tool_derivable 100/100 (76 of 76 callers, 24 of 24 non-callers) and tool_live 33/100.

Caveats. Synthetic tools and prompts; the mutation share is author-chosen. R-seed ran one request in flight, so seeded sampling under concurrency is untested. n = 100 per stratum in R-seed and M-real.

---

## B6. Drift arms per stratum

Script: `b06_drift.py`. Output: `out/b06_drift.txt` (full table with all three thresholds, reference values and nulls), `out/b06_drift.json`.

Method. T0u, S1000 (n = 1,000; strata 400 / 300 / 100 / 100 / 100). PR and OR-exact recomputed from `raw/` and `replay/`; OR-sem from the scorer's cosine column; null from `scores/random_pairs_main.csv` and `random_pairs_main_real.csv` (1,000 random same-stratum pairs each). The reference is the pins-honoured arm on the same requests (main/t0u, or main_real/t0u for f_hardware_real).

Random-pair null (share of random pairs passing):

| Model | Threshold | plain | retrieval | tool_derivable | tool_live | guardrail |
|---|---|---|---|---|---|---|
| M-det | 0.80 | 0.002 | 0.000 | 0.109 | 0.272 | 0.203 |
| M-det | 0.90 | 0.000 | 0.000 | 0.004 | 0.049 | 0.092 |
| M-det | 0.95 | 0.000 | 0.000 | 0.001 | 0.040 | 0.025 |
| M-real | 0.80 | 0.000 | 0.000 | 0.087 | 0.266 | 0.242 |
| M-real | 0.90 | 0.000 | 0.000 | 0.004 | 0.108 | 0.193 |
| M-real | 0.95 | 0.000 | 0.000 | 0.001 | 0.086 | 0.102 |

Pins-honoured reference on S1000 (M-det): PR and OR-exact 1.000 in plain, retrieval, tool_derivable, guardrail and 0.330 in tool_live; OR-sem 1.000 everywhere except tool_live 0.980 / 0.850 / 0.640. M-real the same except tool_live OR-sem 1.000 / 0.850 / 0.650.

Per stratum. Cells are PR; OR-exact; OR-sem at 0.80 / 0.90 / 0.95; mean edit similarity. The gap to pins honoured is the cell minus the reference above.

| Arm | plain (400) | retrieval (300) | tool_derivable (100) | tool_live (100) | guardrail (100) | all (1000) |
|---|---|---|---|---|---|---|
| f_model | 1.000; 0.003; 0.868 / 0.383 / 0.058; 0.272 | 1.000; 0.040; 0.870 / 0.507 / 0.230; 0.426 | 0.760; 0.090; 0.630 / 0.550 / 0.410; 0.359 | 0.330; 0.000; 0.840 / 0.540 / 0.450; 0.533 | 1.000; 0.000; 0.760 / 0.240 / 0.000; 0.378 | 0.909; 0.022; 0.831 / 0.438 / 0.178; 0.364 |
| f_corpus (e10) | 1.000; 1.000; 1 / 1 / 1; 1.000 | 0.687; 0.793; 0.977 / 0.923 / 0.873; 0.898 | 1.000; 1.000; 1 / 1 / 1; 1.000 | 0.330; 0.330; 0.980 / 0.850 / 0.640; 0.889 | 1.000; 1.000; 1 / 1 / 1; 1.000 | 0.839; 0.871; 0.991 / 0.962 / 0.926; 0.958 |
| f_corpus e05 (PR only) | 1.000 | 0.827 | 1.000 | 0.330 | 1.000 | 0.881 |
| f_corpus e20 (PR only) | 1.000 | 0.467 | 1.000 | 0.330 | 1.000 | 0.773 |
| f_template | 0.000; 0.025; 0.910 / 0.470 / 0.128; 0.323 | 0.000; 0.363; 0.923 / 0.760 / 0.607; 0.680 | 0.000; 0.440; 1.000 / 0.850 / 0.760; 0.797 | 0.000; 0.110; 0.730 / 0.620 / 0.360; 0.637 | 0.000; 0.090; 0.800 / 0.280 / 0.100; 0.396 | 0.000; 0.183; 0.894 / 0.591 / 0.355; 0.516 |
| f_all | 0.000; 0.007; 0.782 / 0.225 / 0.022; 0.241 | 0.000; 0.027; 0.870 / 0.483 / 0.217; 0.397 | 0.000; 0.190; 0.980 / 0.910 / 0.670; 0.526 | 0.000; 0.000; 0.900 / 0.670 / 0.540; 0.651 | 0.000; 0.000; 0.530 / 0.000 / 0.000; 0.306 | 0.000; 0.030; 0.815 / 0.393 / 0.195; 0.364 |
| f_hardware | 1.000; 0.200; 0.983 / 0.927 / 0.748; 0.654 | 1.000; 0.720; 0.987 / 0.950 / 0.893; 0.898 | 0.940; 0.910; 1.000 / 0.980 / 0.970; 0.971 | 0.330; 0.330; 0.970 / 0.840 / 0.640; 0.888 | 1.000; 0.340; 0.990 / 0.910 / 0.740; 0.783 | 0.927; 0.454; 0.985 / 0.929 / 0.802; 0.795 |
| f_hardware_real (M-real) | 1.000; 0.242; 0.998 / 0.958 / 0.863; 0.747 | 1.000; 0.647; 1.000 / 0.973 / 0.933; 0.905 | 1.000; 1.000; 1 / 1 / 1; 1.000 | 0.330; 0.330; 1.000 / 0.850 / 0.650; 0.924 | 1.000; 0.710; 0.950 / 0.930 / 0.920; 0.939 | 0.933; 0.495; 0.994 / 0.953 / 0.882; 0.857 |

OR-exact gap to pins honoured, per stratum:

| Arm | all | plain | retrieval | tool_derivable | tool_live | guardrail |
|---|---|---|---|---|---|---|
| f_model | -0.911 | -0.998 | -0.960 | -0.910 | -0.330 | -1.000 |
| f_corpus | -0.062 | 0.000 | -0.207 | 0.000 | 0.000 | 0.000 |
| f_template | -0.750 | -0.975 | -0.637 | -0.560 | -0.220 | -0.910 |
| f_all | -0.903 | -0.993 | -0.973 | -0.810 | -0.330 | -1.000 |
| f_hardware | -0.479 | -0.800 | -0.280 | -0.090 | 0.000 | -0.660 |
| f_hardware_real | -0.438 | -0.758 | -0.353 | 0.000 | 0.000 | -0.290 |

Things the pooled figures hide:

- The hardware effect is concentrated in long free-form outputs (plain 0.200 and 0.242) and absent in short tool answers (tool_live unchanged, tool_derivable 0.910 and 1.000).
- Hardware and model drift also break prompt reconstruction in two-call requests: f_hardware tool_derivable PR 0.940 and f_model 0.760, because the first call's regenerated output (the CALL line) differs and it is part of the second prompt. PR is not purely a property of the record.
- OR-sem at 0.80 is close to uninformative where the null is high (tool_live, guardrail). At 0.95 f_hardware keeps 0.748 of plain outputs "similar" while only 0.200 are exact.

**Corpus-drift PR follows from the share of edited documents.** Each retrieval request stores the ids of its three passages in T0. Predicting PR failure as "any of the three ids is in the edited or deleted set" gives:

| Level | Retrieval requests | Touched (predicted fail) | PR fail measured | Request-level agreement | PR all, measured | Predicted from ids | Closed formula | Difference to formula |
|---|---|---|---|---|---|---|---|---|
| e05 | 300 | 52 | 52 | 300/300 | 0.881 | 0.881 | 0.874 | +0.007 |
| e10 | 300 | 94 | 94 | 300/300 | 0.839 | 0.839 | 0.837 | +0.002 |
| e20 | 300 | 160 | 160 | 300/300 | 0.773 | 0.773 | 0.775 | -0.002 |

The formula is within one point at every level and the id-based prediction is exact request by request. F-corpus PR is arithmetic on the edit fraction.

What is not arithmetic: of the 94 retrieval requests whose prompt changed at e10, 32 (0.340) still produced the identical output. Of the other 62, OR-sem passes 55 / 39 / 24 at 0.80 / 0.90 / 0.95; edit similarity mean 0.508, median 0.406. That is why OR-exact (0.871) exceeds PR (0.839) under corpus drift.

OR-exact conditional on the prompt being rebuilt (PR = 1), all strata: f_model 22/909 = 0.024 [0.016, 0.036]; f_corpus 839/839; f_hardware 453/927 = 0.489 [0.457, 0.521]; f_hardware_real 495/933 = 0.531 [0.498, 0.562]; pins honoured 933/933. Request-level Wilson intervals; see caveat.

Caveats. Each drift arm ran in one or two containers; the hardware arms in one L4 container each. Intervals treat requests as independent, which the audit shows they are not. Template and corpus edits are author-chosen. Only e10 was generated; e05 and e20 have PR only.

---

## B7. The seven unmet pre-registered reporting commitments

Script: `b07_commitments.py`. Output: `out/b07_commitments.txt`. One table per commitment; the full versions are in the output file.

**C1. OR-sem at 0.80 and 0.95 with edit similarity** and **C3. Delivered output and guardrail-decision match beside OR-exact.** All strata pooled. Delivered = text after the guardrail equal; decision = guardrail decision equal on every call. The counts equal the scorer's `or_delivered` and `guardrail_match` columns for every row.

| Arm / tier | n | PR | OR-exact | Delivered | Decision | OR-sem 0.80 | 0.90 | 0.95 | Edit sim |
|---|---|---|---|---|---|---|---|---|---|
| main / t0u | 4000 | 0.934 | 0.934 | 0.934 | 1.000 | 0.998 | 0.979 | 0.961 | 0.989 |
| main / t0u+t, t1, t2 | 4000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| main_real / t0u | 1000 | 0.933 | 0.933 | 0.933 | 0.999 | 1.000 | 0.985 | 0.965 | 0.993 |
| main_real / t0u+t, t1 | 1000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| f_model / t0u | 1000 | 0.909 | 0.022 | 0.055 | 0.972 | 0.831 | 0.438 | 0.178 | 0.364 |
| f_corpus / t0u | 1000 | 0.839 | 0.871 | 0.871 | 1.000 | 0.991 | 0.962 | 0.926 | 0.958 |
| f_template / t0u | 1000 | 0.000 | 0.183 | 0.207 | 0.924 | 0.894 | 0.591 | 0.355 | 0.516 |
| f_all / t0u | 1000 | 0.000 | 0.030 | 0.063 | 0.972 | 0.815 | 0.393 | 0.195 | 0.364 |
| f_hardware / t0u | 1000 | 0.927 | 0.454 | 0.468 | 0.984 | 0.985 | 0.929 | 0.802 | 0.795 |
| f_hardware_real / t0u | 1000 | 0.933 | 0.495 | 0.503 | 0.998 | 0.994 | 0.953 | 0.882 | 0.857 |
| seqref / t0u | 1000 | 0.933 | 0.933 | 0.933 | 1.000 | 0.998 | 0.985 | 0.964 | 0.989 |
| seqref / t1 | 1000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| r_conc / t0u | 1000 | 0.924 | 0.483 | 0.490 | 0.989 | 0.989 | 0.950 | 0.849 | 0.834 |
| r_conc / t1 | 1000 | 1.000 | 0.554 | 0.561 | 0.989 | 0.991 | 0.967 | 0.890 | 0.847 |
| seqref_real / t0u | 1000 | 0.933 | 0.714 | 0.720 | 0.999 | 0.999 | 0.974 | 0.931 | 0.918 |
| seqref_real / t1 | 1000 | 1.000 | 0.781 | 0.787 | 1.000 | 0.999 | 0.989 | 0.966 | 0.925 |
| seqref_real_nopc / t1 | 1000 | 1.000 | 0.785 | 0.793 | 1.000 | 0.997 | 0.988 | 0.957 | 0.934 |
| r_conc_real / t0u | 1000 | 0.933 | 0.502 | 0.515 | 0.999 | 0.995 | 0.963 | 0.889 | 0.859 |
| r_conc_real / t1 | 1000 | 1.000 | 0.569 | 0.582 | 1.000 | 0.995 | 0.978 | 0.924 | 0.867 |
| r_seed / t0u | 1000 | 0.933 | 0.933 | 0.933 | 1.000 | 0.996 | 0.978 | 0.958 | 0.986 |
| r_seed / t1 | 1000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| p4 / prov_gkeep, joint_gkeep | 1000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| p4 / dep_gdigest | 1000 | 0.909 | 0.022 | 0.055 | 0.972 | 0.831 | 0.438 | 0.178 | 0.364 |
| p4 / joint_gdigest | 1000 | 0.933 | 0.933 | 0.933 | 1.000 | 0.998 | 0.985 | 0.964 | 0.989 |

Main arm T0u per stratum with the null (OR-sem then null at each threshold): plain 1.000 (0.002), 1.000 (0.000), 1.000 (0.000); retrieval 1.000 (0.000) at all three; tool_derivable 1.000 (0.109), 1.000 (0.004), 1.000 (0.001); tool_live 0.975 (0.272), 0.790 (0.049), 0.605 (0.040), edit 0.889; guardrail 1.000 (0.203), 1.000 (0.092), 1.000 (0.025). Delivered equals OR-exact in every stratum and the decision matched on 4,000 of 4,000.

The figure "OR-sem 0.967 for concurrent capture" is r_conc / t1 at 0.90 in this table.

**C2. Drift gaps per stratum.** Section B6 above.

**C4. Go processing time per record.** `processing_ns` from `records/<arm>/_<shard>.go_sizes.jsonl`: projection, blob encryption and writes, record serialisation. Excludes reading the input and computing the OTLP size. Offline file run, not on a request path. Microseconds per record:

| Tier | n | Go mean | Go median | Go p99 | Python reference mean | Python median |
|---|---|---|---|---|---|---|
| t0 | 4000 | 40.5 | 25.9 | 386.9 | 126.6 | 111.1 |
| t0u | 4000 | 161.7 | 103.1 | 802.1 | 332.5 | 284.0 |
| t0u+v | 4000 | 78.0 | 56.7 | 491.1 | 223.8 | 220.1 |
| t0u+p | 4000 | 101.5 | 54.1 | 615.3 | 224.3 | 181.0 |
| t0u+t | 4000 | 85.3 | 47.9 | 547.7 | 198.7 | 153.4 |
| t0u+vp | 4000 | 78.4 | 56.6 | 537.0 | 222.5 | 206.9 |
| t0u+vpt | 4000 | 80.9 | 58.5 | 510.6 | 227.6 | 206.0 |
| t1 | 4000 | 309.6 | 234.6 | 1324.2 | 626.4 | 531.0 |
| t2 | 4000 | 43.1 | 28.4 | 339.9 | 91.8 | 78.0 |

All nine tiers of one request take 978.9 microseconds in Go (mean; M-real 774.4). Go parity: 36,000 records compared, 0 mismatched; 13,016 blobs compared, 0 mismatched. Caveat: T0u is slower than T0u+v, probably because it is the first content tier processed and pays the first write of the user-turn blob (later tiers find the blob already stored); this was not verified in the Go source. Times include volume I/O and the means are pulled up by slow first writes (see medians). No live-path latency was measured.

**C5. Records and bytes removed per tier in P3.** The erased copies were not in the copy of the run these analyses read. The table is `scores/analysis/p3_tiers.csv` as the run wrote it. The two content columns of the user condition were recomputed from the records and the re-derived plaintext, counting a blob as kept when a surviving request of any arm references the same id: **all nine tiers agree exactly** with the run's figures. Record bytes removed could not be recomputed.

| Condition | Tier | Records touched | Redacted | Removed | Record bytes removed | Content refs | Content bytes removed | Kept (shared with survivors) | Content still readable |
|---|---|---|---|---|---|---|---|---|---|
| user (436 requests) | t0 | 436 | 436 | 0 | 11,772 | 0 | 0 | 0 | 0 |
| | t0u | 436 | 436 | 0 | 109,000 | 436 | 49,556 | 1,161 | 0 |
| | t0u+v | 436 | 436 | 0 | 221,038 | 962 | 49,556 | 1,308 | 0 |
| | t0u+p | 436 | 436 | 0 | 136,930 | 569 | 271,259 | 1,161 | 0 |
| | t0u+t | 436 | 436 | 0 | 128,170 | 526 | 52,649 | 2,001 | 0 |
| | t0u+vp | 436 | 436 | 0 | 248,968 | 1,095 | 271,259 | 1,308 | 0 |
| | t0u+vpt | 436 | 436 | 0 | 268,138 | 1,185 | 274,352 | 2,148 | 0 |
| | t1 | 436 | 436 | 0 | 514,886 | 2,327 | 937,595 | 22,697 | 0 |
| | t2 | 436 | 436 | 0 | 1,145,597 | 0 | 0 | 0 | 0 |
| tenant B (2,000 requests) | t0 | 2000 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| | t0u | 2000 | 0 | 0 | 0 | 2,000 | 218,075 | 0 | 0 |
| | t0u+v | 2000 | 0 | 0 | 0 | 4,400 | 218,222 | 0 | 0 |
| | t0u+p | 2000 | 0 | 0 | 0 | 2,600 | 1,251,778 | 0 | 0 |
| | t0u+t | 2000 | 0 | 0 | 0 | 2,400 | 233,128 | 0 | 0 |
| | t0u+vp | 2000 | 0 | 0 | 0 | 5,000 | 1,251,925 | 0 | 0 |
| | t0u+vpt | 2000 | 0 | 0 | 0 | 5,400 | 1,266,978 | 0 | 0 |
| | t1 | 2000 | 0 | 0 | 0 | 10,600 | 4,333,597 | 0 | 0 |
| | t2 | 2000 | 0 | 0 | 0 | 0 | 0 | 0 | 5,184,710 |

No metadata record was removed in either condition (records are redacted or tombstoned). User condition: 1,362,175 unique blob bytes deleted, 442 blobs of other arms removed (424,580 bytes), ledgers verifying 8 of 8. The erased user is `uA0001` with 436 requests and tenant B has 2,000 (both confirmed from the workload). For tenant erasure "content bytes removed" means made unreadable by key destruction; the blobs stay. Under user erasure some content of the erased user survives because another user sent the same text (1,161 bytes in T0u, 22,697 in T1): the paper should state this as a property of content-addressed storage.

**C6. Which figures share a replay.** From `shared_from` in the replay rows. "Own" = model calls generated for that arm and tier; "copied" = output taken from another arm or tier with the same share key (model revision, decoding, seed, layout, GPU class, prompt digest).

| Arm / tier | Requests | Calls | Own | Copied | Copied from |
|---|---|---|---|---|---|
| main / t0u | 4000 | 4800 | 4800 | 0 | |
| main / t0u+t | 4000 | 4800 | 265 | 4535 | main/t0u |
| main / t0u+v, t0u+p, t0u+vp | 4000 | 4800 | 0 | 4800 | main/t0u |
| main / t0u+vpt, t1, t2 | 4000 | 4800 | 0 | 4800 | main/t0u 4535, main/t0u+t 265 |
| main_real / t0u | 1000 | 1200 | 1200 | 0 | |
| main_real / t0u+t | 1000 | 1200 | 67 | 1133 | main_real/t0u |
| main_real / other content tiers | 1000 | 1200 | 0 | 1200 | main_real/t0u, main_real/t0u+t |
| f_model, f_all, f_hardware, f_hardware_real / t0u | 1000 | 1200 | 1200 | 0 | |
| f_template / t0u | 1000 | 1145 | 1145 | 0 | |
| f_corpus / t0u | 1000 | 1200 | 94 | 1106 | main/t0u |
| f_corpus / t0u@e05 | 1000 | 1195 | 0 | 1195 | main/t0u 1148, f_corpus/t0u 47 |
| f_corpus / t0u@e20 | 1000 | 1123 | 0 | 1123 | main/t0u 1040, f_corpus/t0u 83 |
| p4 / prov_gkeep, joint_gkeep | 1000 | 1200 | 0 | 1200 | main/t0u 1133, main/t0u+t 67 |
| p4 / joint_gdigest | 1000 | 1200 | 0 | 1200 | main/t0u |
| p4 / dep_gdigest | 1000 | 1200 | 0 | 1200 | f_model/t0u |
| r_conc, r_conc_real, seqref, seqref_real, seqref_real_nopc / t0u | 1000 | 1200 | 1200 | 0 | |
| r_seed / t0u | 1000 | 1176 | 1176 | 0 | |
| those six arms / t1 | 1000 | 1200 (1176) | 67 (r_conc 76) | rest | own t0u |

For captions: (a) every 4,000-of-4,000 figure of the main arm on T0u+t, T1 and T2 is the T0u replay plus 265 tool-live answers regenerated once; (b) no P4 cell is an independent generation; (c) the three corpus levels share one generation per unchanged prompt and only 94 calls were generated for corpus drift; (d) each P5b T1 figure reuses that arm's T0u replay, so T0u and T1 of one arm are not two measurements.

**C7. Additions after seeing data, to be labelled exploratory.** Recomputed so the label sits beside a number:

- [exploratory] Default mode, one in flight, T1, exact-match per container pair: seqref 250/250 on 4 of 4 pairs; seqref_real 250/250, 250/250, 142/250, 139/250 (2 of 4); seqref_real_nopc 250/250, 250/250, 143/250, 142/250 (2 of 4). Total 8 of 12 exact pairs.
- [exploratory] Hardware per-stratum pattern (f_hardware plain 0.200, retrieval 0.720, guardrail 0.340): B6.
- [exploratory] The audit's 24-request trace and its compiled-artifact-size predictor: not recomputed here.
- [exploratory] Everything in this file and in `EXTRA_ANALYSES_A.md`.
- Pre-registered, so not exploratory: the called / not-called split of tool strata (A8(3), A11 D2), the random-pair null (section 4, Metrics), the order control (A12 D1).

---

## B8. What the 0.072 "free text" of the metadata tier is

Script: `b08_freetext.py`. Output: `out/b08_freetext.txt`.

Method. The scorer's rule: over the JSON leaves of a record, a string leaf containing whitespace is free text; every other leaf is an identifier or number; bytes are the canonical JSON bytes of the leaf (keys and punctuation are not counted). The same rule was applied and each leaf attributed to its field. Reproduces 0.072 for T0 (178,600 of 2,474,666 leaf bytes, n = 4,000) and 0.151 for T0u+t.

Result. **All 178,600 free-text bytes of T0 are span names.** Five distinct values: "chat Qwen/Qwen2.5-1.5B-Instruct" (4,800 spans), "execute_tool stock_lookup", "execute_tool catalog_lookup", "execute_tool calculator", "execute_tool clock" (200 each). The OpenTelemetry span name has the form "operation target" and contains a space, so the whitespace rule counts it as free text. That is 44.6 bytes per record, 0.027 of all record bytes. M-real: 0.069, same cause. No leaf of the T0 record is user-written or model-written text.

In T0u+t the 0.151 is: user-turn blobs 367,393 bytes (0.664 of free text), span names 178,600 (0.323), tool-result blobs 7,520 (0.014).

What T0 does hold that derives from a person or from content (identifier leaves, bytes per request, share of leaf bytes): prompt digest 79.2 (0.128); output digest 79.2 (0.128); retrieved document ids and scores 16.8 (0.027); user id 8.0 (0.013); request id 8.0 (0.013); `lineage.tool.key` 0.7 (0.001). The tool key appears in 400 records with 249 distinct values (synthetic item keys here; with a real lookup tool it would be a customer or applicant id, personal data inside the metadata tier). 52 of 4,000 user turns are 20 bytes or shorter (median 57), so the digest of a templated prompt with a short user turn can be confirmed by guessing.

The paper can replace the open VERIFY on "0.072 free text" with: the metadata tier holds no conversation text; the 7.2 percent of leaf bytes classed as free text are span names; the tier does hold pseudonymous identifiers and content digests, listed above.

Caveat. The whitespace rule is a proxy. A one-word user turn held in a tier would be classed as an identifier, so the content-tier shares slightly undercount free text.

---

## B9. Populations behind the headline figures

Script: `b09_abstract.py`. Output: `out/b09_abstract.txt`. All counts recomputed from `raw/` and `replay/`.

Each headline figure of an earlier draft of the abstract, with its population:

| Draft abstract figure | Value | Arm / tier | Model | Population | n |
|---|---|---|---|---|---|
| "every prompt and output in four of five strata" | 3600/3600 | main / t0u | M-det (Qwen2.5-1.5B) | plain, retrieval, tool_derivable, guardrail of the full workload | 3,600 |
| "live tools reproduced at 0.338" | 135/400 | main / t0u | M-det | tool_live stratum of the full workload | 400 |
| "2,076 bytes per request" | 2075.5 | main / t0u+t, record plus encrypted blobs, uncompressed | M-det | all | 4,000 |
| "4,253 for full content" | 4252.9 | main / t2, uncompressed | M-det | all | 4,000 |
| "metadata tier averaged 1,678 bytes" | 1678.2 | main / t0, canonical JSON (OTLP 1,797.0) | M-det | all | 4,000 |
| "another GPU class reproduced 0.454" | 454/1000 | f_hardware / t0u | M-det, H100 capture, one L4 container | S1000, all five strata incl. 100 tool_live; PR 927/1000 | 1,000 |
| "default mode exact in 8 of 12 container pairs" | 8/12 | seqref / t1 (4 pairs), seqref_real / t1 (4), seqref_real_nopc / t1 (4) | M-det for the first 4, M-real for the other 8 | S1000, 250 requests per pair, one in flight | 12 pairs |
| "a swapped model reproduced 0.022" | 22/1000 | f_model / t0u | M-det capture, Qwen3-1.7B replay | S1000, all five strata; PR 909/1000 | 1,000 |

Three points about these figures:

1. The baseline for 0.454 and 0.022 is main/t0u on S1000 = 933/1000 = 0.933, which is below 1 only because 67 of 100 tool_live requests cannot rebuild their prompt on T0u. That draft abstract did not state 0.933. A reader compares 0.454 with "every output in four strata", a different population (3,600 requests, four strata) from the one 0.454 was measured on (1,000 requests, five strata).
2. The hardware figure is not "with prompts rebuilt correctly": PR was 0.927.
3. The serving-mode figures are on T1 and the hardware and model figures on T0u.

Also: "8 of 12" pools two models, and 8 of the 12 pairs are the same M-real requests run twice (prefix cache on and off).

Like-for-like comparisons (M-det, S1000 unless stated):

| Comparison | Pins honoured | Drift arm |
|---|---|---|
| GPU class, T0u, all five strata (as reported) | 933/1000 = 0.933 | 454/1000 = 0.454 |
| GPU class, T0u, four strata without tool_live | 900/900 = 1.000 | 421/900 = 0.468 |
| GPU class, T0u, requests whose prompt was rebuilt | 933/933 = 1.000 | **453/927 = 0.489** |
| Model swap, T0u, all five strata (as reported) | 933/1000 = 0.933 | 22/1000 = 0.022 |
| Model swap, T0u, four strata without tool_live | 900/900 = 1.000 | 22/900 = 0.024 |
| Model swap, T0u, requests whose prompt was rebuilt | 933/933 = 1.000 | **22/909 = 0.024** |
| M-real, GPU class, T0u, all five strata | 933/1000 = 0.933 | 495/1000 = 0.495 |
| M-real, GPU class, T0u, prompt rebuilt | 933/933 = 1.000 | 495/933 = 0.531 |
| Default mode, 16 in flight at capture (r_conc) against seqref, T1 | 1000/1000 = 1.000 | 554/1000 = 0.554 |
| Same, T0u | 933/1000 = 0.933 | 483/1000 = 0.483 |
| M-real: seqref_real against r_conc_real, T1 | 781/1000 = 0.781 | 569/1000 = 0.569 |
| Batch-invariant (main, S1000) against default one-at-a-time (seqref), M-det, T1 | 1000/1000 | 1000/1000 |
| Batch-invariant (main_real) against default one-at-a-time (seqref_real), M-real, T1 | 1000/1000 | 781/1000 = 0.781 |

No T1 replay exists for f_hardware or f_model, so a prompt-held hardware figure cannot be computed. "Prompt rebuilt" is the nearest substitute.

Like-for-like summary: on a 1,000-request subsample, among requests whose prompt was rebuilt exactly, replay on another GPU class reproduced 453 of 927 outputs (0.489) and a swapped model 22 of 909 (0.024), against 933 of 933 with pins honoured. Default-mode serving was exact in 4 of 4 container pairs on the small model and 2 of 4 on the larger one, the latter with and without prefix caching. Byte figures are uncompressed and exclude the pinned corpus, tool tables and weights.

Caveat. Conditioning on PR = 1 selects on an outcome of the replay (two-call requests whose first regenerated call differed drop out), so 0.489 slightly favours the drift arm relative to an all-requests figure. The four-strata figure (0.468) does not have that problem.

---

## Consequences for reporting the results, most important first

1. **The byte headline cannot stand alone (B1).** Compressed full content (T2, 1,595 bytes with gzip-6 per record) is smaller than the uncompressed minimal record (2,076). Like for like the minimal tier is still smaller (ratio 0.62 per record, 0.47 to 0.57 in blocks or with a dictionary), but the saving is about 0.2 to 0.6 KB per request, not 2.2 KB. The paper should report raw and compressed side by side and stop presenting storage saving as the reason for the split. The reason that survives is minimisation and erasure, not bytes.
2. **The record was incomplete, and the completed figures are known (B3).** With engine name and version, in-flight limit, prefix-cache flag, top_k and repetition_penalty, application version and chat-template digest added: T0 2,058.6 bytes (JSON) and 2,199.4 (OTLP), T0u+t 2,455.9, ratio to T2 0.530 like for like. T0 stays under 4,096 in mean, p99 and maximum, so the P2 sentence holds on its own rule. Replace 1,678 / 2,076 / 0.488 or give both. State that the application version and chat-template digest were not recorded by the run at all, and that no replay was driven from the completed record.
3. **The abstract's drift figures need their population (B9).** Give n = 1,000 and use 453 of 927 (0.489) and 22 of 909 (0.024) against 933 of 933, or the four-strata figures. Split "8 of 12" by model. The phrase "with prompts rebuilt correctly" does not fit 0.454; it fits 0.489.
4. **T1 above T2 is an encoding artefact, now fully decomposed (B2).** Content is the same size both ways; the excess is 243 bytes of overhead per reference times 5.3 references. With shared blobs stored once T1 is 4,973 (ratio 1.17), with lean references 4,437, still above T2. Present it as the cost of this reference format on small content, give the break-even rule (a reference pays only for shared blobs larger than about one reference entry).
5. **P1 and F-corpus PR are design arithmetic, shown exactly (B5, B6).** 0.338 is 135 unmutated lookups out of 400; corpus-drift PR is predicted request by request from the stored ids (300 of 300 at each level). Both should be reported as harness conformance checks. What is new and worth keeping: 32 of 94 retrieval outputs unchanged under a one-sentence passage edit; hardware and model drift breaking prompt reconstruction in two-call requests (PR 0.940 and 0.760); the hardware effect concentrated in long outputs.
6. **OR-sem needs the null beside it and a warning in tool_live (B5, B6, B7).** Wrong answers without the tool result pass cosine 0.90 in 68 percent of cases (95 percent for lookups). Report all three thresholds with the null and edit similarity, as pre-registered; the tables are in B6 and B7.
7. **The guardrail stratum must be described for what it is (B4).** Under honoured pins it is a second plain stratum: decision and delivered text match 400 of 400 and 100 of 100 because the model text matches. 88 of 400 M-det requests were allowed. The informative numbers are from the drift arms: decision match 0.72 to 1.00 when text match is 0.00 to 0.83, every block decision kept. The rule id was not recorded, so rule-level attribution is untested. Either report these or rename the stratum.
8. **Six of the seven pre-registered reporting gaps can be closed with tables (B7).** OR-sem thresholds and edit similarity, per-stratum drift gaps, delivered and decision match, Go time per record (T0 40.5 microseconds mean, all nine tiers 0.98 ms per request), P3 records and bytes per tier (content columns independently reproduced), and the replay-sharing table. The seventh is a labelling fix: mark the container-pair counts, the hardware per-stratum pattern and every analysis in the two EXTRA files as exploratory.
9. **The "0.072 free text" has a one-line answer (B8).** It is span names, 44.6 bytes per record. The metadata tier holds no conversation text. It does hold user id, prompt and output digests, retrieved-document ids and tool lookup keys; the paper should list these as the personal-data surface of the tier.
10. **Captions must say which figures are one generation (B7 C6).** No P4 cell and no T1, T2 or T0u+t figure of the main arm is an independent replay; corpus drift generated 94 model calls.
