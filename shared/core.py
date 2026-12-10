"""Daily review core - what System 1, System 2 and Mission Control share (Mission Control is the only reviewer since
2026-12-01; the Copilot sender and the Azure reviewer were removed).

One file, read top to bottom.  Sections:
  1. Basics          errors, helpers, stop handling, atomic writes
  2. Path policy     S: <-> UNC identity, containment, junction checks
  3. Config          defaults, validation, interactive setup (Systems 1 + 2, Mission Control)
  4. Storage         runtime folders, process-local TEMP, write guard, redaction, logging
  6. Cases           the case of a handed-over folder (alias for the logs)
  7. Dependencies    first-launch install of Playwright into a private folder; the fast driver start on S:
  8. Browser         loopback DevTools helpers for the systems Edge (Part 1 / Part 2 / the menu)
  9. Pipeline feed   the hand-over queue Mission Control's console reads
 10. Commands        setup | check

Every path printed or logged is replaced by a symbolic label (CASES_ROOT, RUNTIME_ROOT ...).
"""
from __future__ import annotations

import argparse
import asyncio
import ctypes
from concurrent.futures import Future
import datetime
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
import urllib.request
import uuid
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import urlparse

# --------------------------------------------------------------------------------------------
# These tools are shared by the collectors, coordinator and Mission Control. They handle routine work such as saving a file and stopping safely.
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
class Stopped(SenderError): ...               # user asked to stop (only raised at safe points)

UI_STOP_FILE = "DAILY_REVIEW_STOP_FILE"
UI_RUN_NAME = "DAILY_REVIEW_RUN_NAME"
UI_STOP_REASON = "stopped from the CCLA AI window"


# Let a stop request from the app reach the program doing the work.
class UiStop:
    """The UI job's stop signal. Console commands have no signal file."""

    def __init__(self):
        path = os.environ.get(UI_STOP_FILE)
        self.path = Path(path) if path else None

    def check(self):
        if self.path and self.path.is_file():
            raise Stopped(UI_STOP_REASON)

    def sleep(self, seconds, wait=time.sleep):
        if self.path is None:
            return wait(seconds)
        deadline = time.monotonic() + seconds
        while True:
            self.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            wait(min(0.25, remaining))

    def prompt(self, ask, prompt):
        if self.path is None:
            return ask(prompt)
        self.check()
        answer = Future()

        def read():
            try:
                answer.set_result(ask(prompt))
            except BaseException as exc:          # preserve EOF and interrupt behavior at the caller
                answer.set_exception(exc)

        threading.Thread(target=read, daemon=True).start()
        while not answer.done():
            self.sleep(0.25)
        self.check()
        return answer.result()


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


LAUNCHED = time.monotonic()      # one clock for the startup lines ("at 12.3s" = seconds since the tool started)


def since_launch() -> str:
    return f"{time.monotonic() - LAUNCHED:.1f}s"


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


# Finish writing the new copy before replacing the old one so readers can see a complete file.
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


# Notice a stop request and act on it at a point where the current work can be left safely.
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


# --------------------------------------------------------------------------------------------
# Check where the project may read or write its files and recognise the network drive and its share address as the same storage.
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

def is_reparse(path) -> bool:
    try:
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400) or os.path.islink(path)
    except OSError:
        return False


# Claim the shared work slot so two jobs do not change the same run files at once.
@contextmanager
def storage_job(cfg):
    """Only one pipeline, send or cleanup may write to this runtime at a time."""
    _, problems = validate_config(cfg)
    if problems:
        raise SenderError("configuration problems - run Setup or Check first")
    root = Path(cfg.runtime_root)
    lock = root / "locks" / "daily-review.lock"
    if lock.resolve() != root.resolve() / "locks" / lock.name or is_reparse(lock):
        raise StorageError("the daily review lock is outside its runtime location")
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        stream = lock.open("a+b")
    except OSError as exc:
        raise StorageError("the daily review could not open its storage lock") from exc
    with stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SenderError("another run, send or cleanup is using this storage") from exc
        yield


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
# Keep the default answers and the machinery for reading, changing and saving Setup settings.
# 3. CONFIG
# --------------------------------------------------------------------------------------------

DEFAULTS = {
    "node_executable": "", "dependency_directory": "", "approved_root": "", "approved_unc_root": "",
    "driver_cache_dir": "",           # folder on a LOCAL disk that is NOT the system drive for a fast Playwright driver
                                      # copy; "" = no copy (the driver starts from S:; nothing is written to C:)
    "console_detail": "minimal",      # "minimal" = the essentials; "full" = every step
    "console_show_ids": True,         # print the real instruction ID on the console (never in the shareable log files)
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
    "systems_cdp_port": 9223,         # Edge for System 1 + 2 (its own remembered profile)
    "last_csv_path": "",              # the BAM Report used last time
    # Your own names for the two systems (setup; kept in this computer's sender_config.json, so a git pull never
    # changes them).  Shown on screen, in the menu and in your own logs; the shareable reports keep 'System 1/2'.
    "system1_name": "System 1", "system2_name": "System 2",
    "bam_reports_dir": "",            # the folder you drop each BAM Report .xlsx into ("" = <this folder>\BAM Reports)
    # System 3 = Mission Control.  Endpoints and keys live ONLY in the git-ignored sender_config.json.
    # Its 3 flows, each a /trigger address (https://...); "" = not set up:
    "mission_control_url": "",        # flow 3, COMBINED (main): converts the files AND reviews them; "" = not connected yet: bundles only saved
    "mission_control_convert_url": "",  # flow 1, CONVERSION only (backup route): one file -> its text
    "mission_control_review_url": "",   # flow 2, REVIEW only (backup route, when chosen below): text -> the review
    "mission_control_text_review": "3",  # which flow reviews the backup route's text: "3" combined, "2" review only
    "mission_control_inline_mb": 5,   # a bundle whose request is bigger goes by the backup route (when flow 1 is set)
    "mission_control_auth": "token",  # "token" (Bearer: mission_control_tokens.txt, MC_TOKEN or pasted), "key" or "none"
    "mission_control_key": "",        # SECRET: never printed, never in a report
    "mission_control_key_header": "api-key",
    "mission_control_token_file": "",  # the file with access_token=... / refresh_token=...; "" = mission_control_tokens.txt beside Run.cmd
    # The refresh token's exchange, as in Insomnia ("" = found from the access token)
    "mission_control_token_url": "",  # the token address (https://.../token); "" = read from the access token's issuer
    "mission_control_client_id": "",  # "" = the access token's own client ID (azp / appid)
    "mission_control_scope": "",      # "" = the access token's own scopes
    "mission_control_timeout": 120,   # seconds to wait for Mission Control to accept one bundle
    # Sub Worktypes packed into Mission Control bundles (System 1's labels, compared loosely); others are not sent
    "mission_control_in_scope": ["Change of Signature", "Change of Correspondent", "Change of Mandate",
                                 "Change of Bank Details", "Change of Address"],
    "relationship_hours": 2,          # relationship map: instructions of one customer received this close = one time cluster
}
SECRET_KEYS = ("mission_control_key",)          # shown as "set" / "not set" wherever settings are listed
REQUIRED = ["cases_root", "python_executable", "edge_executable", "runtime_root"]
PATH_KEYS = REQUIRED + ["node_executable", "dependency_directory", "approved_root", "approved_unc_root",
                        "driver_cache_dir", "last_csv_path", "bam_reports_dir", "mission_control_token_file"]
HERE = Path(os.path.abspath(__file__)).parent   # never .resolve(): it turns a mapped drive (S:) into its UNC form
PROJECT = HERE.parent                           # the tool's top folder: Run.cmd, sender_config.json, shared/
if str(PROJECT) not in sys.path:                # embedded Python does not add the script folder: shared/ is found here
    sys.path.insert(0, str(PROJECT))
from shared.pipeline import DETAIL_SECTIONS      # noqa: E402  Part 2's nine account-detail pages (asked in setup)


# Test or live: a checkout of the 'live' branch (the approved version, S:\...\Live) is live; anything else is test.
def environment(project: Path = PROJECT) -> str:
    try:
        return "live" if (project / ".git" / "HEAD").read_text("utf-8").strip() == "ref: refs/heads/live" else "test"
    except OSError:
        return "test"


# The Live folder only opens the app, so its setup asks just the two names every tool shows.
def names_setup_command() -> int:
    cfg = load_config(required=False)
    print("SETUP (live) - the names shown for the two systems in every tool\n"
          "  Press Enter alone to keep the value in [brackets].\n")
    for key, label in (("system1_name", "System 1"), ("system2_name", "System 2")):
        setattr(cfg, key, ask_text(f"  Your name for {label}", getattr(cfg, key, "") or label).strip() or label)
    save_config(cfg)
    print("\nSaved. Restart Run.cmd to see the names in the app.")
    return 0


# Use the selected settings file or look for sender_config.json beside Run.cmd.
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


def ask_secret(prompt: str, current: str) -> str:
    """A key typed without echo (getpass).  Enter keeps the saved one; the value is never printed back."""
    shown = " [set - Enter keeps it]" if current else ""
    try:
        answer = getpass.getpass(f"{prompt} (typed, not shown){shown}: ").strip()
    except EOFError:
        raise SenderError("setup needs an interactive console") from None
    return answer or current


MC_FLOWS = (("mission_control_url", "Flow 3 - COMBINED (the main one)",
             "converts the files AND reviews them. Every bundle is sent here first."),
            ("mission_control_convert_url", "Flow 1 - CONVERSION ONLY (backup)", "turns one file into text."),
            ("mission_control_review_url", "Flow 2 - REVIEW ONLY (backup)", "reviews text that was already converted."))
RUNS_PATH = re.compile(r"/integrations/teams/([A-Za-z0-9-]+)/workflows/[A-Za-z0-9-]+/trigger/?$")


def ask_choice(prompt: str, choices: tuple, default: str) -> str:
    """Asks until the answer is one of `choices` (Enter = the default)."""
    while True:
        answer = ask_text(prompt, default).strip().lower()
        if answer in choices:
            return answer
        print(f"  Please type one of: {', '.join(choices)}.")


# Collect the Mission Control review addresses, sign-in choices and work types in scope.
def ask_mission_control(cur: dict) -> None:
    """STEP 4 = Mission Control: its 3 flows' addresses, the backup route, and how to sign in."""
    print("\nSTEP 4 of 5 - MISSION CONTROL (where the cases are reviewed)\n"
          "  A full run packs the cases into bundles (one customer + one Sub Worktype each); menu 5 sends them.\n"
          "  Mission Control has 3 flows. For each one, paste its trigger address: it starts with https:// and ends\n"
          "  with /trigger. Press Enter alone to leave one empty - you can add it later by running setup again.\n")
    for _, title, what in MC_FLOWS:
        print(f"    {title}: {what}")
    print("\n  The BACKUP ROUTE is for a bundle bigger than the size limit asked below, or one that runs out of\n"
          "  memory in flow 3: its files go through flow 1 (2 at a time), then only the text is sent for review.\n")
    for key, title, _ in MC_FLOWS:
        while True:
            cur[key] = ask_text(f"  {title} - trigger address", cur.get(key) or "", True)
            bad = trigger_problem(cur[key])
            if not bad:
                break
            print(f"  That address {bad} - paste it again, or press Enter alone to leave it empty.")
            cur[key] = ""                           # Enter alone now really leaves it empty
    while True:
        cur["mission_control_text_review"] = ask_choice(
            "  After the backup route converts the files, which flow reviews the text?\n"
            "    3 = flow 3, combined (recommended: every case is judged by the same agents)\n"
            "    2 = flow 2, review only\n"
            "  Type 3 or 2", ("3", "2"), str(cur.get("mission_control_text_review") or "3"))
        if cur["mission_control_text_review"] == "3" or cur.get("mission_control_review_url"):
            break
        print("  Flow 2 has no address yet - choose 3, or paste flow 2's address first (run setup again).")
        cur["mission_control_text_review"] = "3"
    while True:
        value = ask_text("  Size limit in MB: a bundle bigger than this takes the backup route",
                         f"{cur.get('mission_control_inline_mb') or 5:g}")
        try:
            cur["mission_control_inline_mb"] = float(value) if float(value) > 0 else None
        except ValueError:
            cur["mission_control_inline_mb"] = None
        if cur["mission_control_inline_mb"]:
            break
        print("  Please type a number above 0, for example 5.")
    cur["mission_control_auth"] = ask_choice(
        "  How does the tool sign in to Mission Control?\n"
        "    token = sign-in tokens kept in a token file (normal)\n"
        "    key   = a fixed key, typed once here\n"
        "    none  = no sign-in\n"
        "  Type token, key or none", ("token", "key", "none"), cur.get("mission_control_auth") or "token")
    scope = ask_text("  Which Sub Worktypes are sent to Mission Control? (comma-separated)",
                     ", ".join(cur.get("mission_control_in_scope") or DEFAULTS["mission_control_in_scope"]))
    cur["mission_control_in_scope"] = [s.strip() for s in scope.split(",") if s.strip()]
    if cur["mission_control_auth"] == "key":
        cur["mission_control_key_header"] = ask_text("  Name of the header that carries the key",
                                                     cur.get("mission_control_key_header") or "api-key")
        cur["mission_control_key"] = ask_secret("  Mission Control key", cur.get("mission_control_key") or "")
        print(f"  Key: {'set' if cur.get('mission_control_key') else 'not set'}")
    else:                                         # no key kept on disk when it is not used
        cur["mission_control_key"] = ""
    if cur["mission_control_auth"] == "token":
        default = PROJECT / "mission_control_tokens.txt"
        print("  The tokens are NEVER typed here. They live in a token file with two lines:\n"
              "    access_token=...\n"
              "    refresh_token=...\n"
              "  The tool reads it when sending and writes renewed tokens back into it.")
        path = ask("  Where is the token file? (Enter = mission_control_tokens.txt beside Run.cmd)",
                   cur.get("mission_control_token_file") or str(default))
        cur["mission_control_token_file"] = "" if Path(path) == default else path
        if not Path(path).is_file():
            print("  Not found yet - create it before sending (menu 5); until then the token is asked when sending.")
    for key, _, _ in RENEWAL:                       # a value that is wrong (a token pasted here) is never shown again
        if renewal_problem(key, str(cur.get(key) or "")):
            cur[key] = ""
            print(f"  Removed a wrong value from {key} (it was not an address/ID - perhaps a token).")
    if cur["mission_control_auth"] != "token":
        return
    print("\n  AUTOMATIC TOKEN RENEWAL (optional - press Enter alone to skip each one)\n"
          "  When the access token expires, the tool can get a new one by itself, the way Insomnia does. For that it\n"
          "  needs 3 values that are NOT tokens. In Insomnia: open your Mission Control request > Auth tab (OAuth 2.0)\n"
          "  and copy the fields with these exact names. Left empty, the tool tries to work them out from the token.")
    for key, label, hint in RENEWAL:
        while True:
            value = ask_text(f"  {label}\n    ({hint})", cur.get(key) or "", True).strip()
            bad = renewal_problem(key, value)
            if not bad:
                cur[key] = value
                break
            print(f"  {bad} - paste it again, or press Enter alone to skip it.")
            cur[key] = ""


RENEWAL = (("mission_control_token_url", "Access Token URL",
            "the WEB ADDRESS where tokens are renewed - it is not a token. It starts with https:// and usually\n"
            "     ends with /token, e.g. https://login.microsoftonline.com/<tenant>/oauth2/v2.0/token"),
           ("mission_control_client_id", "Client ID",
            "a short code, usually 36 characters like 1a2b3c4d-1111-2222-3333-444455556666"),
           ("mission_control_scope", "Scope",
            "words separated by spaces, e.g. api://<something>/.default offline_access"))


def renewal_problem(key: str, value: str) -> str:
    """'' when `value` is empty or fits the renewal setting `key`, else what is wrong (never the value itself)."""
    if not value:
        return ""
    if looks_like_token(value):
        return "That looks like a token, not this value"
    if key == "mission_control_token_url" and not value.startswith("https://"):
        return "The Access Token URL must be a web address starting with https://"
    return ""


def looks_like_token(value: str) -> bool:
    """A JWT (three dot-separated parts) or a very long opaque string: never a setting."""
    return len(value) > 300 or (len(value) > 100 and value.count(".") >= 2 and " " not in value)


def trigger_problem(url: str) -> str:
    """'' when `url` is empty or a workflow's standard trigger address, else what is wrong (never the address)."""
    if not url:
        return ""
    u = urlparse(url)
    local = (u.hostname or "") in ("127.0.0.1", "localhost")
    if not u.netloc or not (u.scheme == "https" or (u.scheme == "http" and local)):
        return "must start with https://"
    if not RUNS_PATH.search(u.path):                # the runs are read back through the team in this address
        return "must be the workflow's standard trigger address (.../integrations/teams/<team>/workflows/<workflow>/trigger)"
    return ""


# Explain which Mission Control settings need attention before sending a bundle.
def mission_control_problems(cfg) -> list:
    """Problems of the Mission Control settings (labels only: never the address or the key in the text)."""
    out, teams = [], set()
    for key, title, _ in MC_FLOWS:
        url = str(getattr(cfg, key, "") or "")
        bad = trigger_problem(url)
        if bad:
            out.append(f"{key} ({title}) {bad}")
        elif url:
            teams.add(RUNS_PATH.search(urlparse(url).path).group(1))
    if len(teams) > 1:                              # every run is read back through the combined flow's team
        out.append("the 3 Mission Control flows must be in the same team")
    if str(getattr(cfg, "mission_control_text_review", "3")) not in ("3", "2"):
        out.append("mission_control_text_review must be '3' (combined flow) or '2' (review-only flow)")
    elif str(cfg.mission_control_text_review) == "2" and not getattr(cfg, "mission_control_review_url", ""):
        out.append("mission_control_text_review is '2' but flow 2 (review only) has no address")
    if getattr(cfg, "mission_control_auth", "none") not in ("none", "key", "token"):
        out.append("mission_control_auth must be 'token', 'key' or 'none'")
    elif cfg.mission_control_auth == "key":
        if not getattr(cfg, "mission_control_key", ""):
            out.append("mission_control_key is not set (mission_control_auth is 'key')")
        if not str(getattr(cfg, "mission_control_key_header", "") or "").strip():
            out.append("mission_control_key_header is not set")
    token_url = str(getattr(cfg, "mission_control_token_url", "") or "")
    if token_url and not token_url.startswith("https://"):
        out.append("mission_control_token_url must be an https:// address (run setup again to clear it)")
    for key, low in (("mission_control_timeout", 5),):
        value = getattr(cfg, key, None)
        if not isinstance(value, int) or isinstance(value, bool) or value < low:
            out.append(f"{key} must be a whole number, {low} or more")
    scope = getattr(cfg, "mission_control_in_scope", None)
    if not isinstance(scope, list) or not scope or not all(isinstance(s, str) and s.strip() for s in scope):
        out.append("mission_control_in_scope must be a list of Sub Worktype names")
    mb = getattr(cfg, "mission_control_inline_mb", 5)
    if isinstance(mb, bool) or not isinstance(mb, (int, float)) or mb <= 0:
        out.append("mission_control_inline_mb must be a number above 0")
    hours = getattr(cfg, "relationship_hours", 2)
    if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= 168:
        out.append("relationship_hours must be a number of hours above 0 (at most 168)")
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


# Walk the user through the five Setup steps and save the answers together after checking them.
def setup_command() -> int:
    """Paste-your-paths setup.  Re-running keeps current values (Enter) so settings can be edited
    without touching source code.  Quotes around pasted paths are removed automatically."""
    cfg = load_config(required=False)
    cur = vars(cfg)
    print("=" * 96 + "\nSETUP - the daily review's settings\n" + "=" * 96 + "\n"
          "How to answer:\n"
          "  - Paste a path or address and press Enter. Quotes around a path are fine.\n"
          "  - A value in [brackets] is the one saved now: press Enter alone to keep it.\n"
          "  - Nothing is saved until the end, and only if every answer checks out.\n\n"
          "STEP 1 of 5 - FOLDERS AND PROGRAMS")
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

    cur["cases_root"] = ask_dir("cases_root", "  Folder that holds the case folders (one folder per instruction ID)")
    cur["python_executable"] = ask_file("python_executable", "  The embedded python.exe this tool runs with", "python.exe",
                                        sys.executable)
    edge = next((str(p) for p in exe_candidates("edge") if p.is_file()), "")
    cur["edge_executable"] = ask_file("edge_executable", "  Microsoft Edge (msedge.exe)", "msedge.exe", edge)
    cur["runtime_root"] = ask_dir("runtime_root", "  Folder on S: for the tool's own files - logs, bundles, results "
                                  "(created if missing)", create=True, default=str(PROJECT / "sender_runtime"))
    cur["bam_reports_dir"] = ask("  Folder where you drop each day's BAM Report .xlsx (created if missing)",
                                 cur.get("bam_reports_dir") or str(PROJECT / "BAM Reports"))
    print("\nSTEPS 2 and 3 - THE TWO SYSTEMS the cases are collected from\n"
          "  Every page address below is in your original Part 1 / Part 2 scripts. They are kept only in this\n"
          "  computer's sender_config.json, never in the project's code.\n"
          "  Each system also gets a NAME of your choice, shown on screen and in your own logs. Updating the project\n"
          "  (git pull) never changes it - only running setup again does.\n\n"
          "STEP 2 of 5 - SYSTEM 1 (where the case documents are downloaded from)")
    cur["system1_name"] = ask_text("  Your name for System 1", cur.get("system1_name") or "System 1").strip() or "System 1"
    cur["system1_url"] = ask_text("  Its inbox page address (the page that shows My Inbox)", cur.get("system1_url") or "")
    cur["system1_viewer_marker"] = ask_text(
        "  Document viewer marker: the text that names the viewer page in a document's link (the part of the\n"
        "  document link in your original script's Received Documents step; Enter = none, documents are then opened\n"
        "  one by one - slower)",
        cur.get("system1_viewer_marker") or "", True).replace("\\", "")
    cur["system1_brand_text"] = ask_text("  Brand control text pattern (the top-left logo's name, as in your original script)",
                                         cur.get("system1_brand_text") or "")
    cur["system1_brand_html"] = ask_text("  Logo markup pattern (Enter = none)", cur.get("system1_brand_html") or "", True)
    print("\nSTEP 3 of 5 - SYSTEM 2 (where the account snapshots come from)")
    cur["system2_name"] = ask_text("  Your name for System 2", cur.get("system2_name") or "System 2").strip() or "System 2"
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
    ask_mission_control(cur)
    print("\nSTEP 5 of 5 - SPEED AND SCREEN (Enter alone keeps each one as it is)")
    node = next((str(p) for p in exe_candidates("node") if p.is_file()), "")
    value = ask("  Node.js node.exe - only if the browser driver's own copy does not work", cur.get("node_executable")
                or node, True)
    cur["node_executable"] = str(resolve_file(value, "node.exe") or "") if value else ""
    fast = fast_drives()
    cur["driver_cache_dir"] = ask("  Faster start: a folder for a copy of the browser driver, on a local disk that is NOT"
                                  f" C: (local disks found: {', '.join(fast) or 'none'})", cur.get("driver_cache_dir", ""),
                                  True)
    detail = ask("  How much to show while running: 1 = only the essentials, 2 = every step",
                 "2" if cur.get("console_detail") == "full" else "1")
    cur["console_detail"] = "full" if detail.strip() == "2" else "minimal"
    if ask("  Change the advanced settings (browser port, package and storage folders)? y = yes, n = no",
           "n").lower().startswith("y"):
        for key, label in (("systems_cdp_port", "Browser port used for System 1 + 2"),
                           ("dependency_directory", "Folder for the Python packages (empty = inside the tool's folder)"),
                           ("approved_root", "Approved storage root (empty = the drive of the tool's folder)"),
                           ("approved_unc_root", "The same root as a \\\\server\\share path (empty = none)")):
            value = ask(f"    {label}", str(cur.get(key, "")), True)
            default = DEFAULTS[key]
            cur[key] = int(value) if isinstance(default, int) and value.isdigit() else value
    new = types.SimpleNamespace(**{**DEFAULTS, **cur})
    problems = validate_config(new)[1]
    if problems:
        print("\nNOT SAVED - please fix these, then run setup again:\n  - " + "\n  - ".join(problems))
        return 2
    save_config(new)
    print("\nSaved. You can use the menu now ('check' tests the settings first, if you like).")
    return 0


# Check the answers for missing or unusable settings before a run depends on them.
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
    for key, kind in (("cases_root", "dir"), ("runtime_root", "dir"), ("dependency_directory", "dir")):
        value = getattr(cfg, key)
        if not value:
            continue
        try:
            policy.check(value, key)
        except PathError as exc:
            problems.append(str(exc))
            continue
        if key == "cases_root" and not Path(value).is_dir():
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
    problems += mission_control_problems(cfg)
    return policy, problems


# --------------------------------------------------------------------------------------------
# Set up working folders and keep personal information out of messages that may be shared.
# 4. STORAGE, REDACTION, LOGGING
# --------------------------------------------------------------------------------------------

class Runtime:
    """Every tool-controlled folder, all under RUNTIME_ROOT."""

    DIRS = ("state", "logs", "temp", "cache", "crashes", "diagnostics", "pycache", "pipcache", "work", "locks", "tools")

    def __init__(self, cfg):
        self.root = Path(cfg.runtime_root)
        for name in self.DIRS:
            setattr(self, name, self.root / name)
        self.deps = Path(cfg.dependency_directory) if cfg.dependency_directory else self.root / "deps"


WRITE_GUARD = {"roots": None}  # set to the approved parts to arm; None = inactive


# Check file changes against the approved storage rules while the program is running.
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


# Replace configured sensitive details in the text written to shareable logs.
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
MINIMAL_PHASES = {"start", "startup", "WARNING", "paused", "stopped", "dependencies",
                  "system1", "system2", "handover", "pipeline"}         # pipeline: Part 1 / Part 2 / hand-over progress
PHASE_LABELS = {"system1": "System 1", "system2": "System 2", "handover": "hand-over", "pipeline": "run",
                "system1-detail": "System 1", "system2-detail": "System 2", "handover-detail": "hand-over",
                "mission-control": "Mission Control", "mc-prepared": "bundle ready", "mc-held": "bundle held",
                "mc-failed": "bundle failed", "mc-out_of_scope": "not in scope", "mc-bundle": "bundles",
                "mc-waiting": "waiting", "safe-stop": "stopping", "dependencies": "setup"}   # what the console shows


# Keep a running record of events and provide the messages shown during the review.
class Log:
    """Console progress + structured redacted event log (shareable).  Real values live only in state/.
    The console may additionally show the real instruction ID (console_show_ids); the log file never does."""

    def __init__(self, rt: Runtime | None, redact: Redactor, detail: str = "full", show_ids: bool = False):
        self.redact, self.file, self.detail, self.show_ids = redact, None, detail, show_ids
        self.events, self.errors, self.console = [], [], []        # in-memory copies for the run report: REAL values, never printed or filed
        self.held, self._lock = None, threading.Lock()              # held: console lines kept back while a question waits for you
        self._fh, self._fh_path, self._file_lock = None, None, threading.Lock()   # the open event log (see __call__)
        if rt:
            self.file = rt.logs / f"events-{datetime.datetime.now():%Y%m%d-%H%M%S}.txt"   # one JSON event per line; .txt so it can be attached anywhere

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
        given = shown_fields or fields                # plain text: the note itself, other values as key=value
        line = " - ".join(x for x in (str(given.get("note") or ""),
                                      " ".join(f"{k}={v}" for k, v in given.items() if k != "note")) if x)
        shown = self.redact.ids.get(alias) if self.show_ids else None
        if shown:
            line = f"{line} ({shown})".strip()
        label = PHASE_LABELS.get(phase, phase.replace("_", " ").replace("-", " "))
        text = (f"[{datetime.datetime.now():%H:%M}] {label:<15} " + (f"{alias}  " if alias and not shown else "")
                + line).rstrip()
        shade = {"WARNING": "43;30", "held": "43;30", "mc-held": "43;30", "mc-failed": "41;97", "stopped": "41;97",
                 "mc-prepared": "42;97"}.get(phase)  # yellow = needs a look, red = failed, green = ready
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
                pass  # logging must never decide the run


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
    labels = {"cases_root": "CASES_ROOT", "runtime_root": "RUNTIME_ROOT", "python_executable": "PYTHON_EXECUTABLE",
              "edge_executable": "EDGE_EXECUTABLE", "node_executable": "NODE_EXECUTABLE",
              "dependency_directory": "DEPENDENCY_DIR", "approved_root": "APPROVED_ROOT",
              "approved_unc_root": "APPROVED_UNC_ROOT", "driver_cache_dir": "DRIVER_CACHE_DIR",
              "bam_reports_dir": "BAM_REPORTS_DIR", "mission_control_url": "MISSION_CONTROL_ENDPOINT",
              "mission_control_convert_url": "MISSION_CONTROL_CONVERSION_FLOW",
              "mission_control_review_url": "MISSION_CONTROL_REVIEW_FLOW"}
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
# Give case records and log entries a consistent way to refer to a handed-over folder.
# 6. CASES: the case of a handed-over folder (alias for the logs)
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


# --------------------------------------------------------------------------------------------
# Prepare the extra software the review needs before the case work starts.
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


# Prepare a usable copy of the browser support files while respecting the allowed storage locations.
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


# Start the browser support program and record enough timing information to diagnose a slow start.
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
# Talk to the browser already opened for the collection systems.
# 8. BROWSER: loopback DevTools helpers for the systems Edge
# --------------------------------------------------------------------------------------------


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


async def cdp_version(port: int, timeout: float = 1.5):
    return await asyncio.to_thread(cdp_http, port, "/json/version", timeout)


def endpoint_valid(payload, port: int) -> str:
    """Return the browser WebSocket URL only if it is loopback, on our port, and a browser endpoint."""
    ws = urlparse(str((payload or {}).get("webSocketDebuggerUrl", "")))
    if ws.scheme == "ws" and ws.hostname in ("127.0.0.1", "localhost", "::1") and ws.port == port \
            and ws.path.startswith("/devtools/browser/"):
        return ws.geturl()
    return ""


# --------------------------------------------------------------------------------------------
# Let later stages notice cases as they are handed over and respond to new instructions or a stop request.
# 9. PIPELINE FEED: cases arrive while Part 1 is still downloading the next ones
# --------------------------------------------------------------------------------------------

CHECK_SECONDS = 60          # how long the sign-in check waits for Part 1 / Part 2 to answer


class PipelineFeed:
    """System 3's side of the daily pipeline (the whole contract is in shared/pipeline.py).

    The coordinator hands a case over once it is complete (its folder moved from CASES_ROOT\\.work into CASES_ROOT +
    RUNTIME_ROOT\\pipeline\\cases\\<id>.json) and `poll` picks it up within seconds.  Mission Control's console
    (3_mission_control/mission_control.py, MissionFeed) adds the sign-in step."""

    def __init__(self, run_dir, ctx, salt: str):
        from shared import pipeline as P
        self.P, self.ctx, self.salt = P, ctx, salt
        self.paths = P.Paths(ctx.cfg.runtime_root, ctx.cfg.cases_root, run_dir)
        self.control = P.Control(self.paths)
        self.plan = P.read_plan(self.paths)
        self.wanted = [c["iid"] for c in self.plan["cases"] if c.get("needs") in ("download", "send")]
        self.parts = [p for p in ("part1", "part2") if self.plan.get("parts", {}).get(p)]
        self.rows = {c["iid"]: c for c in self.plan["cases"]}     # the BAM Report row of each instruction ID
        self.seen, self.cases, self.sub_of = set(), [], {}
        self.closed = False

    @property
    def done(self) -> bool:
        """No case will arrive any more: everything handed over was polled, or the run is stopping."""
        return self.closed or bool(self.stopping())

    def stopping(self):
        return self.control.stopped()

    def stop_reason(self) -> str:
        return "run stopped before this case was sent: " + str((self.control.stopped() or {}).get("reason", ""))

    def poll(self) -> list:
        """Cases handed over since the last call, as Case objects (their aliases registered for the logs)."""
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
            except PathError as exc:
                case.blocked = str(exc)
            self.sub_of[case.key] = m.get("sub_worktype") or ""
            out.append(case)
            self.cases.append(case)
        self.closed = closed
        return out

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
                log("WARNING", note=f"STOPPING: {stopped.get('reason', '')} - no new downloads or bundles")
            await asyncio.sleep(0.5)

    async def _resume_on_enter(self, stdin, seq: int, log) -> None:
        if await stdin.line() is not None:
            await asyncio.to_thread(self.control.resume, seq)
            log("pipeline", note="continuing after your Enter")

    def write_results(self, results: dict) -> None:
        """This run's outcome per instruction ID, for the coordinator's daily report."""
        by_key = {c.key: c for c in self.cases}
        out = {by_key[key].id: {"state": state, "reason": reason}
               for key, (state, reason) in results.items() if key in by_key}
        self.P.write_json(self.paths.sub("status") / "part3-results.json", out)


# --------------------------------------------------------------------------------------------
# Put the shared pieces together for Setup and Check, and show the user a useful outcome.
# 10. COMMANDS
# --------------------------------------------------------------------------------------------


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


# Check that settings, folders and browser tools are ready for a run.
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
    print("\nAll checks passed." if ok else "\nSome checks failed.")
    return 0 if ok else 1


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

    async def line(self):
        """Next typed line; None when there is no terminal input (redirected/closed)."""
        if self.eof and self.q.empty():
            return None
        return await self.q.get()


# Choose the shared command requested by the launcher and report problems in the console.
def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    p = argparse.ArgumentParser(description="Daily review settings: setup and check (the runs start from Run.cmd).")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("setup", help="paste/edit your paths and options")
    sub.add_parser("check", help="validate everything without sending")
    args = p.parse_args(argv)
    try:
        if args.command == "setup" and environment() == "live":
            return names_setup_command()
        if args.command == "setup" or (args.command is None and not config_path().exists()):
            return setup_command()
        if args.command == "check":
            return check_command(args)
        p.print_help()
        return 2
    except StorageError as exc:
        print(f"STORAGE PROBLEM: {exc}. Nothing was written elsewhere.")
        return 3
    except PersistenceError as exc:
        print(f"STATE COULD NOT BE SAVED: {exc}.")
        return 3
    except SenderError as exc:
        print(f"ERROR: {exc}")
        return 2
    except KeyboardInterrupt:
        print("Aborted.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
