"""Run every post hoc script against one run directory and report which ran.

    python3 analysis/posthoc/run_all.py [--run-dir DIR] [--out DIR] [--only a,b,c]

Each script runs in its own process. Most scripts read raw/, replay/ and records/, which are in
the data archive and not in this repository. When the run directory lacks them, only the scripts
listed in RUNS_ON_SHIPPED_FILES are run and the others are reported as "needs the full run".
Exit code 0 if every script either ran or needed the full run, 1 if any script failed.
Standard library only. Nothing is written into the run directory.
"""
import argparse
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
# Scripts whose output on results/main_2026-11-16_143003 of this repository equals their output on
# the full run directory (checked file by file when the release was assembled).
RUNS_ON_SHIPPED_FILES = {"a60_driver_ok.py"}
FULL_RUN_MARKERS = ["raw/main/000.outputs.jsonl", "replay/main/t0u/000.jsonl", "records/main/t0/000.jsonl"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", default=os.environ.get("RUN") or os.path.join(REPO, "results", "main_2026-11-16_143003"))
    ap.add_argument("--out", help="output directory (default: out/ beside the scripts, which overwrites the shipped outputs)")
    ap.add_argument("--only", default="a,b,c", help="series to run, comma separated (default a,b,c)")
    a = ap.parse_args(argv)
    run = os.path.abspath(a.run_dir)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        env["POSTHOC_OUT"] = os.path.abspath(a.out)
    series = set(a.only.split(","))
    scripts = sorted(f for f in glob.glob(os.path.join(HERE, "[abc][0-9][0-9]_*.py")) if os.path.basename(f)[0] in series)
    ran, need, failed = [], [], []
    absent = [m for m in FULL_RUN_MARKERS if not os.path.exists(os.path.join(run, m))]
    for f in scripts:
        name = os.path.basename(f)
        if absent and name not in RUNS_ON_SHIPPED_FILES:
            need.append(name)
            print(f"needs the full run   {name}   (absent: {absent[0]})")
            continue
        out_txt = os.path.join(env.get("POSTHOC_OUT") or os.path.join(HERE, "out"), name[:-3] + ".txt")
        before = os.path.getmtime(out_txt) if os.path.exists(out_txt) else None
        r = subprocess.run([sys.executable, f, "--run-dir", run], env=env, capture_output=True, text=True)
        if r.returncode == 0:
            after = os.path.getmtime(out_txt) if os.path.exists(out_txt) else None
            if after == before:          # a script that only prints (a00_verify): keep its printout
                os.makedirs(os.path.dirname(out_txt), exist_ok=True)
                with open(out_txt, "w", encoding="utf-8") as fh:
                    fh.write(r.stdout)
            ran.append(name)
            print(f"ran                  {name}")
            continue
        m = re.search(r"(?:FileNotFoundError|NotADirectoryError)[^\n]*?'([^']+)'", r.stderr)
        missing = m.group(1) if m else None
        if missing and os.path.abspath(missing).startswith(run + os.sep):
            need.append(name)
            print(f"needs the full run   {name}   (absent: {os.path.relpath(missing, run)})")
        else:
            failed.append(name)
            last = (r.stderr.strip().splitlines() or ["no error text"])[-1]
            print(f"FAILED               {name}   {last[:200]}")
    print(f"\n{len(ran)} ran, {len(need)} need the full run, {len(failed)} failed, of {len(scripts)} scripts; run directory {run}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
