import csv
import json
import os
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS))


@pytest.fixture(scope="session")
def tiny_run(tmp_path_factory):
    """One full run_local pass (every stage as a command line, mock engine)."""
    import run_local
    run = tmp_path_factory.mktemp("lineage") / "tiny"
    summary = run_local.run_all(run, inproc=False)
    return run, summary


@pytest.fixture
def fresh_run(tmp_path, monkeypatch):
    """A built tiny workload with fixed wall time, for stage-level tests."""
    from workload.build import build
    monkeypatch.setenv("LINEAGE_FIXED_TIME", "1")
    monkeypatch.setenv("MOCK_MODE", "exact")
    run = tmp_path / "run"
    build(run, "tiny")
    return run


def read_csv(p: Path) -> list[dict]:
    with Path(p).open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]
