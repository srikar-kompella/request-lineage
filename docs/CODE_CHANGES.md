# Differences from the code that produced the main run

The main run was launched from one snapshot of this harness. This repository holds that code with the changes listed here and no others. No statement that computes, compares or writes a result was changed.

How this was checked when the release was assembled:

- **Python.** Every file was compared with its original as a syntax tree with docstrings removed. Of the 79 Python files of the harness, 33 are byte-identical and 37 differ only in comments or docstrings. Seven differ in the text of a message, a help string or a temporary-directory prefix and in nothing else (section 3). Two have changed statements: `validate_all.py` and `tests/test_validate_static.py` (sections 1 and 2).
- **Go.** With the comment edits applied and the module path still at its placeholder, `make static` (Go 1.24.7) gives the binary of the main run byte for byte, SHA-256 `93d9cded9b9bb23864a49fea4da6d42e2a2404cff4a107879a2386ba5ee7a739`.
- **Line numbers.** Comment edits were made in place. Every non-test source file has the same number of lines as before, so line numbers quoted in the post hoc write-ups still point at the same statements.
- **Tests.** `python3 -m pytest -q` gives 336 passed and `python3 validate_all.py --section all` gives `ALL 156 CHECKS PASSED`, the same counts as the original code. `go vet`, `go test` and `gofmt -l` are clean.

## 1. Paths

| File | Change |
|---|---|
| `validate_all.py` | The plan is read from `prereg/PREREGISTRATION.md` in this repository. It was read from a directory beside the harness. |
| `validate_all.py` | The source and documentation scans (syntax, dashes, privacy patterns) skip `prereg/`, `results/`, `audit/` and directories named `out`. These hold the frozen plan, run data and outputs of analyses of run data, which are published unchanged (the plan apart from the two redactions in `prereg/REDACTIONS.md`) and did not exist inside the harness directory before. |
| `validate_all.py` | The list of name tokens that must not appear in source files is empty. The harness was developed without names in its files; this repository carries its author's name in `LICENSE`, `CITATION.cff` and the Go module path. The home-path, e-mail and account-id patterns are still checked. |
| `tests/test_validate_static.py` | The last test asserts that the static section passes with no failure. It used to tolerate failures listed in a notes file that is not part of this release; the section had no failure then either. |
| `tests/test_driver_fix5.py`, `tests/test_fixes.py` | Renamed to `tests/test_driver_operations.py` and `tests/test_regressions.py`. |

## 2. Go module name

The module path `example.com/lineage` (a placeholder) is now `github.com/srikar-kompella/request-lineage/processor/go`, and `example.com/lineage/internal/tools` follows. The change touches `go.mod`, `internal/tools/go.mod`, `internal/tools/tools.go`, `builder-config.yaml`, the import comments and the imports of 14 other Go files, and the generated constant `ScopeName` in `lineageprocessor/internal/metadata/generated_status.go`. `go.sum` is unchanged.

Effect at run time: the Collector component reports its instrumentation scope under the new name. The projection, the content store and the OTLP encoding are unaffected, and the Go unit tests and the parity tests pass with a binary built from this tree. The shipped binary `processor/go/bin/lineage-file-linux-amd64` is the one the main run used and still carries the placeholder path (see the README).

`pkg/lineagerecord/project.go`: one line was re-aligned by `gofmt` (whitespace only).

## 3. Wording

Comments, docstrings and module documents referred to build steps and working documents by labels that mean nothing outside the project. They were reworded to say what the code does. References to the pre-registration and its amendments (A1 to A12 and their numbered decisions) were kept.

Seven Python files changed in a string that is printed or shown, and in nothing else:

| File | String |
|---|---|
| `validate_all.py` | the names of five checks, the banner line, one hint text |
| `analysis/analyse_lineage.py` | the hint printed when the random-pair baseline is missing |
| `modal_app/stages.py` | the hint in the error raised when a core function lacks a keyword |
| `processor/reference.py`, `processor/go_parity.py` | the help text of `--work-dir` |
| `replay/replay.py`, `shim/capture.py` | the help text of `--smoke-k` |
| `tests/test_driver_operations.py` | the prefix of a temporary directory |

The first line of the analysis report (`ARTICLE 3 LINEAGE ANALYSIS ...`) was left as it is, so that a report printed from the score files is identical to the stored `scores/analyse_lineage.txt`.

## 4. Documents

The harness's working notes are not part of this release. What a user of the code needs from them is in `docs/DESIGN.md` (data flow, invariants, the mock engine, notes on the Go processor), `docs/HARNESS.md` (module reference, from the harness's own README) and `modal_app/README.md` (the keyword contract between the driver and the core modules).

## 5. Per-file summary

Lines removed and added against the original, for every file that changed. Files not listed are byte-identical (91 files, among them every golden test file, `go.sum`, the registry copy and the static binary).

| File | Removed | Added | Kind |
|---|---|---|---|
| `DESIGN.md -> docs/DESIGN.md` | 46 | 57 | document moved and revised |
| `README.md -> docs/HARNESS.md` | 11 | 11 | document moved and revised |
| `analysis/README.md` | 4 | 4 | document wording |
| `analysis/analyse_lineage.py` | 3 | 3 | comments; one hint string |
| `analysis/fixture.py` | 1 | 1 | comments or docstrings |
| `analysis/schema.py` | 3 | 3 | comments or docstrings |
| `analysis/score.py` | 2 | 2 | comments or docstrings |
| `common/arms.py` | 5 | 5 | comments or docstrings |
| `common/ckpt.py` | 3 | 3 | comments or docstrings |
| `common/constants.py` | 8 | 8 | comments or docstrings |
| `common/workdir.py` | 1 | 1 | comments or docstrings |
| `inject/erasure.py` | 6 | 6 | comments or docstrings |
| `inject/records.py` | 1 | 1 | comments or docstrings |
| `inject/split.py` | 2 | 2 | comments or docstrings |
| `inject/stores.py` | 1 | 1 | comments or docstrings |
| `ledger/ledger.py` | 3 | 3 | comments or docstrings |
| `mock/engine.py` | 1 | 1 | comments or docstrings |
| `modal_app/README.md` | 9 | 35 | document wording |
| `modal_app/app.py` | 11 | 11 | comments or docstrings |
| `modal_app/modal_exec.py` | 5 | 5 | comments or docstrings |
| `modal_app/orchestrate.py` | 3 | 3 | comments or docstrings |
| `modal_app/plan.py` | 7 | 7 | comments or docstrings |
| `modal_app/probe.py` | 1 | 1 | comments or docstrings |
| `modal_app/stages.py` | 13 | 13 | comments, docstrings; one hint string |
| `processor/PROFILE.md` | 6 | 6 | document wording |
| `processor/crypto.py` | 2 | 2 | comments or docstrings |
| `processor/go/builder-config.yaml` | 3 | 3 | module path |
| `processor/go/cmd/lineage-file/main.go` | 1 | 1 | module path |
| `processor/go/cmd/lineage-file/main_test.go` | 2 | 2 | module path; comment |
| `processor/go/go.mod` | 1 | 1 | module path |
| `processor/go/internal/tools/go.mod` | 1 | 1 | module path |
| `processor/go/internal/tools/tools.go` | 1 | 1 | module path |
| `processor/go/lineageprocessor/config.go` | 2 | 2 | module path |
| `processor/go/lineageprocessor/config_test.go` | 1 | 1 | module path |
| `processor/go/lineageprocessor/doc.go` | 1 | 1 | module path |
| `processor/go/lineageprocessor/factory.go` | 2 | 2 | module path |
| `processor/go/lineageprocessor/factory_test.go` | 1 | 1 | module path |
| `processor/go/lineageprocessor/internal/metadata/generated_status.go` | 1 | 1 | module path |
| `processor/go/lineageprocessor/processor.go` | 2 | 2 | module path |
| `processor/go/lineageprocessor/processor_test.go` | 2 | 2 | module path |
| `processor/go/pkg/lineagerecord/otlp.go` | 1 | 1 | module path |
| `processor/go/pkg/lineagerecord/project.go` | 7 | 7 | module path; comments; gofmt |
| `processor/go/pkg/lineagerecord/project_test.go` | 1 | 1 | comment |
| `processor/go/pkg/lineagerecord/span.go` | 1 | 1 | module path |
| `processor/go/pkg/lineagerecord/store.go` | 1 | 1 | module path |
| `processor/go/pkg/lineagerecord/value.go` | 1 | 1 | module path |
| `processor/go_parity.py` | 5 | 5 | comments, docstrings; one help string |
| `processor/reference.py` | 11 | 11 | comments, docstrings; one help string |
| `replay/replay.py` | 6 | 6 | comments; one help string |
| `replay/view.py` | 1 | 1 | comments or docstrings |
| `run_local.py` | 8 | 8 | comments or docstrings |
| `shim/assemble.py` | 1 | 1 | comments or docstrings |
| `shim/capture.py` | 5 | 5 | comments, docstrings; one help string |
| `shim/retrieval.py` | 4 | 4 | comments or docstrings |
| `shim/stores.py` | 1 | 1 | comments or docstrings |
| `tests/test_a12.py` | 4 | 4 | comments or docstrings |
| `tests/test_analysis_rules.py` | 1 | 1 | comments or docstrings |
| `tests/test_driver_app.py` | 2 | 2 | comments or docstrings |
| `tests/test_driver_fix5.py -> tests/test_driver_operations.py` | 25 | 25 | renamed; docstring, section comments, one temporary-directory prefix |
| `tests/test_driver_modal_exec.py` | 3 | 3 | comments or docstrings |
| `tests/test_driver_plan.py` | 1 | 1 | comments or docstrings |
| `tests/test_fixes.py -> tests/test_regressions.py` | 3 | 4 | renamed; docstrings |
| `tests/test_go_parity.py` | 4 | 4 | comments or docstrings |
| `tests/test_pattern.py` | 1 | 1 | comments or docstrings |
| `tests/test_processor.py` | 6 | 6 | comments or docstrings |
| `tests/test_validate_static.py` | 8 | 4 | one test rewritten; docstring |
| `validate_all.py` | 26 | 26 | paths, scan scope, name list; check names; comments |
| `workload/build.py` | 4 | 4 | comments or docstrings |
| `workload/full.py` | 1 | 1 | comments or docstrings |
| `workload/synth.py` | 2 | 2 | comments or docstrings |
