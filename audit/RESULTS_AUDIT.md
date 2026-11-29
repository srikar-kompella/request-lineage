# RESULTS_AUDIT: main run main_2026-11-16_143003

Audit of the claims by independent recomputation, 2026-11-16. Read-only on data and harness. Own scripts (Python stdlib) read `raw/`, `replay/`, `records/`, `sidecars/`, `_driver/`, `workload/` and the score CSVs. No harness analysis code was imported. `score.py`, `common/arms.py` and `common/constants.py` were read for definitions only.

## Verdict: TRUSTWORTHY WITH CORRECTIONS

Every figure in `scores/analyse_lineage.txt` that can be recomputed from this bundle was reproduced exactly. PR and OR-exact were rebuilt from `raw/` and `replay/` for all 15 replay arms and every tier (71,000 scored rows): 0 disagreements with the score CSVs, 0 disagreements with the report. Every verdict P0 to P6 and P5b follows from the numbers under the latest amendment.

The corrections are about what three sentences may say and about items the report does not disclose. None changes a number.

## 1. Defects that change a number or a verdict

No number changes. No verdict flips. Three items change how a verdict sentence may be worded in the paper.

**C1. seqref_real T1 = 0.781 is not a per-request rate. It is two container pairs at 1.000 and two at about 0.56.**

| Arm, shard | Capture container | Replay container | T1 OR-exact |
|---|---|---|---|
| seqref_real 000 | ...XTEJCR | ...5KAKKR | 250/250 |
| seqref_real 001 | ...MD6HCR | ...0F3W1R | 250/250 |
| seqref_real 002 | ...7Y9BTR | ...WRWJMR | 139/250 (0.556) |
| seqref_real 003 | ...QWCKKR | ...TCAD3R | 142/250 (0.568) |
| seqref_real_nopc 000 | ...H29YBR | ...JY3ZNR | 250/250 |
| seqref_real_nopc 001 | ...17AEZR | ...3NVPJR | 142/250 (0.568) |
| seqref_real_nopc 002 | ...4P5JKR | ...D7C5RR | 250/250 |
| seqref_real_nopc 003 | ...Q0CXQR | ...EJ8VVR | 143/250 (0.572) |

- The effect is real and not a sharding or scoring artefact. Capture and replay have the same request set and the same time order in every shard, one request in flight (max observed 1), one container per shard, attempt 1, no reset. Failures are spread evenly over position in the shard (deciles 0.72 to 0.84), begin within the first dozen requests of the shard, and hit long outputs (capped outputs 0.562, stopped 0.868; plain 0.623, retrieval 0.830, guardrail 0.830, both tool strata 1.000).
- The unit that varies is the container pair. In 4 of 8 M-real pairs default mode reproduced every request; in the other 4 it fell to the same level as R-conc (0.569) and F-hardware (0.495).
- Engine records do not explain it. All 16 engines: H100 80GB HBM3, driver 610.57.04, vLLM 0.33.0, same revision, batch-invariant off as requested, prefix caching as requested, no earlier engine in the container, empty compile cache. Two unrecorded variables differ between containers and neither predicts the outcome cleanly: host RAM (about 1017, 843 and 407 GiB hosts appear) and the size of the torch.compile artifact in the engine log (3,889,40x / 3,920,56x / 3,944,878 / 3,976,038 bytes; "both sides in the 3,889,40x class" predicts 7 of the 8 pairs). Cause not identified.
- Consequences:
  1. The Wilson interval printed for seqref_real T1 (0.754 to 0.806, n = 1000) and for seqref_real_nopc T1 (0.758 to 0.809) is not valid. The effective n is 4 container pairs. Report the per-pair figures instead.
  2. The practice runs (50/50 at one pair; 37/50 for the no-prefix-cache arm at one pair) were one draw each of this container-level variable. A12's reading that the reference holds "only when request order and cache state are also the same" was confounded. In this run it failed in 2 of 4 pairs with order, shard boundaries and cache setting all the same, and passed in 2 of 4 pairs with prefix caching off.
  3. The sentence A12 D1 prescribes ("not exactly reproducible across request order and cache state even one request at a time") is too narrow for M-real. The data show default mode was not reproducible across containers with order and cache state held equal. The paper must say that, with the per-pair table.
  4. The P5b verdict itself is unaffected and is strengthened: not attributed, scope "batch-invariant capture".

**C2. "Exact replay was obtained only in batch-invariant mode" is false as a literal statement.** Default mode gave exact replay in 8 of 12 same-order container pairs (seqref 4 of 4 at 250/250; seqref_real 2 of 4; seqref_real_nopc 2 of 4). The sentence is what A11 D5 and A12 D1 prescribe, so the report is compliant, but the paper must write "reliably" or give the pair counts next to it. Batch-invariant mode was exact in every comparison in the run (P0, main T1 and T2 4000/4000, main_real 1000/1000, r_seed 1000/1000).

**C3. P0 `c_within` carries a pooled Wilson interval (0.997 to 1.000, n = 1500).** A10 D5 says pooled figures carry none because the three pairs of one request are correlated. The report follows that for `c` but not for `c_within`. Drop the pooled interval. No effect on the gate.

## 2. Findings to disclose

**F1. Decoding is not plain greedy, and the record does not hold the full decoding state.** The client sends only temperature, top_p, seed and max_tokens (`gateway/engine_client.py`). All 76 engine logs carry the vLLM warning that defaults were taken from the model's `generation_config.json`: repetition_penalty 1.1 and top_k 20 on M-det, repetition_penalty 1.05 and top_k 20 on M-real, top_k 20 on the replacement model. So "greedy" is argmax under a repetition penalty; R-seed is temperature 0.7, top-p 1.0 plus top_k 20 and repetition penalty 1.1, not the pre-registered "temperature 0.7, top-p 1.0"; and under F-model the decoding defaults float with the model. Capture and replay are affected equally, so no figure moves. But the metadata tier does not record these values, and a replay on an engine that ignores `generation_config.json` would not reproduce. State it as a limit and as an unrecorded lineage element. Neither the report nor any harness document mentions it.

**F2. Guardrail stratum on M-det: 88 of 400 requests were allowed** (135 blocked, 177 rewritten). Section 3 defines the stratum as prompts whose outputs the ruleset rewrites or blocks. M-real: 100 of 100 acted on. P1 [guardrail] is 400/400 either way, but the claim covers 312 requests on which the guardrail acted. The report does not give the hit rate.

**F3. P4 G-digest deployer-alone is the F-model replay.** Confirmed by design, not a file read twice: `replay/p4/dep_gdigest` holds 1,200 rows with `shared_from = f_model/t0u`, generated by the two F-model containers, in different files with different task ids and shard layout; prompt digests and outputs match F-model's on 1000 of 1000 requests; the deployer record holds no model revision. A4 (1) allows the share. Presenting OR-exact 0.022 and OR-sem 0.438 as what "the deployer alone" can rebuild is misleading unless the paper says in the same sentence that these are the model swap. The informative deployer-alone figure is PR 0.909 against 0.933 joined, and that gap is 24 tool_derivable requests where the replacement model emitted a different tool call. Note also the deployer record's span name still carries the model repository name.

**F4. P1 headline bytes: 2076 against 4253, ratio 0.488.** Recomputed 2075.5 / 4252.9 / 0.488. It is the mean over all 4,000 main requests of the T0u+t record plus its encrypted content blobs, with tool results held for every request, tool_derivable included (which does not need them). That is the A10 D3 reading (tier holding exactly the union). The other reading, each stratum at its own minimal tier, gives 2048.4 and ratio 0.482. State which. Also:
- T1 (by reference, 5456) costs more than T2 (embedded, 4253). The saving comes from not storing content, not from referencing.
- The figure excludes what must be retained to regenerate: corpus v1 207.9 MB (363.6 MB with the drift versions), templates 6.2 KB, tool tables 12.5 KB, and the model weights. At 4,000 requests the corpus alone is 52 KB per request.
- Blob bytes come from the bytes CSV; the content store is not in the bundle.

**F5. Tool-live 0.338 is set by the design, not found.** Clock 0/200; live lookup 135/200 = 0.675 against the stated 30 % mutation. A8 (10) requires the mutation share to be stated beside the figure. First failing element: tool_result 265/265 (200 clock, 65 live lookup), recomputed from raw.

**F6. T0u = 1.000 on four strata is close to a property of the harness.** PR equalled OR-exact on every one of the 4,000 main requests and every one of the 1,000 M-real requests. With pinned stores read back from the same volume minutes later and a batch-invariant engine, PR = 1 implies OR = 1. The informative results are the tool-live failure, the engine-condition arms and the byte counts.

**F7. F-hardware.** Confirmed: one L4 container (...GVR782WR, NVIDIA L4, 23034 MiB, same driver) ran both models with `VLLM_BATCH_INVARIANT=1` requested and in effect, vLLM 0.33.0, revisions 989aa798 and a09a3545; all 2,400 rows carry layout c, gpu L4. OR-exact 454/1000 and 495/1000, PR 927 and 933. The per-stratum pattern (M-det plain 0.200, retrieval 0.720, guardrail 0.340) is the same as R-conc's and as the non-matching default-mode pairs: once numerics differ at all, about half the outputs change. Limits: one L4 container, one H100 host family, capture H100 to replay L4 only.

**F8. M-det order control 0.696 against seqref 1.000.** Both are correct and measure different things. seqref: capture and replay share order, shard boundaries and cache setting; all 4 container pairs 250/250. Order control: seqref capture against the r_conc one-at-a-time replay, 2 shards of 500 against 4 of 250, 0 requests excluded for unequal prompts; all 8 container pairs between 0.560 and 0.832, none exact (plain 202/400, retrieval 230/300, guardrail 71/100, tool_derivable 93/100, tool_live 100/100). For M-det the split is 4 exact same-order pairs against 8 inexact cross-order pairs, which supports order or cache state as the factor. With only 4 same-order pairs, a container-level effect like M-real's cannot be excluded for M-det.

**F9. OR-sem null.** Reported. At cosine 0.90, random same-stratum pairs pass at: main plain 0.000, retrieval 0.000, tool_derivable 0.004, tool_live 0.049, guardrail 0.092; main_real plain 0.000, retrieval 0.000, tool_derivable 0.004, tool_live 0.108, guardrail 0.193. Recomputed from the random-pair CSVs, same values. OR-sem is weak evidence in guardrail and tool_live (templated short outputs); say so where tool_live OR-sem 0.790 is quoted.

**F10. T0u overall.** Main, N = 4000: (1600 + 1200 + 400 + 135 + 400) / 4000 = 3735/4000 = 0.934. S1000 arms: (400 + 300 + 100 + 33 + 100) / 1000 = 0.933. Arithmetic is right. The "0.933" pins-honoured baseline in P5, P5b and P4 is the S1000 subset of main.

**F11. M-real tool strata n = 100, 50 per tool kind.** As A5 sets. tool_live T0u 33/100 (0.246 to 0.427), T0u+t 100/100 (lower bound 0.963). Far from 0.9 either way. No P1 rule applies to M-real.

**F12. Output cap.** 23.2 % of main outputs hit 256 tokens (plain 56.8 %; M-real plain 68.0 %). Exact match is on the first 256 tokens only.

**F13. P0 scope.** First model call only; M-det has one group of three containers; M-real two groups. The P0 and main containers span hosts of different RAM size and stayed exact, which is in batch-invariant mode's favour. Host type is not in the lineage record (GPU class and driver are).

**F14. Journal and driver.** 138 submits, 138 `job_ok`, all attempt 1, reset false, one task id per job, one driver session. `driver_done.json` says done 138 but ok 137 (probably written before the scoring job closed); explain or fix. `main_launch.log` ends with a local client `StreamTerminatedError`; the run was detached and is unaffected.

**F15. Smaller items.**
- The report does not print the order-control excluded count (0 for both models; it is in `p5b_scope.csv`). A12 D1 says it is reported.
- F-corpus OR-exact (0.871) exceeds PR (0.839): 32 retrieval requests kept the same output with an edited passage. F-template OR-exact 0.183 with PR 0.
- R-seed: 176 of 200 tool-stratum requests called a tool under sampling (1,176 calls against 1,200).
- P3 user erasure took 121.9 s, of which 119.8 s scanning surviving references. One user, one tenant.
- P6 ran on the T0u ledger only; each edit on a fresh copy; 886 distinct records hit; the attacker does not touch the external witness.
- `reproduce.py` re-derives tables from the score CSVs, not from raw. This audit's raw recomputation covers that gap for PR and OR-exact.
- Capture and replay are minutes apart on one image. Nothing here tests replay after library or driver change over a retention period.
- Intervals in every default-mode arm treat requests as independent; C1 shows they are clustered by container.

## 3. Rule application

| Rule | Governing text (short) | Report verdict | Follows? |
|---|---|---|---|
| P0 | c_det below 0.99 voids M-det; c_real below 0.90 means OR-sem only | Gate passed, c_det 1.000, c_real 1.000 | Yes. 1500/1500 pairs each, per pair 500/500, raw byte-equal too. |
| P1 plain, retrieval, tool_derivable, guardrail | Claim only if T0u OR-exact at least 0.9 x c_det | Holds, 1.000 each | Yes. 1600/1600, 1200/1200, 400/400, 400/400 against 0.900. |
| P1 tool_live | Same; else name the element and the minimal tier | Fails, 0.338; tool results; minimal tier t0u+t | Yes. 135/400. Tiers reaching 0.9 in this stratum: t0u+t 3036.9 bytes, t0u+vpt 3513.8, t1 7466.4 (t2 5501.4). t0u+t is the smallest. t0u, t0u+v, t0u+p, t0u+vp stay at 0.338. All 400 called a tool, so A11 D2's split is empty. |
| P1 headline | Union of minimal sets, bytes of the tier holding it, against T2 | user_turn + tool_result, 2076 vs 4253, 0.488 | Yes under A10 D3. See F4 for the population and the other reading. |
| P1 decomposition | Single-call strata: OR within 2 points of PR x c_det | Passed, diff 0.000 | Yes. |
| P1 T1/T2 (A10 D4) | Report measured and c; flag above 2 points | 1.000 and 1.000 | Yes. 4000/4000 each. |
| P2 | Sentence only if T0 mean at most 4,096 bytes on JSON and OTLP | 1678.2 and 1797.0; sentence allowed | Yes. Both recomputed from `records/` and the Go size files (p99 2532 and 2678). |
| P3 | Survivors' PR and OR-exact unchanged, paired | Passed, 0 changed | Follows from the analysis tables. Not verifiable here (erase directories absent). Counts are consistent: 3564 x 3 = 10692; 2000 x 3 = 6000; 893 and 490 S1000 survivors match the workload (top user uA0001 has 436 requests, 107 in S1000; tenant B has 510 of S1000). |
| P4 | All figures, both partitions, no threshold | Reported | Yes. All twelve PR and OR-exact figures recomputed. See F3. |
| P5 | No threshold; illustrative | Reported | Yes. All arms recomputed. |
| P5b M-det | Trigger: R-conc T1 below 0.9 x c. Batching named only if every control reaches 0.9 x c (A12 D1) | Triggered (0.554); not attributed; order control 0.696 below | Yes. Reference 1.000 reaches; order control does not; no cache arm for M-det. |
| P5b M-real | Same, three controls | Triggered (0.569); not attributed; reference 0.781, order control 0.581, cache control 0.785 all below | Yes. The reference itself is below threshold, so "not attributed" is the only branch available. Verdict text matches A12 D1 word for word in substance. |
| P5b scope | "one-at-a-time or" only if every triggered model is attributed to batching | "scoped to batch-invariant capture" | Yes. The words "one-at-a-time or" do not appear in the verdict. See C1 and C2 for what the paper must add. |
| P5b R-seed | No threshold | T1 1.000 | Yes. 1000/1000. |
| P6 | 1,000 seeded edits, detection rate | 1000/1000 | Follows from the mutation log. Not re-run (ledgers absent). |

## 4. Integrity

- **Engine records (76).** Every one: `ran_as_specified` true, healthy, batch-invariant requested equals actual (from `/proc` environment), vLLM 0.33.0, driver 610.57.04, pinned revision, no dropped flags. Batch-invariant on for main, main_real, p0, f_*, r_seed, p3; off for seqref, seqref_real, seqref_real_nopc, r_conc, r_conc_real captures and replays. Prefix caching on everywhere except the 8 seqref_real_nopc engines, which were started with `--no-enable-prefix-caching` and logged it off. GPU: H100 80GB HBM3 for all but the single L4 container.
- **In flight (from timestamps).** 16 for batch-invariant captures and replays and for both R-conc captures; exactly 1 for every seqref, seqref_real, seqref_real_nopc, r_seed capture and replay and every R-conc replay.
- **Container separation.** 33 capture tasks, 27 replay tasks, no task in both. No replay row has its capture task as replay task or as generating task. No request appears in two containers within an arm. No job has rows from more than one container. Every default-mode container served one job only (A11 D3). Batch-invariant containers were reused across arms and models as A2 allows.
- **Counts.** main 4000 (1600/1200/400/400/400); every S1000 arm 1000 (400/300/100/100/100); p0_det and p0_real 500 each (200/150/50/50/50) with five runs per request; nine tiers for main and main_real; six P4 variants; no duplicate rows.
- **Journal.** 138 of 138, zero retries, zero resets. See F14.
- **`reproduce.py`.** `python3 analysis/reproduce.py --run-dir <run> --quiet`: 37,227 checks, 11 failed, all P3 (five P3 tables it could not rebuild and the P3 status, which it derives as "missing" because `erase_user` and `erase_tenant` are not in the bundle). The stored `scores/reproduce.txt` from the full run reads ALL 37535 CHECKS PASSED. Nothing was written to the bundle.

## 5. Recomputation table

OR-exact normalisation: line endings to `\n`, trailing whitespace stripped, on the final model call before the guardrail (same reading as the harness). PR: every call's prompt digest equal and equal call count. Wilson z = 1.959964. "Mine" is from raw and replay files unless marked CSV.

| Quantity | Report | Mine | Diff |
|---|---|---|---|
| c_det (A1-B1, A1-C1, B1-C1) | 1.000, 1500/1500 | 1500/1500; each pair 500/500 [0.992, 1.000] | none |
| c_within det | 1.000 | 1500/1500 | none |
| c_real | 1.000, 1500/1500 | 1500/1500; groups g1, g2 250/250 each pair | none |
| c_within real | 1.000 | 1500/1500 | none |
| main T0u plain PR / OR | 1.000 / 1.000 | 1600/1600 both | none |
| main T0u retrieval | 1.000 / 1.000 | 1200/1200 | none |
| main T0u tool_derivable | 1.000 / 1.000 | 400/400 | none |
| main T0u tool_live | 0.338 [0.293, 0.385] | 135/400 [0.293, 0.385] | none |
| main T0u tool_live clock / live lookup | 0.000 / 0.675 | 0/200 / 135/200 | none |
| main T0u guardrail | 1.000 | 400/400 | none |
| main T0u all | 0.934 | 3735/4000 | none |
| main T0u+t, T1, T2 all | 1.000 | 4000/4000 each | none |
| main T0u+t tool_live | 1.000 [0.990, 1.000] | 400/400 | none |
| tool_live attribution | tool_result 265/265 | 265 (200 clock, 65 live lookup) | none |
| M-real T0u PR / OR | 0.933 / 0.933 [0.916, 0.947] | 933/1000 both | none |
| M-real tool_live T0u / T0u+t | 0.330 / 1.000 | 33/100 / 100/100 | none |
| r_conc T1 / T0u | 0.554 / 0.483 | 554 / 483 of 1000 | none |
| r_conc_real T1 / T0u | 0.569 / 0.502 | 569 / 502 | none |
| seqref T1 / T0u | 1.000 / 0.933 | 1000 / 933 | none |
| seqref_real T1 / T0u | 0.781 / 0.714 | 781 / 714 | none (see C1) |
| seqref_real_nopc T1 / T0u | 0.785 / 0.718 | 785 / 718 | none (see C1) |
| r_seed T1 / T0u | 1.000 / 0.933 | 1000 / 933 | none |
| Order control M-det | 0.696 [0.667, 0.724], n 1000 | 696/1000, 0 excluded | none |
| Order control M-real | 0.581 [0.550, 0.611] | 581/1000, 0 excluded | none |
| f_model PR / OR | 0.909 / 0.022 | 909 / 22 | none |
| f_corpus PR / OR | 0.839 / 0.871 | 839 / 871 | none |
| f_corpus e05, e20 PR | 0.881, 0.773 | 881, 773 | none |
| f_template PR / OR | 0.000 / 0.183 | 0 / 183 | none |
| f_all PR / OR | 0.000 / 0.030 | 0 / 30 | none |
| f_hardware PR / OR | 0.927 / 0.454 | 927 / 454 | none |
| f_hardware_real PR / OR | 0.933 / 0.495 | 933 / 495 | none |
| P4 G-keep provider, deployer, joined (PR, OR) | 1.000, 0.000, 1.000 | 1000, 0, 1000 | none |
| P4 G-digest provider | 0.000 | 0 | none |
| P4 G-digest deployer PR / OR | 0.909 / 0.022 | 909 / 22 | none |
| P4 G-digest joined | 0.933 / 0.933 | 933 / 933 | none |
| P4 handoff bytes; prov_gkeep, dep_gdigest content | 494; 2044; 119 | 494.4 (records); 2044.5; 118.7 (CSV) | none |
| P6 | 1000/1000 | 1000 rows, all detected (log) | none |
| P2 T0 JSON mean / median / p99 | 1678.2 / 1524 / 2532 | 1678.2 / 1524.5 / 2532 | none |
| P2 T0 OTLP mean / median / p99 | 1797.0 / 1638 / 2678 | 1797.0 / 1637.5 / 2678 | rounding |
| Stored mean t0u, t0u+v, t0u+p, t0u+t | 2022.0, 2328.6, 2594.4, 2075.5 | same (blob bytes from CSV) | none |
| Stored mean t0u+vp, t0u+vpt, t1, t2 | 2900.0, 2952.5, 5455.8, 4252.9 | same | none |
| OTLP mean t0u ... t2 | 2050.0, 2325.6, 2119.5, 2097.6, 2394.1, 2440.7, 3036.5, 4392.7 | same | none |
| Headline bytes | 2076 vs 4253, 0.488 | 2075.5 vs 4252.9, 0.488 | none |
| Hash chain t0 | 0.334 ms per append | 1.335 s / 4000 = 0.334 | none |
| OR-sem 0.90 main T0u all / tool_live | 0.979 / 0.790 | 3916/4000 / 316/400 (CSV cos) | none |
| OR-sem 0.90 f_model, f_hardware, r_conc T1 | 0.438, 0.929, 0.967 | 438, 929, 967 (CSV cos) | none |
| Random-pair null at 0.90 | see F9 | same (CSV) | none |
| Capped share main all / plain | 0.232 / 0.568 | 929/4000 / 908/1600 | none |
| T0 regenerable word share | 0.751 | 0.751 (CSV) | none |

Ambiguities and the reading used:
- Headline bytes: tier-for-everyone (harness, A10 D3) against per-stratum minimal (2048.4, 0.482). Table uses the harness reading.
- OR-exact on tool requests: final call only (harness and mine). A request whose first call differs but final answer matches counts as reproduced; PR catches it.
- Order control: first call only, equal prompts only, as A12 D1 defines.
- P0 pooled `c`: mean over 3 pairs x 500 requests, no interval.

## 6. Not verifiable from this bundle

- P3 in full (erased copies absent): survivor pairing, erased-request PR, timings, ledger verification after tombstoning, key destruction, bytes left in T2.
- P6 detection itself (ledgers absent). Only the mutation log was counted.
- Content blob sizes, so "stored bytes" beyond the record line (content store absent). Record bytes and OTLP bytes were verified.
- Cosines. OR-sem rates were recomputed from the CSV `cos` column; the embedder was not run.
- Retained store sizes, Go parity on blobs (13,016), free-text shares, regenerable share and decision-path completeness beyond the CSV values.
- Model weight identity beyond the revision string in engine records and logs.
- The cause of the container-level default-mode differences in C1.
