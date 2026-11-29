# Harness reference (request lineage for LLM serving)

The plan this harness implements is `prereg/PREREGISTRATION.md` (frozen; its amendments A1 to A12 override the body). Design and invariants: `docs/DESIGN.md`. Attribute profile: `processor/PROFILE.md`. All paths are relative to the repository root, and all commands run from there.

```
python3 -m pytest -q            # all tests; no GPU, no network
python3 run_local.py --tiny     # every arm and stage on the mock engine, prints the tables
python3 run_local.py --tiny --smoke-k 40   # every arm on its stratified 40-request smoke subset, plus the consistency arms
```

Python 3.10 or later. Third-party packages used locally: `numpy`, `cryptography`, `pytest`. The GPU path additionally needs `vllm`, `sentence-transformers`, `datasets`, `transformers`; nothing local imports them at module level.

## Run directory

Every stage takes `--run-dir R` (one directory per run, inputs and outputs under it) and, where it works per shard, `--shard NNN`. Layout (see `common/paths.py`):

```
R/workload/requests.jsonl, shards.json, manifest.json
R/stores/models.json, templates/, corpus/, tools/, guardrail/     pinned artifact stores
R/keys/<tenant>.key                                               per-tenant AES-256 keys
R/raw/<arm>/<shard>.spans.jsonl, .outputs.jsonl, .done            capture ground truth
R/records/<arm>/<tier>/<shard>.jsonl, records/<arm>/_<shard>.done tier records
R/content/<tenant>/<content_id>.bin                               encrypted content tier
R/ledger/<arm>/<tier>/<tenant>.sqlite, .witness.jsonl             hash-chained metadata store
R/inject/                                                         manifests of injected changes
R/replay/<arm>/<tier>/<shard>.jsonl, replay/<arm>/_<shard>.done   replay rows
R/scores/<arm>.csv, p0_<arm>.csv, bytes_<arm>.csv                 per-request CSVs
```

Smoke subsets (`--smoke-k K`, keyword `smoke_k`; amendments A8 (11) and A11 D8): `workload.build.smoke_ids` picks, per subset, a seeded stratified K-request sample proportional to the strata with at least 10 per stratum (`SMOKE_MIN_PER_STRATUM` in `common/constants.py`; or the whole stratum). Subsets `all` and `s1000` draw from the S1000 pool, so every arm that replays the main capture finds its records. The consistency sample (`consistency@det`, `consistency@real`, 100 requests, stratified) is fixed and is captured by the smoke-only arms `consistency_det` and `consistency_real` (P0-style groups A, B, C). `load_plan(paths, subset, model, smoke_k=K)` returns the filtered shard plan; a shard can become empty.

Local disk (`--work-dir W`, keyword `work_dir`): every CPU stage (processor, ledger ingest and verify, inject.stores, inject.split, inject.records, inject.erasure, analysis.score) can run on a local directory: it copies what it reads or changes from the run directory, runs there (SQLite only ever opens inside W), and copies its outputs back with plain file copies. No stage uses hard links or file locks on the run directory. Tenant keys are created once by `workload.build`, so parallel staged processors never mint different keys.

Resume: every per-shard stage commits each request by appending its id to a `.done` file after its data lines. Re-running the same command truncates data files to the committed prefix, skips committed ids and produces byte-identical files (given the same container id and `LINEAGE_FIXED_TIME=1`; on Modal the resumed rows carry the new container id and real `t_start`/`t_end`).

## Environment

| Variable | Use |
|---|---|
| `LINEAGE_TASK_ID` | container id written on every output row; falls back to `MODAL_TASK_ID`; required |
| `LINEAGE_GPU_CLASS`, `LINEAGE_GPU_DRIVER` | hardware facts recorded on capture spans and replay rows |
| `LINEAGE_FIXED_TIME=1` | pins `t_start`/`t_end` to 0 for byte comparisons in tests |
| `MOCK_MODE` | `exact` or `drift:<p>` (mock engine only) |
| `MOCK_DRIFT_SALT` | which prompts drift; set to a GPU class or layout name |
| `MOCK_TOOL_SKIP` | fraction of tool prompts the mock answers without a CALL (default 0.05) |
| `MOCK_STRING_ARG` | share of one-argument CALLs the mock writes as a single JSON string (default 0.3; amendment A11 D1) |

## Pipeline order

1. `workload.build` (once)
2. stage 1, GPU: `shim.capture` for `main`, `main_real`, `r_conc`, `r_conc_real`, `r_seed`, `seqref`, `seqref_real`, `seqref_real_nopc` (A11 D6), and P0 (`p0_det`, `p0_real`, groups A, B, C)
3. stage 1.5, CPU: `processor.reference` for every capture shard, then `processor.go_parity` on the same shard (the Go binary over the same raw spans: byte parity, OTLP size, processing time; never changes a record); `ledger.ledger ingest`
4. between stages: `inject.stores` (live table, catalogue version, template v2, corpus drift, model alias), `inject.split` (P4)
5. stage 2, GPU: `replay.replay` in `common.arms.REPLAY_ORDER`; an arm with `SHARE_FROM` entries must start after those arms finish. Amendment A11 (D3): default-mode arms (layouts a and d) never share and replay one request at a time in capture order
6. CPU passes: `inject.records` (P6), `inject.erasure` on a copy per condition, then on that copy `replay.replay --arm p3 --generate share_only` (CPU check over every survivor), `analysis.score`
7. P3 generation path (GPU): on each erased copy, `replay.replay --arm p3_user` (or `p3_tenant`) over the S1000 survivors at T0u, then `analysis.score scores --arm p3_user --truth-run-dir R` (paired against the pre-erasure `main` T0u replay)

`run_local.py` runs exactly this, each stage as a child process with its own `LINEAGE_TASK_ID`.

## Modules

### workload/
`python3 -m workload.build --tiny --run-dir R [--seed N]` builds the tenant keys and 200 requests in the section 3 proportions (80 plain, 60 retrieval, 20 tool-derivable, 20 tool-live, 20 guardrail), a 500-passage synthetic corpus with hash embeddings, the S1000 subsample (scaled to 50), the P0 samples (25 each) and the shard plans. `--full` builds 4,000 requests from the pinned Hugging Face revisions, including BeIR/nq-qrels at `519acd4e48bb3e5da22b2b888ce36c614f4f2bc9` (`workload/full.py`; it needs `datasets`, `transformers`, `sentence-transformers` and the Hugging Face Hub, and was run on Modal only). `requests.jsonl` fields: `request_id, stratum, sub, tenant, user_id, seed, template_id, template_version, timestamp_ms, user_turn, tool_spec?, shard, in_s1000`. `shards.json` maps `<subset>@<model>` (`all@det`, `s1000@det`, `s1000@real`, `s1000q@det`, `s1000q@real`, `p0_det@det`, `p0_real@real`, `consistency@det`, `consistency@real`) to shard ids and request ids. `s1000q` is the S1000 set in 4 shards, read by the one-at-a-time arms `r_seed`, `seqref` and `seqref_real` so that their shards run in parallel. Shard sizes: 500 (det) and 250 (real) at full scale.

### mock/
`python3 -m mock.engine --port 8000` serves `/v1/chat/completions`, `/v1/models`, `/health`. `mock.engine.MockEngine` is also used in-process (engine spec `mock`). Output is a deterministic function of model, messages, temperature, seed (temperature > 0 only) and max_tokens; follows the CALL protocol; plants email-like, account-number-like and deny-list strings for guardrail prompts.

### shim/
Deployer side. `stores.py` (templates by id and version, alias `prod`; corpus by version, alias `current`; catalogue table by version; live stock table; rulesets; model table and aliases), `assemble.py` (prompt assembly shared by capture and replay, element and message digests, the CALL regex), `retrieval.py` (hash and bge-small embedders, exact top-k with id tie-break), `tools.py` (calculator, catalog_lookup, stock_lookup, clock).
`python3 -m shim.capture --run-dir R --arm main --shard 000 [--engine mock|http://host:port] [--concurrency N] [--smoke-k K]`
`python3 -m shim.capture --run-dir R --arm p0_det --shard 000 --group A|B|C` (group A runs A1, A2, A3 in one container and is re-queued whole if resumed in another).
Concurrency defaults to the arm layout's requests in flight (16 for layouts `c` and `d`). Also writes `raw/<arm>/<shard>.engine.<task>.json`.

### gateway/
Provider side, in-process with the shim: `gateway.py` (engine call, guardrail on every output, one GenAI span per model call), `guardrail.py` (block beats rewrite beats allow), `otlp.py` (OTLP JSON encoding; `any`-typed attributes as JSON strings; deterministic trace and span ids), `engine_client.py` (`mock` or an OpenAI-compatible URL; the HTTP client sends served model name `m` and forwards `chat_template_kwargs`).

### processor/
`python3 -m processor.reference --run-dir R --arm main --shard 000 [--tiers t0,t0u,t0u+v,t0u+p,t0u+t,t0u+vp,t0u+vpt,t1,t2] [--work-dir W]`
`python3 -m processor.go_parity --run-dir R --arm main --shard 000 [--binary PATH] [--work-dir W]` runs `processor/go/bin/lineage-file-linux-amd64` (copied to a temporary directory and marked executable) over the same raw spans for every tier and writes `records/<arm>/_<shard>.go_parity.json` (status, records compared, mismatches, first mismatch, blobs compared) and `_<shard>.go_sizes.jsonl` (per record `otlp_proto_bytes`, `processing_ns`, `match`). An absent, unusable or disagreeing binary is reported (`binary_absent`, `binary_unusable`, `binary_failed`, `mismatch`) and the run continues on the reference records.
Reads raw spans; writes one canonical-JSON record per request and tier, and the content each tier references, AES-256-GCM per tenant (`crypto.py`). Content is addressed by plaintext digest within a tenant, so identical content is stored once. The user's turn is held once: in t1 the input messages carry a reference part in its place; in t2 it is literal only in the first call's input messages, and a retrieval query whose text equals the user's turn is dropped (decided by comparing values; no extra attribute). Per-record processing time goes to `records/<arm>/_<shard>.timing.jsonl`. `PROFILE.md` lists every attribute with tier and personal-data class. Golden input and expected records for the Go port: `tests/golden/`.

### ledger/
`python3 -m ledger.ledger ingest|verify --run-dir R --arm main --tier t0u [--work-dir W]`
One SQLite file per tenant: triggers reject UPDATE and DELETE; hash chain over payload digests; Merkle root every 1,000 records into a table and an external witness file, plus the head hash at each close; tombstones, each also appended to the witness file with its redacted digest, so `verify()` flags a payload deleted under a forged tombstone or a redacted payload rewritten together with its tombstone; redaction (`Ledger.redact(ids, transform)`): the redacted payload is stored with its digest in an append-only tombstone, the original payload is deleted, the chain keeps the original digest, `secure_delete` and `VACUUM` clear freed pages. `ingest_cost.json` holds append count and `t_start`/`t_end`.

### replay/
`python3 -m replay.replay --run-dir R --arm ARM --shard 000 [--engine ...] [--share-from a,b] [--generate engine|share_only] [--tiers ...] [--concurrency N] [--smoke-k K]`
Arms `p3_user` and `p3_tenant` run only on an erased copy whose `erasure.json` names the matching condition, and replay only the surviving requests.
Arms and tiers: `common/arms.py`. Never reads `raw/`. Refuses any request whose capture task id equals its own. Requests run in fixed windows of `concurrency` shard positions; a request may reuse an output generated in an earlier window, in its own earlier tier, or in a `--share-from` arm, which keeps files identical across runs, thread timings and resumes. Shares are recorded on the row (`shared_from`, `generated_by_task`, `share_key`) and in `replay/<arm>/_<shard>.shares.jsonl`. Pr-only tiers (`t0u@e05`, `t0u@e20` in `f_corpus`) never call the engine. Also writes `replay/<arm>/_<shard>.engine.<task>.json`.

### inject/
All take `--work-dir W`.
- `python3 -m inject.stores --run-dir R` (idempotent; manifest `inject/stores_manifest.json`, pre-change live table `inject/live_before.json`)
- `python3 -m inject.split --run-dir R [--smoke-k K]` builds `records/p4/{prov,dep,joint}_{gkeep,gdigest}/all.jsonl` and `records/p4/handoff/all.jsonl`
- `python3 -m inject.erasure --run-dir R --out-dir R2 --condition user|tenant` (works on a copy; writes `R2/erasure.json`). User: `lineage.user.id` and the content references are redacted from the user's records (record files and ledgers; t2 records also lose their embedded content), the user id is removed from the copy's workload, and the user's blobs are deleted unless a surviving request of any arm references the same plaintext; this includes blobs that only the user's requests in other arms reference (the copy carries the whole content store), reported under `other_arms`. Tenant: key destroyed, records tombstoned, metadata kept. Per tier: records touched, record bytes removed, content bytes removed, content bytes kept because shared, and `record_content_bytes_readable_after` (content still in clear in the erased requests' records: non-zero only for t2 under tenant erasure, which key destruction does not reach). `n_requests_in_arm` counts the erased requests the arm actually captured. With `--work-dir W` the copy is built in `W/erased_copy`.
- `python3 -m inject.records --run-dir R [--n 1000]` (P6; writes `inject/p6_mutations.jsonl`, `inject/p6_summary.json`)

### analysis/
`schema.py` holds the CSV column names. `python3 -m analysis.score scores|p0|bytes --run-dir R --arm ARM [--embedder fake|bge] [--truth-run-dir R0] [--work-dir W]` writes `scores/<arm>.csv`, `scores/<arm>.meta.json` (embedder, and the labels "by construction" for decision-path completeness and "word-count based" for the regenerable share), `scores/p0_<arm>.csv`, `scores/bytes_<arm>.csv` (each distinct blob of a record counted once; `otlp_proto_bytes` from the Go parity stage, blank where the Go record differs or the binary did not run), `scores/go_parity_<arm>.json` and `scores/stores_bytes.json`. `python3 -m analysis.random_pairs --run-dir R --arm main|main_real` writes the OR-sem chance baseline (run_local.py and the Modal score stage run it). Per-request columns include `tool_kind`, `capped`, `guardrail_decision`, `model_floated`, GPU class and engine layout of capture and replay, `shared_replay_from`, `or_failure_attribution` (model, hardware, engine_condition, unattributed) and, for the P3 generation arms, `paired_pr_equal` and `paired_or_equal`. Ground truth comes from `raw/` of the truth run. `textsim.py`: bit-parallel character Levenshtein and embedding cosine.

### run_local.py
`python3 run_local.py --tiny [--run-dir R] [--inproc] [--smoke-k K]`. Writes `R`, `R_erase_user`, `R_erase_tenant`. `R` defaults to `<system temp dir>/lineage_tiny`, so a run never lands in the repository.

### Engine environment and the engine-mode check (amendment A11)
`common/engine_env.py`: explicit engine environment (D3) and the engine-mode check (D4):
`python3 -m common.engine_env --run-dir R` exits 1 if any capture or replay engine ran with the wrong
batch-invariant setting for its layout. The tool protocol accepts `CALL tool({...})`, `CALL tool()` and
`CALL tool("text")` (D1).
