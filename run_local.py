"""End-to-end run on the mock engine: every arm of common/arms.py, every stage.

    python3 run_local.py --tiny [--run-dir R] [--inproc] [--smoke-k 40]

The run directory defaults to <system temp dir>/lineage_tiny (local disk, never a
network mount); R_erase_user and R_erase_tenant are written beside it.

Each stage runs as its own command line in a child process (or in-process with
--inproc) with its own container id in LINEAGE_TASK_ID, so capture and replay never
share one. Prints, per replay arm, a table of PR / OR-exact per tier and stratum,
then the P0, P2, P3, P4 and P6 figures. Nothing here is a result of the paper.
With --smoke-k K every arm runs on its stratified K-request smoke subset, and
the 100-request consistency arms run as well.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common.arms import (BYTE_TABLE_ARMS, CAPTURE_ARMS, ORDER_CONTROL, RANDOM_PAIR_ARMS, REPLAY_ARMS,  # noqa: E402
                         REPLAY_ORDER)
from common.constants import HARDWARE_FLOAT_GPU, STRATA  # noqa: E402
from common.util import read_json  # noqa: E402

DRIFT = {"r_conc": "drift:0.5", "r_conc_real": "drift:0.5"}          # default mode, 16 in flight
REPLAY_DRIFT = {"f_hardware": "drift:0.5", "f_hardware_real": "drift:0.5"}  # another GPU class


def stage(module: str, args: list[str], env: dict, inproc: bool) -> None:
    full_env = dict(os.environ, **env)
    if inproc:
        import importlib
        saved = dict(os.environ)
        os.environ.update(env)
        try:
            importlib.import_module(module).main(args)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        return
    r = subprocess.run([sys.executable, "-m", module] + args, cwd=HERE, env=full_env,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{module} {' '.join(args)} failed:\n{r.stdout}\n{r.stderr}")


def plan(run: Path, subset: str, model: str, smoke_k: int | None = None) -> list[str]:
    """Shard ids of a subset that hold at least one request (smoke subsets can empty a shard)."""
    from common.paths import RunPaths
    from workload.build import load_plan
    return sorted(sh for sh, ids in load_plan(RunPaths(run), subset, model, smoke_k=smoke_k).items() if ids)


def run_all(run: Path, inproc: bool = False, seed: int = 20261114, smoke_k: int | None = None) -> dict:
    if run.exists():
        shutil.rmtree(run)
    for cond in ("user", "tenant"):
        old = run.parent / f"{run.name}_erase_{cond}"
        if old.exists():
            shutil.rmtree(old)
    R = ["--run-dir", str(run)]
    K = ["--smoke-k", str(smoke_k)] if smoke_k else []
    stage("workload.build", ["--tiny", "--seed", str(seed)] + R, {}, inproc)

    # stage 1: capture (and P0)
    for arm, cfg in CAPTURE_ARMS.items():
        if cfg.get("smoke_only") and not smoke_k:
            continue
        for sh in plan(run, cfg["subset"], cfg["model"], smoke_k):
            env = {"MOCK_MODE": DRIFT.get(arm, "exact"), "MOCK_DRIFT_SALT": "default-16-in-flight",
                   "LINEAGE_GPU_CLASS": cfg["gpu"]}
            if cfg.get("p0"):
                for g in "ABC":
                    stage("shim.capture", R + K + ["--arm", arm, "--shard", sh, "--group", g],
                          dict(env, LINEAGE_TASK_ID=f"cap-{arm}-{sh}-{g}"), inproc)
            else:
                stage("shim.capture", R + K + ["--arm", arm, "--shard", sh],
                      dict(env, LINEAGE_TASK_ID=f"cap-{arm}-{sh}"), inproc)

    # stage 1.5: processor and ledger (CPU)
    for arm, cfg in CAPTURE_ARMS.items():
        if cfg.get("p0"):
            continue
        for sh in plan(run, cfg["subset"], cfg["model"], smoke_k):
            stage("processor.reference", R + ["--arm", arm, "--shard", sh], {}, inproc)
            # the Go processor over the same raw spans: byte parity, OTLP size, processing time;
            # reports binary_absent / binary_unusable and carries on when it cannot run here
            stage("processor.go_parity", R + ["--arm", arm, "--shard", sh], {}, inproc)
    for tier in ["t0", "t0u", "t1", "t2"]:
        stage("ledger.ledger", ["ingest"] + R + ["--arm", "main", "--tier", tier], {}, inproc)

    # between stages: injected changes, P4 partitions
    stage("inject.stores", R + ["--seed", str(seed)], {}, inproc)
    stage("inject.split", R + K, {}, inproc)

    # stage 2: replay, in priority order, in containers that did not capture
    for arm in REPLAY_ORDER:
        cfg = REPLAY_ARMS[arm]
        model = CAPTURE_ARMS[cfg["capture"]]["model"]
        for sh in plan(run, cfg["subset"], model, smoke_k):
            env = {"MOCK_MODE": REPLAY_DRIFT.get(arm, "exact"), "MOCK_DRIFT_SALT": HARDWARE_FLOAT_GPU,
                   "LINEAGE_GPU_CLASS": cfg["gpu"], "LINEAGE_TASK_ID": f"rep-{arm}-{sh}"}
            stage("replay.replay", R + K + ["--arm", arm, "--shard", sh], env, inproc)

    # CPU passes: P6 tamper evidence, P3 erasure (share-only replay on an erased copy)
    stage("inject.records", R + ["--n", "1000", "--seed", str(seed)], {}, inproc)
    for cond in ("user", "tenant"):
        copy = run.parent / f"{run.name}_erase_{cond}"
        stage("inject.erasure", R + ["--out-dir", str(copy), "--condition", cond], {}, inproc)
        C_ = ["--run-dir", str(copy)] + K
        for sh in plan(copy, "all", "det", smoke_k):        # CPU check over every survivor
            stage("replay.replay", C_ + ["--arm", "p3", "--shard", sh, "--generate", "share_only"],
                  {"LINEAGE_TASK_ID": f"p3-{cond}-{sh}"}, inproc)
        gen_arm = f"p3_{cond}"                               # generation path, S1000 survivors
        for sh in plan(copy, "s1000", "det", smoke_k):
            stage("replay.replay", C_ + ["--arm", gen_arm, "--shard", sh],
                  {"MOCK_MODE": "exact", "LINEAGE_TASK_ID": f"rep-{gen_arm}-{sh}"}, inproc)
        for a in ("p3", gen_arm):
            stage("analysis.score", ["scores", "--run-dir", str(copy), "--arm", a, "--truth-run-dir", str(run)], {}, inproc)

    # scoring
    for arm in REPLAY_ORDER:
        stage("analysis.score", ["scores"] + R + ["--arm", arm], {}, inproc)
    for arm in ("p0_det", "p0_real") + (("consistency_det", "consistency_real") if smoke_k else ()):
        stage("analysis.score", ["p0"] + R + ["--arm", arm], {}, inproc)
    for arm in BYTE_TABLE_ARMS:
        stage("analysis.score", ["bytes"] + R + ["--arm", arm], {}, inproc)
    for arm in ORDER_CONTROL:                                # A12 (D1): the order control of P5b
        stage("analysis.score", ["order_control"] + R + ["--arm", arm], {}, inproc)
    # OR-sem chance baseline (PREREG section 4), same embedder as the scores
    for arm in RANDOM_PAIR_ARMS:
        stage("analysis.random_pairs", R + ["--arm", arm], {}, inproc)
    return summarise(run, smoke_k)


# ------------------------------------------------------------------ summary
def read_csv(p: Path) -> list[dict]:
    with p.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def mean(xs) -> float:
    xs = [float(x) for x in xs if x != ""]
    return sum(xs) / len(xs) if xs else float("nan")


def summarise(run: Path, smoke_k: int | None = None) -> dict:
    s: dict = {"arms": {}}
    for arm in REPLAY_ORDER:
        rows = read_csv(run / "scores" / f"{arm}.csv")
        cell = defaultdict(list)
        for r in rows:
            cell[(r["tier"], r["stratum"])].append(r)
        s["arms"][arm] = {f"{t}|{st}": {"n": len(v), "pr": mean(r["pr"] for r in v), "or": mean(r["or_exact"] for r in v)}
                          for (t, st), v in sorted(cell.items())}
    for arm in ("p0_det", "p0_real") + (("consistency_det", "consistency_real") if smoke_k else ()):
        rows = read_csv(run / "scores" / f"p0_{arm}.csv")
        s[arm] = {"c_within": mean(mean([r["a1_a2"], r["a1_a3"], r["a2_a3"]]) for r in rows),
                  "c": mean(mean([r["a1_b1"], r["a1_c1"], r["b1_c1"]]) for r in rows), "n": len(rows)}
    b = read_csv(run / "scores" / "bytes_main.csv")
    s["bytes_main_mean"] = {t: mean(r["record_bytes"] for r in b if r["tier"] == t) for t in sorted({r["tier"] for r in b})}
    s["bytes_main"] = {t: {k: mean(r[k] for r in b if r["tier"] == t) for k in
                           ("record_bytes", "content_plain_bytes", "content_blob_bytes", "record_free_text_bytes",
                            "record_ident_num_bytes", "content_free_text_bytes", "content_ident_num_bytes")}
                       for t in sorted({r["tier"] for r in b})}
    s["p6"] = read_json(run / "inject" / "p6_summary.json")
    from processor.go_parity import summarise as go_summary
    s["go_parity"] = {arm: go_summary(run, arm) for arm, cfg in CAPTURE_ARMS.items()
                      if not cfg.get("p0") and (run / "records" / arm).exists()}
    for cond in ("user", "tenant"):
        copy = run.parent / f"{run.name}_erase_{cond}"
        er = read_json(copy / "erasure.json")
        erased = set(er["request_ids"])
        post = {(r["request_id"], r["tier"]): r for r in read_csv(copy / "scores" / "p3.csv")}
        pre = {(r["request_id"], r["tier"]): r for r in read_csv(run / "scores" / "main.csv")}
        changed = [k for k, r in post.items() if k[0] not in erased and
                   (r["pr"] != pre[k]["pr"] or r["or_exact"] != pre[k]["or_exact"])]
        s[f"p3_{cond}"] = {"erased": len(erased), "survivor_rows": sum(1 for k in post if k[0] not in erased),
                           "survivors_changed": len(changed),
                           "erased_t0u_pr": mean(r["pr"] for k, r in post.items() if k[0] in erased and k[1] == "t0u"),
                           "ledgers_verify": all(v.get("verify_ok") for v in er["ledgers"].values()),
                           "readability_after": er["readability_after"], "per_tier": er["per_tier"],
                           "in_arm": er["n_requests_in_arm"], "other_arms": er["other_arms"]}
        gen = read_csv(copy / "scores" / f"p3_{cond}.csv")
        s[f"p3_{cond}_gen"] = {"n": len(gen), "pr": mean(r["pr"] for r in gen), "or": mean(r["or_exact"] for r in gen),
                               "paired_pr": mean(r["paired_pr_equal"] for r in gen),
                               "paired_or": mean(r["paired_or_equal"] for r in gen),
                               # generated in the P3 container itself (not shared), whatever its task id looks like
                               # (a test on a local "rep-p3_" task-id prefix would print 0 on Modal)
                               "generated": sum(1 for r in gen if r["generated_by_task"]
                                                and r["generated_by_task"] == r["replay_task_id"]),
                               "shared": sum(1 for r in gen if r["shared_replay_from"]),
                               "tasks_distinct": all(r["replay_task_id"] != r["capture_task_id"] for r in gen)}
    return s


def print_summary(s: dict) -> None:
    strata = list(STRATA)
    for arm, cells in s["arms"].items():
        tiers = sorted({k.split("|")[0] for k in cells}, key=lambda t: (len(t.split("@")), t))
        print(f"\n== {arm} ({REPLAY_ARMS[arm]['rule']})  cells: PR/OR-exact (n)")
        print(f"{'tier':<14}" + "".join(f"{st:>22}" for st in strata))
        for t in tiers:
            line = f"{t:<14}"
            for st in strata:
                c = cells.get(f"{t}|{st}")
                if c is None:
                    line += f"{'-':>22}"
                else:
                    orr = "--" if c["or"] != c["or"] else f"{c['or']:.2f}"
                    line += f"{c['pr']:.2f}/{orr} ({c['n']})".rjust(22)
            print(line)
    for arm in ("p0_det", "p0_real", "consistency_det", "consistency_real"):
        if arm in s:
            print(f"{arm}: c_within={s[arm]['c_within']:.3f} c={s[arm]['c']:.3f} (n={s[arm]['n']})")
    print("P2 mean bytes per request (main): tier, record, content plaintext, content blobs, "
          "record free-text / ident+num, content free-text / ident+num")
    for t, v in s["bytes_main"].items():
        print(f"  {t:<8} {v['record_bytes']:7.0f} {v['content_plain_bytes']:7.0f} {v['content_blob_bytes']:7.0f}"
              f"   {v['record_free_text_bytes']:6.0f} / {v['record_ident_num_bytes']:6.0f}"
              f"   {v['content_free_text_bytes']:6.0f} / {v['content_ident_num_bytes']:6.0f}")
    for arm, g in s.get("go_parity", {}).items():
        print(f"Go processor parity {arm}: {g['status']}, {g['records_compared']} records compared, "
              f"{g['mismatches']} mismatched, {g['blobs_compared']} blobs compared, {g['blob_mismatches']} mismatched"
              + (f"; first mismatch {g['first_mismatch']}" if g["first_mismatch"] else "")
              + (f"; {'; '.join(g['notes'])}" if g["notes"] else ""))
    p6 = s["p6"]
    print(f"P6 tamper edits detected: {p6['detected']}/{p6['n']}  " +
          ", ".join(f"{k}={v['detected']}/{v['n']}" for k, v in p6["by_kind"].items()))
    for cond in ("user", "tenant"):
        p = s[f"p3_{cond}"]
        print(f"P3 erase {cond}: erased={p['erased']} (in main capture {p['in_arm']}) survivor rows={p['survivor_rows']} changed={p['survivors_changed']} "
              f"erased T0u PR={p['erased_t0u_pr']:.2f} ledgers verify={p['ledgers_verify']} readability={p['readability_after']}")
        g = s[f"p3_{cond}_gen"]
        print(f"   generation path p3_{cond}: survivors={g['n']} PR={g['pr']:.2f} OR={g['or']:.2f} "
              f"paired PR={g['paired_pr']:.2f} paired OR={g['paired_or']:.2f} generated in the P3 container="
              f"{g['generated']} shared={g.get('shared', 0)}")
        pt = p["per_tier"]
        print("   per tier (records touched, record bytes removed, content bytes removed, kept shared): " +
              "; ".join(f"{t} {v['records_touched']},{v['record_bytes_removed']},{v['content_bytes_removed']},"
                        f"{v['content_bytes_kept_shared']}" for t, v in pt.items()))
        print(f"   other arms: blobs removed={p['other_arms']['blobs_removed']} "
              f"bytes={p['other_arms']['content_bytes_removed']}; content bytes still in clear in the erased "
              "records: " + "; ".join(f"{t} {v['record_content_bytes_readable_after']}" for t, v in pt.items()))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiny", action="store_true", required=True)
    ap.add_argument("--run-dir", default=str(Path(tempfile.gettempdir()) / "lineage_tiny"))
    ap.add_argument("--inproc", action="store_true")
    ap.add_argument("--smoke-k", type=int, help="run every arm on its stratified k-request smoke subset")
    a = ap.parse_args(argv)
    s = run_all(Path(a.run_dir), a.inproc, smoke_k=a.smoke_k)
    print_summary(s)


if __name__ == "__main__":
    main()
