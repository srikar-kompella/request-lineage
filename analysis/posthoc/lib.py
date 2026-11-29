"""Shared loaders for the post hoc analyses (not pre-registered). Read-only on the run directory.
Own code: nothing is imported from the harness.
Run directory: --run-dir DIR, else the RUN environment variable, else results/main_2026-11-16_143003 of this
repository. Output directory: the POSTHOC_OUT environment variable, else out/ beside the scripts."""
import csv, glob, json, math, os, hashlib, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

def _run_dir():
    """The run directory: `--run-dir DIR` on the command line, else the RUN environment variable,
    else the parts of the main run shipped in this repository."""
    for i, x in enumerate(sys.argv):
        if x == "--run-dir" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if x.startswith("--run-dir="):
            return x.split("=", 1)[1]
    return os.environ.get("RUN") or os.path.join(REPO, "results", "main_2026-11-16_143003")


RUN = os.path.abspath(_run_dir())
OUT = os.environ.get("POSTHOC_OUT") or os.path.join(HERE, "out")
Z = 1.959964


def jl(path):
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def norm(t):
    return None if t is None else t.replace("\r\n", "\n").replace("\r", "\n").rstrip()


def eq(a, b):
    return a is not None and b is not None and norm(a) == norm(b)


def wilson(k, n):
    if n <= 0:
        return (None, None)
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = (Z / d) * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n))
    return (0.0 if k == 0 else max(0.0, c - h), 1.0 if k == n else min(1.0, c + h))


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(b):
    if isinstance(b, str):
        b = b.encode("utf-8")
    return hashlib.sha256(b).hexdigest()


def workload():
    return {r["request_id"]: r for r in jl(f"{RUN}/workload/requests.jsonl")}


def by_request(rows):
    d = defaultdict(list)
    for r in rows:
        d[r["request_id"]].append(r)
    for v in d.values():
        v.sort(key=lambda r: r["call_index"])
    return d


def capture(arm, with_shard=False):
    """request id -> list of call rows (ordered), from raw/<arm>/*.outputs.jsonl."""
    rows = []
    for f in sorted(glob.glob(f"{RUN}/raw/{arm}/*.outputs.jsonl")):
        sh = os.path.basename(f).split(".")[0]
        for r in jl(f):
            r["_shard"] = sh
            rows.append(r)
    return by_request(rows)


def replay(arm, tier):
    rows = []
    for f in sorted(glob.glob(f"{RUN}/replay/{arm}/{tier}/*.jsonl")):
        sh = os.path.basename(f).split(".")[0]
        for r in jl(f):
            r["_shard"] = sh
            rows.append(r)
    return by_request(rows)


def pr(cap, rep):
    return int(rep[0]["status"] != "unavailable" and all(r["prompt_sha256"] for r in rep) and len(rep) == len(cap)
               and all(r["prompt_sha256"] == c["prompt_sha256"] for r, c in zip(rep, cap)))


def scores(name):
    with open(f"{RUN}/scores/{name}.csv", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def spans_of(export):
    ANY = {"gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.retrieval.documents",
           "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", "gen_ai.system_instructions",
           "gen_ai.tool.definitions"}

    def dec(k, v):
        if "stringValue" in v:
            return json.loads(v["stringValue"]) if k in ANY else v["stringValue"]
        if "boolValue" in v:
            return v["boolValue"]
        if "intValue" in v:
            return int(v["intValue"])
        if "doubleValue" in v:
            return float(v["doubleValue"])
        if "arrayValue" in v:
            return [x["stringValue"] for x in v["arrayValue"].get("values", [])]
        raise TypeError(k)
    out = []
    for rs in export["resourceSpans"]:
        for ss in rs["scopeSpans"]:
            for s in ss["spans"]:
                out.append({"name": s["name"], "start_time_unix_nano": s["startTimeUnixNano"],
                            "attributes": {a["key"]: dec(a["key"], a["value"]) for a in s["attributes"]}})
    return out


def capture_spans(arm):
    out = {}
    for f in sorted(glob.glob(f"{RUN}/raw/{arm}/*.spans.jsonl")):
        for e in jl(f):
            sp = spans_of(e)
            rid = next(s["attributes"]["lineage.request.id"] for s in sp if "lineage.request.id" in s["attributes"])
            out[rid] = sp
    return out


def short(task):
    return "..." + task[-6:] if task else ""


def fmt(k, n):
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {k/n:.3f} [{lo:.3f}, {hi:.3f}]"
