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
                             first, you choose which (`pick`), they go smallest first, `mission_control_parallel` at a
                             time with a short pause.  Bundles already sent (or with an uncertain send) in that run's
                             sent_log.csv are skipped, so a stopped run resumes where it stopped.
                             With mission_control_read_results (off until approved) it then waits for each review's
                             final answer (GET .../teams/<team>/workflow-runs/<runId>; results/<groupId>.json + the
                             CASES_ROOT workbook 'Mission Control results <run>.xlsx'); a bundle that FAILED in Mission
                             Control is offered again.
  check                      the settings, and whether the endpoint answers at all (nothing is sent)

The send:  POST <mission_control_url>   Content-Type: application/json
           Authorization: Bearer <token>   (mission_control_auth = token: MC_TOKEN, else asked hidden; never saved)
           body {"triggerInput": "<the bundle as ONE JSON string>"}  ->  202 {"runId": ...} (the review is asynchronous)
  401/403 = a fresh token is asked (hidden) and the sending goes on; Enter = stop; timeout = uncertain (never re-sent by itself); 5xx/429 retried 3x;
  other 4xx = failed, the next bundle goes.  sent_log.csv keeps groupId, runId, httpStatus, sentAt (IDs only).
Nothing here reads the Sub Worktype instructions files: Mission Control's agents already have them.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import concurrent.futures
import csv
import getpass
import json
import os
import re
import socket
import sys
import time
import types
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
PROJECT = HERE.parent
for p in (str(PROJECT / "3_copilot_sender"), str(PROJECT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import copilot_case_sender as S                     # noqa: E402  settings, storage rules, hand-over feed, log
from shared import pipeline as P                    # noqa: E402
from shared import done_log as DL                   # noqa: E402
from shared import document_map as DM               # noqa: E402
from shared import relationship_map as RM           # noqa: E402
import bundles as B                                 # noqa: E402
import ccla_prepare_documents as CP                 # noqa: E402
import results_workbook as RW                       # noqa: E402

OUTBOX = "mission-control"                          # RUNTIME_ROOT\mission-control\<run>\...
PREPARED, BUNDLES, HELD, SENT_LOG = "prepared", "bundles", "held", "sent_log.csv"
SENT_COLUMNS = ["groupId", "runId", "httpStatus", "sentAt"]
NO_ANSWER = "no answer"                             # httpStatus of an uncertain send (never re-sent by itself)
TRIES = 3
BACKOFF = (5, 15)
PAUSE = 3                                           # seconds between two waves of bundles
PREPARE_CASES = 2                                   # cases prepared at the same time (each with CP.WORKERS files)
EXTRA_PHASES = {"mission-control", "mc-prepared", "mc-held", "mc-failed", "mc-out_of_scope", "mc-bundle", "safe-stop",
                "mc-waiting"}
RESULTS = "results"                                 # RUNTIME_ROOT\mission-control\<run>\results\<groupId>.json
POLL = 15                                           # seconds between two looks at the running reviews
MAX_WAIT = 15 * 60                                  # a run still not finished after this is left for a later menu 5
FINAL = ("completed", "failed", "cancelled", "canceled")
SAFE_ID = re.compile(r"[A-Za-z0-9-]{1,80}")
READ_LIMIT = 64 * 1024 * 1024
STATES = {"prepared": "mc_prepared", "held": "mc_held", "failed": "mc_failed", "out_of_scope": "mc_out_of_scope"}


class KeyRefused(Exception):
    """Mission Control refused the sign-in (401/403): no further bundle can be sent now."""


def names_of(cfg) -> dict:
    return DL.default_names(cfg)


def outbox(cfg, run_name: str) -> Path:
    return Path(cfg.runtime_root) / OUTBOX / run_name


def in_scope(cfg) -> list:
    return list(getattr(cfg, "mission_control_in_scope", None) or B.IN_SCOPE)


# ---------------------------------------------------------------------------------------------- preparing (menu 1)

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
    for key, iids in groups.items():
        gid = B.group_id(paths.run.name, *key)
        why = B.hold_reason(doc_map, iids)
        if why:
            for iid in iids:
                results[iid] = ("held", f"bundle {gid} held (not sent): {why}")
            continue
        try:
            bundle, notes = B.build(paths.run.name, key, iids, doc_map, rel_map, paths.cases_root, out / PREPARED)
        except Exception as exc:                            # noqa: BLE001 - one bundle never stops the others
            for iid in iids:
                results[iid] = ("failed", f"bundle {gid} could not be built ({type(exc).__name__})")
            continue
        bad = B.problems(bundle)
        P.write_json(out / (HELD if bad else BUNDLES) / f"{gid}.json", bundle)
        size = len(B.body(bundle)) / (1024 * 1024)
        issues = len(bundle["documentMap"]["fileIssues"])
        line = (f"bundle {gid}: {len(iids)} instruction(s), {len(bundle['documents'])} document(s), {size:.1f} MB"
                + (f", {issues} file issue(s) noted for the agents" if issues else "")
                + (f" - {len(notes)} note(s): " + "; ".join(notes) if notes else ""))
        for iid in iids:
            results[iid] = (("failed", f"bundle {gid} failed its checks (saved in 'held', not sent): "
                             + "; ".join(bad[:5])) if bad else ("prepared", line + " - send it with menu 5"))
    return results


# ---------------------------------------------------------------------------------------------- run --pipeline

class MissionFeed(S.PipelineFeed):
    """The sender's hand-over feed; only the sign-in banner differs (no Copilot window, your system names)."""

    names = {"part1": "System 1", "part2": "System 2"}
    third = "  - Mission Control: no sign-in needed here\n"
    no_terminal_wait = float(os.environ.get("DAILY_REVIEW_NO_TERMINAL_WAIT") or 10)   # no console: check every 10 s

    async def confirm_ready(self, stdin, log, stop) -> None:
        if not self.parts:
            self.control.go()
            return
        names = self.names
        S.say("\n" + "=" * 96 + "\nSIGN IN, THEN PRESS ENTER HERE\n"
              "  - Systems Edge window: " + " and ".join(names[p] for p in self.parts)
              + (f" (keep exactly ONE {names['part1']} tab, showing My Inbox)" if "part1" in self.parts else "") + "\n"
              + self.third + "=" * 96)
        while True:
            line = await stdin.line()
            if line is None:
                await stop.sleep(self.no_terminal_wait)
            stop.check()
            seq = await asyncio.to_thread(self.control.request_check)
            S.say("Checking " + " and ".join(names[p] for p in self.parts) + " ...")
            answers, t0 = {}, time.monotonic()
            while len(answers) < len(self.parts) and time.monotonic() - t0 < S.CHECK_SECONDS:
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
                await asyncio.to_thread(self.control.go)
                log("pipeline", note="everything is signed in - the run starts now")
                return
            S.say("Not ready yet:\n  - " + "\n  - ".join(problems) + "\nFix this in Edge, then press Enter again.")


async def pipeline_async(ctx, run_dir: Path) -> int:
    cfg, log = ctx.cfg, ctx.log
    stop = S.Stopper()
    feed = MissionFeed(run_dir, ctx, S.local_salt(ctx.rt))
    names = names_of(cfg)
    feed.names = {"part1": names["system1"], "part2": names["system2"]}
    preparing = bool(feed.plan.get("send", True))
    feed.third = ("  - Mission Control: each case is prepared, then packed into bundles - nothing is sent now "
                  "(send them with menu 5)\n" if preparing else "  - Mission Control: not part of this run\n")
    out = outbox(cfg, feed.paths.run.name)
    CP.TEMP_DIR = str(Path(cfg.runtime_root) / "tmp")
    done = DL.DoneLog(cfg.runtime_root, "mission-control")
    results, counts, polled = {}, collections.Counter(), {}
    terminal = S.StdinLines()
    relay = asyncio.ensure_future(feed.relay(log, terminal))
    pool = concurrent.futures.ThreadPoolExecutor(PREPARE_CASES)
    loop = asyncio.get_running_loop()
    running = set()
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
                running.add(loop.run_in_executor(pool, prepare_case, feed.paths, case.id, case.path, out / PREPARED,
                                                 in_scope(cfg)))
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
    except S.Stopped:
        log("stopped", note="stopped by you: no bundle was built")
    finally:
        relay.cancel()
        pool.shutdown(wait=True)
        try:
            feed.write_results(results, types.SimpleNamespace(cases={}))
        except Exception as exc:                            # noqa: BLE001 - the daily report still lists every row
            log("WARNING", note=f"part3-results could not be written: {S.safe_exc(ctx.red, exc)}")
        if preparing:
            made = len(list((out / BUNDLES).glob("*.json"))) if (out / BUNDLES).is_dir() else 0
            S.say(f"\nMISSION CONTROL  {made} bundle(s) ready to send (menu 5)  |  "
                  + (", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "no case prepared"))
    return 0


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


def post(cfg, body: bytes, token: str = "", opener=urllib.request.urlopen) -> tuple:
    """One POST -> (http status, answer body).  Raises urllib errors / timeouts as they come."""
    headers = {**headers_of(cfg, token), "Content-Type": "application/json"}
    req = urllib.request.Request(cfg.mission_control_url, data=body, headers=headers, method="POST")
    with opener(req, timeout=int(cfg.mission_control_timeout)) as resp:
        return resp.status, resp.read(65536)


def send_body(cfg, body: bytes, token: str = "", opener=urllib.request.urlopen, sleep=time.sleep) -> tuple:
    """One bundle, up to TRIES times -> (outcome sent / failed / uncertain, plain detail, http status, run ID).
    Raises KeyRefused on 401/403."""
    last, code = "", ""
    for n in range(1, TRIES + 1):
        try:
            status, answer = post(cfg, body, token, opener)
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


def sent_log(out: Path) -> dict:
    """groupId -> its last sent_log.csv row."""
    try:
        with open(out / SENT_LOG, encoding="utf-8", newline="") as fh:
            return {r["groupId"]: r for r in csv.DictReader(fh)}
    except FileNotFoundError:
        return {}


def log_send(out: Path, gid: str, run_id: str, status: str) -> None:
    new = not (out / SENT_LOG).exists()
    with open(out / SENT_LOG, "a", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(SENT_COLUMNS)
        w.writerow([gid, run_id, status, P.now()])


def already_sent(row: dict) -> bool:
    s = str((row or {}).get("httpStatus", ""))
    return s == NO_ANSWER or (s.isdigit() and 200 <= int(s) < 300)


def token_of(cfg, ask=getpass.getpass) -> str:
    """mission_control_auth = token: MC_TOKEN, else asked without echo.  Never saved, printed or logged."""
    if cfg.mission_control_auth != "token":
        return ""
    token = os.environ.get("MC_TOKEN", "").strip()
    if token:
        print("Mission Control token: taken from MC_TOKEN.")
        return bare(token)
    return secret(ask, "Paste the Mission Control token (hidden, never saved), then Enter: ")


def fresh_token(cfg, ask=getpass.getpass) -> str:
    """After a 401/403 (the token lasts about 5 minutes): a new one, asked without echo; "" = stop."""
    if cfg.mission_control_auth != "token":
        return ""
    return secret(ask, "Mission Control refused the token (expired?). Paste a fresh one (hidden), or Enter to stop: ")


def secret(ask, prompt: str) -> str:
    if ask is getpass.getpass and not keyboard():           # no keyboard: getpass would wait on the console
        return ""
    try:
        return bare(ask(prompt))
    except (EOFError, KeyboardInterrupt):
        return ""


def keyboard() -> bool:
    """True when stdin is a real console (on Windows the NUL device also claims to be a terminal)."""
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


def ask_run(runs: list, ask=input) -> Path:
    print("\nPREPARED RUNS (newest first):")
    shown = runs[:9]
    for n, d in enumerate(shown, 1):
        total, sent = len(list((d / BUNDLES).glob("*.json"))), sum(already_sent(r) for r in sent_log(d).values())
        print(f"  {n}  {d.name}   {total} bundle(s), {sent} sent already")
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


def bundle_rows(files: list) -> list:
    """(path, MB as sent, documents, instructions) of each bundle, biggest first."""
    rows = []
    for f in files:
        try:
            b = json.loads(f.read_text("utf-8"))
            rows.append((f, len(B.body(b)) / (1024 * 1024), len(b.get("documents") or []),
                         len(b.get("instructions") or [])))
        except (OSError, ValueError):
            rows.append((f, f.stat().st_size / (1024 * 1024), "?", "?"))
    return sorted(rows, key=lambda r: r[1], reverse=True)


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


def ask_bundles(rows: list, warn: float, ask=input, marks=None) -> list:
    """Shows the bundles biggest first (size, documents, instructions) and returns the paths chosen."""
    print("\nBUNDLES TO SEND (biggest first):")
    print(f"  {'#':>3}  {'size':>8}  {'docs':>5}  {'instr':>5}  bundle")
    for n, (f, mb, docs, ins) in enumerate(rows, 1):
        flag = (f"   over {warn:g} MB" if mb > warn else "") + (f"   {marks[f]}" if f in (marks or {}) else "")
        print(f"  {n:>3}  {mb:>5.2f} MB  {docs:>5}  {ins:>5}  {f.stem}{flag}")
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


def send_command(args, opener=urllib.request.urlopen, sleep=time.sleep, ask=input, ask_secret=getpass.getpass,
                 clock=time.monotonic) -> int:
    cfg = S.load_config()
    S.context(cfg)                                      # storage rules + write guard
    problems = S.mission_control_problems(cfg)
    if problems:
        print("Mission Control settings - fix in 'Run.cmd setup':\n  - " + "\n  - ".join(problems))
        return 2
    if not cfg.mission_control_url:
        print("Mission Control: no endpoint address yet - add it in setup (menu 6). Nothing was sent.")
        return 2
    runs = prepared_runs(cfg)
    if not runs:
        print("No prepared bundles yet - run a full run (menu 1) first.")
        return 0
    out = ask_run(runs, ask)
    logged = sent_log(out)
    read = getattr(cfg, "mission_control_read_results", False) is True
    results = load_results(out) if read else {}
    mc_failed = {g for g, r in results.items() if r.get("outcome") == "failed"
                 and r.get("runId") == (logged.get(g) or {}).get("runId")}
    files = sorted((out / BUNDLES).glob("*.json"), key=lambda f: f.stat().st_size)   # smallest first
    todo = [f for f in files if not already_sent(logged.get(f.stem)) or f.stem in mc_failed]
    pending = {g: r["runId"] for g, r in logged.items() if read and already_sent(r) and r.get("runId")
               and (results.get(g) or {}).get("runId") != r["runId"]}
    unsure = [f.stem for f in files if (logged.get(f.stem) or {}).get("httpStatus") == NO_ANSWER]
    print(f"\nRun {out.name}: {len(files)} bundle(s), {len(files) - len(todo)} sent already, {len(todo)} to send."
          + (f"  {len(pending)} result(s) to collect." if pending else ""))
    for gid in unsure:
        print(f"  UNCERTAIN earlier send, not sent again: {gid} - check Mission Control (delete its line in "
              f"{SENT_LOG} to send it again)")
    if not todo and not pending:
        return 0
    warn = float(getattr(cfg, "mission_control_warn_mb", 5) or 5)
    marks = {f: "failed in MC" for f in todo if f.stem in mc_failed}
    chosen = set(ask_bundles(bundle_rows(todo), warn, ask, marks) if todo else ())
    todo = [f for f in todo if f in chosen]                # still smallest first
    if not todo and not pending:
        print("Nothing chosen - nothing was sent.")
        return 0
    token = token_of(cfg, ask_secret)                      # asked after the choice: the token lasts about 5 minutes
    if cfg.mission_control_auth == "token" and not token:
        print("No token - nothing was sent. Set MC_TOKEN or paste the token when asked.")
        return 2
    tok, stopped = {"v": token}, ""
    if pending:                                         # earlier sends: one look each before sending more
        print(f"\nCollecting {len(pending)} earlier result(s)...")
        stopped = collect(cfg, out, pending, tok, ask_secret, opener, sleep, clock, once=True)
    if todo and not stopped:
        stopped = send_bundles(cfg, out, todo, tok, warn, ask_secret, opener, sleep, pending if read else None)
    if read and pending and not stopped:
        stopped = collect(cfg, out, pending, tok, ask_secret, opener, sleep, clock)
    if stopped:
        print(f"STOPPED: {stopped}. Set a fresh token (MC_TOKEN, or paste it) and choose menu 5 again: bundles "
              "already sent are skipped" + (", results not read yet are collected." if read else "."))
    if read:
        path = RW.save(cfg.cases_root, out.name, result_entries(out, pending))
        print(f"Results workbook: {path}" if path else "WARNING: the results workbook could not be written "
              f"(the results are kept in {out / RESULTS}).")
    try:
        DL.DoneLog(cfg.runtime_root, "mission-control").write_xlsx(cfg.cases_root, names_of(cfg))
    except Exception:                                   # noqa: BLE001 - a convenience; the log itself is safe
        pass
    return 3 if stopped else 0


def send_bundles(cfg, out: Path, todo: list, tok: dict, warn: float, ask_secret, opener, sleep, pending) -> str:
    """Sends `todo` in waves.  A refused token -> a fresh one is asked and the refused bundles go again.  Each sent
    bundle's runId goes into `pending` (when results are read).  -> "" or why the sending stopped."""
    done = DL.DoneLog(cfg.runtime_root, "mission-control")
    width = max(1, int(cfg.mission_control_parallel))
    counts, stopped, queue = collections.Counter(), "", list(todo)

    def one(path: Path) -> tuple:
        bundle = json.loads(path.read_text("utf-8"))
        body = B.body(bundle)
        mb = len(body) / (1024 * 1024)
        note = f"  WARNING: {path.stem} is {mb:.1f} MB (over {warn:g} MB) - sent anyway" if mb > warn else ""
        try:
            outcome, detail, status, ref = send_body(cfg, body, tok["v"], opener, sleep)
        except KeyRefused as exc:
            return bundle, "refused", str(exc), "401/403", "", note
        return bundle, outcome, detail, status, ref, note

    with concurrent.futures.ThreadPoolExecutor(width) as pool:
        while queue:
            wave, queue = queue[:width], queue[width:]
            again = []
            for path, (bundle, outcome, detail, status, ref, note) in zip(wave, pool.map(one, wave)):
                gid = path.stem
                if note:
                    print(note)
                log_send(out, gid, ref, status)
                print(f"  {gid}: {outcome} - {detail}")
                if outcome == "refused":
                    again.append(path)
                    continue
                counts[outcome] += 1
                if outcome == "sent" and ref and pending is not None:
                    pending[gid] = ref
                for i in bundle.get("instructions") or []:
                    iid = i.get("instructionId", "")
                    e = (bundle.get("documentMap") or {}).get("instructions", {}).get(iid, {})
                    try:
                        done.add("system3", iid, outcome, e.get("client_account_number", ""), f"bundle {gid}: {detail}",
                                 out.name, e.get("sub_worktype", ""))
                    except OSError:
                        print(f"  WARNING: the already-done log could not be written for {iid}")
            if again:
                fresh = fresh_token(cfg, ask_secret)
                if not fresh:
                    counts["refused"] += len(again)
                    stopped = f"Mission Control refused the token - {len(again) + len(queue)} bundle(s) not sent yet"
                    break
                tok["v"], queue = fresh, again + queue
            elif queue:
                sleep(PAUSE)
    print("\nMISSION CONTROL  " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    return stopped


# ---------------------------------------------------------------------------------------------- results (menu 5)
# GET <server>/api/mission-control/teams/<team>/workflow-runs/<runId>: the team from the trigger address, same token.
# Only with mission_control_read_results (off until its use by scripts is approved).  The answer holds customer data:
# kept only in RUNTIME_ROOT\mission-control\<run>\results\<groupId>.json and the results workbook in CASES_ROOT.

def run_url(cfg, run_id: str) -> str:
    u = urllib.parse.urlsplit(cfg.mission_control_url)
    m = S.RUNS_PATH.search(u.path)
    if not m or not SAFE_ID.fullmatch(str(run_id)):     # the runId comes from the server: never trusted in a URL
        return ""
    return urllib.parse.urlunsplit((u.scheme, u.netloc,
                                    f"{u.path[:m.start()]}/teams/{m.group(1)}/workflow-runs/{run_id}", "", ""))


def get_run(cfg, run_id: str, token: str, opener=urllib.request.urlopen) -> tuple:
    """-> (http status, parsed answer or None).  Raises KeyRefused on 401/403, urllib/OS errors as they come."""
    url = run_url(cfg, run_id)
    if not url:
        return 404, None
    req = urllib.request.Request(url, headers=headers_of(cfg, token), method="GET")
    try:
        with opener(req, timeout=int(cfg.mission_control_timeout)) as resp:
            return resp.status, json.loads(resp.read(READ_LIMIT).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise KeyRefused(f"Mission Control refused the sign-in (HTTP {exc.code})")
        return exc.code, None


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


def result_of(run: dict) -> dict:
    """A finished run -> {outcome reviewed / failed, runStatus, fileWarning, review, error}."""
    status = str(run.get("status") or "")
    variables = {v.get("key"): v.get("value") for v in run.get("variables") or [] if isinstance(v, dict)}
    failed = {"outcome": "failed", "runStatus": status, "fileWarning": "", "review": None}
    if status.lower() != "completed":
        return {**failed, "error": str(run.get("error") or f"run {status}")[:2000]}
    final = variables.get("finalOutput")
    if not final:                                       # fallback: the 'Return final file' End node's text
        for node in run.get("nodeExecutions") or []:
            if (isinstance(node, dict) and node.get("nodeType") == "End" and str(node.get("status")).lower() ==
                    "completed" and "return final file" in str(node.get("nodeLabel", "")).lower()):
                final = str(node.get("output") or "").split("Output:", 1)[-1].strip()
    final = parsed(final)
    review = parsed(final.get("review")) if isinstance(final, dict) else None
    if isinstance(review, dict):
        return {"outcome": "reviewed", "runStatus": status, "fileWarning": str(final.get("fileWarning") or "none"),
                "review": review, "error": ""}
    tech = variables.get("technicalFailureOutput")
    return {**failed, "error": ("technical failure: " + str(tech)[:2000]) if tech else "finished without a result"}


def load_results(out: Path) -> dict:
    found = {}
    for f in (out / RESULTS).glob("*.json"):
        try:
            found[f.stem] = json.loads(f.read_text("utf-8"))
        except (OSError, ValueError):
            pass
    return found


def save_result(out: Path, gid: str, run_id: str, result: dict, run: dict) -> None:
    (out / RESULTS).mkdir(exist_ok=True)
    tmp = out / RESULTS / f".{gid}.tmp"
    tmp.write_text(json.dumps({"groupId": gid, "runId": run_id, "collectedAt": P.now(), **result, "run": run},
                              ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, out / RESULTS / f"{gid}.json")


def collect(cfg, out: Path, pending: dict, tok: dict, ask_secret, opener, sleep, clock, once: bool = False) -> str:
    """Reads each pending run (groupId -> runId) every POLL s until it is finished, saves it and takes it out of
    `pending`.  Still running after MAX_WAIT, or Ctrl+C -> left in `pending` (collected by a later menu 5).
    once = one look each, no waiting.  -> "" or why it stopped (the token was refused and no fresh one given)."""
    if not once:
        print(f"\nWaiting for {len(pending)} Mission Control result(s) - checked every {POLL} s, about a minute each. "
              "Ctrl+C stops waiting (they are collected by a later menu 5).")
    start, misses, gave_up, shown = {g: clock() for g in pending}, collections.Counter(), set(), False
    try:
        while set(pending) - gave_up:
            for gid, run_id in list(pending.items()):
                if gid in gave_up:
                    continue
                try:
                    code, answer = get_run(cfg, run_id, tok["v"], opener)
                except KeyRefused:
                    fresh = fresh_token(cfg, ask_secret)
                    if not fresh:
                        return "Mission Control refused the token while reading results"
                    tok["v"] = fresh
                    continue
                except (urllib.error.URLError, OSError, ValueError):
                    code, answer = 0, None
                if code == 404:
                    misses[gid] += 1
                    if misses[gid] >= 3:
                        print(f"  {gid}: run {run_id} not found (HTTP 404) - not read")
                        del pending[gid]
                    continue
                run = answer.get("run") if isinstance(answer, dict) and isinstance(answer.get("run"), dict) else answer
                if code == 200 and isinstance(run, dict):
                    if not shown:                       # the shape is not verified yet: its keys only, never data
                        shown = True
                        print(f"  (Mission Control's answer has: {', '.join(sorted(map(str, answer)))})")
                    if str(run.get("status", "")).lower() in FINAL:
                        result = result_of(run)
                        save_result(out, gid, run_id, result, run)
                        del pending[gid]
                        print(f"  {gid}: {verdict_line(result)}")
                        continue
                if not once and clock() - start.get(gid, clock()) > MAX_WAIT:
                    print(f"  {gid}: still running after {MAX_WAIT // 60} minutes - collected by a later menu 5")
                    gave_up.add(gid)
            if once or not set(pending) - gave_up:
                break
            sleep(POLL)
    except KeyboardInterrupt:
        print("\nStopped waiting - the results not read yet are collected by a later menu 5.")
    return ""


def verdict_line(result: dict) -> str:
    if result["outcome"] != "reviewed":
        return f"FAILED in Mission Control - {result['error'][:200]} (menu 5 offers it again)"
    n = collections.Counter(str(i.get("status", "?")) for i in result["review"].get("instructions") or []
                            if isinstance(i, dict))
    return "reviewed: " + (", ".join(f"{k} {v}" for k, v in sorted(n.items())) or "no instruction listed")


def result_entries(out: Path, pending: dict) -> list:
    """The results workbook's rows: each bundle with a result of its latest send, or still running."""
    logged, results, entries = sent_log(out), load_results(out), []
    for f in sorted((out / BUNDLES).glob("*.json")):
        gid, run_id = f.stem, (logged.get(f.stem) or {}).get("runId")
        r = results.get(gid) if (results.get(gid) or {}).get("runId") == run_id else None
        if not r and gid not in pending:
            continue
        try:
            b = json.loads(f.read_text("utf-8"))
        except (OSError, ValueError):
            b = {}
        entries.append({"groupId": gid, "clientId": b.get("clientId", ""), "subWorktype": b.get("subWorktype", ""),
                        "instructionIds": [i.get("instructionId", "") for i in b.get("instructions") or []],
                        **(r or {"outcome": "running", "error": "still running in Mission Control"})})
    return entries


# ---------------------------------------------------------------------------------------------- check / main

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
    print("Mission Control: results are " + ("read back after sending." if cfg.mission_control_read_results is True
                                               else "not read back (setting off until its use is approved)."))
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


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Mission Control - System 3 of the daily review.")
    sub = ap.add_subparsers(dest="command")
    r = sub.add_parser("run", help="the daily pipeline's System 3: prepare the bundles (started by the coordinator)")
    r.add_argument("--pipeline", metavar="RUN_DIR", required=True)
    r.add_argument("--detail", choices=("minimal", "full"))
    sub.add_parser("send", help="send the bundles of a prepared run (menu 5)")
    sub.add_parser("check", help="settings + whether the endpoint answers (nothing is sent)")
    args = ap.parse_args(argv)
    try:
        if args.command == "run":
            return run_command(args)
        if args.command == "send":
            return send_command(args)
        if args.command == "check":
            return check_command(args)
        ap.print_help()
        return 2
    except S.StorageError as exc:
        print(f"STORAGE PROBLEM: {exc}. Nothing was written elsewhere.")
        return 3
    except S.SenderError as exc:
        print(f"ERROR: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
