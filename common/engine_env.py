"""Engine environment and the engine-mode check (amendment A11, D3 and D4).

D3: the engine's environment is built explicitly. Every VLLM_* variable of the parent process is
dropped and the engine gets exactly ENGINE_VLLM_ENV, plus VLLM_BATCH_INVARIANT=1 when the layout is
batch-invariant. A worker that once served batch-invariant mode can therefore never hand that
setting to a default-mode engine through its own environment.

D4: the capture and replay sidecars record `batch_invariant` as actually set in the engine's
environment. check_engine_modes() reads those sidecars and fails the run if a layout a or d engine
had it set, or a layout c or c1 engine did not. A mock engine (run_local.py) has no engine process
and is reported as not checked; any other engine without the field fails.

    python3 -m common.engine_env --run-dir R      exit 1 if any engine ran in the wrong mode
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from common.arms import CAPTURE_ARMS, REPLAY_ARMS
from common.constants import LAYOUTS

# The only VLLM_* variables an engine sees, besides VLLM_BATCH_INVARIANT for layouts c and c1.
ENGINE_VLLM_ENV = {"VLLM_USE_FLASHINFER_SAMPLER": "0"}


def build_engine_env(batch_invariant: bool, base: dict | None = None) -> dict:
    """The environment of one engine process: `base` (default: an empty dict) without any VLLM_*
    variable, then ENGINE_VLLM_ENV, then VLLM_BATCH_INVARIANT=1 only if batch_invariant."""
    env = {k: v for k, v in (base or {}).items() if not k.startswith("VLLM_")}
    env.update(ENGINE_VLLM_ENV)
    if batch_invariant:
        env["VLLM_BATCH_INVARIANT"] = "1"
    return env


def vllm_vars(env: dict) -> dict:
    return {k: env[k] for k in sorted(env) if k.startswith("VLLM_")}


def env_batch_invariant(env: dict | None) -> bool | None:
    """Whether batch-invariant mode is set in an environment; None when the environment is unknown."""
    if env is None:
        return None
    return env.get("VLLM_BATCH_INVARIANT", "") not in ("", "0")


def proc_environ(pid: int) -> dict | None:
    """The environment of a running process as the kernel holds it (Linux /proc), or None."""
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    out = {}
    for item in raw.split(b"\0"):
        if b"=" in item:
            k, _, v = item.partition(b"=")
            out[k.decode(errors="replace")] = v.decode(errors="replace")
    return out


def _engine_layout_of(path: Path, kind: str) -> tuple[str, str] | None:
    """(arm, layout) of a capture or replay engine sidecar, from its path."""
    arm = path.parent.name
    if kind == "capture":
        cfg = CAPTURE_ARMS.get(arm)
    else:
        cfg = REPLAY_ARMS.get(arm)
    return (arm, cfg["layout"]) if cfg else None


def check_engine_modes(run_dir) -> dict:
    """Every capture and replay engine sidecar of a run (and of its erased copies) against its arm's
    layout. Returns {"checked": n, "mock": n, "problems": [...]}."""
    root = Path(run_dir)
    files = [(p, "capture") for p in sorted(root.glob("raw/*/*.engine.*.json"))]
    files += [(p, "replay") for p in sorted(root.glob("replay/*/_*.engine.*.json"))]
    files += [(p, "replay") for p in sorted(root.glob("erase_*/replay/*/_*.engine.*.json"))]
    out = {"checked": 0, "mock": 0, "no_engine": 0, "problems": []}
    for path, kind in files:
        al = _engine_layout_of(path, kind)
        rel = path.relative_to(root).as_posix()
        if al is None:
            out["problems"].append(f"{rel}: unknown arm")
            continue
        arm, layout = al
        side = json.loads(path.read_text(encoding="utf-8"))
        eng = side.get("engine")
        if eng is None:                       # a share-only CPU pass (P3) never had an engine
            out["no_engine"] += 1
            continue
        if eng.get("engine") == "mock":
            out["mock"] += 1
            continue
        if eng.get("engine") == "lazy-router" and not eng.get("started") and not eng.get("engine_vllm_env"):
            out["no_engine"] += 1            # P4: every output shared, no engine process ever started
            continue
        want = LAYOUTS[layout]["batch_invariant"]
        got = eng.get("batch_invariant")
        if got is None:
            out["problems"].append(f"{rel}: arm {arm} (layout {layout}) records no batch_invariant from the "
                                   "engine's environment")
        elif bool(got) != want:
            out["problems"].append(f"{rel}: arm {arm} is layout {layout} (batch_invariant must be {want}) but the "
                                   f"engine's environment had batch_invariant = {bool(got)}")
        out["checked"] += 1
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    a = ap.parse_args(argv)
    r = check_engine_modes(a.run_dir)
    for p in r["problems"]:
        print("[FAIL] " + p)
    print(f"engine modes: {r['checked']} engine sidecars checked, {r['mock']} mock, {r['no_engine']} without an "
          f"engine, {len(r['problems'])} problems")
    return 1 if r["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
