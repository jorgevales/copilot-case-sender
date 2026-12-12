"""PREPARE ALL INSTRUCTIONS (a test automation, user 2026-12-11) - the assistant's main button.

For each of your cases not prepared yet, in the System 1 tab, one case at a time, the way Part 1 drives System 1:
  1. find it in My Inbox (search its instruction ID, click its one View) and check its Overview   - Part 1's own steps
  2. Documents: download every Received Document; History: download the Audit Trail             - Part 1's own steps
     (into a folder on S:, kept until the case is ended or unassigned; later they will go to a new
     Mission Control workflow)
  2b. Multiple And Duplicates, only when its sidebar entry shows the "Has Warnings" icon: PROCEED when it says no
     duplicates, else the case is marked for a person
  3. Capture (only when the case has that section): Fill capture with its System 2 snapshot values
  4. Checklists: wait for it, press Open All, wait for the tabs and questions to load (All good started earlier = error page)
  5. All good Repo (Repurchase and Transfer - the same questions) or All good Purchase; they end back on the
     checklists view (Open All) = checklists done
  6. the CCLA logo back to My Inbox (Part 1's return_to_my_inbox), then the next case.
System 1 rebuilds its page as it moves: every step finds the tab again (Part 1's live) and a step whose page went away
is done once more - except the All good run itself, which is never started twice.
Every finished step is ticked on the case: a retry skips it.
"""
from __future__ import annotations

import asyncio
import json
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
# alert comes back as [{text, ok}] - and each one is also sent as a console line at once, so it is not lost when the
# script's own Back (Repo) reloads the page before the answer comes back
SAID = "__ccla_allgood__:"
RUN_ALL_GOOD = ("async ([kind, plan]) => {\n" + ALLGOOD_JS + "\nconst said = []; const trigger = document.createElement('button');"
                " trigger.textContent = 'All good'; await ALL_GOOD[kind](trigger, (text, ok) => { said.push({ text, ok: !!ok });"
                " try { console.debug('" + SAID + "' + JSON.stringify({ text, ok: !!ok })) } catch {} });"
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


# My Inbox after a search: the visible View whose result card shows THIS instruction ID (Part 1 clicks the only View
# after a fixed 1.5 s - fine for the AI review, but here My Inbox can still show the previous search's single result,
# e.g. right after Assign to me, and that View would open the wrong instruction).  A card = the nearest block around a
# View holding exactly one "Instruction ID:".
# The ID shows only once a result's "Show more" is open: every visible Show more is clicked at once (a press, no
# pointer move - the pointer just taps where it is) before the cards are read.
MATCH_VIEW_JS = ("(iid)=>{" + _VISIBLE + "const want=clean(iid);"
                 "const more=[...document.querySelectorAll('button,a,[role=button]')].filter(e=>visible(e)&&clean(e.innerText||e.textContent)==='show more');"
                 "if(more.length){try{window.__studio_visual_cursor_v1__?.tap?.()}catch{}}"
                 "more.forEach(e=>{try{['mousedown','mouseup','click'].forEach(t=>e.dispatchEvent(new MouseEvent(t,{bubbles:true})))}catch{try{e.click()}catch{}}});"
                 "const views=[...document.querySelectorAll('button,a,[role=button]')].filter(e=>visible(e)&&clean(e.innerText||e.value||e.textContent)==='view');"
                 "document.querySelectorAll('[data-s4view]').forEach(e=>e.removeAttribute('data-s4view'));const hits=[];"
                 "for(const v of views){let n=v,card='';for(let i=0;i<14&&n&&n!==document.body;i++,n=n.parentElement){const t=clean(n.innerText||'');"
                 "const k=(t.match(/instruction id:/g)||[]).length;if(k>1)break;if(k===1){card=t;break}}if(card&&card.includes(want))hits.push(v)}"
                 "if(hits.length===1)hits[0].setAttribute('data-s4view','1');"
                 "return {hits:hits.length,views:views.length,empty:/your inbox is empty|there are no tasks available/.test(clean(document.body.innerText))}}")
CLICK_VIEW_JS = ("()=>{const e=document.querySelector('[data-s4view=\"1\"]');if(!e)return false;"   # at once: the pointer glides there meanwhile
                 "try{window.__studio_visual_cursor_v1__?.previewElement(e)}catch{};e.click();return true}")


INSTRUCTION_OPEN_JS = "()=>{" + _VISIBLE + "return visible(document.querySelector('#aua-hub-sidebar-sections'))}"


ON_CHECKLISTS = "the checklists"
QUESTIONS_WAIT = 1.5                                # after the checklist headings show, before All good starts
# System 1's Back on the checklists view (the All good Repo script's own buttons first, then a visible "Back")
CLICK_BACK_JS = ("async ()=>{" + _VISIBLE + "let e=null;for(const s of ['button[data-testing-id=\"process-action-back\"]','button[aria-label=\"Back\"]',"
                 "'button[title=\"Back\"]','button[data-fnz-studio-ui-location*=\"back\"]']){e=[...document.querySelectorAll(s)].find(x=>!x.disabled&&visible(x));if(e)break}"
                 "if(!e)e=[...document.querySelectorAll('button,a,[role=button]')].find(x=>visible(x)&&!x.disabled&&clean(x.innerText||x.textContent)==='back');"
                 "if(!e)return false;" + PREVIEW + "e.click();return true}")


class WrongCase(Exception):
    """System 1 shows another instruction / account than the one asked for: nothing is done inside it."""


async def open_case(context, page, iid: str, say, seconds: float = 20) -> tuple:
    """My Inbox: search the instruction ID (Part 1's search field) and click the View of the card that shows that ID -
    never an older result still on screen.  -> (page, the section it opened on)."""
    say("finding it in My Inbox")
    page = await S1.open_or_recover_inbox(context, page)
    page = await S1.ensure_clean_inbox_search(page, timeout=30)
    field = page.locator('[data-bulk-search="1"]')
    await field.fill(iid)
    if await field.input_value() != iid:
        raise RuntimeError("the instruction ID was not written into the My Inbox search")
    await field.press("Enter")
    start, state = time.monotonic(), {}
    while True:
        page, state = await step(context, page, MATCH_VIEW_JS, iid, 5)
        if (state or {}).get("hits") == 1:
            break
        waited = time.monotonic() - start
        if (state or {}).get("empty") and waited > 3:        # the label must last a moment (it flickers while loading)
            raise WrongCase("not in My Inbox with the filters on now (My Inbox said it is empty for this ID)")
        if waited > seconds:
            raise WrongCase(f"My Inbox did not show this instruction ({(state or {}).get('views', 0)} other result(s) on screen)")
        await asyncio.sleep(0.1)
    page, _ = await step(context, page, CLICK_VIEW_JS)
    end = time.monotonic() + 30
    while time.monotonic() < end:                # the instruction's page, open on ANY of its sections: its sidebar is
        page = await S1.live(context, page)      # there (Part 1's section test knows only four of them)
        try:
            page, has_sidebar = await step(context, page, INSTRUCTION_OPEN_JS, None, 5)
            opened = await S1.detect_open_section(page) if has_sidebar else ""
            on_questions = False if has_sidebar else (await step(context, page, QUESTIONS_JS, None, 5))[1]
        except Exception:
            has_sidebar, opened, on_questions = False, "", False
        if has_sidebar:
            return page, opened or "another section"
        if on_questions:                         # straight into the checklist questions: no sidebar until Back
            return page, ON_CHECKLISTS
        await asyncio.sleep(0.15)
    raise TimeoutError("the instruction did not open within 30 s after View")


# Overview in the sidebar by its label (positions change from case to case: dealing cases always have Overview,
# Documents, Multiple and Duplicates, Notes and History, and sometimes Capture), its id only as a fallback - without waiting for Part 1's page
# test (it looks for Customer Details / Client Name, which a dealing case's Overview may not show)
CLICK_OVERVIEW_JS = ("async ()=>{" + _VISIBLE + "const c=[...document.querySelectorAll('#aua-hub-sidebar-sections span,#aua-hub-sidebar-sections a,"
                     "#aua-hub-sidebar-sections button,#aua-hub-sidebar-sections [role=button]')].filter(visible);"
                     "const e=c.find(x=>clean(x.innerText||x.textContent)==='overview')||document.getElementById('sectionTitle1');if(!e)return false;"
                     "const t=e.closest('[onclick],a,button,[role=button]')||e;try{await window.__studio_visual_cursor_v1__?.previewElement(t)}catch{};t.click();return true}")


async def verify(context, page, case: dict, opened: str, say, seconds: float = 20):
    """The case may open on any section.  Overview: the Instruction ID it shows must be the one asked for - it is unique, nothing else is needed (user,
    2026-12-11; a dealing case's Overview may not show the other details).  Read with Part 1's own reader; when it is
    not on screen, Overview is clicked in the sidebar (again every 1.5 s) and read again.  Decided the moment the ID can
    be read: a match goes on at once, another ID stops the case at once.  -> (page, details)."""
    say("checking Overview")
    want, end, clicked = case["id"].casefold(), time.monotonic() + seconds, 0.0
    while time.monotonic() < end:
        page = await S1.live(context, page)
        try:
            meta = await S1.identity(page)
        except Exception:
            meta = {}
        shown = (meta.get("instructionId") or "").casefold()
        if shown:
            if shown != want:
                raise WrongCase("the wrong instruction opened (Overview shows another Instruction ID) - nothing was done in it")
            return page, meta
        if time.monotonic() - clicked >= 1.5:
            try:
                page, _ = await step(context, page, CLICK_OVERVIEW_JS, None, 5)
            except Exception:
                pass
            clicked = time.monotonic()
        await asyncio.sleep(0.15)
    raise TimeoutError(f"Overview's Instruction ID could not be read within {seconds:.0f} s")

class Stopped(Exception):
    """You pressed Stop preparing: the case is left as it is (no retry)."""


async def pointer(context, page, hide: bool):
    """The pointer shows the tool's clicks; it is hidden while fields are filled and the All good scripts run."""
    try:
        return (await step(context, page, POINTER_JS, hide, 5))[0]
    except Exception:
        return page
# Documents / History open = the page text Part 1's detect_open_section looks for, outside the sidebar.  They are opened
# by their LABEL: Part 1's section() tries the element id first (History = sectionTitle4), and in a dealing case the
# sidebar has more sections, so that id is Capture (user, 2026-12-11: it kept clicking Capture).
_OUTSIDE = ("const sb=document.querySelector('#aua-hub-sidebar-sections');const out=[...document.querySelectorAll('main,[role=main],"
            "[class*=HubMainContainer],[class*=ContentNextToSidebar]')].filter(e=>!sb||!sb.contains(e)).map(e=>e.innerText||e.textContent||'').join(' ');")
DOCUMENTS_OPEN_JS = "()=>{" + _OUTSIDE + "return /Received Documents|Document Name/.test(out)}"
HISTORY_OPEN_JS = "()=>{" + _OUTSIDE + "return /Audit Trail|Audit Trial|Download Audit Trail|View Process/.test(out)}"
# After Open All: any of the words MANUAL, AUTOMATED, ADHOC, BUSINESS or Details shows (outside the sidebar) = the
# checklists are there and All good runs (user, 2026-12-11: started before them, System 1 throws an error page)
CHECKLISTS_READY_JS = ("()=>{" + _VISIBLE + "const sb=document.querySelector('#aua-hub-sidebar-sections');"
                       "const words=['manual','automated','adhoc','business','details'];"
                       "return [...document.querySelectorAll('body *')].some(e=>!(sb&&sb.contains(e))&&visible(e)&&("
                       "(e.getAttribute('role')==='tab'&&words.includes(clean(e.getAttribute('title'))))||(!e.children.length&&words.includes(clean(e.textContent)))))}")
# the checklist questions themselves (the All good scripts' own selector): a case can open straight on them
QUESTIONS_JS = ("()=>{" + _VISIBLE + "return [...document.querySelectorAll('section[data-fnz-studio-rendered-behavior=\"SUMMARY\"]')].some(visible)}")
CHECKLISTS_ENTRY_JS = "()=>(" + OPEN_ALL_JS + ")()||(" + QUESTIONS_JS + ")()"

# The sidebar's "Has Warnings" icons -> the labels of the sections that show one (an entry = the nearest block around
# its label holding no other section's label)
_SIDEBAR_LABELS = ("const sb=document.querySelector('#aua-hub-sidebar-sections');const labels=sb?[...sb.querySelectorAll('span,a,button,[role=button]')]"
                   ".filter(e=>visible(e)&&!e.children.length&&/[a-z]{3}/.test(clean(e.textContent))):[];")
WARNINGS_JS = ("()=>{" + _VISIBLE + _SIDEBAR_LABELS + "const out=[];for(const l of labels){let n=l;for(let i=0;i<8&&n&&n!==sb;i++,n=n.parentElement){"
               "if(labels.some(o=>o!==l&&n.contains(o)&&clean(o.textContent)!==clean(l.textContent)))break;"
               "if(n.querySelector('[title=\"Has Warnings\"],[class*=\"statusWarning\"]')){out.push(l.textContent.trim());break}}}return [...new Set(out)]}")
MD = "Multiple And Duplicates"
# its page: the section's title outside the sidebar
MD_OPEN_JS = ("()=>{" + _VISIBLE + "const sb=document.querySelector('#aua-hub-sidebar-sections');return [...document.querySelectorAll('h1,h2,h3,h4,h5,span,div,label')]"
              ".some(e=>!e.children.length&&!(sb&&sb.contains(e))&&clean(e.textContent)==='multiple and duplicates'&&visible(e))}")
MD_CLEAR_JS = ("()=>{const t=(document.body.innerText||'').replace(/\\s+/g,' ').toLowerCase();"
               "return t.includes('no duplicate instructions available')||t.includes('none found since last check')}")
_PROCEED = ("const sb=document.querySelector('#aua-hub-sidebar-sections');const e=[...document.querySelectorAll('button,a,[role=button]')]"
            ".find(x=>visible(x)&&!(sb&&sb.contains(x))&&clean(x.innerText||x.textContent)==='proceed');")
PROCEED_JS = "()=>{" + _VISIBLE + _PROCEED + "return !!e}"
CLICK_PROCEED_JS = "async ()=>{" + _VISIBLE + _PROCEED + "if(!e)return false;" + PREVIEW + "e.click();return true}"
CHECK = "check by hand: "                           # a note starting so = the case is marked for a person to look at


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


async def checklists_ready(context, page, seconds: float = 60):
    """Open All -> wait until one of the words MANUAL / AUTOMATED / ADHOC / BUSINESS / Details shows."""
    page, ok = await wait_until(context, page, CHECKLISTS_READY_JS, seconds)
    if not ok:
        raise TimeoutError("the checklists (MANUAL / AUTOMATED / ADHOC / BUSINESS / Details) did not show after Open All")
    await asyncio.sleep(QUESTIONS_WAIT)             # the questions come up to ~2 s after the headings (user, 2026-12-11)
    return page


async def run_all_good(context, page, kind: str, plan: dict | None = None) -> tuple:
    """Run the All good script once on the page -> (page, what it said).  Its messages are also heard as console
    lines, so a result is kept even when its own Back reloads the page before the script can answer."""
    heard = []

    def listen(msg):
        try:
            if msg.text.startswith(SAID):
                heard.append(json.loads(msg.text[len(SAID):]))
        except Exception:                           # noqa: BLE001 - never break the page's other messages
            pass
    page = await pointer(context, await S1.live(context, page), True)
    page.on("console", listen)
    said = None
    try:
        said = await asyncio.wait_for(page.evaluate(RUN_ALL_GOOD, [kind, plan]), 240)
    except Exception as exc:
        if not gone(exc):
            raise
    finally:
        try:
            page.remove_listener("console", listen)
        except Exception:                           # noqa: BLE001
            pass
        page = await pointer(context, page, False)
    return page, said if said is not None else heard


async def duplicates(context, page, say, notes: list, tick) -> object:
    """Multiple And Duplicates (only when its sidebar entry shows the warning): "No Duplicate Instructions Available"
    or "None found since last check" = click PROCEED; otherwise it is left for a person."""
    say(f"{MD}: warning shown - reading it")
    page, _ = await open_sidebar(context, page, MD, MD_OPEN_JS)
    page, clear = await wait_until(context, page, MD_CLEAR_JS, 10)
    if not clear:                                   # a real review: the page lists possible duplicates
        say(f"{MD}: 'No duplicates' not found - PROCEED not clicked, it needs your review")
        notes.append(CHECK + f"{MD}: warning remains - 'No duplicates' not found, review it")
        return page
    page, _ = await wait_until(context, page, PROCEED_JS, 10)
    page, clicked = await step(context, page, CLICK_PROCEED_JS)
    if not clicked:
        say(f"{MD}: 'No duplicates' found but PROCEED was not there")
        notes.append(CHECK + f"{MD}: PROCEED was not there - click it yourself")
        return page
    tick("duplicates")                              # clicked once: never again on a retry
    page, gone_now = await wait_until(context, page, "()=>!(" + PROCEED_JS + ")()", 15)
    if not gone_now:
        notes.append(CHECK + f"{MD}: PROCEED was clicked but is still shown")
    say(f"{MD}: no duplicates - PROCEED clicked")
    return page


async def to_sections(context, page, seconds: float = 30) -> tuple:
    """Back to the instruction's sections (its sidebar): already there = nothing; else System 1's Back is clicked (from
    the checklists view).  -> (page, the sidebar shows).  Back can also land on an error page: then False."""
    page, ok = await wait_until(context, page, INSTRUCTION_OPEN_JS, 0)
    if ok:
        return page, True
    page, clicked = await step(context, page, CLICK_BACK_JS)
    if not clicked:
        return page, False
    return await wait_until(context, page, INSTRUCTION_OPEN_JS, seconds)


async def all_good(context, page, kind: str, say, tick, plan: dict | None = None):
    """The All good script once (ticked only when it ended well); with `plan`, the AI reviewer's answers instead."""
    say("AI answers into the checklists" if plan else "All good " + ("Purchase" if kind == "purchase" else "Repo"))
    page, said = await run_all_good(context, page, kind, plan)
    if not said:
        raise RuntimeError("All good did not finish: System 1 left the page while it ran (it is run again on the retry)")
    if not all(s.get("ok") for s in said):
        raise RuntimeError("All good: " + " | ".join(s.get("text", "") for s in said)[:400])
    tick("allgood")
    return page


async def prepare_case(context, page, case: dict, folder_root: Path, say, on_tick=None) -> tuple:
    """One instruction from My Inbox to prepared and back to My Inbox -> (page, notes for you).
    Overview, Documents, History, Multiple And Duplicates (warning only), Capture, Checklists, My Inbox.  Every finished
    step is ticked in case["steps"] (and saved through on_tick): a retry skips it - never two downloads, PROCEEDs or
    All goods on one case (downloads count only while their folder is still there).
    A case that opens straight on its checklist questions (no sidebar): All good runs there at once when not done yet,
    then Back to its sections (user, 2026-12-11).  The sections still showing a warning are read at the END (finishing
    a section, e.g. its checklists, clears its warning)."""
    events, iid, notes = [], case["id"], []
    steps = case.setdefault("steps", [])
    kind = KIND.get(str(case.get("type") or "").strip().upper())

    def tick(name):
        steps.append(name)
        if on_tick:
            on_tick(list(steps))
    page, opened = await open_case(context, page, iid, say)
    if opened == ON_CHECKLISTS:
        if kind and "allgood" not in steps:     # the View's card showed THIS instruction ID
            page = await all_good(context, page, kind, say, tick)
        say("Back to the sections")
        page, back = await to_sections(context, page)
        if not back:
            raise TimeoutError("Back on the checklists did not lead to the instruction's sections (System 1 error page?)")
        opened = "another section"
    page, meta = await verify(context, page, case, opened, say)
    folder = folder_root / S1.safe(f"{iid} - {meta['accountNumber']}", max_length=140)
    if not folder.is_dir():
        steps[:] = [s for s in steps if s not in ("documents", "audit")]
    if "documents" not in steps:
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        S1.RESERVED.pop(folder, None)
        say("documents")
        page, _ = await open_sidebar(context, page, "Documents", DOCUMENTS_OPEN_JS)
        rows = await S1.download_documents(context, page, folder, events)
        # its Received Documents table (Part 1's records + origin by the 2-minute rule against the Creation Date that
        # Extract all cases read) - what Mission Control's reviewer gets beside the files
        table, found = S1.case_table(rows or [], events, case.get("created", ""))
        S1.P.write_json(folder / S1.P.DOCUMENTS_TABLE_FILE, S1.DM.table_file(
            iid, S1.P.norm_account(meta.get("accountNumber", "")), table, found, client_number=meta.get("customerNumber", ""),
            client_name=meta.get("customerName", ""), sub_worktype=str(case.get("type") or ""), created=case.get("created", "")))
        tick("documents")
    if "audit" not in steps:
        say("audit trail")
        page, _ = await open_sidebar(context, page, "History", HISTORY_OPEN_JS)
        audit = await S1.download_audit(context, page, folder, events)
        table_path = folder / S1.P.DOCUMENTS_TABLE_FILE
        saved = S1.P.read_json(table_path, {}) or {}
        if saved and isinstance(audit, tuple) and audit and audit[0]:
            S1.P.write_json(table_path, {**saved, "audit_trail": Path(audit[0]).name})
        tick("audit")
    if "duplicates" not in steps and "md-clear" not in steps:
        page, warned = await step(context, page, WARNINGS_JS, None, 5)
        if any(w.casefold() == MD.casefold() for w in (warned or [])):
            page = await duplicates(context, page, say, notes, tick)
        else:                                       # no warning icon: nothing to PROCEED (shown so in the flow)
            say(f"{MD}: no warning - PROCEED not needed")
            tick("md-clear")
    if "capture" not in steps:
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
                tick("capture")
            else:
                notes.append("Capture left for you (no System 2 values yet)")
    if "allgood" not in steps:
        say("checklists")
        page, _ = await open_sidebar(context, page, "Checklists", CHECKLISTS_ENTRY_JS)
        page, has_open_all = await step(context, page, OPEN_ALL_JS)
        if has_open_all:                            # else the questions are open already: All good runs straight away
            page, _ = await step(context, page, CLICK_OPEN_ALL_JS)
            page = await checklists_ready(context, page)
        if not kind:
            notes.append("no All good for this type - checklists left for you")
        else:
            page = await all_good(context, page, kind, say, tick)
    say("warnings left")                            # at the end: what is done has cleared its own warning
    page, back = await to_sections(context, page, 15)
    if back:
        page, warned = await step(context, page, WARNINGS_JS, None, 5)
        if warned:
            notes.append("warning on: " + ", ".join(warned))
    else:
        notes.append("warnings not read (the sections did not come back)")
    say("back to My Inbox")
    page = await S1.return_to_my_inbox(context, page, events)
    return page, "; ".join(notes)


# The All good answers (Q1-Q10, as the All good Repo script sets them): the AI's answers are compared with these
ALL_GOOD_VALUES = {1: "Yes", 2: "Yes", 3: "Yes", 4: "No", 5: "No", 6: "Not Applicable", 7: "No", 8: "Yes", 9: "No", 10: "Not Applicable"}


def ai_plan(review: dict) -> dict | None:
    """The AI reviewer's checklist answers as a plan for the All good Repo script, or None when they are the All good
    ones (nothing to change).  Q9 = Yes: the numbered referral reasons are typed under it."""
    values = {int(a["number"]): a["value"] for a in review.get("studio_answers") or []
              if str(a.get("number", "")).isdigit() and a.get("value") in ("Yes", "No", "Not Applicable")}
    if all(values.get(n, v) == v for n, v in ALL_GOOD_VALUES.items()):
        return None
    text = "\n".join(f"{r.get('number')}. {r.get('text', '')}" for r in review.get("adhoc_reasons") or []) if values.get(9) == "Yes" else ""
    return {"values": {str(n): values.get(n, v) for n, v in ALL_GOOD_VALUES.items()}, "adhocText": text}


async def fill_from_ai(context, page, case: dict, plan: dict, say):
    """Back into a prepared case to set its checklists from the AI reviewer's answers (the All good ones were set by
    Prepare), then back to My Inbox."""
    events = []
    page, opened = await open_case(context, page, case["id"], say)
    if opened != ON_CHECKLISTS:
        page, _meta = await verify(context, page, case, opened, say)
        say("checklists")
        page, _ = await open_sidebar(context, page, "Checklists", CHECKLISTS_ENTRY_JS)
        page, has_open_all = await step(context, page, OPEN_ALL_JS)
        if has_open_all:
            page, _ = await step(context, page, CLICK_OPEN_ALL_JS)
            page = await checklists_ready(context, page)
    page = await all_good(context, page, "repo", say, lambda name: None, plan)
    say("back to My Inbox")
    page, _ = await to_sections(context, page, 15)
    return await S1.return_to_my_inbox(context, page, events)


async def take_ownership(context, page, iid: str, say, account: str = "") -> tuple:
    """Assign to me in System 1: open the instruction, Overview, click "Take ownership".  "Steal" on the page = another
    processor owns it: never clicked.  -> (page, "taken" | "steal" | "none" (no button: it is yours already))."""
    events = []
    page, opened = await open_case(context, page, iid, say)
    if opened == ON_CHECKLISTS:                     # opened on its checklist questions: Back to the sections first
        page, back = await to_sections(context, page)
        if not back:
            raise TimeoutError("Back on the checklists did not lead to the instruction's sections")
        opened = "another section"
    page, _meta = await verify(context, page, {"id": iid, "account": account}, opened, say)   # never another case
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