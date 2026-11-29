"""B8 (post hoc, not pre-registered): what the "free text" of the metadata tier consists of.
The scorer's rule (analysis/score.py, _classify): over the JSON leaves of a record, a string leaf that
contains whitespace is free text; every other leaf is an identifier or number; bytes are the canonical
JSON bytes of the leaf (keys and punctuation are not counted). The report's 0.072 is free-text leaf bytes
over all leaf bytes of the T0 records. This script applies the same rule and attributes every leaf to
its field.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from b_common import *
P = Tee("b08_freetext")
W = workload()


def leaves(obj, path):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from leaves(v, path + (k,))
    elif isinstance(obj, list):
        for v in obj:
            yield from leaves(v, path + ("[]",))
    else:
        yield path, obj


def field(path):
    # spans/[]/attributes/<key>/... -> span attribute <key>; spans/[]/name -> span name; resource/<key>
    if path[0] == "spans":
        return "span." + (path[3] if path[2] == "attributes" else path[2])
    if path[0] == "resource":
        return "resource." + path[1]
    if path[0] == "content":
        return "content[]." + path[2]
    return path[0]


RAWS = {"main": raw_exports("main")}
for arm, tier in (("main", "t0"), ("main", "t0u+t"), ("main_real", "t0")):
    R = records(arm, tier)
    ft, idn = Counter(), Counter()
    ft_values = defaultdict(Counter)
    total_rec = 0
    for rid, (rec, line) in R.items():
        total_rec += len(line)
        if rec.get("content"):                     # the report's share for content tiers also counts the blobs' plaintext leaves
            pl = {(e, i): p for e, i, p in content_elements(RAWS[arm][rid][0])}
            seen = {}
            for c in rec["content"]:
                seen[c["id"]] = (c["element"], json.loads(pl[(c["element"], c["index"])]))
            for el, val in seen.values():
                for path, v in leaves(val, ()):
                    n = len(canon(v))
                    if isinstance(v, str) and any(ch.isspace() for ch in v):
                        ft["blob." + el] += n
                        ft_values["blob." + el]["(content)"] += 1
                    else:
                        idn["blob." + el] += n
        for path, v in leaves(rec, ()):
            n = len(canon(v))
            f = field(path)
            if isinstance(v, str) and any(c.isspace() for c in v):
                ft[f] += n
                ft_values[f][v] += 1
            else:
                idn[f] += n
    F, I = sum(ft.values()), sum(idn.values())
    P(f"\n{arm}/{tier}: n = {len(R)} records (leaves of the record{' and of its content blobs' if tier != 't0' else ''}); leaf bytes {F + I}, free-text leaf bytes {F}, share {F/(F+I):.3f} (report: "
      f"{'0.072' if tier == 't0' and arm == 'main' else '0.151' if tier == 't0u+t' else 'not reported'}); "
      f"span-name free text is {ft['span.name']/total_rec:.3f} of all record bytes ({ft['span.name']/len(R):.1f} of {total_rec/len(R):.1f} bytes per record)")
    P("  free-text leaves by field:")
    for f, n in ft.most_common():
        P(f"    {f:40} {n:8d} bytes  {n/F:.3f} of free text; distinct values {len(ft_values[f])}: " +
          "; ".join(f"{json.dumps(v)} x{c}" for v, c in ft_values[f].most_common(6)))
    if tier == "t0" and arm == "main":
        P("  identifier and number leaves by field (bytes, share of all leaf bytes):")
        for f, n in idn.most_common():
            P(f"    {f:40} {n:8d}  {n/(F+I):.3f}")
        IDN = idn
        TOT = F + I
        N = len(R)

P("\nReading. In T0 every 'free-text' byte is a span name: the OpenTelemetry span name '<operation> <model or tool>' contains a space,")
P("and the classifier counts any string with whitespace as free text. No leaf of the T0 record is user-written or model-written text.")
P("The 0.072 is an artefact of the whitespace rule; the paper can say that the metadata tier holds 0 bytes of conversation text and")
P("that the 7.2 % is span names.")
P("\nWhat the T0 record does hold that derives from a person or from content (identifier leaves, main arm, per request):")
for f, why in (("resource.lineage.user.id", "pseudonymous user id"),
               ("span.lineage.prompt.sha256", "digest of the assembled prompt (includes the user's turn; guessable for short prompts)"),
               ("span.lineage.output.sha256", "digest of the model output"),
               ("span.lineage.tool.key", "tool lookup key, taken from the model's CALL line, which echoes the user's request"),
               ("span.gen_ai.retrieval.documents", "ids and scores of retrieved passages (a function of the user's query)"),
               ("resource.lineage.request.id", "request id (links the request's records)")):
    P(f"    {f:36} {IDN[f]/N:7.1f} bytes per request, {IDN[f]/TOT:.3f} of leaf bytes: {why}")
keys = Counter(s["attributes"]["lineage.tool.key"] for rec, _ in records("main", "t0").values() for s in rec["spans"] if "lineage.tool.key" in s["attributes"])
P(f"  lineage.tool.key appears in {sum(keys.values())} records, {len(keys)} distinct values, e.g. {list(keys)[:4]}. Here they are synthetic item keys;")
P("  with a real lookup tool (customer id, order id, applicant id) the key is personal data sitting in the metadata tier.")
ut = sorted(len(w["user_turn"].encode("utf-8")) for w in W.values())
P(f"  User turns are short (bytes: median {statistics.median(ut):.0f}, 10th percentile {pct(ut, .10)}; {sum(x <= 20 for x in ut)} of {len(ut)} are 20 bytes or fewer), "
  "so a prompt digest of a templated prompt with a short user turn can be confirmed by guessing.")
