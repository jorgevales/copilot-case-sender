"""Mission Control bundles (2026-11-30): grouping, packing, the pre-send checks and the document preparation script.
Synthetic data only; files only under SENDER_TEST_ROOT.

    set SENDER_TEST_ROOT=<a folder on approved storage>
    <PYTHON_EXECUTABLE> -B -m pytest -p no:cacheprovider tests
"""
import base64
import csv
import io
import json
import re
import urllib.error
import zipfile
from xml.dom import minidom

import pytest

import test_pipeline as TP                           # its helpers (base fixture)
from test_pipeline import base                       # noqa: F401  (pytest fixture)
import test_daily_update as DU                       # loads mission_control (and so bundles + the prepare script)

P, MC = TP.P, DU.MC
B, CP = MC.B, MC.CP
hexid = TP.hexid
from shared import document_map as DM                 # noqa: E402
from shared import pipeline as P                      # noqa: E402


def inst(iid, client, sub, docs, status="ready", account=None, workstep="END", related=()):
    account = account or f"AC{iid[-4:]}"
    return {"instruction_id": iid, "client_number": client, "client_account_number": account, "sub_worktype": sub,
            "created_date": "20/11/2026 09:00 AM", "received_date": "20/11/2026 09:15 AM",
            "end_date": "25/11/2026 12:23 PM", "status": status, "status_reason": "System 1: not found" if
            status != "ready" else "", "table_recorded": True, "case_folder": f"{iid} - {account}",
            "audit_trail": "Audit Trail.pdf", "bam_report": {"columns": {"Workstep": workstep}},
            "files_in_case_folder": [], "system1": {"warnings": ["x"], "client_number": client},
            "documents": [{"document_id": d, "file_name": f"{d}_form.pdf", "date_created": "2026-11-20T09:01:00",
                           "origin": o} for d, o in docs],
            "document_ids": [d for d, _ in docs], "related_instructions": list(related), "group": None}


def make_run(base):
    """Six instructions: C1 Change of Address x2 (sharing D1), C1 Change of Mandate sharing D1, C2 sharing D1 too,
    C1 CDD Mandate (out of scope), C3 held."""
    i = [hexid(n) for n in range(1, 7)]
    rel = lambda iid, client, sub: {"instruction_id": iid, "client_number": client, "sub_worktype": sub,
                                    "client_account_number": "", "shared_document_ids": ["D1"]}
    entries = [
        inst(i[0], "C1", "Change of Address", [("D1", DM.ORIGIN_CUSTOMER), ("D2", DM.ORIGIN_PROCESSOR)],
             account="AB1", related=[rel(i[1], "C1", "Change of Address"), rel(i[2], "C1", "Change of Mandate"),
                                     rel(i[3], "C2", "Change of Address")]),
        inst(i[1], "C1", "change of address", [("D1", DM.ORIGIN_UNKNOWN)], account="AB1"),
        inst(i[2], "C1", "Change of Mandate", [("D1", DM.ORIGIN_CUSTOMER)]),
        inst(i[3], "C2", "Change of Address", [("D1", DM.ORIGIN_CUSTOMER)]),
        inst(i[4], "C1", "CDD Mandate", [("D5", DM.ORIGIN_CUSTOMER)]),
        inst(i[5], "C3", "Change of Signature", [("D6", DM.ORIGIN_CUSTOMER)], status="held"),
    ]
    doc_map = {"run_details": {"day": "2026-11-30"}, "how_to_read": ["read me"], "groups": [],
               "instructions": {e["instruction_id"]: e for e in entries},
               "documents": {"D1": {"in_instructions": [{"instruction_id": x} for x in i[:4]]},
                             "D2": {"in_instructions": [{"instruction_id": i[0]}]}}}
    rel_map = {"window_hours": 2, "customers": [{"client_number": "C1"}, {"client_number": "C2"}],
               "instructions": {x: {"related": []} for x in i}}
    cases_root, prepared = base / "cases", base / "prepared"
    prepared.mkdir()
    for e in entries:
        folder = cases_root / e["case_folder"]
        folder.mkdir(parents=True)
        for d in e["documents"]:
            (folder / d["file_name"]).write_bytes(b"%PDF-1.4 synthetic " + d["document_id"].encode())
        (folder / "Audit Trail.pdf").write_bytes(b"%PDF-1.4 no text layer")
        (folder / P.DOCUMENTS_TABLE_FILE).write_text("{}", "utf-8")
        P.write_json(folder / f"{e['client_account_number']}{P.SNAPSHOT_SUFFIX}",
                     {"Account Summary": {"metadata": {"retrievedUtc": "2026-11-30T08:00:00+00:00"}}})
    return i, doc_map, rel_map, cases_root, prepared


# Check the rules that decide which sample cases go together in a review bundle.
def test_instructions_are_grouped_by_customer_and_sub_worktype_and_others_are_left_out(base):
    i, doc_map, *_ = make_run(base)
    doc_map["instructions"][i[3]]["bam_report"]["columns"]["Workstep"] = "Approve"
    groups, skipped = B.group(doc_map, B.IN_SCOPE)
    assert groups == {("C1", "Change of Address"): [i[0], i[1]], ("C1", "Change of Mandate"): [i[2]],
                      ("C3", "Change of Signature"): [i[5]]}
    assert "not in Mission Control's scope" in skipped[i[4]] and "Workstep is not END" in skipped[i[3]]
    assert B.hold_reason(doc_map, [i[5]]).startswith(f"instruction {i[5]} was not retrieved (held")
    assert B.hold_reason(doc_map, [i[0], i[1]]) == ""


def test_a_bundle_carries_everything_the_workflow_needs(base):
    i, doc_map, rel_map, cases_root, prepared = make_run(base)
    folder = cases_root / doc_map["instructions"][i[0]]["case_folder"]
    (folder / "stray.txt").write_text("not in the table", "utf-8")
    bundle, notes = B.build("RUN", ("C1", "Change of Address"), [i[0], i[1]], doc_map, rel_map, cases_root, prepared)
    assert B.problems(bundle) == []
    assert bundle["groupId"] == "RUN-c1-change-of-address" and bundle["groupingRules"] == B.GROUPING_RULES
    assert bundle["reviewDate"] == "2026-11-30" and bundle["registerSupportingEvidence"] == []
    first = bundle["instructions"][0]
    assert first["studioCreatedAt"] == "2026-11-20T09:00:00" and first["endDate"] == "2026-11-25T12:23:00"
    assert [(d["documentId"], d["mapOriginLabel"]) for d in first["documents"]] == \
        [("D1", "customer_likely"), ("D2", "processor_likely")]
    assert "contentBase64" not in first["documents"][0]                 # metadata only inside instructions
    docs = [(d["documentId"], d["instructionId"]) for d in bundle["documents"]]
    assert docs.count(("D1", i[0])) == 1 and docs.count(("D1", i[1])) == 1   # shared: once per instruction, same ID
    # no text layer in the synthetic Audit Trail: it goes as a document, and auditHistory says so
    assert first["auditHistory"] == f"AUDIT TRAIL SUPPLIED AS DOCUMENT AUDIT-{i[0]} (text extraction failed)"
    assert (f"AUDIT-{i[0]}", i[0]) in docs and all("preparationNote" not in d for d in bundle["documents"])
    assert [s["accountRef"] for s in bundle["registerSnapshots"]] == ["AB1"]    # one per account
    assert bundle["registerSnapshots"][0]["snapshotTakenAt"] == "2026-11-30T08:00:00+00:00"
    dm, gm = bundle["documentMap"], bundle["groupMap"]
    assert dm["crossCustomerSharedDocuments"] == [{"documentId": "D1", "otherInstructionId": i[3]}]
    assert gm["crossBundleLinks"] == [{"instructionId": i[2], "subWorktype": "Change of Mandate",
                                       "sharedDocumentIds": ["D1"], "fromInstructionId": i[0]}]
    assert "bam_report" not in dm["instructions"][i[0]] and "warnings" not in dm["instructions"][i[0]]["system1"]
    assert gm["customer"] == {"client_number": "C1"} and set(gm["instructions"]) == {i[0], i[1]}
    assert any("not in its documents table" in n for n in notes) and not any("stray" in n for n in notes)


def test_audit_text_is_used_when_the_pdf_has_one(base):
    i, doc_map, rel_map, cases_root, prepared = make_run(base)
    P.write_json(prepared / f"AUDIT-{i[2]}.json", {"text": "Created by processor\nApproved"})
    bundle, _ = B.build("RUN", ("C1", "Change of Mandate"), [i[2]], doc_map, rel_map, cases_root, prepared)
    assert bundle["instructions"][0]["auditHistory"] == "Created by processor\nApproved"
    assert not any(d["documentId"].startswith("AUDIT-") for d in bundle["documents"])


def test_a_locked_file_is_sent_and_listed_for_the_agents(base):
    i, doc_map, rel_map, cases_root, prepared = make_run(base)
    folder = cases_root / doc_map["instructions"][i[2]]["case_folder"]
    (folder / "D1_form.pdf").write_bytes(b"%PDF-1.4 /Encrypt locked")
    bundle, _ = B.build("RUN", ("C1", "Change of Mandate"), [i[2]], doc_map, rel_map, cases_root, prepared)
    issues = bundle["documentMap"]["fileIssues"]
    assert [(x["documentId"], x["instructionId"]) for x in issues] == [("D1", i[2])]
    assert "PDF" in issues[0]["issue"] and B.problems(bundle) == []      # never holds the bundle
    assert any(d["documentId"] == "D1" for d in bundle["documents"])


def test_the_checks_catch_a_broken_bundle(base):
    i, doc_map, rel_map, cases_root, prepared = make_run(base)
    bundle, _ = B.build("RUN", ("C1", "Change of Address"), [i[0], i[1]], doc_map, rel_map, cases_root, prepared)
    bundle["documents"][0]["contentBase64"] = "not base64!"
    bundle["documents"][1]["instructionId"] = "someone else"
    bundle["documents"][2]["fileName"] = "renamed.pdf"
    bundle["documentMap"]["instructions"][i[1]]["client_number"] = "C9"
    del bundle["registerSupportingEvidence"]
    bad = B.problems(bundle)
    assert any("registerSupportingEvidence" in p for p in bad) and any("does not decode" in p for p in bad)
    assert any("belongs to no instruction" in p for p in bad) and any("start of its file name" in p for p in bad)
    assert any("not of this bundle's client" in p for p in bad)
    assert B.problems({**{k: [] for k in B.REQUIRED}, "documents": None}) == ["'documents' is not a list"]


def test_the_body_is_one_trigger_input_string():
    body = json.loads(B.body({"groupId": "G", "documents": []}))
    assert list(body) == ["triggerInput"] and json.loads(body["triggerInput"])["groupId"] == "G"


# ---------------------------------------------------------------------------------------------- preparing files

def entry_of(data, name):
    return CP.prepare_bytes(data, name, "D1", "I1", "2026-11-20T09:01:00", "unknown")


# Check how different file types are prepared and how problems are reported.
def test_files_are_typed_and_broken_ones_flagged_but_still_sent():
    ok = entry_of(b"%PDF-1.4 fine", "D1_a.pdf")[0]
    assert ok["fileType"] == CP.PDF and "fileIssue" not in ok and base64.b64decode(ok["contentBase64"]) == b"%PDF-1.4 fine"
    assert entry_of(b"", "D1_a.pdf")[0]["fileIssue"] == "empty file (0 bytes)"
    assert "damaged PDF" in entry_of(b"not a pdf", "D1_a.pdf")[0]["fileIssue"]
    assert entry_of(CP.OLE + b"rest", "D1_a.docx")[0]["fileIssue"] == "password-protected Office file"
    assert "damaged Office file" in entry_of(b"garbage", "D1_a.xlsx")[0]["fileIssue"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<x/>")
    good = entry_of(buf.getvalue(), "D1_a.docx")[0]
    assert good["fileType"] == CP.ROUTED_TYPES[".docx"] and "fileIssue" not in good
    odd = entry_of(b"data", "D1_a.xyz")[0]
    assert "unsupported file type (.xyz)" in odd["fileIssue"] and odd["contentBase64"]


def test_a_saved_email_becomes_text_plus_each_attachment():
    raw = (b"From: a@example.invalid\r\nTo: b@example.invalid\r\nSubject: S\r\nMIME-Version: 1.0\r\n"
           b"Content-Type: multipart/mixed; boundary=X\r\n\r\n--X\r\nContent-Type: text/plain\r\n\r\nBody text\r\n"
           b"--X\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename=\"att.pdf\"\r\n"
           b"Content-Transfer-Encoding: base64\r\n\r\n" + base64.b64encode(b"%PDF-1.4 att") + b"\r\n--X--\r\n")
    out = entry_of(raw, "D1_mail.eml")
    assert [(e["documentId"], e["fileType"]) for e in out] == [("D1", "text/plain"), ("D1-ATT1", CP.PDF)]
    assert b"Body text" in base64.b64decode(out[0]["contentBase64"])


def test_images_are_wrapped_in_a_pdf_and_a_damaged_one_is_flagged():
    PIL = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    PIL.new("RGB", (4, 4), "white").save(buf, "PNG")
    pdf = entry_of(buf.getvalue(), "D1_scan.png")[0]
    assert pdf["fileType"] == CP.PDF and base64.b64decode(pdf["contentBase64"]).startswith(b"%PDF")
    bad = entry_of(b"\x89PNG broken", "D1_scan.png")[0]
    assert bad["fileType"] == "image/png" and bad["fileIssue"] == "damaged or unreadable image"


def test_a_big_image_is_scaled_onto_an_a4_page_and_every_tiff_page_fits():
    PIL = pytest.importorskip("PIL.Image")
    pypdf = pytest.importorskip("pypdf")
    for size, side in (((4000, 3000), 841.68), ((600, 300), 600 * 72 / 150)):   # run c445b681's photo; a small one
        buf = io.BytesIO()
        PIL.new("RGB", size, "white").save(buf, "JPEG")
        e = entry_of(buf.getvalue(), "D1_photo.jpg")[0]
        assert e["fileType"] == CP.PDF and "fileIssue" not in e
        box = pypdf.PdfReader(io.BytesIO(base64.b64decode(e["contentBase64"]))).pages[0].mediabox
        assert abs(max(float(box.width), float(box.height)) - side) < 1
    frames = [PIL.new("L", (5000, 1000), 128), PIL.new("RGB", (800, 600), "red")]
    buf = io.BytesIO()
    frames[0].save(buf, "TIFF", save_all=True, append_images=frames[1:])
    pdf = base64.b64decode(entry_of(buf.getvalue(), "D1_scan.tif")[0]["contentBase64"])
    pages = pypdf.PdfReader(io.BytesIO(pdf)).pages
    assert len(pages) == 2 and CP.oversized_pages(pdf) == 0


def test_without_pillow_an_image_is_sent_as_it_is_and_flagged(monkeypatch):
    def no_pillow(data):
        raise ImportError
    monkeypatch.setattr(CP, "images_to_pdf", no_pillow)
    e = entry_of(b"\xff\xd8 jpg", "D1_photo.jpg")[0]
    assert e["fileType"] == "image/jpeg" and "CONVERSION FAILED" in e["fileIssue"]


def pdf_of(pages):
    pypdf = pytest.importorskip("pypdf")
    writer, buf = pypdf.PdfWriter(), io.BytesIO()
    for _ in range(pages):
        writer.add_blank_page(200, 200)
    writer.write(buf)
    return buf.getvalue()


def test_a_pdf_over_10_pages_is_sent_in_parts_of_10_named_with_the_real_page_range(base):
    pypdf = pytest.importorskip("pypdf")
    f = base / "D1_scan.pdf"
    f.write_bytes(pdf_of(34))
    parts = CP.prepare_file(str(f), "D1", "I1", "2026-11-20T09:01:00", "customer_likely")
    assert [p["fileName"] for p in parts] == [f"D1_scan.pdf (pages {a}-{b} of 34)"
                                              for a, b in ((1, 10), (11, 20), (21, 30), (31, 34))]
    assert {(p["documentId"], p["instructionId"], p["uploadedAt"], p["mapOriginLabel"]) for p in parts} == \
        {("D1", "I1", "2026-11-20T09:01:00", "customer_likely")}
    assert [len(pypdf.PdfReader(io.BytesIO(base64.b64decode(p["contentBase64"]))).pages) for p in parts] == [10, 10, 10, 4]
    f.write_bytes(pdf_of(10))
    assert len(CP.prepare_file(str(f), "D1", "I1", "", "unknown")) == 1
    f.write_bytes(b"%PDF-1.4 not really a pdf")                              # pypdf cannot read it: sent whole
    whole = CP.prepare_file(str(f), "D1", "I1", "", "unknown")
    assert len(whole) == 1 and base64.b64decode(whole[0]["contentBase64"]) == b"%PDF-1.4 not really a pdf"


def test_each_document_has_all_7_fields_and_only_exact_duplicates_of_one_instruction_go():
    first = {**entry("D1", "i1", "D1_a.pdf"), "uploadedAt": "", "preparationNote": "x", "fileIssue": "y"}
    copy = entry("D2", "i1", "D2_copy.pdf")                                 # same bytes, same instruction: dropped
    other = entry("D1", "i2", "D1_a.pdf")                                   # same file, other instruction: kept
    unreadable = [{**entry(d, "i1", f"{d}_x.pdf"), "contentBase64": ""} for d in ("D3", "D4")]   # no bytes: both kept
    out = B.run_documents([first, copy, other, *unreadable])
    assert [(d["documentId"], d["instructionId"]) for d in out] == [("D1", "i1"), ("D1", "i2"), ("D3", "i1"), ("D4", "i1")]
    assert all(list(d) == list(B.DOCUMENT_FIELDS) for d in out) and out[0]["uploadedAt"] == "unknown"
    assert out[2]["contentBase64"] == ""


def test_many_files_are_prepared_in_order_and_one_missing_file_stops_nothing(base):
    a, b = base / "D1_a.pdf", base / "D2_b.pdf"
    a.write_bytes(b"%PDF-1.4 a")
    jobs = [(str(a), "D1", "I", "", "unknown"), (str(b), "D2", "I", "", "unknown"), (str(a), "D3", "I", "", "unknown")]
    out = CP.prepare_many(jobs, workers=3)
    assert [o[0]["documentId"] for o in out] == ["D1", "D2", "D3"]
    assert "could not be read" in out[1][0]["fileIssue"] and "fileIssue" not in out[2][0]


# Check how the operator's selection becomes the list of bundles to send.
def test_the_bundle_choice_reads_all_numbers_first_last_not_and_sizes():
    sizes = [9.0, 6.0, 4.0, 1.0, 0.5]                    # as shown: biggest first
    assert MC.pick("", sizes) == MC.pick("all", sizes) == [0, 1, 2, 3, 4]
    assert MC.pick("1,3, 4-5", sizes) == [0, 2, 3, 4]
    assert MC.pick("first 2", sizes) == [0, 1] and MC.pick("last 2", sizes) == [3, 4]
    assert MC.pick("last 9", sizes) == [0, 1, 2, 3, 4]
    assert MC.pick("not 2,4", sizes) == [0, 2, 4]
    assert MC.pick("under 5", sizes) == [2, 3, 4] and MC.pick("over 5 MB", sizes) == [0, 1]
    assert MC.pick("none", sizes) == []
    for wrong in ("6", "0-2", "3-1", "x", "first", "under big", ","):
        assert MC.pick(wrong, sizes) is None, wrong


def test_the_bundles_are_listed_biggest_first_and_only_the_chosen_ones_returned(base, capsys):
    files = []
    for n, docs in enumerate((1, 3, 2)):
        f = base / f"G{n}.json"
        f.write_text(json.dumps({"groupId": f"G{n}", "instructions": [{}],
                                 "documents": [{"contentBase64": "A" * 2000}] * docs}), "utf-8")
        files.append(f)
    rows = MC.bundle_rows(files)
    assert [(r[0].stem, r[2], r[3]) for r in rows] == [("G1", 3, 1), ("G2", 2, 1), ("G0", 1, 1)]
    answers = iter(["7", "first 2", "n", "last 1", ""])
    assert MC.ask_bundles(rows, 5, lambda _: next(answers)) == [files[0]]
    out = capsys.readouterr().out
    assert out.index("G1") < out.index("G2") < out.index("G0") and "Not understood" in out
    assert MC.ask_bundles(rows, 5, lambda _: "none") == []



# ---------------------------------------------------------------------------------------------- results read back

URL = "https://mc.example.invalid/api/mission-control/integrations/teams/T-1/workflows/W-9/trigger"
REVIEW = {"runStatus": "done", "groupId": "G1", "instructions": [
    {"caseId": "C-1", "status": "Pass", "withinSla": True, "receivedDate": "2026-11-20T09:15:00",
     "accounts": ["AB1", "AB2"], "comment": "fine", "findings": []},
    {"caseId": "C-2", "status": "Fail", "withinSla": False, "comment": "wrong & late <sort code>",
     "findings": [{"label": "Sort code", "expectedValue": "12-34-56", "registerValue": "65-43-21"}]}]}


def run_with(status="Completed", **extra):
    final = json.dumps({"fileWarning": "none", "review": json.dumps(REVIEW)})     # the review encoded twice
    return {"id": "R-1", "status": status, "variables": [{"key": "finalOutput", "value": final}], **extra}


def test_the_read_address_comes_from_the_trigger_address_and_never_trusts_the_run_id():
    cfg = DU.mc_cfg(mission_control_url=URL)
    assert MC.run_url(cfg, "079ca4e7-ab16") == ("https://mc.example.invalid/api/mission-control/teams/T-1/"
                                                "workflow-runs/079ca4e7-ab16")
    assert MC.run_url(cfg, "R-1/../x") == MC.run_url(cfg, "R 1") == ""
    odd = DU.mc_cfg(mission_control_url="https://mc.example.invalid/trigger")
    assert MC.run_url(odd, "R-1") == ""                                             # not the standard address
    assert any("standard trigger address" in p for p in MC.S.mission_control_problems(odd))
    assert MC.S.mission_control_problems(DU.mc_cfg()) == []


# Check how returned review details and their outcomes are read.
def test_the_review_is_found_in_the_variable_the_end_node_or_reported_as_a_failure():
    got = MC.result_of(run_with())
    assert got["outcome"] == "reviewed" and got["review"] == REVIEW and got["fileWarning"] == "none"
    end = {"nodeType": "End", "status": "Completed", "nodeLabel": "Return final file",
           "output": "Workflow ended. Output: " + json.dumps({"fileWarning": "WARNING x", "review": REVIEW})}
    got = MC.result_of({"status": "Completed", "variables": [], "nodeExecutions": [end]})
    assert got["outcome"] == "reviewed" and got["fileWarning"] == "WARNING x"
    got = MC.result_of({"status": "Completed", "variables": [{"key": "technicalFailureOutput", "value": "boom"}]})
    assert got["outcome"] == "failed" and got["error"] == "technical failure: boom"
    got = MC.result_of({"status": "Failed", "error": "agent crashed"})
    assert got["outcome"] == "failed" and got["error"] == "agent crashed"


def test_a_run_is_waited_for_a_fresh_token_asked_and_a_run_over_45_minutes_labelled(base, capsys):
    out = base / "run"
    out.mkdir()
    answers = {"R-1": [urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO()),
                       DU.Resp(200, json.dumps({"run": {"status": "Pending"}, "toolCalls": []}).encode()),
                       DU.Resp(200, json.dumps({"run": run_with(workflowVersion=7), "toolCalls": []}).encode())],
               "R-2": [DU.Resp(200, json.dumps({"status": "Running"}).encode())] * 999}
    seen, now = [], [0]

    def opener(req, timeout):
        seen.append((req.full_url.rsplit("/", 1)[1], req.get_header("Authorization")))
        a = answers[req.full_url.rsplit("/", 1)[1]].pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    def sleep(s):
        now[0] += s
    cfg, pending, tok = DU.mc_cfg(mission_control_url=URL), {"G1": "R-1", "G2": "R-2"}, {"v": "OLD"}
    info = {"route": "inline", "documents": 3, "uniqueFiles": 2, "filesMB": 1.5, "requestMB": 2.0}
    run = MC.finish(cfg, out, "G1", "R-1", tok, lambda _: "Bearer NEW", opener, sleep, lambda: now[0], pending, {}, 0,
                    info)
    assert run["id"] == "R-1" and pending == {"G2": "R-2"} and tok["v"] == "NEW"
    assert ("R-1", "Bearer OLD") in seen and seen[-1][1] == "Bearer NEW"
    saved = json.loads((out / MC.RESULTS / "G1.json").read_text("utf-8"))
    assert saved["runId"] == "R-1" and saved["outcome"] == "reviewed" and saved["run"]["id"] == "R-1"
    assert MC.finish(cfg, out, "G2", "R-2", tok, None, opener, sleep, lambda: now[0], pending, {}, now[0]) is None
    assert now[0] > MC.RUN_WAIT and pending == {}                            # waited the whole 45 minutes, then labelled
    late = json.loads((out / MC.RESULTS / "G2.json").read_text("utf-8"))
    assert late["outcome"] == "not finished" and late["error"] == MC.NOT_FINISHED
    assert MC.NOT_FINISHED in capsys.readouterr().out
    log = list(csv.DictReader(io.StringIO((out / MC.RUN_LOG).read_text("utf-8"))))
    assert [(r["groupId"], r["route"], r["workflowVersion"], r["status"], r["documents"], r["uniqueFiles"],
             r["filesMB"], r["requestMB"]) for r in log] == \
        [("G1", "inline", "7", "Completed", "3", "2", "1.50", "2.00"), ("G2", "", "unknown", "not finished", "", "", "", "")]
    polls = list(csv.DictReader(io.StringIO((out / MC.POLL_LOG).read_text("utf-8"))))
    assert [p["answer"] for p in polls[:2]] == ["Pending", "Completed"] and int(polls[0]["bytes"]) > 0
    with pytest.raises(MC.KeyRefused):                                     # no fresh token: the caller stops
        MC.finish(cfg, out, "G3", "R-3", {"v": "T"}, lambda _: "",
                  lambda req, timeout: (_ for _ in ()).throw(urllib.error.HTTPError("u", 403, "x", {}, None)),
                  sleep, lambda: 0, {"G3": "R-3"}, {}, 0)


def test_findings_have_each_rows_account_and_one_fill_per_instruction_alternating_dark_9_without_stripes():
    f = lambda label: {"label": label, "expectedValue": "x", "registerValue": "y"}
    review = {"instructions": [
        {"instructionId": "i1", "caseId": "C-1", "status": "Fail", "findings": [f("a"), f("b")]},
        {"instructionId": "i2", "caseId": "C-2", "status": "Fail", "findings": [f("c")]},
        {"instructionId": "i3", "caseId": "C-3", "status": "Review", "accounts": "ZZ9", "findings": [f("d")]}]}
    entries = [{"groupId": "G1", "clientId": "C1", "subWorktype": "Change of Address", "instructionIds": ["i1", "i2", "i3"],
                "accounts": {"i1": "AB1", "i2": "AB2", "i3": ""}, "outcome": "reviewed", "review": review}]
    z = zipfile.ZipFile(io.BytesIO(MC.RW.build(entries)))
    table = z.read("xl/tables/table2.xml").decode()
    assert 'name="TableStyleDark9"' in table and 'showRowStripes="0"' in table
    assert 'name="TableStyleMedium2"' in z.read("xl/tables/table1.xml").decode()       # Review: unchanged
    heads = [h for h, _ in MC.RW.FINDINGS]
    assert heads[heads.index("Client") + 1] == "Account"
    sheet, strings = z.read("xl/worksheets/sheet2.xml").decode(), z.read("xl/sharedStrings.xml").decode()
    words = re.findall(r"<t xml:space=\"preserve\">(.*?)</t>", strings)
    rows = [[(int(s), words[int(v)] if t else "") for s, t, v in re.findall(r'<c r="[A-Z]+\d+" s="(\d+)"( t="s")?>?(?:<v>(\d+)</v>)?', r)]
            for r in re.findall(r'<row r="(?:[2-9]|\d\d+)">(.*?)</row>', sheet)]
    assert [r[6][1] for r in rows] == ["AB1", "AB1", "AB2", "ZZ9"]                    # Account: plan, else the review's
    style = lambda look: MC.RW.LOOKS.index(look) + 1
    assert [r[1][0] for r in rows] == [style("Fail")] * 3 + [style("Review")]         # Status keeps its colours
    assert [r[0][0] for r in rows] == [style("text1"), style("text1"), style("text2"), style("text1")]
    assert {r[2][0] for r in rows[:2]} == {style("wrap1")} and rows[2][2][0] == style("wrap2")
    css = z.read("xl/styles.xml").decode()
    assert 'rgb="FFF2F2F2"' in css and 'rgb="FFE9F2FB"' in css


def test_the_final_output_is_counted_for_failed_conversions_and_blank_pages():
    final = json.dumps({"fileWarning": "x", "review": json.dumps(REVIEW),
                        "files": "CONVERSION FAILED a | [Page 2: blank or unreadable] | [Page 9: blank or unreadable"})
    text = MC.final_text({"status": "Completed", "variables": [{"key": "finalOutput", "value": final}]})
    assert text.count("CONVERSION FAILED") == 1 and len(MC.BLANK_PAGE.findall(text)) == 2
    assert MC.final_text({"status": "Failed"}) == ""


# Check that the resulting workbook is usable and puts the items needing attention first.
def test_the_results_workbook_is_a_clean_aptos_table_with_what_needs_a_person_first():
    entries = [{"groupId": "G1", "clientId": "C1", "subWorktype": "Change of Address", "instructionIds": ["i1", "i2"],
                **MC.result_of(run_with())},
               {"groupId": "G2", "clientId": "C2", "subWorktype": "Change of Mandate", "instructionIds": ["i3"],
                "outcome": "failed", "error": "agent crashed"}]
    z = zipfile.ZipFile(io.BytesIO(MC.RW.build(entries)))
    for name in z.namelist():                                             # every part is well-formed XML
        minidom.parseString(z.read(name))
    styles, strings = z.read("xl/styles.xml").decode(), z.read("xl/sharedStrings.xml").decode()
    assert 'val="Aptos"' in styles and "Calibri" not in styles and 'sz val="11"' in styles
    table = z.read("xl/tables/table1.xml").decode()
    assert 'name="Review"' in table and 'ref="A1:P4"' in table and "TableStyleMedium2" in table
    assert '<tableColumn id="1" name="Status"/>' in table
    assert z.read("xl/tables/table2.xml").decode().count("<tableColumn ") == len(MC.RW.FINDINGS)
    assert strings.index(">Fail<") < strings.index(">MC failed<") < strings.index(">Pass<")
    assert "wrong &amp; late &lt;sort code&gt;" in strings and "65-43-21" in strings and "agent crashed" in strings


# ---------------------------------------------------------------------------------------------- sending (menu 5)

class FakeMC:
    """The merged workflow: POST -> RUN-n; GET -> that run, with the status `statuses[n]` gives (default Completed).
    `log` keeps the order of POSTs and finished reads, to check how many go at once."""

    def __init__(self, statuses=None):
        self.posts, self.log, self.statuses = [], [], statuses or {}

    def __call__(self, req, timeout):
        if req.get_method() == "POST":
            self.posts.append(json.loads(json.loads(req.data)["triggerInput"]))
            run_id = f"RUN-{len(self.posts)}"
            self.log.append(("POST", run_id))
            return DU.Resp(202, json.dumps({"runId": run_id}).encode())
        run_id = req.full_url.rsplit("/", 1)[1]
        status, error = self.statuses.get(run_id, ("Completed", ""))
        if status.lower() in MC.FINAL:
            self.log.append(("DONE", run_id))
        return DU.Resp(200, json.dumps({**run_with(status), "id": run_id, "error": error}).encode())


def entry(did, iid, name):
    return {"documentId": did, "instructionId": iid, "fileName": name, "fileType": "application/pdf",
            "uploadedAt": "2026-11-20T09:01:00", "mapOriginLabel": "unknown",
            "contentBase64": base64.b64encode(b"%PDF").decode()}


BUNDLE = {"groupId": "G1", "instructions": [{"instructionId": "i1", "documents": [{"documentId": "D1"}]}],
          "documents": [entry("D1", "i1", "D1_a.pdf")]}


def bundles_in(base, names):
    out = base / "run"
    (out / MC.BUNDLES).mkdir(parents=True)
    for n in names:
        (out / MC.BUNDLES / f"{n}.json").write_text(json.dumps({**BUNDLE, "groupId": n}), "utf-8")
    return out, [out / MC.BUNDLES / f"{n}.json" for n in names]


def most_at_once(log):
    """The most Mission Control runs going at the same time in a FakeMC log."""
    going = most = 0
    for what, _ in log:
        going += 1 if what == "POST" else -1
        most = max(most, going)
    return most


# Check how parallel reviews and the conversion fallback behave with pretend Mission Control responses.
def test_bundles_go_two_runs_at_most_and_without_a_conversion_flow_nothing_is_sent_twice(base):
    out, files = bundles_in(base, ["G1", "G2", "G3"])
    mc = FakeMC({"RUN-1": ("Failed", "System.OutOfMemoryException: page images"), "RUN-2": ("Failed", "agent crashed")})
    slept, pending = [], {}
    stopped = MC.send_bundles(DU.mc_cfg(runtime_root=str(base)), out, files, {"v": "T"}, 5, None, mc, slept.append,
                              lambda: 0, pending)
    assert stopped == "" and pending == {} and MC.OOM_WAIT not in slept
    assert sorted(p["groupId"] for p in mc.posts) == ["G1", "G2", "G3"]    # the same body is never sent twice
    assert len(mc.log) == 6 and most_at_once(mc.log) <= MC.RUNS_AT_ONCE    # 2 reviews at once at most (user 2026-12-04)
    assert all(p["documents"] == BUNDLE["documents"] for p in mc.posts)   # inline: the files go in the run itself
    results = MC.load_results(out)
    assert sorted(r["outcome"] for r in results.values()) == ["failed", "failed", "reviewed"]   # RUN-n: in POST order
    log = list(csv.DictReader(io.StringIO((out / MC.RUN_LOG).read_text("utf-8"))))
    assert [r["route"] for r in log] == ["inline"] * 3 and log[0]["documents"] == "1" and log[0]["filesMB"] == "0.00"


CONVERT = DU.MC_BASE + "W-1/trigger"                  # flow 1, conversion only (FakeMC: its runs are CONV-n)
REVIEW_ONLY = DU.MC_BASE + "W-2/trigger"


class FakeFlows(FakeMC):
    """The 3 flows: POST to flow 1 -> CONV-n, whose run holds convertedDocument (its header from the posted fields);
    any other POST -> RUN-n as in FakeMC.  `bad` = fileNames whose conversion fails ('oom' = out of memory once)."""

    def __init__(self, statuses=None, bad=None):
        super().__init__(statuses)
        self.converted, self.bad, self.urls, self.runs = [], dict(bad or {}), [], {}

    def __call__(self, req, timeout):
        if req.get_method() == "POST":
            self.urls.append(req.full_url)
        if req.get_method() == "POST" and req.full_url == CONVERT:
            e = json.loads(json.loads(req.data)["triggerInput"])
            self.converted.append(e["fileName"])
            run_id = f"CONV-{len(self.converted)}"
            block = "\n".join([f"=== DOCUMENT {e['documentId']} ===", *(f"{k}: {e[k]}" for k in MC.HEADER_KEYS),
                                "conversion: ok", "CONTENT:", "fileName: a line of the letter itself",
                                f"=== END DOCUMENT {e['documentId']} ==="])
            bad = self.bad.pop(e["fileName"], None) if e["fileName"] in self.bad else None
            self.runs[run_id] = ({"status": "Failed", "error": "System.OutOfMemoryException"} if bad == "oom" else
                                 {"status": "Failed", "error": "unreadable"} if bad else
                                 {"status": "Completed", "variables": [{"key": "convertedDocument", "value": block}]})
            return DU.Resp(202, json.dumps({"runId": run_id}).encode())
        run_id = req.full_url.rsplit("/", 1)[1]
        if run_id in self.runs:
            return DU.Resp(200, json.dumps({"id": run_id, **self.runs[run_id]}).encode())
        return super().__call__(req, timeout)


def test_a_big_bundle_goes_by_the_backup_route_each_unique_file_converted_once_with_each_instructions_header(base):
    shared, other = base64.b64encode(b"%PDF shared").decode(), base64.b64encode(b"%PDF other").decode()
    docs = [{**entry("D1", "i1", "D1_letter.pdf"), "contentBase64": shared},
            {**entry("D7", "i2", "D7_copy.pdf"), "contentBase64": shared, "uploadedAt": "2026-11-21T10:00:00"},
            {**entry("D2", "i2", "D2_form.pdf"), "contentBase64": other},
            {**entry("D2-ATT1", "i2", "D2-ATT1_scan.pdf"), "contentBase64": ""}]          # unreadable: no file to convert
    bundle = {"groupId": "G1", "documents": docs, "instructions": [
        {"instructionId": "i1", "documents": [{"documentId": "D1", "fileName": "D1_letter.pdf"}]},
        {"instructionId": "i2", "documents": [{"documentId": "D7", "fileName": "D7_copy.pdf"},
                                              {"documentId": "D2", "fileName": "D2_form.pdf"},
                                              {"documentId": "D9", "fileName": "D9_same_as_D2.pdf"}]}]}
    out = base / "run"
    (out / MC.BUNDLES).mkdir(parents=True)
    (out / MC.BUNDLES / "G1.json").write_text(json.dumps(bundle), "utf-8")
    mc, slept = FakeFlows(bad={"D2_form.pdf": "oom"}), []
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT)
    assert MC.send_bundles(cfg, out, [out / MC.BUNDLES / "G1.json"], {"v": "T"}, 0.0001, None, mc, slept.append,
                           lambda: 0, {}) == ""
    assert sorted(mc.converted) == ["D1_letter.pdf", "D2_form.pdf", "D2_form.pdf"]   # same bytes once; OOM: once more
    assert slept.count(MC.OOM_WAIT) == 1 and mc.urls[-1] == DU.MC_BASE + "W-9/trigger"   # the text -> flow 3
    sent = mc.posts[-1]
    assert sent["documents"] == []
    i1, i2 = ({d["documentId"]: d["markdown"] for d in i["documents"]} for i in sent["instructions"])
    assert i1["D1"].startswith("=== DOCUMENT D1 ===\ninstructionId: i1\nfileName: D1_letter.pdf")
    assert i2["D7"].startswith("=== DOCUMENT D7 ===\ninstructionId: i2\nfileName: D7_copy.pdf")   # D1's text, its header
    assert "uploadedAt: 2026-11-21T10:00:00" in i2["D7"] and i2["D7"].endswith("=== END DOCUMENT D7 ===")
    assert "conversion: ok\nCONTENT:\nfileName: a line of the letter itself" in i2["D7"]    # the text is never touched
    assert "instructionId: i2" in i2["D2"] and MC.FAILED_TEXT not in i2["D2"]
    assert MC.FAILED_TEXT in i2["D2-ATT1"] and "fileName: D2-ATT1_scan.pdf" in i2["D2-ATT1"]   # its own line, added
    assert MC.SAME_FILE_TEXT in i2["D9"] and MC.FAILED_TEXT not in i2["D9"]
    result = MC.load_results(out)["G1"]
    assert result["outcome"] == "reviewed" and result["fileWarning"] == MC.FILE_WARNING
    (row,) = csv.DictReader(io.StringIO((out / MC.RUN_LOG).read_text("utf-8")))
    assert (row["route"], row["documents"], row["uniqueFiles"], row["conversionFailed"], row["fileWarning"]) == \
        ("pre-converted", "4", "3", "1", "yes")
    kept = sorted(f.name for f in (out / MC.CONVERTED).iterdir())
    assert kept == sorted(MC.sha(d) + x for d in docs[1:3] for x in (".json", ".md"))   # each text + its facts


def test_the_ui_sees_every_call_of_a_bundle_from_the_start_one_step_per_file_then_the_review(base):
    """<run>/live/<groupId>.json: written before the first call, each file's conversion its own step, then the review."""
    docs = [{**entry("D1", "i1", "D1_letter.pdf"), "contentBase64": base64.b64encode(b"%PDF one").decode()},
            {**entry("D2", "i2", "D2_form.pdf"), "contentBase64": base64.b64encode(b"%PDF two").decode()},
            {**entry("D3", "i2", "D3_scan.pdf"), "contentBase64": ""}]
    bundle = {"groupId": "G1", "documents": docs, "instructions": [
        {"instructionId": "i1", "documents": [{"documentId": "D1"}]},
        {"instructionId": "i2", "documents": [{"documentId": "D2"}, {"documentId": "D3"}]}]}
    out = base / "run"
    (out / MC.BUNDLES).mkdir(parents=True)
    (out / MC.BUNDLES / "G1.json").write_text(json.dumps(bundle), "utf-8")
    live, seen = out / MC.LIVE / "G1.json", []
    flows = FakeFlows(bad={"D2_form.pdf": "oom"})

    def opener(req, timeout):                       # what the UI would read at the moment of each call
        if req.get_method() == "POST":
            seen.append(json.loads(live.read_text("utf-8")))
        return flows(req, timeout)
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT)
    assert MC.send_bundles(cfg, out, [out / MC.BUNDLES / "G1.json"], {"v": "T"}, 0.0001, None, opener,
                           lambda s: None, lambda: 0, {}) == ""
    first = seen[0]                                 # before the first conversion is even accepted
    assert first["stage"] == "working" and first["route"] == "pre-converted" and first["instructions"] == ["i1", "i2"]
    assert [(s["kind"], s["name"]) for s in first["steps"]] == [
        ("convert", "D1_letter.pdf"), ("convert", "D2_form.pdf"), ("convert", "D3_scan.pdf"), ("review", "Review")]
    states = [s["state"] for s in first["steps"]]                # 2 conversions at once: either may be the first POST
    assert "running" in states[:2] and set(states[:2]) <= {"running", "waiting"} and states[2:] == ["failed", "waiting"]
    assert "Sending" in [s.get("status") for s in first["steps"][:2]] and first["steps"][1]["for"] == ["i2"]
    assert first["steps"][-1]["for"] == ["i1", "i2"] and first["steps"][-1]["flow"] == "combined"
    assert seen[-1]["steps"][-1]["state"] == "running" and seen[-1]["steps"][1]["state"] == "done"
    end = json.loads(live.read_text("utf-8"))
    assert end["stage"] == "done"
    assert [(s["state"], s.get("status")) for s in end["steps"]] == [
        ("done", "Completed"), ("done", "Completed"), ("failed", None), ("done", "Completed")]
    assert end["steps"][1]["attempt"] == 2 and end["steps"][-1]["runId"] and "contentBase64" not in live.read_text()


def test_a_stopped_send_leaves_its_steps_marked_stopped_never_running(base):
    out, files = bundles_in(base, ["G1"])

    def opener(req, timeout):
        if req.get_method() == "POST":
            return DU.Resp(202, b'{"runId": "RUN-1"}')
        raise KeyboardInterrupt
    assert "stopped" in MC.send_bundles(DU.mc_cfg(runtime_root=str(base)), out, files, {"v": "T"}, 5, None, opener,
                                        lambda s: None, lambda: 0, {})
    end = json.loads((out / MC.LIVE / "G1.json").read_text("utf-8"))
    assert end["stage"] == "stopped" and end["route"] == "inline"
    (step,) = end["steps"]
    assert step["state"] == "stopped" and "goes on in Mission Control" in step["note"] and step["runId"] == "RUN-1"


class ByBundle(FakeFlows):
    """FakeFlows whose review runs end as `rule(groupId, text_only)` says (POST order no longer fixes the run IDs:
    two reviews can go at once)."""

    def __init__(self, rule):
        super().__init__()
        self.rule = rule

    def __call__(self, req, timeout):
        answer = super().__call__(req, timeout)
        if req.get_method() == "POST" and req.full_url != CONVERT:
            sent = self.posts[-1]
            self.statuses[f"RUN-{len(self.posts)}"] = self.rule(sent["groupId"], sent["documents"] == [])
        return answer


def test_an_inline_run_out_of_memory_goes_once_more_by_the_backup_route_and_text_can_go_to_flow_2(base):
    out, files = bundles_in(base, ["G1", "G2"])
    oom, ok = ("Failed", "System.OutOfMemoryException: page images"), ("Completed", "")
    # G1: inline OOM -> converted -> text to flow 2 -> reviewed.  G2: inline OOM -> converted -> OOM again -> failed
    mc = ByBundle(lambda gid, text: ok if gid == "G1" and text else oom)
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT,
                    mission_control_review_url=REVIEW_ONLY, mission_control_text_review="2")
    assert MC.send_bundles(cfg, out, files, {"v": "T"}, 5, None, mc, lambda s: None, lambda: 0, {}) == ""
    assert sorted(u.rsplit("/", 2)[1] for u in mc.urls) == ["W-1", "W-2", "W-2", "W-9", "W-9"]   # the file: once
    assert sorted((p["groupId"], p["documents"] == []) for p in mc.posts) ==         [("G1", False), ("G1", True), ("G2", False), ("G2", True)]
    assert {g: r["outcome"] for g, r in MC.load_results(out).items()} == {"G1": "reviewed", "G2": "failed"}
    log = list(csv.DictReader(io.StringIO((out / MC.RUN_LOG).read_text("utf-8"))))
    assert sorted((r["groupId"], r["route"]) for r in log) == [("G1", "inline"), ("G1", "pre-converted"),
                                                               ("G2", "inline"), ("G2", "pre-converted")]


def test_five_looks_in_a_row_without_a_status_mean_check_mission_control_by_hand(base, capsys):
    out = base / "run"
    out.mkdir()
    answers = [TimeoutError("timed out"), DU.Resp(200, b'{"status": "Running"}'), TimeoutError("timed out")] + \
              [urllib.error.HTTPError("u", 500, "x", {}, io.BytesIO())] * 4

    def opener(req, timeout):
        assert timeout == MC.READ_TIMEOUT
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    pending = {"G1": "R-1"}
    run = MC.finish(DU.mc_cfg(), out, "G1", "R-1", {"v": "T"}, None, opener, lambda s: None, lambda: 0, pending, {}, 0)
    assert run["status"] == "Unknown" and answers == [] and pending == {}  # the count starts again after a status
    saved = json.loads((out / MC.RESULTS / "G1.json").read_text("utf-8"))
    assert saved["outcome"] == "not finished" and saved["error"] == "check Mission Control by hand: R-1"
    shown = capsys.readouterr().out
    assert "check Mission Control by hand: R-1" in shown and "HTTP 500" in shown and "TimeoutError" in shown
    polls = list(csv.DictReader(io.StringIO((out / MC.POLL_LOG).read_text("utf-8"))))
    assert [p["answer"] for p in polls] == ["TimeoutError: timed out", "Running", "TimeoutError: timed out"] + \
        ["HTTP 500"] * 4


def test_ui_stop_ends_polling_and_preserves_the_sent_bundle_for_a_later_send(base, monkeypatch):
    out, files = bundles_in(base, ["G1", "G2"])
    marker = base / "ui-stop.json"
    monkeypatch.setenv("DAILY_REVIEW_STOP_FILE", str(marker))
    mc, pending = FakeMC({"RUN-1": ("Running", "")}), {}

    def look(req, timeout):
        response = mc(req, timeout)
        if req.get_method() == "GET":
            marker.touch()
        return response

    def must_not_wait(_):
        pytest.fail("kept polling after the UI asked it to stop")

    cfg = DU.mc_cfg(runtime_root=str(base))
    why = MC.send_bundles(cfg, out, files, {"v": "T"}, 5, None, look, must_not_wait, lambda: 0, pending)
    posted = {p["groupId"] for p in mc.posts}               # G2 may be accepted too: 2 reviews can go at once
    assert "stopped from" in why and "G1" in posted and set(pending) == posted and not MC.load_results(out)
    assert all(MC.sent_log(out)[g]["runId"] == pending[g] for g in posted)  # kept, to be read back later

    marker.unlink()
    mc.statuses.clear()
    rest = [f for f in files if f.stem not in pending]
    assert MC.send_bundles(cfg, out, rest, {"v": "T"}, 5, None, mc, must_not_wait, lambda: 0, pending) == ""
    assert sorted(p["groupId"] for p in mc.posts) == ["G1", "G2"]          # never sent twice
    assert pending == {} and sorted(MC.load_results(out)) == ["G1", "G2"]


def test_a_conversion_accepted_before_stop_is_collected_without_resending_it(base, monkeypatch):
    out, files = bundles_in(base, ["G1"])
    marker = base / "ui-stop.json"
    monkeypatch.setenv("DAILY_REVIEW_STOP_FILE", str(marker))
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT)
    mc = FakeFlows()

    def stop_after_acceptance(req, timeout):
        response = mc(req, timeout)
        if req.get_method() == "POST" and req.full_url == CONVERT:
            marker.touch()
        return response

    def send(opener):
        return MC.send_bundles(cfg, out, files, {"v": "T"}, 0.0001, None, opener, lambda _: None, lambda: 0, {})

    assert "stopped from" in send(stop_after_acceptance)
    assert mc.converted == ["D1_a.pdf"] and not mc.posts
    marker.unlink()
    assert send(mc) == ""
    assert mc.converted == ["D1_a.pdf"] and [p["groupId"] for p in mc.posts] == ["G1"]
    assert list((out / MC.CONVERTED).glob("*.pending.json")) == []


def test_an_earlier_run_still_going_is_waited_for_before_anything_is_sent(base):
    out, files = bundles_in(base, ["G2"])
    mc, pending = FakeMC(), {"G1": "RUN-OLD"}
    assert MC.send_bundles(DU.mc_cfg(runtime_root=str(base)), out, files, {"v": "T"}, 5, None, mc, lambda s: None, lambda: 0, pending) == ""
    assert mc.log == [("DONE", "RUN-OLD"), ("POST", "RUN-1"), ("DONE", "RUN-1")]


def test_the_test_bundle_option_leaves_no_run_record(base, monkeypatch):
    out, (path,) = bundles_in(base, ["G1"])
    monkeypatch.setenv("MC_TOKEN", "T")
    mc = FakeMC()
    assert MC.test_bundle(DU.mc_cfg(), path, mc, lambda s: None, None, lambda: 0) == 0
    saved = json.loads((out / "G1.test-result.json").read_text("utf-8"))
    assert saved["runId"] == "RUN-1" and saved["review"] == REVIEW and mc.posts[0]["documents"]
    assert not any((out / f).exists() for f in (MC.SENT_LOG, MC.RESULTS, MC.RUN_LOG))


@pytest.fixture(autouse=True)
def _close_mission_control_logs():
    yield
    MC.close_files()                                  # menu 5 keeps its CSV logs open; a test leaves none behind


def test_menu_5_lists_the_bundles_from_the_index_without_opening_them(base):
    out = base / "run"
    (out / MC.BUNDLES).mkdir(parents=True)
    (out / MC.BUNDLES / "G-big.json").write_text("not read" * 100, "utf-8")     # unreadable: proves it is not opened
    (out / MC.BUNDLES / "G-old.json").write_text(json.dumps({"documents": [1], "instructions": [{"instructionId": "i9"}],
                                                             "clientId": "C9"}), "utf-8")
    (out / MC.INDEX).write_text(json.dumps({"G-big": MC.summary_of({"documents": [1, 2], "instructions": [
        {"instructionId": "i1"}], "clientId": "C1"}, 7.5)}), "utf-8")
    files = MC.bundle_files(out)
    assert [f.stem for f in files] == ["G-old", "G-big"]                       # smallest first
    rows = MC.bundle_rows(files)
    assert [(r[0].stem, r[2], r[3]) for r in rows] == [("G-big", 2, 1), ("G-old", 1, 1)] and rows[0][1] == 7.5
    assert json.loads((out / MC.INDEX).read_text("utf-8"))["G-old"]["clientId"] == "C9"   # added once, then reused


def test_the_already_done_log_takes_a_whole_bundle_in_one_write(base):
    log = MC.DL.DoneLog(base, "mission-control")
    log.add_many([("system3", "i1", "sent", "A1", "bundle G", "run", "Change of Address"),
                  ("system3", "i2", "sent", "A2", "bundle G", "run", "Change of Address")])
    assert set(log.done_before(["i1", "i2", "i3"], ["system3"])) == {"i1", "i2"}


def test_a_bundle_too_big_for_memory_is_listed_by_its_size_and_never_crashes_menu_5(base, monkeypatch):
    out = base / "run"
    (out / MC.BUNDLES).mkdir(parents=True)
    (out / MC.BUNDLES / "G-huge.json").write_text(json.dumps({"documents": [], "instructions": []}) + " " * 2048, "utf-8")
    from pathlib import Path
    real = Path.read_text

    def read_text(self, *a, **k):
        if self.name == "G-huge.json":
            raise MemoryError
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", read_text)
    rows = MC.bundle_rows(MC.bundle_files(out))
    assert [(r[0].stem, r[2], r[3]) for r in rows] == [("G-huge", "?", "?")] and rows[0][1] > 0



# Check the accepted ways to provide sign-in information and how renewal is handled.
def test_the_token_file_is_read_in_every_accepted_form(base):
    f = base / "t.txt"
    f.write_text("# my note\naccess_token=Bearer AAA.BBB.CCC\nrefresh_token = RRR\n", "utf-8")
    assert MC.tokens_from_file(f) == {"v": "AAA.BBB.CCC", "refresh": "RRR"}
    f.write_text("Access token: AAA\nRefresh token: RRR\n", "utf-8")
    assert MC.tokens_from_file(f) == {"v": "AAA", "refresh": "RRR"}
    f.write_text(json.dumps({"access_token": "AAA", "refresh_token": "RRR", "expires_in": 300}), "utf-8")
    assert MC.tokens_from_file(f) == {"v": "AAA", "refresh": "RRR"}
    f.write_text("AAA\nRRR\n", "utf-8")
    assert MC.tokens_from_file(f) == {"v": "AAA", "refresh": "RRR"}


def test_the_token_file_is_used_in_the_background_and_a_renewed_pair_is_written_back(base, monkeypatch, capsys):
    f = base / MC.TOKEN_FILE
    f.write_text("access_token=OLD\nrefresh_token=R1\n", "utf-8")
    monkeypatch.setattr(MC, "token_file", lambda cfg: f)

    def opener(req, timeout):
        return DU.Resp(200, json.dumps({"access_token": "NEW", "refresh_token": "R2"}).encode())
    cfg = DU.mc_cfg(mission_control_token_url="https://login.example.invalid/token", mission_control_client_id="C")
    early = MC.early_sign_in(cfg, opener)
    assert early and capsys.readouterr().out == ""                         # nothing shown while you answer questions
    tok = MC.finish_sign_in(early, cfg, ask=lambda p: pytest.fail("not asked"))
    assert tok["v"] == "NEW" and tok["refresh"] == "R2" and "ROUTE: AUTOMATIC" in capsys.readouterr().out
    assert MC.tokens_from_file(f) == {"v": "NEW", "refresh": "R2"}          # the next run starts with fresh ones


def test_a_refused_token_alerts_rereads_the_file_and_refreshes_by_itself(base, monkeypatch, capsys):
    f = base / MC.TOKEN_FILE
    f.write_text("access_token=OLD\nrefresh_token=R-DEAD\n", "utf-8")
    tok = {"v": "OLD", "refresh": "R-DEAD", "file": str(f)}
    tried = []

    def refreshed(cfg, t, opener=None):
        tried.append(t["refresh"])
        return "FRESH" if t["refresh"] == "R-NEW" else ""
    monkeypatch.setattr(MC, "refreshed", refreshed)
    calls = []

    def call(t):
        calls.append(t)
        if t == "OLD":
            raise MC.KeyRefused("401")
        return "ok"
    f.write_text("access_token=OLD\nrefresh_token=R-NEW\n", "utf-8")       # you updated the refresh token meanwhile
    assert MC.with_token(DU.mc_cfg(), tok, lambda p: pytest.fail("not asked"), call) == "ok"
    assert calls == ["OLD", "FRESH"] and tried == ["R-NEW"]
    shown = capsys.readouterr().out
    assert "ALERT" in shown and "Mission Control refused the token" in shown and "\a" not in shown   # no beep
    tok = {"v": "FRESH", "refresh": "R-NEW", "file": str(f), "refused": {"OLD"}}
    monkeypatch.setattr(MC, "refreshed", lambda cfg, t, opener=None: "")
    answers = iter([""])

    def ask(p):                                         # Enter after you put a new access token in the file
        f.write_text("access_token=TYPED-IN-FILE\n", "utf-8")
        return next(answers)
    calls.clear()
    assert MC.with_token(DU.mc_cfg(), tok, ask, lambda t: (calls.append(t), (_ for _ in ()).throw(MC.KeyRefused("x"))
                                                          if t == "FRESH" else "ok")[1]) == "ok"
    assert calls == ["FRESH", "TYPED-IN-FILE"]


# ---------------------------------------------------------------------------------------------- speed (2026-12-04)

class Slow(FakeFlows):
    """Every run (conversion or review) answers Running for `looks` looks, then Completed.  Records which runs were
    going at each moment: (kind, groupId) per run, kind = convert / review."""

    def __init__(self, looks=3):
        super().__init__()
        import threading
        self.lock, self.looks, self.going, self.moments, self.kind = threading.Lock(), looks, {}, [], {}

    def __call__(self, req, timeout):
        with self.lock:
            if req.get_method() == "POST":
                answer = super().__call__(req, timeout)
                run_id = json.loads(answer.read())["runId"]
                sent = json.loads(json.loads(req.data)["triggerInput"])
                self.kind[run_id] = ("convert", sent["fileName"]) if req.full_url == CONVERT else ("review", sent["groupId"])
                self.going[run_id] = self.looks
                self.moments.append(sorted(self.kind[r] for r in self.going))
                return DU.Resp(202, json.dumps({"runId": run_id}).encode())
            run_id = req.full_url.rsplit("/", 1)[1]
            self.going[run_id] = self.going.get(run_id, 1) - 1
            if self.going[run_id] > 0:
                return DU.Resp(200, json.dumps({"id": run_id, "status": "Running"}).encode())
            del self.going[run_id]
            if run_id.startswith("CONV-"):
                return super().__call__(req, timeout)
            return DU.Resp(200, json.dumps({**run_with("Completed"), "id": run_id}).encode())


def big_bundles(base, names, files=2):
    out = base / "run"
    (out / MC.BUNDLES).mkdir(parents=True)
    for g in names:
        docs = [{**entry(f"{g}-D{n}", f"{g}-i1", f"{g}-D{n}.pdf"),
                 "contentBase64": base64.b64encode(f"%PDF {g} {n}".encode()).decode()} for n in range(files)]
        bundle = {"groupId": g, "documents": docs, "instructions": [{"instructionId": f"{g}-i1", "documents": [
            {"documentId": d["documentId"]} for d in docs]}]}
        (out / MC.BUNDLES / f"{g}.json").write_text(json.dumps(bundle), "utf-8")
    return out, [out / MC.BUNDLES / f"{g}.json" for g in names]


def test_never_more_than_two_runs_and_the_next_bundles_files_convert_beside_a_review(base):
    """User, 2026-12-04: bundle 1's files 2 at a time; then its review + ONE conversion of bundle 2 (then 3 ...);
    a bundle fully converted is reviewed beside the first (2 reviews); never 3 runs."""
    import time
    out, files = big_bundles(base, ["G1", "G2", "G3"], files=3)
    mc = Slow(looks=4)
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT)
    assert MC.send_bundles(cfg, out, files, {"v": "T"}, 0.0001, None, mc, lambda s: time.sleep(0.003),
                           lambda: 0, {}) == ""
    assert max(len(m) for m in mc.moments) <= 2                             # the queue: 2 runs at most, always
    reviews = [m for m in mc.moments if ("review", "G1") in m]
    assert reviews and any(k == "convert" and n.startswith(("G2", "G3")) for m in reviews for k, n in m)   # C
    g1 = [m for m in mc.moments if any(n.startswith("G1") for _, n in m)]
    assert ["convert", "convert"] in [[k for k, _ in m] for m in g1]        # bundle 1: 2 conversions at once
    first_g1_review = next(i for i, m in enumerate(mc.moments) if ("review", "G1") in m)
    assert all(not n.startswith("G1") or k == "review" for k, n in mc.moments[first_g1_review])   # converted first
    assert sorted(MC.load_results(out)) == ["G1", "G2", "G3"] and len(mc.converted) == 9   # every file once


def test_a_review_waiting_for_a_slot_goes_before_conversions_waiting():
    import threading
    import time
    slots, order = MC.Slots(2), []
    slots.acquire("convert"), slots.acquire("convert")                     # both slots busy
    waiters = [threading.Thread(target=lambda k=k: (slots.acquire(k), order.append(k))) for k in ("convert", "review")]
    waiters[0].start()
    time.sleep(0.1)
    waiters[1].start()                                                     # asks AFTER the conversion did
    time.sleep(0.1)
    slots.release("convert")
    time.sleep(0.4)
    assert order == ["review"]                                             # the review got the free slot
    slots.release("convert")
    for t in waiters:
        t.join(2)
    assert order == ["review", "convert"] and slots.most == 2


def file_entry(text: bytes, name="D1.pdf", kind="application/pdf"):
    return {**entry("D1", "i1", name), "fileType": kind, "contentBase64": base64.b64encode(text).decode()}


# Check when stored conversions can be reused and when the file needs fresh work.
def test_a_conversion_is_reused_by_a_later_run_only_when_everything_is_verified_identical(base):
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT)
    e = file_entry(b"%PDF the same letter")
    key = MC.sha(e)
    mc = FakeFlows()
    for run in ("run-A", "run-B"):
        (base / run).mkdir()
    first = MC.convert_file(cfg, base / "run-A", "G1", e, key, {"v": "T"}, None, mc, lambda s: None, lambda: 0)
    assert first and len(mc.converted) == 1 and (MC.cache_dir(cfg) / f"{key}.json").is_file()

    def again(entry_, cfg_=cfg):                                            # a later run: its own folder, same cache
        before = len(mc.urls)                                               # every POST = a conversion sent
        text = MC.convert_file(cfg_, base / "run-B", "G9", entry_, MC.sha(entry_), {"v": "T"}, None, mc,
                               lambda s: None, lambda: 0)
        return text, len(mc.urls) - before

    assert again(e) == (first, 0)                                           # reused: nothing sent
    log = (base / "run-B" / MC.CONVERSION_LOG).read_text("utf-8")
    assert "reused from run run-A - verified identical" in log
    for d in (base / "run-B" / MC.CONVERTED, ):                             # this run's copy is not made by a reuse
        assert not d.exists() or not any(d.iterdir())

    shared = MC.cache_dir(cfg) / f"{key}.md"
    shared.write_text(shared.read_text("utf-8").replace("ok", "OK"), "utf-8")   # changed after it was saved
    assert again(e)[1] == 1
    assert "its text changed after it was saved" in (base / "run-B" / MC.CONVERSION_LOG).read_text("utf-8")
    other_type = file_entry(b"%PDF the same letter", kind="image/tiff")    # same bytes, said to be another type
    assert again(other_type)[1] == 1
    assert "cache refused: fileType differs" in (base / "run-B" / MC.CONVERSION_LOG).read_text("utf-8")
    other_flow = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT + "?v=2")
    e2 = file_entry(b"%PDF a second letter")
    MC.convert_file(cfg, base / "run-A", "G1", e2, MC.sha(e2), {"v": "T"}, None, mc, lambda s: None, lambda: 0)
    mc.converted.clear()
    assert again(e2, other_flow)[1] == 1                                    # another conversion flow: converted again


def test_a_text_that_is_not_a_whole_document_block_is_used_once_but_never_cached(base):
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT)
    e = file_entry(b"%PDF odd")
    (base / "run").mkdir()

    def opener(req, timeout):
        if req.get_method() == "POST":
            return DU.Resp(202, b'{"runId": "CONV-1"}')
        return DU.Resp(200, json.dumps({"id": "CONV-1", "status": "Completed", "variables": [
            {"key": "convertedDocument", "value": "=== DOCUMENT D1 ===\nsome text without its end"}]}).encode())
    text = MC.convert_file(cfg, base / "run", "G1", e, MC.sha(e), {"v": "T"}, None, opener, lambda s: None, lambda: 0)
    assert text.startswith("=== DOCUMENT") and not (MC.cache_dir(cfg) / f"{MC.sha(e)}.json").exists()
    assert MC.text_problem(text) == "no '=== END DOCUMENT' last line (cut short?)"
    assert MC.text_problem("x CONVERSION FAILED y") == "it says CONVERSION FAILED" and MC.text_problem("") == "empty"


def test_a_big_file_is_first_looked_at_later_and_then_every_four_seconds(base):
    """F (VDI 2026-12-04: 5 looks at one converting file downloaded 87 MB)."""
    big = file_entry(b"x" * (3 * MC.MB))
    assert MC.pace_of(big) == (6.0, MC.POLL) and MC.pace_of(file_entry(b"small")) == (0, None)
    assert MC.pace_of(file_entry(b"x" * (30 * MC.MB)))[0] == MC.FIRST_LOOK_MAX
    looks, slept = iter(["Running", "Running", "Completed"]), []

    def opener(req, timeout):
        if req.get_method() == "POST":
            return DU.Resp(202, b'{"runId": "CONV-1"}')
        status = next(looks)
        block = "=== DOCUMENT D1 ===\nconversion: ok\nCONTENT:\ntext\n=== END DOCUMENT D1 ==="
        return DU.Resp(200, json.dumps({"id": "CONV-1", "status": status, "variables": [
            {"key": "convertedDocument", "value": block}]}).encode())
    cfg = DU.mc_cfg(runtime_root=str(base), mission_control_convert_url=CONVERT)
    (base / "run").mkdir()
    assert MC.convert_file(cfg, base / "run", "G1", big, MC.sha(big), {"v": "T"}, None, opener, slept.append, lambda: 0)
    assert slept == [6.0, MC.POLL, MC.POLL]                                 # not 1, 2, 3 ...


def test_menu_1_converts_a_bundle_early_only_once_it_is_certainly_over_the_limit(base):
    paths = TP.make_paths(base)[0]
    out = base / "outbox"
    (out / MC.PREPARED).mkdir(parents=True)

    def case(iid, dids, size):
        P.write_json(paths.downloads / f"{iid}.json", {"documents_table": [
            {"document_id": d, "saved_file": f"{d}.pdf"} for d in dids]})
        for d in dids:
            e = file_entry(b"y" * size, name=f"{d}.pdf")
            P.write_json(out / MC.PREPARED / MC.B.prepared_name(d), [{**e, "documentId": d, "instructionId": ""}])

    class Seen:
        def __init__(self):
            self.got = []

        def submit(self, gid, entry, progress=None, priority=0, key="", load=None):
            self.got.append((key, load()))
    seen = Seen()
    early = MC.EarlyConversion(DU.mc_cfg(mission_control_inline_mb=1), out, paths, seen)
    case("a1", ["A1"], 600_000)                                             # client A: 0.8 MB base64 - not yet
    early.case_ready("a1", "C-A", "Change of Address")
    case("b1", ["B1"], 100_000)                                             # client B: small
    early.case_ready("b1", "C-B", "Change of Address")
    assert seen.got == []
    case("a2", ["A1", "A2"], 600_000)                                       # A1 again (copied) + A2: now over 1 MB
    early.case_ready("a2", "C-A", "change of address")
    assert sorted(e["documentId"] for _, e in seen.got) == ["A1", "A2"]
    assert all(set(e) == set(MC.B.DOCUMENT_FIELDS) and e["instructionId"] == "unknown" and k == MC.sha(e)
               for k, e in seen.got)                                        # exactly what a bundle sends
    case("a3", ["A3"], 10)
    early.case_ready("a3", "C-A", "Change of Address")                      # later files of a big bundle: at once
    assert [e["documentId"] for _, e in seen.got][-1] == "A3"
