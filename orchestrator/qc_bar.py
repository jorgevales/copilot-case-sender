#!/usr/bin/env python3
"""THE SYSTEM 1 SIDE BAR (QC Dealing) - started by the app (Explore queues -> "Show in System 1 side bar").

Joins the systems Edge (opening it like the menu does) and, on every System 1 tab, draws a retractable panel on the
right with the QC Dealing cases the app sent (RUNTIME_ROOT\\qc-bar\\queue.json, read again on every look, so a new
paste shows at once).  Tick cases, press "Run System 2": a normal Part 2 run (system2_snapshots.py, the same program
the AI review uses) for their accounts in its own run folder; the panel says when it has completed.
The panel only draws itself: it never clicks, reads or changes anything on System 1's pages.  It ends when the app
writes RUNTIME_ROOT\\qc-bar\\stop (a new review run does that) or this program is closed.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import run_pipeline as RP                          # noqa: E402  the menu's Edge opener and part starter
from run_pipeline import P, sender                 # noqa: E402

BAR_JS = (HERE / "qc_bar.js").read_text("utf-8")
CHECK_SECONDS = 120                                # Part 2's sign-in check should answer by then
BUSY = ("checking", "running", "paused")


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


class Bar:
    """What the panel asks for (through the page binding) and the one System 2 run it may start at a time."""

    def __init__(self, cfg, rt):
        self.cfg, self.rt = cfg, rt
        self.status = {"state": "idle", "text": ""}
        self.control = None

    def set(self, state: str, text: str, **extra):
        self.status = {"state": state, "text": text, **extra}
        print(f"{state}: {text}", flush=True)

    async def handle(self, _source, action: str, data=None):
        if action == "list":
            queue = P.read_json(bar_folder(self.cfg) / "queue.json", {}) or {}
            return {"rows": queue.get("rows", []), "status": self.status}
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


async def main_async() -> int:
    cfg = sender.load_config()
    policy, problems = sender.validate_config(cfg)
    if problems:
        print("configuration problems: " + "; ".join(problems), flush=True)
        return 1
    rt = sender.bootstrap_storage(cfg, policy)      # TEMP, caches, write guard: nothing on the system drive
    folder = bar_folder(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "stop").unlink(missing_ok=True)
    print(f"Systems Edge: {RP.open_systems_edge(cfg, rt, '12')}", flush=True)
    u = urlparse(cfg.system1_url)
    script = BAR_JS.replace("__ORIGIN__", json.dumps(f"{u.scheme}://{u.netloc}"))
    pw, _where, _secs = await sender.start_driver(sender.load_playwright()[0], lambda *a, **k: None,
                                                  bool(cfg.node_executable), refresh=False)
    try:
        browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(cfg.systems_cdp_port)}", timeout=15000)
        context = browser.contexts[0]
        bar = Bar(cfg, rt)
        await context.expose_binding("__qcBar", bar.handle)
        await context.add_init_script(script=script)     # every System 1 page opened or reloaded from now on
        for page in context.pages:                      # and the ones already open
            try:
                await page.evaluate(script)
            except Exception:
                pass
        print("Side bar ready on every System 1 tab", flush=True)
        while not (folder / "stop").exists() and browser.is_connected():
            await asyncio.sleep(1)
        for page in context.pages:                      # leave System 1 exactly as it was
            try:
                await page.evaluate("() => window.__cclaQcBarRemove && window.__cclaQcBarRemove()")
            except Exception:
                pass
    finally:
        await pw.stop()                                 # disconnects only: the systems Edge stays open
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
