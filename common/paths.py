"""Run-directory layout. Every stage takes a run directory and derives paths here.

<run>/workload/requests.jsonl, shards.json, manifest.json
<run>/stores/{models.json, templates/, corpus/, tools/, guardrail/}
<run>/keys/<tenant>.key                       tenant content keys (AES-256)
<run>/raw/<arm>/<shard>.{spans,outputs}.jsonl capture ground truth (replay never reads this)
<run>/records/<arm>/<tier>/<shard>.jsonl     tier records
<run>/content/<tenant>/<content_id>.bin      encrypted content blobs
<run>/ledger/<arm>/<tier>/<tenant>.sqlite    hash-chained metadata store
<run>/inject/                                 manifests of every injected change
<run>/replay/<arm>/<tier>/<shard>.jsonl      replay rows
<run>/scores/                                 per-request CSVs
"""
from __future__ import annotations

from pathlib import Path


class RunPaths:
    def __init__(self, run_dir: str | Path):
        self.root = Path(run_dir)

    # inputs
    @property
    def requests(self) -> Path:
        return self.root / "workload" / "requests.jsonl"

    @property
    def shards(self) -> Path:
        return self.root / "workload" / "shards.json"

    @property
    def workload_manifest(self) -> Path:
        return self.root / "workload" / "manifest.json"

    @property
    def stores(self) -> Path:
        return self.root / "stores"

    @property
    def keys(self) -> Path:
        return self.root / "keys"

    # stage 1
    def raw(self, arm: str, shard: str, kind: str) -> Path:
        return self.root / "raw" / arm / f"{shard}.{kind}.jsonl"

    def raw_done(self, arm: str, shard: str, label: str = "") -> Path:
        suffix = f".{label}" if label else ""
        return self.root / "raw" / arm / f"{shard}{suffix}.done"

    # stage 1.5
    def records(self, arm: str, tier: str, shard: str) -> Path:
        return self.root / "records" / arm / tier / f"{shard}.jsonl"

    def records_dir(self, arm: str, tier: str) -> Path:
        return self.root / "records" / arm / tier

    def records_done(self, arm: str, shard: str) -> Path:
        return self.root / "records" / arm / f"_{shard}.done"

    def processor_timing(self, arm: str, shard: str) -> Path:
        return self.root / "records" / arm / f"_{shard}.timing.jsonl"

    @property
    def content(self) -> Path:
        return self.root / "content"

    def ledger_dir(self, arm: str, tier: str) -> Path:
        return self.root / "ledger" / arm / tier

    @property
    def inject(self) -> Path:
        return self.root / "inject"

    # stage 2
    def replay(self, arm: str, tier: str, shard: str) -> Path:
        return self.root / "replay" / arm / tier / f"{shard}.jsonl"

    def replay_dir(self, arm: str) -> Path:
        return self.root / "replay" / arm

    def replay_done(self, arm: str, shard: str) -> Path:
        return self.root / "replay" / arm / f"_{shard}.done"

    def replay_shares(self, arm: str, shard: str) -> Path:
        return self.root / "replay" / arm / f"_{shard}.shares.jsonl"

    @property
    def scores(self) -> Path:
        return self.root / "scores"
