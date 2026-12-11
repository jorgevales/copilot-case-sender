"""The UI's server (ui/server.py): questions are found in the output and answered through stdin, uploads are checked,
and the server refuses other host names and POSTs without its header.  Synthetic data only."""
import json
import sys
import threading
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


# Check that a question from the running program reaches the app and receives the user's answer.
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


# Check that report uploads are limited to the expected file type and leave existing reports in place.
def test_an_upload_must_be_an_xlsx_and_never_replaces_a_report(base, monkeypatch):
    folder = base / "BAM Reports"
    monkeypatch.setattr(UI, "cfg", lambda: types.SimpleNamespace(bam_reports_dir=str(folder)))
    with pytest.raises(ValueError):
        UI.api_post("upload", {}, b"not a zip", {"X-Name": "BAM.xlsx"})
    with pytest.raises(ValueError):
        UI.api_post("upload", {}, b"PK\x03\x04", {"X-Name": "BAM.csv"})
    with pytest.raises(ValueError):
        UI.api_post("upload", {}, b"PK\x03\x04", {"X-Name": "Unrelated.xlsx"})
    assert UI.api_post("upload", {}, b"PK\x03\x04a", {"X-Name": "..%2F..%2FBAM.xlsx"})["name"] == "BAM.xlsx"
    assert UI.api_post("upload", {}, b"PK\x03\x04b", {"X-Name": "BAM.xlsx"})["name"] == "BAM (2).xlsx"
    assert (folder / "BAM.xlsx").read_bytes() == b"PK\x03\x04a" and sorted(p.name for p in folder.iterdir()) == \
        ["BAM (2).xlsx", "BAM.xlsx"]


def test_bam_picker_only_lists_supported_bam_files(base, monkeypatch):
    folder = base / "BAM Reports"
    folder.mkdir()
    for name in ("BAM old.xlsx", "bamInstances latest.XLSX", "Unrelated.xlsx", "BAM.xls", "~$BAM open.xlsx"):
        (folder / name).touch()
    UI.os.utime(folder / "BAM old.xlsx", (100, 100))
    config = types.SimpleNamespace(bam_reports_dir=folder, runtime_root=base / "runtime", mission_control_url="")
    monkeypatch.setattr(UI, "cfg", lambda: config)
    assert [r["name"] for r in UI.api_get("overview", {})["reports"]] == ["bamInstances latest.XLSX", "BAM old.xlsx"]
    assert UI.report_path(config, "bamInstances latest.XLSX") == folder / "bamInstances latest.XLSX"
    with pytest.raises(ValueError):
        UI.report_path(config, "Unrelated.xlsx")


def test_mission_control_archive_opens_and_downloads_the_exact_saved_workbook(base, monkeypatch):
    name = "Mission Control review café.XLSX"
    content = b"archive workbook"
    (base / name).write_bytes(content)
    older = base / "mission control legacy.xls"
    older.touch()
    UI.os.utime(older, (100, 100))
    for other in ("BAM.xlsx", "Mission Control results.csv", "~$Mission Control.xlsx"):
        (base / other).touch()
    (base / "Mission Control folder.xlsx").mkdir()
    config = types.SimpleNamespace(cases_root=base)
    monkeypatch.setattr(UI, "cfg", lambda: config)
    assert [f["name"] for f in UI.api_get("mc/workbooks", {})] == [name, older.name]
    for bad in ("../" + name, "BAM.xlsx", "Mission Control folder.xlsx"):
        assert UI.selected_workbook(config, run=None, file=bad) is None
    if UI.os.name == "nt":
        opened = []
        monkeypatch.setattr(UI.os, "startfile", opened.append)
        assert UI.api_post("mc/open-workbook", {"file": name}, b"", {})["ok"]
        assert opened == [str(base / name)]
    with UI.Server(("127.0.0.1", 0), UI.Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            route = f"http://127.0.0.1:{server.server_port}/api/mc/workbook?file="
            with urllib.request.urlopen(route + UI.quote(name), timeout=5) as response:
                assert response.read() == content
                assert response.headers["Content-Type"] == UI.EXCEL_WORKBOOK_TYPES[".xlsx"]
                assert response.headers["Content-Disposition"].endswith(UI.quote(name))
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(route + "BAM.xlsx", timeout=5)
            assert exc.value.code == 404
        finally:
            server.shutdown()
            worker.join()


def test_stop_is_scoped_to_one_job_and_releases_the_next_send(base, monkeypatch):
    config = types.SimpleNamespace(runtime_root=base / "runtime", cases_root=base / "cases")
    run = UI.runs_root(config) / "20261204-091512-a1b2"
    monkeypatch.setattr(UI, "cfg", lambda: config)
    monkeypatch.setattr(UI, "JOB", None)
    command = [sys.executable, "-B", "-c",
               "from shared.core import UiStop, Stopped\n"
               "try: UiStop().sleep(30)\n"
               "except Stopped: print('stopped', flush=True)"]
    first = UI.start_job("send", command, "first", config=config, run_dir=run)
    try:
        assert UI.api_post("stop", {"job": first.id}, b"", {})["ok"]
        assert wait_for(lambda: first.code() is not None, seconds=4)
        assert first.view(0)["stopRequested"] and not (run / "control" / "stop.json").exists()
        next_job = UI.start_job("send", command, "second", config=config, run_dir=run)
        try:
            with pytest.raises(ValueError, match="no longer running"):
                UI.api_post("stop", {"job": first.id}, b"", {})
            assert next_job.code() is None and not next_job.stop_file.exists()
            assert UI.api_post("stop", {"job": next_job.id}, b"", {})["ok"]
            assert wait_for(lambda: next_job.code() is not None, seconds=4)
        finally:
            if next_job.code() is None:
                next_job.proc.kill()
                next_job.proc.wait()
    finally:
        if first.code() is None:
            first.proc.kill()
            first.proc.wait()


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


def test_explore_reads_a_dropped_bam_report_in_memory_and_returns_a_small_workbook(base, tmp_path):
    import bam_helpers as BH
    BH.write_bam(tmp_path / "BAM.xlsx", [BH.case("a" * 32, client="C7")])
    table = UI.api_post("explore/bam", {}, (tmp_path / "BAM.xlsx").read_bytes(), {})
    assert table["headers"] == BH.HEADERS and len(table["rows"]) == 1
    assert table["rows"][0][BH.HEADERS.index("Client Number")] == "C7"
    with pytest.raises(UI.BAM.ReportError):
        UI.api_post("explore/bam", {}, b"not a workbook", {})
    httpd = UI.ThreadingHTTPServer(("127.0.0.1", 0), UI.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/api/explore/xlsx", method="POST",
                                     data=json.dumps({"headers": ["A"], "rows": [["1"]]}).encode(), headers={"X-CCLA": "1"})
        assert urllib.request.urlopen(req, timeout=5).read().startswith(b"PK")
    finally:
        httpd.shutdown()


def test_a_checkout_of_the_live_branch_is_live_and_serves_only_the_approved_modules(tmp_path, monkeypatch):
    assert UI.environment(tmp_path) == "test"                        # not a git checkout
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert UI.environment(tmp_path) == "test"
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/live\n")
    assert UI.environment(tmp_path) == "live"
    monkeypatch.setattr(UI, "ENV", "live")
    httpd = UI.ThreadingHTTPServer(("127.0.0.1", 0), UI.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    api = f"http://127.0.0.1:{httpd.server_address[1]}/api/"
    try:
        env = json.loads(urllib.request.urlopen(api + "env", timeout=5).read())
        assert env["env"] == "live" and set(env["names"]) >= {"system1", "system2"}     # live shows the names too
        for req in (api + "overview", urllib.request.Request(api + "start", data=b"{}", method="POST", headers={"X-CCLA": "1"})):
            with pytest.raises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(req, timeout=5)
            assert refused.value.code == 404
    finally:
        httpd.shutdown()


def test_setup_in_the_live_folder_asks_only_the_two_system_names(tmp_path, monkeypatch):
    cfgfile = tmp_path / "sender_config.json"
    cfgfile.write_text(json.dumps({"system1_name": "Old"}))
    monkeypatch.setenv("SENDER_CONFIG", str(cfgfile))
    monkeypatch.setattr(UI.sender, "environment", lambda *a: "live")
    answers = iter(["Studio", ""])                                   # Enter keeps "System 2"
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    assert UI.sender.main(["setup"]) == 0
    saved = json.loads(cfgfile.read_text())
    assert saved["system1_name"] == "Studio" and saved["system2_name"] == "System 2"


def test_a_dropped_settings_file_is_saved_in_live_too_and_only_known_settings_are_kept(tmp_path, monkeypatch):
    cfgfile = tmp_path / "sender_config.json"
    monkeypatch.setenv("SENDER_CONFIG", str(cfgfile))
    monkeypatch.setattr(UI, "ENV", "live")
    httpd = UI.ThreadingHTTPServer(("127.0.0.1", 0), UI.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    api = f"http://127.0.0.1:{httpd.server_address[1]}/api/"
    send = lambda body: urllib.request.urlopen(urllib.request.Request(api + "settings", data=json.dumps(body).encode(),
                                               method="POST", headers={"X-CCLA": "1"}), timeout=5)
    try:
        reply = json.loads(send({"system1_name": "Studio", "system2_name": "Hub", "not_ours": 1}).read())
        assert (reply["saved"], reply["ignored"]) == (2, 1)
        assert (reply["names"]["system1"], reply["names"]["system2"]) == ("Studio", "Hub")
        assert "not_ours" not in json.loads(cfgfile.read_text())
        env = json.loads(urllib.request.urlopen(api + "env", timeout=5).read())
        assert env["names"]["system1"] == "Studio" and env["configured"]
        for bad in ([1, 2], {"unknown": 1}):
            with pytest.raises(urllib.error.HTTPError) as refused:
                send(bad)
            assert refused.value.code == 400
    finally:
        httpd.shutdown()


def test_explore_page_logic_self_check():
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed (laptop only)")
    out = subprocess.run([node, str(TP.PROJECT / "ui" / "web" / "tests" / "explore.check.ts")], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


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


def test_a_bundle_still_converting_is_in_mission_control_with_its_steps_before_the_review_is_sent(base):
    """The backup route converts files for minutes before the review POST: the page shows it from the first call."""
    import datetime
    MC = UI.mc()
    c = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), mission_control_inline_mb=5)
    run = "20261204-091512-a1b2"
    out = MC.outbox(c, run)
    (out / MC.BUNDLES).mkdir(parents=True)
    old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).isoformat()
    steps = [{"key": "convert-x", "kind": "convert", "name": "D1.pdf", "state": "running", "status": "Running"},
             {"key": "review-1", "kind": "review", "name": "Review", "state": "waiting"}]
    for gid, stage, at in (("g-now", "working", UI.P.now()), ("g-stopped", "stopped", UI.P.now()),
                           ("g-stale", "working", old), ("g-none", "", "")):
        (out / MC.BUNDLES / f"{gid}.json").write_text("{}")
        if stage:
            UI.P.write_json(out / MC.LIVE / f"{gid}.json", {"groupId": gid, "t": 0, "startedAt": UI.P.now(), "at": at,
                                                           "stage": stage, "route": "pre-converted", "steps": steps})
    rows = {b["gid"]: b for b in UI.mc_view(c, run)["bundles"]}
    assert {g: b["state"] for g, b in rows.items()} == {"g-now": "reviewing", "g-stopped": "unsent",
                                                        "g-stale": "unsent", "g-none": "unsent"}
    assert [s["name"] for s in rows["g-now"]["live"]["steps"]] == ["D1.pdf", "Review"] and rows["g-now"]["sentAt"]
    assert rows["g-stopped"]["live"] is None


def test_each_instruction_gets_its_own_colour_from_the_result():
    assert [UI.instruction_kind(s) for s in ("Pass", "", "Correct", "Fail", "INCORRECT", "Review", "Unclear")] == \
        ["pass", "pass", "pass", "fail", "fail", "review", "review"]


def timeline_run(base):
    """A run with a document map (2 instructions sharing an email) and a BAM Report voided row - synthetic."""
    c = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"))
    run = UI.runs_root(c) / "20261204-091512-a1b2"
    run.mkdir(parents=True)
    a, b, v = "a" * 32, "b" * 32, "c" * 32
    def inst(acc, sub, folder):
        return {"client_number": "10042", "client_name": "Test Client", "client_account_number": acc, "sub_worktype": sub,
                "received_date": "04/12/2026 09:14 AM", "status": "ready", "case_folder": folder, "folder_location": "CASES_ROOT"}
    doc_map = {"instructions": {a: inst("CB1", "Change of Address", "case-a"), b: inst("CO2", "Name Change", "case-b")},
               "documents": {
                   "D1": {"document_name": "Request", "type": "Email", "date_created": "2026-12-04T09:14:00",
                          "in_instructions": [{"instruction_id": a, "file_name": "D1_Request.msg", "origin": "probable customer document"},
                                              {"instruction_id": b, "file_name": "D1_Request.msg", "origin": "probable customer document"}]},
                   "D2": {"document_name": "Bill", "type": "Proof of address", "date_created": "2026-12-04T10:40:00",
                          "in_instructions": [{"instruction_id": a, "file_name": "D2_Bill.pdf", "origin": "probable processor upload"}]},
                   "D3": {"document_name": "Unusable path", "in_instructions": [{"instruction_id": a, "file_name": "..\\..\\secret.pdf"}]}},
               "documents_without_id": [{"instruction_id": b, "document_name": "Unlabelled", "file_name": "note.txt"}]}
    (run / "document_map.json").write_text(json.dumps(doc_map), "utf-8")
    plan = {"cases": [], "skipped": [{"iid": v, "status": "Voided", "client_number": "10042", "account": "PS3",
                                      "sub_worktype_csv": "Change of Address", "received_date": "03/12/2026 10:05 AM"},
                                     {"iid": "d" * 32, "status": "Open", "client_number": "10042", "account": "PS4"}]}
    (run / "plan.json").write_text(json.dumps(plan), "utf-8")
    return c, run, a, b, v


def test_the_timeline_has_every_instruction_the_voided_rows_and_who_shares_each_document(base):
    c, run, a, b, v = timeline_run(base)
    t = UI.timeline(c, run.name)
    by = {i["id"]: i for i in t["instructions"]}
    assert set(by) == {a, b, v}                        # an 'Open' excluded row is not a voided instruction
    assert by[v]["voided"] and by[v]["day"] == "2026-12-03" and by[v]["t"] == "10:05" and by[v]["acc"] == "PS3"
    assert by[a]["day"] == "2026-12-04" and by[a]["t"] == "09:14" and t["customers"] == {"10042": "Test Client"}
    docs = {d["id"]: d for d in t["documents"]}
    assert docs["D1"]["in"] == [a, b] and docs["D1"]["kind"] == "email"
    assert docs["D1"]["references"][b] == {"preview": False, "by": "customer"}
    assert docs["D2"]["kind"] == "pdf" and docs["D2"]["references"][a] == {"preview": True, "by": "processor"}
    assert docs["unidentified-1"]["unidentified"] and docs["unidentified-1"]["in"] == [b]
    assert not docs["D3"]["references"][a]["preview"]
    assert UI.runs(c)[0]["hasTimeline"] and not UI.runs(c)[0]["hasMap"]


def test_a_document_file_is_only_ever_read_from_its_case_folder(base):
    c, run, *_ = timeline_run(base)
    with pytest.raises(ValueError):
        UI.doc_file(c, run.name, "D2", "10042")
    work = base / "cases" / ".work" / "case-a"
    work.mkdir(parents=True)
    (work / "D2_Bill.pdf").write_bytes(b"%PDF-1.4")
    (work / "secret.pdf").write_bytes(b"%PDF secret")
    assert UI.doc_file(c, run.name, "D2", "10042") == work / "D2_Bill.pdf"
    for bad in ("D1", "D3", "D9", "../D2"):            # an email (no preview), a path in the map, unknown ids
        with pytest.raises(ValueError):
            UI.doc_file(c, run.name, bad, "10042")
    with pytest.raises(ValueError):
        UI.doc_file(c, "../" + run.name, "D2", "10042")
    with pytest.raises(ValueError):
        UI.doc_file(c, run.name, "D2", "other customer")


def test_older_plan_without_a_map_keeps_dates_and_voided_instructions(base):
    c, run, a, _, v = timeline_run(base)
    (run / "document_map.json").unlink()
    plan = UI.P.read_json(run / "plan.json")
    plan["cases"] = [{"iid": a, "account": "CB1", "created_date": "2026-12-04T09:14:00"}]
    UI.P.write_json(run / "plan.json", plan)
    data = UI.timeline(c, run.name)
    assert not data["hasMap"] and not data["documents"]
    assert [i["id"] for i in data["instructions"]] == [a, v]
    assert not data["instructions"][0]["day"]


def test_timeline_and_preview_through_the_http_server(base, monkeypatch):
    c, run, *_ = timeline_run(base)
    monkeypatch.setattr(UI, "cfg", lambda: c)
    case = base / "cases" / "case-a"
    case.mkdir(parents=True)
    (case / "D2_Bill.pdf").write_bytes(b"%PDF-1.4")
    with UI.Server(("127.0.0.1", 0), UI.Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            api = f"http://127.0.0.1:{server.server_port}/api/"
            with urllib.request.urlopen(api + f"timeline?run={run.name}", timeout=5) as response:
                assert json.load(response)["run"] == run.name
            uri = api + f"doc?run={run.name}&doc=D2&customer=10042"
            with urllib.request.urlopen(uri, timeout=5) as response:
                assert response.read() == b"%PDF-1.4"
                assert response.headers["Content-Type"] == "application/pdf"
                assert response.headers["Cache-Control"] == "no-store"
            request = urllib.request.Request(uri, headers={"Sec-Fetch-Site": "cross-site"})
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(request, timeout=5)
            assert exc.value.code == 403
            monkeypatch.setattr(UI, "PREVIEW_MAX", 4)
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(uri, timeout=5)
            assert exc.value.code == 404
        finally:
            server.shutdown()
            worker.join()


def test_a_second_window_never_shares_the_port_of_the_first():
    first = UI.Server(("127.0.0.1", 0), UI.Handler)
    try:
        with pytest.raises(OSError):
            UI.Server(("127.0.0.1", first.server_address[1]), UI.Handler)
    finally:
        first.server_close()


# ---- the System 1 side bar (orchestrator/qc_bar.py + qc_bar.js)

sys.path.insert(0, str(TP.PROJECT / "orchestrator"))
import qc_bar as QB                                  # noqa: E402


def test_the_side_bar_plans_one_system2_case_per_account_with_its_client_number():
    plan = QB.plan_for([{"id": "Q1", "account": " ps7 ", "client": "C2", "name": "x", "type": "PURCHASE", "fund": "F"},
                        {"id": "Q2", "account": "PS7", "client": "C2"}, {"id": "Q3", "account": "", "client": "C9"}])
    assert [c["account"] for c in plan["cases"]] == ["PS7"]
    c = plan["cases"][0]
    assert c["needs"] == "download" and c["row"]["Client Number"] == "C2" and c["row"]["Client Account Number"] == "PS7"
    assert plan["mode"] == "s2" and plan["day"]


def test_the_side_bar_runs_part2_and_reports_completed(base, monkeypatch):
    """Sign-in check answered -> go -> Part 2 finishes -> the panel's status says Completed."""
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"))

    class Proc:
        def poll(self):
            return None

    def fake_part(part, paths, rt):
        def work():
            c = TP.P.Control(paths)
            seq = wait_for(c.check_seq)
            c.answer_check("part2", seq, True)
            wait_for(c.is_go)
            c.finished("part2", saved=1, failed=0)
        threading.Thread(target=work, daemon=True).start()
        return Proc()

    monkeypatch.setattr(QB.RP, "start_part", fake_part)
    bar = QB.Bar(cfg, None)

    async def go():
        import asyncio
        status = await bar.handle(None, "run", {"rows": [{"id": "Q1", "account": "PS7", "client": "C2"}]})
        assert status["state"] == "checking"
        for _ in range(200):
            if bar.status["state"] in ("done", "failed"):
                break
            await asyncio.sleep(0.05)
    import asyncio
    asyncio.run(go())
    assert bar.status["state"] == "done" and "1 of 1 account snapshot ready" in bar.status["text"], bar.status


def test_the_side_bar_refuses_a_second_run_while_one_is_going(base):
    bar = QB.Bar(types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases")), None)
    bar.status = {"state": "running", "text": "x"}
    import asyncio
    assert asyncio.run(bar.handle(None, "run", {"rows": [{"id": "Q", "account": "A"}]}))["state"] == "running"


def test_the_app_saves_only_the_side_bar_fields_and_reuses_a_running_bar(base, monkeypatch):
    c = types.SimpleNamespace(runtime_root=str(base / "rt"), systems_cdp_port=9224)
    (base / "rt" / "qc-bar").mkdir(parents=True)
    TP.P.write_json(base / "rt" / "qc-bar" / "state.json", {"state": "ready", "port": 9224, "at": TP.P.now()})   # one running
    assert UI.start_qc_bar(c, [{"id": "Q1", "account": "PS7", "psdf": True, "secret": "never kept"}]) == {"ok": True, "started": False}
    saved = TP.P.read_json(base / "rt" / "qc-bar" / "queue.json")
    assert saved["rows"][0]["account"] == "PS7" and saved["rows"][0]["psdf"] is True and "secret" not in saved["rows"][0]
    with pytest.raises(ValueError):
        UI.start_qc_bar(c, "not a list")
    UI.stop_qc_bar(c)
    assert (base / "rt" / "qc-bar" / "stop").exists()


def test_the_side_bar_script_parses(base):
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    f = base / "bar.js"
    f.write_text(QB.script_for("https://example.invalid", anywhere=True), "utf-8")
    assert "__ORIGIN__" not in f.read_text("utf-8") and "__ANYWHERE__" not in f.read_text("utf-8")
    assert "innerHTML" not in QB.BAR_JS.split("*/")[-1].split("(() =>", 1)[1]   # strict pages (Trusted Types) refuse it
    out = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_the_side_bar_report_names_hosts_by_letter_and_counts_tabs(base):
    """The report is for the reviewing Copilot: it never holds a host, address or path; the app gets counts."""
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"))
    (base / "rt" / "qc-bar").mkdir(parents=True)
    r = QB.Report(cfg, "s1.example.internal")
    rows = [{"host": r.host("https://s1.example.internal/app/inbox?id=1"), "system1": True, "framed": False, "bar": False, "note": "x"},
            {"host": r.host("https://portal.example.internal/home"), "system1": False, "framed": True, "bar": True, "note": ""}]
    r.tabs(rows)
    r.step("failed on https://s1.example.internal/app/x", "failed", "Error at portal.example.internal and C:\\Users\\someone\\x")
    text = r.file.read_text("utf-8")
    assert "example.internal" not in text and "C:\\Users" not in text and "/app/" not in text
    assert "host A (the System 1 address in setup)" in text and "host B" in text and "inside a frame" in text
    state = TP.P.read_json(base / "rt" / "qc-bar" / "state.json")
    assert state["tabs"] == {"tabs": 2, "system1": 1, "withBar": 1} and state["state"] == "failed"
    assert "example.internal" not in json.dumps(state)

# ---- the Settings screen's form (replaces the console setup)

def test_the_settings_form_saves_typed_values_keeps_secrets_and_refuses_a_new_problem(base, monkeypatch):
    cases, rt = base / "cases", base / "rt"
    cases.mkdir(); rt.mkdir()
    config = base / "sender_config.json"
    config.write_text(json.dumps({"cases_root": str(cases), "runtime_root": str(rt), "python_executable": sys.executable,
                                  "edge_executable": sys.executable, "mission_control_key": "SECRET-1",
                                  "mission_control_auth": "key"}), "utf-8")
    monkeypatch.setenv("SENDER_CONFIG", str(config))
    view = UI.settings_view()
    assert view["values"]["mission_control_key"] == "" and view["secrets"]["mission_control_key"] is True
    assert "SECRET-1" not in json.dumps(view) and "last_csv_path" not in view["values"]
    r = UI.save_settings_form({"values": {"system1_name": "Inbox App", "systems_cdp_port": "9333", "mission_control_key": "",
                                          "mission_control_in_scope": ["Change of Address", "", " Change of Mandate "],
                                          "console_show_ids": False, "not_a_setting": "x"}})
    saved = json.loads(config.read_text("utf-8"))
    assert r["ok"] and r["names"]["system1"] == "Inbox App"
    assert saved["systems_cdp_port"] == 9333 and saved["mission_control_key"] == "SECRET-1" and saved["console_show_ids"] is False
    assert saved["mission_control_in_scope"] == ["Change of Address", "Change of Mandate"] and "not_a_setting" not in saved
    with pytest.raises(ValueError, match="Not saved"):
        UI.save_settings_form({"values": {"cases_root": str(base / "missing")}})
    assert json.loads(config.read_text("utf-8"))["cases_root"] == str(cases)
    with pytest.raises(ValueError, match="must be a number"):
        UI.save_settings_form({"values": {"systems_cdp_port": "nine"}})


def test_an_unknown_request_says_the_server_must_be_restarted(monkeypatch):
    monkeypatch.setattr(UI, "cfg", lambda: types.SimpleNamespace(runtime_root="", cases_root=""))
    with pytest.raises(UI.UnknownRoute):
        UI.api_post("no-such-route", {}, b"", {})


def test_a_port_that_is_not_open_is_opened_with_its_own_remembered_profile(base, monkeypatch):
    """As the AI review always did: a separate remembered profile lets Edge open the port next to your normal Edge.
    9223 keeps the AI review's profile (its sign-ins); another port gets its own (sign in once)."""
    import run_pipeline as RP
    up = {"v": False}
    monkeypatch.setattr(RP.sender, "cdp_http", lambda port, path, *a, **k: ({"Browser": "Edg/1", "webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/x"}
                                                                            if up["v"] and path == "/json/version" else ([] if up["v"] else None)))
    monkeypatch.setattr(RP.sender, "endpoint_valid", lambda payload, port: bool(payload))
    started = []

    def popen(flags, **k):
        started.append(flags); up["v"] = True
    monkeypatch.setattr(RP.subprocess, "Popen", popen)
    for port, name in ((9224, "profile-systems-9224"), (9223, "profile-systems")):
        up["v"] = False
        cfg = types.SimpleNamespace(systems_cdp_port=port, system1_url="https://a/x/", system2_url="", edge_executable="msedge.exe",
                                    runtime_root=str(base / "rt"))
        assert RP.open_systems_edge(cfg, None, "", extra=["http://127.0.0.1:8765/"]) == "started"
        flags = started[-1]
        assert f"--remote-debugging-port={port}" in flags and f"--user-data-dir={base / 'rt' / name}" in flags
        assert flags[-1] == "http://127.0.0.1:8765/"
    assert RP.open_systems_edge(cfg, None, "1") == "joined (already open)" and len(started) == 2

def test_a_newer_side_bar_takes_over_and_the_older_one_stops(base):
    folder = base / "qc-bar"
    folder.mkdir()
    (folder / "owner").write_text(QB.OWNER, "utf-8")
    assert not QB.stopping(folder)
    (folder / "owner").write_text("another", "utf-8")
    assert QB.stopping(folder)