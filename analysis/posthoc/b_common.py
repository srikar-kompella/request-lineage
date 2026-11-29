"""Shared helpers for the B series of post hoc analyses (not pre-registered).
Read-only on the run directory. Own code: nothing is imported from the harness or from lib.py.
Usage of every b_*.py: python3 -I b_XX.py [--run-dir DIR]   (else the RUN environment variable, else
results/main_2026-11-16_143003 of this repository; POSTHOC_OUT overrides the output directory;
ZSTD_PATH points at a directory holding the `zstandard` module if it is not installed).
"""
import csv, glob, gzip, hashlib, json, math, os, statistics, sys
from collections import defaultdict, Counter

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
os.makedirs(OUT, exist_ok=True)
Z = 1.959964
TIERS = ["t0", "t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1", "t2"]
STRATA = ["plain", "retrieval", "tool_derivable", "tool_live", "guardrail"]
TIER_ELEMENTS = {"t0": [], "t0u": ["user_turn"], "t0u+v": ["user_turn", "prompt_vars"],
                 "t0u+p": ["user_turn", "passages"], "t0u+t": ["user_turn", "tool_result"],
                 "t0u+vp": ["user_turn", "prompt_vars", "passages"],
                 "t0u+vpt": ["user_turn", "prompt_vars", "passages", "tool_result"]}
ANY = {"gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.retrieval.documents",
       "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", "gen_ai.system_instructions",
       "gen_ai.tool.definitions"}
VAR = "gen_ai.prompt.variable."
BLOB_ENVELOPE = 28   # AES-GCM: 12-byte nonce + 16-byte tag (processor/crypto.py docstring)


class Tee:
    """print to stdout and to out/<name>.txt"""
    def __init__(self, name):
        self.fh = open(os.path.join(OUT, name + ".txt"), "w", encoding="utf-8")

    def __call__(self, *a):
        s = " ".join(str(x) for x in a)
        print(s)
        self.fh.write(s + "\n")
        self.fh.flush()


def zstd_module():
    p = os.environ.get("ZSTD_PATH", "")
    try:
        import zstandard
        return zstandard
    except ImportError:
        if os.path.isdir(p):
            sys.path.append(p)
            try:
                import zstandard
                return zstandard
            except ImportError:
                return None
    return None


def jl(path):
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()


def norm(t):
    return None if t is None else t.replace("\r\n", "\n").replace("\r", "\n").rstrip()


def eq(a, b):
    return int(a is not None and b is not None and norm(a) == norm(b))


def wilson(k, n):
    if n <= 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = (Z / d) * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n))
    return (0.0 if k == 0 else max(0.0, c - h), 1.0 if k == n else min(1.0, c + h))


def rate(k, n):
    if n == 0:
        return "n/a (n=0)"
    lo, hi = wilson(k, n)
    return f"{k/n:.3f} [{lo:.3f}, {hi:.3f}] ({k}/{n})"


def r3(k, n):
    return "n/a" if n == 0 else f"{k/n:.3f}"


def pct(v, q):
    """nearest-rank percentile of a sorted list"""
    return v[max(0, math.ceil(q * len(v)) - 1)]


def dist(v):
    v = sorted(v)
    if not v:
        return "n=0"
    return (f"n={len(v)} mean={sum(v)/len(v):.1f} median={statistics.median(v):.0f} "
            f"p90={pct(v, .90)} p99={pct(v, .99)} min={v[0]} max={v[-1]}")


def workload():
    return {r["request_id"]: r for r in jl(f"{RUN}/workload/requests.jsonl")}


def _by_request(rows):
    d = defaultdict(list)
    for r in rows:
        d[r["request_id"]].append(r)
    for v in d.values():
        v.sort(key=lambda r: r["call_index"])
    return d


def capture(arm):
    """request id -> ordered model-call rows of the capture (raw/<arm>/<shard>.outputs.jsonl)."""
    rows = []
    for f in sorted(glob.glob(f"{RUN}/raw/{arm}/*.outputs.jsonl")):
        if os.path.basename(f).count(".") == 2:
            rows.extend(jl(f))
    return _by_request(rows)


def replay(arm, tier):
    rows = []
    for f in sorted(glob.glob(f"{RUN}/replay/{arm}/{tier}/*.jsonl")):
        rows.extend(jl(f))
    return _by_request(rows)


def prompt_match(cap, rep):
    return int(rep[0]["status"] != "unavailable" and all(r["prompt_sha256"] for r in rep) and len(rep) == len(cap)
               and all(r["prompt_sha256"] == c["prompt_sha256"] for r, c in zip(rep, cap)))


def scores(name):
    with open(f"{RUN}/scores/{name}.csv", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def records(arm, tier):
    """request id -> (record dict, canonical line bytes without the newline)"""
    out = {}
    for f in sorted(glob.glob(f"{RUN}/records/{arm}/{tier}/*.jsonl")):
        with open(f, "rb") as fh:
            for raw in fh:
                raw = raw.rstrip(b"\n")
                if raw:
                    rec = json.loads(raw)
                    out[rec["resource"]["lineage.request.id"]] = (rec, raw)
    return out


# ---------------------------------------------------------------- raw spans (full content)
def _dec(k, v):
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


def raw_exports(arm):
    """request id -> (decoded spans, raw export dict)"""
    out = {}
    for f in sorted(glob.glob(f"{RUN}/raw/{arm}/*.spans.jsonl")):
        for e in jl(f):
            sp = []
            for rs in e["resourceSpans"]:
                for ss in rs["scopeSpans"]:
                    for s in ss["spans"]:
                        sp.append({"name": s["name"], "attributes": {a["key"]: _dec(a["key"], a["value"]) for a in s["attributes"]},
                                   "_raw": s})
            rid = next(s["attributes"]["lineage.request.id"] for s in sp if "lineage.request.id" in s["attributes"])
            out[rid] = (sp, e)
    return out


def content_elements(spans):
    """Own re-derivation of the content elements a T1 record references, in the record's order:
    list of (element, index, plaintext bytes). The plaintext of a blob is the canonical JSON of the
    element's value (processor/PROFILE.md). Checked against every sha256 in the stored records by
    b00_verify.py; nothing here is trusted until that check passes."""
    out = []
    chat_i = tool_i = 0
    user_turn = None
    for s in spans:                      # the user's turn: end-user message of the first chat span
        a = s["attributes"]
        if a.get("gen_ai.operation.name") == "chat":
            org = a.get("lineage.evidence.origin", [])
            if "end_user" in org:
                parts = a["gen_ai.input.messages"][org.index("end_user")]["parts"]
                user_turn = parts[0]["content"] if (len(parts) == 1 and set(parts[0]) == {"type", "content"}
                                                    and parts[0]["type"] == "text") else parts
            break

    def deduped(msgs, org):
        msgs = json.loads(json.dumps(msgs))
        if "end_user" in org and user_turn is not None:
            i = org.index("end_user")
            parts = msgs[i]["parts"]
            val = parts[0]["content"] if (len(parts) == 1 and set(parts[0]) == {"type", "content"}
                                          and parts[0]["type"] == "text") else parts
            if val == user_turn:
                msgs[i]["parts"] = [{"type": "lineage.content_ref", "element": "user_turn"}]
        return msgs
    for s in spans:
        a = s["attributes"]
        o = a.get("gen_ai.operation.name")
        if o == "retrieval":
            q = a.get("gen_ai.retrieval.query.text")
            if q is not None and q != user_turn:
                out.append(("retrieval_query", 0, canon(q)))
            out.append(("passages", 0, canon([d.get("content") for d in a["gen_ai.retrieval.documents"]])))
        elif o == "chat":
            org = a["lineage.evidence.origin"]
            if chat_i == 0 and user_turn is not None:
                out.append(("user_turn", 0, canon(user_turn)))
            pv = {k[len(VAR):]: v for k, v in a.items() if k.startswith(VAR)}
            if pv:
                out.append(("prompt_vars", chat_i, canon(pv)))
            out.append(("input_messages", chat_i, canon(deduped(a["gen_ai.input.messages"], org))))
            out.append(("output_messages", chat_i, canon(a["gen_ai.output.messages"])))
            chat_i += 1
        elif o == "execute_tool":
            out.append(("tool_args", tool_i, canon(a["gen_ai.tool.call.arguments"])))
            out.append(("tool_result", tool_i, canon(a["gen_ai.tool.call.result"])))
            tool_i += 1
    return out


def held(tier, element):
    return tier == "t1" or element in TIER_ELEMENTS.get(tier, [])


# ---------------------------------------------------------------- protobuf sizes (OTLP)
def vlen(n):
    k = 1
    while n >= 128:
        n >>= 7
        k += 1
    return k


def ld(n):
    """bytes of a length-delimited field with a one-byte tag and an n-byte payload"""
    return 1 + vlen(n) + n


def anyvalue(k, v, any_keys=ANY):
    """encoded AnyValue payload size, following the Go processor's EncodeValue"""
    if k in any_keys:
        return ld(len(canon(v)))
    if isinstance(v, bool):
        return 2
    if isinstance(v, str):
        return ld(len(v.encode("utf-8")))
    if isinstance(v, float):
        return 9
    if isinstance(v, int):
        return 1 + vlen(v if v >= 0 else v + (1 << 64))
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        inner = sum(ld(ld(len(x.encode("utf-8")))) for x in v)       # ArrayValue.values, each an AnyValue
        return ld(inner)
    if isinstance(v, list):                                          # lineage.content: array of maps
        inner = 0
        for m in v:
            kvl = sum(ld(keyvalue(kk, vv)) for kk, vv in m.items())  # KeyValueList.values
            inner += ld(ld(kvl))                                     # AnyValue{kvlist} as ArrayValue element
        return ld(inner)
    return ld(len(canon(v)))


def keyvalue(k, v):
    return ld(len(k.encode("utf-8"))) + ld(anyvalue(k, v))


def attr(k, v):
    """bytes one attribute adds to its parent message (tag + length + KeyValue)"""
    return ld(keyvalue(k, v))


def otlp_size(rec, export):
    """Size of the ExportTraceServiceRequest the Go processor emits for a record (own estimate from
    the protobuf wire format; validated against the measured otlp_proto_bytes in b00_verify.py)."""
    rs0 = export["resourceSpans"][0]
    res = {a["key"]: _dec(a["key"], a["value"]) for a in rs0["resource"]["attributes"]}
    res.update(rec["resource"])
    res["lineage.record.version"] = rec["lineage.record.version"]
    res["lineage.record.tier"] = rec["tier"]
    if rec.get("content"):
        res["lineage.content"] = rec["content"]
    resource = sum(attr(k, v) for k, v in res.items())
    body = ld(resource)
    raw_spans = [s for rs in export["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"]]
    scope = export["resourceSpans"][0]["scopeSpans"][0]["scope"]
    sc = sum(ld(len(scope[f].encode())) for f in ("name", "version") if scope.get(f))
    spans = 0
    for rsp, src in zip(rec["spans"], raw_spans):
        n = 0
        n += ld(16) + ld(8)                                   # trace id, span id
        n += ld(8) if src.get("parentSpanId") else 2          # pdata writes an empty parent span id as tag + zero length
        n += ld(len(rsp["name"].encode("utf-8")))
        if src.get("kind"):
            n += 2
        n += 9 + 9                                            # start, end (fixed64)
        n += sum(attr(k, v) for k, v in rsp["attributes"].items())
        n += 2                                                # status message, always written by pdata
        spans += ld(n)
    body += ld(ld(sc) + spans)
    return ld(body)
