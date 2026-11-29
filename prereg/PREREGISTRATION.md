# Article #3: pre-registration

**STATUS: FROZEN 2026-11-14.** Srikar, after seeing the per-stratum rule (§4, P1) and the abstract sentence (§10): "plan is looking good". The run structure in §7 follows his instruction in the same message: one smoke run, one main run, wall time before cost. Rules P0-P6 change only by a dated amendment with its reason, and never after the data a rule judges exists. Amendments forced by the smoke run are legitimate if made before the main run starts.

*Supersedes PREREGISTRATION_DRAFT_2026-11-03.md. Incorporates PREREG_DECISIONS_2026-11-13.md (sections B and C, accepted) and [redacted: name of an internal review file dated 2026-11-14] (eight changes, all applied; where this file refines one, §11 says how). No request has been captured and no GPU has run.*

## 0. The question

What is the least content a lineage record must keep for an AI output to be reconstructed, when everything else is held as identifiers and versions? What does each tier of that record cost, what survives erasure, and what can a provider and a deployer each rebuild from their own half?

## 1. System under test

- **Application shim (deployer side).** Renders the prompt template, runs retrieval, runs the tool loop, and passes lineage identifiers to the gateway as request metadata. Two synthetic tenants, A and B, each with its own template versions and policy version.
- **Gateway (provider side).** Article #1's `admission_gateway.py` plumbing with budgets off, extended to emit OpenTelemetry GenAI-convention spans. Sees the assembled request body, the model routing, decoding parameters and timing, and applies the output guardrail. Cited as infrastructure, not re-argued.
- **Capture.** An OpenTelemetry Collector processor (Go, contrib style; a Python processor behind an OTLP receiver if Go does not fit the window, stated as a limitation). It stamps the lineage profile (template identity from the existing `gen_ai.prompt.name` and `gen_ai.prompt.version`; adds `lineage.guardrail.decision`, `lineage.tenant.policy_version`, `lineage.evidence.origin`, the last credited to semconv issue #386; see amendment A1), replaces content with references (content id, SHA-256 digest, store URI), and appends the metadata record to a per-tenant hash-chained store with a Merkle commitment every 1,000 records.
- **Serving.** vLLM 0.33.0 (PyPI latest on 2026-11-14), one Modal L4 per container. Resolved engine config printed and stored per container, including whether batch-invariant mode is on. If 0.33.0 fails the smoke run the pin changes by amendment before P0.
  - **M-det:** `Qwen/Qwen2.5-1.5B-Instruct` @ `989aa7980e4cf806f80c7fef2b1adb7bc71aa306`.
  - **M-real:** `Qwen/Qwen2.5-7B-Instruct` @ `a09a35458c702b33eeacc393d103063234e8bc28`.
  - **Floating replacement for M-det:** `Qwen/Qwen3-1.7B` @ `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`, thinking disabled.
  - Default decoding: greedy, batch size 1 (one request in flight), fixed engine seed, output cap 256 tokens, `finish_reason` recorded.
- **Stores.** Metadata tier: SQLite, append-only table. Content tier: object store, encrypted under per-tenant keys. Record size is measured on the serialized OTLP protobuf of the metadata record and on the stored row.

## 2. Elements of a request, and what the record holds for each

| Element | Handle in the metadata tier | Behaviour between capture and replay |
|---|---|---|
| Model | repository + revision | fixed under the pin; floats to the replacement model |
| Decoding parameters, seed | values | fixed |
| Template text | template id + version | fixed under the pin; alias floats to v2 |
| Request-time date variable | request timestamp (UTC, ms) | re-derived from the timestamp |
| Retrieved passages | corpus version + document ids | fixed under the pin; corpus drift arm |
| Tool: calculator | tool id + version | pure function |
| Tool: versioned lookup | tool id + table version + key | fixed under the version |
| Tool: live lookup | tool id + key (the table has no version) | 30 % of rows updated between capture and replay, seeded |
| Tool: clock | tool id | always different |
| Guardrail | ruleset version + decision | fixed under the version |
| User's turn | content id + digest | content; cannot be re-derived |
| Intermediate model output (the tool call) | digest | regenerated at replay |
| Final output | digest | regenerated at replay |

**Tiers** are offline projections of one capture, not separate runs:
- **T0** metadata only.
- **T0u** T0 plus the user's turn by reference.
- **T0u+E** T0u plus the content of named elements E by reference (used only by the minimal-content search in P1).
- **T1** all content by reference. **T2** all content embedded in the record.

## 3. Workload

- **M-det: N = 4,000**, fixed seed, single-turn, English. Strata: **plain 1,600** (OpenAssistant `oasst1` @ `fdf72ae0827c1cda404aff25b6603abec9e3399b`, English prompter turns, at most 512 tokens); **retrieval 1,200** (queries from `BeIR/nq` @ `b7253e6c379163d024ddb1d6948152a91a2e3b46`; corpus slice of 100,000 passages = the gold passages of the sampled queries plus a seeded random fill; `BAAI/bge-small-en-v1.5` @ `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`, exact index, top 3); **tool-derivable 400** (200 calculator, 200 versioned lookup); **tool-live 400** (200 live lookup, 200 clock); **guardrail 400** (prompts whose outputs the pinned ruleset rewrites or blocks: pattern rules for email-like and account-number-like strings, and a deny-list). Tool and guardrail prompts are generated from seeded templates written for this harness.
- Every template binds one request-time variable, the current date.
- Tenants A and B own half of each stratum. Synthetic user ids: 200 per tenant, Zipf-distributed, seeded.
- Every arm and both models run on the full 4,000. (An earlier candidate used a 1,000-request subsample for the secondary arms to fit a $40 cap; Srikar lifted the cap on 2026-11-14, before the freeze.)
- Tool requests in which the model emits no tool call at capture are reported as their own row and are not dropped.

## 4. Measurements and rules

**Metrics.**
- **PR, prompt reconstruction (primary).** A request reconstructs if every model-call prompt rebuilt from the record has the SHA-256 recorded at capture. For the second call of a tool request, the first call's output is regenerated, so PR for those calls is conditional on the engine.
- **OR-exact, output reproduction (secondary).** Byte equality of the final output after stripping trailing whitespace and normalising line endings. Every OR figure comes from a GPU replay. None is imputed from PR.
- **OR-sem.** Cosine at least 0.90 on `BAAI/bge-base-en-v1.5` @ `a5beb1e3e68b9ab74eb54cfd186867f64f240e1a`. Reported also at 0.80 and 0.95, with the rate at which random pairs of outputs from the same stratum pass each threshold, and with normalised edit similarity beside it.
- Every proportion carries a Wilson 95 % interval and its n.

### P0. Engine consistency (gate)
500 stratified requests per model: three runs in container A and one run each in containers B and C. The 500 are split over parallel container groups, each with its own A, B and C, to save wall time. `c_within` = mean pairwise exact match among A's runs; `c` = mean pairwise exact match across containers (A1-B, A1-C, B-C). All pairs reported.
**Rule.** P0 runs inside the main run, in parallel with capture, and the analysis applies it first. If `c_det` < 0.99 the determinism setup is wrong: every M-det result of that run is void, the setup is fixed, and the run is repeated whole. The smoke run carries a 100-request cross-container consistency check so that a broken setup is caught before the main run; that check is not a result. Exact-match claims on a model are bounded by its own `c`. If `c_real` < 0.90, M-real is reported on OR-sem only and the abstract says so.

### P1. Reconstruction (the headline)
M-det, all 4,000 requests, pins honoured, **captured in one container and replayed in another** of the same GPU class. Unversioned elements (live lookup, clock) change between capture and replay as §2 states.
Reported per stratum for T0 and T0u: PR, OR-exact, OR-sem, and the attribution of each failure to the first element in assembly order whose rebuilt value differs. For T0, also the share of assembled-prompt tokens the record can regenerate, and decision-path completeness against the harness's ground truth. T0's text replay is zero by construction and is labelled so. T1 and T2 rebuild the stored prompt, so their output reproduction is `c` from P0 and is labelled so.
**Rule, evaluated separately for plain, retrieval, tool-derivable, tool-live and guardrail.** The claim "identifiers and versions plus the user's turn reconstruct the output" is made for a stratum only if its OR-exact on T0u is at least 0.9 × `c_det`. Where a stratum fails, the paper names the element that had to be held as content, and the stratum is scored on the ladder T0u+E, which adds content in assembly order (rendered template variables, then retrieved passages, then tool results, then T1); its minimal content is the first rung at which OR-exact reaches 0.9 × `c_det`. Every rung is replayed for every request in the main run, so no later run depends on the result. Rungs whose rebuilt prompt is bit-identical to one already replayed in the same container share that replay. The paper's headline is the union of the minimal sets and its size in bytes per request against T2.
**Expectation, written before data:** plain, retrieval, tool-derivable and guardrail pass on T0u; tool-live fails on T0u and passes once the tool result is held. Every outcome is reported, including a stratum expected to pass that fails.
**Decomposition check.** For single-call strata, OR-exact should equal PR × `c_det` within 2 points. If it does not, the paper does not present reconstruction as "lineage times engine consistency" and reports measured OR only.

### P2. Cost
Bytes per request for T0, T0u, T1, T2 and each T0u+E used (mean, median, p99); storage per million requests; hash-chain cost (ms per append, bytes per commitment); storage for retaining referenced templates, corpus slice and tool-table versions.
**Rule.** "The metadata tier is small enough to keep for the statutory period" is written only if T0's mean is at most 4 KB per request. Otherwise the measured figure is stated without the sentence.

### P3. Erasure
One user (the user id with the most requests) and one tenant (B). Measured: records and bytes removed per tier, time to complete, whether commitments verify after tombstoning, whether the tenant's content is unreadable after key destruction while its metadata records remain, what an erased request still shows (decision path, PR), and the share of each tier's bytes that is free text against identifiers and numbers.
**Rule.** Paired on request ids: PR and OR-exact of the surviving requests must be unchanged from their own pre-erasure values. This is a check expected to pass by design. A failure is reported as a defect of the design. The erased requests' loss of text replay under T0u is by construction and is stated as the cost of erasure.

### P4. The control split
On all 4,000. Provider record: model, routing, decoding, timing, gateway guardrail, and what the gateway received. Deployer record: template id and version, tenant policy version, retrieval ids, tool calls, end-user context. Two partitions of the user-supplied content, both run:
- **G-keep:** the gateway retains the request body it received, by reference.
- **G-digest:** the gateway retains only the body's digest; the deployer retains the user's turn.
For each partition: PR and OR for provider alone, deployer alone, and both joined through the handoff record (correlation id plus the exported subset), with the handoff's bytes per request and each side's content bytes. Deployer-alone replay does not know the model revision and uses the floating replacement.
**Rule.** All figures reported for both partitions. No threshold.

### P5. Drift (pins floating)
Four arms, one element floated at a time and then all: **F-model** (alias resolves to the replacement model); **F-corpus** (10 % of the slice's passages edited by replacing one sentence with a sentence from another passage, 2 % deleted, seeded; PR also computed at 5 % and 20 % edited); **F-template** (alias resolves to v2 = v1 plus the sentence "Answer in at most three sentences."); **F-all**. Reported per stratum as the gap to pins honoured on PR, OR-exact and OR-sem. Exact match near zero is expected under F-model; the informative figure there is OR-sem. No threshold. The template and corpus edits are author-chosen and the arm is labelled illustrative of direction.

### P5b. Realism arms, M-det
- **R-conc:** captured at concurrency 8 under continuous batching, replayed one request at a time in another container. If vLLM 0.33.0 offers batch-invariant mode on an L4, the capture is repeated with it on; if not, the paper says it was unavailable.
- **R-seed:** temperature 0.7, top-p 1.0, per-request seed recorded in the metadata tier; captured and replayed at batch size 1 in different containers. The only question is whether a recorded seed reproduces the output.
**Rule.** OR-exact and OR-sem reported for each against the greedy sequential baseline. If R-conc's OR-exact is below 0.9 × `c_det`, the paper states that exact replay of production traffic needs the batching condition recorded or controlled, and the abstract's exact-match figure is scoped to sequential capture.

### P6. Tamper evidence (component cost only)
Cost from P2 plus 1,000 seeded in-place edits to stored records; detection rate by the commitments. Expected 100 %. Reported as a check.

### M-real
All 4,000, greedy, pins honoured, capture and replay in different containers. PR, OR-exact and OR-sem per stratum. No floating or realism arms on this model.

## 5. Stopping and re-run rule
No condition is re-run to get a better number. A failed container is re-run whole with the same seed. One failed condition must not void its container: results are written per condition. The driver retries a failed shard once with the same seed and logs the retry. Additions after seeing data are labelled exploratory and reported apart.

## 6. Analysis and artifact
`analyse_lineage.py` encodes P0-P6 as written here and prints the verdicts. `reproduce.py` re-derives every table from raw CSVs with one check per number. `validate_all.py` must pass before any GPU: tier definitions, pins printed, one request in flight and greedy enforced where stated, seeds recorded, thresholds fixed, every condition mapped to its rule, capture and replay containers distinct. Released: processor, span emitter, replay tool, conformance check against the profile (a mapping to the ISO/IEC 24970 information model is added once the standard is published and obtained), request set with seeds, raw records and results. The data part carries CC BY-SA 4.0 with attribution (BeIR/nq) and Apache-2.0 (oasst1).

## 7. Run structure and cost (set 2026-11-14: one smoke run, one main run)

- **Smoke run, one command.** A dress rehearsal of the whole main run at small n: 40 stratified requests per arm, both models, every arm, both stages, the same driver code. It also runs the 100-request consistency check, then `analyse_lineage.py` and `reproduce.py` on its own output. It yields seconds per request, the tool-call rate, the guardrail hit rate, whether batch-invariant mode is available on an L4, and proof that every file the analysis needs is produced. Whatever it breaks is fixed, and any rule or pin affected is amended, before the main run.
- **Main run, one command, detached.** A remote driver function sequences two stages with no human step between them.
  - Stage 1, in parallel: P0 for both models; M-det capture; M-real capture; R-conc capture (and its batch-invariant repeat if available); R-seed capture.
  - Stage 2, started by the driver once stage 1's records are on the volume, in containers that did not capture: the pins-honoured replay with the full T0u+E ladder; F-model, F-corpus, F-template, F-all; the R-conc and R-seed replays; the M-real replay; the P4 deployer-alone replays.
  - Each condition is split into shards of about 500 requests (250 on the 7B), one container per shard, one request in flight per container. Shard assignment is seeded.
- **CPU passes** (P2, P3, the P4 partitions, P6, analysis) run locally on the fetched records. They need no Modal run.
- A second main run happens only if the P0 gate fails or a harness defect voids data. Never to improve a number.

Cost, unmeasured (assumes 3 s per request on the 1.5B, 9 s on the 7B, L4 at $0.80/h; the smoke run replaces these and the main run is re-quoted before launch):

| Item | Requests | Est. |
|---|---|---|
| M-det: P0, capture, honoured replay with ladder | about 11,500 | $8 |
| M-det: four floating arms | 16,000 | $11 |
| M-det: R-conc and R-seed, capture and replay (with optional repeat) | up to 20,000 | $13 |
| M-det: P4 replays | 4,000 | $3 |
| M-real: P0, capture, replay | 10,500 | $21 |
| Container start-up (about 145 shards) | | $6 |
| Smoke run | | $2 |
| **Total** | | **about $65** |

Wall time depends on how many GPUs the Modal workspace may run at once: about 1.5 h if all shards run together, about 6 h at the 12 concurrent containers article #1 used. Either way it is one detached command.

## 8. Order of work
VERIFICATION_LOG completed; harness and validator on the mock engine; smoke run; main run; CPU passes and analysis; Sections IV-V; review rounds; artifact.

## 9. Limits stated in advance
One GPU class (L4), so cross-hardware replay is not measured. Two small open-weights models. Single-turn requests only; earlier turns of a conversation are content and are not tested. English only. Plain prompts come from a crowd-written dataset, not production traffic, and carry little personal data. Tool and guardrail prompts, the template edit and the corpus drift are synthetic and author-chosen. Output capped at 256 tokens; the truncated share is reported per stratum. Tools are mocks.

## 10. Doc sentences that change with this design (proposed to Srikar; applied only on his approval)

- **Abstract, third sentence.** Old: "We measure whether a decision can be reconstructed from a record that keeps no conversation content." New: "We measure how little content a record must keep for a decision to be reconstructed, when everything else is held as identifiers and versions."
- **"The solution in one line".** Old: "keep the bulky and sensitive content in a separate tier that is referenced rather than embedded". New: "keep as content only what no version can regenerate, in a separate tier that is referenced rather than embedded".
- Left for the data, under G1: the abstract's bracketed results sentences (their shape changes from "metadata alone reconstructs x percent" to the minimal content set and its bytes), and component 3's closing sentence "the content tier can be deleted without destroying the answer", which P3 may contradict for the erased requests.

## 11. Where this file refines the review
- Change 2: the request-time date variable is re-derived from the recorded timestamp, so it is the "identifier suffices" case; live lookup and clock are the "content must be held" cases. Multi-turn is left out and named as a limit: it needs its own request source and a chained replay, which is a separate experiment.
- Change 3: the "PR times engine consistency" product is defined for single-call strata only. In tool requests the second prompt depends on a regenerated first output, so only the measured end-to-end figure is reported.
- Change 7: the partition is expressed by what the gateway retains of the body it received (G-keep, G-digest), because a gateway that sees only an assembled prompt holds either all of the content or a digest.

## 12. Amendments

**A1, 2026-11-14, before any harness code or data.** §1 originally listed four added attributes including `lineage.template.version`. Verification the same day found that the GenAI conventions already define `gen_ai.prompt.name` and `gen_ai.prompt.version` (registry at main `e6658f14`). The profile therefore uses those and adds three attributes. The conventions also define `gen_ai.prompt.variable.<key>`, which records variable values as span attributes; the profile moves those values to the content tier, and they are the "rendered template variables" rung of the P1 ladder. No rule P0-P6 changes. A third Doc sentence joins §10's list, in component 3. Old: "They define no attribute for the prompt template's version, the guardrail's decision, the tenant's policy version, or the origin of the evidence; the capture described here is emitted in those conventions and adds exactly those four." New: "They now carry the prompt template's name and version. They define no attribute for the guardrail's decision, the tenant's policy version, or the origin of the evidence; the capture described here is emitted in those conventions and adds those three."

**A2, 2026-11-14, before any harness code or data.** Srikar's Modal workspace is on the Starter plan (10 GPUs at once, 100 containers). §7's "one container per shard" is replaced by a pool: each stage is a Modal function capped at 10 containers, fed shard by shard, and a warm container takes the next shard of the same model without reloading it. Stage 2 is a different function from stage 1, so replay never runs in a container that captured; each record carries the Modal task id of its capture and its replay, and the validator rejects any request where the two are equal. Order inside the pool: P0 and the M-det capture first, so a failed gate is visible in the first hour. Results are written per shard. Estimated wall time about 7.5 h at the unmeasured timings (69 GPU-hours over 10 GPUs), re-quoted from the smoke run. The smoke run also tests several engine processes on one L4, each with one request in flight; if the smoke consistency check passes in that configuration it is used for M-det and recorded as the engine layout, and if it fails the layout stays one engine per GPU. No rule P0-P6 changes.

**A3, 2026-11-14, before any harness code or data.** The workspace usage limit is $42.50 (set by Modal, credits included) with $9.79 used, so about $32.71 of headroom against a main run estimated at $65; the limit rises only after Modal takes a payment at $10 in charges. The main run is therefore resumable: every request is checkpointed, and re-issuing the same command continues from the checkpoints with the same seeds. A resume after a platform halt (usage limit or preemption) is not a re-run under §5; each halt and resume is logged in RUNS.md with its time and the request counts before and after. Order inside the pool is by priority, so a halt never strands the headline: (1) P0 and M-det capture, (2) M-det pins-honoured replay with the ladder, (3) M-real, (4) floating arms, (5) realism arms, (6) P4 replays. No rule P0-P6 changes.

**A4, 2026-11-14, before any harness code or data.** Srikar asked for a shorter main run with nothing dropped. Three changes, none to a rule.
(1) *Shared replays.* Where two arms rebuild a bit-identical prompt for the same model, decoding parameters and engine layout, the prompt is replayed once and the output is used by both; this extends the ladder's sharing rule in P1 across arms. It applies to: the P4 deployer-alone replay under G-digest (same prompt and replacement model as F-model); the sequential replay of R-conc (same prompt, model and decoding as the pins-honoured replay); and F-corpus requests whose retrieved passages were not edited (same prompt as pins honoured). The paper states which figures share a replay. Replay sharing never crosses the capture/replay container boundary and never substitutes a capture-time output for a replay.
(2) *GPU class per model.* §1's "one Modal L4 per container" becomes: each model is captured and replayed on a single GPU class, chosen before the main run from the smoke run's timings among L4, L40S and H100, as the fastest class on which the smoke consistency check passes for that model. The choice uses timings and the consistency check only. §9's limit becomes "one GPU class per model".
(3) *Engine layout.* As in A2: several engine processes per GPU for M-det if the smoke consistency check passes in that layout.
Estimated load after (1): about 53 GPU-hours on L4 timings (was 69). Target wall time 2 to 3 h; the smoke run sets the real figure. Fallback, only on Srikar's decision after the smoke timings: P5 and R-seed on a 2,000-request stratified subsample.

**A5, 2026-11-14, before any harness code or data.** Srikar judged a 2 to 3 hour run excessive for what is measured. He is right: the volume came from [redacted: role label] moving every arm to N = 4,000 when the cost cap was lifted, and from serving one request at a time. Two changes, none to a rule.
(1) *Right-sizing.* The M-det capture and the P1 pins-honoured replay with the ladder stay at 4,000 (headline and byte statistics). P5 (floating arms), P5b (R-conc, R-seed), P4 and M-real return to a 1,000-request stratified subsample (400 plain / 300 retrieval / 100 tool-derivable / 100 tool-live / 100 guardrail, seeded). Reason: the outcomes these arms measure are expected near 0 or 1 per stratum, where n = 100 already gives a Wilson interval of a few points, far inside the distance to any threshold used. M-real's P0 uses 300 requests. Per-stratum figures at n = 100 are labelled with their intervals.
(2) *Engine layout candidates.* The layout for each model is chosen from the smoke run among: (a) one request in flight per engine, one engine per GPU; (b) several engines per GPU, one request in flight each; (c) batch-invariant mode on with concurrent requests. Choice rule: the fastest layout whose smoke consistency check (100 requests, across containers, compared with layout (a)) shows exact match on every request. If (c) is chosen, R-conc becomes its contrast (same concurrency, batch-invariant mode off), and a 1,000-request sequential reference under layout (a) is kept so sequential figures can still be stated. P0 in the main run is measured under the chosen layout and remains the gate.
Also recorded: Srikar chose the build in which the Collector runs on CPU between capture and replay (harness/DESIGN.md §1). Live-path capture latency is not measured and is a stated limit in §9.
Estimated load after (1), on the unmeasured L4 sequential timings: about 23 GPU-hours, roughly 2.3 h on 10 GPUs; less with a faster class for M-real, and a fraction of that if layout (c) passes. Estimated cost about $25 to $40. The smoke run replaces every figure here.

**A6, 2026-11-14, before any harness code or data.** Srikar allowed more than one smoke run to tune and calibrate. The pilot stage is now two runs, neither of which produces a result of the paper: **smoke 1, the engine probe** (`harness/modal_app/probe.py`: 60 prompts on M-det and 30 on M-real, on L4, L40S and H100, two containers per class, layouts a, b, c and a concurrent default-mode pass), which needs no lineage code and fixes the GPU class and engine layout; and **smoke 2, the dress rehearsal** of §7 on the built harness. Further pilot runs are allowed if one of these fails. Any amendment a pilot triggers is made before the main run.
Correction to A5's choice rule for layout (c): batch-invariant mode uses different kernels from the default mode, so its outputs need not equal layout (a)'s. Layout (c) is eligible if it is exact against itself: identical outputs across two containers, and identical outputs whether the same batch-invariant engine serves requests one at a time or concurrently. Layout (b) is eligible if it is exact across containers and against layout (a). The probe's prompts are the first English root prompts of the oasst1 validation split in message-id order, not the main request set.

**A7, 2026-11-14, after smoke 1 (engine probe `probe_2026-11-14_165058`, pilot data only), before any harness code or main-run data.**
*What the probe showed* (60 prompts on M-det, 30 on M-real, two containers per GPU class, vLLM 0.33.0; full table in `runs/probe_2026-11-14_165058/probe_table.txt`): batch-invariant mode with 16 requests in flight gave identical outputs across containers and identical outputs to the same engine serving one request at a time, on L4, L40S and H100, for both models (60/60 and 30/30 in every case). Seconds per request in that layout: M-det 0.26 / 0.16 / 0.09 and M-real 1.24 / 0.54 / 0.32 on L4 / L40S / H100. Default mode one at a time was also exact across containers within a class. Default mode with 16 in flight was not exact against one-at-a-time service (M-det 13/60 on L4, 16/60 on L40S, 59/60 on H100; M-real 7/30, 5/30, 8/30). Outputs differed between GPU classes in default mode (M-det 18/60 identical between L4 and either other class; M-real 6/30 and 7/30). One L40S container ran a different driver version from the other and still matched it exactly. Layout (b) did not start on any class. `--no-enable-prefix-caching` does not exist in 0.33.0, so prefix caching was at its default throughout. About half of M-det outputs and two thirds of M-real outputs reached the 256-token cap.
*Decisions.*
(1) Engine layout for both models: (c), batch-invariant mode, 16 requests in flight. GPU class for both models: H100, the fastest eligible class under A4/A6. Layout (b) is dropped without further investigation. Prefix caching stays at the engine default and the resolved engine config is recorded per container.
(2) New arm in P5, **F-hardware**: all pins honoured except the GPU class; captured on H100, replayed on L4, on the 1,000-request subsample, both models, layout (c). The GPU class joins §2's elements (handle: GPU class and driver version in the metadata tier; fixed under the pin; floats in F-hardware). Reason: the probe shows replay is not exact across classes in default mode, so the class is a lineage element and its effect under the chosen layout has to be measured, not assumed. Reported per stratum on PR, OR-exact and OR-sem; no threshold.
(3) R-conc is defined as: capture in default mode with 16 in flight, replay in default mode one request at a time, same GPU class, different container. It runs on both models, because the probe shows its outcome differs by model and by class.
(4) Arm sizes stay as in A5. P0 for M-real returns to 500 requests, since time no longer constrains it. The 1,000-request one-at-a-time reference (layout (a)) is kept for M-det.
(5) The probe used 60 and 30 prompts, fewer than the 100 that A5 names; smoke 2 runs the 100-request consistency check under the chosen layout, and P0 in the main run remains the gate.
Estimated main run on these timings: about 1.5 GPU-hours of generation plus container start-up, about 20 to 30 minutes of wall time and about $10 to $12. No rule P0-P6 changes.

**A8, 2026-11-14, after the harness core was built and run on the mock engine only (no model output exists yet).** Building the core forced readings the plan had left open. Recorded here so they are fixed before data. None changes a threshold.
(1) *Pin.* Retrieval relevance judgments: `BeIR/nq-qrels` @ `519acd4e48bb3e5da22b2b888ce36c614f4f2bc9`. Plain prompts are oasst1 root prompter turns, English, train split, at most 512 tokens, de-duplicated.
(2) *Gateway.* The gateway is an in-process component written for this harness (span emission, guardrail, engine client), not article #1's proxy. §1's "article #1's plumbing" is withdrawn; the paper cites article #1 for the gateway premise only.
(3) *Tool use* is a text protocol in the shim (the model replies with one `CALL tool(args)` line), not the engine's tool-calling feature. Tool requests in which the model emits no parseable call are kept and reported; every tool-stratum figure is also split by whether a tool was called at capture and by tool kind (calculator, versioned lookup, live lookup, clock).
(4) *PR* is defined on the message list of each model call (SHA-256 of the canonical message list), not on the engine's chat-template rendering, which belongs to the model revision. When PR holds and the output still differs, the failure is attributed to the floated element: model, GPU class, or engine batching.
(5) *OR-exact* is scored on the model's output before the guardrail; the delivered output and whether the guardrail decision matched are reported beside it.
(6) *P0* compares the first model call of each request, so that the clock and live-lookup tools do not lower the engine's consistency figure.
(7) *P3.* A per-user erasure also redacts the user identifier in that user's metadata records through ledger tombstones, with record hashes retained so commitments still verify. In addition to the CPU check over all survivors, the surviving requests of the 1,000-request subsample are replayed with real generation after each erasure, so P3's output figure is measured and not implied by its prompt figure.
(8) *T1 and T2* hold the user's turn once (inside the input messages); it is not counted twice in any byte figure.
(9) *Sharing.* After A7, R-conc's replay (default mode, one request at a time) shares the one-at-a-time reference arm's replay, not the pins-honoured replay named in A4(1).
(10) *Labels.* T0's decision-path completeness and F-template's PR of zero hold by construction and are reported as design properties. The regenerable share of a prompt is counted in whitespace-separated words. The tool-live stratum's T0u figure depends on the stated mutation share (30 % of live rows; the clock always changes) and is reported per tool kind with that stated.
(11) *Smoke subset.* A smoke run uses a seeded stratified 40-request subset per arm (proportional, at least 4 per stratum) and a 100-request stratified consistency sample.
(12) *Elements.* The lookup key and the capture task id are recorded as metadata attributes; the intermediate model output (the tool call) is an assembly element placed before the tool result in the attribution order.

**A9, 2026-11-15, harness on the mock engine only; no model output exists.** Three readings fixed by the core fix pass.
(1) *Erasure and embedded content.* Erasing a user under T2 also redacts that user's content embedded in the metadata records, through tombstones. Destroying a tenant's key does not reach content embedded in T2 records; P3 reports, per tier, the content bytes left readable after each erasure, and that figure for T2 is a result the paper states.
(2) *Erasure across arms.* A user erasure also deletes content blobs that only the erased user's requests reference in any arm, unless a surviving request holds the same text. Every tombstone is also written to the external witness, and verification checks against it.
(3) *Which processor produces the records.* The pipeline's tier records come from the reference processor (Python). The Go Collector processor is run over the same raw spans in the CPU stage and must produce byte-identical records for every request; it supplies the OTLP-protobuf record size and the processing time per record that §1 and P2 call for. If the Go binary is absent or disagrees, the run continues on the reference records, the disagreement is reported, and the paper says which implementation produced the records. This replaces §1's wording that the Go processor is in the capture path.

**A10, 2026-11-15, harness on the mock engine only; no model output exists.** Readings fixed while building the analysis and the Go processor. Each closes an under-specification the builders reported; none was chosen after seeing model data.
(1) *P2.* "4 KB" is 4,096 bytes. The rule is judged on both sizes of the T0 record, the canonical-JSON stored row and the OTLP-protobuf form (which includes trace and span ids, scope and service name); the sentence is written only if both means are at most 4,096 bytes.
(2) *P5b.* Each model's R-conc is judged against 0.9 times that model's own c. A one-at-a-time reference arm is added for M-real (1,000-request subsample, layout (a)); its replay shares R-conc's replay for that model. The scope sentence reads "one-at-a-time or batch-invariant capture".
(3) *P1, minimal content.* The ladder is no longer only cumulative. Single-element tiers are added: T0u plus retrieved passages, and T0u plus tool results, beside T0u plus rendered template variables. For a stratum that fails on T0u, its minimal content is the tested tier with the smallest mean stored bytes (record plus encrypted content) whose OR-exact reaches 0.9 x c_det. The headline is the union of those element sets over strata, with the stored bytes of the tier holding exactly that union, against T2. Reason: the cumulative ladder would have charged every request for variables and passages that only some strata need, overstating the minimal content.
(4) *T1.* T1's output reproduction is reported both as measured and as c from P0; a difference above 2 points is flagged.
(5) *P0 intervals.* c is reported per container pair with its own interval; the pooled figure keeps its definition and carries no pooled interval, since pairs of one request are correlated. P0 measures the first model call; the report says that two-call requests are bounded by it per call.
(6) *Hardware.* H100 work requests the class strictly, so the platform cannot substitute another GPU; every engine job also checks the GPU it received.
(7) *Processor.* Before any data, the reference and Go processors are corrected for cases the harness does not emit but a released processor must handle: multi-part user messages, non-text parts, passages lacking content, content on other operation types, and system instructions and tool definitions, all of which are content. Three OTLP envelope attributes (record version, record tier, content manifest) are part of the profile.
(8) *Run structure.* The CPU passes of §7 run on the platform inside the same detached run, not locally. Measured estimates replace A7's: the driver's plan gives about $8.60 and 53 minutes for the dress rehearsal and about $25.50 and 82 minutes for the main run before the one-at-a-time arms are split across containers; about half of that is assumed start-up time, which the dress rehearsal measures.

**A11, 2026-11-15, after smoke 2 (dress rehearsal `smoke_2026-11-15_134501`, 40 requests per arm, pilot data only) and an independent review that returned NO-GO; before any main-run data.** The pilot showed two things that would have voided the main run. Both are fixed here, and every amended rule states its branches before main data exists.
*What the pilot showed.* (a) M-det called a tool in 3 of 12 tool-stratum requests (calculator 3 of 3; versioned lookup, live lookup and clock 0 of 9), so tool-live "passed" on T0u because no tool ran; M-real called tools in 12 of 12 and showed the expected failure on T0u and recovery once tool results were held. The tool template had one example and the parser rejected a call without a JSON object. (b) The one-at-a-time default-mode reference for M-real reproduced 25 of 40 outputs across containers (plain 3 of 12), against 30 of 30 in the engine probe; R-conc on M-real scored about the same as its own reference. The cause is not known; the engine's resolved configuration was not stored.
*Changes.*
(1) *Tool protocol.* The tool template gives one example per tool, including a call with no arguments, and tells the model to use a tool for prices, stock levels, the time and arithmetic. The parser accepts a JSON object, empty parentheses, or a single JSON string.
(2) *P1 on tool strata* is judged on the requests that called a tool at capture; requests that called none are reported on their own line. A tool stratum with fewer than 30 such requests is not evaluable: the paper makes no claim about it either way, and the headline union excludes it and says so. M-real's tool strata are reported beside M-det's with the same split.
(3) *Default-mode arms are isolated.* The one-at-a-time references and R-conc run in containers used for nothing else, with the engine's environment set explicitly, and each has its own one-at-a-time replay in capture order. Default-mode replays are no longer shared between arms; A8(9) and the share in A10(2) are withdrawn.
(4) *Engine evidence.* Every engine start stores its command line, its VLLM_* environment, the engine version, GPU and driver, and its full log. A run in which a default-mode engine had batch-invariant mode set, or the reverse, fails validation.
(5) *P5b* is evaluated on T1 rows, where the prompt is held and only the engine differs. The scope rule is unchanged. Its attribution has two branches: if the one-at-a-time reference of the same model reaches 0.9 times that model's c, the R-conc shortfall is attributed to batching; if the reference itself falls short, the paper states that default mode did not reproduce across containers even one request at a time, gives the figure, states that exact replay was obtained only in batch-invariant mode, and does not attribute the shortfall to batching.
(6) *One diagnostic arm*, no rule: the M-real one-at-a-time reference repeated with prefix caching disabled, on the 1,000-request subsample.
(7) *P0:* each group has its own A, B and C containers. *Smoke subset:* at least 10 requests per stratum.
A third dress rehearsal (smoke 3) and a second independent review precede the main run.

**A12, 2026-11-16, after smoke 3 (practice run `smoke_2026-11-15_203946`, 50 requests per arm, pilot data only) and a second independent review that returned NO-GO; before any main-run data.** No main-run data existed when this amendment was written. The practice run and the review of it showed that one rule would have put an unsupported sentence into the paper and that one harness constant made a figure look better than it is. Both are fixed here, and every amended rule states its branches before main data exists. Operational changes made at the same time are listed in D3 so that the record is complete; they alter no measured quantity.

*What the practice run showed.* (a) In default mode, on an H100, with one request in flight at all times, two containers gave the same first-call output for 50 of 50 requests when capture and replay used the same request order, the same shard boundaries and prefix caching on (the one-at-a-time reference of A10 (2)), on both models. With a different request order they agreed on 42 of 50, on both models. With the same order and prefix caching off (the A11 (6) arm, M-real) they agreed on 37 of 50. R-conc reproduced 34 of 50 on M-det and 41 of 50 on M-real. So the reference's 50 of 50 does not show that default mode reproduces one request at a time; it holds only when request order and cache state are also the same. A11 (5) would have attributed the whole R-conc shortfall to batching. The cause of the differences is not known. The engine records exclude a wrong engine mode, a second engine in the container, a different GPU, driver or engine version, and overlapping requests. Batch-invariant mode is not affected: every batch-invariant comparison in the practice run was exact. (b) The replay clock was the capture clock plus exactly 30 days, so the clock tool returned the same time of day at replay as at capture. The three practice-run requests that asked only for the minutes past the hour reproduced on T0u although their prompts did not rebuild.

*Changes.*

(D1) *P5b, conditional attribution.* This replaces the attribution branches of A11 (5). The trigger of the scope rule is unchanged: for each model, R-conc's OR-exact on T1 below 0.9 times that model's c.

Three controls are defined for each model, all on T1 and all judged against 0.9 times that model's c:
(i) *Reference.* OR-exact of the one-at-a-time reference arm of that model (seqref for M-det, seqref_real for M-real), capture against its own replay. This is the A10 (2) reference. Its capture and replay share request order, shard boundaries and prefix caching on, and the paper says so wherever it gives the figure.
(ii) *Order control.* Take the S1000 requests that are in both the reference arm's capture and the R-conc arm's T1 replay of the same model. Keep those whose first model call has the same prompt digest in both. The order control is the share of the kept requests whose first-call model output is equal in both, after the normalisation used for OR-exact (trailing whitespace stripped, line endings normalised). Requests whose first-call prompt digests differ are excluded and their number is reported. Both sides are default mode, one request in flight, on the same GPU class, in different containers; they differ in request order and shard boundaries. No new data is collected: the control is computed from the reference capture's outputs and the R-conc replay's T1 rows.
(iii) *Cache-state control, M-real only.* OR-exact on T1 of the reference repeated with prefix caching disabled (the A11 (6) arm, seqref_real_nopc), capture against its own replay. M-det has no such arm and has two controls. The A11 (6) arm is therefore no longer without a rule.

Branches, per model, when the scope rule is triggered for that model:
- *Attributed to batching.* Every control defined for the model reaches 0.9 times its c. The paper states that exact replay of production traffic needs the batching condition recorded or controlled.
- *Not attributed.* At least one control is below 0.9 times c. The paper reports all control figures, states that default-mode serving was not exactly reproducible across request order and cache state even one request at a time, states that exact replay was obtained only in batch-invariant mode, and attributes nothing to batching for that model.
- *Not evaluable.* No control is below the threshold but at least one has no rows. Nothing is attributed to batching.

Scope sentence. The abstract's exact-match figure is scoped to "one-at-a-time or batch-invariant capture" only if every model for which the rule is triggered is attributed to batching. In every other triggered case it is scoped to "batch-invariant capture", and the words "one-at-a-time or" do not appear. If the rule is not triggered for any model, no scope is imposed on this ground; if a control is nevertheless below its threshold, the paper says that default-mode serving was not exactly reproducible across request order and cache state and attributes nothing to batching.

Reporting. The reference, the order control and, for M-real, the cache-state control are reported with their intervals beside the P5b verdict in every case, triggered or not.

Label. The per-request label for an OR-exact failure with PR = 1 whose capture and replay ran under different engine layouts is renamed from `engine_batching` to `engine_condition`. It names a difference in engine condition, not a cause. No figure changes.

Not added: a prefix-caching-off arm for M-det. The second review offered it as optional. The run structure is unchanged.

(D2) *Replay clock.* The replay clock is the capture clock plus 30 days, 7 hours, 13 minutes and 29 seconds (2,618,009 seconds). It was plus exactly 30 days. Reason: with a whole number of days the clock tool returns the same hour, minute and second at replay as at capture, so an answer that states only a time of day matches without the tool result being held, and tool-live OR-exact on T0u would be overstated by the share of such requests (of the 200 clock requests, 68 ask for the minutes past the hour and 57 for the exact current time). With the new offset the date, the hour, the minute and the second all differ for every request. This refines A8 (10). Only the clock tool reads this clock. The calculator, the versioned lookup (recorded table version) and the live lookup (table changed between capture and replay) are unaffected. The request's rendered date variable comes from the capture timestamp held in the record and is unaffected.

(D3) *Operational changes that do not alter any measured quantity.* Prompts, tiers, scoring rules, decoding, arms, request counts and the comparison between capture and replay are unchanged by every item below.
(a) *Function timeouts.* One hour for every capture, replay and CPU function, 90 minutes for the batch-invariant replay function that also runs the P3 chains, four hours unchanged for the preparation and scoring function. The longest job the plan estimates is 12 minutes outside scoring. A job that exceeds its timeout fails and is retried under section 5 as before.
(b) *Stall watchdog.* A capture, replay or P3 job whose output files do not change for 15 minutes ends its container, and the platform runs the job again in a new container. It resumes from its committed requests, as any interrupted job does.
(c) *Offline model hub.* Only the preparation job may download. Every other job, and every engine, loads models and data from the cache the preparation job filled, and fails at once if something is missing instead of downloading it. Model and embedder revisions are pinned as before.
(d) *Scheduler and driver.* At most five CPU jobs run at once (was 20). A driver restarted by the platform resumes its own run. Every job submission is committed at once. A job the driver gives up on, and any job left by a dead driver, is cancelled and its container stopped. An error while asking for a job's result is tolerated twice before the job is counted as failed. The engine health wait is 10 minutes (was 20). The Go parity check of one tier is limited to 15 minutes and a timeout is reported as a failed parity check.
(e) *Checkpoint files.* Commit markers are written to the volume after the data they refer to, and on resume a commit whose rows are missing or cut is dropped and that request is run again with the same seed. This affects only which requests are redone after an interruption (A3: a resume, not a re-run).

A fourth practice run (smoke 4) of the amended harness, on a new run id, precedes the main run, since engines have not yet been started with the hub offline.
