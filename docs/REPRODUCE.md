# Reproducing the results

All commands run from the repository root. Python 3.10 or later with `numpy`, `cryptography` and `pytest` is enough for sections 1 to 5. Nothing in sections 1 to 5 needs a GPU or the network.

The figures quoted as "expected" below were obtained on this tree with Python 3.13 and Go 1.24.7 on Linux x86-64. The shipped Go binary is for Linux x86-64: on another platform `pytest` skips the 24 parity tests, and the checks of the mock run that need the binary can fail.

## 1. Unit tests

```
python3 -m pytest -q
```

Expected: `336 passed`. About nine minutes on a two-core machine. The tests run every stage on the mock engine, compare the Go binary with the reference processor byte for byte, and exercise the driver without Modal.

Go tests of the Collector processor (needs Go 1.24 and the module dependencies):

```
cd processor/go
go vet ./...
go test -count=1 ./...
```

Expected: three packages `ok`. `gofmt -l .` prints nothing.

## 2. Pre-flight validation on the mock engine

```
python3 validate_all.py --section static     # seconds
python3 validate_all.py --section all        # static checks, then the tiny pipeline end to end
```

Expected last line: `ALL 156 CHECKS PASSED` (104 static, 52 on the mock run). The static section checks that every pin and threshold in `common/constants.py` equals the plan in `prereg/PREREGISTRATION.md`. The mock section runs every arm on a 200-request workload in a temporary directory, then the pre-registered analysis and its re-derivation. Nothing it prints is a result of the paper.

To see the tables of a mock run:

```
python3 run_local.py --tiny
```

## 3. Re-deriving every table from the score files

```
python3 analysis/reproduce.py --run-dir results/main_2026-11-16_143003 --quiet
```

`reproduce.py` does not import the analysis code. It recomputes every cell of every table in `results/main_2026-11-16_143003/scores/analysis/` and every rule verdict from the per-request score CSVs and the summary files, and prints one line per check.

Expected on the files in this repository: `11 of 37227 CHECKS FAILED`. The 11 are the P3 (erasure) tables and the P3 verdict, which it reports as missing. They need six small files of the two erased copies:

```
erase_user/erasure.json      erase_user/scores/p3.csv      erase_user/scores/p3_user.csv
erase_tenant/erasure.json    erase_tenant/scores/p3.csv    erase_tenant/scores/p3_tenant.csv
```

These are in the data archive (part `p3_reports`). After unpacking that part into the run directory, or with the two directories named explicitly, every check passes:

```
python3 analysis/reproduce.py --run-dir results/main_2026-11-16_143003 --quiet \
    --erase-user-dir <archive>/erase_user --erase-tenant-dir <archive>/erase_tenant
```

Expected: `ALL 37535 CHECKS PASSED`, which is what the run itself recorded in `results/main_2026-11-16_143003/scores/reproduce.txt`.

What `reproduce.py` reads: `scores/*.csv`, `scores/analysis/`, `scores/stores_bytes.json`, `ledger/main/<tier>/ingest_cost.json`, `inject/p6_summary.json`, the share logs `replay/<arm>/_<shard>.shares.jsonl`, and the six files above. It never reads `raw/`, `records/` or replay rows. It therefore checks the path from score files to tables. The path from raw outputs to score files is checked by the audit (`audit/RESULTS_AUDIT.md`, section 5) and by `analysis/posthoc/a00_verify.py`, `b00_verify.py` and `c00_verify.py`, which need the data archive.

To print the report again from the score files:

```
python3 analysis/analyse_lineage.py --run-dir results/main_2026-11-16_143003 --out /tmp/lineage_tables
```

Without the six P3 files it lists them as missing inputs and exits with code 2; the other tables are written.

## 4. Other checks on the shipped run files

```
python3 tools/check_run.py results/main_2026-11-16_143003     # expected: OVERALL: ACCEPT (FAIL 0)
python3 tools/engine_flags.py                                 # per-arm engine settings from the 76 engine records
python3 -m common.engine_env --run-dir results/main_2026-11-16_143003
```

`tools/check_run.py` reports five warnings on the shipped files because three of its checks read `raw/` or a launch log. On the full run directory it reports `PASS 7, WARN 3, FAIL 0`.

## 5. Post hoc analyses

```
python3 analysis/posthoc/run_all.py --out /tmp/posthoc_out                         # the shipped files
python3 analysis/posthoc/run_all.py --run-dir <full run directory> --out /tmp/posthoc_out
```

On the shipped files one script runs (`a60_driver_ok.py`) and the other 25 are reported as needing the full run, because they read `raw/`, `replay/` and `records/`. On the full run directory all 26 run. Compare the output directory with `analysis/posthoc/out/`:

```
diff -r /tmp/posthoc_out analysis/posthoc/out
```

Expected: no difference, except that `a11_engine_features.txt` may list groups of equal size in another order. `b01_compress.py` needs `pip install zstandard` (0.25.0 was used) to print the zstd rows.

A full run directory is the shipped `results/main_2026-11-16_143003` with the parts of the data archive unpacked into it. See `docs/DATA.md`.

## 6. Rebuilding the Go binary

```
make -C processor/go static
sha256sum processor/go/bin/lineage-file-linux-amd64
```

With Go 1.24.7 this gives `89926f46ac4913eb401363756dcec91b2e2ae20c6c344bc338e9d95643f38146`. It overwrites the shipped binary, which is the one the main run used (`93d9cded9b9bb23864a49fea4da6d42e2a2404cff4a107879a2386ba5ee7a739`). The two differ only in the embedded Go module path. To reproduce the shipped binary byte for byte, set the module path back in a scratch copy and build:

```
cp -r processor/go /tmp/lineage-go && cd /tmp/lineage-go
grep -rl 'github.com/srikar-kompella/request-lineage/processor/go' . --exclude-dir=bin \
  | xargs sed -i 's#github.com/srikar-kompella/request-lineage/processor/go#example.com/lineage#g'
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -buildvcs=false \
  -ldflags='-s -w -buildid=' -o /tmp/lineage-file ./cmd/lineage-file
sha256sum /tmp/lineage-file
```

Either binary passes `python3 -m pytest -q tests/test_go_parity.py` (24 tests).

## 7. Rebuilding records and content from the raw spans

The record lines are not stored in the data archive, and tenant keys and encrypted content blobs are not published at all. Records and blobs are a function of the raw spans. With `raw/` from the data archive unpacked into a copy of `results/main_2026-11-16_143003`:

```
python3 tools/rebuild_records.py --run-dir <full run directory>
```

Expected: `record files identical to the original run: 313 of 313; different or absent: 0`, then the number of content blobs written (16,101). It takes a few minutes. The tool works in a scratch directory, copies the record files, `content/` and `keys/` into the run directory, and never touches the timing and size files of the original run. The record lines are byte-identical to the original run's because content ids are digests of the plaintext and do not depend on the key. The blob files differ in their bytes, because the nonce is derived from the key; their sizes are equal (plaintext plus 28 bytes).

## 8. What needs a GPU run, and what it costs

Nothing above generates a model output. Capture and replay do, and they are the only steps that need GPUs. To repeat them you need:

- a Modal account that may run 10 GPUs at once (H100 and L4), and the Modal client;
- two Modal volumes, `lineage-results` and `hf-cache` (see `modal_app/app.py`);
- access to the pinned models and datasets on the Hugging Face Hub.

```
cd modal_app
python3 plan.py                                   # every job and the cost estimate, no Modal contact
python3 -m modal run --detach app.py::smoke       # a practice run on 40 requests per arm
python3 -m modal run --detach app.py::main        # the main run
python3 -m modal run app.py::status
python3 -m modal run app.py::fetch --run-id <run id> --everything
```

`fetch` writes to `runs/<run id>/` beside the repository clone and never fetches tenant keys or content blobs. `modal_app/README.md` describes every command, resume after a halt, and the platform behaviour the driver assumes.

Cost and time of the main run, from `results/main_2026-11-16_143003/_driver/`:

| Quantity | Value | File |
|---|---|---|
| Jobs | 138, of which 97 on a GPU | `plan.json` |
| Estimated GPU time | 26,355 s on H100 and 5,980 s on L4 | `plan.json` |
| Estimated cost | $30.42 ($28.92 H100, $1.33 L4) at $3.95 and $0.80 per GPU-hour | `plan.json`; `PRICES` in `modal_app/plan.py` |
| Lower bound on wall time at 10 GPUs | 93.6 minutes | `plan.json` |
| Driver time from start to end, scoring included | 11,915 s (3.3 hours) | `run.json` |

The amount actually billed is not recorded in the run. Prices and GPU availability change; `python3 plan.py` recomputes the estimate from the prices in `modal_app/plan.py`.

A repeat run will not give the same bytes in every arm. Batch-invariant serving reproduced every output across containers on one GPU class in this run. Default-mode serving did not do so reliably, and a different engine version, driver or GPU class is outside what the run tested (`prereg/CORRECTIONS.md`, `audit/RESULTS_AUDIT.md`).
