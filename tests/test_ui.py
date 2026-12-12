"""The UI's server (ui/server.py): questions are found in the output and answered through stdin, uploads are checked,
and the server refuses other host names and POSTs without its header.  Synthetic data only."""
import json
import re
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


def test_every_module_is_served_in_every_folder_now(tmp_path, monkeypatch):
    """One environment (user, 2026-12-11): a checkout of the live branch serves every module too."""
    httpd = UI.ThreadingHTTPServer(("127.0.0.1", 0), UI.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    api = f"http://127.0.0.1:{httpd.server_address[1]}/api/"
    monkeypatch.setenv("SENDER_CONFIG", str(tmp_path / "none.json"))
    try:
        env = json.loads(urllib.request.urlopen(api + "env", timeout=5).read())
        assert "env" not in env and set(env["names"]) >= {"system1", "system2"}
        with pytest.raises(urllib.error.HTTPError) as no_settings:      # refused for missing settings, not for the folder
            urllib.request.urlopen(api + "overview", timeout=5)
        assert no_settings.value.code == 400
    finally:
        httpd.shutdown()

def test_a_dropped_settings_file_is_saved_and_only_known_settings_are_kept(tmp_path, monkeypatch):
    cfgfile = tmp_path / "sender_config.json"
    monkeypatch.setenv("SENDER_CONFIG", str(cfgfile))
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
QB.notify = lambda *a, **k: False                     # tests never pop a Windows notification


def test_the_side_bar_plans_one_system2_case_per_account_with_its_client_number():
    plan = QB.plan_for([{"id": "Q1", "account": " ps7 ", "client": "C2", "name": "x", "type": "PURCHASE", "fund": "F"},
                        {"id": "Q2", "account": "PS7", "client": "C2"}, {"id": "Q3", "account": "", "client": "C9"}])
    assert [c["account"] for c in plan["cases"]] == ["PS7"]
    c = plan["cases"][0]
    assert c["needs"] == "download" and c["row"]["Client Number"] == "C2" and c["row"]["Client Account Number"] == "PS7"
    assert plan["mode"] == "s2" and plan["day"]


def snapshot(path, customer="CUST-1", instrument="Fund A", account="PS7", company=True):
    """A System 2 snapshot with only the parts Fill capture reads (synthetic)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sections = {"Account header": {"Account Name": "NAME", "Account Code": {"value": account},
                                   "Instrument": instrument if isinstance(instrument, dict) else {"value": instrument}}}
    if company:
        sections["Company Details"] = {"fields": {"Customer ID": {"value": customer}}}
    path.write_text(json.dumps({"Account Summary": {"metadata": {"csvMatches": [{"Client Number": "FROM-S1"}]}, "sections": sections}}), "utf-8")
    return path


def test_fill_capture_takes_customer_id_fund_and_account_only_from_system2(base):
    cap, why = QB.capture_of(snapshot(base / "a.json"))
    assert cap == {"customer": "CUST-1", "account": "PS7", "fund": "Fund A", "funds": ["Fund A"]} and not why
    cap, why = QB.capture_of(snapshot(base / "b.json", company=False))      # never the System 1 Client Number instead
    assert cap is None and "Customer ID (Company Details)" in why
    two = {"value": "Fund A Fund B", "links": [{"text": "Fund A"}, {"text": "Fund B"}]}
    cap, _ = QB.capture_of(snapshot(base / "c.json", instrument=two))
    assert cap["fund"] == "Fund A" and cap["funds"] == ["Fund A", "Fund B"]       # first one used, the bar warns softly
    assert QB.capture_of(base / "missing.json")[0] is None


def test_each_extraction_replaces_its_own_category_and_a_new_day_starts_empty(base, monkeypatch):
    folder = base / "bar"
    row = lambda iid, typ, stage="QC": {"Instruction ID": iid, "Type": typ, "Stage": stage, "Account Number": "A" + iid}
    assert QB.keep_extraction(folder, [row("S1", "Static", "Review"), row("R1", "Repurchase")]) == "every category"
    assert QB.keep_extraction(folder, [row("R2", "REPURCHASE")]) == "Repurchases"          # only Repurchases replaced
    slots = QB.read_extraction(folder)["slots"]
    assert [r["Instruction ID"] for r in slots["statics"]] == ["S1"] and [r["Instruction ID"] for r in slots["REPURCHASE"]] == ["R2"]
    csv = QB.extracted_csv(folder)
    assert csv["statics"].startswith("Stage,Assigned_to,Type") and '"R2"' in csv["dealing"][0] and csv["dealing"][1] == ""
    monkeypatch.setattr(QB.P, "today", lambda: "2099-01-01")
    assert QB.read_extraction(folder)["slots"]["statics"] == []


def test_assign_to_me_runs_the_snapshots_then_case_ended_fills_todays_table(base, monkeypatch):
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    QB.keep_extraction(bar.folder, [{"Instruction ID": "Q1", "Type": "PURCHASE", "Stage": "QC", "Account Number": "PS7", "Client Number": "C2"},
                                    {"Instruction ID": "S1", "Type": "Static", "Stage": "Review", "Account Number": "A1"}])

    class Proc:
        def poll(self):
            return None

    def fake_part(part, paths, rt):
        def work():
            c = TP.P.Control(paths)
            c.answer_check("part2", wait_for(c.check_seq), True)
            wait_for(c.is_go)
            snapshot(paths.snapshot("PS7", TP.P.today()))
            c.finished("part2", saved=1, failed=0)
        threading.Thread(target=work, daemon=True).start()
        return Proc()

    monkeypatch.setattr(QB.RP, "start_part", fake_part)
    import asyncio

    async def go():
        listed = await bar.handle(None, "list")
        assert sorted(r["id"] for r in listed["rows"]) == ["Q1", "S1"]
        bar.add_mine([r for r in listed["rows"] if r["id"] == "Q1"], "Take ownership")
        after = await bar.handle(None, "list")
        assert [r["id"] for r in after["rows"]] == ["S1"] and after["mine"][0]["state"] == "queued"   # moved to My cases
        await bar.run_batch([c for c in bar.mine() if c["state"] == "queued"])
    asyncio.run(go())
    mine = bar.mine()[0]
    assert mine["state"] == "ready" and mine["capture"]["customer"] == "CUST-1", mine
    asyncio.run(bar.handle(None, "name", {"name": "Jo Bloggs"}))
    out = asyncio.run(bar.handle(None, "ended", {"id": "Q1"}))
    assert out["mine"] == [] and out["ended"][0] | {"at": ""} == {"id": "Q1", "account": "PS7", "worktype": "Purchase", "completed": "Jo Bloggs",
                                                                  "referred": "No", "status": "End", "copied": False, "at": ""}
    assert "Q1" not in [r["id"] for r in out["rows"]]                                   # an ended case never comes back
    assert asyncio.run(bar.handle(None, "copied", {"ids": ["Q1"]}))["ended"][0]["copied"] is True


def test_extract_redoes_a_step_whose_page_went_away_but_never_clicks_next_twice():
    import asyncio
    calls = []

    class Page:
        pages = [[{"Instruction ID": f"A{i}"} for i in range(40)], [{"Instruction ID": "B1"}]]
        at, broke = 0, False

        def is_closed(self):
            return False

        async def wait_for_load_state(self, *a, **k):
            pass

        async def evaluate(self, _js, step):
            calls.append(step)
            if step == "pages":
                return 2
            if step == "scrape":
                if self.at == 0 and not self.broke:
                    self.broke = True
                    raise RuntimeError("Execution context was destroyed, most likely because of a navigation")
                return self.pages[self.at]
            if step == "next":
                self.at += 1
                raise RuntimeError("Execution context was destroyed")      # the click reloaded the page
            return None

    rows = asyncio.run(QB.extract(Page(), lambda t: None))
    assert len(rows) == 41 and calls.count("next") == 1 and calls.count("scrape") == 3


def test_the_assistant_is_not_started_twice_on_the_same_port(base, monkeypatch):
    c = types.SimpleNamespace(runtime_root=str(base / "rt"), systems_cdp_port=9224)
    QB.bar_folder(c).mkdir(parents=True)
    TP.P.write_json(QB.bar_folder(c) / "state.json", {"state": "ready", "port": 9224, "at": TP.P.now()})
    started = []
    monkeypatch.setattr(UI.subprocess, "Popen", lambda *a, **k: started.append(a) or types.SimpleNamespace(poll=lambda: None))
    assert UI.start_qc_bar(c) == {"ok": True, "started": False} and not started
    TP.P.write_json(QB.bar_folder(c) / "state.json", {"state": "ready", "port": 9223, "at": TP.P.now()})   # port changed
    assert UI.start_qc_bar(c)["started"] and started

def test_the_side_bar_script_parses(base):
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    f = base / "bar.js"
    f.write_text(QB.script_for("https://example.invalid", anywhere=True), "utf-8")
    assert not re.search(r"__[A-Z0-9]+__", f.read_text("utf-8").replace("/*__ALLGOOD__*/", ""))
    assert "innerHTML" not in QB.BAR_JS.split("*/")[-1].split("(() =>", 1)[1]   # strict pages (Trusted Types) refuse it
    out = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_the_side_bar_report_names_hosts_by_letter_and_counts_tabs(base):
    """The report is for the reviewing Copilot: it never holds a host, address or path; the app gets counts."""
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"))
    r = QB.Report(cfg, "s1.example.internal")
    rows = [{"host": r.host("https://s1.example.internal/app/inbox?id=1"), "system1": True, "framed": False, "bar": False, "note": "x"},
            {"host": r.host("https://portal.example.internal/home"), "system1": False, "framed": True, "bar": True, "note": ""}]
    r.tabs(rows)
    r.step("failed on https://s1.example.internal/app/x", "failed", "Error at portal.example.internal and C:\\Users\\someone\\x")
    text = r.file.read_text("utf-8")
    assert "example.internal" not in text and "C:\\Users" not in text and "/app/" not in text
    assert "host A (the System 1 address in setup)" in text and "host B" in text and "inside a frame" in text
    state = TP.P.read_json(QB.bar_folder(cfg) / "state.json")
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
    for port, name in ((9224, f"profile-systems-9224-{RP.USER}"), (9223, f"profile-systems-9223-{RP.USER}")):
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

# ---- Prepare all instructions (orchestrator/qc_prepare.py) with a stand-in System 1

def fake_system1(monkeypatch, has_capture=True, all_good=None, all_good_navigates=False, warnings=(), md_text=True,
                 opens_on_questions=False, lands_on_checklists=False):
    """Part 1's own steps are stood in for (they have their own tests); the page answers the new steps' scripts."""
    import qc_prepare as QP
    log = []
    S1 = QP.S1

    async def inbox(context, page=None):
        log.append("inbox")
        return page

    async def search_open(context, page, iid, events, check_sub=None):
        log.append(f"search {iid}")
        return page, "Purchase", "Overview"

    async def overview(context, page, iid, events, timeout=45):
        return page, {"accountNumber": "PS7"}

    async def section(context, page, name, events):
        log.append(name)
        return page

    async def documents(context, page, folder, events):
        (folder / "doc.pdf").write_bytes(b"%PDF")
        log.append("documents downloaded")
        return []

    async def audit(context, page, folder, events):
        log.append("audit downloaded")
        return folder / "Audit Trail.pdf", "direct"

    async def home(context, page, events):
        log.append("CCLA logo")
        return page

    async def live(context, page=None):
        return page
    for name, fn in (("open_or_recover_inbox", inbox), ("search_open", search_open), ("verified_overview_identity", overview),
                     ("section", section), ("download_documents", documents), ("download_audit", audit),
                     ("return_to_my_inbox", home), ("live", live)):
        monkeypatch.setattr(S1, name, fn)

    async def open_case(context, page, iid, say, seconds=20):
        await inbox(context, page)
        log.append(f"search {iid}")
        if lands_on_checklists:                     # View opened it straight on its checklist questions
            page.opened = "landed"
            return page, QP.ON_CHECKLISTS
        return page, "Overview"

    async def verify(context, page, case, opened, say, seconds=20):
        log.append("Overview checked")
        return page, {"accountNumber": "PS7"}
    monkeypatch.setattr(QP, "open_case", open_case)
    monkeypatch.setattr(QP, "verify", verify)
    monkeypatch.setattr(QP, "QUESTIONS_WAIT", 0)

    class Page:
        context = None
        opened = None
        listeners = []

        def on(self, event, fn):
            self.listeners.append(fn)

        def remove_listener(self, event, fn):
            self.listeners.remove(fn)

        async def evaluate(self, js, arg=None):
            if js == QP.INSTRUCTION_OPEN_JS:          # the sidebar: not on the checklists a case landed on
                return self.opened != "landed"
            if js == QP.CLICK_BACK_JS:
                log.append("Back")
                self.opened = "Overview"
                return True
            if js == QP.CHECKLISTS_ENTRY_JS:
                return self.opened in ("Checklists", "questions")
            if js == QP.SIDEBAR_HAS_JS:
                return arg != "Capture" or has_capture
            if js == QP.DOCUMENTS_OPEN_JS:
                return self.opened == "Documents"
            if js == QP.HISTORY_OPEN_JS:
                return self.opened == "History"
            if js == QP.SIDEBAR_CLICK_JS:
                self.opened = "questions" if arg == "Checklists" and opens_on_questions else arg
                log.append(f"sidebar {arg}")
                return True
            if js == QP.CAPTURE_READY_JS:
                return self.opened == "Capture"
            if js == QP.FILL_JS:
                log.append(f"fill {arg}")
                return []
            if js == QP.OPEN_ALL_JS:
                return self.opened == "Checklists"
            if js == QP.CLICK_OPEN_ALL_JS:
                log.append("Open All")
                self.opened = "checklists open"
                return True
            if js == QP.CHECKLISTS_READY_JS:          # the MANUAL ... words, a moment after Open All
                self.looks = getattr(self, "looks", 0) + 1
                return self.opened == "checklists open" and self.looks > 2
            if js == QP.WARNINGS_JS:                  # PROCEED clears its warning
                return [w for w in warnings if not (w == QP.MD and "PROCEED" in log)]
            if js == QP.MD_OPEN_JS:
                return self.opened == QP.MD
            if js == QP.MD_CLEAR_JS:
                return md_text
            if js == QP.PROCEED_JS:
                return self.opened == QP.MD
            if "!(" + QP.PROCEED_JS + ")" in js:
                return True
            if js == QP.CLICK_PROCEED_JS:
                log.append("PROCEED")
                self.opened = "proceeded"
                return True
            if js == QP.RUN_ALL_GOOD:
                log.append(f"all good {arg[0]}" + (" (AI answers)" if arg[1] else ""))
                if self.opened != "landed":             # the userscripts end on the checklists view
                    self.opened = "Checklists"
                if all_good_navigates:              # its message was sent as a console line, then Back reloaded
                    for fn in list(self.listeners):
                        fn(types.SimpleNamespace(text=QP.SAID + '{"text": "done", "ok": true}'))
                    raise RuntimeError("Execution context was destroyed")
                return all_good if all_good is not None else [{"text": "done", "ok": True}]
            raise AssertionError(js[:60])
    return QP, Page(), log


def test_prepare_goes_documents_capture_checklists_all_good_and_back_to_my_inbox(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch)
    case = {"id": "Q1", "type": "TRANSFER", "capture": {"customer": "CUST-1", "account": "PS7", "fund": "Fund A"}}
    _, note = asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    assert log == ["inbox", "search Q1", "Overview checked", "sidebar Documents", "documents downloaded", "sidebar History", "audit downloaded", "sidebar Capture",
                   "fill ['CUST-1', 'PS7', 'Fund A']", "sidebar Checklists", "Open All", "all good repo", "CCLA logo"], log
    assert note == "" and (base / "prepared" / "Q1 - PS7" / "doc.pdf").exists()      # a Transfer uses All good Repo


def test_prepare_skips_a_missing_capture_section_and_judges_all_good_after_its_own_back(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch, has_capture=False, all_good_navigates=True)
    _, note = asyncio.run(QP.prepare_case(None, page, {"id": "Q2", "type": "PURCHASE"}, base / "prepared", lambda t: None))
    assert "sidebar Capture" not in log and "all good purchase" in log and log[-1] == "CCLA logo" and note == ""
    QP, page, log = fake_system1(monkeypatch, all_good=[{"text": "All Good Purchase\nSet 4/6 dropdowns.", "ok": False}])
    with pytest.raises(RuntimeError, match="Set 4/6"):
        asyncio.run(QP.prepare_case(None, page, {"id": "Q3", "type": "PURCHASE", "capture": {"customer": "C", "account": "A", "fund": "F"}},
                                    base / "prepared", lambda t: None))
    assert log.count("all good purchase") == 1                                     # never started twice


def test_prepare_all_retries_a_case_once_then_moves_on_and_marks_each_case(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": i, "account": "A" + i, "type": "PURCHASE", "state": "ready", "capture": None} for i in ("Q1", "Q2", "Q3")]
                  + [{"id": "Q0", "account": "A0", "type": "PURCHASE", "prep": {"state": "done", "note": ""}}])
    tries = {}

    async def prepare_case(context, page, case, root, say, on_tick=None):
        tries[case["id"]] = tries.get(case["id"], 0) + 1
        if case["id"] == "Q2" or (case["id"] == "Q1" and tries["Q1"] == 1):
            raise TimeoutError("the Checklists section did not open within 45 s")
        return page, ""

    async def back(context, page, events):
        return page
    monkeypatch.setattr(QB.QP, "prepare_case", prepare_case)
    monkeypatch.setattr(QB.QP.S1, "return_to_my_inbox", back)
    asyncio.run(bar.prepare_all(types.SimpleNamespace(context=None)))
    prep = {c["id"]: c.get("prep") for c in bar.mine()}
    assert tries == {"Q1": 2, "Q2": 2, "Q3": 1}                                     # Q0 was prepared already
    assert prep["Q1"]["state"] == "done" and prep["Q2"]["state"] == "failed" and "Checklists" in prep["Q2"]["note"]
    assert bar.prep == {"state": "failed", "ids": ["Q1", "Q2", "Q3"], "text": "Prepared 2 of 3 - 1 need you (see My cases)"}


def test_assign_takes_ownership_never_steals_and_keeps_going(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    answers = {"Q1": ["taken"], "Q2": ["steal"], "Q3": [TimeoutError("Overview did not open"), TimeoutError("Overview did not open")],
               "Q4": [RuntimeError("Execution context was destroyed"), "none"]}

    async def take(context, page, iid, say, account=""):
        a = answers[iid].pop(0)
        if isinstance(a, Exception):
            raise a
        return page, a

    async def back(context, page, events):
        return page
    monkeypatch.setattr(QB.QP, "take_ownership", take)
    monkeypatch.setattr(QB.QP.S1, "return_to_my_inbox", back)
    rows = [{"id": i, "account": "A" + i, "type": "PURCHASE"} for i in ("Q1", "Q2", "Q3", "Q4")]
    asyncio.run(bar.assign_run(types.SimpleNamespace(context=None), rows))
    assert [c["id"] for c in bar.mine()] == ["Q1", "Q4"]                    # Steal never taken; Q3 failed twice
    assert bar.assign["text"] == "2 of 4 assigned to you - 2 not"
    assert any("already owned by another processor" in w for w in bar.assign["warnings"])
    asyncio.run(bar.handle(None, "unassign", {"id": "Q1"}))
    assert [c["id"] for c in bar.mine()] == ["Q4"]


def test_cases_assigned_to_me_in_system1_join_my_cases_at_extraction(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)

    async def extract(page, say, s1="System 1"):
        return [{"Instruction ID": "M1", "Type": "PURCHASE", "Stage": "QC", "Assigned_to": "@me", "Account Number": "PS1"},
                {"Instruction ID": "O1", "Type": "REPURCHASE", "Stage": "QC", "Assigned_to": "ROLE:QCOfficer", "Account Number": "A2"},
                {"Instruction ID": "S1", "Type": "Static", "Stage": "Review", "Assigned_to": "ann", "Account Number": "A3"}]
    monkeypatch.setattr(QB, "extract", extract)
    asyncio.run(bar.run_extract(None))
    assert [(c["id"], c["state"]) for c in bar.mine()] == [("M1", "queued")]          # its snapshot starts in the background
    assert "1 already yours" in bar.extract["text"] and bar.counts() == {"statics": 1, "dealing": 2}
    assert [r["id"] for r in bar.cases()] == ["S1", "O1"] or sorted(r["id"] for r in bar.cases()) == ["O1", "S1"]


def test_stop_preparing_stops_at_the_next_step_without_a_retry(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": i, "account": "A" + i, "type": "PURCHASE", "state": "ready"} for i in ("Q1", "Q2")])
    calls = []

    async def prepare_case(context, page, case, root, say, on_tick=None):
        calls.append(case["id"])
        bar.prep_stop = True                        # you press Stop preparing while this case runs
        say("checklists")
        return page, ""

    async def back(context, page, events):
        return page
    monkeypatch.setattr(QB.QP, "prepare_case", prepare_case)
    monkeypatch.setattr(QB.QP.S1, "return_to_my_inbox", back)
    asyncio.run(bar.prepare_all(types.SimpleNamespace(context=None)))
    assert calls == ["Q1"] and bar.mine()[0]["prep"] == {"state": "failed", "note": "stopped by you"}
    assert bar.prep["text"] == "Prepared 0 of 2 - stopped"

def test_take_ownership_clicks_take_but_never_steal(monkeypatch):
    import asyncio
    QP, _page, log = fake_system1(monkeypatch)

    class Page:
        context = None

        def __init__(self, button):
            self.button = button

        async def evaluate(self, js, arg=None):
            if js == QP.OWNER_JS:
                return self.button
            if js == QP.CLICK_TAKE_JS:
                log.append("clicked Take ownership")
                self.button = ""
                return True
            if "take ownership" in js:              # the check that the button went away
                return self.button != "take"
            raise AssertionError(js[:60])
    page, result = asyncio.run(QP.take_ownership(None, Page("steal"), "Q1", lambda t: None))
    assert result == "steal" and "clicked Take ownership" not in log and log[-1] == "CCLA logo"
    page, result = asyncio.run(QP.take_ownership(None, Page("take"), "Q2", lambda t: None))
    assert result == "taken" and "clicked Take ownership" in log and "Overview checked" in log


def test_the_panel_builds_in_a_real_browser_without_an_error(base):
    """Runs the whole panel (logos, All good, every section) in Edge or Chromium; skipped where neither exists.  Catches
    what a syntax check cannot (VDI-bound mistakes such as using a name before it exists)."""
    import asyncio
    import http.server
    edge = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if TP.Path(p).exists()), None)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    if not edge:
        pytest.skip("no Edge here")

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Security-Policy", "default-src 'self'; require-trusted-types-for 'script'")
            self.end_headers()
            self.wfile.write(b"<!doctype html><html><body><div id='hdr'><input id='search'></div><h1>My Inbox</h1></body></html>")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{srv.server_address[1]}/"

    async def go():
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path=edge, headless=True)
            p = await b.new_page()
            said = []
            p.on("console", lambda m: said.append(m.text))
            p.on("pageerror", lambda e: said.append("pageerror " + str(e)))
            await p.goto(origin + "inbox")
            await p.evaluate("() => { document.body.style.margin = '0'; Object.assign(document.getElementById('hdr').style,"
                             " { position: 'fixed', top: '0', left: '0', right: '0', height: '64px' }) }")   # My Inbox's fixed header
            await p.evaluate(QB.script_for(origin))
            await asyncio.sleep(0.5)
            data = {"rows": [{"id": "Q1", "type": "PURCHASE", "account": "PS1", "client": "C1", "assigned": "ROLE:QCOfficer", "stage": "QC"}],
                    "status": {"state": "running", "text": "x"}, "extract": {"state": "done", "text": "1 case"}, "signin": False,
                    "mine": [{"id": "M1", "account": "A1", "type": "PURCHASE", "state": "ready", "prep": {"state": "done", "note": ""},
                              "capture": {"customer": "C", "account": "A1", "fund": "F", "funds": ["F", "G"]}}],
                    "ended": [{"id": "E1", "account": "A2", "worktype": "Purchase", "completed": "Jo", "referred": "No", "status": "End", "copied": False}],
                    "name": "Jo", "prep": {"state": "running", "text": "Preparing 1 of 1"}, "assign": {"state": "done", "text": "1 of 2", "warnings": ["A3: owned"]},
                    "busy": "prepare", "counts": {"statics": 3, "dealing": 4}}
            for m in [x for x in said if x.startswith(QB.ASK)]:   # answer every request the panel made, with a full view
                req = json.loads(m[len(QB.ASK):])
                if req["id"] != "error":
                    await p.evaluate(QB.ANSWER, [req["id"], data])
            await asyncio.sleep(0.5)
            ok = await p.evaluate(QB.HAS_BAR)
            # System 1's fixed header stays uncovered (its search usable): the bar starts under it
            point = "() => [document.elementFromPoint(innerWidth - 60, 30).id, document.elementFromPoint(innerWidth - 60, 200).id]"
            under = await p.evaluate(point)
            await p.evaluate("() => { const s = document.createElement('div'); s.id = 'aua-hub-sidebar-sections'; s.textContent = 'Overview';"
                             " document.body.append(s) }")                         # inside an instruction: full height again
            await asyncio.sleep(1.8)
            under += await p.evaluate(point)
            await b.close()
            return ok, [x for x in said if '"action":"error"' in x or x.startswith("pageerror")], under
    ok, errors, under = asyncio.run(go())
    srv.shutdown()
    assert ok and not errors, errors
    assert under == ["hdr", "ccla-qc-bar", "ccla-qc-bar", "ccla-qc-bar"], under


def test_the_overview_check_needs_only_the_instruction_id_and_decides_at_once(monkeypatch):
    import asyncio
    import qc_prepare as QP
    shown, clicks = {}, []

    async def identity(page):
        return dict(shown)

    async def live(context, page=None):
        return page

    class Page:
        async def evaluate(self, js, arg=None):
            assert js == QP.CLICK_OVERVIEW_JS
            clicks.append("Overview")
            shown.update(instructionId="q1")         # Overview is now on screen (no account shown on it)
            return True
    monkeypatch.setattr(QP.S1, "identity", identity)
    monkeypatch.setattr(QP.S1, "live", live)
    t0 = time.monotonic()
    page, meta = asyncio.run(QP.verify(None, Page(), {"id": "Q1", "account": "PS7"}, "Documents", lambda t: None))
    assert meta["instructionId"] == "q1" and clicks == ["Overview"] and time.monotonic() - t0 < 2
    shown.clear(); shown.update(instructionId="other")
    t0 = time.monotonic()
    with pytest.raises(QP.WrongCase, match="wrong instruction"):
        asyncio.run(QP.verify(None, Page(), {"id": "Q1"}, "Overview", lambda t: None))
    assert time.monotonic() - t0 < 1                                             # at once

def test_the_inbox_search_only_clicks_the_card_with_the_searched_id(base):
    """In a real browser: an older single result still on screen is never clicked."""
    import asyncio
    import qc_prepare as QP
    edge = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if TP.Path(p).exists()), None)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    if not edge:
        pytest.skip("no Edge here")
    card = lambda iid: f"<div class='card'><div>CCLA</div><div>QC</div><div>Instruction ID: {iid}</div><button>View</button></div>"

    async def go():
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path=edge, headless=True)
            p = await b.new_page()
            await p.set_content("<html><body><div id='list'>" + card("OLD-SECOND-CASE") + "</div></body></html>")
            stale = await p.evaluate(QP.MATCH_VIEW_JS, "WANTED-FIRST-CASE")
            await p.evaluate("(h) => { document.getElementById('list').innerHTML = h }", card("other-1") + card("WANTED-FIRST-CASE"))
            fresh = await p.evaluate(QP.MATCH_VIEW_JS, "wanted-first-case")
            marked = await p.evaluate("() => document.querySelector('[data-s4view=\"1\"]').parentElement.innerText")
            await b.close()
            return stale, fresh, marked
    stale, fresh, marked = asyncio.run(go())
    assert stale["hits"] == 0 and stale["views"] == 1                            # the old single View is not this case
    assert fresh["hits"] == 1 and "WANTED-FIRST-CASE" in marked

def test_the_inbox_search_opens_show_more_to_find_the_id(base):
    import asyncio
    import qc_prepare as QP
    edge = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if TP.Path(p).exists()), None)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    if not edge:
        pytest.skip("no Edge here")
    html = ("<div class='card'><div>CCLA</div><div id='more' style='display:none'>Instruction ID: WANTED-1</div>"
            "<button onclick=\"document.getElementById('more').style.display='block';this.remove()\">Show more</button><button>View</button></div>")

    async def go():
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path=edge, headless=True)
            p = await b.new_page()
            await p.set_content("<html><body>" + html + "</body></html>")
            first = await p.evaluate(QP.MATCH_VIEW_JS, "WANTED-1")       # presses Show more; the ID is read next look
            second = await p.evaluate(QP.MATCH_VIEW_JS, "WANTED-1")
            await b.close()
            return first, second
    first, second = asyncio.run(go())
    assert second["hits"] == 1, (first, second)


def test_a_new_version_on_disk_restarts_the_assistant_only_when_nothing_runs(base, monkeypatch):
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    assert not QB.new_version(bar)
    monkeypatch.setattr(QB, "STARTED_WITH", tuple(0 for _ in QB.CODE))       # as if the files changed since the start
    assert QB.new_version(bar)
    bar.busy = "prepare"                                                      # never in the middle of a job
    assert not QB.new_version(bar)
    bar.busy, bar.status = None, {"state": "running", "text": ""}           # nor during a System 2 run
    assert not QB.new_version(bar)


def test_history_is_opened_by_its_label_even_when_position_4_is_capture(base):
    import asyncio
    import qc_prepare as QP
    edge = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if TP.Path(p).exists()), None)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    if not edge:
        pytest.skip("no Edge here")
    side = "".join(f"<span id='sectionTitle{i}' onclick=\"document.getElementById('main').innerText='{label} page'\">{label}</span>"
                   for i, label in enumerate(["Overview", "Documents", "Notes", "Capture", "History", "Checklists"], 1))
    html = f"<div id='aua-hub-sidebar-sections'>{side}</div><main id='main'>Overview page</main>"

    async def go():
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path=edge, headless=True)
            p = await b.new_page()
            await p.set_content(f"<html><body>{html}</body></html>")
            await p.evaluate(QP.SIDEBAR_CLICK_JS, "History")
            shown = await p.evaluate("() => document.getElementById('main').innerText")
            await b.close()
            return shown
    assert asyncio.run(go()) == "History page"


def test_an_instruction_opening_on_any_section_counts_as_open_and_is_checked_on_overview(monkeypatch):
    import asyncio
    import qc_prepare as QP
    state = {"page": "inbox"}

    async def inbox(context, page=None):
        return page

    async def clean(page, timeout=60):
        return page

    async def live(context, page=None):
        return page

    async def detect(page):
        return ""                                    # Part 1 does not know Capture / Checklists / Multiple and Duplicates

    async def identity(page):
        return {"instructionId": "q1"} if state["page"] == "Overview" else {}

    class Field:
        async def fill(self, v):
            self.v = v

        async def input_value(self):
            return self.v

        async def press(self, k):
            pass

    class Page:
        context = None
        field = Field()

        def locator(self, sel):
            return self.field

        async def evaluate(self, js, arg=None):
            if js == QP.MATCH_VIEW_JS:
                return {"hits": 1, "views": 1, "empty": False}
            if js == QP.CLICK_VIEW_JS:
                state["page"] = "Capture"            # the case opens on Capture
                return True
            if js == QP.INSTRUCTION_OPEN_JS:
                return state["page"] != "inbox"
            if js == QP.CLICK_OVERVIEW_JS:
                state["page"] = "Overview"
                return True
            raise AssertionError(js[:60])
    for name, fn in (("open_or_recover_inbox", inbox), ("ensure_clean_inbox_search", clean), ("live", live),
                     ("detect_open_section", detect), ("identity", identity)):
        monkeypatch.setattr(QP.S1, name, fn)

    async def go():
        page, opened = await QP.open_case(None, Page(), "Q1", lambda t: None)
        assert opened == "another section"
        return await QP.verify(None, page, {"id": "Q1"}, opened, lambda t: None)
    t0 = time.monotonic()
    page, meta = asyncio.run(go())
    assert meta["instructionId"] == "q1" and state["page"] == "Overview" and time.monotonic() - t0 < 3


def test_stop_preparing_cuts_a_long_step_short_at_once(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": i, "account": "A" + i, "type": "PURCHASE", "state": "ready"} for i in ("Q1", "Q2")])

    async def prepare_case(context, page, case, root, say, on_tick=None):
        await asyncio.sleep(60)                     # a step that would keep going for a long time
        return page, ""

    async def back(context, page, events):
        return page
    monkeypatch.setattr(QB.QP, "prepare_case", prepare_case)
    monkeypatch.setattr(QB.QP.S1, "return_to_my_inbox", back)

    async def go():
        run = asyncio.create_task(bar.prepare_all(types.SimpleNamespace(context=None)))
        await asyncio.sleep(0.5)
        bar.prep_stop = True                        # you press Stop preparing
        t0 = time.monotonic()
        await run
        return time.monotonic() - t0
    took = asyncio.run(go())
    assert took < 2 and bar.mine()[0]["prep"]["note"] == "stopped by you" and "prep" not in bar.mine()[1]
    assert bar.prep["text"] == "Prepared 0 of 2 - stopped"

def test_multiple_and_duplicates_with_a_warning_is_proceeded_between_history_and_capture(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch, warnings=["Multiple And Duplicates", "Notes"])
    case = {"id": "Q1", "type": "PURCHASE", "capture": {"customer": "C", "account": "A", "fund": "F"}}
    _, note = asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    assert log.index("audit downloaded") < log.index("PROCEED") < log.index("sidebar Capture"), log
    assert note == "warning on: Notes" and case["steps"] == ["documents", "audit", "duplicates", "capture", "allgood"]   # read at the end
    QP, page, log = fake_system1(monkeypatch, warnings=["Multiple And Duplicates"], md_text=False)
    said = []
    _, note = asyncio.run(QP.prepare_case(None, page, {"id": "Q2", "type": "PURCHASE"}, base / "prepared", said.append))
    assert "PROCEED" not in log and note.startswith(QP.CHECK) and "all good purchase" in log    # left for you, the rest goes on
    assert "warning remains" in note and any("needs your review" in s for s in said)            # a real review, said so
    QP, page, log = fake_system1(monkeypatch)                                                    # no warning: not opened
    said, case = [], {"id": "Q3", "type": "PURCHASE"}
    asyncio.run(QP.prepare_case(None, page, case, base / "prepared", said.append))
    assert f"sidebar {QP.MD}" not in log and "md-clear" in case["steps"] and any("PROCEED not needed" in s for s in said)


def test_a_retry_skips_every_step_already_done(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch, warnings=["Multiple And Duplicates"], all_good=[{"text": "Set 4/6", "ok": False}])
    case, saved = {"id": "Q1", "type": "PURCHASE", "capture": {"customer": "C", "account": "A", "fund": "F"}}, []
    with pytest.raises(RuntimeError):
        asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None, on_tick=saved.append))
    assert saved[-1] == ["documents", "audit", "duplicates", "capture"]
    QP, page, log = fake_system1(monkeypatch, warnings=["Multiple And Duplicates"])
    asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    assert log == ["inbox", "search Q1", "Overview checked", "sidebar Checklists", "Open All", "all good purchase", "CCLA logo"], log
    shutil_folder = base / "prepared" / "Q1 - PS7"                                              # files gone = downloaded again
    import shutil
    shutil.rmtree(shutil_folder)
    case["steps"] = ["documents", "audit"]
    QP, page, log = fake_system1(monkeypatch)
    asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    assert "documents downloaded" in log and "audit downloaded" in log


def test_the_new_page_scripts_run_in_a_real_browser(base):
    import asyncio
    import qc_prepare as QP
    edge = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if TP.Path(p).exists()), None)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    if not edge:
        pytest.skip("no Edge here")
    warn = "<span class='awIcon xDesignSystemx_xNavigationSidebarEntry_Icon-statusWarningx' title='Has Warnings'>!</span>"
    entry = lambda label, w="": f"<div class='entry'><span>{label}</span><span>3</span>{w}</div>"
    side = entry("Overview") + entry("Documents") + entry("Multiple And Duplicates", warn) + entry("History") + entry("Checklists")
    content = ("<main><h2>Multiple And Duplicates</h2><button onclick=\"this.remove()\">PROCEED</button>"
               "<p>No Duplicate Instructions Available</p></main>")
    tabs = "".join(f"<li role='tab' title='{t}'>{t}</li>" for t in ("MANUAL", "AUTOMATED", "ADHOC"))
    question = "<section data-fnz-studio-rendered-behavior='SUMMARY'><h3>Q</h3><input role='combobox'></section>"

    async def go():
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path=edge, headless=True)
            p = await b.new_page()
            await p.set_content(f"<html><body><div id='aua-hub-sidebar-sections'>{side}</div>{content}<ul>{tabs}</ul>{question * 2}</body></html>")
            got = [await p.evaluate(QP.WARNINGS_JS), await p.evaluate(QP.MD_OPEN_JS), await p.evaluate(QP.MD_CLEAR_JS),
                   await p.evaluate(QP.CLICK_PROCEED_JS), await p.evaluate(QP.PROCEED_JS), await p.evaluate(QP.CHECKLISTS_READY_JS),
                   await p.evaluate(QP.CHECKLISTS_ENTRY_JS)]
            await p.set_content("<html><body><div id='aua-hub-sidebar-sections'><span>Details</span></div><button>Open All</button></body></html>")
            got += [await p.evaluate(QP.CHECKLISTS_READY_JS), await p.evaluate(QP.CHECKLISTS_ENTRY_JS)]   # sidebar words do not count
            await p.set_content("<html><body><button onclick=\"document.title='went back'\">Back</button></body></html>")
            got += [await p.evaluate(QP.CLICK_BACK_JS), await p.title()]
            await p.set_content("<html><body><div><b>Details</b></div></body></html>")
            got.append(await p.evaluate(QP.CHECKLISTS_READY_JS))
            said = []
            p.on("console", lambda m: said.append(m.text))
            await p.evaluate(QP.RUN_ALL_GOOD, ["purchase", None])                                       # the real script, on an empty page
            await b.close()
            return got, said
    got, said = asyncio.run(go())
    assert got == [["Multiple And Duplicates"], True, True, True, False, True, True, False, True, True, "went back", True], got
    assert any(t.startswith(QP.SAID) for t in said), said                                  # its result is heard even if the page goes

def test_checklists_already_open_on_the_questions_run_all_good_without_open_all(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch, opens_on_questions=True)
    _, note = asyncio.run(QP.prepare_case(None, page, {"id": "Q1", "type": "REPURCHASE"}, base / "prepared", lambda t: None))
    assert "Open All" not in log and "all good repo" in log and log[-1] == "CCLA logo", log


def test_all_good_that_leaves_the_page_without_a_result_is_not_ticked(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch)

    async def gone_page(context, page, kind, plan=None):                  # System 1 threw an error page mid-run: nothing heard
        log.append("all good " + kind)
        return page, []
    monkeypatch.setattr(QP, "run_all_good", gone_page)
    case = {"id": "Q1", "type": "PURCHASE"}
    with pytest.raises(RuntimeError, match="did not finish"):
        asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    assert "allgood" not in case["steps"]                      # the retry runs it again


def test_a_case_landing_on_its_checklists_runs_all_good_there_then_goes_back_to_its_sections(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch, lands_on_checklists=True)
    case = {"id": "Q1", "type": "REPURCHASE"}
    asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    assert log[:5] == ["inbox", "search Q1", "all good repo", "Back", "Overview checked"], log
    assert log.count("all good repo") == 1 and "sidebar Checklists" not in log and log[-1] == "CCLA logo"
    QP, page, log = fake_system1(monkeypatch, lands_on_checklists=True)                     # All good done already: only Back
    asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    assert "all good repo" not in log and log[2:4] == ["Back", "Overview checked"], log


def test_prepare_keeps_the_documents_table_for_mission_control(base, monkeypatch):
    import asyncio
    QP, page, log = fake_system1(monkeypatch)
    case = {"id": "Q1", "type": "REPURCHASE", "created": "11/12/2026 09:00 AM"}
    asyncio.run(QP.prepare_case(None, page, case, base / "prepared", lambda t: None))
    table = json.loads((base / "prepared" / "Q1 - PS7" / "_Documents Table.json").read_text("utf-8"))
    assert table["instruction_id"] == "Q1" and table["instruction_created_date"] == "11/12/2026 09:00 AM"
    assert table["audit_trail"] == "Audit Trail.pdf"


def mission_case(base):
    folder = base / "prepared" / "R1 - PS7"
    folder.mkdir(parents=True)
    (folder / "D1_form.pdf").write_bytes(b"%PDF-1.4 form")
    (folder / "Audit Trail.pdf").write_bytes(b"%PDF-1.4 audit")
    (base / "snap.json").write_text(json.dumps({"Account Summary": {"sections": {}}}), "utf-8")
    (folder / "_Documents Table.json").write_text(json.dumps({
        "instruction_id": "R1", "audit_trail": "Audit Trail.pdf", "written": "x",
        "documents": [{"row": 1, "document_id": "D1", "saved_file": "D1_form.pdf", "date_created": "2026-12-11T09:01:00",
                       "origin": "probable customer document"}]}), "utf-8")
    case = {"id": "R1", "type": "REPURCHASE", "account": "PS7", "client": "C9", "created": "11/12/2026 09:00 AM",
            "snapshot": str(base / "snap.json")}
    return case, folder


def test_mission_control_bundle_has_the_files_the_documents_table_and_the_snapshot(base):
    import qc_mission as QM
    case, folder = mission_case(base)
    case["checks"] = [{"id": "fund", "label": "Fund is held", "state": "ok"}]
    b = QM.bundle_for(case, folder, case["snapshot"])
    assert list(b) == list(QM.B.REQUIRED) and QM.B.problems(b) == []                  # exactly the statics packaging
    assert [d["documentId"] for d in b["instructions"][0]["documents"]] == ["D1"]
    assert b["instructions"][0]["documents"][0]["mapOriginLabel"] == "customer_likely"
    assert b["instructions"][0]["auditHistory"]                                       # its text, or the PDF as AUDIT-R1
    assert {e["documentId"] for e in b["documents"]} <= {"D1", "AUDIT-R1"} and all(e["contentBase64"] for e in b["documents"])
    row = b["documentMap"]["instructions"]["R1"]
    assert row["documents"][0]["origin"] == "probable customer document" and "written" not in row
    assert b["registerSnapshots"][0]["profile"] == {"Account Summary": {"sections": {}}} and b["registerSnapshots"][0]["accountRef"] == "PS7"
    assert b["registerSupportingEvidence"][0]["checks"] == case["checks"]


def test_mission_control_review_converts_then_reviews_and_reports_each_outcome(base, monkeypatch):
    import qc_mission as QM
    MC = QM.MC
    case, folder = mission_case(base)
    cfg = types.SimpleNamespace(mission_control_dealing_review_url="https://review", mission_control_convert_url="https://convert")
    sent = []
    monkeypatch.setattr(MC, "file_sign_in", lambda cfg, opener=None: {"v": "t"})
    monkeypatch.setattr(MC, "converted_bundle", lambda cfg, out, bundle, *a, **k: ({**bundle, "documents": []}, 0))
    monkeypatch.setattr(MC, "send_body", lambda cfg, body, t, opener, sleep, url: sent.append(url) or ("sent", "ok", "200", "RUN1"))
    run = {"status": "Completed", "variables": [{"key": "finalOutput", "value": "Looks fine"}]}
    monkeypatch.setattr(MC, "wait_run", lambda *a, **k: run)
    out = QM.out_dir(base / "bar")
    r = QM.review(cfg, case, folder, out)
    assert r["state"] == "done" and r["text"] == "Looks fine" and sent == ["https://review"]
    assert list((out / MC.RESULTS).glob("R1-*.json"))                                 # kept on S:
    monkeypatch.setattr(MC, "wait_run", lambda *a, **k: None)
    assert QM.review(cfg, case, folder, out)["state"] == "unknown"                    # no answer: never resent alone
    monkeypatch.setattr(MC, "file_sign_in", lambda cfg, opener=None: None)
    assert "token" in QM.review(cfg, case, folder, out)["note"]
    assert "Repurchase reviewer" in QM.ready(types.SimpleNamespace(mission_control_convert_url="x"))


def test_mission_control_retries_a_failed_case_once_and_prepare_again_clears_it(base, monkeypatch):
    import asyncio
    import qc_mission as QM
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": "R1", "account": "A1", "type": "REPURCHASE", "steps": ["documents", "audit"], "prep": {"state": "done"}}])
    (bar.prepared / "R1 - A1").mkdir(parents=True)
    answers = [{"state": "failed", "note": "HTTP 500"}, {"state": "done", "text": "ok", "note": ""}]
    monkeypatch.setattr(QM, "review", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(QB, "MC_RETRY_SECONDS", 0)
    bar.mc_on = True

    async def go():
        bar.send_later(bar.mine()[0])
        await asyncio.gather(*bar.mc_tasks)
    asyncio.run(go())
    c = bar.mine()[0]
    assert not answers and c["mc"]["state"] == "done" and "mc" in c["steps"]
    asyncio.run(bar.handle(None, "again", {"id": "R1"}))
    c = bar.mine()[0]
    assert "prep" not in c and "steps" not in c and "mc" not in c and not (bar.prepared / "R1 - A1").exists()
    bar.mc_on = False
    bar.send_later({"id": "R1", "type": "REPURCHASE"})
    assert not bar.mc_tasks                                                            # switched off: nothing sent


# ---- Snapshot test (the app's Snapshot screen)

def test_snapshot_test_fetches_one_account_fresh_and_the_app_shows_it(base, monkeypatch):
    import asyncio
    import snapshot_test as ST
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    monkeypatch.setattr(ST.sender, "load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(ST.sender, "validate_config", lambda c: (None, []))
    monkeypatch.setattr(ST.sender, "bootstrap_storage", lambda c, p: None)
    monkeypatch.setattr(ST.RP, "open_systems_edge", lambda *a, **k: "joined")
    old = ST.P.Paths(cfg.runtime_root, cfg.cases_root).snapshot("PS1")
    old.parent.mkdir(parents=True)
    old.write_text("{}", "utf-8")                                        # today's earlier one: set aside, fetched again
    plans = []

    async def run_part2(self, plan):
        plans.append(plan)
        self.set("running", "Fetching 1 account snapshot")
        paths = ST.P.Paths.new_run(cfg.runtime_root, cfg.cases_root).create()
        ST.P.write_json(paths.snapshot("PS1"), {"Account Summary": {"sections": {}}, "Nine Account Detail Sections": {}})
        return paths, ""
    monkeypatch.setattr(ST.Tester, "run_part2", run_part2)
    assert ST.main(["ps1", "C9"]) == 0
    assert plans[0]["cases"][0]["account"] == "PS1" and plans[0]["cases"][0]["client_number"] == "C9"
    assert list(old.parent.glob("*.replaced-*.json"))
    monkeypatch.setattr(UI, "SNAPSHOT_TEST", None)
    view = UI.snapshot_test_view(cfg)
    assert view["state"] == "done" and view["snapshot"]["Account Summary"] == {"sections": {}} and "file" not in view
    with pytest.raises(ValueError, match="account"):
        UI.start_snapshot_test(cfg, {"account": " "})


# ---- Automatic checks, "Needs you", activity log, notifications

def checks_snapshot(**over):
    d = {"05 Banking Details": {"Bank Accounts": [{"Bank Account Label": "BANK ACCOUNT 1", "Settlements Account": "Yes"}]},
         "07 Suspended Activity": {"Payments": {"Withdrawals": False}, "Transactional": {"Sells": False}},
         "09 Flags and Custom Details": {"General": {"Gone Away": {"Active": False, "History": ""}}},
         "10 Portfolio": {"Holdings": [{"columns": ["Instrument", "Market Value"], "rows": [{"Instrument": "FUND ALPHA INCOME", "Market Value": "£10,000.00"}]}]},
         "11 Deals": {"Deals": []}}
    d.update(over)
    return {"Nine Account Detail Sections": {k: {"data": v} for k, v in d.items()}}


def test_snapshot_checks_pass_fail_and_never_guess():
    import qc_checks as QC
    case = {"type": "REPURCHASE", "fund": "Fund Alpha Income", "amount": "£2,500.00"}
    got = {c["id"]: c["state"] for c in QC.checks(case, checks_snapshot())}
    assert got == {"fund": "ok", "amount": "ok", "suspended": "ok", "flags": "ok", "bank": "ok", "duplicate": "ok"}
    bad = QC.checks({**case, "amount": "£20,000.00"}, checks_snapshot(**{
        "07 Suspended Activity": {"Payments": {"Withdrawals": False}, "Transactional": {"Sells": True}},
        "09 Flags and Custom Details": {"Fund": {"CCLA Managed Fund": {"Active": True}}},
        "05 Banking Details": {"Bank Accounts": [{"Settlements Account": "No"}]},
        "11 Deals": {"Deals": [{"Fund Name": "FUND ALPHA INCOME", "Net Consideration": "£20,000.00", "Date Created": "D1"}]}}))
    states = {c["id"]: c["state"] for c in bad}
    assert states == {"fund": "ok", "amount": "fail", "suspended": "fail", "flags": "fail", "bank": "warn", "duplicate": "warn"}
    assert all(c.get("issue") for c in bad if c["state"] in ("warn", "fail"))
    unknown = {c["id"]: c["state"] for c in QC.checks({"type": "REPURCHASE", "fund": "", "amount": "?"}, {"Nine Account Detail Sections": {}})}
    assert unknown["fund"] == unknown["amount"] == unknown["suspended"] == "unknown"           # unread = unknown, never a pass
    assert QC.checks(case, None)[0]["state"] == "unknown"


def test_needs_you_lists_what_a_person_must_look_at():
    import qc_checks as QC
    ok = {"prep": {"state": "done"}, "checks": [{"label": "Fund is held", "state": "ok"}]}
    assert QC.needs_you(ok) == {"ready": True, "reasons": [], "waiting": False}
    n = QC.needs_you({**ok, "prep": {"state": "check", "note": "check by hand: Multiple And Duplicates; warning on: Notes"},
                      "checks": [{"label": "No active flags", "state": "warn", "issue": "Active flag: Vulnerable"}]})
    assert not n["ready"] and n["reasons"] == ["check by hand: Multiple And Duplicates", "warning on: Notes", "Active flag: Vulnerable"]
    assert QC.needs_you({"state": "queued"})["waiting"]


def test_a_ready_snapshot_runs_the_checks_and_logs_it_on_the_case(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    told = []
    monkeypatch.setattr(QB, "notify", lambda title, text, **k: told.append(text))
    bar.add_mine([{"id": "R1", "account": "AB1", "type": "REPURCHASE", "fund": "Fund Alpha Income", "amount": "£100.00", "created": "C"}], "test")
    assert bar.mine()[0]["created"] == "C" and bar.mine()[0]["log"][0]["text"] == "Added to My cases (test)"

    async def run_part2(plan):
        paths = QB.P.Paths.new_run(cfg.runtime_root, cfg.cases_root).create()
        target = paths.snapshot("AB1", QB.P.today())
        QB.P.write_json(target, {**checks_snapshot(), "Account Summary": {"sections": {}}})
        return paths, ""
    monkeypatch.setattr(bar, "run_part2", run_part2)
    asyncio.run(bar.run_batch(bar.mine()))
    c = bar.mine()[0]
    assert {k["id"] for k in c["checks"]} >= {"fund", "amount", "flags"} and any("Checks:" in e["text"] for e in c["log"])
    assert told and "AB1" not in " ".join(told)                                      # counts only, never an account
    for i in range(100):
        bar.log("R1", f"step {i}")
    assert len(bar.mine()[0]["log"]) == 80
    assert any("Customer ID" in r for r in bar.view()["mine"][0]["needs"]["reasons"])   # no Capture values: it needs you


def test_notifications_never_take_focus_and_carry_text_only_in_the_environment():
    import notify as N
    seen = {}
    N.notify("Title", "Prepared 2 of 2", run=lambda cmd, **k: seen.update(cmd=cmd, **k))
    if seen:                                                                          # Windows only
        assert "Prepared" not in " ".join(seen["cmd"]) and "Prepared 2 of 2" in seen["env"]["CCLA_XML"]
        assert seen["creationflags"] and "Hidden" in seen["cmd"]
    import xml.etree.ElementTree as ET                                               # the app's look; a click only with a focus file
    plain = ET.fromstring(N.toast_xml("A & B", "<1>", False))
    assert [t.text for t in plain.iter("text")][:2] == ["A & B", "<1>"] and plain.find("actions") is None
    assert {i.get("placement") for i in plain.iter("image")} == {"hero", "appLogoOverride"}
    assert ET.fromstring(N.toast_xml("t", "x", True)).find("actions/action").get("content") == "Open my cases"


def test_a_snapshot_set_aside_later_still_shows_the_accounts_newest_one(base, monkeypatch):
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"))
    paths = QB.P.Paths(cfg.runtime_root, cfg.cases_root)
    kept = paths.snapshot("AB1", "2026-12-12")
    kept.parent.mkdir(parents=True)
    QB.P.write_json(kept, {"Account Summary": {"sections": {}}})
    case = {"id": "R1", "account": "AB1", "snapshot": str(kept)}
    assert QB.snapshot_file(cfg, case) == kept
    kept.rename(kept.with_name(kept.stem + ".replaced-101010.json"))              # the Snapshot test / a later Part 2 run
    assert QB.snapshot_file(cfg, case) is None
    newer = paths.snapshot("AB1", "2026-12-13")
    newer.parent.mkdir(parents=True)
    QB.P.write_json(newer, {"Account Summary": {"sections": {"x": 1}}})
    assert QB.snapshot_file(cfg, case) == newer
    monkeypatch.setattr(UI, "assistant_cases", lambda c: [{**case, "needs": {}}])
    monkeypatch.setattr(QB, "bar_folder", lambda c: base / "bar")
    got = UI.assistant_case(cfg, "R1")
    assert got["snapshot"] == {"Account Summary": {"sections": {"x": 1}}} and got["snapshotFile"] == newer.name
    newer.unlink()
    assert "gone" in UI.assistant_case(cfg, "R1")["snapshotNote"]                  # said plainly, never 'not yet'


def test_details_moves_the_one_open_app_tab_and_opens_a_tab_only_when_there_is_none(base, monkeypatch):
    import asyncio

    class Tab:
        def __init__(self, url):
            self.url, self.hash, self.front = url, "", False
        def is_closed(self):
            return False
        async def evaluate(self, js, arg):
            self.hash = arg
        async def goto(self, url, **k):
            self.url = url
        async def bring_to_front(self):
            self.front = True

    class Ctx:
        def __init__(self, pages):
            self.pages = pages
        async def new_page(self):
            self.pages.append(Tab("about:blank"))
            return self.pages[-1]
    monkeypatch.setattr(QB, "APP", ["http://127.0.0.1:8765/"])
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"))
    bar = QB.Bar(cfg, None)
    s1, app = Tab("https://system1.example.invalid/inbox"), Tab("http://127.0.0.1:8765/#assistant/A1")
    bar.context = Ctx([s1, app])
    assert asyncio.run(bar.show_app("assistant/B2")) and app.hash == "#assistant/B2" and app.front
    assert len(bar.context.pages) == 2 and not s1.front                                # the same tab, no new one
    bar.context = Ctx([s1])
    assert asyncio.run(bar.show_app("assistant/needs"))
    assert bar.context.pages[-1].url == "http://127.0.0.1:8765/#assistant/needs" and bar.context.pages[-1].front


def test_prepared_files_are_kept_when_the_assistant_starts_or_stops():
    src = (TP.Path(QB.__file__)).read_text("utf-8")
    assert "rmtree(bar.prepared" not in src                                          # only Case ended / Unassign remove them


# ---- The Repurchase reviewer's answer

def reviewer_answer(**over):
    values = {1: "Yes", 2: "Yes", 3: "Yes", 4: "No", 5: "No", 6: "Not Applicable", 7: "No", 8: "Yes", 9: "No", 10: "Not Applicable"}
    values.update(over.pop("values", {}))
    r = {"overall_outcome": "GOOD_TO_GO", "summary": "fine", "confidence": "high",
         "studio_answers": [{"number": n, "question": f"Q{n}", "value": v, "reasoning": ""} for n, v in values.items()],
         "adhoc_reasons": [], "register_actions": [], "sufficiency": {"result": "SUFFICIENT"},
         "red_flags": [], "manual_review_reasons": [], "unverifiable_items": []}
    r.update(over)
    return r


def test_the_reviewer_answer_is_read_and_turned_into_checklist_answers():
    import qc_mission as QM
    import qc_prepare as QP
    run = {"status": "Completed", "variables": [{"key": "finalOutput", "value": json.dumps(reviewer_answer())}]}
    assert QM.review_of(run)["overall_outcome"] == "GOOD_TO_GO"
    assert QM.review_of({"status": "Completed", "variables": [{"key": "finalOutput", "value": "plain text"}]}) is None
    assert QP.ai_plan(reviewer_answer()) is None                                       # = All good: nothing to change
    refer = reviewer_answer(overall_outcome="REFER_TO_CCLA", values={1: "No", 9: "Yes"},
                            adhoc_reasons=[{"number": 1, "reason_category": "signatures", "text": "Second signature missing."}])
    plan = QP.ai_plan(refer)
    assert plan["values"]["1"] == "No" and plan["values"]["9"] == "Yes" and plan["adhocText"] == "1. Second signature missing."


def test_the_reviewer_answer_feeds_needs_you():
    import qc_checks as QC
    case = {"prep": {"state": "done"}, "checks": [{"id": "amount", "label": "Amount", "state": "ok"}]}
    assert QC.needs_you({**case, "mc": {"state": "done", "review": reviewer_answer()}})["ready"]
    n = QC.needs_you({**case, "mc": {"state": "done", "review": reviewer_answer(
        overall_outcome="REFER_TO_CCLA", adhoc_reasons=[{"number": 1, "text": "x"}], red_flags=["altered date"],
        sufficiency={"result": "INSUFFICIENT"})}})
    assert not n["ready"] and n["reasons"][0] == "AI: Refer to CCLA (1 referral reason)"
    assert "AI red flag: altered date" in n["reasons"] and any("disagree on sufficiency" in r for r in n["reasons"])


def test_an_answer_that_differs_from_all_good_updates_the_checklists_when_the_tab_is_free(base, monkeypatch):
    import asyncio
    import qc_mission as QM
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": "R1", "account": "A1", "type": "REPURCHASE", "steps": ["documents"], "prep": {"state": "done"}}])
    (bar.prepared / "R1 - A1").mkdir(parents=True)
    answer = reviewer_answer(overall_outcome="REFER_TO_CCLA", values={1: "No", 9: "Yes"}, adhoc_reasons=[{"number": 1, "text": "x"}])
    monkeypatch.setattr(QM, "review", lambda *a, **k: {"state": "done", "review": answer, "text": "s", "note": ""})
    filled = []

    async def fill_from_ai(context, page, case, plan, say):
        filled.append((case["id"], plan["values"]["9"], plan["adhocText"]))
        return page

    async def in_system1(page, job):
        try:
            await job
        finally:
            bar.busy = None
    monkeypatch.setattr(QB.QP, "fill_from_ai", fill_from_ai)
    monkeypatch.setattr(bar, "in_system1", in_system1)
    bar.mc_on = True
    bar.page = types.SimpleNamespace(context=None, is_closed=lambda: False)

    async def go():
        bar.send_later(bar.mine()[0])
        await asyncio.gather(*bar.mc_tasks)
        assert bar.fill_queue == ["R1"] and bar.mine()[0]["fill"]["state"] == "waiting"
        bar.busy = "prepare"                                                            # the tab is in use: it waits
        worker = asyncio.create_task(bar.fill_worker())
        await asyncio.sleep(3.5)
        assert not filled
        bar.busy = None
        await asyncio.sleep(3.5)
        worker.cancel()
    asyncio.run(go())
    assert filled == [("R1", "Yes", "1. x")] and bar.mine()[0]["fill"]["state"] == "done"
    assert any("Checklists updated from the AI answers" in e["text"] for e in bar.mine()[0]["log"])


def test_all_good_repo_takes_the_ai_answers_in_a_real_browser():
    import asyncio
    import qc_prepare as QP
    edge = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if TP.Path(p).exists()), None)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    if not edge:
        pytest.skip("no Edge here")

    async def go():
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path=edge, headless=True)
            p = await b.new_page()
            await p.set_content("<html><body><p>no checklists here</p></body></html>")
            said = await p.evaluate(QP.RUN_ALL_GOOD, ["repo", {"values": {"1": "No", "9": "Yes"}, "adhocText": "1. x"}])
            await b.close()
            return said
    said = asyncio.run(go())
    assert said and not said[0]["ok"] and "Start on MANUAL" in said[0]["text"]          # it ran and stopped safely



def test_stop_preparing_ends_a_step_that_ignores_one_cancel_and_reloads_the_page_to_end_its_scripts(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": "Q1", "account": "A1", "type": "PURCHASE", "state": "ready"}])
    seen = []

    class Page:
        context = None

        async def reload(self, **k):
            seen.append("reload")                   # ends a script still running inside System 1 (All good)

    async def prepare_case(context, page, case, root, say, on_tick=None):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:              # a step that swallows the first cancel keeps going...
            await asyncio.sleep(60)
        seen.append("went on")                      # ...it must never get here
        return page, ""

    async def live(context, page):
        return page

    async def back(context, page, events):
        seen.append("inbox")
        return page
    monkeypatch.setattr(QB.QP, "prepare_case", prepare_case)
    monkeypatch.setattr(QB.QP.S1, "live", live)
    monkeypatch.setattr(QB.QP.S1, "return_to_my_inbox", back)

    async def go():
        run = asyncio.create_task(bar.prepare_all(Page()))
        await asyncio.sleep(0.4)
        bar.prep_stop = True
        t0 = time.monotonic()
        await run
        return time.monotonic() - t0
    assert asyncio.run(go()) < 3
    assert seen == ["reload", "inbox"] and bar.mine()[0]["prep"]["note"] == "stopped by you"


def test_prepare_again_prepares_that_case_now_or_adds_it_to_the_prepare_going_on(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": i, "account": "A" + i, "type": "PURCHASE", "state": "ready", "prep": {"state": "done"},
                    "steps": ["documents"]} for i in ("Q1", "Q2", "Q3")])
    bar.save_mine([{**c, "prep": {"state": "failed"}} if c["id"] == "Q3" else c for c in bar.mine()])
    done = []

    async def prepare_case(context, page, case, root, say, on_tick=None):
        done.append(case["id"])
        return page, ""
    monkeypatch.setattr(QB.QP, "prepare_case", prepare_case)
    monkeypatch.setattr(QB, "notify", lambda *a, **k: None)
    page = types.SimpleNamespace(context=None)

    async def go():
        await bar.handle({"page": page}, "again", {"id": "Q1"})
        assert bar.busy == "prepare" and bar.prep["ids"] == ["Q1"]
        await bar.job
    asyncio.run(go())
    assert done == ["Q1"] and bar.mine()[0]["prep"]["state"] == "done" and bar.mine()[2]["prep"]["state"] == "failed"
    bar.prep, bar.busy = {"state": "running", "ids": ["Q3"]}, "prepare"   # a Prepare is going on: Q2 joins its list
    asyncio.run(bar.handle({"page": page}, "again", {"id": "Q2"}))
    assert bar.prep["ids"] == ["Q3", "Q2"] and "prep" not in bar.mine()[1]
    asyncio.run(bar.handle({"page": page}, "again", {"id": "Q3"}))      # the one being prepared now: left alone
    assert bar.mine()[2]["prep"]["state"] == "failed"


def test_closing_the_assistant_stops_the_job_removes_the_pointer_and_marks_the_case(base):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": "Q1", "account": "A1", "type": "PURCHASE", "prep": {"state": "running"}}])
    closed = []

    class Cursor:
        async def close(self):
            closed.append(True)

    async def go():
        async def stuck():
            await asyncio.sleep(60)                 # an extract, say: cut short
        bar.cursor, bar.job = Cursor(), asyncio.create_task(stuck())
        await bar.shutdown()
        return bar.job.cancelled()
    assert asyncio.run(go()) and closed and bar.prep_stop
    assert bar.mine()[0]["prep"] == {"state": "failed", "note": "stopped - the assistant closed"}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process handles")
def test_the_assistant_sees_when_the_app_that_started_it_has_closed(base, monkeypatch):
    import ctypes
    import subprocess
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    monkeypatch.setattr(QB, "APP_PROCESS", ctypes.windll.kernel32.OpenProcess(0x00100000, False, app.pid))
    (base / "owner").write_text(QB.OWNER, "utf-8")
    assert not QB.app_closed() and not QB.stopping(base)
    app.kill()
    app.wait()
    assert QB.app_closed() and QB.stopping(base)                                 # Run.cmd's window closed: it stops


def test_stop_shows_on_the_case_at_once_even_while_going_back_to_my_inbox_takes_long(base, monkeypatch):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": "Q1", "account": "A1", "type": "PURCHASE", "state": "ready"}])
    during = []

    async def prepare_case(context, page, case, root, say, on_tick=None):
        await asyncio.sleep(60)
        return page, ""

    async def back(context, page, events):          # System 1 slow to come back: the card already says stopped
        during.append((bar.mine()[0]["prep"], bar.prep["text"]))
        return page
    monkeypatch.setattr(QB.QP, "prepare_case", prepare_case)
    monkeypatch.setattr(QB.QP.S1, "return_to_my_inbox", back)

    async def go():
        run = asyncio.create_task(bar.prepare_all(types.SimpleNamespace(context=None)))
        await asyncio.sleep(0.4)
        bar.prep_stop = True
        await run
    asyncio.run(go())
    assert during == [({"state": "failed", "note": "stopped by you"}, "Stopped - going back to My Inbox…")]


def test_the_panels_share_one_answer_a_second_and_my_cases_are_not_read_from_s_each_time(base):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": "Q1", "account": "A1", "type": "PURCHASE"}])
    built = []
    view = bar.view
    bar.view = lambda: built.append(1) or view()
    first = asyncio.run(bar.handle(None, "list"))
    assert asyncio.run(bar.handle(None, "list")) is first and len(built) == 1      # a second tab: the same answer
    (bar.folder / "mine.json").write_text("{broken", "utf-8")                       # S: is not read again
    assert [c["id"] for c in bar.mine()] == ["Q1"]
    bar.save_mine([])                                                               # a change: a fresh answer
    assert asyncio.run(bar.handle(None, "list"))["mine"] == [] and len(built) == 2


def test_the_app_draws_the_panel_on_system1_tabs_before_the_assistant_is_ready(monkeypatch):
    cfg = types.SimpleNamespace(systems_cdp_port=9223, system1_url="https://s1.example/app/inbox", system1_name="Inbox",
                                system2_name="Reg")
    tabs = [{"type": "page", "url": "https://s1.example/app/case?id=1", "webSocketDebuggerUrl": "ws://127.0.0.1:9223/devtools/page/A"},
            {"type": "page", "url": "https://other.example/", "webSocketDebuggerUrl": "ws://127.0.0.1:9223/devtools/page/B"}]
    has, drawn = {"A": False}, []

    def page_eval(ws, port, expression, timeout=3.0):
        tab = ws.rsplit("/", 1)[1]
        if expression == "(" + QB.HAS_BAR + ")()":
            return has.get(tab, False)
        drawn.append(tab)
        has[tab] = True                             # drawn: the next look finds it
    monkeypatch.setattr(QB.sender, "cdp_http", lambda port, path, timeout=1.5: tabs)
    monkeypatch.setattr(QB.sender, "cdp_page_eval", page_eval)
    looks = []
    assert QB.draw_early(cfg, lambda: looks.append(1) or len(looks) > 3, every=0) == 1
    assert drawn == ["A"]                           # the System 1 tab only, once


def test_case_ended_in_the_app_is_done_by_the_assistant_and_leaves_my_cases(base):
    import asyncio
    cfg = types.SimpleNamespace(runtime_root=str(base / "rt"), cases_root=str(base / "cases"), system2_name="Reg", system1_name="Inbox")
    bar = QB.Bar(cfg, None)
    bar.save_mine([{"id": i, "account": "A" + i, "type": "PURCHASE"} for i in ("Q1", "Q2")])
    (bar.folder / "asks").mkdir(parents=True)
    QB.P.write_json(bar.folder / "asks" / "1.json", {"action": "ended", "id": "Q1"})
    QB.P.write_json(bar.folder / "asks" / "2.json", {"action": "unassign", "id": "Q2"})   # not allowed from the app

    async def go():
        worker = asyncio.create_task(bar.app_worker())
        await asyncio.sleep(1.2)
        worker.cancel()
    asyncio.run(go())
    assert [c["id"] for c in bar.mine()] == ["Q2"] and [r["id"] for r in bar.ended()] == ["Q1"]
    assert not list((bar.folder / "asks").glob("*.json"))
