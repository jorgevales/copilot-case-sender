"""MISSION CONTROL for the assistant's prepared cases (user, 2026-12-11) - TESTING, switched on in the side bar.

Only Repurchases for now (one AI reviewer exists).  One instruction per bundle, sent right after the case is prepared:
  1. every file - each Received Document and the Audit Trail - goes through the Documents converter (flow 1,
     mission_control_convert_url), reusing the statics' verified converted cache (the same bytes are never converted
     twice);
  2. the converted text + the case's Received Documents table (origin by the 2-minute rule) + its System 2 snapshot
     go to the Repurchase reviewer (mission_control_dealing_review_url);
  3. the reviewer's final answer is kept on S: (results\\<groupId>.json) and shown on the case card.
The statics' own Mission Control code does the work (mission_control.py: converted_bundle, send_body, wait_run,
result_of), so tokens, retries, the cache and the run reading behave the same.  Nothing is ever asked on a console:
the tokens come from mission_control_tokens.txt.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent
for _p in (HERE.parent, HERE.parent / "3_mission_control"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import mission_control as MC                        # noqa: E402  the statics' Mission Control code
import bundles as B                                 # noqa: E402
import ccla_prepare_documents as CP                 # noqa: E402
from shared import pipeline as P                    # noqa: E402

REVIEWED = {"REPURCHASE"}                           # the only type with an AI reviewer for now (user)
AUDIT_LABEL = "audit_trail"


def ready(cfg) -> str:
    """'' when the settings can send, else what is missing."""
    missing = [n for k, n in (("mission_control_convert_url", "Flow 1 - conversion only"),
                              ("mission_control_dealing_review_url", "Repurchase reviewer")) if not getattr(cfg, k, "")]
    return ("Settings > Mission Control: fill in " + " and ".join(missing)) if missing else ""


def out_dir(folder: Path) -> Path:
    out = folder / "mission-control"
    for sub in ("", MC.CONVERTED, MC.RESULTS):
        (out / sub).mkdir(parents=True, exist_ok=True)
    return out


def bundle_for(case: dict, folder: Path, snapshot: str = "") -> dict:
    """One instruction packed EXACTLY like a statics bundle (bundles.build: the same top-level fields, documentMap with
    the instruction's documents table, the Audit Trail as auditHistory text, registerSnapshots[].profile), so the
    reviewing flow gets the same packaging; the automatic checks go in registerSupportingEvidence."""
    iid = case["id"]
    table = P.read_json(folder / P.DOCUMENTS_TABLE_FILE, {}) or {}
    client = str(table.get("client_number") or case.get("client") or "")
    sub = str(table.get("sub_worktype") or case.get("type") or "").title()
    meta, entries, issues = [], [], []
    for d in table.get("documents") or []:
        if d.get("saved_file") and (folder / d["saved_file"]).is_file():
            did, up = d.get("document_id") or f"NOID-{iid}-{d.get('row')}", d.get("date_created") or ""
            label = B.ORIGIN_LABELS.get(d.get("origin"), "unknown")
            meta.append({"documentId": did, "fileName": d["saved_file"], "uploadedAt": up, "mapOriginLabel": label})
            for e in CP.prepare_file(str(folder / d["saved_file"]), did, iid, up, label):
                if e.get("fileIssue"):
                    issues.append({"documentId": did, "instructionId": iid, "fileName": e.get("fileName", ""), "issue": e["fileIssue"]})
                entries.append({**e, "instructionId": iid})
    audit = table.get("audit_trail") or ""
    history = B.audit_text(folder / audit) if audit and (folder / audit).is_file() else ""
    if not history:                                 # as statics: unreadable text = the PDF goes as document AUDIT-<id>
        if audit and (folder / audit).is_file():
            entries.extend(CP.prepare_file(str(folder / audit), f"AUDIT-{iid}", iid, "", "unknown"))
            history = B.AUDIT_FAILED.format(did=f"AUDIT-{iid}")
        else:
            history = "NO AUDIT TRAIL FILE IN THE CASE FOLDER"
    snaps, path = [], Path(snapshot) if snapshot else None
    profile = P.read_json(path, None) if path and path.is_file() else None
    if profile:
        taken, approx = B.snapshot_taken(profile, path)
        account = P.norm_account(case.get("account", ""))
        snaps.append({"accountRef": account, "customerId": client, "snapshotTakenAt": taken, "profile": profile,
                      **({"snapshotTimeApproximate": True} if approx else {})})
    row = {k: v for k, v in table.items() if k != "written"} | {"client_number": client, "sub_worktype": sub,
                                                               "instruction_id": iid}
    return {
        "groupId": f"{iid}-{datetime.now():%Y%m%d-%H%M%S}", "clientId": client, "subWorktype": sub,
        "groupingRules": list(B.GROUPING_RULES), "reviewDate": P.today(),
        "documentMap": {"how_to_read": table.get("how_to_read") or [], "run_details": {"source": "assistant", "day": P.today()},
                        "instructions": {iid: row}, "documents": {}, "groups": [], "crossCustomerSharedDocuments": [],
                        "fileIssues": issues},
        "groupMap": {"how_to_read": [], "window_hours": None, "customer": {}, "instructions": {iid: {}}, "crossBundleLinks": []},
        "instructions": [{"instructionId": iid, "studioWorkTypeLabel": sub, "studioCreatedAt": B.iso(case.get("created")),
                          "receivedDate": B.iso(case.get("received")), "endDate": "", "auditHistory": history, "documents": meta}],
        "documents": B.run_documents(entries),
        "registerSnapshots": snaps,
        "registerSupportingEvidence": [{"type": "automatic checks (assistant)", "checks": case.get("checks") or []}],
    }


OUTCOMES = ("GOOD_TO_GO", "GOOD_TO_GO_WITH_REGISTER_ACTIONS", "REFER_TO_CCLA", "REINDEX", "PEND", "MANUAL_REVIEW_REQUIRED")
REQUIRED = ("overall_outcome", "summary", "confidence", "studio_answers", "adhoc_reasons", "register_actions")


def review_of(run: dict):
    """The Repurchase reviewer's answer (its output schema) from a finished run, or None when it is not in that shape."""
    final = MC.parsed(MC.final_text(run))
    for x in (final, MC.parsed(final.get("review")) if isinstance(final, dict) else None):
        if isinstance(x, dict) and all(k in x for k in REQUIRED) and x.get("overall_outcome") in OUTCOMES:
            return x
    return None


def review(cfg, case: dict, folder: Path, out: Path, say=lambda text: None, opener=urllib.request.urlopen,
           sleep=time.sleep, clock=time.monotonic) -> dict:
    """Converter, then the reviewer, for one prepared case -> {state done / failed / unknown, note, text, runId}.
    'unknown' = sent but no final answer (never sent again by itself: it may still finish in Mission Control)."""
    nothing = lambda *a, **k: ""                    # never a console question: a refused token = failed
    try:
        tok = MC.file_sign_in(cfg, opener)
        if not tok:
            return {"state": "failed", "note": "no Mission Control token - put mission_control_tokens.txt beside Run.cmd"}
        bundle = bundle_for(case, folder, case.get("snapshot", ""))
        if not bundle["documents"]:
            return {"state": "failed", "note": "no prepared files to send (prepare the case again)"}
        wrong = B.problems(bundle)                  # the statics' own bundle check
        if wrong:
            return {"state": "failed", "note": "bundle not sent: " + "; ".join(wrong)[:300]}
        say(f"converting {len(bundle['documents'])} file(s)")
        text_bundle, failed = MC.converted_bundle(cfg, out, bundle, tok, nothing, opener, sleep, clock)
        say("AI review running")
        body = B.body(text_bundle)
        outcome, detail, _status, run_id = MC.with_token(cfg, tok, nothing, lambda t: MC.send_body(
            cfg, body, t, opener, sleep, cfg.mission_control_dealing_review_url))
        if outcome == "uncertain":
            return {"state": "unknown", "note": detail}
        if outcome != "sent" or not run_id:
            return {"state": "failed", "note": detail}
        run = MC.wait_run(cfg, run_id, tok, nothing, opener, sleep, clock, MC.RUN_WAIT, case["id"], out)
        if run is None or str(run.get("status")) == "Unknown":
            return {"state": "unknown", "runId": run_id,
                    "note": "no final answer within 45 min - check Mission Control (it may still finish)"}
        result = MC.result_of(run)
        MC.save_result(out, bundle["groupId"], run_id, result, run)
        text = MC.final_text(run)
        if str(run.get("status") or "").lower() != "completed" or not text:
            return {"state": "failed", "runId": run_id, "note": (result.get("error") or "finished without a result")[:300]}
        found = review_of(run)
        notes = ([f"{failed} file(s) could not be converted"] if failed else []) + ([] if found else ["the answer is not in the reviewer's output format"])
        return {"state": "done", "runId": run_id, "review": found, "text": (found or {}).get("summary") or text[:20000],
                "note": "; ".join(notes)}
    except MC.KeyRefused:
        return {"state": "failed", "note": "Mission Control refused the sign-in - renew mission_control_tokens.txt"}
    except Exception as exc:                        # noqa: BLE001 - shown on the case, the assistant goes on
        return {"state": "failed", "note": f"{type(exc).__name__}: {str(exc)[:200]}"}
