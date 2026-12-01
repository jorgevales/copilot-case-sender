"""Copilot Case Sender - send instruction-ID case folders to Microsoft 365 Copilot, one fresh chat per case.

One file, read top to bottom.  Sections:
  1. Basics          errors, helpers, stop handling, atomic writes, file lock
  2. Path policy     S: <-> UNC identity, containment, junction checks
  3. Config          defaults, validation, interactive setup
  4. Storage         runtime folders, process-local TEMP, write guard, redaction, logging
  5. State           append-only journal, sent-instructions ledger
  6. Cases           discovery, document inventory, attachment plan
  7. Dependencies    first-launch install of Playwright into a private folder
  8. Browser         Edge launch + CDP connect (Playwright connect_over_cdp), Copilot page adapter
 8b. Visual cursor   optional pointer drawn in the page so a person can follow the run (observation only)
  9. Transaction     upload -> verify -> send -> confirm / reconcile, queue and retries
 10. Commands        setup | check | plan | run

Nothing here sends anything unless `run` is used.  Every path printed or logged is replaced by a
symbolic label (CASES_ROOT, RUNTIME_ROOT ...) and every case by a short alias.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import concurrent.futures
import csv
import ctypes
import datetime
import fnmatch
import functools
import getpass
import hashlib
import json
import ntpath
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import tempfile
import traceback
import time
import types
import unicodedata
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote, urlparse

# --------------------------------------------------------------------------------------------
# 1. BASICS
# --------------------------------------------------------------------------------------------

EXCLUDED_DIR = ".edge-debug-9223"  # browser profile that may sit beside the cases; never case content
WORK_DIR = ".work"                 # Part 1's unfinished downloads (pipeline): never a case until moved out of it
CASE_RE = re.compile(r"^(?P<id>[0-9a-fA-F]{32})(?:\s+-\s+(?P<ref>.*))?$")
REQUIREMENTS = ["playwright==1.64.1",   # pinned; pip resolves their own small dependencies
                "requests==2.32.4", "beautifulsoup4==4.13.4"]   # Part 2 (System 2 snapshots)
# Mission Control bundles only (Audit Trail text, images wrapped in PDF).  Optional: a failed install is reported and
# the run goes on (each Audit Trail is then sent as a document, each image as itself).
OPTIONAL_REQUIREMENTS = ["pypdf==6.1.3", "pillow==12.0.0"]
PIP_WHEEL_JSON = "https://pypi.org/pypi/pip/json"


class SenderError(Exception):
    """Base class; messages must already be safe to show (no paths, no identifiers)."""


class PathError(SenderError): ...
class StorageError(SenderError): ...          # S: / share unavailable: stop, never fall back
class PersistenceError(SenderError): ...      # cannot record state: stop before any further send
class RecoveryRequired(SenderError): ...      # reconnect budget exhausted: durable paused outcome
class ConnectionLost(SenderError): ...        # CDP/target gone (page-level)
class UiError(SenderError): ...               # Copilot page did not behave as expected
class Blocked(SenderError): ...               # deterministic, never retried (config/policy/input)
class AttemptFailed(SenderError): ...         # a retriable, provably-unsent failure
class UploadError(AttemptFailed): ...         # Copilot showed an upload error (recovered in the same attempt first)
class Stopped(SenderError): ...               # user asked to stop (only raised at safe points)


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


LAUNCHED = time.monotonic()      # one clock for the startup lines ("at 12.3s" = seconds since the tool started)


def since_launch() -> str:
    return f"{time.monotonic() - LAUNCHED:.1f}s"


ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"))  # the Copilot editor appends some


def norm_ws(text) -> str:
    """Whitespace-collapsed text without invisible zero-width characters (for exact-content comparison)."""
    return " ".join(str(text or "").translate(ZERO_WIDTH).split())


def clean_path(text) -> str:
    """Accept pasted paths, including 'Copy as path' output with surrounding quotes."""
    text = str(text or "").strip().strip("\"'\u201c\u201d\u2018\u2019").strip()
    return os.path.expandvars(text)


def io_retry(action, what: str, tries: int = 5):
    """Bounded retries for locked/slow files on network storage; raises PersistenceError when exhausted."""
    for i in range(tries):
        try:
            return action()
        except OSError as exc:
            if i == tries - 1:
                raise PersistenceError(f"{what} failed after {tries} tries ({type(exc).__name__})") from exc
            time.sleep(0.15 * (2 ** i))


def write_atomic(path: Path, data, tries: int = 5) -> None:
    """Replace `path` via a temp file *beside it* (same share, never the system Temp), flushed to disk."""
    raw = data.encode("utf-8") if isinstance(data, str) else data

    def action():
        tmp = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex[:8]}")
        try:
            with open(tmp, "wb") as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    io_retry(action, "file replace", tries)


class FileLock:
    """Exclusive byte-range lock on a small file; released automatically if the process dies."""

    def __init__(self, path: Path):
        self.path, self.fh = path, None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                if fh.read(1) == b"":
                    fh.write(b"L")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise SenderError("another instance already controls this runtime (lock is held)") from None
        self.fh = fh

    def release(self) -> None:
        if self.fh:
            try:
                self.fh.close()  # closing drops the OS lock
            finally:
                self.fh = None


class Stopper:
    """Cooperative Ctrl+C: first press = stop at the next safe point, second press = hard abort."""

    def __init__(self):
        self.event = asyncio.Event()
        self.presses = 0
        self.loop = asyncio.get_running_loop()
        signal.signal(signal.SIGINT, self._handler)

    def _handler(self, *_):
        self.presses += 1
        if self.presses > 1:
            raise KeyboardInterrupt
        self.loop.call_soon_threadsafe(self.event.set)
        print("Stop requested: finishing the current safe step (Ctrl+C again aborts immediately).", flush=True)

    @property
    def is_set(self) -> bool:
        return self.event.is_set()

    def check(self) -> None:
        if self.event.is_set():
            raise Stopped("stop requested")

    async def sleep(self, seconds: float) -> None:
        """Interruptible sleep; raises Stopped when stop was requested."""
        if seconds > 0:
            try:
                await asyncio.wait_for(self.event.wait(), seconds)
            except asyncio.TimeoutError:
                pass
        self.check()


async def plain_sleep(seconds: float) -> None:
    """Sleep that ignores stop: used after send_intent, where we must finish confirming."""
    await asyncio.sleep(seconds)


# --------------------------------------------------------------------------------------------
# 2. PATH POLICY  (S: and its UNC backing share are ONE approved storage)
# --------------------------------------------------------------------------------------------

def wnet_universal_name(path: str):
    """Ask Windows which UNC share backs a mapped drive (WNetGetUniversalNameW).

    Returns e.g. r'\\\\server\\share' (the drive root only) or None when the path is not a network
    mapping.  The buffer is resized on ERROR_MORE_DATA; every other error is raised, not swallowed.
    """
    if os.name != "nt":
        return None
    from ctypes import wintypes
    fn = ctypes.WinDLL("mpr", use_last_error=True).WNetGetUniversalNameW
    fn.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    fn.restype = wintypes.DWORD
    size = wintypes.DWORD(1024)
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        rc = fn(path, 1, buf, ctypes.byref(size))  # 1 = UNIVERSAL_NAME_INFO_LEVEL
        if rc == 0:
            unc = ctypes.cast(buf, ctypes.POINTER(ctypes.c_wchar_p))[0]
            return ntpath.splitdrive(unc)[0] or None
        if rc == 234:  # ERROR_MORE_DATA: `size` now holds the required byte count
            continue
        if rc in (1200, 1201, 1203, 1222, 2250):  # not a redirected drive / not connected
            return None
        raise PathError(f"Windows could not resolve the drive mapping (error {rc})")
    raise PathError("drive-mapping lookup kept asking for a bigger buffer")


class PathPolicy:
    """Central path rules.  `parts()` is the one canonical identity used for discovery,
    persistence and de-duplication; `check()` enforces approved storage.

    Why not Path.resolve() alone: it does not tell us that S:\\x and \\\\server\\share\\x are the
    same storage, and it compares nothing by path *components*.
    """

    def __init__(self, approved_root: str, approved_unc_root: str = "", mapper=wnet_universal_name):
        self.mapper, self._cache = mapper, {}
        drive = ntpath.splitdrive(approved_root)[0]
        verified = self._map(drive) if re.fullmatch(r"[A-Za-z]:", drive) else None
        configured = ntpath.splitdrive(approved_unc_root)[0] if approved_unc_root else ""
        if verified and configured and verified.casefold() != configured.casefold():
            raise PathError("approved_unc_root does not match the mapping Windows reports for the drive")
        self.overrides = {}
        if re.fullmatch(r"[A-Za-z]:", drive) and (verified or configured):
            self.overrides[drive.casefold()] = verified or configured
        self.mapping_source = "verified" if verified else ("configured" if configured else "none")
        self.unc_root = verified or configured or ""
        self.approved = self.parts(approved_root)
        self.roots = {self.approved}   # plus the real spelling (8.3 short names, junction-backed roots ...)
        if len(self.approved) > 1 and os.path.exists(approved_root):
            self.roots.add(self.parts(os.path.realpath(approved_root)))

    def _map(self, drive: str):
        if drive.casefold() not in self._cache:
            self._cache[drive.casefold()] = self.mapper(drive + "\\")
        return self._cache[drive.casefold()]

    def parts(self, path) -> tuple:
        p = str(path)
        if p.startswith("\\\\?\\UNC\\"):
            p = "\\\\" + p[8:]
        elif p.startswith("\\\\?\\"):
            p = p[4:]
        drive, rest = ntpath.splitdrive(p.replace("/", "\\"))
        if not drive or not rest.startswith("\\"):
            raise PathError("path must be absolute (drive letter or UNC)")
        if re.fullmatch(r"[A-Za-z]:", drive):
            drive = self.overrides.get(drive.casefold()) or self._map(drive) or drive
        comps = [c for c in ntpath.normpath(rest).split("\\") if c]  # normpath resolves '..' lexically
        return tuple(x.casefold() for x in [drive.rstrip("\\"), *comps])

    def ident(self, path) -> str:
        return "|".join(self.parts(path))

    def inside(self, path, root=None) -> bool:
        p = self.parts(path)
        return any(p[:len(r)] == tuple(r) for r in ([root] if root is not None else self.roots))  # by components

    def check(self, path, label: str) -> Path:
        """Return the path (original spelling kept) or raise.  Rejects unrelated shares and any
        link/junction whose real target leaves approved storage."""
        p = Path(clean_path(path))
        if not self.inside(p):
            raise PathError(f"{label} is outside the approved storage")
        if os.path.lexists(p) and not self.inside(os.path.realpath(p)):
            raise PathError(f"{label} resolves through a link or junction outside the approved storage")
        return p

    def unc_spelling(self, path):
        """The same location spelled through the UNC share, or None when no mapping is known."""
        drive, rest = ntpath.splitdrive(str(path))
        unc = self.overrides.get(drive.casefold())
        return (unc + rest) if unc else None


def is_reparse(path) -> bool:
    try:
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400) or os.path.islink(path)
    except OSError:
        return False


def probe_dir(directory: Path) -> str:
    """Prove a folder is writable AND that replace/read-back work on that storage.  '' = ok."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        a, b = directory / f".probe-{uuid.uuid4().hex[:8]}", directory / f".probe-{uuid.uuid4().hex[:8]}"
        with open(a, "wb") as fh:
            fh.write(b"probe")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(a, b)
        ok = b.read_bytes() == b"probe"
        b.unlink()
        return "" if ok else "read-back mismatch"
    except OSError as exc:
        return type(exc).__name__


# --------------------------------------------------------------------------------------------
# 3. CONFIG
# --------------------------------------------------------------------------------------------

DEFAULTS = {
    "cdp_port": 9333, "result_contract_path": "", "copilot_url": "https://m365.cloud.microsoft/chat", "requested_model": "",
    "instructions_path": "",          # one general review guidance file: 'send-only' runs (the pipeline uses guidance_dir)
    "daily_instructions_path": "",    # daily_review_instructions.md: how Copilot analyses ANY case, attached first to every case
    "recursive_documents": False,
    "completion_mode": "json_result",   # "json_result" = collect + validate Copilot's JSON answer; "submission_only" = V1 (send only)
    "node_executable": "", "dependency_directory": "", "approved_root": "", "approved_unc_root": "",
    "driver_cache_dir": "",           # folder on a LOCAL disk that is NOT the system drive for a fast Playwright driver
                                      # copy; "" = no copy (the driver starts from S:; nothing is written to C:)
    "max_attachments": 20,            # a reference-program setting, NOT proof of your tenant's limit
    "over_limit_mode": "send_partial",  # more files than the limit: "send_partial" (instructions + first files, loud
                                        # warning, left-out count) or "block" (send nothing for that case)
    "max_file_mb": 50,
    "allowed_extensions": [".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".txt", ".md",
                           ".csv", ".rtf", ".html", ".htm", ".json", ".xml", ".eml", ".msg",
                           ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff"],
    "ignore_names": ["~$*", "desktop.ini", "thumbs.db"],   # reported in the manifest, never silent
    "handshake_timeouts": [3, 6, 12, 20, 30],              # seconds, escalating (from the reference)
    "reconnect_budget_seconds": 180, "endpoint_wait_seconds": 90, "login_wait_seconds": 300,
    "op_timeout": 20, "stable_seconds": 1.0, "poll_ms": 150,
    "upload_timeout": 600, "upload_no_progress": 90, "upload_retry_clicks": 2,
    "upload_error_grace_seconds": 3,  # an upload error is looked at again after this pause (it sometimes clears by itself)
    "upload_recoveries": 2,           # then: fresh chat in the same tab + attach again, this many times per attempt (all unsent)
    "send_confirm_seconds": 30, "reconcile_seconds": 45,
    "immediate_retries": 3, "max_attempts": 5,             # a failed case is tried up to 5 times in total
    "warm_tabs": 8, "warm_dwell_seconds": 0.4,             # tabs prepared (and visibly walked through) before the run
    "model_prompt_seconds": 0,                              # 0 = wait for your answer; Enter always takes the default
    "retry_backoff": [2, 5, 15], "persist_retries": 5,
    "console_detail": "minimal",      # "minimal" = queue total, ID being sent + attachments, final status, warnings;
                                      # "full" = every step (uploads, retries, connection details)
    "console_show_ids": True,         # print the real instruction ID on the console (never in the shareable log files)
    "fixup_requests": 3,              # asks for the exact same answer in the right structure, this many times per try
    "answer_overdue_minutes": 20,     # flag a slow answer (never resent); "answer_stable_seconds": text unchanged = finished
    "answer_stable_seconds": 3, "collect_poll_seconds": 2,
    "diagnostics_capture": False,     # screenshots/HTML are SENSITIVE, local-only, off by default
    "visual_cursor": "ask",           # moving cursor in Edge: "ask" at every run, "on" always, "off" never
    "visual_cursor_options": {},      # look and timing overrides, see VISUAL_DEFAULTS (section 8b)
    # The daily pipeline (Run.cmd run): Part 1 System 1 documents + Part 2 System 2 snapshots + this sender.
    "guidance_dir": "",               # one <Sub Worktype>.md per type: the instructions attached for that type
    # System 1 = where the case documents are downloaded from.  Pages are pasted once in setup (never in the code).
    "system1_url": "",                # its inbox page (My Inbox); Part 1 works only on pages under this address
    "system1_viewer_marker": "",      # text that marks a document's viewer link ("" = documents opened one by one)
    "system1_brand_text": "",         # regex: the top-left brand control's text (Part 1 clicks it to go back to My Inbox)
    "system1_brand_html": "",         # regex: the same control's logo markup, used when the text does not match
    # System 2 = where the account snapshots are retrieved from.
    "system2_url": "",                # a page that shows 'logout' when signed in (the sign-in check)
    "system2_account_page": "",       # the account summary page, {account} where the account number goes
    "system2_party_marker": "",       # text found in the links to a linked party's profile page
    "system2_party_links_page": "",   # the page listing a party's other customers/accounts, {party} where its ID goes
    "system2_detail_pages": {},       # the nine account-detail pages (shared.pipeline.DETAIL_SECTIONS), {account} in each
    "system2_customer_summary_page": "",  # the customer summary page (Charity Commission Number), {customer} = Client Number
    "systems_cdp_port": 9223,         # Edge for System 1 + 2 (its own remembered profile); Copilot stays on cdp_port
    "last_csv_path": "",              # the BAM Report used last time
    # Your own names for the two systems (setup; kept in this computer's sender_config.json, so a git pull never
    # changes them).  Shown on screen, in the menu and in your own logs; the shareable reports keep 'System 1/2'.
    "system1_name": "System 1", "system2_name": "System 2",
    "bam_reports_dir": "",            # the folder you drop each BAM Report .xlsx into ("" = <this folder>\BAM Reports)
    # Part 3 = System 3: Mission Control (default), this Copilot sender or the Azure reviewer (3_azure_reviewer/).
    # Endpoints and keys live ONLY in the git-ignored sender_config.json; reports and check show a key as "set" / "not set".
    "reviewer": "mission_control",    # "mission_control" = 3_mission_control (send each case to the company workflow);
                                      # "copilot" = Edge + Microsoft 365 Copilot (this script); "azure" = 3_azure_reviewer
    "mission_control_url": "",        # the REVIEW workflow's /trigger endpoint (https://...); "" = not connected yet: bundles only saved
    "mission_control_convert_url": "",   # the CONVERSION workflow's /trigger endpoint: each document is converted first (menu 5)
    "mission_control_auth": "token",  # "token" (Bearer: MC_TOKEN or pasted at send time, never saved), "key" or "none"
    "mission_control_key": "",        # SECRET: never printed, never in a report
    "mission_control_key_header": "api-key",
    # Refresh token (pasted in menu 5, never saved): where it is exchanged, as in Insomnia ("" = found from the token)
    "mission_control_token_url": "",  # the token address (https://.../token); "" = read from the access token's issuer
    "mission_control_client_id": "",  # "" = the access token's own client ID (azp / appid)
    "mission_control_scope": "",      # "" = the access token's own scopes
    "mission_control_timeout": 120,   # seconds to wait for Mission Control to accept one bundle
    "mission_control_parallel": 4,    # bundles worked on at the same time (menu 5 asks; Enter there = this)
    "mission_control_convert_parallel": 6,   # documents converted at the same time, all bundles together
    "mission_control_read_parallel": 8,      # results read at the same time (while the bundles are still being sent)
    "mission_control_warn_mb": 5,     # a bundle bigger than this is warned about (still sent; the real limit is unknown)
    # Sub Worktypes packed into Mission Control bundles (System 1's labels, compared loosely); others are not sent
    "mission_control_in_scope": ["Change of Signature", "Change of Correspondent", "Change of Mandate",
                                 "Change of Bank Details", "Change of Address"],
    "relationship_hours": 2,          # relationship map: instructions of one customer received this close = one time cluster
    "azure_docintel_endpoint": "",    # Azure Document Intelligence (Layout reads every page)
    "azure_openai_endpoint": "",      # Azure language model (fills each form, reviews the case)
    "azure_auth": "key",              # "key" (typed in setup; the VDI) or "signin" (keyless Azure sign-in; the laptop)
    "azure_docintel_key": "", "azure_openai_key": "",      # SECRET: never printed, never in a report
    "azure_form_model": "", "azure_review_model": "",      # deployment names (the same name twice is fine)
    "azure_docintel_tier": "free",    # "free" (2 pages per request, 500 pages a month) or "paid"
    "azure_parallel_cases": 3, "azure_low_confidence": 0.80,
    "azure_openai_api_version": "",   # only for the classic '/openai/deployments/...' address style; "" = 2024-10-21
    "az_cli_path": "",                # optional: az.cmd for the sign-in route
}
AZURE_KEYS = ("azure_docintel_key", "azure_openai_key")
SECRET_KEYS = AZURE_KEYS + ("mission_control_key",)   # shown as "set" / "not set" wherever settings are listed
REVIEWERS = ("mission_control", "copilot", "azure")
REQUIRED = ["cases_root", "base_message_path", "daily_instructions_path", "python_executable", "edge_executable",
            "runtime_root"]
PATH_KEYS = REQUIRED + ["instructions_path", "result_contract_path", "node_executable", "dependency_directory", "approved_root",
                        "approved_unc_root", "driver_cache_dir", "guidance_dir", "last_csv_path", "az_cli_path",
                        "bam_reports_dir"]
HERE = Path(os.path.abspath(__file__)).parent   # never .resolve(): it turns a mapped drive (S:) into its UNC form
PROJECT = HERE.parent                           # the tool's top folder: Run.cmd, sender_config.json, guidance/, shared/
if str(PROJECT) not in sys.path:                # embedded Python does not add the script folder: shared/ is found here
    sys.path.insert(0, str(PROJECT))
from shared import timing as TM                 # noqa: E402  the four case-timing values of the base message
from shared import review_workbook as WB        # noqa: E402  Copilot review results.xlsx for the human reviewers
from shared.pipeline import SNAPSHOT_SUFFIX      # noqa: E402  Part 2's account snapshot, copied into each case folder
from shared.pipeline import DETAIL_SECTIONS      # noqa: E402  Part 2's nine account-detail pages (asked in setup)
from shared import pipeline as PL               # noqa: E402  the Studio report's case source line of a case's message


def config_path() -> Path:
    return Path(os.environ.get("SENDER_CONFIG") or PROJECT / "sender_config.json")


def load_config(required: bool = True):
    path = config_path()
    try:
        raw = json.loads(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        if required:
            raise SenderError("no configuration yet - run: setup") from None
        raw = {}
    except (OSError, ValueError):
        raise SenderError("configuration file is unreadable or not valid JSON") from None
    merged = {**DEFAULTS, **raw}
    for key in PATH_KEYS:
        merged[key] = clean_path(merged.get(key, ""))
    return types.SimpleNamespace(**merged)


def save_config(cfg) -> None:
    keep = {k: v for k, v in vars(cfg).items() if k in DEFAULTS or k in REQUIRED}
    write_atomic(config_path(), json.dumps(keep, indent=2))


def public_settings(cfg) -> dict:
    """Every setting, for a report or the console: each secret key replaced by "set" / "not set"."""
    items = vars(cfg) if not isinstance(cfg, dict) else cfg
    return {k: (("set" if v else "not set") if k in SECRET_KEYS else v) for k, v in items.items()}


def azure_script() -> Path:
    return PROJECT / "3_azure_reviewer" / "azure_case_reviewer.py"


def ask_secret(prompt: str, current: str) -> str:
    """A key typed without echo (getpass).  Enter keeps the saved one; the value is never printed back."""
    shown = " [set - Enter keeps it]" if current else ""
    try:
        answer = getpass.getpass(f"{prompt} (typed, not shown){shown}: ").strip()
    except EOFError:
        raise SenderError("setup needs an interactive console") from None
    return answer or current


def ask_azure(cur: dict) -> None:
    """Part 3 = the Azure reviewer: endpoints, sign-in kind, keys (only for key), deployments, tier, limits."""
    print("\nAZURE REVIEWER - Document Intelligence reads every page, a language model fills the forms and reviews the case.\n"
          "  On the VDI: FNZ's approved Azure, endpoint + key.  On the laptop: your test Azure, sign-in (no key).")
    cur["azure_docintel_endpoint"] = ask_text("  Document Intelligence endpoint (https://...)", cur.get("azure_docintel_endpoint") or "")
    cur["azure_openai_endpoint"] = ask_text("  Azure language model endpoint (https://...)", cur.get("azure_openai_endpoint") or "")
    auth = ask_text("  How to sign in to Azure: key (the VDI) or signin (your own sign-in, no key)",
                    cur.get("azure_auth") or "key").strip().lower()
    cur["azure_auth"] = auth if auth in ("key", "signin") else "key"
    if cur["azure_auth"] == "key":
        cur["azure_docintel_key"] = ask_secret("  Document Intelligence key", cur.get("azure_docintel_key") or "")
        cur["azure_openai_key"] = ask_secret("  Language model key", cur.get("azure_openai_key") or "")
    else:                                         # no key kept on disk when it is not used
        cur["azure_docintel_key"] = cur["azure_openai_key"] = ""
    cur["azure_form_model"] = ask_text("  Deployment name of the model that fills each form", cur.get("azure_form_model") or "")
    cur["azure_review_model"] = ask_text("  Deployment name of the model that reviews the case (the same name is fine)",
                                         cur.get("azure_review_model") or cur["azure_form_model"])
    tier = ask_text("  Document Intelligence tier: free (2 pages per request, 500 pages a month) or paid",
                    cur.get("azure_docintel_tier") or "free").strip().lower()
    cur["azure_docintel_tier"] = tier if tier in ("free", "paid") else "free"
    value = ask_text("  Cases reviewed at the same time", str(cur.get("azure_parallel_cases") or 3))
    cur["azure_parallel_cases"] = int(value) if value.strip().isdigit() else value
    value = ask_text("  Low-confidence mark: fields read below this are flagged yellow (0 to 1)",
                     str(cur.get("azure_low_confidence") or 0.80))
    try:
        cur["azure_low_confidence"] = float(value)
    except ValueError:
        cur["azure_low_confidence"] = value
    value = ask("  Azure CLI az.cmd (optional; only for signin)", cur.get("az_cli_path") or "", True)
    cur["az_cli_path"] = value
    keys = ", ".join(f"{k}: {'set' if cur.get(k) else 'not set'}" for k in AZURE_KEYS)
    print(f"  Keys: {keys}")


def ask_mission_control(cur: dict) -> None:
    """Part 3 = Mission Control: its endpoint (empty = not connected yet) and how to sign in to it."""
    print("\nMISSION CONTROL - the run's cases are packed into bundles (one customer + one Sub Worktype each) for the\n"
          "  company workflow; a full run prepares them, menu 5 sends them.  Leave the address empty until you have it.")
    cur["mission_control_url"] = ask_text("  Mission Control REVIEW trigger address (https://...; Enter = not connected yet)",
                                          cur.get("mission_control_url") or "", True)
    cur["mission_control_convert_url"] = ask_text("  Mission Control CONVERSION trigger address (https://...)",
                                                  cur.get("mission_control_convert_url") or "", True)
    value = ask_text("  Bundles worked on at the same time (menu 5 asks each time; this is its Enter answer)",
                     str(cur.get("mission_control_parallel") or 1))
    cur["mission_control_parallel"] = int(value) if value.strip().isdigit() else value
    auth = ask_text("  How to sign in: token (asked at send time, or MC_TOKEN), key, or none",
                    cur.get("mission_control_auth") or "token").strip().lower()
    cur["mission_control_auth"] = auth if auth in ("none", "key", "token") else "token"
    scope = ask_text("  Sub Worktypes sent to Mission Control (comma-separated)",
                     ", ".join(cur.get("mission_control_in_scope") or DEFAULTS["mission_control_in_scope"]))
    cur["mission_control_in_scope"] = [s.strip() for s in scope.split(",") if s.strip()]
    if cur["mission_control_auth"] == "key":
        cur["mission_control_key_header"] = ask_text("  Name of the header that carries the key",
                                                     cur.get("mission_control_key_header") or "api-key")
        cur["mission_control_key"] = ask_secret("  Mission Control key", cur.get("mission_control_key") or "")
    else:                                         # no key kept on disk when it is not used
        cur["mission_control_key"] = ""
    if cur["mission_control_auth"] == "token":
        print("  Refresh token (optional, pasted in menu 5): copy these from Insomnia's OAuth 2 tab; Enter = found from the token.")
        cur["mission_control_token_url"] = ask_text("  Access Token URL", cur.get("mission_control_token_url") or "", True)
        cur["mission_control_client_id"] = ask_text("  Client ID", cur.get("mission_control_client_id") or "", True)
        cur["mission_control_scope"] = ask_text("  Scope", cur.get("mission_control_scope") or "", True)
    print(f"  Key: {'set' if cur.get('mission_control_key') else 'not set'}")


RUNS_PATH = re.compile(r"/integrations/teams/([A-Za-z0-9-]+)/workflows/[A-Za-z0-9-]+/trigger/?$")


def mission_control_problems(cfg) -> list:
    """Problems of the Mission Control settings (labels only: never the address or the key in the text)."""
    out = []
    url = str(getattr(cfg, "mission_control_url", "") or "")
    convert = str(getattr(cfg, "mission_control_convert_url", "") or "")
    if url and not convert:
        out.append("mission_control_convert_url is not set (every document is converted before its review is sent)")
    for key, value in (("mission_control_url", url), ("mission_control_convert_url", convert)):
        if not value:
            continue
        u = urlparse(value)
        local = (u.hostname or "") in ("127.0.0.1", "localhost")
        if not u.netloc or not (u.scheme == "https" or (u.scheme == "http" and local)):
            out.append(f"{key} must be an https:// address")
        elif not RUNS_PATH.search(u.path):          # the runs are read back through the team in this address
            out.append(f"{key} must be the workflow's standard trigger address "
                       "(.../integrations/teams/<team>/workflows/<workflow>/trigger)")
    if getattr(cfg, "mission_control_auth", "none") not in ("none", "key", "token"):
        out.append("mission_control_auth must be 'token', 'key' or 'none'")
    elif cfg.mission_control_auth == "key":
        if not getattr(cfg, "mission_control_key", ""):
            out.append("mission_control_key is not set (mission_control_auth is 'key')")
        if not str(getattr(cfg, "mission_control_key_header", "") or "").strip():
            out.append("mission_control_key_header is not set")
    for key, low in (("mission_control_timeout", 5), ("mission_control_parallel", 1)):
        value = getattr(cfg, key, None)
        if not isinstance(value, int) or isinstance(value, bool) or value < low:
            out.append(f"{key} must be a whole number, {low} or more")
    scope = getattr(cfg, "mission_control_in_scope", None)
    if not isinstance(scope, list) or not scope or not all(isinstance(s, str) and s.strip() for s in scope):
        out.append("mission_control_in_scope must be a list of Sub Worktype names")
    mb = getattr(cfg, "mission_control_warn_mb", 5)
    if isinstance(mb, bool) or not isinstance(mb, (int, float)) or mb <= 0:
        out.append("mission_control_warn_mb must be a number above 0")
    hours = getattr(cfg, "relationship_hours", 2)
    if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= 168:
        out.append("relationship_hours must be a number of hours above 0 (at most 168)")
    return out


def azure_problems(cfg) -> list:
    """Problems of the Azure settings (labels only: never an endpoint or a key in the text)."""
    out = []
    for key in ("azure_docintel_endpoint", "azure_openai_endpoint"):
        u = urlparse(getattr(cfg, key, "") or "")
        if u.scheme != "https" or not u.netloc:
            out.append(f"{key} must be an https:// address")
    if cfg.azure_auth not in ("key", "signin"):
        out.append("azure_auth must be 'key' or 'signin'")
    elif cfg.azure_auth == "key":
        out += [f"{k} is not set (azure_auth is 'key')" for k in AZURE_KEYS if not getattr(cfg, k, "")]
    for key in ("azure_form_model", "azure_review_model"):
        if not str(getattr(cfg, key, "") or "").strip():
            out.append(f"{key} (a deployment name) is not set")
    if cfg.azure_docintel_tier not in ("free", "paid"):
        out.append("azure_docintel_tier must be 'free' or 'paid'")
    if not isinstance(cfg.azure_parallel_cases, int) or isinstance(cfg.azure_parallel_cases, bool) or cfg.azure_parallel_cases < 1:
        out.append("azure_parallel_cases must be a whole number, 1 or more")
    if not isinstance(cfg.azure_low_confidence, (int, float)) or not 0 < float(cfg.azure_low_confidence) < 1:
        out.append("azure_low_confidence must be a number between 0 and 1 (e.g. 0.80)")
    if getattr(cfg, "az_cli_path", "") and not Path(cfg.az_cli_path).is_file():
        out.append("az_cli_path was not found")
    return out


def exe_candidates(kind: str):
    pf = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
    if kind == "edge":
        return [Path(p) / "Microsoft/Edge/Application/msedge.exe" for p in pf if p]
    found = [os.environ.get("PLAYWRIGHT_NODEJS_PATH", ""), shutil.which("node") or ""]
    return [Path(p) for p in found if p] + [Path(p) / "nodejs/node.exe" for p in pf if p]


def resolve_file(text: str, hint: str = "") -> Path | None:
    """Forgiving path entry: a folder containing `hint`, or a name missing its extension, also works."""
    p = Path(clean_path(text))
    if p.is_file():
        return p
    if p.is_dir() and hint and (p / hint).is_file():
        return p / hint
    if p.is_dir() and hint == "review_guidance.md" and (p / "instructions.md").is_file():  # older name still found
        return p / "instructions.md"
    for ext in (".md", ".exe"):
        if p.with_name(p.name + ext).is_file():
            return p.with_name(p.name + ext)
    return None


def ask(prompt: str, default: str = "", optional: bool = False) -> str:
    suffix = f" [{default}]" if default else (" (Enter to skip)" if optional else "")
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        raise SenderError("setup needs an interactive console") from None
    return clean_path(answer) if answer else default


def ask_text(prompt: str, default: str = "", optional: bool = False) -> str:
    """Like ask() for URLs and patterns: kept exactly as typed (no %VAR% expansion, no quote stripping)."""
    suffix = f" [{default}]" if default else (" (Enter to skip)" if optional else "")
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        raise SenderError("setup needs an interactive console") from None
    return answer or default


def setup_command() -> int:
    """Paste-your-paths setup.  Re-running keeps current values (Enter) so settings can be edited
    without touching source code.  Quotes around pasted paths are removed automatically."""
    cfg = load_config(required=False)
    cur = vars(cfg)
    print("SETUP - paste each path (quotes are fine). Press Enter to keep the value shown.\n")
    def ask_dir(key, label, create=False, default=""):
        while True:
            value = ask(label, cur.get(key) or default)
            p = Path(value) if value else None
            if p and (p.is_dir() or (create and value)):
                return str(p)
            print("  That folder was not found - try again.")

    def ask_file(key, label, hint="", default=""):
        while True:
            p = resolve_file(ask(label, cur.get(key) or default), hint)
            if p:
                return str(p)
            print("  That file was not found - try again.")

    cur["cases_root"] = ask_dir("cases_root", "Folder that contains the instruction-ID case folders (CASES_ROOT)")
    cur["guidance_dir"] = ask_dir("guidance_dir", "Folder with one instructions file per Sub Worktype (<Sub Worktype>.md)",
                                  default=str(PROJECT / "guidance"))
    value = ask("Path of a general Review guidance .md - only for 'Run.cmd send-only' (Enter = none)",
                cur.get("instructions_path") or "", True)
    cur["instructions_path"] = str(resolve_file(value, "review_guidance.md") or "") if value else ""
    cur["base_message_path"] = ask_file("base_message_path", "Path of the base_message Markdown file (with the four "
                                        "{{...}} case-timing placeholders)", "daily_review_base_message.md")
    cur["daily_instructions_path"] = ask_file("daily_instructions_path", "Path of daily_review_instructions.md (how "
                                              "Copilot analyses every case; attached first to every case)",
                                              "daily_review_instructions.md")
    value = ask("Path of the Result contract .md - the strict JSON answer format (Enter = do not collect answers)",
                cur.get("result_contract_path") or "", True)
    cur["result_contract_path"] = str(resolve_file(value, "result_contract.md") or "") if value else ""
    cur["completion_mode"] = "json_result" if cur["result_contract_path"] else "submission_only"
    cur["python_executable"] = ask_file("python_executable", "Embedded python.exe", "python.exe", sys.executable)
    edge = next((str(p) for p in exe_candidates("edge") if p.is_file()), "")
    cur["edge_executable"] = ask_file("edge_executable", "Installed msedge.exe", "msedge.exe", edge)
    cur["runtime_root"] = ask_dir("runtime_root", "Runtime folder on S: for all tool files (RUNTIME_ROOT; created if missing)",
                                  create=True, default=str(PROJECT / "sender_runtime"))
    value = ask("Folder where you drop each BAM Report .xlsx (created if missing)",
                cur.get("bam_reports_dir") or str(PROJECT / "BAM Reports"))
    cur["bam_reports_dir"] = value
    print("\nThe pages the daily pipeline connects to - pasted once, kept only in this computer's sender_config.json.\n"
          "Your original Part 1 / Part 2 scripts have each value.\n"
          "Each system also gets a NAME of your choice: shown on screen, in the menu and in your own logs. It is saved\n"
          "on this computer only, so updating the project (git pull) never changes it - only running setup again does.\n\n"
          "SYSTEM 1 - where the case documents are downloaded from (Part 1)")
    cur["system1_name"] = ask_text("  Name for System 1", cur.get("system1_name") or "System 1").strip() or "System 1"
    cur["system1_url"] = ask_text("  Its inbox page address (the page that shows My Inbox)", cur.get("system1_url") or "")
    cur["system1_viewer_marker"] = ask_text(
        "  Document viewer marker: the text that names the viewer page in a document's link (the part of the\n"
        "  document link in your original script's Received Documents step; Enter = none, documents are then opened\n"
        "  one by one - slower)",
        cur.get("system1_viewer_marker") or "", True).replace("\\", "")
    cur["system1_brand_text"] = ask_text("  Brand control text pattern (the top-left logo's name, as in your original script)",
                                         cur.get("system1_brand_text") or "")
    cur["system1_brand_html"] = ask_text("  Logo markup pattern (Enter = none)", cur.get("system1_brand_html") or "", True)
    print("\nSYSTEM 2 - where the account snapshots are retrieved from (Part 2)")
    cur["system2_name"] = ask_text("  Name for System 2", cur.get("system2_name") or "System 2").strip() or "System 2"
    cur["system2_url"] = ask_text("  A page address that shows 'logout' when you are signed in", cur.get("system2_url") or "")
    cur["system2_account_page"] = ask_text("  Account summary page address, with {account} where the account number goes",
                                           cur.get("system2_account_page") or "")
    cur["system2_party_marker"] = ask_text("  Text found in the links to a linked party's profile page",
                                           cur.get("system2_party_marker") or "")
    cur["system2_party_links_page"] = ask_text("  A party's links page address, with {party} where the party ID goes",
                                               cur.get("system2_party_links_page") or "")
    print("  The nine account-detail pages, each with {account} where the account number goes:")
    pages = cur.get("system2_detail_pages") or {}
    cur["system2_detail_pages"] = {name: ask_text(f"    {name} page address", pages.get(name) or "") for name in DETAIL_SECTIONS}
    cur["system2_customer_summary_page"] = ask_text(
        "  Customer summary page address (it shows the Charity Commission Number), with {customer} where the\n"
        "  CSV's Client Number goes", cur.get("system2_customer_summary_page") or "")
    who = ask_text("\nSYSTEM 3 - who reviews the cases: mission_control (the company workflow), copilot (Microsoft 365 "
                   "Copilot in Edge) or azure (Azure Document Intelligence + an Azure language model)",
                   cur.get("reviewer") or "mission_control").strip().lower().replace(" ", "_")
    cur["reviewer"] = who if who in REVIEWERS else "mission_control"
    if cur["reviewer"] == "mission_control":
        ask_mission_control(cur)
    if cur["reviewer"] == "azure":
        ask_azure(cur)
        while not cur["result_contract_path"]:       # the Azure reviewer always answers in the contract's format
            print("  The Azure reviewer needs the Result contract .md (its answers are always collected and checked).")
            value = ask("Path of the Result contract .md", "", True)
            cur["result_contract_path"] = str(resolve_file(value, "result_contract.md") or "") if value else ""
        cur["completion_mode"] = "json_result"
    node = next((str(p) for p in exe_candidates("node") if p.is_file()), "")
    value = ask("Node.js node.exe (optional; Enter = use the copy bundled with Playwright)", cur.get("node_executable") or node, True)
    cur["node_executable"] = str(resolve_file(value, "node.exe") or "") if value else ""
    fast = fast_drives()
    value = ask("Folder for a fast Playwright driver copy, on a local disk that is NOT the system drive "
                f"(local disks found: {', '.join(fast) or 'none'}; Enter = no copy)", cur.get("driver_cache_dir", ""), True)
    cur["driver_cache_dir"] = value
    detail = ask("Console output: 1 = minimal (queue total, ID being sent, attachments, result), 2 = full detail",
                 "2" if cur.get("console_detail") == "full" else "1")
    cur["console_detail"] = "full" if detail.strip() == "2" else "minimal"
    if cur["reviewer"] == "copilot":              # the moving cursor is drawn in the Copilot Edge only
        shown = ask("Moving cursor in Edge so you can follow the tool: ask = ask at every run, on = always, off = never",
                    cur.get("visual_cursor") or "ask").strip().lower()
        cur["visual_cursor"] = shown if shown in ("ask", "on", "off") else "ask"
    if ask("Change optional settings (port, URL, model, recursion, limits)? y/N", "n").lower().startswith("y"):
        for key in ("cdp_port", "systems_cdp_port", "copilot_url", "requested_model", "recursive_documents", "max_attachments",
                    "over_limit_mode", "warm_tabs", "dependency_directory", "approved_root", "approved_unc_root"):
            value = ask(f"  {key}", str(cur.get(key, "")), True)
            default = DEFAULTS[key]
            cur[key] = (value.lower() in ("1", "true", "y", "yes") if isinstance(default, bool)
                        else int(value) if isinstance(default, int) and value.isdigit() else value)
    new = types.SimpleNamespace(**{**DEFAULTS, **cur})
    problems = validate_config(new)[1]
    if problems:
        print("\nNot saved - fix these first:\n  - " + "\n  - ".join(problems))
        return 2
    save_config(new)
    print("\nSaved. Next: 'check' (optional) then 'plan' (dry run) then 'run'.")
    return 0


def validate_config(cfg):
    """Return (policy, problems).  Problems use labels only - never the pasted paths."""
    bad = [f"{k} is missing" for k in REQUIRED if not getattr(cfg, k, "")]
    if bad:
        return None, bad
    problems = []
    try:
        approved = cfg.approved_root or (ntpath.splitdrive(cfg.runtime_root)[0] + "\\")
        policy = PathPolicy(approved, cfg.approved_unc_root)
    except PathError as exc:
        return None, [str(exc)]
    for key, kind in (("cases_root", "dir"), ("runtime_root", "dir"), ("instructions_path", "file"),
                      ("base_message_path", "file"), ("daily_instructions_path", "file"), ("result_contract_path", "file"), ("dependency_directory", "dir"),
                      ("guidance_dir", "dir")):
        value = getattr(cfg, key)
        if not value:
            continue
        try:
            policy.check(value, key)
        except PathError as exc:
            problems.append(str(exc))
            continue
        if key != "runtime_root" and key != "dependency_directory":
            ok = Path(value).is_dir() if kind == "dir" else Path(value).is_file()
            if not ok:
                problems.append(f"{key} was not found or is not a {kind}")
    for key in ("python_executable", "edge_executable", "node_executable"):
        value = getattr(cfg, key)
        if value and not Path(value).is_file():  # executables are read/execute only: any drive is fine
            problems.append(f"{key} was not found")
    if getattr(cfg, "driver_cache_dir", "") and (kind := drive_class(cfg.driver_cache_dir)) != "fast":
        problems.append(f"driver_cache_dir must be on a local disk that is not the system drive (it is: {kind})")
    try:  # runtime must never live inside the case parent (every child folder there is a case)
        if policy.inside(cfg.runtime_root, policy.parts(cfg.cases_root)):
            problems.append("runtime_root must be outside CASES_ROOT")
        if policy.inside(cfg.cases_root, policy.parts(cfg.runtime_root)):
            problems.append("CASES_ROOT must be outside runtime_root")
    except PathError as exc:
        problems.append(str(exc))
    if cfg.console_detail not in ("minimal", "full"):
        problems.append("console_detail must be 'minimal' or 'full'")
    if cfg.visual_cursor not in ("ask", "on", "off"):
        problems.append("visual_cursor must be 'ask', 'on' or 'off'")
    if not isinstance(cfg.visual_cursor_options, dict):
        problems.append("visual_cursor_options must be a JSON object")
    if cfg.over_limit_mode not in ("send_partial", "block"):
        problems.append("over_limit_mode must be 'send_partial' or 'block'")
    if cfg.completion_mode not in ("json_result", "submission_only"):
        problems.append("completion_mode must be 'json_result' or 'submission_only'")
    elif cfg.completion_mode == "json_result" and not cfg.result_contract_path:
        problems.append("completion_mode 'json_result' needs result_contract_path (or use 'submission_only')")
    reviewer = getattr(cfg, "reviewer", "copilot")
    if reviewer not in REVIEWERS:
        problems.append("reviewer must be 'mission_control', 'copilot' or 'azure'")
    elif reviewer == "mission_control":
        problems += mission_control_problems(cfg)
    elif reviewer == "azure":
        problems += azure_problems(cfg)
        if not cfg.result_contract_path or cfg.completion_mode != "json_result":
            problems.append("the Azure reviewer needs result_contract_path (its answers are always collected) - run setup")
    if not problems:
        try:
            missing = TM.missing_placeholders(load_message(Path(cfg.base_message_path)))
            if missing:
                problems.append("base_message is missing the case-timing placeholder(s) " + ", ".join(missing)
                                + " - add each one where its value goes")
        except SenderError as exc:
            problems.append(str(exc))
        problems += holidays_of(cfg).problems
    return policy, problems


def holidays_of(cfg) -> "TM.Holidays":
    """England & Wales bank holidays: built in, plus bank_holidays.txt beside daily_review_instructions.md."""
    return TM.Holidays(Path(cfg.daily_instructions_path).parent if getattr(cfg, "daily_instructions_path", "") else None)


def load_message(path: Path) -> str:
    try:
        text = path.read_bytes().decode("utf-8-sig")  # BOM handled
    except UnicodeDecodeError:
        raise PathError("base_message is not valid UTF-8") from None
    except OSError:
        raise PathError("base_message could not be read") from None
    if not text.strip():
        raise PathError("base_message is empty")
    return text


# --------------------------------------------------------------------------------------------
# 4. STORAGE, REDACTION, LOGGING
# --------------------------------------------------------------------------------------------

class Runtime:
    """Every tool-controlled folder, all under RUNTIME_ROOT."""

    DIRS = ("state", "logs", "results", "staging", "temp", "profile", "cache", "downloads", "crashes",
            "diagnostics", "pycache", "pipcache", "work", "locks", "tools")

    def __init__(self, cfg):
        self.root = Path(cfg.runtime_root)
        for name in self.DIRS:
            setattr(self, name, self.root / name)
        self.deps = Path(cfg.dependency_directory) if cfg.dependency_directory else self.root / "deps"
        self.ledger = self.root / "sent_instructions.txt"   # the file YOU may edit (see README)


WRITE_GUARD = {"roots": None}  # set to the approved parts to arm; None = inactive


def _write_guard_hook(event, args):
    """Audit hook: any Python-level write outside approved storage raises instead of happening."""
    roots = WRITE_GUARD["roots"]
    if not roots:
        return
    path = None
    if event == "open":
        mode, flags = args[1] or "r", args[2] or 0
        if any(c in str(mode) for c in "wax+") or (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)):
            path = args[0]
    elif event in ("os.mkdir", "os.remove", "os.rmdir"):
        path = args[0]
    elif event == "os.rename":
        path = (args[0], args[1])
    elif event == "shutil.copyfile":
        path = args[1]
    if path is None:
        return
    for one in (path if isinstance(path, tuple) else (path,)):
        if isinstance(one, int) or str(one).lower() in ("nul", os.devnull):
            continue
        try:                                   # the single permitted exception: the local Playwright driver copy
            here = os.path.normcase(os.path.abspath(os.fsdecode(one)))
            if any(here == e or here.startswith(e + os.sep) for e in WRITE_GUARD.get("extra", ())):
                continue
            if event == "os.mkdir" and any(e.startswith(here + os.sep) for e in WRITE_GUARD.get("extra", ())):
                continue                       # the empty folders leading to it (the first copy creates them)
        except Exception:
            pass
        try:
            inside = WRITE_GUARD["policy"].inside(os.path.abspath(os.fsdecode(one)))
        except Exception:
            inside = False
        if not inside:
            raise StorageError("blocked a write outside the approved storage")


sys.addaudithook(_write_guard_hook)


def bootstrap_storage(cfg, policy: PathPolicy) -> Runtime:
    """Run BEFORE Playwright is imported or any child process starts.  Process-local only:
    USERPROFILE/APPDATA/LOCALAPPDATA are deliberately left alone."""
    rt = Runtime(cfg)
    if (msg := probe_dir(rt.root)):
        raise StorageError(f"runtime storage is not writable ({msg})")
    for name in Runtime.DIRS:
        getattr(rt, name).mkdir(parents=True, exist_ok=True)
    sys.dont_write_bytecode = True
    sys.pycache_prefix = str(rt.pycache)  # -B is the primary switch; this is the belt-and-braces redirect
    env = {"TEMP": rt.temp, "TMP": rt.temp, "TMPDIR": rt.temp, "PYTHONPYCACHEPREFIX": rt.pycache,
           "PIP_CACHE_DIR": rt.pipcache, "npm_config_cache": rt.root / "npm-cache",
           "PLAYWRIGHT_BROWSERS_PATH": rt.root / "pw-browsers", "XDG_CACHE_HOME": rt.root / "cache"}
    os.environ.update({k: str(v) for k, v in env.items()})
    os.environ.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1"})
    shutil.rmtree(rt.root / "driver-node", ignore_errors=True)    # run-from-swap node.exe copy of 2026-10-30: no gain
    if cfg.node_executable:  # must be set before Playwright starts its driver
        os.environ["PLAYWRIGHT_NODEJS_PATH"] = cfg.node_executable
    tempfile.tempdir = str(rt.temp)
    if os.path.normcase(tempfile.gettempdir()) != os.path.normcase(str(rt.temp)):  # verify, don't assume
        raise StorageError("temporary-file redirection did not take effect")
    deps = drive_letter_spelling(str(rt.deps))   # playwright.__file__ (and so the driver path) on the drive letter, not UNC
    if deps not in sys.path:  # embedded Python ignores PYTHONPATH, so add it explicitly
        sys.path.insert(0, deps)
    global DRIVER_CACHE_ROOT
    DRIVER_CACHE_ROOT = Path(cfg.driver_cache_dir) / "playwright-driver" \
        if getattr(cfg, "driver_cache_dir", "") and drive_class(cfg.driver_cache_dir) == "fast" else None
    clean_legacy_driver_copy()                 # before the guard is armed: it is a removal of our own leftovers
    WRITE_GUARD.update(roots=policy.approved, policy=policy,       # the driver copy (if any) is the one extra place
                       extra=[os.path.normcase(os.path.abspath(DRIVER_CACHE_ROOT))] if DRIVER_CACHE_ROOT else [])
    return rt


class Redactor:
    """Replace configured paths, case names/IDs and anything path/ID/URL-shaped with safe labels."""

    GENERIC = [(re.compile(r"\\\\[^\s\"'<>|]+"), "<unc-path>"), (re.compile(r"[A-Za-z]:[\\/][^\s\"'<>|]*"), "<path>"),
               (re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.I), "<url>"), (re.compile(r"\b[0-9a-fA-F]{32}\b"), "<id>")]

    def __init__(self):
        self.literals, self._rx = {}, None
        self.ids = {}   # alias -> real instruction ID (console only, when the user chose to see them)

    def add(self, value, label: str) -> None:
        value = str(value or "")
        if len(value) < 3:
            return
        for v in {value, value.replace("\\", "/"), value.replace("\\", "\\\\"), value.rstrip("\\/")}:
            self.literals[v] = label
        self._rx = None

    def literal(self, text) -> str:
        """Only the registered values (paths, names, IDs); path/URL-shaped text is left alone."""
        text = str(text)
        if self.literals:
            if self._rx is None:
                self._rx = re.compile("|".join(re.escape(k) for k in sorted(self.literals, key=len, reverse=True)), re.I)
            lowered = {k.lower(): v for k, v in self.literals.items()}
            text = self._rx.sub(lambda m: lowered.get(m.group(0).lower(), "<redacted>"), text)
        return text

    def __call__(self, text) -> str:
        text = self.literal(text)
        for rx, label in self.GENERIC:
            text = rx.sub(label, text)
        return text


def safe_exc(redact, exc) -> str:
    """Exception text is a disclosure risk (paths, names): redact, first line, bounded."""
    return redact(f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}")[:240]


def use_colour() -> bool:
    """ANSI colour only on a real console (never in redirected output/log files); honours NO_COLOR."""
    if "NO_COLOR" in os.environ or not sys.stdout.isatty():
        return False
    if os.name == "nt":  # switch on virtual-terminal processing (Windows 10+ consoles)
        try:
            k32 = ctypes.windll.kernel32
            handle, mode = k32.GetStdHandle(-11), ctypes.c_uint32()
            if not k32.GetConsoleMode(handle, ctypes.byref(mode)):
                return False
            k32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            return False
    return True


# What the "minimal" console shows: the queue, the case being sent, its result, and anything the user must act on.
MINIMAL_PHASES = {"queue", "start", "startup", "submitted", "submitted_partial", "submission_uncertain", "preflight_blocked",
                  "failed_exhausted", "WARNING", "at-limit", "attempt-failed", "deferred", "released", "paused",
                  "stopped", "login", "session", "model", "reconnect", "recovered", "dependencies", "fixup", "resubmit",
                  "result_correct", "result_incorrect", "result_inconclusive", "result_invalid", "response_timeout",
                  "refused_chat_blocked", "system1", "system2", "handover", "pipeline"}         # pipeline: Part 1 / Part 2 / hand-over progress


class Log:
    """Console progress + structured redacted event log (shareable).  Real values live only in state/.
    The console may additionally show the real instruction ID (console_show_ids); the log file never does."""

    def __init__(self, rt: Runtime | None, redact: Redactor, detail: str = "full", show_ids: bool = False):
        self.redact, self.file, self.detail, self.show_ids = redact, None, detail, show_ids
        self.events, self.errors, self.console = [], [], []        # in-memory copies for the run report: REAL values, never printed or filed
        self.held, self._lock = None, threading.Lock()              # held: console lines kept back while a question waits for you
        self._fh, self._fh_path, self._file_lock = None, None, threading.Lock()   # the open event log (see __call__)
        if rt:
            self.file = rt.logs / f"events-{datetime.datetime.now():%Y%m%d-%H%M%S}.txt"   # one JSON event per line; .txt so Copilot accepts it as an attachment

    def __call__(self, phase: str, alias: str = "", show_id: str = "", **fields) -> None:
        """`show_id`: the real instruction ID a progress line is about (System 1 / 2 lines have no alias yet) - kept
        as it is on the console when console_show_ids is on; the log file still gets `<id>`."""
        raw = {k: (v if isinstance(v, (str, int, float, bool, type(None))) else str(v)) for k, v in fields.items()}
        self.console.append(f"[{datetime.datetime.now():%H:%M:%S}] {alias or '-':<12} {phase:<18} " + " ".join(f"{k}={v}" for k, v in raw.items()))
        self.events.append({"ts": now(), "phase": phase, "case": alias, "instruction_id": self.redact.ids.get(alias, "") or show_id, **raw})
        shown_fields = None
        if show_id and self.show_ids:
            mark = "\x00instruction\x00"            # survives the redaction, then becomes the real ID again (console only)
            shown_fields = {k: (self.redact(re.sub(re.escape(show_id), mark, v, flags=re.I)).replace(mark, show_id)
                                if isinstance(v, str) else v) for k, v in fields.items()}
        fields = {k: (self.redact(v) if isinstance(v, str) else v) for k, v in fields.items()}
        line = " ".join(f"{k}={v}" for k, v in (shown_fields or fields).items())
        shown = self.redact.ids.get(alias) if self.show_ids else None
        if shown:
            line = f"{line} instruction={shown}".strip()
        text = f"[{datetime.datetime.now():%H:%M:%S}] {alias or '-':<12} {phase:<18} {line}".rstrip()
        shade = {"submitted": "42;97",            # white text on green: sent successfully
                 "submitted_partial": "43;30",    # black on yellow: sent, but some files were left out
                 "WARNING": "43;30", "result_correct": "42;97", "result_incorrect": "41;97",
                 "result_inconclusive": "43;30", "result_invalid": "41;97", "response_timeout": "43;30",
                 "refused_chat_blocked": "41;97"}.get(phase)
        if shade and use_colour():
            text = f"\x1b[{shade}m {text} \x1b[0m"
        if self.detail == "full" or phase in MINIMAL_PHASES:
            self.say(text)
        if self.file:
            try:  # the file stays OPEN (opening it on S: for every line made each console line slow); flushed per line
                with self._file_lock:
                    if getattr(self, "_fh", None) is None or self._fh_path != self.file:
                        if getattr(self, "_fh", None) is not None:
                            self._fh.close()
                        self._fh, self._fh_path = open(self.file, "a", encoding="utf-8"), self.file
                    self._fh.write(json.dumps({"ts": now(), "phase": phase, "case": alias, **fields}) + "\n")
                    self._fh.flush()
            except OSError:
                self._fh = None
                pass  # logging must never decide whether a case is sent; the journal is what matters


    def say(self, text: str) -> None:
        """Print a console line now, or keep it back while a question is on screen (shown in order afterwards)."""
        with self._lock:
            if self.held is not None:
                self.held.append(text)
                return
        print(text, flush=True)

    def hold(self) -> None:
        with self._lock:
            if self.held is None:
                self.held = []

    def release(self, answer_first: bool = False) -> None:
        with self._lock:                  # printed under the lock so newer lines cannot overtake the kept ones
            lines, self.held = self.held or [], None
            if answer_first and lines:
                lines.insert(0, lines.pop())
            for text in lines:
                print(text, flush=True)

    def trace(self, exc: BaseException, where: str = "") -> None:
        """Remember an error with its call frames (file:line function) for the run report."""
        full = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        self.errors.append(f"[{now()}] {where} {type(exc).__name__}: {exc}\n{full}")


CONSOLE = {"log": None}      # the run's Log, so plain progress lines also wait while a question is on screen


def say(text: str) -> None:
    log = CONSOLE["log"]
    if log is not None:
        log.say(text)
    else:
        print(text, flush=True)


def register_redactions(red: Redactor, cfg, policy: PathPolicy | None) -> None:
    labels = {"cases_root": "CASES_ROOT", "runtime_root": "RUNTIME_ROOT", "instructions_path": "REVIEW_GUIDANCE_FILE", "result_contract_path": "RESULT_CONTRACT_FILE",
              "daily_instructions_path": "DAILY_INSTRUCTIONS_FILE",
              "base_message_path": "BASE_MESSAGE_FILE", "python_executable": "PYTHON_EXECUTABLE",
              "edge_executable": "EDGE_EXECUTABLE", "node_executable": "NODE_EXECUTABLE",
              "dependency_directory": "DEPENDENCY_DIR", "approved_root": "APPROVED_ROOT",
              "approved_unc_root": "APPROVED_UNC_ROOT", "driver_cache_dir": "DRIVER_CACHE_DIR", "guidance_dir": "GUIDANCE_DIR",
              "bam_reports_dir": "BAM_REPORTS_DIR", "mission_control_url": "MISSION_CONTROL_ENDPOINT",
              "mission_control_convert_url": "MISSION_CONTROL_CONVERSION_ENDPOINT"}
    for key, label in labels.items():
        red.add(getattr(cfg, key, ""), label)
    for key, label in (("system1_name", "System 1"), ("system2_name", "System 2")):   # your names stay off shared logs
        name = str(getattr(cfg, key, "") or "").strip()
        if len(name) >= 3 and name != label:
            red.add(name, label)
    for key in SECRET_KEYS:                       # a key that slips into any text (an error message) is replaced too
        red.add(getattr(cfg, key, ""), "<secret>")
    if policy and policy.unc_root:
        red.add(policy.unc_root, "APPROVED_UNC_ROOT")
    for env in ("USERNAME", "COMPUTERNAME", "USERDOMAIN"):
        red.add(os.environ.get(env, ""), "<" + env.lower() + ">")


# --------------------------------------------------------------------------------------------
# 5. STATE: append-only journal + sent-instructions ledger
# --------------------------------------------------------------------------------------------

TERMINAL_SENT = ("submitted", "submission_uncertain", "fixup_sent", "result_valid", "result_invalid", "response_timeout",
                 "refused_chat_blocked")


class Journal:
    """Single writer, append-only.  The journal is the truth; state.json is a derived snapshot.

    A crash can leave a half-written last line - replay ignores it.  A retried append reuses its
    sequence number, so replay also ignores duplicates.  If an append cannot be made durable we raise
    PersistenceError and the run stops before any further send.
    """

    def __init__(self, rt: Runtime, retries: int):
        self.path, self.snap, self.retries = rt.state / "journal.txt", rt.state / "state.json", retries   # .txt: attachable to Copilot
        self.lock, self.cases, self.seq = FileLock(rt.state / "writer.lock"), {}, 0
        self.lock.acquire()
        self.replay()

    def replay(self) -> None:
        legacy = self.path.with_name("journal.jsonl")      # written by earlier versions: replayed first, never appended to
        raws = [line for f in (legacy, self.path) if f.exists() for line in f.read_bytes().splitlines()]
        for raw in raws:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if ev["seq"] <= self.seq:
                continue
            self.seq = ev["seq"]
            self._apply(ev)

    def _apply(self, ev: dict) -> None:
        rec = self.cases.setdefault(ev["case"], {"history": 0})
        rec.update({k: v for k, v in ev.items() if k not in ("seq", "ts", "case")})
        rec["history"] += 1

    def record(self, case: str, state: str, **fields) -> dict:
        ev = {"seq": self.seq + 1, "ts": now(), "case": case, "state": state, **fields}
        line = (json.dumps(ev) + "\n").encode("utf-8")

        def append():
            with open(self.path, "ab") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
        io_retry(append, "journal write", self.retries)
        self.seq = ev["seq"]
        self._apply(ev)
        return ev

    def snapshot(self) -> None:
        try:
            write_atomic(self.snap, json.dumps(self.cases, indent=1))
        except PersistenceError:
            pass  # derived file; the journal already holds every transition

    def close(self) -> None:
        self.snapshot()
        self.lock.release()


class Ledger:
    """Plain text list of instruction IDs already sent (one per line).  You may delete a line to allow
    a manual resend; the tool only ever appends.  Format: id<TAB>state<TAB>timestamp."""

    HEADER = ("# Instruction IDs already sent. The tool never sends an ID listed here again.\n"
              "# To resend one manually, delete its line and save. Format: id<TAB>state<TAB>time\n")

    def __init__(self, path: Path, retries: int):
        self.path, self.retries = path, retries

    def read(self) -> dict:
        out = {}
        try:
            text = self.path.read_text("utf-8")
        except FileNotFoundError:
            return out
        except OSError as exc:
            raise PersistenceError("ledger could not be read") from exc
        for line in text.splitlines():
            if line.strip() and not line.startswith("#"):
                bits = line.split("\t")
                out[bits[0].strip().lower()] = bits[1].strip() if len(bits) > 1 else "submitted"
        return out

    def add(self, instruction_id: str, state: str) -> None:
        def append():
            new = not self.path.exists()
            with open(self.path, "ab") as fh:
                if new:
                    fh.write(self.HEADER.encode())
                fh.write(f"{instruction_id.lower()}\t{state}\t{now()}\n".encode())
                fh.flush()
                os.fsync(fh.fileno())
        io_retry(append, "ledger write", self.retries)


def sync_ledger(journal: Journal, ledger: Ledger, log) -> dict:
    """Reconcile journal and ledger at start.  Returns the ledger contents to use.

    * submitted in journal, ledger line never written (crash between the two) -> write the line.
    * ledger line written then deleted by the user -> the case is *released* for a manual resend.
    """
    listed = ledger.read()
    for key, rec in list(journal.cases.items()):
        iid = rec.get("instruction_id", "").lower()
        if rec.get("state") not in TERMINAL_SENT or not iid or iid in listed:
            continue
        if rec.get("ledger_written"):
            journal.record(key, "queued", released=True, attempts=0, ledger_written=False)
            log("released", rec.get("alias", ""), note="ledger line removed by user: eligible again")
        else:
            ledger.add(iid, "uncertain" if rec["state"] == "submission_uncertain" else ("partial" if rec.get("omitted") else "submitted"))
            journal.record(key, rec["state"], ledger_written=True)
            listed[iid] = rec["state"]
    return listed


# --------------------------------------------------------------------------------------------
# 6. CASES: discovery, inventory, attachment plan
# --------------------------------------------------------------------------------------------

class Case:
    def __init__(self, name: str, path: Path, ident: str, salt: str):
        m = CASE_RE.match(name)
        self.name, self.path, self.ident = name, path, ident
        self.key = name.casefold()
        self.id = m.group("id").lower() if m else ""
        self.ref = (m.group("ref") or "") if m else ""
        self.alias = "case-" + hashlib.sha256((salt + self.key).encode()).hexdigest()[:6]
        self.docs, self.ignored, self.problems, self.blocked = [], [], [], ""


def local_salt(rt: Runtime) -> str:
    path = rt.state / "alias-salt.txt"
    if not path.exists():
        write_atomic(path, uuid.uuid4().hex)
    return path.read_text().strip()


def discover(cfg, policy: PathPolicy, salt: str, red: Redactor):
    """Snapshot the queue: immediate child directories of CASES_ROOT, sorted deterministically.

    A failed directory listing raises StorageError - it is never turned into an empty queue.
    """
    try:
        entries = sorted(os.scandir(cfg.cases_root), key=lambda e: e.name.casefold())
    except OSError as exc:
        raise StorageError("CASES_ROOT could not be listed (storage unavailable?)") from exc
    cases, unrecognised, excluded = [], [], 0
    for entry in entries:
        if entry.name.casefold() in (EXCLUDED_DIR.casefold(), WORK_DIR):  # first thing: never touched, even to stat
            excluded += 1
            continue
        try:
            if not entry.is_dir():
                continue
        except OSError:
            continue
        if not CASE_RE.match(entry.name):
            alias = "other-" + hashlib.sha256((salt + entry.name).encode()).hexdigest()[:6]
            red.add(entry.name, alias)
            unrecognised.append(alias)
            continue
        case = Case(entry.name, Path(entry.path), policy.ident(entry.path), salt)
        red.add(case.name, case.alias)
        red.add(case.id, case.alias)
        red.ids[case.alias] = case.id
        red.add(case.ref, case.alias + "-ref")
        cases.append(case)
    def check_one(case):                  # link/junction lookups are network round trips on S:: do them side by side
        try:
            policy.check(case.path, "case folder")
        except PathError as exc:
            case.blocked = str(exc)
    if cases:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(cases))) as pool:
            list(pool.map(check_one, cases))
    by_id = collections.defaultdict(list)
    for c in cases:
        by_id[c.id].append(c)
    for group in by_id.values():
        if len(group) > 1:  # never silently collapse two folders that share an instruction ID
            for c in group:
                c.blocked = c.blocked or f"instruction ID shared by {len(group)} folders"
    return cases, unrecognised, excluded


def _looks_protected(head: bytes, tail: bytes, ext: str) -> bool:
    """Cheap heuristics only (labelled as such in the README)."""
    if ext in (".docx", ".xlsx", ".pptx"):
        return head[:8] == bytes.fromhex("D0CF11E0A1B11AE1")  # OLE container = encrypted OOXML
    if ext == ".pdf":
        return b"/Encrypt" in tail
    return False


def inventory(case: Case, cfg, policy: PathPolicy) -> None:
    """Fill case.docs / ignored / problems.  Never reports a partial inventory as complete."""
    limit = int(cfg.max_file_mb) * 1024 * 1024
    allowed = {e.lower() for e in cfg.allowed_extensions}
    odd = collections.Counter()
    found = []

    def walk(directory: Path, rel: str):
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name.casefold())
        except OSError as exc:
            raise StorageError("a case folder could not be listed (storage unavailable?)") from exc
        for e in entries:
            relname = f"{rel}{e.name}"
            if e.is_dir(follow_symlinks=False) or (e.is_dir() and is_reparse(e.path)):
                if cfg.recursive_documents:
                    if is_reparse(e.path):
                        odd["link not followed"] += 1
                    else:
                        walk(Path(e.path), relname + "/")
                continue
            found.append((relname, Path(e.path), e))

    walk(case.path, "")
    for rel, path, e in sorted(found, key=lambda t: t[0].casefold()):
        if any(fnmatch.fnmatch(path.name.lower(), pat.lower()) for pat in cfg.ignore_names):
            case.ignored.append(rel)
            continue
        try:
            if is_reparse(path):
                policy.check(path, "document")
                if not policy.inside(os.path.realpath(path), policy.parts(case.path)):
                    raise PathError("link leaves the case folder")
            st = path.stat()
            with open(path, "rb") as fh:
                head = fh.read(4096)
                fh.seek(max(0, st.st_size - 4096))
                tail = fh.read(4096)
        except PathError:
            odd["link outside the case"] += 1
            continue
        except OSError:
            odd["unreadable (locked/permission)"] += 1
            continue
        ext = path.suffix.lower()
        if ext not in allowed:
            odd[f"unsupported type {ext or '(none)'}"] += 1
        elif st.st_size == 0:
            odd["empty file"] += 1
        elif st.st_size > limit:
            odd[f"larger than {cfg.max_file_mb} MB"] += 1
        elif _looks_protected(head, tail, ext):
            odd[f"password-protected or not a valid Office file ({rel})"] += 1
        case.docs.append(types.SimpleNamespace(rel=rel, path=path, size=st.st_size, mtime=st.st_mtime_ns, name=path.name))
    case.problems = [f"{n} x {why}" for why, n in sorted(odd.items())]
    if not case.docs and not case.problems:
        case.problems = ["no documents found"]


def build_plan(case: Case, instr, cfg, policy: PathPolicy):
    """Attachment plan -> (plan, left_out).  Instructions exactly once (by canonical identity) + every case
    document.  Over `max_attachments` the behaviour is explicit config: "block" raises Blocked, "send_partial"
    keeps instructions + the first documents (sorted order) and RETURNS what was left out - the caller must
    warn loudly; nothing is ever dropped silently.

    Names in the chip list must be unique, so on a basename clash (case-insensitive) the later entries get a
    deterministic alias `name (2).ext`.  Instructions come first and keep their name.  The plan is stored in
    the journal, so aliases stay reversible.  Source files are never renamed.
    """
    entries, seen_ident = [], set()
    fixed = list(instr) if isinstance(instr, (list, tuple)) else [instr]      # review guidance (+ result contract)
    for doc in fixed + list(case.docs):
        ident = policy.ident(doc.path)
        if ident in seen_ident:
            continue  # the instructions file physically sits inside this case: still attached once
        seen_ident.add(ident)
        entries.append(doc)
    limit, left_out = int(cfg.max_attachments), []
    if len(entries) > limit:
        if cfg.over_limit_mode == "block":
            raise Blocked(f"attachment limit: {len(entries)} files incl. instructions > {limit}")
        entries, left_out = entries[:limit], [d.rel for d in entries[limit:]]
    taken, plan = set(), []
    for doc in entries:
        name, k = doc.name, 1
        while name.casefold() in taken:
            k += 1
            stem, ext = os.path.splitext(doc.name)
            name = f"{stem} ({k}){ext}"
        taken.add(name.casefold())
        plan.append({"rel": doc.rel, "src": str(doc.path), "name": name, "aliased": name != doc.name,
                     "size": doc.size, "mtime": doc.mtime})
    return plan, left_out


def stage_aliases(plan: list, rt: Runtime, attempt_id: str) -> list:
    """Copy ONLY aliased files into a tool-owned staging folder (on RUNTIME_ROOT); everything else is
    uploaded straight from its source path, which is the fast path.  Returns upload paths in order."""
    folder = rt.staging / attempt_id
    paths = []
    for item in plan:
        if not item["aliased"]:
            paths.append(item["src"])
            continue
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".owned-by-case-sender").touch()
        dest = folder / item["name"]
        shutil.copy2(item["src"], dest)
        paths.append(str(dest))
    return paths


def clean_staging(rt: Runtime, attempt_id: str) -> None:
    """Delete only a folder this tool created (marker file present) and only when told it is no longer needed."""
    folder = rt.staging / attempt_id
    if (folder / ".owned-by-case-sender").exists():
        shutil.rmtree(folder, ignore_errors=True)


def files_unchanged(plan: list) -> bool:
    """Detect documents that changed or vanished since the inventory (size + mtime)."""
    for item in plan:
        try:
            st = os.stat(item["src"])
        except OSError:
            return False
        if st.st_size != item["size"] or st.st_mtime_ns != item["mtime"]:
            return False
    return True


def doc_of(path: Path):
    st = path.stat()
    return types.SimpleNamespace(rel="(instructions)", path=path, size=st.st_size, mtime=st.st_mtime_ns, name=path.name)


# --------------------------------------------------------------------------------------------
# 7. DEPENDENCIES  (first launch only; never during the case loop)
# --------------------------------------------------------------------------------------------

def playwright_version():
    try:
        import importlib.metadata as md
        return md.version("playwright")
    except Exception:
        return None


def ensure_dependencies(cfg, rt: Runtime, log) -> None:
    """Install the pinned Playwright into the private dependency folder when missing, then the optional Mission Control
    packages.  Uses the configured interpreter; every cache/target/temp stays under RUNTIME_ROOT."""
    want = REQUIREMENTS[0].split("==")[1]
    missing = [r for r in REQUIREMENTS if not (rt.deps / "{}-{}.dist-info".format(*r.split("=="))).is_dir()]
    # fast path: one lookup per package instead of scanning every sys.path folder
    if missing and not (missing == REQUIREMENTS[:1] and playwright_version() == want):
        log("dependencies", note="first launch: installing pinned packages into the private dependency folder")
        result = pip_install(cfg, rt, REQUIREMENTS, "dependency-install.log")
        import importlib
        importlib.invalidate_caches()
        if result.returncode or playwright_version() != want or any(
                not (rt.deps / "{}-{}.dist-info".format(*r.split("=="))).is_dir() for r in REQUIREMENTS):
            raise SenderError("dependency install failed (details in RUNTIME_ROOT/logs/dependency-install.log; "
                              "compatible wheels may be unavailable for this Python version/architecture)")
    optional = [r for r in OPTIONAL_REQUIREMENTS if not (rt.deps / "{}-{}.dist-info".format(*r.split("=="))).is_dir()]
    if optional:
        log("dependencies", note="installing the Mission Control packages (Audit Trail text, images to PDF)")
        if pip_install(cfg, rt, optional, "dependency-install-optional.log").returncode:
            log("WARNING", note="the Mission Control packages could not be installed (details in RUNTIME_ROOT/logs/"
                                "dependency-install-optional.log) - Audit Trails go as documents, images as themselves")


def pip_install(cfg, rt: Runtime, packages: list, log_name: str):
    """pip install `packages` into RUNTIME_ROOT/deps -> the finished process (its output in RUNTIME_ROOT/logs)."""
    py = cfg.python_executable
    child = dict(os.environ)
    child.pop("PYTHONHOME", None)
    probe = subprocess.run([py, "-B", "-s", "-c", "import pip"], capture_output=True, env=child, cwd=rt.work)
    if probe.returncode == 0:
        pip_cmd = [py, "-B", "-s", "-m", "pip"]
    else:  # embedded Python has no pip: run pip straight from its official wheel (checksum verified)
        wheel = rt.tools / "pip.whl"
        if not wheel.exists():
            with urllib.request.urlopen(PIP_WHEEL_JSON, timeout=60) as r:
                meta = json.load(r)
            files = [u for u in meta["urls"] if u["filename"].endswith("py3-none-any.whl") and not u.get("yanked")]
            if len(files) != 1 or not files[0]["url"].startswith("https://files.pythonhosted.org/"):
                raise SenderError("could not identify the official pip wheel")
            with urllib.request.urlopen(files[0]["url"], timeout=120) as r:
                blob = r.read()
            if hashlib.sha256(blob).hexdigest() != files[0]["digests"]["sha256"]:
                raise SenderError("pip wheel checksum mismatch")
            write_atomic(wheel, blob)
        pip_cmd = [py, "-B", "-s", str(wheel) + os.sep + "pip"]
    rt.deps.mkdir(parents=True, exist_ok=True)
    cmd = pip_cmd + ["install", "--target", str(rt.deps), "--cache-dir", str(rt.pipcache), "--only-binary=:all:",
                     "--disable-pip-version-check", "--no-warn-script-location", "--upgrade", *packages]
    result = subprocess.run(cmd, capture_output=True, text=True, env=child, cwd=rt.work)
    write_atomic(rt.logs / log_name, result.stdout + "\n" + result.stderr)
    return result


def load_playwright():
    from playwright.async_api import async_playwright, Error as PWError, TimeoutError as PWTimeout  # noqa
    return async_playwright, PWError, PWTimeout


# The Playwright driver is node.exe (~90 MB) + its JavaScript package (~13 MB).  Started from S: it is read over the
# network on EVERY run (measured on the VDI: 135.6 s, then 91.3 s).  A verified copy on a local disk starts in seconds.
# NEVER the system drive (user rule, 2026-10-30: a per-user quota there gave "No space left on device"): the copy is
# made only in `driver_cache_dir`, a local non-system disk, and only this public driver - never case data, logs or state.
DRIVER_CACHE_ROOT = None       # set by bootstrap_storage from driver_cache_dir; None = no copy, driver starts from S:
LEGACY_DRIVER_ROOT = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "CopilotCaseSender"
DRIVER_RESERVE_BYTES = 200 * 2**20          # left free on the copy's drive after the copy


def drive_class(path) -> str:
    """'fast' = a fixed local disk that is not the system drive; else 'system', 'network', 'removable' or 'unknown'."""
    if os.name != "nt":
        return "unknown"
    drive = ntpath.splitdrive(os.path.abspath(str(path)))[0]
    if not drive or drive.startswith("\\\\"):
        return "network"
    if os.path.normcase(drive) == os.path.normcase(os.environ.get("SystemDrive") or "C:"):
        return "system"
    try:
        kind = ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")
    except Exception:
        return "unknown"
    return {3: "fast", 4: "network", 2: "removable"}.get(kind, "unknown")


def fast_drives() -> list:
    """Letters of the local, non-system disks of this computer (where driver_cache_dir may go)."""
    if os.name != "nt":
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [f"{chr(65 + i)}:" for i in range(26) if mask >> i & 1 and drive_class(f"{chr(65 + i)}:\\") == "fast"]


def free_for_me(path) -> int | None:
    """Bytes this user may still write there (Windows counts a disk quota in this figure).  None if unknown."""
    try:
        avail = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.GetDiskFreeSpaceExW(str(path), ctypes.byref(avail), None, None):
            return avail.value
    except Exception:
        pass
    return None


def clean_legacy_driver_copy() -> None:
    """Earlier versions copied the driver to the system drive (and a copy cut short by the quota stayed there, using
    it up).  Remove that folder - ours alone, holding nothing but the driver copy; links are never followed."""
    try:
        old = LEGACY_DRIVER_ROOT
        if old.is_dir() and not is_reparse(old) and {p.name for p in old.iterdir()} <= {"playwright-driver"}:
            shutil.rmtree(old, ignore_errors=True)
    except Exception:
        pass


class DriverCache:
    """Local copy of the Playwright driver, checked against the original on S: every run before it is used."""

    def __init__(self, log):
        import importlib.util
        spec = importlib.util.find_spec("playwright")
        self.src = Path(spec.origin).parent / "driver" if spec and spec.origin else None
        self.root = DRIVER_CACHE_ROOT / (playwright_version() or "unknown") if DRIVER_CACHE_ROOT else None
        self.log = log

    def _files(self) -> dict:
        """rel path -> [size, mtime_ns] for node.exe + every package file on S: (stat only, no reading)."""
        out = {"node.exe": None}
        for base, _dirs, names in os.walk(self.src / "package"):
            for n in names:
                out[os.path.relpath(os.path.join(base, n), self.src).replace("\\", "/")] = None
        for rel in out:
            st = os.stat(self.src / rel)
            out[rel] = [st.st_size, st.st_mtime_ns]
        return out

    @staticmethod
    def _sha(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    def ready(self) -> bool:
        """True only if the local copy matches the S: original (same files, sizes, dates) and node.exe is intact."""
        try:
            if os.name != "nt" or self.src is None or self.root is None:
                return False
            man = json.loads((self.root / "manifest.json").read_text("utf-8"))
            if man.get("files") != self._files():
                return False
            for rel, (size, _m) in man["files"].items():
                if os.path.getsize(self.root / rel) != size:
                    return False
            return self._sha(self.root / "node.exe") == man.get("node_sha256")
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def use(self) -> None:
        """Point Playwright at the local copy (its own driver lookup is replaced for this process only)."""
        import playwright._impl._transport as transport
        self._orig = getattr(self, "_orig", None) or transport.compute_driver_executable
        node, cli = str(self.root / "node.exe"), str(self.root / "package" / "cli.js")
        transport.compute_driver_executable = lambda: (node, cli)

    def unuse(self) -> None:
        """Back to the original driver on S: (the local copy was blocked or hung)."""
        if getattr(self, "_orig", None):
            import playwright._impl._transport as transport
            transport.compute_driver_executable = self._orig

    def refresh(self) -> None:
        """Copy the driver from S: to the local disk (background, after the driver has started), verify, publish.
        A copy cut short (run ended) is left as a temporary folder and cleared next time; a failed copy is removed at once."""
        if self.root is None:
            return
        tmp = None
        try:
            before = self._files()
            self.root.parent.mkdir(parents=True, exist_ok=True)
            for old in self.root.parent.glob(".tmp-*"):
                shutil.rmtree(old, ignore_errors=True)
            need, free = sum(size for size, _m in before.values()), free_for_me(self.root.parent)
            if free is not None and free < need + DRIVER_RESERVE_BYTES:
                raise OSError(f"not enough space there for you: {free >> 20} MB free, {need >> 20} MB + "
                              f"{DRIVER_RESERVE_BYTES >> 20} MB reserve needed")
            tmp = self.root.parent / f".tmp-{uuid.uuid4().hex[:8]}"
            for rel in before:
                dest = tmp / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.src / rel, dest)
            if self._files() != before:
                raise OSError("driver on S: changed during the copy")
            for rel, (size, _m) in before.items():
                if os.path.getsize(tmp / rel) != size:
                    raise OSError("copy size mismatch")
            src_sha, tmp_sha = self._sha(self.src / "node.exe"), self._sha(tmp / "node.exe")
            if src_sha != tmp_sha:
                raise OSError("copy checksum mismatch")
            (tmp / "manifest.json").write_text(json.dumps({"files": before, "node_sha256": tmp_sha}), "utf-8")
            if self.root.exists():
                shutil.rmtree(self.root, ignore_errors=True)
            os.replace(tmp, self.root)
            self.log("dependencies", note="Playwright driver copied to the fast drive (driver_cache_dir): the next start will be fast")
        except Exception as exc:                  # an optimisation only: the run is never affected
            if tmp is not None:
                shutil.rmtree(tmp, ignore_errors=True)
            self.log("dependencies", note=f"driver copy on the fast drive not made ({type(exc).__name__}: {exc}); "
                                          "next run starts from S: again")


LOCAL_DRIVER_SECONDS = 30      # the local copy starts in ~1 s; longer means it is blocked or hung -> start from S: instead


def mapped_drives() -> list:
    """[(letter, remote)] for every mapped network drive, e.g. ("S:", "\\\\server\\share").  [] if unknown."""
    out = []
    try:
        mpr, k32 = ctypes.WinDLL("mpr"), ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
        for i in range(26):
            letter = f"{chr(65 + i)}:"
            if mask >> i & 1 and k32.GetDriveTypeW(letter + "\\") == 4:
                buf, size = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
                if mpr.WNetGetConnectionW(letter, buf, ctypes.byref(size)) == 0:
                    out.append((letter, buf.value.rstrip("\\")))
    except Exception:
        pass
    return out


def drive_letter_spelling(path: str) -> str:
    """The same file through its mapped drive letter (S:\\...) instead of \\\\server\\share\\...  Unchanged if no mapped
    drive covers it.  Why: Node looks for a missing module in node_modules of every parent folder, and from a UNC path
    it walks past the share to \\\\server\\node_modules - which Windows treats as a share request and gives up on only
    after ~80 s (VDI 2026-10-30).  From the drive letter the walk ends at S:\\node_modules at once."""
    p = str(path)
    if os.name != "nt" or not p.startswith("\\\\"):
        return p
    hits = [(letter, remote) for letter, remote in mapped_drives()
            if p.lower() == remote.lower() or p.lower().startswith(remote.lower() + "\\")]
    if not hits:
        return p
    letter, remote = max(hits, key=lambda h: len(h[1]))
    return letter + p[len(remote):]


# Do not remove: the driver's WebSocket library otherwise looks for two optional add-ons that are not installed, and
# under a UNC start each missing-module lookup costs ~80 s (VDI 2026-10-30).  Second guard behind the drive letter.
# Given to the driver process only (never os.environ, never system-wide).
DRIVER_ENV = {"WS_NO_BUFFER_UTIL": "1", "WS_NO_UTF_8_VALIDATE": "1"}


def driver_command() -> tuple:
    r"""THE one place that decides how the Playwright driver starts - `check` and the run both call it (never a second
    path computation).  Returns (node, cli, how).  Startup on the network drive, proven on the VDI 2026-10-30:
      - started by its UNC path (\\server\share\...), Node's search for a missing module walks past the share to
        \\server\node_modules, which Windows treats as a share request and gives up on after ~80 s;
      - started by the mapped drive letter (S:\...) the walk ends at S:\node_modules at once (all folders 0.0 s).
    So node.exe and cli.js are always started through the drive letter, never .resolve()d/realpath()ed (that turns a
    mapped drive back into UNC).  No mapped drive covering them in this session = stop, never fall back to UNC.
    The driver process also gets DRIVER_ENV.  Home folder and NODE_PATH are left alone: never the cause."""
    import playwright._impl._transport as transport
    node, cli = (str(p) for p in transport.compute_driver_executable())
    n2, c2 = drive_letter_spelling(node), drive_letter_spelling(cli)
    for label, path in (("node.exe", n2), ("the driver package (cli.js)", c2)):
        if path.startswith("\\\\"):
            raise StorageError(f"{label} would start from a UNC path: no mapped drive letter covers it in this session. "
                               "Map the drive (e.g. S:), then run again - a UNC start costs ~80 s per missing-module lookup")
        if not os.path.isfile(path):
            raise StorageError(f"{label} was not found through the drive letter")
    cwd = os.getcwd()
    if cwd.startswith("\\\\"):                     # the driver inherits this process's working folder
        if drive_letter_spelling(cwd).startswith("\\\\"):
            raise StorageError("the working folder is a UNC path with no mapped drive letter: map the drive, then run again")
        os.chdir(drive_letter_spelling(cwd))
    transport.compute_driver_executable = lambda: (n2, c2)
    if not getattr(transport.get_driver_env, "with_driver_env", False):
        original = transport.get_driver_env

        def with_driver_env() -> dict:
            return {**original(), **DRIVER_ENV}
        with_driver_env.with_driver_env = True
        transport.get_driver_env = with_driver_env
    how = "drive letter" if n2 == node else f"network path \\\\server\\share, started through its drive letter {n2[:2]}"
    return n2, c2, how


async def start_driver(api, log, node_configured: bool, refresh: bool = True):
    """Start the Playwright driver: the verified local copy first (bounded by LOCAL_DRIVER_SECONDS), else node.exe on
    the network drive through its drive letter (driver_command).  Returns (playwright, where, seconds).  A local copy
    that is blocked or hangs is reported by name and the run carries on from the network drive."""
    t0 = time.monotonic()
    cache = DriverCache(log)
    if not node_configured and await asyncio.to_thread(cache.ready):
        cache.use()
        driver_command()                               # driver env only; the local copy is not on the network drive
        try:
            log("startup", note=f"driver: process starting from the local copy (at {since_launch()})")
            pw = await asyncio.wait_for(api().start(), LOCAL_DRIVER_SECONDS)
            return pw, "local copy", time.monotonic() - t0
        except Exception as exc:
            why = (f"did not start within {LOCAL_DRIVER_SECONDS}s" if isinstance(exc, asyncio.TimeoutError)
                   else f"failed ({type(exc).__name__})")
            log("connect", note=f"playwright_driver_start: local copy {why}; starting the driver from S: instead")
            cache.unuse()
    _node, _cli, how = driver_command()
    log("startup", note=f"driver: process starting ({how}) (at {since_launch()})")
    pw = await api().start()
    if refresh and not node_configured and cache.root is not None:
        threading.Thread(target=cache.refresh, daemon=True).start()
    return pw, "configured node" if node_configured else "S:", time.monotonic() - t0


# --------------------------------------------------------------------------------------------
# 8. BROWSER: Edge + CDP, and the Copilot page adapter
# --------------------------------------------------------------------------------------------

BLANK_PAGES = ("edge://newtab", "chrome://newtab", "about:newtab", "chrome-search://", "edge://new-tab-page")
LOSS_MARKERS = ("target closed", "has been closed", "connection closed", "browser has been closed",
                "disconnected", "target page, context or browser", "session closed", "websocket")


def is_loss(exc: BaseException) -> bool:
    return isinstance(exc, ConnectionLost) or any(m in str(exc).lower() for m in LOSS_MARKERS)


def guarded(fn):
    """Translate browser-gone errors into ConnectionLost; slow renderer replies into UiError."""
    @functools.wraps(fn)
    async def wrapper(self, *a, **k):
        try:
            return await fn(self, *a, **k)
        except (SenderError, asyncio.CancelledError):
            raise
        except asyncio.TimeoutError:
            raise UiError("the page did not answer in time (renderer unresponsive?)") from None
        except Exception as exc:
            if is_loss(exc):
                raise ConnectionLost("browser connection or tab was lost") from exc
            raise UiError(f"{type(exc).__name__} while talking to the page") from exc
    return wrapper


class FocusGuard:
    """Keeps Edge from taking the keyboard away from the app you are working in (the terminal, Excel ...).

    Selecting a tab (bring_to_front, /json/activate) or starting Edge can make Windows bring the Edge window to the
    foreground.  Every such call of ours first calls `mark()`; a watcher thread remembers your last non-Edge window
    and, if Edge takes the foreground inside a marked moment, hands it straight back (AttachThreadInput +
    SetForegroundWindow, ~25 ms).  If you click Edge yourself (no mark), nothing is undone.  Windows only; a no-op
    elsewhere and if anything fails."""

    POLL = 0.025

    def __init__(self):
        self.until, self.pids, self.user, self.started, self.names = 0.0, set(), None, False, {}
        self.on = os.name == "nt"
        self.failed = 0               # times Windows refused to give the keyboard back (then tabs are never selected)
        self.elsewhere = False        # you are in another app right now (not Edge)

    def start(self) -> None:
        if self.on and not self.started:
            self.started = True
            threading.Thread(target=self._watch, daemon=True).start()

    def mark(self, seconds: float = 0.8) -> None:
        self.until = max(self.until, time.monotonic() + seconds)

    def skip_front(self) -> bool:
        """Quiet mode: handing focus back failed on this machine and you are in another app - so the tool does not
        select tabs at all (Copilot works in unselected tabs too, a little slower) instead of taking your keyboard."""
        return self.failed > 0 and self.elsewhere

    def add_pid(self, pid) -> None:
        if pid:
            self.pids.add(int(pid))

    def _is_edge(self, pid: int) -> bool:
        if self.pids:
            return pid in self.pids
        if pid not in self.names:              # before our Edge's process id is known: any msedge.exe window
            name = ""
            try:
                k32 = ctypes.windll.kernel32
                h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
                if h:
                    buf, size = ctypes.create_unicode_buffer(520), ctypes.c_ulong(520)
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        name = os.path.basename(buf.value).lower()
                    k32.CloseHandle(h)
            except Exception:
                pass
            self.names[pid] = name == "msedge.exe"
        return self.names[pid]

    def _give_back(self, u32, k32, window) -> None:
        cur = u32.GetForegroundWindow()
        t_cur, t_me = u32.GetWindowThreadProcessId(cur, None), k32.GetCurrentThreadId()
        u32.AttachThreadInput(t_me, t_cur, True)
        try:
            u32.SetForegroundWindow(window)
            u32.BringWindowToTop(window)
        finally:
            u32.AttachThreadInput(t_me, t_cur, False)
        if u32.GetForegroundWindow() != window:
            self.failed += 1          # Windows (or the remote session) refused: switch to quiet mode

    def _watch(self) -> None:
        try:
            from ctypes import wintypes
            u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
            while True:
                h = u32.GetForegroundWindow()
                if h:
                    pid = wintypes.DWORD()
                    u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    self.elsewhere = not self._is_edge(pid.value)
                    if self.elsewhere:
                        self.user = h                                    # your window (kept up to date)
                    elif time.monotonic() < self.until and self.user and u32.IsWindow(self.user):
                        self._give_back(u32, k32, self.user)
                time.sleep(self.POLL)
        except Exception:
            pass                                                         # the guard never affects the run


FOCUS = FocusGuard()


async def front(page) -> None:
    """Select this tab in its Edge window (it renders at full speed) without keeping the keyboard from your app.
    In quiet mode (focus could not be handed back here) the tab is left unselected and works in the background."""
    if FOCUS.skip_front():
        return
    FOCUS.mark()
    try:                                   # never waits on a busy Edge: a slow selection just moves on
        await asyncio.wait_for(page.bring_to_front(), FRONT_SECONDS)
    except asyncio.TimeoutError:
        pass


FRONT_SECONDS = 5
RACE_GAPS = [4, 8, 12, 20, 30]          # seconds between handshake attempts joining the race (never cancelling one)
RACE_MAX_ATTEMPTS = 8


class progress:
    """`async with progress("reading the model list"):` prints "... still <what> (Ns)" every PROGRESS_SECONDS while the
    step runs, so a slow step on the VDI is visible (and named) instead of looking like a hang."""

    def __init__(self, what: str):
        self.what, self.task = what, None

    async def _tick(self):
        t0 = time.monotonic()
        while True:
            await asyncio.sleep(PROGRESS_SECONDS)
            what = self.what() if callable(self.what) else self.what
            say(f"[{datetime.datetime.now():%H:%M:%S}] {'-':<12} {'waiting':<18} still {what} ({time.monotonic() - t0:.0f}s)")

    async def __aenter__(self):
        self.task = asyncio.ensure_future(self._tick())
        return self

    async def __aexit__(self, *exc):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        return False


PROGRESS_SECONDS = 15


LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 127.0.0.1 never goes through a system/corporate proxy


def cdp_http(port: int, path: str, timeout: float = 1.5, method: str = "GET"):
    """One call to Edge's plain HTTP debugging endpoint (loopback, our port only).  None on any failure."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
        with LOOPBACK.open(req, timeout=timeout) as r:
            return json.load(r)
    except Exception:
        return None


def cdp_page_eval(ws_url: str, port: int, expression: str, timeout: float = 3.0):
    """Evaluate one expression in a page over its own DevTools WebSocket (stdlib only: a minimal RFC 6455 client).
    Used before Playwright is connected, to know which tabs are ready.  Loopback + our port only.  None on any failure."""
    reply = cdp_call(ws_url, port, "Runtime.evaluate", {"expression": expression, "returnByValue": True}, timeout)
    return (reply or {}).get("result", {}).get("value")


def cdp_call(ws_url: str, port: int, method: str, params: dict, timeout: float = 3.0, target: str = "page"):
    """One DevTools command over a page's (target="page") or the browser's (target="browser") own WebSocket, stdlib
    only.  Returns the command's result object.  Loopback + our port only.  None on any failure.  Part 2 reads the
    System 2 sign-in cookies this way (Storage.getCookies) instead of starting a second Playwright driver."""
    import base64
    import socket
    import struct
    u = urlparse(ws_url)
    if u.scheme != "ws" or u.hostname not in ("127.0.0.1", "localhost") or u.port != port \
            or not u.path.startswith(f"/devtools/{target}/"):
        return None
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall((f"GET {u.path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = sock.recv(4096)
                if not chunk:
                    return None
                head += chunk
            if b" 101 " not in head.split(b"\r\n", 1)[0]:
                return None
            buf = head.split(b"\r\n\r\n", 1)[1]
            body = json.dumps({"id": 1, "method": method, "params": params}).encode()
            mask = os.urandom(4)
            size = len(body)
            frame = bytes([0x81]) + (bytes([0x80 | size]) if size < 126 else
                                     bytes([0x80 | 126]) + struct.pack(">H", size) if size < 65536 else
                                     bytes([0x80 | 127]) + struct.pack(">Q", size))
            sock.sendall(frame + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(body)))

            def take(n):
                nonlocal buf
                while len(buf) < n:
                    chunk = sock.recv(65536)
                    if not chunk:
                        raise OSError("closed")
                    buf += chunk
                out, buf = buf[:n], buf[n:]
                return out
            message = b""
            while True:
                b0, b1 = take(2)
                n = b1 & 0x7F
                n = struct.unpack(">H", take(2))[0] if n == 126 else struct.unpack(">Q", take(8))[0] if n == 127 else n
                payload = take(n)
                if (b0 & 0x0F) in (0x1, 0x0):
                    message += payload
                    if b0 & 0x80:
                        reply = json.loads(message)
                        if reply.get("id") == 1:
                            return reply.get("result")
                        message = b""
                elif (b0 & 0x0F) == 0x8:
                    return None
    except Exception:
        return None


def cdp_text(port: int, path: str, timeout: float = 1.5) -> str:
    """Like cdp_http for endpoints that answer plain text (e.g. /json/activate).  '' on any failure."""
    try:
        with LOOPBACK.open(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
            return r.read(200).decode("utf-8", "replace")
    except Exception:
        return ""


async def cdp_version(port: int, timeout: float = 1.5):
    return await asyncio.to_thread(cdp_http, port, "/json/version", timeout)


def endpoint_valid(payload, port: int) -> str:
    """Return the browser WebSocket URL only if it is loopback, on our port, and a browser endpoint."""
    ws = urlparse(str((payload or {}).get("webSocketDebuggerUrl", "")))
    if ws.scheme == "ws" and ws.hostname in ("127.0.0.1", "localhost", "::1") and ws.port == port \
            and ws.path.startswith("/devtools/browser/"):
        return ws.geturl()
    return ""


def port_owned_by_profile(profile: Path, payload) -> bool:
    """Is the endpoint on our port driven by OUR dedicated profile (not someone else's debug session)?

    Strong proof: Edge's DevToolsActivePort file inside the profile, when it writes one.  Some Edge
    builds do not, so otherwise we accept that Edge currently holds the profile's `lockfile` (a second
    process cannot open it).  This is a heuristic: it shows our profile is in use by a running Edge, and
    the port is the one we asked that Edge to use.
    """
    try:
        lines = (profile / "DevToolsActivePort").read_text().splitlines()
        return lines[1].strip() == urlparse(payload["webSocketDebuggerUrl"]).path
    except (IndexError, KeyError):
        return False
    except OSError:
        pass
    try:
        open(profile / "lockfile", "rb").close()
        return False  # openable: no running browser holds this profile
    except PermissionError:
        return True
    except OSError:
        return False


async def page_target_id(page) -> str:
    session = None
    try:
        session = await page.context.new_cdp_session(page)
        return str((await session.send("Target.getTargetInfo")).get("targetInfo", {}).get("targetId", ""))
    finally:
        if session:
            try:
                await session.detach()
            except Exception:
                pass


class EdgeBrowser:
    """Dedicated Edge profile on RUNTIME_ROOT + Playwright connect_over_cdp (never a fresh Chromium)."""

    def __init__(self, cfg, rt, policy, log, stop):
        self.cfg, self.rt, self.policy, self.log, self.stop = cfg, rt, policy, log, stop
        self.lock = FileLock(rt.locks / f"controller-{cfg.cdp_port}.lock")
        self.pw = self.browser = self.context = None
        self.generation = 0
        self.api = None
        self.launched = self.attach_logged = False     # launched: this run started Edge itself (else we joined an open one)
        self.tabs_prepared, self.loading = False, []    # prepare_tabs ran (its tabs may still be loading: never open more)
        self.want, self.want_tabs = asyncio.Event(), 1  # how many Copilot tabs the run needs (set once the queue is known)
        self.tour_handoff = asyncio.Event()             # set when the Playwright TabTour takes over from http_tour
        self.phase = "starting"                         # what the connection is doing now (shown by the progress line)
        self.http_ids = []                              # tab ids opened by http_topup

    @property
    def reused(self) -> bool:
        """Joined an Edge that was already open on the port: its prepared Copilot tabs are used, none are added."""
        return not self.launched

    # -- launch -------------------------------------------------------------------------------
    def _variants(self):
        """Which spelling of the profile path Edge gets. Order remembered from the last success."""
        names = ["as_entered"] + (["unc"] if self.policy.unc_spelling(self.rt.profile) else [])
        memo = self.rt.state / "edge-variant.txt"
        if memo.exists() and memo.read_text().strip() in names:
            names.sort(key=lambda n: n != memo.read_text().strip())
        return names

    def _spell(self, path: Path, variant: str) -> str:
        return (self.policy.unc_spelling(path) or str(path)) if variant == "unc" else str(path)

    def _launch(self, variant: str):
        prefs = self.rt.profile / "Default" / "Preferences"
        if not prefs.exists():  # explicit download behaviour, on RUNTIME_ROOT, no prompt
            prefs.parent.mkdir(parents=True, exist_ok=True)
            d = self._spell(self.rt.downloads, variant)
            write_atomic(prefs, json.dumps({"download": {"default_directory": d, "prompt_for_download": False},
                                            "savefile": {"default_directory": d}}))
        # Loopback only. No --remote-allow-origins: Playwright's CDP client needs no browser Origin.
        flags = [self.cfg.edge_executable, f"--remote-debugging-port={self.cfg.cdp_port}",
                 "--remote-debugging-address=127.0.0.1",
                 f"--user-data-dir={self._spell(self.rt.profile, variant)}",
                 f"--disk-cache-dir={self._spell(self.rt.cache, variant)}",
                 f"--crash-dumps-dir={self._spell(self.rt.crashes, variant)}",
                 "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling",
                 "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                 *[self.cfg.copilot_url] * (max(1, int(self.want_tabs)) if self.generation == 0 else 1)]   # first start: every needed tab loads with Edge
        err = open(self.rt.logs / "edge-stderr.log", "ab")
        quiet_start = None
        if os.name == "nt":                # shown without taking the keyboard from your app (SW_SHOWNOACTIVATE)
            quiet_start = subprocess.STARTUPINFO()
            quiet_start.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            quiet_start.wShowWindow = 4
        FOCUS.mark(20)                     # Edge's first window may still grab the foreground: it is handed back
        proc = subprocess.Popen(flags, env=dict(os.environ), cwd=str(self.rt.work), stdin=subprocess.DEVNULL,
                                stdout=err, stderr=err, startupinfo=quiet_start,
                                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        FOCUS.add_pid(proc.pid)
        return proc

    async def ensure_running(self, launch: bool = True):
        port = self.cfg.cdp_port
        payload = await cdp_version(port)
        if payload:
            if not endpoint_valid(payload, port):
                raise UiError("the debugging endpoint is not a loopback browser endpoint on the expected port")
            if not self.launched and not self.attach_logged:   # an Edge that was open before us (any process): use it as it is
                self.attach_logged = True
                self.log("edge-attach", note="using the Edge session already open on this port"
                         + ("" if port_owned_by_profile(self.rt.profile, payload) else " (started by another process)"))
            return payload
        if not launch:
            return None
        try:                       # the queue scan normally finishes first: then Edge opens with all needed tabs at once
            await asyncio.wait_for(self.want.wait(), 5)
        except asyncio.TimeoutError:
            pass
        for variant in self._variants():
            self.log("edge-launch", variant=variant)
            proc = self._launch(variant)
            self.launched = True
            deadline = time.monotonic() + self.cfg.endpoint_wait_seconds
            while time.monotonic() < deadline:
                await self.stop.sleep(0.2)
                payload = await cdp_version(port)
                if payload and endpoint_valid(payload, port) and port_owned_by_profile(self.rt.profile, payload):
                    write_atomic(self.rt.state / "edge-variant.txt", variant)
                    return payload
            self.log("edge-launch", note=f"no debugging endpoint with variant {variant} (exit={proc.poll()})")
        raise RecoveryRequired("Edge did not expose its debugging endpoint. If a normal window of the dedicated "
                               "profile is already open, close it and run again.")

    # -- connect ------------------------------------------------------------------------------
    async def connect(self, launch: bool = True):
        """Racing handshake.  A slow but progressing Playwright handshake is NEVER cancelled to start over (on a busy
        VDI that restart loop was the long wait): the first attempt starts at once with the whole budget, and while it
        runs further attempts join at RACE_GAPS (alternating the browser WebSocket and the HTTP discovery route, each
        with fresh discovery).  A failed attempt makes room for the next one at once.  The first attempt that connects
        wins; every other one is cancelled, or disconnected if it also finished.  Gives up only at the budget end."""
        t0 = time.monotonic()
        self.log("startup", note=f"edge: connect_over_cdp started (at {since_launch()})")
        budget_end = t0 + self.cfg.reconnect_budget_seconds
        port, last, started, next_at, pending = self.cfg.cdp_port, "no attempt", 0, t0, set()
        winner = None
        memo = self.rt.state / "connect-route.txt"     # the route that won last time goes first (it worked here)
        try:
            first_http = memo.read_text().strip() == "http"
        except OSError:
            first_http = False
        try:
            while winner is None:
                self.stop.check()
                now = time.monotonic()
                if now >= budget_end:
                    break
                if now >= next_at and started < RACE_MAX_ATTEMPTS:
                    payload = await self.ensure_running(launch)          # refreshed discovery for every attempt
                    if payload is None:
                        if not pending:
                            raise ConnectionLost("Edge is not running")
                    else:
                        use_ws = (started % 2 == 0) != first_http
                        route = endpoint_valid(payload, port) if use_ws else f"http://127.0.0.1:{port}"
                        task = asyncio.ensure_future(self.pw.chromium.connect_over_cdp(
                            route, timeout=max(1.0, budget_end - time.monotonic()) * 1000))
                        task.route_name, task.number = ("websocket" if use_ws else "http"), started + 1
                        pending.add(task)
                        started += 1
                        self.phase = f"handshake with Edge ({len(pending)} attempt(s) running)"
                    next_at = now + RACE_GAPS[min(started - 1, len(RACE_GAPS) - 1)] if started else now + 0.5
                wait = max(0.05, min(next_at, budget_end) - time.monotonic())
                if not pending:
                    await self.stop.sleep(wait)
                    continue
                done, pending = await asyncio.wait(pending, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    if task.exception() is not None:
                        last = f"{type(task.exception()).__name__} ({task.route_name})"
                        next_at = min(next_at, time.monotonic() + 0.5)     # a failure makes room for a fresh attempt now
                        continue
                    browser = task.result()
                    if winner is None and browser.contexts:
                        winner = (browser, task.route_name, task.number)
                    else:
                        last = last if browser.contexts else "browser exposed no context"
                        await self._close_quietly(browser)
        finally:
            for task in pending:                        # losers: cancelled; one that connected anyway is disconnected
                task.cancel()
            for res in await asyncio.gather(*pending, return_exceptions=True):
                if not isinstance(res, BaseException) and res is not None:
                    await self._close_quietly(res)
        if winner is None:
            raise RecoveryRequired(f"could not connect within the reconnect budget (last: {last})")
        self.browser, route, number = winner
        self.context = self.browser.contexts[0]
        self.generation += 1
        self.phase = "connected"
        await self._learn_pid()
        try:
            write_atomic(memo, route)
        except PersistenceError:
            pass
        self.log("startup", note=f"edge: connected in {time.monotonic() - t0:.1f}s - WINNER: attempt {number} of {started}, "
                                 f"{route} route (tried first next time) (at {since_launch()})")

    async def _close_quietly(self, browser):
        try:
            await asyncio.wait_for(browser.close(), 5)      # for a CDP attach this only disconnects; Edge stays open
        except Exception:
            pass

    async def _learn_pid(self):
        """The Edge browser process id, so the focus guard recognises exactly our Edge windows (best effort)."""
        try:
            session = await self.browser.new_browser_cdp_session()
            info = await asyncio.wait_for(session.send("SystemInfo.getProcessInfo"), 5)
            for p in info.get("processInfo", []):
                if p.get("type") == "browser":
                    FOCUS.add_pid(p.get("id"))
            await session.detach()
        except Exception:
            pass

    async def _new_page(self):
        FOCUS.mark(2)                      # a new tab is selected in the Edge window: focus is handed back
        return await self.context.new_page()

    async def _drop(self):
        if self.browser:
            try:
                await asyncio.wait_for(self.browser.close(), 5)  # for CDP attach this only disconnects
            except Exception:
                pass
        self.browser = self.context = None

    async def start(self, launch: bool = True):
        if not self.lock.fh:
            self.lock.acquire()
        if not self.pw:            # the driver boots while Edge is found or launched (both take seconds; neither needs the other)
            t0 = time.monotonic()

            async def driver():
                self.phase = "starting the Playwright driver (Python import)"
                self.api = await asyncio.to_thread(load_playwright)
                self.log("startup", note=f"driver: Python imported Playwright in {time.monotonic() - t0:.1f}s (at {since_launch()})")
                self.phase = "starting the Playwright driver"
                self.pw, where, secs = await start_driver(self.api[0], self.log, bool(self.cfg.node_executable))
                self.log("startup", note=f"driver: Playwright driver started in {secs:.1f}s from {where} (at {since_launch()})"
                                         + ("" if not where.startswith("S:") else " (a copy is being made on the fast drive for next time)"
                                            if DRIVER_CACHE_ROOT else " (no driver_cache_dir set: no fast copy, nothing written to C:)")
                                         + f"; startup so far {time.monotonic() - t0:.1f}s")
                self.phase = "handshake with Edge"
            boot = asyncio.ensure_future(driver())
            try:
                await self.ensure_running(launch)
                await boot
            except BaseException:
                boot.cancel()
                await asyncio.gather(boot, return_exceptions=True)
                raise
        await self.connect(launch)

    async def http_topup(self, count: int, starting) -> int:
        """Open the missing Copilot tabs over Edge's plain HTTP endpoint (PUT /json/new), so they load while Playwright is
        still connecting.  Counts what is open now: Copilot tabs, then blank tabs (navigated later by prepare_tabs); other
        sites are never touched.  Best effort: prepare_tabs opens whatever is still missing.  Returns how many it opened."""
        port = self.cfg.cdp_port
        while not starting.done():                 # the endpoint appears once Edge is up (joined at once, or after a launch)
            if endpoint_valid(await cdp_version(port), port):
                break
            await self.stop.sleep(0.2)
        if self.launched:          # this run started Edge with every needed tab on its command line: nothing to add
            return 0
        pages = await asyncio.to_thread(cdp_http, port, "/json/list")
        if not isinstance(pages, list):
            return 0
        origin = "{0.scheme}://{0.netloc}".format(urlparse(self.cfg.copilot_url))
        urls = [str(p.get("url", "")) for p in pages if p.get("type") == "page"]
        copilot = sum(1 for u in urls if u.startswith(origin))
        blank = sum(1 for u in urls if u in ("", "about:blank") or u.startswith(BLANK_PAGES))
        missing = max(0, count - min(count, copilot) - min(max(0, count - copilot), blank))
        target = quote(self.cfg.copilot_url, safe="")
        for _ in range(missing):
            FOCUS.mark(2)
            made = await asyncio.to_thread(cdp_http, port, f"/json/new?{target}", 5, "PUT")
            if isinstance(made, dict) and made.get("id"):
                self.http_ids.append(made["id"])      # toured even while their address is still blank or a redirect
        if missing:
            self.log("session", note=f"opening {missing} more Copilot tab(s) right away")
        return missing

    async def http_tour(self, count: int, starting) -> None:
        """Tab tour BEFORE Playwright is connected (connecting waits on every busy, loading tab, which can take long).
        Over the plain HTTP endpoint each Copilot tab is brought forward in turn (GET /json/activate/<id>, at most
        VISIT_SECONDS each) from the moment it exists.  A tab on the sign-in page is kept in front and not left.
        Each tab's readiness (composer + model button) is read over its own DevTools socket: ready tabs are no longer
        visited, and the tour STOPS once every needed tab is ready - it never runs on just because Playwright is
        still connecting.  Also stops when `tour_handoff` is set or when cancelled.  Best effort, never raises."""
        ready_expr = "(" + READY_JS + ")()"
        ready = set()
        port, last = self.cfg.cdp_port, None
        origin = "{0.scheme}://{0.netloc}".format(urlparse(self.cfg.copilot_url))
        while not starting.done() and not endpoint_valid(await cdp_version(port), port):
            await asyncio.sleep(0.2)
        seen_signin, order = {}, {}                # tab id -> first seen on a sign-in address / fixed tour position
        while not self.tour_handoff.is_set():
            pages = await asyncio.to_thread(cdp_http, port, "/json/list")
            pages = [p for p in pages or [] if p.get("type") == "page" and p.get("id")]
            for p in pages:                        # /json/list puts the last activated tab first: keep our own fixed order
                order.setdefault(p["id"], len(order))
            ours = sorted((p for p in pages if str(p.get("url", "")).startswith(origin) or p["id"] in self.http_ids),
                          key=lambda p: order[p["id"]])[:max(1, count)]
            for p in ours:                         # which tabs already show the composer + model button
                if p["id"] not in ready and p.get("webSocketDebuggerUrl") and await asyncio.to_thread(
                        cdp_page_eval, p["webSocketDebuggerUrl"], port, ready_expr, 2.0):
                    ready.add(p["id"])
            listed = {p["id"] for p in pages}
            if ours and all(p["id"] in ready for p in ours) and (len(ours) >= count or all(i in listed for i in self.http_ids)):
                self.log("session", note=f"all {len(ours)} Copilot tab(s) ready - tab tour finished")
                return                             # every needed tab is ready: no more travelling
            ours = [p for p in ours if p["id"] not in ready]
            now_ = time.monotonic()
            for p in pages:
                if is_signin_url(str(p.get("url", "")), origin):
                    seen_signin.setdefault(p["id"], now_)
                else:
                    seen_signin.pop(p["id"], None)
            # a sign-in page that STAYS (you are typing there) keeps the front; a redirect flashing by while loading does not
            parked = [p for p in pages if now_ - seen_signin.get(p["id"], now_) >= SIGNIN_SETTLE_SECONDS]
            ids = [p["id"] for p in ours]          # next tab after the one visited last (the list can grow between rounds)
            nxt = (ids.index(last) + 1) % len(ids) if last in ids else 0
            pick = parked[0] if parked else (ours[nxt] if ours else None)
            last = pick["id"] if pick is not None else last
            t0 = time.monotonic()
            if pick is not None and not FOCUS.skip_front():
                FOCUS.mark()                       # selecting a tab may raise the Edge window: focus is handed back
                await asyncio.to_thread(cdp_text, port, f"/json/activate/{pick['id']}")
            left = VISIT_SECONDS - (time.monotonic() - t0)
            try:
                await asyncio.wait_for(self.tour_handoff.wait(), max(0.05, left))
            except asyncio.TimeoutError:
                pass

    async def reconnect(self):
        self.log("reconnect", note="re-establishing the browser connection")
        await self._drop()
        await self.connect(launch=True)

    async def close(self):
        """Disconnect only. Edge stays open for inspection; no process is killed."""
        await self._drop()
        if self.pw:
            try:
                await asyncio.wait_for(self.pw.stop(), 10)
            except Exception:
                pass
        self.lock.release()

    # -- tabs ---------------------------------------------------------------------------------
    async def open_tab(self):
        page = await self._new_page()
        tab = CopilotTab(page, self.cfg, self.stop)
        await tab.start()
        return tab

    async def open_tabs(self, count: int) -> list:
        """Warm-up: open `count` Copilot tabs at once, then walk through them one by one like a person
        (forward, pointer over the composer) so Copilot fully wakes each of them."""
        tabs = [CopilotTab(await self._new_page(), self.cfg, self.stop) for _ in range(count)]
        await asyncio.gather(*(t.navigate() for t in tabs))
        for t in tabs:
            await t.activate()
        return tabs

    async def prepare_tabs(self, count: int) -> list:
        """Exactly `count` Copilot tabs, in every scenario (Edge launched or joined): Copilot tabs already open are used
        first, then blank new-tab pages are turned into Copilot tabs, then new tabs are opened.  Tabs showing any other
        site and Copilot tabs beyond `count` are never touched.  Loading starts for all at once and is NOT awaited."""
        origin = "{0.scheme}://{0.netloc}".format(urlparse(self.cfg.copilot_url))
        pages = list(self.context.pages)
        copilot = [p for p in pages if p.url.startswith(origin)][:count]
        blank = [p for p in pages if p.url in ("", "about:blank") or p.url.startswith(BLANK_PAGES)][:count - len(copilot)]
        new = [await self._new_page() for _ in range(count - len(copilot) - len(blank))]
        tabs = [CopilotTab(p, self.cfg, self.stop) for p in copilot + blank + new]
        self.loading = [asyncio.ensure_future(quiet(t.navigate())) for t in tabs[len(copilot):]]
        self.tabs_prepared = True
        if blank or new:
            self.log("session", note=f"{len(copilot)} Copilot tab(s) already open, {len(blank)} blank tab(s) reused, {len(new)} opened")
        return tabs

    async def open_url_tab(self, url: str):
        """Read-only tab on a saved conversation (collecting an answer after a restart)."""
        page = await self._new_page()
        tab = CopilotTab(page, self.cfg, self.stop)
        tab.target_id = await asyncio.wait_for(page_target_id(page), self.cfg.op_timeout)
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        return tab

    async def find_ready_tabs(self) -> list:
        """Every Copilot page of this browser that already shows the chat composer + model button (tabs sign in
        and load at different speeds, so this can grow from one poll to the next)."""
        origin = "{0.scheme}://{0.netloc}".format(urlparse(self.cfg.copilot_url))
        tabs = [CopilotTab(page, self.cfg, self.stop) for page in list(self.context.pages) if page.url.startswith(origin)]
        seen = bool(tabs)
        flags = await asyncio.gather(*(t.is_ready() for t in tabs))      # all tabs checked at once, order kept
        ready = [t for t, ok in zip(tabs, flags) if ok]
        if not seen and not self.tabs_prepared:  # nothing on Copilot yet (e.g. all tabs closed): open one so sign-in can be seen
            page = await self._new_page()
            await page.goto(self.cfg.copilot_url, wait_until="domcontentloaded", timeout=60000)
        return ready

    async def find_ready_tab(self):
        """The first Copilot page that already shows the chat composer + model button."""
        ready = await self.find_ready_tabs()
        return ready[0] if ready else None

    async def find_tab(self, target_id: str):
        """Rebind by EXACT target id - never by tab index or a shared URL."""
        for page in list(self.context.pages):
            try:
                if await page_target_id(page) == target_id:
                    tab = CopilotTab(page, self.cfg, self.stop)
                    tab.target_id = target_id
                    return tab
            except Exception:
                continue
        return None


PLUS_BTN = "button[data-testid='PlusMenuButton']"
ATTACH_BTN = ("#plus-menu-container button[data-testid='PlusMenuButton'], button[data-testid='chat-input-attach-button'], "
              "button[data-test-id='chat-input-attach-button'], button[aria-label='Add'][aria-haspopup='menu']")
EDITORS = ["#m365-chat-editor-target-element", "[data-testid*='chat-editor' i] [contenteditable='true']",
           "[data-test-id*='chat-editor' i] [contenteditable='true']",
           "[role='textbox'][contenteditable='true'][aria-label*='Copilot' i]", "[role='textbox'][aria-label*='Message' i]",
           "textarea[aria-label*='Copilot' i]", "main [contenteditable='true'][role='textbox']"]
SEND_BTN = ('button[aria-label="Send"], button[aria-label^="Send "]:not([aria-label*="stop" i]), '
            'button[type="submit"][aria-label*="send" i]:not([aria-label*="stop" i])')
USER_MSG = '[data-testid="chatQuestion"],.fai-UserMessage,[aria-labelledby^="user-message-"]'
ASSISTANT_MSG = ('[data-testid="copilot-message-reply-div"] [data-testid="markdown-reply"],'
                 '[data-testid="copilot-message-div"] [data-testid="markdown-reply"],.fai-CopilotMessage__content')
UPLOAD_ITEM = re.compile(r"upload", re.I)          # menu entry "Upload images and files" under the + button
FILE_INPUT = "input[type='file']#upload-file-button"   # Copilot's own (hidden, multi-file) input behind that menu entry
DIRECT_SIGN_SECONDS = 6                              # how long the direct route may take to show its first chip
MENU_RETRY_SECONDS = 2.5                             # model button clicked again if its menu has not opened by then
READY_JS = ("() => { const vis = e => !!(e && (e.offsetWidth || e.offsetHeight)); const q = s => document.querySelector(s);"
            " return vis(q(" + json.dumps(", ".join(EDITORS)) + ")) && vis(q(\"button[aria-label*='model selector' i], #gptModeSwitcher\")); }")
# First visible menu = modes + provider entries (aria-haspopup); a provider's models open as the 2nd menu.
MENU_JS = r"""idx => {
  const norm = v => String(v || '').replace(/\s+/g, ' ').trim();
  const menus = [...document.querySelectorAll('[role="menu"]')].filter(m => m.offsetWidth || m.getClientRects().length);
  const m = menus[idx]; if (!m) return null;
  return [...m.querySelectorAll('[role="menuitem"],[role="menuitemradio"]')].filter(e => e.closest('[role="menu"]') === m).map(e => {
    const span = [...e.querySelectorAll('span')].find(x => norm(x.textContent) && ![...x.querySelectorAll('span')].some(y => norm(y.textContent)));   // first leaf span = the name
    return {text: norm(e.textContent), title: norm(span ? span.textContent : e.textContent), popup: e.getAttribute('aria-haspopup') || '',
            disabled: e.getAttribute('aria-disabled') === 'true' || e.disabled === true}; }); }"""
SUBMENU_OPEN_JS = ("t => [...document.querySelectorAll('[role=menuitem][aria-haspopup][aria-expanded=true]')]"
                   ".some(e => e.textContent.includes(t)) && document.querySelectorAll('[role=menu]').length > 1")
MODEL_SWITCHER = ("#gptModeSwitcher, [data-testid*='gptModeSwitcher' i], button[aria-label*='response mode' i], "
                  "button[aria-label*='model selector' i], button[aria-label*='mode selector' i]")

# One browser round trip reads everything the upload check needs (speed: a poll is a single call).
SNAPSHOT_JS = r"""() => {
  const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const norm = v => String(v || '').replace(/\s+/g, ' ').trim();
  const RM = 'button[aria-label^="Remove attachment "]';
  const roots = new Set();
  document.querySelectorAll('[aria-label="Attachments"] > [data-overflow-item="true"], [aria-label="Attachments"] > div[id^="SPO_"]').forEach(e => roots.add(e));
  document.querySelectorAll(RM).forEach(b => roots.add(b.closest('[data-overflow-item="true"], div[id^="SPO_"]') || b));
  const busy = /uploading|processing|attaching|scanning|loading|preparing|transferring|pending|in progress/i;
  const chips = [], active = [];
  roots.forEach(r => {          // textContent (not innerText) so overflow-hidden chips are still counted
    const b = r.matches(RM) ? r : r.querySelector(RM);
    const text = norm(r.textContent);
    const label = b ? norm(b.getAttribute('aria-label')).slice('Remove attachment '.length) : '';
    chips.push({label, text, title: norm(r.getAttribute('title'))});
    // status words only: a file called "Pending_payments.pdf" or "Loading_report.docx" must not look like a running upload
    if (busy.test(label ? text.split(label).join(' ') : text)) active.push('chip');
    r.querySelectorAll('[aria-busy="true"],[role="progressbar"],[class*="spinner" i]').forEach(e => { if (vis(e)) active.push('spinner'); });
  });
  const alertText = () => [...document.querySelectorAll('[role="alert"],[role="dialog"],[aria-live="assertive"],[class*="toast" i],[class*="messagebar" i]')]
      .filter(vis).map(e => norm(e.textContent));
  const alerts = alertText();
  const find = rx => alerts.find(t => rx.test(t)) || '';
  const send = [...document.querySelectorAll('button')].find(b => { const l = norm(b.getAttribute('aria-label')).toLowerCase();
      return vis(b) && (l === 'send' || l.startsWith('send ')) && !l.includes('stop'); });
  const stop = [...document.querySelectorAll('button')].some(b => { const l = norm(b.getAttribute('aria-label')).toLowerCase();
      return vis(b) && (l === 'stop generating' || l === 'stop' || l.startsWith('stop responding')); });
  return {chips, active, sendEnabled: !!(send && !send.disabled && send.getAttribute('aria-disabled') !== 'true'),
          generating: stop,
          error: find(/error occurred while uploading|error while uploading|upload failed|could not upload|try again/i).slice(0, 300),
          limit: find(/maximum(?: of)? \d+|up to \d+ files|\d+ file limit|too many files|remove (?:a|one) file/i).slice(0, 300)};
}"""
# The same chat message matches several of these selectors (wrapper + inner), so only OUTERMOST matches count.
OUTER_JS = "const outer = els => els.filter(e => !els.some(o => o !== e && o.contains(e)));"
SENT_JS = "([needle, userSel, asstSel]) => {" + OUTER_JS + r"""
  const users = outer([...document.querySelectorAll(userSel)]);
  const flat = v => [...String(v || '').toLowerCase()].filter(ch => /[\p{L}\p{N}]/u.test(ch)).join('');
  const match = users.some(u => flat(u.textContent).includes(needle));
  // Sent messages list their files as buttons inside [data-testid="prompt-entity-list"] (names WITHOUT extension).
  const names = [];
  users.forEach(u => u.querySelectorAll('[data-testid="prompt-entity-list"] button[id^="reference-"]')
      .forEach(a => { const t = (a.textContent || '').replace(/\s+/g, ' ').trim(); if (t) names.push(t); }));
  const stop = [...document.querySelectorAll('button')].some(b => /^stop/i.test((b.getAttribute('aria-label') || '').trim()));
  return {users: users.length, match, names, generating: stop, replies: outer([...document.querySelectorAll(asstSel)]).length};
}"""
FRESH_JS = "([userSel, asstSel]) => {" + OUTER_JS + r"""
  return {users: outer([...document.querySelectorAll(userSel)]).length, replies: outer([...document.querySelectorAll(asstSel)]).length,
          chips: document.querySelectorAll('button[aria-label^="Remove attachment "]').length};
}"""
ANSWER_JS = "([userSel, asstSel]) => {" + OUTER_JS + r"""
  const users = outer([...document.querySelectorAll(userSel)]);
  const replies = outer([...document.querySelectorAll(asstSel)]);
  const last = replies[replies.length - 1];     // ONLY the newest assistant reply of this conversation
  const blocks = last ? [...last.querySelectorAll('pre')].map(p => (p.querySelector('code') || p).textContent) : [];
  const stop = [...document.querySelectorAll('button')].some(b => /^stop/i.test((b.getAttribute('aria-label') || '').trim()));
  return {users: users.length, replies: replies.length, text: last ? last.textContent : '', full: last ? last.innerText : '',
          blocks, generating: stop};
}"""
# What the chat looks like around the newest reply, for the Copilot responses file (read only, nothing is clicked):
# the buttons of the reply's own turn (Copy, Like, ..., Try again), notable buttons anywhere (New chat, Try again,
# Regenerate), whether the message box is still there (a refusal can remove it), alerts, and the end of the page text.
PAGE_STATE_JS = "([userSel, asstSel, editors]) => {" + OUTER_JS + r"""
  const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const norm = v => String(v || '').replace(/\s+/g, ' ').trim();
  const name = b => norm(b.getAttribute('aria-label')) || norm(b.title) || norm(b.textContent);
  const replies = outer([...document.querySelectorAll(asstSel)]), users = outer([...document.querySelectorAll(userSel)]);
  const last = replies[replies.length - 1];
  let turn = last && (last.closest('[data-testid="copilot-message-reply-div"],[data-testid="copilot-message-div"]') || last.parentElement);
  for (let i = 0; turn && i < 4 && !turn.querySelector('button,[role=button]'); i++) turn = turn.parentElement;   // up to its buttons
  const nav = b => !!b.closest('nav,aside,header,[role=navigation],[role=banner],[role=complementary]');
  const list = els => els.filter(vis).map(b => ({name: name(b).slice(0, 80), disabled: !!(b.disabled || b.getAttribute('aria-disabled') === 'true'),
      menu: b.getAttribute('aria-haspopup') || '', in_reply: !!(turn && turn.contains(b)), in_sidebar: nav(b)}));
  const notable = list([...document.querySelectorAll('button,[role=button],a')].filter(b => /new chat|try again|regenerate|retry|start over|new topic/i.test(name(b))));
  const main = document.querySelector('main') || document.body;
  return {title: document.title, url: location.href, users: users.length, replies: replies.length,
          composer: [...document.querySelectorAll(editors)].some(vis),
          reply_buttons: turn ? list([...turn.querySelectorAll('button,[role=button]')]) : [], notable_buttons: notable,
          alerts: [...document.querySelectorAll('[role="alert"],[aria-live="assertive"]')].filter(vis).map(e => norm(e.textContent).slice(0, 300)).filter(Boolean),
          page_text_end: norm(main.innerText).slice(-1500)};
}"""
# The '...' (more) button of the newest reply, marked so it can be clicked ONCE to read its menu.
MORE_MARK_JS = "([asstSel]) => {" + OUTER_JS + r"""
  const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const norm = v => String(v || '').replace(/\s+/g, ' ').trim();
  document.querySelectorAll('[data-ccs-more]').forEach(e => e.removeAttribute('data-ccs-more'));
  const replies = outer([...document.querySelectorAll(asstSel)]), last = replies[replies.length - 1];
  let turn = last && (last.closest('[data-testid="copilot-message-reply-div"],[data-testid="copilot-message-div"]') || last.parentElement);
  for (let i = 0; turn && i < 4 && !turn.querySelector('button,[role=button]'); i++) turn = turn.parentElement;
  if (!turn) return false;
  const b = [...turn.querySelectorAll('button,[role=button]')].filter(vis).find(x => {
    const n = norm(x.getAttribute('aria-label')) || norm(x.title) || norm(x.textContent);
    return /^(more|more options|more actions)$/i.test(n) || n === '...' || n === '…'; });
  if (!b) return false;
  b.setAttribute('data-ccs-more', '1'); return true; }"""
RETRY_JS = r"""() => {   // click "Try again" ONLY inside an upload-error alert (never the response Regenerate/Retry)
  const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  for (const box of document.querySelectorAll('[role="alert"],[aria-live="assertive"],[class*="toast" i],[class*="messagebar" i]')) {
    if (!vis(box) || box.closest('[data-testid="copilot-message-reply-div"],[data-testid="copilot-message-div"]')) continue;
    if (!/upload/i.test(box.textContent || '')) continue;
    const b = [...box.querySelectorAll('button,[role="button"]')].find(x => /try again|retry/i.test(x.textContent || x.getAttribute('aria-label') || ''));
    if (b) { const r = b.getBoundingClientRect(); b.click(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; }
  }
  return false; }"""


def label_matches(current, entry) -> bool:
    """Does the model button text show this entry?  (exact, or one is the other plus a descriptive suffix)"""
    cur, label = norm_ws(current).casefold(), norm_ws(entry["label"]).casefold()
    return bool(cur) and (cur == label or label.startswith(cur + " ") or cur.startswith(label + " "))


class CopilotTab:
    """Everything that touches one Copilot page.  All other code sees only these small methods, so the
    transaction logic can be tested against a fake tab."""

    def __init__(self, page, cfg, stop):
        self.page, self.cfg, self.stop, self.target_id = page, cfg, stop, ""
        self._chooser = None
        # Registering a file-chooser listener makes Playwright INTERCEPT the chooser: Windows' own file dialog can
        # never open (it used to break the send).  We answer the chooser ourselves with the whole file list.
        page.on("filechooser", self._on_chooser)

    def _on_chooser(self, chooser):
        if self._chooser is not None and not self._chooser.done():
            self._chooser.set_result(chooser)

    async def _ev(self, script, arg=None):
        return await asyncio.wait_for(self.page.evaluate(script, arg) if arg is not None else self.page.evaluate(script),
                                      self.cfg.op_timeout)

    @guarded
    async def start(self):
        self.target_id = await asyncio.wait_for(page_target_id(self.page), self.cfg.op_timeout)
        await self.reset()

    @guarded
    async def reset(self):
        """Back to a brand-new Copilot chat in THIS tab (open the original chat link again)."""
        await self.page.goto(self.cfg.copilot_url, wait_until="domcontentloaded", timeout=60000)
        await self.wait_composer()
        if not await self._is_fresh():
            await self._new_chat()

    @guarded
    async def foreground(self):
        """Bring this tab to the front and wait until the page reports itself visible.  A background tab is
        throttled by the browser: talking to it can time out and a send can silently not happen."""
        await self.cursor.switch(self.page, lambda: front(self.page))
        if FOCUS.skip_front():               # quiet mode: the tab works unselected, told it has focus (Locally verified)
            await self._emulate_focus()
            return
        deadline = time.monotonic() + self.cfg.op_timeout
        while time.monotonic() < deadline:
            if await self._ev("() => document.visibilityState === 'visible'"):
                return
            await asyncio.sleep(0.05)
        raise UiError("the tab could not be brought to the front")

    async def _emulate_focus(self):
        """Once per tab: the page behaves as focused (menus, typing) even though Edge is not the active window."""
        if getattr(self.page, "_focus_emulated", False):
            return
        session = await self.page.context.new_cdp_session(self.page)
        await session.send("Emulation.setFocusEmulationEnabled", {"enabled": True})
        self.page._focus_emulated = True

    @guarded
    async def adopt(self):
        """Take over a tab that is already signed in (the login tab): same tab id, fresh chat."""
        self.target_id = await asyncio.wait_for(page_target_id(self.page), self.cfg.op_timeout)
        if not await self._is_fresh():
            await self.reset()

    async def is_ready(self) -> bool:
        """Sign-in proof: the composer AND the model button are both on screen."""
        try:
            return bool(await asyncio.wait_for(self.page.evaluate(READY_JS), 1.5))
        except Exception:
            return False

    @guarded
    async def navigate(self):
        """Start loading Copilot without waiting for it (warm-up opens many tabs at once)."""
        self.target_id = await asyncio.wait_for(page_target_id(self.page), self.cfg.op_timeout)
        await self.page.goto(self.cfg.copilot_url, wait_until="domcontentloaded", timeout=60000)

    @guarded
    async def visit(self):
        """Be present in this tab like a person: bring it forward and move the pointer over the page (a loading Copilot
        tab in front gets ready much sooner than one in the background).  Read-only: nothing is clicked."""
        await self.cursor.switch(self.page, lambda: front(self.page))
        size = await asyncio.wait_for(self.page.evaluate("() => [innerWidth, innerHeight]"), 2)
        x, y = size[0] / 2, size[1] * 0.6
        await self.cursor.follow(self.page, x, y)
        await asyncio.wait_for(self.page.mouse.move(x, y, steps=4), 2)

    @guarded
    async def activate(self):
        """Do what a person would: bring the tab forward, move the pointer over the composer and let Copilot wake up."""
        await self.cursor.switch(self.page, lambda: front(self.page))
        await self.wait_composer()
        box = await (await self._editor()).bounding_box()
        if box:
            await self.cursor.follow(self.page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            await self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=6)
        await asyncio.sleep(self.cfg.warm_dwell_seconds)
        if not await self._is_fresh():
            await self._new_chat()

    async def wait_composer(self):
        deadline = time.monotonic() + self.cfg.login_wait_seconds
        hinted = False
        while time.monotonic() < deadline:
            if await self._editor() is not None:
                return
            if not hinted and time.monotonic() > deadline - self.cfg.login_wait_seconds + 8:
                say("Waiting for the Copilot composer - sign in manually in the dedicated Edge window if asked.")
                hinted = True
            await self.stop.sleep(0.4)
        raise UiError("the Copilot composer never appeared (not signed in?)")

    async def _editor(self):
        for sel in EDITORS:
            loc = self.page.locator(sel).first
            if await asyncio.wait_for(loc.count(), self.cfg.op_timeout) and await loc.is_visible():
                return loc
        return None

    async def _is_fresh(self) -> bool:
        s = await self._ev(FRESH_JS, [USER_MSG, ASSISTANT_MSG])
        return s["users"] == 0 and s["replies"] == 0 and s["chips"] == 0

    async def _new_chat(self):
        btn = self.page.locator('[data-testid="new-chat-button"], button:has-text("New chat"), a:has-text("New chat")').first
        if await btn.count():
            await self.cursor.click(btn, timeout=15000)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if await self._is_fresh():
                return
            await self.stop.sleep(0.3)
        raise UiError("a fresh conversation could not be proven")

    @guarded
    async def fresh(self) -> bool:
        return await self._is_fresh()

    @guarded
    async def url(self) -> str:
        return self.page.url

    @guarded
    async def snapshot(self) -> dict:
        return await self._ev(SNAPSHOT_JS)

    direct_ok = None      # shared: None = not tried yet, True = Copilot takes files on its own input, False = menu route only

    async def _direct(self, paths: list) -> bool:
        """Hand the files straight to Copilot's own upload input (the one behind "Upload images and files"), so the + menu
        never has to open.  The cursor only pretends a click in the composer meanwhile.  True = Copilot started taking
        them (a chip, a busy chip or an upload error appeared); False = nothing happened, use the menu route."""
        inp = self.page.locator(FILE_INPUT).first
        if not await asyncio.wait_for(inp.count(), self.cfg.op_timeout):
            return False
        before = len((await self._ev(SNAPSHOT_JS))["chips"])

        async def show():                  # drawing only: it never decides whether the files go in
            try:
                ed = await self._editor()
                box = await ed.bounding_box() if ed is not None else None
                if box:
                    await self.cursor.pretend(self.page, box["x"] + min(60, box["width"] / 2), box["y"] + box["height"] / 2)
            except Exception:
                pass
        await asyncio.gather(show(), inp.set_input_files(paths, timeout=self.cfg.op_timeout * 1000))
        deadline = time.monotonic() + DIRECT_SIGN_SECONDS
        while time.monotonic() < deadline:
            snap = await self._ev(SNAPSHOT_JS)
            if len(snap["chips"]) > before or snap["active"] or snap["error"]:
                return True
            await self.stop.sleep(0.15)
        return False

    async def _assign(self, files: list):
        """Attach the list in ONE assignment: straight onto Copilot's upload input when that works on this page, else
        through the + menu -> "Upload images and files" -> intercepted file chooser.
        Only that one menu entry is ever clicked; nothing else on the page (quick-action buttons, other
        menu items) can open Windows' file dialog because the chooser is intercepted anyway."""
        paths = [os.path.abspath(f) for f in files]
        if CopilotTab.direct_ok is not False:
            took = False
            try:
                took = await self._direct(paths)
            except (asyncio.TimeoutError, UiError):
                took = False
            except Exception as exc:
                if is_loss(exc):
                    raise
            if took:
                CopilotTab.direct_ok = True
                return
            if CopilotTab.direct_ok is None:       # never worked on this page: the menu route for the rest of the run
                CopilotTab.direct_ok = False
        self._chooser = asyncio.get_running_loop().create_future()
        plus = self.page.locator(PLUS_BTN).first
        try:   # early in a page load only a look-alike placeholder "Add" button exists; the real one appears a few seconds later
            await plus.wait_for(state="visible", timeout=15000)
        except Exception:
            plus = self.page.locator(ATTACH_BTN).first          # other Copilot variants
        await self.cursor.click(plus, timeout=10000)
        item = self.page.get_by_role("menuitem", name=UPLOAD_ITEM).first
        deadline = time.monotonic() + self.cfg.op_timeout
        while not self._chooser.done() and time.monotonic() < deadline:
            if await item.count():
                await self.cursor.click(item, timeout=5000)
                break
            await asyncio.sleep(0.05)
        chooser = await asyncio.wait_for(self._chooser, self.cfg.op_timeout)
        await chooser.set_files(paths)   # the whole list at once; success here != upload success

    @guarded
    async def attach(self, paths: list, route: str):
        """route 'bulk': whole list in ONE assignment.  route 'sequential': one file at a time, waiting for
        each chip (the fallback after a real upload failure).  Each assignment tries Copilot's own input first."""
        if route == "bulk":
            return await self._assign(paths)
        for i, p in enumerate(paths, 1):
            await self._assign([p])
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                snap = await self.snapshot()
                if len(snap["chips"]) >= i or snap["error"]:     # an error is handled by wait_upload_ready
                    break
                await self.stop.sleep(0.15)

    @guarded
    async def set_message(self, text: str):
        ed = await self._editor()
        if ed is None:
            raise UiError("the Copilot message editor was not found")
        await self.cursor.click(ed, timeout=10000)
        await self.cursor.fill(ed, text, timeout=20000)  # fill inserts text only - it cannot press Enter

    @guarded
    async def message_text(self) -> str:
        ed = await self._editor()
        if ed is None:
            return ""
        return await ed.evaluate("e => ('value' in e) ? e.value : (e.innerText || e.textContent || '')")

    async def _menu(self, index: int, expect_open: str = "", not_these=(), seconds: float = 0) -> list:
        """Items of the index-th open menu.  With expect_open, wait until that provider entry is expanded; with
        not_these, ignore a submenu still showing the previous provider's models (it is replaced a moment later)."""
        deadline = time.monotonic() + (seconds or self.cfg.op_timeout)
        while time.monotonic() < deadline:
            if not expect_open or await self._ev(SUBMENU_OPEN_JS, expect_open):
                items = await self._ev(MENU_JS, index)
                if items and {m["text"] for m in items} != set(not_these):
                    return items
            await asyncio.sleep(0.05)
        raise UiError("the model menu did not open")

    async def _open_submenu(self, title: str, not_these=()) -> list:
        """Open a provider's models (Claude, GPT ...: the 2nd menu).  The cursor hovers the entry; a hover that does not
        take (busy or hidden tab, menu still settling - measured on the VDI: never within 20 s) is followed by the
        keyboard route, focus + Right arrow, which opens it at once and never closes an open one; repeated every
        MENU_RETRY_SECONDS within op_timeout.  Unlike a hover, the keyboard leaves another provider's models open (they
        would be read instead): Left arrow inside them closes them first."""
        item = self.page.locator("[role=menuitem][aria-haspopup]", has_text=title).first
        deadline = time.monotonic() + self.cfg.op_timeout
        try:
            await self.cursor.hover(item, timeout=5000)
        except Exception as exc:
            if is_loss(exc):
                raise
        while True:
            try:
                return await self._menu(1, title, not_these, seconds=max(0.05, min(MENU_RETRY_SECONDS, deadline - time.monotonic())))
            except UiError:
                if time.monotonic() >= deadline:
                    raise
            menus = self.page.locator("[role=menu]")
            for _ in range(3):
                if await menus.count() < 2:
                    break
                await menus.last.locator("[role=menuitem],[role=menuitemradio]").first.focus(timeout=5000)
                await self.page.keyboard.press("ArrowLeft")
                await asyncio.sleep(0.1)
            await item.focus(timeout=5000)
            await self.page.keyboard.press("ArrowRight")

    async def _open_model_menu(self, switcher) -> list:
        """Click the model button until its menu shows (items of the top menu).  A tab that just became ready can show
        the button before it reacts to clicks: one click would then wait the whole op_timeout for nothing, so the
        button is clicked again every MENU_RETRY_SECONDS (a half-open state is closed first), within op_timeout."""
        deadline = time.monotonic() + self.cfg.op_timeout
        while True:
            await self.cursor.click(switcher, timeout=10000)
            until = min(deadline, time.monotonic() + MENU_RETRY_SECONDS)
            while time.monotonic() < until:
                items = await self._ev(MENU_JS, 0)
                if items:
                    return items
                await asyncio.sleep(0.05)
            if time.monotonic() >= deadline:
                raise UiError("the model menu did not open")
            if await switcher.get_attribute("aria-expanded") == "true":
                await self.page.keyboard.press("Escape")       # expanded but no menu drawn: reset before clicking again
                await asyncio.sleep(0.1)

    @guarded
    async def discover_models(self) -> list:
        """List what the picker offers: [{'group', 'label', 'text'}].  Modes are plain entries; each provider
        entry (Claude, GPT ...) is hovered to read its models.  The picker is closed again afterwards."""
        top = await self._open_model_menu(self.page.locator(MODEL_SWITCHER).first)
        found = [{"group": "Modes", "label": m["title"], "text": m["text"], "disabled": m["disabled"]} for m in top if not m["popup"]]
        previous = ()
        for provider in [m for m in top if m["popup"]]:
            models = await self._open_submenu(provider["title"], previous)
            previous = {m["text"] for m in models}
            found += [{"group": provider["title"], "label": m["text"], "text": m["text"], "disabled": m["disabled"]} for m in models]
        await self._close_menus()
        return found

    async def _close_menus(self):
        """Escape closes a submenu first, then the menu: repeat until no menu is left open."""
        for _ in range(4):
            if not await self._ev("() => [...document.querySelectorAll('[role=menu]')].some(m => m.offsetWidth || m.getClientRects().length)"):
                return
            await self.cursor.outside(self.page)      # shown as a pretend click beside the menu; Escape does the work
            await self.page.keyboard.press("Escape")
            await asyncio.sleep(0.1)

    @guarded
    async def select_model(self, entry: dict):
        switcher = self.page.locator(MODEL_SWITCHER).first
        if label_matches(await switcher.text_content(), entry):
            # already showing it: no real click (it would only open the menu), but the cursor still shows the step
            try:
                box = await asyncio.wait_for(switcher.bounding_box(), self.cfg.op_timeout)
                if box:
                    await self.cursor.pretend(self.page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            except Exception:
                pass                         # drawing only
            return
        await self._close_menus()                 # a menu left open would make the next click close it
        await self._open_model_menu(switcher)
        index = 0
        if entry["group"] != "Modes":
            await self._open_submenu(entry["group"])
            index = 1
        pattern = re.compile("^" + re.escape(entry["text"]) + "$")
        item = self.page.locator("[role=menu]").nth(index).locator("[role=menuitem],[role=menuitemradio]", has_text=pattern).first
        if await item.get_attribute("aria-disabled") == "true":      # greyed out by Copilot (e.g. usage limit reached)
            await self._close_menus()
            raise RecoveryRequired(f"the chosen model ({entry['label']}) is not available in Copilot right now - run again and pick another one")
        await self.cursor.click(item, timeout=10000)
        deadline = time.monotonic() + self.cfg.op_timeout
        while time.monotonic() < deadline:
            if label_matches(await switcher.text_content(), entry):
                return
            await asyncio.sleep(0.1)
        raise UiError("the model choice could not be confirmed on the page")

    async def ensure_model(self, entry):
        """Cheap when already right (reads the button label); selects otherwise.  None = leave Copilot's default."""
        if entry:
            await self.select_model(entry)

    @guarded
    async def click_upload_retry(self) -> bool:
        hit = await self._ev(RETRY_JS)
        if isinstance(hit, dict):     # the page script clicked it; the cursor only marks the spot
            await self.cursor.pretend(self.page, hit["x"], hit["y"])
        return bool(hit)

    @guarded
    async def click_send(self):
        # EXACTLY one action; the selector excludes "Stop generating" by construction.
        await self.cursor.click(self.page.locator(SEND_BTN).first, timeout=15000)

    @guarded
    async def evidence(self, needle: str) -> dict:
        return await self._ev(SENT_JS, [needle, USER_MSG, ASSISTANT_MSG])

    @guarded
    async def read_answer(self) -> dict:
        """Newest assistant reply of this chat: text, its code blocks, whether Copilot is still generating."""
        return await self._ev(ANSWER_JS, [USER_MSG, ASSISTANT_MSG])

    @guarded
    async def page_state(self) -> dict:
        """Buttons, message box, alerts and title around the newest reply (read only)."""
        return await self._ev(PAGE_STATE_JS, [USER_MSG, ASSISTANT_MSG, ", ".join(EDITORS)])

    @guarded
    async def more_menu(self):
        """Open the newest reply's '...' button, read its menu items and close it with Escape - no item is ever
        clicked.  None = this reply has no '...' button."""
        if not await self._ev(MORE_MARK_JS, [ASSISTANT_MSG]):
            return None
        await self.cursor.click(self.page.locator('[data-ccs-more="1"]').first, timeout=5000)
        items, deadline = [], time.monotonic() + 3
        while time.monotonic() < deadline:
            items = await self._ev(MENU_JS, 0) or []
            if items:
                break
            await asyncio.sleep(0.1)
        await self._close_menus()
        if items:
            return [{"name": m["title"] or m["text"], "disabled": m["disabled"], "submenu": bool(m["popup"])} for m in items]
        await self.page.keyboard.press("Escape")      # opened something that is not a [role=menu]: close it anyway
        return []

    @guarded
    async def send_followup(self, text: str):
        """Second message in the SAME chat (the structure fix-up request)."""
        await self.foreground()
        ed = await self._editor()
        if ed is None:
            raise UiError("the Copilot message editor was not found")
        await self.cursor.click(ed, timeout=10000)
        await self.cursor.fill(ed, text, timeout=20000)
        await self.cursor.click(self.page.locator(SEND_BTN).first, timeout=15000)

    @guarded
    async def close(self):
        await self.page.close()

    async def capture(self, base: Path):
        """Local-only diagnostics; sensitive by nature, never part of shareable output."""
        await self.cursor.hidden(self.page, True)          # evidence shows the real page, not our drawing
        try:
            await self.page.screenshot(path=str(base) + ".png", timeout=10000)
            write_atomic(Path(str(base) + ".html"), await self.page.content())
        except Exception:
            pass
        await self.cursor.hidden(self.page, False)


# --------------------------------------------------------------------------------------------
# 8b. VISUAL CURSOR (optional; lets a person watching Edge follow the run - observation only)
# --------------------------------------------------------------------------------------------
#
# One light-blue pointer, drawn inside the page that is in front.  It never clicks, types or focuses anything:
# every real action is still the original Playwright call, made exactly once, and its errors come out unchanged.
# Anything that goes wrong with the drawing (closed tab, navigation, slow renderer) is ignored.
#  - Solid ring = the tool really clicked there.  Dashed ring = a pretend click (menu closed with Escape,
#    upload "Try again" clicked by the page script, change of browser tab).  A ring never means "it worked".
#  - The cursor stays where it last acted; it is carried to the next tab at the same screen spot.
#  - A web page cannot draw on Edge's own tab bar, so a tab change is shown at the page edge on that tab's side.
#  - One cursor only; work on hidden background tabs is not drawn.  Drawn with DOM calls and a constructed
#    stylesheet inside a closed shadow root (no HTML strings: Copilot's CSP / Trusted Types stay satisfied).
#    Fixed to the viewport (it does not follow an element that scrolls).  Hidden in diagnostics screenshots.

PEBBLE_PATH = ("M6.3 5.2 C6.8 4.6 7.5 4.4 8.2 4.7 L31.6 13.3 C33.5 14 33.4 16.6 31.5 17.2 L21.3 20.3 L17.6 30.6 "
               "C17 32.4 14.4 32.4 13.8 30.6 L6 7.2 C5.8 6.5 5.9 5.7 6.3 5.2 Z")
VISUAL_DEFAULTS = {
    "size": 38,                                       # px; about 20% bigger than a normal pointer
    "path": PEBBLE_PATH, "tip": [6.2, 5.6],           # the pointer drawing (SVG path in a 40x40 box) and its hot spot
    "colors": ["#93BFF6", "#337BD8", "#0F4FA8"],      # "deep ocean" fill: tip -> middle -> tail
    "rim": "#FFFFFF", "rim_width": 2, "edge": "#0A2540", "edge_width": 0.9,
    "shadow": "drop-shadow(0 1px 1px rgba(4,20,40,.32)) drop-shadow(0 4px 7px rgba(4,20,40,.20))",
    "ring": "#1F66C2", "ripple_size": 40, "ripple_width": 1.6, "ripple_opacity": 0.95, "glow": "#337BD8",
    "move_ms": 220, "press_ms": 90, "ripple_ms": 520, "edit_ms": 700,
    "cap_ms": 400,                                    # most the drawing may delay one real action
    "idle_opacity": 1.0, "reduced_motion": "auto",    # auto = follow Windows "reduce motion"; "on" = always jump; "off" = always glide
    "in_captures": False, "z_index": 2147483647,
}

OVERLAY_JS = r"""([op, arg, o, at]) => {
  const K = '__caseSenderCursor';
  let s = window[K];
  if (op === 'teardown') { if (s) s.teardown(); return null; }
  if (s && !s.host.isConnected) { s.teardown(); s = null; }
  if (!s) {
    if (op === 'hide') return null;
    s = window[K] = make();
  }
  return s.run(op, arg);

  function make() {
    const reduce = o.reduced_motion === 'on' || (o.reduced_motion !== 'off' && matchMedia('(prefers-reduced-motion: reduce)').matches);
    const move = reduce ? 0 : o.move_ms, k = o.size / 40, tx = o.tip[0] * k, ty = o.tip[1] * k;
    const host = document.createElement('div');
    host.setAttribute('aria-hidden', 'true');
    host.style.cssText = 'all:initial;position:fixed;inset:0;pointer-events:none;z-index:' + o.z_index + ';contain:strict';
    const root = host.attachShadow({mode: 'closed'});
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(`*{pointer-events:none;box-sizing:border-box}
      .c{position:absolute;left:0;top:0;width:${o.size}px;height:${o.size}px;opacity:0;will-change:transform;
         transition:transform ${move}ms cubic-bezier(.2,.8,.2,1),opacity 160ms ease-out}
      .c.on{opacity:1} .c.on.idle{opacity:${o.idle_opacity}}
      .b{width:100%;height:100%;transform-origin:${tx}px ${ty}px;transition:transform ${reduce ? 0 : 180}ms cubic-bezier(.3,.7,.3,1)}
      .b svg{display:block;width:100%;height:100%;overflow:visible;filter:${o.shadow}}
      .c.press .b{transform:scale(.86) rotate(-3deg);transition-duration:${o.press_ms}ms}
      .c.rel .b{animation:rel 240ms cubic-bezier(.3,1.6,.5,1)}
      @keyframes rel{0%{transform:scale(.86) rotate(-3deg)}60%{transform:scale(1.04) rotate(.5deg)}100%{transform:none}}
      .r{position:absolute;width:${o.ripple_size}px;height:${o.ripple_size}px;margin:${-o.ripple_size / 2}px 0 0 ${-o.ripple_size / 2}px;
         border-radius:50%;border:${o.ripple_width}px solid ${o.ring};opacity:0;transform:scale(.1);
         animation:rip ${o.ripple_ms}ms cubic-bezier(.16,.84,.32,1) forwards}
      .r.p{border-style:dashed;animation-duration:${o.ripple_ms + 80}ms}
      @keyframes rip{0%{opacity:${o.ripple_opacity};transform:scale(.1)}100%{opacity:0;transform:scale(1)}}
      .e{position:absolute;border-radius:14px;opacity:0;transition:opacity 160ms ease-out;box-shadow:0 0 0 2px ${o.glow}bf,0 0 0 6px ${o.glow}2e}
      .e.on{opacity:1}
      .g{position:absolute;top:18%;bottom:18%;width:3px;border-radius:3px;opacity:0;transition:opacity 180ms;
         background:linear-gradient(to bottom,transparent,${o.glow},transparent)}
      .g.on{opacity:.95}`);
    root.adoptedStyleSheets = [sheet];
    const div = cls => { const d = document.createElement('div'); d.className = cls; root.appendChild(d); return d; };
    const e = div('e'), g = div('g'), c = div('c'), b = document.createElement('div');
    b.className = 'b'; c.appendChild(b);
    const NS = 'http://www.w3.org/2000/svg';
    const el = (tag, attrs, parent) => { const n = document.createElementNS(NS, tag); for (const a in attrs) n.setAttribute(a, attrs[a]); parent.appendChild(n); return n; };
    const svg = el('svg', {viewBox: '0 0 40 40'}, b), defs = el('defs', {}, svg);
    const fill = el('linearGradient', {id: 'vcf', x1: '.1', y1: '.05', x2: '.75', y2: '1'}, defs);
    o.colors.forEach((col, i) => el('stop', {offset: [0, .48, 1][i] ?? 1, 'stop-color': col}, fill));
    const shade = el('radialGradient', {id: 'vcs', cx: '.72', cy: '.86', r: '.55'}, defs);
    el('stop', {offset: 0, 'stop-color': o.edge, 'stop-opacity': .22}, shade);
    el('stop', {offset: 1, 'stop-color': o.edge, 'stop-opacity': 0}, shade);
    el('path', {d: o.path}, el('clipPath', {id: 'vcc'}, defs));
    el('path', {d: o.path, fill: 'none', stroke: o.edge, 'stroke-width': 2 * o.edge_width + o.rim_width, 'stroke-linejoin': 'round', 'stroke-opacity': .82}, svg);
    el('path', {d: o.path, fill: 'url(#vcf)', stroke: o.rim, 'stroke-width': o.rim_width, 'stroke-linejoin': 'round'}, svg);
    const lit = el('g', {'clip-path': 'url(#vcc)'}, svg);
    el('rect', {width: 40, height: 40, fill: 'url(#vcs)'}, lit);
    if (o.highlight) {
      el('path', {d: 'M8.6 7.2 L29.4 14.9', stroke: '#FFFFFF', 'stroke-opacity': .6, 'stroke-width': 1.1, 'stroke-linecap': 'round'}, lit);
      el('path', {d: 'M8.3 8.4 L13.4 23.8', stroke: '#FFFFFF', 'stroke-opacity': .35, 'stroke-width': .9, 'stroke-linecap': 'round'}, lit);
    }
    document.documentElement.appendChild(host);

    const timers = new Set();
    const later = (fn, ms) => { const t = setTimeout(() => { timers.delete(t); fn(); }, ms); timers.add(t); return t; };
    const drop = t => { if (t) { clearTimeout(t); timers.delete(t); } };
    let x = null, y = null, leanT = null, idleT = null, editT = null, editI = null;
    const fit = (v, max) => Math.max(2, Math.min(max - 2, v));
    const inView = p => p && p[0] >= 0 && p[1] >= 0 && p[0] <= innerWidth && p[1] <= innerHeight;
    function put(nx, ny, glide) {
      nx = fit(nx, innerWidth); ny = fit(ny, innerHeight);
      const slide = glide && x !== null && !reduce;
      if (!slide) c.style.transition = 'none';
      c.style.transform = `translate(${nx - tx}px, ${ny - ty}px)`;
      drop(leanT);
      b.style.transform = slide ? `rotate(${Math.max(-5, Math.min(5, (nx - x) / 40))}deg)` : '';
      if (slide) leanT = later(() => { b.style.transform = ''; }, move * .7);
      if (!slide) { c.getBoundingClientRect(); c.style.transition = ''; }
      c.classList.add('on'); c.classList.remove('idle', 'press');
      x = nx; y = ny;
      return slide ? move : 0;
    }
    function press() { drop(leanT); b.style.transform = ''; c.classList.remove('rel'); c.classList.add('press'); }
    function release(kind) {
      c.classList.remove('press');
      if (!reduce) { c.classList.add('rel'); later(() => c.classList.remove('rel'), 260); }
      if ((kind === 'real' || kind === 'pretend') && x !== null) {
        const old = root.querySelectorAll('.r');
        if (old.length > 5) old[0].remove();
        const r = document.createElement('div');
        r.className = kind === 'pretend' ? 'r p' : 'r';
        r.style.left = x + 'px'; r.style.top = y + 'px';
        root.appendChild(r);
        later(() => r.remove(), o.ripple_ms + 300);     // timer, not animationend: background tabs skip animations
      }
      drop(idleT); idleT = later(() => c.classList.add('idle'), 1500);
    }
    function pretendAt(px, py) {
      const wait = put(px, py, true);
      later(() => { press(); later(() => release('pretend'), o.press_ms); }, wait);
      return wait + o.press_ms;
    }
    const onResize = () => { if (x !== null) put(x, y, false); };   // a smaller window: clamp, never a fake click
    addEventListener('resize', onResize);
    if (at) put(at[0], at[1], false);                                // new document: continue from the last spot
    const api = {
      host,
      track(el, ms) {      // glow around the text box, re-measured every 50 ms so it grows with a long message
        const fitBox = () => {
          if (!el.isConnected) return;
          const r = el.getBoundingClientRect();
          Object.assign(e.style, {left: (r.left - 1) + 'px', top: (r.top - 1) + 'px', width: (r.width + 2) + 'px', height: (r.height + 2) + 'px'});
        };
        drop(editT); clearInterval(editI);
        fitBox(); e.classList.add('on');
        editI = setInterval(fitBox, 50);
        editT = later(() => { clearInterval(editI); editI = null; e.classList.remove('on'); }, ms);
      },
      teardown() {
        removeEventListener('resize', onResize);
        clearInterval(editI);
        timers.forEach(clearTimeout); timers.clear();
        host.remove();
        if (window[K] === api) delete window[K];
      },
      run(op, a) {
        let wait = 0, ok = true;
        if (op === 'show') { if (a) put(a[0], a[1], false); }
        else if (op === 'move') { if (inView(a)) wait = put(a[0], a[1], true); else ok = false; }
        else if (op === 'press') press();
        else if (op === 'release') release(a);
        else if (op === 'pretend') { if (inView(a)) wait = pretendAt(a[0], a[1]); else ok = false; }
        else if (op === 'outside') {
          const menus = [...document.querySelectorAll('[role=menu]')].filter(m => m.offsetWidth || m.getClientRects().length)
            .map(m => m.getBoundingClientRect());
          if (!menus.length) ok = false;
          else {
            const left = Math.min(...menus.map(r => r.left)), right = Math.max(...menus.map(r => r.right));
            wait = pretendAt(left > 60 ? left - 36 : right + 36, menus[0].top + Math.min(menus[0].height / 2, 80));
          }
        }
        else if (op === 'edge') {
          const right = a !== 'left';
          g.style.left = right ? (innerWidth - 6) + 'px' : '3px';
          g.classList.add('on');
          wait = pretendAt(right ? innerWidth - 14 : 14, innerHeight / 2);
          later(() => g.classList.remove('on'), wait + 400);
        }
        else if (op === 'hide') host.style.visibility = a ? 'hidden' : '';
        return {at: x === null ? null : [x, y], ok, wait};
      },
    };
    return api;
  }
}"""
TRACK_JS = "(el, ms) => { const s = window.__caseSenderCursor; if (s && s.host.isConnected) s.track(el, ms); return !!s; }"


class VisualCursor:
    """The optional pointer.  Every method that wraps a real action calls it exactly once and returns its result;
    with `enabled` False (the default) each of them is just that call."""

    def __init__(self, options=None, enabled: bool = False):
        self.enabled = enabled
        self.o = {**VISUAL_DEFAULTS, **(options if isinstance(options, dict) else {})}
        self.o["highlight"] = self.o["path"] == PEBBLE_PATH       # the top-edge sheen is drawn for the pebble only
        self.cap = max(0.05, float(self.o["cap_ms"]) / 1000)
        self.front = None     # page the run last brought forward: the only one drawn on
        self.at = None        # last spot [x, y] in the window, carried from tab to tab
        self.pages = set()

    def _live(self, page) -> bool:
        if not self.enabled or page is None:
            return False
        if self.front is None:
            self.front = page
        return page is self.front

    async def _js(self, page, op, arg=None, deadline=None):
        """One drawing step, time-capped.  Any failure is ignored: the drawing never decides what happens."""
        limit = self.cap if deadline is None else max(0.05, deadline - time.monotonic())
        try:
            res = await asyncio.wait_for(page.evaluate(OVERLAY_JS, [op, arg, self.o, self.at]), limit)
        except Exception:
            return None
        if op != "teardown":
            self.pages.add(page)
        if isinstance(res, dict) and res.get("at"):
            self.at = res["at"]
        return res if isinstance(res, dict) else None

    async def _pause(self, res, deadline=None):
        if res and res.get("wait"):
            left = self.cap if deadline is None else deadline - time.monotonic()
            await asyncio.sleep(max(0.0, min(res["wait"] / 1000, left)))

    async def _box(self, locator, deadline):
        try:
            ms = max(1, (deadline - time.monotonic()) * 1000)
            return await asyncio.wait_for(locator.bounding_box(timeout=ms), ms / 1000 + 0.05)
        except Exception:
            return None

    async def _glide(self, page, point, deadline) -> bool:
        res = await self._js(page, "move", point, deadline)
        if not res or not res.get("ok"):
            return False
        await self._pause(res, deadline)
        return True

    async def _act(self, locator, action, kind, position=None):
        """Glide to the element, show the press, run the ORIGINAL action once, then the ring (kind 'real') or nothing."""
        page = getattr(locator, "page", None)
        if not self._live(page):
            return await action()
        deadline = time.monotonic() + self.cap
        box = await self._box(locator, deadline)
        moved = False
        if box:
            pos = position or {"x": box["width"] / 2, "y": box["height"] / 2}
            moved = await self._glide(page, [box["x"] + pos["x"], box["y"] + pos["y"]], deadline)
        if moved and kind == "real":
            await self._js(page, "press", None, deadline)
        try:
            result = await action()
        except Exception:
            if moved and kind == "real":
                await self._js(page, "release", "none")     # un-press; no ring, the input may never have been issued
            raise
        if moved and kind == "real":
            await self._js(page, "release", "real")
        return result

    async def click(self, locator, **kw):
        return await self._act(locator, lambda: locator.click(**kw), "real", kw.get("position"))

    async def hover(self, locator, **kw):
        return await self._act(locator, lambda: locator.hover(**kw), "none", kw.get("position"))

    async def _glow(self, locator, deadline=None):
        """Glow around the text box that follows its live size (read-only; ignored if it fails)."""
        limit = self.cap if deadline is None else max(0.05, deadline - time.monotonic())
        try:
            await asyncio.wait_for(locator.evaluate(TRACK_JS, self.o["edit_ms"], timeout=limit * 1000), limit + 0.05)
        except Exception:
            pass

    async def fill(self, locator, text, **kw):
        """Rest on the left part of the box with a glow around it, then the one real fill (no extra click).
        The glow keeps its size in step with the box, so it grows as a long message makes the box taller."""
        page = getattr(locator, "page", None)
        glowing = False
        if self._live(page):
            deadline = time.monotonic() + self.cap
            box = await self._box(locator, deadline)
            if box and await self._glide(page, [box["x"] + min(48, box["width"] / 2), box["y"] + box["height"] / 2], deadline):
                await self._glow(locator, deadline)
                glowing = True
        result = await locator.fill(text, **kw)
        if glowing:
            await self._glow(locator)      # restart its timer: stays on while the box finishes growing
            deadline = time.monotonic() + self.cap
            box = await self._box(locator, deadline)
            if box:                        # rest on the last line of the (now taller) box
                await self._glide(page, [box["x"] + min(48, box["width"] / 2), box["y"] + max(box["height"] - 14, box["height"] / 2)], deadline)
        return result

    async def follow(self, page, x, y):
        """Glide along with a real page.mouse.move (the caller still makes that move)."""
        if self._live(page):
            deadline = time.monotonic() + self.cap
            await self._glide(page, [x, y], deadline)

    async def pretend(self, page, x, y):
        """Pretend click (dashed ring) at a point: something the page script clicked, never input from us."""
        if self._live(page):
            await self._pause(await self._js(page, "pretend", [x, y]))

    async def outside(self, page):
        """Pretend click beside the open menu; the caller then presses Escape as before."""
        if self._live(page):
            await self._pause(await self._js(page, "outside"))

    async def switch(self, page, bring):
        """Browser-tab change: pretend click at the page edge on the next tab's side, then the REAL switch (`bring`,
        called once), then the cursor waits at that same spot on the new tab."""
        old = self.front
        if not self.enabled or old is page:
            return await bring()
        self.front = page
        if old is not None:
            try:
                pages = page.context.pages
                side = "right" if pages.index(page) > pages.index(old) else "left"
            except Exception:
                side = "right"
            await self._pause(await self._js(old, "edge", side))
        result = await bring()
        if self.at:
            await self._js(page, "show", self.at)
        return result

    async def hidden(self, page, hide: bool):
        if self.enabled and not self.o["in_captures"]:
            await self._js(page, "hide", hide)

    async def teardown(self):
        """Remove every drawing, listener and timer this run added; afterwards the cursor is off."""
        pages, self.pages = list(self.pages), set()
        self.enabled, self.front, self.at = False, None, None
        for page in pages:
            await self._js(page, "teardown")


CopilotTab.cursor = VisualCursor()      # off; `run` replaces it after asking (one cursor shared by every tab)


# --------------------------------------------------------------------------------------------
# 9. TRANSACTION, QUEUE AND RETRIES
# --------------------------------------------------------------------------------------------

def _key(text) -> str:
    return unicodedata.normalize("NFC", norm_ws(text)).casefold()


def _find_name(haystack: str, needle: str) -> bool:
    """`needle` appears in `haystack` as a whole name, not glued to more name characters ('a.pdf' is not in
    'aa.pdf' nor in 'a.pdf.bak.txt').  Both are already normalised with _key."""
    start = haystack.find(needle)
    while start >= 0 and needle:
        end = start + len(needle)
        if not re.match(r"[\w.\-]", haystack[start - 1:start] or " ") and not re.match(r"[\w\-]|\.\w", haystack[end:end + 2] or " "):
            return True
        start = haystack.find(needle, start + 1)
    return False


def resolve_chip(chip: dict, expected: list) -> str:
    """Expected name a chip stands for (identity, never just a count).  Copilot may show the name with status
    or size words around it ('Uploading x.pdf', 'x.pdf PDF 12 KB'), without the extension, or cut short with an
    ellipsis; each of those still has to point at exactly one expected name.  Anything else stays as seen."""
    shown = [norm_ws(chip.get(k)) for k in ("label", "title", "text") if norm_ws(chip.get(k))]
    names = sorted(set(expected), key=len, reverse=True)
    keys = {n: _key(n) for n in names}
    stems = {n: _key(os.path.splitext(n)[0]) for n in names}
    for text in shown:
        k = _key(text)
        for n in names:                                       # whole name, longest first
            if k == keys[n] or _find_name(k, keys[n]):
                return n
        owners = [n for n in names if k == stems[n] or (stems[n] and _find_name(k, stems[n]))]
        if len(owners) == 1 and len({stems[n] for n in names}) == len(names):   # extension hidden, stem unambiguous
            return owners[0]
        cut = k.rstrip(". …") if k.endswith(("…", "...")) else ""
        owners = [n for n in names if len(cut) >= 8 and keys[n].startswith(cut)]
        if len(owners) == 1:                                  # shortened with an ellipsis
            return owners[0]
    return shown[0] if shown else ""


def needle_of(message: str) -> str:
    """Letters/digits only, so Markdown rendering in the sent bubble can't break the comparison."""
    return "".join(ch for ch in message.lower() if ch.isalnum())[:60]


def judge_upload(snap: dict, expected: list) -> dict:
    """Pure decision on one snapshot (unit-tested).  Never equates count with identity."""
    observed = collections.Counter(resolve_chip(c, expected) for c in snap["chips"])
    want = collections.Counter(expected)
    missing, extra = want - observed, observed - want
    ready = (not missing and not extra and not snap["active"] and not snap["error"] and not snap["limit"]
             and snap["sendEnabled"] and not snap["generating"])
    return {"observed": sum(observed.values()), "missing": sum(missing.values()), "extra": sum(extra.values()),
            "ready": ready, "signature": (sum(observed.values()), sum((observed & want).values()), len(snap["active"]))}


# --- the answer contract (result_contract.md): the WHOLE reply is ONE line of JSON written as plain text, nothing around
# it.  Only the reply's last line is read.  Keys in any order are accepted (and put in order for the files).
RESULT_KEYS = ("COPILOT_RESULT", "DISCREPANCY_TYPE", "HEADLINE", "CASE_END_DATETIME", "REGISTER_SNAPSHOT_DATETIME",
               "CLIENT_REQUEST", "JUSTIFICATION", "A_B_COMPARISONS", "RULE_CHECKS")
ROW_KEYS = ("ITEM", "Customer_expectation", "CUSTOMER_SOURCE", "System_data", "SYSTEM_SOURCE", "MATCH", "EXPLANATION")
ROW_TEXT = tuple(k for k in ROW_KEYS if k != "MATCH")
RULE_KEYS = ("RULE", "STATUS", "EVIDENCE", "NOTE")
RESULT_WORDS = ("Correct", "Incorrect", "Inconclusive")
DISCREPANCY_WORDS = ("None", TM.PROCESSOR_ERROR, TM.AGED_CASE)
RULE_WORDS = ("Satisfied", "Not satisfied", "Not determinable", "Not applicable")
FIXUP_TEXT = ("Your previous answer was rejected by the program that reads it (attached result contract). Reply again with "
              "ONLY the corrected answer: ONE line of JSON written as plain text, starting with {\"COPILOT_RESULT\":\" and "
              "ending with }, with nothing before or after it, no code block and no markdown, with exactly the keys "
              + ", ".join(RESULT_KEYS) + " in that order. Fix exactly the problems listed below and keep the rest of your "
              "review the same.")
# Added to the visible message when answers are collected: the attached result contract is the ONLY answer format, and
# the template line shows its exact shape with THIS case's date/time values already in place (filled like the base
# message).  VDI runs 2026-11-02: first answers used another key set; then every answer failed the 'Working' + last-line
# layout - so the reply is now the JSON line alone.
ANSWER_TEMPLATE = ('{"COPILOT_RESULT":"<Correct or Incorrect or Inconclusive>","DISCREPANCY_TYPE":"<None or Potential '
                   'processor error or Possible discrepancy due to aged case>","HEADLINE":"<the outcome in at most 20 words>",'
                   '"CASE_END_DATETIME":"' + TM.PLACEHOLDERS[0] + '",'
                   '"REGISTER_SNAPSHOT_DATETIME":"' + TM.PLACEHOLDERS[1] + '","CLIENT_REQUEST":"<one sentence: the request, '
                   'its source and provenance label>","JUSTIFICATION":"<your argument for the result>","A_B_COMPARISONS":'
                   '[{"ITEM":"<what is compared>","Customer_expectation":"<value the request requires>","CUSTOMER_SOURCE":'
                   '"<document or Audit Trail entry and date; provenance: label>","System_data":"<Register value>",'
                   '"SYSTEM_SOURCE":"<Account Summary > section > field, or Nine Account Detail Sections > page > field>","MATCH":false,"EXPLANATION":"<this field only: what '
                   'differs or why it cannot be compared>"}],"RULE_CHECKS":[{"RULE":"<check '
                   'name from the rules file>","STATUS":"<Satisfied or Not satisfied or Not determinable or Not applicable>",'
                   '"EVIDENCE":"<source and provenance label>","NOTE":"<short note>"}]}')
CONTRACT_REMINDER = ("ANSWER FORMAT - this overrides any other answer format, template or JSON keys in the attached files or "
                     "above. Your WHOLE reply is ONE line of JSON written as plain text: start with {\"COPILOT_RESULT\":\" "
                     "and end with }. Nothing before it (no Working section, no heading, no explanation) and nothing after "
                     "it (no notes, sources or suggestions); no code block, no backticks, no markdown, no line breaks. "
                     "Exactly the keys " + ", ".join(RESULT_KEYS) + " in this order; each A_B_COMPARISONS row with exactly "
                     + ", ".join(ROW_KEYS) + " (MATCH true, false or null without quotes; one row per field compared, "
                     "each with its OWN EXPLANATION); each RULE_CHECKS row with exactly "
                     + ", ".join(RULE_KEYS) + ". Follow the steps of the attached result contract. Your reply must have "
                     "exactly this shape - replace every <...> with your own findings (one row per comparison and per "
                     "rule check) and keep the two date/time values exactly as they are:\n\n" + ANSWER_TEMPLATE)
REFUSAL_RE = re.compile(r"(can['’]?t|cannot|unable to|not able to|won['’]?t|not allowed to) (help|assist|provide|complete|process|"
                        r"review|share|do that|comply)|sensitive (information|data|content)|personal (data|information)|"
                        r"against (my|our|the) (policy|policies|guidelines)|i['’]m sorry", re.I)


def looks_like_refusal(text: str) -> bool:
    """A label for the report only (never decides a send): a reply without any JSON that reads like a refusal."""
    return "{" not in (text or "") and bool(REFUSAL_RE.search(text or ""))


def _filled(value) -> bool:
    """Text the contract accepts: not empty (numbers count as text; true/false/null do not)."""
    return not isinstance(value, bool) and isinstance(value, (str, int, float)) and bool(str(value).strip())


def validate_result(obj: dict, expect: dict | None = None) -> list:
    """Problems with an answer object ([] = valid), by result_contract.md.  Key ORDER is not a problem (`canonical`
    fixes it).  `expect` = what this case's message said: case_end, snapshot, age, gap (shared/timing.py) and
    rules_file (False only in send-only, where no Sub Worktype rules file is attached); None = not checked."""
    problems = []
    missing, extra = [k for k in RESULT_KEYS if k not in obj], [k for k in obj if k not in RESULT_KEYS]
    if missing:
        problems.append("missing key(s): " + ", ".join(missing))
    if extra:
        problems.append("unexpected key(s): " + ", ".join(extra))
    verdict, kind = obj.get("COPILOT_RESULT"), obj.get("DISCREPANCY_TYPE")
    if verdict not in RESULT_WORDS:
        problems.append("COPILOT_RESULT must be exactly Correct, Incorrect or Inconclusive")
    if kind not in DISCREPANCY_WORDS:
        problems.append("DISCREPANCY_TYPE must be exactly " + ", ".join(DISCREPANCY_WORDS))
    for k in ("HEADLINE", "CASE_END_DATETIME", "REGISTER_SNAPSHOT_DATETIME", "CLIENT_REQUEST", "JUSTIFICATION"):
        if not (isinstance(obj.get(k), str) and obj[k].strip()):
            problems.append(f"{k} must be non-empty text")
    rows, rules = obj.get("A_B_COMPARISONS"), obj.get("RULE_CHECKS")
    if not isinstance(rows, list):
        problems.append("A_B_COMPARISONS must be a list of rows")
    if not isinstance(rules, list):
        problems.append("RULE_CHECKS must be a list of rows")
    if problems:
        return problems
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != set(ROW_KEYS):
            problems.append(f"A_B_COMPARISONS row {i} must have exactly " + ", ".join(ROW_KEYS))
            continue
        if row["MATCH"] is not None and not isinstance(row["MATCH"], bool):
            problems.append(f"comparison row {i}: MATCH must be true, false or null")
        problems += [f"comparison row {i}: {k} must be non-empty text" for k in ROW_TEXT if not _filled(row[k])]
    for i, row in enumerate(rules, 1):
        if not isinstance(row, dict) or set(row) != set(RULE_KEYS):
            problems.append(f"RULE_CHECKS row {i} must have exactly " + ", ".join(RULE_KEYS))
            continue
        if row["STATUS"] not in RULE_WORDS:
            problems.append(f"rule check {i}: STATUS must be exactly " + ", ".join(RULE_WORDS))
        problems += [f"rule check {i}: {k} must be non-empty text" for k in ("RULE", "EVIDENCE", "NOTE") if not _filled(row[k])]
    if not rows:
        problems.append("A_B_COMPARISONS needs at least one row, always")
    rules_file = True if expect is None else expect.get("rules_file", True)
    if not rules and rules_file:
        problems.append("RULE_CHECKS needs one row per required check of the attached Sub Worktype rules file")
    if problems:
        return problems
    # section 4: the order of priority for the result
    flags, statuses = [r["MATCH"] for r in rows], [r["STATUS"] for r in rules]
    if False in flags or "Not satisfied" in statuses:
        if verdict != "Incorrect":
            problems.append("a MATCH false or a rule check 'Not satisfied' makes the result Incorrect")
    elif None in flags or "Not determinable" in statuses or not rules:
        if verdict != "Inconclusive":
            problems.append("a MATCH null, a rule check 'Not determinable' or no rule checks at all (no rules file) "
                            "makes the result Inconclusive")
    elif verdict == "Incorrect":
        problems.append("Incorrect needs a MATCH false or a rule check 'Not satisfied'")
    # section 5: the timing label
    if False not in flags:
        if kind != "None":
            problems.append("DISCREPANCY_TYPE must be None when no comparison has MATCH false")
    else:
        want = (TM.expected_discrepancy(expect) if expect is not None
                else kind if kind != "None" else TM.PROCESSOR_ERROR)
        if kind != want:
            problems.append(f"DISCREPANCY_TYPE must be '{want}' for this case age (a comparison has MATCH false)")
        elif not obj["JUSTIFICATION"].lstrip().startswith(kind + ":"):
            problems.append(f"JUSTIFICATION must begin with '{kind}:'")
        if kind == TM.AGED_CASE and TM.AGED_SENTENCE not in obj["JUSTIFICATION"]:
            problems.append(f"JUSTIFICATION must include the sentence '{TM.AGED_SENTENCE}'")
    # the timing values must be copied exactly from the message
    if expect is not None:
        if norm_ws(obj["CASE_END_DATETIME"]) != norm_ws(expect.get("case_end") or TM.NOT_PROVIDED):
            problems.append(f"CASE_END_DATETIME must be copied exactly from the message: {expect.get('case_end')}")
        snap = expect.get("snapshot") or TM.NOT_PROVIDED
        if snap != TM.NOT_PROVIDED and norm_ws(obj["REGISTER_SNAPSHOT_DATETIME"]) != norm_ws(snap):
            problems.append(f"REGISTER_SNAPSHOT_DATETIME must be copied exactly from the message: {snap}")
    return problems


def canonical(obj: dict) -> tuple:
    """(the answer with its keys in the contract's order - top level and every row, whether the order had to be fixed).
    Only for a VALID answer: the content is never changed."""
    fixed = {k: obj[k] for k in RESULT_KEYS}
    fixed["A_B_COMPARISONS"] = [{k: r[k] for k in ROW_KEYS} for r in obj["A_B_COMPARISONS"]]
    fixed["RULE_CHECKS"] = [{k: r[k] for k in RULE_KEYS} for r in obj["RULE_CHECKS"]]
    moved = (list(obj) != list(RESULT_KEYS) or any(list(r) != list(ROW_KEYS) for r in obj["A_B_COMPARISONS"])
             or any(list(r) != list(RULE_KEYS) for r in obj["RULE_CHECKS"]))
    return fixed, moved


def last_line(text) -> str:
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def working_section(text) -> str:
    """Everything of the reply above its last line (the 'Working' section), for the results workbook."""
    lines = str(text or "").rstrip().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines[:-1]).strip()


def json_objects(text: str) -> list:
    """Every JSON object inside a piece of text (plain text with or without words around it), in order."""
    decoder, found, i = json.JSONDecoder(), [], 0
    while True:
        i = text.find("{", i)
        if i == -1:
            return found
        try:
            obj, end = decoder.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
        i = end


def reply_text(answer: dict) -> str:
    """The reply as the reader sees it, line breaks included (innerText); textContent only when that is missing."""
    return answer.get("full") or answer.get("text") or ""


def parse_answer(answer: dict, expect: dict | None = None):
    """(object or None, problems) from the NEWEST reply.  Only its LAST non-empty line is the answer (the contract puts
    the Working section above it).  A result object found anywhere else (inside the Working text, a code block, or
    followed by other text) is returned with that problem, so the fix-up can name it - it is never accepted."""
    body = reply_text(answer)
    line = last_line(body)
    if line.startswith("{"):
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            return obj, validate_result(obj, expect)
        return None, ["the last line of the reply looks like JSON but is not valid JSON on one line"]
    pool = json_objects(body)[::-1]
    for block in reversed(answer.get("blocks") or []):
        pool += json_objects(block)[::-1]
    found = next((o for o in pool if "COPILOT_RESULT" in o), None)
    if found is not None:
        return found, ["the result JSON must be the very last line of the reply, as plain text with nothing after it"]
    looks = "text that looks like JSON but is not valid JSON" if "{" in body else "no JSON object"
    return None, [f"the reply has {looks} (its last line must be one JSON object written as plain text)"]


def save_result(rt: Runtime, case, status: str, obj, raw: str, tries: int, fixups: int, omitted: int, chat: str = "") -> None:
    """Local result files: <instruction id>.json (full answer) and one row in results.csv."""
    rows = (obj or {}).get("A_B_COMPARISONS") or []
    mismatches = sum(1 for r in rows if isinstance(r, dict) and r.get("MATCH") is False)
    done = now()
    write_atomic(rt.results / f"{case.id}.json", json.dumps(
        {"instruction_id": case.id, "status": status, "tries": tries, "fixups": fixups, "left_out_files": omitted,
         "finished": done, "chat": chat, "result": obj, "raw_text": raw}, indent=2))
    line = [case.id, status, (obj or {}).get("COPILOT_RESULT", ""), len(rows), mismatches, tries, fixups, omitted, done]

    def append():
        path = rt.results / "results.csv"
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["instruction_id", "status", "verdict", "rows", "differences", "tries", "fixups", "left_out_files", "finished_utc"])
            w.writerow(line)
            fh.flush()
            os.fsync(fh.fileno())
    io_retry(append, "results.csv write")


class Pending:
    """A submitted case whose answer has not been collected yet (its tab holds the conversation)."""

    def __init__(self, case, tab, generation, fixups=0):
        self.case, self.tab, self.generation, self.fixups = case, tab, generation, fixups
        self.started, self.replies_before = time.monotonic(), 0
        self.last_text, self.stable_since, self.overdue = None, None, False
        self.no_box_since, self.looked = None, 0.0     # message box gone since (a refusal can block the chat); last page look
        self.seen = ""                                 # the last page state written to the responses file (no repeats)


class Prepared:
    """Result of preparing the next case while the current one uploads (the pipeline)."""

    def __init__(self, case, plan=None, blocked="", tab=None, generation=0, left_out=(), message=""):
        self.case, self.plan, self.blocked, self.tab, self.generation = case, plan, blocked, tab, generation
        self.left_out = list(left_out)  # documents NOT sent because of the attachment limit (local detail)
        self.message = message          # THIS case's base message: the case-timing placeholders filled in


class Runner:
    def __init__(self, cfg, rt, policy, journal, ledger, log, stop, browser, redact, message, instr):
        self.cfg, self.rt, self.policy, self.journal, self.ledger = cfg, rt, policy, journal, ledger
        self.log, self.stop, self.browser, self.redact = log, stop, browser, redact
        self.message, self.instr = message, instr     # the base message TEMPLATE (filled per case: message_for)
        self.sent_text = {}               # case key -> the message actually typed for it (the needle of its sent bubble)
        self.timing = {}                  # case key -> the case-timing values put in its message (shared/timing.py)
        self.holidays = holidays_of(cfg)
        self.workbook = None              # WB.ReviewWorkbook of this run (None = no workbook, e.g. in tests)
        self.sent_ids = ledger.read()
        self.attempts = collections.Counter()
        self.prefetch = None  # (case key, asyncio.Task)
        self.pool = collections.deque()   # warm, signed-in, fresh tabs: (tab, connection generation)
        self.retry_tab = {}               # case key -> (tab, generation): an unsent tab reset for the next try
        self.model = None                 # chosen model entry (None = Copilot's own default)
        self.pending = {}                 # case key -> Pending: submitted, answer not collected yet
        self.done_tabs = collections.deque()   # tabs whose answer is collected: reset + reused when a new case needs a tab
        self.results = {}                 # case key -> (state, reason) shown in the summary
        self.partial = set()              # cases sent with files left out (never reported as plain success)
        self.fg_lock = asyncio.Lock()     # only ONE party (sender or collector) works in the front tab at a time
        self.queue, self.queue_closed = None, False
        self.chip_shapes = []             # what attachment chips looked like when names did not match (names hidden), for the run report
        self.feed = None                  # pipeline mode: PipelineFeed - cases keep arriving, each with its own instructions
        self.stdin = None                 # the run's terminal reader (set by prepare_session)
        self.transcripts = collections.defaultdict(list)   # case key -> every turn of its chat, for the responses file
        self.chat = {}                    # case key -> the chat's own address once Copilot gave it one

    # -- helpers ------------------------------------------------------------------------------
    def rec(self, case, state, **fields):
        return self.journal.record(case.key, state, alias=case.alias, instruction_id=case.id, **fields)

    def timing_for(self, case) -> dict:
        """The four case-timing values of this case's message: End Date from the CSV (pipeline; send-only has no
        CSV) and the retrieval time of the snapshot inside the case folder."""
        retrieved = None
        for doc in case.docs:
            if doc.rel.endswith(SNAPSHOT_SUFFIX) and "/" not in doc.rel.replace("\\", "/"):
                try:
                    data = json.loads(Path(doc.path).read_text("utf-8-sig"))
                    retrieved = ((data.get("Account Summary") or {}).get("metadata") or {}).get("retrievedUtc")
                except (OSError, ValueError, AttributeError):
                    retrieved = None
                break
        end = self.feed.end_date(case) if self.feed else None
        timing = TM.case_timing(end, retrieved, self.holidays, from_csv=self.feed is not None)
        timing["rules_file"] = self.feed is not None     # send-only attaches the general guidance, not a Sub Worktype file
        return timing

    def message_for(self, case) -> str:
        return self.sent_text.get(case.key) or self.message

    def expect_for(self, case):
        """What this case's answer must agree with: the timing put in its message (journal after a restart)."""
        return self.timing.get(case.key) or self.journal.cases.get(case.key, {}).get("timing")

    def note(self, case, kind: str, **fields):
        """One turn of this case's chat for the Copilot responses file (sent, reply, fix-up, page state)."""
        self.transcripts[case.key].append({"at": now(), "kind": kind, **fields})

    def keep_chat(self, case, url: str):
        """The chat's own address (Copilot gives it after the first send): kept in the journal and the results, so
        the chat can be found again - and an answer collected from it after a crash.  Never a reason to resend."""
        if url and url.startswith("http") and url.split("?")[0].rstrip("/") != str(self.cfg.copilot_url).split("?")[0].rstrip("/") \
                and self.chat.get(case.key) != url:
            self.chat[case.key] = url
            state = self.journal.cases.get(case.key, {}).get("state", "submitted")
            self.rec(case, state, conversation_url=url)

    async def look(self, p, menu: bool = True) -> dict:
        """The chat page around the newest reply (buttons, '...' menu, message box) - read only; the '...' button is the
        one thing clicked, to read its menu, and closed again with Escape."""
        try:
            async with self.fg_lock:
                await p.tab.foreground()
                state = await p.tab.page_state()
                if menu:
                    state["more_menu"] = await p.tab.more_menu()
        except Exception as exc:                      # diagnostics only: a lost connection is met by the next real step
            return {"error": safe_exc(self.redact, exc)}
        self.keep_chat(p.case, state.get("url", ""))
        return state

    def storage_alive(self):
        """Called before every new case: stop (never fall back) when S: or its share is gone."""
        try:
            os.listdir(self.cfg.cases_root)
            os.stat(self.rt.state)
        except OSError as exc:
            raise StorageError("approved storage is no longer reachable") from exc

    async def prepare(self, case: Case, want_tab: bool) -> Prepared:
        """Inventory + plan (thread, so the event loop keeps serving the current upload), then a fresh tab."""
        if case.blocked:                   # pipeline cases join the queue directly (discovery's own blocks never get here)
            return Prepared(case, blocked=case.blocked)
        try:
            await asyncio.to_thread(inventory, case, self.cfg, self.policy)
            if case.problems:
                return Prepared(case, blocked="; ".join(case.problems))
            if self.feed is not None:      # Sub Worktype instructions + snapshot, Audit Trail, documents first
                self.feed.arrange(case)
            plan, left_out = build_plan(case, self.feed.instr(case) if self.feed else self.instr, self.cfg, self.policy)
            timing = await asyncio.to_thread(self.timing_for, case)
        except Blocked as exc:
            return Prepared(case, blocked=str(exc))
        tab = None
        if want_tab:
            try:
                tab = self.pool_tab()          # prefetch only takes a warm tab; the attempt opens/recycles one if needed
            except Exception as exc:  # pipeline is an optimisation: failing here only loses the head start
                self.log("prefetch", case.alias, note=safe_exc(self.redact, exc))
        self.timing[case.key] = timing
        message = TM.fill(self.message, timing)
        if self.feed is not None:          # pipeline: where the customer request came in (Studio report), one line
            message = PL.with_case_source(message, self.feed.case_source(case))
        return Prepared(case, plan, tab=tab, generation=self.browser.generation, left_out=left_out, message=message)

    def collecting(self) -> bool:
        return self.cfg.completion_mode == "json_result"

    async def recycled_tab(self):
        """A tab whose answer is already collected goes back to a brand-new chat for the next case."""
        while self.done_tabs:
            tab, generation = self.done_tabs.popleft()
            if generation != self.browser.generation:
                continue
            try:
                await tab.reset()
                return tab
            except Exception:
                await self._abandon(tab)
        return None

    def pool_tab(self, key=None):
        """A warm tab (or the case's own reset retry tab) from the current browser connection, else None."""
        entries = [self.retry_tab.pop(key)] if key in self.retry_tab else []
        while not entries and self.pool:
            entries.append(self.pool.popleft())
        for tab, generation in entries:
            if generation == self.browser.generation:   # a reconnect makes older tab objects stale
                return tab
        return None

    def start_prefetch(self, nxt):
        if nxt is not None and (self.prefetch is None):
            self.prefetch = (nxt.key, asyncio.ensure_future(self.prepare(nxt, want_tab=True)))

    async def take_prepared(self, case) -> Prepared:
        if self.prefetch and self.prefetch[0] != case.key:
            await self.discard_prefetch()
        if self.prefetch and self.prefetch[0] == case.key:
            _, task = self.prefetch
            self.prefetch = None
            prep = await task
            if prep.tab and prep.generation != self.browser.generation:
                prep.tab = None  # connection was re-made since: that tab object is stale
            return prep
        return await self.prepare(case, want_tab=False)

    async def discard_prefetch(self):
        if self.prefetch:
            _, task = self.prefetch
            self.prefetch = None
            prep = await asyncio.gather(task, return_exceptions=True)
            if prep and isinstance(prep[0], Prepared) and prep[0].tab:
                await self._abandon(prep[0].tab)

    async def _abandon(self, tab):
        """Close an UNSENT composer tab (only ever called when no send_intent exists for it)."""
        try:
            await tab.close()
        except Exception:
            pass

    # -- one attempt --------------------------------------------------------------------------
    async def attempt(self, case: Case, prep: Prepared, n: int, route: str, nxt) -> str:
        t0, aid = time.monotonic(), uuid.uuid4().hex[:10]
        expected = [p["name"] for p in prep.plan]
        self.sent_text[case.key] = prep.message or self.message
        self.rec(case, "preparing", attempt=n, attempt_id=aid, route=route, plan=prep.plan, expected=len(expected),
                 prompt_version=self.prompt_version, omitted=len(prep.left_out), left_out=prep.left_out,
                 contract=self.collecting(), timing=self.timing.get(case.key))
        tab, usable = prep.tab, prep.tab
        prep.tab = None
        intent = reusable = False
        try:
            if not files_unchanged(prep.plan):
                raise AttemptFailed("documents changed while preparing")
            paths = await asyncio.to_thread(stage_aliases, prep.plan, self.rt, aid)
            tab = usable or self.pool_tab(case.key) or await self.recycled_tab() or await self.browser.open_tab()
            self.rec(case, "preparing", target_id=tab.target_id, url=await tab.url())
            await tab.foreground()                        # every tab is foregrounded before we work in it
            await tab.ensure_model(self.model)            # step 1 of this tab's send: the run's model, then files, message, Send
            fresh = await tab.fresh()
            if not fresh:
                raise AttemptFailed("conversation was not fresh")
            for recovery in range(int(self.cfg.upload_recoveries) + 1):
                self.rec(case, "uploading", **({"recovery": recovery} if recovery else {}))
                await tab.attach(paths, route)
                self.log("uploading", case.alias, attempt=n, route=route, expected=len(expected))
                self.start_prefetch(nxt)                 # pipeline: next case prepares while this uploads
                await tab.set_message(self.message_for(case))   # typing the message overlaps the file transfer
                try:
                    await self.wait_upload_ready(tab, case, expected)
                    break
                except UploadError:
                    if recovery >= int(self.cfg.upload_recoveries):
                        raise
                # nothing was sent: open a fresh chat in THIS tab and attach the same files again
                self.log("upload-recovery", case.alias, attempt=n,
                         note=f"upload error - fresh chat in the same tab, attaching again ({recovery + 1}/{self.cfg.upload_recoveries})")
                await tab.reset()
                await tab.foreground()
                await tab.ensure_model(self.model)
                fresh = await tab.fresh()
                if not fresh:
                    raise AttemptFailed("conversation was not fresh")
            await self.pre_send_checks(tab, case, prep.plan)
            self.rec(case, "upload_ready", observed=len(expected))
            self.stop.check()
            # ---- point of no return: intent is durable BEFORE the single send action ----
            self.rec(case, "send_intent", target_id=tab.target_id)
            intent = True
            outcome = await self.send_and_confirm(tab, case, expected)
            partial = outcome == "submitted" and prep.left_out
            self.log("submitted_partial" if partial else outcome, case.alias, attempt=n, route=route,
                     elapsed=round(time.monotonic() - t0, 1))
            if outcome == "submitted" and self.collecting():
                self.watch(case, tab)                    # its answer is collected in the background from now on
            return outcome
        except (Stopped, asyncio.CancelledError):
            if not intent:
                self.rec(case, "cancelled", note="stopped before any send")
            raise
        except ConnectionLost:
            if intent:
                raise
            await self.browser.reconnect()               # may raise RecoveryRequired -> run pauses
            raise AttemptFailed("browser connection lost before send")
        except AttemptFailed:
            reusable = True
            raise
        except UiError as exc:
            reusable = True
            raise AttemptFailed(str(exc)) from exc
        finally:
            if tab and not intent:
                if self.cfg.diagnostics_capture:
                    await tab.capture(self.rt.diagnostics / f"LOCAL-ONLY-{case.alias}-{n}")
                kept = False
                if reusable:        # unsent and still alive: refresh THIS tab to a new chat for the next try
                    try:
                        await tab.reset()
                        self.retry_tab[case.key] = (tab, self.browser.generation)
                        kept = True
                    except Exception:
                        pass
                if not kept:
                    await self._abandon(tab)             # unsent composer: safe to discard
            if not intent:
                clean_staging(self.rt, aid)

    async def wait_upload_ready(self, tab, case, expected):
        """Observe-only loop: never re-assigns files.  Fails on stall/error/extra; succeeds only after the
        exact set has been ready continuously for stable_seconds."""
        cfg, t0 = self.cfg, time.monotonic()
        last_sig, last_change, stable_since, clicks, waited = None, time.monotonic(), None, 0, False
        while True:
            snap = await tab.snapshot()
            verdict = judge_upload(snap, expected)
            if snap["limit"]:
                raise Blocked("Copilot reported an attachment limit for this case")
            if snap["error"]:
                if clicks < cfg.upload_retry_clicks and await tab.click_upload_retry():
                    clicks += 1
                elif not waited:            # no "Try again" button (left): look once more after a short pause
                    waited = True
                    self.log("upload-recovery", case.alias, note=f"upload error shown - looking again in {cfg.upload_error_grace_seconds}s")
                    await self.stop.sleep(cfg.upload_error_grace_seconds)
                    continue
                else:
                    raise UploadError("Copilot reported an upload error")
                last_change, stable_since = time.monotonic(), None
            if verdict["extra"]:
                self.note_chips(case, snap, expected, time.monotonic() - t0)
            if verdict["extra"] and verdict["observed"] > len(expected):     # more chips than files: a real extra attachment
                self.dump_chips(case, snap, expected)
                raise AttemptFailed("unexpected attachment present")
            # Not more chips than files, only names that do not match (yet): while a big file loads Copilot may show it
            # under a temporary hash-style name.  That is "still loading", not an error - it gets a longer stall window.
            patience = cfg.upload_no_progress * (3 if verdict["extra"] else 1)
            if verdict["signature"] != last_sig:
                last_sig, last_change = verdict["signature"], time.monotonic()
                self.log("upload-progress", case.alias, expected=len(expected), observed=verdict["observed"])
            if verdict["ready"]:
                stable_since = stable_since or time.monotonic()
                if time.monotonic() - stable_since >= cfg.stable_seconds:
                    return
            else:
                stable_since = None
            if time.monotonic() - last_change > patience or time.monotonic() - t0 > cfg.upload_timeout:
                if verdict["extra"]:
                    self.dump_chips(case, snap, expected)       # what the page called the files: lets the matching be tuned
                raise AttemptFailed(f"upload stalled at {verdict['observed'] - verdict['extra']}/{len(expected)} attachments"
                                    if time.monotonic() - last_change > patience else "upload timed out")
            await self.stop.sleep(cfg.poll_ms / 1000)

    def note_chips(self, case, snap, expected, seconds: float):
        """Shape-only record of the chips (no names) when some do not match, for the run report; deduplicated."""
        rows = []
        for c in snap["chips"]:
            name = resolve_chip(c, expected)
            raw = c.get("label") or c.get("title") or c.get("text") or ""
            rows.append({"doc": expected.index(name) + 1 if name in expected else None, "via_label": bool(c.get("label")), "label": c.get("label"),
                         "text": c.get("text"), "title": c.get("title"), **_shape(raw)})
        key = (case.alias, json.dumps(rows, sort_keys=True), len(snap["active"]))
        if len(self.chip_shapes) < 200 and (not self.chip_shapes or self.chip_shapes[-1].get("_key") != key):
            self.chip_shapes.append({"_key": key, "case": case.alias, "expected_names": list(expected), "after_s": round(seconds, 1), "chips": len(rows), "expected": len(expected),
                                     "busy": len(snap["active"]), "error": bool(snap["error"]), "send_enabled": snap["sendEnabled"], "rows": rows})

    def dump_chips(self, case, snap, expected):
        """What the page showed when the attachment set was rejected.  Real names: local state folder only."""
        try:
            write_atomic(self.rt.state / f"upload-mismatch-{case.alias}.json", json.dumps(
                {"ts": now(), "expected": expected, "chips": snap["chips"], "active": snap["active"],
                 "error": snap["error"], "limit": snap["limit"]}, indent=1))
        except PersistenceError:
            pass

    async def pre_send_checks(self, tab, case, plan):
        """Everything that must be true at the moment of sending (case, conversation, text, set, model)."""
        rec = self.journal.cases[case.key]
        if tab.target_id != rec.get("target_id"):
            raise AttemptFailed("tab identity changed")
        if rec.get("state") in ("send_intent", "submitted", "submission_uncertain"):
            raise AttemptFailed("a send was already recorded for this case")
        self.storage_alive()
        await tab.foreground()                        # the send must happen in the visible, active tab
        message = self.message_for(case)
        ev = await tab.evidence(needle_of(message))   # (fresh() would fail here: our own chips are attached)
        if ev["users"] or ev["replies"]:
            raise AttemptFailed("conversation already contains messages")
        if norm_ws(await tab.message_text()) != norm_ws(message):  # text may reset while uploading: re-fill once
            await tab.set_message(message)
            if norm_ws(await tab.message_text()) != norm_ws(message):
                raise AttemptFailed("composer text does not match the configured message")
        snap = await tab.snapshot()
        names = [p["name"] for p in plan]
        if not judge_upload(snap, names)["ready"]:
            raise AttemptFailed("attachment set no longer ready")
        self.shown_at_send = [{"file": resolve_chip(c, names), "shown_as": c.get("label") or c.get("text") or ""} for c in snap["chips"]]
        self.note_chips(case, snap, names, 0.0)        # every case's chips in the run report, not only mismatches
        if not files_unchanged(plan):
            raise AttemptFailed("documents changed during upload")

    async def send_and_confirm(self, tab, case, expected) -> str:
        """After send_intent we never raise Stopped and never resend.  Anything unresolved = uncertain."""
        try:  # again, right before the click (another tab may have taken the focus); never skips the send itself
            await tab.foreground()
        except Exception as exc:
            self.log("foreground", case.alias, note=safe_exc(self.redact, exc))
        try:
            await tab.click_send()
        except Exception as exc:  # a click that raised may still have gone through: reconcile, don't retry
            self.log("send-error", case.alias, note=safe_exc(self.redact, exc))
        ev = await self.reconcile(case, tab, self.cfg.send_confirm_seconds + self.cfg.reconcile_seconds)
        if isinstance(ev, str):
            return self.finish_uncertain(case, ev)
        if ev["users"] != 1:
            return self.finish_uncertain(case, "unexpected number of user messages")
        stem = lambda n: os.path.splitext(n)[0].casefold()   # the sent bubble shows names without extensions
        names = collections.Counter(stem(n) for n in ev.get("names") or [])
        if names and names != collections.Counter(stem(n) for n in expected):
            return self.finish_uncertain(case, "attachments shown in the sent message differ from the plan")
        try:
            url = await tab.url()
        except Exception:
            url = ""
        self.rec(case, "submitted", conversation_url=url,
                 evidence={"user_message": True, "attachments_visible": bool(names),
                           "generating_seen": ev["generating"], "reply_seen": bool(ev["replies"])})
        self.mark_sent(case, "submitted")
        self.note(case, "sent", attachments=list(expected), shown_at_send=getattr(self, "shown_at_send", []),
                  in_sent_message=list(ev.get("names") or []), address=url)
        self.keep_chat(case, url)
        return "submitted"

    async def reconcile(self, case, tab, window: float):
        """Look at the SAME conversation (rebinding by exact target id after a reconnect).  Returns the
        evidence dict, or a short reason string when it can't be proven."""
        deadline, target, needle = time.monotonic() + window, tab.target_id, needle_of(self.message_for(case))
        while time.monotonic() < deadline:
            try:
                ev = await tab.evidence(needle)
                if ev["match"]:
                    return ev
            except ConnectionLost:
                try:
                    await self.browser.reconnect()
                except (RecoveryRequired, SenderError) as exc:
                    return f"connection could not be re-established ({type(exc).__name__})"
                tab = await self.browser.find_tab(target)
                if tab is None:
                    return "original tab is gone after a possible send"
            except UiError:
                pass
            await plain_sleep(self.cfg.poll_ms / 1000)
        return "no confirmation of the submission was observed"

    def finish_uncertain(self, case, reason: str) -> str:
        self.rec(case, "submission_uncertain", reason=reason)
        self.mark_sent(case, "uncertain")
        self.log("submission_uncertain", case.alias, note=reason)
        return "submission_uncertain"

    def mark_sent(self, case, state: str):
        omitted = self.journal.cases.get(case.key, {}).get("omitted")
        state = "partial" if (state == "submitted" and omitted) else state   # shown in the ledger so it is not forgotten
        if self.sent_ids.get(case.id) != state:       # a resubmission must not write a second ledger line
            self.ledger.add(case.id, state)
        self.sent_ids[case.id] = state
        self.rec(case, "submission_uncertain" if state == "uncertain" else "submitted", ledger_written=True)

    # -- answers ------------------------------------------------------------------------------
    def watch(self, case, tab):
        self.pending[case.key] = Pending(case, tab, self.browser.generation)
        self.results[case.key] = ("answer_pending", "waiting for Copilot's answer")

    async def resume(self, by_key: dict):
        """Re-run rule: a case that was submitted but never answered gets its answer collected from its saved
        conversation (same tab by exact target id, else the saved conversation link in a new tab).  Never resent."""
        for key, rec in list(self.journal.cases.items()):
            case = by_key.get(key)
            if not (case and rec.get("contract") and rec.get("state") in ("submitted", "fixup_sent")):
                continue
            tab = None
            try:
                if rec.get("target_id"):
                    tab = await self.browser.find_tab(rec["target_id"])
                if tab is None and rec.get("conversation_url", "").startswith("http"):
                    tab = await self.browser.open_url_tab(rec["conversation_url"])
            except SenderError:
                tab = None
            if tab is None:
                self.log("WARNING", case.alias, note="submitted earlier but its conversation could not be found again")
                self.results[key] = ("answer_unavailable", "conversation not found - check Copilot manually")
                continue
            self.pending[key] = Pending(case, tab, self.browser.generation, fixups=rec.get("fixups", 0))
            self.results[key] = ("answer_pending", "collecting an answer from an earlier run")
            self.log("recovered", case.alias, note="collecting the answer of an earlier submission")

    async def collect_loop(self):
        """Background collector: visits each answering tab in turn (bringing it to the front), judges finished
        answers, asks for fix-ups, and finishes overdue cases when nothing else is left to send."""
        while True:
            if not self.pending:
                if self.queue_closed:
                    return
                await asyncio.sleep(0.3)
                continue
            for key in list(self.pending):
                if key in self.pending:
                    await self.visit(self.pending[key])
            await asyncio.sleep(self.cfg.collect_poll_seconds)

    async def visit(self, p):
        case, cfg = p.case, self.cfg
        try:
            async with self.fg_lock:                  # never while the sender works in the front tab
                await p.tab.foreground()
                answer = await p.tab.read_answer()
        except ConnectionLost:
            await self.rebind(p)
            return
        except UiError:
            return                                    # try this tab again on the next round
        moment, elapsed = time.monotonic(), time.monotonic() - p.started
        if elapsed > cfg.answer_overdue_minutes * 60 and not p.overdue:
            p.overdue = True
            self.log("WARNING", case.alias, note=f"answer overdue ({cfg.answer_overdue_minutes} min): still waiting, not resending")
        finished = answer["replies"] > p.replies_before and not answer["generating"] and answer["text"].strip()
        if not finished:
            p.last_text = p.stable_since = None
            if await self.blocked(p, answer):
                return
            if p.overdue and not self.queue:          # nothing left to send: stop waiting, report it
                self.finish_without_answer(p, "response_timeout", "no answer within the overdue limit")
            return
        if answer["text"] != p.last_text:
            p.last_text, p.stable_since = answer["text"], moment
        if moment - p.stable_since >= cfg.answer_stable_seconds:
            await self.judge(p, answer)

    async def rebind(self, p):
        """Connection lost while collecting: reconnect, then find the tab again by its exact target id."""
        async with self.fg_lock:
            await self.browser.reconnect()
        tab = await self.browser.find_tab(p.tab.target_id)
        rec = self.journal.cases.get(p.case.key, {})
        if tab is None and rec.get("conversation_url", "").startswith("http"):
            tab = await self.browser.open_url_tab(rec["conversation_url"])
        if tab is None:
            self.finish_without_answer(p, "response_timeout", "conversation lost after a reconnect")
        else:
            p.tab, p.generation = tab, self.browser.generation

    BLOCKED_SECONDS = 5          # message box gone this long (not generating) = Copilot blocked the chat
    LOOK_EVERY_SECONDS = 4       # while no reply is finished: how often the page is looked at

    async def blocked(self, p, answer) -> bool:
        """No finished reply yet: a refusal can show buttons (Try again, New chat) without a normal reply, or remove the
        message box altogether.  What is seen is recorded (once per change); a chat without a message box for
        BLOCKED_SECONDS ends the case as refused_chat_blocked.  Nothing on the page is clicked."""
        if answer["generating"] or time.monotonic() - p.looked < self.LOOK_EVERY_SECONDS:
            return False
        p.looked = time.monotonic()
        try:
            state = await p.tab.page_state()
        except Exception:
            return False
        self.keep_chat(p.case, state.get("url", ""))
        sig = json.dumps([state.get("composer"), state.get("notable_buttons"), state.get("alerts"), state.get("replies")], sort_keys=True)
        if sig != p.seen and (not state.get("composer") or state.get("alerts")
                              or any(not b["in_sidebar"] for b in state.get("notable_buttons") or [])):
            p.seen = sig
            self.note(p.case, "page", reason="no finished reply yet - what the chat shows", page=state)
        if state.get("composer"):
            p.no_box_since = None
            return False
        p.no_box_since = p.no_box_since or time.monotonic()
        if time.monotonic() - p.no_box_since < self.BLOCKED_SECONDS:
            return False
        full = await self.look(p)
        self.note(p.case, "blocked", reason="the chat has no message box any more - nothing was clicked", page=full)
        self.finish_without_answer(p, "refused_chat_blocked", "Copilot refused and its chat has no message box any more "
                                   "(see the Copilot responses file for its text and buttons) - nothing was clicked",
                                   raw=state.get("page_text_end", ""))
        return True

    async def judge(self, p, answer):
        obj, problems = parse_answer(answer, self.expect_for(p.case))
        text = reply_text(answer)
        refusal = obj is None and looks_like_refusal(answer["text"])
        state = await self.look(p)
        self.note(p.case, "reply", text=text, valid=obj is not None and not problems, problems=problems,
                  keys=sorted(obj) if isinstance(obj, dict) else [], looks_like_refusal=refusal, page=state)
        if obj is not None and not problems:
            return self.finish_valid(p, obj, text)
        self.log("fixup", p.case.alias, note=("the reply looks like a refusal; " if refusal else "")
                 + "answer structure problem: " + "; ".join(problems[:3])
                 + (f" (keys returned: {', '.join(sorted(obj)[:12])})" if isinstance(obj, dict) else ""))
        if not state.get("composer", True):
            self.note(p.case, "blocked", reason="the reply removed the message box - no resend possible, nothing was clicked", page=state)
            return self.finish_without_answer(p, "refused_chat_blocked", "Copilot refused and its chat has no message box any "
                                              "more (see the Copilot responses file) - nothing was clicked", raw=answer["text"])
        if p.fixups < self.cfg.fixup_requests:
            await self.request_fixup(p, answer, problems)
        else:
            await self.business_retry(p, problems, answer["text"])

    async def request_fixup(self, p, answer, problems):
        text = FIXUP_TEXT + " Problems found: " + "; ".join(problems[:4]) + "."
        try:
            async with self.fg_lock:
                await p.tab.send_followup(text)
        except ConnectionLost:
            return await self.rebind(p)
        except UiError as exc:
            self.log("fixup", p.case.alias, note=f"could not send the fix-up request: {safe_exc(self.redact, exc)}")
            self.note(p.case, "fixup", text=text, confirmed=False, problem=safe_exc(self.redact, exc))
            return
        deadline, confirmed = time.monotonic() + 30, False
        while time.monotonic() < deadline:               # confirm: one more user message in this chat
            try:
                if (await p.tab.read_answer())["users"] > answer["users"]:
                    confirmed = True
                    break
            except SenderError:
                pass
            await asyncio.sleep(0.3)
        p.fixups += 1                                    # counted even if unconfirmed, so this always ends
        p.replies_before, p.last_text, p.stable_since = answer["replies"], None, None
        self.rec(p.case, "fixup_sent", fixups=p.fixups, problems="; ".join(problems[:4]), confirmed=confirmed)
        state = {} if confirmed else await self.look(p)
        self.note(p.case, "fixup", text=text, confirmed=confirmed, **({"page": state} if state else {}))
        if not confirmed and state.get("composer") is False:   # the refusal blocked the chat: the resend could not arrive
            return self.finish_without_answer(p, "refused_chat_blocked", "Copilot refused and the resend could not be sent: "
                                              "the chat has no message box any more - nothing was clicked", raw=answer["text"])
        self.log("fixup", p.case.alias, request=f"{p.fixups}/{self.cfg.fixup_requests}",
                 note="asked Copilot to resend in the right structure" + ("" if confirmed else
                      " - NOT confirmed: the request did not appear in the chat"))

    async def business_retry(self, p, problems, raw: str):
        """Fix-ups did not help: resubmit the SAME instruction ID in this tab refreshed to a new chat, within the
        same total-tries budget.  (The only case where a submitted ID is sent again: no valid answer exists.)"""
        case, key = p.case, p.case.key
        if self.attempts[key] >= self.cfg.max_attempts:
            refused = any(t.get("looks_like_refusal") for t in self.transcripts.get(key, []))
            return self.finish_without_answer(p, "result_invalid", "no valid answer structure after all tries"
                                              + (" - the replies look like a refusal by Copilot" if refused else ""), raw=raw)
        try:
            async with self.fg_lock:
                await p.tab.reset()
            self.retry_tab[key] = (p.tab, self.browser.generation)
        except Exception:
            await self._abandon(p.tab)
        self.rec(case, "retry_pending", reason="answer structure still invalid after the fix-up requests")
        self.log("resubmit", case.alias, note=f"resubmitting in a refreshed tab (try {self.attempts[key] + 1}/{self.cfg.max_attempts})")
        del self.pending[key]
        self.queue.append(case)

    def finish_valid(self, p, obj, raw):
        case = p.case
        obj, moved = canonical(obj)                      # keys in the contract's order; the content never changes
        verdict, kind = obj["COPILOT_RESULT"], obj["DISCREPANCY_TYPE"]
        rows, rules = obj["A_B_COMPARISONS"], obj["RULE_CHECKS"]
        diff = sum(1 for r in rows if r["MATCH"] is False)
        unknown = sum(1 for r in rows if r["MATCH"] is None)
        failed = sum(1 for r in rules if r["STATUS"] == "Not satisfied")
        undetermined = sum(1 for r in rules if r["STATUS"] == "Not determinable")
        omitted = self.journal.cases.get(case.key, {}).get("omitted", 0)
        save_result(self.rt, case, "result_valid", obj, raw, self.attempts[case.key], p.fixups, omitted, self.chat.get(case.key, ""))
        self.rec(case, "result_valid", verdict=verdict, discrepancy=kind, rows=len(rows), differences=diff,
                 not_compared=unknown, rule_checks=len(rules), not_satisfied=failed, not_determinable=undetermined,
                 fixups=p.fixups, key_order_fixed=moved)
        note = (f"{'no discrepancy' if kind == 'None' else kind}; {len(rows)} comparison(s), {diff} difference(s), "
                f"{unknown} not compared; {len(rules)} rule check(s), {failed} not satisfied, {undetermined} not determinable"
                + (f"; {omitted} file(s) were left out" if omitted else "") + ("; key order fixed by the script" if moved else ""))
        for check in (self.expect_for(case) or {}).get("notes") or []:     # case timing sent as 'Not provided'
            note += "; " + check
            self.log("WARNING", case.alias, note=check)
        self.results[case.key] = ("result_" + verdict.lower(), note)
        self.log("result_" + verdict.lower(), case.alias, discrepancy=kind, comparisons=len(rows), differences=diff,
                 rule_checks=len(rules), fixups=p.fixups)
        del self.pending[case.key]
        self.done_tabs.append((p.tab, p.generation))     # free to be reset and reused
        self.to_workbook(case, obj, raw)

    def to_workbook(self, case, obj, raw):
        """The valid answer into Copilot review results.xlsx.  A workbook open in Excel is never waited for: it is
        written again after the next answer and at the end of the run.  Never stops the run."""
        if self.workbook is None:
            return
        timing = self.expect_for(case) or {}
        info = self.feed.info(case) if self.feed else {"iid": case.id, "account": case.ref}
        info.update(gap=timing.get("gap", ""), age=timing.get("age", ""))
        try:
            if not self.workbook.add(info, obj, working_section(raw)):
                self.log("WARNING", case.alias, note=f"'{WB.NAME}' is open in Excel - it is written again after the "
                                                     "next answer and at the end of the run (close it there)")
        except Exception as exc:
            self.log("WARNING", case.alias, note=f"the results workbook could not be written: {safe_exc(self.redact, exc)}")

    def finish_without_answer(self, p, state: str, reason: str, raw: str = ""):
        case = p.case
        save_result(self.rt, case, state, None, raw, self.attempts[case.key], p.fixups, 0, self.chat.get(case.key, ""))
        self.rec(case, state, reason=reason, fixups=p.fixups)
        self.results[case.key] = (state, reason)
        self.log(state, case.alias, note=reason)
        del self.pending[case.key]

    # -- queue --------------------------------------------------------------------------------
    async def run(self, queue: collections.deque) -> dict:
        self.queue, self.queue_closed, deferred, total = queue, False, set(), len(queue)
        same_reason = collections.Counter()
        collector = asyncio.ensure_future(self.collect_loop()) if self.collecting() else None
        feed, polled = self.feed, 0.0
        try:
            while queue or self.pending or (feed is not None and not feed.done):
                self.stop.check()
                if collector and collector.done():
                    collector.result()                    # a collector failure (e.g. reconnect budget) stops the run
                if feed is not None and feed.stopping():  # stop safely: nothing new is sent, answers are still collected
                    for c in queue:
                        self.results.setdefault(c.key, ("not_sent_stopped", feed.stop_reason()))
                    queue.clear()
                elif feed is not None and (not queue or time.monotonic() - polled > 2):
                    polled = time.monotonic()            # pipeline: cases that became complete since the last look
                    for c in await asyncio.to_thread(feed.poll):
                        if self.sent_ids.get(c.id) is None:
                            queue.append(c)
                            total += 1
                if not queue:                             # only answers are outstanding (or the next case is still on its way)
                    await asyncio.sleep(0.3 if feed is None else 1.0)
                    continue
                case = queue.popleft()
                self.storage_alive()
                nxt = queue[0] if queue else None
                prep = await self.take_prepared(case)
                if prep.blocked:
                    self.rec(case, "preflight_blocked", reason=prep.blocked)
                    self.log("preflight_blocked", case.alias, note=prep.blocked)
                    self.results[case.key] = ("preflight_blocked", prep.blocked)
                    self.start_prefetch(nxt)
                    continue
                self.log("start", case.alias, queue=f"{total - len(queue)}/{total}", attachments=len(prep.plan))
                if prep.left_out:
                    self.log("WARNING", case.alias, note=f"{len(prep.left_out)} file(s) will NOT be sent: the case has more files "
                                                          f"than the {self.cfg.max_attachments}-attachment limit (fixed files included)")
                elif len(prep.plan) >= int(self.cfg.max_attachments):
                    self.log("at-limit", case.alias, note=f"{len(prep.plan)}/{self.cfg.max_attachments} attachments "
                                                           "(fixed files included): this case uses the whole allowance")
                outcome, reason = "retry_pending", ""
                for _ in range(self.cfg.immediate_retries):
                    if self.attempts[case.key] >= self.cfg.max_attempts:
                        break
                    self.attempts[case.key] += 1
                    n = self.attempts[case.key]
                    route = "bulk" if n % 2 else "sequential"     # bulk first, sequential on the next fresh attempt
                    try:
                        async with self.fg_lock:                  # the sender owns the front tab for the whole attempt
                            outcome = await self.attempt(case, prep, n, route, nxt)
                        reason = ""                               # an earlier failed attempt is not this outcome's reason
                        break
                    except AttemptFailed as exc:
                        reason = self.redact(str(exc))
                        getattr(self.log, "trace", lambda *a: None)(exc, f"{case.alias} attempt {n} ({route})")
                        self.rec(case, "retry_pending", reason=reason, attempt=n)
                        self.log("attempt-failed", case.alias, attempt=n, route=route, note=reason)
                        await self.stop.sleep(self.cfg.retry_backoff[min(n - 1, len(self.cfg.retry_backoff) - 1)])
                        prep = await self.prepare(case, want_tab=False)   # fresh manifest for the next attempt
                        if prep.blocked:
                            outcome, reason = "preflight_blocked", prep.blocked
                            break
                    except Blocked as exc:
                        outcome, reason = "preflight_blocked", str(exc)
                        break
                if outcome == "preflight_blocked":
                    self.rec(case, "preflight_blocked", reason=reason)
                elif outcome == "retry_pending":
                    if self.attempts[case.key] < self.cfg.max_attempts and case.key not in deferred:
                        deferred.add(case.key)
                        queue.append(case)                       # tail: first-attempt cases go first
                        total += 1
                        self.log("deferred", case.alias, note="moved to the end of the queue")
                        continue
                    outcome = "failed_exhausted"
                    self.rec(case, "failed_exhausted", reason=reason)
                else:
                    same_reason.clear()
                    if outcome == "submitted" and prep.left_out:
                        self.partial.add(case.key)
                        if not self.collecting():
                            outcome = "submitted_partial"
                            reason = f"{len(prep.left_out)} file(s) left out (attachment limit) - sent files only"
                if case.key in self.retry_tab and outcome != "retry_pending":   # finished: close its leftover unsent tab
                    await self._abandon(self.retry_tab.pop(case.key)[0])
                if not (outcome == "submitted" and self.collecting()):    # collector owns the result of a submitted case
                    self.results[case.key] = (outcome, reason)
                if outcome in ("failed_exhausted", "preflight_blocked") and reason:
                    same_reason[reason] += 1
                    if same_reason[reason] >= 3 and outcome == "failed_exhausted":  # no-progress guard
                        raise RecoveryRequired("three cases failed the same way - likely an environment problem; run paused")
                self.journal.snapshot()
        finally:
            self.queue_closed = True
            if collector:
                collector.cancel()
                await asyncio.gather(collector, return_exceptions=True)
        return self.results

    prompt_version = ""


# --------------------------------------------------------------------------------------------
# 9b. PIPELINE FEED (Run.cmd run): cases arrive while Part 1 is still downloading the next ones
# --------------------------------------------------------------------------------------------

CHECK_SECONDS = 60          # how long the sign-in check waits for Part 1 / Part 2 to answer


class PipelineFeed:
    """This sender's side of the daily pipeline (the whole contract is in shared/pipeline.py).

    The queue is not one scan at start: the coordinator hands a case over once it is complete (its folder moved from
    CASES_ROOT\\.work into CASES_ROOT + RUNTIME_ROOT\\pipeline\\cases\\<id>.json) and `poll` picks it up within seconds.
    Each case gets daily_review_instructions.md, ITS Sub Worktype's instructions file and the result contract, and its
    files go in the order snapshot, Audit Trail, documents - so what is left out over max_attachments is always the
    last documents.  Its message carries the case timing of its CSV row (End Date) and snapshot.
    A stop (e.g. System 2 Access Denied) empties the queue; answers already sent are still collected."""

    def __init__(self, run_dir, ctx, salt: str):
        from shared import pipeline as P
        self.P, self.ctx, self.salt = P, ctx, salt
        self.paths = P.Paths(ctx.cfg.runtime_root, ctx.cfg.cases_root, run_dir)
        self.control = P.Control(self.paths)
        self.plan = P.read_plan(self.paths)
        self.wanted = [c["iid"] for c in self.plan["cases"] if c.get("needs") in ("download", "send")]
        self.parts = [p for p in ("part1", "part2") if self.plan.get("parts", {}).get(p)]
        self.contract = (doc_of(Path(ctx.cfg.result_contract_path))
                         if ctx.cfg.completion_mode == "json_result" and ctx.cfg.result_contract_path else None)
        self.daily = doc_of(Path(ctx.cfg.daily_instructions_path))
        self.rows = {c["iid"]: c for c in self.plan["cases"]}     # the CSV row of each instruction ID
        self.seen, self.instr_of, self.order_of, self.cases, self.sub_of = set(), {}, {}, [], {}
        self.closed = False

    # -- the queue ------------------------------------------------------------------------------
    @property
    def done(self) -> bool:
        """No case will arrive any more: everything handed over was polled, or the run is stopping."""
        return self.closed or bool(self.stopping())

    def stopping(self):
        return self.control.stopped()

    def stop_reason(self) -> str:
        return "run stopped before this case was sent: " + str((self.control.stopped() or {}).get("reason", ""))

    def expected(self, sent) -> int:
        return len([i for i in self.wanted if i not in sent])

    def poll(self) -> list:
        """Cases handed over since the last call, as Case objects (redaction aliases registered like discover())."""
        closed = self.control.feed_closed()        # read FIRST: a case handed over just before closing is still seen
        out, red, policy = [], self.ctx.red, self.ctx.policy
        for iid in self.wanted:
            if iid in self.seen:
                continue
            m = self.P.read_json(self.paths.cases / f"{iid}.json")
            path = Path(self.ctx.cfg.cases_root) / m["folder"] if m else None
            if not path or not path.is_dir():
                continue
            self.seen.add(iid)
            case = Case(path.name, path, policy.ident(path), self.salt)
            red.add(case.name, case.alias)
            red.add(case.id, case.alias)
            red.ids[case.alias] = case.id
            red.add(case.ref, case.alias + "-ref")
            try:
                policy.check(case.path, "case folder")
                # Mission Control hands over no instructions file (its agents have them); Copilot/Azure always do.
                needs_rules = self.plan.get("reviewer") != "mission_control"
                fixed = ([doc_of(policy.check(m.get("guidance") or "", "Sub Worktype instructions"))]
                         if needs_rules or m.get("guidance") else [])
            except (PathError, OSError) as exc:
                case.blocked, fixed = (str(exc) if isinstance(exc, PathError) else
                                       "the Sub Worktype instructions file could not be read"), []
            self.instr_of[case.key] = [self.daily] + fixed + ([self.contract] if self.contract else [])
            self.order_of[case.key] = list(m.get("order") or [])
            self.sub_of[case.key] = m.get("sub_worktype") or ""
            out.append(case)
            self.cases.append(case)
        self.closed = closed
        return out

    def instr(self, case) -> list:
        return self.instr_of.get(case.key) or []

    def end_date(self, case) -> str:
        """The CSV's End Date of this case ('' when the CSV has none for it)."""
        return (self.rows.get(case.id) or {}).get("end_date", "")

    def case_source(self, case) -> str:
        """The Studio report's case source of this case - where the customer request came in ('' = not stated)."""
        return (self.rows.get(case.id) or {}).get("case_source", "")

    def info(self, case) -> dict:
        """What the results workbook shows about the case besides Copilot's answer."""
        row = self.rows.get(case.id) or {}
        return {"iid": case.id, "account": row.get("account", ""), "client_number": row.get("client_number", ""),
                "sub_worktype": self.sub_of.get(case.key) or row.get("sub_worktype_csv", ""),
                "case_source": row.get("case_source", "")}

    def arrange(self, case) -> None:
        """Snapshot, Audit Trail, then documents in System 1's Received Documents order; anything else after, by name."""
        rank = {name.casefold(): i for i, name in enumerate(self.order_of.get(case.key, []))}
        case.docs.sort(key=lambda d: (rank.get(d.rel.casefold(), len(rank)), d.rel.casefold()))

    # -- sign-in check, progress, pauses -------------------------------------------------------
    async def confirm_ready(self, stdin, log, stop) -> None:
        """Nothing starts until you press Enter AND every part confirms its own system: Part 1 sees exactly one System 1
        tab showing My Inbox, Part 2 opens a System 2 page that shows 'logout'.  Copilot is already confirmed here."""
        if not self.parts:
            self.control.go()
            return
        names = {"part1": "System 1", "part2": "System 2"}
        missing = self.plan.get("no_guidance") or []
        say("\n" + "=" * 96 + "\nSIGN IN EVERYWHERE, THEN PRESS ENTER HERE\n"
            "  - Systems Edge window: " + " and ".join(names[p] for p in self.parts)
            + (" (keep exactly ONE System 1 tab, showing My Inbox)" if "part1" in self.parts else "") + "\n"
            "  - Copilot Edge window: signed in (already confirmed)\n"
            + ("  - NOTE: no guidance file for Sub Worktype(s) " + ", ".join(f"'{s}'" for s in missing)
               + " - those cases are held before anything is downloaded\n" if missing else "") + "=" * 96)
        while True:
            line = await stdin.line()
            if line is None:                       # no terminal: check by itself every 10 s
                await stop.sleep(10)
            stop.check()
            seq = await asyncio.to_thread(self.control.request_check)
            say("Checking " + " and ".join(names[p] for p in self.parts) + " ...")
            answers, t0 = {}, time.monotonic()
            while len(answers) < len(self.parts) and time.monotonic() - t0 < CHECK_SECONDS:
                for part in self.parts:
                    if part not in answers:
                        a = await asyncio.to_thread(self.control.check_answer, part, seq)
                        if a is None and await asyncio.to_thread(self.control.is_finished, part):
                            a = {"ok": False, "problem": f"Part {part[-1]} has stopped (see its log in the run folder)"}
                        if a:
                            answers[part] = a
                await stop.sleep(0.5)
            problems = [f"{names[p]}: " + (answers[p]["problem"] if p in answers else "no answer yet (still starting?)")
                        for p in self.parts if not answers.get(p, {}).get("ok")]
            if not problems:
                await asyncio.to_thread(self.control.go)
                log("pipeline", note="everything is signed in - documents, snapshots and sending start now")
                return
            say("Not ready yet:\n  - " + "\n  - ".join(problems) + "\nFix this in Edge, then press Enter again.")

    async def relay(self, log, stdin) -> None:
        """Part 1 / Part 2 / hand-over progress on this one console, a stop announced once, and a pause (e.g. System 2
        sign-in expired) answered by your Enter here.  Runs until cancelled."""
        asked, said_stop, prompt = 0, False, None
        phases = {"part1": "system1", "part2": "system2", "coordinator": "handover"}
        while True:
            for ev in await asyncio.to_thread(self.control.new_events):
                phase = phases.get(ev.get("part"), "pipeline") + ("-detail" if ev.get("level") == "detail" else "")
                log(phase, show_id=ev.get("iid", ""), note=ev.get("text", ""))
            pause = await asyncio.to_thread(self.control.paused)
            if pause and pause["seq"] > asked and (prompt is None or prompt.done()):
                asked = pause["seq"]
                log("WARNING", note=f"{pause['reason']} - sign in again in the systems Edge window, then press Enter here")
                prompt = asyncio.ensure_future(self._resume_on_enter(stdin, pause["seq"], log))
            stopped = await asyncio.to_thread(self.control.stopped)
            if stopped and not said_stop:
                said_stop = True
                log("WARNING", note=f"STOPPING: {stopped.get('reason', '')} - no new downloads or sends; "
                                    "answers already sent are still collected")
            await asyncio.sleep(0.5)

    async def _resume_on_enter(self, stdin, seq: int, log) -> None:
        if await stdin.line() is not None:
            await asyncio.to_thread(self.control.resume, seq)
            log("pipeline", note="continuing after your Enter")

    def write_results(self, results: dict, journal) -> None:
        """This run's outcome per instruction ID, for the coordinator's daily report."""
        by_key = {c.key: c for c in self.cases}
        out = {}
        for key, (state, reason) in results.items():
            case = by_key.get(key)
            if case:
                url = journal.cases.get(key, {}).get("conversation_url", "")
                out[case.id] = {"state": state, "reason": reason,
                                "left_out_files": journal.cases.get(key, {}).get("omitted", 0),
                                "chat": self.P.strip_query(url) if url.startswith("http") and
                                        url.split("?")[0].rstrip("/") != self.ctx.cfg.copilot_url.split("?")[0].rstrip("/") else ""}
        self.P.write_json(self.paths.sub("status") / "part3-results.json", out)


def scan_pipeline(ctx, journal, listed, feed):
    """Pipeline start: every folder is still discovered (an interrupted send or an uncollected answer of an earlier
    run is looked at as before), but the queue is only what has been handed over for THIS run's CSV."""
    cases, _other, _excluded = discover(ctx.cfg, ctx.policy, local_salt(ctx.rt), ctx.red)
    todo = [c for c in feed.poll() if c.id not in listed]
    ctx.log("queue", note=f"{len(todo)} case(s) complete and ready now; {feed.expected(listed) - len(todo)} more "
                          "on their way from System 1 / System 2")
    return cases, todo, [feed.daily] + ([feed.contract] if feed.contract else [])


# --------------------------------------------------------------------------------------------
# 10. COMMANDS
# --------------------------------------------------------------------------------------------

def prompt_version(cfg, message: str) -> str:
    stats = [os.stat(path) for path in (getattr(cfg, "daily_instructions_path", ""), cfg.instructions_path,
                                        cfg.result_contract_path) if path]
    parts = "|".join(f"{st.st_size}|{st.st_mtime_ns}" for st in stats)
    return hashlib.sha256(f"{parts}|{message}".encode()).hexdigest()[:12]


def general_guidance(cfg) -> str:
    """The one review guidance file of 'send-only' runs (the pipeline attaches a Sub Worktype file per case instead)."""
    if not cfg.instructions_path:
        raise SenderError("send-only needs a general review guidance file - run 'Run.cmd setup' and give its path")
    return cfg.instructions_path


def context(cfg, need_runtime: bool = True):
    """validate -> bootstrap storage (BEFORE Playwright) -> redactor/log.  Returns a namespace."""
    policy, problems = validate_config(cfg)
    red = Redactor()
    register_redactions(red, cfg, policy)
    if problems:
        raise SenderError("configuration problems:\n  - " + "\n  - ".join(red(p) for p in problems))
    rt = bootstrap_storage(cfg, policy)
    return types.SimpleNamespace(cfg=cfg, policy=policy, rt=rt, red=red,
                                 log=Log(rt, red, cfg.console_detail, cfg.console_show_ids))


def classify(cases, ctx, journal, listed):
    """Split the snapshot into (to_send, already_sent)."""
    todo, done = [], []
    for c in cases:
        (done if c.id in listed else todo).append(c)
    return todo, done


# Run with `node -e` by `check` only (no file to find): times a stat of every folder Node searches when a module is
# missing, then one whole missing-module lookup.  VDI 2026-10-30: the driver's optional add-on lookups cost ~80 s per
# start until switched off (WS_NO_*); this names the slow folder.  Prints REAL paths (the user sanitises before sharing).
LOOKUP_PROBE_JS = r"""
const Module = require('module'), fs = require('fs'), os = require('os'), lib = process.argv[1];
const now = () => Number(process.hrtime.bigint()) / 1e6, out = (s) => process.stderr.write('PROBE ' + s + '\n');
const env = (k) => process.env[k] === undefined ? 'unset' : process.env[k];
out(`node ${process.execPath} | cwd ${process.cwd()} | homedir ${os.homedir()}`);
for (const k of ['USERPROFILE', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'NODE_PATH', 'NODE_OPTIONS', 'APPDATA', 'LOCALAPPDATA'])
  out(`env ${k} = ${env(k)}`);
for (const dir of [...Module._nodeModulePaths(lib), ...Module.globalPaths]) {
  const s = now(); let r = 'exists';
  try { fs.statSync(dir); } catch (e) { r = e.code || e.name; }
  out(`${((now() - s) / 1000).toFixed(1)}s  ${r}  ${dir}`);
}
const s = now(); let r = 'found';
try { require.resolve('bufferutil', { paths: [lib] }); } catch (e) { r = e.code || e.name; }
out(`${((now() - s) / 1000).toFixed(1)}s  whole lookup of a missing module (bufferutil): ${r}`);
"""


def timed_run(args) -> tuple:
    """Run a short command; returns ('12.3s' or 'over 300s', its stderr text)."""
    t = time.monotonic()
    try:
        done = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
        return (f"{time.monotonic() - t:.1f}s" + ("" if done.returncode == 0 else f" (exit {done.returncode})"),
                done.stderr.decode("utf-8", "replace"))
    except subprocess.TimeoutExpired:
        return "over 300s", ""


def check_command(args) -> int:
    cfg = load_config()
    ok = True

    def line(name, good, note=""):
        nonlocal ok
        ok &= bool(good)
        print(f"  [{'ok' if good else 'FAIL'}] {name}{(' - ' + note) if note else ''}")

    policy, problems = validate_config(cfg)
    red = Redactor()
    register_redactions(red, cfg, policy)
    print("CHECK (nothing is sent)")
    line("configuration and paths", not problems, red("; ".join(problems)))
    if problems:
        return 2
    print(f"  storage mapping: {policy.mapping_source} (approved drive/share treated as one storage)")
    ctx_ = context(cfg)
    rt = ctx_.rt
    line("runtime write + replace + read-back", not probe_dir(rt.state))
    line("cases root listable", bool(os.listdir(cfg.cases_root) is not None))
    line("base_message non-empty UTF-8", bool(load_message(Path(cfg.base_message_path))))
    line("base_message has the four case-timing placeholders", not TM.missing_placeholders(load_message(Path(cfg.base_message_path))))
    line("daily review instructions readable", Path(cfg.daily_instructions_path).is_file())
    line("temp redirected", os.path.normcase(tempfile.gettempdir()) == os.path.normcase(str(rt.temp)))
    bits = 8 * ctypes.sizeof(ctypes.c_void_p)
    print(f"  python {sys.version.split()[0]} {bits}-bit")
    pth = list(Path(sys.executable).parent.glob("python*._pth"))
    if pth:
        txt = pth[0].read_text()
        site_on = bool(re.search(r"^\s*import\s+site", txt, re.M))
        line("embedded ._pth inspected (left unchanged)", True, "site imports ENABLED - user/site packages visible" if site_on else "site disabled")
    same = os.path.normcase(os.path.realpath(sys.executable)) == os.path.normcase(os.path.realpath(cfg.python_executable))
    line("running under the configured python", same)
    try:
        ensure_dependencies(cfg, rt, ctx_.log)
        line(f"playwright {playwright_version()}", True)
        import playwright
        node, cli, how = driver_command()          # the SAME function the run uses (one place decides the driver path)
        line("node for Playwright driver", Path(node).is_file(), "configured" if cfg.node_executable else "bundled")
        print(f"  driver path: {how}")
        for label, path in (("node.exe", node), ("driver package (cli.js)", cli), ("working folder", os.getcwd()),
                            ("playwright package", playwright.__file__)):
            line(f"{label} on a drive letter, not UNC", not str(path).startswith("\\\\"))
        if sys.executable.startswith("\\\\"):      # does not slow the driver (started through the drive letter anyway)
            print("  note: Python itself was started by UNC path - start Run.cmd from the drive letter (e.g. S:)")
        print(f"  local non-system disks: {', '.join(fast_drives()) or 'none'}; driver_cache_dir: "
              + (f"set ({drive_class(cfg.driver_cache_dir)} drive)" if cfg.driver_cache_dir else "not set (no fast copy)"))

        # Regression test for startup on the network drive (README "Startup on the network drive").  Healthy on the VDI
        # (2026-10-30): 1/5 ~1.5-2.5 s, 2/5 ~2-3 s, 3/5 every folder 0.0 s and 15 folders, 4/5 ~0.7-2 s, 5/5 ~2-4 s.
        # Step 3 found the cause: from a UNC start the walk reached \\server\node_modules (80.7 s, UNKNOWN, 17 folders).
        def slow(secs: float, limit: float) -> str:
            return f"  ! slower than healthy (investigate over {limit:.0f}s)" if secs > limit else ""

        def secs_of(took: str) -> float:
            try:
                return float(took.split("s")[0])
            except ValueError:
                return 999.0
        bundles = sorted(Path(cli).parent.glob("lib/*Bundle.js"))
        mb = sum(b.stat().st_size for b in bundles) / 2**20
        took = timed_run([node, "--version"])[0]
        print(f"  timing 1/5  node.exe alone: {took} ({drive_class(node)} drive){slow(secs_of(took), 5)}")
        took = timed_run([node, "-e", "const fs=require('fs');for(const f of process.argv.slice(1))fs.readFileSync(f)",
                          *map(str, bundles)])[0]
        print(f"  timing 2/5  node reads the {len(bundles)} driver bundles ({mb:.1f} MB): {took}{slow(secs_of(took), 6)}")
        took, err = timed_run([node, "-e", LOOKUP_PROBE_JS, str(Path(cli).parent / "lib")])
        print(f"  timing 3/5  folders Node searches for a missing module (real paths - sanitise before sharing): {took}")
        rows = [r[6:] for r in err.splitlines() if r.startswith("PROBE ")]
        for row in rows[:40] or err.strip().splitlines()[-15:]:
            print(f"      {row}")
        found = [re.match(r"(\d+\.\d)s  (\S+)  (.*)$", r) for r in rows]
        folders = [m for m in found if m and not m.group(2).startswith("whole")]
        bad = [m for m in found if m and (float(m.group(1)) > 0.5 or m.group(2) == "UNKNOWN" or m.group(3).startswith("\\\\"))]
        line(f"missing-module search: {len(folders)} folders (15 expected from the drive letter; 17 = UNC is back), "
             "none slow or UNC", bool(folders) and not bad, f"{len(bad)} bad" if bad else "")
        t = time.monotonic()
        api = load_playwright()[0]
        print(f"  timing 4/5  Python imports Playwright: {time.monotonic() - t:.1f}s{slow(time.monotonic() - t, 5)}")

        async def driver():
            pw, where, secs = await start_driver(api, ctx_.log, bool(cfg.node_executable), refresh=False)
            await pw.stop()
            return where, secs
        where, secs = asyncio.run(driver())
        line("Playwright driver starts", True, f"timing 5/5  {secs:.1f}s from {where}{slow(secs, 5)}")
    except Exception as exc:
        line("dependencies / driver", False, safe_exc(ctx_.red, exc))
    line("edge executable", Path(cfg.edge_executable).is_file())
    if args.browser:
        line("browser connect + renderer", asyncio.run(browser_probe(ctx_)))
    if getattr(cfg, "reviewer", "copilot") == "azure":
        line("Azure reviewer (settings + Azure reachable)", azure_check(), "see its lines above")
    print("\nAll checks passed." if ok else "\nSome checks failed.")
    return 0 if ok else 1


def azure_check(run=subprocess.run) -> bool:
    """reviewer = azure: the Azure reviewer's own `check` (its settings, Document Intelligence and each model deployment
    answer).  It prints its own plain-English lines (never a key or a whole endpoint); True when it exits 0."""
    script = azure_script()
    print("\n  AZURE REVIEWER CHECK")
    if not script.is_file():
        print("  the Azure reviewer (3_azure_reviewer\\azure_case_reviewer.py) is missing from this folder")
        return False
    try:
        done = run([sys.executable, "-B", "-E", "-s", str(script), "check"], stdin=subprocess.DEVNULL, timeout=300)
    except subprocess.TimeoutExpired:
        print("  the Azure reviewer check did not finish within 300 s")
        return False
    print()
    return done.returncode == 0


async def browser_probe(ctx) -> bool:
    stop = Stopper()
    browser = EdgeBrowser(ctx.cfg, ctx.rt, ctx.policy, ctx.log, stop)
    try:
        await browser.start(launch=True)
        tab = await browser.open_tab()
        await tab.snapshot()
        await tab.close()
        return True
    except Exception as exc:
        ctx.log("probe", note=safe_exc(ctx.red, exc))
        return False
    finally:
        await browser.close()


def plan_command(args) -> int:
    ctx = context(load_config())
    journal = Journal(ctx.rt, ctx.cfg.persist_retries)
    try:
        ledger = Ledger(ctx.rt.ledger, ctx.cfg.persist_retries)
        listed = sync_ledger(journal, ledger, ctx.log)
        cases, other, excluded = discover(ctx.cfg, ctx.policy, local_salt(ctx.rt), ctx.red)
        instr = [doc_of(ctx.policy.check(ctx.cfg.daily_instructions_path, "daily review instructions")),
                 doc_of(ctx.policy.check(general_guidance(ctx.cfg), "review guidance"))]
        if ctx.cfg.completion_mode == "json_result":
            instr.append(doc_of(ctx.policy.check(ctx.cfg.result_contract_path, "result contract")))
        print(f"{len(cases)} case folder(s), {excluded} excluded browser-profile folder(s), "
              f"{len(other)} unrecognised folder(s): {', '.join(other) or '-'}")
        for c in cases:
            status = "already sent" if c.id in listed else "to send"
            note = c.blocked
            if not c.blocked and c.id not in listed:
                inventory(c, ctx.cfg, ctx.policy)
                note = "; ".join(c.problems)
                if not note:
                    try:
                        plan, left = build_plan(c, instr, ctx.cfg, ctx.policy)
                        note = f"{len(plan)} attachments" + (f"  WARNING: {len(left)} file(s) left out (over limit)" if left else "")
                    except Blocked as exc:
                        note = str(exc)
            print(f"  {c.alias}  {status:<13} {ctx.red(note)}")
    finally:
        journal.close()
    return 0


async def reconcile_open_intents(runner: Runner, journal: Journal, cases_by_key: dict, log) -> None:
    """Resume rule: a previous run died between send_intent and a recorded outcome.  Look at the SAME
    tab (exact target id).  Never resend.  Unprovable = submission_uncertain."""
    for key, rec in list(journal.cases.items()):
        if rec.get("state") == "send_intent":
            case = cases_by_key.get(key) or Case(rec.get("alias", key), Path("."), "", "")
            case.key, case.alias, case.id = key, rec.get("alias", ""), rec.get("instruction_id", "")
            tab = None
            if runner.browser.context is not None and rec.get("target_id"):
                tab = await runner.browser.find_tab(rec["target_id"])
            if tab is None:
                runner.finish_uncertain(case, "original tab not found after an interrupted send")
                continue
            ev = await runner.reconcile(case, tab, runner.cfg.reconcile_seconds)
            if isinstance(ev, str):
                runner.finish_uncertain(case, ev)
            else:
                runner.rec(case, "submitted", evidence={"user_message": True, "recovered": True})
                runner.mark_sent(case, "submitted")
                log("recovered", case.alias, note="earlier send confirmed on reconcile")
        elif rec.get("state") in ("preparing", "uploading", "upload_ready"):
            journal.record(key, "retry_pending", alias=rec.get("alias", ""), note="run ended before any send")


class StdinLines:
    """One background reader for the terminal, shared by every prompt (and usable as the 'press Enter' fallback)."""

    def __init__(self):
        self.loop, self.q, self.eof = asyncio.get_running_loop(), asyncio.Queue(), False
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        try:
            for line in sys.stdin:
                self.loop.call_soon_threadsafe(self.q.put_nowait, line.rstrip("\r\n"))
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self._end)

    def _end(self):
        self.eof = True
        self.q.put_nowait(None)

    def drain(self):
        while not self.q.empty() and not self.eof:
            self.q.get_nowait()

    async def line(self):
        """Next typed line; None when there is no terminal input (redirected/closed)."""
        if self.eof and self.q.empty():
            return None
        return await self.q.get()


async def wait_for_login(browser, stdin, log):
    """Poll (fast, no overall limit) until a Copilot tab shows the composer + model button = signed in.
    The moment that happens the run moves on by itself; pressing Enter is only a manual fallback."""
    enter, announced, t0 = asyncio.ensure_future(stdin.line()), False, time.monotonic()
    try:
        while True:
            browser.stop.check()
            tab = await browser.find_ready_tab()
            if tab:
                await tab.adopt()
                stdin.drain()       # an early Enter must not answer the model question
                return tab
            if enter.done() and enter.result() is not None:
                log("login", note="continuing on your confirmation")
                tab = await browser.open_tab()   # waits for the composer like any new tab
                stdin.drain()
                return tab
            if enter.done():
                enter = asyncio.ensure_future(asyncio.sleep(3600))   # no terminal input available: auto-detect only
            if not announced and time.monotonic() - t0 > 1.0:
                say("Waiting for Copilot sign-in: sign in in the Edge window - I continue by myself as soon as the chat "
                      "appears (or press Enter here to continue manually).")
                announced = True
            await asyncio.sleep(0.25)
    finally:
        enter.cancel()


def pick_default(entries):
    """Default model: the LAST one listed under GPT (models change fast, so no version-number parsing)."""
    usable = [e for e in entries if not e.get("disabled")]          # a greyed-out model cannot be selected
    gpt = [e for e in usable if re.search(r"gpt|openai", e["group"], re.I)]
    pool = gpt or [e for e in usable if e["group"] != "Modes"] or usable
    return pool[-1] if pool else None


def model_menu(entries, default) -> str:
    lines, group = [], None
    for i, e in enumerate(entries, 1):
        if e["group"] != group:
            group = e["group"]
            lines.append(f"  {group}")
        lines.append(f"   {'*' if e is default else ' '} {i:>2}. {e['label']}{'  (unavailable now)' if e.get('disabled') else ''}")
    return "\n".join(lines)


async def choose_model(entries, default, cfg, stdin, log):
    """Ask which model to use (Enter = default).  `requested_model` in the settings skips the question."""
    if not entries:      # never reached from prepare_session (it retries until a list is read); no silent fallback
        raise RecoveryRequired("the model list could not be read - run again so you can choose a model")
    if cfg.requested_model:
        want = cfg.requested_model.casefold()
        for e in entries:
            if want in (e["label"].casefold(), e["text"].casefold()):
                if e.get("disabled"):
                    raise Blocked("requested_model is currently unavailable in Copilot")
                return e
        raise Blocked("requested_model is not offered by this Copilot experience")
    print("\nAvailable models (* = default, the last available GPT entry):\n" + model_menu(entries, default), flush=True)
    while True:
        print(f"Model number for this run (Enter = {default['label']}): ", end="", flush=True)
        try:
            line = await asyncio.wait_for(stdin.line(), cfg.model_prompt_seconds or None)
        except asyncio.TimeoutError:
            line = None
        if line is None or not line.strip():
            print(flush=True)
            return default
        if line.strip().isdigit() and 1 <= int(line) <= len(entries):
            if entries[int(line) - 1].get("disabled"):
                print("  That model is greyed out in Copilot right now - pick another one.", flush=True)
                continue
            return entries[int(line) - 1]
        print("  Please type a number from the list, or press Enter for the default.", flush=True)


# --------------------------------------------------------------------------------------------
# 11. RUN REPORT (a redacted, self-explaining account of the whole run, written for another LLM to read)
# --------------------------------------------------------------------------------------------

REPORT_GUIDE = """\
This file describes ONE run of copilot_case_sender.py on the work VDI. It was written for a reviewing LLM that cannot see the VDI:
read it, work out what happened and why, and answer with (1) a diagnosis per problem, (2) concrete changes to the code or settings
that would fix it, (3) anything this report did not capture that you would need next time.

How the tool works, in short: for every case folder (an "instruction ID") it opens ONE fresh Microsoft 365 Copilot chat in a
dedicated Edge window driven by Playwright over CDP, attaches the case documents plus the shared review guidance and result
contract (max 20 attachments), types the base message, sends it exactly once, then reads Copilot's answer back as strict JSON.
Case states: queued -> preparing -> uploading -> upload_ready -> send_intent -> submitted -> (fixup_sent) -> result_correct /
result_incorrect / result_inconclusive / result_invalid / response_timeout; failures: retry_pending, failed_exhausted,
preflight_blocked, submission_uncertain (never resent), cancelled, recovery_required.
Invariants: at-most-once sending; one tab per case; tabs are brought to the front before work; files attach through the
"+ -> Upload images and files" menu with the file chooser intercepted; a failed unsent attempt resets the SAME tab to a new chat.

Privacy: this report keeps the real paths, instruction IDs, file names and full error texts (it stays on the VDI and is handed
over by the user), but only the machine facts needed for debugging: no environment-variable list, no user / computer / domain
names, and every web address is cut before its '?' (parameter names kept, values replaced by …), because sign-in codes live
there. No cookie / token / .env content is ever read. Copilot's full replies, the buttons around them and the '...' menu are in
the copilot-responses-*.md file written beside this report. The console and events-*.txt logs remain redacted
(case aliases such as case-1a2b3c); the table in section 5 maps every alias to its real instruction ID and folder. Timestamps are UTC (events) or local
(console). "elapsed"/"seconds" fields are wall-clock seconds. Evidence level of everything here: observed on the VDI in this run.
"""


def redacted_json(obj, fn, indent=1) -> str:
    """JSON text with every string VALUE passed through `fn` first (redacting the dumped text would mangle escaped backslashes)."""
    def walk(o):
        if isinstance(o, str):
            return fn(o)
        if isinstance(o, dict):
            return {fn(str(k)): walk(v) for k, v in o.items()}
        if isinstance(o, (list, tuple, set)):
            return [walk(v) for v in o]
        return o if isinstance(o, (int, float, bool, type(None))) else fn(str(o))
    return json.dumps(walk(obj), indent=indent, ensure_ascii=False)


def _shape(name: str) -> dict:
    """What a file/chip name LOOKS like without revealing it: length, extension, hash-likeness."""
    stem, ext = os.path.splitext(str(name))
    return {"len": len(str(name)), "ext": ext.lower(), "hash_like": bool(re.fullmatch(r"[0-9a-f\-_]{16,}", stem, re.I)),
            "has_space": " " in str(name), "non_ascii": any(ord(c) > 127 for c in str(name))}


def strip_query(url) -> str:
    """A web address for the reports: cut before '?' / '#' (sign-in codes live there); parameter names kept."""
    from shared import pipeline as P
    return P.strip_query(url)


def reviewer_note() -> str:
    """The line that opens every report: use everything, repeat no company details (shared/pipeline.py)."""
    from shared import pipeline as P
    return "> " + P.REVIEWER_NOTE


def _url_shape(url: str, red) -> str:
    return strip_query(url)


def edge_log_size(rt) -> int:
    try:
        return (rt.logs / "edge-stderr.log").stat().st_size
    except OSError:
        return 0


def edge_lines_since(rt, offset: int, limit: int = 300) -> list:
    """The Copilot Edge's own messages written during THIS run (the file is shared by every run), addresses cut."""
    from shared import pipeline as P
    try:
        with open(rt.logs / "edge-stderr.log", "rb") as fh:
            fh.seek(offset)
            data = fh.read(4_000_000)
    except OSError:
        return []
    lines = [P.strip_queries(x) for x in data.decode("utf-8", "replace").splitlines() if x.strip()]
    return lines if len(lines) <= limit else lines[:limit // 3] + [f"... {len(lines) - limit} line(s) omitted ..."] + lines[-(limit - limit // 3):]


class _Raw:
    """Stand-in for the redactor in the run report, which keeps every real value."""
    def __call__(self, text):
        return str(text)
    literal = __call__


def system_facts(cfg, rt, policy) -> dict:
    """Machine / interpreter / storage facts.  Nothing here is a secret; paths are left for the redactor."""
    import locale
    import platform
    facts = {"os": platform.platform(), "os_version": platform.version(), "machine": platform.machine(),
             "processor": platform.processor(), "cpu_count": os.cpu_count(), "python": sys.version.replace("\n", " "),
             "python_flags": f"isolated={sys.flags.isolated} no_user_site={sys.flags.no_user_site} ignore_environment={sys.flags.ignore_environment} "
                             f"dont_write_bytecode={sys.flags.dont_write_bytecode}",
             "python_executable": sys.executable, "sys_path": list(sys.path), "argv": list(sys.argv),
             "playwright": playwright_version(), "pid": os.getpid(),
             "timezone": f"{time.tzname} utc_offset_seconds={-time.timezone}", "locale": str(locale.getlocale()),
             "stdout_encoding": getattr(sys.stdout, "encoding", None), "filesystem_encoding": sys.getfilesystemencoding(),
             "stdin_is_terminal": bool(getattr(sys.stdin, "isatty", lambda: False)()), "cwd": os.getcwd(), "script": os.path.abspath(__file__),
             "is_remote_session": os.environ.get("SESSIONNAME", "").upper().startswith("RDP")}
    try:
        class MEM(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                        ("totpage", ctypes.c_ulonglong), ("availpage", ctypes.c_ulonglong), ("totvirt", ctypes.c_ulonglong),
                        ("availvirt", ctypes.c_ulonglong), ("ext", ctypes.c_ulonglong)]
        m = MEM()
        m.length = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        facts["memory_mb"] = {"total": m.total >> 20, "available": m.avail >> 20, "load_percent": m.load}
        facts["screen"] = f"{ctypes.windll.user32.GetSystemMetrics(0)}x{ctypes.windll.user32.GetSystemMetrics(1)}"
    except Exception as exc:
        facts["memory_mb"] = f"unavailable ({type(exc).__name__})"
    for label, folder in (("runtime_root", cfg.runtime_root), ("cases_root", cfg.cases_root)):
        try:
            u = shutil.disk_usage(folder)
            facts[f"disk_{label}_gb"] = {"total": u.total >> 30, "free": u.free >> 30}
        except Exception as exc:
            facts[f"disk_{label}_gb"] = f"unavailable ({type(exc).__name__})"
    facts["storage"] = {"approved_root": str(getattr(policy, "approved_root", "") or cfg.approved_root or "(derived from runtime_root)"),
                        "unc_root_known": bool(getattr(policy, "unc_root", "")),
                        "runtime_root_is_unc": str(cfg.runtime_root).startswith("\\\\"), "cases_root_is_unc": str(cfg.cases_root).startswith("\\\\"),
                        "edge_launch_spelling_memo": (rt.state / "edge-variant.txt").read_text().strip() if (rt.state / "edge-variant.txt").exists() else None}
    try:
        facts["runtime_files"] = {d: sorted(f"{p.name}:{p.stat().st_size}" for p in (rt.root / d).iterdir() if p.is_file())[-40:]
                                  for d in ("state", "logs", "results")}
    except Exception:
        pass
    return facts


async def browser_facts(browser, runner) -> dict:
    """Edge / tab facts, gathered BEFORE the browser connection is closed.  Every probe is best effort."""
    out = {"launched_by_this_run": browser.launched, "joined_existing_edge": browser.reused, "port": browser.cfg.cdp_port,
           "connection_generation": browser.generation, "connected": browser.context is not None}
    try:
        payload = await cdp_version(browser.cfg.cdp_port)
        out["edge"] = {k: (payload or {}).get(k) for k in ("Browser", "Protocol-Version", "User-Agent", "V8-Version", "WebKit-Version")}
    except Exception as exc:
        out["edge"] = f"unavailable ({type(exc).__name__})"
    pages = []
    try:
        for page in list(browser.context.pages):
            tab = CopilotTab(page, browser.cfg, browser.stop)
            try:
                ready = await tab.is_ready()
                vis = await asyncio.wait_for(page.evaluate("document.visibilityState"), 2)
            except Exception:
                ready, vis = None, None
            pages.append({"url": page.url, "ready": ready, "visibility": vis, "closed": page.is_closed()})
    except Exception as exc:
        out["pages_error"] = type(exc).__name__
    out["pages"] = pages
    if runner:
        out.update(pool_tabs=len(runner.pool), retry_tabs=len(runner.retry_tab), done_tabs=len(runner.done_tabs),
                   model=(runner.model or {}).get("label") if runner.model else None, model_group=(runner.model or {}).get("group") if runner.model else None)
    return out


def _case_section(c, rec, journal_events, results, runner, red) -> list:
    """Everything known about one case, from the journal events of this run."""
    lines = [f"### {c.alias}  (instruction ID: {c.id or '?'} | folder: {c.name} | path: {c.path})",
             f"- final state: {results.get(c.key, (rec.get('state', 'queued'), rec.get('reason', c.blocked)))[0]}"
             f" | reason: {red(results.get(c.key, (None, rec.get('reason', c.blocked)))[1] or '-')}"
             f" | attempts used: {runner.attempts.get(c.key, 0) if runner else 0}"]
    plan = next((e["plan"] for e in reversed(journal_events) if e.get("plan")), None)
    if plan:
        exts = collections.Counter(os.path.splitext(i["name"])[1].lower() or "(none)" for i in plan)
        lines.append(f"- documents planned: {len(plan)} ({dict(exts)}), total {sum(i.get('size', 0) for i in plan)} bytes, "
                     f"largest {max(i.get('size', 0) for i in plan)} bytes, aliased(renamed) {sum(1 for i in plan if i.get('aliased'))}, "
                     f"left out over the limit: {next((e.get('omitted') for e in reversed(journal_events) if 'omitted' in e), 0)}")
        lines.append("- files (position: uploaded name | source path | size | shape):")
        lines += [f"    doc#{n}: {i['name']} | {i['src']} | {i.get('size', 0)}B | {json.dumps(_shape(i['name']))}" for n, i in enumerate(plan, 1)]
        left = next((e.get("left_out") for e in reversed(journal_events) if e.get("left_out")), None)
        if left:
            lines.append(f"- left out (over the attachment limit): {json.dumps(left, default=str)[:1500]}")
    prev = None
    for e in journal_events:
        t = datetime.datetime.fromisoformat(e["ts"]) if e.get("ts") else None
        gap = f" (+{(t - prev).total_seconds():.0f}s)" if t and prev else ""
        prev = t or prev
        extra = {k: v for k, v in e.items() if k not in ("seq", "ts", "case", "state", "alias", "instruction_id", "plan", "left_out", "src")}
        lines.append(f"  - {e.get('ts', '')[11:19]}{gap} {e['state']} " + (redacted_json(extra, red, indent=None)[:400] if extra else ""))
    return lines


def write_run_report(ctx, journal, cases, runner, bfacts, started, start_seq, code, crash, argv, path=None) -> Path | None:
    """Write RUNTIME_ROOT\\logs\\run-report-<time>.md and return its path.  Never raises: a report must not change a run."""
    cfg, red, rt = ctx.cfg, _Raw(), ctx.rt
    try:
        results = runner.results if runner else {}
        try:
            events = [json.loads(r) for r in journal.path.read_bytes().splitlines() if r.strip()]
        except (OSError, ValueError):
            events = []
        events = [e for e in events if e.get("seq", 0) > start_seq]
        by_case = collections.defaultdict(list)
        for e in events:
            by_case[e["case"]].append(e)
        counts = collections.Counter((results.get(c.key) or (journal.cases.get(c.key, {}).get("state", "queued"),))[0] for c in cases)
        script = Path(__file__)
        try:
            digest, size = hashlib.sha256(script.read_bytes()).hexdigest()[:16], script.stat().st_size
        except OSError:
            digest, size = "?", 0
        out = [f"# Run report - {datetime.datetime.now():%Y-%m-%d %H:%M:%S} (local) - exit code {code}", "", reviewer_note(), "",
               "## 0. How to read this report", REPORT_GUIDE,
               "## 1. Outcome", f"- command line: {red(' '.join(argv))}",
               f"- duration: {time.monotonic() - started:.1f}s | exit code: {code} ({'ok' if code == 0 else 'see errors'}) | cases handed to the sender: {len(cases)} | sent to Copilot: "
               f"{sum(1 for c in cases if journal.cases.get(c.key, {}).get('state') in TERMINAL_SENT)}",
               f"- results by state: {dict(counts)}",
               f"- stopped by user: {runner.stop.is_set if runner else 'n/a'} | browser reconnects: {max(0, (bfacts or {}).get('connection_generation', 1) - 1)}",
               f"- uncaught error: {'none' if crash is None else type(crash).__name__ + ': ' + red(str(crash)[:500])}",
               f"- Copilot's full replies, buttons and '...' menus: {getattr(ctx, 'responses_name', '') or '(none this run)'}"]
        feed = getattr(runner, "feed", None) if runner else None
        workload = []
        if feed is not None:
            try:
                workload = feed.P.daily_report(feed.paths, feed.plan, feed.control)
                out += [f"- WHOLE WORKLOAD: {feed.P.workload_line(workload)} (every CSV row in section 11; the coordinator's "
                        f"pipeline-report-{feed.paths.run.name}.md has what System 1 / System 2 saw)"]
            except Exception as exc:                  # noqa: BLE001 - diagnostics only
                out += [f"- whole workload: unavailable ({type(exc).__name__})"]
        out += ["",
               "## 2. System and environment", "```json", redacted_json(system_facts(cfg, rt, ctx.policy), red), "```", "",
               "## 3. The tool and its settings", f"- script: {script.name} sha256[:16]={digest} size={size} bytes (compare with the repository to know which code ran)",
               f"- prompt version: {getattr(runner, 'prompt_version', None)}", "```json",
               redacted_json(public_settings(cfg), red.literal), "```", "",
               "## 4. Browser and session", "```json", redacted_json(
                   {**(bfacts or {}), "pages": [{**p, "url": _url_shape(p["url"], red)} for p in (bfacts or {}).get("pages", [])]}, red.literal), "```", ""]
        if runner:
            out += [f"- attachments in the review guidance + contract (fixed files): {len(runner.instr)}", f"- sent-ledger entries before the run: {len(runner.sent_ids)}", ""]
        out += ["## 5. Cases (one block per case; timings are gaps between journal events)",
                "alias -> instruction ID -> folder: " + "; ".join(f"{c.alias} -> {c.id} -> {c.path}" for c in cases), ""]
        for c in cases:
            out += _case_section(c, journal.cases.get(c.key, {}), by_case.get(c.key, []), results, runner, red) + [""]
        shapes = getattr(runner, "chip_shapes", []) if runner else []
        out += ["## 6. Attachment chips as the Copilot page showed them",
                "Each entry: how many chips vs files, and for every chip its real label/text/title, whether it matched an expected file (doc#N) "
                "or not, and its name shape (hash_like=true means a temporary hash-style name while loading).", "```json", redacted_json([{k: v for k, v in x.items() if k != "_key"} for x in shapes[-60:]], red.literal), "```", ""]
        errors = ctx.log.errors
        abnormal = [e for e in ctx.log.events if e.get("phase") in ABNORMAL_PHASES]
        out += ["## 7. Errors, holds and abnormal states",
                "Every case that did not end with a clean verdict, every CSV row that needs you, then every warning / retry / "
                "fix-up / block of the run, then the tracebacks of caught or uncaught errors (frames: file:line function).", ""]
        out += [f"- {c.alias} ({c.id}): {results[c.key][0]} - {red(results[c.key][1] or '-')}"
                for c in cases if c.key in results and results[c.key][0] not in DONE_STATES] or [
                    "- every case that reached Copilot ended cleanly" if cases else "- no case reached Copilot in this run"]
        out += [f"- CSV row {r['row']} {r['instruction_id']}: {r['outcome']} - {r['detail']}" for r in workload if feed.P.needs_you(r)]
        out += ["", "```"] + [json.dumps(e, default=str) for e in abnormal[-400:]] + ["```", "", "```",
                red("\n\n".join(errors) if errors else "no traceback recorded"), "```", ""]
        evs = ctx.log.events
        shown = evs if len(evs) <= 3000 else evs[:600] + [{"note": f"... {len(evs) - 2400} events omitted ..."}] + evs[-1800:]
        out += ["## 8. Full event timeline (the redacted structured log of this run, one JSON object per line)", "```json"]
        out += [json.dumps(e, default=str) for e in shown] + ["```", ""]
        out += ["## 9. Last console lines", "```", red("\n".join(ctx.log.console[-120:])), "```", ""]
        edge = edge_lines_since(rt, ctx.edge_offset) if getattr(ctx, "edge_offset", None) is not None else []
        out += ["## 10. Copilot Edge messages during this run (its stderr log from this run's start; addresses cut before '?')",
                "Chromium writes many harmless lines here (e.g. disk-cache or GPU notices); compare their times with the event timeline.",
                "```", "\n".join(edge) or "(nothing written during this run)", "```", ""]
        if feed is not None:
            out += ["## 11. Whole workload - every CSV row (the same rows as the daily report CSV)", "",
                    "| row | instruction ID | account | Sub Worktype | outcome | detail | Copilot chat |", "|---|---|---|---|---|---|---|"]
            out += [f"| {r['row']} | {r['instruction_id']} | {r['client_account_number']} | {r['sub_worktype']} | {r['outcome']} | "
                    f"{str(r['detail']).replace('|', '/')} | {r.get('copilot_chat', '')} |" for r in workload]
        text = red.literal("\n".join(out))          # final blanket pass: any registered path/ID/URL that slipped through
        path = path or rt.logs / f"run-report-{datetime.datetime.now():%Y%m%d-%H%M%S}.md"
        write_atomic(path, text)
        return path
    except Exception as exc:                  # noqa: BLE001 - the report is diagnostics only
        print(f"(run report could not be written: {type(exc).__name__})", flush=True)
        return None


RESPONSES_GUIDE = """\
Every Copilot chat of ONE run, case by case, in time order - written for a reviewing LLM that cannot see the VDI.
For each case: what was sent (the files, in order, and how Copilot showed them), then every reply in full, whether it followed
the result contract (and which keys it used instead), whether it reads like a refusal, the buttons Copilot showed around it
(the reply's own buttons, notable ones anywhere such as New chat / Try again, and the items of its '...' menu - opened only to
read them and closed with Escape; no button is ever clicked), whether the message box was still there, and every fix-up request
with whether it really arrived. A refusal can show its buttons without a normal reply and without changing the tab title:
look for 'page' entries. Web addresses are cut before '?'. The run report beside this file has timings and settings."""


def _fence(text) -> list:
    """A reply as a block that its own backticks cannot break."""
    return ["~~~~text", str(text or "").replace("~~~~", "~ ~ ~ ~"), "~~~~"]


def _buttons(state: dict) -> list:
    if not state:
        return []
    if state.get("error"):
        return [f"  - the page could not be read: {state['error']}"]
    out = [f"  - message box present: {'yes' if state.get('composer') else 'NO'} | tab title: {state.get('title', '')!r} | "
           f"address: {strip_query(state.get('url', ''))}"]
    btn = lambda b: b["name"] + (" (disabled)" if b.get("disabled") else "") + (" [opens a menu]" if b.get("menu") else "")
    out.append("  - reply's own buttons: " + (", ".join(btn(b) for b in state.get("reply_buttons") or []) or "(none found)"))
    notable = [b for b in state.get("notable_buttons") or [] if not b.get("in_sidebar")]
    if notable:
        out.append("  - notable buttons on the page: " + ", ".join(btn(b) + (" (in the reply)" if b.get("in_reply") else "") for b in notable))
    menu = state.get("more_menu")
    out.append("  - '...' menu: " + ("(no '...' button on this reply)" if menu is None else
                                     ", ".join(m["name"] + (" (disabled)" if m.get("disabled") else "") for m in menu) or "(opened, no items read)"))
    if state.get("alerts"):
        out.append("  - alerts: " + " | ".join(state["alerts"]))
    return out


def write_responses(ctx, runner, cases, path) -> str:
    """copilot-responses-<time>.md beside the run report: every chat of the run, in full.  Never raises."""
    try:
        by_key = {c.key: c for c in cases}
        keys = [k for k in by_key if runner.transcripts.get(k)] + [k for k in runner.transcripts if k not in by_key]
        out = [f"# Copilot responses - {datetime.datetime.now():%Y-%m-%d %H:%M} - {len(keys)} chat(s)", "", reviewer_note(), "",
               RESPONSES_GUIDE, ""]
        for key in keys:
            c = by_key.get(key)
            state, reason = runner.results.get(key, ("?", ""))
            sub = ""
            if c is not None and runner.feed is not None:
                sub = (runner.feed.P.read_json(runner.feed.paths.cases / f"{c.id}.json") or {}).get("sub_worktype", "")
            out += [f"## {c.alias if c else key} - instruction ID {c.id if c else '?'}" + (f" - Sub Worktype: {sub}" if sub else ""),
                    f"- final: **{state}** - {reason or '-'}", f"- chat address: {strip_query(runner.chat.get(key, '')) or '(not known)'}", ""]
            for n, t in enumerate(runner.transcripts[key], 1):
                at = t["at"][11:19]
                if t["kind"] == "sent":
                    out += [f"### {n}. {at} case sent ({len(t['attachments'])} attachment(s), the base message + format reminder - see the run report)"]
                    out += [f"  {i}. {name}" for i, name in enumerate(t["attachments"], 1)]
                    if t.get("shown_at_send"):
                        out.append("  - as Copilot showed them just before Send: " + "; ".join(
                            f"{x['shown_as'] or '?'} -> {x['file']}" for x in t["shown_at_send"]))
                    if t.get("in_sent_message"):
                        out.append("  - names in the sent message: " + ", ".join(t["in_sent_message"]))
                elif t["kind"] == "reply":
                    verdict = ("valid (follows the result contract)" if t["valid"] else
                               "NOT valid: " + "; ".join(t["problems"][:4]))
                    out += [f"### {n}. {at} Copilot replied - {verdict}"
                            + (" - LOOKS LIKE A REFUSAL" if t.get("looks_like_refusal") else "")]
                    if t.get("keys") and not t["valid"]:
                        out.append("  - JSON keys it used: " + ", ".join(t["keys"]))
                    out += _buttons(t.get("page")) + [""] + _fence(t.get("text"))
                elif t["kind"] == "fixup":
                    out += [f"### {n}. {at} fix-up request sent - arrived in the chat: {'yes' if t.get('confirmed') else 'NO'}"]
                    if t.get("problem"):
                        out.append(f"  - could not be sent: {t['problem']}")
                    out += _buttons(t.get("page")) + [""] + _fence(t.get("text"))
                else:                                   # page / blocked
                    out += [f"### {n}. {at} {t['kind']}: {t.get('reason', '')}"] + _buttons(t.get("page"))
                    if (t.get("page") or {}).get("page_text_end"):
                        out += ["  - end of the page text:"] + _fence(t["page"]["page_text_end"])
                out.append("")
        write_atomic(path, "\n".join(out))
        return path.name
    except Exception as exc:                  # noqa: BLE001 - diagnostics only
        print(f"(Copilot responses file could not be written: {type(exc).__name__})", flush=True)
        return ""


def scan_queue(ctx, journal, listed):
    """Case discovery -> (cases, todo, instr).  Runs in a thread while Edge starts and the cursor question is open."""
    cfg = ctx.cfg
    cases, other, excluded = discover(cfg, ctx.policy, local_salt(ctx.rt), ctx.red)
    instr = [doc_of(ctx.policy.check(cfg.daily_instructions_path, "daily review instructions")),
             doc_of(ctx.policy.check(general_guidance(cfg), "review guidance"))]
    if cfg.completion_mode == "json_result":
        instr.append(doc_of(ctx.policy.check(cfg.result_contract_path, "result contract")))
    todo, done = classify([c for c in cases if not c.blocked], ctx, journal, listed)
    for c in cases:
        if c.blocked:
            journal.record(c.key, "preflight_blocked", alias=c.alias, instruction_id=c.id, reason=c.blocked)
    ctx.log("queue", note=f"{len(todo)} instruction(s) queued; {len(done)} already sent, {excluded} excluded, "
                          f"{len(other)} unrecognised, {sum(1 for c in cases if c.blocked)} blocked")
    return cases, todo, instr


async def run_async(ctx, journal, ledger, listed, message, pipeline_dir=None) -> int:
    cfg, log = ctx.cfg, ctx.log
    stop = Stopper()
    browser = EdgeBrowser(cfg, ctx.rt, ctx.policy, log, stop)
    runner = Runner(cfg, ctx.rt, ctx.policy, journal, ledger, log, stop, browser, ctx.red, message, [])
    runner.prompt_version = prompt_version(cfg, message)
    feed = runner.feed = PipelineFeed(pipeline_dir, ctx, local_salt(ctx.rt)) if pipeline_dir else None
    if cfg.completion_mode == "json_result":        # the older workbook was set aside before the run (make_room)
        runner.workbook = WB.ReviewWorkbook(Path(cfg.cases_root))   # beside the case folders, not in RUNTIME_ROOT
    cases = []
    code, results, crash, started, start_seq, bfacts = 0, {}, None, time.monotonic(), journal.seq, None
    ctx.edge_offset = edge_log_size(ctx.rt)        # the run report shows only the Edge messages written from here on
    stamp = f"{datetime.datetime.now():%Y%m%d-%H%M%S}"
    responses = ctx.rt.logs / f"copilot-responses-{stamp}.md"
    intents = any(r.get("state") == "send_intent" for r in journal.cases.values())
    # Everything that does not depend on the queue starts at once: the cursor question, Edge (launch or join) + connection.
    CONSOLE["log"] = log
    FOCUS.start()                                   # from now on Edge never keeps the keyboard from your app
    asking = ask_cursor(cfg, log)
    early = None if intents else asyncio.ensure_future(browser.start(launch=True))   # reconcile must look before any launch
    topup = pretour = relay = None
    try:
        if feed:
            cases, todo, runner.instr = await asyncio.to_thread(scan_pipeline, ctx, journal, listed, feed)
        else:
            cases, todo, runner.instr = await asyncio.to_thread(scan_queue, ctx, journal, listed)
        by_key = {c.key: c for c in cases}
        coming = feed.expected(runner.sent_ids) if feed else len([c for c in todo if runner.sent_ids.get(c.id) is None])
        wanted = max(1, min(int(cfg.warm_tabs), coming or 1))
        browser.want_tabs = wanted
        browser.want.set()
        if early and (todo or coming):   # missing Copilot tabs start loading over the plain HTTP endpoint, before Playwright is connected
            topup = asyncio.ensure_future(browser.http_topup(wanted, early))
            pretour = asyncio.ensure_future(browser.http_tour(wanted, early))   # ... and are visited from that moment on
        if intents:
            try:  # look at the existing browser only; never start a new one just to reconcile
                await browser.start(launch=False)
            except ConnectionLost:
                browser.context = None
            await reconcile_open_intents(runner, journal, by_key, log)
        resumable = cfg.completion_mode == "json_result" and any(
            r.get("contract") and r.get("state") in ("submitted", "fixup_sent") and k in by_key for k, r in journal.cases.items())
        if early:
            async with progress(lambda: f"connecting to Edge: {browser.phase}"):
                await early
        elif (todo or resumable or coming) and browser.context is None:
            await browser.start(launch=True)
        if topup:
            await asyncio.gather(topup, return_exceptions=True)   # an optimisation only: prepare_tabs opens whatever is still missing
        todo = [c for c in todo if runner.sent_ids.get(c.id) is None]
        if todo or (feed and coming):
            await prepare_session(runner, browser, cfg, log, todo, asking, count=wanted if feed else None)
        if feed:
            terminal = runner.stdin = runner.stdin or DeferredStdin(asking)   # ONE reader of the keyboard for the run
            relay = asyncio.ensure_future(feed.relay(log, terminal))
            await feed.confirm_ready(terminal, log, stop)
        if resumable:
            await runner.resume(by_key)
        if todo or runner.pending or (feed and coming):
            await runner.run(collections.deque(todo))
        results = runner.results
    except Stopped:
        journal.record("_run", "cancelled", note="stopped by user")
        log("stopped", note="state preserved; Edge left open")
        code = 130
    except RecoveryRequired as exc:
        journal.record("_run", "recovery_required", note=ctx.red(str(exc)))
        log("paused", note=str(exc))
        code = 4
    except BaseException as exc:
        crash = exc
        ctx.log.trace(exc, "run")
        code = code or 1
        raise
    finally:
        for task in (early, topup, pretour, relay):     # failed before the connection finished: never leave it running
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        try:
            ctx.workbook = runner.workbook.close() if runner.workbook else None
        except Exception as exc:                        # never hides the run's own outcome
            ctx.workbook = None
            log("WARNING", note=f"the results workbook could not be written: {safe_exc(ctx.red, exc)}")
        if feed:
            cases = feed.cases                          # this run's cases (the daily report covers every CSV row)
            try:
                feed.write_results(runner.results, journal)
                if ctx.workbook:                        # the coordinator names it under the daily report
                    feed.P.write_json(feed.paths.sub("status") / "workbook.json", {"path": str(ctx.workbook)})
            except OSError:
                pass
        log.release()
        await CopilotTab.cursor.teardown()              # drawings removed from every tab; Edge itself stays open
        try:
            bfacts = await asyncio.wait_for(browser_facts(browser, runner), 20)   # before the connection is closed
        except Exception:
            bfacts = None
        await runner.discard_prefetch()
        await browser.close()
        if runner.transcripts:
            ctx.responses_name = write_responses(ctx, runner, cases, responses)
        ctx.reported = write_run_report(ctx, journal, cases, runner, bfacts, started, start_seq, code, crash, sys.argv[1:],
                                        path=ctx.rt.logs / f"run-report-{stamp}.md")
    results = runner.results
    summarise(ctx, journal, cases, listed, results, feed)
    ok = ("submitted", "result_correct", "result_incorrect", "result_inconclusive")   # a valid verdict is a finished case
    unresolved = [k for k, (s, _) in results.items() if s not in ok or k in runner.partial]
    code = code or (1 if unresolved else 0)
    if ctx.reported:      # same file, now with the final exit code and the summary lines on the console
        ctx.reported = write_run_report(ctx, journal, cases, runner, bfacts, started, start_seq, code, crash, sys.argv[1:], path=ctx.reported)
        print(f"Run report (for review): {ctx.reported}", flush=True)
    if getattr(ctx, "responses_name", ""):
        print(f"Copilot responses (every chat in full): {ctx.rt.logs / ctx.responses_name}", flush=True)
    if getattr(ctx, "workbook", None):
        late = "" if ctx.workbook.name == WB.NAME else f"  ('{WB.NAME}' was open in Excel: this copy has every answer)"
        print(f"Copilot review results (Excel): {ctx.workbook}{late}", flush=True)
    return code


async def discover_models_anywhere(browser, first, redact, log):
    """Read the model list from ANY signed-in Copilot tab, as long as it takes.  Tabs load at different speeds, so the
    tab found first may not show its picker yet: keep trying it and every other ready tab (re-scanned each round).
    There is deliberately no fallback - the user always chooses the model - so only a stop request ends this.
    Returns (tab, entries); that tab becomes the session's first tab."""
    announced, tried_note, candidates = False, None, [first]      # the tab that proved the sign-in is tried first
    while True:
        browser.stop.check()
        for tab in candidates:
            browser.stop.check()
            try:
                entries = await tab.discover_models()
                if entries:
                    if tab is not first:
                        await tab.adopt()
                        log("model", note="model list read from another Copilot tab")
                    return tab, entries
            except SenderError as exc:
                note = f"model discovery failed in a tab: {safe_exc(redact, exc)}"
                if note != tried_note:       # one log line per distinct problem, not one per retry
                    log("model", note=note)
                    tried_note = note
        if not announced:
            say("Waiting for the Copilot model list - trying every signed-in Copilot tab until one shows it "
                  "(Ctrl+C to stop).")
            announced = True
        await browser.stop.sleep(1.0)
        candidates = [first] + [t for t in await browser.find_ready_tabs() if t.page is not first.page]   # others may be ready now


READY_RELOAD_SECONDS, READY_RELOADS = 30, 3      # a tab not ready is reloaded every 30 s; after 3 reloads it leaves the run
VISIT_SECONDS = 1.0                               # the tour stays at most this long in each tab that is still loading
SIGNIN_SETTLE_SECONDS = 3.0                       # a sign-in page shown this long is you signing in (the tour stays there)


def is_signin_url(url: str, origin: str) -> bool:
    """A page that is neither Copilot nor a blank tab: the Microsoft sign-in (or an error) page."""
    return bool(url) and not url.startswith(origin) and not url.startswith(("about:", "edge:", "chrome:"))


class TabTour:
    """While tabs load, visit each one that is not ready yet in turn (at most VISIT_SECONDS each), because a Copilot tab
    in front gets ready far sooner.  Ready (or dropped) tabs leave the tour; it ends by itself once none is left.
    A tab on the sign-in page is NOT left while it shows it (you may be typing there).  `go` pauses it (model reading)."""

    def __init__(self, browser, cfg, tabs):
        self.browser, self.tabs, self.done = browser, list(tabs), set()
        self.origin = "{0.scheme}://{0.netloc}".format(urlparse(cfg.copilot_url))
        self.go, self.busy = asyncio.Event(), asyncio.Lock()     # busy: held during one tab switch (pause waits for it)
        self.go.set()
        self.signin_since = {}                # page -> when it was first seen on the sign-in page

    def finished(self, tab) -> None:          # by page: several CopilotTab objects may wrap the same browser tab
        self.done.add(id(tab.page))

    def left(self) -> list:
        return [t for t in self.tabs if id(t.page) not in self.done]

    async def pause(self) -> None:
        self.go.clear()
        async with self.busy:                 # a switch already under way finishes first, so it cannot land after ours
            pass

    async def _signin(self, tab) -> bool:
        """On the sign-in page for SIGNIN_SETTLE_SECONDS or more (you are signing in), not a redirect flashing by."""
        try:
            on = is_signin_url(await tab.url(), self.origin)
        except Exception:
            on = False
        key = id(tab.page)
        if not on:
            self.signin_since.pop(key, None)
            return False
        return time.monotonic() - self.signin_since.setdefault(key, time.monotonic()) >= SIGNIN_SETTLE_SECONDS

    async def run(self) -> None:
        turn = 0
        while self.left():
            self.browser.stop.check()
            await self.go.wait()
            todo = self.left()
            if not todo:
                return
            parked = [t for t in todo if await self._signin(t)]
            tab = parked[0] if parked else todo[turn % len(todo)]
            turn += 1
            end = time.monotonic() + VISIT_SECONDS          # the switch and pointer move count toward the 1 s
            async with self.busy:
                if not self.go.is_set():
                    continue
                try:
                    await asyncio.wait_for(quiet(tab.visit()), VISIT_SECONDS)
                except asyncio.TimeoutError:
                    pass
            while time.monotonic() < end - 0.02 and id(tab.page) not in self.done and self.go.is_set():
                await self.browser.stop.sleep(min(0.1, end - time.monotonic() - 0.02))   # never past the 1 s


async def ready_tabs(browser, cfg, tabs, log, tour=None) -> list:
    """Wait until EVERY tab shows the composer + model button (no case is sent into a tab still loading or on a sign-in
    page).  A tab left on a sign-in page is reloaded at once (you signed in elsewhere); a tab still not ready is reloaded
    silently every READY_RELOAD_SECONDS, and after READY_RELOADS reloads it is dropped with a warning.  Order is kept."""
    origin = "{0.scheme}://{0.netloc}".format(urlparse(cfg.copilot_url))
    t0 = time.monotonic()

    async def one(n, tab):
        try:
            return await wait_one(n, tab)
        finally:
            if tour:
                tour.finished(tab)

    async def wait_one(n, tab):
        reloads, since, kicked = 0, time.monotonic(), False
        while True:
            browser.stop.check()
            if await tab.is_ready():
                try:
                    await tab.adopt()            # fresh chat, exact target id
                    log("startup", note=f"tab {n} ready in {time.monotonic() - t0:.1f}s (at {since_launch()})")
                    return tab
                except SenderError:
                    pass
            if not kicked:                       # sign-in finished in another tab: a tab parked on the sign-in page reloads once
                kicked = True
                try:
                    url = await tab.url()
                except Exception:
                    url = ""
                if is_signin_url(url, origin):
                    await quiet(tab.navigate())
                    since = time.monotonic()
            if time.monotonic() - since >= READY_RELOAD_SECONDS:
                if reloads >= READY_RELOADS:
                    log("WARNING", note=f"tab {n} never became ready after {READY_RELOADS} reloads - left out of this run")
                    return None
                reloads += 1                     # silent: only the journal-free event log keeps track
                await quiet(tab.navigate())
                since = time.monotonic()
            await browser.stop.sleep(0.5)
    done = await asyncio.gather(*(one(n, t) for n, t in enumerate(tabs, 2)))
    ready = [t for t in done if t]
    log("startup", note=f"tabs: {len(ready)} of {len(tabs)} ready in {time.monotonic() - t0:.1f}s (at {since_launch()})")
    return ready


async def quiet(coro):
    """A best-effort page action whose failure is handled by the caller's next check."""
    try:
        await coro
    except (SenderError, asyncio.TimeoutError):
        pass


async def apply_cursor(cfg, asking) -> None:
    """Switch the moving cursor on/off as soon as the launch question is answered (Edge work does not wait for it)."""
    try:
        enabled = await asking
    except Exception:
        return                                     # question failed: the cursor simply stays off
    CopilotTab.cursor = VisualCursor(cfg.visual_cursor_options, enabled)


class DeferredStdin:
    """The terminal reader for the run, started only once the cursor question has its answer (one reader of the
    keyboard at a time).  Until then `line()` just waits, so an Enter typed for that question never counts twice."""

    def __init__(self, asking=None):
        self.asking, self.real = asking, None

    async def line(self):
        if self.asking is not None:
            try:
                await asyncio.shield(self.asking)
            except Exception:
                pass
        if self.real is None:
            self.real = StdinLines()
        return await self.real.line()

    def drain(self):
        if self.real is not None:
            self.real.drain()


async def prepare_session(runner, browser, cfg, log, todo, asking=None, count=None):
    """All needed tabs open at once -> sign-in -> model list (asked as soon as ONE tab shows it) while every other tab
    gets ready -> nothing is sent until all tabs are ready.  The model is set in each tab as part of its own send.
    `count` (pipeline): tabs for the cases still to come, when none is complete yet."""
    count = max(1, min(int(cfg.warm_tabs), count or len(todo)))
    tabs = await browser.prepare_tabs(count)       # existing Copilot tabs + blank tabs + new ones, all loading together
    # Edge work never waits for the cursor question: sign-in, tour and readiness run now; the cursor turns on/off the
    # moment you answer, and only the terminal (Enter fallback, model question) waits for that answer.
    cursor_on = asyncio.ensure_future(apply_cursor(cfg, asking)) if asking else None
    stdin = runner.stdin = DeferredStdin(asking)
    tour = TabTour(browser, cfg, tabs)             # visits every still-loading tab (<= 1 s each) until all are ready
    handoff = getattr(browser, "tour_handoff", None)
    if handoff is not None:
        handoff.set()                              # the HTTP tour (running since the tabs were opened) stops here
    touring = asyncio.ensure_future(tour.run())
    gate = None
    try:
        async with progress("checking that Copilot is signed in (a tab showing the model button)"):
            first = await wait_for_login(browser, stdin, log)
        tour.finished(first)
        log("login", note="Copilot is signed in")
        gate = asyncio.ensure_future(ready_tabs(browser, cfg, [t for t in tabs if t.page is not first.page][:count - 1], log, tour))
        await tour.pause()                         # the model menu is read in the FRONT tab: the tour waits meanwhile
        await CopilotTab.cursor.switch(first.page, lambda: front(first.page))
        try:
            async with progress("reading the Copilot model list"):
                first, entries = await discover_models_anywhere(browser, first, runner.redact, log)
        finally:
            tour.finished(first)
            tour.go.set()
        if cursor_on:                              # the terminal is still showing the cursor question: answer it first
            await cursor_on
        held = getattr(log, "hold", None)          # the model question stays the last thing on screen until you answer
        if held:
            held()
        try:
            runner.model = await choose_model(entries, pick_default(entries), cfg, stdin, log)
        finally:
            if held:
                log.release()
        async with progress("waiting for every Copilot tab to be ready"):
            others = [t for t in await gate if t.page is not first.page]
    finally:
        for task in (touring, gate, cursor_on):
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    tabs = [first] + others[:count - 1]
    runner.pool.extend((t, browser.generation) for t in tabs)
    await CopilotTab.cursor.switch(first.page, lambda: front(first.page))
    log("session", note=f"{len(tabs)} tab(s) ready" + (f", model: {runner.model['label']}" if runner.model else ""))


DONE_STATES = ("submitted", "skipped_already_sent", "result_correct", "result_incorrect", "result_inconclusive")
ABNORMAL_PHASES = {"WARNING", "attempt-failed", "deferred", "fixup", "resubmit", "preflight_blocked", "submission_uncertain",
                   "failed_exhausted", "result_invalid", "response_timeout", "refused_chat_blocked", "upload-recovery",
                   "send-error", "foreground", "prefetch", "paused", "stopped", "reconnect", "submitted_partial"}


def summarise(ctx, journal, cases, listed, results, feed=None):
    rows, counts = [], collections.Counter()
    for c in cases:
        rec = journal.cases.get(c.key, {})
        state = "skipped_already_sent" if c.id in listed and c.key not in results else rec.get("state", "queued")
        reason = rec.get("reason", c.blocked)
        if c.key in results:  # this run's outcome wins over anything older in the journal
            state, reason = results[c.key]
        if state in ("submitted", "skipped_already_sent"):
            reason = ""        # an earlier attempt's error (kept in the journal) is not the reason for a success
        counts[state] += 1
        rows.append({"case": c.alias, "state": state, "reason": ctx.red(reason)})
    summary = {"finished": now(), "counts": dict(counts), "cases": rows}
    print("\nSUMMARY  " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    for r in rows:
        if r["state"] not in DONE_STATES or "CHECK" in r["reason"]:
            print(f"  {r['case']}  {r['state']}  {r['reason']}")
    if feed is not None:                          # the whole CSV, not only the cases that reached Copilot
        try:
            workload = feed.P.daily_report(feed.paths, feed.plan, feed.control)
            summary["workload"] = {"line": feed.P.workload_line(workload), "rows": workload}
            print("WHOLE WORKLOAD  " + summary["workload"]["line"] + " (each one is in the daily report below)")
        except Exception:                         # noqa: BLE001 - the coordinator's daily report still lists every row
            pass
    try:
        write_atomic(ctx.rt.logs / f"summary-{datetime.datetime.now():%Y%m%d-%H%M%S}.json", json.dumps(summary, indent=1))
    except PersistenceError:
        pass
    if any(s in ("submission_uncertain", "failed_exhausted") for s in counts):
        print("Unresolved cases are NOT successes: check the Copilot chats; uncertain ones are never resent.")


def choose_visual_cursor(cfg) -> bool:
    """`visual_cursor` "on"/"off" decides; "ask" (the default) asks once per run.  Enter = Yes, N = No, no time limit."""
    mode = str(cfg.visual_cursor).lower()
    if mode in ("on", "off"):
        return mode == "on"
    while True:
        try:
            answer = input("Show a moving cursor in Edge so you can follow what the tool does? "
                           "It makes each case about 2-3 seconds slower. Enter = Yes, N = No: ").strip().lower()
        except EOFError:
            return True        # input ended unexpectedly: same as Enter
        if answer in ("", "n", "no"):
            return answer == ""
        print("  Please press Enter for Yes, or type N for No.")


def ask_cursor(cfg, log) -> "asyncio.Future":
    """Ask the moving-cursor question in a daemon thread so Edge can start and connect meanwhile (Ctrl+C never waits for it).
    Every console line made meanwhile is kept back until you answer, so the question stays the last thing on screen."""
    loop, fut = asyncio.get_running_loop(), asyncio.get_running_loop().create_future()
    if str(cfg.visual_cursor).lower() not in ("on", "off"):
        log.hold()

    def work():
        try:
            result = choose_visual_cursor(cfg)
        except BaseException as exc:                       # noqa: BLE001 - handed to the awaiting side
            log.release()
            loop.call_soon_threadsafe(lambda err=exc: fut.done() or fut.set_exception(err))   # bound now: `exc` is cleared after except
            return
        log("session", note="moving cursor " + ("on" if result else "off"))
        log.release()                         # in time order: what happened meanwhile, then the answer's line
        loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(result))
    threading.Thread(target=work, daemon=True).start()
    return fut


def run_command(args) -> int:
    cfg = load_config()
    if getattr(args, "detail", None):
        cfg.console_detail = args.detail
    ctx = context(cfg)
    ensure_dependencies(cfg, ctx.rt, ctx.log)           # first launch only; never inside the case loop
    def preload():
        try:
            load_playwright()
        except Exception:
            pass                                          # the real import reports any problem
    threading.Thread(target=preload, daemon=True).start()     # import cost overlaps the scans below
    message = load_message(Path(cfg.base_message_path))
    if cfg.completion_mode == "json_result":            # the contract's format, visible in the message itself
        message = message.rstrip() + "\n\n" + CONTRACT_REMINDER
        if not getattr(args, "pipeline", None):         # (the coordinator already did this before Parts 1 and 2 started)
            try:
                WB.make_room(Path(cfg.cases_root))      # an older results workbook is renamed; open in Excel = wait for Enter
            except RuntimeError as exc:
                raise SenderError(str(exc)) from None
    journal = Journal(ctx.rt, cfg.persist_retries)
    try:
        ledger = Ledger(ctx.rt.ledger, cfg.persist_retries)
        listed = sync_ledger(journal, ledger, ctx.log)
        return asyncio.run(run_async(ctx, journal, ledger, listed, message, getattr(args, "pipeline", None)))
    except BaseException as exc:
        if not getattr(ctx, "reported", None):       # failed before/outside the run loop: still leave a report
            ctx.log.trace(exc, "startup")
            path = write_run_report(ctx, journal, [], None, None, time.monotonic(), journal.seq, 1, exc, sys.argv[1:])
            if path:
                print(f"Run report (redacted, for review): {path}", flush=True)
        raise
    finally:
        journal.close()


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    p = argparse.ArgumentParser(description="Send instruction-ID case folders to Microsoft 365 Copilot.")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("setup", help="paste/edit your paths and options")
    c = sub.add_parser("check", help="validate everything without sending")
    c.add_argument("--browser", action="store_true", help="also launch/connect Edge and test a page")
    sub.add_parser("plan", help="dry run: show the queue and any blocked cases")
    r = sub.add_parser("run", help="send the queue (default)")
    r.add_argument("--detail", choices=("minimal", "full"), help="console detail for this run (overrides the setting)")
    r.add_argument("--pipeline", metavar="RUN_DIR", help=argparse.SUPPRESS)   # started by orchestrator/run_pipeline.py only
    o = sub.add_parser("send-only", help="send the case folders already in CASES_ROOT with the general review guidance")
    o.add_argument("--detail", choices=("minimal", "full"), help="console detail for this run (overrides the setting)")
    args = p.parse_args(argv)
    command = {"send-only": "run"}.get(args.command, args.command) or "run"
    try:
        if command == "setup":
            return setup_command()
        if command == "run" and not config_path().exists():
            print("No configuration yet - starting setup first.\n")
            if setup_command():
                return 2
        return {"check": check_command, "plan": plan_command, "run": run_command}[command](args)
    except StorageError as exc:
        print(f"STORAGE PROBLEM: {exc}. Nothing was written elsewhere; browser state was left as is.")
        return 3
    except PersistenceError as exc:
        print(f"STATE COULD NOT BE SAVED: {exc}. Stopped before any further send.")
        return 3
    except SenderError as exc:
        print(f"ERROR: {exc}")
        return 2
    except KeyboardInterrupt:
        print("Aborted. Journal state is preserved; Edge was left open.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
