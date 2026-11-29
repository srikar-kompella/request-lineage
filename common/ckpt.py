"""Per-request checkpointing for shard files.

A stage writes, for each request, a block of lines to one or more data files and
then appends the request id to a `.done` file. The `.done` line is the commit.
On open, every data file is truncated to the prefix that belongs to committed
requests, so a re-run skips committed ids and the final files are byte-identical
to an uninterrupted run (given the same inputs, task id and clock).

The `.done` file can be ahead of the data: a container killed while its files were
being copied to the volume can leave commit lines there whose rows never arrived. On open, a
commit is therefore kept only if every data file holds at least one row for it; the others are
dropped (the `.done` file is rewritten) and those requests run again. A request can write several
rows to one file, and a copy can be cut between them, so in a data file whose last line was torn
the last request present is dropped as well: the torn row may have been its own. This relies on a
rule every caller keeps and write() enforces: each request writes at least one row to every data
file. Side files, whose name in `files` starts with "_" (shares, timings), are exempt: a request
may write nothing there.

Not detected: a data file cut exactly on a line boundary between two rows of one committed
request. The commit line does not say how many rows a request wrote.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

from common.util import canonical_json


def _truncate_partial_line(path: Path) -> bool:
    """Cut a last line that has no newline. Returns whether there was one."""
    if not path.exists():
        return False
    data = path.read_bytes()
    if data and not data.endswith(b"\n"):
        cut = data.rfind(b"\n") + 1
        with path.open("r+b") as fh:
            fh.truncate(cut)
        return True
    return False


def _default_key(obj: dict) -> str:
    return obj["request_id"]


def _is_side(name: str) -> bool:
    return name.startswith("_")


class ShardWriter:
    def __init__(self, files: dict[str, Path], done_path: Path,
                 key_fns: dict[str, Callable[[dict], str]] | None = None):
        self.files = {k: Path(v) for k, v in files.items()}
        self.order = list(self.files)
        self.done_path = Path(done_path)
        self.key_fns = key_fns or {}
        for p in list(self.files.values()) + [self.done_path]:
            p.parent.mkdir(parents=True, exist_ok=True)
        self.completed_list = self._load_done()
        self.dropped = self._drop_commits_without_data()
        self.completed = set(self.completed_list)
        for name in self.order:
            self._truncate_to_committed(name)
        self._handles = {name: self.files[name].open("a", encoding="utf-8") for name in self.order}
        self._done = self.done_path.open("a", encoding="utf-8")

    def _load_done(self) -> list[str]:
        _truncate_partial_line(self.done_path)
        if not self.done_path.exists():
            return []
        return [ln.strip() for ln in self.done_path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def _drop_commits_without_data(self) -> list[str]:
        """Commits whose rows are missing from a data file (side files exempt) are not commits.
        Returns the dropped ids; rewrites the done file when there are any."""
        if not self.completed_list:
            return []
        keep = set(self.completed_list)
        for name in self.order:
            if _is_side(name):
                continue
            path = self.files[name]
            key = self.key_fns.get(name, _default_key)
            present, last = set(), None
            torn = _truncate_partial_line(path)
            if path.exists():
                with path.open("rb") as fh:
                    for raw in fh:
                        last = key(json.loads(raw))
                        present.add(last)
            keep &= present
            if torn:           # cut in the middle of a row: the last request before it may lack rows too
                keep.discard(last)
        dropped = [r for r in self.completed_list if r not in keep]
        if dropped:
            self.completed_list = [r for r in self.completed_list if r in keep]
            tmp = self.done_path.with_name(self.done_path.name + ".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                fh.write("".join(r + "\n" for r in self.completed_list))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.done_path)
        return dropped

    def _truncate_to_committed(self, name: str) -> None:
        path = self.files[name]
        key = self.key_fns.get(name, _default_key)
        if not path.exists():
            path.touch()
            return
        _truncate_partial_line(path)
        keep = 0
        with path.open("rb") as fh:
            for raw in fh:
                rid = key(json.loads(raw))
                if rid not in self.completed:
                    break
                keep += len(raw)
        with path.open("r+b") as fh:
            fh.truncate(keep)

    def write(self, request_id: str, blocks: dict[str, list[dict]]) -> None:
        if request_id in self.completed:
            raise ValueError(f"request {request_id} already committed")
        empty = [name for name in self.order if not _is_side(name) and not blocks.get(name)]
        if empty:      # A commit with no row in a data file could not be told from lost data
            raise ValueError(f"request {request_id} has no rows for {empty}; every data file needs one")
        for name in self.order:
            rows = blocks.get(name, [])
            if rows:
                fh = self._handles[name]
                fh.write("".join(canonical_json(r) + "\n" for r in rows))
                fh.flush()
                os.fsync(fh.fileno())
        self._done.write(request_id + "\n")
        self._done.flush()
        os.fsync(self._done.fileno())
        self.completed.add(request_id)
        self.completed_list.append(request_id)

    def close(self) -> None:
        for fh in self._handles.values():
            fh.close()
        self._done.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
