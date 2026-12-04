"""The UI's server (ui/server.py): questions are found in the output and answered through stdin, uploads are checked,
and the server refuses other host names and POSTs without its header.  Synthetic data only."""
import json
import sys
import time
import types
import urllib.error
import urllib.request

import pytest

import test_pipeline as TP
from test_pipeline import base                       # noqa: F401  (pytest fixture)

sys.path.insert(0, str(TP.PROJECT / "ui"))
import server as UI                                  # noqa: E402


def wait_for(fn, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    return fn()


def child(code):
    # line by line, as the pipeline prints in UI mode (DAILY_REVIEW_UI)
    return UI.Job("run", [sys.executable, "-B", "-c", "import sys; sys.stdout.reconfigure(line_buffering=True); " + code],
                  "test")


def test_a_prompt_becomes_a_question_and_the_answer_goes_to_stdin():
    job = child("import sys; print('BAM Report: x.xlsx'); a = input('Your choice: '); print('got', a)")
    q = wait_for(job.question)
    assert q["text"] == "Your choice:" and "BAM Report: x.xlsx" in q["context"]
    job.answer("2")
    assert wait_for(lambda: job.code() is not None)
    assert "got 2" in job.view(0)["lines"] and job.question() is None


def test_the_sign_in_banner_is_a_question_and_ordinary_output_is_not():
    banner = ("print('working on it'); import sys; print('=' * 20); print('SIGN IN, THEN PRESS ENTER HERE'); "
              "print('  - Systems Edge window: System 1'); print('=' * 20); sys.stdin.readline(); print('Checking ...');"
              "import time; time.sleep(3)")
    job = child(banner)
    q = wait_for(job.question)
    assert q and q["text"] == "SIGN IN, THEN PRESS ENTER HERE" and "  - Systems Edge window: System 1" in q["context"]
    job.answer("")
    assert wait_for(lambda: "Checking ..." in job.view(0)["lines"])
    time.sleep(UI.QUIET + 0.2)
    assert job.question() is None                    # answered, and nothing new asks
    job.proc.kill()


def test_an_upload_must_be_an_xlsx_and_never_replaces_a_report(base, monkeypatch):
    folder = base / "BAM Reports"
    monkeypatch.setattr(UI, "cfg", lambda: types.SimpleNamespace(bam_reports_dir=str(folder)))
    with pytest.raises(ValueError):
        UI.api_post("upload", {}, b"not a zip", {"X-Name": "report.xlsx"})
    with pytest.raises(ValueError):
        UI.api_post("upload", {}, b"PK\x03\x04", {"X-Name": "report.csv"})
    assert UI.api_post("upload", {}, b"PK\x03\x04a", {"X-Name": "..%2F..%2Freport.xlsx"})["name"] == "report.xlsx"
    assert UI.api_post("upload", {}, b"PK\x03\x04b", {"X-Name": "report.xlsx"})["name"] == "report (2).xlsx"
    assert (folder / "report.xlsx").read_bytes() == b"PK\x03\x04a" and sorted(p.name for p in folder.iterdir()) == \
        ["report (2).xlsx", "report.xlsx"]


def test_names_from_the_page_are_never_paths():
    for bad in ("../x", "a/b", "", "a" * 81, "x.json"):
        with pytest.raises(ValueError):
            UI.safe_name(bad)
    assert UI.safe_name("20261203-091512-a1b2") == "20261203-091512-a1b2"


def test_the_server_refuses_another_host_name_and_a_post_without_its_header():
    import threading
    httpd = UI.ThreadingHTTPServer(("127.0.0.1", 0), UI.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/api/stop"
    try:
        def status(req):
            try:
                return urllib.request.urlopen(req, timeout=5).status
            except urllib.error.HTTPError as e:
                return e.code
        assert status(urllib.request.Request(url, data=b"{}", method="POST")) == 403
        assert status(urllib.request.Request(url, headers={"Host": "evil.example"})) == 403
    finally:
        httpd.shutdown()


def test_a_bundle_sent_long_ago_without_a_result_is_not_finished_not_in_review(base):
    """A clock never counts for ever: after Mission Control's 45 minutes (+5) nobody reads it any more."""
    import datetime
    MC = UI.mc()
    c = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), mission_control_inline_mb=5)
    out = MC.outbox(c, "20261203-091512-a1b2")
    (out / MC.BUNDLES).mkdir(parents=True)
    for gid in ("g-old", "g-new"):
        (out / MC.BUNDLES / f"{gid}.json").write_text("{}")
    now = datetime.datetime.now(datetime.timezone.utc)
    (out / MC.SENT_LOG).write_text("groupId,runId,httpStatus,sentAt\n"
                                   f"g-old,r1,200,{(now - datetime.timedelta(hours=2)).isoformat()}\n"
                                   f"g-new,r2,200,{(now - datetime.timedelta(minutes=3)).isoformat()}\n")
    states = {b["gid"]: b["state"] for b in UI.mc_view(c, "20261203-091512-a1b2")["bundles"]}
    assert states == {"g-old": "unfinished", "g-new": "reviewing"}
    assert UI.age("not a time") == 0


def test_each_instruction_gets_its_own_colour_from_the_result():
    assert [UI.instruction_kind(s) for s in ("Pass", "", "Correct", "Fail", "INCORRECT", "Review", "Unclear")] == \
        ["pass", "pass", "pass", "fail", "fail", "review", "review"]


def test_a_second_window_never_shares_the_port_of_the_first():
    first = UI.Server(("127.0.0.1", 0), UI.Handler)
    try:
        with pytest.raises(OSError):
            UI.Server(("127.0.0.1", first.server_address[1]), UI.Handler)
    finally:
        first.server_close()
