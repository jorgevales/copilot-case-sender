"""PREPARE ALL INSTRUCTIONS (a test automation, user 2026-12-11) - the assistant's main button.

For each of your cases not prepared yet, in the System 1 tab, one case at a time, the way Part 1 drives System 1:
  1. find it in My Inbox (search its instruction ID, click its one View) and check its Overview   - Part 1's own steps
  2. Documents: download every Received Document; History: download the Audit Trail             - Part 1's own steps
     (into a temporary folder on S:, deleted when the case is ended or the app closes; later they will go to a new
     Mission Control workflow)
  3. Capture (only when the case has that section): Fill capture with its System 2 snapshot values
  4. Checklists: wait for it, press Open All, wait for the checklists
  5. All good Repo (Repurchase and Transfer - the same questions) or All good Purchase; they end back on the
     checklists view (Open All) = checklists done
  6. the CCLA logo back to My Inbox (Part 1's return_to_my_inbox), then the next case.
System 1 rebuilds its page as it moves: every step finds the tab again (Part 1's live) and a step whose page went away
is done once more - except the All good run itself, which is never started twice.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
for _p in (HERE, HERE.parent / "1_system1_documents"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import system1_documents as S1                     # noqa: E402  Part 1: My Inbox, sections, documents, audit trail

FILL_JS = (HERE / "qc_fill.js").read_text("utf-8")
ALLGOOD_JS = (HERE / "qc_allgood.js").read_text("utf-8")
# the userscripts run once on the page with an invisible stand-in for their button; what they would have shown in an
# alert comes back as [{text, ok}]
RUN_ALL_GOOD = ("async (kind) => {\n" + ALLGOOD_JS + "\nconst said = []; const trigger = document.createElement('button');"
                " trigger.textContent = 'All good'; await ALL_GOOD[kind](trigger, (text, ok) => said.push({ text, ok: !!ok }));"
                " return said\n}")
KIND = {"REPURCHASE": "repo", "TRANSFER": "repo", "PURCHASE": "purchase"}   # a Transfer has Repo's questions (user)
GONE = ("context", "navigat", "detached", "target closed")

_VISIBLE = "const visible=e=>{if(!e)return false;const s=getComputedStyle(e),r=e.getBoundingClientRect();return !!(r.width||r.height)&&s.display!=='none'&&s.visibility!=='hidden'};const clean=v=>(v??'').toString().replace(/\\s+/g,' ').trim().toLowerCase();"
# a section in System 1's left sidebar, by its label (Part 1's section() does the same for its four)
SIDEBAR_ITEM = ("(label)=>{" + _VISIBLE + "return [...document.querySelectorAll('#aua-hub-sidebar-sections span,#aua-hub-sidebar-sections a,"
                "#aua-hub-sidebar-sections button,#aua-hub-sidebar-sections [role=button]')].filter(visible).find(x=>clean(x.innerText||x.textContent)===clean(label))}")
SIDEBAR_HAS_JS = "(label)=>!!(" + SIDEBAR_ITEM + ")(label)"
SIDEBAR_CLICK_JS = ("async (label)=>{const e=(" + SIDEBAR_ITEM + ")(label);if(!e)return false;const t=e.closest('[onclick],a,button,[role=button]')||e;"
                    "try{await window.__studio_visual_cursor_v1__?.previewElement(t)}catch{};t.click();return true}")
CAPTURE_READY_JS = ("()=>{" + _VISIBLE + "return [...document.querySelectorAll('.awInfobox')].some(b=>{const l=b.querySelector('.awInfobox_header .awLabel');"
                    "return visible(b)&&l&&clean(l.textContent)==='client account number'})}")
OPEN_ALL = "[...document.querySelectorAll('button,a,[role=button]')].filter(visible).find(x=>clean(x.innerText||x.textContent)==='open all')"
OPEN_ALL_JS = "()=>{" + _VISIBLE + "return !!" + OPEN_ALL + "}"
PREVIEW = "try{await window.__studio_visual_cursor_v1__?.previewElement(e)}catch{};"   # the pointer goes where the click is
CLICK_OPEN_ALL_JS = "async ()=>{" + _VISIBLE + "const e=" + OPEN_ALL + ";if(!e)return false;" + PREVIEW + "e.click();return true}"
# Overview's ownership button: "Take ownership" is clicked; "Steal" (another processor owns it) never is
OWNER_JS = ("()=>{" + _VISIBLE + "const b=[...document.querySelectorAll('button,a,[role=button]')].filter(visible).map(x=>clean(x.innerText||x.textContent));"
            "return b.includes('take ownership')?'take':b.includes('steal')?'steal':''}")
CLICK_TAKE_JS = ("async ()=>{" + _VISIBLE + "const e=[...document.querySelectorAll('button,a,[role=button]')].filter(visible)"
                 ".find(x=>clean(x.innerText||x.textContent)==='take ownership');if(!e)return false;" + PREVIEW + "e.click();return true}")
POINTER_JS = "(hide)=>{document.querySelectorAll('[data-studio-visual-cursor]').forEach(e=>e.style.visibility=hide?'hidden':'');return true}"


class Stopped(Exception):
    """You pressed Stop preparing: the case is left as it is (no retry)."""


async def pointer(context, page, hide: bool):
    """The pointer shows the tool's clicks; it is hidden while fields are filled and the All good scripts run."""
    try:
        return (await step(context, page, POINTER_JS, hide, 5))[0]
    except Exception:
        return page
CHECKLISTS_OPEN_JS = ("()=>{" + _VISIBLE + "return [...document.querySelectorAll('section[data-fnz-studio-rendered-behavior=\"SUMMARY\"]')].some(visible)"
                      "||[...document.querySelectorAll('li[role=\"tab\"][title=\"MANUAL\"]')].some(visible)}")


def gone(exc: Exception) -> bool:
    return any(w in str(exc).lower() for w in GONE)


async def step(context, page, js, arg=None, seconds=20):
    """One short step in the System 1 tab.  The page was rebuilt (System 1 does that) = find it again and do the step
    once more (twice at most).  -> (page, result)"""
    for attempt in range(3):
        page = await S1.live(context, page)
        try:
            return page, await asyncio.wait_for(page.evaluate(js, arg), seconds)
        except Exception as exc:
            if attempt == 2 or not gone(exc):
                raise
            await asyncio.sleep(0.8)
    return page, None


async def wait_until(context, page, js, seconds, arg=None):
    end = time.monotonic() + seconds
    while True:
        try:
            page, ok = await step(context, page, js, arg, 5)
        except Exception:
            ok = False
        if ok or time.monotonic() >= end:
            return page, bool(ok)
        await asyncio.sleep(0.25)


async def open_sidebar(context, page, label, ready_js, seconds=45, optional=False):
    """Click the sidebar section `label` (again every 1.5 s) until `ready_js` says it is open.  `optional`: a case
    without that section (5 s without it in the sidebar) -> (page, False)."""
    end, clicked, missing = time.monotonic() + seconds, 0.0, time.monotonic()
    while time.monotonic() < end:
        page, ready = await wait_until(context, page, ready_js, 0)
        if ready:
            return page, True
        try:
            page, has = await step(context, page, SIDEBAR_HAS_JS, label, 5)
        except Exception:
            has = False
        if has:
            missing = time.monotonic()
            if time.monotonic() - clicked >= 1.5:
                page, _ = await step(context, page, SIDEBAR_CLICK_JS, label, 5)
                clicked = time.monotonic()
        elif optional and time.monotonic() - missing > 5:
            return page, False
        await asyncio.sleep(0.3)
    raise TimeoutError(f"the {label} section did not open within {seconds} s")


async def fill(context, page, capture: dict):
    """Fill capture in the open Capture section -> (page, problems)."""
    return await step(context, page, FILL_JS, [capture["customer"], capture["account"], capture["fund"]], 40)


async def prepare_case(context, page, case: dict, folder_root: Path, say) -> tuple:
    """One instruction from My Inbox to prepared and back to My Inbox -> (page, notes for you)."""
    events, iid, notes = [], case["id"], []
    say("finding it in My Inbox")
    page = await S1.open_or_recover_inbox(context, page)
    page, _sub, _first = await S1.search_open(context, page, iid, events)
    page, meta = await S1.verified_overview_identity(context, page, iid, events)
    folder = folder_root / S1.safe(f"{iid} - {meta['accountNumber']}", max_length=140)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    S1.RESERVED.pop(folder, None)
    say("documents")
    page = await S1.section(context, page, "Documents", events)
    await S1.download_documents(context, page, folder, events)
    say("audit trail")
    page = await S1.section(context, page, "History", events)
    await S1.download_audit(context, page, folder, events)
    say("capture")
    page, has_capture = await open_sidebar(context, page, "Capture", CAPTURE_READY_JS, optional=True)
    if has_capture:
        if case.get("capture"):
            page = await pointer(context, page, True)
            try:
                page, problems = await fill(context, page, case["capture"])
            finally:
                page = await pointer(context, page, False)
            if problems:
                raise RuntimeError("Fill capture: " + "; ".join(problems))
        else:
            notes.append("Capture left for you (no System 2 values yet)")
    say("checklists")
    page, _ = await open_sidebar(context, page, "Checklists", OPEN_ALL_JS)
    page, _ = await step(context, page, CLICK_OPEN_ALL_JS)
    page, opened = await wait_until(context, page, CHECKLISTS_OPEN_JS, 30)
    if not opened:
        raise TimeoutError("the checklists did not open after Open All")
    kind = KIND.get(str(case.get("type") or "").strip().upper())
    if not kind:
        notes.append("no All good for this type - checklists left for you")
    else:
        say("All good " + ("Purchase" if kind == "purchase" else "Repo"))
        page = await pointer(context, await S1.live(context, page), True)
        said = None
        try:                                        # started once only: never a second All good on the same case
            said = await asyncio.wait_for(page.evaluate(RUN_ALL_GOOD, kind), 240)
        except Exception as exc:
            if not gone(exc):                       # Repo's own Back moved the page: judged by the view below
                raise
        finally:
            page = await pointer(context, page, False)
        if said is not None and (not said or not all(s.get("ok") for s in said)):
            raise RuntimeError("All good: " + " | ".join(s.get("text", "") for s in said)[:400])
        page, back = await wait_until(context, page, OPEN_ALL_JS, 30)
        if not back:
            raise TimeoutError("All good ended but the checklists view (Open All) did not come back")
    say("back to My Inbox")
    page = await S1.return_to_my_inbox(context, page, events)
    return page, "; ".join(notes)


async def take_ownership(context, page, iid: str, say) -> tuple:
    """Assign to me in System 1: open the instruction, Overview, click "Take ownership".  "Steal" on the page = another
    processor owns it: never clicked.  -> (page, "taken" | "steal" | "none" (no button: it is yours already))."""
    events = []
    say("finding it in My Inbox")
    page = await S1.open_or_recover_inbox(context, page)
    page, _sub, _first = await S1.search_open(context, page, iid, events)
    say("Overview")
    page = await S1.section(context, page, "Overview", events)
    end, seen = time.monotonic() + 10, ""
    while time.monotonic() < end and not seen:      # the button comes a moment after Overview
        page, seen = await step(context, page, OWNER_JS, None, 5)
        if not seen:
            await asyncio.sleep(0.3)
    result = "steal" if seen == "steal" else "none"
    if seen == "take":
        say("Take ownership")
        page, _ = await step(context, page, CLICK_TAKE_JS)
        page, gone_now = await wait_until(context, page, "()=>{" + _VISIBLE + "return ![...document.querySelectorAll('button,a,[role=button]')].filter(visible).some(x=>clean(x.innerText||x.textContent)==='take ownership')}", 20)
        if not gone_now:
            raise TimeoutError("Take ownership was clicked but System 1 still offers it")
        result = "taken"
    say("back to My Inbox")
    page = await S1.return_to_my_inbox(context, page, events)
    return page, result