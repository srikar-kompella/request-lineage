"""Rebuild the corpus embeddings of a run's pinned stores from the passages.

    python3 tools/rebuild_embeddings.py --run-dir RUN [--version v1] [--stores stores] [--embedder bge|hash]

The data archive holds the corpus passages (stores/corpus/v1/passages.jsonl) but not the embedding
matrix, a 154 MB file that is a function of the passages and the pinned embedder. This tool writes

    RUN/<stores>/corpus/<version>/embeddings.npy        float32, one row per passage, in passage-file order
    RUN/<stores>/corpus/<version>/embedding_ids.json    the passage ids in the same order

the way `workload.build.write_stores` does: passages sorted by id, embedded as passages (no query
prefix), normalised. The embedder is the one named in RUN/<stores>/corpus/manifest.json and must
equal the pin in common/constants.py.

`--embedder bge` (default) needs `sentence-transformers` and the pinned model from the Hugging
Face Hub. `--embedder hash` uses the local stand-in of the mock pipeline and is only for runs
built with `--tiny`.

Floating-point results of a neural embedder can differ in the last bits between hardware and
library versions, so the rebuilt matrix is not guaranteed to be byte-identical to the original
run's. Embeddings are used at capture time only, to choose the three passages of a retrieval
request. The ids of the passages each request retrieved are in the raw spans and in the records,
and no table, score or replay of the published run reads the embedding matrix.
An existing embeddings.npy is never overwritten: the tool stops if one is present.
"""
import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--stores", default="stores", help="stores directory inside the run (default: stores)")
    ap.add_argument("--version", default="v1")
    ap.add_argument("--embedder", choices=["bge", "hash"], default="bge")
    a = ap.parse_args(argv)
    import numpy as np
    from common import constants as C
    from shim.retrieval import BgeEmbedder, HashEmbedder

    d = os.path.join(os.path.abspath(a.run_dir), a.stores, "corpus", a.version)
    out = os.path.join(d, "embeddings.npy")
    if os.path.exists(out):
        print(f"{out} exists; nothing written")
        return 2
    passages = []
    with open(os.path.join(d, "passages.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                passages.append(json.loads(line))
    passages.sort(key=lambda p: p["id"])
    manifest_path = os.path.join(os.path.dirname(d), "manifest.json")
    manifest = json.load(open(manifest_path, encoding="utf-8")) if os.path.exists(manifest_path) else {}
    if a.embedder == "bge":
        repo, rev = C.EMBEDDER_RETRIEVAL
        if manifest and (manifest.get("embedder"), manifest.get("embedder_revision")) != (repo, rev):
            print(f"the stores name embedder {manifest.get('embedder')}@{manifest.get('embedder_revision')}, "
                  f"the pin is {repo}@{rev}; nothing written")
            return 2
        emb = BgeEmbedder(repo, rev)
    else:
        emb = HashEmbedder()
    matrix = emb.embed([p["text"] for p in passages], is_query=False)
    np.save(out, np.asarray(matrix, dtype=np.float32))
    with open(os.path.join(d, "embedding_ids.json"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps([p["id"] for p in passages]))
    print(f"wrote {out}: {len(passages)} passages, shape {tuple(np.asarray(matrix).shape)}, embedder {emb.name}@{emb.revision}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
