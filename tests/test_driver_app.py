"""modal_app/app.py without Modal: a stub `modal` module (Image, App, Volume, Retries and
FunctionCall return inert objects) lets the file be imported, then:

- static check: every launch entrypoint holds exactly one `.spawn(` and no `.remote(`;
  fetch and status hold exactly one remote call and no `.spawn(`; plan holds none;
- the worker functions match plan.FUNCTIONS (GPU strings, max_containers, retries);
- image, volumes and the ignore list are as modal_app/README.md states;
- the entrypoints spawn the driver with the right arguments, and fetch writes the files a
  read-side generator streams, in chunks, under runs/<run_id>/.
No network, no GPU."""
import ast
import importlib
import json
import re
import sys
import types
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
APP = HARNESS / "modal_app" / "app.py"
sys.path.insert(0, str(HARNESS / "modal_app"))

import plan as P  # noqa: E402

LAUNCH = {"smoke", "main"}
READ = {"fetch", "status"}
LOCAL_ONLY = {"plan"}


# ------------------------------------------------------------------ the stub
class _Chain:
    """Image stand-in: every builder method records its call and returns self."""

    def __init__(self, calls):
        self.calls = calls

    def __getattr__(self, name):
        def f(*a, **kw):
            self.calls.append((name, a, kw))
            return self
        return f


class _Fn:
    def __init__(self, fn, kw):
        self.fn, self.kw = fn, kw
        self.spawned = []
        self.gen_source = None

    def local(self, *a, **kw):
        return self.fn(*a, **kw)

    def spawn(self, *a, **kw):
        self.spawned.append((a, kw))
        return types.SimpleNamespace(object_id=f"fc-{len(self.spawned)}", get=lambda timeout=None: {"status": "complete"})

    def remote(self, *a, **kw):
        return self.fn(*a, **kw)

    def remote_gen(self, *a, **kw):
        yield from self.fn(*a, **kw)


class _App:
    def __init__(self, name, image=None):
        self.name, self.image = name, image
        self.functions, self.entrypoints = {}, {}

    def function(self, **kw):
        def deco(fn):
            f = _Fn(fn, kw)
            self.functions[fn.__name__] = f
            return f
        return deco

    def local_entrypoint(self, **kw):
        def deco(fn):
            self.entrypoints[fn.__name__] = fn
            return fn
        return deco


def make_stub():
    m = types.ModuleType("modal")
    m.image_calls = []

    def debian_slim(**kw):
        m.image_calls.append(("debian_slim", (), kw))
        return _Chain(m.image_calls)
    m.Image = types.SimpleNamespace(debian_slim=debian_slim)
    m.App = _App
    m.volumes = {}

    def from_name(name, **kw):
        v = types.SimpleNamespace(name=name, kw=kw, commit=lambda: None, reload=lambda: None)
        m.volumes[name] = v
        return v
    m.Volume = types.SimpleNamespace(from_name=from_name)
    m.Retries = lambda **kw: types.SimpleNamespace(kind="retries", **kw)
    m.FunctionCall = types.SimpleNamespace(from_id=lambda cid: None)
    m.is_local = lambda: True
    return m


@pytest.fixture
def app(monkeypatch):
    stub = make_stub()
    monkeypatch.setitem(sys.modules, "modal", stub)
    sys.modules.pop("app", None)
    mod = importlib.import_module("app")
    yield mod
    sys.modules.pop("app", None)


# ------------------------------------------------------------------ static checks (no import)
def entrypoint_sources() -> dict[str, str]:
    src = APP.read_text(encoding="utf-8")
    tree = ast.parse(src)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for d in node.decorator_list:
                if isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "local_entrypoint":
                    out[node.name] = ast.get_source_segment(src, node)
    return out


def test_entrypoints_make_exactly_one_remote_call():
    eps = entrypoint_sources()
    assert set(eps) == LAUNCH | READ | LOCAL_ONLY, sorted(eps)
    for name, body in eps.items():
        spawn = body.count(".spawn(")
        remote = body.count(".remote(")
        gen = body.count(".remote_gen(")
        if name in LAUNCH:
            assert (spawn, remote, gen) == (1, 0, 0), name
            assert "driver.spawn(" in body, name
        elif name in READ:
            assert spawn == 0 and remote + gen == 1, name
        else:
            assert (spawn, remote, gen) == (0, 0, 0), name
        assert ".map(" not in body and ".starmap(" not in body and ".for_each(" not in body, name


def test_no_remote_call_outside_functions():
    """Module-level code (run at import, locally and in every container) calls nothing remote."""
    src = APP.read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue                                     # the module docstring
        seg = ast.get_source_segment(src, node) or ""
        for call in (".spawn(", ".remote(", ".remote_gen(", ".get("):
            assert call not in seg, seg[:80]


def test_files_are_free_of_em_dashes_and_home_paths():
    for f in sorted((HARNESS / "modal_app").glob("*")) + sorted((HARNESS / "tests").glob("test_driver_*.py")):
        if f.is_file() and f.suffix in (".py", ".md"):
            t = f.read_text(encoding="utf-8")
            assert chr(0x2014) not in t, f.name
            assert not re.search(r"/(home|Users)/[A-Za-z]", t), f.name


# ------------------------------------------------------------------ the imported app
def test_workers_match_the_plan(app):
    stub = sys.modules["modal"]
    fns = app.app.functions
    assert set(app.WORKERS) == set(P.FUNCTIONS)
    for name, cfg in P.FUNCTIONS.items():
        kw = fns[name].kw
        assert kw.get("gpu") == cfg["modal_gpu"], name         # None for the CPU function
        assert kw["max_containers"] == cfg["max_containers"], name
        assert kw["retries"].kind == "retries" and kw["retries"].max_retries >= 1, name
        assert kw["timeout"] == app.TIMEOUTS[name]
        assert "/results" in kw["volumes"]
        if cfg["gpu"]:
            assert kw["volumes"]["/root/.cache/huggingface"].name == "hf-cache"
            # A10 D6: H100 work asks for "H100!" (no automatic substitution); L4 as the probe wrote it
            assert kw["gpu"] == ("H100!" if cfg["gpu"] == "H100" else cfg["gpu"]), name
            assert cfg["gpu"] in ("L4", "H100")
    gpu_total = {stage: sum(fns[f].kw["max_containers"] for f in fs) for stage, fs in P.STAGE_FUNCTIONS.items()}
    assert all(v <= 10 for v in gpu_total.values()), gpu_total
    for name in ("driver", "read_status", "read_files"):
        assert "gpu" not in fns[name].kw, name                 # CPU functions
    assert fns["driver"].kw["timeout"] >= 6 * 3600
    assert stub.volumes["lineage-results"].kw.get("create_if_missing") is True


def test_image_and_ignore_list(app):
    calls = sys.modules["modal"].image_calls
    names = [c[0] for c in calls]
    assert names[0] == "debian_slim" and calls[0][2] == {"python_version": "3.11"}
    pkgs = [p for c in calls if c[0] == "pip_install" for p in c[1]]
    assert "vllm==0.33.0" in pkgs
    for p in ("sentence-transformers", "datasets", "huggingface_hub", "cryptography", "numpy"):
        assert p in pkgs, p
    add = [c for c in calls if c[0] == "add_local_dir"]
    assert len(add) == 1 and names[-1] == "add_local_dir"      # local files go last
    assert Path(add[0][1][0]) == HARNESS and add[0][1][1] == "/root/harness"
    ign = add[0][2]["ignore"]
    for pat in ("runs", "tests", "**/__pycache__"):
        assert pat in ign, pat
    # The static Go binary travels with the harness directory into the image
    import fnmatch
    rel = "processor/go/bin/lineage-file-linux-amd64"
    assert (HARNESS / rel).is_file()
    assert not any(fnmatch.fnmatch(rel, pat) or rel.startswith(pat.rstrip("*/") + "/") for pat in ign
                   if not pat.startswith("**")), ign


def test_launch_entrypoints_spawn_the_driver(app, capsys):
    d = app.app.functions["driver"]
    app.smoke()
    app.main()
    app.main(run_id="main_2026-11-15_000000")
    (a1, _), (a2, _), (a3, _) = d.spawned
    assert a1[0].startswith("smoke_") and a1[1:] == (True, False)
    assert a2[0].startswith("main_") and a2[1:] == (False, False)
    assert a3 == ("main_2026-11-15_000000", False, True)
    with pytest.raises(SystemExit):
        app.main(run_id="../etc")
    assert len(d.spawned) == 3
    out = capsys.readouterr().out
    assert "modal app stop" in out and "--run-id" in out


def test_driver_refuses_without_writing(app, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "VOL_ROOT", tmp_path)
    drv = app.app.functions["driver"]
    assert drv.local("../x", False)["status"] == "refused"
    r = drv.local("main_missing", False, True)
    assert r["status"] == "refused" and "no run" in r["reason"]
    assert list(tmp_path.iterdir()) == []


def test_fetch_and_status_read_the_volume(app, tmp_path, monkeypatch, capsys):
    vol, runs = tmp_path / "vol", tmp_path / "runs"
    run = vol / "main_x"
    (run / "_driver" / "done").mkdir(parents=True)
    (run / "_driver" / "run.json").write_text(json.dumps({"t_start": 1, "smoke": False, "sessions": 1,
                                                          "state": "ended", "status": "complete"}))
    (run / "_driver" / "journal.jsonl").write_text(json.dumps({"event": "run_start", "t_start": 0}) + "\n")
    (run / "_driver" / "plan.json").write_text(json.dumps({"estimated": False, "jobs": [], "estimate": {}}))
    (run / "scores").mkdir()
    big = bytes(range(256)) * 50
    (run / "scores" / "main.csv").write_bytes(big)
    (run / "scores" / "empty.csv").write_bytes(b"")
    (run / "scores" / "summary.txt").write_text("SUMMARY TABLE\n")
    (run / "keys").mkdir()
    (run / "keys" / "A.key").write_bytes(b"secret")
    (run / "content" / "A").mkdir(parents=True)
    (run / "content" / "A" / "x.bin").write_bytes(b"blob")
    monkeypatch.setattr(app, "VOL_ROOT", vol)
    monkeypatch.setattr(app, "RUNS_DIR", runs)
    monkeypatch.setattr(app, "CHUNK", 1000)                  # forces several chunks
    app.fetch()                                              # latest run
    got = runs / "main_x"
    assert (got / "scores" / "main.csv").read_bytes() == big
    assert (got / "scores" / "empty.csv").read_bytes() == b""
    assert (got / "_driver" / "journal.jsonl").exists()
    assert not (got / "keys").exists() and not (got / "content").exists()
    out = capsys.readouterr().out
    assert "SUMMARY TABLE" in out
    app.status(run_id="main_x")
    out = capsys.readouterr().out
    assert "run main_x" in out and "jobs done" in out
    app.fetch(run_id="nope")
    assert "no run" in capsys.readouterr().out


def test_plan_entrypoint_is_local(app, capsys):
    app.plan(smoke=True)
    out = capsys.readouterr().out
    assert "PLAN smoke" in out and "ESTIMATE" in out
    assert all(not f.spawned for f in app.app.functions.values())


def test_single_use_functions_a11(app):
    """A11 (D3, D7): default-mode and P0 group functions shut their containers down after one input."""
    fns = app.app.functions
    for name, cfg in P.FUNCTIONS.items():
        kw = fns[name].kw
        if cfg.get("single_use"):
            assert kw.get("single_use_containers") is True or kw.get("max_inputs") == 1, name
        else:
            assert "single_use_containers" not in kw and "max_inputs" not in kw, name
    assert {n for n, c in P.FUNCTIONS.items() if c.get("single_use")} == {
        "cap_h100_a", "cap_h100_b", "cap_h100_c", "cap_h100_dflt", "rep_h100_dflt"}
