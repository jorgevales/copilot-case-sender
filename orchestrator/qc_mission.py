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
    """One instruction's bundle: its files (the 7 document fields each), its Received Documents table and its System 2
    snapshot."""
    iid = case["id"]
    table = P.read_json(folder / P.DOCUMENTS_TABLE_FILE, {}) or {}
    meta, entries = [], []

    def add(path: Path, did: str, uploaded: str, label: str):
        meta.append({"documentId": did, "fileName": path.name, "uploadedAt": uploaded, "mapOriginLabel": label})
        entries.extend({**e, "instructionId": iid} for e in CP.prepare_file(str(path), did, iid, uploaded, label))
    for d in table.get("documents") or []:
        if d.get("saved_file") and (folder / d["saved_file"]).is_file():
            add(folder / d["saved_file"], d.get("document_id") or f"NOID-{iid}-{d.get('row')}", d.get("date_created") or "",
                B.ORIGIN_LABELS.get(d.get("origin"), "unknown"))
    audit = table.get("audit_trail") or ""
    if audit and (folder / audit).is_file():
        add(folder / audit, f"AUDIT-{iid}", "", AUDIT_LABEL)
    try:
        snap = json.loads(Path(snapshot).read_text("utf-8")) if snapshot else None
    except (OSError, ValueError):
        snap = None
    return {"groupId": f"{iid}-{datetime.now():%Y%m%d-%H%M%S}", "reviewType": str(case.get("type") or "").title(),
            "reviewDate": P.today(),
            "instructions": [{"instructionId": iid, "type": case.get("type", ""), "accountNumber": case.get("account", ""),
                              "clientNumber": case.get("client", ""), "clientName": case.get("name", ""),
                              "fund": case.get("fund", ""), "amount": case.get("amount", ""),
                              "createdDate": case.get("created", ""), "receivedDate": case.get("received", ""),
                              "documents": meta}],
            "documentsTable": {k: v for k, v in table.items() if k != "written"},
            "automaticChecks": case.get("checks") or [],   # the snapshot checks shown to you (qc_checks.py)
            "registerSnapshots": [{"accountNumber": case.get("account", ""), "snapshot": snap}] if snap else [],
            "documents": entries}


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
        return {"state": "done", "runId": run_id, "text": text[:20000],
                "note": f"{failed} file(s) could not be converted" if failed else ""}
    except MC.KeyRefused:
        return {"state": "failed", "note": "Mission Control refused the sign-in - renew mission_control_tokens.txt"}
    except Exception as exc:                        # noqa: BLE001 - shown on the case, the assistant goes on
        return {"state": "failed", "note": f"{type(exc).__name__}: {str(exc)[:200]}"}
