#!/usr/bin/env python3
"""COORDINATOR - the daily review's MENU and runs (double-click Run.cmd).

  MENU   1 Full run      System 1 + System 2 together; once every case is done, its Mission Control bundles are
                         prepared - and sent too if you say so at the start (tokens read then, from the token file)
         2 System 1 only (documents)        3 System 2 only (snapshots)        4 System 1 + System 2 (no review)
         5 Mission Control - send the bundles a full run prepared (no BAM Report question)
         6 Setup         7 Check         8 Clean everything (a fresh start: asks you to type CLEAN first)
  (System 1 / System 2 show the names you gave them in setup.)

  Every run:
  1. Asks for the BAM Report (.xlsx; the newest in your BAM Reports folder is offered) and lists the rows excluded
     automatically (Voided ...).
  2. Asks which cases (the 10 run choices, shared/run_scope.py).
  3. Warns about cases already done before (the already-done log, shared/done_log.py) and asks once:
     Enter = run them all again, 1 = skip them, 2 = show the list first.
  4. Opens the systems Edge when System 1 or 2 is in the run, starts them as background programs (they wait for go).
  5. Starts Mission Control's console in this window (the sign-in step, progress, the bundles).
  6. Meanwhile hands each complete case over (snapshot copied in, folder moved from .work into CASES_ROOT).
  7. At the end: the daily report (one line per row), the already-done log in Excel, the pipeline report.

Nothing here touches a page: the browser work is in the parts.  shared/pipeline.py describes the files they share.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlparse

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
PROJECT = HERE.parent
for _p in (PROJECT, PROJECT / "1_system1_documents", HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from shared import core as sender                  # noqa: E402  settings, storage rules, Edge helpers
from shared import pipeline as P                   # noqa: E402
from shared import bam_report as BAM                # noqa: E402
from shared import run_scope as RS                  # noqa: E402
from shared import done_log as DL                   # noqa: E402
import handover as H                               # noqa: E402
import studio_visual_cursor as VC                  # noqa: E402  only its clean-up script (stdlib module, no Playwright)

PART_SCRIPTS = {"part1": PROJECT / "1_system1_documents" / "system1_documents.py",
                "part2": PROJECT / "2_system2_snapshots" / "system2_snapshots.py"}
CORE_SCRIPT = PROJECT / "shared" / "core.py"         # setup + check
MISSION_SCRIPT = PROJECT / "3_mission_control" / "mission_control.py"
UI_ENV = "DAILY_REVIEW_UI"                          # set by ui/server.py: questions come from the UI through stdin
EDGE_SECONDS = 30                                # the systems Edge's debugging endpoint should answer by then
STOP_WAIT_SECONDS = 600                            # after System 3 ends: how long Part 1 / Part 2 may take to finish
# This list is the numbered menu. The short name beside each label tells the coordinator what to do after the user picks it.
MENU = [("full", "Full run - {s1} + {s2}, then the Mission Control bundles"),
        ("s1", "{s1} only - download the case documents"),
        ("s2", "{s2} only - capture the account snapshots"),
        ("s12", "{s1} + {s2} - documents and snapshots, no review"),
        ("s3", "Mission Control - send the bundles a full run prepared"),
        ("setup", "Setup - names, pages, folders, Mission Control"),
        ("check", "Check - test the settings (nothing is sent)"),
        ("clean", "Clean everything - delete all bundles, case folders, logs and results (asks first)")]


# Use the names saved in Setup so the menu and progress messages use the same words.
def names_of(cfg) -> dict:
    n = DL.default_names(cfg)
    n["system3"] = "Mission Control"
    return n


def part_names(cfg) -> dict:
    n = names_of(cfg)
    return {"part1": f"{n['system1']} (documents)", "part2": f"{n['system2']} (snapshots)"}


# Check only the settings the selected systems need before starting any work.
def pipeline_problems(cfg, systems: str = "123") -> list:
    out = []
    keys = []
    if "1" in systems:
        keys += [("system1_url", "System 1 inbox page address"), ("system1_brand_text", "System 1 brand text pattern")]
    if "2" in systems:
        keys += [("system2_url", "System 2 signed-in page address"),
                 ("system2_account_page", "System 2 account summary page address"),
                 ("system2_party_marker", "System 2 party profile link text"),
                 ("system2_party_links_page", "System 2 party links page address"),
                 ("system2_customer_summary_page", "System 2 customer summary page address")]
    for key, what in keys:
        if not getattr(cfg, key, ""):
            out.append(f"{what} is not set")
    for key in ("system1_url", "system2_url", "system2_account_page", "system2_party_links_page", "system2_customer_summary_page"):
        if key not in dict(keys):
            continue
        u = urlparse(getattr(cfg, key, "") or "")
        if getattr(cfg, key, "") and (u.scheme not in ("https", "http") or not u.netloc):
            out.append(f"{key} is not a web address")
    if "2" in systems:
        for key, slot in (("system2_account_page", "{account}"), ("system2_party_links_page", "{party}"),
                          ("system2_customer_summary_page", "{customer}")):
            if getattr(cfg, key, "") and slot not in getattr(cfg, key):
                out.append(f"{key} must contain {slot} where the value goes")
        customer = urlparse(getattr(cfg, "system2_customer_summary_page", "") or "")
        home = urlparse(getattr(cfg, "system2_url", "") or "")
        if customer.netloc and home.netloc and customer.netloc.lower() != home.netloc.lower():
            out.append("system2_customer_summary_page must be on the same host as system2_url (the System 2 sign-in)")
        pages = getattr(cfg, "system2_detail_pages", None) or {}
        for name in P.DETAIL_SECTIONS:              # every account-detail page is mandatory for a complete snapshot
            page = pages.get(name, "") if isinstance(pages, dict) else ""
            u = urlparse(page or "")
            if not page:
                out.append(f"System 2 account-detail page '{name}' is not set (run setup)")
            elif u.scheme not in ("https", "http") or not u.netloc:
                out.append(f"System 2 account-detail page '{name}' is not a web address")
            elif "{account}" not in page:
                out.append(f"System 2 account-detail page '{name}' must contain {{account}} where the account number goes")
    if "3" in systems and not MISSION_SCRIPT.is_file():
        out.append("3_mission_control\\mission_control.py is missing from this folder")
    return out


# ---------------------------------------------------------------------------------------------- the questions

# Read answers from the console or from the app, which supplies answers to the same questions.
def ask_line(prompt: str, default: str = "") -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return default


# Show the choices and keep asking until the user selects a listed number or exits.
def menu(cfg) -> str:
    n = names_of(cfg)
    words = {"s1": n["system1"], "s2": n["system2"]}
    while True:
        print("\n" + "=" * 96 + "\nDAILY REVIEW - MENU\n" + "=" * 96)
        for i, (_, text) in enumerate(MENU, 1):
            print(f"  {i}  {text.format(**words)}")
        print("  0  Exit")
        answer = ask_line("Your choice: ", "0")
        if answer == "0":
            return ""
        if answer.isdigit() and 1 <= int(answer) <= len(MENU):
            return MENU[int(answer) - 1][0]
        print("  Please type a number from the menu.")


# Use the BAM Reports location from Setup or the folder beside Run.cmd.
def reports_folder(cfg) -> Path:
    return Path(getattr(cfg, "bam_reports_dir", "") or PROJECT / "BAM Reports")


def ask_report(cfg) -> Path:
    """The newest .xlsx in your BAM Reports folder is offered; Enter takes it, or paste / drag another file."""
    folder = reports_folder(cfg)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    while True:
        newest = BAM.newest_report(folder)
        if newest:
            answer = sender.clean_path(ask_line(f"\nBAM Report: {newest.name}  (from {folder})\n"
                                                "  Press Enter to use it, or paste / drag another .xlsx here: "))
            path = Path(answer) if answer else newest
        else:
            answer = sender.clean_path(ask_line(f"\nNo BAM Report in {folder} yet.\n"
                                                "  Drop it there and press Enter, or paste / drag the .xlsx here: "))
            if not answer:
                if not sys.stdin or sys.stdin.closed:
                    raise sender.SenderError("the BAM Report is needed (no console input)")
                continue
            path = Path(answer)
        if path.is_file() and path.suffix.lower() == ".xlsx":
            return path
        print("  That is not an .xlsx file that can be found - try again.")


# Explain which rows cannot go into the run before the user picks cases.
def print_excluded(excluded: list) -> None:
    if not excluded:
        print("Automatically excluded: none (every row has Process Status 'Ended').")
        return
    print(f"\nAUTOMATICALLY EXCLUDED - {len(excluded)} row(s) are NOT part of any run:")
    for s in excluded:
        print(f"  row {s['row_number']:>4}  {s['iid'] or '(no RequestId)':<32}  {s['reason']}")
    print()


# Find out whether the user wants to repeat work the project has already recorded.
def ask_again(done: dict, systems: str, names: dict, answer=None) -> str:
    """Cases already done before: 'again' (run them all again, the default) or 'skip'."""
    per = {}
    for iid, by in done.items():
        for s, when in by.items():
            per.setdefault(s, []).append(when)
    words = {"system1": "documents downloaded by", "system2": "snapshots captured by", "system3": "sent to"}
    print(f"\nALREADY DONE BEFORE - {len(done)} of the chosen cases:")
    for s in ("system1", "system2", "system3"):
        if s in per:
            print(f"  - {len(per[s])} {words[s]} {names[s]} (last on {max(per[s])[:10]})")
    if answer:
        return "skip" if answer.lower() in ("no", "skip", "1") else "again"
    while True:
        choice = ask_line("  Enter = run them all again,  1 = skip them,  2 = show the list first: ")
        if choice == "2":
            for iid, by in sorted(done.items()):
                print(f"    {iid}  " + ", ".join(f"{names[s]} {when[:16].replace('T', ' ')}" for s, when in sorted(by.items())))
            continue
        if choice == "1":
            return "skip"
        if choice == "":
            return "again"
        print("  Please press Enter, or type 1 or 2.")


# Keep previously sent instructions together when deciding which cases to skip.
def same_bundle(cases: list, sent: set) -> set:
    """Every chosen case in the same Mission Control bundle (Client Number + Sub Worktype) as a case already sent.
    shortcut: the BAM Report's Sub Worktype stands in for System 1's here (not known before the download)."""
    key = lambda c: (c.get("client_number", ""), P.norm_key(c.get("sub_worktype_csv")))
    keys = {key(c) for c in cases if c["iid"] in sent}
    return {c["iid"] for c in cases if key(c) in keys}


# Show what the run is about to do so the user can see the selected work.
def print_plan(plan: dict, names: dict) -> None:
    counts = {}
    for c in plan["cases"]:
        counts[c["needs"]] = counts.get(c["needs"], 0) + 1
    sys_ = plan.get("systems", "123")
    work = "to retrieve" + (" and send" if plan.get("send") else "")
    print(f"PLAN  {counts.get('download', 0)} {work}, {counts.get('send', 0)} complete already (send only), "
          f"{counts.get('done', 0)} nothing to do, {counts.get('held', 0)} held"
          + (f"  |  {plan.get('out_of_scope', 0)} other case(s) of the report are not in this run's choice"
             if plan.get("out_of_scope") else ""))
    print("  Systems in this run: " + " + ".join(names[f"system{s}"] for s in sys_))
    for c in plan["cases"]:
        if c["needs"] == "held":
            print(f"  HELD  {c['iid']}  {c['note']}")


# ---------------------------------------------------------------------------------------------- the systems Edge

# Open the browser session used by the two collection systems and check that it is ready.
class EdgeWithoutPort(sender.SenderError):
    """Edge is already open without the debugging port: Windows hands a new start to that Edge, so no port opens.
    The app offers to reopen it once (your tabs come back); the menu says to close it."""


def edge_running() -> bool:
    """Any msedge.exe running - a window, or Edge's background start-up boost (it also swallows a new start)."""
    if os.name != "nt":
        return False
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq msedge.exe", "/NH"], capture_output=True, text=True).stdout
    return "msedge.exe" in out.lower()


def open_missing_tabs(port: int, urls) -> None:
    pages = [t.get("url", "") for t in sender.cdp_http(port, "/json/list", 1.5) or [] if t.get("type") == "page"]
    for url in urls:
        u = urlparse(url)
        if url and not any(p.startswith(f"{u.scheme}://{u.netloc}") for p in pages):
            sender.cdp_http(port, "/json/new?" + quote(url, safe=":/?&=%#"), 3, method="PUT")


def open_systems_edge(cfg, rt, systems: str = "12", extra=(), restore: bool = False) -> str:
    """Join the systems Edge if it is already open on its port, else start YOUR OWN Edge - its normal profile, so you
    are already signed in (user, 2026-12-11: one Edge for the app, System 1 and System 2, on the port in Settings) -
    with the debugging port.  `restore` brings your last tabs back.  Missing System 1 / System 2 tabs (and `extra`,
    e.g. the app) are opened once.  An Edge already open without the port: EdgeWithoutPort."""
    port = int(cfg.systems_cdp_port)
    urls = [u for s, u in (("1", cfg.system1_url), ("2", cfg.system2_url)) if s in systems] + list(extra)
    payload = sender.cdp_http(port, "/json/version", 0.75)
    if payload:
        if not sender.endpoint_valid(payload, port):
            raise sender.SenderError(f"port {port} is in use by something that is not an Edge debugging endpoint")
        open_missing_tabs(port, urls)
        return "joined (already open)"
    if edge_running():
        raise EdgeWithoutPort(f"Edge is open without the debugging port {port}. Close every Edge window (Edge brings "
                              "your tabs back), then try again - or press 'Reopen Edge' in the app")
    # Loopback only.  Your own profile (no --user-data-dir): Edge writes it where it always does.  The three background
    # switches keep System 1 at full speed while another window is in front (Proposed until confirmed on the VDI).
    flags = [cfg.edge_executable, f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
             "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling",
             "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding"]
    flags += ["--restore-last-session"] if restore else []
    err = open(rt.logs / "edge-systems-stderr.log", "ab")
    quiet = None
    if os.name == "nt":                             # shown without taking the keyboard from your app
        quiet = subprocess.STARTUPINFO()
        quiet.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        quiet.wShowWindow = 4                       # SW_SHOWNOACTIVATE
    subprocess.Popen(flags, cwd=str(rt.work), stdin=subprocess.DEVNULL, stdout=err, stderr=err, startupinfo=quiet,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    end = time.monotonic() + EDGE_SECONDS
    while time.monotonic() < end:
        if sender.endpoint_valid(sender.cdp_http(port, "/json/version", 0.5), port):
            time.sleep(1.5 if restore else 0)       # let your last tabs come back before missing ones are added
            open_missing_tabs(port, urls)
            return "started with your own Edge profile"
        time.sleep(0.1)
    raise sender.SenderError(f"Edge did not open its debugging port {port} within {EDGE_SECONDS}s - Edge may not allow "
                             "debugging on your own profile here (an IT policy, or a newer Edge); see edge-systems-stderr.log")


def reopen_edge(cfg, rt, extra=()) -> str:
    """Your click in the app: close every Edge window and start Edge again with the debugging port and your last tabs."""
    subprocess.run(["taskkill", "/IM", "msedge.exe"], capture_output=True)      # a normal close first (session kept)
    end = time.monotonic() + 10
    while edge_running() and time.monotonic() < end:
        time.sleep(0.5)
    if edge_running():                              # start-up boost / a window that did not close
        subprocess.run(["taskkill", "/F", "/IM", "msedge.exe"], capture_output=True)
        time.sleep(1.5)
    return open_systems_edge(cfg, rt, "12", extra=extra, restore=True)


# ---------------------------------------------------------------------------------------------- the run

# Start a collector as a separate program so the two collectors can work at the same time.
def start_part(part: str, paths: P.Paths, rt):
    """A background program: no console window, no Ctrl+C from this console (stopped through the stop signal)."""
    log = open(paths.sub("logs") / f"{part}.log", "ab")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen([sys.executable, "-B", "-E", "-s", str(PART_SCRIPTS[part]), "--run-dir", str(paths.run)],
                            cwd=str(rt.work), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=flags)


# Keep the on-screen browser pointer in step with the work while the collectors are running.
def sweep_pointer(cfg, procs: dict, control: P.Control) -> str:
    """End of the run: remove Part 1's purple pointer from every tab of the systems Edge - one clean-up script per tab
    over its own loopback DevTools socket (no click, no reload, no tab closed or brought to the front).  Part 1 removes
    its own pointer when it ends; this also covers a Part 1 that crashed or was stopped, a tab its clean-up could not
    reach, and a pointer left by an earlier run.  Never while Part 1 still runs (its pointer then shows real work).
    Safe to repeat: a tab without a pointer is left as it is.  Returns the line it printed."""
    p1 = procs.get("part1")
    if p1 is not None and p1.poll() is None:
        line = "Visual pointer: Part 1 is still finishing - it removes its own pointer when it ends"
    else:
        port = int(cfg.systems_cdp_port)
        tabs = sender.cdp_http(port, "/json/list", 1.5)
        if not isinstance(tabs, list):
            line = "Visual pointer: the systems Edge did not answer - no tab was swept"
        else:
            removed = clean = failed = 0
            for t in tabs:
                if t.get("type") != "page" or not str(t.get("url", "")).startswith(("http://", "https://")):
                    continue
                found = sender.cdp_page_eval(str(t.get("webSocketDebuggerUrl", "")), port, VC.SWEEP, 3.0)
                if found is None:
                    failed += 1
                elif found:
                    removed += 1
                else:
                    clean += 1
            line = (f"Visual pointer: removed from {removed} tab(s) of the systems Edge, none on {clean}"
                    + (f", {failed} did not answer" if failed else ""))
    print(line, flush=True)
    control.event("coordinator", line)
    return line


# Open the Mission Control send step for bundles that were prepared earlier.
def run_mission_send() -> int:
    """Menu 5 with Mission Control: its 'send' in THIS console (the run choice and the token questions), in this same
    Python (user, 2026-12-01: a second Python start from S: added seconds before the first line)."""
    sys.path.insert(0, str(MISSION_SCRIPT.parent))
    import mission_control as MC                    # noqa: E402  (its imports are already loaded here)
    return MC.main(["send"])


# Ask at the start of a full run whether to send the bundles as soon as they are ready.
def ask_send_too(cfg, plan: dict, ask=ask_line, ask_secret=None, early=None):
    """Menu 1 with Mission Control (user, 2026-12-01): send the bundles at the end of this same run?  If yes, BOTH tokens
    are asked now, before any retrieval, and the refresh is tested at once (which route renews the token).
    -> the tokens, or None (prepare only).  The bundles then go 2 runs at most at once."""
    if plan.get("mode") != "full" or not cfg.mission_control_url:
        return None
    sys.path.insert(0, str(MISSION_SCRIPT.parent))
    import mission_control as MC                    # noqa: E402  (its imports are already on the path)
    if ask is ask_line and not MC.keyboard():       # no keyboard (scripted run): prepare only, as before
        return None
    answer = ask("\nSend the bundles to Mission Control at the end of this run too? Enter = yes, n = prepare only "
                 "(send later with menu 5): ", "n").lower()
    if answer in ("n", "no"):
        return None
    print("Mission Control sign-in - now, so everything can be sent when the bundles are ready:")
    tok = MC.finish_sign_in(early, cfg, ask_secret or MC.shown_input)   # the token file's, tested in the background
    if tok is None:
        print("  No token - this run only prepares the bundles (send them later with menu 5).")
    return tok


# Send the bundles that this full run has prepared when the user chose to send at the end.
def run_mission_send_all(paths: P.Paths, tok: dict) -> int:
    """The end of menu 1 'send too': every bundle of this run, no questions.  The tokens go to that process only
    (its environment, never a file); with the AUTOMATIC route it renews them itself."""
    env = dict(os.environ) if tok.get("file") else \
        {**os.environ, "MC_TOKEN": tok.get("v", ""), "MC_REFRESH_TOKEN": tok.get("refresh", "")}   # file: read there
    env["DAILY_REVIEW_COORDINATOR_SEND"] = "1"        # this child runs while the coordinator holds the storage lock
    print("\nSending this run's bundles to Mission Control ...\n", flush=True)
    return subprocess.call([sys.executable, "-B", "-E", "-s", str(MISSION_SCRIPT), "send", "--run", paths.run.name,
                            "--all"], env=env)


# Start or wait for the Mission Control preparation step using this run's folder.
def run_sender(paths: P.Paths, detail, script: Path, early: bool = False) -> int:
    """Mission Control's console in THIS window (the sign-in Enter, progress, the bundles).  Ctrl+C belongs to it.
    `early`: it converts big bundles' files while the downloads go on (A; it reads the token FILE itself)."""
    cmd = [sys.executable, "-B", "-E", "-s", str(script), "run", "--pipeline", str(paths.run)]
    env = {**os.environ, "DAILY_REVIEW_PRECONVERT": "1"} if early else None
    proc = subprocess.Popen(cmd + (["--detail", detail] if detail else []), env=env)
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            continue                                # System 3 handles it; this window just waits for it


# Turn the selected mode into work. This is where the run moves from setup and case choices to collection and review.
def run_mode(cfg, mode: str, args) -> int:
    ui_stop = sender.UiStop()
    ui_stop.check()
    systems = P.MODES[mode]
    names = names_of(cfg)
    problems = pipeline_problems(cfg, systems)
    if problems:
        print("Not set up for this run yet - choose Setup in the menu (or 'Run.cmd setup'):\n  - " + "\n  - ".join(problems))
        return 2
    ctx = sender.context(cfg)                       # validates paths, storage rules (nothing on the system drive)
    if mode == "s3":                                # menu 5: the bundles a full run saved (no BAM Report)
        return run_mission_send()
    early = None                                    # menu 1 + token file: tokens read and refresh tested NOW, in the
    if mode == "full" and cfg.mission_control_url:   # background (user, 2026-12-01)
        sys.path.insert(0, str(MISSION_SCRIPT.parent))
        import mission_control as MC                # noqa: E402
        early = MC.early_sign_in(cfg)
    sender.ensure_dependencies(cfg, ctx.rt, ctx.log)
    ui_stop.check()
    # Read the chosen report, then narrow the case list according to the operator's choices.
    report = Path(sender.clean_path(args.report)) if args.report else ask_report(cfg)
    cases, excluded, warnings = P.read_report(report)
    if str(report) != cfg.last_csv_path:
        cfg.last_csv_path = str(report)
        try:                                        # a convenience only
            sender.save_config(cfg)
        except (sender.StorageError, sender.PersistenceError):
            pass
    print(f"\nBAM Report '{report.name}': {len(cases) + len(excluded)} row(s) - {len(cases)} can be reviewed.")
    for w in warnings:
        print(f"  NOTE: {w}")
    print_excluded(excluded)
    scope = RS.from_text(args.scope, cases, excluded) if args.scope else RS.choose(cases, excluded)
    print(f"Run choice: {scope.label} - {len(scope.cases)} case(s).")
    for note in scope.notes:
        print(f"  NOTE: {note}")
    log = DL.DoneLog(cfg.runtime_root, "coordinator")
    watched = "123"
    before = log.done_before([c["iid"] for c in scope.cases],
                             [f"system{s}" for s in systems if s in watched])
    rerun, skip = set(), set()
    if before:
        if ask_again(before, systems, names, args.again) == "again":
            rerun = set(before)
            print(f"  {len(rerun)} case(s) will be run again.")
        else:
            skip = set(before)
            skip |= same_bundle(scope.cases, {i for i, by in before.items() if "system3" in by})   # whole bundle or nothing
            print(f"  {len(skip)} case(s) skipped" + (" (with every case of a Mission Control bundle already sent)"
                                                    if len(skip) > len(before) else "") + ".")
    ui_stop.check()
    ui_run = os.environ.get(sender.UI_RUN_NAME) if ui_stop.path else None
    paths = (P.Paths(cfg.runtime_root, cfg.cases_root, Path(cfg.runtime_root) / "pipeline" / "runs" / ui_run)
             if ui_run else P.Paths.new_run(cfg.runtime_root, cfg.cases_root)).create()
    # Write down what the selected cases need so the other parts can read the same plan.
    plan = H.build_plan(scope.cases, excluded, paths,
                        systems=systems, rerun=rerun, skip=skip,
                        extra={"bam": report.name, "scope": scope.label, "out_of_scope": len(cases) - len(scope.cases),
                               "rerun": sorted(rerun), "mode": mode,
                               "relationship_hours": getattr(cfg, "relationship_hours", 2)})
    ui_stop.check()
    previous = getattr(args, "previous_files", None)
    if rerun and previous is None and args.again is None and sys.stdin.isatty():
        previous = ("delete" if ask_line("  Type DELETE to permanently delete files being replaced, "
                                         "or press Enter to archive them: ") == "DELETE" else "archive")
    for line in H.set_aside_for_rerun(paths, plan, delete_previous=previous == "delete"):
        print(line)
    P.write_json(paths.plan, plan)
    print_plan(plan, names)
    control = P.Control(paths)
    try:                                            # the pipeline report shows only this run's systems Edge lines
        edge_offset = (paths.logs / "edge-systems-stderr.log").stat().st_size
    except OSError:
        edge_offset = 0
    if not any(c["needs"] in ("download", "send") for c in plan["cases"]):
        print("\nNothing to do in this run.")
        return finish(paths, plan, control, 0, cfg=cfg, log=log)
    send_too = getattr(args, "send_too", None)
    tok = None if send_too == "no" else ask_send_too(cfg, plan, early=early, **(
        {"ask": lambda *_: ""} if send_too == "yes" else {}))          # "" = Enter = yes
    if tok is not None:
        plan["mc_send_after"] = True                # the Mission Control console says so on its banner
        P.write_json(paths.plan, plan)
    ui_stop.check()
    # Start the required collection programs and keep track of them while cases are handed over.
    procs = {}
    if plan["parts"]["part1"] or plan["parts"]["part2"]:
        shown = " and ".join(names[f"system{s}"] for s in "12" if plan["parts"][f"part{s}"])
        used = "".join(s for s in "12" if plan["parts"][f"part{s}"])
        print(f"\nSystems Edge: {open_systems_edge(cfg, ctx.rt, used)} on port {cfg.systems_cdp_port} - sign in to "
              f"{shown} there" + (f" (keep ONE {names['system1']} tab)." if plan["parts"]["part1"] else "."))
        ui_stop.check()
        for part in ("part1", "part2"):
            if plan["parts"][part]:
                procs[part] = start_part(part, paths, ctx.rt)
    hand = H.Handover(paths, control, plan,
                      alive=lambda part: part in procs and procs[part].poll() is None, done_log=log)
    quit_ = threading.Event()

    def coordinate():
        while not quit_.is_set():
            try:
                if hand.step():
                    return
            except Exception as exc:             # the hand-over never crashes the run silently
                control.event("coordinator", f"hand-over problem: {type(exc).__name__}: {exc}")
            quit_.wait(0.5)
    worker = threading.Thread(target=coordinate, daemon=True)
    worker.start()
    who = names["system3"] if "3" in systems else "the run's console"
    print(f"\nStarting {who} ...\n", flush=True)
    convert_early = bool(tok and tok.get("file") and getattr(cfg, "mission_control_convert_url", ""))   # A: send too + file
    code = run_sender(paths, args.detail, MISSION_SCRIPT, convert_early)
    if code != 0 or not control.feed_closed():
        control.stop("coordinator", f"{who} ended (code {code})")
    quit_.set()
    worker.join(5)
    t0 = time.monotonic()
    pn = part_names(cfg)
    while any(p.poll() is None for p in procs.values()) and time.monotonic() - t0 < STOP_WAIT_SECONDS:
        busy = [pn[k] for k, p in procs.items() if p.poll() is None]
        print(f"Waiting for {', '.join(busy)} to finish its current step ...", flush=True)
        for _ in range(20):
            if all(p.poll() is not None for p in procs.values()):
                break
            time.sleep(0.5)
    if (control.stopped() or {}).get("by") == "ui":
        for proc in procs.values():
            if proc.poll() is None:                 # only this run's own workers, after the normal cleanup window
                proc.terminate()
                proc.wait()
    try:                                            # what was made after the hand-over stopped is logged too
        for c in hand.todo:
            hand._note_done(c, P.read_json(paths.downloads / f"{c['iid']}.json"))
    except Exception:                               # noqa: BLE001 - the log never decides the run
        pass
    if procs:                                       # the systems Edge was used: no pointer may stay in its tabs
        sweep_pointer(cfg, procs, control)
    if tok is not None:
        if code == 0 and control.feed_closed() and not control.stopped():
            run_mission_send_all(paths, tok)
        else:
            print("\nMission Control: nothing sent (the run did not finish) - send the bundles with menu 5.")
    # Hand the final outcome to the reporting step.
    return finish(paths, plan, control, code, edge_offset, cfg=cfg, log=log)


# Collect the final statuses, write the reports and tell the user where the results are.
def finish(paths: P.Paths, plan: dict, control: P.Control, code: int, edge_offset=None, cfg=None, log=None) -> int:
    """The daily report: on screen (what needs you) and as a CSV beside the run; the already-done log in Excel; and the
    pipeline report (what System 1 and System 2 saw) in RUNTIME_ROOT\\logs, for review."""
    rows = H.daily_report(paths, plan, control)
    report = H.write_report(rows, paths.runtime_root / "reports", paths.run.name)
    counts = {}
    for r in rows:
        counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    print("\n" + "=" * 96 + "\nDAILY REPORT  " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    print("  " + P.workload_line(rows))
    if plan.get("out_of_scope"):
        print(f"  {plan['out_of_scope']} other case(s) of the BAM Report were not in this run's choice")
    excluded = [r for r in rows if r["outcome"] == P.EXCLUDED]
    if excluded:
        print(f"  AUTOMATICALLY EXCLUDED: {len(excluded)} row(s)")
        for r in excluded:
            print(f"    row {r['row']:>4}  {r['instruction_id'] or '(no RequestId)':<32}  {r['detail']}")
    for r in rows:
        if P.needs_you(r):
            print(f"  row {r['row']:>4}  {r['instruction_id']:<32}  {r['outcome']}  {r['detail']}")
    print(f"Full report (every row): {report}")
    if log is not None and cfg is not None:
        path, main = log.write_xlsx(cfg.cases_root, names_of(cfg))
        if path:
            print(f"Already-done log (Excel): {path}" + ("" if main else
                  f"  ('{DL.XLSX_NAME}' is open in Excel - this copy was written instead)"))
    detail = H.pipeline_report(paths, plan, rows, edge_offset)
    if detail:
        print(f"What System 1 / System 2 saw (for review): {detail}")
    print("=" * 96, flush=True)
    return code


# Run the local setup checks and then check the Mission Control connection separately.
def check(cfg) -> None:
    """The settings + Edge/driver checks, then Mission Control's."""
    subprocess.call([sys.executable, "-B", "-E", "-s", str(CORE_SCRIPT), "check"])
    subprocess.call([sys.executable, "-B", "-E", "-s", str(MISSION_SCRIPT), "check"])


# Menu 8 (user, 2026-12-03): a fresh start.  The tool's own output only: never the settings, the token file, the BAM
# Reports folder, the systems Edge profile or the installed tools.
CLEAN_RUNTIME = ("pipeline", "mission-control", "mission-control-cache", "already_done_log", "logs", "reports", "tmp")   # in RUNTIME_ROOT
CLEAN_CASES_FILES = (DL.XLSX_NAME[:-len(".xlsx")], "Mission Control results ")    # .xlsx in CASES_ROOT starting so


# Find the generated files and folders the cleanup screen may offer to remove.
def clean_targets(cfg) -> list:
    """What 'Clean everything' deletes, as (label for the screen, path): only what exists."""
    rt, cases = Path(cfg.runtime_root), Path(cfg.cases_root)
    found = [(f"RUNTIME_ROOT\\{n}", rt / n) for n in CLEAN_RUNTIME]
    found += [(f"CASES_ROOT\\{n}", cases / n) for n in (P.WORK_DIR, P.DOCUMENT_MAPS_DIR)]
    try:
        entries = sorted(cases.iterdir())
    except OSError:
        entries = []
    for e in entries:                                   # case folders are '<32-hex instruction ID> - <account>'
        iid, dash, _ = e.name.partition(" - ")
        if (dash and P.ID_RE.match(iid) and e.is_dir()) or (
                e.suffix.lower() == ".xlsx" and e.name.startswith(CLEAN_CASES_FILES) and e.is_file()):
            found.append((f"CASES_ROOT\\{e.name}", e))
    protected = [reports_folder(cfg), sender.config_path(), PROJECT / "mission_control_tokens.txt", rt / "profile-systems"]
    protected += [Path(value) for key in ("mission_control_token_file", "dependency_directory",
                                          "driver_cache_dir", "last_csv_path")
                  if (value := getattr(cfg, key, ""))]
    protected = [path.resolve() for path in protected]
    project = PROJECT.resolve()
    targets = []
    for label, path in found:
        root = cases if label.startswith("CASES_ROOT") else rt
        if not path.exists() or sender.is_reparse(path):
            continue
        resolved = path.resolve()
        if resolved != root.resolve() / path.relative_to(root) or resolved == project or resolved in project.parents:
            continue
        if any(resolved == keep or resolved in keep.parents or keep in resolved.parents for keep in protected):
            continue
        targets.append((label, path))
    return targets


def clean_summary(cfg, targets):
    cases_root = Path(cfg.cases_root)
    locations = [label for label, path in targets
                 if path.parent != cases_root or not P.ID_RE.fullmatch(path.name.partition(" - ")[0])]
    return {"count": len(targets), "locations": locations, "caseFolders": len(targets) - len(locations)}


# Show the cleanup list and wait for the word CLEAN before removing the listed items.
def clean_everything(cfg, ask=ask_line) -> int:
    """Lists what will go, deletes it only when you type CLEAN (S: has no Recycle Bin), then says what is left."""
    sender.context(cfg)                             # validates the folders + arms the write guard (approved storage only)
    targets = clean_targets(cfg)
    if not targets:
        print("\nNothing to clean - no bundles, case folders, logs or results were found.")
        return 0
    summary = clean_summary(cfg, targets)
    print("\nCLEAN EVERYTHING - these will be DELETED for good (the S: drive has no Recycle Bin):")
    for label in summary["locations"]:
        print(f"  {label}")
    cases = summary["caseFolders"]
    if cases:
        print(f"  CASES_ROOT: {cases} case folder(s) ('<instruction ID> - <account>')")
    print("Kept: your settings, the token file, the BAM Reports folder, the systems Edge profile and the tools.")
    if ask("Type CLEAN to delete them all, or press Enter to cancel: ").strip().upper() != "CLEAN":
        print("Cancelled - nothing was deleted.")
        return 0
    left = []
    for label, path in targets:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                path.unlink()
            except OSError:
                pass
        if path.exists():
            left.append(label)
    if left:
        print(f"Cleaned, except {len(left)} item(s) still in use (close Excel or other windows, then clean again):\n  "
              + "\n  ".join(left))
        return 1
    print(f"Cleaned: {len(targets)} item(s) deleted. The next run starts fresh.")
    return 0


# Start here when the launcher or app opens this file. Check setup, get the user's choice and hand it to the right part.
def main(argv=None) -> int:
    # Send messages out as they are printed so the app can show questions and progress promptly.
    for stream in (sys.stdout, sys.stderr):
        try:                                        # the UI (ui/server.py) reads each line the moment it is printed
            stream.reconfigure(errors="replace", **({"encoding": "utf-8", "line_buffering": True} if os.environ.get(UI_ENV) else {}))
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Daily review: the menu, or one run (--mode).")
    ap.add_argument("command", nargs="?", choices=["menu", "run", "clean"], help="(the default: the menu)")
    ap.add_argument("--mode", choices=sorted(P.MODES), help="full, s1, s2, s12 or s3 (skips the menu)")
    ap.add_argument("--report", help="the BAM Report .xlsx (else asked)")
    ap.add_argument("--csv", dest="report", help=argparse.SUPPRESS)          # the older name of --report
    ap.add_argument("--scope", help="the run choice in one line, e.g. all, first:5, type:Change of Address")
    ap.add_argument("--again", choices=("yes", "no"), help="cases done before: run again (yes) or skip (no)")
    ap.add_argument("--previous-files", choices=("archive", "delete"), help="what to do with the earlier files replaced by a rerun")
    ap.add_argument("--confirm-clean", choices=("CLEAN",), help=argparse.SUPPRESS)
    ap.add_argument("--detail", choices=("minimal", "full"), help="console detail for this run")
    ap.add_argument("--send-too", choices=("yes", "no"), help="full run: send the bundles at the end too (else asked)")
    args = ap.parse_args(argv)
    try:
        # Set up the project on first use before showing choices that need saved settings.
        if not sender.config_path().exists():
            print("No configuration yet - starting setup first.\n")
            if sender.setup_command():
                return 2
        if args.command == "clean":
            cfg = sender.load_config()
            with sender.storage_job(cfg):
                return clean_everything(cfg, ask=(lambda _: args.confirm_clean) if args.confirm_clean else ask_line)
        # Use the mode supplied by the app or ask the operator to choose one in the console.
        mode = args.mode
        while not mode:
            choice = menu(sender.load_config())
            if not choice:
                return 0
            if choice == "setup":
                sender.setup_command()
                continue
            if choice == "check":
                check(sender.load_config())
                continue
            if choice == "clean":
                cfg = sender.load_config()
                with sender.storage_job(cfg):
                    clean_everything(cfg)
                continue
            mode = choice
        # Start the chosen work after claiming the shared work slot in the part responsible for it.
        cfg = sender.load_config()
        if mode == "s3":                            # the Mission Control command acquires the lock
            return run_mode(cfg, mode, args)
        with sender.storage_job(cfg):
            return run_mode(cfg, mode, args)
    except (P.CsvError, RS.ScopeError) as exc:
        print(f"BAM REPORT PROBLEM: {exc}." if isinstance(exc, P.CsvError) else f"RUN CHOICE PROBLEM: {exc}.")
        return 2
    except sender.StorageError as exc:
        print(f"STORAGE PROBLEM: {exc}. Nothing was written elsewhere.")
        return 3
    except sender.Stopped as exc:
        print(f"Stopped: {exc}.")
        return 3
    except sender.SenderError as exc:
        print(f"ERROR: {exc}")
        return 2
    except KeyboardInterrupt:
        print("Aborted.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
