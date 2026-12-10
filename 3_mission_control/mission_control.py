"""Mission Control - System 3 of the daily review: the run's cases are packed into BUNDLES for the company's "CCLA Daily
Statics Oversight AI Review" workflow (one bundle = one customer + one Sub Worktype; see bundles.py) and sent to its
trigger.  Agreed with the user 2026-11-30:

  run --pipeline <run dir>   started by orchestrator/run_pipeline.py (menu 1, full run).  PREPARES only, never sends:
                             each case's files are prepared the moment System 1 + 2 hand it over (while later cases still
                             download; ccla_prepare_documents.py, cached per Document ID), and once every case is settled
                             the bundles are built, checked and saved in full:
                               RUNTIME_ROOT\\mission-control\\<run>\\bundles\\<groupId>.json   ready to send
                               RUNTIME_ROOT\\mission-control\\<run>\\held\\<groupId>.json      failed a check (not sent)
                             It is also the run's console when System 3 is not in the run (menu 2-4): it then only shows
                             the progress and the sign-in step (plan 'send' = false).
  send                       menu 5: pick a prepared run (Enter = the newest), its unsent bundles are listed biggest
                             first, you choose which (`pick`); they go smallest first.  Bundles already sent (or
                             with an uncertain send) in that run's sent_log.csv are skipped, so a stopped run resumes.
                             Mission Control has 3 flows (their trigger addresses are pasted in setup):
                               combined (main)  converts the files AND reviews them - every bundle goes here first
                               conversion       backup: converts ONE file into text
                               review-only      backup: reviews text already converted (only if setup says so)
                             Route per bundle (send_bundles): request up to mission_control_inline_mb (5 MB) =
                             INLINE, the files inside, to the combined flow; bigger, or out of memory there =
                             PRE-CONVERTED, each unique file through the conversion flow (a verified earlier
                             conversion of the same file is reused), then the text alone to the combined flow (or the
                             review-only flow, as set in setup).
                             At most 2 runs at once (2026-12-04): 2 conversions / 1 review + 1 conversion / 2 reviews;
                             each is read back (GET .../teams/<team>/workflow-runs/<runId>) until
                             Completed / Failed / Cancelled, up to 45 minutes
                             (results/<groupId>.json + the CASES_ROOT workbook 'Mission Control results <run>.xlsx').
                             Any other failure is logged and the next goes.  Still going after 45 minutes, or 5 looks
                             in a row without an answer = labelled for review inside Mission Control, never sent again
                             by itself.  A bundle that FAILED is offered again in menu 5's list (never by menu 1's
                             'send too').
  send --bundle <file>       the same on ONE ready bundle file, for testing: no run record is written.
  check                      the settings, and whether the endpoint answers at all (nothing is sent)

The send:  POST <trigger address>   Content-Type: application/json
           Authorization: Bearer <token>   (mission_control_auth = token: MC_TOKEN, else pasted and SHOWN; never saved)
           body {"triggerInput": "<one JSON string>"}  ->  202 {"runId": ...} (the run is asynchronous: read by GET)
  401/403 = renewed with the refresh token (MC_REFRESH_TOKEN or pasted; optional), else a fresh one is asked, and the work goes on (started runs are read again, never re-sent); Enter =
  stop; timeout = uncertain (never re-sent by itself); 5xx/429 retried 3x; other 4xx = failed, the next bundle goes.
  sent_log.csv keeps groupId, runId, httpStatus, sentAt; run_log.csv one line per finished run (RUN_COLUMNS: route,
  IDs, counts and sizes only - no file content); poll_log.csv every look at a run; conversion_log.csv every file the
  backup route converted.
Nothing here reads the Sub Worktype instructions files: Mission Control's agents already have them.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import collections
import concurrent.futures
import contextlib
import csv
import getpass
import hashlib
import itertools
import json
import os
import queue
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
PROJECT = HERE.parent
for p in (str(PROJECT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from shared import core as S                        # noqa: E402  settings, storage rules, hand-over feed, log
from shared import pipeline as P                    # noqa: E402
from shared import done_log as DL                   # noqa: E402
from shared import document_map as DM               # noqa: E402
from shared import relationship_map as RM           # noqa: E402
import bundles as B                                 # noqa: E402
import ccla_prepare_documents as CP                 # noqa: E402
import results_workbook as RW                       # noqa: E402

UI_ENV = "DAILY_REVIEW_UI"                          # set by ui/server.py: questions come from the UI through stdin
OUTBOX = "mission-control"                       # RUNTIME_ROOT\mission-control\<run>\...
PREPARED, BUNDLES, HELD, SENT_LOG = "prepared", "bundles", "held", "sent_log.csv"
SENT_COLUMNS = ["groupId", "runId", "httpStatus", "sentAt"]
NO_ANSWER = "no answer"                             # httpStatus of an uncertain send (never re-sent by itself)
TRIES = 3
BACKOFF = (5, 15)
PREPARE_CASES = 2                                   # cases prepared at the same time (each with CP.WORKERS files)
EXTRA_PHASES = {"mission-control", "mc-convert", "mc-prepared", "mc-held", "mc-failed", "mc-out_of_scope", "mc-bundle", "safe-stop",
                "mc-waiting"}
RESULTS = "results"                                 # RUNTIME_ROOT\mission-control\<run>\results\<groupId>.json
POLL = 4                                            # seconds between two looks at a running review
RUN_WAIT = 45 * 60                                  # Mission Control may restart a run from the start: long waits are normal
NOT_FINISHED = "Run didn't complete in more than 45 minutes. Please review inside Mission Control"
OOM, OOM_WAIT = "OutOfMemoryException", 60          # a CONVERSION run failed with this is sent once more after 60 s
UNKNOWN_POLLS = 5                                   # looks in a row with no readable status -> "check by hand"
READ_TIMEOUT = 120                                  # a run's details hold its whole input twice: slow to download
FINAL = ("completed", "failed", "cancelled", "canceled")
KNOWN = FINAL + ("pending",)                        # any other status is shown once (the list is not documented)
RUN_LOG = "run_log.csv"                             # one line per finished review run
RUN_COLUMNS = ["groupId", "runId", "route", "workflowVersion", "status", "seconds", "documents", "uniqueFiles",
               "filesMB", "requestMB", "conversionFailed", "blankOrUnreadablePages", "fileWarning", "at"]
POLL_LOG = "poll_log.csv"                           # every look at a run: what came back, its size, how long it took
POLL_COLUMNS = ["runId", "look", "answer", "bytes", "seconds", "at"]
BLANK_PAGE = re.compile(r"\[Page \d+: blank or unreadable")
# Backup route (a bundle over the size limit, or out of memory in the combined flow): its files are converted one at
# a time by the conversion flow, then the text alone is reviewed.
CONVERTED = "converted"                             # <run>\converted\<sha256>.md: each file converted once per run
CONVERT_WAIT = 15 * 60                              # a conversion still going after this counts as failed
RUNS_AT_ONCE = 2                                    # MC runs at the same time (user, 2026-12-04): 2 conversions, or ONE
                                                    # conversion beside a review (the review takes the other slot)
CACHE = "mission-control-cache"                      # RUNTIME_ROOT\mission-control-cache\converted: shared by every run
CACHE_VERSION = 1                                   # a cache entry of another version is never used
BIG_FILE_MB = 2                                     # F: a file this big is looked at later and less often while converting
FIRST_LOOK_PER_MB, FIRST_LOOK_MAX = 2.0, 20         #    first look after 2 s per MB of the file, at most 20 s
CONVERSION_LOG = "conversion_log.csv"
CONVERSION_COLUMNS = ["groupId", "documentId", "sha256", "runId", "status", "seconds", "at"]
HEADER_KEYS = ("instructionId", "fileName", "fileType", "uploadedAt", "mapOriginLabel")
FAILED_TEXT = ("CONVERSION FAILED - this file type could not be converted or the file could not be read. Treat every "
               "value that depends on it as not evidenced and set the case to Review.")
SAME_FILE_TEXT = "the same file as another document of this instruction - its text is given there once."
FILE_WARNING = ("WARNING - one or more files could not be read. See the 'Unreadable file' findings and check those "
                "files manually before relying on this review.")
LOCK = threading.Lock()                             # the token and the pending runs
FILE_LOCK = threading.Lock()                        # the open CSV logs
OPEN_FILES = {}                                     # path -> open log
PRECONVERT_ENV = "DAILY_REVIEW_PRECONVERT"            # set by menu 1 "send too" with the token file: A (early conversion)
LIVE = "live"                                       # <run>\live\<groupId>.json: what MC is doing with it now (the UI)
LIVE_BEAT = 30                                      # seconds: the live file is rewritten at least this often while waiting
INDEX = "bundle_index.json"                         # RUNTIME_ROOT\mission-control\<run>\bundle_index.json (summaries)
BUILD_WORKERS = 6                                   # bundles built side by side at the end of menu 1
READ_WORKERS = 8                                    # bundle files read side by side when the index lacks them
SAFE_ID = re.compile(r"[A-Za-z0-9-]{1,80}")
MB = 1024 * 1024
READ_LIMIT = 128 * MB                                # a run's details: its input twice, and more
STATES = {"prepared": "mc_prepared", "held": "mc_held", "failed": "mc_failed", "out_of_scope": "mc_out_of_scope"}


class KeyRefused(Exception):
    """Mission Control refused the sign-in (401/403): no further bundle can be sent now."""


def names_of(cfg) -> dict:
    return DL.default_names(cfg)


# Find the folder holding one run's prepared bundles and Mission Control records.
def outbox(cfg, run_name: str) -> Path:
    return Path(cfg.runtime_root) / OUTBOX / run_name


def in_scope(cfg) -> list:
    return list(getattr(cfg, "mission_control_in_scope", None) or B.IN_SCOPE)


# ---------------------------------------------------------------------------------------------- preparing (menu 1)

# Prepare documents for a case that is ready and belongs to a work type in scope.
def prepare_case(paths: P.Paths, iid: str, folder: Path, prepared: Path, scope: list) -> int:
    """One handed-over case: each of its documents (once per Document ID) + its Audit Trail text, into `prepared`.
    -> how many files were prepared now.  An out-of-scope case is left alone."""
    m = P.read_json(paths.downloads / f"{iid}.json") or {}
    handed = P.read_json(paths.cases / f"{iid}.json") or {}
    if P.norm_key(m.get("sub_worktype") or handed.get("sub_worktype")) not in {P.norm_key(s) for s in scope}:
        return 0
    jobs = []
    for n, r in enumerate(m.get("documents_table") or [], 1):
        did = r.get("document_id") or f"NOID-{iid}-{n}"
        if r.get("saved_file") and not (prepared / B.prepared_name(did)).exists():
            jobs.append((str(folder / r["saved_file"]), did, "", "", ""))
    for (path, did, *_), entries in zip(jobs, CP.prepare_many(jobs)):
        P.write_json(prepared / B.prepared_name(did), entries)
    audit = m.get("audit") or ""
    if audit:
        P.write_json(prepared / f"AUDIT-{iid}.json", {"text": B.audit_text(folder / audit)})
    return len(jobs)


# Use the completed case information to build and index the bundles available for sending.
def build_bundles(cfg, paths: P.Paths) -> dict:
    """Every case settled: build, check and save the run's bundles -> {iid: (outcome, detail)} for the instructions
    of this run (outcomes: prepared / held / failed / out_of_scope)."""
    out = outbox(cfg, paths.run.name)
    status = DM.read_status(paths) or {}
    doc_map = DM.read_map(paths) if status.get("ok") else None
    rel_map = RM.read(paths) if status.get("relationships_ok") else None
    if not doc_map or not rel_map:
        why = status.get("error") or status.get("relationships_error") or "no map file"
        return {iid: ("failed", f"the run's document / relationship map could not be made ({why}) - no bundle")
                for iid in (doc_map or {}).get("instructions") or {}}
    groups, skipped = B.group(doc_map, in_scope(cfg))
    results = {iid: ("out_of_scope", why) for iid, why in skipped.items()}
    index = {}

    def one(key, iids):                                     # bundles are built side by side (BUILD_WORKERS)
        gid = B.group_id(paths.run.name, *key)
        why = B.hold_reason(doc_map, iids)
        if why:
            return {iid: ("held", f"bundle {gid} held (not sent): {why}") for iid in iids}
        try:
            bundle, notes = B.build(paths.run.name, key, iids, doc_map, rel_map, paths.cases_root, out / PREPARED)
        except Exception as exc:                            # noqa: BLE001 - one bundle never stops the others
            return {iid: ("failed", f"bundle {gid} could not be built ({type(exc).__name__})") for iid in iids}
        bad = B.problems(bundle)
        saved = out / (HELD if bad else BUNDLES) / f"{gid}.json"
        P.write_json(saved, bundle)
        size = file_mb(saved)                               # never B.body() just to measure (MemoryError, 2026-12-01)
        if not bad:
            index[gid] = summary_of(bundle, size)
        issues = len(bundle["documentMap"]["fileIssues"])
        line = (f"bundle {gid}: {len(iids)} instruction(s), {len(bundle['documents'])} document(s), {size:.1f} MB"
                + (f", {issues} file issue(s) noted for the agents" if issues else "")
                + (f" - {len(notes)} note(s): " + "; ".join(notes) if notes else ""))
        return {iid: (("failed", f"bundle {gid} failed its checks (saved in 'held', not sent): " + "; ".join(bad[:5]))
                      if bad else ("prepared", line + " - send it with menu 5")) for iid in iids}

    with concurrent.futures.ThreadPoolExecutor(BUILD_WORKERS) as pool:
        for part in pool.map(lambda kv: one(*kv), list(groups.items())):
            results.update(part)
    if index:
        P.write_json(out / INDEX, {**(P.read_json(out / INDEX) or {}), **index})
    return results


def summary_of(bundle: dict, mb: float) -> dict:
    """What menu 5 shows of a bundle, kept in <run>\\bundle_index.json so the big bundle files are never opened just to
    list them (user, 2026-12-01: ~1000 instructions a run)."""
    return {"mb": round(mb, 3), "documents": len(bundle.get("documents") or []), "clientId": bundle.get("clientId", ""),
            "subWorktype": bundle.get("subWorktype", ""),
            "instructionIds": [i.get("instructionId", "") for i in bundle.get("instructions") or []]}


def file_mb(path: Path) -> float:
    """A bundle's size as sent, from its file size (the base64 files are nearly all of it).  Re-encoding a bundle
    just to measure it held several copies of it in memory: MemoryError on the VDI (user, 2026-12-01)."""
    try:
        return path.stat().st_size / (1024 * 1024)
    except OSError:
        return 0.0


def bundle_index(out: Path, files: list) -> dict:
    """groupId -> summary for `files`: from the index; a bundle missing there (built before it existed) is read once,
    ONE AT A TIME (big files: memory), and added to it - saved as it goes, so a stop never redoes the work."""
    index = P.read_json(out / INDEX) or {}
    missing = [f for f in files if f.stem not in index]
    if missing:
        print(f"Indexing {len(missing)} bundle(s) of this run once (made before the index existed) ...", flush=True)
    for n, f in enumerate(missing, 1):
        try:
            b = json.loads(f.read_text("utf-8"))
            index[f.stem] = summary_of(b, file_mb(f))
        except (OSError, ValueError, MemoryError):
            index[f.stem] = {"mb": round(file_mb(f), 3), "documents": None, "clientId": "", "subWorktype": "",
                             "instructionIds": None}           # too big to read here: size only, counts unknown
        b = None
        if n % 25 == 0 or n == len(missing):
            try:
                P.write_json(out / INDEX, index)
            except OSError:
                pass
    return index


# ---------------------------------------------------------------------------------------------- run --pipeline

# Listen for handed-over cases so document preparation can begin while collection continues.
class MissionFeed(S.PipelineFeed):
    """The sender's hand-over feed; only the sign-in banner differs (no Copilot window, your system names)."""

    names = {"part1": "System 1", "part2": "System 2"}
    third = "  - Mission Control: no sign-in needed here\n"
    no_terminal_wait = float(os.environ.get("DAILY_REVIEW_NO_TERMINAL_WAIT") or 10)   # no console: check every 10 s

    async def confirm_ready(self, stdin, log, stop) -> None:
        async def check_stop():
            stop.check()
            if await asyncio.to_thread(self.control.stopped):
                raise S.Stopped("the pipeline was stopped")

        await check_stop()
        if not self.parts:
            self.control.go()
            return
        names = self.names
        S.say("\n" + "=" * 96 + "\nSIGN IN, THEN PRESS ENTER HERE\n"
              "  - Systems Edge window: " + " and ".join(names[p] for p in self.parts)
              + (f" (keep exactly ONE {names['part1']} tab, showing My Inbox)" if "part1" in self.parts else "") + "\n"
              + self.third + "=" * 96)
        while True:
            try:
                line = await asyncio.wait_for(stdin.line(), timeout=0.25)
            except asyncio.TimeoutError:
                await check_stop()
                continue
            if line is None:
                await stop.sleep(self.no_terminal_wait)
            await check_stop()
            seq = await asyncio.to_thread(self.control.request_check)
            S.say("Checking " + " and ".join(names[p] for p in self.parts) + " ...")
            answers, t0 = {}, time.monotonic()
            while len(answers) < len(self.parts) and time.monotonic() - t0 < S.CHECK_SECONDS:
                await check_stop()
                for part in self.parts:
                    if part not in answers:
                        a = await asyncio.to_thread(self.control.check_answer, part, seq)
                        if a is None and await asyncio.to_thread(self.control.is_finished, part):
                            a = {"ok": False, "problem": f"{names[part]} part has stopped (see its log in the run folder)"}
                        if a:
                            answers[part] = a
                await stop.sleep(0.5)
            problems = [f"{names[p]}: " + (answers[p]["problem"] if p in answers else "no answer yet (still starting?)")
                        for p in self.parts if not answers.get(p, {}).get("ok")]
            if not problems:
                await check_stop()
                await asyncio.to_thread(self.control.go)
                log("pipeline", note="everything is signed in - the run starts now")
                return
            S.say("Not ready yet:\n  - " + "\n  - ".join(problems) + "\nFix this in Edge, then press Enter again.")


# Coordinate preparation in the background, then assemble the review bundles.
async def pipeline_async(ctx, run_dir: Path) -> int:
    cfg, log = ctx.cfg, ctx.log
    stop = S.Stopper()
    feed = MissionFeed(run_dir, ctx, S.local_salt(ctx.rt))
    names = names_of(cfg)
    feed.names = {"part1": names["system1"], "part2": names["system2"]}
    preparing = bool(feed.plan.get("send", True))
    after = bool(feed.plan.get("mc_send_after"))
    feed.third = (("  - Mission Control: each case is prepared, then packed into bundles - SENT at the end of this run "
                   "(tokens already given)\n" if after else
                   "  - Mission Control: each case is prepared, then packed into bundles - nothing is sent now "
                   "(send them with menu 5)\n") if preparing else "  - Mission Control: not part of this run\n")
    out = outbox(cfg, feed.paths.run.name)
    CP.TEMP_DIR = str(Path(cfg.runtime_root) / "tmp")
    done = DL.DoneLog(cfg.runtime_root, "mission-control")
    results, counts, polled = {}, collections.Counter(), {}
    terminal = S.StdinLines()
    relay = asyncio.ensure_future(feed.relay(log, terminal))
    pool = concurrent.futures.ThreadPoolExecutor(PREPARE_CASES)
    loop = asyncio.get_running_loop()
    running = set()
    early = early_conversion(cfg, out, feed.paths, log) if preparing and after else None

    def prepare(case, sub):
        prepare_case(feed.paths, case.id, case.path, out / PREPARED, in_scope(cfg))
        if early is not None:
            try:
                early.case_ready(case.id, (feed.rows.get(case.id) or {}).get("client_number", ""), sub)
            except Exception as exc:                    # noqa: BLE001 - only a head start; the send converts anyway
                log("WARNING", note=f"a file could not be queued for early conversion ({type(exc).__name__})")
    try:
        await feed.confirm_ready(terminal, log, stop)
        if preparing:
            for d in (out / PREPARED, Path(CP.TEMP_DIR)):
                d.mkdir(parents=True, exist_ok=True)
        told = False
        while True:
            for case in await asyncio.to_thread(feed.poll):
                if not preparing:
                    continue                                # System 1 / 2 only: the case stays ready in CASES_ROOT
                if case.blocked:
                    feed.control.hold(case.id, case.blocked, "part3")
                    log("held", case.alias, note=case.blocked)
                    continue
                polled[case.id] = case
                log("mission-control", case.alias, note="preparing its files for Mission Control")
                running.add(loop.run_in_executor(pool, prepare, case, feed.sub_of.get(case.key) or
                                                 (feed.rows.get(case.id) or {}).get("sub_worktype_csv", "")))
            for f in [f for f in running if f.done()]:
                running.discard(f)
                if f.exception():                           # the bundle build prepares that case's files again
                    log("WARNING", note=f"a case's files could not be prepared now "
                                        f"({type(f.exception()).__name__}) - retried when its bundle is built")
            if preparing and polled and not feed.closed and not told:
                told = True
                log("mc-waiting", note="the bundles are built once every case of the run is settled")
            if feed.done and not running:
                break
            await stop.sleep(1.0)
        if preparing and polled and feed.closed and not feed.stopping():
            log("mc-bundle", note="every case is settled - building the Mission Control bundles")
            built = await loop.run_in_executor(pool, build_bundles, cfg, feed.paths)
            for iid, case in polled.items():
                outcome, detail = built.get(iid, ("failed", "not in the run's document map"))
                results[case.key] = (STATES[outcome], detail)
                counts[outcome] += 1
                log("mc-" + outcome, case.alias, note=detail)
                if outcome == "prepared":
                    row = feed.rows.get(iid) or {}
                    try:
                        done.add("system3", iid, "prepared", row.get("account", ""), detail, feed.paths.run.name,
                                 feed.sub_of.get(case.key) or row.get("sub_worktype_csv", ""))
                    except OSError as exc:
                        log("WARNING", case.alias, note=f"the already-done log could not be written: "
                                                        f"{S.safe_exc(ctx.red, exc)}")
        elif preparing:
            for case in polled.values():
                results[case.key] = ("not_sent_stopped", feed.stop_reason())
        if early is not None and early.converter.pending() and not feed.stopping():
            log("mc-convert", note=f"{early.converter.pending()} early conversion(s) still going - waiting for them "
                                   "so the send finds every file ready")
            await asyncio.to_thread(early.converter.wait_all, S.UiStop())
        if early is not None and early.queued:
            log("mc-convert", note=f"{early.queued} file(s) converted early (or reused): the send skips them")
    except S.Stopped:
        log("stopped", note="stopped by you: no bundle was built")
    finally:
        relay.cancel()
        pool.shutdown(wait=True)
        if early is not None:
            early.converter.close()
        try:
            feed.write_results(results)
        except Exception as exc:                            # noqa: BLE001 - the daily report still lists every row
            log("WARNING", note=f"part3-results could not be written: {S.safe_exc(ctx.red, exc)}")
        if preparing:
            made = len(list((out / BUNDLES).glob("*.json"))) if (out / BUNDLES).is_dir() else 0
            S.say(f"\nMISSION CONTROL  {made} bundle(s) ready to send "
                  + ("(sent next)" if after else "(menu 5)") + "  |  "
                  + (", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "no case prepared"))
    return 0


# Arrange early file conversion when the configured review route supports it.
def early_conversion(cfg, out: Path, paths: P.Paths, log) -> EarlyConversion | None:
    """A: on only when menu 1 sends at the end (run_pipeline sets PRECONVERT_ENV), the conversion flow is set up and
    the tokens are in the token FILE.  Its tokens are read here (no refresh test: the menu did it); never asked."""
    if os.environ.get(PRECONVERT_ENV) != "1" or not cfg.mission_control_convert_url:
        return None
    path = token_file(cfg)
    try:
        tok = {**tokens_from_file(path), "file": str(path)} if path.is_file() else {}
    except OSError:
        tok = {}
    if not tok.get("v"):
        return None
    stop = S.UiStop()
    converter = Converter(cfg, out, tok, lambda *_: "", urllib.request.urlopen, lambda t: stop.sleep(t),
                          time.monotonic, Slots())
    log("mc-convert", note="bundles over the size limit get their files converted while the downloads go on "
                           "(2 at a time)")
    return EarlyConversion(cfg, out, paths, converter, log)


def run_command(args) -> int:
    cfg = S.load_config()
    if getattr(args, "detail", None):
        cfg.console_detail = args.detail
    ctx = S.context(cfg)                                # validates; storage rules + write guard, like the sender
    S.MINIMAL_PHASES.update(EXTRA_PHASES | {"held"})
    S.CONSOLE["log"] = ctx.log
    return asyncio.run(pipeline_async(ctx, Path(args.pipeline)))


# ---------------------------------------------------------------------------------------------- sending (menu 5)

def reference_of(body: bytes) -> str:
    """Mission Control's run ID, when its answer is JSON with an id-like field."""
    try:
        obj = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return ""
    if isinstance(obj, dict):
        for k in ("runId", "run_id", "id", "workflowRunId", "reference", "jobId", "job_id", "requestId"):
            if obj.get(k):
                return str(obj[k])[:120]
    return ""


def headers_of(cfg, token: str = "") -> dict:
    headers = {"Accept": "application/json"}
    if cfg.mission_control_auth == "key":
        headers[cfg.mission_control_key_header.strip()] = cfg.mission_control_key
    elif cfg.mission_control_auth == "token":
        headers["Authorization"] = "Bearer " + token
    return headers


def post(cfg, body: bytes, token: str = "", opener=urllib.request.urlopen, url: str = "") -> tuple:
    """One POST to a trigger (default: the combined flow) -> (http status, answer body).  Raises urllib errors."""
    headers = {**headers_of(cfg, token), "Content-Type": "application/json"}
    req = urllib.request.Request(url or cfg.mission_control_url, data=body, headers=headers, method="POST")
    with opener(req, timeout=int(cfg.mission_control_timeout)) as resp:
        return resp.status, resp.read(65536)


# Submit a review request and record whether Mission Control accepted it.
def send_body(cfg, body: bytes, token: str = "", opener=urllib.request.urlopen, sleep=time.sleep,
              url: str = "") -> tuple:
    """One body, up to TRIES times -> (outcome sent / failed / uncertain, plain detail, http status, run ID).
    Raises KeyRefused on 401/403."""
    last, code = "", ""
    stop = S.UiStop()
    for n in range(1, TRIES + 1):
        stop.check()
        try:
            status, answer = post(cfg, body, token, opener, url)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise KeyRefused(f"Mission Control refused the sign-in (HTTP {exc.code}) - the token is wrong or "
                                 "expired")
            code = str(exc.code)
            if exc.code in (408, 429) or exc.code >= 500:
                last = f"Mission Control was busy or had a problem (HTTP {exc.code})"
            else:
                return "failed", f"Mission Control refused this bundle (HTTP {exc.code})", code, ""
        except (socket.timeout, TimeoutError):
            return "uncertain", (f"no answer within {cfg.mission_control_timeout} s after sending - the bundle may "
                                 "have arrived: check Mission Control before sending it again"), NO_ANSWER, ""
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), (socket.timeout, TimeoutError)):
                return "uncertain", (f"no answer within {cfg.mission_control_timeout} s - the bundle may have "
                                     "arrived: check Mission Control before sending it again"), NO_ANSWER, ""
            last = "Mission Control could not be reached (network)"
        except OSError:
            last = "Mission Control could not be reached (connection)"
        else:
            if 200 <= status < 300:
                ref = reference_of(answer)
                return "sent", f"accepted (HTTP {status})" + (f", run {ref}" if ref else ""), str(status), ref
            return "failed", f"unexpected answer from Mission Control (HTTP {status})", str(status), ""
        if n < TRIES:
            sleep(BACKOFF[min(n - 1, len(BACKOFF) - 1)])
    return "failed", f"{last} - tried {TRIES} times", code, ""


def prepared_runs(cfg) -> list:
    """The runs with bundles ready to send, newest first."""
    base = Path(cfg.runtime_root) / OUTBOX
    if not base.is_dir():
        return []
    return sorted((d for d in base.iterdir() if (d / BUNDLES).is_dir() and any((d / BUNDLES).glob("*.json"))),
                  key=lambda d: d.name, reverse=True)


# Look up the send records so a later run can recognise a bundle already submitted.
def sent_log(out: Path) -> dict:
    """groupId -> its last sent_log.csv row."""
    try:
        with open(out / SENT_LOG, encoding="utf-8", newline="") as fh:
            return {r["groupId"]: r for r in csv.DictReader(fh)}
    except FileNotFoundError:
        return {}


def append_row(path: Path, columns: list, row: list) -> None:
    """One CSV row, the file kept OPEN for the whole menu 5 (opening a file on S: for every row was slow); flushed at
    once, so the row is on disk even if the window is closed.  close_files() at the end."""
    with FILE_LOCK:
        fh = OPEN_FILES.get(str(path))
        if fh is None:
            new = not path.exists()
            fh = OPEN_FILES[str(path)] = open(path, "a", encoding="utf-8", newline="")
            if new:
                csv.writer(fh).writerow(columns)
        csv.writer(fh).writerow(row)
        fh.flush()


def close_files() -> None:
    with FILE_LOCK:
        for fh in OPEN_FILES.values():
            try:
                fh.close()
            except OSError:
                pass
        OPEN_FILES.clear()


def log_send(out: Path, gid: str, run_id: str, status: str) -> None:
    append_row(out / SENT_LOG, SENT_COLUMNS, [gid, run_id, status, P.now()])


def already_sent(row: dict) -> bool:
    s = str((row or {}).get("httpStatus", ""))
    return s == NO_ANSWER or (s.isdigit() and 200 <= int(s) < 300)


# Read sign-in answers in a way that works with the console and the app.
def shown_input(prompt: str = "") -> str:
    """Like getpass (one key at a time, so a long pasted token is never cut), but what is pasted IS shown (user,
    2026-12-01: to check it is the right token)."""
    if os.name != "nt" or os.environ.get(UI_ENV):      # the UI sends the whole line at once (no console keys)
        return S.UiStop().prompt(input, prompt)
    import msvcrt
    sys.stdout.write(prompt)
    sys.stdout.flush()
    typed = []
    while True:
        echo, keys = [], [msvcrt.getwch()]
        while msvcrt.kbhit():                               # a paste arrives as a burst: take it all, echo it ONCE
            keys.append(msvcrt.getwch())                    # (one key at a time crawled on the VDI console)
        it = iter(keys)
        for ch in it:
            if ch in "\r\n":
                sys.stdout.write("".join(echo) + "\n")
                sys.stdout.flush()
                return "".join(typed)
            if ch == "\x03":
                raise KeyboardInterrupt
            if ch == "\b":
                if typed:
                    typed.pop()
                    echo.append("\b \b")
            elif ch in ("\x00", "\xe0"):                    # arrow / function key: its second half is skipped
                if next(it, None) is None:
                    msvcrt.getwch()
            else:
                typed.append(ch)
                echo.append(ch)
        sys.stdout.write("".join(echo))
        sys.stdout.flush()


def token_of(cfg, ask=shown_input) -> str:
    """mission_control_auth = token: MC_TOKEN, else pasted (shown).  Never saved or logged."""
    if cfg.mission_control_auth != "token":
        return ""
    token = os.environ.get("MC_TOKEN", "").strip()
    if token:
        out("Mission Control token: taken from MC_TOKEN" + describe(bare(token), ends=False) + ".")
        return bare(token)
    token = secret(ask, "Paste the Mission Control token (shown, never saved), then Enter: ")
    if token:
        out("  Token received: " + describe(token))
    return token


def refresh_of(cfg, ask=shown_input) -> str:
    """The optional refresh token (MC_REFRESH_TOKEN, else pasted, shown; Enter = none): with it an expired access token
    is renewed by the script itself (as Insomnia does).  Never saved or logged."""
    if cfg.mission_control_auth != "token":
        return ""
    token = os.environ.get("MC_REFRESH_TOKEN", "").strip()
    if token:
        out(f"Refresh token: taken from MC_REFRESH_TOKEN ({len(token)} characters).")
        return bare(token)
    token = secret(ask, "Paste the REFRESH token too (shown, never saved), or Enter to skip: ")
    if token:
        out(f"  Refresh token received: {len(token)} characters, starts {token[:6]}... ends ...{token[-6:]}")
    return token


TOKEN_FILE = "mission_control_tokens.txt"            # default: beside Run.cmd; git-ignored, VDI only (setup can move it)
_OUT = threading.local()


def out(text: str) -> None:
    """print(), or kept for later while the sign-in runs in the background (shown when it is joined)."""
    buf = getattr(_OUT, "buf", None)
    if buf is None:
        print(text)
    else:
        buf.append(text)


# Find the file holding the Mission Control sign-in details.
def token_file(cfg) -> Path:
    """The token file chosen in setup (mission_control_token_file), else mission_control_tokens.txt beside Run.cmd."""
    return Path(getattr(cfg, "mission_control_token_file", "") or PROJECT / TOKEN_FILE)


def tokens_from_file(path: Path) -> dict:
    """{"v": access token, "refresh": refresh token} from the token file (user, 2026-12-01: no pasting).  Accepted:
    access_token=... / refresh_token=... lines (':' works too, '#' lines are notes), an OAuth JSON answer
    ({"access_token": ..., "refresh_token": ...}), or just two lines: access token, then refresh token."""
    text = path.read_text("utf-8-sig").strip()
    if text.startswith("{"):
        try:
            j = json.loads(text)
            return {"v": bare(j.get("access_token", "")), "refresh": str(j.get("refresh_token") or "").strip()}
        except ValueError:
            return {}
    found, loose = {}, []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cut = min([i for i in (line.find("="), line.find(":")) if i > 0] or [-1])
        key = line[:cut].strip().lower().replace(" ", "_").replace("-", "_") if cut > 0 else ""
        if key in ("access_token", "access", "token", "bearer", "mc_token"):
            found["v"] = bare(line[cut + 1:])
        elif key in ("refresh_token", "refresh", "mc_refresh_token"):
            found["refresh"] = line[cut + 1:].strip()
        else:
            loose.append(line)
    if "v" not in found and loose:
        found["v"] = bare(loose.pop(0))
    if "refresh" not in found and loose:
        found["refresh"] = loose.pop(0)
    return {"v": found.get("v", ""), "refresh": found.get("refresh", "")}


def save_tokens(tok: dict) -> None:
    """A renewed pair goes back into the token file (it came from there), so the next run starts with fresh ones."""
    path = tok.get("file")
    if not path:
        return
    try:
        tmp = Path(path).with_name("." + TOKEN_FILE + ".tmp")
        tmp.write_text(f"# Mission Control tokens - VDI only, never committed. Renewed by the script {P.now()}.\n"
                       f"access_token={tok.get('v', '')}\nrefresh_token={tok.get('refresh', '')}\n", "utf-8")
        os.replace(tmp, path)
    except Exception as exc:                            # noqa: BLE001 - the run goes on with the tokens in memory
        out(f"  WARNING: the renewed tokens could not be written back to {TOKEN_FILE} ({type(exc).__name__})")


# Use the saved sign-in details and prepare a usable session for sending.
def file_sign_in(cfg, opener=urllib.request.urlopen):
    """The tokens from the token file + the refresh test -> tok, or None when there is no usable file."""
    path = token_file(cfg)
    if cfg.mission_control_auth != "token" or not path.is_file():
        return None
    try:
        found = tokens_from_file(path)
    except OSError as exc:
        out(f"  {TOKEN_FILE} could not be read ({type(exc).__name__}) - the token is asked instead")
        return None
    if not found.get("v"):
        out(f"  {TOKEN_FILE} has no access token (a line access_token=...) - the token is asked instead")
        return None
    out(f"Mission Control tokens: taken from {TOKEN_FILE}" + describe(found["v"], ends=False)
        + (", with a refresh token" if found.get("refresh") else ", no refresh token"))
    tok = {**found, "file": str(path)}
    route_test(cfg, tok, opener)
    return tok


def early_sign_in(cfg, opener=urllib.request.urlopen):
    """Starts file_sign_in in the background at once (menu 1 / menu 5 open), while you answer the other questions.
    -> a handle for finish_sign_in, or None (no token file: the tokens are asked when needed)."""
    if cfg.mission_control_auth != "token" or not token_file(cfg).is_file():
        return None
    box = {}

    def work():
        _OUT.buf = box["lines"] = []
        try:
            box["tok"] = file_sign_in(cfg, opener)
        except Exception as exc:                        # noqa: BLE001 - never lost: the token is asked instead
            box["lines"].append(f"  The token file could not be used ({type(exc).__name__}) - the token is asked")
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t, box


def finish_sign_in(early, cfg, ask=shown_input, ask_refresh=True):
    """The background sign-in's tokens (its lines shown now), else asked as before."""
    if early:
        t, box = early
        stop = S.UiStop()
        if stop.path:
            while t.is_alive():
                stop.check()
                t.join(0.25)
            stop.check()
        else:
            t.join()
        for line in box.get("lines") or []:
            print(line)
        if box.get("tok"):
            return box["tok"]
    return sign_in(cfg, ask, ask_refresh)


def sign_in(cfg, ask=shown_input, ask_refresh=True, opener=urllib.request.urlopen):
    """Both tokens, then the REFRESH TEST at once (user, 2026-12-01: menu 1 before any retrieval, and menu 5) to know
    which route renews the token: AUTOMATIC (the refresh worked; its new token is used) or MANUAL (paste a fresh one
    when it expires).  The token file comes first (no question).  -> {"v": token, "refresh": ...}; None = no token."""
    tok = file_sign_in(cfg, opener)
    if tok:
        return tok
    token = token_of(cfg, ask)
    if cfg.mission_control_auth == "token" and not token:
        return None
    tok = {"v": token, "refresh": refresh_of(cfg, ask if ask_refresh else None)}
    route_test(cfg, tok, opener)
    return tok


def route_test(cfg, tok: dict, opener=urllib.request.urlopen) -> str:
    """-> "automatic" / "manual" (printed).  A refresh that fails is not tried again later (its reason is shown)."""
    if cfg.mission_control_auth != "token":
        return ""
    if tok.get("refresh"):
        out("  Testing the refresh token now ...")
        new = refreshed(cfg, tok, opener)
        if new:
            tok["v"] = new
            out("  ROUTE: AUTOMATIC - the refresh works; the token is renewed by itself whenever it expires.")
            return "automatic"
        out("  ROUTE: MANUAL - the refresh did not work (reason above). When the token expires the script alerts you, "
            "re-reads the token file and tries the refresh again before asking.")
    else:
        out("  ROUTE: MANUAL - no refresh token: when the token expires you will be asked to paste a fresh one.")
    return "manual"


def alert(text: str) -> None:
    """A highlighted line (black on yellow when the console shows colours; no sound - user, 2026-12-01)."""
    bar = "!" * 96
    line = f" {text} "
    if S.use_colour():
        line = f"\x1b[43;30m{line}\x1b[0m"
    out(f"\n{bar}\n{line}\n{bar}")


# Refresh the sign-in details when the current ones can no longer be used.
def renew(cfg, tok: dict, used: str, ask_secret) -> str:
    """The token was refused (user, 2026-12-01): ALERT (beep + highlighted line), re-read the token file, try the
    refresh itself (the file's refresh token when it changed, else the one in memory), then a new access token from
    the file, and only then ask.  -> the new access token, "" = stop."""
    alert(f"ALERT {time.strftime('%H:%M:%S')}: Mission Control refused the token (expired?). Re-reading "
          + (TOKEN_FILE if tok.get("file") else "nothing (no token file)") + " and trying the refresh ...")
    refused = tok.setdefault("refused", set())          # never offered again (the file may still hold an old one)
    refused.add(used)
    for attempt in (1, 2):                              # 2 = after you updated the file and pressed Enter
        found = {}
        if tok.get("file"):
            try:
                found = tokens_from_file(Path(tok["file"]))
            except OSError:
                found = {}
            if found.get("refresh") and found["refresh"] != tok.get("refresh"):
                tok["refresh"] = found["refresh"]
                out(f"  New refresh token found in {TOKEN_FILE}.")
        if tok.get("refresh"):
            new = refreshed(cfg, tok)
            if new:
                return new
        if found.get("v") and found["v"] not in refused:
            out(f"  New access token found in {TOKEN_FILE}" + describe(found["v"], ends=False))
            return found["v"]
        if attempt == 2:
            return ""
        where = f", or update {TOKEN_FILE} and press Enter" if tok.get("file") else ""
        token = secret(ask_secret, f"  Could not renew it. Paste a fresh token (shown){where}, or Enter to stop: ")
        if token:
            out("  Token received: " + describe(token))
            return token
        if not tok.get("file"):
            return ""


def file_token(tok: dict, used: str) -> str:
    """A NEW access token put in the token file meanwhile (its refresh token too) -> it; "" = nothing new there."""
    if not tok.get("file"):
        return ""
    try:
        found = tokens_from_file(Path(tok["file"]))
    except OSError:
        return ""
    if not found.get("v") or found["v"] == used:
        return ""
    tok["refresh"] = found.get("refresh") or tok.get("refresh", "")
    out("  New token found in " + TOKEN_FILE + describe(found["v"], ends=False))
    return found["v"]


def secret(ask, prompt: str) -> str:
    if ask is None or (ask in (getpass.getpass, shown_input) and not keyboard()):   # no keyboard: it would wait
        return ""
    try:
        return bare(ask(prompt))
    except (EOFError, KeyboardInterrupt):
        return ""


def claims_of(token: str) -> dict:
    """The readable middle part of a JWT access token ({} when it is not one).  Read only, never checked or trusted."""
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)).decode("utf-8"))
    except Exception:                                   # noqa: BLE001 - not a JWT: nothing to show
        return {}


def describe(token: str, ends: bool = True) -> str:
    """One line to check the right token was pasted: its two ends, its length and when it expires."""
    text = f"{len(token)} characters, starts {token[:8]}... ends ...{token[-6:]}" if ends else ""
    exp = claims_of(token).get("exp")
    if isinstance(exp, (int, float)):
        left = int(exp - time.time())
        at = time.strftime("%H:%M:%S", time.localtime(exp))
        text += (f", expires {at} (in {left // 60} min {left % 60} s)" if left > 0
                 else f", EXPIRED at {at} ({-left // 60} min ago) - this looks like an old token")
    return text


def token_url_of(cfg, access: str, opener=urllib.request.urlopen) -> str:
    """Where a refresh token is exchanged: the setting mission_control_token_url, else found from the access token's
    issuer (its OpenID discovery document)."""
    url = str(getattr(cfg, "mission_control_token_url", "") or "").strip()
    if url:
        return url
    iss = str(claims_of(access).get("iss") or "").rstrip("/")
    if not iss.startswith("https://"):
        return ""
    m = re.match(r"https://sts\.windows\.net/([^/]+)$", iss)          # Microsoft v1 token
    if m:
        return f"https://login.microsoftonline.com/{m.group(1)}/oauth2/token"
    try:
        req = urllib.request.Request(iss + "/.well-known/openid-configuration", headers={"Accept": "application/json"})
        with opener(req, timeout=30) as resp:
            return str(json.loads(resp.read(65536)).get("token_endpoint") or "")
    except Exception:                                   # noqa: BLE001 - not found: the token is asked instead
        return ""


def refreshed(cfg, tok: dict, opener=urllib.request.urlopen) -> str:
    """A new access token from tok['refresh'] (the refresh token is replaced when a new one comes back); "" = it did
    not work (the reason is printed, never a token)."""
    access, refresh = tok.get("v", ""), tok.get("refresh", "")
    url = tok.get("token_url") or token_url_of(cfg, access, opener)
    c = claims_of(access)
    client = str(getattr(cfg, "mission_control_client_id", "") or "").strip() or str(
        c.get("azp") or c.get("appid") or c.get("client_id") or "")
    if not url or not client:
        out("  Refresh token not used: " + ("the token address is unknown - set mission_control_token_url in setup"
                                              if not url else "the client ID is unknown - set mission_control_client_id"))
        return ""
    if not url.startswith("https://"):                  # never shown: it may be a token pasted in the wrong place
        out("  Refresh token not used: mission_control_token_url in sender_config.json is not an https:// address - "
            "run setup again to clear it")
        return ""
    tok["token_url"] = url
    form = {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client}
    scope = str(getattr(cfg, "mission_control_scope", "") or "").strip()
    if not scope and "/v2.0" in str(c.get("iss") or "") and c.get("scp") and c.get("aud"):
        scope = " ".join(f"{c['aud']}/{s}" for s in str(c["scp"]).split()) + " offline_access"
    if scope:
        form["scope"] = scope
    try:
        req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST",
                                     headers={"Accept": "application/json",
                                              "Content-Type": "application/x-www-form-urlencoded"})
        with opener(req, timeout=60) as resp:
            answer = json.loads(resp.read(1024 * 1024))
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read(65536))
            why = f"{err.get('error', '')}: {str(err.get('error_description', '')).splitlines()[0][:200]}"
        except Exception:                               # noqa: BLE001
            why = ""
        out(f"  Refresh token refused (HTTP {exc.code}) {why}".rstrip())
        return ""
    except Exception as exc:                            # noqa: BLE001 - network: the token is asked instead
        out(f"  Refresh token: the token address could not be reached ({type(exc).__name__})")
        return ""
    new = str(answer.get("access_token") or "")
    if new and answer.get("refresh_token"):
        tok["refresh"] = str(answer["refresh_token"])
    if new:
        out("  Token renewed automatically with the refresh token: " + describe(new, ends=False).lstrip(", "))
        save_tokens({**tok, "v": new})
    return new


def keyboard() -> bool:
    """True when stdin is a real console (on Windows the NUL device also claims to be a terminal), or the UI's pipe."""
    if os.environ.get(UI_ENV):                          # ui/server.py answers every question through stdin
        return True
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return False
        if os.name != "nt":
            return True
        import ctypes
        import msvcrt
        mode = ctypes.c_ulong()
        return bool(ctypes.windll.kernel32.GetConsoleMode(msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.byref(mode)))
    except Exception:                                   # noqa: BLE001 - unsure = no keyboard (never hang)
        return False


def bare(token: str) -> str:
    token = str(token or "").strip()
    return token[7:].strip() if token.lower().startswith("bearer ") else token


COLOURS = {"fail": "41;97", "review": "43;30", "pass": "42;97", "warn": "43;30"}   # red / yellow / green (user)


def paint(text: str, kind: str) -> str:
    """A highlighted line: red = failed, yellow = review / warning, green = passed or nothing to review."""
    return f"\x1b[{COLOURS[kind]}m {text} \x1b[0m" if kind in COLOURS and S.use_colour() else text


def run_label(name: str) -> str:
    """'20261201-171018-f1c7' -> '1 Dec 2026, 17:10' (the folder name when it is not a run name)."""
    m = re.match(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})", name)
    if not m:
        return name
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    y, mo, d, h, mi = m.groups()
    return f"{int(d)} {months[int(mo) - 1]} {y}, {h}:{mi}"


def bundle_label(gid: str, index: dict | None = None) -> str:
    """A bundle as people read it: 'C1 - Change of Address' (the groupId when the index does not know it)."""
    s_ = (index or {}).get(gid) or {}
    return f"{s_['clientId']} - {s_['subWorktype']}" if s_.get("clientId") and s_.get("subWorktype") else gid


def verdict_kind(result: dict) -> str:
    """fail / review / pass for the colour of a result line."""
    if result.get("outcome") == "not finished":
        return "review"
    if result.get("outcome") != "reviewed":
        return "fail"
    found = {str(i.get("status", "")).strip().lower() for i in (result.get("review") or {}).get("instructions") or []
             if isinstance(i, dict)}
    return "fail" if found & {"fail", "failed", "incorrect"} else "review" if found - {"pass", "passed", "correct", ""} \
        else "pass"


# Let the user choose which earlier run to work with.
def ask_run(runs: list, ask=input) -> Path:
    print("\nPrepared runs (newest first):")
    shown = runs[:9]
    for n, d in enumerate(shown, 1):
        total, sent = len(list((d / BUNDLES).glob("*.json"))), sum(already_sent(r) for r in sent_log(d).values())
        print(f"  {n}  {run_label(d.name):<20} {total} bundle(s), {sent} sent")
    while True:
        try:
            answer = ask("Enter = the newest, or its number: ").strip()
        except EOFError:
            answer = ""
        if not answer:
            return shown[0]
        if answer.isdigit() and 1 <= int(answer) <= len(shown):
            return shown[int(answer) - 1]
        print("  Please press Enter or type a number from the list.")


PICK_HELP = ("Which ones?  Enter = all  |  1,3,5-8  |  first 3  |  last 3  |  not 2,4  |  under 5 (MB)  |  "
             "over 5  |  none")


def bundle_rows(files: list, index: dict | None = None) -> list:
    """(path, MB as sent, documents, instructions) of each bundle, biggest first (from the index: no bundle opened)."""
    index = bundle_index(files[0].parent.parent, files) if index is None and files else (index or {})
    rows = []
    for f in files:
        s = index.get(f.stem)
        rows.append((f, s["mb"], "?" if s.get("documents") is None else s["documents"],
                     "?" if s.get("instructionIds") is None else len(s["instructionIds"])) if s
                    else (f, file_mb(f), "?", "?"))
    return sorted(rows, key=lambda r: r[1], reverse=True)


def bundle_files(out: Path) -> list:
    """The run's bundle files, smallest first (sizes come with the folder listing: no extra look per file)."""
    try:
        with os.scandir(out / BUNDLES) as it:
            found = [(e.stat().st_size, e.path) for e in it if e.name.endswith(".json") and e.is_file()]
    except FileNotFoundError:
        return []
    return [Path(p) for _, p in sorted(found)]


def pick(text: str, sizes: list):
    """The bundles (0-based, in the shown biggest-first order) a typed choice means; None = not understood."""
    n, t = len(sizes), text.strip().lower()
    if t in ("", "all", "a"):
        return list(range(n))
    if t in ("none", "no", "n", "q", "0"):
        return []
    word, _, rest = t.partition(" ")
    rest = rest.strip()
    if word in ("first", "top", "last") and rest.isdigit():
        k = min(int(rest), n)
        return list(range(n - k, n)) if word == "last" else list(range(k))
    if word in ("under", "over"):
        try:
            mb = float(rest.replace("mb", "").strip())
        except ValueError:
            return None
        return [i for i, s in enumerate(sizes) if (s <= mb if word == "under" else s > mb)]
    leave_out = word in ("not", "except")
    chosen = set()
    for part in (rest if leave_out else t).replace(" ", ",").split(","):
        if not part:
            continue
        lo, dash, hi = part.partition("-")
        if not lo.isdigit() or (dash and not hi.isdigit()):
            return None
        a, b = int(lo), int(hi or lo)
        if not 1 <= a <= b <= n:
            return None
        chosen.update(range(a - 1, b))
    if not chosen:
        return None
    return [i for i in range(n) if (i in chosen) != leave_out]


# Offer the prepared bundles and use the user's choice to make the send list.
def ask_bundles(rows: list, limit: float, ask=input, marks=None, index=None) -> list:
    """Shows the bundles biggest first (size, documents, instructions) and returns the paths chosen.  A bundle whose
    request will likely be over `limit` MB (files + a third for base64) is marked: it goes by the backup route."""
    print("\nBundles to send (biggest first):")
    print(f"  {'#':>3}  {'size':>8}  {'docs':>4}  {'cases':>5}  customer - Sub Worktype")
    for n, (f, mb, docs, ins) in enumerate(rows, 1):
        flag = ("   big: backup route" if mb * 4 / 3 > limit else "") + (f"   {marks[f]}" if f in (marks or {}) else "")
        print(f"  {n:>3}  {mb:>5.2f} MB  {docs:>4}  {ins:>5}  {bundle_label(f.stem, index)}{flag}")
    print(f"  total {sum(r[1] for r in rows):.2f} MB in {len(rows)} bundle(s)")
    while True:
        try:
            chosen = pick(ask(PICK_HELP + "\n> "), [r[1] for r in rows])
        except EOFError:
            chosen = list(range(len(rows)))
        if chosen is None:
            print(f"  Not understood - use the numbers 1 to {len(rows)}, as in the examples.")
            continue
        if not chosen:
            return []
        mb = sum(rows[i][1] for i in chosen)
        try:
            ok = ask(f"Send {len(chosen)} bundle(s), {mb:.2f} MB, smallest first? Enter = yes, n = choose again: ")
        except EOFError:
            ok = ""
        if ok.strip().lower() in ("", "y", "yes"):
            return [rows[i][0] for i in chosen]


# Choose the send path for a saved run or a single-bundle test.
def send_command(args, opener=urllib.request.urlopen, sleep=time.sleep, ask=input, ask_secret=shown_input,
                 clock=time.monotonic) -> int:
    S.UiStop().check()
    cfg = S.load_config()
    S.context(cfg)                                      # storage rules + write guard
    problems = S.mission_control_problems(cfg)
    if problems:
        print("Mission Control settings - fix in 'Run.cmd setup':\n  - " + "\n  - ".join(problems))
        return 2
    if not cfg.mission_control_url:
        print("Mission Control: no endpoint address yet - add it in setup (menu 6). Nothing was sent.")
        return 2
    if getattr(args, "bundle", None):
        try:
            return test_bundle(cfg, Path(args.bundle), opener, sleep, ask_secret, clock)
        finally:
            close_files()
    early = early_sign_in(cfg)                          # token file: read + refresh test NOW, in the background
    whole = bool(getattr(args, "all", False))          # menu 1 "send too": no question, every unsent bundle
    runs = prepared_runs(cfg)
    if getattr(args, "run", None):
        runs = [d for d in runs if d.name == args.run]
    if not runs:
        print("No prepared bundles " + (f"in run {args.run}." if getattr(args, "run", None)
                                         else "yet - run a full run (menu 1) first."))
        return 0
    out = runs[0] if getattr(args, "run", None) else ask_run(runs, ask)
    try:
        return send_run(cfg, out, whole, args, opener, sleep, ask, ask_secret, clock, early)
    finally:
        close_files()


# Work out what the chosen run still needs to send or collect.
def send_run(cfg, out: Path, whole: bool, args, opener, sleep, ask, ask_secret, clock, early=None) -> int:
    logged = sent_log(out)
    results = load_results(out)
    mc_failed = {g for g, r in results.items() if r.get("outcome") == "failed"
                 and r.get("runId") == (logged.get(g) or {}).get("runId")}
    files = bundle_files(out)                           # smallest first
    # failed in Mission Control: offered again only in menu 5's list, where you pick it (never by --all - user 2026-12-03)
    todo = [f for f in files if not already_sent(logged.get(f.stem)) or (f.stem in mc_failed and not whole)]
    pending = {g: r["runId"] for g, r in logged.items() if already_sent(r) and r.get("runId")
               and (results.get(g) or {}).get("runId") != r["runId"]}
    unsure = [f.stem for f in files if (logged.get(f.stem) or {}).get("httpStatus") == NO_ANSWER]
    print(f"\nRun of {run_label(out.name)}: {len(files)} bundle(s) - {len(files) - len(todo)} sent, {len(todo)} to send"
          + (f", {len(pending)} result(s) to collect" if pending else ""))
    for gid in unsure:
        print(f"  UNCERTAIN earlier send, not sent again: {gid} - check Mission Control (delete its line in "
              f"{SENT_LOG} to send it again)")
    if not todo and not pending:
        return 0
    limit = float(cfg.mission_control_inline_mb)
    marks = {f: "failed in MC" for f in todo if f.stem in mc_failed}
    index = bundle_index(out, todo) if todo else {}
    groups = {g for g in (getattr(args, "groups", None) or "").split(",") if g}
    chosen = set([f for f in todo if f.stem in groups] if groups else todo if whole
                 else ask_bundles(bundle_rows(todo, index), limit, ask, marks, index) if todo else ())
    todo = [f for f in todo if f in chosen]                # still smallest first
    if not todo and not pending:
        print("Nothing chosen - nothing was sent.")
        return 0
    tok = finish_sign_in(early, cfg, ask_secret, ask_refresh=not whole)   # the file's (tested already), else asked
    if tok is None:
        print("No token - nothing was sent. Set MC_TOKEN or paste the token when asked.")
        return 2
    stopped = send_bundles(cfg, out, todo, tok, limit, ask_secret, opener, sleep, clock, pending, index)
    if stopped:
        print(f"STOPPED: {stopped}. Choose menu 5 again to go on: bundles already sent are not sent again, and runs "
              "still going in Mission Control are waited for first.")
    path = RW.save(cfg.cases_root, out.name, result_entries(out, pending))
    print(f"Results workbook: {path}" if path else "WARNING: the results workbook could not be written "
          f"(the results are kept in {out / RESULTS}).")
    try:
        DL.DoneLog(cfg.runtime_root, "mission-control").write_xlsx(cfg.cases_root, names_of(cfg))
    except Exception:                                   # noqa: BLE001 - a convenience; the log itself is safe
        pass
    return 3 if stopped else 0


# Keep progress records the app can use to show what is happening now.
class Progress:
    """What Mission Control is doing with ONE bundle, for the UI's progress bars: <run>\\live\\<groupId>.json, written
    the moment the bundle is opened and at every change (and every LIVE_BEAT s while a run is read).  One step per call
    to Mission Control: each unique file through the conversion flow (backup route), then the review run.  Names, IDs,
    states and times only - never a file's text.  A write that fails never stops the send (the UI's view only)."""

    def __init__(self, out: Path, gid: str, instructions=()):
        self.path, self.last, self.lock = out / LIVE / f"{gid}.json", 0.0, threading.RLock()   # 2 conversions at once
        self.data = {"groupId": gid, "t": time.time(), "startedAt": P.now(), "at": "", "stage": "opening",
                     "route": "", "instructions": list(instructions), "steps": []}
        self.save()

    def save(self) -> None:
        with self.lock:
            self.data["at"], self.last = P.now(), time.monotonic()
            try:
                P.write_json(self.path, self.data)
            except OSError:
                pass

    def find(self, key: str) -> dict:
        with self.lock:
            return next((s for s in self.data["steps"] if s["key"] == key), {})

    def add(self, route: str, steps: list) -> None:
        with self.lock:
            self.data["route"], self.data["stage"] = route, "working"
            self.data["steps"] += [{"state": "waiting", **s} for s in steps]
            self.save()

    def step(self, key: str, **fields) -> None:
        with self.lock:
            self.find(key).update(fields)
            self.save()

    def seen(self, key: str):
        """wait_run's callback: a new Mission Control status is shown at once; otherwise a heartbeat every LIVE_BEAT s."""
        def look(status: str):
            with self.lock:
                s = self.find(key)
                if (status and status != s.get("status")) or time.monotonic() - self.last > LIVE_BEAT:
                    if status:
                        s["status"] = status
                    self.save()
        return look

    def end(self, stage: str = "done") -> None:
        with self.lock:
            if stage != "done":                     # stopped here: a run already accepted goes on in Mission Control
                for s in self.data["steps"]:
                    if s["state"] in ("running", "waiting") and (s["state"] == "running" or s["kind"] == "convert"):
                        s.update(state="stopped", endedAt=P.now(), note="no longer followed here" + (
                            " - it goes on in Mission Control" if s.get("runId") else ""))
            self.data["stage"] = stage
            self.save()


def review_step(n: int, flow: str, instructions: list) -> dict:
    return {"key": f"review-{n}", "kind": "review", "name": "Review", "flow": flow, "for": instructions,
            "limit": RUN_WAIT}


def convert_steps(out: Path, docs: list) -> list:
    """One step per unique file (SHA-256), in the order converted_bundle converts them."""
    steps = {}
    for e in docs:
        key = sha(e)
        s = steps.setdefault(key, {"key": "convert-" + key, "kind": "convert", "flow": "conversion",
                                   "name": e.get("fileName") or e.get("documentId", ""), "doc": e.get("documentId", ""),
                                   "for": [], "limit": CONVERT_WAIT})
        if e.get("instructionId") and e["instructionId"] not in s["for"]:
            s["for"].append(e["instructionId"])
        if not e.get("contentBase64"):
            s.update(state="failed", note="no file to convert - the review is told so")
    return list(steps.values())                        # a file converted before shows "done" as soon as it is checked


def flow_name(cfg, url: str) -> str:
    return "review-only" if url == cfg.mission_control_review_url and url != cfg.mission_control_url else "combined"


def spawn(fn, *args) -> concurrent.futures.Future:
    """fn(*args) in a DAEMON thread -> its Future (a stopped menu 5 never waits 45 minutes for a review thread)."""
    job = concurrent.futures.Future()

    def work():
        if job.set_running_or_notify_cancel():
            try:
                job.set_result(fn(*args))
            except BaseException as exc:                # noqa: BLE001 - handed to the main thread
                job.set_exception(exc)
    threading.Thread(target=work, daemon=True).start()
    return job


# Send the selected bundles, manage overlapping work and gather outcomes.
def send_bundles(cfg, out: Path, todo: list, tok: dict, limit: float, ask_secret, opener, sleep, clock,
                 pending: dict, index: dict | None = None) -> str:
    """The run's bundles, in order (user, 2026-12-04), never more than RUNS_AT_ONCE (2) Mission Control runs at once
    (Slots: 2 conversions / 1 review + 1 conversion / 2 reviews):
      1. runs still going from an earlier menu 5 are read back first (each holds a slot; never sent again);
      2. a bundle's files, if its route needs it, are converted (Converter: 2 at a time, or 1 beside a review);
      3. its review is sent as soon as a slot is free and followed in its own thread, while the next bundle's files
         are converted in the other slot (C); a bundle whose files are all converted is reviewed beside the first.
    This computer holds ONE bundle at a time (the one being converted); a bundle in review is followed by its run ID.
    The route of each bundle (after the 3 Dec live run):
      inline         the request is `limit` MB or less: the bundle goes as it was prepared, its files inside, to the
                     combined flow (it converts them itself).
      pre-converted  the request is bigger (and the conversion flow is set up): its files are converted first by the
                     conversion flow (a verified earlier conversion of the same file is reused), then only the text
                     is reviewed (text_review_url).
    An inline run that ends Failed with an OutOfMemoryException goes once more pre-converted (the same body is never
    sent twice); any other failure is logged and the next bundle goes.  -> "" or why the sending stopped."""
    done = DL.DoneLog(cfg.runtime_root, "mission-control")
    index, counts = index or {}, collections.Counter()
    backup = bool(cfg.mission_control_convert_url)
    stop = S.UiStop()
    slots, mine = Slots(), threading.Lock()
    reviews, followed = [], []                          # review Futures; Progress of every bundle started

    def cancellable_wait(seconds):
        stop.sleep(seconds, sleep)

    converter = Converter(cfg, out, tok, ask_secret, opener, cancellable_wait, clock, slots) if backup else None

    def problem():                                      # a review thread that stopped the sending (token, stop, Ctrl+C)
        for job in reviews:
            if job.done() and job.exception() is not None:
                raise job.exception()

    def prepared(path: Path):
        """Main thread: open the bundle, convert its files if its route needs it -> what its review sends."""
        gid, label = path.stem, bundle_label(path.stem, index)
        progress = Progress(out, gid, (index.get(gid) or {}).get("instructionIds") or [])   # the UI sees it at once
        followed.append(progress)
        try:
            bundle = json.loads(path.read_text("utf-8"))
            body = B.body(bundle)
        except MemoryError:                                 # nothing sent or logged: offered again by the next menu 5
            print(paint(f"{label}: NOT SENT - not enough memory to open this bundle", "fail"))
            progress.add("", [{"key": "open", "kind": "open", "name": "Open the bundle", "state": "failed",
                               "note": "not enough memory to open this bundle - not sent"}])
            progress.end("done")
            return None
        iids = [i.get("instructionId", "") for i in bundle.get("instructions") or []]
        progress.data["instructions"] = iids
        docs = bundle.get("documents") or []
        info = {"documents": len(docs), "uniqueFiles": len({sha(d) for d in docs}), "conversionFailed": 0,
                "filesMB": sum(raw_size(d.get("contentBase64") or "") for d in docs) / MB}
        rows = [(i.get("instructionId", ""), (bundle.get("documentMap") or {}).get("instructions", {})
                 .get(i.get("instructionId", ""), {})) for i in bundle.get("instructions") or []]
        big = len(body) > limit * MB
        route = "pre-converted" if big and backup else "inline"
        if big and not backup:
            print(paint(f"  {label}: {len(body) / MB:.1f} MB request, over {limit:g} MB, but no conversion flow is set "
                        "up - sent with its files anyway", "warn"))
        url = cfg.mission_control_url
        if route == "pre-converted":
            body, url = converted_body(bundle, progress, info, 1, label, len(body))
        else:
            progress.add(route, [{**review_step(1, "combined", iids), "name": "Review (files inside)"}])
        info.update(route=route, requestMB=len(body) / MB)
        return {"path": path, "gid": gid, "label": label, "body": body, "url": url, "route": route, "info": info,
                "rows": rows, "iids": iids, "progress": progress, "attempt": 1}

    def converted_body(bundle, progress, info, attempt, label, size):
        iids = [i.get("instructionId", "") for i in bundle.get("instructions") or []]
        progress.add("pre-converted", convert_steps(out, bundle.get("documents") or [])
                     + [review_step(attempt, flow_name(cfg, text_review_url(cfg)), iids)])
        print(f"  {label}: {size / MB:.1f} MB request - backup route: its {info['uniqueFiles']} file(s) are converted "
              "first (2 at a time, or 1 beside a review) ...")
        text_bundle, info["conversionFailed"] = converted_bundle(cfg, out, bundle, tok, ask_secret, opener,
                                                                 cancellable_wait, clock, progress, converter)
        return B.body(text_bundle), text_review_url(cfg)

    def review(job: dict) -> str:
        """Review thread: the slot is already held (taken by the main thread, so no later conversion can take it
        first); sends the review, follows it to its end, releases the slot."""
        gid, label, progress, info = job["gid"], job["label"], job["progress"], job["info"]
        rkey, outcome = f"review-{job['attempt']}", "sent"
        try:
            progress.step(rkey, state="running", status="Sending", startedAt=P.now(), mb=round(len(job["body"]) / MB, 2))
            t0 = clock()
            try:
                outcome, detail, status, ref = with_token(cfg, tok, ask_secret, lambda t: send_body(
                    cfg, job["body"], t, opener, cancellable_wait, job["url"]))
            except KeyRefused:
                log_send(out, gid, "", "401/403")
                progress.step(rkey, state="failed", status="Refused", endedAt=P.now(), note="the token was refused")
                raise
            job["body"] = None                              # sent: not kept in memory while it is reviewed
            log_send(out, gid, ref, status)
            if job["attempt"] == 1:                         # the bundle's lines in ONE write
                try:
                    with mine:
                        done.add_many([("system3", iid, outcome, e.get("client_account_number", ""),
                                        f"bundle {gid}: {detail}", out.name, e.get("sub_worktype", ""))
                                       for iid, e in job["rows"]])
                except OSError:
                    print(f"  WARNING: the already-done log could not be written for bundle {gid}")
            if outcome != "sent" or not ref:
                print(paint(f"{label}: {outcome} - {detail}", "fail"))
                progress.step(rkey, state="failed", status=outcome, endedAt=P.now(), note=str(detail)[:200])
                return outcome
            progress.step(rkey, status="Pending", runId=ref)
            print(f"  {label}: sent {job['route']} ({info['documents']} file(s), {info['requestMB']:.1f} MB request), "
                  f"run {ref} - waiting for it to finish (up to {RUN_WAIT // 60} min) ...")
            with LOCK:
                pending[gid] = ref
            run = finish(cfg, out, gid, ref, tok, ask_secret, opener, cancellable_wait, clock, pending, index, t0,
                         info, progress, rkey)
        finally:
            slots.release("review")
        if job["route"] == "inline" and backup and out_of_memory(run):
            progress.step(rkey, note="out of memory in Mission Control - sent once more by the backup route")
            print(paint(f"{label}: out of memory in Mission Control - sent once more by the backup route", "warn"))
            bundle = json.loads(job["path"].read_text("utf-8"))
            body, url = converted_body(bundle, progress, info, 2, label, len(B.body(bundle)))
            bundle = None
            info.update(route="pre-converted", requestMB=len(body) / MB)
            slots.acquire("review")
            return review({**job, "body": body, "url": url, "route": "pre-converted", "attempt": 2})
        return outcome

    def followed_review(job: dict) -> str:
        try:
            outcome = review(job)
        except BaseException:
            job["progress"].end("stopped")
            raise
        job["progress"].end("done")
        return outcome

    def earlier(gid: str, run_id: str) -> str:
        """Review thread: a run from an earlier menu 5, read back (its slot already held)."""
        iids = (index.get(gid) or {}).get("instructionIds") or []
        progress = Progress(out, gid, iids)
        followed.append(progress)
        progress.add("earlier", [{**review_step(1, "", iids), "state": "running", "status": "Pending",
                                  "runId": run_id, "startedAt": P.now(), "note": "sent earlier - read again"}])
        try:
            finish(cfg, out, gid, run_id, tok, ask_secret, opener, cancellable_wait, clock, pending, index, clock(),
                   None, progress, "review-1")
        except BaseException:
            progress.end("stopped")
            raise
        finally:
            slots.release("review")
        progress.end("done")
        return "read again"

    try:
        for gid, run_id in list(pending.items()):
            stop.check()
            problem()
            print(f"  {bundle_label(gid, index)}: run {run_id} from an earlier menu 5 - reading it first ...")
            slots.acquire("review")
            reviews.append(spawn(earlier, gid, run_id))
        for path in todo:
            stop.check()
            problem()
            job = prepared(path)
            if job is None:
                counts["not sent"] += 1
                continue
            problem()
            slots.acquire("review")                         # in the main thread: before the next bundle's files
            reviews.append(spawn(followed_review, job))
            job = None
        for r in reviews:                                   # every review followed to its end
            result_of_job(r, stop)
            problem()
        for r in reviews:
            if r.result() != "read again":
                counts[r.result()] += 1
    except KeyRefused:
        return "Mission Control refused the token and no fresh one was given"
    except S.Stopped as exc:
        return f"{exc} - a run already started goes on in Mission Control"
    except KeyboardInterrupt:
        return "stopped by you (Ctrl+C) - a run already started goes on in Mission Control"
    finally:
        if converter is not None:
            converter.close()
        for p in followed:                                  # a stop: what is not finished is no longer followed here
            if p.data.get("stage") not in ("done", "stopped"):
                p.end("stopped")
        if counts:
            print("\nSent: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))
    return ""


def text_review_url(cfg) -> str:
    """Where converted text is reviewed: the combined flow (3, default: the same agents as every other bundle) or the
    review-only flow (2), as chosen in setup."""
    return cfg.mission_control_review_url if str(cfg.mission_control_text_review) == "2" else cfg.mission_control_url


def sha(entry: dict) -> str:
    """A file's identity: the SHA-256 of its base64 text (the same base64 = the same bytes)."""
    return hashlib.sha256((entry.get("contentBase64") or "").encode("ascii")).hexdigest()


def raw_size(b64: str) -> int:
    """A file's size before base64."""
    return len(b64) * 3 // 4 - b64[-2:].count("=")


def out_of_memory(run) -> bool:
    return bool(run) and str(run.get("status", "")).lower() == "failed" and OOM in str(run.get("error"))


# Retrieve and record a bundle's result and decide whether another route is needed.
def finish(cfg, out: Path, gid: str, run_id: str, tok: dict, ask_secret, opener, sleep, clock, pending: dict,
           index: dict, t0: float, info: dict | None = None, progress: Progress | None = None,
           key: str = "") -> dict | None:
    """Waits for one review run (RUN_WAIT), saves its result - or 'not finished' when it is still going or could not
    be read - shows it and writes its run_log.csv line (`info`: route, counts and sizes from send_bundles; `progress`
    + `key`: the review step the UI shows).  -> the run (None = still going after RUN_WAIT).  Raises KeyRefused."""
    info = info or {}
    run = wait_run(cfg, run_id, tok, ask_secret, opener, sleep, clock, RUN_WAIT, gid, out,
                   progress.seen(key) if progress else None)
    if progress:
        st = str((run or {}).get("status") or "Not finished")
        progress.step(key, state="done" if st.lower() == "completed" else "failed", status=st, endedAt=P.now(),
                      note="" if run and st.lower() != "unknown" else (run or {}).get("error") or NOT_FINISHED)
    if run is None or str(run.get("status", "")).lower() == "unknown":
        result = {"outcome": "not finished", "runStatus": "", "fileWarning": "", "review": None,
                  "error": run["error"] if run else NOT_FINISHED}
    else:
        result = result_of(run)
    if info.get("conversionFailed"):                    # the flow never saw these files fail: the warning is added here
        result["fileWarning"] = FILE_WARNING
    save_result(out, gid, run_id, result, run or {})
    with LOCK:
        pending.pop(gid, None)
    text = final_text(run) if run else ""
    version = str((run or {}).get("workflowVersion") or (run or {}).get("version")
                  or ((run or {}).get("workflow") or {}).get("version") or "unknown")
    status = str((run or {}).get("status") or "not finished")
    failed = max(text.count("CONVERSION FAILED"), info.get("conversionFailed", 0))
    blank, seconds = len(BLANK_PAGE.findall(text)), clock() - t0
    warning = "yes" if result.get("fileWarning") not in ("", "none", None) else "no"
    mb = {k: f"{info[k]:.2f}" if k in info else "" for k in ("filesMB", "requestMB")}
    append_row(out / RUN_LOG, RUN_COLUMNS, [gid, run_id, info.get("route", ""), version, status, f"{seconds:.0f}",
                                            info.get("documents", ""), info.get("uniqueFiles", ""), mb["filesMB"],
                                            mb["requestMB"], failed, blank, warning, P.now()])
    print(paint(f"{bundle_label(gid, index)}: {verdict_line(result)}", verdict_kind(result))
          + f"\n    run {run_id}, version {version}, {status}, {seconds:.0f} s"
          + (f", {info['route']}, {info['documents']} file(s) ({info['uniqueFiles']} unique), {mb['filesMB']} MB of "
             f"files, {mb['requestMB']} MB request" if "route" in info else "")
          + f", {failed} CONVERSION FAILED, {blank} blank or unreadable page(s)"
          + (", file warning" if warning == "yes" else ""))
    return run


# ---------------------------------------------------------------------------------------------- backup route
# Converted text lives in memory, <run>\converted\ and the shared cache only, never in a log.

# Keep the number of active reviews within the allowed limit.
class Slots:
    """How many Mission Control runs this tool has going at once: RUNS_AT_ONCE = 2 (user, 2026-12-04), any mix of
    2 conversions / 1 review + 1 conversion / 2 reviews.  A review waiting for a slot goes before any conversion
    waiting: a bundle whose files are all converted is reviewed as soon as a slot is free."""

    def __init__(self, n: int = RUNS_AT_ONCE):
        self.free, self.reviews_waiting, self.cv = n, 0, threading.Condition()
        self.busy, self.most = collections.Counter(), 0  # kind -> runs going now; most at once (tests, console)

    def acquire(self, kind: str = "convert") -> None:
        stop = S.UiStop()
        with self.cv:
            if kind == "review":
                self.reviews_waiting += 1
            try:
                while self.free <= 0 or (kind != "review" and self.reviews_waiting):
                    stop.check()
                    self.cv.wait(0.25)                  # timed: Ctrl+C and the UI's stop still get through
            finally:
                if kind == "review":
                    self.reviews_waiting -= 1
            self.free -= 1
            self.busy[kind] += 1
            self.most = max(self.most, sum(self.busy.values()))

    def release(self, kind: str = "convert") -> None:
        with self.cv:
            self.free += 1
            self.busy[kind] -= 1
            self.cv.notify_all()

    @contextlib.contextmanager
    def take(self, kind: str = "convert"):
        self.acquire(kind)
        try:
            yield
        finally:
            self.release(kind)


# Manage the separate file conversion work used by the backup review route.
class Converter:
    """Files through the conversion flow, RUNS_AT_ONCE at a time (B), each run inside one of `slots`.  The same file
    (SHA-256 of its bytes) is converted ONCE, whichever bundle asks.  Priority 0 = the bundle being sent now, 1 = the
    next bundle, converted while this one is reviewed (C) or during menu 1 (A).  -> Futures of the converted text."""

    def __init__(self, cfg, out: Path, tok: dict, ask_secret, opener, sleep, clock, slots: Slots,
                 workers: int = RUNS_AT_ONCE):
        self.args = (cfg, out, tok, ask_secret, opener, sleep, clock)
        self.slots, self.jobs, self.lock = slots, {}, threading.Lock()
        self.q, self.order = queue.PriorityQueue(), itertools.count()
        self.workers = [threading.Thread(target=self._work, daemon=True) for _ in range(workers)]
        for t in self.workers:
            t.start()

    def submit(self, gid: str, entry: dict | None, progress=None, priority: int = 0, key: str = "",
               load=None) -> concurrent.futures.Future:
        """`load` (with `key`): the entry is read only when its turn comes - nothing big waits in memory (menu 1)."""
        key = key or sha(entry)
        with self.lock:
            job = self.jobs.get(key)
            if job is None:
                job = self.jobs[key] = concurrent.futures.Future()
                self.q.put((priority, next(self.order), key, gid, entry if load is None else load, progress, job))
            return job

    def _work(self):
        cfg, out, tok, ask_secret, opener, sleep, clock = self.args
        while True:
            _, _, key, gid, entry, progress, job = self.q.get()
            if job is None:                             # close()
                return
            if not job.set_running_or_notify_cancel():
                continue
            try:
                entry = entry() if callable(entry) else entry
                if sha(entry) != key:                   # the prepared file changed since it was queued: not converted
                    raise ValueError("the file changed after it was queued")
                job.set_result(convert_file(cfg, out, gid, entry, key, tok, ask_secret, opener, sleep, clock,
                                            progress, self.slots))
            except BaseException as exc:                # noqa: BLE001 - handed to whoever waits for this file
                job.set_exception(exc)

    def pending(self) -> int:
        with self.lock:
            return sum(1 for j in self.jobs.values() if not j.done())

    def wait_all(self, stop=None) -> None:
        while self.pending():
            if stop is not None:
                stop.check()
            time.sleep(0.25)

    def close(self) -> None:
        """Queued files are dropped (a run already accepted is followed to its end by its worker)."""
        with self.lock:
            for job in self.jobs.values():
                job.cancel()
        for _ in self.workers:
            self.q.put((float("inf"), next(self.order), None, None, None, None, None))


# Start useful conversion work before the bundle is ready to be reviewed.
class EarlyConversion:
    """A (user, 2026-12-04): during a menu 1 that also SENDS, the files of a bundle that is CERTAINLY over the inline
    limit are converted while Systems 1 + 2 still download (2 at a time: no review runs yet), so the send that follows
    finds them in the verified cache (E) at once.  Certain = the prepared files of its cases so far (each Document ID
    once, counted by their prepared size) are already over the limit: a bundle only grows, and its request carries at
    least those files.  Bundle key = Client Number + Sub Worktype, as bundles are made.  Needs the token FILE (a
    token renewed here is written back there for the send); a refused token ends the early conversions quietly - the
    send converts whatever is left.  Nothing big is kept in memory: each file is read when its turn comes."""

    OVERHEAD = 4096                                     # bytes of a prepared file that are not the file itself (at most)

    def __init__(self, cfg, out: Path, paths: P.Paths, converter: Converter, log=None):
        self.limit, self.out, self.paths, self.converter = float(cfg.mission_control_inline_mb) * MB, out, paths, converter
        self.size, self.dids, self.big, self.lock, self.log = collections.Counter(), {}, set(), threading.Lock(), log
        self.queued = 0

    def case_ready(self, iid: str, client: str, sub: str) -> None:
        """One case's files are prepared: count them for its bundle; convert them all once the bundle is certainly
        over the limit."""
        key = (str(client or "").strip(), P.norm_key(sub))
        m = P.read_json(self.paths.downloads / f"{iid}.json") or {}
        dids = [r.get("document_id") or f"NOID-{iid}-{n}" for n, r in enumerate(m.get("documents_table") or [], 1)
                if r.get("saved_file")]
        with self.lock:
            known = self.dids.setdefault(key, [])
            new = [d for d in dids if d not in known]
            known.extend(new)
            for d in new:
                self.size[key] += max(0, file_mb(self.out / PREPARED / B.prepared_name(d)) * MB - self.OVERHEAD)
            if key not in self.big and self.size[key] <= self.limit:
                return
            todo = known if key not in self.big else new
            if key not in self.big and self.log:
                self.log("mc-convert", note=f"a bundle is over {self.limit / MB:g} MB already - converting its "
                                             f"files now, while the downloads go on")
            self.big.add(key)
        for d in todo:
            self.queue(d)

    def queue(self, did: str) -> None:
        path = self.out / PREPARED / B.prepared_name(did)
        for n, e in enumerate(P.read_json(path) or []):
            if not (isinstance(e, dict) and e.get("contentBase64")):
                continue
            self.converter.submit("menu 1", None, None, 1, key=sha(e), load=lambda p=path, i=n: as_sent(
                (P.read_json(p) or [{}])[i]))
            self.queued += 1


def as_sent(e: dict) -> dict:
    """A prepared entry with exactly the 7 fields a bundle sends (bundles.run_documents)."""
    return {k: e.get(k) or ("" if k == "contentBase64" else "unknown") for k in B.DOCUMENT_FIELDS}


def result_of_job(job: concurrent.futures.Future, stop=None) -> str:
    """A Future's text, waited for in short steps so Ctrl+C and the UI's stop get through."""
    while True:
        try:
            return job.result(timeout=0.25)
        except concurrent.futures.TimeoutError:
            if stop is not None:
                stop.check()


# Use converted document text to prepare the backup review request.
def converted_bundle(cfg, out: Path, bundle: dict, tok: dict, ask_secret, opener, sleep, clock,
                     progress: Progress | None = None, converter: Converter | None = None) -> tuple:
    """The backup route's bundle -> (the bundle with documents [] and each instruction's documents[].markdown, how many
    CONVERSION FAILED blocks it has).  Each unique file (SHA-256 of its bytes) is converted ONCE - with `converter`
    two at a time, else one at a time; every instruction gets the block with its OWN header lines (the conversion: and
    CONTENT: lines are kept as they are).  A file without a line of its own in the instruction (e-mail attachment,
    unread Audit Trail) gets one."""
    gid, docs, texts, blocks = bundle.get("groupId", ""), bundle.get("documents") or [], {}, {}
    jobs, stop = {}, S.UiStop()
    for e in docs:                                      # every file asked for first: the workers start at once
        key = sha(e)
        if converter is not None and e.get("contentBase64") and key not in jobs:
            jobs[key] = converter.submit(gid, e, progress, 0)
    for e in docs:
        key = sha(e)
        if key not in texts:
            if not e.get("contentBase64"):
                texts[key] = ""
            elif key in jobs:
                texts[key] = result_of_job(jobs[key], stop)
                if progress and progress.find("convert-" + key).get("state") in ("waiting", "running"):
                    progress.step("convert-" + key, state="done" if texts[key] else "failed", endedAt=P.now(),
                                  note="converted for another bundle" if texts[key] else
                                  "could not be converted - the review is told so")
            else:
                texts[key] = convert_file(cfg, out, gid, e, key, tok, ask_secret, opener, sleep, clock, progress)
        blocks.setdefault((e.get("instructionId"), e.get("documentId")), []).append(
            for_entry(texts[key], e) if texts[key] else note(e, FAILED_TEXT))
    instructions = []
    for inst in bundle.get("instructions") or []:
        iid, meta = inst.get("instructionId", ""), list(inst.get("documents") or [])
        listed, extra = {d.get("documentId") for d in meta}, {}
        for e in docs:
            if e.get("instructionId") == iid and e.get("documentId") not in listed:
                extra.setdefault(e.get("documentId"), {k: e.get(k, "") for k in ("documentId", "fileName", "uploadedAt",
                                                                                 "mapOriginLabel")})
        # no block = an exact duplicate of another file of this instruction (dropped from documents[] when packed)
        instructions.append({**inst, "documents": [
            {**d, "markdown": "\n\n".join(blocks.get((iid, d.get("documentId")))
                                          or [note({**d, "instructionId": iid}, SAME_FILE_TEXT)])}
            for d in meta + list(extra.values())]})
    failed = sum(d["markdown"].count(FAILED_TEXT) for i in instructions for d in i["documents"])
    return {**bundle, "instructions": instructions, "documents": []}, failed


# ---------------------------------------------------------------------------------------------- the converted cache (E)
# A converted text is reused - in this run or any later one - ONLY when every check below passes; any doubt = the
# file is converted again (user, 2026-12-04: a wrong reuse would put the review at risk).  Each entry is two files:
#   <sha256>.md    the text exactly as the conversion flow returned it
#   <sha256>.json  what it was made from: SHA-256 of the base64, SHA-256 AND SHA-512 of the decoded bytes, their
#                  length, fileType, file extension, the conversion flow's address (fingerprint), the text's SHA-256
#                  and length, cache version; plus where it came from (run, Document ID, run ID, time).

def cache_dir(cfg) -> Path:
    return Path(cfg.runtime_root) / CACHE / CONVERTED


def flow_print(cfg) -> str:
    return hashlib.sha256(str(cfg.mission_control_convert_url or "").strip().encode("utf-8")).hexdigest()


def file_facts(entry: dict) -> dict | None:
    """The facts a cached text must match: None when the base64 cannot be decoded (never cached, never reused)."""
    b64 = entry.get("contentBase64") or ""
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw:
        return None
    return {"sha256": sha(entry), "rawSha256": hashlib.sha256(raw).hexdigest(),
            "rawSha512": hashlib.sha512(raw).hexdigest(), "bytes": len(raw),
            "fileType": str(entry.get("fileType") or "unknown"),
            "extension": Path(str(entry.get("fileName") or "")).suffix.lower()}


def text_problem(text: str) -> str:
    """Why a converted text is not a complete document block ('' = it is): the format of the 3 Dec live run."""
    lines = [l for l in (text or "").strip().split("\n")]
    if not text or not text.strip():
        return "empty"
    if "CONVERSION FAILED" in text:
        return "it says CONVERSION FAILED"
    if not lines[0].startswith("=== DOCUMENT "):
        return "no '=== DOCUMENT' first line"
    if not lines[-1].startswith("=== END DOCUMENT "):
        return "no '=== END DOCUMENT' last line (cut short?)"
    if not any(l.startswith("CONTENT:") for l in lines):
        return "no 'CONTENT:' line"
    return ""


# Keep a successful conversion so an unchanged file can be reused later.
def cache_save(cfg, out: Path, key: str, entry: dict, text: str, run_id: str, facts: dict | None) -> None:
    """Keeps a good conversion in the run's folder and the shared cache: the text first, its facts last (an entry
    without its facts file is never used, so a write cut short is harmless).  Never raises."""
    if facts is None or facts["sha256"] != key or text_problem(text):
        return
    meta = {"version": CACHE_VERSION, **facts, "flow": flow_print(cfg),
            "textSha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "textChars": len(text),
            "documentId": entry.get("documentId", ""), "run": out.name, "runId": run_id, "convertedAt": P.now()}
    for folder in (out / CONVERTED, cache_dir(cfg)):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{key}.json").unlink(missing_ok=True)
            tmp = folder / f".{key}.md.tmp-{os.getpid()}-{threading.get_ident()}"
            tmp.write_text(text, "utf-8")
            os.replace(tmp, folder / f"{key}.md")
            P.write_json(folder / f"{key}.json", meta)
        except OSError:
            pass


def cache_check(cfg, folder: Path, key: str, facts: dict) -> tuple:
    """-> (text, '') when the entry in `folder` is EXACTLY this file converted by this flow; ('', why) when it is
    there but any check fails; ('', '') when there is none."""
    meta = P.read_json(folder / f"{key}.json")
    if not isinstance(meta, dict):
        return "", ""
    expected = {"version": CACHE_VERSION, **facts, "flow": flow_print(cfg)}
    for k, v in expected.items():
        if meta.get(k) != v:
            return "", f"{k} differs"
    try:
        text = (folder / f"{key}.md").read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return "", "its text cannot be read"
    if len(text) != meta.get("textChars") or hashlib.sha256(text.encode("utf-8")).hexdigest() != meta.get("textSha256"):
        return "", "its text changed after it was saved"
    why = text_problem(text)
    return (text, "") if not why else ("", "its text is " + why)


# Check whether a saved conversion still fits this file and review route.
def cache_lookup(cfg, out: Path, key: str, entry: dict) -> tuple:
    """A verified earlier conversion of this exact file -> (text, where: 'this run' / 'run <name>'); else ('', '').
    Every refused entry is written to conversion_log.csv with its reason."""
    facts = file_facts(entry)
    if facts is None or facts["sha256"] != key:
        return "", ""
    for folder in (out / CONVERTED, cache_dir(cfg)):
        text, why = cache_check(cfg, folder, key, facts)
        if text:
            meta = P.read_json(folder / f"{key}.json") or {}
            return text, ("this run" if meta.get("run") == out.name else f"run {meta.get('run', '?')}")
        if why:
            append_row(out / CONVERSION_LOG, CONVERSION_COLUMNS,
                       [entry.get("_gid", ""), entry.get("documentId", ""), key, "", f"cache refused: {why}", "0",
                        P.now()])
    return "", ""


def pace_of(entry: dict) -> tuple:
    """F (2026-12-04 VDI logs: each look at a converting 10 MB file downloaded the whole run, 4-24 MB, 5 looks = 87 MB):
    a file of BIG_FILE_MB or more is first looked at after 2 s per MB (max 20 s), then every POLL s.
    -> (first wait, every); (0, None) = the usual 1, 2, 3, then every POLL s."""
    mb = raw_size(entry.get("contentBase64") or "") / MB
    return (min(FIRST_LOOK_MAX, FIRST_LOOK_PER_MB * mb), POLL) if mb >= BIG_FILE_MB else (0, None)


# Convert one file and record the outcome so the bundle can move forward.
def convert_file(cfg, out: Path, gid: str, entry: dict, key: str, tok: dict, ask_secret, opener, sleep, clock,
                 progress: Progress | None = None, slots: Slots | None = None) -> str:
    """One file through the conversion flow (its 7 fields) -> its converted block ('' = it could not be converted).
    A verified earlier conversion of the very same file is reused (cache_lookup).  Out of memory -> once more after
    OOM_WAIT s.  A good text is kept (cache_save), so it is never converted twice.  `progress`: the file's step for
    the UI; `slots`: the run limit shared with the review (each attempt takes one slot while Mission Control works)."""
    step = (lambda **f: progress.step("convert-" + key, **f)) if progress else (lambda **f: None)
    did = entry.get("documentId", "")
    text, where = cache_lookup(cfg, out, key, {**entry, "_gid": gid})
    if text:
        append_row(out / CONVERSION_LOG, CONVERSION_COLUMNS,
                   [gid, did, key, "", f"reused from {where} - verified identical", "0", P.now()])
        step(state="done", status="Reused", endedAt=P.now(), note=f"converted before ({where}) - checked identical")
        return text
    marker = out / CONVERTED / f"{key}.pending.json"
    previous = P.read_json(marker) or {}
    stop = S.UiStop()
    first, every = pace_of(entry)
    body = json.dumps({"triggerInput": json.dumps({k: entry.get(k, "") for k in B.DOCUMENT_FIELDS},
                                                  ensure_ascii=False)}, ensure_ascii=False).encode("utf-8")
    for attempt in (1, 2):
        with (slots.take("convert") if slots is not None else contextlib.nullcontext()):
            t0 = clock()
            run_id = previous.pop("runId", "")
            step(state="running", status="Sending" if not run_id else "Pending", runId=run_id, startedAt=P.now(),
                 attempt=attempt)
            if not run_id:
                outcome, _, status, run_id = with_token(cfg, tok, ask_secret, lambda t: send_body(
                    cfg, body, t, opener, sleep, cfg.mission_control_convert_url))
                if outcome != "sent" or not run_id:
                    append_row(out / CONVERSION_LOG, CONVERSION_COLUMNS, [gid, did, key, run_id, f"not started "
                                                                          f"({outcome} {status})", f"{clock() - t0:.0f}",
                                                                          P.now()])
                    print(paint(f"    {did}: could not be sent for conversion ({outcome})", "warn"))
                    step(state="failed", status=outcome, endedAt=P.now(), note="could not be sent for conversion")
                    return ""
                if stop.path:                      # keep the accepted conversion if this UI job stops waiting
                    P.write_json(marker, {"runId": run_id})
                step(status="Pending", runId=run_id)
            run = wait_run(cfg, run_id, tok, ask_secret, opener, sleep, clock, CONVERT_WAIT, did, out,
                           progress.seen("convert-" + key) if progress else None, first, every)
        state = str((run or {}).get("status") or "not finished in time")
        text = str(variable(run, "convertedDocument") or "") if state.lower() == "completed" else ""
        good = bool(text.strip()) and "CONVERSION FAILED" not in text
        append_row(out / CONVERSION_LOG, CONVERSION_COLUMNS,
                   [gid, did, key, run_id, state if good or not text else state + " - CONVERSION FAILED in the text",
                    f"{clock() - t0:.0f}", P.now()])
        marker.unlink(missing_ok=True)
        if good:
            cache_save(cfg, out, key, entry, text, run_id, file_facts(entry))
            print(f"    {did}: converted ({clock() - t0:.0f} s)")
            step(state="done", status=state, endedAt=P.now(), note="")
            return text
        if attempt == 1 and out_of_memory(run):
            print(paint(f"    {did}: out of memory while converting - tried once more in {OOM_WAIT} s", "warn"))
            step(status="Out of memory", note=f"out of memory - trying once more in {OOM_WAIT} s")
            sleep(OOM_WAIT)
            continue
        print(paint(f"    {did}: could not be converted ({state}) - the review is told so", "warn"))
        step(state="failed", status=state, endedAt=P.now(), note="could not be converted - the review is told so")
        return ""
    return ""


def note(entry: dict, text: str) -> str:
    """A block with the file's header lines and `text` as its conversion line (no CONTENT)."""
    did = entry.get("documentId", "")
    return "\n".join([f"=== DOCUMENT {did} ===", *(f"{k}: {entry.get(k) or 'unknown'}" for k in HEADER_KEYS),
                      f"conversion: {text}", f"=== END DOCUMENT {did} ==="])


def for_entry(text: str, entry: dict) -> str:
    """A converted block with ITS header lines (=== DOCUMENT, instructionId, fileName, ..., === END DOCUMENT) set to
    `entry`'s own metadata: the same file can belong to several instructions under other names."""
    did, lines = entry.get("documentId", ""), text.rstrip("\n").split("\n")
    for n, line in enumerate(lines):
        if line.startswith("CONTENT:"):                 # the file's own text below: never touched
            break
        if line.startswith("=== DOCUMENT "):
            lines[n] = f"=== DOCUMENT {did} ==="
        key = line.split(":", 1)[0]
        if key in HEADER_KEYS:
            lines[n] = f"{key}: {entry.get(key) or 'unknown'}"
    if lines[-1].startswith("=== END DOCUMENT "):
        lines[-1] = f"=== END DOCUMENT {did} ==="
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------- token + run reading

def with_token(cfg, tok: dict, ask_secret, call):
    """call(token) -> its answer.  On 401/403 a fresh token is asked ONCE and the call is made again (a refused call
    started nothing).  No fresh token -> KeyRefused, and the sending stops."""
    while True:
        used = tok["v"]
        try:
            return call(used)
        except KeyRefused:
            with LOCK:
                if tok.get("stop"):
                    raise
                if tok["v"] == used:
                    fresh = renew(cfg, tok, used, ask_secret) if cfg.mission_control_auth == "token" else ""
                    if not fresh:
                        tok["stop"] = True
                        raise
                    tok["v"] = fresh


def unwrap(answer):
    """The run object (the GET answer, or the trace file's {"run": ...} form)."""
    return answer.get("run") if isinstance(answer, dict) and isinstance(answer.get("run"), dict) else answer


def variable(run, key: str):
    return {v.get("key"): v.get("value") for v in (run or {}).get("variables") or [] if isinstance(v, dict)}.get(key)


# Wait for Mission Control to finish and keep the run status available while waiting.
def wait_run(cfg, run_id: str, tok: dict, ask_secret, opener, sleep, clock, limit: float, label: str,
             out: Path | None = None, on_look=None, first: float = 0, every: float | None = None):
    """Reads one run every POLL s until it is Completed / Failed / Cancelled -> the run; None after `limit` s.  A look
    that times out or gets an error is UNKNOWN (never 'Running'): shown with its HTTP code or error each time, and
    after UNKNOWN_POLLS in a row -> an 'Unknown' run saying "check Mission Control by hand".  Every look -> out's
    poll_log.csv (what came back, its size, how long it took) and on_look(status) ('' = unknown; Progress.seen).
    `first` / `every` (F, pace_of): the first look only after `first` s, then one every `every` s.
    Raises KeyRefused when the token is refused and no fresh one given."""
    start, unknown, odd, looks = clock(), 0, set(), 0
    stop = S.UiStop()
    if first:
        sleep(first)
    while True:
        stop.check()
        looks, t0 = looks + 1, clock()
        try:
            code, answer, size = with_token(cfg, tok, ask_secret, lambda t: get_run(cfg, run_id, t, opener))
            seen = f"HTTP {code}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            code, answer, size = 0, None, 0
            seen = f"{type(exc).__name__}: {getattr(exc, 'reason', exc)}"[:120]
        run = unwrap(answer)
        status = str(run.get("status") or "") if code == 200 and isinstance(run, dict) else ""
        if out is not None:
            append_row(out / POLL_LOG, POLL_COLUMNS, [run_id, looks, status or seen, size, f"{clock() - t0:.1f}",
                                                      P.now()])
        if on_look is not None:
            on_look(status)
        if not status:
            unknown += 1
            print(f"  {label}: look {looks} at run {run_id} - no status ({seen}), {unknown} of {UNKNOWN_POLLS}")
            if unknown >= UNKNOWN_POLLS:
                return {"id": run_id, "status": "Unknown", "error": f"check Mission Control by hand: {run_id}"}
        else:
            unknown = 0
            if status.lower() in FINAL:
                return run
            if status.lower() not in KNOWN and status not in odd:
                odd.add(status)
                print(f"  {label}: run {run_id} is '{status[:40]}' - still waiting")
        if clock() - start > limit:
            return None
        sleep(every or min(POLL, looks))                # 1, 2, 3, then every POLL s: a quick run is seen quickly


# Send one prepared bundle and save its test result separately from the daily run records.
def test_bundle(cfg, path: Path, opener, sleep, ask_secret, clock) -> int:
    """send --bundle <file>: send -> read on ONE ready bundle file, for testing.  No run record is written (sent_log,
    run_log, already-done log, results, workbook); the answer -> <run>\\<groupId>.test-result.json."""
    bundle = json.loads(path.read_text("utf-8"))
    out = path.parent.parent if path.parent.name == BUNDLES else path.parent
    gid = bundle.get("groupId") or path.stem
    tok, t0 = sign_in(cfg, ask_secret), clock()
    if tok is None:
        print("No token - nothing was sent. Set MC_TOKEN or paste the token when asked.")
        return 2
    try:
        print(f"  {gid}: {len(bundle.get('documents') or [])} file(s) - sending ...")
        body, bundle = B.body(bundle), None
        outcome, detail, _, ref = with_token(cfg, tok, ask_secret, lambda t: send_body(cfg, body, t, opener, sleep))
        print(f"  {gid}: review {outcome} - {detail}")
        if outcome != "sent" or not ref:
            return 3
        run = wait_run(cfg, ref, tok, ask_secret, opener, sleep, clock, RUN_WAIT, gid)
    except KeyRefused as exc:
        print(f"STOPPED: {exc}")
        return 3
    if run is None:
        print(f"  {gid}: run {ref} - {NOT_FINISHED} (nothing saved)")
        return 3
    result = result_of(run)
    saved = out / f"{gid}.test-result.json"
    P.write_json(saved, {"groupId": gid, "runId": ref, "testedAt": P.now(), **result, "run": run})
    print(paint(f"{gid}: {verdict_line(result)} ({clock() - t0:.0f} s in all)", verdict_kind(result)) + f"\n  saved: {saved}")
    return 0


# ---------------------------------------------------------------------------------------------- results (menu 5)
# GET <server>/api/mission-control/teams/<team>/workflow-runs/<runId>: the team from the trigger address, same token.
# Read-only, for the review runs (the flows are approved; user 2026-12-01).  The answer holds customer data:
# kept only in RUNTIME_ROOT\mission-control\<run>\results\<groupId>.json and the results workbook in CASES_ROOT.

def run_url(cfg, run_id: str) -> str:
    u = urllib.parse.urlsplit(cfg.mission_control_url)
    m = S.RUNS_PATH.search(u.path)
    if not m or not SAFE_ID.fullmatch(str(run_id)):     # the runId comes from the server: never trusted in a URL
        return ""
    return urllib.parse.urlunsplit((u.scheme, u.netloc,
                                    f"{u.path[:m.start()]}/teams/{m.group(1)}/workflow-runs/{run_id}", "", ""))


def get_run(cfg, run_id: str, token: str, opener=urllib.request.urlopen) -> tuple:
    """-> (http status, parsed answer or None, bytes read).  Raises KeyRefused on 401/403, urllib/OS errors (a
    timeout too) and ValueError (not JSON) as they come."""
    url = run_url(cfg, run_id)
    if not url:
        return 404, None, 0
    req = urllib.request.Request(url, headers=headers_of(cfg, token), method="GET")
    try:
        with opener(req, timeout=READ_TIMEOUT) as resp:
            raw = resp.read(READ_LIMIT)
            return resp.status, json.loads(raw.decode("utf-8", "replace")), len(raw)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise KeyRefused(f"Mission Control refused the sign-in (HTTP {exc.code})")
        return exc.code, None, 0


def parsed(value, times: int = 2):
    """JSON kept as text (once or twice) -> the object; anything else as it is."""
    for _ in range(times):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except ValueError:
            break
    return value


def final_text(run: dict) -> str:
    """The run's final output as text: the finalOutput variable, else the 'Return final file' End node's text."""
    final = {v.get("key"): v.get("value") for v in run.get("variables") or [] if isinstance(v, dict)}.get("finalOutput")
    if not final:
        for node in run.get("nodeExecutions") or []:
            if (isinstance(node, dict) and node.get("nodeType") == "End" and str(node.get("status")).lower() ==
                    "completed" and "return final file" in str(node.get("nodeLabel", "")).lower()):
                final = str(node.get("output") or "").split("Output:", 1)[-1].strip()
    return final if isinstance(final, str) else json.dumps(final, ensure_ascii=False) if final else ""


# Extract the review decision and details from the returned result.
def result_of(run: dict) -> dict:
    """A finished run -> {outcome reviewed / failed, runStatus, fileWarning, review, error}."""
    status = str(run.get("status") or "")
    variables = {v.get("key"): v.get("value") for v in run.get("variables") or [] if isinstance(v, dict)}
    failed = {"outcome": "failed", "runStatus": status, "fileWarning": "", "review": None}
    if status.lower() != "completed":
        return {**failed, "error": str(run.get("error") or f"run {status}")[:2000]}
    final = parsed(final_text(run))
    review = parsed(final.get("review")) if isinstance(final, dict) else None
    if isinstance(review, dict):
        return {"outcome": "reviewed", "runStatus": status, "fileWarning": str(final.get("fileWarning") or "none"),
                "review": review, "error": ""}
    tech = variables.get("technicalFailureOutput")
    return {**failed, "error": ("technical failure: " + str(tech)[:2000]) if tech else "finished without a result"}


def load_results(out: Path) -> dict:
    """groupId -> its saved result, the files read side by side (READ_WORKERS)."""
    def read(f):
        try:
            return f.stem, json.loads(f.read_text("utf-8"))
        except (OSError, ValueError):
            return f.stem, None
    files = list((out / RESULTS).glob("*.json"))
    if not files:
        return {}
    with concurrent.futures.ThreadPoolExecutor(min(READ_WORKERS, len(files))) as pool:
        return {g: r for g, r in pool.map(read, files) if r is not None}


# Save the returned outcome so the app and workbook can show it.
def save_result(out: Path, gid: str, run_id: str, result: dict, run: dict) -> None:
    (out / RESULTS).mkdir(exist_ok=True)
    tmp = out / RESULTS / f".{gid}.tmp"
    tmp.write_text(json.dumps({"groupId": gid, "runId": run_id, "collectedAt": P.now(), **result, "run": run},
                              ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, out / RESULTS / f"{gid}.json")


def verdict_line(result: dict) -> str:
    if result["outcome"] == "not finished":
        return result.get("error") or NOT_FINISHED
    if result["outcome"] != "reviewed":
        return f"FAILED in Mission Control - {result['error'][:200]} (menu 5 lists it again)"
    n = collections.Counter(str(i.get("status", "?")) for i in result["review"].get("instructions") or []
                            if isinstance(i, dict))
    return "reviewed: " + (", ".join(f"{k} {v}" for k, v in sorted(n.items())) or "no instruction listed")


def result_entries(out: Path, pending: dict) -> list:
    """The results workbook's rows: each bundle with a result of its latest send, or still running."""
    logged, results, entries = sent_log(out), load_results(out), []
    files = sorted(bundle_files(out))
    index = bundle_index(out, files)                    # the summaries: no bundle file opened again
    plan = P.read_json(out.parent.parent / "pipeline" / "runs" / out.name / "plan.json") or {}
    accounts = {c.get("iid"): c.get("account", "") for c in plan.get("cases") or [] if isinstance(c, dict)}
    for f in files:
        gid, run_id = f.stem, (logged.get(f.stem) or {}).get("runId")
        r = results.get(gid) if (results.get(gid) or {}).get("runId") == run_id else None
        if not r and gid not in pending:
            continue
        b = index.get(gid) or {}
        entries.append({"groupId": gid, "clientId": b.get("clientId", ""), "subWorktype": b.get("subWorktype", ""),
                        "instructionIds": list(b.get("instructionIds") or []),
                        "accounts": {i: accounts.get(i, "") for i in b.get("instructionIds") or []},
                        **(r or {"outcome": "running", "error": "still running in Mission Control"})})
    return entries


# ---------------------------------------------------------------------------------------------- check / main

# Check the review settings and whether Mission Control answers without sending a bundle.
def check_command(args, opener=urllib.request.urlopen) -> int:
    """The settings, and (when connected) whether the endpoint answers at all - nothing is sent."""
    cfg = S.load_config()
    problems = S.mission_control_problems(cfg)
    if problems:
        print("Mission Control settings - fix in 'Run.cmd setup':\n  - " + "\n  - ".join(problems))
        return 2
    try:
        import pypdf  # noqa: F401
        print("Mission Control: Audit Trail text reading available (pypdf).")
    except ImportError:
        print("Mission Control: pypdf is not installed - each Audit Trail will be sent as a document instead of text.")
    print(f"Mission Control: menu 5 sends each bundle with its files to the combined flow, 2 runs at most at once, "
          f"and reads every result back. Bundles over {cfg.mission_control_inline_mb:g} MB "
          + ("go by the backup route (the conversion flow first)." if cfg.mission_control_convert_url else
             "are sent the same way: no conversion flow is set up for the backup route."))
    if not cfg.mission_control_url:
        print("Mission Control: not connected yet (no endpoint address) - bundles are prepared and saved, not sent.")
        return 0
    try:
        with opener(urllib.request.Request(cfg.mission_control_url, method="HEAD"), timeout=15) as resp:
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code                                   # any HTTP answer means the address is reachable
    except (urllib.error.URLError, OSError):
        print("Mission Control: the endpoint could not be reached from this computer.")
        return 3
    print(f"Mission Control: the endpoint answers (HTTP {status}). Nothing was sent.")
    return 0


# Choose between preparing, sending, testing and checking Mission Control.
def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:                                            # the UI (ui/server.py) reads each line the moment it is printed
            stream.reconfigure(errors="replace", **({"encoding": "utf-8", "line_buffering": True} if os.environ.get(UI_ENV) else {}))
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Mission Control - System 3 of the daily review.")
    sub = ap.add_subparsers(dest="command")
    r = sub.add_parser("run", help="the daily pipeline's System 3: prepare the bundles (started by the coordinator)")
    r.add_argument("--pipeline", metavar="RUN_DIR", required=True)
    r.add_argument("--detail", choices=("minimal", "full"))
    s = sub.add_parser("send", help="send the bundles of a prepared run, 2 runs at most at once, and read the results (menu 5)")
    s.add_argument("--bundle", metavar="FILE", help="test: send and read ONE ready bundle file (no run records)")
    s.add_argument("--run", metavar="NAME", help="this prepared run (no run question)")
    s.add_argument("--all", action="store_true", help="every unsent bundle, no questions (menu 1 'send too'; tokens "
                   "from MC_TOKEN / MC_REFRESH_TOKEN)")
    s.add_argument("--groups", metavar="ID,ID", help="only these bundles (groupIds), no list question (the UI's pick)")
    t = sub.add_parser("test-bundle", help="the same as send --bundle FILE (Run.cmd test-bundle \"<file>\")")
    t.add_argument("bundle", metavar="FILE")
    sub.add_parser("check", help="settings + whether the endpoint answers (nothing is sent)")
    args = ap.parse_args(argv)
    try:
        if args.command == "run":
            return run_command(args)
        if args.command in ("send", "test-bundle"):
            if getattr(args, "all", False) and os.environ.get("DAILY_REVIEW_COORDINATOR_SEND") == "1":
                return send_command(args)
            with S.storage_job(S.load_config()):
                return send_command(args)
        if args.command == "check":
            return check_command(args)
        ap.print_help()
        return 2
    except S.StorageError as exc:
        print(f"STORAGE PROBLEM: {exc}. Nothing was written elsewhere.")
        return 3
    except S.Stopped as exc:
        print(f"Stopped: {exc}. A run already accepted keeps running in Mission Control.")
        return 3
    except S.SenderError as exc:
        print(f"ERROR: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
