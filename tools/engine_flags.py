"""Per-arm table of the engine settings that were actually run, from the engine records of a run.

    python3 tools/engine_flags.py [RUN_DIR]

Reads RUN_DIR/sidecars/*.json only (job records and engine.<task>.<k>.json). Standard library only.
"""
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RUN = os.path.join(os.path.dirname(HERE), "results", "main_2026-11-16_143003")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    run = argv[0] if argv else os.environ.get("RUN", DEFAULT_RUN)
    side = os.path.join(run, "sidecars")
    engines = {}
    for f in sorted(glob.glob(os.path.join(side, "engine.ta-*.json"))):
        with open(f, encoding="utf-8") as fh:
            r = json.load(fh)
        engines[r["record_name"]] = r
    used = collections.defaultdict(set)
    rows = collections.defaultdict(list)
    for f in sorted(glob.glob(os.path.join(side, "*.json"))):
        name = os.path.basename(f)
        if name.startswith("engine."):
            continue
        with open(f, encoding="utf-8") as fh:
            j = json.load(fh)
        res = j.get("result") if isinstance(j.get("result"), dict) else {}
        eng = res.get("engine") if isinstance(res.get("engine"), dict) else {}
        recs = eng.get("engine_records") or []
        if not recs:
            continue
        kind = j.get("kind") or name.split(".")[0]
        arm = j.get("arm") or ".".join(name.split(".")[:2])
        for rn in recs:
            e = engines[rn]
            used[rn].add((kind, arm))
            env = e.get("vllm_env_from_proc") or {}
            rows[(kind, arm)].append((
                e["model"], e["revision"][:8], e["gpu"]["name"], e["vllm_version"],
                env.get("VLLM_BATCH_INVARIANT", "unset"), env.get("VLLM_USE_FLASHINFER_SAMPLER", "unset"),
                str(e["prefix_caching_from_log"]),
                " ".join("<pin>" if a == e["revision"] else a for a in e["argv"]),
                str(e["ran_as_specified"]), ",".join(e["flags_dropped"]) or "none", rn))
    print(f"run: {os.path.basename(os.path.normpath(run))}")
    print(f"engine records: {len(engines)}; referenced by a job record: {len(used)}")
    print(f"all ran_as_specified: {all(e['ran_as_specified'] for e in engines.values())}; "
          f"all healthy: {all(e['healthy'] for e in engines.values())}; "
          f"flags dropped anywhere: {sorted({x for e in engines.values() for x in e['flags_dropped']}) or 'none'}")
    print(f"vLLM versions: {sorted({e['vllm_version'] for e in engines.values()})}")
    print(f"GPUs: {dict(collections.Counter(e['gpu']['raw'] for e in engines.values()))}")
    print(f"gpu_memory_utilization values: {dict(collections.Counter(str(e['gpu_memory_utilization']) for e in engines.values()))}")
    print()
    hdr = ("kind", "arm", "job records", "engines", "model@rev", "gpu", "vllm", "VLLM_BATCH_INVARIANT",
           "VLLM_USE_FLASHINFER_SAMPLER", "prefix_caching (log)", "argv after --model and --port", "as specified")
    print(" | ".join(hdr))
    for (kind, arm) in sorted(rows):
        rs = rows[(kind, arm)]
        distinct = collections.OrderedDict()
        for r in rs:
            distinct.setdefault(r[:10], set()).add(r[10])
        njobs = len(rs)
        for key, recs in distinct.items():
            model, rev, gpu, ver, bi, fs, pc, argv_s, spec, dropped = key
            print(" | ".join([kind, arm, str(njobs), str(len(recs)), f"{model}@{rev}", gpu, ver, bi, fs, pc, argv_s, spec]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
