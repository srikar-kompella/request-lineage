"""Local executor: runs the driver's jobs in this process against the mock engine, with a
local directory standing in for the Modal volume. Same plan, same orchestrate(), same stage
code as on Modal; only the engine (mock) and the workload scale (tiny) differ.

    python3 local_exec.py --smoke [--vol /tmp/lineage_vol] [--run-id local_smoke]
    python3 local_exec.py         [--vol /tmp/lineage_vol] [--run-id local_main]

Re-running with the same --run-id resumes from the done-markers, exactly as on Modal.
Nothing here is a result of the paper.
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent
for _p in (str(HARNESS), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import plan as planmod  # noqa: E402
import stages  # noqa: E402
from orchestrate import DirState, KillRun, orchestrate  # noqa: E402


class LocalExecutor:
    """submit() queues; poll() runs every queued job in submission order and returns them all.
    Task ids are deterministic per (job id, attempt within this executor), so a resumed run that
    re-runs a job gives it the same id an uninterrupted run would have.

    fail:      {job id: number of times to raise before running} (retry tests)
    task_ids:  {job id: [forced task id per attempt, ...]} (placement tests)
    kill_after: raise KillRun after this many jobs have completed (driver-death tests)"""

    def __init__(self, vol_root, work_root, run_id: str, smoke_k=None, fail=None, task_ids=None,
                 kill_after: int | None = None):
        self.vol_root, self.work_root, self.run_id, self.smoke_k = Path(vol_root), Path(work_root), run_id, smoke_k
        self.fail = Counter(fail or {})
        self.task_ids = {k: list(v) for k, v in (task_ids or {}).items()}
        self.kill_after = kill_after
        self.queue: list = []
        self.runs: Counter = Counter()
        self.completed = 0
        self.max_gpu_outstanding = 0
        self.history: list[dict] = []
        self._n = 0

    def _outstanding_gpu(self) -> int:
        return sum(1 for _, job, _ in self.queue if job["gpu"])

    def submit(self, job: dict, ctx: dict):
        self._n += 1
        h = f"h{self._n}"
        self.queue.append((h, job, ctx))
        self.max_gpu_outstanding = max(self.max_gpu_outstanding, self._outstanding_gpu())
        return h

    def poll(self, timeout: float):
        out = []
        queue, self.queue = self.queue, []
        for h, job, ctx in queue:
            if self.kill_after is not None and self.completed >= self.kill_after:
                raise KillRun(f"killed after {self.completed} jobs")
            self.runs[job["id"]] += 1
            forced = self.task_ids.get(job["id"])
            task = forced.pop(0) if forced else f"local-{job['id']}-{self.runs[job['id']]}"
            env = stages.JobEnv(vol_root=self.vol_root, work_root=self.work_root, task_id=task,
                                gpu_class=planmod.FUNCTIONS[job["function"]]["gpu"])
            rec = {"job": job["id"], "task_id": task, "ctx": ctx}
            try:
                if self.fail[job["id"]] > 0:
                    self.fail[job["id"]] -= 1
                    raise RuntimeError(f"injected failure for {job['id']}")
                res = stages.run_job(job, ctx, env)
                out.append((h, res, None))
                rec["result"] = res.get("status")
            except Exception:
                err = traceback.format_exc()
                out.append((h, None, err))
                rec["error"] = err.strip().splitlines()[-1]
            self.history.append(rec)
            self.completed += 1
        return out

    def shard_lists(self):
        return stages.shard_lists(self.vol_root / self.run_id, self.smoke_k)

    def committed_requests(self):
        return stages.count_committed(self.vol_root / self.run_id)


def local_ctx(run_id: str, smoke_k) -> dict:
    return {"run_id": run_id, "smoke_k": smoke_k, "engine_mode": "mock", "scale": "tiny", "embedder": "fake"}


def run_local_driver(vol_root, run_id: str, smoke: bool, executor: LocalExecutor | None = None,
                     log=lambda *_: None) -> dict:
    os.environ.setdefault("LINEAGE_FIXED_TIME", "1")
    plan = planmod.build_plan(smoke=smoke)
    ex = executor or LocalExecutor(vol_root, Path(vol_root).parent / "work", run_id, plan.smoke_k)
    state = DirState(Path(vol_root) / run_id)
    return orchestrate(plan, ex, state, local_ctx(run_id, plan.smoke_k), poll_s=0.0, log=log)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--vol", default="/tmp/lineage_vol")
    ap.add_argument("--run-id", default="")
    a = ap.parse_args(argv)
    rid = a.run_id or ("local_smoke" if a.smoke else "local_main")
    s = run_local_driver(a.vol, rid, a.smoke, log=print)
    print({k: s[k] for k in ("status", "done", "total", "failed", "blocked", "halted",
                             "requests_committed_before", "requests_committed_after")})
    summary = Path(a.vol) / rid / "scores" / "summary.txt"
    if summary.exists():
        print(summary.read_text())


if __name__ == "__main__":
    main()
