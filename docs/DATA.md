# The data of run main_2026-11-16_143003

One run directory holds everything the main run wrote. Its small parts are in this repository under `results/main_2026-11-16_143003/`. Its large parts are in the data archive (https://doi.org/10.5281/zenodo.24639537), one tar.gz per part. Some parts are in neither place because they can be rebuilt, and two are in neither place because they must not be published.

To get a full run directory: copy `results/main_2026-11-16_143003/` somewhere, unpack every part of the data archive into the copy, and run `python3 tools/rebuild_records.py --run-dir <copy>`.

Sizes are those of the fetched run directory. "Repository" means the file is under `results/main_2026-11-16_143003/` at the same relative path.

## Directory by directory

| Directory | What it holds | Size | Where it is |
|---|---|---|---|
| `workload/` | `requests.jsonl`: the 4,000 requests, one per line, with `request_id`, `stratum`, `sub`, `tenant`, `user_id`, `seed`, `template_id`, `template_version`, `timestamp_ms`, `user_turn`, `tool_spec`, `shard`, `in_s1000`. `shards.json`: which requests each subset and shard holds. `manifest.json`: seed, sizes and dataset pins | 2 MB | repository |
| `_driver/` | `run.json` (run id, seed, start and end), `plan.json` (138 jobs and the cost estimate), `journal.jsonl` (every submit and result), `driver_done.json`, `done/` (one marker per job) | 1 MB | repository |
| `sidecars/` | One job record per job and container (task id, GPU, engine configuration, timings). Per engine start: `engine.<task>.<k>.json` (command line, environment, version, GPU, whether it ran as specified) and `engine.<task>.<k>.log` (the engine's whole log). Per container: `engine_help.<task>.txt` (the server's help text) | 8 MB | repository |
| `scores/` | Per-request score CSVs, one per arm (`main.csv`, `f_model.csv`, ...), with `.meta.json`; P0 CSVs; byte tables (`bytes_*.csv`); the random-pair baseline; Go parity summaries; `analyse_lineage.txt` (the report); `reproduce.txt`; `summary.txt`; `analysis/` (one CSV per table, `verdicts.json`, `report.txt`) | 21 MB | repository |
| `inject/` | `stores_manifest.json` (which rows, passages and aliases were changed between capture and replay), `live_before.json` (the live table before the change), `p6_mutations.jsonl` and `p6_summary.json` (the 1,000 tamper edits and whether each was detected) | 1 MB | repository |
| `raw/` | Capture ground truth. Per arm and shard: `<shard>.spans.jsonl` (full-content GenAI spans, OTLP JSON), `<shard>.outputs.jsonl` (model outputs, digests, task id), `.done` commit markers, `<shard>.engine.<task>.json` (engine and in-flight facts of that capture) | 100 MB | archive part `raw`. The `engine.*.json` files are also in the repository |
| `records/` | The lineage records. `<arm>/<tier>/<shard>.jsonl`: one canonical-JSON record per request and tier, for 8 capture arms and 9 tiers; `p4/<variant>/all.jsonl`: the control-split records | 232 MB | not stored: rebuilt byte for byte from `raw/` by `tools/rebuild_records.py`. Their SHA-256 list is `records.sha256` in the repository |
| `records/` (measurements) | `<arm>/_<shard>.timing.jsonl` (reference processor time per record), `_<shard>.go_sizes.jsonl` (OTLP bytes and Go processing time per record), `_<shard>.go_parity.json` (parity report) | 22 MB | archive part `records_measurements`. The parity reports are also in the repository |
| `replay/` | Replay rows. `<arm>/<tier>/<shard>.jsonl`: per model call the rebuilt prompt digest, the output, task ids, whether the output was generated or shared; `_<shard>.shares.jsonl` (the share log); `_<shard>.engine.<task>.json` | 196 MB | archive part `replay`. Share logs and engine files are also in the repository |
| `ledger/` | The hash-chained metadata store of the main arm for tiers t0, t0u, t1 and t2: `<tier>/<tenant>.sqlite`, `<tenant>.witness.jsonl` (Merkle roots, head hashes, tombstones), `ingest_cost.json` (append count and times) | 58 MB | archive part `ledger`. Witness files and `ingest_cost.json` are also in the repository |
| `stores/` | The pinned artifact stores as the captures saw them: `models.json`, `templates/<id>/v1.txt`, `corpus/v1/passages.jsonl` (the 100,000-passage slice) with `embedding_ids.json`, `tools/catalog/<version>.json`, `tools/stock/live.json`, `guardrail/<version>.json`, alias files | 199 MB, of which the embedding matrix is 154 MB | archive part `stores`, without `corpus/v1/embeddings.npy` |
| `stores/corpus/v1/embeddings.npy` | The embedding matrix of the corpus slice (bge-small, float32) | 154 MB | not stored: rebuilt by `tools/rebuild_embeddings.py`. Used at capture only |
| `stores_injected/` | The stores as every replay saw them: `stores/` plus template v2, the new catalogue version, the changed live table, corpus versions `v1-e05`, `v1-e10`, `v1-e20`, and moved aliases | 347 MB, of which a copy of the embedding matrix is 154 MB | not stored: rebuilt from `stores/` by `python3 -m inject.stores` (below) |
| `erase_user/`, `erase_tenant/` | Results of the two erasure conditions: `erasure.json` (what was erased, bytes per tier, ledger verification, timings), `scores/p3.csv` and `scores/p3_<condition>.csv` | small | archive part `p3_reports` |
| `erase_user/`, `erase_tenant/` (the rest) | The replay rows of the P3 arms on the erased copy, and the erased copy's ledgers with their tombstones | see the archive | archive part `p3_erased` |
| `keys/` | One AES-256 key per tenant | | not published, and never fetched from the run volume |
| `content/` | The encrypted content blobs the records reference | | not published, and never fetched from the run volume. Rebuilt under new keys by `tools/rebuild_records.py` |

## What is rebuilt, and how

**Records.** A record is a function of the raw spans of its request and of the tier. `tools/rebuild_records.py` runs the reference processor over every capture shard and the control split, and compares each file with `records.sha256`:

```
python3 tools/rebuild_records.py --run-dir <full run directory>
```

Expected: `record files identical to the original run: 313 of 313`. It also writes `content/` and `keys/`. The blobs hold the same plaintext as the original run's and have the same sizes, under new keys.

**The stores every replay saw.** `inject.stores` is seeded and reads nothing but `stores/`:

```
mkdir -p /tmp/lineage_stores/run && cp -r <full run directory>/stores /tmp/lineage_stores/run/stores
python3 -m inject.stores --run-dir /tmp/lineage_stores/run --seed 20261114
```

`/tmp/lineage_stores/run/stores` is then the content of `stores_injected/` (without the embedding matrix), and `/tmp/lineage_stores/run/inject/stores_manifest.json` equals the published `inject/stores_manifest.json`. `DERIVABLE.sha256` in the data archive lists the SHA-256 of every file of the original `stores_injected/`.

**Corpus embeddings.**

```
pip install sentence-transformers
python3 tools/rebuild_embeddings.py --run-dir <full run directory>
```

The result may differ from the original matrix in the last bits, because floating-point output of the embedder depends on hardware and library versions. No table, score or replay reads the matrix: the ids of the passages each request retrieved are in the raw spans and in the records.

## What cannot be checked without the keys

The original blobs were encrypted under tenant keys that stayed on the run volume, and neither was fetched. A reader therefore cannot decrypt the original blobs. What a reader can check instead:

- every record's references: content id and SHA-256 of the plaintext, re-derived from the raw spans (`analysis/posthoc/b00_verify.py` does this for all 21,200 references of the T1 records);
- every blob size used in the byte tables: plaintext plus 28 bytes (same script);
- prompt reconstruction: every replay row carries the digest of the prompt the replay tool rebuilt, and every record carries the digest recorded at capture (`analysis/posthoc/c50_strengths.py` compares them on every row).

No check of the paper needs the original keys. Two things are out of reach: decrypting the original blob files, and repeating the tenant erasure on the original key material. The erasure results are in `erase_user/` and `erase_tenant/`.

## Identifiers in the data

- Users and tenants are synthetic: tenants `A` and `B`, user ids `uA0001` to `uB0200` drawn by the workload builder. 369 of the 400 ids occur.
- `ta-...`, `fc-...` and `vo-...` strings are task, call and volume ids of the platform the run used. They identify containers and are how the audit tells containers apart. They grant no access.
- Engine logs show loopback addresses only (`127.0.0.1`, `0.0.0.0`).
- The launch log of the run is not published. It holds a local path and an account name and nothing the tables use.
