"""Changes applied to the artifact stores between capture and replay (all seeded, idempotent).

    python3 -m inject.stores --run-dir R [--seed N]

- live lookup: 30 % of rows updated (section 2); the pre-change table is kept in inject/ for analysis
- versioned lookup: a new table version is published and the alias moves (the record pins the old one)
- templates: v2 = v1 + "Answer in at most three sentences."; alias "prod" moves to v2 (F-template)
- corpus: v1-e05, v1-e10, v1-e20 with nested edit sets (one sentence replaced by a sentence from
  another passage) and one shared 2 % deletion set; alias "current" moves to v1-e10 (F-corpus)
- models: alias "det" moves to the floating replacement (F-model; deployer-alone in P4)
Writes inject/stores_manifest.json; a second run with the manifest present does nothing.
"""
from __future__ import annotations

import argparse
import random
import re

from common import constants as C
from common.paths import RunPaths
from common.workdir import staged
from common.util import read_json, read_jsonl, write_json, write_jsonl
from workload import synth

NEW_CATALOG_VERSION = "2026-12-01"
_SENT = re.compile(r"(?<=[.!?])\s+")


def _sentences(text: str) -> list[str]:
    return [s for s in _SENT.split(text.strip()) if s]


def edit_passage(pid: str, text: str, donors: list[dict], seed: int) -> str:
    rng = random.Random(f"edit|{seed}|{pid}")
    sents = _sentences(text) or [text]
    i = rng.randrange(len(sents))
    for _ in range(100):
        donor = rng.choice(donors)
        if donor["id"] == pid:
            continue
        ds = _sentences(donor["text"]) or [donor["text"]]
        cand = rng.choice(ds)
        if cand != sents[i]:
            sents[i] = cand
            return " ".join(sents)
    raise RuntimeError(f"could not edit {pid}")


def corpus_drift(passages: list[dict], seed: int) -> dict:
    ids = sorted(d["id"] for d in passages)
    n = len(ids)
    deleted = sorted(random.Random(f"delete|{seed}").sample(ids, round(C.CORPUS_DELETE_FRACTION * n)))
    dset = set(deleted)
    order = [i for i in ids if i not in dset]
    random.Random(f"editorder|{seed}").shuffle(order)
    levels = {lvl: sorted(order[: round(frac * n)]) for lvl, frac in C.CORPUS_DRIFT.items()}
    return {"deleted": deleted, "edited": levels}


def apply(run_dir, seed: int = 20261114, work_dir=None) -> dict:
    """With work_dir the stores are changed on local disk and copied back."""
    with staged(run_dir, work_dir, ["stores", "inject"], ["stores", "inject"]) as root:
        return _apply(root, seed)


def _apply(run_dir, seed: int) -> dict:
    paths = RunPaths(run_dir)
    man_path = paths.inject / "stores_manifest.json"
    if man_path.exists():
        return read_json(man_path)
    s = paths.stores
    man: dict = {"seed": seed}

    # live lookup
    live = read_json(s / "tools" / "stock" / "live.json")
    write_json(paths.inject / "live_before.json", live)
    keys = sorted(live)
    changed = sorted(random.Random(f"live|{seed}").sample(keys, round(C.LIVE_MUTATION_FRACTION * len(keys))))
    rng = random.Random(f"liveval|{seed}")
    for k in changed:
        live[k] = live[k] + rng.randint(1, 50)
    write_json(s / "tools" / "stock" / "live.json", live)
    man["live_changed_keys"] = changed

    # versioned lookup: publish a new version, move the alias
    old = read_json(s / "tools" / "catalog" / f"{synth.CATALOG_VERSION}.json")
    new = dict(old)
    for k in random.Random(f"catalog-new|{seed}").sample(sorted(old), round(0.3 * len(old))):
        new[k] = f"{float(old[k].split()[0]) + 1.0:.2f} USD"
    write_json(s / "tools" / "catalog" / f"{NEW_CATALOG_VERSION}.json", new)
    write_json(s / "tools" / "catalog" / "aliases.json", {"current": NEW_CATALOG_VERSION})
    man["catalog_new_version"] = NEW_CATALOG_VERSION

    # templates v2
    aliases = read_json(s / "templates" / "aliases.json")
    for tid in sorted(aliases["prod"]):
        tenant, kind = tid.split(".", 1)
        (s / "templates" / tid / "v2.txt").write_text(synth.template_text(tenant, kind, "v2"), encoding="utf-8")
        aliases["prod"][tid] = "v2"
    write_json(s / "templates" / "aliases.json", aliases)

    # corpus drift
    passages = read_jsonl(s / "corpus" / "v1" / "passages.jsonl")
    drift = corpus_drift(passages, seed)
    e20 = set(drift["edited"]["e20"])
    edits = {d["id"]: edit_passage(d["id"], d["text"], passages, seed) for d in passages if d["id"] in e20}
    dset = set(drift["deleted"])
    for lvl, edited in drift["edited"].items():
        eset = set(edited)
        rows = [{"id": d["id"], "text": edits[d["id"]] if d["id"] in eset else d["text"]}
                for d in passages if d["id"] not in dset]
        write_jsonl(s / "corpus" / f"v1-{lvl}" / "passages.jsonl", rows)
    write_json(s / "corpus" / "aliases.json", {"current": f"v1-{C.F_CORPUS_LEVEL}"})
    man["corpus"] = drift

    # model alias
    models = read_json(s / "models.json")
    models["aliases"].update(C.MODEL_ALIAS_FLOAT)
    write_json(s / "models.json", models)
    man["model_aliases"] = models["aliases"]
    write_json(man_path, man)
    return man


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--seed", type=int, default=20261114)
    ap.add_argument("--work-dir")
    a = ap.parse_args(argv)
    m = apply(a.run_dir, a.seed, work_dir=a.work_dir)
    print(f"[inject.stores] live rows changed {len(m['live_changed_keys'])}; corpus deleted {len(m['corpus']['deleted'])}")


if __name__ == "__main__":
    main()
