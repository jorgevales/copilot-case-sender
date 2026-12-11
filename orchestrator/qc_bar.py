#!/usr/bin/env python3
"""THE SYSTEM 1 SIDE BAR (QC Dealing) - started by the app (Explore queues -> "Show in System 1 side bar").

Joins the systems Edge (opening it like the menu does) and, on every System 1 tab, draws a retractable panel on the
right with the QC Dealing cases the app sent (RUNTIME_ROOT\\qc-bar\\queue.json, read again on every look, so a new
paste shows at once).  Tick cases, press "Run System 2": a normal Part 2 run (system2_snapshots.py, the same program
the AI review uses) for their accounts in its own run folder; the panel says when it has completed.
The panel only draws itself: it never clicks, reads or changes anything on System 1's pages.  It ends when the app
writes RUNTIME_ROOT\\qc-bar\\stop (a new review run does that) or this program is closed.

Every 3 s it looks at every tab: a System 1 tab without the panel gets it again (a page that redrew itself, a tab
opened before the bar), and a page that holds System 1 inside a frame gets the panel on its top page.  What it saw is
written for the app (qc-bar\\state.json) and, redacted, for the reviewing Copilot (logs\\qc-bar-report-<time>.txt).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import run_pipeline as RP                          # noqa: E402  the menu's Edge opener and part starter
from run_pipeline import P, sender                 # noqa: E402

BAR_JS = (HERE / "qc_bar.js").read_text("utf-8")
CHECK_SECONDS = 120                                # Part 2's sign-in check should answer by then
LOOK_SECONDS = 3                                   # how often every tab is looked at
BUSY = ("checking", "running", "paused")
HAS_BAR = "() => !!document.getElementById('ccla-qc-bar')"


def bar_folder(cfg) -> Path:
    return Path(cfg.runtime_root) / "qc-bar"


def plan_for(rows: list) -> dict:
    """A Part 2 plan for the ticked cases: one per account; the row carries the Client Number for the customer page."""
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
    return {"mode": "s2", "source": "System 1 side bar (QC Dealing)", "day": P.today(), "cases": cases, "skipped": []}


def script_for(origin: str, anywhere: bool = False) -> str:
    """The panel script; `anywhere` = draw it on this page even though it is not System 1 (System 1 is in its frame)."""
    return BAR_JS.replace("__ORIGIN__", json.dumps(origin)).replace("__ANYWHERE__", "true" if anywhere else "false")


# ---------------------------------------------------------------------------------------------- the report

class Report:
    """What the bar saw, for the app (state.json, counts only) and for the reviewing Copilot (a redacted .txt):
    hosts become "host A (System 1 in setup)", "host B" ...; no address, ID, account or name is ever written."""

    def __init__(self, cfg, s1_host: str):
        self.state_file = bar_folder(cfg) / "state.json"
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
                   "SYSTEM 1 SIDE BAR - DIAGNOSTIC REPORT\n"
                   "What should happen: the app starts this program; it joins the 'systems Edge' (the Edge window the tool\n"
                   "opens, debugging port from setup) and draws a panel on the right of every tab on the System 1 host.\n"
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
            P.write_json(self.state_file, {**self.state, "at": P.now()})
        except Exception:
            pass


# ---------------------------------------------------------------------------------------------- the panel's requests

class Bar:
    """What the panel asks for (through the page binding) and the one System 2 run it may start at a time."""

    def __init__(self, cfg, rt, report: Report | None = None):
        self.cfg, self.rt, self.report = cfg, rt, report
        self.status = {"state": "idle", "text": ""}
        self.control = None

    def set(self, state: str, text: str, **extra):
        self.status = {"state": state, "text": text, **extra}
        print(f"{state}: {text}", flush=True)
        if self.report:
            self.report.step(f"System 2 from the panel: {state} - {text}")

    async def handle(self, _source, action: str, data=None):
        if action == "list":
            queue = P.read_json(bar_folder(self.cfg) / "queue.json", {}) or {}
            return {"rows": queue.get("rows", []), "status": self.status}
        if action == "error" and self.report:       # the panel could not draw itself: its own words, redacted
            self.report.step("the panel reported an error inside the page", problem=str(data)[:500])
        if action == "run" and self.status["state"] not in BUSY:
            rows = [r for r in (data or {}).get("rows", []) if isinstance(r, dict)][:500]
            plan = plan_for(rows)
            if not plan["cases"]:
                self.set("failed", "None of the ticked cases has an account number")
            else:
                self.set("checking", "Checking your System 2 sign-in")
                asyncio.create_task(self.run_part2(plan))
        if action == "resume" and self.control and self.status.get("seq"):
            self.control.resume(self.status["seq"])
            self.set("running", "Continuing with your new sign-in")
        return self.status

    async def run_part2(self, plan: dict):
        try:
            paths = P.Paths.new_run(self.cfg.runtime_root, self.cfg.cases_root).create()
            P.write_json(paths.plan, plan)
            control = self.control = P.Control(paths)
            proc = RP.start_part("part2", paths, self.rt)
            seq, end = control.request_check(), time.monotonic() + CHECK_SECONDS
            while (ans := control.check_answer("part2", seq)) is None:
                if proc.poll() is not None or time.monotonic() > end:
                    control.stop("qc-bar", "System 2 did not answer its sign-in check")
                    return self.set("failed", "System 2 did not start - see logs\\part2.log in the run folder")
                await asyncio.sleep(0.5)
            if not ans["ok"]:
                control.stop("qc-bar", ans["problem"])
                return self.set("failed", ans["problem"])
            control.go()
            n = len(plan["cases"])
            self.set("running", f"Fetching {n} account snapshot{'s' * (n != 1)}")
            while not (done := control.is_finished("part2")):
                pause = control.paused()
                if pause and self.status["state"] != "paused":
                    self.set("paused", f"{pause['reason']} - sign in to System 2 in this Edge, then press Continue", seq=pause["seq"])
                elif not pause and self.status["state"] == "paused":
                    self.set("running", f"Fetching {n} account snapshot{'s' * (n != 1)}")
                if proc.poll() is not None and not control.is_finished("part2"):
                    return self.set("failed", "System 2 stopped - see logs\\part2.log in the run folder")
                await asyncio.sleep(1)
            failed = int(done.get("failed") or 0)
            problem = done.get("denied") or done.get("error")
            if problem:
                return self.set("failed", f"System 2 stopped: {problem}")
            ready = n - failed
            self.set("done", f"Completed - {ready} of {n} account snapshot{'s' * (n != 1)} ready"
                     + (f", {failed} failed (their pages are in the logs)" if failed else ""), run=paths.run.name)
        except Exception as exc:                    # the panel must always come back to a state you can act on
            self.set("failed", f"The System 2 run could not start ({type(exc).__name__})")


# ---------------------------------------------------------------------------------------------- every tab, every 3 s

async def look(page, origin: str, report: Report) -> dict:
    """One tab: is it System 1 (or does it hold System 1 in a frame), is the panel there - and if not, draw it."""
    url = page.url
    system1 = url.startswith(origin)
    framed = not system1 and any(f.url.startswith(origin) for f in page.frames[1:])
    row = {"host": report.host(url), "system1": system1, "framed": framed, "bar": False, "note": ""}
    if not (system1 or framed):
        return row
    try:
        row["bar"] = await asyncio.wait_for(page.evaluate(HAS_BAR), 5)
        if not row["bar"]:
            await asyncio.wait_for(page.evaluate(script_for(origin, anywhere=framed)), 5)
            row["bar"] = await asyncio.wait_for(page.evaluate(HAS_BAR), 5)
            row["note"] = "panel was missing - drawn again" if row["bar"] else "panel was missing and could not be drawn"
    except Exception as exc:
        row["note"] = f"could not look inside the page ({type(exc).__name__}: {str(exc).splitlines()[0][:200]})"
    return row


async def main_async() -> int:
    cfg = sender.load_config()
    s1 = urlparse(getattr(cfg, "system1_url", "") or "")
    origin = f"{s1.scheme}://{s1.netloc}"
    report = Report(cfg, s1.netloc.lower()) if getattr(cfg, "runtime_root", "") else None
    policy, problems = sender.validate_config(cfg)
    if problems:
        print("configuration problems: " + "; ".join(problems), flush=True)
        if report:
            report.step("settings checked", "failed", "; ".join(problems))
        return 1
    rt = sender.bootstrap_storage(cfg, policy)      # TEMP, caches, write guard: nothing on the system drive
    folder = bar_folder(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "stop").unlink(missing_ok=True)
    port = int(cfg.systems_cdp_port)
    try:
        report.step(f"systems Edge (port {port}): {RP.open_systems_edge(cfg, rt, '12')}")
        version = (sender.cdp_http(port, "/json/version", 2) or {}).get("Browser", "unknown")
        report.step(f"browser version: {version}")
        t0 = time.monotonic()
        pw, where, _secs = await sender.start_driver(sender.load_playwright()[0], lambda *a, **k: None,
                                                     bool(cfg.node_executable), refresh=False)
        report.step(f"Playwright driver started from {where} in {time.monotonic() - t0:.1f}s")
    except Exception as exc:
        report.step("opening the systems Edge / Playwright", "failed", f"{type(exc).__name__}: {exc}")
        return 1
    try:
        browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=15000)
        report.step(f"connected: {len(browser.contexts)} browser context(s); the panel is added to the first one")
        context = browser.contexts[0]
        bar = Bar(cfg, rt, report)
        await context.expose_binding("__qcBar", bar.handle)
        await context.add_init_script(script=script_for(origin))   # every System 1 page opened or reloaded from now on
        report.step("panel installed for new System 1 pages; now looking at every tab every 3 s", "ready")
        while not (folder / "stop").exists() and browser.is_connected():
            report.tabs([await look(p, origin, report) for p in list(context.pages)])
            await asyncio.sleep(LOOK_SECONDS)
        report.step("stopping (the app asked, or the systems Edge closed)", "stopped")
        for page in context.pages:                      # leave System 1 exactly as it was
            try:
                await page.evaluate("() => window.__cclaQcBarRemove && window.__cclaQcBarRemove()")
            except Exception:
                pass
    except Exception as exc:
        report.step("the side bar stopped on an error", "failed", f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        await pw.stop()                                 # disconnects only: the systems Edge stays open
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
