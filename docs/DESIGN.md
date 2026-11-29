# Design of the harness

This file states what the harness does and the invariants its validator enforces. The source of truth for what is measured is the pre-registration, `prereg/PREREGISTRATION.md`, with amendments A1 to A12. Where this file and the plan disagree, the plan wins. Module commands and file formats are in `docs/HARNESS.md`.

## 1. Data flow

```
stage 1 (GPU)    shim -> gateway -> engine        raw/<arm>/<shard>.spans.jsonl    full-content GenAI spans, OTLP JSON
                                                   raw/<arm>/<shard>.outputs.jsonl  ground-truth outputs, digests, task id
stage 1.5 (CPU)  reference processor (Python)      records/<arm>/<tier>/<shard>.jsonl, one record per request and tier
                                                   content/<tenant>/<content id>.bin, encrypted, for the tiers that hold content
                 Go processor over the same spans  byte parity with the reference, OTLP size, processing time
                 ledger ingest                     ledger/<arm>/<tier>/<tenant>.sqlite  append-only, hash chain, Merkle root per 1,000
between stages   inject.stores, inject.split       changed artifact stores, the control-split partitions
stage 2 (GPU)    replay reads records only         replay/<arm>/<tier>/<shard>.jsonl  rebuilt prompt digests, outputs, task id
CPU passes       tamper edits, erasure, scoring, the pre-registered analysis, its re-derivation
```

The GPU containers never run the Collector. The tier records come from the Python reference processor (amendment A9 (3)). The Go Collector processor is run over the same raw spans in the CPU stage; it must produce byte-identical records, and it supplies the OTLP-protobuf record size and the processing time per record. Capture latency with a processor in the request path is not measured.

## 2. Modules

| Module | Language | What it does |
|---|---|---|
| `shim/` | Python | Deployer side. Renders versioned templates (the date variable comes from the request timestamp), retrieval (bge-small, exact index, top 3), the tool loop (calculator, versioned lookup, live lookup, clock), and passes lineage identifiers to the gateway. |
| `gateway/` | Python | Provider side, in-process with the shim. Calls the engine, applies the output guardrail (pinned ruleset), emits one GenAI-convention span per model call. |
| `processor/` | Python and Go | `reference.py` projects raw spans to a record of each tier and writes the content a tier holds, encrypted per tenant. `go/` is the Collector processor `lineageprocessor` and the file command `lineage-file`. `PROFILE.md` lists every attribute with its tier and personal-data class. `go_parity.py` compares the two. |
| `ledger/` | Python | One SQLite file per tenant: append-only, hash chain, Merkle commitments, tombstones, an external witness file, verify. |
| `replay/` | Python | Rebuilds every model-call prompt from a record of a given tier plus the pinned artifact stores. Never reads `raw/`. Logs every shared replay. |
| `inject/` | Python | Seeded changes: live-table mutation, a new catalogue version, template v2, corpus drift, the model alias, 1,000 record edits for P6, erasure of a user or a tenant, the control-split partitions. |
| `workload/` | Python | Builds the request set, the subsets, the shard plans and the pinned artifact stores. |
| `analysis/` | Python | The scorer, the pre-registered analysis (`analyse_lineage.py`), its independent re-derivation (`reproduce.py`), and the post hoc analyses (`posthoc/`). |
| `modal_app/` | Python | The driver that ran the experiment on Modal: plan, scheduling, engine start and records, checkpoint and resume, fetch. |
| `mock/` | Python | A deterministic mock engine for end-to-end runs without a GPU. |
| `validate_all.py` | Python | Pre-flight validation. Must print `ALL N CHECKS PASSED` before any GPU is used. |
| `run_local.py` | Python | Every arm and every stage on the mock engine. |

## 3. Invariants the validator enforces

1. Replay reads only `records/`, `content/` (where the tier allows it) and the pinned artifact stores. A test replays with `raw/` deleted.
2. For every request and arm, the capture task id differs from the replay task id.
3. Engine layouts are fixed in `common/constants.py`: (a) default mode, one request in flight; (c) batch-invariant mode, 16 in flight; (c1) batch-invariant mode, one in flight; (d) default mode, 16 in flight. Only the R-conc captures run concurrently with batch-invariant mode off. Temperature 0.7 appears only in R-seed. Arm sizes follow amendment A5.
4. Every pin of the plan (model, embedder and dataset revisions, the engine version) is in `common/constants.py` with the same value, and the reverse.
5. Tier definitions: T0 has no content reference; T0u has only the user's turn; the single-element and cumulative tiers add what their names say; T1 has all content by reference; T2 embeds all. T1 and T2 rebuild identical prompts.
6. Every arm maps to a rule or a reported quantity of the plan, and every rule has an arm.
7. Thresholds are read from one constants file that quotes the plan, and the analysis code holds no literal threshold.
8. Launches are detached by construction: every launch entrypoint makes exactly one remote call, a `.spawn()` of a driver function that does all sequencing on Modal. No step after launch depends on the local process. The validator checks this statically.
9. Checkpoint and resume: killing a shard part-way and re-running gives result files byte-identical to an uninterrupted run on the mock engine.
10. A P0 within-container group whose three runs do not share one task id is re-queued.
11. No result depends on platform logs: engine configuration, timings and errors are written to the run directory.
12. Shared replays are logged with both arms' ids and the shared prompt digest.
13. No em dash, home path, e-mail address or platform account id in any source or documentation file of the harness.

## 4. The mock engine and the pattern it must show

`mock/engine.py` serves an OpenAI-compatible `/v1/chat/completions`. Its output is a deterministic function of the model name, the full message list, the temperature, the seed (only when the temperature is above zero) and `max_tokens`. Modes are chosen by environment variable: `exact`, or `drift:<p>`, in which a fraction p of prompts (chosen by a hash of the prompt and a salt) returns a different output. Drift stands in for default-mode concurrency and for another GPU class. The mock follows the tool protocol (a `CALL` line for a tool prompt, then a final answer that contains the tool result) and plants email-like, account-number-like and deny-list strings for guardrail prompts so that the ruleset fires.

`python3 run_local.py --tiny` runs every arm on the mock engine, with capture and replay under different container ids. The tests and `validate_all.py --section mock` assert this pattern: plain, retrieval, tool-derivable and guardrail requests reconstruct on T0u; tool-live fails on T0u with the tool result as the first failing element and passes on the tier that holds tool results; T0 has prompt reconstruction 0 everywhere; T1 and T2 rebuild identical prompts; `f_template` and `f_all` fail everywhere; `f_corpus` fails only where a retrieved passage was edited or deleted; erasing a user or a tenant leaves the survivors' figures unchanged and the chain verifying; 1,000 in-place record edits are all detected. Nothing a mock run prints is a result of the paper.

## 5. Notes on the Go processor

The Go code matches `processor/reference.py` and `processor/crypto.py` byte for byte on the harness data and on the edge corpus (`tests/golden/edge.*`). A user of the Go processor should know the following.

- **The hash-chained store is not in the processor.** The Go processor emits spans and leaves storage to an exporter. In this harness the hash chain is `ledger/` (Python), downstream of the records. The processing time measured for the Go processor does not include the ledger.
- **The processor does not add the `lineage.*` attributes.** In this harness the gateway emits them. The processor adds only the record envelope (`lineage.record.version`, `lineage.record.tier`, `lineage.content`) and moves the request-scoped attributes to the resource.
- **What the OTLP size includes.** `otlp_proto_bytes` is the size of the `ExportTraceServiceRequest` the processor emits for one request. It includes trace and span ids, kind, end time, the instrumentation scope, the original resource (`service.name`) and the envelope attributes, none of which the canonical JSON record carries.
- **Timing is not comparable with the reference's.** `processing_ns` covers projection, blob encryption and writes, and record serialisation, on Go's monotonic clock. It leaves out reading and decoding the input line and computing the OTLP size. The reference's `t_start` and `t_end` are wall-clock seconds around the projection, which includes blob writes but not serialisation.
- **Grouping in the Collector.** The reference treats one input line as one request. The Collector processor groups the spans of each batch by trace id and needs one request per trace with all its spans in one batch. `lineage-file` keeps the one-request-per-line rule.
- **Tenant ids are file names.** A tenant id that contains a path separator or a NUL byte, or equals `.` or `..`, makes its request malformed in Go. The reference joins the tenant into a path without that check.
- **Blob writes.** Go writes a blob under a unique temporary name and renames it, and creates blob and key files with mode 0600 and directories with 0700. The final file is byte-identical to the reference's.
- **Inputs neither implementation was meant for.** Go rejects `NaN` and `Infinity` tokens inside JSON-valued attributes, where Python's parser accepts them. Go splits input lines on `\n` only. A missing span start time is an error in the reference and `"0"` in Go. An OTLP integer beyond 64 bits is rejected by Go. None of these occur in the harness data.
- **Equality across types.** When the reference decides whether a request-scoped attribute is the same on every span, it uses Python equality, under which `true`, `1` and `1.0` are equal. Go reproduces that.
- **Tiers `t0` and `t2`.** `t0` requires the tenant and request ids although it references nothing; `t2` does not read them. Go matches both.
- **The Go module path.** The module is `github.com/srikar-kompella/request-lineage/processor/go`. The binary `processor/go/bin/lineage-file-linux-amd64` is the one the main run used; the repository README gives its SHA-256 and says how to rebuild it.
