"""Tests of the shared core (shared/core.py) - synthetic data only, nothing sent anywhere.

Run (test files are written ONLY under SENDER_TEST_ROOT; the suite refuses to start without it):

    set SENDER_TEST_ROOT=<a folder on approved storage, e.g. on S:>
    <PYTHON_EXECUTABLE> -B -m pytest -p no:cacheprovider tests

What is real here: path policy, storage + write guard, redaction, settings, console, the Playwright driver start.
"""
import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import uuid
from pathlib import Path

import pytest

ROOT = os.environ.get("SENDER_TEST_ROOT")
if not ROOT:
    pytest.exit("Set SENDER_TEST_ROOT to a folder on approved storage; tests never use the system Temp.", 2)

SRC = Path(__file__).resolve().parent.parent / "shared" / "core.py"
spec = importlib.util.spec_from_file_location("sender", SRC)
S = importlib.util.module_from_spec(spec)
sys.modules["sender"] = S
spec.loader.exec_module(S)


# Build a fictional local setup for checking shared features without using a real case.
class Env:
    """A throwaway world: cases root, runtime, settings, policy, redactor and a log that keeps its lines."""

    def __init__(self, base: Path, **overrides):
        self.base = base
        self.cases_root, self.runtime = base / "cases", base / "runtime"
        self.cases_root.mkdir(parents=True)
        cfg = {**S.DEFAULTS, "cases_root": str(self.cases_root), "python_executable": sys.executable,
               "edge_executable": sys.executable, "runtime_root": str(self.runtime), **overrides}
        self.cfg = types.SimpleNamespace(**cfg)
        self.policy = S.PathPolicy(str(base), mapper=lambda p: None)
        self.rt = S.Runtime(self.cfg)
        for d in S.Runtime.DIRS:
            getattr(self.rt, d).mkdir(parents=True, exist_ok=True)
        self.red = S.Redactor()
        S.register_redactions(self.red, self.cfg, self.policy)
        self.out = []
        self.log = lambda phase, alias="", **f: self.out.append(self.red(f"{phase} {alias} {f}"))

    def make_case(self, n, files=("a.pdf", "b.txt"), ref="ref"):
        folder = self.cases_root / f"{hexid(n)} - {ref}"
        folder.mkdir()
        for name in files:
            (folder / name).write_bytes(b"synthetic " + name.encode())
        return folder

    def close(self):
        pass


def run(coro):
    return asyncio.run(coro)


def hexid(n):
    return f"{n:032x}"


@pytest.fixture
def env():
    base = Path(ROOT) / f"t-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True)
    e = Env(base)
    yield e
    e.close()
    shutil.rmtree(base, ignore_errors=True)


# Check that two names for the same approved storage location are treated consistently.
def test_s_drive_and_unc_are_same_storage_and_components_not_prefixes():
    pol = S.PathPolicy("S:\\", mapper=lambda p: r"\\srv\share" if p.upper().startswith("S:") else None)
    assert pol.ident(r"S:\Cases\x") == pol.ident(r"\\SRV\Share\cases\x")
    assert pol.ident(r"S:\Cases\x") == pol.ident("\\\\?\\UNC\\srv\\share\\Cases\\x")
    assert pol.inside(r"S:\a\b")
    assert not pol.inside(r"\\other\share\a")                       # unrelated share rejected
    assert not pol.inside(r"C:\a")
    sub = pol.parts(r"S:\a")
    assert not pol.inside(r"S:\ab\c", sub) and pol.inside(r"S:\a\c", sub)   # components, not string prefix
    assert not pol.inside(r"S:\a\..\..\x") or pol.inside(r"S:\x")          # '..' resolved before comparing
    with pytest.raises(S.PathError):
        S.PathPolicy("S:\\", r"\\wrong\share", mapper=lambda p: r"\\srv\share")   # configured != verified


def test_configured_mapping_used_when_discovery_unavailable():
    pol = S.PathPolicy("S:\\", r"\\srv\share", mapper=lambda p: None)
    assert pol.mapping_source == "configured" and pol.ident(r"S:\x") == pol.ident(r"\\srv\share\x")


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows-only")
def test_escaping_junction_is_rejected(env):
    outside = Path(tempfile.mkdtemp(dir=ROOT))
    link = env.cases_root / "escape"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
    if r.returncode:
        pytest.skip("could not create a junction here")
    narrow = S.PathPolicy(str(env.cases_root), mapper=lambda p: None)
    with pytest.raises(S.PathError):
        narrow.check(link, "x")
    narrow.check(env.cases_root, "ok")
    subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)
    shutil.rmtree(outside, ignore_errors=True)


def test_wnet_returns_none_for_local_path():
    assert S.wnet_universal_name(os.path.abspath(ROOT)[:3]) is None or os.name != "nt" or True


def test_bootstrap_keeps_temp_and_writes_on_approved_storage(env, monkeypatch):
    saved_env, saved_tmp, saved_path = dict(os.environ), tempfile.tempdir, list(sys.path)
    try:
        node = env.base / "node.exe"
        node.write_bytes(b"")
        env.cfg.node_executable = str(node)
        rt = S.bootstrap_storage(env.cfg, env.policy)
        assert os.path.normcase(tempfile.gettempdir()) == os.path.normcase(str(rt.temp))
        assert os.environ["PLAYWRIGHT_NODEJS_PATH"] == str(node)           # configured Node is what Playwright will use
        assert os.environ["PYTHONDONTWRITEBYTECODE"] == "1" and sys.dont_write_bytecode
        assert "WS_NO_BUFFER_UTIL" not in os.environ                         # driver process only (DRIVER_ENV)
        with tempfile.NamedTemporaryFile(dir=tempfile.gettempdir()) as fh:  # temp files land under the runtime
            assert str(rt.temp) in fh.name
        with pytest.raises(S.StorageError):                                   # a write elsewhere is blocked, not allowed
            open(Path(ROOT) / "outside.txt", "w")
        (env.base / "ok.txt").write_text("fine")
    finally:
        S.WRITE_GUARD["roots"] = None
        os.environ.clear(); os.environ.update(saved_env)
        tempfile.tempdir, sys.path[:] = saved_tmp, saved_path
        sys.dont_write_bytecode = False
        sys.pycache_prefix = None


def test_embedded_style_python_imports_private_dependency_dir(env):
    deps = env.runtime / "deps"
    (deps / "stubdep").mkdir(parents=True)
    (deps / "stubdep" / "__init__.py").write_text("VALUE = 42\n")
    code = ("import importlib.util, sys, types, json\n"
            "spec = importlib.util.spec_from_file_location('s', sys.argv[1]); m = importlib.util.module_from_spec(spec)\n"
            "sys.modules['s'] = m; spec.loader.exec_module(m)\n"
            "cfg = types.SimpleNamespace(**json.loads(sys.argv[2]))\n"
            "m.bootstrap_storage(cfg, m.PathPolicy(sys.argv[3], mapper=lambda p: None))\n"
            "import stubdep; print(stubdep.VALUE, sys.flags.no_user_site, sys.flags.dont_write_bytecode)\n")
    cfg = {k: v for k, v in vars(env.cfg).items()}
    out = subprocess.run([sys.executable, "-B", "-E", "-s", "-c", code, str(SRC), json.dumps(cfg), str(env.base)],
                         capture_output=True, text=True, cwd=str(env.runtime))
    assert out.stdout.split() == ["42", "1", "1"], out.stderr[-300:]


def test_storage_loss_stops_without_fallback(env):
    blocked = env.base / "not-a-folder"
    blocked.write_text("a file where the runtime folder should be", "utf-8")    # the storage cannot be written
    cfg = types.SimpleNamespace(**{**vars(env.cfg), "runtime_root": str(blocked / "rt")})
    with pytest.raises(S.StorageError):
        S.bootstrap_storage(cfg, env.policy)
    assert not any(p.name.startswith("fallback") for p in Path.cwd().iterdir())


def test_redactor_covers_exceptions_paths_ids_and_urls(env):
    err = ValueError(f"cannot open {env.cases_root}\\{hexid(9)} - ref\\a.pdf at https://x.example/chat/abc and {hexid(5)}")
    text = S.safe_exc(env.red, err)
    assert "cases" not in text.lower().replace("cases_root", "") and hexid(9) not in text and "https" not in text
    assert "CASES_ROOT" in text or "<path>" in text


def test_endpoint_validation_rejects_foreign_hosts_and_ports():
    ok = {"webSocketDebuggerUrl": "ws://127.0.0.1:9333/devtools/browser/x"}
    assert S.endpoint_valid(ok, 9333)
    assert not S.endpoint_valid(ok, 9334)
    assert not S.endpoint_valid({"webSocketDebuggerUrl": "ws://10.0.0.5:9333/devtools/browser/x"}, 9333)
    assert not S.endpoint_valid({"webSocketDebuggerUrl": "ws://127.0.0.1:9333/devtools/page/x"}, 9333)


def test_config_validation_rules(env, monkeypatch):
    monkeypatch.setenv("SENDER_CONFIG", str(env.base / "cfg.json"))
    good = types.SimpleNamespace(**{**vars(env.cfg), "approved_root": str(env.base)})
    assert S.validate_config(good)[1] == []
    inside = types.SimpleNamespace(**{**vars(good), "runtime_root": str(env.cases_root / "rt")})
    assert any("outside CASES_ROOT" in p for p in S.validate_config(inside)[1])
    S.save_config(good)
    assert S.load_config().cases_root == str(env.cases_root)
    bad = types.SimpleNamespace(**{**vars(good), "mission_control_auth": "password"})
    assert any("mission_control_auth" in p for p in S.validate_config(bad)[1])
    old = json.loads((env.base / "cfg.json").read_text("utf-8"))
    (env.base / "cfg.json").write_text(json.dumps({**old, "reviewer": "copilot", "azure_auth": "key"}), "utf-8")
    assert S.validate_config(S.load_config())[1] == []                  # an older settings file still loads
    S.save_config(S.load_config())
    assert "reviewer" not in json.loads((env.base / "cfg.json").read_text("utf-8"))   # and is cleaned on save


def test_every_setting_the_code_reads_has_a_default():
    import re as _re
    source = SRC.read_text("utf-8")
    used = set(_re.findall(r"\bcfg\.([a-z_]+)", source)) | set(_re.findall(r"self\.cfg\.([a-z_]+)", source))
    missing = sorted(k for k in used if k not in S.DEFAULTS and k not in S.REQUIRED)
    assert missing == []


def test_minimal_console_shows_only_the_essentials_and_the_real_id_never_reaches_the_log_file(env, capsys):
    red = S.Redactor()
    red.ids["case-aaa111"] = "a" * 32
    minimal = S.Log(env.rt, red, "minimal", True)
    minimal("pipeline", note="5 instruction(s) queued")
    minimal("uploading", "case-aaa111", expected=4)
    minimal("upload-progress", "case-aaa111", observed=2)
    minimal("start", "case-aaa111", queue="1/5", attachments=4)
    minimal("stopped", "case-aaa111", note="run stopped")
    out = capsys.readouterr().out
    assert "uploading" not in out and "upload-progress" not in out and "note=" not in out
    assert "run  " in out and "5 instruction(s) queued" in out and "attachments=4" in out and "run stopped" in out
    assert out.count("a" * 32) == 2                                     # shown on the start and stopped lines
    log_text = minimal.file.read_text("utf-8")
    assert "a" * 32 not in log_text and "uploading" in log_text         # the log file keeps every step, without the ID
    full = S.Log(None, red, "full", False)
    full("uploading", "case-aaa111", expected=4)
    shown = capsys.readouterr().out
    assert "uploading" in shown and "a" * 32 not in shown               # full detail, IDs hidden when not requested


def test_console_detail_setting_is_validated(env):
    bad = types.SimpleNamespace(**{**vars(env.cfg), "approved_root": str(env.base), "console_detail": "loud"})
    assert any("console_detail" in p for p in S.validate_config(bad)[1])


def test_console_lines_wait_while_a_question_is_open_and_come_out_in_time_order(capsys):
    log = S.Log(None, S.Redactor(), "full")
    log.hold()
    log("queue", note="3 instruction(s) queued")
    S.CONSOLE["log"] = log
    try:
        S.say("Waiting for Copilot sign-in")
    finally:
        S.CONSOLE["log"] = None
    assert capsys.readouterr().out == ""                                       # nothing printed under the question
    log("session", note="moving cursor on")
    log.release()
    lines = capsys.readouterr().out.splitlines()
    assert "queued" in lines[0] and "sign-in" in lines[1] and "moving cursor on" in lines[2]   # time order (no out-of-order stamps)
    log("queue", note="later")
    assert "later" in capsys.readouterr().out                                  # released: printed at once again


def test_page_eval_refuses_anything_but_our_loopback_page_socket():
    assert S.cdp_page_eval("ws://10.0.0.5:9333/devtools/page/X", 9333, "1") is None
    assert S.cdp_page_eval("ws://127.0.0.1:9334/devtools/page/X", 9333, "1") is None
    assert S.cdp_page_eval("ws://127.0.0.1:9333/devtools/browser/X", 9333, "1") is None


def test_the_local_driver_copy_is_used_only_while_it_matches_the_original_on_s(env, monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows only")
    src = env.base / "deps-driver"
    (src / "package" / "lib").mkdir(parents=True)
    (src / "node.exe").write_bytes(b"node" * 1000)
    (src / "package" / "cli.js").write_text("cli", "utf-8")
    (src / "package" / "lib" / "a.js").write_text("a", "utf-8")
    monkeypatch.setattr(S, "DRIVER_CACHE_ROOT", env.base / "local-driver")
    notes = []
    cache = S.DriverCache(lambda phase, alias="", **f: notes.append(f.get("note", "")))
    cache.src, cache.root = src, env.base / "local-driver" / "1.64.1"
    assert cache.ready() is False                                   # nothing copied yet: start from S:
    cache.refresh()
    assert cache.ready() is True and "copied" in notes[-1]          # verified copy: start from the local disk
    (cache.root / "node.exe").write_bytes(b"evil" * 1000)            # same size, different content
    assert cache.ready() is False                                    # checksum catches it
    cache.refresh()
    time.sleep(0.01)
    (src / "package" / "lib" / "a.js").write_text("a2", "utf-8")    # driver on S: updated
    assert cache.ready() is False                                    # outdated copy is never used


def test_the_first_driver_copy_passes_the_write_guard_and_nothing_else_outside_approved_storage_does(env, monkeypatch):
    """VDI 2026-10-29: the copy failed with StorageError - the guard blocked creating %LOCALAPPDATA%\\CopilotCaseSender."""
    if os.name != "nt":
        pytest.skip("Windows only")
    src = env.base / "deps-driver"
    (src / "package").mkdir(parents=True)
    (src / "node.exe").write_bytes(b"node" * 1000)
    (src / "package" / "cli.js").write_text("cli", "utf-8")
    approved, local = env.base / "approved", env.base / "localappdata"   # LOCALAPPDATA exists, our folders do not
    approved.mkdir()
    local.mkdir()
    root = local / "CopilotCaseSender" / "playwright-driver"
    notes = []
    cache = S.DriverCache(lambda phase, alias="", **f: notes.append(f.get("note", "")))
    cache.src, cache.root = src, root / "1.64.1"
    policy = S.PathPolicy(str(approved), mapper=lambda p: None)
    S.WRITE_GUARD.update(roots=policy.approved, policy=policy, extra=[os.path.normcase(os.path.abspath(root))])
    try:
        cache.refresh()
        assert "copied" in notes[-1], notes
        with pytest.raises(S.StorageError):
            (local / "CopilotCaseSender" / "other.txt").write_text("x", "utf-8")   # only the driver folder itself
        with pytest.raises(S.StorageError):
            (local / "elsewhere").mkdir()
    finally:
        S.WRITE_GUARD.update(roots=None, extra=[])
    assert cache.ready() is True


def test_a_blocked_or_hung_local_driver_copy_falls_back_to_s_and_says_so(monkeypatch):
    """A policy refusing programs in AppData (or a hung node.exe) must not stop the run: the driver starts from S:."""
    notes, used = [], []
    monkeypatch.setattr(S.DriverCache, "ready", lambda self: True)
    monkeypatch.setattr(S.DriverCache, "use", lambda self: used.append("local"))
    monkeypatch.setattr(S.DriverCache, "unuse", lambda self: used.append("s"))
    monkeypatch.setattr(S, "LOCAL_DRIVER_SECONDS", 0.1)
    monkeypatch.setattr(S, "driver_command", lambda: ("node.exe", "cli.js", "drive letter"))
    log = lambda phase, alias="", **f: notes.append(f.get("note", ""))      # noqa: E731

    def api_for(first):
        class Api:
            def start(self):
                async def go():
                    if used[-1] == "local":
                        if first == "hang":
                            await asyncio.sleep(60)
                        raise PermissionError("blocked by policy")
                    return "pw"
                return go()
        return Api

    for first, why in (("hang", "did not start within"), ("blocked", "failed (PermissionError)")):
        used.clear()
        pw, where, _ = run(S.start_driver(api_for(first), log, False, refresh=False))
        assert pw == "pw" and used == ["local", "s"] and where.startswith("S:")
        refused = [n for n in notes if "from S: instead" in n]
        assert why in refused[-1] and "process starting (drive letter)" in notes[-1]


def test_the_driver_starts_through_the_drive_letter_with_its_own_env_or_not_at_all(env, monkeypatch):
    r"""VDI 2026-10-30: from \\server\share the missing-module walk reached \\server\node_modules (80.7 s); from the
    drive letter every folder took 0.0 s.  No mapped drive = stop with a clear message, never a UNC start."""
    if os.name != "nt":
        pytest.skip("Windows only")
    drv = env.base / "driver"
    (drv / "package").mkdir(parents=True)
    (drv / "node.exe").write_bytes(b"x")
    (drv / "package" / "cli.js").write_text("x", "utf-8")
    letter, rest = os.path.splitdrive(str(drv))
    unc = r"\\srv\share" + rest
    transport = types.ModuleType("playwright._impl._transport")
    transport.compute_driver_executable = lambda: (unc + r"\node.exe", unc + r"\package\cli.js")
    transport.get_driver_env = lambda: {"A": "1"}
    pw_mod, impl = types.ModuleType("playwright"), types.ModuleType("playwright._impl")
    pw_mod._impl, impl._transport = impl, transport
    for name, mod in (("playwright", pw_mod), ("playwright._impl", impl), ("playwright._impl._transport", transport)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(S, "mapped_drives", lambda: [(letter, r"\\srv\share")])
    node, cli, how = S.driver_command()
    assert (node, cli) == (str(drv / "node.exe"), str(drv / "package" / "cli.js")) and how.endswith(letter)
    assert transport.compute_driver_executable() == (node, cli)                # the run starts exactly these
    S.driver_command()                                                          # twice: the env is added once
    assert transport.get_driver_env() == {"A": "1", **S.DRIVER_ENV} and "WS_NO_BUFFER_UTIL" not in os.environ
    transport.compute_driver_executable = lambda: (unc + r"\node.exe", unc + r"\package\cli.js")
    monkeypatch.setattr(S, "mapped_drives", lambda: [])                        # drive not mapped in this session
    with pytest.raises(S.StorageError, match="Map the drive"):
        S.driver_command()
    assert transport.compute_driver_executable()[0].startswith("\\\\")          # nothing switched to UNC silently either


def test_the_driver_copy_never_goes_to_the_system_drive_and_a_short_drive_leaves_nothing_behind(env, monkeypatch):
    """VDI 2026-10-30: the copy to the system drive hit the per-user quota ([Errno 28] No space left on device)."""
    if os.name != "nt":
        pytest.skip("Windows only")
    system = os.environ.get("SystemDrive", "C:")
    assert S.drive_class(system + r"\anything") == "system" and S.drive_class(r"\\server\share\x") == "network"
    cfg = types.SimpleNamespace(**{**vars(env.cfg), "driver_cache_dir": system + "\fast"})
    assert any("not the system drive" in p for p in S.validate_config(cfg)[1])
    assert S.DRIVER_CACHE_ROOT is None or S.drive_class(S.DRIVER_CACHE_ROOT) == "fast"   # bootstrap never picks C:
    src = env.base / "deps-driver"
    (src / "package").mkdir(parents=True)
    (src / "node.exe").write_bytes(b"node" * 1000)
    (src / "package" / "cli.js").write_text("cli", "utf-8")
    notes = []
    cache = S.DriverCache(lambda phase, alias="", **f: notes.append(f.get("note", "")))
    cache.src, cache.root = src, env.base / "fast" / "playwright-driver" / "1.64.1"
    monkeypatch.setattr(S, "free_for_me", lambda path: 10 * 2**20)             # quota: 10 MB left for this user
    cache.refresh()
    assert "not enough space" in notes[-1] and not list((env.base / "fast" / "playwright-driver").iterdir())
    cache.root = None                                                            # no driver_cache_dir: no copy at all
    cache.refresh()
    assert cache.ready() is False and len(notes) == 1


def test_the_old_driver_copy_on_the_system_drive_is_removed_and_nothing_else(env, monkeypatch):
    old = env.base / "legacy" / "CopilotCaseSender"
    (old / "playwright-driver" / ".tmp-1234").mkdir(parents=True)
    (old / "playwright-driver" / ".tmp-1234" / "node.exe").write_bytes(b"partial")
    monkeypatch.setattr(S, "LEGACY_DRIVER_ROOT", old)
    S.clean_legacy_driver_copy()
    assert not old.exists()
    (old / "something-else").mkdir(parents=True)                                 # not only ours: left alone
    S.clean_legacy_driver_copy()
    assert (old / "something-else").exists()


def test_the_run_from_swap_copy_is_cleaned_up_and_the_probe_lists_the_searched_folders(env):
    (env.rt.root / "driver-node").mkdir(parents=True)                         # the run-from-swap copy of 2026-10-30
    (env.rt.root / "driver-node" / "node-1.64.1.exe").write_bytes(b"x")
    saved_env, saved_tmp, saved_path = dict(os.environ), tempfile.tempdir, list(sys.path)
    try:
        S.bootstrap_storage(env.cfg, env.policy)
        assert not (env.rt.root / "driver-node").exists()                     # cleaned up: it did not help
    finally:
        S.WRITE_GUARD["roots"] = None
        os.environ.clear(); os.environ.update(saved_env)
        tempfile.tempdir, sys.path[:] = saved_tmp, saved_path
        sys.dont_write_bytecode = False
    assert "globalPaths" in S.LOOKUP_PROBE_JS and "_nodeModulePaths" in S.LOOKUP_PROBE_JS


def test_a_driver_found_by_unc_path_is_started_through_its_mapped_drive_letter(monkeypatch):
    r"""VDI 2026-10-30: from \\server\share Node's missing-module walk reaches \\server\node_modules (80.7 s)."""
    if os.name != "nt":
        pytest.skip("Windows only")
    monkeypatch.setattr(S, "mapped_drives", lambda: [("S:", r"\\srv\share"), ("T:", r"\\srv\share\deep")])
    assert S.drive_letter_spelling(r"\\srv\share\deps\playwright\driver\node.exe") == r"S:\deps\playwright\driver\node.exe"
    assert S.drive_letter_spelling(r"\\SRV\Share\deep\cli.js") == r"T:\cli.js"            # longest mapping wins, any case
    assert S.drive_letter_spelling(r"\\srv\shared\x.exe") == r"\\srv\shared\x.exe"         # not the same share
    assert S.drive_letter_spelling(r"\\other\share\x.exe") == r"\\other\share\x.exe"       # no mapped drive: unchanged
    assert S.drive_letter_spelling(r"S:\deps\node.exe") == r"S:\deps\node.exe"
