#!/usr/bin/env python3
"""THE ASSISTANT - a side bar on every System 1 queue page (user, 2026-12-11).  Started by the app (Run.cmd ui) and kept
running while the app is open.

Joins the systems Edge (opening it like the menu does) and draws a retractable panel on every page whose address starts
like system1_url.  What it does, each only when YOU press its button:
  - Extract all cases: reads every case the System 1 queue shows with its filters now (the user's bookmarklet, run in
    short steps as Part 1 drives System 1, because System 1 can rebuild its page while it pages).  Each extraction
    replaces its own category (Statics / Repurchase / Purchase / Transfer; no filter = all of them); a new day starts
    empty.  The app's Explore queues fills its paste boxes from it.
  - All good Repo / All good Purchase: the user's userscripts, unchanged (qc_allgood.js).
  - Assign to me: the ticked dealing cases become yours (My cases) and their System 2 snapshots start in the background
    (a normal Part 2 run); signed out of System 2 = they wait and start once you are signed in.
  - Fill capture: fills System 1's Capture section from the case's System 2 snapshot only - Customer ID from the account
    summary's "Company Details", Instrument (fund) and Account Code from its "Account header".
  - Case ended: the case leaves My cases for today's ended-cases table (Account Number, Worktype, Completed = your name,
    Referred = No, Status = End), copied to Excel a few at a time.
Everything is kept per Windows user under RUNTIME_ROOT\\qc-bar\\<user> (several people use the same folder on S:).
Every 3 s it looks at every tab and draws the panel again where a page lost it.  What it saw goes to the app
(state.json) and, redacted, to the reviewing Copilot (logs\\qc-bar-report-<time>.txt).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import run_pipeline as RP                          # noqa: E402  the menu's Edge opener and part starter
from run_pipeline import P, sender                 # noqa: E402
import qc_prepare as QP                            # noqa: E402  Prepare all instructions (Part 1's System 1 steps)
import qc_checks as QC                             # noqa: E402  automatic checks from the snapshot + "Needs you"
import studio_visual_cursor as VC                  # noqa: E402  the purple pointer's clean-up script
import notify as N                                 # noqa: E402
from notify import notify                          # noqa: E402  Windows notifications (never take focus; a click opens the app)

BAR_JS = (HERE / "qc_bar.js").read_text("utf-8")
ALLGOOD_JS = (HERE / "qc_allgood.js").read_text("utf-8")
EXTRACT_JS = (HERE / "qc_extract.js").read_text("utf-8")
BRAND = HERE.parent / "ui" / "static" / "brand"     # the app's own CCLA and FNZ logos
APP = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--app=")]   # the app's own address, opened in the same Edge
APP_PID = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--app-pid=")]   # the app (Run.cmd ui) that started it
CHECK_SECONDS = 120                                # Part 2's sign-in check should answer by then
MC_RETRY_SECONDS = 60                              # Mission Control: the one automatic retry waits this long
LOOK_SECONDS = 3                                   # how often every tab is looked at
SIGNIN_FIRST, SIGNIN_EVERY = 10, 60                # System 2 sign-in: first look 10 s after the start, then every minute
VERSION = __import__("hashlib").sha1((BAR_JS + ALLGOOD_JS).encode("utf-8")).hexdigest()[:10]   # a page with an older panel gets this one
HAS_BAR = "() => (document.getElementById('ccla-qc-bar') || {dataset: {}}).dataset.v === " + json.dumps(VERSION)
ASK = "__ccla_qc__:"                               # the panel's requests arrive as console.debug lines starting so
ANSWER = "([id, r]) => window.__cclaQcAnswer && window.__cclaQcAnswer(id, r)"
DEALING = ("REPURCHASE", "PURCHASE", "TRANSFER")
SLOTS = ("statics",) + DEALING
USER = re.sub(r"[^A-Za-z0-9._-]", "_", os.environ.get("USERNAME") or os.environ.get("USER") or "user")


def bar_folder(cfg) -> Path:
    """This person's assistant data (several people start the app from the same folder on S:)."""
    return Path(cfg.runtime_root) / "qc-bar" / USER


def snapshot_file(cfg, case: dict) -> Path | None:
    """The case's System 2 snapshot.  The path kept on the case can go away: a later Part 2 run of the same account sets
    an earlier file aside (.incomplete.json) and the Snapshot test renames it (.replaced-*) - then the account's newest
    complete snapshot is used (the app showed 'No snapshot yet' for a case whose snapshot was there)."""
    kept = Path(case.get("snapshot") or "")
    if case.get("snapshot") and kept.is_file():
        return kept
    account = P.norm_account(case.get("account", ""))
    return P.Paths(cfg.runtime_root, cfg.cases_root).latest_snapshot(account) if account else None


def plan_for(rows: list) -> dict:
    """A Part 2 plan for the cases: one per account; the row carries the Client Number for the customer page."""
    cases, seen = [], set()
    for r in rows:
        account = P.norm_account(r.get("account", ""))
        if not account or account in seen:
            continue
        seen.add(account)
        cases.append({"iid": str(r.get("id", "")), "account": account, "client_number": str(r.get("client", "")),
                      "status": "", "sub_worktype_csv": "", "received_date": "", "row_number": len(cases) + 1,
                      "needs": "download",
                      "row": {"Instruction ID": str(r.get("id", "")), "Client Account Number": account,
                              "Client Number": str(r.get("client", "")), "Client Name": str(r.get("name", "")),
                              "Type": str(r.get("type", "")), "Fund Name": str(r.get("fund", ""))}})
    return {"mode": "s2", "source": "assistant (Assign to me)", "day": P.today(), "cases": cases, "skipped": []}


def start_of(system1_url: str) -> str:
    """Where the bar shows (user, 2026-12-11): every page whose address starts like system1_url from sender_config.json -
    its address up to the last "/" (the inbox page's folder, as Part 1's in_app), query and #part left out."""
    u = urlparse(system1_url or "")
    return f"{u.scheme}://{u.netloc}{u.path.rsplit('/', 1)[0]}/" if u.netloc else ""


def svg_tree(path: Path, prefix: str):
    """A logo as [tag, attributes, children] - the panel builds it element by element (no HTML parsing on the page).
    Its ids get a prefix, so the two logos' clip paths never clash."""
    fix = lambda v: re.sub(r"url\(#([^)]+)\)", lambda m: f"url(#{prefix}{m.group(1)})", v)
    def walk(e):
        attrs = {}
        for k, v in e.attrib.items():
            k = k.split("}", 1)[-1]
            if k in ("width", "height") and e is root:
                continue                            # sized by the panel's style
            attrs[k] = prefix + v if k == "id" else "#" + prefix + v[1:] if k == "href" and v.startswith("#") else fix(v)
        return [e.tag.split("}", 1)[-1], attrs, [walk(c) for c in e if isinstance(c.tag, str)]]
    root = ET.parse(path).getroot()
    return walk(root)


NAMES = {"system1": "System 1", "system2": "System 2"}   # your names (Settings), set by main_async
LOGOS = {}


def script_for(origin: str, anywhere: bool = False) -> str:
    """The panel script; `anywhere` = draw it on this page even though it is not System 1 (System 1 is in its frame)."""
    if not LOGOS:
        try:
            LOGOS.update(ccla=svg_tree(BRAND / "ccla.svg", "c-"), fnz=svg_tree(BRAND / "fnz.svg", "f-"))
        except (OSError, ET.ParseError):
            LOGOS.update(ccla=["g", {}, []], fnz=["g", {}, []])
    return (BAR_JS.replace("/*__ALLGOOD__*/", ALLGOOD_JS).replace("__ORIGIN__", json.dumps(origin))
            .replace("__ANYWHERE__", "true" if anywhere else "false").replace("__LOGOS__", json.dumps(LOGOS))
            .replace("__VERSION__", json.dumps(VERSION))
            .replace("__SYSTEM2__", json.dumps(NAMES["system2"])).replace("__SYSTEM1__", json.dumps(NAMES["system1"])))


def draw_early(cfg, ready, seconds: float = 180, every: float = 0.5) -> int:
    """The panel on every System 1 tab at once - drawn by the app over Edge's own debugging port (no Playwright),
    while the assistant is still starting (loading it and joining Edge takes a while on the VDI - user, 2026-12-12).
    The panel waits for the assistant's answers; once it is ready (ready() True) it draws the panel itself.
    -> how many times a panel was drawn."""
    port, origin = int(cfg.systems_cdp_port), start_of(getattr(cfg, "system1_url", ""))
    if not origin:
        return 0
    NAMES.update(system1=getattr(cfg, "system1_name", "") or "System 1", system2=getattr(cfg, "system2_name", "") or "System 2")
    script, drawn, end = None, 0, time.monotonic() + seconds
    while time.monotonic() < end and not ready():
        for tab in sender.cdp_http(port, "/json/list") or []:
            if tab.get("type") != "page" or not str(tab.get("url") or "").startswith(origin):
                continue
            ws = str(tab.get("webSocketDebuggerUrl") or "")
            if ws and sender.cdp_page_eval(ws, port, "(" + HAS_BAR + ")()") is False:
                script = script or script_for(origin)
                sender.cdp_page_eval(ws, port, script, 5)
                drawn += 1
        time.sleep(every)
    return drawn


# ---------------------------------------------------------------------------------------------- extracted cases

def qm():
    """qc_mission (the statics' Mission Control code), loaded only when first needed: the assistant starts faster."""
    import qc_mission
    return qc_mission


def bar_row(r: dict) -> dict:
    """One extracted case (the bookmarklet's columns) as the assistant shows it."""
    g = lambda k: str(r.get(k) or "").strip()
    return {"id": g("Instruction ID"), "stage": g("Stage"), "assigned": g("Assigned_to"), "type": g("Type"),
            "account": g("Account Number"), "client": g("Client Number"), "name": g("Client Name"), "sub": g("Sub WorkType"),
            "fund": g("Fund Name"), "amount": g("Amount"), "created": g("Creation Date"), "received": g("Received Date")}


def slot_of(r: dict) -> str:
    t = str(r.get("Type") or "").strip().upper()
    return t if t in DEALING else "statics"


def read_extraction(folder: Path) -> dict:
    """Today's extracted cases by category (a new day starts empty - yesterday's queue never mixes with today's)."""
    x = P.read_json(folder / "extracted.json", {}) or {}
    if x.get("day") != P.today():
        return {"day": P.today(), "at": "", "slots": {s: [] for s in SLOTS}}
    return x


def keep_extraction(folder: Path, rows: list) -> str:
    """Each extraction replaces its own category; one holding several (System 1 without a filter) replaces them all.
    -> which categories it held, in words."""
    store = read_extraction(folder)
    kinds = {slot_of(r) for r in rows}
    if not rows:
        return "nothing"
    for s in (SLOTS if len(kinds) > 1 else kinds):
        store["slots"][s] = [r for r in rows if slot_of(r) == s]
    store["at"] = P.now()
    P.write_json(folder / "extracted.json", store)
    return "every category" if len(kinds) > 1 else ("Statics" if "statics" in kinds else next(iter(kinds)).title() + "s")


def extracted_csv(folder: Path) -> dict:
    """For the app's paste boxes: each category as the bookmarklet's CSV (the app reads it as if it were pasted)."""
    store = read_extraction(folder)
    head = ["Stage", "Assigned_to", "Type", "Account Number", "Client Number", "Received Date", "Due Date", "Pended Until",
            "Creation Date", "Amount", "Instruction ID", "Fund Name", "Client Name", "Sub WorkType"]
    csv = lambda rows: "\n".join([",".join(head)] + [",".join('"' + str(r.get(h) or "").replace('"', '""') + '"' for h in head)
                                                    for r in rows]) if rows else ""
    return {"at": store["at"], "statics": csv(store["slots"]["statics"]), "dealing": [csv(store["slots"][s]) for s in DEALING]}


# ---------------------------------------------------------------------------------------------- capture from System 2

def norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def values_of(v) -> list:
    """The text(s) of one snapshot value: a page's {value, links} or plain text; several links = several values."""
    if isinstance(v, dict):
        links = [str(x.get("text") or "").strip() for x in v.get("links") or [] if str(x.get("text") or "").strip()]
        if len(links) > 1:
            return links
        text = str(v.get("value") or "").strip()
        return [text] if text else links
    return [str(v).strip()] if isinstance(v, str) and str(v).strip() else []


def find_label(obj, label: str) -> list:
    """The first value under `label` at any depth of one snapshot part (fields, tables, rows)."""
    want = norm(label)
    if isinstance(obj, dict):
        for k, v in obj.items():
            if norm(k) == want and values_of(v):
                return values_of(v)
        for v in obj.values():
            if (got := find_label(v, label)):
                return got
    elif isinstance(obj, list):
        for v in obj:
            if (got := find_label(v, label)):
                return got
    return []


def capture_of(snapshot: Path) -> tuple:
    """The three Capture values, from System 2 only (user, 2026-12-11): Customer ID in the account summary's "Company
    Details", Instrument (the fund) and Account Code in its "Account header".  -> (values, reason when missing)."""
    try:
        sections = json.loads(snapshot.read_text("utf-8"))["Account Summary"]["sections"]
    except (OSError, ValueError, KeyError, TypeError):
        return None, "its snapshot could not be read"
    header, company = sections.get("Account header") or {}, sections.get("Company Details")
    customer = find_label(company, "Customer ID") if company is not None else []
    funds, account = find_label(header, "Instrument"), find_label(header, "Account Code")
    missing = [n for n, v in (("Customer ID (Company Details)", customer), ("Instrument (Account header)", funds),
                              ("Account Code (Account header)", account)) if not v]
    if missing:
        return None, f"not in its {NAMES['system2']} snapshot: " + ", ".join(missing)
    return {"customer": customer[0], "account": account[0], "fund": funds[0], "funds": funds}, ""


# ---------------------------------------------------------------------------------------------- the report

class Report:
    """What the bar saw, for the app (state.json, counts only) and for the reviewing Copilot (a redacted .txt):
    hosts become "host A (System 1 in setup)", "host B" ...; no address, ID, account or name is ever written."""

    def __init__(self, cfg, s1_host: str):
        self.state_file = bar_folder(cfg) / "state.json"
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        logs = Path(cfg.runtime_root) / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        self.file = logs / f"qc-bar-report-{datetime.now():%Y%m%d-%H%M%S}.txt"
        self.red = sender.Redactor()
        self.hosts = {}
        if s1_host:
            self.hosts[s1_host] = "host A (the System 1 address in setup)"
            self.red.add(s1_host, "host A")
        self.state = {"state": "starting", "step": "", "problem": "", "tabs": {}, "report": self.file.name}
        self.last_tabs = None
        self.write(P.REVIEWER_NOTE + "\n\n"
                   "SYSTEM 1 ASSISTANT (SIDE BAR) - DIAGNOSTIC REPORT\n"
                   "What should happen: the app starts this program; it joins the 'systems Edge' (the Edge window the tool\n"
                   "opens, debugging port from setup) and draws a panel on the right of every tab whose address starts like\n"
                   "system1_url in the settings (its address up to the last '/').\n"
                   "Every 3 s it looks at every tab again and re-draws the panel where it is missing.  The panel exists ONLY\n"
                   "in the systems Edge window - not in any other Edge window.\n"
                   "Below: each step with the time, then every change in what the tabs looked like.\n")

    def host(self, url: str) -> str:
        h = urlparse(url or "").netloc.lower()
        if not h:
            return "no web address (" + (urlparse(url or "").scheme or "blank") + ")"
        if h not in self.hosts:
            self.hosts[h] = f"host {chr(ord('A') + len(self.hosts))}"
            self.red.add(h, self.hosts[h])
        return self.hosts[h]

    def write(self, text: str) -> None:
        with open(self.file, "a", encoding="utf-8") as fh:
            fh.write(self.clean(text) + "\n")

    def clean(self, text: str) -> str:
        """Whole web addresses go first (before a host inside one is renamed), then hosts, paths and IDs."""
        return self.red(re.sub(r"\b[a-z][a-z0-9+.-]*://\S+", "<web address>", str(text), flags=re.I))

    def step(self, text: str, state: str | None = None, problem: str = "") -> None:
        self.state.update(step=self.clean(text), **({"state": state} if state else {}), **({"problem": self.clean(problem)} if problem else {}))
        self.write(f"{datetime.now():%H:%M:%S}  {text}" + (f"  PROBLEM: {problem}" if problem else ""))
        self.save()

    def tabs(self, rows: list) -> None:
        counts = {"tabs": len(rows), "system1": sum(r["system1"] for r in rows), "withBar": sum(r["bar"] for r in rows)}
        self.state["tabs"] = counts
        if rows != self.last_tabs:                  # only changes are written
            self.last_tabs = rows
            self.write(f"{datetime.now():%H:%M:%S}  TABS: {counts['tabs']} open, {counts['system1']} on System 1, "
                       f"{counts['withBar']} showing the panel")
            for n, r in enumerate(rows, 1):
                self.write(f"    tab {n}: {r['host']}; System 1 page: {'yes' if r['system1'] else 'no'}"
                           f"{'; System 1 inside a frame of this page' if r['framed'] else ''}"
                           f"; panel shown: {'yes' if r['bar'] else 'no'}"
                           + (f"; {r['note']}" if r['note'] else ""))
        self.save()

    def save(self) -> None:
        try:
            owner = (self.state_file.parent / "owner").read_text("utf-8").strip()
        except OSError:
            owner = ""
        if owner and owner != OWNER:                # a newer side bar took over: its status is the one shown
            return
        try:
            P.write_json(self.state_file, {**self.state, "at": P.now()})
        except Exception:
            pass


# ---------------------------------------------------------------------------------------------- the panel's requests

class Bar:
    """What the panel asks for (through the page binding), My cases and their System 2 snapshots (one run at a time)."""

    def __init__(self, cfg, rt, report: Report | None = None):
        self.cfg, self.rt, self.report = cfg, rt, report
        self.folder = bar_folder(cfg)
        self.status = {"state": "idle", "text": ""}  # the System 2 run going now (shown in the panel's footer)
        self.extract = {}
        self.signin = None                           # System 2: True signed in, False sign in needed, None not known
        self.control = None
        self.prep, self.prep_stop = {"state": "idle", "text": ""}, False   # Prepare all instructions (one run at a time)
        self.closing = False
        self._mine = self._view = None               # mine.json as last read / written; the last answer to the panels
        self._view_at = 0.0
        self.assign = {"state": "idle", "text": "", "warnings": []}       # Assign to me (Take ownership in System 1)
        self.busy = None                             # the job driving the System 1 tab now: extract / assign / prepare
        self.prepared = self.folder / "prepared"    # its documents: kept until the case is ended / unassigned (user, 2026-12-11)
        self.s1 = getattr(cfg, "system1_name", "") or "System 1"
        self.s2 = getattr(cfg, "system2_name", "") or "System 2"
        # Mission Control (TESTING): OFF at every start (user); at most 2 cases with it at once; what each is doing now
        self.mc_on, self.mc_live, self.mc_tasks = False, {}, set()
        self.mc_slots = asyncio.Semaphore(2)
        self.page, self.fill_queue = None, []        # AI answers to put into checklists, when the System 1 tab is free
        self.context = None                          # the systems Edge (set by serve): the app's one tab lives there
        self.job = self.cursor = None                # the System 1 job running now (its task) and its purple pointer

    async def show_app(self, where: str) -> bool:
        """The app at #<where> in ONE tab (user, 2026-12-12): the app tab already open in the systems Edge is moved
        there and brought forward; only when there is none a tab is opened.  Moving between cases stays in that tab."""
        if not APP or self.context is None:
            return False
        home = APP[0].split("#")[0]
        tab = next((p for p in self.context.pages if not p.is_closed() and p.url.startswith(home)), None)
        try:
            if tab is None:
                tab = await self.context.new_page()
                await tab.goto(home + "#" + where, wait_until="commit", timeout=15000)
            else:                                   # same document: the app follows the address (no reload, no intro)
                await asyncio.wait_for(tab.evaluate("h => { if (location.hash !== h) location.hash = h }", "#" + where), 5)
            await tab.bring_to_front()
            return True
        except Exception:                           # noqa: BLE001 - the panel falls back to opening the address itself
            return False

    async def focus_worker(self) -> None:
        """A click on a Windows notification writes focus.txt (notify.py): the app tab comes forward there."""
        wanted = self.folder / "focus.txt"
        while True:
            await asyncio.sleep(0.4)
            try:
                where = wanted.read_text("utf-8").strip()
                wanted.unlink()
            except OSError:
                continue
            await self.show_app(where or "assistant/needs")

    APP_ASKS = ("ended",)                           # what the app may ask for (the side bar's own actions, by name)

    async def app_worker(self) -> None:
        """The app's requests (Case ended on its case page - user, 2026-12-12): a file in asks\\ each, done here
        because only this program writes My cases."""
        asks = self.folder / "asks"
        while True:
            await asyncio.sleep(0.5)
            try:
                waiting = sorted(asks.glob("*.json"))
            except OSError:
                continue
            for f in waiting:
                ask = P.read_json(f, None) or {}
                f.unlink(missing_ok=True)
                if ask.get("action") in self.APP_ASKS and ask.get("id"):
                    await self.handle(None, ask["action"], {"id": str(ask["id"])})

    # this person's files
    def mine(self) -> list:
        """My cases.  Only this program writes mine.json, so it is read from S: once and kept in memory (each panel asks
        every 1.5 s: reading S: for every answer made the assistant too slow to answer - user, 2026-12-12)."""
        if self._mine is None:
            try:
                self._mine = (self.folder / "mine.json").read_text("utf-8")
            except OSError:
                self._mine = "{}"
        try:
            return (json.loads(self._mine) or {}).get("cases", [])   # a fresh copy each time: callers may change it
        except ValueError:
            return []

    def save_mine(self, cases: list) -> None:
        P.write_json(self.folder / "mine.json", {"cases": cases})
        self._mine, self._view = json.dumps({"cases": cases}), None

    def ended_file(self) -> Path:
        return self.folder / "ended" / f"{P.today()}.json"   # each day its own table; earlier days stay on S:

    def ended(self) -> list:
        return (P.read_json(self.ended_file(), {}) or {}).get("rows", [])

    def name(self) -> str:
        return (P.read_json(self.folder / "profile.json", {}) or {}).get("name", "")

    def set(self, state: str, text: str, **extra):
        if state == "paused" and self.status.get("state") != "paused":
            notify("CCLA assistant - sign in needed", f"Sign in to {self.s2} again in the systems Edge, then press Continue")
        self.status = {"state": state, "text": text, **extra}
        print(f"{state}: {text}", flush=True)
        if self.report:
            self.report.step(f"System 2 from the panel: {state}")

    def cases(self) -> list:
        """Today's extracted cases the panel lists: not yet yours, not ended, and as the app reads a queue (a blank
        Stage or Stage "Static" is left out)."""
        taken = {c["id"] for c in self.mine()} | {r["id"] for r in self.ended()}
        store = read_extraction(self.folder)
        rows = [bar_row(r) for s in SLOTS for r in store["slots"][s]]
        return [r for r in rows if r["stage"] and r["stage"].lower() != "static" and r["id"] not in taken]

    async def handle(self, source, action: str, data=None):
        if action == "error" and self.report:       # the panel could not draw itself: its own words, redacted
            self.report.step("the panel reported an error inside the page", problem=str(data or "")[:500])
        data = data if isinstance(data, dict) else {}
        page = source.get("page") if isinstance(source, dict) else None
        if action == "list" and self._view is not None and time.monotonic() - self._view_at < 1.0:
            if page is not None:
                self.page = page
            return self._view                       # every tab asks every 1.5 s: they share one answer a second
        self._view = None
        if page is not None:
            self.page = page
        if action in ("extract", "assign", "prepare") and page is not None and not self.busy:
            # the jobs that drive the System 1 tab: one at a time, with the purple pointer showing their clicks
            if action == "extract":
                self.extract = {"state": "running", "text": "Reading the queue…"}
                job = self.run_extract(page)
            elif action == "assign":
                rows = [r for r in data.get("rows", []) if isinstance(r, dict) and r.get("id")][:100]
                self.assign = {"state": "running", "text": "Taking ownership…", "warnings": []}
                job = self.assign_run(page, rows)
            else:
                self.prep = {"state": "running", "text": "Preparing…", "ids": self.to_prepare()}   # My cases shows only these
                job = self.prepare_all(page)
            self.busy = action
            self.job = asyncio.create_task(self.in_system1(page, job))
        elif action == "prepare-stop":
            self.prep_stop = True
            if self.prep.get("state") == "running":
                self.prep["text"] = "Stopping…"
        elif action == "details":                   # Details: the case in the app's one tab
            return {**self.view(), "shown": await self.show_app("assistant/" + quote(str(data.get("id") or ""), safe=""))}
        elif action == "fill" and page is not None:
            case = next((c for c in self.mine() if c["id"] == data.get("id")), None)
            try:
                problems = (await QP.fill(page.context, page, case["capture"]))[1] if case and case.get("capture") \
                    else ["this case has no System 2 values yet"]
            except Exception as exc:                # noqa: BLE001
                problems = [f"Fill capture could not run ({type(exc).__name__})"]
            return {**self.view(), "filled": problems}
        elif action == "mc":                        # the Mission Control switch
            problem = qm().ready(self.cfg) if data.get("on") else ""
            self.mc_on = bool(data.get("on")) and not problem
            if self.report:
                self.report.step(f"Mission Control switched {'on' if self.mc_on else 'off'}" + (f" - refused: {problem}" if problem else ""))
        elif action == "again":                     # Prepare again (testing): every step once more, Mission Control too
            iid = data.get("id")
            running = self.prep.get("state") == "running"
            if iid and not (running and iid in (self.prep.get("ids") or [])) and any(c["id"] == iid for c in self.mine()):
                self.save_mine([{k: v for k, v in c.items() if k not in ("prep", "steps", "mc")} if c["id"] == iid
                                else c for c in self.mine()])
                self.drop_prepared(iid)
                if running and self.busy == "prepare":  # a Prepare going now takes it last (it walks this same list)
                    self.prep["ids"].append(iid)
                elif page is not None and not self.busy:   # the System 1 tab is free: this case is prepared now
                    self.prep = {"state": "running", "text": "Preparing…", "ids": [iid]}
                    self.busy = "prepare"
                    self.job = asyncio.create_task(self.in_system1(page, self.prepare_all(page, [iid])))
        elif action == "retry":
            self.save_mine([{**c, "state": "queued", "note": ""} if c["id"] == data.get("id") else c for c in self.mine()])
        elif action == "unassign":                  # out of My cases, back into the queue list (System 1 is not changed)
            self.save_mine([c for c in self.mine() if c["id"] != data.get("id")])
            self.drop_prepared(data.get("id"))
        elif action == "ended":                     # Case ended: into today's table, out of My cases
            case = next((c for c in self.mine() if c["id"] == data.get("id")), None)
            if case:
                rows = self.ended() + [{"id": case["id"], "account": case["account"], "worktype": case["type"].title(),
                                        "completed": self.name(), "referred": "No", "status": "End", "copied": False,
                                        "at": P.now()}]
                P.write_json(self.ended_file(), {"rows": rows})
                self.save_mine([c for c in self.mine() if c["id"] != case["id"]])
                self.drop_prepared(case["id"])
        elif action == "copied":                    # these rows were copied to Excel
            ids = set(data.get("ids") or [])
            P.write_json(self.ended_file(), {"rows": [{**r, "copied": r["copied"] or r["id"] in ids} for r in self.ended()]})
        elif action == "name":
            name = str(data.get("name") or "").strip()[:80]
            if name:
                P.write_json(self.folder / "profile.json", {"name": name})
        elif action == "resume" and self.control and self.status.get("seq"):
            self.control.resume(self.status["seq"])
            self.set("running", "Continuing with your new sign-in")
        self._view, self._view_at = self.view(), time.monotonic()
        return self._view

    def view(self) -> dict:
        mine = [{**c, "mc": {**(c.get("mc") or {}), "state": "running", "note": self.mc_live[c["id"]]}} if c["id"] in self.mc_live
                else c for c in self.mine()]
        for c in mine:                              # snapshots fetched before the checks existed: checked once
            if "checks" not in c and c.get("snapshot") and str(c.get("type") or "").strip().upper() in QC.CHECKED:
                found = snapshot_file(self.cfg, c)
                c["checks"] = QC.checks(c, P.read_json(found, None) if found else None)
                self.set_case(c["id"], checks=c["checks"])
        mine = [{**c, "needs": QC.needs_you(c)} for c in mine]
        return {"rows": self.cases(), "status": self.status, "extract": self.extract, "signin": self.signin,
                "mine": mine, "ended": self.ended(), "name": self.name(), "prep": self.prep,
                "assign": self.assign, "busy": self.busy, "counts": self.counts(),
                "mcOn": self.mc_on, "mcProblem": qm().ready(self.cfg), "app": APP[0] if APP else ""}

    # Mission Control (TESTING): a prepared Repurchase -> the converter, then the Repurchase reviewer (qc_mission.py)
    def set_case(self, iid: str, **values) -> None:
        self.save_mine([{**c, **values} if c["id"] == iid else c for c in self.mine()])

    def send_later(self, case: dict) -> None:
        if (self.mc_on and str(case.get("type") or "").strip().upper() in qm().REVIEWED
                and "mc" not in (case.get("steps") or []) and case["id"] not in self.mc_live):
            self.mc_live[case["id"]] = "waiting for Mission Control"
            task = asyncio.create_task(self.send_mc(case["id"]))
            self.mc_tasks.add(task)
            task.add_done_callback(self.mc_tasks.discard)

    async def fill_worker(self) -> None:
        while True:
            await asyncio.sleep(3)
            if self.fill_queue and self.busy is None and self.page is not None and not self.page.is_closed():
                iid = self.fill_queue.pop(0)
                self.busy = "ai-fill"
                await self.in_system1(self.page, self.fill_ai(self.page, iid))

    async def fill_ai(self, page, iid: str) -> None:
        """The AI reviewer's answers into the case's checklists (Prepare set the All good ones); one more try, as Part 1."""
        case = next((c for c in self.mine() if c["id"] == iid), None)
        review = ((case or {}).get("mc") or {}).get("review")
        plan = QP.ai_plan(review) if review else None
        if not plan:
            return
        self.set_case(iid, fill={"state": "running", "at": P.now()})
        say = lambda what: self.log(iid, what[:1].upper() + what[1:])
        problem = ""
        for attempt in (1, 2):
            try:
                page = await QP.fill_from_ai(page.context, page, case, plan, say)
                problem = ""
                break
            except Exception as exc:                # noqa: BLE001 - the reason goes on the case
                problem = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
                page = await self.back_to_inbox(page.context, page)
        self.set_case(iid, fill={"state": "failed" if problem else "done", "note": problem, "at": P.now()})
        self.log(iid, f"AI answers could not be set: {problem}" if problem else "Checklists updated from the AI answers")
        notify("CCLA assistant", "AI answers could not be set in a case's checklists" if problem else "A case's checklists were updated from the AI answers",
               where="assistant/" + quote(iid, safe=""))

    async def send_mc(self, iid: str) -> None:
        """One case: one automatic retry a minute after a failure (user); sent-but-no-answer is never sent again."""
        QM, result = qm(), {"state": "failed", "note": "its prepared files are gone"}
        self.log(iid, "Sent to the AI review")
        try:
            async with self.mc_slots:
                for attempt in (1, 2):
                    case = next((c for c in self.mine() if c["id"] == iid), None)
                    folder = next(iter(self.prepared.glob(f"{iid} - *")), None)
                    if case is None or folder is None:
                        break
                    snap = snapshot_file(self.cfg, case)
                    case = {**case, "snapshot": str(snap) if snap else ""}
                    result = await asyncio.to_thread(QM.review, self.cfg, case, folder, QM.out_dir(self.folder),
                                                     lambda text: self.mc_live.__setitem__(iid, text))
                    if result["state"] != "failed" or attempt == 2:
                        break
                    self.mc_live[iid] = f"failed ({result['note'][:90]}) - trying once more in a minute"
                    await asyncio.sleep(MC_RETRY_SECONDS)
        finally:
            self.mc_live.pop(iid, None)
        case = next((c for c in self.mine() if c["id"] == iid), None)
        if case is not None:                        # done / unknown are never sent again by themselves
            steps = list(case.get("steps") or []) + (["mc"] if result["state"] in ("done", "unknown") else [])
            self.set_case(iid, mc={**result, "at": P.now()}, steps=steps)
            self.log(iid, f"AI review {result['state']}" + (f": {result['note'][:120]}" if result.get("note") else ""))
            review = result.get("review")
            if review:
                self.log(iid, f"AI outcome: {review['overall_outcome'].replace('_', ' ').title()}")
                plan = QP.ai_plan(review)
                if plan:                            # differs from All good: its checklists are updated in System 1
                    self.set_case(iid, fill={"state": "waiting", "at": P.now()})
                    self.fill_queue.append(iid)
                    self.log(iid, "AI answers differ from All good - the checklists will be updated")
            notify("CCLA assistant", "An AI review is back" + (f": {review['overall_outcome'].replace('_', ' ').title()}" if review else f" ({result['state']})"),
                   where="assistant/" + quote(iid, safe=""))
        if self.report:
            self.report.step(f"Mission Control: a case {result['state']}")

    def counts(self) -> dict:
        """Today's queue as extracted: how many Statics and how many dealing cases (shown small under Extract)."""
        rows = [bar_row(r) for s in SLOTS for r in read_extraction(self.folder)["slots"][s]]
        rows = [r for r in rows if r["stage"] and r["stage"].lower() != "static"]
        dealing = sum(r["type"].strip().upper() in DEALING for r in rows)
        return {"statics": len(rows) - dealing, "dealing": dealing}

    def drop_prepared(self, iid) -> None:
        for done in self.prepared.glob(f"{iid} - *"):   # its prepared documents are not needed any more
            shutil.rmtree(done, ignore_errors=True)

    def log(self, iid: str, text: str) -> None:
        """The case's activity log (what the assistant did, live on its card and in the app); the last 80 kept."""
        self.save_mine([{**c, "log": (c.get("log") or [])[-79:] + [{"at": P.now(), "text": text}]} if c["id"] == iid else c
                        for c in self.mine()])

    def add_mine(self, rows: list, how: str) -> None:
        """Into My cases (their System 2 snapshots then start in the background)."""
        mine, have = self.mine(), {c["id"] for c in self.mine()}
        for r in rows:
            if r.get("id") and r["id"] not in have:
                have.add(r["id"])
                mine.append({k: str(r.get(k) or "") for k in ("id", "account", "client", "name", "type", "fund", "amount", "sub",
                                                              "created", "received")}
                            | {"state": "queued", "note": "", "capture": None, "assigned": P.now(), "how": how,
                               "log": [{"at": P.now(), "text": f"Added to My cases ({how})"}]})
        self.save_mine(mine)

    async def in_system1(self, page, job):
        """One job in the System 1 tab, with the purple pointer drawing its clicks (Part 1's own pointer); the pointer
        is removed when the job ends."""
        cursor = None
        try:
            cursor = self.cursor = await QP.S1.VisualCursor.start(page.context, QP.S1.CursorConfig(), only=QP.S1.on_system1)
        except Exception:                           # noqa: BLE001 - the pointer is only a drawing
            pass
        try:
            await job
        finally:
            self.busy = self.cursor = None
            if cursor is not None:
                try:
                    await asyncio.wait_for(cursor.close(), 15)
                except Exception:                   # noqa: BLE001
                    pass

    # Assign to me: in System 1 each instruction is opened, Overview > "Take ownership" ("Steal" is never clicked)
    async def assign_run(self, page, rows: list):
        context, warnings, taken = page.context, [], 0
        for n, r in enumerate(rows, 1):
            say = lambda what, n=n, r=r: self.assign.update(text=f"Taking ownership {n} of {len(rows)} · {r.get('account') or r['id']} - {what}")
            result, problem = "", ""
            for attempt in (1, 2):                  # Part 1's rule: one more try, then the next case
                try:
                    page, result = await QP.take_ownership(context, page, r["id"], say, r.get("account", ""))
                    problem = ""
                    break
                except Exception as exc:            # noqa: BLE001
                    problem = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
                    page = await self.back_to_inbox(context, page)
            if problem:
                warnings.append(f"{r.get('account') or r['id']}: not assigned - {problem}")
            elif result == "steal":
                warnings.append(f"{r.get('account') or r['id']}: already owned by another processor - not taken")
            else:
                self.add_mine([r], "Take ownership" if result == "taken" else "already yours")
                taken += 1
        self.assign = {"state": "failed" if warnings else "done", "warnings": warnings,
                       "text": f"{taken} of {len(rows)} assigned to you" + (f" - {len(warnings)} not" if warnings else "")}
        notify("CCLA assistant", self.assign["text"], where="assistant")

    async def back_to_inbox(self, context, page):
        try:
            return await QP.S1.return_to_my_inbox(context, page, [])
        except Exception:                           # noqa: BLE001
            try:
                return await QP.S1.open_or_recover_inbox(context, page)
            except Exception:                       # noqa: BLE001
                return page

    # Prepare all instructions (a test): each of your cases not prepared yet, from My Inbox to its checklists done
    def set_prep(self, iid: str, state: str, note: str = "") -> None:
        self.save_mine([{**c, "prep": {"state": state, "note": note}} if c["id"] == iid else c for c in self.mine()])

    def to_prepare(self) -> list:
        return [c["id"] for c in self.mine() if (c.get("prep") or {}).get("state") not in ("done", "check")]

    async def until_stopped(self, job):
        """Stop preparing cuts the case short at once - whatever step it is in.  The step is cancelled again and again
        until it has ended (never left running beside what follows); a script still running inside the System 1 page
        (All good, the checklists) is ended by halt()."""
        task = asyncio.ensure_future(job)
        while not task.done():
            if self.prep_stop:
                while not task.done():
                    task.cancel()
                    await asyncio.wait({task}, timeout=0.5)
                if not task.cancelled():
                    task.exception()                # retrieved: it was stopped on purpose
                raise QP.Stopped()
            await asyncio.wait({task}, timeout=0.3)
        return task.result()

    async def halt(self, context, page):
        """After Stop preparing: the System 1 page is reloaded - that ends any script still running inside it - then
        back to My Inbox (not while the assistant is closing: the reload is enough)."""
        try:
            page = await QP.S1.live(context, page)
            await asyncio.wait_for(page.reload(wait_until="commit"), 20)
        except Exception:                           # noqa: BLE001 - a page that went away has no script left either
            pass
        return page if self.closing else await self.back_to_inbox(context, page)

    async def shutdown(self):
        """The assistant is closing (the app closed or asked it to stop): a Prepare going now stops, the System 1 job is
        ended and the purple pointer removed - while the connection to the systems Edge is still there."""
        self.closing = self.prep_stop = True
        job = self.job
        if job is not None and not job.done():
            await asyncio.wait({job}, timeout=5)    # a Prepare marks its case "stopped by you" and ends by itself
            if not job.done():
                job.cancel()                        # extract / assign: cut short; its finally removes the pointer
                await asyncio.wait({job}, timeout=20)
        if self.cursor is not None:
            try:
                await asyncio.wait_for(self.cursor.close(), 15)
            except Exception:                       # noqa: BLE001
                pass
        if any((c.get("prep") or {}).get("state") == "running" for c in self.mine()):
            self.save_mine([{**c, "prep": {"state": "failed", "note": "stopped - the assistant closed"}}
                            if (c.get("prep") or {}).get("state") == "running" else c for c in self.mine()])

    async def prepare_all(self, page, only=None):
        """Every case not prepared yet - or `only` these (Prepare again on one case)."""
        self.prep_stop = False
        context = page.context
        todo = self.to_prepare() if only is None else list(only)
        self.prep["ids"] = todo
        done = failed = 0
        for n, iid in enumerate(todo, 1):
            case = next((c for c in self.mine() if c["id"] == iid), None)
            if self.prep_stop:
                break
            if case is None:                        # ended or unassigned meanwhile
                continue
            head = f"Preparing {n} of {len(todo)} · {case['account'] or iid}"

            def say(what, head=head, n=n, iid=iid):  # Stop preparing takes effect at the next step
                if self.prep_stop:
                    raise QP.Stopped()
                self.prep.update(state="running", text=f"{head} - {what}")
                self.log(iid, what[:1].upper() + what[1:])
                if what == "checklists":            # AI on: the review starts now; Prepare goes on with All good
                    now = next((c for c in self.mine() if c["id"] == iid), None)
                    if now:
                        self.send_later(now)
                if self.report:                     # every step is kept in the report on S: (no account in it)
                    self.report.step(f"prepare: case {n} of {len(todo)} - {what}")

            def on_tick(steps, iid=iid):            # the steps done so far: a retry (or a later Prepare) skips them
                self.save_mine([{**c, "steps": steps} if c["id"] == iid else c for c in self.mine()])
            self.set_prep(iid, "running")
            problem = note = ""
            for attempt in (1, 2):                  # Part 1's rule: one more try, then the next case
                try:
                    page, note = await self.until_stopped(QP.prepare_case(context, page, case, self.prepared, say, on_tick=on_tick))
                    problem = ""
                    break
                except QP.Stopped:
                    problem = "stopped by you"
                    self.set_prep(iid, "failed", problem)   # its card stops saying Preparing at once
                    self.prep.update(text="Stopped - going back to My Inbox…")
                    page = await self.halt(context, page)
                    break
                except Exception as exc:            # noqa: BLE001 - the reason goes on the case
                    problem = str(exc).splitlines()[0][:220] if str(exc) else type(exc).__name__
                    page = await self.back_to_inbox(context, page)
                    if self.prep_stop:
                        break
            self.set_prep(iid, "failed" if problem else "check" if QP.CHECK in note else "done", problem or note)
            self.log(iid, f"Prepare stopped: {problem}" if problem else "Prepared" + (f" - {note}" if note else ""))
            if not problem:
                self.send_later({**case, "steps": case.get("steps") or []})
            failed, done = failed + bool(problem and problem != "stopped by you"), done + (not problem)
            if self.report:
                self.report.step(f"prepare: case {n} of {len(todo)} {'failed' if problem else 'prepared'}")
        stopped = " - stopped" if self.prep_stop else ""
        self.prep = {"state": "failed" if failed else "done", "ids": todo,
                     "text": f"Prepared {done} of {len(todo)}{stopped}" + (f" - {failed} need you (see My cases)" if failed else "")}
        need = sum(not QC.needs_you(c)["ready"] for c in self.mine() if c["id"] in todo)
        notify("CCLA assistant - Prepare finished", f"Prepared {done} of {len(todo)}{stopped}" + (f" - {need} need you" if need else " - all ready for you"))

    # Extract all cases - the bookmarklet's loop, each page action a short step (System 1 can rebuild its page)
    async def run_extract(self, page):
        say = lambda text: self.extract.update(text=text)
        try:
            rows = await extract(page, say, self.s1)
            what = keep_extraction(self.folder, rows)
            mine = [bar_row(r) for r in rows if str(r.get("Assigned_to") or "").strip().lower() == "@me"]
            self.add_mine(mine, "assigned to you in System 1")   # @me = yours already: snapshots start in the background
            self.extract = {"state": "done", "text": f"{len(rows)} case{'s' * (len(rows) != 1)} read ({what}) at {datetime.now():%H:%M}"
                            + (f" - {len(mine)} already yours" if mine else "")}
        except Exception as exc:
            self.extract = {"state": "failed", "text": f"Extract stopped: {str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__}"}
        notify("CCLA assistant", self.extract.get("text", "Extract finished"))
        if self.report:
            self.report.step(f"extract all cases: {self.extract['state']}")
    # My cases: their System 2 snapshots, one run at a time, in the background
    async def work(self):
        while True:
            await asyncio.sleep(2)
            queued = [c for c in self.mine() if c["state"] == "queued"]
            if not queued or self.signin is False:   # signed out: they wait and start once you are signed in
                continue
            try:
                await self.run_batch(queued)
            except Exception as exc:                # the cases must always come back to a state you can act on
                self.mark({c["id"] for c in queued}, "failed", f"the {self.s2} run could not start ({type(exc).__name__})")

    def mark(self, ids: set, state: str, note: str = "", captures: dict | None = None) -> None:
        cases = []
        for c in self.mine():
            if c["id"] in ids:
                c = {**c, "state": state, "note": note}
                if captures is not None:
                    cap, why = captures.get(c["id"], (None, note))
                    c.update(capture=cap, state="ready" if cap else "failed", note=why)
            cases.append(c)
        self.save_mine(cases)

    async def run_batch(self, batch: list) -> None:
        ids = {c["id"] for c in batch}
        self.mark(ids, "running", f"{self.s2} snapshot running")
        paths, problem = await self.run_part2(plan_for(batch))
        if problem:
            self.mark(ids, "failed", problem)
            for i in ids:
                self.log(i, f"{self.s2} snapshot failed: {problem[:160]}")
            return notify("CCLA assistant", f"{self.s2} snapshots could not be fetched - see My cases")
        failed = P.read_json(paths.sub("status") / "part2-failed.json", {}) or {}
        captures, snapshots = {}, {}
        for c in batch:
            account = P.norm_account(c["account"])
            if not account:
                captures[c["id"]] = (None, "it has no account number")
            elif account in failed:
                captures[c["id"]] = (None, f"its {self.s2} snapshot failed: {str(failed[account])[:160]}")
            elif not paths.snapshot(account, P.today()).is_file():   # never "ready" without the file
                captures[c["id"]] = (None, f"no {self.s2} snapshot was saved - see logs\\part2.log in the run folder")
            else:
                captures[c["id"]] = capture_of(paths.snapshot(account, P.today()))
                snapshots[c["id"]] = str(paths.snapshot(account, P.today()))   # the whole snapshot goes to Mission Control
        self.mark(ids, "ready", "", captures)
        self.save_mine([{**c, "snapshot": snapshots[c["id"]]} if c["id"] in snapshots else c for c in self.mine()])
        for c in [c for c in self.mine() if c["id"] in ids]:
            self.log(c["id"], f"{self.s2} snapshot ready" if c["id"] in snapshots else f"{self.s2} snapshot: {c.get('note') or 'failed'}")
            if c["id"] in snapshots and str(c.get("type") or "").strip().upper() in QC.CHECKED:
                found = QC.checks(c, P.read_json(Path(snapshots[c["id"]]), None))
                self.set_case(c["id"], checks=found)
                bad = [x for x in found if x["state"] in ("fail", "warn")]
                self.log(c["id"], f"Checks: {len(found) - len(bad)} of {len(found)} clear" + (f", {len(bad)} to look at" if bad else ""))
        notify("CCLA assistant", f"{len(snapshots)} of {len(ids)} {self.s2} snapshot(s) ready - checks done")

    async def run_part2(self, plan: dict) -> tuple:
        """A normal Part 2 run for the plan -> (paths, problem or "")."""
        if not plan["cases"]:
            return None, "none of these cases has an account number"
        paths = P.Paths.new_run(self.cfg.runtime_root, self.cfg.cases_root).create()
        P.write_json(paths.plan, plan)
        control = self.control = P.Control(paths)
        proc = RP.start_part("part2", paths, self.rt)
        n = len(plan["cases"])
        self.set("checking", f"Checking your {self.s2} sign-in")
        seq, end = control.request_check(), time.monotonic() + CHECK_SECONDS
        while (ans := control.check_answer("part2", seq)) is None:
            if proc.poll() is not None or time.monotonic() > end:
                control.stop("qc-bar", "System 2 did not answer its sign-in check")
                self.set("failed", f"{self.s2} did not start - see logs\\part2.log in the run folder")
                return paths, self.status["text"]
            await asyncio.sleep(0.5)
        if not ans["ok"]:
            control.stop("qc-bar", ans["problem"])
            self.set("failed", ans["problem"])
            return paths, ans["problem"]
        control.go()
        self.set("running", f"Fetching {n} account snapshot{'s' * (n != 1)}")
        while not (done := control.is_finished("part2")):
            pause = control.paused()
            if pause and self.status["state"] != "paused":
                self.set("paused", f"{pause['reason']} - sign in to {self.s2} in this Edge, then press Continue", seq=pause["seq"])
            elif not pause and self.status["state"] == "paused":
                self.set("running", f"Fetching {n} account snapshot{'s' * (n != 1)}")
            if proc.poll() is not None and not control.is_finished("part2"):
                self.set("failed", f"{self.s2} stopped - see logs\\part2.log in the run folder")
                return paths, self.status["text"]
            await asyncio.sleep(1)
        problem = done.get("denied") or done.get("error") or ""
        failed = int(done.get("failed") or 0)
        self.set("failed" if problem else "done", f"{self.s2} stopped: {problem}" if problem else
                 f"Snapshots done - {n - failed} of {n} ready" + (f", {failed} failed" if failed else ""))
        return paths, (f"{self.s2} stopped: {problem}" if problem else "")

    # System 2 sign-in, looked at 10 s after the start and then every minute (nothing for you to confirm)
    async def watch_signin(self, context):
        await asyncio.sleep(SIGNIN_FIRST)
        while True:
            self.signin = await signed_in(context, getattr(self.cfg, "system2_url", ""))
            await asyncio.sleep(SIGNIN_EVERY)


async def signed_in(context, url: str):
    """As Part 2's own check: the System 2 check page shows 'logout' only when you are signed in.  It is asked with
    this Edge's own sign-in (its cookies), so nothing is typed or stored.  None = could not be checked."""
    if not url:
        return None
    try:
        r = await context.request.get(url, timeout=20000)
        return r.ok and "logout" in (await r.text()).lower()
    except Exception:
        return None


async def extract(page, say, s1: str = "System 1") -> list:
    """The bookmarklet's loop (pages, 5 tries for a short page, unique IDs, 60 a page), each page action a short step
    in the tab.  A step whose page went away (System 1 rebuilt it) is done again once the page is back; the 'next page'
    click is never repeated - its reload means it moved."""
    async def step(name):
        for attempt in range(4):
            try:
                if page.is_closed():
                    raise RuntimeError(f"the {s1} tab was closed")
                return await asyncio.wait_for(page.evaluate(EXTRACT_JS, name), 90)
            except Exception as exc:
                text = str(exc).lower()
                gone = any(w in text for w in ("context", "navigat", "detached", "target closed"))
                if name == "next" and gone:
                    return True
                if attempt == 3 or not gone or page.is_closed():
                    raise
                say(f"{s1} is reloading - waiting for it")
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
                await asyncio.sleep(1)
    total = int(await step("pages") or 1)
    say(f"{total} page{'s' * (total != 1)} found")
    await step("first")
    rows, seen = [], set()
    for n in range(1, total + 1):
        found = []
        for tries in range(5):
            found = await step("scrape") or []
            if n < total and len(found) < 40:
                say(f"Page {n} still loading - try {tries + 1}")
                await asyncio.sleep(1.2)
            else:
                break
        page_rows = []
        for r in found:
            iid = str(r.get("Instruction ID") or "").strip()
            if not iid or iid not in seen:
                seen.add(iid)
                page_rows.append(r)
        rows += page_rows[:60]
        say(f"Page {n} of {total} read - {len(rows)} cases so far")
        if n < total and not await step("next"):
            say(f"Could not move past page {n}")
            break
        await asyncio.sleep(0.8)
    return rows


# ---------------------------------------------------------------------------------------------- every tab, every 3 s

async def look(page, origin: str, report: Report) -> dict:
    """One tab: is it System 1 (or does it hold System 1 in a frame), is the panel there - and if not, draw it.
    Like Part 1 (page_is_usable): a closed tab is skipped, every look has a time limit, and a page caught mid-reload
    ("execution context was destroyed", "navigating") is looked at once more half a second later."""
    row = {"host": "", "system1": False, "framed": False, "bar": False, "note": ""}
    for attempt in (1, 2):
        try:
            if page.is_closed():
                return {**row, "host": "closed tab"}
            url = page.url
            row.update(host=report.host(url), system1=bool(origin) and url.startswith(origin), note="")
            row["framed"] = bool(origin) and not row["system1"] and any(f.url.startswith(origin) for f in page.frames[1:])
            if not (row["system1"] or row["framed"]):
                if origin and urlparse(url).netloc.lower() == urlparse(origin).netloc.lower():
                    row["note"] = "on the System 1 host but its address does not start like system1_url - no panel here"
                return row
            row["bar"] = await asyncio.wait_for(page.evaluate(HAS_BAR), 5)
            if not row["bar"]:
                await asyncio.wait_for(page.evaluate(script_for(origin, anywhere=row["framed"])), 5)
                row["bar"] = await asyncio.wait_for(page.evaluate(HAS_BAR), 5)
                row["note"] = "panel was missing - drawn again" if row["bar"] else "panel was missing and could not be drawn"
            return row
        except Exception as exc:
            text = str(exc).splitlines()[0][:200] if str(exc) else ""
            if attempt == 1 and any(w in text.lower() for w in ("context", "navigat", "detached", "target")):
                await asyncio.sleep(0.5)            # the page is reloading: its new document gets the panel
                continue
            row["note"] = f"could not look inside the page ({type(exc).__name__}: {text})"
    return row


OWNER = str(os.getpid())
# The assistant's own code: a git pull that changes any of it restarts the assistant (the app starts it again within
# seconds) - so you only reload the System 1 page to get the new version (user, 2026-12-11).
CODE = [HERE / n for n in ("qc_bar.py", "qc_prepare.py", "qc_bar.js", "qc_allgood.js", "qc_extract.js", "qc_fill.js",
                           "run_pipeline.py")] + [HERE.parent / "1_system1_documents" / "system1_documents.py"]


def code_stamp() -> tuple:
    out = []
    for p in CODE:
        try:
            out.append(p.stat().st_mtime_ns)
        except OSError:
            out.append(0)
    return tuple(out)


STARTED_WITH = code_stamp()


def new_version(bar) -> bool:
    """A newer version is on disk - and nothing is running that a restart would cut short."""
    return code_stamp() != STARTED_WITH and not bar.busy and bar.status.get("state") not in ("checking", "running", "paused")


APP_PROCESS = None                                 # a handle on the app's process (main_async opens it from --app-pid)


def app_closed() -> bool:
    """The app that started the assistant has ended - Run.cmd's window was closed (no time for it to say "stop")."""
    try:
        return bool(APP_PROCESS) and __import__("ctypes").windll.kernel32.WaitForSingleObject(APP_PROCESS, 0) == 0
    except Exception:                               # noqa: BLE001 - not on Windows: only the stop file counts
        return False


def stopping(folder: Path) -> bool:
    """Asked to stop, the app closed - or a newer side bar has taken over (only one may run: two would fight over the tabs)."""
    try:
        return app_closed() or (folder / "stop").exists() or (folder / "owner").read_text("utf-8").strip() != OWNER
    except OSError:
        return False


async def serve(pw, port: int, origin: str, bar: Bar, report: Report, folder: Path) -> bool:
    """Join the systems Edge once and keep the panel on every System 1 tab until asked to stop (True) or the
    connection is lost (False: Edge closed or restarted - main_async joins it again)."""
    browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=15000)
    report.step(f"connected: {len(browser.contexts)} browser context(s); the panel is added to the first one")
    context = bar.context = browser.contexts[0]
    await context.add_init_script(script=script_for(origin))   # every page opened or reloaded from now on
    tasks = {asyncio.create_task(bar.watch_signin(context))}

    def ask(page, message):
        """The panel asks through a console.debug line and gets its answer through a call into the page - the channel
        the purple pointer uses on System 1 (a Playwright binding never reaches a tab this connection did not open)."""
        try:
            text = message.text
        except Exception:
            return
        if not text.startswith(ASK) or not (page.url.startswith(origin) or any(f.url.startswith(origin) for f in page.frames)):
            return
        try:
            req = json.loads(text[len(ASK):])
        except ValueError:
            return
        if req.get("action") == "prepare-stop":     # at once: never behind the answers waiting to be sent
            bar.prep_stop = True

        async def answer():
            try:
                result = await bar.handle({"page": page}, str(req.get("action") or ""), req.get("payload"))
            except Exception as exc:                # noqa: BLE001 - the panel shows it; the bar keeps running
                result = {"error": type(exc).__name__}
            try:
                await asyncio.wait_for(page.evaluate(ANSWER, [req.get("id"), result]), 10)
            except Exception:
                pass                                # the page went away: its panel asks again
        task = asyncio.create_task(answer())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def soon(page):                                 # as the purple pointer does: redraw on every load / navigation
        if not page.is_closed():
            task = asyncio.create_task(look(page, origin, report))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    def attach(page):
        page.on("console", lambda message: ask(page, message))
        page.on("domcontentloaded", lambda *_: soon(page))
        page.on("load", lambda *_: soon(page))
        page.on("framenavigated", lambda frame: frame == page.main_frame and soon(page))
        soon(page)

    context.on("page", attach)
    for page in context.pages:
        attach(page)
    if not bar.busy:                                # a purple pointer left by an assistant that was closed hard
        for page in list(context.pages):
            try:
                await asyncio.wait_for(page.evaluate(VC.SWEEP), 5)
            except Exception:                       # noqa: BLE001
                pass
    report.step("panel installed; redrawn on every page load and checked on every tab every 3 s", "ready")
    try:
        while not stopping(folder) and browser.is_connected() and not new_version(bar):
            report.tabs([await look(p, origin, report) for p in list(context.pages)])
            await asyncio.sleep(LOOK_SECONDS)
    finally:
        for t in tasks:
            t.cancel()
    if not browser.is_connected():
        return False
    await bar.shutdown()                            # the job stops and the purple pointer goes while Edge is still joined
    if new_version(bar):                            # the new assistant replaces this panel on every tab by itself
        return True
    for page in context.pages:                      # leave System 1 exactly as it was
        try:
            await asyncio.wait_for(page.evaluate("() => window.__cclaQcBarRemove && window.__cclaQcBarRemove()"), 5)
        except Exception:
            pass
    return True


async def heartbeat(report: Report, folder: Path) -> None:
    """"Alive" for the app every 3 s, whatever else is going on: looking at the tabs can take half a minute while System 1
    is busy, and a status older than the app's limit made it start a second assistant that took over (and cut a running
    Prepare short) - the side bar "disconnected" (user, 2026-12-11)."""
    while not stopping(folder):
        await asyncio.to_thread(report.save)
        await asyncio.sleep(3)


async def keep_joined(pw, port: int, origin: str, bar: Bar, report: Report, folder: Path) -> None:
    """Until the app asks to stop: serve the systems Edge; when it closes or restarts, wait for it and join it again."""
    while not stopping(folder):
        try:
            if await serve(pw, port, origin, bar, report, folder):
                if new_version(bar):
                    report.step("a new version of the assistant is on disk - restarting with it", "stopped")
                    return
                break
            report.step("lost the systems Edge (closed or restarted) - joining it again as soon as it is open", "starting")
        except Exception as exc:
            report.step("could not join the systems Edge - trying again", "starting", f"{type(exc).__name__}: {exc}")
        while not stopping(folder) and not sender.endpoint_valid(sender.cdp_http(port, "/json/version", 1), port):
            await asyncio.sleep(2)
        await asyncio.sleep(1)
    report.step("stopped (the app asked)", "stopped")


async def main_async() -> int:
    cfg = sender.load_config()
    s1 = urlparse(getattr(cfg, "system1_url", "") or "")
    origin = start_of(getattr(cfg, "system1_url", ""))     # pages starting like system1_url get the panel
    report = Report(cfg, s1.netloc.lower()) if getattr(cfg, "runtime_root", "") else None
    policy, problems = sender.validate_config(cfg)
    if problems:
        print("configuration problems: " + "; ".join(problems), flush=True)
        if report:
            report.step("settings checked", "failed", "; ".join(problems))
        return 1
    rt = sender.bootstrap_storage(cfg, policy)      # TEMP, caches, write guard: nothing on the system drive
    global APP_PROCESS
    try:                                            # SYNCHRONIZE: only to see when the app ends
        APP_PROCESS = __import__("ctypes").windll.kernel32.OpenProcess(0x00100000, False, int(APP_PID[0])) if APP_PID else None
    except Exception:                               # noqa: BLE001
        APP_PROCESS = None
    folder = bar_folder(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "stop").unlink(missing_ok=True)
    (folder / "owner").write_text(OWNER, "utf-8")   # an older side bar still running sees this and stops
    legacy = Path(cfg.runtime_root) / "qc-bar"       # versions before 2026-12-11 kept one folder for everyone: they
    for name in ("owner", "stop"):                  # read these two files, so they stop too (and leave the tabs)
        P.write_json(legacy / name, {"by": OWNER, "at": P.now()})
    port = int(cfg.systems_cdp_port)
    report.state["port"] = port
    NAMES.update(system1=getattr(cfg, "system1_name", "") or "System 1", system2=getattr(cfg, "system2_name", "") or "System 2")
    try:
        if not origin:
            report.step("system1_url", "failed", "system1_url is empty in the settings - fill it in on the Settings screen")
            return 1
        t0 = time.monotonic()
        driver = asyncio.create_task(sender.start_driver(sender.load_playwright()[0], lambda *a, **k: None,
                                                         bool(cfg.node_executable), refresh=False))
        if "--edge-by-app" in sys.argv:             # the app is opening Edge right now: the bar joins it when it is up
            report.step(f"systems Edge (port {port}): being opened by the app")
        else:                                       # side by side with the driver start
            report.step(f"systems Edge (port {port}): {await asyncio.to_thread(RP.open_systems_edge, cfg, rt, '12', APP)}")
        pw, where, _secs = await driver
        report.step(f"Playwright driver started from {where}; ready {time.monotonic() - t0:.1f}s after the start")
    except Exception as exc:
        report.step("opening the systems Edge / Playwright", "failed", f"{type(exc).__name__}: {exc}")
        return 1
    QP.S1.configure(cfg)                            # Part 1's System 1 settings (inbox page, brand logo, viewer)
    bar = Bar(cfg, rt, report)                      # one for the whole life of the bar: a System 2 run survives a rejoin
    if any((c.get("prep") or {}).get("state") == "running" for c in bar.mine()):   # cut off when it last closed
        bar.save_mine([{**c, "prep": {"state": "failed", "note": "stopped - the assistant closed"}}
                       if (c.get("prep") or {}).get("state") == "running" else c for c in bar.mine()])
    worker = asyncio.create_task(bar.work())        # My cases' snapshots, in the background
    filler = asyncio.create_task(bar.fill_worker())  # AI answers into checklists, when the System 1 tab is free
    focus = asyncio.create_task(bar.focus_worker())  # a clicked Windows notification brings the app tab forward
    asks = asyncio.create_task(bar.app_worker())    # Case ended from the app
    N.FOCUS_FILE = str(folder / "focus.txt")
    beat = asyncio.create_task(heartbeat(report, folder))
    try:
        await keep_joined(pw, port, origin, bar, report, folder)
    finally:
        worker.cancel()
        beat.cancel()
        filler.cancel()
        focus.cancel()
        asks.cancel()
        await pw.stop()                                 # disconnects only: the systems Edge stays open
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
