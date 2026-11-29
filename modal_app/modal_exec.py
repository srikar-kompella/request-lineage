"""The executor the remote driver uses on Modal. Pure Python: it never imports modal. It is
given the Modal functions (anything with .spawn(job, ctx) returning a call handle that has
.get(timeout=...)), so the local tests drive it with fakes.

A call is finished when handle.get(timeout=0) returns. While a call is still running Modal
raises an exception whose class is named exactly "TimeoutError"; every other exception (the
function's own timeout, an expired output, a lost input) is the call's failure. Such
an exception can also be a passing fault of the control plane, so it is tolerated for
BAD_POLL_LIMIT polls in a row per call; a call that really failed raises the same error on every
get(), so it is reported on the next poll after that, with its error. A call that outlives its
function's timeout plus a margin is failed by the driver itself, so a misread exception can never
hang the run. Whenever the driver gives a call up it also cancels it and asks Modal
to stop its container, so a hung container does not go on holding a GPU.

Orphans. Every spawned call's id goes into the journal. A resumed driver passes the ids that
a previous session left open to reap(), which cancels the ones still running and waits a
grace period, so two containers never work on one shard at the same time.
"""
from __future__ import annotations

import time
from pathlib import Path

STILL_RUNNING = ("TimeoutError",)       # class names; FunctionTimeoutError etc. are failures
DEADLINE_MARGIN_S = 7200.0              # queueing and container start on top of the function timeout (in a practice run an L4 job queued 40 min)
CANCEL_GRACE_S = 90.0                   # time for a cancelled container to finish its last push and exit
BAD_POLL_LIMIT = 2                      # consecutive unclassified get() errors tolerated per call


def still_running(exc: BaseException) -> bool:
    return type(exc).__name__ in STILL_RUNNING


class ModalExecutor:
    def __init__(self, functions: dict, run_root, *, smoke_k=None, timeouts: dict | None = None,
                 commit=None, reload=None, clock=time.monotonic, sleep=time.sleep, poll_every_s: float = 5.0,
                 from_id=None):
        self.functions = functions
        self.run_root = Path(run_root)
        self.smoke_k = smoke_k
        self.timeouts = dict(timeouts or {})
        self._commit = commit or (lambda: None)
        self._reload = reload or (lambda: None)
        self.clock, self.sleep, self.poll_every_s = clock, sleep, poll_every_s
        self.from_id = from_id                 # call id -> call handle (modal.FunctionCall.from_id)
        self.running: dict[str, tuple] = {}     # handle id -> (call, job, submitted at)
        self.ids: dict[str, str | None] = {}
        self._bad: dict[str, int] = {}          # handle id -> consecutive unclassified get() errors
        self._n = 0

    def submit(self, job: dict, ctx: dict) -> str:
        fn = self.functions.get(job["function"])
        if fn is None:
            raise KeyError(f"no Modal function {job['function']} for job {job['id']}; add it to app.py")
        call = fn.spawn(job, ctx)
        self._n += 1
        h = f"{job['id']}#{self._n}"
        self.running[h] = (call, job, self.clock())
        self.ids[h] = getattr(call, "object_id", None)
        return h

    def call_id(self, h: str) -> str | None:
        return self.ids.get(h)

    @staticmethod
    def _cancel(call) -> bool:
        """Cancel a call and stop the container that runs it. Older clients have no
        terminate_containers argument (TypeError): plain cancel there. Never raises; returns
        whether a cancel went through."""
        try:
            try:
                call.cancel(terminate_containers=True)
            except TypeError:
                call.cancel()
            return True
        except Exception:  # noqa: BLE001 - the call may already be gone
            return False

    def reap(self, call_ids: list[str]) -> dict:
        """Cancel calls a previous driver session left running. Returns counts per outcome."""
        out = {"finished": 0, "cancelled": 0, "unknown": 0}
        if self.from_id is None:
            out["unknown"] = len(call_ids)
            return out
        for cid in call_ids:
            try:
                call = self.from_id(cid)
                call.get(timeout=0)
                out["finished"] += 1
            except Exception as exc:  # noqa: BLE001
                if not still_running(exc):
                    out["finished"] += 1          # failed, expired or cancelled: not running
                    continue
                if self._cancel(call):
                    out["cancelled"] += 1
                else:
                    out["unknown"] += 1
        if out["cancelled"] or out["unknown"]:
            self.sleep(CANCEL_GRACE_S)
        return out

    def _check(self, h: str):
        call, job, t0 = self.running[h]
        try:
            res = call.get(timeout=0)
        except Exception as exc:  # noqa: BLE001 - classified below
            if still_running(exc):
                self._bad.pop(h, None)
                limit = self.timeouts.get(job["function"])
                if limit is not None and self.clock() - t0 > limit + DEADLINE_MARGIN_S:
                    self._cancel(call)          # The container may be hung; free its GPU
                    return (h, None, f"driver deadline: no result after {self.clock() - t0:.0f} s "
                                     f"(function timeout {limit:.0f} s)")
                return None
            n = self._bad[h] = self._bad.get(h, 0) + 1
            if n <= BAD_POLL_LIMIT:             # May be a passing fault; ask again next poll
                return None
            self._bad.pop(h, None)
            self._cancel(call)
            return (h, None, f"{type(exc).__name__}: {exc}")
        self._bad.pop(h, None)
        if not isinstance(res, dict):
            return (h, None, f"function returned {type(res).__name__}, expected dict")
        return (h, res, None)

    def poll(self, timeout: float) -> list:
        """Finished calls, waiting up to `timeout` seconds for at least one."""
        end = self.clock() + timeout
        while True:
            out = []
            for h in list(self.running):
                r = self._check(h)
                if r is not None:
                    out.append(r)
                    del self.running[h]
            if out or not self.running or self.clock() >= end:
                return out
            self.sleep(min(self.poll_every_s, max(0.0, end - self.clock())))

    def shard_lists(self):
        import stages
        self._commit()
        self._reload()
        return stages.shard_lists(self.run_root, self.smoke_k)

    def committed_requests(self) -> int:
        import stages
        self._commit()          # never reload over uncommitted driver writes
        self._reload()
        return stages.count_committed(self.run_root)
