# analysis/: scoring inputs, the pre-registered analysis, and its re-derivation

```
python3 -m analysis.score scores|p0|bytes --run-dir R --arm ARM      # per-request CSVs (existing scorer)
python3 -m analysis.random_pairs --run-dir R --arm main              # OR-sem chance baseline (also --arm main_real)
python3 analysis/analyse_lineage.py --run-dir R [--out DIR]          # verdicts.json, report.txt, one CSV per table
python3 analysis/reproduce.py --run-dir R [--quiet]                  # independent re-derivation; ALL N CHECKS PASSED
python3 validate_all.py --section static|mock|all                    # pre-flight, before any GPU
```

Files here: `analyse_lineage.py`, `reproduce.py`, `stats.py`, `random_pairs.py`, `fixture.py` (synthetic
scorer files for the tests only) and this README. `schema.py`, `score.py` and `textsim.py` are the scorer.
The post hoc analyses (not pre-registered) are in `posthoc/` with their own README.

## What analyse_lineage.py reads

Only the scorer's outputs and summary files: `scores/<arm>.csv` for every arm in `common.arms.REPLAY_ORDER`,
`scores/p0_p0_det.csv`, `scores/p0_p0_real.csv` (and the smoke consistency arms when present),
`scores/bytes_main.csv`, `scores/bytes_p4.csv`, `scores/stores_bytes.json`, `scores/random_pairs_main.csv`,
`scores/random_pairs_main_real.csv`, `scores/go_parity_main.json` (reported), `ledger/main/<tier>/ingest_cost.json`, `inject/p6_summary.json`, the share
logs `replay/<arm>/_<shard>.shares.jsonl`, and from each erased copy `erasure.json`, `scores/p3.csv` and
`scores/p3_<cond>.csv`. Erased copies are found beside the run (`R_erase_user`, as `run_local.py` and the Modal
score stage write them) or inside it (`R/erase_user`, as on the volume and in a fetched run). It never reads
`raw/`, `records/` or replay rows. A missing input is listed at the top of the report and in `verdicts.json`,
and the exit code is 2.

## Order and voiding

P0 is applied first. If `c_det` < 0.99 (or the P0 data is missing) every M-det result is void: the report says
so before anything else, and P1, P2, P3, P4, P5 (M-det arms), P5b (M-det arms and the scope rule) and P6 print
"void under P0" instead of a claim. Their tables are still written, so that `reproduce.py` checks them, and
`verdicts.json` carries `m_det_void: true`. M-real figures stay interpreted. If `c_real` < 0.90, every M-real
table (main_real, f_hardware_real, r_conc_real) has its OR-exact and OR-delivered cells blank with a
`suppressed` note, and the report says M-real is reported on OR-sem only.

## Definitions used in every table

- **Proportions** carry `k`, `n`, `p = k/n` and the Wilson 95 percent interval (`lo`, `hi`, z = 1.959963984540054).
- **PR, OR-exact, OR-delivered, guardrail match**: rows whose value is `0` or `1`; a blank (a PR-only tier, a
  partial replay) is outside `n`.
- **OR-sem at t**: `n` is the rows with an OR-exact value; a row passes if its cosine is at least t; a row with
  no generated output (no cosine) fails. Thresholds 0.80, 0.90 (the rule) and 0.95.
- **Random-pair rate**: per model and stratum, the share of seeded random pairs of capture outputs (final model
  output, before the guardrail) whose cosine is at least t. At most 1,000 distinct pairs per stratum.
- **Groups**: every per-request table has a row for all requests, one per stratum, and for the two tool strata
  rows by `tool_called_capture` (`called=1`, `called=0`), by `tool_kind` (blank shown as `none`, i.e. no call
  at capture) and by the request's designed tool (`sub=`).
- **Gaps (P5, P5b)**: groups are formed on the arm's rows; each row is paired with the baseline row of the same
  request id; `gap = arm p - baseline p`. P5 baselines: `main` T0u (M-det), `main_real` T0u (F-hardware on
  M-real). P5b baselines: `seqref` at the same tier (M-det), `seqref_real` at the same tier (R-conc on M-real, A10 D2).
- **Bytes**: `stored_bytes` = canonical-JSON record bytes + encrypted content blob bytes. Median is the middle
  value (mean of the two middle values for even n); p99 is nearest rank, the ceil(0.99 n)-th smallest value.
  Per million requests = mean x 10^6. Hash-chain cost = (t_end - t_start) / appends from `ingest_cost.json`
  (wall time including the SQLite insert).
- **Rule comparisons** are exact rational arithmetic on the counts (`fractions.Fraction`), with each constant
  taken as the decimal the plan writes, so a value exactly on a threshold is decided by the rule's wording.

## Rule by rule (what the code decides)

| Rule | Decision | Table(s) |
|---|---|---|
| P0 | gate: `c_det` (mean pairwise exact match over A1-B1, A1-C1, B1-C1) < 0.99 voids M-det; `c_real` < 0.90 suppresses M-real exact figures. A10 D5: c per container pair (and per actual container pair, `<pair>@g<n>`) with its own interval; the pooled c has no interval; the report notes P0 measures the first model call | p0 |
| P1 | per stratum: holds iff OR-exact(T0u) >= 0.9 x c_det; else (A10 D3) minimal tier = the tested tier (t0u+v, t0u+p, t0u+t, t0u+vp, t0u+vpt, t1) with the smallest mean stored bytes in that stratum whose OR-exact reaches it (ties: earlier in LADDER); headline = union of the minimal element sets, with the stored bytes of the tier holding exactly that union (if run) against T2; decomposition presented iff \|OR-exact - PR x c_det\| <= 0.02 on plain, retrieval and guardrail at T0u; A10 D4: T1 and T2 output reproduction as c and as measured, flagged above 2 points | p1_strata, p1_ladder, p1_rule, p1_headline, p1_decomposition, p1_t1t2, p1_attribution |
| P2 | A10 D1: sentence allowed iff both T0 means, canonical-JSON record bytes and OTLP-protobuf bytes (Go processor), are <= 4,096; a missing OTLP size blocks the sentence | p2_bytes, p2_chain, p2_stores |
| P3 | pass iff, for both conditions, every survivor's PR (share-only p3 arm, tiers t0, t0u, t1) and OR-exact (generation arm) equals its own pre-erasure value in `main`, no survivor is unpaired, the generation arm has survivors and holds no erased request | p3_paired, p3_generation, p3_erased, p3_tiers, p3_conditions, p3_text_share |
| P4 | no threshold; both partitions, provider alone, deployer alone, joined; handoff and per-side content bytes | p4_strata, p4_bytes |
| P5 | no threshold; gaps per stratum; F-corpus, F-template, F-all labelled illustrative | p5_gaps, p5_attribution |
| P5b | A10 D2: scope rule triggered iff R-conc OR-exact (all strata, at T0u or T1) < 0.9 x its own model's c (c_det, c_real); baselines seqref and seqref_real; scope sentence "one-at-a-time or batch-invariant capture" | p5b_gaps, p5b_scope |
| P6 | pass iff detected = n = 1,000 | p6 |
| M-real | per stratum, all tiers; exact figures bounded by (or suppressed under) c_real | m_real_strata |

`shares.csv` lists which figures reuse which replay (one share-log line per model call; `n_requests` counts
distinct requests). `random_pairs.csv` is the OR-sem chance baseline.

## reproduce.py

Imports neither `analyse_lineage.py` nor `stats.py` (the validator checks this). It recomputes every cell of
every table from the per-request CSVs and the raw summary files with its own code (Wilson in its closed form,
its own grouping, its own percentiles), recomputes the rule verdicts, checks that `report.txt` states every
sentence in `verdicts.json`, and prints one line per check. Numbers agree within 1e-6 (tables carry six
decimals). Exit code 1 on any mismatch.
