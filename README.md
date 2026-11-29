# Request Lineage: artifact

Code, pre-registration, score tables and analysis scripts for the paper

> Srikar Kompella, "Request Lineage: How Far Version Handles Can Replace Stored Content Before Replay Fails".

The paper measures how much of an LLM request's content a lineage record can replace by identifiers and versions before replay stops reproducing the output. This repository holds everything needed to check the paper's tables from the score files, to run the harness end to end on a mock engine without a GPU, and to repeat the GPU run.

- Repository: `https://github.com/srikar-kompella/request-lineage`
- Archived release of this repository (v1.0.0): https://doi.org/10.5281/zenodo.24639340
- Data archive with the large parts of the run (raw captures, replay outputs, pinned stores, ledgers, erasure results): https://doi.org/10.5281/zenodo.24639537

## What is here

| Path | What it is |
|---|---|
| `processor/go/` | The Collector processor (Go), `lineageprocessor`, and the file command `lineage-file` |
| `processor/reference.py`, `processor/crypto.py` | The reference processor (Python) and the content store |
| `processor/PROFILE.md`, `processor/genai_registry_e6658f14.yaml` | The attribute profile and the GenAI conventions registry it is checked against |
| `gateway/`, `shim/` | The span emitter (gateway) and the application side that assembles prompts |
| `replay/` | The replay tool |
| `tests/test_processor.py`, `tests/test_go_parity.py`, `validate_all.py` | The conformance checks against the attribute profile and between the two processors |
| `ledger/`, `inject/`, `workload/`, `mock/`, `modal_app/`, `common/`, `run_local.py` | The rest of the harness: hash-chained store, injected changes, workload builder, mock engine, the driver that ran on Modal |
| `analysis/` | The scorer, the pre-registered analysis and `reproduce.py`, which re-derives every table from the score files |
| `analysis/posthoc/` | The post hoc analysis scripts, their outputs and three write-ups (supplementary tables) |
| `prereg/PREREGISTRATION.md` | The pre-registration with amendments A1 to A12; two phrases redacted, listed in `prereg/REDACTIONS.md` |
| `prereg/CORRECTIONS.md` | Corrections to the plan, to its amendments and to the pre-registered report |
| `audit/RESULTS_AUDIT.md` | The audit of the main run |
| `results/main_2026-11-16_143003/` | The small parts of the main run: score tables, analysis report, driver journal, engine records and logs, the request set with seeds, the SHA-256 list of the record files |
| `tools/` | `check_run.py`: acceptance check of a run directory. `engine_flags.py`: per-arm table of the engine settings actually run. `rebuild_records.py`: rebuilds the records from the raw spans and checks them against `records.sha256`. `rebuild_embeddings.py`: rebuilds the corpus embedding matrix |
| `docs/` | `REPRODUCE.md` (exact commands), `DATA.md` (every directory of the run), `DESIGN.md`, `HARNESS.md`, `CODE_CHANGES.md` |

Paths written as `harness/...` in the pre-registration are paths from the root of this repository.

## Quick start

Python 3.10 or later with `numpy`, `cryptography` and `pytest`. No GPU and no network are needed for any command below. Run them from the repository root.

```
python3 -m pytest -q                                   # unit tests
python3 validate_all.py --section all                  # static checks, then the whole pipeline on the mock engine
python3 analysis/reproduce.py --run-dir results/main_2026-11-16_143003 --quiet
python3 tools/check_run.py results/main_2026-11-16_143003
python3 tools/engine_flags.py
python3 analysis/posthoc/run_all.py --out /tmp/posthoc_out
```

`docs/REPRODUCE.md` says what each command should print, which checks need the data archive, and what a GPU run needs and costs.

## Pins

Every value below is quoted from a file in this repository. The same pins are in `common/constants.py`, and `validate_all.py` fails if that file and the plan disagree.

| Item | Pin | Source |
|---|---|---|
| Model for the main arms (M-det) | `Qwen/Qwen2.5-1.5B-Instruct` @ `989aa7980e4cf806f80c7fef2b1adb7bc71aa306` | plan section 1; `common/constants.py` `MODELS` |
| Second model (M-real) | `Qwen/Qwen2.5-7B-Instruct` @ `a09a35458c702b33eeacc393d103063234e8bc28` | same |
| Replacement model of the model-swap arm | `Qwen/Qwen3-1.7B` @ `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`, sent with `chat_template_kwargs: {"enable_thinking": false}` | same |
| Retrieval embedder | `BAAI/bge-small-en-v1.5` @ `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` (exact index, top 3) | plan section 3; `EMBEDDER_RETRIEVAL`, `TOP_K` |
| Scoring embedder | `BAAI/bge-base-en-v1.5` @ `a5beb1e3e68b9ab74eb54cfd186867f64f240e1a` | plan section 4; `EMBEDDER_SCORING` |
| Plain prompts | `OpenAssistant/oasst1` @ `fdf72ae0827c1cda404aff25b6603abec9e3399b` | plan section 3; `DATASETS`; `results/.../workload/manifest.json` |
| Retrieval queries and corpus | `BeIR/nq` @ `b7253e6c379163d024ddb1d6948152a91a2e3b46` (corpus slice of 100,000 passages) | same |
| Relevance judgments | `BeIR/nq-qrels` @ `519acd4e48bb3e5da22b2b888ce36c614f4f2bc9` | amendment A8 (1); `DATASETS`; `workload/manifest.json` |
| Engine | vLLM 0.33.0 | plan section 1; `VLLM_VERSION`; field `vllm_version` of all 76 engine records |
| GenAI conventions | `open-telemetry/semantic-conventions-genai`, commit `e6658f14` | amendment A1; `GENAI_REGISTRY_COMMIT`; the registry copy `processor/genai_registry_e6658f14.yaml`. The paper's reference list gives the full hash. |
| Workload seed | 20261114 | `results/.../_driver/run.json`; `workload/manifest.json` |
| Python in the containers | 3.11.12 | field `python` of the job records in `results/.../sidecars/` |
| GPU and driver | NVIDIA H100 80GB HBM3 (81,559 MiB) on 74 engine records; NVIDIA L4 (23,034 MiB) on 2; driver 610.57.04 on all | field `gpu` of the engine records |

Pre-registration: `prereg/PREREGISTRATION.md`, SHA-256 `7134d34a47f39b9018965d1ebee2a850f69d7ce4d5315ddada16c545dd4a09e2`. The text is the plan as it stood when the main run was launched, except for two redacted phrases marked in place and listed in `prereg/REDACTIONS.md` (SHA-256 before redaction `04f5e9cdc7b4923aa35f631c841cc380649f4848c7989d3fa84295148b9116a9`).

Go binary: `processor/go/bin/lineage-file-linux-amd64`, SHA-256 `93d9cded9b9bb23864a49fea4da6d42e2a2404cff4a107879a2386ba5ee7a739`, is the binary the main run used. See "The Go binary" below.

## Engine flags of every arm, as run

This table is what the engines were actually started with. It comes from the 76 engine records `results/main_2026-11-16_143003/sidecars/engine.<task>.<k>.json`, not from the plan. `python3 tools/engine_flags.py` prints it again from those files.

Every engine was started as

```
python -m vllm.entrypoints.openai.api_server --model <repo> --port <port> \
    --revision <pinned revision> --served-model-name m --seed 0 \
    --gpu-memory-utilization 0.9 --max-model-len 4096
```

with the environment variable `VLLM_USE_FLASHINFER_SAMPLER=0`. The differences between arms are in the last three columns. Every engine record has `ran_as_specified` true and an empty `flags_dropped` list, and the batch-invariant setting was read from the environment of the running engine process.

| Arms | Model | GPU | `VLLM_BATCH_INVARIANT` | Prefix caching (engine log) | Extra flag | Requests in flight |
|---|---|---|---|---|---|---|
| `main` capture and replay; `p0_det`; `f_corpus`, `f_template` replays; the P3 replays | Qwen2.5-1.5B | H100 | 1 | on | none | 16 |
| `main_real` capture and replay; `p0_real` | Qwen2.5-7B | H100 | 1 | on | none | 16 |
| `f_model`, `f_all` replays | Qwen3-1.7B | H100 | 1 | on | none | 16 |
| `f_hardware` replay | Qwen2.5-1.5B | L4 | 1 | on | none | 16 |
| `f_hardware_real` replay | Qwen2.5-7B | L4 | 1 | on | none | 16 |
| `r_seed` capture and replay | Qwen2.5-1.5B | H100 | 1 | on | none | 1 |
| `seqref` capture and replay; `r_conc` replay | Qwen2.5-1.5B | H100 | not set | on | none | 1 |
| `seqref_real` capture and replay; `r_conc_real` replay | Qwen2.5-7B | H100 | not set | on | none | 1 |
| `seqref_real_nopc` capture and replay | Qwen2.5-7B | H100 | not set | off | `--no-enable-prefix-caching` | 1 |
| `r_conc` capture | Qwen2.5-1.5B | H100 | not set | on | none | 16 |
| `r_conc_real` capture | Qwen2.5-7B | H100 | not set | on | none | 16 |

Requests in flight is a client setting, not an engine flag. It comes from `LAYOUTS` in `common/constants.py` and the arm table `common/arms.py`. The audit confirmed the counts from request timestamps (`audit/RESULTS_AUDIT.md`, section 4). The P4 jobs started no engine: every P4 figure reuses another arm's replay.

Decoding sent by the client: temperature 0.0, top_p 1.0, max_tokens 256 and a per-request seed (`common/constants.py`, `gateway/engine_client.py`); `r_seed` sends temperature 0.7. The engine also applied each model's `generation_config.json` defaults, which the client did not send: repetition_penalty 1.1 and top_k 20 (Qwen2.5-1.5B), repetition_penalty 1.05 and top_k 20 (Qwen2.5-7B), top_k 20 (Qwen3-1.7B). Each engine log states this in the line "Default vLLM sampling parameters have been overridden by the model's `generation_config.json`".

## Corrections to the pre-registration and its amendments

The plan is frozen and published with two marked redactions (`prereg/REDACTIONS.md`) and no other change. `prereg/CORRECTIONS.md` lists every statement in it that the run or the audit showed to be wrong, too narrow or superseded. In short:

1. **Prefix-caching flag (amendment A7).** The amendment says `--no-enable-prefix-caching` does not exist in vLLM 0.33.0. It does. The 8 engines of arm `seqref_real_nopc` were started with it and logged prefix caching off.
2. **Default-mode sentence (amendment A12 D1).** "Not exactly reproducible across request order and cache state" is too narrow for the larger model: with order and cache setting equal, 2 of 4 container pairs still did not reproduce, and 2 of 4 with prefix caching off.
3. **Reading of the practice run (amendment A12).** That the one-at-a-time reference holds "only when request order and cache state are also the same" was confounded with a container-level effect.
4. **"Exact replay was obtained only in batch-invariant mode" (amendments A11 (5) and A12 D1).** False as a literal statement: default mode was exact in 8 of 12 same-order container pairs. And batch-invariant mode was exact on one GPU class only; the hardware arm reproduced 454 and 495 of 1,000.
5. **"Greedy" (plan section 1).** Decoding was argmax under a repetition penalty with top_k 20, from each model's `generation_config.json`.
6. **R-seed decoding (plan section 4, P5b).** Temperature 0.7 and top-p 1.0, and also top_k 20 and repetition penalty 1.1.
7. **Guardrail stratum (plan section 3).** On the smaller model 88 of 400 requests were allowed; the guardrail acted on 312.
8. **P1 (plan section 4).** The four strata at 1.000 are close to a property of the setup, and the tool-live figure 0.338 is set by the design.

The same file lists the body text that later amendments replaced, and four corrections to the pre-registered report `scores/analyse_lineage.txt`.

## Results of the main run

Run id `main_2026-11-16_143003`. 138 of 138 jobs finished on the first attempt, and 54,383 requests were committed (`results/.../_driver/journal.jsonl`, `driver_done.json`). The driver ran for 11,915 seconds including scoring (`_driver/run.json`). The plan's cost estimate was $30.42 (`_driver/plan.json`); the amount billed is not recorded in the run.

- `results/main_2026-11-16_143003/scores/analyse_lineage.txt` is the pre-registered analysis report. Read it with `prereg/CORRECTIONS.md`, part 3.
- `results/main_2026-11-16_143003/scores/analysis/` holds one CSV per table, and `verdicts.json`.
- `results/main_2026-11-16_143003/scores/reproduce.txt` is the output of `reproduce.py` on the full run: `ALL 37535 CHECKS PASSED`.
- On the files in this repository `reproduce.py` runs 37,227 checks and 11 fail, all of them P3 (erasure). The P3 tables need the erasure reports of the two erased copies, which are in the data archive. `docs/REPRODUCE.md` gives the command that passes all 37,535.

What is in this repository and what is in the data archive is listed in `docs/DATA.md`.

## The Go binary

`processor/go/bin/lineage-file-linux-amd64` is the static binary the main run used for the byte-parity check, the OTLP record sizes and the processing times. It was built with `make -C processor/go static` (Go 1.24.7, no cgo, `-trimpath`, no build id) when the Go module still had the placeholder path `example.com/lineage`. This repository names the module `github.com/srikar-kompella/request-lineage/processor/go`. A build from this tree therefore differs from the shipped binary in the embedded module path and in nothing else:

| Build | SHA-256 |
|---|---|
| Shipped binary (main run) | `93d9cded9b9bb23864a49fea4da6d42e2a2404cff4a107879a2386ba5ee7a739` |
| `make static` on this tree with the module path set back to `example.com/lineage` (Go 1.24.7) | `93d9cded9b9bb23864a49fea4da6d42e2a2404cff4a107879a2386ba5ee7a739` |
| `make static` on this tree as it is (Go 1.24.7) | `89926f46ac4913eb401363756dcec91b2e2ae20c6c344bc338e9d95643f38146` |

`docs/REPRODUCE.md` has the commands. Both binaries pass `tests/test_go_parity.py`.

## Differences from the code that produced the run

The code is the harness that produced the main run, with these changes and no others (`docs/CODE_CHANGES.md` lists each one):

- the Go module path, as above;
- `validate_all.py` reads the plan from `prereg/` and does not scan `prereg/`, `results/`, `audit/` and analysis outputs;
- comments, docstrings, help texts and check names were reworded for readers outside the project, and two test files were renamed;
- one whitespace change by `gofmt`.

No statement that computes, compares or writes a result was changed. The Go sources build to the byte-identical binary before the module rename, and the Python changes outside `validate_all.py` and one test are limited to comments, docstrings and message strings.

## Licenses

- Code: Apache License 2.0 (`LICENSE`, `NOTICE`).
- Data under `results/` and in the data archive: CC BY-SA 4.0, with the attributions in `LICENSE-DATA.md`. Material derived from `BeIR/nq` carries that dataset's CC BY-SA 4.0 terms; material derived from `OpenAssistant/oasst1` carries its Apache-2.0 terms.

## What the artifact does not include

- Tenant encryption keys and encrypted content blobs. The harness never fetches them from the run volume (`NEVER_FETCH` in `modal_app/stages.py`). Every plaintext the blobs held is in the raw spans in the data archive.
- The record lines themselves (232 MB). They are a function of the raw spans. `tools/rebuild_records.py` rebuilds all 313 record files byte for byte, checks them against `results/main_2026-11-16_143003/records.sha256`, and writes the content they reference under new keys.
- Model weights and the two public datasets. They are pinned above and are fetched from their hosts.
- The launch log of the run and the practice runs that preceded it. Nothing in the paper's tables comes from them.

## Citing

See `CITATION.cff`.
