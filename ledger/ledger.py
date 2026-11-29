"""Append-only, hash-chained metadata store, one SQLite file per tenant.

    python3 -m ledger.ledger ingest --run-dir R --arm main --tier t0u
    python3 -m ledger.ledger verify --run-dir R --arm main --tier t0u

Tables:
  records(seq, request_id, payload_sha256, prev_hash, chain_hash)   UPDATE and DELETE rejected by triggers
  payloads(seq, payload)          UPDATE rejected; DELETE only for a tombstoned seq (metadata redaction)
  commitments(idx, start_seq, end_seq, merkle_root)                 UPDATE and DELETE rejected
  tombstones(id, record_seq, request_id, scope, reason, redacted_sha256)   UPDATE and DELETE rejected
  redacted(seq, payload)          redacted copy of an erased record's payload; UPDATE and DELETE rejected
chain_hash(seq) = SHA-256(prev_hash || seq as 8 bytes || payload_sha256), genesis prev = 32 zero bytes.
A Merkle root over the chain hashes of each block of MERKLE_EVERY records is stored in
`commitments` and appended to an external witness file (<tenant>.witness.jsonl), which
also receives the head chain hash whenever an ingest closes. verify() recomputes all of it.

Redaction: redact(ids, transform) tombstones each record with the SHA-256 of a
redacted payload, stores that payload in `redacted`, and deletes the original payload.
The records table, and so the chain and the Merkle commitments, keep the original payload
digest, so verify() still passes from the retained hashes; the redacted payload is checked
against the digest in its append-only tombstone. secure_delete is on and the file is
vacuumed after redaction, so the deleted bytes do not survive in free pages.
Every tombstone (with its redacted digest, if any) is also appended to the external witness
file, so verify() can tell a genuine redaction from an attacker who deletes a payload and
forges a tombstone, or rewrites a redacted payload together with its tombstone digest.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from common.constants import MERKLE_EVERY
from common.paths import RunPaths
from common.workdir import staged
from common.util import iter_jsonl, sha256_hex, wall_time, write_json, canonical_bytes

GENESIS = "00" * 32

SCHEMA = """
CREATE TABLE IF NOT EXISTS records(seq INTEGER PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
    payload_sha256 TEXT NOT NULL, prev_hash TEXT NOT NULL, chain_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS payloads(seq INTEGER PRIMARY KEY, payload BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS commitments(idx INTEGER PRIMARY KEY, start_seq INTEGER, end_seq INTEGER, merkle_root TEXT);
CREATE TABLE IF NOT EXISTS tombstones(id INTEGER PRIMARY KEY AUTOINCREMENT, record_seq INTEGER NOT NULL,
    request_id TEXT NOT NULL, scope TEXT NOT NULL, reason TEXT NOT NULL, redacted_sha256 TEXT);
CREATE TABLE IF NOT EXISTS redacted(seq INTEGER PRIMARY KEY, payload BLOB NOT NULL);
CREATE TRIGGER IF NOT EXISTS redacted_no_update BEFORE UPDATE ON redacted BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS redacted_no_delete BEFORE DELETE ON redacted BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS records_no_update BEFORE UPDATE ON records BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS records_no_delete BEFORE DELETE ON records BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS payloads_no_update BEFORE UPDATE ON payloads BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS payloads_delete_tombstoned BEFORE DELETE ON payloads
    WHEN NOT EXISTS (SELECT 1 FROM tombstones WHERE record_seq = OLD.seq)
    BEGIN SELECT RAISE(ABORT, 'payload delete needs a tombstone'); END;
CREATE TRIGGER IF NOT EXISTS commitments_no_update BEFORE UPDATE ON commitments BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS commitments_no_delete BEFORE DELETE ON commitments BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS tombstones_no_update BEFORE UPDATE ON tombstones BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS tombstones_no_delete BEFORE DELETE ON tombstones BEGIN SELECT RAISE(ABORT, 'append-only'); END;
"""
TRIGGERS = ["records_no_update", "records_no_delete", "payloads_no_update", "payloads_delete_tombstoned",
            "commitments_no_update", "commitments_no_delete", "tombstones_no_update", "tombstones_no_delete",
            "redacted_no_update", "redacted_no_delete"]


def chain(prev_hex: str, seq: int, payload_sha_hex: str) -> str:
    return sha256_hex(bytes.fromhex(prev_hex) + seq.to_bytes(8, "big") + bytes.fromhex(payload_sha_hex))


def merkle_root(leaves_hex: list[str]) -> str:
    level = [bytes.fromhex(sha256_hex(b"\x00" + bytes.fromhex(h))) for h in leaves_hex]
    if not level:
        return sha256_hex(b"")
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            if i + 1 < len(level):
                nxt.append(bytes.fromhex(sha256_hex(b"\x01" + level[i] + level[i + 1])))
            else:
                nxt.append(level[i])
        level = nxt
    return level[0].hex()


class Ledger:
    def __init__(self, db_path: str | Path, witness_path: str | Path | None = None, commit_every: int = MERKLE_EVERY):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.witness = Path(witness_path) if witness_path else self.path.with_suffix(".witness.jsonl")
        self.commit_every = commit_every
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self, write_head: bool = True) -> None:
        if write_head:
            n, head = self.head()
            if n:
                self._witness({"type": "head", "seq": n, "chain_hash": head})
        self.db.close()

    def head(self) -> tuple[int, str]:
        row = self.db.execute("SELECT seq, chain_hash FROM records ORDER BY seq DESC LIMIT 1").fetchone()
        return (row[0], row[1]) if row else (0, GENESIS)

    def has(self, request_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM records WHERE request_id=?", (request_id,)).fetchone() is not None

    def _witness(self, obj: dict) -> None:
        with self.witness.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, sort_keys=True) + "\n")

    def append(self, request_id: str, payload: bytes) -> int:
        n, prev = self.head()
        seq = n + 1
        psha = sha256_hex(payload)
        c = chain(prev, seq, psha)
        with self.db:
            self.db.execute("INSERT INTO records VALUES (?,?,?,?,?)", (seq, request_id, psha, prev, c))
            self.db.execute("INSERT INTO payloads VALUES (?,?)", (seq, payload))
            if seq % self.commit_every == 0:
                start = seq - self.commit_every + 1
                leaves = [r[0] for r in self.db.execute(
                    "SELECT chain_hash FROM records WHERE seq BETWEEN ? AND ? ORDER BY seq", (start, seq))]
                root = merkle_root(leaves)
                idx = seq // self.commit_every
                self.db.execute("INSERT INTO commitments VALUES (?,?,?,?)", (idx, start, seq, root))
                self._witness({"type": "merkle", "idx": idx, "start_seq": start, "end_seq": seq, "root": root})
        return seq

    def seqs_of(self, request_ids: set[str]) -> list[tuple[int, str]]:
        return [(s, r) for s, r in self.db.execute("SELECT seq, request_id FROM records ORDER BY seq") if r in request_ids]

    def tombstone(self, request_ids: set[str], scope: str, reason: str) -> int:
        rows = self.seqs_of(request_ids)
        with self.db:
            self.db.executemany("INSERT INTO tombstones(record_seq, request_id, scope, reason) VALUES (?,?,?,?)",
                                [(s, r, scope, reason) for s, r in rows])
        for s, _ in rows:
            self._witness({"type": "tombstone", "seq": s, "redacted_sha256": None})
        return len(rows)

    def redact(self, request_ids: set[str], transform=None, scope: str = "redaction",
               reason: str = "erasure") -> dict:
        """Replace the stored payload of each record by transform(payload) (or by nothing when
        transform is None). Records already tombstoned without a redaction may be redacted;
        the chain is untouched. Returns counts and bytes removed."""
        rows = self.seqs_of(request_ids)
        removed = 0
        witnessed = []
        with self.db:
            for s, rid in rows:
                old = self.db.execute("SELECT payload FROM payloads WHERE seq=?", (s,)).fetchone()
                if old is None:
                    continue
                new = transform(old[0]) if transform else None
                red = sha256_hex(new) if new is not None else None
                self.db.execute("INSERT INTO tombstones(record_seq, request_id, scope, reason, redacted_sha256) "
                                "VALUES (?,?,?,?,?)", (s, rid, scope, reason, red))
                witnessed.append({"type": "tombstone", "seq": s, "redacted_sha256": red})
                if new is not None:
                    self.db.execute("INSERT INTO redacted VALUES (?,?)", (s, new))
                self.db.execute("DELETE FROM payloads WHERE seq=?", (s,))
                removed += len(old[0]) - (len(new) if new is not None else 0)
        for w in witnessed:
            self._witness(w)
        self.db.execute("VACUUM")
        return {"records": len(rows), "bytes_removed": removed}

    def redacted_payload(self, request_id: str) -> bytes | None:
        r = self.db.execute("SELECT x.payload FROM records r JOIN redacted x ON x.seq=r.seq WHERE r.request_id=?",
                            (request_id,)).fetchone()
        return r[0] if r else None

    def payload(self, request_id: str) -> bytes | None:
        r = self.db.execute("SELECT p.payload FROM records r JOIN payloads p ON p.seq=r.seq WHERE r.request_id=?",
                            (request_id,)).fetchone()
        return r[0] if r else None

    def verify(self) -> dict:
        """Recompute payload digests, the chain, the Merkle roots (against the table and the
        external witness) and the head. Returns flagged seqs and blocks."""
        recs = self.db.execute("SELECT seq, request_id, payload_sha256, prev_hash, chain_hash FROM records ORDER BY seq").fetchall()
        payloads = dict(self.db.execute("SELECT seq, payload FROM payloads").fetchall())
        tomb = {r[0] for r in self.db.execute("SELECT record_seq FROM tombstones")}
        red_sha = {s: h for s, h in self.db.execute(
            "SELECT record_seq, redacted_sha256 FROM tombstones WHERE redacted_sha256 IS NOT NULL")}
        redacted = dict(self.db.execute("SELECT seq, payload FROM redacted").fetchall())
        witness = [json.loads(x) for x in self.witness.read_text().splitlines()] if self.witness.exists() else []
        # Tombstones as the external witness saw them: seq -> set of redacted digests (None for
        # a plain tombstone). Checked only for ledgers that have a witness file.
        w_tomb: dict[int, set] = {}
        for b in witness:
            if b["type"] == "tombstone":
                w_tomb.setdefault(b["seq"], set()).add(b["redacted_sha256"])
        bad, recomputed, prev = set(), [], GENESIS
        for k, (seq, _rid, psha, prv, ch) in enumerate(recs):
            if seq != k + 1:
                bad.add(seq)
            p = payloads.get(seq)
            if p is None:
                if seq not in tomb:
                    bad.add(seq)
                elif seq in red_sha and (seq not in redacted or sha256_hex(redacted[seq]) != red_sha[seq]):
                    bad.add(seq)
                elif witness and (seq not in w_tomb or red_sha.get(seq) not in w_tomb[seq]):
                    bad.add(seq)
            elif sha256_hex(p) != psha:
                bad.add(seq)
            if prv != prev:
                bad.add(seq)
            c = chain(prv, seq, psha)
            if c != ch:
                bad.add(seq)
            recomputed.append(c)
            prev = ch
        blocks = {(b["start_seq"], b["end_seq"], b["root"]) for b in witness if b["type"] == "merkle"}
        blocks |= {(s, e, r) for _, s, e, r in self.db.execute("SELECT * FROM commitments")}
        bad_blocks = set()
        for s, e, root in blocks:
            if e > len(recomputed) or merkle_root(recomputed[s - 1:e]) != root:
                bad_blocks.add((s, e))
        heads = [b for b in witness if b["type"] == "head"]
        head_bad = None
        if heads:
            h = heads[-1]
            if h["seq"] > len(recomputed) or recomputed[h["seq"] - 1] != h["chain_hash"]:
                last_full = max([e for _, e, _ in blocks if e <= h["seq"]], default=0)
                head_bad = (last_full + 1, h["seq"])
        ok = not bad and not bad_blocks and head_bad is None
        return {"ok": ok, "n": len(recs), "bad_seqs": sorted(bad), "bad_blocks": sorted(bad_blocks),
                "head_bad": head_bad, "tombstoned": len(tomb), "commitments": len(blocks)}


def implicates(result: dict, seq: int) -> bool:
    """Whether a verify() result flags the record at `seq` (directly, by block, or by head)."""
    if seq in result["bad_seqs"]:
        return True
    if any(s <= seq <= e for s, e in result["bad_blocks"]):
        return True
    hb = result["head_bad"]
    return bool(hb and hb[0] <= seq <= hb[1])


def ledger_path(paths: RunPaths, arm: str, tier: str, tenant: str) -> Path:
    return paths.ledger_dir(arm, tier) / f"{tenant}.sqlite"


def ingest(run_dir, arm: str, tier: str, commit_every: int = MERKLE_EVERY, work_dir=None) -> dict:
    """Append every record of records/<arm>/<tier>/ to its tenant's ledger, in shard and
    line order. Resumable: request ids already present are skipped. With work_dir
    SQLite runs on local disk and the ledger files are copied back."""
    rel = f"ledger/{arm}/{tier}"
    with staged(run_dir, work_dir, [f"records/{arm}/{tier}", rel], [rel]) as root:
        return _ingest(root, arm, tier, commit_every)


def _ingest(root, arm, tier, commit_every) -> dict:
    paths = RunPaths(root)
    ledgers: dict[str, Ledger] = {}
    n_new, t0 = 0, wall_time()
    for f in sorted(paths.records_dir(arm, tier).glob("*.jsonl")):
        for rec in iter_jsonl(f):
            tenant = rec["resource"]["lineage.tenant.id"]
            rid = rec["resource"]["lineage.request.id"]
            lg = ledgers.get(tenant)
            if lg is None:
                lg = ledgers[tenant] = Ledger(ledger_path(paths, arm, tier, tenant), commit_every=commit_every)
            if lg.has(rid):
                continue
            lg.append(rid, canonical_bytes(rec))
            n_new += 1
    t1 = wall_time()
    out = {"arm": arm, "tier": tier, "n_appends": n_new, "t_start": t0, "t_end": t1,
           "merkle_every": commit_every, "commitment_bytes": 32, "tenants": {}}
    for tenant, lg in sorted(ledgers.items()):
        n, _ = lg.head()
        lg.close()
        out["tenants"][tenant] = {"records": n, "db_bytes": lg.path.stat().st_size,
                                  "witness_bytes": lg.witness.stat().st_size if lg.witness.exists() else 0}
    write_json(paths.ledger_dir(arm, tier) / "ingest_cost.json", out)
    return out


def verify_all(run_dir, arm: str, tier: str, work_dir=None) -> dict:
    rel = f"ledger/{arm}/{tier}"
    with staged(run_dir, work_dir, [rel], []) as root:
        paths = RunPaths(root)
        res = {}
        for db in sorted(paths.ledger_dir(arm, tier).glob("*.sqlite")):
            lg = Ledger(db)
            res[db.stem] = lg.verify()
            lg.close(write_head=False)
        return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["ingest", "verify"])
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--tier", required=True)
    ap.add_argument("--work-dir")
    a = ap.parse_args(argv)
    out = (ingest(a.run_dir, a.arm, a.tier, work_dir=a.work_dir) if a.cmd == "ingest"
           else verify_all(a.run_dir, a.arm, a.tier, work_dir=a.work_dir))
    print(json.dumps(out, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
