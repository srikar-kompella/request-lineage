import random
import shutil
import sqlite3

import pytest

from inject.records import KINDS, apply_edit
from ledger.ledger import Ledger, implicates, merkle_root


def _fill(path, n, every=10):
    lg = Ledger(path, commit_every=every)
    for i in range(n):
        lg.append(f"r{i:03d}", ('{"i":%d,"s":"text value"}' % i).encode())
    return lg


def test_append_only_triggers(tmp_path):
    lg = _fill(tmp_path / "a.sqlite", 5, every=2)
    lg.tombstone({"r001"}, "user:u1", "erasure")
    for sql in ("UPDATE records SET request_id='x' WHERE seq=1", "DELETE FROM records WHERE seq=1",
                "UPDATE payloads SET payload=x'00' WHERE seq=1", "DELETE FROM payloads WHERE seq=1",
                "DELETE FROM commitments", "UPDATE tombstones SET scope='x'"):
        with pytest.raises(sqlite3.IntegrityError):
            lg.db.execute(sql)
    lg.close()


def test_merkle_every_n_and_witness(tmp_path):
    lg = _fill(tmp_path / "a.sqlite", 25, every=10)
    assert lg.db.execute("SELECT count(*) FROM commitments").fetchone()[0] == 2
    leaves = [r[0] for r in lg.db.execute("SELECT chain_hash FROM records WHERE seq<=10 ORDER BY seq")]
    assert lg.db.execute("SELECT merkle_root FROM commitments WHERE idx=1").fetchone()[0] == merkle_root(leaves)
    lg.close()
    lg = Ledger(tmp_path / "a.sqlite", commit_every=10)
    assert lg.verify()["ok"]
    lg.close(write_head=False)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("seq", [3, 15, 24])   # inside a committed block, and in the uncommitted tail
def test_every_edit_kind_is_detected(tmp_path, kind, seq):
    src = tmp_path / "a.sqlite"
    _fill(src, 25, every=10).close()
    work = tmp_path / "w.sqlite"
    shutil.copy(src, work)
    shutil.copy(src.with_suffix(".witness.jsonl"), work.with_suffix(".witness.jsonl"))
    apply_edit(work, seq, kind, random.Random(1))
    lg = Ledger(work)
    res = lg.verify()
    lg.close(write_head=False)
    assert not res["ok"] and implicates(res, seq)


def test_tombstone_and_redaction_keep_the_chain_verifying(tmp_path):
    lg = _fill(tmp_path / "a.sqlite", 12, every=10)
    with pytest.raises(sqlite3.IntegrityError):
        lg.db.execute("DELETE FROM payloads WHERE seq=5")      # delete without a tombstone
    assert lg.tombstone({"r005"}, "tenant:B", "erasure") == 1
    r = lg.redact({"r004"}, lambda p: p.replace(b"text value", b"x"), "user:u1")
    assert r == {"records": 1, "bytes_removed": len(b"text value") - 1}
    assert lg.payload("r004") is None and lg.redacted_payload("r004") == b'{"i":4,"s":"x"}'
    res = lg.verify()
    assert res["ok"] and res["tombstoned"] == 2
    lg.close()
    raw = (tmp_path / "a.sqlite").read_bytes()
    assert raw.count(b'{"i":4,"s":"text value"}') == 0          # secure_delete + VACUUM


def test_redacted_payload_edit_and_other_edits_still_detected(tmp_path):
    src = tmp_path / "a.sqlite"
    lg = _fill(src, 25, every=10)
    lg.redact({"r010"}, lambda p: b"{}", "user:u1")
    lg.close()
    for target, edit in ((11, "redacted"), (3, "payload+digest"), (20, "payload+chain")):
        work = tmp_path / f"w{target}.sqlite"
        shutil.copy(src, work)
        shutil.copy(src.with_suffix(".witness.jsonl"), work.with_suffix(".witness.jsonl"))
        if edit == "redacted":
            db = sqlite3.connect(work)
            db.execute("DROP TRIGGER redacted_no_update")
            db.execute("UPDATE redacted SET payload=x'7b2278223a317d' WHERE seq=?", (target,))
            db.commit()
            db.close()
        else:
            apply_edit(work, target, edit, random.Random(2))
        w = Ledger(work)
        res = w.verify()
        w.close(write_head=False)
        assert not res["ok"] and implicates(res, target), edit
