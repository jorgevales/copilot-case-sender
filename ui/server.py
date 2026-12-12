#!/usr/bin/env python3
"""CCLA AI - Statics Daily Oversight: the UI's small server (Run.cmd ui).  Stdlib only, this computer only.

Serves the built page (ui/static, made from ui/web) and a small JSON API over the files the parts already write
(shared/pipeline.py describes them).  It starts the SAME commands as the menu - `run_pipeline.py run --mode ...` and
`mission_control.py send --run ...` - with DAILY_REVIEW_UI=1: each printed line arrives at once, and every question the
pipeline asks (press Enter after signing in, a refused token ...) is shown as a card and answered through stdin.
It never opens a System 1 / System 2 page and never reads the token file.  One job at a time, like the console.

Safety: listens on 127.0.0.1 only; a request for another host name is refused; every POST needs the X-CCLA header
(a web page elsewhere cannot send it without the browser asking this server first, and that is never answered).
"""
from __future__ import annotations

import codecs
import csv
import datetime
import io
import json
import mimetypes
import ntpath
import os
import re
import socket
import subprocess
import sys
import threading
import time
import types
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, quote, unquote, urlsplit

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
PROJECT = HERE.parent
for _p in (PROJECT, PROJECT / "orchestrator", PROJECT / "3_mission_control"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from shared import core as sender                  # noqa: E402
from shared import pipeline as P                   # noqa: E402
from shared import run_scope as RS                 # noqa: E402
from shared import done_log as DL                  # noqa: E402
from shared import document_map as DM               # noqa: E402
from shared import bam_report as BAM               # noqa: E402
from shared import xlsx_writer as XW               # noqa: E402

STATIC = HERE / "static"
RUN_SCRIPT = PROJECT / "orchestrator" / "run_pipeline.py"
MISSION_SCRIPT = PROJECT / "3_mission_control" / "mission_control.py"
UI_ENV = "DAILY_REVIEW_UI"
PORTS = range(8765, 8776)
HOSTS = {"127.0.0.1", "localhost"}
UPLOAD_MAX = 60 * 1024 * 1024
KEEP_LINES = 3000                                   # console lines kept for the page (older ones are dropped)
QUIET = 0.4                                         # seconds without output before a question is shown
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
ASKS = re.compile(r"press enter|enter = |paste |type clean|your choice|which ones\?", re.I)
RUN_MODES = ("full", "s1", "s2", "s12")


mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")


# Use the same saved settings as the console when reading files or starting work.
def cfg():
    return sender.load_config()


def mc():
    import mission_control as MC                    # noqa: E402  (heavy: loaded on first use)
    return MC


# Find the folder the app uses to list and upload BAM reports.
def reports_folder(c) -> Path:
    return Path(getattr(c, "bam_reports_dir", "") or PROJECT / "BAM Reports")


def runs_root(c) -> Path:
    return Path(c.runtime_root) / "pipeline" / "runs"


def run_label(name: str) -> str:
    m = re.match(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})", name)
    if not m:
        return name
    y, mo, d, h, mi = m.groups()
    return f"{int(d)} {'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()[int(mo) - 1]} {y}, {h}:{mi}"


def safe_name(name: str) -> str:
    """A run or bundle name from the page: letters, digits and '-' only (never a path)."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,80}", name or ""):
        raise ValueError("not a valid name")
    return name


# ---------------------------------------------------------------------------------------------- the job (one at a time)

# Keep track of one running task, its output, its questions and the user's answers.
class Job:
    """One pipeline command, its output kept line by line; a question = output stopped on a prompt."""

    def __init__(self, kind: str, cmd: list, label: str, groups=(), *, config=None, run_dir=None):
        self.kind, self.label, self.groups = kind, label, list(groups)
        self.id = uuid.uuid4().hex
        self.started = time.time()
        self.lines, self.dropped, self.partial = [], 0, ""
        self.chunks, self.answered_at, self.answered_line, self.last_out = 0, -1, 0, time.monotonic()
        self.run_dir = run_dir
        self.stop_requested = False
        self.stop_file = None
        env = {**os.environ, UI_ENV: "1"}
        if config is not None:
            self.stop_file = (run_dir / "control" / "stop.json" if kind == "run" else
                              Path(config.runtime_root) / "pipeline" / "ui-stops" / f"{self.id}.json")
            env[sender.UI_STOP_FILE] = str(self.stop_file)
            if kind == "run":
                env[sender.UI_RUN_NAME] = run_dir.name
        self.lock = threading.Lock()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(cmd, cwd=str(PROJECT), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, env=env, creationflags=flags)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            chunk = self.proc.stdout.read1(8192)
            if not chunk:
                break
            text = ANSI.sub("", dec.decode(chunk)).replace("\r\n", "\n").replace("\r", "\n")
            with self.lock:
                *done, self.partial = (self.partial + text).split("\n")
                self.lines += done
                if len(self.lines) > KEEP_LINES:
                    cut = len(self.lines) - KEEP_LINES
                    self.lines, self.dropped = self.lines[cut:], self.dropped + cut
                self.chunks += 1
                self.last_out = time.monotonic()

    def code(self):
        return self.proc.poll()

    def question(self):
        """{'text', 'context'} when the command waits for an answer, else None."""
        with self.lock:
            if self.kind == "clean" or self.stop_requested or self.code() is not None or self.answered_at == self.chunks or time.monotonic() - self.last_out < QUIET:
                return None
            new = len(self.lines) - max(0, self.answered_line - self.dropped)   # only lines after the last answer
            tail = [l for l in self.lines[-min(10, new):] if l.strip()] if new > 0 else []
            if self.partial.strip():
                return {"text": self.partial.strip(), "context": tail[-6:]}
            for n in range(len(tail) - 1, max(-1, len(tail) - 7), -1):
                if ASKS.search(tail[n]):
                    start = n
                    while start > 0 and not set(tail[start - 1].strip()) <= {"="} and n - start < 6:
                        start -= 1
                    return {"text": tail[n].strip(" =-"), "context": [l for l in tail[start:] if l != tail[n]
                                                                      and not set(l.strip()) <= {"="}]}
            return None

    def answer(self, text: str):
        with self.lock:
            if self.partial:                        # the prompt keeps its own line; the answer's output starts a new one
                self.lines.append(self.partial)
                self.partial = ""
            self.answered_at, self.answered_line = self.chunks, self.dropped + len(self.lines)
        self.proc.stdin.write((text.replace("\n", " ") + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def stop(self, config):
        if self.stop_requested:
            return
        if self.kind == "run":
            P.Control(P.Paths(config.runtime_root, config.cases_root, self.run_dir)).stop("ui", sender.UI_STOP_REASON)
        else:
            P.write_json(self.stop_file, {"by": "ui", "reason": sender.UI_STOP_REASON, "at": P.now()})
        self.stop_requested = True

    def view(self, since: int) -> dict:
        with self.lock:
            total = self.dropped + len(self.lines)
            start = max(since - self.dropped, 0, len(self.lines) - 400)
            out = {"id": self.id, "kind": self.kind, "label": self.label, "started": self.started, "code": self.code(),
                   "stopRequested": self.stop_requested,
                   "lines": self.lines[start:], "next": total, "groups": self.groups,
                   "run": self.run_dir.name if self.run_dir else None}
        out["question"] = self.question()
        return out


class UnknownRoute(KeyError):
    """A request this server does not know: almost always a page newer than the running server (git pull updates the
    page at once, the server only when its Run.cmd window is closed and started again)."""


RESTART = "The app was updated but its server is still the old one - close the Run.cmd window and start Run.cmd again"
JOB: Job | None = None
JOB_LOCK = threading.Lock()


# Start a new task and make its progress available to the window.
def start_job(kind, cmd, label, groups=(), *, config=None, run_dir=None):
    global JOB
    with JOB_LOCK:
        if JOB is not None and JOB.code() is None:
            raise RuntimeError("something is already running - wait for it to finish (or stop it) first")
        JOB = Job(kind, cmd, label, groups, config=config, run_dir=run_dir)
        return JOB


# ---------------------------------------------------------------------------------------------- the assistant (System 1 side bar)

QC_BAR_SCRIPT = PROJECT / "orchestrator" / "qc_bar.py"
QC_BAR: subprocess.Popen | None = None
APP_URL = ""                                        # this window's own address (set when the server starts)
KEEP_EVERY = 5                                      # seconds between the looks that keep the assistant running (a new version restarts it)


def qb():
    import qc_bar as QB                             # noqa: E402  (the assistant's own files: per Windows user)
    return QB


def start_qc_bar(c, edge_by_app: bool = False) -> dict:
    """Start the assistant unless one is already running on the port in Settings (it opens that Edge itself, with the
    app and the System 1 / System 2 tabs that are not open yet)."""
    global QC_BAR
    folder = qb().bar_folder(c)
    folder.mkdir(parents=True, exist_ok=True)
    st = qc_bar_status(c)
    if QC_BAR is not None and QC_BAR.poll() is None:   # ours is still running: never a second one (it would take over)
        return {"ok": True, "started": False}
    if st["running"] and st.get("port") == int(c.systems_cdp_port):
        return {"ok": True, "started": False}
    (folder / "stop").unlink(missing_ok=True)
    log = open(folder / "qc-bar.log", "ab")
    QC_BAR = subprocess.Popen([sys.executable, "-B", "-E", "-s", str(QC_BAR_SCRIPT), *(["--edge-by-app"] if edge_by_app else []),
                               *([f"--app={APP_URL}"] if APP_URL else []), f"--app-pid={os.getpid()}"], cwd=str(PROJECT),
                              stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return {"ok": True, "started": True}


SNAPSHOT_TEST: subprocess.Popen | None = None
SNAPSHOT_MAX = 40 * 1024 * 1024                     # a snapshot bigger than this is not sent to the page


def snapshot_state(c) -> Path:
    return qb().bar_folder(c) / "snapshot-test.json"


def start_snapshot_test(c, body) -> dict:
    """One account (and its Client Number, for the customer page) through Part 2 - orchestrator/snapshot_test.py."""
    global SNAPSHOT_TEST
    account = P.norm_account(str((body or {}).get("account") or ""))
    if not account:
        raise ValueError("type an account number")
    if SNAPSHOT_TEST is not None and SNAPSHOT_TEST.poll() is None:
        raise ValueError("a snapshot test is still running")
    folder = qb().bar_folder(c)
    folder.mkdir(parents=True, exist_ok=True)
    P.write_json(snapshot_state(c), {"state": "checking", "text": "Starting", "account": account, "at": P.now()})
    log = open(folder / "snapshot-test.log", "ab")
    SNAPSHOT_TEST = subprocess.Popen([sys.executable, "-B", "-E", "-s", str(PROJECT / "orchestrator" / "snapshot_test.py"),
                                      account, str((body or {}).get("client") or "").strip(),
                                      *(["--keep"] if (body or {}).get("keep") else [])],
                                     cwd=str(PROJECT), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return {"ok": True}


def snapshot_test_view(c) -> dict:
    """The test's state; once it ended, the snapshot itself (or what was read when it failed)."""
    st = P.read_json(snapshot_state(c), {}) or {}
    alive = SNAPSHOT_TEST is not None and SNAPSHOT_TEST.poll() is None
    if not alive and st.get("state") in ("checking", "running", "paused"):
        st = {**st, "state": "failed", "text": "The test stopped - see snapshot-test.log in the assistant's folder"}
    snap = None
    path = Path(st.get("file") or "")
    if st.get("state") in ("done", "failed") and st.get("file") and path.is_file() and path.stat().st_size <= SNAPSHOT_MAX:
        try:
            snap = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            snap = None
    return {**{k: v for k, v in st.items() if k not in ("file", "runDir")}, "running": alive, "snapshot": snap,
            "fileName": path.name if st.get("file") else ""}


def assistant_cases(c) -> list:
    """My cases as the side bar keeps them (mine.json), each with its "Needs you" verdict (qc_checks)."""
    folder = qb().bar_folder(c)
    import qc_checks as QC                          # noqa: E402  (orchestrator is on the path once qc_bar is loaded)
    cases = (P.read_json(folder / "mine.json", {}) or {}).get("cases", [])
    return [{**x, "needs": QC.needs_you(x)} for x in cases]


def assistant_case(c, iid: str) -> dict:
    case = next((x for x in assistant_cases(c) if x["id"] == iid), None)
    if case is None:
        raise ValueError("that case is not in your cases any more")
    snap, note, path = None, "", qb().snapshot_file(c, case)   # the kept path, else the account's newest snapshot
    if path is None:
        note = "its snapshot file is gone (moved or replaced) - Retry in the side bar fetches it again" if case.get("snapshot") else ""
    elif path.stat().st_size > SNAPSHOT_MAX:
        note = f"too big to show here ({path.stat().st_size // 2**20} MB) - open {path.name} on S:"
    elif (snap := P.read_json(path, None)) is None:
        note = f"{path.name} could not be read"
    folder = next(iter((qb().bar_folder(c) / "prepared").glob(f"{iid} - *")), None)
    files = sorted(f.name for f in folder.iterdir() if f.is_file()) if folder else []
    return {"case": {k: v for k, v in case.items() if k != "snapshot"}, "snapshot": snap, "snapshotNote": note,
            "snapshotFile": path.name if path else "", "files": files}


def keep_qc_bar() -> None:
    """While the app is open the assistant is always there (user, 2026-12-11): started with the app, started again if
    it stopped - except while a review run drives System 1 itself."""
    first = True
    while True:
        try:
            c = sender.load_config()
            if JOB is None or JOB.code() is not None or JOB.kind != "run":
                start_qc_bar(c, edge_by_app=first)  # the first one: the app is opening Edge right now
            first = False
        except Exception:                           # noqa: BLE001 - no settings yet: nothing to start
            pass
        time.sleep(KEEP_EVERY)


def draw_panel_early() -> None:
    """The side bar on the System 1 tab as soon as there is one (also one already open): the app draws it while the
    assistant is still starting; the assistant answers it once it is ready."""
    try:
        c = sender.load_config()
        qb().draw_early(c, lambda: QC_BAR is not None and QC_BAR.poll() is None    # the one this window started
                         and qc_bar_status(c).get("state") == "ready")
    except Exception:                               # noqa: BLE001 - the assistant draws it itself when it is ready
        pass


def qc_bar_status(c) -> dict:
    """What the assistant last saw (counts and steps only; qc_bar.py writes it every 3 s) + whether one is running now:
    its status is fresh - also an assistant started by an earlier window of this app."""
    state = P.read_json(qb().bar_folder(c) / "state.json", {}) or {}
    try:
        age = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(state.get("at", ""))).total_seconds()
    except (TypeError, ValueError):
        age = 1e9
    return {**state, "running": age < 30 and state.get("state") not in ("stopped", "failed")}   # alive every 3 s


def open_app(url: str) -> None:
    """In the systems Edge - the one with the debugging port from Settings, opened on that port when it is not open yet,
    with the System 1 and System 2 tabs that are not open there yet (one Edge for the app, System 1, System 2 and the
    assistant - user, 2026-12-11).  Your default browser only when there are no settings yet or that Edge cannot be
    opened (the console says why)."""
    try:
        import run_pipeline as RP                   # noqa: E402  (the menu's Edge opener)
        RP.open_systems_edge(sender.load_config(), None, "12", extra=[url])
        return
    except Exception as exc:                        # noqa: BLE001
        print(f"The systems Edge could not be opened ({exc}) - opening the app in your default browser", flush=True)
    webbrowser.open(url)


def stop_qc_bar(c) -> None:
    if qc_bar_status(c)["running"]:
        P.write_json(qb().bar_folder(c) / "stop", {"at": P.now()})

# ---------------------------------------------------------------------------------------------- reading the files

# List saved runs so the screens can show current and earlier work.
def runs(c, limit=30) -> list:
    try:
        dirs = sorted((d for d in runs_root(c).iterdir() if (d / "plan.json").is_file()), key=lambda d: d.name,
                      reverse=True)[:limit]
    except OSError:
        return []
    out = []
    for d in dirs:
        plan = P.read_json(d / "plan.json") or {}
        out.append({"name": d.name, "label": run_label(d.name), "mode": plan.get("mode", ""), "bam": plan.get("bam", ""),
                    "scope": plan.get("scope", ""), "cases": len(plan.get("cases") or []),
                    "hasMap": (d / "relationship_map.json").is_file(),
                    "hasTimeline": (d / DM.MAP_FILE).is_file()})
    return out


def names_in(folder: Path) -> dict:
    try:
        with os.scandir(folder) as it:
            return {e.name: e.stat().st_mtime for e in it if e.is_file()}
    except OSError:
        return {}


# Read the latest activity so the live screen can show what just happened.
def tail_events(run: Path, keep=40) -> list:
    out = []
    for f in (run / "events").glob("*.jsonl"):
        try:
            with open(f, "rb") as fh:
                fh.seek(max(0, fh.seek(0, 2) - 24000))
                raw = fh.read().decode("utf-8", "replace").splitlines()[1:]
        except OSError:
            continue
        for line in raw:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    out.sort(key=lambda e: e.get("at", ""))
    return out[-keep:]


DOWNLOAD_CACHE = {}


def download_summary(path: Path, mtime: float) -> dict:
    hit = DOWNLOAD_CACHE.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    d = P.read_json(path) or {}
    s = {"documents": len(d.get("documents") or []), "audit": bool(d.get("audit")),
         "sub": d.get("sub_worktype", ""), "warnings": d.get("warnings") or []}
    DOWNLOAD_CACHE[path] = (mtime, s)
    return s


# Collect the progress details the app needs for one run.
def run_view(c, run: Path) -> dict:
    paths = P.Paths(c.runtime_root, c.cases_root, run)
    plan = P.read_json(paths.plan) or {}
    control = P.Control(paths)
    systems = plan.get("systems", "")
    held = control.held()
    downloads, handed = names_in(paths.downloads), names_in(paths.cases)
    snaps = names_in(paths.snapshots(run.name[:4] + "-" + run.name[4:6] + "-" + run.name[6:8]))
    cases, counts = [], {"queued": 0, "working": 0, "complete": 0, "held": 0, "done": 0}
    for c_ in plan.get("cases") or []:
        iid, account = c_["iid"], c_.get("account", "")
        dl = downloads.get(f"{iid}.json")
        doc = download_summary(paths.downloads / f"{iid}.json", dl) if dl else {}
        snap = f"{P.norm_account(account)}{P.SNAPSHOT_SUFFIX}" in snaps or (
            "2" not in systems and paths.latest_snapshot(account) is not None)
        if c_.get("needs") in ("done", "held") or iid in held:
            stage = "held" if (c_.get("needs") == "held" or iid in held) else "done"
        elif f"{iid}.json" in handed:
            stage = "complete"
        elif dl or snap:
            stage = "working"
        else:
            stage = "queued"
        counts[stage] += 1
        cases.append({"iid": iid, "account": account, "client": c_.get("client_number", ""),
                      "clientName": c_.get("client_name", ""), "sub": doc.get("sub") or c_.get("sub_worktype_csv", ""),
                      "received": c_.get("received_date", ""), "needs": c_.get("needs"), "stage": stage,
                      "s1": bool(dl), "s2": bool(snap), "documents": doc.get("documents", 0), "audit": doc.get("audit", False),
                      "reason": (held.get(iid) or {}).get("reason") or (c_.get("note") if stage in ("held", "done") else ""),
                      "warnings": doc.get("warnings", [])})
    out = mc_outbox(c, run.name)
    return {"name": run.name, "label": run_label(run.name), "mode": plan.get("mode", ""), "systems": systems,
            "bam": plan.get("bam", ""), "scope": plan.get("scope", ""), "sendAfter": bool(plan.get("mc_send_after")),
            "cases": cases, "counts": counts, "excluded": len(plan.get("skipped") or []),
            "control": {"go": control.is_go(), "stopped": control.stopped(), "paused": control.paused(),
                        "feedClosed": control.feed_closed(),
                        "finished": {p: bool(control.is_finished(p)) for p in ("part1", "part2", "part3")}},
            "parts": plan.get("parts", {}), "events": tail_events(run),
            "mc": {"prepared": len(names_in(out / "prepared")) if out else 0,
                   "bundles": len([n for n in names_in(out / "bundles") if n.endswith(".json")]) if out else 0,
                   "held": len([n for n in names_in(out / "held") if n.endswith(".json")]) if out else 0},
            "hasMap": (run / "relationship_map.json").is_file()}


def mc_outbox(c, name: str) -> Path | None:
    out = Path(c.runtime_root) / "mission-control" / name
    return out if out.is_dir() else None


RESULT_CACHE = {}


def instruction_kind(status: str) -> str:
    """One instruction's review status as the page's colour (the same rule as the result sheet)."""
    s = str(status or "").strip().lower()
    return "fail" if s in ("fail", "failed", "incorrect") else "pass" if s in ("pass", "passed", "correct", "", "?") else "review"


def result_summary(MC, f: Path) -> dict | None:
    try:
        mtime = f.stat().st_mtime
    except OSError:
        return None
    hit = RESULT_CACHE.get(f)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        r = json.loads(f.read_text("utf-8"))
    except (OSError, ValueError, MemoryError):
        return None
    r.pop("run", None)                              # the run's raw details: big, never shown
    kind = MC.verdict_kind(r)
    statuses, each = {}, {}
    for i in (r.get("review") or {}).get("instructions") or []:
        if isinstance(i, dict):
            s = str(i.get("status", "?"))
            statuses[s] = statuses.get(s, 0) + 1
            if i.get("instructionId"):
                each[str(i["instructionId"])] = instruction_kind(s)
    s = {"kind": kind, "outcome": r.get("outcome"), "runId": r.get("runId", ""), "collectedAt": r.get("collectedAt", ""),
         "fileWarning": r.get("fileWarning", ""), "error": (r.get("error") or "")[:300], "statuses": statuses,
         "byInstruction": each}
    RESULT_CACHE[f] = (mtime, s)
    return s


def csv_rows(path: Path) -> list:
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


def age(stamp) -> float:
    """Seconds since an ISO time (P.now()); 0 when it cannot be read."""
    try:
        t = datetime.datetime.fromisoformat(str(stamp))
    except ValueError:
        return 0.0
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds()


LIVE_CACHE = {}
LIVE_FRESH = 300                                    # seconds: a live file not rewritten for this long is nobody's any more


def live_of(path: Path, mtime) -> dict:
    """A bundle's live file (mission_control.Progress): its steps, one per call to Mission Control."""
    if mtime is None:
        return {}
    hit = LIVE_CACHE.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    d = P.read_json(path)
    d = d if isinstance(d, dict) else {}
    LIVE_CACHE[path] = (mtime, d)
    return d


def live_now(live: dict, this_job: bool) -> bool:
    """Mission Control is working on the bundle right now: its live file is not finished, and it belongs to the
    running UI send - or, sent from the console (menu 5), it was rewritten a moment ago (Progress beats every 30 s)."""
    return bool(live) and live.get("stage") not in ("done", "stopped") and (this_job or age(live.get("at")) < LIVE_FRESH)


# Gather bundle statuses and results for the Mission Control screens.
def mc_view(c, name: str) -> dict:
    MC = mc()
    out = MC.outbox(c, name)
    index = P.read_json(out / MC.INDEX) or {}
    logged = MC.sent_log(out)
    runlog = {r.get("groupId"): r for r in csv_rows(out / MC.RUN_LOG)}
    limit = float(getattr(c, "mission_control_inline_mb", 5) or 5)
    job = JOB
    sending = (job.groups if job is not None and job.kind == "send" and job.code() is None
               and not job.stop_requested and job.run_dir and job.run_dir.name == name else [])
    lives = names_in(out / MC.LIVE)
    rows = []
    for f in MC.bundle_files(out):
        gid, s = f.stem, index.get(f.stem) or {}
        mb = s.get("mb") or MC.file_mb(f)
        res = result_summary(MC, out / MC.RESULTS / f"{gid}.json")
        sent = logged.get(gid) or {}
        live = live_of(out / MC.LIVE / f"{gid}.json", lives.get(f"{gid}.json"))
        working = live_now(live, gid in sending and job is not None and live.get("t", 0) >= job.started)
        state = ("result" if res and res.get("runId") == sent.get("runId") and not working else
                 "uncertain" if sent.get("httpStatus") == MC.NO_ANSWER and not working else
                 "reviewing" if MC.already_sent(sent) or working else "unsent")
        if state != "result" and gid in sending:
            state = "reviewing" if MC.already_sent(sent) or working else "queued"
        elif state == "reviewing" and not working and age(sent.get("sentAt")) > MC.RUN_WAIT + 300:
            state = "unfinished"                    # nobody is reading it any more: never a clock counting forever
        rows.append({"gid": gid, "client": s.get("clientId", ""), "sub": s.get("subWorktype", ""), "mb": round(mb, 2),
                     "documents": s.get("documents"), "instructions": s.get("instructionIds") or [],
                     "big": mb * 4 / 3 > limit, "state": state,
                     "sentAt": live.get("startedAt", "") if working else sent.get("sentAt", ""),
                     "result": res if state == "result" else None,
                     "live": live if state == "reviewing" and live else None,
                     "route": (runlog.get(gid) or {}).get("route", ""),
                     "seconds": (runlog.get(gid) or {}).get("seconds", "")})
    rows.sort(key=lambda r: r["mb"], reverse=True)
    held = [h[:-5] for h in names_in(out / "held") if h.endswith(".json")]
    book = workbook(c, name)
    return {"name": name, "label": run_label(name), "bundles": rows, "held": held, "limit": limit,
            "sending": bool(sending), "sendGroups": sending,
            "workbook": {"name": book.name, "mtime": book.stat().st_mtime} if book else None}


def workbook(c, name: str) -> Path | None:
    """CASES_ROOT/Mission Control results <run>.xlsx - or the newest time-stamped copy written while it was open."""
    try:
        found = [p for p in Path(c.cases_root).glob(f"Mission Control results {name}*.xlsx") if not p.name.startswith("~$")]
    except OSError:
        return None
    return max(found, key=lambda p: p.stat().st_mtime, default=None)


EXCEL_WORKBOOK_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".xlsb": "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
    ".xls": "application/vnd.ms-excel",
}


def is_mission_workbook(name: str) -> bool:
    return name.casefold().startswith("mission control") and Path(name).suffix.lower() in EXCEL_WORKBOOK_TYPES


# Find the saved Mission Control Excel results offered in the app.
def workbook_files(c) -> list:
    return [{"name": name, "mtime": stamp}
            for name, stamp in sorted(names_in(Path(c.cases_root)).items(), key=lambda row: (-row[1], row[0].casefold()))
            if is_mission_workbook(name)]


def selected_workbook(c, *, run, file) -> Path | None:
    if file is None:
        return workbook(c, safe_name(run or ""))
    if not case_path_part(file) or not is_mission_workbook(file):
        return None
    root = Path(c.cases_root)
    path = root / file
    return path if path.is_file() and path.resolve() == root.resolve() / file else None


def mc_runs(c) -> list:
    MC = mc()
    out = []
    for d in MC.prepared_runs(c)[:20]:
        logged = MC.sent_log(d)
        out.append({"name": d.name, "label": run_label(d.name), "bundles": len(MC.bundle_files(d)),
                    "sent": sum(1 for r in logged.values() if MC.already_sent(r))})
    return out


# Read the selected BAM workbook for the case chooser.
def report_rows(path: Path):
    cases, excluded, warnings = P.read_report(path)
    return cases, excluded, warnings


def lists_of(cases: list) -> dict:
    out = {}
    for key, (field, _) in RS.FIELDS.items():
        seen = {}
        for c_ in cases:
            v = c_.get(field, "") or RS.BLANK
            e = seen.setdefault(v, {"value": v, "count": 0, "label": ""})
            e["count"] += 1
            if key == "client" and c_.get("client_name"):
                e["label"] = c_["client_name"]
        out[key] = sorted(seen.values(), key=lambda e: (-e["count"], e["value"]))
    days = [d for d in (RS.day_of(c_.get("received_date")) for c_ in cases) if d]
    out["received"] = {"from": min(days).strftime("%d/%m/%Y"), "to": max(days).strftime("%d/%m/%Y")} if days else None
    return out


def case_row(c_: dict) -> dict:
    return {"iid": c_["iid"], "account": c_.get("account", ""), "client": c_.get("client_number", ""),
            "clientName": c_.get("client_name", ""), "sub": c_.get("sub_worktype_csv", ""),
            "received": c_.get("received_date", ""), "source": c_.get("case_source", ""), "fund": c_.get("fund", ""),
            "row": c_.get("row_number")}


def is_bam_report(name: str) -> bool:
    # BAMInstances is included by the BAM prefix.
    return name.casefold().startswith("bam") and name.lower().endswith(".xlsx")


# Find an eligible workbook in the configured reports folder.
def report_path(c, name: str) -> Path:
    if not case_path_part(name) or not is_bam_report(name):
        raise ValueError("choose a .xlsx report starting with BAM or BAMInstances")
    path = reports_folder(c) / name
    if not path.is_file():
        raise ValueError("that BAM Report is not in the BAM Reports folder")
    return path


# ---------------------------------------------------------------------------------------------- the documents timeline

# File types the page can show beside the map; anything else = "please review in System 1" (never HTML or SVG:
# nothing that can run in the page).
PREVIEW_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".gif": "image/gif", ".bmp": "image/bmp", ".webp": "image/webp", ".txt": "text/plain; charset=utf-8",
                 ".eml": "text/plain; charset=utf-8"}
PREVIEW_MAX = 60 * 1024 * 1024
DOC_KINDS = {".pdf": "pdf", ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".bmp": "image",
             ".webp": "image", ".tif": "image", ".tiff": "image", ".msg": "email", ".eml": "email", ".txt": "text"}
ORIGIN_BY = {DM.ORIGIN_CUSTOMER: "customer", DM.ORIGIN_PROCESSOR: "processor"}


def day_time(text) -> tuple:
    """A BAM / System 1 date ('dd/mm/yyyy hh:mm AM/PM' or ISO) -> ('YYYY-MM-DD', 'HH:MM'); ('', '') when unreadable."""
    t = DM.when(text)
    return (t.date().isoformat(), t.strftime("%H:%M")) if t else ("", "")


def doc_kind(name: str) -> str:
    return DOC_KINDS.get(Path(str(name or "")).suffix.lower(), "none")


def preview_name(value) -> bool:
    """The map must give a plain file name, just as the downloader recorded it."""
    return case_path_part(value) and Path(value).suffix.lower() in PREVIEW_TYPES


def case_path_part(value) -> bool:
    return (isinstance(value, str) and bool(value) and value not in (".", "..")
            and value == value.rstrip(" .") and not any(ch in value for ch in '/\\:\x00')
            and not (ntpath.isreserved(value) if hasattr(ntpath, "isreserved") else PureWindowsPath(value).is_reserved()))


# Prepare the document entries used to draw the timeline.
def timeline_documents(m: dict) -> dict:
    docs = dict(m.get("documents") or {})
    for index, ref in enumerate(m.get("documents_without_id") or []):
        key = f"unidentified-{index + 1}"
        while key in docs:
            key = "_" + key
        docs[key] = {**ref, "in_instructions": [ref], "unidentified": True}
    return docs


# Gather a run's instructions, documents and related details for the map screen.
def timeline(c, name: str) -> dict:
    """The documents timeline of one run: every instruction (client, account, Sub Worktype, date received), the voided
    rows of its BAM Report (no documents: only the report knows them) and every document with the instructions that
    have it - from the run's document_map.json (System 1's documents tables) and plan.json."""
    paths = P.Paths(c.runtime_root, c.cases_root, runs_root(c) / safe_name(name))
    m = P.read_json(paths.run / DM.MAP_FILE) or {}
    plan = P.read_json(paths.plan) or {}
    if not m and not plan:
        raise KeyError(name)
    customers, ins = {}, []

    def client(num, nm):
        num = str(num or "").strip() or "?"
        if not customers.get(num):
            customers[num] = str(nm or "").strip()
        return num
    instructions = m.get("instructions") or {i["iid"]: i for i in plan.get("cases") or []}
    for iid, i in instructions.items():
        day, t = day_time(i.get("received_date"))
        ins.append({"id": iid, "cust": client(i.get("client_number"), i.get("client_name")),
                    "acc": i.get("client_account_number") or i.get("account", ""),
                    "sub": i.get("sub_worktype") or i.get("sub_worktype_csv") or "No Sub Worktype",
                    "day": day, "t": t, "status": i.get("status", "")})
    known = {x["id"] for x in ins}
    for s in plan.get("skipped") or []:
        if str(s.get("status", "")).strip().casefold() == "voided" and s.get("iid") and s["iid"] not in known:
            day, t = day_time(s.get("received_date"))
            ins.append({"id": s["iid"], "cust": client(s.get("client_number"), s.get("client_name")),
                        "acc": s.get("account", ""), "sub": s.get("sub_worktype_csv") or "No Sub Worktype",
                        "day": day, "t": t, "voided": True})
            known.add(s["iid"])
    docs = []
    for did, d in timeline_documents(m).items():
        refs = [x for x in d.get("in_instructions") or [] if x.get("instruction_id") in known]
        if not refs:
            continue
        file_name = next((x.get("file_name") for x in refs if x.get("file_name")), "")
        day, t = day_time(d.get("date_created") or d.get("date_created_raw"))
        docs.append({"id": did, "kind": doc_kind(file_name or d.get("document_name", "")),
                     "name": d.get("document_name") or file_name or did, "type": d.get("type", ""), "day": day, "t": t,
                     "unidentified": bool(d.get("unidentified")),
                     "in": [x["instruction_id"] for x in refs],
                     "references": {x["instruction_id"]: {"by": ORIGIN_BY.get(x.get("origin"), "unknown"),
                                    "preview": preview_name(x.get("file_name"))} for x in refs}})
    return {"run": paths.run.name, "label": run_label(paths.run.name), "customers": customers,
            "instructions": ins, "documents": docs, "hasMap": bool(m)}


# Find the saved document that belongs to the chosen customer and map entry.
def doc_file(c, name: str, did: str, customer: str) -> Path:
    """One document's saved file, for its preview: found through the run's document map (never a path from the page),
    in the case folder of an instruction that has it, and only inside CASES_ROOT."""
    m = P.read_json(runs_root(c) / safe_name(name) / DM.MAP_FILE) or {}
    root = Path(c.cases_root)
    real_root = root.resolve()
    for ref in timeline_documents(m).get(did, {}).get("in_instructions") or []:
        inst = (m.get("instructions") or {}).get(ref.get("instruction_id")) or {}
        if (str(inst.get("client_number") or "").strip() or "?") != customer:
            continue
        folder, file_name = inst.get("case_folder"), ref.get("file_name")
        if not case_path_part(folder) or not preview_name(file_name):
            continue
        for relative in (Path(folder, file_name), Path(".work", folder, file_name)):
            path = root / relative
            try:
                if path.is_file() and path.resolve(strict=True) == real_root / relative:
                    return path
            except (OSError, RuntimeError):
                continue
    raise ValueError("no file to show for that document")


# ---------------------------------------------------------------------------------------------- the API

# The exact settings file in use elsewhere, dropped on the Settings page: only the settings this tool knows are kept
# (git-ignored sender_config.json beside Run.cmd); nothing from it is sent back except the system names.
def save_settings(body) -> dict:
    if not isinstance(body, dict) or not body:
        raise ValueError("that is not a settings file (a JSON object is expected)")
    known = {k: v for k, v in body.items() if k in sender.DEFAULTS or k in sender.REQUIRED}
    if not known:
        raise ValueError("that file has none of the settings these tools use")
    sender.save_config(types.SimpleNamespace(**known))
    return {"saved": len(known), "ignored": len(body) - len(known),
            "names": DL.default_names(sender.load_config(required=False))}


# The Settings screen's form: every setting setup asks, read and saved here (test and live).
FORM_KEYS = [k for k in [*sender.REQUIRED, *sender.DEFAULTS] if k != "last_csv_path"]


def settings_view() -> dict:
    """Every setting's current value for the form.  A secret is never sent back: only whether it is set."""
    c = sender.load_config(required=False)
    exists = sender.config_path().exists()
    values = {k: ("" if k in sender.SECRET_KEYS else getattr(c, k, "")) for k in FORM_KEYS}
    return {"values": values, "secrets": {k: bool(getattr(c, k, "")) for k in sender.SECRET_KEYS},
            "problems": sender.validate_config(c)[1] if exists else [], "configured": exists}


def form_value(key: str, value):
    """A form answer in the setting's own type (as setup stores it)."""
    default = sender.DEFAULTS.get(key, "")
    if isinstance(default, bool):
        return bool(value)
    if isinstance(default, int):
        text = str(value).strip()
        try:
            return float(text) if "." in text else int(text)
        except ValueError:
            raise ValueError(f"{key} must be a number") from None
    if isinstance(default, list):
        items = value if isinstance(value, list) else str(value).splitlines()
        return [str(x).strip() for x in items if str(x).strip()]
    if isinstance(default, dict):                   # the nine account-detail pages
        value = value if isinstance(value, dict) else {}
        return {name: str(value.get(name) or "").strip() for name in sender.DETAIL_SECTIONS}
    text = str(value if value is not None else "").strip()
    return sender.clean_path(text) if key in sender.PATH_KEYS else text


def save_settings_form(body) -> dict:
    """Saved only if the change brings no NEW problem (setup's own checks); problems already there before stay listed
    but never block, so e.g. the names can be changed while a folder is still missing.  An empty secret keeps it."""
    values = body.get("values") if isinstance(body, dict) else None
    if not isinstance(values, dict):
        raise ValueError("no settings were sent")
    cur = sender.load_config(required=False)
    exists = sender.config_path().exists()
    new = dict(vars(cur))
    for key, value in values.items():
        if key not in FORM_KEYS or (key in sender.SECRET_KEYS and not str(value or "").strip()):
            continue
        new[key] = form_value(key, value)
    before = set(sender.validate_config(cur)[1]) if exists else set()
    after = sender.validate_config(types.SimpleNamespace(**new))[1]
    fresh = [p for p in after if p not in before]
    if fresh:
        raise ValueError("Not saved - please fix: " + "; ".join(fresh))
    sender.save_config(types.SimpleNamespace(**new))
    return {"ok": True, "problems": after, "names": DL.default_names(sender.load_config(required=False))}


# Answer requests from the app for settings, run progress, maps and available files.
def api_get(route: str, q: dict):
    if route == "env":                              # the system names too: every module, test and live, shows them
        return {"names": DL.default_names(sender.load_config(required=False)),
                "configured": sender.config_path().exists()}
    if route == "settings":                         # the Settings form (works before any setup)
        return settings_view()
    c = cfg()
    arg = lambda k: (q.get(k) or [""])[0]
    if route == "qc-bar/status":
        return qc_bar_status(c)
    if route == "explore/extracted":                # the assistant's Extract all cases, for the paste boxes
        return qb().extracted_csv(qb().bar_folder(c))
    if route == "snapshot/test":                    # the Snapshot screen: the test's progress, then its snapshot
        return snapshot_test_view(c)
    if route == "assistant/cases":                  # the Assistant screen: your cases, each with its verdict
        return {"cases": assistant_cases(c)}
    if route == "assistant/case":                   # one case: everything, with its snapshot and prepared files
        return assistant_case(c, arg("id"))
    if route == "overview":
        folder = reports_folder(c)
        reports = sorted(({"name": n, "mtime": t} for n, t in names_in(folder).items()
                          if is_bam_report(n)), key=lambda r: (-r["mtime"], r["name"].casefold()))
        names = DL.default_names(c)
        return {"names": names, "reportsFolder": str(folder), "reports": reports,
                "mc": {"combined": bool(c.mission_control_url),
                       "convert": bool(getattr(c, "mission_control_convert_url", "")),
                       "review": bool(getattr(c, "mission_control_review_url", ""))},
                "runs": runs(c, 12), "job": JOB.view(10 ** 9) if JOB else None}
    if route == "live":
        job = JOB
        if job is None:
            return {"job": None}
        view = job.view(int(arg("since") or 0))
        run = job.run_dir
        return {"job": view, "runView": run_view(c, run) if run and (run / "plan.json").is_file() else None}
    if route == "run":
        return run_view(c, runs_root(c) / safe_name(arg("name")))
    if route == "runs":
        return runs(c)
    if route == "map":
        m = P.read_json(runs_root(c) / safe_name(arg("run")) / "relationship_map.json")
        return m or {"customers": [], "instructions": {}, "summary": {}}
    if route == "timeline":
        return timeline(c, arg("run"))
    if route == "report":
        paths = P.Paths(c.runtime_root, c.cases_root, runs_root(c) / safe_name(arg("run")))
        plan = P.read_json(paths.plan) or {"cases": [], "skipped": []}
        rows = P.daily_report(paths, plan, P.Control(paths))
        for r in rows:
            r["needsYou"] = P.needs_you(r)
        return {"rows": rows, "workload": P.workload_line(rows), "bam": plan.get("bam", ""),
                "label": run_label(paths.run.name)}
    if route == "mc/runs":
        return mc_runs(c)
    if route == "mc/workbooks":
        return workbook_files(c)
    if route == "clean":
        from run_pipeline import clean_summary, clean_targets
        return clean_summary(c, clean_targets(c))
    if route == "mc/run":
        return mc_view(c, safe_name(arg("name")))
    if route == "mc/result":
        MC = mc()
        r = P.read_json(MC.outbox(c, safe_name(arg("run"))) / MC.RESULTS / f"{safe_name(arg('gid'))}.json") or {}
        r.pop("run", None)
        return r
    raise UnknownRoute(route)


# Handle app actions such as starting a run, uploading a report or answering a question.
def api_post(route: str, body: dict, raw: bytes, headers):
    if route == "explore/bam":                      # Population module: read a dropped BAM report in memory, never saved
        rows = BAM.read_sheet(io.BytesIO(raw))      # (before the settings: this module works without the review's setup)
        if len(rows) < BAM.HEADER_ROW:
            raise ValueError(f"the report's headers must be in row {BAM.HEADER_ROW}")
        headers = [BAM.as_text(h) for h in rows[BAM.HEADER_ROW - 1]]
        return {"headers": headers, "rows": [[BAM.as_date_text(v) for v in r] for r in rows[BAM.HEADER_ROW:]
                                             if any(BAM.as_text(v) for v in r)]}
    if route == "settings":                         # a dropped sender_config.json becomes this folder's settings (test or live)
        return save_settings(body)
    if route == "settings/form":                    # the Settings screen's form (replaces the console setup)
        return save_settings_form(body)
    c = cfg()
    if route == "snapshot/test":                    # the Snapshot screen: one account through Part 2
        return start_snapshot_test(c, body)
    if route == "assistant/ended":                  # Case ended on the app's case page: the assistant does it (it owns My cases)
        if not qc_bar_status(c)["running"]:
            raise ValueError("the assistant is not running - start the app again (Run.cmd ui)")
        P.write_json(qb().bar_folder(c) / "asks" / f"{uuid.uuid4().hex}.json", {"action": "ended", "id": str(body.get("id") or "")})
        return {"ok": True}
    if route == "snapshot/test/resume":             # signed in to System 2 again: carry on
        st = P.read_json(snapshot_state(c), {}) or {}
        if st.get("state") == "paused" and st.get("runDir") and st.get("seq"):
            P.Control(P.Paths(c.runtime_root, c.cases_root, st["runDir"])).resume(st["seq"])
        return {"ok": True}
    if route == "upload":
        name = Path(unquote(headers.get("X-Name", ""))).name
        if not case_path_part(name) or not is_bam_report(name) or not raw.startswith(b"PK"):
            raise ValueError("choose a .xlsx report starting with BAM or BAMInstances")
        folder = reports_folder(c)
        folder.mkdir(parents=True, exist_ok=True)
        target, n = folder / name, 2
        while target.exists():
            target, n = folder / f"{Path(name).stem} ({n}).xlsx", n + 1
        tmp = folder / f".{target.name}.part"
        tmp.write_bytes(raw)
        os.replace(tmp, target)
        return {"name": target.name}
    if route == "inspect":
        cases, excluded, warnings = report_rows(report_path(c, body.get("report")))
        return {"cases": len(cases), "excluded": [{"row": e.get("row_number"), "iid": e.get("iid"), "reason": e["reason"]}
                                                  for e in excluded],
                "warnings": warnings, "lists": lists_of(cases), "sample": [case_row(x) for x in cases[:300]]}
    if route == "scope":
        cases, excluded, _ = report_rows(report_path(c, body.get("report")))
        scope = RS.from_text(str(body.get("scope") or "all"), cases, excluded)
        systems = P.MODES.get(body.get("mode") or "full", "123")
        done = DL.DoneLog(c.runtime_root, "ui").done_before([x["iid"] for x in scope.cases],
                                                            [f"system{s}" for s in systems])
        return {"count": len(scope.cases), "label": scope.label, "notes": scope.notes, "done": len(done),
                "cases": [case_row(x) for x in scope.cases[:300]]}
    if route == "start":
        mode = body.get("mode")
        if mode not in RUN_MODES:
            raise ValueError("unknown run type")
        report = report_path(c, body.get("report"))
        scope = str(body.get("scope") or "all")
        cases, excluded, _ = report_rows(report)
        RS.from_text(scope, cases, excluded)            # a bad choice is refused here, before anything starts
        # Pass the screen's choices to the same coordinator the text menu uses.
        cmd = [sys.executable, "-B", "-E", "-s", str(RUN_SCRIPT), "run", "--mode", mode, "--report", str(report),
               "--scope", scope, "--again", "no" if body.get("again") == "skip" else "yes"]
        if body.get("deletePrevious"):
            if body.get("again") != "again" or body.get("confirmation") != "DELETE":
                raise ValueError("choose Run them all again and type DELETE to confirm")
            cmd += ["--previous-files", "delete"]
        if mode == "full":
            cmd += ["--send-too", "yes" if body.get("sendToo") else "no"]
        paths = P.Paths.new_run(c.runtime_root, c.cases_root)
        start_job("run", cmd, body.get("label") or mode, config=c, run_dir=paths.run)
        stop_qc_bar(c)                                  # a review run drives System 1 itself: the side bar steps aside
        return {"ok": True}
    if route == "clean":
        if body.get("confirmation") != "CLEAN":
            raise ValueError("type CLEAN to confirm")
        job = start_job("clean", [sys.executable, "-B", "-E", "-s", str(RUN_SCRIPT), "clean", "--confirm-clean", "CLEAN"],
                        "Clear all")
        return {"job": job.id}
    if route == "send":
        MC = mc()
        name = safe_name(body.get("run"))
        out = MC.outbox(c, name)
        have = {f.stem for f in MC.bundle_files(out)}
        groups = [safe_name(g) for g in body.get("groups") or []]
        if not groups or not set(groups) <= have:
            raise ValueError("choose at least one bundle of this run")
        start_job("send", [sys.executable, "-B", "-E", "-s", str(MISSION_SCRIPT), "send", "--run", name,
                           "--groups", ",".join(groups)], f"Mission Control - {run_label(name)}", groups,
                  config=c, run_dir=runs_root(c) / name)
        return {"ok": True}
    if route == "mc/open-workbook":
        path = selected_workbook(c, run=body.get("run"), file=body.get("file"))
        if path is None:
            raise ValueError("there is no results file for this run yet")
        if os.name != "nt":
            raise ValueError("opening Excel works on Windows only - use Download")
        os.startfile(str(path))                         # noqa: S606 - this computer's own Excel, the user's click
        return {"ok": True}
    if route == "answer":
        with JOB_LOCK:
            if JOB is None or JOB.code() is not None or JOB.stop_requested or JOB.id != body.get("job"):
                raise ValueError("nothing is waiting for an answer from this job")
            JOB.answer(str(body.get("text") or ""))
        return {"ok": True}
    if route == "stop":
        with JOB_LOCK:
            if JOB is None or JOB.kind == "clean" or JOB.code() is not None or JOB.id != body.get("job"):
                raise ValueError("this job is no longer running")
            JOB.stop(c)
        return {"ok": True}
    raise UnknownRoute(route)


# Receive requests from the window and decide what page or reply to send back.
class Handler(BaseHTTPRequestHandler):
    server_version = "CCLA-AI"

    def log_message(self, *_):                      # quiet console: the window shows only what matters
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in HOSTS

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"), "application/json")

    def _api(self, fn, *args):
        try:
            self._json(200, fn(*args))
        except UnknownRoute:
            self._json(404, {"error": RESTART})
        except KeyError:
            self._json(404, {"error": "not found"})
        except (ValueError, RuntimeError, P.CsvError, RS.ScopeError, sender.SenderError, BAM.ReportError) as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:                    # noqa: BLE001 - shown on the page, never crashes the server
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        url = urlsplit(self.path)
        if url.path == "/api/mc/workbook":
            try:
                q = parse_qs(url.query, keep_blank_values=True)
                path = selected_workbook(cfg(), run=q.get("run", [None])[0], file=q.get("file", [None])[0])
                body = path.read_bytes() if path else None
            except (ValueError, OSError, sender.SenderError):
                body = None
            if body is None:
                return self._send(404, b"No results file for this run yet.", "text/plain")
            self.send_response(200)
            self.send_header("Content-Type", EXCEL_WORKBOOK_TYPES[path.suffix.lower()])
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(path.name, safe=""))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if url.path == "/api/doc":                    # a document's file, shown beside the documents map
            if (self.headers.get("Sec-Fetch-Site") or "same-origin") not in ("same-origin", "none"):
                return self._send(403, b"forbidden", "text/plain")   # only this window's own page may show it
            q = parse_qs(url.query)
            try:
                path = doc_file(cfg(), (q.get("run") or [""])[0], (q.get("doc") or [""])[0], (q.get("customer") or [""])[0])
                with path.open("rb") as file:
                    if os.fstat(file.fileno()).st_size > PREVIEW_MAX:
                        raise ValueError("too big to show")
                    body = file.read(PREVIEW_MAX + 1)
                if len(body) > PREVIEW_MAX:
                    raise ValueError("too big to show")
                if path.suffix.lower() == ".pdf" and not body.startswith(b"%PDF-"):
                    raise ValueError("invalid PDF")
            except (ValueError, OSError, sender.SenderError):
                return self._send(404, b"No file to show for that document.", "text/plain")
            self.send_response(200)
            self.send_header("Content-Type", PREVIEW_TYPES[path.suffix.lower()])
            self.send_header("Content-Disposition", "inline")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            return self.wfile.write(body)
        if url.path.startswith("/api/"):
            return self._api(api_get, url.path[5:], parse_qs(url.query))
        rel = unquote(url.path).lstrip("/") or "index.html"
        path = STATIC.joinpath(*[p for p in rel.split("/") if p not in ("", ".", "..")])
        if path.is_dir():
            path = path / "index.html"
        if not path.is_file():
            path = STATIC / "index.html"
        try:
            body = path.read_bytes()
        except OSError:
            return self._send(404, b"The UI files are missing (ui/static).", "text/plain")
        self._send(200, body, mimetypes.guess_type(path.name)[0] or "application/octet-stream")

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-CCLA") != "1":
            return self._send(403, b"forbidden", "text/plain")
        size = int(self.headers.get("Content-Length") or 0)
        if size > UPLOAD_MAX:
            return self._json(413, {"error": "that file is too big"})
        raw = self.rfile.read(size) if size else b""
        route = urlsplit(self.path).path[5:]
        body = {}
        if route not in ("upload", "explore/bam") and raw:
            try:
                body = json.loads(raw.decode("utf-8"))
            except ValueError:
                return self._json(400, {"error": "not JSON"})
        if route == "explore/xlsx":                 # the page's table as a small .xlsx download
            headers = [str(h) for h in body.get("headers") or []]
            sheet = XW.Sheet("Sheet1", [18] * len(headers))
            sheet.add(headers, bold=True)
            for row in body.get("rows") or []:
                sheet.add(row)
            return self._send(200, XW.workbook_bytes([sheet]), EXCEL_WORKBOOK_TYPES[".xlsx"])
        self._api(api_post, route, body, raw, self.headers)


# Set up the local listener that serves the app on this computer.
class Server(ThreadingHTTPServer):
    """One window per port.  The stdlib default (SO_REUSEADDR) lets a SECOND server bind a port on Windows that is
    already in use - the browser then talks to whichever answers (an older window, an older run).  Exclusive here,
    so a busy port is skipped and the next one is used."""
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


# Open an available local address and start serving the app and its requests.
def serve(port: int | None = None, open_browser: bool = True):
    for p in ([port] if port else PORTS):
        try:
            httpd = Server(("127.0.0.1", p), Handler)
            break
        except OSError:
            continue
    else:
        print("No free port for the UI (8765-8775). Close the other window that uses it, then try again.")
        return 2
    global APP_URL
    url = APP_URL = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"CCLA AI - Statics Daily Oversight is open at {url}\nKeep this window open while you use it: closing it "
          "closes the UI and ends a run it started.", flush=True)
    if open_browser:                                # all side by side: the page is served at once, Edge opens (the app +
        threading.Thread(target=open_app, args=(url,), daemon=True).start()   # System 1 + System 2 tabs) while the
        threading.Thread(target=keep_qc_bar, daemon=True).start()            # assistant starts and waits for it
        threading.Thread(target=draw_panel_early, daemon=True).start()       # its panel shows on System 1 at once
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if open_browser:                            # the assistant lives as long as the app
            try:
                stop_qc_bar(sender.load_config())
            except Exception:                       # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    sys.exit(serve(int(os.environ["CCLA_UI_PORT"]) if os.environ.get("CCLA_UI_PORT") else None,
                   open_browser="--no-browser" not in sys.argv))
