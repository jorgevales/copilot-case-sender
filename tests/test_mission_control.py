"""Mission Control bundles (2026-11-30): grouping, packing, the pre-send checks and the document preparation script.
Synthetic data only; files only under SENDER_TEST_ROOT.

    set SENDER_TEST_ROOT=<a folder on approved storage>
    <PYTHON_EXECUTABLE> -B -m pytest -p no:cacheprovider tests
"""
import base64
import io
import json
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
            (folder / d["file_name"]).write_bytes(b"%PDF-1.4 synthetic")
        (folder / "Audit Trail.pdf").write_bytes(b"%PDF-1.4 no text layer")
        (folder / P.DOCUMENTS_TABLE_FILE).write_text("{}", "utf-8")
        P.write_json(folder / f"{e['client_account_number']}{P.SNAPSHOT_SUFFIX}",
                     {"Account Summary": {"metadata": {"retrievedUtc": "2026-11-30T08:00:00+00:00"}}})
    return i, doc_map, rel_map, cases_root, prepared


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


def test_many_files_are_prepared_in_order_and_one_missing_file_stops_nothing(base):
    a, b = base / "D1_a.pdf", base / "D2_b.pdf"
    a.write_bytes(b"%PDF-1.4 a")
    jobs = [(str(a), "D1", "I", "", "unknown"), (str(b), "D2", "I", "", "unknown"), (str(a), "D3", "I", "", "unknown")]
    out = CP.prepare_many(jobs, workers=3)
    assert [o[0]["documentId"] for o in out] == ["D1", "D2", "D3"]
    assert "could not be read" in out[1][0]["fileIssue"] and "fileIssue" not in out[2][0]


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
    assert any("mission_control_convert_url is not set" in p
               for p in MC.S.mission_control_problems(DU.mc_cfg(mission_control_convert_url="")))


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


def test_results_are_waited_for_a_fresh_token_asked_and_a_slow_run_left_for_later(base):
    out = base / "run"
    out.mkdir()
    answers = {"R-1": [urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO()),
                       DU.Resp(200, json.dumps({"run": {"status": "Pending"}, "toolCalls": []}).encode()),
                       DU.Resp(200, json.dumps({"run": run_with(), "toolCalls": []}).encode())],
               "R-2": [DU.Resp(200, json.dumps({"status": "Pending"}).encode())] * 9}
    seen, now = [], [0]

    def opener(req, timeout):
        seen.append((req.full_url.rsplit("/", 1)[1], req.get_header("Authorization")))
        a = answers[req.full_url.rsplit("/", 1)[1]].pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    def sleep(s):
        now[0] += s
    pending, tok = {"G1": "R-1", "G2": "R-2"}, {"v": "OLD"}
    stopped = MC.collect(DU.mc_cfg(mission_control_url=URL), out, pending, tok, lambda _: "Bearer NEW", opener,
                         sleep, lambda: now[0] * 40)                      # each 4 s look counts as about 3 minutes
    assert stopped == "" and pending == {"G2": "R-2"} and tok["v"] == "NEW"
    assert ("R-1", "Bearer OLD") in seen and seen[-1][1] == "Bearer NEW"
    saved = json.loads((out / MC.RESULTS / "G1.json").read_text("utf-8"))
    assert saved["runId"] == "R-1" and saved["outcome"] == "reviewed" and saved["run"]["id"] == "R-1"
    assert MC.collect(DU.mc_cfg(mission_control_url=URL), out, {"G3": "R-3"}, {"v": "T"}, lambda _: "",
                      lambda req, timeout: (_ for _ in ()).throw(urllib.error.HTTPError("u", 403, "x", {}, None)),
                      sleep, lambda: 0) != ""                              # no fresh token: stops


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


# ---------------------------------------------------------------------------------------------- converting (menu 5)

class FakeMC:
    """POST to the conversion workflow (W-C) -> CONV-n, to the review (W-9) -> RUN-n; GET -> the finished run."""

    def __init__(self, fail=()):
        self.posts, self.gets, self.fail = [], [], set(fail)

    def __call__(self, req, timeout):
        if req.get_method() == "POST":
            obj = json.loads(json.loads(req.data)["triggerInput"])
            self.posts.append((req.full_url.split("/workflows/")[1].split("/")[0], obj))
            kind = "CONV" if "/W-C/" in req.full_url else "RUN"
            n = sum(1 for k, _ in self.posts if (k == "W-C") == (kind == "CONV"))
            return DU.Resp(202, json.dumps({"runId": f"{kind}-{n}"}).encode())
        run_id = req.full_url.rsplit("/", 1)[1]
        self.gets.append(run_id)
        if run_id.startswith("CONV-"):
            doc = [o for k, o in self.posts if k == "W-C"][int(run_id[5:]) - 1] if run_id != "CONV-OLD" else \
                {"documentId": "D3", "instructionId": "i2"}
            did = doc["documentId"]
            run = {"status": "Failed" if did in self.fail else "Completed", "variables": [{
                "key": "convertedDocument",
                "value": f"=== DOCUMENT {did} ===\ninstructionId: {doc['instructionId']}\ntext of {did}"}]}
        else:
            run = run_with()
        return DU.Resp(200, json.dumps(run).encode())


def entry(did, iid, name):
    return {"documentId": did, "instructionId": iid, "fileName": name, "fileType": "application/pdf",
            "uploadedAt": "", "mapOriginLabel": "unknown", "contentBase64": base64.b64encode(b"%PDF").decode()}


BUNDLE = {"groupId": "G1", "instructions": [
    {"instructionId": "i1", "documents": [{"documentId": "D1", "fileName": "D1_a.pdf"},
                                          {"documentId": "D2", "fileName": "D2_mail.eml"}]},
    {"instructionId": "i2", "documents": [{"documentId": "D1", "fileName": "D1_a.pdf"},
                                          {"documentId": "D3", "fileName": "D3_x.png"}]}],
    "documents": [entry("D1", "i1", "D1_a.pdf"), entry("D2", "i1", "D2_mail.eml"), entry("D2-ATT1", "i1", "scan.pdf"),
                  entry("D1", "i2", "D1_a.pdf"), entry("D3", "i2", "D3_x.png")]}


def test_each_document_is_converted_once_embedded_per_instruction_and_a_failure_tried_again(base):
    cfg, mc = DU.mc_cfg(), FakeMC(fail={"D3"})
    review, failed = MC.converted_bundle(cfg, base, BUNDLE, {"v": "T"}, None, mc, lambda s: None, lambda: 0)
    assert sorted(o["documentId"] for k, o in mc.posts) == ["D1", "D2", "D2-ATT1", "D3"] and failed == ["D3"]   # side by side
    assert review["documents"] == [] and "contentBase64" not in json.dumps(review)
    i1, i2 = ({d["documentId"]: d for d in i["documents"]} for i in review["instructions"])
    assert list(i1) == ["D1", "D2", "D2-ATT1"] and i1["D2-ATT1"]["fileName"] == "scan.pdf"   # attachment: own entry
    assert "instructionId: i1\ntext of D1" in i1["D1"]["markdown"] and "instructionId: i2\ntext of D1" in i2["D1"]["markdown"]
    assert i2["D3"]["markdown"] == MC.failed_note(entry("D3", "i2", "D3_x.png"))
    assert i2["D3"]["markdown"].splitlines()[-2] == "conversion: " + MC.FAILED_TEXT
    assert sorted(p.name for p in (base / MC.CONVERTED).iterdir()) == ["D1.md", "D2-ATT1.md", "D2.md"]
    MC.converted_bundle(cfg, base, BUNDLE, {"v": "T"}, None, mc, lambda s: None, lambda: 0)
    assert [o["documentId"] for k, o in mc.posts][4:] == ["D3"]               # cached ones never again; D3 retried
    log = (base / MC.CONVERSION_LOG).read_text("utf-8")
    assert "text of" not in log and "D3,CONV-4,Failed - " not in log and ",Failed," in log


def test_a_conversion_started_earlier_is_read_again_never_started_twice(base):
    MC.log_conversion(base, "G1", "D3", "CONV-OLD", "started", 0)            # the earlier menu 5 stopped here
    mc = FakeMC()
    _, failed = MC.converted_bundle(DU.mc_cfg(), base, BUNDLE, {"v": "T"}, None, mc, lambda s: None, lambda: 0)
    assert "D3" not in [o["documentId"] for k, o in mc.posts] and "CONV-OLD" in mc.gets and failed == []


def test_the_test_bundle_option_leaves_no_run_record(base, monkeypatch):
    run = base / "run"
    (run / MC.BUNDLES).mkdir(parents=True)
    path = run / MC.BUNDLES / "G1.json"
    path.write_text(json.dumps(BUNDLE), "utf-8")
    monkeypatch.setenv("MC_TOKEN", "T")
    mc = FakeMC(fail={"D3"})
    assert MC.test_bundle(DU.mc_cfg(), path, mc, lambda s: None, None, lambda: 0) == 0
    saved = json.loads((run / "G1.test-result.json").read_text("utf-8"))
    assert saved["runId"] == "RUN-1" and saved["fileWarning"] == MC.FILE_WARNING and saved["conversionFailures"] == ["D3"]
    assert saved["review"] == REVIEW                                          # the review itself is never changed
    assert not (run / MC.SENT_LOG).exists() and not (run / MC.RESULTS).exists() and not (run / MC.FAILURES).exists()


def test_how_many_bundles_at_once_is_asked_with_the_setting_as_enter():
    answers = iter(["x", "3"])
    assert MC.ask_width(1, 5, lambda _: next(answers)) == 3
    assert MC.ask_width(2, 5, lambda _: "") == 2 and MC.ask_width(1, 2, lambda _: "9") == 2
    assert MC.ask_width(4, 1, lambda _: pytest.fail("not asked")) == 1


@pytest.fixture(autouse=True)
def _close_mission_control_logs():
    yield
    MC.close_files()                                  # menu 5 keeps its CSV logs open; a test leaves none behind
    MC.CONV_STARTED.clear()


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
    monkeypatch.setattr(MC, "token_file", lambda: f)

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
