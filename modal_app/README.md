# Modal driver for the request lineage experiment

The plan is `../prereg/PREREGISTRATION.md` (its amendments override the body). Design and invariants: `../docs/DESIGN.md`. The keyword contract between this driver and the core modules is at the end of this file.

| File | Modal? | What it is |
|---|---|---|
| `plan.py` | no | Every job of a run (stages, shards, arm, model, layout, GPU class, request count, dependencies, priority of A3) and the cost estimate. `python3 plan.py [--smoke]` prints it. |
| `orchestrate.py` | no | `orchestrate(plan, executor, state)`: dependency and priority order, done-markers, one retry, placement refusals, at most 10 GPU jobs in flight, halts, one live driver per run, the journal. |
| `stages.py` | no | What a container runs for one job: prepare, capture, P0 group, CPU stages, replay, P3, P6, score. Engine start and reuse, volume views, commits, sidecars. Also the read side used by fetch and status. |
| `modal_exec.py` | no | The executor the driver uses on Modal (spawn, poll, deadline, orphan cancel). |
| `local_exec.py` | no | The same driver in one process on the mock engine (`python3 local_exec.py --smoke --vol /tmp/somewhere`). |
| `app.py` | yes | Image, volumes, one function per GPU class and role, the remote `driver`, the read functions, the local entrypoints. |
| `probe.py` | yes | The engine probe of amendment A6 (timings and exactness of candidate engine layouts on three GPU classes). It was run on 2026-11-14 to choose the GPU class and layout; nothing it produces is a result of the paper. |

All commands below run from `modal_app/`. Every launch command makes exactly one remote call, a `.spawn()` of the driver, which then runs on Modal and needs nothing from your machine.

## Commands

### Plan and estimate (no Modal contact)

```
python3 plan.py            # main run
python3 plan.py --smoke    # smoke run
```

Prints one line per job (job id, priority, Modal function, GPU, engine, requests, estimated seconds, number of dependencies), then the estimate: GPU-seconds per class (generation and container plus engine start), CPU-seconds, dollars per class and in total, and a lower bound on wall time at 10 GPUs. The shard lists are synthetic until a workload exists; the driver rebuilds the plan from the run's own `shards.json` after the prepare job and stores it with its estimate in `<run>/_driver/plan.json`. `python3 -m modal run app.py::plan [--smoke]` prints the same through Modal's CLI (no remote call, but the CLI may build the image).

### Smoke run (dress rehearsal, PREREGISTRATION section 7)

```
python3 -m modal run --detach app.py::smoke
```

or, so that closing the terminal cannot interrupt the launch itself (the form used with `probe.py`):

```
nohup python3 -m modal run --detach app.py::smoke > smoke_launch.log 2>&1 &
```

Prints `LAUNCHED smoke run smoke_YYYY-MM-DD_HHMMSS (driver call fc-...)` and the status, fetch, resume and stop lines for that run id, then waits for the driver's summary (waiting is optional; with `--detach`, Ctrl-C stops the waiting only). The summary lines are `status` (complete, incomplete or halted), `done`/`total` jobs, `failed`, `blocked`, `halted`, and the request commits before and after. Every arm runs on its 40-request stratified subset, plus the 100-request consistency check (P0 groups A, B, C), on the real request set (`workload --full`).

### Main run

```
python3 -m modal run --detach app.py::main
nohup python3 -m modal run --detach app.py::main > main_launch.log 2>&1 &
```

Same output with `main_...` run ids.

### Progress

```
python3 -m modal run app.py::status                  # latest run on the volume
python3 -m modal run app.py::status --run-id R
```

Prints the run (smoke or main, sessions, whether its driver is running or ended), jobs done per stage, requests committed, retries, failed jobs, halts, the plan's estimate and the last ten journal lines. Read-only.

### Results

```
python3 -m modal run app.py::fetch --run-id R
python3 -m modal run app.py::fetch --run-id R --everything
```

Writes into `../../runs/R/` relative to `modal_app/`, that is a `runs/` directory beside the repository clone (as `probe.py` does): `scores/` (per-request CSVs, P0 and byte tables, `summary.txt`, `summary.json`, `score_job.json`), `erase_user/` and `erase_tenant/` (erasure reports and P3 CSVs), `_driver/` (journal, plan, done-markers, `run.json`, `driver_done.json`), `sidecars/` (one file per job and container: task id, GPU name and driver, vLLM version, resolved engine config and flags, timings, errors), `inject/` manifests, engine and share logs, processor timings, ledger costs and witnesses. `--everything` adds raw spans, records and replay rows. Keys and content blobs are never fetched. Files stream in 4 MB chunks through one generator call. Prints the file count and size, then `summary.txt` if scoring has run, and warns when the driver has not finished.

### Resume after a halt

A run stops early when Modal stops the app (usage limit, `modal app stop`, a lost driver container) or when the driver halts itself (three jobs failing with the same error, or three permanent failures in a row; `status` shows the reason). Fix the cause, then re-issue the launch with the run id:

```
python3 -m modal run --detach app.py::main --run-id main_YYYY-MM-DD_HHMMSS
python3 -m modal run --detach app.py::smoke --run-id smoke_YYYY-MM-DD_HHMMSS
```

The driver skips every job with a done-marker; jobs that were part-way resume from their committed rows with the same seeds (A3: a resume, not a re-run). The journal records `session_interrupted` (when the previous session never wrote `run_end`), `resume` with the requests committed before, the cancellation of any call the previous session left running (`orphans_reaped`), and `run_end` with the requests committed after. A relaunch is refused, writing nothing, if another driver for the run heartbeated in the last 180 seconds (wait, or stop that app first), if the run id does not exist, or if a smoke run is resumed with `main` or the reverse.

### Stop a run

```
python3 -m modal app stop lineage-experiment
```

Stops the driver and every container. Everything committed stays on the volume (commits happen after every shard and at least every 60 seconds), so the run can be resumed as above. `python3 -m modal app list` shows whether the app is still running.

## How it runs

- One image (Debian slim, Python 3.11, vllm==0.33.0, sentence-transformers, datasets, huggingface_hub, cryptography, numpy) with the harness added at `/root/harness` (without `runs/`, `tests/`, caches). Volumes `lineage-results` (mounted at `/results`, one directory per run id) and the existing `hf-cache`.
- GPU strings come from `plan.FUNCTIONS[...]["modal_gpu"]`: `"H100!"` for H100 work (A10 D6), `"L4"` for L4.
- The one-at-a-time arms (`r_seed`, `seqref`, `seqref_real`) read subset `s1000q`, S1000 in 4 shards, so in the main run each runs as 4 parallel jobs.
- Functions: `aux_l4` (prepare, scoring), `cap_h100` (batch-invariant captures), `cap_h100_a`, `cap_h100_b` and `cap_h100_c` (P0 groups A, B and C, single-use, so every group has its own three containers; A11 D7), `cap_h100_dflt` and `rep_h100_dflt` (every default-mode arm, capture and replay, single-use, used for nothing else; A11 D3), `rep_h100` (replays on H100 and the P3 chains), `rep_l4` (F-hardware replays), `cpu` (stage 1.5 and the CPU passes), `driver`, `read_status`, `read_files`. The `max_containers` of the functions that can be busy in one stage sum to 10 and the driver never has more than 10 GPU jobs in flight. Capture and replay are different functions, so a replay can never land in a capture container; the stage also refuses, before any work, a job whose container id matches a capture of the same requests, and the driver requeues it.
- A container starts the engine its job needs (models, batch-invariant flag, flags) once and keeps it for later jobs with the same engine; a single-use container serves one job and one engine (A11 D3). Every engine's environment is built explicitly, and every engine start leaves `sidecars/engine.<task>.<k>.json` and `.log` (command line, VLLM_* variables, version, GPU, whole log) and `sidecars/engine_help.<task>.txt` (A11 D4). The score job fails if any engine ran in the wrong mode (`scores/engine_modes.json`). Flags other than `--model` and `--port` are passed only if `--help` lists them (probe.py). P4's engines start only on first use; by design every P4 output is shared from `main` or `f_model`.
- Stage errors come back as `{"status": "error"}` results and are retried once by the driver (PREREGISTRATION section 5). Modal's own retries (2) fire only when a container is lost (preemption).
- Scoring waits until every other job has finished or failed, then writes every table it can; one failed shard loses only its own rows.
- Nothing depends on Modal's logs (kept one day): engine config, versions, GPU facts, timings and errors are in the sidecars and the journal on the volume.

## Checklist for a smoke run (Modal behaviour this code assumes and that no local test covers)

1. `modal.Image.add_local_dir(..., ignore=[...])` accepts dockerignore-style patterns and excludes `runs/`, `tests/` and `__pycache__`; the harness appears at `/root/harness` and `import stages` works in every function.
2. `max_containers`, `scaledown_window`, `retries=modal.Retries(...)`, `timeout=86400` (driver) are accepted by the installed Modal client.
3. A `.spawn()` from inside the driver works and the spawned calls outlive nothing they should not: the driver is the last (and only) function triggered locally, so `--detach` keeps it alive.
4. `FunctionCall.get(timeout=0)` on a running call raises an exception whose class is named exactly `TimeoutError`; a call that hit its own timeout raises `FunctionTimeoutError` (treated as failure). If the class names differ, every job is either failed after three polls, about 15 seconds (visible within minutes in `status`) or failed by the driver deadline (function timeout plus 15 minutes).
5. `modal.FunctionCall.from_id(id).cancel()` works for orphan cleanup on resume.
6. `Function.remote_gen()` streams a generator's items (fetch). Fallback if not: `python3 -m modal volume get lineage-results R/scores ../../runs/R/`.
7. `Volume.commit()` from worker containers and `Volume.reload()` at the start of each job behave as in probe.py; concurrent commits of different files from different containers do not lose files; reload is never called with files open on the volume.
8. `MODAL_TASK_ID` differs between containers of the same function and is stable within one container across calls.
9. Containers of one function keep module globals between calls, so the engine is reused (check `start_seconds` in the sidecars: one engine start per container and engine).
10. GPU string `"H100!"` (amendment A10, D6) gives an H100 and never an automatic substitute: every engine job still checks `nvidia-smi` and fails loudly otherwise. Confirm the installed Modal client accepts the `!` suffix.
14. The Go binary `processor/go/bin/lineage-file-linux-amd64` is in the image (it is under the harness directory); `sidecars/process.*` and `records/<arm>/_<shard>.go_parity.json` show `status: ok`. If they show `binary_absent` or `binary_unusable`, P2's sentence cannot be written (A10 D1).
11. Idle containers of a stage-1 function release their GPUs within `scaledown_window` (60 s), so stage-2 functions are not starved under the 10-GPU limit; if Modal queues rather than fails, wall time grows but nothing breaks.
12. Two vLLM engines on one H100 at 0.42 memory each (only if a P4 call is not shared; the sidecar of `replay.p4.*` shows `started`).
15. Single-use containers: the installed Modal client accepts `single_use_containers=True` (or, on an older client, `max_inputs=1`; app.py picks from the signature). Check in the sidecars that every `capture/replay` job of a default-mode arm and every P0 job has its own task id.
16. Engine records: `sidecars/engine.*.json` shows `env_source: proc`, `batch_invariant_actual` equal to the layout's flag, and for `seqref_real_nopc` `ran_as_specified: true` with `prefix_caching_from_log: false`; `engine_help.*.txt` shows whether the help mentions `enable-prefix-caching`.
13. The bill: compare the dollars in `status` (plan estimate) with Modal's usage page; replace every ASSUMPTION in `plan.py` (container boot, engine start, Qwen3 speed, calls per request, window factor, shares, prepare and scoring time, CPU price) with the smoke run's sidecar timings before re-quoting the main run.

## Keyword contract with the core modules

The driver calls the core only through `stages.call_core`, which passes keyword arguments by name and fails, before any work, when a required keyword is missing from a core signature. The local tests (`tests/test_driver_*.py`) exercise every call below on the mock engine, so a renamed keyword shows up there and not on a GPU.

| Core function | Positional | Keywords the driver passes (required unless marked) |
|---|---|---|
| `workload.build.build` | run_dir, scale, seed | none (runs on a local view; outputs are copied to the volume) |
| `workload.build.load_plan` | paths, subset, model_alias | `smoke_k` |
| `shim.capture.capture_shard` | run_dir, arm, shard, engine_spec, task | `smoke_k`, `engine` |
| `shim.capture.capture_p0` | run_dir, arm, shard, group, engine_spec, task | `smoke_k`, `engine` |
| `processor.reference.process_shard` | run_dir, arm, shard | `work_dir` |
| `processor.go_parity.check_shard` | run_dir, arm, shard | `work_dir` |
| `ledger.ledger.ingest` | run_dir, arm, tier | `work_dir` |
| `inject.stores.apply` | run_dir, seed | `work_dir` |
| `inject.split.build` | run_dir, capture, subset | `smoke_k`, `work_dir` |
| `inject.erasure.erase` | run_dir, out_dir, condition | none (the copy is already on local disk) |
| `inject.records.run` | run_dir, arm, tier, n, seed | `work_dir` |
| `replay.replay.replay_shard` | run_dir, arm, shard, engine_spec, task | `smoke_k`, `engine`; `generate` for the P3 share-only pass |
| `analysis.random_pairs.run` | run_dir, arm, embedder | none |
| `analysis.score.score_arm` | run_dir, arm, embedder | `truth_run_dir` for the P3 copies |
| `analysis.score.score_p0`, `bytes_table` | run_dir, arm | none |
| `processor.crypto.tenant_key` | keys_dir, tenant | `create` |
| `run_local.summarise`, `run_local.print_summary` | run_dir, smoke_k | none (the run summary in `scores/summary.txt`) |

The driver also reads `run_local.DRIFT` and `run_local.REPLAY_DRIFT` (mock settings, local runs only), `common.arms` (CAPTURE_ARMS, REPLAY_ARMS, REPLAY_ORDER, SHARE_FROM, BYTE_TABLE_ARMS, RANDOM_PAIR_ARMS), `common.constants` and `common.paths.RunPaths`. The score stage calls `analysis.analyse_lineage.main` and `analysis.reproduce.main` (the latter with `--quiet`).
