"""Mission Control bundles: the run's cases grouped and packed the way the "CCLA Daily Statics Oversight AI Review"
workflow expects them (agreed with the user 2026-11-30; stdlib + the optional pypdf for the Audit Trail text).

  ONE bundle = the run's instructions of one customer (Client Number) and one Sub Worktype (System 1's value).
  Only Sub Worktypes in the setting `mission_control_in_scope` are bundled; the others are downloaded (so the maps keep
  the whole picture) but never sent.  An instruction is bundled only when ready, its documents table was recorded and
  its BAM Report Workstep is END (when the report has that column).  Any instruction of a bundle that is not ready
  (held / waiting after System 1's usual retry) holds the WHOLE bundle: it is not sent.
  A document shared with another Sub Worktype of the same customer -> groupMap.crossBundleLinks; with another customer
  -> documentMap.crossCustomerSharedDocuments.  Bundles are never merged.
  Register snapshots: ONLY the accounts of the bundle's own instructions (user: never every account of the customer),
  one per account; snapshotTakenAt = the profile's own retrievedUtc.
  A locked / damaged / unsupported file never holds a bundle: it is sent as it is and listed in documentMap.fileIssues.

Prepared files are cached per Document ID in <run>\\prepared\\ (mission_control.py fills it while cases still arrive),
so a document shared by several instructions is prepared once and sent once per instruction (same documentId,
each copy with its own instructionId: the merged workflow's Interpreter only reads documents whose instructionId
matches its instruction).  Only exact duplicates are dropped: same bytes AND same instructionId (run_documents).
"""
from __future__ import annotations

import base64
import binascii
import datetime
import hashlib
import json
import re
from pathlib import Path

from shared import document_map as DM
from shared import pipeline as P

IN_SCOPE = ["Change of Signature", "Change of Correspondent", "Change of Mandate", "Change of Bank Details",
            "Change of Address"]
ORIGIN_LABELS = {DM.ORIGIN_CUSTOMER: "customer_likely", DM.ORIGIN_PROCESSOR: "processor_likely",
                 DM.ORIGIN_UNKNOWN: "unknown"}
GROUPING_RULES = ["same_client_id", "same_sub_worktype"]
REQUIRED = ("groupId", "clientId", "subWorktype", "groupingRules", "reviewDate", "documentMap", "groupMap",
            "instructions", "documents", "registerSnapshots", "registerSupportingEvidence")
DOCUMENT_FIELDS = ("documentId", "instructionId", "fileName", "fileType", "uploadedAt", "mapOriginLabel",
                   "contentBase64")                         # each documents[] entry: exactly these, never missing
MAP_DROPPED = ("bam_report", "files_in_case_folder", "case_folder", "folder_location", "documents_table_file")
AUDIT_FAILED = "AUDIT TRAIL SUPPLIED AS DOCUMENT {did} (text extraction failed)"


def iso(text) -> str:
    """BAM / System 1 date ('25/11/2026 12:23 PM', UK day first) -> '2026-11-25T12:23:00'.  UK local time kept as it is
    (no time zone added): the reviewers read it as UK time.  '' when it is not a date."""
    return DM.iso_date(text) or ""


def slug(text) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").casefold()).strip("-") or "unknown"


def prepared_name(document_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", document_id) + ".json"


# Read the Audit Trail text so the review can use it alongside other case information.
def audit_text(pdf: Path) -> str:
    """The Audit Trail PDF's text, page by page in order ('' when there is no text layer, pypdf is missing or the
    file cannot be read)."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(pdf))
        return "\n".join((p.extract_text() or "").rstrip() for p in reader.pages).strip()
    except Exception:                                       # noqa: BLE001 - any failure = the PDF goes as a document
        return ""


def snapshot_taken(profile: dict, path: Path) -> tuple:
    """(snapshotTakenAt, approximate?) - the profile's own retrievedUtc, else the file's modified time."""
    meta = ((profile or {}).get("Account Summary") or {}).get("metadata") or {}
    if meta.get("retrievedUtc"):
        return meta["retrievedUtc"], False
    stamp = datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc)
    return stamp.isoformat(timespec="seconds"), True


# ---------------------------------------------------------------------------------------------- grouping

# Group the eligible cases by customer and Sub Worktype.
def group(doc_map: dict, in_scope=None) -> tuple:
    """-> (bundles {(client, sub_worktype): [iid ...]} in report order, skipped {iid: reason}).  `skipped` = not for
    Mission Control at all (other Sub Worktype, Workstep not END); a bundle with an instruction that is not ready is
    still returned here (it is held by `hold_reason`)."""
    wanted = {P.norm_key(s) for s in (in_scope or IN_SCOPE)}
    bundles, skipped, label = {}, {}, {}                    # label: one spelling per Sub Worktype (compared loosely)
    for iid, inst in ((doc_map or {}).get("instructions") or {}).items():
        sub = inst.get("sub_worktype") or ""
        if P.norm_key(sub) not in wanted:
            skipped[iid] = f"Sub Worktype '{sub}' is not in Mission Control's scope"
            continue
        step = ((inst.get("bam_report") or {}).get("columns") or {}).get("Workstep")
        if step not in (None, "") and str(step).strip().upper() != "END":
            skipped[iid] = "its BAM Report Workstep is not END"
            continue
        sub = label.setdefault(P.norm_key(sub), sub)
        bundles.setdefault((inst.get("client_number") or "", sub), []).append(iid)
    return bundles, skipped


# Explain why a group cannot be prepared for review yet.
def hold_reason(doc_map: dict, iids: list) -> str:
    """'' when every instruction can be packed, else why the whole bundle is held."""
    inst = doc_map["instructions"]
    for iid in iids:
        i = inst[iid]
        if not i.get("client_number"):                      # never pack unknown customers together
            return f"instruction {iid} has no Client Number"
        if i.get("status") != "ready":
            return f"instruction {iid} was not retrieved ({i.get('status')}: {i.get('status_reason') or 'no reason'})"
        if not i.get("table_recorded"):
            return f"instruction {iid} has no documents table recorded (run System 1 again for it)"
    return ""


def group_id(run: str, client: str, sub: str) -> str:
    return f"{run}-{slug(client)}-{slug(sub)}"


# ---------------------------------------------------------------------------------------------- one bundle

# Find the prepared documents belonging to the instruction and record missing ones.
def _document_entries(inst: dict, folder: Path, prepared: Path, issues: list) -> tuple:
    """-> (instruction's documents metadata, top-level document entries) for one instruction."""
    meta, entries = [], []
    iid = inst["instruction_id"]
    for n, d in enumerate(inst.get("documents") or [], 1):
        did = d.get("document_id") or f"NOID-{iid}-{n}"
        label = ORIGIN_LABELS.get(d.get("origin"), "unknown")
        uploaded = d.get("date_created") or ""
        meta.append({"documentId": did, "fileName": d.get("file_name", ""), "uploadedAt": uploaded,
                     "mapOriginLabel": label})
        if not d.get("document_id"):
            issues.append({"documentId": did, "instructionId": iid, "fileName": d.get("file_name", ""),
                           "issue": "no Document ID in System 1 (it cannot be matched across instructions)"})
        cached = P.read_json(prepared / prepared_name(did))
        if cached is None:                                  # not prepared while the run went on: do it now
            import ccla_prepare_documents as CP
            cached = CP.prepare_file(str(folder / d.get("file_name", "")), did, "", "", "")
        for e in cached:
            e = {**e, "instructionId": iid, "uploadedAt": uploaded, "mapOriginLabel": label}
            if e.get("fileIssue"):
                issues.append({"documentId": e["documentId"], "instructionId": iid, "fileName": e["fileName"],
                               "issue": e["fileIssue"]})
            entries.append(e)
    return meta, entries


# Pull the cases, files and maps for one group into a review bundle.
def build(run: str, key: tuple, iids: list, doc_map: dict, rel_map: dict, cases_root: Path, prepared: Path) -> tuple:
    """-> (bundle, notes for the console/log: unlisted files, approximate snapshot times; IDs and counts only)."""
    client, sub = key
    inst_all = doc_map["instructions"]
    notes, issues, instructions, documents, snapshots = [], [], [], [], {}
    for iid in iids:
        inst = inst_all[iid]
        folder = Path(cases_root) / inst.get("case_folder", "")
        meta, entries = _document_entries(inst, folder, prepared, issues)
        listed = {d.get("file_name") for d in inst.get("documents") or []}
        for f in sorted(p.name for p in folder.iterdir() if p.is_file()):
            if (f not in listed and f != P.DOCUMENTS_TABLE_FILE and not f.endswith(P.SNAPSHOT_SUFFIX)
                    and f != inst.get("audit_trail") and not f.startswith((".", "~$"))):
                notes.append(f"{iid}: a file in the case folder is not in its documents table - not sent")
        audit_file = inst.get("audit_trail") or ""
        text = (P.read_json(prepared / f"AUDIT-{iid}.json") or {}).get("text") if audit_file else ""
        if audit_file and text is None:
            text = audit_text(folder / audit_file)
        if text:
            history = text
        else:
            did = f"AUDIT-{iid}"
            history = AUDIT_FAILED.format(did=did) if audit_file else "NO AUDIT TRAIL FILE IN THE CASE FOLDER"
            if audit_file:
                import ccla_prepare_documents as CP
                documents.extend(CP.prepare_file(str(folder / audit_file), did, iid, "", "unknown"))
                notes.append(f"{iid}: Audit Trail text could not be read - sent as document {did}")
            else:
                notes.append(f"{iid}: no Audit Trail file")
        instructions.append({"instructionId": iid, "studioWorkTypeLabel": inst.get("sub_worktype", ""),
                             "studioCreatedAt": iso(inst.get("created_date")), "receivedDate": iso(inst.get("received_date")),
                             "endDate": iso(inst.get("end_date")), "auditHistory": history, "documents": meta})
        documents.extend(entries)
        account = P.norm_account(inst.get("client_account_number"))
        snap = folder / f"{account}{P.SNAPSHOT_SUFFIX}"
        if account and account not in snapshots and snap.is_file():
            profile = P.read_json(snap)
            taken, approx = snapshot_taken(profile, snap)
            snapshots[account] = {"accountRef": account, "customerId": client, "snapshotTakenAt": taken,
                                  "profile": profile, **({"snapshotTimeApproximate": True} if approx else {})}
            if approx:
                notes.append(f"{iid}: snapshot time taken from the file (approximate)")
    return {
        "groupId": group_id(run, client, sub), "clientId": client, "subWorktype": sub,
        "groupingRules": list(GROUPING_RULES), "reviewDate": (doc_map.get("run_details") or {}).get("day", ""),
        "documentMap": document_map_slice(doc_map, iids, issues), "groupMap": group_map_slice(doc_map, rel_map, iids),
        "instructions": instructions, "documents": run_documents(documents),
        "registerSnapshots": list(snapshots.values()), "registerSupportingEvidence": [],
    }, notes


def run_documents(entries: list) -> list:
    """The top-level documents as the merged workflow takes them: exactly DOCUMENT_FIELDS, none missing or empty
    ('unknown' instead: a missing one shows as literal {{doc.…}} text in the file's header; only an unreadable
    file's contentBase64 stays ''), and an exact duplicate - same bytes AND same instructionId - sent once."""
    out, seen = [], set()
    for e in entries:
        e = {k: e.get(k) or ("" if k == "contentBase64" else "unknown") for k in DOCUMENT_FIELDS}
        key = (e["instructionId"], hashlib.sha256(e["contentBase64"].encode("ascii")).hexdigest())  # same base64 = same bytes
        if e["contentBase64"] and key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out


# Keep the document map entries that relate to the cases in this bundle.
def document_map_slice(doc_map: dict, iids: list, issues: list) -> dict:
    inst_all = doc_map["instructions"]
    client = inst_all[iids[0]].get("client_number", "")
    instructions = {}
    for iid in iids:
        e = {k: v for k, v in inst_all[iid].items() if k not in MAP_DROPPED}
        e["system1"] = {k: v for k, v in (e.get("system1") or {}).items() if k != "warnings"}
        instructions[iid] = e
    ids = list(dict.fromkeys(d for iid in iids for d in inst_all[iid].get("document_ids") or []))
    docs = {d: doc_map["documents"][d] for d in ids if d in (doc_map.get("documents") or {})}
    cross = [{"documentId": d, "otherInstructionId": x["instruction_id"]}
             for d, doc in docs.items() for x in doc.get("in_instructions") or []
             if x["instruction_id"] not in iids
             and (inst_all.get(x["instruction_id"]) or {}).get("client_number", "") != client]
    return {"how_to_read": doc_map.get("how_to_read") or [], "run_details": doc_map.get("run_details") or {},
            "instructions": instructions, "documents": docs,
            "groups": [g for g in doc_map.get("groups") or [] if set(g.get("instructions") or []) & set(iids)],
            "crossCustomerSharedDocuments": cross, "fileIssues": issues}


def group_map_slice(doc_map: dict, rel_map: dict, iids: list) -> dict:
    inst_all = doc_map["instructions"]
    client, sub = inst_all[iids[0]].get("client_number", ""), inst_all[iids[0]].get("sub_worktype", "")
    links = []
    for iid in iids:
        for r in inst_all[iid].get("related_instructions") or []:
            if r["instruction_id"] not in iids and r.get("client_number", "") == client \
                    and P.norm_key(r.get("sub_worktype")) != P.norm_key(sub):
                links.append({"instructionId": r["instruction_id"], "subWorktype": r.get("sub_worktype", ""),
                              "sharedDocumentIds": r.get("shared_document_ids") or [], "fromInstructionId": iid})
    rel = rel_map or {}
    return {"how_to_read": rel.get("how_to_read") or [], "window_hours": rel.get("window_hours"),
            "customer": next((c for c in rel.get("customers") or [] if c.get("client_number") == client), {}),
            "instructions": {i: (rel.get("instructions") or {}).get(i, {}) for i in iids},
            "crossBundleLinks": links}


# ---------------------------------------------------------------------------------------------- checks

# Check that the bundle has the information and files required before it can be sent.
def problems(bundle: dict) -> list:
    """Why a bundle must not be sent ([] = fine).  IDs only, never a name or content."""
    out = [f"field '{k}' is missing" for k in REQUIRED if k not in bundle]
    if not isinstance(bundle.get("documents"), list):
        return out + ["'documents' is not a list"]
    ids = {i.get("instructionId") for i in bundle.get("instructions") or []}
    if not ids:
        out.append("no instruction")
    inst = (bundle.get("documentMap") or {}).get("instructions") or {}
    for iid in ids:
        e = inst.get(iid) or {}
        if e.get("client_number", "") != bundle.get("clientId") or \
                P.norm_key(e.get("sub_worktype")) != P.norm_key(bundle.get("subWorktype")):
            out.append(f"instruction {iid} is not of this bundle's client and Sub Worktype")
    for n, d in enumerate(bundle["documents"], 1):
        if d.get("instructionId") not in ids:
            out.append(f"document {n} belongs to no instruction of the bundle")
        try:
            base64.b64decode(d.get("contentBase64", ""), validate=True)
        except (binascii.Error, ValueError):
            out.append(f"document {d.get('documentId')} content does not decode")
        did = str(d.get("documentId", ""))
        if not did.startswith(("NOID-", "AUDIT-")) and "-ATT" not in did and \
                not str(d.get("fileName", "")).startswith(did):
            out.append(f"document {did} does not match the start of its file name")
    return out


# Package the bundle in the form expected by Mission Control.
def body(bundle: dict) -> bytes:
    """The request body: {"triggerInput": "<the bundle as ONE JSON string>"}."""
    return json.dumps({"triggerInput": json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))},
                      ensure_ascii=False).encode("utf-8")
