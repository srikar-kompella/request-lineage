# EXTRA ANALYSES C (post hoc, not pre-registered)

Note for readers. This file is a working analysis record. Where it speaks of "the paper", of a draft or of section numbers, it means the draft current when this file was written (2026-11-26); such statements may not hold for the published version. Statements about the data are unaffected.

Run: `main_2026-11-16_143003`. Date of analysis: 2026-11-26. No new model calls, no new runs. Everything below was computed from files the finished run already holds, plus a reading of the harness code the run was launched from.

**Status of every result in this file: post hoc, not pre-registered, exploratory.** None of it may be presented as a pre-registered outcome. Where a number is a pre-registered quantity that the run itself wrote (the order control, P0, P3, P6), the text says so; its use here is still post hoc.

Purpose. Two limits of the study are examined. (1) The fields the record lacked for exact replay were identified and sized, but no replay was run from the completed record. (2) The Go Collector processor was measured offline, not on the live path. No new runs were made. This file finds what the existing data legitimately shows on both points, and where it stops.

Scripts: `analysis/posthoc/c_common.py` (helpers, builds on `a_common.py` and `lib.py`) and `c00`, `c10`, `c20`, `c30`, `c40`, `c50`. Each is run as `python3 -I analysis/posthoc/c_XX.py --run-dir <run directory>` (or with `RUN=`), writes nothing into the run directory, and saves its printout to `analysis/posthoc/out/c_XX.txt`. Nothing is imported from the harness.

Harness code read for C2: the code the main run was launched from. Line numbers quoted in this file refer to that code. The comment edits made for this repository kept the line numbering of every non-test source file (see the repository README, code changes).

Names. Containers are named by the last six characters of the Modal task id. An engine is a container name plus the index of the engine start inside it, for example `XB205R.3` is the fourth engine that container started. M-det is Qwen2.5-1.5B-Instruct, M-real is Qwen2.5-7B-Instruct.

---

## C0. Verification of the reading of the data

Script: `c00_verify.py`. Output: `out/c00_verify.txt`. 19 of 19 known figures reproduced exactly with this series' own loaders before anything new was computed:

| # | Known figure | Source of the known value | Reproduced |
|---|---|---|---|
| 1 | main T0u OR-exact 3,735 of 4,000 | ANALYSIS_REPORT, A0 | 3,735 / 4,000 |
| 2 | seqref_real T1 781 of 1,000 | ANALYSIS_REPORT | 781 |
| 3 | seqref_real_nopc T1 785 of 1,000 | ANALYSIS_REPORT | 785 |
| 4 | r_conc T1 554, r_conc_real T1 569 | ANALYSIS_REPORT | 554, 569 |
| 5 | f_hardware T0u 454 of 1,000, PR 927, prompt-rebuilt subset 453 of 927 | report, draft section V-B | 454, 927, 453 |
| 6 | f_hardware_real 495 of 1,000, subset 495 of 933 | report, draft section V-B | 495, 495, 933 |
| 7 | f_model T0u OR-exact 22, PR 909 | report | 22, 909 |
| 8 | order control 696 (M-det), 581 (M-real) of 1,000 | report, `scores/order_control_*.csv` | 696, 581 |
| 9 | eight per-shard default-mode M-real counts 250, 250, 139, 142, 250, 142, 250, 143 | A1(a), RESULTS_AUDIT C1 | same |
| 10 | P0 cross-container first-call matches 1,500 of 1,500 per model | `scores/p0_*.csv`, A5 | 1,500, 1,500 |
| 11 | Go T0 mean 40.5 microseconds, n 4,000 | B7 (C4), draft section V-D | 40.5, 4,000 |
| 12 | Go all nine tiers 978.9 microseconds per request ("0.98 ms") | B7 | 978.9 |
| 13 | Python reference T0 mean 126.6 microseconds | B7 | 126.6 |
| 14 | Go parity, main arm: 36,000 records, 13,016 blobs, 0 mismatched | `scores/go_parity_main.json`, draft section IV-A | same |
| 15 | 38 batch-invariant H100 container pairs agree on 10,324 of 10,324 shared prompts | A5, draft section V-A | 38, 10,324, 10,324 |
| 16 | requests per second, main 18.83, r_conc 41.79 | A3 | 18.83, 41.79 |
| 17 | `scores/reproduce.txt` "ALL 37535 CHECKS PASSED" | run file | same |
| 18 | journal: 138 submitted, 138 ok, no failure or retry event | A6 | 138, 138, 0 |
| 19 | T0 canonical JSON mean 1,678.2 bytes, n 4,000 | report, B0 | 1,678.2, 4,000 |

Where the "40.5 microseconds for T0, 0.98 ms for all nine tiers" came from: the field `processing_ns` in `records/<arm>/_<shard>.go_sizes.jsonl`, written by the Go file command (see C4a for exactly what it times).

---

## C1. Retrospective field-match table

Script: `c10_field_match.py`. Outputs: `out/c10_field_match.txt` (every pair with every value), `out/c10_pair_table.md`, `out/c10_pairs.json`.

### C1 result first

- **Batch-invariant mode.** In every capture/replay engine pair where all completed-record fields the run can observe were equal on both sides, replay was exact: **13 of 13 engine pairs, 6,000 of 6,000 requests** (M-det 5,000 over 9 pairs, M-real 1,000 over 4 pairs; 21 engine starts in 14 containers; 12 distinct container pairs). Where exactly one field differed (GPU class, 6 pairs), replay was exact on 948 of 1,860 requests and no pair was fully exact. Where three differed (model swap, 6 pairs), 22 of 909.
- **Default mode.** All observable completed-record fields equal did **not** coincide with exact replay: 12 engine pairs, 2,566 of 3,000 requests, 8 pairs fully exact and 4 not. The 4 inexact pairs are exactly the 4 where the compiled-artifact marker (component B) differs between the two engines; that marker is not a completed-record field. Where exactly one field differed (in-flight, 16 at capture and 1 at replay, 6 pairs), 1,123 of 2,000 and no pair fully exact.
- **Evidence by field.** Of the eight fields absent from the record, only the in-flight number was ever varied alone between a capture and its replay, and only in default mode. The prefix-cache flag was varied only across arms (C3). The engine name, engine version and engine-applied top-k took one value on all 76 engines. The repetition penalty and the chat template changed only together with the model. The application version and a chat-template digest cannot be recovered from any file of the run.
- **So the data supports "exact whenever all were equal, under batch-invariant mode" and does not support "each of the eight is needed", nor "all equal is enough" in default mode.**

### What was compared, and where each value came from

Unit. One engine pair: the engine start that generated the capture and the engine start that generated the compared replay output, per replay arm and replay shard. A container that restarted its engine counts as a new engine. Each request is attributed to the engine that really generated the compared output (`generated_by_task`, plus the engine of that task and model that was alive at the generation time), so a copied row is never counted under a container that did not generate it.

Requests counted. Prompt held fixed and output generated in the arm itself. For the eight arms with a T1 replay that is every T1 request. For the drift arms, which have only a T0u replay, it is the requests whose prompt was rebuilt (PR = 1). Exact-match counts are the `or_exact` column of `scores/<arm>.csv`. Arms with no such requests are listed at the end of this section.

Fields and sources:

| Field | Group | Source of the value |
|---|---|---|
| Engine name | I (absent from record) | `sidecars/engine.<task>.<k>.json`, field `engine` |
| Engine version | I | engine record `vllm_version`, and the log line `Initializing a V1 LLM engine (v0.33.0)` |
| In-flight number | I | client side. Capture: `raw/<arm>/<shard>.engine.<task>.json`, field `in_flight`. Replay: `replay/<arm>/_<shard>.engine.<task>.json`, field `window` |
| Prefix-cache flag | I | `enable_prefix_caching=...` in the engine's config log line |
| top_k, repetition_penalty as applied | I | engine log line `Default vLLM sampling parameters have been overridden by the model's generation_config.json: {...}`. The client never sent them and the engine logs no per-request sampling parameters |
| Application / harness version | I | **not recorded anywhere** (sidecars give Python 3.11.12 only). Not compared. All containers ran one image of one Modal app launch, so it was equal by construction, not by observation |
| Chat-template digest | I | **not recoverable**: no template text or hash is in any log or file of the run. Proxy used: the tokenizer snapshot path and `tokenizer_revision` in the engine config line, and the log line `chat template content format 'string'` |
| Batch-invariant flag, requested | II (record holds it) | engine record `batch_invariant_requested` (the plan) |
| Batch-invariant flag, as set | II | engine record `batch_invariant_actual`, read by the harness from `/proc/<pid>/environ` of the engine process (`env_source = proc` on 76 of 76 engines) |
| temperature, top_p, max_tokens, seed | II | `decoding` and `seed` of the capture rows (`raw/<arm>/*.outputs.jsonl`) and of the replay rows (`replay/<arm>/<tier>/*.jsonl`): what the client sent on each side |
| GPU class, driver | II | engine record `gpu` (from `nvidia-smi`) |
| Model repo and revision | II | engine record, confirmed by the snapshot path in the log |
| Attention backend and FlashAttention version | III (not in the completed record) | engine log |
| Compiled-artifact size marker | III | engine log line `collected artifacts: ... N bytes total`, classed as in A1(b): M-real base, A, B, A+B; M-det single. Batch-invariant engines log no such line |
| Compile-cache key | III | engine log, directory hash of the torch.compile cache |

Values over all 76 engines: engine name `vllm` 76; version 0.33.0 76; driver 610.57.04 76 (the two L4 engines included); top_k 20 on 76; repetition_penalty 1.1 on the 35 M-det engines, 1.05 on the 38 M-real engines, none logged on the 3 replacement-model engines; prefix caching on 68, off 8; batch-invariant requested equals batch-invariant set on 76 of 76; engine `--seed 0`, dtype bfloat16 and attention backend FLASH_ATTN on 76; FlashAttention version 3 on the 74 H100 engines and 2 on the 2 L4 engines.

Seed handling. The engine was started with `--seed 0` everywhere. The client sent the per-request seed stored in the record on both sides (equal on 17,000 of 17,000 request replays, `c20`).

### Pair table

50 rows, 43 distinct engine pairs, 35 distinct container pairs, 13,769 requests with the prompt held fixed, 10,659 exact. "In flight", "Prefix cache", "GPU", "FlashAttn" and "Artifact variant" show one value when both sides are equal and "x to y" (capture to replay) when they differ. Engine name (vllm), engine version (0.33.0), driver (610.57.04), top_k (20), batch-invariant requested equal to set, and client temperature, top_p, max_tokens and seed were equal within every pair of this table and are not repeated per row. Client decoding was temperature 0.0, top_p 1.0, max_tokens 256 in every arm except r_seed (temperature 0.7).

| Arm | Shard | Capture engine | Replay engine | In flight | Prefix cache | top_k / rep. penalty | GPU | FlashAttn | Artifact variant | Completed-record fields differing | Other logged differences | Exact / n |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| main | 000 | 5VQCDR.0 | XB205R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 001 | ABQNRR.0 | 7NDPDR.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 002 | P6B3CR.0 | 7VGQ6R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 003 | ABQNRR.0 | EFDZ0R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 004 | 5VQCDR.0 | XB205R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 005 | ABQNRR.0 | 7NDPDR.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 006 | P6B3CR.0 | 7VGQ6R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 007 | 5VQCDR.0 | EFDZ0R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main_real | 000 | ABQNRR.1 | XB205R.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| main_real | 001 | P6B3CR.1 | 7NDPDR.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| main_real | 002 | 5VQCDR.1 | 7VGQ6R.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| main_real | 003 | ABQNRR.1 | EFDZ0R.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| r_seed | 000 | 1646DR.0 | A7M27R.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| r_seed | 001 | 0MV7XR.0 | EDMSER.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| r_seed | 002 | F822XR.0 | XMNJQR.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| r_seed | 003 | 1646DR.0 | ESJQMR.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| f_hardware | 000 | P6B3CR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 63/110 |
| f_hardware | 000 | 5VQCDR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 73/178 |
| f_hardware | 000 | ABQNRR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 86/174 |
| f_hardware | 001 | P6B3CR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 62/127 |
| f_hardware | 001 | 5VQCDR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 90/164 |
| f_hardware | 001 | ABQNRR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 79/174 |
| f_hardware_real | 000 | ABQNRR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 125/229 |
| f_hardware_real | 001 | P6B3CR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 125/234 |
| f_hardware_real | 002 | 5VQCDR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 129/236 |
| f_hardware_real | 003 | ABQNRR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 116/234 |
| f_model | 000 | P6B3CR.0 | XB205R.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | model, repetition_penalty, chat template (model files, proxy) | compile-cache key | 3/108 |
| f_model | 000 | 5VQCDR.0 | XB205R.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | same three | compile-cache key | 6/176 |
| f_model | 000 | ABQNRR.0 | XB205R.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | same three | compile-cache key | 7/168 |
| f_model | 001 | P6B3CR.0 | 7NDPDR.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | same three | compile-cache key | 1/124 |
| f_model | 001 | 5VQCDR.0 | 7NDPDR.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | same three | compile-cache key | 2/161 |
| f_model | 001 | ABQNRR.0 | 7NDPDR.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | same three | compile-cache key | 3/172 |
| seqref | 000 | HEARRR.0 | K4PMXR.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref | 001 | X6WK3R.0 | S25ZTR.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref | 002 | 76281R.0 | R4VB8R.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref | 003 | S5FAAR.0 | V4QP1R.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref_real | 000 | XTEJCR.0 | 5KAKKR.0 | 1 | True | 20 / 1.05 | H100 | 3 | base | none | none | 250/250 |
| seqref_real | 001 | MD6HCR.0 | 0F3W1R.0 | 1 | True | 20 / 1.05 | H100 | 3 | base | none | none | 250/250 |
| seqref_real | 002 | 7Y9BTR.0 | WRWJMR.0 | 1 | True | 20 / 1.05 | H100 | 3 | A to B | none | artifact component B | 139/250 |
| seqref_real | 003 | QWCKKR.0 | TCAD3R.0 | 1 | True | 20 / 1.05 | H100 | 3 | A to A+B | none | artifact component B | 142/250 |
| seqref_real_nopc | 000 | H29YBR.0 | JY3ZNR.0 | 1 | False | 20 / 1.05 | H100 | 3 | base | none | none | 250/250 |
| seqref_real_nopc | 001 | 17AEZR.0 | 3NVPJR.0 | 1 | False | 20 / 1.05 | H100 | 3 | B to base | none | artifact component B | 142/250 |
| seqref_real_nopc | 002 | 4P5JKR.0 | D7C5RR.0 | 1 | False | 20 / 1.05 | H100 | 3 | A to base | none | artifact variant (component A only) | 250/250 |
| seqref_real_nopc | 003 | Q0CXQR.0 | EJ8VVR.0 | 1 | False | 20 / 1.05 | H100 | 3 | base to A+B | none | artifact component B | 143/250 |
| r_conc | 000 | TWZ40R.0 | 845Z8R.0 | 16 to 1 | True | 20 / 1.1 | H100 | 3 | single | in-flight | none | 261/500 |
| r_conc | 001 | MQF5RR.0 | 07VXYR.0 | 16 to 1 | True | 20 / 1.1 | H100 | 3 | single | in-flight | none | 293/500 |
| r_conc_real | 000 | KF19NR.0 | 14REFR.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | A to base | in-flight | artifact variant (component A only) | 152/250 |
| r_conc_real | 001 | AZPJTR.0 | V19CVR.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | base to B | in-flight | artifact component B | 142/250 |
| r_conc_real | 002 | J6308R.0 | Z8T26R.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | A to B | in-flight | artifact component B | 146/250 |
| r_conc_real | 003 | 720Y8R.0 | 8GT2XR.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | base | in-flight | none | 129/250 |

Arms with no prompt-fixed requests of their own, so not in the table:

- **f_template** and **f_all**: the prompt changes by design in all 1,000 requests (PR 0 of 1,000). Their engine pairs are equal on every completed-record field (f_template) or differ in the model (f_all).
- **f_corpus**: the 839 requests whose prompt was unchanged are copies of the main T0u generation (already counted under main). The 94 model calls it generated all have a changed prompt.
- **p4**: every row is a copy of a main or f_model generation.
- **p3** survivor replays: their rows are not in this copy of the run.

### Contingency

"Completed-record fields" here means the fourteen that can be observed: engine name, engine version, in-flight, prefix-cache flag, top_k, repetition_penalty (six of the eight missing fields), plus the batch-invariant flag, temperature, top_p, max_tokens, seed, GPU class, driver and model repo with revision (held by the record already). The application version and the chat-template digest are outside the comparison; the chat template enters only through its proxy (it differs when the model files differ).

**Batch-invariant mode on both sides**

| Completed-record fields | Engine pairs | Fully exact pairs | Requests | Exact | Rate | Arms |
|---|---|---|---|---|---|---|
| All equal | 13 | 13 | 6,000 | 6,000 | 1.000 | main 5 pairs (4,000), main_real 4 (1,000), r_seed 4 (1,000) |
| Exactly one differs: GPU class | 6 | 0 | 1,860 | 948 | 0.510 | f_hardware 3 (453 of 927), f_hardware_real 3 (495 of 933) |
| Three differ: model, repetition_penalty, chat template | 6 | 0 | 909 | 22 | 0.024 | f_model 6 |

In the all-equal row no field outside the completed record differed either (the artifact marker is not logged by batch-invariant engines, so it is unknown, not equal). In the GPU-class row two logged things outside the completed record also differ in all 6 pairs: the FlashAttention version (3 on H100, 2 on L4) and the compile-cache key. The driver did **not** differ (610.57.04 on both classes). In-flight values inside the all-equal row: 16 on both sides in 9 pairs, 1 on both sides in 4 pairs (r_seed).

**Default mode on both sides**

| Completed-record fields | Engine pairs | Fully exact pairs | Requests | Exact | Rate | Arms |
|---|---|---|---|---|---|---|
| All equal | 12 | 8 | 3,000 | 2,566 | 0.855 | seqref 4, seqref_real 4, seqref_real_nopc 4 |
| of which nothing else logged differs | 7 | 7 | 1,750 | 1,750 | 1.000 | |
| of which artifact component A differs only | 1 | 1 | 250 | 250 | 1.000 | seqref_real_nopc 002 |
| of which artifact component B differs | 4 | 0 | 1,000 | 566 | 0.566 | seqref_real 002, 003; seqref_real_nopc 001, 003 |
| Exactly one differs: in-flight (16 to 1) | 6 | 0 | 2,000 | 1,123 | 0.562 | r_conc 2, r_conc_real 4 |
| of which artifact component B equal | 4 | 0 | 1,500 | 835 | 0.557 | r_conc 000, 001 (single variant); r_conc_real 000, 003 |
| of which artifact component B differs | 2 | 0 | 500 | 288 | 0.576 | r_conc_real 001, 002 |
| More than one differs | 0 | | | | | |

By model, all-equal row: M-det 4 pairs, 1,000 of 1,000. M-real 8 pairs, 1,566 of 2,000, 4 pairs fully exact.

**Supplementary pairs with all fields equal that are not capture/replay pairs of one arm**

- P0 (pre-registered gate, `scores/p0_*.csv`): batch-invariant, 16 in flight, three containers per group. Cross-container first-call matches 1,500 of 1,500 on M-det (3 container pairs) and 1,500 of 1,500 on M-real (6 container pairs). Repeats inside one container: 1,500 of 1,500 on each model.
- All batch-invariant H100 containers that generated the same prompt (A5, reproduced in C0): 38 container pairs, 10,324 of 10,324 shared prompts at call level. These include pairs with different shard composition and request order.
- Order control (pre-registered, A12 D1; default mode, one request in flight on both sides, all fourteen fields equal, request order and shard partition different): 696 of 1,000 on M-det (8 engine pairs, 70 to 104 of 125 each, all engines the single artifact variant) and 581 of 1,000 on M-real (16 engine pairs, none exact). So in default mode, even on M-det where no artifact difference exists, equal fields were not enough once request order differed. Request order is not a field of the completed record.

### Reading of the contingency, with the confounds

1. **"All eight equal" coincided with exact replay everywhere in batch-invariant mode, and not in default mode.** Batch-invariant: 13 of 13 pairs here, 9 of 9 P0 pairs, 38 of 38 container pairs at call level. Default: 8 of 12 same-order pairs, 0 of 24 order-control engine pairs (8 M-det, 16 M-real).
2. **Thirteen pairs is a small number of clusters.** 13 of 13 does not exclude a per-pair failure probability of up to about 0.21 (one-sided 95 percent, 0.05^(1/13) = 0.794). The 6,000 requests are not 6,000 independent trials.
3. **Fields with ablation evidence (varied alone among completed-record fields, replay not exact):**
   - GPU class, batch-invariant mode: 948 of 1,860. Confounded with the FlashAttention version and the compile-cache key, one L4 container, one direction. Not confounded with the driver.
   - In-flight number, default mode only: 1,123 of 2,000. On the 4 pairs free of the artifact marker difference: 835 of 1,500. Confounded by nature: in default mode a different in-flight number is a different batch composition, request order and cache state.
4. **Fields varied only together with others:** repetition_penalty and chat template (with the model, f_model).
5. **Fields varied only across arms, never inside a capture/replay pair:** prefix-cache flag and batch-invariant flag (C3 rows 3 and 5).
6. **Fields only ever held equal:** engine name, engine version, top_k, driver, temperature, top_p, max_tokens, seed, and by construction the application version. For these the run has no evidence that they matter and no evidence that they do not.
7. **Default-mode pairs with every listed field equal that still diverged:** 4 pairs (seqref_real 002 and 003, seqref_real_nopc 001 and 003). All 24 default-mode M-real engines of those arms agree on every field of this table and on every other value A1(b) parsed. The one logged quantity that separates them is artifact component B (post hoc marker, 8 of 8 pairs, found after about ten other features were examined; mechanism unverified). The in-flight row repeats the pattern weakly: B-equal pairs 835 of 1,500, B-different pairs 288 of 500, no visible effect there because the in-flight change already breaks exactness.

---

## C2. Where the replay took each value from

Read from the harness code the main run was launched from. "Record" means the lineage record the replay tool loaded (`replay/replay.py` line 328, `load_records`), parsed in `replay/view.py`. "Testbed" means the arm table, the plan or the container image.

### Taken from the lineage record

| Value | Record attribute, parsed at | Used at |
|---|---|---|
| Model repo | `gen_ai.request.model`, `replay/view.py` line 61 | `replay/replay.py` lines 164 to 165 (`model_for` looks the repo and revision up in `stores/models.json`, `shim/stores.py` lines 45 to 49, and fails if the store does not know them); line 152 passes `repo@revision` to the engine router |
| Model revision | `lineage.model.revision`, `view.py` line 61 | same |
| temperature, top_p, seed, max_tokens | `gen_ai.request.*`, `view.py` lines 46 to 48 | `replay.py` line 200 (`dec = v.decoding`), sent at lines 152 to 153; request body built in `gateway/engine_client.py` lines 28 to 29 |
| Template id and version | `gen_ai.prompt.name`, `gen_ai.prompt.version`, `view.py` line 49 | `replay.py` lines 168 to 174 |
| Corpus version and document ids | `lineage.corpus.version`, `gen_ai.retrieval.documents`, `view.py` lines 53 to 54 | `replay.py` lines 186 to 187 |
| Tool table version, tool key | `view.py` lines 63 to 66 | `replay.py` lines 190 to 193 |
| Guardrail ruleset version | `view.py` line 69 | `replay.py` line 201 |
| Request timestamp (date variable, clock offset) | span start time, `view.py` line 57 | `replay.py` lines 191, 213 |
| Held content (user turn, tool results, and so on) | content references, `view.py` lines 98 to 107, each blob decrypted and checked against its recorded SHA-256 | `replay.py` lines 202 to 251 |

One qualification on the model. The record names the model, but the engine that serves it was started by the plan before any record was read: `modal_app/plan.py` lines 147 to 156 (`replay_models` from the arm table and `common/constants.py` lines 9 to 18), `modal_app/stages.py` lines 692 and 458 (`--revision` from `C.MODELS`). The router then refuses a request whose `repo@revision` it does not serve (`stages.py` lines 398 to 403). So the model revision was read from the record and checked against an engine chosen by the testbed. It was not used to start the engine.

### Taken from the testbed configuration, not from the record

| Field | In the stored record? | Where the replay value came from |
|---|---|---|
| Engine name and version | no | container image: `modal_app/app.py` lines 40 and 51 (`vllm==0.33.0`); checked against the pin at `stages.py` lines 589 to 591 (`common/constants.py` line 8) |
| Batch-invariant flag | yes, `lineage.engine.batch_invariant` (written at `gateway/gateway.py` line 68) | the replay **arm's** layout: `common/arms.py` lines 43 to 59, `common/constants.py` lines 39 to 44, `plan.py` line 170, environment built at `common/engine_env.py` lines 29 to 36, checked against the layout at `stages.py` lines 839 to 847. `replay/view.py` never reads the record's flag (`_handles`, lines 40 to 73) |
| In-flight number | only as the layout code `lineage.engine.layout` (`gateway.py` line 67) | the replay arm's layout: `replay.py` line 305 (`LAYOUTS[cfg["layout"]]["in_flight"]`). The record's layout code is not read |
| Prefix-cache flag | no | the replay arm's `engine_flags`: `arms.py` lines 57 to 59 and 91 to 93, `plan.py` lines 170 to 173, `stages.py` lines 693 to 694 and 470 to 474 |
| top_k, repetition_penalty | no | never sent by the client (`engine_client.py` lines 28 to 29 send model, messages, temperature, top_p, seed, max_tokens and the model's request kwargs only). The engine applied the `generation_config.json` of the model snapshot it loaded (engine log). They followed from the model files, which the testbed pinned |
| GPU class | yes, `lineage.hardware.gpu_class` (`gateway.py` line 65) | the Modal function of the replay arm: `arms.py` `gpu` column, `app.py` function decorators, `stages.py` lines 824 to 826; `replay.py` line 90 reads `LINEAGE_GPU_CLASS` from the environment for labelling. The record's value is not read by replay. The scorer compares capture and replay GPU class only to label a failure (`analysis/score.py` line 99) |
| Driver | yes, `lineage.hardware.driver` (`gateway.py` line 66) | whatever the replay container had (`stages.py` lines 524 to 533, `nvidia-smi`). Not read from the record and not checked against it by any code |
| Application version | no, and in no file of the run | the same harness directory baked into the one image (`app.py` line 59) |
| Chat template | no | the tokenizer files of the model snapshot the engine loaded (engine config log line, `tokenizer=...`). Implied by the model revision, not stated |
| Model request kwargs (`chat_template_kwargs` for the replacement model) | no | `stores/models.json`, built from `common/constants.py` lines 9 to 16; passed at `replay.py` line 153 |
| Engine start flags (`--seed 0`, `--max-model-len 4096`, `--gpu-memory-utilization 0.9`) | no | `stages.py` lines 458 to 459 |

### Count

Counting as in C1: fourteen observable completed-record fields.

- **Read from the record: five.** Model (repo and revision), temperature, top_p, max_tokens, seed.
- **Supplied by the testbed configuration: nine.** Engine name, engine version, in-flight number and prefix-cache flag (arm table, plan and image); top_k and repetition_penalty (through the pinned model files; never sent by the client); batch-invariant flag, GPU class and driver.
- Of the **eight fields the record lacked**, none was parsed from a record, since none was in it. Six are among the nine above. The other two cannot be observed: the application version was fixed by one image, and the chat template by the pinned model files.
- Of the fields **the record already held**, the batch-invariant flag, the GPU class and the driver were written into the record and **never read by the replay tool**. Replay honoured them because the arm table set the same values.

### Retrospective consistency check (script `c20_record_vs_replay.py`)

For the fields the record already holds, the recorded value of each request was compared with the condition of the replay that generated its output. 17,000 request replays over 14 arms:

| Recorded field | Recorded value equals replay condition |
|---|---|
| temperature, top_p, max_tokens, seed | 17,000 of 17,000 each |
| batch-invariant flag | 17,000 of 17,000 |
| driver | 17,000 of 17,000 |
| GPU class | 15,000 of 17,000. The 2,000 that differ are f_hardware and f_hardware_real, by design |
| model repo and revision | 15,000 of 17,000. The 2,000 that differ are f_model and f_all, by design |
| record's layout code against the replay's in-flight number | 15,000 of 17,000. The 2,000 that differ are r_conc and r_conc_real, by design |

So in the 13 batch-invariant all-equal pairs (6,000 requests), every condition the record held matched the replay's condition on 6,000 of 6,000 requests.

### The honest wording this determines

"Replay ran under conditions equal to capture on all fourteen observable fields. Five of them (model with revision, temperature, top-p, token cap, seed) were read from the record. The other nine (engine name, engine version, serving mode, in-flight limit, prefix-cache setting, engine-applied top-k, engine-applied repetition penalty, GPU class, driver) were supplied by the testbed configuration, not parsed from the record. Three of those nine were already in the record (serving mode, GPU class, driver) and the replay tool did not read them; the recorded values matched the replay conditions on every request outside the arms built to change them."

---

## C3. Natural single-field experiments already in the run

Script: `c30_single_field.py`. Output: `out/c30_single_field.txt`. Request level. A request counts when every model-call prompt is identical on both sides, and is exact when the final model output is equal after the scorer's normalisation. "All honoured, same ids" is the exact-match rate of the same request ids in an arm where field X was honoured.

| # | Field X not honoured | Existing comparison | Exact with X changed | All honoured, same ids | Clean or confounded |
|---|---|---|---|---|---|
| 1a | GPU class | F-hardware, M-det, batch-invariant, H100 to L4, T0u, prompt rebuilt | 453 / 927 = 0.489 | 927 / 927 (main, H100 to H100) | **Confounded.** FlashAttention 3 to 2 and the compile-cache key change with the GPU. One L4 container, one direction. Driver equal |
| 1b | GPU class | same, M-real | 495 / 933 = 0.531 | 933 / 933 (main_real) | Same confounds; the M-real engine was the second engine in the L4 container |
| 2a | In-flight number (16 to 1) | R-conc, M-det, default mode, T1 | 554 / 1,000 | 1,000 / 1,000 (seqref, default, 1 to 1, same order); 1,000 / 1,000 (main, batch-invariant, 16 to 16) | Free of the artifact marker (one variant on all M-det engines). **Confounded by nature**: in default mode a change of in-flight number changes batch composition, request order and cache state together |
| 2b | In-flight number (16 to 1) | R-conc, M-real, default mode, T1 | 569 / 1,000 | 781 / 1,000 (seqref_real, itself mixed: 2 exact pairs, 2 not); 1,000 / 1,000 (main_real) | **Confounded** as 2a, and with the artifact marker: component B differs in 2 of 4 pairs (142 and 146 of 250); B-equal pairs 152 and 129 of 250 |
| 3 | Prefix-cache flag (on against off) | Cross-arm, M-real, default mode, 1 in flight, same shards and same request order: a seqref_real engine against a seqref_real_nopc engine | shard 000, base against base: 171 / 250 = 0.684. Shard 001, base against base: 190 / 250 = 0.760 | 250 / 250 in seqref_real 000 and 001 and in seqref_real_nopc 000 | **Clean on these two comparisons** (same artifact variant, same order, every other field equal). Two independent comparisons only. Not a capture/replay pair of one arm. On shards 002 and 003, and with the B-carrying capture of shard 001, the figure is 137 to 143 of 250 and is confounded with the artifact variant |
| 4a | Request order and shard partition (not a record field) | Order control, pre-registered: seqref capture against R-conc replay, M-det, default, 1 in flight both sides, first-call outputs | 696 / 1,000 | 1,000 / 1,000 (seqref, same order) | Clean of the artifact marker. Order, shard partition and cache state change together. No cache-off counterpart on M-det |
| 4b | Request order | same, M-real | 581 / 1,000 | 781 / 1,000 | **Confounded** with the artifact marker |
| 5a | Batch-invariant flag (on against off) | Cross-arm, capture against capture, 16 in flight both, H100: main against R-conc, M-det | 527 / 994 same-prompt requests | 994 / 994 (main T1, flag on both sides) | **Confounded** with batch composition (main shards hold 500 requests of the 4,000-request mix, R-conc shards 500 of S1000). That is the dependence the flag removes, so the comparison shows default mode differing from batch-invariant mode, not a clean flag effect. No arm repeats a default-mode 16-in-flight capture |
| 5b | Batch-invariant flag | same, M-real | 584 / 1,000 | 1,000 / 1,000 | Same |
| 6 | Model (alias floated to the replacement model) | F-model, T0u, prompt rebuilt | 22 / 909 = 0.024 | 909 / 909 (main) | **Not single-field.** The replacement model also has no repetition penalty, its own chat template and an extra request kwarg. A control, as the paper says |
| 7 | Template version (a pin, not a serving field) | F-template, T0u | OR-exact 183 / 1,000, PR 0 / 1,000 | OR-exact 933 / 1,000, PR 933 / 1,000 (main T0u) | Clean as a pin ablation. The prompt changes by design, so there is no prompt-fixed subset. Author-chosen edit |
| 8 | Corpus version (a pin) | F-corpus, T0u, 10% of passages edited | OR-exact 871 / 1,000, PR 839 / 1,000. On the 94 retrieval requests whose prompt changed: 32 / 94 identical output | 933 / 1,000 and 933 / 1,000; 94 / 94 on those ids | Clean as a pin ablation. Only 94 model calls were generated; the 839 unchanged requests are copies of the main replay |
| 9 | Recorded seed | R-seed, temperature 0.7, batch-invariant, 1 in flight | **No ablation exists.** Seed honoured: 1,000 / 1,000 on T1. No arm replays with a different or missing seed | same row | Shows a recorded seed reproduces sampled output. Says nothing measured about a seed not honoured. For scale only: with the seed equal and the temperature different (0.7 against 0), 138 of 962 same-prompt requests agree, and the first-call output differs in 801 of 1,000 requests, so the 1,000 of 1,000 is not a degenerate case |
| 10 | Tool result held (content, not a field) | main, tool-live stratum, T0u against T0u+t | 135 / 400 | 400 / 400 | By design (30% of live rows mutated, clock always differs) |

Clean single-field evidence in the run, in one sentence each:

- **Prefix-cache flag:** two clean cross-arm comparisons, 171 and 190 of 250.
- **In-flight number in default mode:** 554 of 1,000 on M-det, with the caveat that in default mode this cannot be separated from order and cache state.
- **Request order in default mode on M-det:** 696 of 1,000 (pre-registered control).
- **Template and corpus pins:** clean, by design.

Everything else is either confounded (GPU class with the attention kernel version; M-real default-mode arms with the artifact marker; model swap with decoding defaults and template) or was never varied.

---

## C4. Processor cost against the serving path, from existing timings only

Script: `c40_processor_cost.py`. Outputs: `out/c40_processor_cost.txt`, `.json`.

### (a) Where the timing data is and what it times

- **Go:** `records/<arm>/_<shard>.go_sizes.jsonl`, field `processing_ns`, one row per request and tier, for all 8 capture arms (34 shard files, 99,000 rows). Written by the file command `lineage-file` (`processor/go/cmd/lineage-file/main.go`). The timer starts at line 156 and stops at line 170. It covers the projection (`lineagerecord.Project`), encryption and file write of every content blob (`store.Put`), and canonical JSON serialisation of the record. It excludes parsing the input line, decoding spans, writing the output line and computing the OTLP size. The Collector component (`lineageprocessor/processor.go` lines 75 and 80) calls the same `Project` and `store.Put`; the file command is those calls without a Collector around them.
- **Python reference:** `records/<arm>/_<shard>.timing.jsonl`, `t_start` and `t_end` per request and tier (`processor/reference.py` lines 329 to 331). Covers `project()` with blob writes, without serialisation, so it times slightly less work than the Go figure.
- Both ran in a CPU container of the run, one process, one sequential loop over a shard file. The CPU model is not recorded.

**Go processor, main arm (M-det, n = 4,000 per tier), microseconds per record**

| Tier | Mean | p50 | p95 | p99 | Max |
|---|---|---|---|---|---|
| T0 | 40.5 | 25.9 | 82.5 | 386.9 | 1,844.6 |
| T0u | 161.7 | 103.0 | 342.9 | 802.1 | 9,410.4 |
| T0u+v | 78.0 | 56.7 | 195.3 | 491.1 | 1,745.3 |
| T0u+p | 101.5 | 54.1 | 274.3 | 615.3 | 12,040.4 |
| T0u+t | 85.3 | 47.9 | 278.7 | 547.7 | 1,620.9 |
| T0u+vp | 78.4 | 56.6 | 178.9 | 537.0 | 1,054.4 |
| T0u+vpt | 80.9 | 58.5 | 193.8 | 510.6 | 1,395.4 |
| T1 | 309.6 | 234.6 | 828.7 | 1,324.2 | 6,340.2 |
| T2 | 43.1 | 28.4 | 100.1 | 339.9 | 1,773.7 |
| All nine tiers of one request | 978.9 | 834.0 | 2,117.8 | 3,031.3 | 12,484.3 |

**Python reference, main arm (n = 4,000 per tier), microseconds per record**

| Tier | Mean | p50 | p95 | p99 | Max |
|---|---|---|---|---|---|
| T0 | 126.6 | 111.1 | 264.9 | 306.1 | 704.1 |
| T0u | 332.5 | 284.0 | 574.8 | 741.0 | 2,131.2 |
| T0u+v | 223.8 | 220.1 | 462.1 | 555.0 | 1,542.8 |
| T0u+p | 224.3 | 181.0 | 561.0 | 677.8 | 1,505.9 |
| T0u+t | 198.7 | 153.1 | 598.0 | 720.0 | 1,098.9 |
| T0u+vp | 222.5 | 206.9 | 464.0 | 556.0 | 1,334.9 |
| T0u+vpt | 227.6 | 206.0 | 490.9 | 614.2 | 3,128.1 |
| T1 | 626.4 | 531.0 | 1,669.9 | 2,080.0 | 5,597.1 |
| T2 | 91.8 | 78.0 | 208.9 | 242.0 | 872.9 |
| All nine tiers | 2,274.3 | 2,131.0 | 5,055.2 | 5,917.1 | 8,031.1 |

**Go processor, all 8 capture arms pooled (n = 11,000 per tier), microseconds per record**

| Tier | Mean | p50 | p95 | p99 | Max |
|---|---|---|---|---|---|
| T0 | 42.1 | 27.5 | 86.9 | 397.3 | 1,844.6 |
| T0u+t | 90.1 | 49.7 | 294.5 | 573.7 | 11,124.3 |
| T1 | 319.6 | 239.2 | 859.7 | 1,439.5 | 6,340.2 |
| T2 | 44.2 | 28.6 | 98.7 | 369.7 | 2,199.2 |
| All nine tiers | 1,023.6 | 859.2 | 2,232.7 | 3,191.5 | 13,184.7 |

M-real main arm (n = 1,000): T0 mean 36.1, T0u+t 70.2, T1 216.6, all nine 774.4. Percentiles are nearest rank. The first record of each of the 34 shard files (cold process) averages 92.8 microseconds on T0 against 41.9 for the other 10,966; the largest values are single records and are not all first records. Total Go processing time over all 99,000 timed records: 11.26 seconds.

For scale, the hash-chain append of the Python ledger (`scores/analysis/p2_chain.csv`, single writer, n = 4,000 each): 0.334 ms on T0, 0.445 on T0u, 0.965 on T1, 1.170 on T2. On T0 the ledger append costs 8.2 times the Go projection (0.334 ms against 0.0405 ms). The Go processor does not contain the ledger (see the note at the end of this section).

### (b) Serving latency from capture timestamps

Per model call, `t_end - t_start` measured at the gateway around the engine call (`gateway/gateway.py` lines 39 to 42). Per request, the sum over its one or two calls. Seconds.

| Arm | Model | Serving mode | Requests | Per request: mean / p5 / p50 / p95 | Per call: mean / p50 / p95 |
|---|---|---|---|---|---|
| main | M-det | batch-invariant, 16 in flight | 4,000 | 0.773 / 0.115 / 0.500 / 1.695 | 0.644 / 0.295 / 1.692 |
| r_conc | M-det | default, 16 in flight | 1,000 | 0.335 / 0.058 / 0.228 / 0.749 | 0.280 / 0.136 / 0.744 |
| seqref | M-det | default, 1 in flight | 1,000 | 0.269 / 0.052 / 0.181 / 0.592 | 0.224 / 0.109 / 0.587 |
| r_seed | M-det | batch-invariant, 1 in flight, temperature 0.7 | 1,000 | 0.832 / 0.123 / 0.604 / 1.789 | 0.707 / 0.368 / 1.784 |
| main_real | M-real | batch-invariant, 16 in flight | 1,000 | 2.300 / 0.461 / 1.531 / 4.751 | 1.917 / 1.169 / 4.744 |
| r_conc_real | M-real | default, 16 in flight | 1,000 | 0.828 / 0.165 / 0.571 / 1.719 | 0.690 / 0.429 / 1.707 |
| seqref_real | M-real | default, 1 in flight | 1,000 | 0.747 / 0.146 / 0.502 / 1.554 | 0.622 / 0.380 / 1.554 |
| seqref_real_nopc | M-real | default, 1 in flight, prefix cache off | 1,000 | 0.763 / 0.152 / 0.519 / 1.562 | 0.636 / 0.388 / 1.561 |

The per-call columns reproduce A3 (0.64 / 0.30 / 1.69 for main, 0.28 / 0.14 / 0.74 for r_conc, and so on).

### (c) Ratio of processing time to serving latency, and implied throughput

Go processing time of an arm's records over the latency of the same arm's requests. "Worst case" is the processor's p99 over the latency's p5, as asked. "Paired max" is the largest single-request ratio.

| Arm | Tier | Mean processing / mean latency | Worst case: p99 / p5 | Paired per request: median, p99, max |
|---|---|---|---|---|
| main (M-det, batch-invariant 16) | T0 | 0.0052% | 386.9 us / 115.0 ms = 0.34% | 0.0060%, 0.14%, 0.68% |
| | T0u+t | 0.0110% | 547.7 us / 115.0 ms = 0.48% | 0.0100%, 0.24%, 0.80% |
| | T1 | 0.0400% | 1,324.2 us / 115.0 ms = 1.15% | 0.045%, 0.65%, 6.13% |
| | all nine | 0.127% | 3,031.3 us / 115.0 ms = 2.64% | 0.164%, 1.74%, 6.96% |
| main_real (M-real, batch-invariant 16) | T0 | 0.0016% | 275.2 us / 460.8 ms = 0.06% | 0.0016%, 0.03%, 0.13% |
| | T0u+t | 0.0031% | 518.0 us / 460.8 ms = 0.11% | 0.0022%, 0.06%, 0.16% |
| | T1 | 0.0094% | 982.2 us / 460.8 ms = 0.21% | 0.010%, 0.16%, 0.29% |
| r_conc (M-det, default 16) | T0u+t | 0.0196% | 416.4 us / 57.9 ms = 0.72% | 0.017%, 0.34%, 1.01% |
| | T1 | 0.0631% | 1,021.5 us / 57.9 ms = 1.76% | 0.076%, 0.90%, 1.91% |
| seqref (M-det, default 1; the fastest serving in the run) | T0 | 0.0208% | 447.1 us / 51.5 ms = 0.87% | 0.024%, 0.39%, 1.82% |
| | T0u+t | 0.0530% | 856.4 us / 51.5 ms = 1.66% | 0.045%, 0.91%, 10.97% |
| | T1 | 0.1955% | 1,882.5 us / 51.5 ms = 3.66% | 0.240%, 2.03%, 3.62% |
| | all nine | 0.594% | 4,055.3 us / 51.5 ms = 7.87% | 0.838%, 5.96%, 13.00% |

All eight arms and four tiers are in the output file. Across every arm, for T0, T0u+t or T1 taken singly the mean ratio is between 0.0016% and 0.20% and the worst-case ratio is between 0.06% and 3.66%.

Implied throughput of one sequential loop, from the pooled Go means, against the request rates the run sustained. Highest per-container rate: 42.4 requests per second (r_conc shard 000, 500 requests in 11.8 s; shard 001 41.2). Run-wide peak over all capture containers together: 65.2 requests per second over the busiest 10 seconds, 81 in the busiest single second.

| Tier | Go mean (us) | Records per second, back to back | Multiple of 42.4 / s | Multiple of 65.2 / s | Share of one core at 42.4 / s |
|---|---|---|---|---|---|
| T0 | 42.1 | 23,764 | 560 | 364 | 0.18% |
| T0u | 169.2 | 5,910 | 139 | 91 | 0.72% |
| T0u+t | 90.1 | 11,093 | 262 | 170 | 0.38% |
| T1 | 319.6 | 3,129 | 74 | 48 | 1.36% |
| T2 | 44.2 | 22,611 | 533 | 347 | 0.19% |
| All nine at once | 1,023.6 | 977 | 23 | 15 | 4.34% |

If every record were as slow as the 99th percentile: T0 2,517 per second (59 times 42.4), T0u+t 1,743 (41 times), T1 695 (16 times).

### (d) What this does and does not establish

Establishes:

1. The projection, blob encryption with file write, and serialisation that the Go processor performs took a mean of 42.1 microseconds per T0 record and 90.1 per T0u+t record (n = 11,000 each, p99 397 and 574), when run offline over spans captured from real serving.
2. That time is small beside the serving latency of the same requests in the same run: for T0, T0u+t or T1 taken singly, at most 0.20% on the mean and at most 3.66% in the stated worst case (both maxima are T1 in the fastest serving configuration the run had).
3. One sequential loop processes T0u+t records 262 times faster than the highest request rate any container sustained. The request rates of this run would not have saturated the measured code.
4. Output correctness of that code against the reference: byte-identical on 99,000 records and 36,179 blobs (C5).

Does not establish:

1. **Anything measured on a live path.** The processor never ran inside a Collector during serving. No added request latency was measured. The comparison sets an offline cost beside an online latency; it is a ratio of two separately measured numbers.
2. **Queueing, batching, export back-pressure, memory.** Not measured. A Collector pipeline adds receiver decoding, the batch processor, queue and retry behaviour of the exporter, and the content store's real latency. `processTraces` fails a whole batch when a blob write fails (`processor.go` lines 79 to 82); that behaviour under a slow store is untested.
3. **Input decoding and output encoding.** `processing_ns` excludes parsing the incoming export and writing the outgoing spans.
4. **Concurrency.** One process, one loop, no contention, on a CPU container separate from the GPU containers. Store writes went to the job's working directory, not an object store. The CPU model is not recorded.
5. **Load.** The highest sustained rate in the run was 42.4 requests per second per container. Nothing is known about behaviour near the implied limit.
6. **The ledger.** The hash chain is a separate Python component with a single writer (0.334 ms per T0 append) and is not part of the Go timing.

**A wording point found while reading the code.** A draft of the paper said of the Collector processor: "It adds per-tenant encryption, a content manifest and the ledger." The Go processor has no ledger: no Go file mentions one, and `processor.go` projects, stores blobs and emits spans. In the harness the hash-chained store is `ledger/` (Python), downstream of the records; the Go processor emits spans and leaves storage to an exporter (see `docs/DESIGN.md`). The ledger is a separate component downstream of the processor. This matters for point 2 because a reader would otherwise take the 40.5 microseconds to include the hash chain.

---

## C5. Underused strengths

Script: `c50_strengths.py` (items 1 to 4, 6 to 10), `c10`, `c20`, `c40`. Output: `out/c50_strengths.txt`. Every number below was recomputed or read from the named file in this pass. "In the draft" refers to the draft of the paper current when this file was written.

| # | Result | Exact number | Source | In the draft | Where it would carry weight |
|---|---|---|---|---|---|
| 1 | The record checks its own replay. The replay tool compares each rebuilt prompt with the digest carried in the record; the scorer compares with the raw capture. The two verdicts agree on every row | 69,000 of 69,000 rows (58,456 with PR = 1 and 10,544 with PR = 0); the other 2,000 scored rows carry no prompt digest by design (P4 deployer partitions) | `pr_record` and `pr` columns of `scores/*.csv`; `replay/replay.py` lines 261 to 266 | absent | III-D or V-A. It shows the metadata tier alone tells an auditor whether a reconstruction is faithful, including when it fails. Answers "how would you know the replay is right without the original" |
| 2 | The output digest in the record gives the same verdict as full-text comparison | raw SHA-256 equality of the replayed final output with the captured one agrees with OR-exact on 58,000 of 58,000 rows that have a replayed output (49,699 equal, 8,301 not) | replay rows `output_sha256`, capture rows `output_sha256` (stored as `lineage.output.sha256`), `scores/*.csv` | absent | V-A, and II ("what replay is evidence for"). Exact replay can be verified from T0 alone, with no output text retained |
| 3 | Batch-invariant exactness holds per engine pair, not only pooled | 13 of 13 engine pairs, 6,000 of 6,000 requests, 21 engine starts in 14 containers, both models, 16 in flight and 1 in flight, greedy and sampled | C1 | partly (5 and 4 pairs in the Table III note; r_seed not joined to it) | V-B item 1 and the abstract's "exact in every same-GPU-class comparison". Gives that phrase its denominator |
| 4 | All batch-invariant H100 container pairs sharing prompts | 38 pairs, 10,324 of 10,324 shared prompts | A5, reproduced in C0 | one sentence in V-A, under "checks that hold by construction" | V-B item 1. It is the cross-container evidence for the serving-mode finding and belongs with it, not among the construction checks |
| 5 | P0 including repeats inside one container | M-det: 1,500 of 1,500 across containers and 1,500 of 1,500 within; M-real the same | `scores/analysis/p0.csv` | cross-container counts only | V-A gate paragraph. Within-container repeats rule out run-to-run drift inside an engine |
| 6 | Non-tool-live requests exact in every shard | 3,600 of 3,600 over 8 of 8 shards (442, 451, 447, 460, 453, 445, 439, 463) | `scores/main.csv`, capture shards | pooled by stratum only | Table III note. Shows no shard carries the result |
| 7 | Go and Python processors byte-identical on every capture arm | 99,000 records and 36,179 blobs compared, 0 mismatched, 34 of 34 shard files status ok, 8 arms | `records/<arm>/_<shard>.go_parity.json` | 36,000 records and 13,016 blobs (main arm only) | IV-A and VII "Processor and live path". Nearly three times the evidence the paper cites, and it covers both models and all serving modes |
| 8 | Every engine ran as specified, verified from the process, not from the plan | 76 of 76 engines: healthy, `ran_as_specified`, environment read from `/proc` of the engine process, requested mode equal to mode set, 0 flags dropped, vLLM 0.33.0, driver 610.57.04. Run check: 95 engine sidecars checked, 0 problems. 60 distinct containers started an engine | `sidecars/engine.*.json`, `scores/engine_modes.json` | absent (only "engine records show the flag was accepted") | IV-A or IV-E. Pre-empts "did default-mode engines really run without the flag" and supports the 24-engine comparison of V-B item 2 |
| 9 | Tamper detection by kind of edit | 1,000 of 1,000: payload 334 of 334, payload plus chain 333 of 333, payload plus digest 333 of 333 | `inject/p6_summary.json`, `scores/analysis/p6.csv` | "all 1,000" in one clause | V-A. The two harder kinds, where the attacker also repairs the chain or the digest, were all caught; that is the informative part |
| 10 | Erasure survivors unchanged, at three depths | Share-only pass: 3,564 survivors of the user erasure and 2,000 of the tenant erasure, each on T0, T0u and T1, PR and OR-exact unchanged, 0 changed (10,692 and 6,000 rows). With real generation: 893 of 893 and 490 of 490 unchanged. Ledgers verifying 8 of 8 after each. Erased requests: PR 0 of 436 and 0 of 2,000 on every tier, decision-path completeness 1.000 | `scores/analysis/p3_paired.csv`, `p3_generation.csv`, `p3_conditions.csv`, `p3_erased.csv` | present in Table VI | Already used. The one figure missing from the text is that an erased request keeps a complete decision path (1.000) while losing all text replay. That is the point of the split and belongs in V-E |
| 11 | Metadata tier alone: complete decision path, no text | T0: status unavailable on 4,000 of 4,000 (M-det) and 1,000 of 1,000 (M-real), PR 0; decision-path completeness 1.000; share of prompt words the record regenerates 0.751 (plain 0.558, guardrail 0.569, tool-derivable 0.897, tool-live 0.914, retrieval 0.967) | `scores/main.csv`, `scores/main_real.csv`, T0 rows; ANALYSIS_REPORT line 50 | absent. Both are pre-registered T0 quantities (plan section 4, P1; A8 (10) labels completeness "by construction") | V-A as a stated design property with its number, and the regenerable share in V-D beside the byte figures: T0 regenerates three quarters of the prompt words for 1,678 bytes |
| 12 | Content read back and digest-checked at replay | main T1: 21,200 content references in 4,000 records fetched, decrypted and checked against the recorded SHA-256, 0 missing or mismatched. All eight arms with a T1 replay: 58,180 references, 0 | `records/*/t1`, `missing` column of `scores/*.csv`, `replay/view.py` lines 98 to 107 | absent | III-D or V-A. The by-reference tier was exercised end to end with integrity checks, not only sized |
| 13 | Guardrail decision and delivered text on T1 | 4,000 of 4,000 each | `scores/main.csv` | partly (400 guardrail requests) | Table III note |
| 14 | Sampled replay is a real test | R-seed: 1,000 of 1,000 on T1 with the seed honoured; the sampled first-call output differs from the greedy output of the same request in 801 of 1,000 | `scores/r_seed.csv`, C3 row 9 | 1,000 of 1,000 only | V-B item 5. Shows the seed result is not greedy decoding in disguise |
| 15 | The run executed cleanly | 138 jobs submitted, 138 ok, every attempt = 1, no failure, retry, refusal or block event; 138 of 138 job sidecars show attempt 1 | `_driver/journal.jsonl`, `sidecars/*.json` | only the "137 against 138" counter quirk, in limitations | IV-E. One clause: no job was retried, so no result is a second attempt |
| 16 | The run's own reproduction script | "ALL 37535 CHECKS PASSED" | `scores/reproduce.txt` | absent as a number | Data and Artifact Availability. It is a re-derivation of tables from score files, not an independent recomputation; say so |
| 17 | Independent recomputations by later passes | PR and OR-exact for all 15 replay arms, 71,000 rows, 0 disagreements (audit). 21,200 content-reference digests re-derived from raw spans, 0 differences; OTLP size function exact on 36,000 records (B0). 19 of 19 figures here (C0) | RESULTS_AUDIT, B0, C0 | audit figure present | IV-E |
| 18 | Recorded conditions matched replay conditions | For every field the record holds, recorded value equal to replay condition on 17,000 of 17,000 request replays, except in the arms built to change one (2,000 each for GPU class, model, in-flight) | C2, `c20` | absent | V-D, beside the sentence that no replay was driven from the completed record |
| 19 | Processing cost beside serving latency | T0u+t: 90.1 us mean, p99 574 us, n 11,000; 0.011% of mean request latency in the main arm; 262 times the highest per-container request rate | C4 | "40.5 us per T0 record offline" | V-D last paragraph and VII "Processor and live path", with the limits of C4(d) |

Two cautions on this list. Items 1, 2, 11 and 12 are properties the design was built to have; they are strong because they were exercised at scale with zero exceptions, not because they could have gone either way, and the paper should present them in Section V-A's register. Items 3 to 6 rest on few containers (C1, reading 2).

---

## C6. For each of the two points: what the data supports, and what it does not

### Point 1. "The fields were identified and sized, but no replay was run from the completed record."

**Supported (a reader who checks the data will find each clause exactly true):**

> In batch-invariant mode, replay was exact in every capture/replay engine pair whose conditions were equal on all fourteen completed-record fields the run can observe: 13 of 13 pairs, 6,000 of 6,000 requests, two models, 21 engine starts in 14 containers (post hoc). Where a single one of those fields differed between capture and replay, no pair was fully exact: GPU class, 948 of 1,860 requests over 6 pairs (the attention-kernel version changed with it); in-flight number in default mode, 1,123 of 2,000 over 6 pairs. The replay read model revision, temperature, top-p, token cap and seed from the record. The engine name and version, serving mode, in-flight limit, prefix-cache setting, engine-applied top-k and repetition penalty, GPU class and driver were supplied by the testbed configuration and not parsed from the record. For the fields the record already held, the recorded value equalled the replay condition on every one of those 6,000 requests.

**Not supported:**

- "The completed record suffices for exact replay." Sufficiency was never tested. No replay parsed the eight fields from a record, and two of them (application version, chat-template digest) were not recorded anywhere, so their equality rests on one image and one model snapshot, not on observation.
- "Each of the eight fields is necessary." Only the in-flight number was varied alone between a capture and its replay, and only in default mode, where it cannot be separated from order and cache state. The prefix-cache flag has two clean cross-arm comparisons (171 and 190 of 250). Engine name, engine version and top-k never varied. Repetition penalty and chat template varied only with the model.
- "Replay is exact whenever the completed-record fields are equal." False in default mode: 8 of 12 same-order pairs, and 696 of 1,000 on the order control with every field equal.
- "GPU class alone breaks replay." The FlashAttention version changed with it in all 6 pairs, on one L4 container.
- Any statement that the replay tool consumed the record's serving-mode flag, GPU class or driver. It did not read them.

### Point 2. "The Go Collector processor was measured offline, not on the live path."

**Supported:**

> The Go processor's projection and content-store code, run offline over the spans captured in all eight capture arms, produced output byte-identical to the Python reference on 99,000 records and 36,179 content blobs. It took a mean of 42 microseconds per metadata record and 90 microseconds per record that holds the user's turn and tool results (p99 397 and 574 microseconds, n = 11,000 each), including blob encryption and file writes. Set beside the serving latency of the same requests, that is 0.011% of the mean request latency in the main arm (85 microseconds against 0.77 s) and at most 1.7% when the 99th-percentile processing time is set against the 5th-percentile latency of the fastest serving configuration in the run. One sequential loop processes such records at 11,093 per second, 262 times the highest request rate any container sustained (42.4 per second) (post hoc).

**Not supported:**

- "The processor adds x microseconds, or a negligible amount, to request latency." No latency was measured with the processor in the path.
- "The processor ran in a Collector", "on the live path", or "under load". It ran as a file command, one process, one loop, on a CPU container, after capture.
- Any claim about queueing, batching, exporter back-pressure, memory, or behaviour when the content store is slow or unavailable.
- "The measured time includes the ledger." It does not; the ledger is a separate Python component (0.334 ms per T0 append, single writer), and the draft current when this file was written said otherwise.
- "The processor keeps up at production rates." The run's highest sustained rate was 42.4 requests per second per container; the 262-fold margin is arithmetic on an uncontended mean, not a load test.

---

## What the paper may now say

Each sentence is exact for the data. All are post hoc and must be labelled so.

1. "In batch-invariant mode, replay was exact in all 13 capture/replay engine pairs whose conditions were equal on every completed-record field the run can observe (6,000 of 6,000 requests, 21 engine starts in 14 containers, both models) (post hoc)."
2. "Where one such field differed, no pair was exact: GPU class together with the attention-kernel version, 948 of 1,860 requests over 6 pairs; the in-flight number in default mode, 1,123 of 2,000 over 6 pairs (post hoc)."
3. "In default mode equal fields were not enough: 8 of 12 same-order pairs were exact, and the 4 that were not are the 4 in which the compiled-artifact marker differed (post hoc association)."
4. "Of the eight fields the record lacked, only the in-flight number was varied alone between a capture and its replay, and only in default mode. The prefix-cache setting was varied across arms (171 and 190 of 250 outputs agreed with all else equal). The engine name, engine version and top-k took a single value in the run, and the repetition penalty and chat template changed only with the model. The run holds single-field evidence for two of the eight and none for the other six (post hoc)."
5. "Replay read the model revision, temperature, top-p, token cap and seed from the record. The remaining conditions were supplied by the testbed configuration, not parsed from the record. The record's serving-mode flag, GPU class and driver were written but never read by the replay tool; they matched the replay conditions on every request outside the arms built to change them (17,000 request replays checked) (post hoc)."
6. "No replay was driven from the completed record, so its sufficiency is not demonstrated." (Keep this sentence; items 1 to 5 go beside it, not in place of it.)
7. "The replay tool's own check against the prompt digest in the record agreed with the scorer's ground truth on 69,000 of 69,000 rows, and digest equality of the output agreed with full-text comparison on 58,000 of 58,000 (post hoc)."
8. "The Go processor's output was byte-identical to the reference on all eight capture arms: 99,000 records and 36,179 content blobs, none mismatched."
9. "Run offline over the captured spans, the Go processor took a mean of 42 microseconds per metadata record and 90 microseconds per record holding the user's turn and tool results (p99 397 and 574 microseconds, n = 11,000), including blob encryption and file writes. That is 0.011% of the mean serving latency of the same requests in the main arm, and one sequential loop handles 262 times the highest request rate the run sustained (42.4 per second per container). These are offline figures; the processor did not run in a Collector, and queueing, batching, export back-pressure and memory under load were not measured (post hoc)."
10. "The hash-chained ledger is a separate component downstream of the processor (0.334 ms per append on the metadata tier, single writer)." The earlier wording "It adds per-tenant encryption, a content manifest and the ledger" is not supported by the code.
11. "All 76 engines ran as specified, with the serving mode read from each engine process's environment; all 138 jobs completed on the first attempt."
12. "The metadata tier alone rebuilt no prompt (0 of 4,000) but carried a complete decision path for every request and regenerated 0.751 of prompt words; an erased request keeps that decision path and loses all text replay." (Both are pre-registered T0 quantities, the first by construction.)

What the paper still may not say: that the completed record suffices; that each missing field was shown to matter; that the processor was measured on a request path or adds a measured latency; that batch-invariant exactness is established beyond 13 engine pairs (38 container pairs at call level) on one engine version, one GPU class and two models.

## Files

- `analysis/posthoc/EXTRA_ANALYSES_C.md` (this file)
- `analysis/posthoc/c_common.py` helpers: engine facts from records and logs, engine attribution of generated rows
- `analysis/posthoc/c00_verify.py` C0
- `analysis/posthoc/c10_field_match.py` C1 (pair table, contingency)
- `analysis/posthoc/c20_record_vs_replay.py` C2 consistency check
- `analysis/posthoc/c30_single_field.py` C3
- `analysis/posthoc/c40_processor_cost.py` C4
- `analysis/posthoc/c50_strengths.py` C5
- `analysis/posthoc/out/c*.txt`, `c10_pair_table.md`, `c10_pairs.json`, `c40_processor_cost.json`
