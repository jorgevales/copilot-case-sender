"""Tests for the November 2026 update: the BAM Report (.xlsx) input, the 10 run choices, the already-done log, the
menu's run modes (System 1 only / System 2 only / both / System 3 only), running cases again, and System 3 =
Mission Control (a local fake endpoint).  Synthetic data only; files only under SENDER_TEST_ROOT.

    set SENDER_TEST_ROOT=<a folder on approved storage>
    <PYTHON_EXECUTABLE> -B -m pytest -p no:cacheprovider tests
"""
import csv
import datetime
import email.parser
import email.policy
import http.server
import io
import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import types
import urllib.error
import urllib.parse
import zipfile
from pathlib import Path

import pytest

import bam_helpers as BH
import test_pipeline as TP                           # its helpers (base fixture, fake parts, plan/hand-over helpers)
from test_pipeline import base                       # noqa: F401  (pytest fixture)

S = TP.S
P = TP.P
H = TP.H
hexid = TP.hexid
from shared import bam_report as BAM                  # noqa: E402
from shared import run_scope as RS                    # noqa: E402
from shared import done_log as DL                     # noqa: E402
MC = TP.load("mission_control", "3_mission_control/mission_control.py")


# ---------------------------------------------------------------------------------------------- the BAM Report

# Use sample BAM reports to check how the daily workflow finds and reads the cases.
def test_the_report_is_read_from_row_5_of_the_first_sheet_with_its_dates_and_extras(base):
    path = BH.write_bam(base / "bam.xlsx", [
        BH.case(hexid(1), "ab 100000", client="C1", fund="Fund A", source="Email", subject="Change of address please"),
        BH.case(hexid(2), "AB200000", "Voided"),
        BH.case(hexid(3), "AB300000", source="", subject=""),
        BH.case("not-an-id", "AB400000"),
        BH.case(hexid(1).upper(), "AB100000"),
        BH.case(hexid(6), ""),
    ])
    cases, excluded, warnings = P.read_report(path)
    assert [c["iid"] for c in cases] == [hexid(1), hexid(3)] and not warnings
    one = cases[0]
    assert one["account"] == "AB100000" and one["client_number"] == "C1" and one["client_name"] == "Synthetic Client One"
    assert one["fund"] == "Fund A" and one["fund_type"] == "Income" and one["case_source"] == "Email"
    assert one["email_subject"] == "Change of address please" and one["sub_worktype_csv"] == "Change of Address"
    assert one["received_date"] == "20/11/2026 09:15 AM" and one["end_date"] == "25/11/2026 12:23 PM"
    assert one["row_number"] == 6 and cases[1]["case_source"] == ""
    reasons = {e["row_number"]: e["reason"] for e in excluded}
    assert reasons == {7: "Process Status is Voided", 9: "not a valid RequestId (32 characters)",
                       10: "the same RequestId is on an earlier row", 11: "no Client Account Number"}


def test_columns_are_found_by_name_and_another_count_is_only_a_warning(base):
    heads = ["Sub Worktype", "Process Status", "RequestId", "Client Account Number"]     # moved, and only 4
    path = BH.write_bam(base / "bam.xlsx", [BH.case(hexid(1))], headers=heads)
    cases, _, warnings = P.read_report(path)
    assert [c["iid"] for c in cases] == [hexid(1)] and cases[0]["received_date"] == ""
    assert "4 columns instead of the usual 31" in warnings[0] and "Received Date" in warnings[1]


def test_a_missing_needed_header_stops_with_its_name_and_row_5_is_mentioned(base):
    heads = [h for h in BH.HEADERS if h != "Process Status"]
    with pytest.raises(P.CsvError, match=r"row 5 .*Process Status"):
        P.read_report(BH.write_bam(base / "bam.xlsx", [BH.case(hexid(1))], headers=heads))
    with pytest.raises(P.CsvError, match="RequestId"):        # headers not in row 5 (one title row too many)
        P.read_report(BH.write_bam(base / "b2.xlsx", [BH.case(hexid(1))], title_rows=5))


def test_only_an_xlsx_is_accepted_and_a_broken_one_is_named(base):
    csv = base / "report.csv"
    csv.write_text("RequestId\n", "utf-8")
    with pytest.raises(P.CsvError, match=r"\.xlsx"):
        P.read_report(csv)
    bad = base / "bad.xlsx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(P.CsvError, match="not a readable .xlsx"):
        P.read_report(bad)


def test_shared_strings_and_sparse_cells_are_read(base):
    """A report saved by Excel keeps text in sharedStrings.xml and leaves empty cells out."""
    sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
             '<row r="5"><c r="A5" t="s"><v>0</v></c><c r="N5" t="s"><v>1</v></c><c r="V5" t="s"><v>2</v></c>'
             '<c r="AA5" t="s"><v>3</v></c></row>'
             f'<row r="6"><c r="A6" t="s"><v>4</v></c><c r="N6"><v>12345</v></c><c r="V6" t="s"><v>5</v></c>'
             '<c r="AA6" t="s"><v>6</v></c></row></sheetData></worksheet>')
    strings = ["RequestId", "Client Account Number", "Process Status", "Sub Worktype", hexid(7), "Ended", "Bank Details"]
    sst = ('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
    path = base / "excel.xlsx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   '<sheet name="R" sheetId="1" r:id="rId9"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships"><Relationship Id="rId9" Type="x" Target="/xl/worksheets/data.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", sst)
        z.writestr("xl/worksheets/data.xml", sheet)
    cases, _, _ = P.read_report(path)
    assert cases[0]["iid"] == hexid(7) and cases[0]["account"] == "12345" and cases[0]["sub_worktype_csv"] == "Bank Details"


def test_the_newest_report_in_the_folder_is_offered_and_excel_lock_files_are_ignored(base):
    folder = base / "BAM Reports"
    folder.mkdir()
    old = BH.write_bam(folder / "old.xlsx", [])
    new = BH.write_bam(folder / "new.xlsx", [])
    os.utime(old, (1_700_000_000, 1_700_000_000))
    (folder / "~$new.xlsx").write_bytes(b"lock")
    assert BAM.newest_report(folder) == new
    assert BAM.newest_report(base / "missing") is None


# ---------------------------------------------------------------------------------------------- the run choices

def scope_cases():
    rows = [BH.case(hexid(1), "AB1", client="C1", sub="Change of Address", fund="Fund A", source="Email",
                    received=datetime.datetime(2026, 11, 1, 9)),
            BH.case(hexid(2), "AB2", client="C2", sub="Bank Details", fund="Fund B", source="Post",
                    received=datetime.datetime(2026, 11, 10, 9)),
            BH.case(hexid(3), "AB1", client="C1", sub="bank details", fund="Fund A", source="",
                    received=datetime.datetime(2026, 11, 20, 9)),
            BH.case(hexid(4), "AB4", client="C4", sub="Change of Address", fund="Fund C", source="Email",
                    received=datetime.datetime(2026, 12, 1, 9))]
    return rows


@pytest.fixture
def cases(base):
    return P.read_report(BH.write_bam(base / "bam.xlsx", scope_cases() + [BH.case(hexid(9), "AB9", "Voided")]))[:2]


def ids(scope):
    return [c["iid"][-1] for c in scope.cases]


# Check the ways a user or the app can choose cases from a report.
def test_every_one_line_run_choice(cases):
    got, excluded = cases
    assert ids(RS.from_text("all", got)) == ["1", "2", "3", "4"]
    assert ids(RS.from_text(f"one:{hexid(2)}", got)) == ["2"]
    assert ids(RS.from_text("first:2", got)) == ["1", "2"]
    assert ids(RS.from_text(f"ids:{hexid(4)}, {hexid(1)}", got)) == ["1", "4"]           # report order kept
    assert ids(RS.from_text("client:C1", got)) == ["1", "3"]
    assert ids(RS.from_text("account:ab 1,AB4", got)) == ["1", "3", "4"]
    assert ids(RS.from_text("type:Bank Details", got)) == ["2", "3"]                     # case and spaces ignored
    assert ids(RS.from_text("fund:fund a", got)) == ["1", "3"]
    assert ids(RS.from_text("source:email", got)) == ["1", "4"]
    assert ids(RS.from_text("source:blank", got)) == ["3"]
    s = RS.from_text("received:05/11/2026-20/11/2026", got)
    assert ids(s) == ["2", "3"] and s.label == "Cases received between 05/11/2026 and 20/11/2026"
    pasted = RS.from_text(f"ids:{hexid(1)},{hexid(9)},{hexid(8)}", got, excluded)
    assert ids(pasted) == ["1"] and any("Voided" in n for n in pasted.notes) and any("not in this BAM" in n for n in pasted.notes)
    with pytest.raises(RS.ScopeError):
        RS.from_text("client:nobody", got)
    with pytest.raises(RS.ScopeError):
        RS.from_text("first:x", got)


def answers(*lines):
    it = iter(lines)
    return lambda prompt="": next(it)


def test_the_console_choices_ask_plain_questions_and_try_again_after_a_mistake(cases):
    got, excluded = cases
    said = []
    assert ids(RS.choose(got, excluded, answers(""), said.append)) == ["1", "2", "3", "4"]          # Enter = every case
    assert ids(RS.choose(got, excluded, answers("1", ""), said.append)) == ["1"]                    # Enter = first case
    assert ids(RS.choose(got, excluded, answers("2", "3"), said.append)) == ["1", "2", "3"]
    assert ids(RS.choose(got, excluded, answers("4", hexid(2), hexid(4), ""), said.append)) == ["2", "4"]
    assert ids(RS.choose(got, excluded, answers("7", "1"), said.append)) == ["2", "3"]              # numbered list
    assert any("Bank Details" in s and "(2 cases)" in s for s in said)
    assert ids(RS.choose(got, excluded, answers("5", "C4"), said.append)) == ["4"]
    assert any("Synthetic Client One" in s for s in said)                                          # name beside number
    assert ids(RS.choose(got, excluded, answers("10", "01/11/2026", "02/11/2026"), said.append)) == ["1"]
    said.clear()
    assert ids(RS.choose(got, excluded, answers("99", "5", "nobody", "9", "2"), said.append)) == ["2"]
    assert any("type a number" in s for s in said) and any("try again" in s for s in said)


# ---------------------------------------------------------------------------------------------- the already-done log

# Check how completed work is recorded and made available in Excel.
def test_the_log_counts_real_work_only_and_is_written_for_excel(base):
    log = DL.DoneLog(base / "runtime", "coordinator")
    mc = DL.DoneLog(base / "runtime", "mission-control")
    log.add("system1", hexid(1), "downloaded", "AB1", "2 document(s)", "run-a", "Change of Address")
    log.add("system2", hexid(1), "captured", "AB1", "", "run-a")
    mc.add("system3", hexid(2), "prepared", "AB2", "not connected", "run-a")
    mc.add("system3", hexid(3), "uncertain", "AB3", "no answer", "run-a")
    (log.folder / "coordinator.jsonl").open("a", encoding="utf-8").write('{"half a line')
    before = log.done_before([hexid(1), hexid(2), hexid(3)], ["system1", "system2", "system3"])
    assert set(before) == {hexid(1), hexid(3)} and set(before[hexid(1)]) == {"system1", "system2"}
    assert log.done_before([hexid(1)], ["system3"]) == {}
    cases_root = base / "cases"
    cases_root.mkdir()
    path, main = log.write_xlsx(cases_root, {"system1": "Studio", "system2": "Register", "system3": "Mission Control"})
    assert main and path.name == DL.XLSX_NAME
    with zipfile.ZipFile(path) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert "Studio" in sheet and "Register" in sheet and "send uncertain" in sheet and hexid(3) in sheet


def test_an_open_log_workbook_gets_a_time_stamped_copy(base, monkeypatch):
    log = DL.DoneLog(base / "runtime", "coordinator")
    log.add("system1", hexid(1), "downloaded")
    real = os.replace

    def locked(src, dst):
        if Path(dst).name == DL.XLSX_NAME:
            raise PermissionError("open in Excel")
        return real(src, dst)
    monkeypatch.setattr(DL.os, "replace", locked)
    path, main = log.write_xlsx(base, DL.default_names())
    assert not main and path.name.startswith("Already sent log - ")


# ---------------------------------------------------------------------------------------------- plan + hand-over by mode

def mk_cases(*specs):
    return [{"iid": iid, "account": acc, "client_number": "", "status": "Ended", "row": {}, "row_number": n,
             "sub_worktype_csv": "No Instructions Type"} for n, (iid, acc) in enumerate(specs, 6)]


# Check that each mode's plan asks only for the work it needs.
def test_the_plan_follows_the_chosen_systems(base):
    paths, _ = TP.make_paths(base)
    c = mk_cases((hexid(1), "AB1"), (hexid(2), "AB2"), (hexid(3), "AB3"))
    TP.fake_download(paths, hexid(2), "AB2")                           # documents already in .work
    (paths.cases_root / f"{hexid(3)} - AB3").mkdir()                   # complete from an earlier run
    P.write_json(paths.cases / f"{hexid(3)}.json", {"folder": f"{hexid(3)} - AB3"})
    need = lambda plan: [x["needs"] for x in plan["cases"]]
    full = H.build_plan(c, [], paths, systems="123")
    assert need(full) == ["download", "download", "send"]
    assert full["parts"] == {"part1": True, "part2": True} and full["send"] is True
    s1 = H.build_plan(c, [], paths, systems="1")
    assert need(s1) == ["download", "download", "done"] and s1["parts"] == {"part1": True, "part2": False}
    assert s1["send"] is False and s1["cases"][2]["word"] == "already complete"
    s3 = H.build_plan(c, [], paths, systems="3")
    assert need(s3) == ["held", "download", "send"] and s3["parts"] == {"part1": False, "part2": False}
    assert "run System 1 first" in s3["cases"][0]["note"]
    skip = H.build_plan(c, [], paths, systems="3", skip={hexid(3)})
    assert need(skip) == ["held", "download", "done"]


def test_system1_only_leaves_cases_waiting_and_system3_only_uses_the_latest_snapshot(base):
    paths, control = TP.make_paths(base)
    plan = TP.plan_for(paths, (hexid(1), "AB1"), (hexid(2), "AB2"))
    plan.update(reviewer="mission_control", systems="1", send=False)
    P.write_json(paths.plan, plan)
    TP.fake_download(paths, hexid(1), "AB1")
    hand = H.Handover(paths, control, plan, alive=lambda part: part == "part1")
    assert hand.step() is False                                       # Part 1 still on case 2
    assert P.read_json(paths.sub("status") / "waiting.json") == {hexid(1): "documents downloaded - no account snapshot yet (run System 2)"}
    TP.fake_download(paths, hexid(2), "AB2")
    TP.fake_snapshot(paths, "AB2", "2026-11-01")                      # an older day's snapshot is enough without System 2
    control.finished("part1")
    hand.alive = lambda part: False
    assert hand.step() is True
    assert (paths.cases_root / f"{hexid(2)} - AB2" / "AB2_Complete_Account_Profile.json").is_file()
    handed = P.read_json(paths.cases / f"{hexid(2)}.json")
    assert "guidance" not in handed and handed["snapshot_day"] == "2026-11-01"      # no instructions file needed
    rows = {r["instruction_id"]: r for r in P.daily_report(paths, plan, control)}
    assert rows[hexid(1)]["outcome"] == P.WAITING and rows[hexid(2)]["outcome"] == P.READY
    assert not any(P.needs_you(r) for r in rows.values())


def test_system2_only_waits_for_its_snapshots_and_never_needs_documents(base):
    paths, control = TP.make_paths(base)
    plan = TP.plan_for(paths, (hexid(1), "AB1"), (hexid(2), "AB2"))
    plan.update(reviewer="mission_control", systems="2", send=False)
    TP.fake_download(paths, hexid(2), "AB2")
    log = DL.DoneLog(paths.runtime_root, "coordinator")
    plan["created"] = P.now()
    hand = H.Handover(paths, control, plan, alive=lambda part: part == "part2", done_log=log)
    assert hand.step() is False
    TP.fake_snapshot(paths, "AB1")
    TP.fake_snapshot(paths, "AB2")
    control.finished("part2")
    assert hand.step() is True
    assert P.read_json(paths.sub("status") / "waiting.json") == {hexid(1): "its documents are not downloaded yet (run System 1)"}
    assert (paths.cases_root / f"{hexid(2)} - AB2").is_dir()
    assert set(log.done_before([hexid(1), hexid(2)], ["system2"])) == {hexid(1), hexid(2)}


# Check what happens to earlier files when the operator repeats a case.
def test_running_a_case_again_moves_the_earlier_files_aside_never_deletes_them(base):
    paths, _ = TP.make_paths(base)
    TP.fake_download(paths, hexid(1), "AB1")
    TP.fake_snapshot(paths, "AB1")
    hand_dir = paths.cases_root / f"{hexid(1)} - AB1"
    os.rename(paths.work / f"{hexid(1)} - AB1", hand_dir)
    P.write_json(paths.cases / f"{hexid(1)}.json", {"folder": hand_dir.name})
    c = mk_cases((hexid(1), "AB1"))
    plan = H.build_plan(c, [], paths, systems="123",
                        rerun={hexid(1)}, extra={"rerun": [hexid(1)]})
    assert plan["cases"][0]["needs"] == "download"
    assert H.set_aside_for_rerun(paths, plan) == []
    older = paths.older / hexid(1)
    assert (older / hand_dir.name / "a letter.pdf").is_file() and (older / "handed.json").is_file()
    assert (older / "downloads.json").is_file() and (older / "AB1_Complete_Account_Profile.json").is_file()
    assert not hand_dir.exists() and not paths.snapshot("AB1").exists()


def test_confirmed_rerun_removes_only_the_current_files_it_replaces(base):
    paths, _ = TP.make_paths(base)
    first, other = hexid(1), hexid(2)
    TP.fake_download(paths, first, "AB1")
    TP.fake_download(paths, other, "AB2")
    TP.fake_snapshot(paths, "AB1")
    TP.fake_snapshot(paths, "AB2")
    old = paths.older.parent / "earlier-run" / first
    old.mkdir(parents=True)
    (old / "old.pdf").touch()
    plan = H.build_plan(mk_cases((first, "AB1"), (other, "AB2")), [], paths,
                        systems="123", rerun={first}, extra={"rerun": [first]})
    assert "permanently deleted" in H.set_aside_for_rerun(paths, plan, delete_previous=True)[0]
    assert not (paths.work / P.folder_name(first, "AB1")).exists()
    assert not (paths.downloads / f"{first}.json").exists() and not paths.snapshot("AB1").exists()
    assert not (paths.older / first).exists() and (old / "old.pdf").is_file()
    assert (paths.work / P.folder_name(other, "AB2")).is_dir() and paths.snapshot("AB2").is_file()


@pytest.mark.parametrize("delete_previous", [False, True])
def test_redoing_only_the_snapshot_puts_the_documents_back_to_work(base, delete_previous):
    paths, _ = TP.make_paths(base)
    TP.fake_download(paths, hexid(1), "AB1")
    TP.fake_snapshot(paths, "AB1")
    hand_dir = paths.cases_root / f"{hexid(1)} - AB1"
    os.rename(paths.work / hand_dir.name, hand_dir)
    P.write_json(paths.cases / f"{hexid(1)}.json", {"folder": hand_dir.name})
    plan = H.build_plan(mk_cases((hexid(1), "AB1")), [], paths, systems="2", rerun={hexid(1)}, extra={"rerun": [hexid(1)]})
    H.set_aside_for_rerun(paths, plan, delete_previous=delete_previous)
    assert (paths.work / hand_dir.name / "a letter.pdf").is_file() and (paths.downloads / f"{hexid(1)}.json").is_file()
    assert not paths.snapshot("AB1").exists() and not (paths.cases / f"{hexid(1)}.json").exists()


# ---------------------------------------------------------------------------------------------- Mission Control

class Resp:
    def __init__(self, status, body=b""):
        self.status, self.body = status, body

    def read(self, n=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


MC_BASE = "https://mc.example.invalid/api/mission-control/integrations/teams/T-1/workflows/"


def mc_cfg(**kw):
    return types.SimpleNamespace(**{**S.DEFAULTS, "mission_control_url": MC_BASE + "W-9/trigger",
                                    "mission_control_auth": "token", **kw})


# Check how the send step handles waiting, errors and sign-in with sample responses.
def test_a_send_is_retried_when_busy_and_carries_the_bundle_as_one_json_string():
    seen, answers_ = [], [urllib.error.HTTPError("u", 503, "busy", {}, io.BytesIO()),
                          Resp(202, b'{"runId": "R-77", "status": "Pending"}')]

    def opener(req, timeout):
        seen.append(req)
        a = answers_.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    body = MC.B.body({"groupId": "G1", "documents": []})
    outcome, detail, status, ref = MC.send_body(mc_cfg(), body, "TOKEN-X", opener, sleep=lambda s: None)
    assert outcome == "sent" and ref == "R-77" and status == "202" and "run R-77" in detail and len(seen) == 2
    assert seen[0].get_header("Authorization") == "Bearer TOKEN-X" and seen[0].get_method() == "POST"
    assert seen[0].get_header("Content-type") == "application/json"
    sent = json.loads(seen[0].data)
    assert list(sent) == ["triggerInput"] and json.loads(sent["triggerInput"]) == {"groupId": "G1", "documents": []}


@pytest.mark.parametrize("error, outcome, words", [
    (urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO()), "failed", "refused this bundle (HTTP 400)"),
    (socket.timeout("slow"), "uncertain", "may have arrived"),
    (urllib.error.URLError(ConnectionRefusedError()), "failed", "could not be reached"),
])
def test_refused_slow_and_unreachable_sends_are_named_plainly(error, outcome, words):
    def opener(req, timeout):
        raise error
    got, detail, *_ = MC.send_body(mc_cfg(), b"{}", "SECRET-TOKEN", opener, sleep=lambda s: None)
    assert got == outcome and words in detail and "SECRET" not in detail


def test_a_refused_token_stops_the_sending():
    def opener(req, timeout):
        raise urllib.error.HTTPError("u", 401, "no", {}, io.BytesIO())
    with pytest.raises(MC.KeyRefused, match="token is wrong or expired"):
        MC.send_body(mc_cfg(), b"{}", "T", opener, sleep=lambda s: None)


def test_the_token_comes_from_mc_token_or_a_shown_question(monkeypatch):
    monkeypatch.setenv("MC_TOKEN", "Bearer FROM-ENV")
    assert MC.token_of(mc_cfg(), ask=lambda p: pytest.fail("not asked")) == "FROM-ENV"
    monkeypatch.delenv("MC_TOKEN")
    assert MC.token_of(mc_cfg(), ask=lambda p: " TYPED ") == "TYPED"
    assert MC.token_of(mc_cfg(mission_control_auth="none"), ask=lambda p: pytest.fail("not asked")) == ""


FAKE_JWT = "eyJhbGciOiJSUzI1NiJ9." + "A" * 200 + ".SIGNATURE-PART"           # a token pasted in the wrong place


def test_setup_asks_for_the_token_file_never_a_token_and_removes_one_typed_in_the_wrong_place(base, monkeypatch, capsys):
    url = "https://login.example.invalid/t1/oauth2/v2.0/token"
    answers = iter(["", "", "", "", "", "", "", str(base / "my tokens.txt"),     # flows, 3, 5 MB, token, scope, file
                    FAKE_JWT, url, "", "api://x/.default offline_access"])       # renewal: a token is refused
    prompts = []

    def typed(prompt=""):
        prompts.append(prompt)
        return next(answers)
    monkeypatch.setattr("builtins.input", typed)
    cur = {"mission_control_token_url": FAKE_JWT, "mission_control_client_id": "C-1", "mission_control_scope": ""}
    S.ask_mission_control(cur)
    shown = capsys.readouterr().out + "".join(prompts)
    assert cur["mission_control_token_url"] == url and cur["mission_control_client_id"] == "C-1"
    assert cur["mission_control_scope"] == "api://x/.default offline_access"
    assert cur["mission_control_token_file"] == str(base / "my tokens.txt") and "Not found yet" in shown
    assert FAKE_JWT[:30] not in shown and "Removed a wrong value" in shown and "looks like a token" in shown
    assert "WEB ADDRESS where tokens are renewed" in shown and "Auth tab (OAuth 2.0)" in shown
    assert MC.token_file(types.SimpleNamespace(**cur)) == base / "my tokens.txt"
    assert MC.token_file(mc_cfg()) == MC.PROJECT / "mission_control_tokens.txt"      # the default: beside Run.cmd
    assert S.mission_control_problems(mc_cfg(mission_control_token_url=FAKE_JWT)) == [
        "mission_control_token_url must be an https:// address (run setup again to clear it)"]


def test_a_token_saved_as_the_renewal_address_never_crashes_the_send_or_shows_the_token(capsys):
    tok = {"v": FAKE_JWT, "refresh": "R-1"}
    cfg = mc_cfg(mission_control_token_url=FAKE_JWT, mission_control_client_id="C-1")
    assert MC.route_test(cfg, tok, opener=lambda *a, **k: pytest.fail("nothing is opened")) == "manual"
    shown = capsys.readouterr().out
    assert "not an https:// address" in shown and FAKE_JWT[:30] not in shown


def test_the_mission_control_settings_are_checked_without_showing_the_key():
    assert S.mission_control_problems(mc_cfg()) == []
    assert S.mission_control_problems(mc_cfg(mission_control_url="")) == []          # not connected yet is fine
    bad = S.mission_control_problems(mc_cfg(mission_control_url="http://mc.example.invalid",
                                            mission_control_auth="key", mission_control_key="",
                                            mission_control_in_scope=[], mission_control_inline_mb=0))
    assert any("https://" in p for p in bad) and any("mission_control_key is not set" in p for p in bad)
    assert any("mission_control_in_scope" in p for p in bad) and any("mission_control_inline_mb" in p for p in bad)
    local = "http://127.0.0.1:9/api/mission-control/integrations/teams/T-1/workflows/W/trigger"
    assert S.mission_control_problems(mc_cfg(mission_control_url=local)) == []
    assert all("SECRET" not in p for p in bad)
    # the 3 flows: backup addresses checked the same way, one team, and flow 2 only reviews text when it has an address
    flows = mc_cfg(mission_control_convert_url=MC_BASE + "W-1/trigger", mission_control_review_url=MC_BASE + "W-2/trigger",
                   mission_control_text_review="2")
    assert S.mission_control_problems(flows) == []
    assert S.mission_control_problems(mc_cfg(mission_control_text_review="2")) == [
        "mission_control_text_review is '2' but flow 2 (review only) has no address"]
    other_team = MC_BASE.replace("/T-1/", "/T-2/") + "W-1/trigger"
    assert S.mission_control_problems(mc_cfg(mission_control_convert_url=other_team)) == [
        "the 3 Mission Control flows must be in the same team"]
    assert any(p.startswith("mission_control_review_url (Flow 2") for p in
               S.mission_control_problems(mc_cfg(mission_control_review_url="https://x.invalid/trigger")))


def test_skipping_a_case_already_sent_skips_its_whole_bundle():
    R = TP.load("run_pipeline", "orchestrator/run_pipeline.py")
    cases = [{"iid": "a", "client_number": "C1", "sub_worktype_csv": "Change of Address"},
             {"iid": "b", "client_number": "C1", "sub_worktype_csv": "change of address"},
             {"iid": "c", "client_number": "C1", "sub_worktype_csv": "Change of Mandate"},
             {"iid": "d", "client_number": "C2", "sub_worktype_csv": "Change of Address"}]
    assert R.same_bundle(cases, {"a"}) == {"a", "b"}


# ---------------------------------------------------------------------------------------------- whole runs

class Trigger(http.server.BaseHTTPRequestHandler):
    """Mission Control: the merged workflow (W-9, it converts the files itself), and the runs read back."""
    got = []                                          # (bundle, Authorization header) per accepted send
    refuse = 0                                        # how many POSTs to refuse with 401 first

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if Trigger.refuse:
            Trigger.refuse -= 1
            self.send_response(401)
            self.end_headers()
            return
        Trigger.got.append((json.loads(body["triggerInput"]), self.headers.get("Authorization")))
        run_id = f"RUN-{len(Trigger.got)}"
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"runId": run_id, "status": "Pending"}).encode())

    def do_GET(self):                                 # runs read back: the run as its trace file wraps it
        Trigger.reads.append((self.path, self.headers.get("Authorization")))
        status = Trigger.run_status.pop(0) if Trigger.run_status else "Completed"
        review = {"instructions": [{"caseId": "C1", "status": "Fail", "findings": []}]}
        run = {"id": self.path.rsplit("/", 1)[1], "status": status, "error": "agent crashed",
               "variables": [{"key": "finalOutput", "value": json.dumps({"fileWarning": "none", "review": review})}]}
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"run": run, "toolCalls": []}).encode())

    def log_message(self, *a):
        pass


def whole_run(base, monkeypatch, capsys, mode, cases, extra=None, argv_extra=(), send_too=False):
    cases_root, runtime = base / "cases", base / "runtime"
    cases_root.mkdir(exist_ok=True)
    runtime.mkdir(exist_ok=True)
    config = base / "sender_config.json"
    config.write_text(json.dumps({
        "cases_root": str(cases_root), "runtime_root": str(runtime), "python_executable": sys.executable,
        "edge_executable": sys.executable, "approved_root": str(base),
        "system1_name": "Studio Test", "system2_name": "Register Test",
        "system1_url": "https://system1.example.invalid/app/inbox", "system1_brand_text": "Brand",
        "system2_url": "https://system2.example.invalid/home", "console_detail": "full",
        "system2_account_page": "https://system2.example.invalid/account?id={account}", "system2_party_marker": "p",
        "system2_party_links_page": "https://system2.example.invalid/links?party={party}",
        "system2_customer_summary_page": "https://system2.example.invalid/customer?id={customer}",
        "system2_detail_pages": {n: f"https://system2.example.invalid/detail{i}?id={{account}}"
                                 for i, n in enumerate(P.DETAIL_SECTIONS)}, **(extra or {})}), "utf-8")
    report = BH.write_bam(base / "BAM Report.xlsx", cases)
    fakes = {}
    for name in ("part1", "part2"):
        fakes[name] = base / f"fake_{name}.py"
        fakes[name].write_text(textwrap.dedent(TP.FAKE_PART.format(project=str(TP.PROJECT), config=str(config), part=name)),
                               "utf-8")
    saved_env, saved_tmp, saved_path = dict(os.environ), __import__("tempfile").tempdir, list(sys.path)
    monkeypatch.setenv("SENDER_CONFIG", str(config))
    monkeypatch.setenv("DAILY_REVIEW_NO_TERMINAL_WAIT", "0.2")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    R = TP.load("run_pipeline", "orchestrator/run_pipeline.py")
    sender = sys.modules["shared.core"]
    monkeypatch.setattr(sender, "ensure_dependencies", lambda *a: None)
    monkeypatch.setattr(sender, "cdp_http", lambda *a, **k: None)
    monkeypatch.setattr(R, "open_systems_edge", lambda cfg, rt, used="12": "started (fake)")
    monkeypatch.setattr(R, "PART_SCRIPTS", {"part1": fakes["part1"], "part2": fakes["part2"]})
    monkeypatch.setattr(R, "run_sender", lambda paths, detail, script, early=False: subprocess.call(
        [sys.executable, "-B", str(script), "run", "--pipeline", str(paths.run)], stdin=subprocess.DEVNULL))
    def mission_send():                               # its console text into capsys
        done = subprocess.run([sys.executable, "-B", str(R.MISSION_SCRIPT), "send"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)
        print(done.stdout + done.stderr)
        return done.returncode
    monkeypatch.setattr(R, "run_mission_send", mission_send)
    if send_too:                                      # menu 1 "send too": tokens given up front, the send's text into capsys
        monkeypatch.setattr(R, "ask_send_too", lambda cfg, plan, **k: {"v": "TOKEN-X", "refresh": ""}
                            if plan.get("mode") == "full" else None)
        run = subprocess.run
        def call(cmd, env=None, **k):
            done = run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
            print(done.stdout + done.stderr)
            return done.returncode
        monkeypatch.setattr(R.subprocess, "call", call)
    try:
        code = R.main(["--report", str(report), "--mode", mode, *argv_extra])
    finally:
        sender.WRITE_GUARD["roots"] = None
        os.environ.clear()
        os.environ.update(saved_env)
        __import__("tempfile").tempdir, sys.path[:] = saved_tmp, saved_path
        sys.dont_write_bytecode, sys.pycache_prefix = False, None
    out = capsys.readouterr().out
    rows = {}
    for f in sorted((runtime / "reports").glob("daily-report-*.csv")):
        rows = {r["instruction_id"]: r for r in csv.DictReader(io.StringIO(f.read_text("utf-8-sig")))}
    return code, out, rows, runtime, cases_root


@pytest.fixture
def trigger():
    Trigger.got, Trigger.refuse, Trigger.reads, Trigger.run_status = [], 0, [], []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Trigger)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    teams = f"http://127.0.0.1:{server.server_address[1]}/api/mission-control/integrations/teams/T-1/workflows/"
    yield {"mission_control_url": teams + "W-9/trigger"}
    server.shutdown()


# Run the main workflow with sample inputs to check that collection and review join up.
def test_a_full_run_prepares_the_bundles_and_menu_5_sends_them(base, monkeypatch, capsys, trigger):
    cases = [BH.case(hexid(1), "AB100000"),
             BH.case(hexid(2), "AB200000", "Voided"),
             BH.case(hexid(3), "AB300000", client="C3"),                     # the fake System 1 cannot find it
             BH.case(hexid(4), "AB400000", source="Post"),                   # same customer + type as 1: one bundle
             BH.case(hexid(5), "AB500000", sub="CDD Mandate")]               # not in Mission Control's scope
    extra = dict(trigger)
    code, out, rows, runtime, cases_root = whole_run(base, monkeypatch, capsys, "full", cases, extra,
                                                     ["--scope", "all"])
    assert code == 0, out
    assert Trigger.got == []                                                # a full run never sends
    run_out = next((runtime / MC.OUTBOX).iterdir())
    saved = list((run_out / MC.BUNDLES).glob("*.json"))
    assert [p.stem for p in saved] == [f"{run_out.name}-c1-change-of-address"]
    bundle = json.loads(saved[0].read_text("utf-8"))
    assert [i["instructionId"] for i in bundle["instructions"]] == [hexid(1), hexid(4)]
    shared = [d for d in bundle["documents"] if d["documentId"] == "DOC-SHARED"]
    assert [d["instructionId"] for d in shared] == [hexid(1), hexid(4)]      # sent once per instruction, same ID
    assert {s["accountRef"] for s in bundle["registerSnapshots"]} == {"AB100000", "AB400000"}
    assert bundle["reviewDate"] == P.today() and bundle["instructions"][0]["receivedDate"] == "2026-11-20T09:15:00"
    assert rows[hexid(1)]["outcome"] == "prepared in a Mission Control bundle (send with menu 5)"
    assert rows[hexid(3)]["outcome"] == "held"
    assert rows[hexid(5)]["outcome"] == "not for Mission Control (Sub Worktype not in scope)"
    assert rows[hexid(2)]["outcome"] == "excluded automatically"

    # Menu 5: the token is refused first -> stopped, nothing logged as sent; the next menu 5 sends the bundle as it
    # was prepared: its files in documents[] (the merged workflow converts them), no markdown of ours.
    monkeypatch.setenv("MC_TOKEN", "TOKEN-X")
    Trigger.refuse = 1
    code, out, *_ = whole_run(base, monkeypatch, capsys, "s3", cases, extra)
    assert code == 3 and "STOPPED" in out and Trigger.got == [] and "TOKEN-X" not in out
    code, out, *_ = whole_run(base, monkeypatch, capsys, "s3", cases, extra)
    assert code == 0, out
    assert [(b["groupId"], auth) for b, auth in Trigger.got] == [(saved[0].stem, "Bearer TOKEN-X")]
    sent = Trigger.got[0][0]
    assert sent["documents"] == bundle["documents"] and "markdown" not in json.dumps(sent)
    assert all(list(d) == list(MC.B.DOCUMENT_FIELDS) for d in sent["documents"])
    run_log = list(csv.DictReader(io.StringIO((run_out / MC.RUN_LOG).read_text("utf-8"))))
    assert [(r["groupId"], r["runId"], r["status"]) for r in run_log] == [(saved[0].stem, "RUN-1", "Completed")]
    assert run_log[0]["documents"] == str(len(bundle["documents"]))
    log = list(csv.DictReader(io.StringIO((run_out / MC.SENT_LOG).read_text("utf-8"))))
    assert [(r["groupId"], r["httpStatus"]) for r in log] == [(saved[0].stem, "401/403"), (saved[0].stem, "202")]
    assert log[1]["runId"] == "RUN-1"
    done = DL.DoneLog(runtime, "x").done_before([hexid(1), hexid(4)], ["system3"])
    assert set(done) == {hexid(1), hexid(4)}
    code, out, *_ = whole_run(base, monkeypatch, capsys, "s3", cases, extra)  # everything sent: nothing again
    assert code == 0 and len(Trigger.got) == 1 and "0 to send" in out


def test_menu_5_reads_the_results_back_and_offers_a_bundle_that_failed_in_mission_control(base, monkeypatch, capsys,
                                                                                        trigger):
    cases = [BH.case(hexid(1), "AB100000"), BH.case(hexid(4), "AB400000", source="Post")]
    extra = dict(trigger)
    code, out, rows, runtime, cases_root = whole_run(base, monkeypatch, capsys, "full", cases, extra,
                                                     ["--scope", "all"])
    assert code == 0, out
    monkeypatch.setenv("MC_TOKEN", "TOKEN-X")
    Trigger.run_status = ["Failed"]                                         # not out of memory: never sent again by itself
    code, out, *_ = whole_run(base, monkeypatch, capsys, "s3", cases, extra)
    assert code == 0, out
    assert [p for p, _ in Trigger.reads] == ["/api/mission-control/teams/T-1/workflow-runs/RUN-1"]
    assert len(Trigger.got) == 1
    assert Trigger.reads[0][1] == "Bearer TOKEN-X" and "TOKEN-X" not in out
    assert "FAILED in Mission Control - agent crashed" in out and "has: run, toolCalls" not in out   # no debugging noise
    code, out, *_ = whole_run(base, monkeypatch, capsys, "s3", cases, extra)   # offered again, re-sent, reviewed
    assert code == 0, out
    assert "failed in MC" in out and "1 to send" in out and "reviewed: Fail 1" in out and len(Trigger.got) == 2
    assert Trigger.reads[-1][0].endswith("/RUN-2")
    run_out = next((runtime / MC.OUTBOX).iterdir())
    result = json.loads(next((run_out / MC.RESULTS).glob("*.json")).read_text("utf-8"))
    assert result["runId"] == "RUN-2" and result["review"]["instructions"][0]["status"] == "Fail"
    book = cases_root / f"Mission Control results {run_out.name}.xlsx"
    assert book.exists() and b"Fail" in zipfile.ZipFile(book).read("xl/sharedStrings.xml")
    code, out, *_ = whole_run(base, monkeypatch, capsys, "s3", cases, extra)   # all done: nothing sent or read
    assert code == 0 and "0 to send" in out and len(Trigger.reads) == 2


def test_the_ui_can_send_only_the_bundles_it_picked(base, monkeypatch, capsys, trigger):
    cases = [BH.case(hexid(1), "AB100000", client="C1"), BH.case(hexid(4), "AB400000", client="C2")]
    code, out, rows, runtime, _ = whole_run(base, monkeypatch, capsys, "full", cases, dict(trigger), ["--scope", "all"])
    assert code == 0, out
    run_out = next((runtime / MC.OUTBOX).iterdir())
    gids = sorted(f.stem for f in (run_out / "bundles").glob("*.json"))
    assert len(gids) == 2
    done = subprocess.run([sys.executable, "-B", str(TP.PROJECT / "3_mission_control" / "mission_control.py"), "send",
                           "--run", run_out.name, "--groups", gids[1]], stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, env={**os.environ, "MC_TOKEN": "TOKEN-X", "SENDER_CONFIG": str(base / "sender_config.json"),
                                                "NO_PROXY": "127.0.0.1,localhost"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(Trigger.got) == 1 and "Which ones?" not in done.stdout       # no list question
    assert list(MC.sent_log(run_out)) == [gids[1]]


def test_systems_1_and_2_only_prepare_nothing_and_leave_the_cases_ready(base, monkeypatch, capsys, trigger):
    cases = [BH.case(hexid(1), "AB100000"), BH.case(hexid(4), "AB400000")]
    code, out, rows, runtime, cases_root = whole_run(base, monkeypatch, capsys, "s12", cases,
                                                     dict(trigger), ["--scope", "all"])
    assert code == 0, out
    assert Trigger.got == []
    assert rows[hexid(1)]["outcome"] == P.READY and (cases_root / f"{hexid(1)} - AB100000").is_dir()
    assert not list((runtime / MC.OUTBOX).glob("*/bundles/*.json"))


def test_not_connected_yet_still_prepares_but_menu_5_sends_nothing(base, monkeypatch, capsys):
    cases = [BH.case(hexid(1), "AB100000")]
    code, out, rows, runtime, _ = whole_run(base, monkeypatch, capsys, "full", cases, {}, ["--scope", "all"])
    assert code == 0, out
    assert rows[hexid(1)]["outcome"] == "prepared in a Mission Control bundle (send with menu 5)"
    assert list((runtime / MC.OUTBOX).glob("*/bundles/*.json"))
    code, out, *_ = whole_run(base, monkeypatch, capsys, "s3", cases, {})
    assert code == 2 and "no endpoint address yet" in out


def test_the_menu_shows_your_system_names_and_exits_cleanly(base, monkeypatch, capsys):
    config = base / "sender_config.json"
    config.write_text(json.dumps({"system1_name": "Studio Test", "system2_name": "Register Test"}), "utf-8")
    monkeypatch.setenv("SENDER_CONFIG", str(config))
    R = TP.load("run_pipeline", "orchestrator/run_pipeline.py")
    replies = iter(["9", "0"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    assert R.main([]) == 0
    out = capsys.readouterr().out
    assert "1  Full run - Studio Test + Register Test, then the Mission Control bundles" in out
    assert "5  Mission Control - send the bundles a full run prepared" in out and "8  Clean everything" in out
    assert "2  Studio Test only" in out and "Copilot" not in out and "Azure" not in out and "Please type a number" in out

# Check that clearing outputs respects the confirmation and keeps protected items.
def test_clean_everything_deletes_only_the_tools_output_after_you_type_clean(base, monkeypatch, capsys):
    R = TP.load("run_pipeline", "orchestrator/run_pipeline.py")
    monkeypatch.setattr(R.sender, "context", lambda cfg: None)
    rt, cases = base / "runtime", base / "cases"
    for d in ("pipeline/runs/x", "mission-control/r/bundles", "already_done_log", "logs/captures", "state",
              "profile-systems"):
        (rt / d).mkdir(parents=True)
    case = cases / f"{hexid(1)} - AB100000"
    for d in (case, cases / ".work" / "y", cases / "_Document maps", cases / "My own notes"):
        d.mkdir(parents=True)
    (case / "D1_form.pdf").write_bytes(b"%PDF")
    for f in ("Already sent log.xlsx", "Mission Control results 20261203-0900-ab12.xlsx", "Budget.xlsx"):
        (cases / f).write_bytes(b"x")
    cfg = types.SimpleNamespace(runtime_root=str(rt), cases_root=str(cases))
    assert R.clean_everything(cfg, ask=lambda p: "") == 0 and case.is_dir()       # Enter = cancel, nothing deleted
    shown = capsys.readouterr().out
    assert "1 case folder(s)" in shown and "RUNTIME_ROOT\\mission-control" in shown and "Cancelled" in shown
    assert R.clean_everything(cfg, ask=lambda p: "clean") == 0
    assert sorted(p.name for p in rt.iterdir()) == ["profile-systems", "state"]   # the Edge profile and state stay
    assert sorted(p.name for p in cases.iterdir()) == ["Budget.xlsx", "My own notes"]
    assert R.clean_everything(cfg, ask=lambda p: pytest.fail("not asked")) == 0   # nothing left: no question


def test_cleanup_keeps_configured_bam_reports_inside_a_generated_folder(base, monkeypatch):
    R = TP.load("run_pipeline", "orchestrator/run_pipeline.py")
    monkeypatch.setattr(R.sender, "context", lambda _: None)
    runtime, cases = base / "runtime", base / "cases"
    reports = runtime / "reports" / "BAM Reports"
    reports.mkdir(parents=True)
    (reports / "BAM.xlsx").touch()
    (runtime / "logs").mkdir()
    cases.mkdir()
    cfg = types.SimpleNamespace(runtime_root=runtime, cases_root=cases, bam_reports_dir=reports)
    assert R.clean_everything(cfg, ask=lambda _: "CLEAN") == 0
    assert (reports / "BAM.xlsx").is_file() and not (runtime / "logs").exists()


def test_storage_gate_refuses_cleanup_while_a_writer_holds_it(base, monkeypatch):
    from shared import core
    monkeypatch.setattr(core, "validate_config", lambda _: (None, []))
    cfg = types.SimpleNamespace(runtime_root=base / "runtime")
    with core.storage_job(cfg):
        with pytest.raises(core.SenderError, match="another run, send or cleanup"):
            with core.storage_job(cfg):
                pytest.fail("storage lock already held")
    with core.storage_job(cfg):
        pass


def test_an_expired_token_is_renewed_with_the_refresh_token_and_shown_when_pasted(monkeypatch, capsys):
    import base64 as b64
    claims = b64.urlsafe_b64encode(json.dumps({"iss": "https://login.example.invalid/t1/v2.0", "azp": "CLIENT-1",
                                               "scp": "Read", "aud": "API-1", "exp": 1}).encode()).decode().rstrip("=")
    old = f"h.{claims}.s"
    monkeypatch.delenv("MC_TOKEN", raising=False)
    monkeypatch.delenv("MC_REFRESH_TOKEN", raising=False)
    assert MC.token_of(mc_cfg(), ask=lambda p: old) == old
    assert "EXPIRED" in capsys.readouterr().out                           # the check line says it is an old token
    assert MC.refresh_of(mc_cfg(), ask=lambda p: " RT-1 ") == "RT-1"
    seen = []

    def opener(req, timeout):
        seen.append((req.full_url, urllib.parse.parse_qs(req.data.decode())))
        return Resp(200, json.dumps({"access_token": "NEW", "refresh_token": "RT-2"}).encode())
    tok = {"v": old, "refresh": "RT-1"}
    cfg = mc_cfg(mission_control_token_url="https://login.example.invalid/t1/oauth2/v2.0/token")
    assert MC.refreshed(cfg, tok, opener) == "NEW" and tok["refresh"] == "RT-2"
    url, form = seen[0]
    assert url.endswith("/token") and form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["RT-1"]
    assert form["client_id"] == ["CLIENT-1"] and form["scope"] == ["API-1/Read offline_access"]
    monkeypatch.setattr(MC, "refreshed", lambda cfg, tok: "FROM-REFRESH")
    calls = []

    def call(t):
        calls.append(t)
        if t == "OLD":
            raise MC.KeyRefused("401")
        return "ok"
    tok = {"v": "OLD", "refresh": "RT"}
    assert MC.with_token(mc_cfg(), tok, lambda p: pytest.fail("not asked"), call) == "ok"
    assert calls == ["OLD", "FROM-REFRESH"] and tok["v"] == "FROM-REFRESH"


def test_the_refresh_is_tested_when_the_tokens_are_given_and_picks_the_route(monkeypatch, capsys):
    monkeypatch.delenv("MC_TOKEN", raising=False)
    monkeypatch.delenv("MC_REFRESH_TOKEN", raising=False)
    answers = iter(["ACCESS", "RT-1"])
    monkeypatch.setattr(MC, "refreshed", lambda cfg, tok, opener=None: "RENEWED")
    tok = MC.sign_in(mc_cfg(), ask=lambda p: next(answers))
    assert tok == {"v": "RENEWED", "refresh": "RT-1"} and "ROUTE: AUTOMATIC" in capsys.readouterr().out
    answers = iter(["ACCESS", "RT-BAD"])
    monkeypatch.setattr(MC, "refreshed", lambda cfg, tok, opener=None: "")
    tok = MC.sign_in(mc_cfg(), ask=lambda p: next(answers))
    assert tok == {"v": "ACCESS", "refresh": "RT-BAD"} and "ROUTE: MANUAL" in capsys.readouterr().out   # kept: retried on expiry
    assert MC.sign_in(mc_cfg(), ask=lambda p: "") is None                  # no token: nothing sent
    RP = TP.load("run_pipeline", "orchestrator/run_pipeline.py")
    plan = {"mode": "full", "reviewer": "mission_control"}
    assert RP.ask_send_too(mc_cfg(), plan, ask=lambda p, d="": "n") is None
    answers = iter(["ACCESS", ""])
    tok = RP.ask_send_too(mc_cfg(), plan, ask=lambda p, d="": "", ask_secret=lambda p: next(answers))
    assert tok == {"v": "ACCESS", "refresh": ""}
    assert RP.ask_send_too(mc_cfg(), {**plan, "mode": "s12"}, ask=lambda p, d="": pytest.fail("not asked")) is None


def test_menu_1_can_send_everything_at_the_end_with_the_tokens_given_up_front(base, monkeypatch, capsys, trigger):
    cases = [BH.case(hexid(1), "AB100000"), BH.case(hexid(4), "AB400000", source="Post")]
    monkeypatch.delenv("MC_TOKEN", raising=False)
    code, out, *_ = whole_run(base, monkeypatch, capsys, "full", cases, dict(trigger), ["--scope", "all"],
                              send_too=True)
    assert code == 0, out
    assert "SENT at the end of this run" in out and "(sent next)" in out and "Sending this run's bundles" in out
    assert len(Trigger.got) == 1 and Trigger.got[0][1] == "Bearer TOKEN-X" and "ROUTE: MANUAL" in out
    assert "reviewed" in out and "Which ones?" not in out                  # no questions: every bundle went
