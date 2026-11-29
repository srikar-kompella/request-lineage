"""ShardWriter: committed prefix kept, uncommitted and torn lines dropped."""
from common.ckpt import ShardWriter


def test_resume_drops_uncommitted_block_and_torn_line(tmp_path):
    a, done = tmp_path / "a.jsonl", tmp_path / "a.done"
    with ShardWriter({"a": a}, done) as w:
        w.write("r1", {"a": [{"request_id": "r1", "x": 1}, {"request_id": "r1", "x": 2}]})
        w.write("r2", {"a": [{"request_id": "r2", "x": 1}]})
    good = a.read_bytes()
    with a.open("a") as fh:   # a complete but uncommitted block, then a torn line
        fh.write('{"request_id":"r3","x":1}\n{"request_id":"r3","x"')
    with done.open("a") as fh:
        fh.write("r3")         # torn commit line: not a commit
    w = ShardWriter({"a": a}, done)
    assert w.completed == {"r1", "r2"}
    assert a.read_bytes() == good
    w.write("r3", {"a": [{"request_id": "r3", "x": 9}]})
    w.close()
    assert a.read_text().splitlines()[-1] == '{"request_id":"r3","x":9}'


def test_missing_done_means_nothing_committed(tmp_path):
    a = tmp_path / "a.jsonl"
    a.write_text('{"request_id":"r1"}\n')
    w = ShardWriter({"a": a}, tmp_path / "a.done")
    assert w.completed == set() and a.read_text() == ""
    w.close()
