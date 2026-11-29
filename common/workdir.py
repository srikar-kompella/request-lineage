"""Local-disk staging for CPU stages.

A CPU stage given `work_dir` copies the inputs it reads (or mutates) from the run
directory into work_dir, runs entirely there, and copies its outputs back with plain
file copies (open, write, close). Nothing uses hard links, file locks or a rename over
an open file on the run directory. SQLite files are only ever opened inside work_dir
when work_dir is given.
"""
from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path


def copy_tree(src: Path, dst: Path) -> int:
    """Copy a file or directory tree file by file; returns files copied. Missing src is a no-op."""
    src, dst = Path(src), Path(dst)
    if not src.exists():
        return 0
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        return 1
    n = 0
    for f in sorted(src.rglob("*")):
        if f.is_file() and not f.name.endswith(".tmp"):
            t = dst / f.relative_to(src)
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, t)
            n += 1
    return n


@contextmanager
def staged(run_dir, work_dir, inputs: list[str], outputs: list[str]):
    """Yield the directory a stage should use as its run root.

    Without work_dir this is run_dir itself. With work_dir, `inputs` (paths relative to the
    run root) are copied in first and `outputs` are copied back on success."""
    run = Path(run_dir)
    if work_dir is None:
        yield run
        return
    w = Path(work_dir)
    w.mkdir(parents=True, exist_ok=True)
    for rel in inputs:
        copy_tree(run / rel, w / rel)
    yield w
    for rel in outputs:
        copy_tree(w / rel, run / rel)
