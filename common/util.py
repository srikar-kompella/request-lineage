"""Small shared helpers: canonical JSON, digests, JSONL, task ids, clocks."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Iterable, Iterator


def canonical_json(obj: Any) -> str:
    """Canonical JSON: sorted keys, no spaces, UTF-8 text (non-ASCII kept)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_bytes(obj: Any) -> bytes:
    return canonical_json(obj).encode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def prompt_sha256(messages: list[dict]) -> str:
    """Digest of one model-call prompt: canonical JSON of the message list."""
    return sha256_hex(canonical_bytes(messages))


def stable_int(*parts: Any, bits: int = 64) -> int:
    """Deterministic integer from any parts (used for seeded per-item choices)."""
    h = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).digest()
    return int.from_bytes(h[: bits // 8], "big")


def stable_unit(*parts: Any) -> float:
    """Deterministic float in [0, 1) from any parts."""
    return stable_int(*parts, bits=64) / float(1 << 64)


def read_jsonl(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.endswith("\n") and line.strip():
                out.append(json.loads(line))
    return out


def iter_jsonl(path: str | Path) -> Iterator[dict]:
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.endswith("\n") and line.strip():
                yield json.loads(line)


def write_jsonl(path: str | Path, rows: Iterable[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(canonical_json(r) + "\n")
    os.replace(tmp, p)


def write_json(path: str | Path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def task_id(explicit: str | None = None) -> str:
    """The container id. LINEAGE_TASK_ID stands in for the Modal task id locally;
    on Modal, MODAL_TASK_ID is used if LINEAGE_TASK_ID is unset."""
    tid = explicit or os.environ.get("LINEAGE_TASK_ID") or os.environ.get("MODAL_TASK_ID")
    if not tid:
        raise RuntimeError("no container id: set LINEAGE_TASK_ID (or run on Modal)")
    return tid


def wall_time() -> float:
    """Wall-clock seconds for t_start/t_end fields only. LINEAGE_FIXED_TIME=1 pins
    it to 0.0 so that files can be compared byte for byte in tests."""
    if os.environ.get("LINEAGE_FIXED_TIME") == "1":
        return 0.0
    return round(time.time(), 6)


def utc_date(ts_ms: int) -> str:
    return _dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=_dt.timezone.utc).date().isoformat()


def utc_iso_seconds(ts_ms: int) -> str:
    return _dt.datetime.fromtimestamp(ts_ms // 1000, tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise_output(text: str | None) -> str | None:
    """OR-exact normalisation (PREREG section 4): normalise line endings, strip trailing whitespace."""
    if text is None:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n").rstrip()


def word_tokens(text: str) -> int:
    """Token count used for the regenerable-share measure: whitespace-separated words."""
    return len(text.split())
