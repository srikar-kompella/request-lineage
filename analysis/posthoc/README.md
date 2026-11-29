# Post hoc analyses (not pre-registered)

Everything in this directory was computed after the main run's data had been seen. None of it is a pre-registered outcome. The pre-registered analysis is `analysis/analyse_lineage.py`, and its re-derivation is `analysis/reproduce.py`.

| Series | Write-up | Scripts | What it covers |
|---|---|---|---|
| A | `EXTRA_ANALYSES_A.md` | `a00` to `a60`, helpers `a_common.py` and `lib.py` | default-mode divergence by container pair, the hardware arm, throughput, record age at replay, container clusters, the driver's job counter |
| B | `EXTRA_ANALYSES_B.md` | `b00` to `b09`, helper `b_common.py` | compression, by-reference against embedded storage, the completed record, the guardrail stratum, tools, drift per stratum, reporting commitments, free text, populations behind headline figures |
| C | `EXTRA_ANALYSES_C.md` | `c00` to `c50`, helper `c_common.py` | which recorded and unrecorded conditions matched between capture and replay, single-field comparisons, processor cost |

The scripts use only the Python standard library (`b01_compress.py` also uses the `zstandard` module when it is installed, and prints gzip figures only when it is not). They import nothing from the harness. They never write into the run directory.

## Running

```
python3 analysis/posthoc/<script>.py --run-dir <run directory>
python3 analysis/posthoc/run_all.py --run-dir <run directory> [--out DIR]
```

Without `--run-dir` a script reads the `RUN` environment variable, and without that the parts of the main run shipped in this repository (`results/main_2026-11-16_143003`). Output goes to the directory named by the `POSTHOC_OUT` environment variable, and by default to `out/` beside the scripts, which overwrites the shipped outputs. Use `--out` or `POSTHOC_OUT` to compare a fresh run with them.

Most scripts need the full run directory (`raw/`, `replay/`, `records/`), which is in the data archive and not in this repository. `docs/REPRODUCE.md` lists which scripts run on the files shipped here.

## Outputs

`out/` holds the output of every script on the full run directory of the main run. `a11_engine_features.txt` lists groups of equal size in an order that can differ between runs of the script; its content does not.

## Reading the write-ups

The write-ups are working analysis records. Where they speak of "the paper", of a draft or of section numbers, they mean the draft current on the date at the top of the file. Statements about the data do not depend on that.
