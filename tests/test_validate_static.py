"""validate_all.py: its static checkers catch the errors they exist for, and the static section
passes."""
import hashlib
import subprocess
import sys
from pathlib import Path

import validate_all as V
from common import constants as K

HARNESS = Path(__file__).resolve().parents[1]


def test_threshold_checks_pass_on_the_frozen_plan():
    res = V.threshold_checks(V.plan_text(), K)
    assert len(res) >= 20 and all(ok for _, ok, _ in res), [n for n, ok, _ in res if not ok]


def test_threshold_checks_catch_a_changed_number():
    text = V.plan_text().replace("If `c_det` < 0.99", "If `c_det` < 0.98").replace("at most 4 KB", "at most 8 KB")
    bad = {n for n, ok, _ in V.threshold_checks(text, K) if not ok}
    assert any(n.startswith("P0_C_DET_MIN") for n in bad) and any(n.startswith("P2_T0_MEAN_MAX_BYTES") for n in bad)


def test_threshold_checks_catch_a_missing_rule_sentence():
    text = V.plan_text().replace("Cosine at least 0.90", "Cosine above some value")
    bad = {n for n, ok, v in V.threshold_checks(text, K) if not ok}
    assert any(n.startswith("OR_SEM_COSINE (") for n in bad)


def test_raw_reference_detector(tmp_path):
    f = tmp_path / "m.py"
    f.write_text('"""Never reads raw/."""\nfrom shim.capture import TOOL_DELAY_MS\n'
                 'def ok():\n    """docstring mentioning raw/ is fine"""\n    return 1\n')
    assert V.raw_references(f) == []
    f.write_text('from shim.capture import capture_shard\nimport os\n'
                 'def bad(paths):\n    open(paths.raw("main", "000", "spans"))\n'
                 '    return os.path.join("x", "raw/main")\n')
    hits = V.raw_references(f)
    assert any(".raw" in h for h in hits) and any("raw/main" in h for h in hits) and any("capture_shard" in h for h in hits)


def test_entrypoint_call_counter(tmp_path):
    f = tmp_path / "app.py"
    f.write_text("import modal\napp = modal.App('x')\n"
                 "@app.local_entrypoint()\ndef main():\n    a = driver.spawn(1)\n    b = other.remote(2)\n"
                 "@app.local_entrypoint()\ndef smoke():\n    driver.spawn(1)\n    driver.spawn(2)\n"
                 "@app.local_entrypoint()\ndef fetch():\n    for x in read.remote_gen(): pass\n"
                 "def helper():\n    driver.remote(3)\n")
    c = V.entrypoint_calls(f)
    assert c == {"main": {"spawn": 1, "remote": 1}, "smoke": {"spawn": 2, "remote": 0}, "fetch": {"spawn": 0, "remote": 1}}


def test_privacy_patterns(monkeypatch):
    # examples are assembled at run time so that this file itself passes the privacy scan
    assert V.privacy_hits("see /" + "home/someone/x and /" + "Users/other/y")
    assert V.privacy_hits("mail person" + "@" + "company.org")
    assert V.privacy_hits("orcid " + "-".join(["0000", "0002", "1825", "0097"]))
    assert V.privacy_hits("https://modal.com/" + "apps/some-workspace/main")
    assert not V.privacy_hits("a container path /root/harness and noreply@example.com")
    token = "zzqqtoken"
    monkeypatch.setattr(V, "DENY_TOKEN_SHA256", {hashlib.sha256(token.encode()).hexdigest()})
    assert V.name_token_hits(f"Written by {token.title()}.") and not V.name_token_hits("written by nobody")


def test_static_section_passes():
    r = subprocess.run([sys.executable, "validate_all.py", "--section", "static"], cwd=HARNESS,
                       capture_output=True, text=True, timeout=300)
    fails = [x for x in r.stdout.splitlines() if x.strip().startswith("[FAIL]")]
    assert not fails, fails
    assert r.stdout.strip().splitlines()[-1].startswith("ALL ")
