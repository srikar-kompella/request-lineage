# EXTRA ANALYSES A (post hoc, not pre-registered)

Note for readers. This file is a working analysis record. Where it speaks of "the paper", of a draft or of section numbers, it means the draft current when this file was written (2026-11-17); such statements may not hold for the published version. Statements about the data are unaffected.

Run: `main_2026-11-16_143003`. Written 2026-11-17. Every result below is **post hoc and not pre-registered**. Nothing was re-run on a GPU; everything is computed from files the finished run left behind. The run directory was read only.

Scripts: `analysis/posthoc/a_*.py` (shared helpers in `a_common.py`, which builds on `lib.py`). Each script prints its result and writes the same text to `analysis/posthoc/out/<script>.txt`. Run with `python3 analysis/posthoc/<script>.py --run-dir <run directory>` (see `analysis/posthoc/README.md`).

Container names are the last six characters of the Modal task id.

## 0. Verification of the reading of the data

Script: `a00_verify.py` (output in `out/a00_verify.txt`). 29 of 29 figures of `ANALYSIS_REPORT.txt` reproduced exactly from `raw/` and `replay/` with own code, among them:

| Figure | Report | Reproduced |
|---|---|---|
| main T0u, all strata, PR and OR-exact | 0.934, n = 4000 | 3735/4000 |
| main T0u tool_live | 0.338, n = 400 | 135/400 |
| seqref_real T1 OR-exact | 0.781 | 781/1000 |
| seqref_real_nopc T1 OR-exact | 0.785 | 785/1000 |
| r_conc T1 OR-exact | 0.554 | 554/1000 |
| r_conc_real T1 OR-exact | 0.569 | 569/1000 |
| order control, small model | 0.696 | 696/1000 |
| order control, 7B | 0.581 | 581/1000 |
| f_hardware T0u PR, OR-exact | 0.927, 0.454 | 927, 454 of 1000 |
| f_hardware_real T0u OR-exact | 0.495 | 495/1000 |
| T0 canonical JSON mean | 1678.2 bytes | 1678.2 |

c_det 1500/1500 and c_real 1500/1500 are reproduced separately in `a50_cluster.py` from `scores/p0_*.csv` (section A5). The pair table in `a10_classes.py` reproduces the eight per-shard counts of RESULTS_AUDIT C1 (250, 250, 139, 142 and 250, 142, 250, 143).

One point about the data that matters for everything below: a replay row with `shared_from` set is a copy of another tier's generation (its `t_start` equals its `t_end`). All analyses here use **generation events only**, that is capture rows and replay rows that the replay container actually generated, and compare outputs on **identical prompts** (`prompt_sha256` equal).

---

## A1. The container-pair effect on the 7B model in default mode

### A1 summary

- The effect is a property of the container that is fixed at engine start. It is not order, not shard boundaries, not the prefix-cache setting, not batching, and not any setting, version, flag or hardware field that the run recorded.
- One logged quantity separates the exact pairs from the inexact pairs 8 of 8: the byte size of the torch.compile artifact each default-mode engine saved at start. On the 7B model the size takes four values that are the sum of a base and two independent components (A = +31,160 bytes, B = +55,476 bytes). A pair is inexact exactly when component B is present on one side only. Component A differed in one pair that was still 250/250.
- The small model's 12 default-mode engines all logged one artifact variant, and its 4 same-order pairs are all exact. That fits.
- This is a marker found after looking, on 8 pairs. Confidence that the cause is a compile-time difference between engine starts: moderate, about 60 percent. Confidence that the cause is not order, cache state or batching: high. One cheap run settles it (A1f).
- Containers do not fall into a small number of global classes that can be read from outputs alone, because prefix caching and request order change outputs as well. Those two effects are real, separate, and measurable in this run (A1d).

### A1(a) Pair table

Script: `a10_classes.py` (first block), with the artifact column from `a12_artifact_agreement.py`. Request-level T1 OR-exact as in the report, and call-level counts (first and second calls of tool requests counted separately).

| Arm | Shard | Capture container | Replay container | Requests exact | Calls exact | Artifact, capture | Artifact, replay |
|---|---|---|---|---|---|---|---|
| seqref (1.5B) | 000 | HEARRR | K4PMXR | 250/250 | 295/295 | 3,952,459 | 3,952,457 |
| seqref | 001 | X6WK3R | S25ZTR | 250/250 | 307/307 | 3,952,459 | 3,952,457 |
| seqref | 002 | 76281R | R4VB8R | 250/250 | 302/302 | 3,952,457 | 3,952,459 |
| seqref | 003 | S5FAAR | V4QP1R | 250/250 | 296/296 | 3,952,455 | 3,952,459 |
| seqref_real (7B) | 000 | XTEJCR | 5KAKKR | 250/250 | 315/315 | base 3,889,406 | base 3,889,406 |
| seqref_real | 001 | MD6HCR | 0F3W1R | 250/250 | 297/297 | base 3,889,406 | base 3,889,402 |
| seqref_real | 002 | 7Y9BTR | WRWJMR | 139/250 | 181/292 | A 3,920,562 | **B** 3,944,878 |
| seqref_real | 003 | QWCKKR | TCAD3R | 142/250 | 188/296 | A 3,920,564 | **A+B** 3,976,038 |
| seqref_real_nopc (7B) | 000 | H29YBR | JY3ZNR | 250/250 | 315/315 | base 3,889,406 | base 3,889,404 |
| seqref_real_nopc | 001 | 17AEZR | 3NVPJR | 142/250 | 189/297 | **B** 3,944,878 | base 3,889,406 |
| seqref_real_nopc | 002 | 4P5JKR | D7C5RR | 250/250 | 292/292 | A 3,920,566 | base 3,889,402 |
| seqref_real_nopc | 003 | Q0CXQR | EJ8VVR | 143/250 | 189/296 | base 3,889,406 | **A+B** 3,976,038 |

Every one of the 24 containers served one job, started one engine, with an empty compile cache.

### A1(b) Engine records and engine logs compared

Script: `a11_engine_features.py`. It parses 64 values per engine from `sidecars/engine.<task>.<k>.json` and from the full log, for all 76 engines (`out/a11_engine_features.csv`), tests each varying value against the exact/inexact split, and diffs the start-up part of the logs line by line after normalising timestamps, process ids, ports, temporary names and progress bars.

**Identical in all 24 default-mode 7B engines** (and so ruled out): GPU name (NVIDIA H100 80GB HBM3) and memory (81559 MiB), driver 610.57.04, vLLM 0.33.0, model revision, dtype bfloat16, attention backend FLASH_ATTN with FlashAttention version 3, V2 model runner, LBNHC KV cache layout, enforce_eager False, chunked prefill on with max_num_batched_tokens 8192, CUDA graph mode FULL_AND_PIECEWISE with the same capture sizes and two capture passes, inductor settings (combo_kernels True, benchmark_combo_kernel True), compile cache directory hash (b15949fdf3) and AOT hash, KV cache memory 54.3 GiB and size 1,016,752 tokens, free device memory 78.47 of 79.17 GiB, consumed memory 15.09 GiB, peak activation 1.87 GiB, CUDA graph memory 0.41 GiB, model memory 14.29 GiB, max_model_len 4096, gpu_memory_utilization 0.9, seed 0, chat template content format "string", generation-config override line, JIT warm-up line (0.00 s), kernel JIT monitor warnings during serving (0), warning count (3), engine environment (`VLLM_USE_FLASHINFER_SAMPLER=0` only), start-up flags (apart from `--no-enable-prefix-caching` on the 8 nopc engines), engines started earlier in the container (0), compile cache before start (absent, 0 files).

**Start-up log diff, 20 one-in-flight 7B engines:** 102 start-up lines each. With numbers masked there are 96 line templates and only 4 are not shared by all engines. Those 4 are the two config lines, in a with-prefix-caching and a without-prefix-caching form (12 and 8 engines). No engine has a line the others lack: no extra warning, no fallback, no different kernel or backend line.

**Not logged anywhere, so not testable:** GPU UUID, serial or bus id, host or node name, CPU model, CUDA and torch versions as explicit lines (they are fixed by the image). Host identity is therefore not ruled out directly, only through the proxies below.

**Values that differ between containers, and how each lines up with the split** (4 exact and 4 inexact 7B pairs; "equal" means the capture and replay container have the same value):

| Variable | Equal in exact pairs | Equal in inexact pairs | Verdict |
|---|---|---|---|
| Host RAM class (about 1017, 843, 407 GiB) | 3 of 4 | 3 of 4 | Ruled out. Pair nopc 002 ran on a 407 GiB and an 843 GiB host and is 250/250. |
| CPU speed class (Dynamo transform under or over 4 s) | 2 of 4 | 2 of 4 | Ruled out. |
| Compile time, weight load time, engine start time | 0 or 1 of 4 | 0 of 4 | Ruled out (differ in exact pairs). |
| Time of day | n/a | n/a | Ruled out. Exact and inexact pairs interleave: captures 20:10 to 20:22, replays 20:44 to 21:00. |
| Requests served, final prefix-cache hit rate | 0 to 2 of 4 | 0 to 2 of 4 | Ruled out. |
| Artifact size, exact bytes | 1 of 4 | 0 of 4 | Too fine: sizes jitter by 2 to 4 bytes inside a variant. |
| Artifact variant (base, A, B, A+B) | 3 of 4 | 0 of 4 | 7 of 8. Fails on nopc 002 (A against base, exact). |
| Artifact component A present | 3 of 4 | 2 of 4 | Ruled out as sole cause. |
| **Artifact component B present** | **4 of 4** | **0 of 4** | **Candidate: perfect split, 8 of 8.** |

The artifact line is `collected artifacts: 29 entries, 3 artifacts, N bytes total`, logged once per default-mode engine by vLLM's torch.compile backend. N over the 24 default-mode 7B engines: 3,889,402 to 3,889,406 (13 engines), 3,920,562 to 3,920,566 (5), 3,944,878 (4), 3,976,038 (2). 3,920,562 - 3,889,402 = 31,160 and 3,944,878 - 3,889,402 = 55,476, and 3,889,402 + 31,160 + 55,476 = 3,976,038 exactly, so the four sizes are a base plus two independent on/off components. The small model's 12 default-mode engines all logged 3,952,455 to 3,952,459. Batch-invariant engines log no artifact line, so their variant is unknown.

Chance check: 4 of the 16 seqref_real and nopc containers carry B, one in each of 4 different pairs. If the 4 inexact pairs were unrelated to B, the chance they would be exactly those 4 pairs is 1 in C(8,4) = 1 in 70 (0.014). Caveat: about ten varying features were examined before this one was built, so the true surprise is smaller than 1 in 70.

### A1(c) What the mismatches look like

Script: `a13_mismatch_shape.py`. Unit: model call, capture output against the replay container's output for the identical prompt, in the 4 inexact pairs (n = 1,181 calls, 747 exact, 434 mismatched). Token positions are estimated as character position times the capture output's engine-reported tokens per character, because no tokenizer is available offline.

- **Near-tie flips, not wholesale.** 410 of 434 mismatches (0.945) share at least 20 characters before diverging and 341 (0.786) share at least 100. 7 have no common prefix. In 3 one output is a prefix of the other. First divergence: median 242 characters (p10 53, p90 728), estimated median token 54 (p10 12, p90 157), median 36 percent of the way through the shorter output.
- **Rate.** 434 divergences over 72,231 tokens generated before any divergence: one per 166 generated tokens (0.0060 per token). The two arms agree: 1 per 161 with prefix caching, 1 per 172 without.
- **Output length drives who fails.** By quartile of capture output tokens (cuts 21, 67, 234): 313/320, 237/273, 152/293, 45/295 exact. Outputs that hit the 256-token cap: 44/287 exact; outputs that stopped: 703/894.
- **Stratum** follows length: plain 102/405, retrieval 206/303, guardrail 77/111, tool_derivable 180/180, tool_live 182/182. Second calls of tool requests 181/181.
- **Prompt length** has no direction of its own: by quartile of prompt tokens (cuts 71, 260, 306) 111/300, 160/314, 277/288, 199/279. The pattern is the stratum mix (short prompts are the plain requests with long answers).
- **Position and time.** Flat. By decile of position in the container: 88/120, 67/119, 67/117, 76/118, 84/117, 68/120, 74/118, 67/117, 81/119, 75/116. By tercile of wall-clock time since the container's first call: 252/393, 245/393, 250/395. First mismatch at call index 15, 5, 6 and 7 in the four containers, which is what a rate of 1 per 166 tokens gives. The difference is there from the start and does not grow.
- **Same requests in both arms?** Only shard 003 is inexact in both arms. Of 296 calls, 108 diverge in seqref_real and 107 in nopc, 82 in both (39.0 expected if independent). That overlap is the length effect: the same long outputs are at risk in every pair. Of the 82, 22 diverge at the same character position in both arms.
- **Meaning.** Mismatched outputs stay close: embedding cosine median 0.982 and 0.983, 0.950 and 0.944 of them at or above 0.90; edit similarity median 0.664 and 0.700 (from `scores/seqref_real*.csv`, T1 rows).

### A1(d) Which side is the odd one, and container classes

Scripts: `a10_classes.py` (classes), `a12_artifact_agreement.py` (all pairs, by artifact, cache setting and order).

**Classes.** Among the 20 one-in-flight default-mode 7B containers, 88 container pairs share at least 20 identical prompts. Exactly 4 pairs agree on every shared prompt (1,186/1,186): the 4 exact capture/replay pairs. The other 84 pairs agree on 0.551 to 0.893 of shared prompts (pooled 7,503/11,109 = 0.675), none exact. So the outputs alone give 16 classes: four of size two and twelve singletons. Adding the four 16-in-flight captures gives 24 containers and still only those 4 exact pairs. Containers do **not** fall into two or three global classes, because three things change outputs and they are crossed in this design:

| Prefix cache, the two sides | Request order | Component B | Exact / shared prompts | Container pairs | Range over pairs |
|---|---|---|---|---|---|
| on / on | same | equal | 596/596 = 1.000 | 2 | 1.000 |
| off / off | same | equal | 590/590 = 1.000 | 2 | 1.000 |
| on / on | same | differs | 359/577 = 0.622 | 2 | 0.611 to 0.634 |
| off / off | same | differs | 371/583 = 0.636 | 2 | 0.632 to 0.640 |
| on / off | same | equal | 2,140/3,009 = 0.711 | 10 | 0.611 to 0.805 |
| on / off | same | differs | 1,086/1,750 = 0.621 | 6 | 0.604 to 0.637 |
| on / on | different | equal | 888/1,280 = 0.694 | 16 | 0.560 to 0.811 |
| on / on | different | differs | 854/1,315 = 0.649 | 16 | 0.551 to 0.718 |
| on / off | different | equal | 917/1,268 = 0.723 | 16 | 0.645 to 0.893 |
| on / off | different | differs | 888/1,327 = 0.669 | 16 | 0.551 to 0.736 |

Reading:

1. Same order, same cache setting, B equal: exact in 4 of 4 pairs. B differing: about 0.63 in 4 of 4.
2. In every confounded row, B-equal pairs agree more than B-different pairs (0.711 against 0.621, 0.694 against 0.649, 0.723 against 0.669). B carries information beyond the 8 pairs it was found on.
3. Prefix caching changes outputs by itself. With the same artifact variant (base) on both sides and the same request order, a cache-on container and a cache-off container agree on 0.744 to 0.805 of prompts (shards 000 and 001, 6 comparisons, for example 227/305 and 231/291). First mismatch at call index 1 in shard 000, which is the first call that can hit the cache.
4. Order changes outputs when the cache is on. Within one container, the same prompt generated a second time gave a different output in 12 of 77 repeats on cache-on one-in-flight 7B containers, and in 0 of 54 repeats on cache-off containers. Batch-invariant engines: 0 of 112 (7B) and 0 of 621 (small model), with prefix caching on.

**Which side is odd.** Third containers settle it only for shard 001. There the two seqref_real containers (cache on, base) agree with the nopc replay 3NVPJR (cache off, base) on 231/291 and 248/308 (0.794, 0.805), the level of a pure cache-setting difference, but with the nopc capture 17AEZR (B) on only 181/291 (0.622). So 17AEZR, the capture side, is the odd container in nopc 001. In shards 002 and 003 every cross comparison is at 0.60 to 0.65 and no side can be singled out from outputs. By the artifact marker the odd containers are 17AEZR (capture), WRWJMR (replay), TCAD3R (replay) and EJ8VVR (replay): one capture side and three replay sides, so it is not a capture-versus-replay effect.

**What does not fit cleanly.** Three same-order cross-cache comparisons with B equal are at the "different" level rather than the 0.74 to 0.80 seen in shards 000 and 001: 7Y9BTR (A, cache on) against 4P5JKR (A, off) and D7C5RR (base, off) 174/285 = 0.611 each; QWCKKR (A, on) against Q0CXQR (base, off) 183/292 = 0.627; TCAD3R (A+B, on) against EJ8VVR (A+B, off) 198/304 = 0.651. All three have a non-base artifact on the cache-on side. Either component A matters when prefix caching is on, or the artifact size is a coarse fingerprint of a compile outcome that has more than two relevant states. The data cannot tell these apart. The marker should be reported as a marker, not as the mechanism.

### A1(e) Small model: is the order control (0.696) order or container class?

Script: `a12_artifact_agreement.py` (block 4), `a10_classes.py`, `a13_mismatch_shape.py` (last block).

- All 12 small-model default-mode engines logged the same artifact variant. The 4 same-order pairs are 250/250 (calls 1,200/1,200; within-class 1,172/1,172 distinct prompts).
- The order control (seqref capture against the r_conc one-at-a-time replay) is inexact in all 8 container pairs: 70, 89, 95, 95, 104, 73, 99 and 71 of 125 (0.560 to 0.832), total 696/1000.
- Unlike the 7B container effect, it grows with position in the replay container. By decile: 81, 77, 79, 73, 63, 59, 68, 66, 70, 60 of 100. First 10 requests of each r_conc replay container: 18/20 exact. A fixed container difference is flat from the first request (A1c); a state effect builds up as the cache contents of the two containers drift apart.
- Same prompt repeated within one small-model container: 0 different of 100 repeats one in flight; 3 different of 44 repeats on the 16-in-flight captures.
- Divergence rate: 1 per 243 generated tokens, against 1 per 166 for the 7B container effect and 1 per 321 for 7B cache on against off.

Conclusion: for the small model the 0.696 is consistent with request order and shard partition changing the prefix-cache state, and there is no sign of a container class. It is not proven: the run has no small-model pair with different order and prefix caching off, and no small-model pair with a different artifact variant. With 4 same-order pairs, a container effect with a per-pair probability of up to about 0.5 would still give 4 of 4 exact one time in 16.

### A1(f) Most likely cause, what is ruled out, what would settle it

**Most likely cause (about 60 percent):** vLLM's default mode compiles the model with torch.compile at every engine start, and on the 7B model the compile did not produce the same code every time. The engine config in the logs shows the inductor option `benchmark_combo_kernel: True`, which by its name makes a compile-time choice from a timing measurement; a timing-based choice would differ between containers and would explain discrete artifact variants. Two engines with different compiled kernels run slightly different floating-point arithmetic, and greedy decoding then flips at near-ties, at about 1 token in 166. What that option does in the torch build used was not verified; the mechanism is a hypothesis, the size split is the observation. This also squares with prior work that reports default vLLM as bit-exact once hardware, software and batch are fixed: here the software that ran was not fixed, because it was rebuilt at each start.

**Ruled out with high confidence:** request order, shard boundaries, prefix-cache setting (the split appears with caching off), batching (one in flight on both sides), GPU model, driver, vLLM version, model revision, dtype, attention backend, CUDA graph settings, KV cache size and block count, memory figures, start-up flags, engine environment, earlier engines in the container, compile-cache state before start, host RAM class, CPU speed, time of day, requests served.

**Not ruled out:** the physical GPU or host (not logged), a second compile-time difference that leaves the artifact size unchanged.

**One cheap run that settles it** (8 H100 containers, about 3 minutes each, 7B model, default mode, prefix caching off, one in flight, the same 100 plain prompts with max_tokens 256):
1. Log, per container: sha256 of every file under `/root/.cache/vllm/torch_compile_cache`, `nvidia-smi --query-gpu=uuid,serial,pci.bus_id`, hostname and CPU model.
2. Group containers by output and by artifact hash. If the groups coincide and do not follow GPU or host, the compile is the cause.
3. Repeat with compilation taken out of play, either `enforce_eager=True` (it is `False` in every engine config line of this run) or all 8 containers loading one pre-built compile cache from a shared volume. If all 8 then agree on 100 of 100 prompts, the paper can name the cause and the remedy.

---

## A2. Hardware arm (H100 capture, L4 replay, batch-invariant on both)

Script: `a20_hardware.py`. Post hoc. Call-level, identical prompts only (second calls of tool_live requests whose live tool result changed are excluded because their prompt differs). One L4 container (R782WR) replayed both models; three H100 capture containers.

| | Small model (1.5B) | 7B |
|---|---|---|
| Calls compared | 1,127 | 1,133 |
| Exact | 647 (0.574) | 695 (0.613) |
| Mismatched | 480 | 438 |
| First divergence, characters: p10 / median / p90 | 30 / 190 / 562 | 46 / 218 / 686 |
| First divergence, estimated tokens: p10 / median / p90 | 6 / 43 / 114 | 10 / 49 / 140 |
| Near-tie flips (common prefix of 20 chars or more) | 445/480 = 0.927 | 417/438 = 0.952 |
| Common prefix of 100 chars or more | 338/480 = 0.704 | 330/438 = 0.753 |
| No common prefix | 15 | 6 |
| Divergence rate | 1 per 106 tokens | 1 per 151 tokens |
| Exact by stratum: plain | 80/400 | 97/400 |
| retrieval | 216/300 | 194/300 |
| guardrail | 34/100 | 71/100 |
| tool_derivable | 184/194 | 200/200 |
| tool_live (identical prompts only) | 133/133 | 133/133 |
| Near-tie share of mismatches: plain | 306/320 | 291/303 |
| retrieval | 74/84 | 99/106 |
| guardrail | 58/66 | 27/29 |
| tool_derivable | 7/10 | none mismatched |
| Exact by quartile of output tokens | 327/332, 199/232, 99/281, 22/282 | 311/311, 213/267, 132/272, 39/283 |
| Exact, outputs that hit the 256-token cap | 20/235 | 39/276 |
| Exact by capture container | 180/297, 242/422, 225/408 | 179/288, 180/287, 336/558 |

Flat over position in the container and over time for both models. The shape is the same as the default-mode container effect in A1c: late near-tie flips, driven by output length.

**Log differences between the L4 engines and the H100 batch-invariant engines beyond the GPU:**
- **FlashAttention version 2 on the L4, version 3 on every H100 engine.** Both report the FLASH_ATTN backend out of the same candidate list. So the hardware arm changes the attention kernel implementation, not only the device.
- torch.compile cache directory hash differs (small model 19bf959f94 on L4 against 15c828213d on H100; 7B 225e5c2656 against f976649bd3): the compiled graph was built under a different key on the L4.
- The line "Chunked prefill is enabled with max_num_batched_tokens=8192" is in every H100 log and absent from both L4 logs; the engine config line still says `enable_chunked_prefill=True` on the L4.
- Memory-driven values differ as expected (KV cache 594,592 tokens and 73,696 tokens on the L4 against 2,480,496 and 1,024,688; CUDA graph memory 0.20 and 0.24 GiB against 0.12 and 0.16).
- Same on both: dtype bfloat16, vLLM 0.33.0, driver 610.57.04, revisions, `VLLM_BATCH_INVARIANT=1`, CUDA graph mode, start-up flags. No other line template differs.

Caveats: one L4 container; one direction (H100 to L4); the 7B engine on the L4 was the second engine in its container and had 73,696 tokens of KV cache for 16 requests in flight; the "hardware" effect cannot be separated from the FlashAttention 2 against 3 code path.

---

## A3. Throughput and latency: the price of batch-invariant mode

Script: `a30_throughput.py`. Post hoc. From capture timestamps (`t_start`, `t_end` per model call). Busy interval of a shard job is first `t_start` to last `t_end`. Output tokens are the engine-reported counts in the capture spans.

**Small model (1.5B), H100**

| Layout | Arm | Requests | Busy s | Requests/s | Output tokens/s | Call latency mean / p50 / p95 (s) | ms per output token (median) |
|---|---|---|---|---|---|---|---|
| Batch-invariant, 16 in flight | main | 4,000 | 212.4 | 18.83 | 2,145 | 0.64 / 0.30 / 1.69 | 6.9 |
| Default, 16 in flight | r_conc | 1,000 | 23.9 | 41.79 | 4,792 | 0.28 / 0.14 / 0.74 | 3.1 |
| Default, 1 in flight | seqref | 1,000 | 283.1 | 3.53 | 405 | 0.22 / 0.11 / 0.59 | 2.5 |
| Batch-invariant, 1 in flight, temp 0.7 | r_seed | 1,000 | 848.7 | 1.18 | 141 | 0.71 / 0.37 / 1.78 | 7.0 |

**7B, H100**

| Layout | Arm | Requests | Busy s | Requests/s | Output tokens/s | Call latency mean / p50 / p95 (s) | ms per output token (median) |
|---|---|---|---|---|---|---|---|
| Batch-invariant, 16 in flight | main_real | 1,000 | 155.2 | 6.44 | 795 | 1.92 / 1.17 / 4.74 | 19.0 |
| Default, 16 in flight | r_conc_real | 1,000 | 58.0 | 17.24 | 2,147 | 0.69 / 0.43 / 1.71 | 6.8 |
| Default, 1 in flight | seqref_real | 1,000 | 759.7 | 1.32 | 164 | 0.62 / 0.38 / 1.55 | 6.1 |
| Default, 1 in flight, prefix cache off | seqref_real_nopc | 1,000 | 777.1 | 1.29 | 159 | 0.64 / 0.39 / 1.56 | 6.3 |

**On identical request ids** (the 1,000 S1000 requests are in all three arms of each model, first-call prompt identical in 1,000 of 1,000; output tokens of those calls within 0.5 percent of each other across arms):

| | Small model | 7B |
|---|---|---|
| First-call latency, batch-invariant 16: mean / p50 / p95 | 0.75 / 0.47 / 1.70 s | 2.21 / 1.54 / 4.75 s |
| First-call latency, default 16 | 0.32 / 0.21 / 0.75 s | 0.80 / 0.57 / 1.72 s |
| First-call latency, default 1 | 0.26 / 0.17 / 0.59 s | 0.72 / 0.50 / 1.55 s |
| Paired latency ratio, batch-invariant 16 over default 16: median (p10, p90) | 2.25 (1.75, 2.53) | 2.81 (2.49, 2.94) |
| Throughput, default 16 over batch-invariant 16, output tokens/s | 2.23 | 2.70 |
| Throughput, default 16 over default 1 | 11.8 | 13.1 |
| Throughput, batch-invariant 16 over default 1 | 5.3 | 4.9 |

**Result: batch-invariant mode cost a factor of 2.2 (small model) and 2.7 (7B) in throughput and in per-call latency at 16 in flight on an H100.** It still delivered about 5 times the throughput of default mode one request at a time, which is the other way this run obtained exact replay in default mode (and only in some container pairs).

Confounds: different containers per arm; main shards run 500 requests of the 4,000-request mix while r_conc shards run 500 of S1000 (the tokens-per-second ratio and the paired latency ratio on identical ids both remove this); main containers served both models in turn, one engine at a time going by the free-memory figures in the engine logs; busy intervals are short (12 to 40 s per shard at 16 in flight) and include the first requests after engine start, so warm-up is inside the figures for every arm; the client holds exactly 16 in flight, so this is closed-loop throughput, not a latency-under-load curve; latencies are gateway-side per model call; r_seed samples at temperature 0.7, so its outputs and lengths differ and it is only a rough single-stream figure for batch-invariant mode (about 2.8 times slower per token than default single stream on the small model). No 7B batch-invariant single-stream arm exists.

---

## A4. How old the records were at replay

Script: `a40_gap.py`. Post hoc. Replay generation time minus capture time of the same request (first model call), at the tier that generated.

| Replay arm | Capture arm | Requests | Gap min / median / max (minutes) |
|---|---|---|---|
| main | main | 4,000 | 4.6 / 7.5 / 9.1 |
| main_real | main_real | 1,000 | 6.8 / 8.5 / 9.6 |
| f_model | main | 1,000 | 12.7 / 13.9 / 15.3 |
| f_template | main | 1,000 | 14.1 / 14.9 / 16.0 |
| f_corpus | main | 94 generated | 13.7 / 14.4 / 15.5 |
| f_all | main | 1,000 | 14.3 / 15.7 / 17.2 |
| f_hardware | main | 1,000 | 31.1 / 34.3 / 37.7 |
| f_hardware_real | main_real | 1,000 | 38.2 / 46.6 / 57.3 |
| seqref | seqref | 1,000 | 12.3 / 14.7 / 16.8 |
| seqref_real | seqref_real | 1,000 | 34.3 / 36.9 / 38.5 |
| seqref_real_nopc | seqref_real_nopc | 1,000 | 36.9 / 37.8 / 39.9 |
| r_conc | r_conc | 1,000 | 30.7 / 37.3 / 44.3 |
| r_conc_real | r_conc_real | 1,000 | 36.2 / 43.3 / 48.3 |
| r_seed | r_seed | 1,000 | 48.5 / 50.1 / 54.4 |

Pooled over 16,094 request replays: min 4.6, median 15.6, max 57.3 minutes. The last replay generation was 96.0 minutes after run start; the whole run took 3.31 hours including scoring. Not covered: the P3 erasure replays (their rows are not in this copy); P4 rows reuse main and f_model generations.

**The paper must say that every record was under one hour old when replayed.** The run says nothing about replay after weeks or years, across driver, library or image updates.

---

## A5. Cluster-level view of the headline results

Script: `a50_cluster.py`. Post hoc.

**Small model, main arm, T0u** (8 shards of 500; 3 capture containers, 4 replay containers, 5 distinct container pairs):

| Shard | Capture to replay | OR-exact | Not tool_live | tool_live |
|---|---|---|---|---|
| 000 | 5VQCDR to XB205R | 460/500 | 442/442 | 18/58 |
| 001 | ABQNRR to 7NDPDR | 465/500 | 451/451 | 14/49 |
| 002 | P6B3CR to 7VGQ6R | 467/500 | 447/447 | 20/53 |
| 003 | ABQNRR to EFDZ0R | 469/500 | 460/460 | 9/40 |
| 004 | 5VQCDR to XB205R | 474/500 | 453/453 | 21/47 |
| 005 | ABQNRR to 7NDPDR | 464/500 | 445/445 | 19/55 |
| 006 | P6B3CR to 7VGQ6R | 458/500 | 439/439 | 19/61 |
| 007 | 5VQCDR to EFDZ0R | 478/500 | 463/463 | 15/37 |

Total 3,735/4,000. Per-shard rate 0.916 to 0.956; all of the spread is the share of tool_live requests in the shard. Every request outside tool_live is exact in 8 of 8 shards and 5 of 5 container pairs (3,600/3,600). Inside tool_live, clock is 0 of n in every shard (0/200) and stock_lookup is 9/15 to 21/27 per shard (135/200). PR equals OR-exact in every shard.

By container pair: P6B3CR to 7VGQ6R 925/1000; 5VQCDR to XB205R 934/1000; 5VQCDR to EFDZ0R 478/500; ABQNRR to 7NDPDR 929/1000; ABQNRR to EFDZ0R 469/500.

**Small model, main arm, T0u+t and T1:** 500/500 in each of the 8 shards, 4,000/4,000, all 5 container pairs exact.

**7B, main_real** (4 shards of 250; 3 capture containers, 4 replay containers, 4 pairs): T0u 229, 234, 236 and 234 of 250 (933/1,000); every non-tool_live request exact in 4 of 4 shards (900/900); T0u+t and T1 250/250 in each shard.

**P0 consistency groups:** p0_det has one group: containers 5YV8QR (A), TMXH6R (B), QTJHWR (C), 500 requests, A-B 500/500, A-C 500/500, B-C 500/500, and three runs inside A 500/500 each. p0_real has two groups of 250 requests on six containers (X9JAKR, WJDC5R, A7GATR and G14AXR, PA0QSR, VNHQ7R), every comparison 250/250. Cross-container comparisons 1,500/1,500 for each model, exact in every stratum.

**Wider batch-invariant evidence** (`a10_classes.py`, contrast blocks): over all batch-invariant H100 containers that generated the same prompt, 28 container pairs on the small model (17 containers) agree on 7,680/7,680 shared prompts and 10 pairs on the 7B (13 containers) on 2,644/2,644. No batch-invariant pair on the same hardware disagreed on any prompt, and no repeated prompt inside a batch-invariant container gave a second output (0 of 621 and 0 of 112 repeats).

What the cluster count means for the paper: the headline exact-match claims rest on 5 container pairs (small model) and 4 (7B) for the main arm, and on 3 and 6 containers for P0. Within those, the result is uniform, with no shard or pair below 1.000 outside tool_live. The Wilson intervals in the report treat 4,000 requests as independent; the honest statement is "exact in every one of 5 container pairs" next to the request counts.

---

## A6. driver_done.json: ok 137, done 138

Script: `a60_driver_ok.py`. Post hoc.

The job is **`prepare`**, and nothing went wrong.

- Journal: 138 `job_submit` (138 distinct jobs, every attempt = 1), 138 `job_ok`, no `job_failed`, `job_retry`, `job_refused` or `job_blocked`. 138 done markers, all with status ok. `run_end` says done 138, failed none, blocked 0, status complete.
- `prepare` is the only job with a `job_ok` before the first stage after prepare starts (journal line 6).
- Code (`modal_app/orchestrate.py`): `orchestrate()` first calls `run_jobs([plan.job("prepare")], ...)` (line 430), rebuilds the plan from the shards that prepare wrote (line 434), then calls `run_jobs(plan.jobs, ...)` on all 138 jobs (line 436). Inside `run_jobs`, `done` starts as every job that already has a done marker (line 202) and `n_ok` starts at 0 (line 216) and is incremented only for jobs that finish during that call (line 312). The summary written to `driver_done.json` is the second call's (line 352): `done` = 138 includes prepare, `ok` = 137 does not.

So `ok` counts "jobs completed in the last scheduling pass", not "jobs that succeeded". It is a counting quirk of the driver. Caveat: this was read against the harness code in this repository; the journal fits this code exactly.

---

## Consequences for reporting the results (most important first)

1. **Default-mode non-reproducibility has a named candidate cause, and the paper's wording must change.** The sentence the pre-registration prescribes ("not exactly reproducible across request order and cache state, even one request at a time") is wrong for the 7B model: with order and cache state equal, and with prefix caching off, 4 of 8 container pairs still failed, and they are exactly the 4 pairs whose engines logged a different torch.compile artifact (component B on one side). The paper should report the 12-row pair table, say that default mode recompiles the model at every engine start and that the compiled artifact was not the same in every container, state this as an association found post hoc on 8 pairs (1 in 70 by chance, before allowing for the search), and not claim the mechanism until the one-run check in A1f is done. The prior "bit-exact once hardware, software and batch are fixed" result in the literature is not contradicted, because here the compiled code was not fixed.
2. **A lineage record that wants exact replay in default mode needs a field the run did not capture.** GPU class, driver, engine version and flags were identical in pairs that disagreed. If A1f confirms the compile artifact, the record needs a digest of the compiled artifact (or the engine must run without per-start compilation, or load a pinned compile cache). That is a concrete design consequence the paper can state as "found, not yet confirmed".
3. **Three separate sources of default-mode divergence, each with a rate.** Container compile variant: 1 divergence per 166 generated tokens. Prefix cache on against off, same variant and order: 1 per 321. Order with the cache on (small model order control): 1 per 243. Hardware change under batch-invariant mode: 1 per 106 (small) and 1 per 151 (7B). In every case 93 to 97 percent of mismatches are near-tie flips after a shared prefix, the median first divergence is around token 45 to 55, and exactness falls with output length (7B container effect: 313/320 exact in the shortest quartile, 45/295 in the longest). The paper should present default-mode failure as a per-token hazard, not a per-request rate, and should say the request-level figures depend on the 256-token cap.
4. **Batch-invariant mode has a measured price: 2.2 times (small model) and 2.7 times (7B) lower throughput and higher latency at 16 in flight on an H100.** It remains about 5 times faster than default mode one request at a time. State the confounds (closed loop, short intervals, one GPU type).
5. **The seqref_real 0.781 and seqref_real_nopc 0.785 figures and their intervals should go.** They are averages of pairs at 1.000 and pairs at about 0.56. Report per pair. The same holds for the order-control figure on the 7B (0.581), which mixes order, cache state and compile variant.
6. **The small model's order control (0.696) can be kept as an order and cache-state effect, with a caveat.** All small-model engines logged one artifact variant, same-order pairs are 4 of 4 exact, and the mismatch rate grows with position in the container (81/100 in the first decile, 60/100 in the last), unlike the flat container effect. It is still 4 pairs, with no cache-off different-order control.
7. **The hardware arm is not a pure hardware comparison.** The L4 ran FlashAttention version 2 and the H100 version 3. The paper should say "H100 to L4, which also changes the attention kernel version", and that it is one L4 container in one direction.
8. **State the age of the records.** Every replay happened 4.6 to 57.3 minutes after capture (median 15.6). The paper must not imply anything about replay after the retention period; this belongs in limitations.
9. **Headline claims should carry cluster counts.** Main arm: 8 shards, 5 container pairs (small model), 4 pairs (7B); P0: 3 and 6 containers. The result is uniform across them (every non-tool_live request exact in every shard), and across all 38 batch-invariant container pairs that shared prompts (10,324/10,324). Say that, instead of leaning on n = 4,000 intervals.
10. **driver_done ok 137 against done 138 is a counter quirk (the prepare job), not a failed job.** One sentence in the audit trail; no effect on results.

## Files

- `analysis/posthoc/EXTRA_ANALYSES_A.md` (this file)
- `analysis/posthoc/a_common.py` shared helpers
- `analysis/posthoc/a00_verify.py` verification
- `analysis/posthoc/a10_classes.py` A1 pair table and container classes
- `analysis/posthoc/a11_engine_features.py` A1 engine records and log diff
- `analysis/posthoc/a12_artifact_agreement.py` A1 artifact marker, all-pairs table, repeats, small model
- `analysis/posthoc/a13_mismatch_shape.py` A1 mismatch shape
- `analysis/posthoc/a20_hardware.py` A2
- `analysis/posthoc/a30_throughput.py` A3
- `analysis/posthoc/a40_gap.py` A4
- `analysis/posthoc/a50_cluster.py` A5
- `analysis/posthoc/a60_driver_ok.py` A6
- `analysis/posthoc/out/a*.txt`, `a11_engine_features.csv` and `.json`, `a10_classes.json` outputs
