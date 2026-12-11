<!-- Use this guide to find the app screen for a job and trace what it asks the review program to do. -->
# CCLA AI - Statics Daily Oversight (the UI)

A window for the same pipeline as the menu. **`Run.cmd ui`** starts `ui/server.py` (stdlib only, the embedded Python,
this computer only: `127.0.0.1:8765`) and opens it in the browser. Keep that console window open while you use it.

| Screen | What it does | Same as |
|---|---|---|
| Overview | Live diagram of the connected systems + the latest run's documents map (customers Mission Control is working on first) | - |
| New run | Choose or drop a BAM or BAMInstances `.xlsx` report, then choose what to run, which cases, and whether to rerun completed cases | menu 1-4 |
| Live run | Flow with counters, case cards (in progress / complete / held + why), activity, console, hold-to-stop | the run's console |
| Mission Control | A prepared run's bundles biggest first; tick and send (2 Mission Control runs at most at once); results red / yellow / green with a details sheet | menu 5 |
| Documents map | One customer's instructions and documents on a timeline, with filters, previews and live Mission Control status. **Open the full map** expands the same timeline to fill the window | `document_map.json` + `plan.json` + the run's Mission Control files |
| Daily report | Saved Excel workbooks starting with "Mission Control", newest first, with Open in Excel and Download | `CASES_ROOT` |
| Clear all | Preview generated output and type CLEAN to remove it | menu 8 |

**How it drives the pipeline.** It starts `orchestrator/run_pipeline.py run --mode ... --report ... --scope ... --again
... [--send-too yes|no]` and `3_mission_control/mission_control.py send --run <run> --groups <ids>` with
`DAILY_REVIEW_UI=1`: their lines arrive at once, and every question they ask (press Enter after signing in, a refused
token ...) appears as a card whose answer goes to their stdin. Progress comes from the files described in
`shared/pipeline.py`. Hold **Hold to stop** on Live run, Mission Control, or a question card. The app waits for the
current safe step to finish and then releases the job slot. A bundle already accepted by Mission Control continues
there. Its run ID is kept so a later send for that run can collect the result without sending it again.
Setup and Check stay in the console (menu 6-7). **Run them all again** archives earlier files by default. To
permanently delete the files this rerun replaces, select the deletion option and type `DELETE` before starting.

**Mission Control states, the same on every screen.** Not sent (grey) · Waiting (light blue) · In Mission Control
(dark blue, a light running round its edge + a clock) · Pass / Review / Fail (green / amber / red; each instruction
also gets its own colour from the result) · Not finished / Check in Mission Control (amber). A bundle sent more than
50 minutes ago with no result, and no send running, shows "Not finished" (never a clock counting for ever). The state
is read from the files, so a send started from menu 5 in the console shows too.

**In Mission Control now** (2026-12-04). A bundle counts as "In Mission Control" from the moment the sender opens it
(its `live\<groupId>.json`, see `3_mission_control/README.md`), not only once the review is sent: on the backup route
the user sees every file being converted first. The card shows, built for big bundles: one overview bar (a segment per
call), one line of counts ("Converting file 11 of 24 · 9 converted · 1 with a problem"), the call running now with its
own bar, every problem, the next 3 waiting; finished calls fold into one line (**Show all** lists every call). The
**Instructions** tab shows each instruction (by account number) with its own bar: its files ready, then its review.
Mission Control gives no percentage, so a running call's bar fills with time used (fast at first, slowing towards its
limit: 15 min a file, 45 min a review) and is only full when it has finished. A send of several bundles adds a strip
on the Mission Control screen: "Bundle 3 of 8 in this send", a segment per bundle in sending order, and "Up next".

**Cursor and motion** (2026-12-10). With a mouse, the app draws its own cursor instead of the arrow: a navy dot (the
pointer itself, no delay) inside a ring that trails it on a spring. Over a button the ring grows a little (it never
fills or covers the button: user, 2026-12-10) and small buttons lean a little towards the mouse; over a text field the dot becomes a text bar; cards light up
where the mouse is. A click keeps the ring measuring for a moment, so it follows a button that moved. Touch screens
keep the normal behaviour; "reduce motion" in Windows keeps the cursor but drops the trailing and leaning
(`components/Pointer.tsx`). Scrolling a long screen shows a small title bar with **Back to top**. *Locally verified*.

**Modules.** The side bar groups screens by module: **AI Statics Review** (the screens above) and **Population**,
which works without running the review (and without its setup).

**The assistant (System 1 side bar)** (2026-12-11, user): starts with the app (`Run.cmd ui` opens the app, and the System 1 / System 2 tabs that are not open yet, in the systems Edge) and is kept running while the app is open (`server.keep_qc_bar`; it steps aside during a review run). It shows on every page starting like `system1_url`: the CCLA × FNZ intro once per tab, your name (asked once, per Windows user, editable), then **Extract all cases** (the user's bookmarklet in short steps, `qc_extract.js`: each extraction replaces its category, a new day starts empty; Explore queues fills its paste boxes from it), **All good Repo / All good Purchase** (the userscripts unchanged, `qc_allgood.js`; their alerts show in the bar), the dealing list (views QC Dealing / All dealing / Linked to statics, type chips, search, instruction ID with Copy), **Assign to me** (cases move to My cases and their System 2 snapshots run in the background; signed out = they wait), **Fill capture** (Customer ID from the snapshot's account summary `Company Details`, Instrument + Account Code from its `Account header` - System 2 only; several funds = soft warning, the first is used), **Case ended** (into today's table Account Number / Worktype / Completed / Referred = No / Status = End; **Copy new** copies the rows not copied yet as Excel rows, **Copy all today**). A `«System 2 sign in needed»` warning shows when the check 10 s after the start (then every minute) finds you signed out. The panel talks to `qc_bar.py` through console.debug lines and answers called into the page (the purple pointer's channel: a Playwright binding never reaches a tab the bar did not open). **New versions** (2026-12-11): after a git pull the running assistant sees its own code changed and restarts itself (never in the middle of an Extract / Assign / Prepare or a System 2 run); the app starts it again within 5 s and the new panel replaces the old one on every open System 1 tab - keep Edge open and just reload the page. The logo intro plays the first time in a tab, on every reload and on a new version; the name is asked only when none is stored. Everything is kept per Windows user (`RUNTIME_ROOT\qc-bar\<user>`, and the Edge profile `profile-systems-<port>-<user>`). *Locally verified* with fake pages and fake Part 2; *Proposed* on the real System 1 / System 2. **All good Transfer** = All good Repo's logic (a Transfer has the same questions). **Prepare all instructions** (TESTING, 2026-12-11, `orchestrator/qc_prepare.py`): for each of your cases not prepared yet, in the System 1 tab - Part 1's own steps to find it in My Inbox, check its Overview and download its Received Documents + Audit Trail (into `qc-bar\<user>\prepared`, temporary: deleted when the case is ended or the app closes; later for a new Mission Control workflow), (every section is opened by its LABEL in the sidebar - positions change from case to case: a dealing case always has Overview, Documents, Multiple and Duplicates, Notes and History, and sometimes Capture, so Part 1's position 4 for History can be Capture), then **Multiple And Duplicates** only when its sidebar entry shows the "Has Warnings" icon ("No Duplicate Instructions Available" or "None found since last check" = **PROCEED** is clicked; otherwise the case is marked *check by hand* and the rest goes on; warnings on other sections are only noted), then Capture if the case has it (Fill capture with its System 2 values, `qc_fill.js`), Checklists > Open All > (waits until any of MANUAL / AUTOMATED / ADHOC / BUSINESS / Details shows outside the sidebar: All good started earlier makes System 1 throw an error page and go back to My Inbox; a case already open on the questions skips Open All) > All good (its messages are also heard as console lines, so a result survives Repo's own Back; no result = not ticked, run again on the retry) Repo (Repurchase, Transfer) or Purchase, back on the checklists view = done, then the CCLA logo to My Inbox and the next case. Every finished step (documents, audit trail, PROCEED, Capture, All good) is ticked on the case (`steps` in mine.json): a retry or a later Prepare skips it (downloads count only while their folder is still on S:). The step-by-step progress goes only into the report on S: (`logs\qc-bar-report-*.txt`); the side bar's footer shows only a lost link or a System 2 pause needing Continue. One more try per case, then the next; every step finds the tab again when System 1 rebuilds it, but an All good run is never started twice. Each case shows Prepared / its problem; **Stop preparing** cuts the current step short at once (an All good script already running in System 1 finishes there by itself; nothing follows it). Both find a case by its instruction ID and click the View of the result card that shows THAT ID (never an older result still on screen - Part 1's fixed 1.5 s + only View opened the wrong case after Assign to me), then check Overview: only the Instruction ID must match (unique; a dealing case's Overview may not show the other details) - read on any section, else Overview is clicked in the sidebar; a match goes on at once, another ID stops the case at once. **Assign to me** (2026-12-11) opens each ticked instruction, Overview, clicks **Take ownership** - never **Steal** (another processor owns it: you are warned and it is skipped) - and only then the case joins My cases; the bar then shows only your cases (**Queue | My cases** switch). Extracted cases with Assigned to = @me join My cases at once. **Unassign** takes a case out of My cases (System 1 unchanged). Under Extract: the queue's Statics and dealing totals. A case that opens straight on its checklist questions (no sidebar) gets All good there at once when not done yet, then System 1's Back to its sections; the sections still showing a warning are read at the END of each case (finished sections clear their own). Prepare all instructions switches to My cases showing only the cases being prepared. The assistant writes an alive signal every 3 s and the app never starts a second one while its own runs (a slow tab check used to make it start a second assistant that took over - the 'disconnects'); the panel shows the link as lost only after 30 s without an answer. After the checklist headings show, All good waits 1.5 s more for the questions (`QUESTIONS_WAIT`). **Prepare again** (testing) on a prepared / failed case clears its ticks: the next Prepare all instructions runs every step again. **AI review (Mission Control)** switch (TESTING, OFF at every start, `orchestrator/qc_mission.py`): ON = each prepared **Repurchase** (the only type with an AI reviewer for now) goes, right after it is prepared and at most 2 at once, as ONE instruction per bundle: every Received Document + the Audit Trail through Flow 1 (the converter, the statics' verified converted cache shared), then the converted text + its Received Documents table (`_Documents Table.json`, written by Prepare: origin by the 2-minute rule against Extract's Creation Date) + its whole System 2 snapshot to the new Settings address **Repurchase reviewer** (`mission_control_dealing_review_url`). One automatic retry a minute after a failure; sent-without-a-final-answer is never resent by itself. The reviewer's final answer shows on the case card (text until its output structure is confirmed) and is kept in `qc-bar\<user>\mission-control\results\`. On My Inbox the bar starts under System 1's fixed top header (logo, My Inbox, instruction search, notifications, profile stay usable; measured on the page every 1.5 s); inside an instruction it keeps its full height. The purple pointer (Part 1's) draws every click while Extract, Assign or Prepare runs; it is hidden while fields are filled and the All good scripts run.

**One environment** (2026-12-11, user): every module in every folder, the same settings (the Settings screen). The AI Statics Review module carries a small **Testing** label (its card and its top bar). There is one branch, `live` (2026-12-11): `git pull` in the folder on S: (a checkout of it) brings everything.

**Explore the BAM report** (Population, 2026-12-10). Drop the BAM report (.xlsx; read in memory, never saved: every
row, any Process Status; dealing = Worktype REPURCHASE / PURCHASE / TRANSFER, the rest static), or paste the two
FrontEnd reports as comma-separated text: **All Statics** (gives the statics) and the QC Dealing report pasted once
per type into **Repurchases**, **Purchases**, **Transfers** (any of them may be left empty; together they give the
dealing, Type REPURCHASE / PURCHASE / TRANSFER); rows with a blank Stage or Stage "Static" are dropped. **All cases** (the first view, 2026-12-11): every static and
dealing case in one table - Assigned to, Stage, Type, Account number, Client number, Sub WorkType,
Instruction ID - sortable by any column. Colours: a case whose Client Number has both a static and a dealing case =
soft red row; `ROLE:QCOfficer` = violet "QC Officer"; an Account Number starting with "PS" = navy "PSDF"; a Client
Number with 2+ cases = its own soft colour. Filters combine (PSDF / linked / same client / static or dealing / QC
Officer, plus Stage, Type, Sub WorkType and a search); Copy all / Download Excel take the filtered rows. It opens on the **QC Dealing** view (Case = Dealing, Static + dealing = Not linked, Assigned = QC Officer; **All cases** clears it) on a cream filter bar. PSDF = the account cell in navy; **Fund type** (from Fund Name / Fund): Deposit = CBF Church of England Deposit, COIF Charities Deposit, Public Sector Deposit Fund; every other CCLA fund (Investment, Global Equity, Property, Short Duration Bond, Multi-Asset ...) = Investment, soft yellow; a name that fits neither stays blank. **System 1 side bar** (test and live, 2026-12-11; route `qc-bar/` in LIVE_ROUTES): **Show in System 1 side bar** saves the QC Dealing list (`RUNTIME_ROOT\qc-bar\queue.json`) and starts `orchestrator/qc_bar.py`, which joins (or opens) the systems Edge and draws a retractable panel (`orchestrator/qc_bar.js`, its own closed shadow root; it never reads or clicks System 1) on every System 1 tab. Tick cases, **Run System 2**: a normal Part 2 run (`system2_snapshots.py`, its own run folder, sign-in check first, an expired sign-in shows Continue) for their accounts; the panel says "Completed - X of Y account snapshots ready". Starting a review run stops the bar (it writes `qc-bar\stop`). **When the bar does not show** (2026-12-11): the line beside the button says what the bar sees (starting / no System 1 tab in the systems Edge window / showing on X of Y System 1 tabs / stopped + why). The bar only exists in the **systems Edge** window (the one the tool opens), never in another Edge window. Every 3 s it looks at every tab and draws the panel again where it is missing (a tab opened before it, a page that redrew itself, System 1 inside a frame of another page: the panel then goes on that page). It builds itself element by element: the first version used innerHTML, which pages with Trusted Types refuse (proven locally: no panel, no message). The redacted report for Copilot is `RUNTIME_ROOT\logs\qc-bar-report-<time>.txt` (hosts as "host A/B", no address, ID or path). Where it shows: every page whose address starts like `system1_url` (up to its last "/"). It survives reloads, navigation and a lost page context (redrawn on every page load, like the purple pointer; a page caught mid-reload is looked at again) and the systems Edge being closed or restarted (it joins it again as soon as it is open). The table itself is a much lighter cream than the filter bar; the side bar stays black. **One Edge for everything** (user, 2026-12-11): the app, System 1, System 2, the side bar and the review runs use the systems Edge on the port in Settings (`systems_cdp_port`, e.g. 9224). When that port is not open it is opened - `Run.cmd ui` opens the app there too - with its own remembered profile in RUNTIME_ROOT (sign in once; port 9223 keeps the AI review's `profile-systems`, another port gets `profile-systems-<port>`): a separate profile is what lets it open next to your normal Edge. Only one side bar runs at a time (`qc-bar\owner`: a newer one takes over). Panel rows: account number + Amount, then "Customer number - Customer name" and Deposit / Investment, the dealing Type on the right; your System 1 / System 2 names everywhere it speaks to you. *Proposed* until a VDI run: whether this Edge allows debugging on your own profile (if not, the side bar says so).

**Settings screen** (test and live, 2026-12-11): every setting the console setup asks, in its 5 steps (folders and programs, System 1, System 2, Mission Control, speed and screen), edited and saved here (`GET settings`, `POST settings/form`). Saving checks the answers like setup and refuses only a NEW problem; problems already there are listed at the top and never block. A secret is never sent to the page (empty = keep it). Dropping a whole sender_config.json still works at the bottom. A request the running server does not know now says "close the Run.cmd window and start it again" instead of "not found" (a page newer than its server after a git pull). *Locally verified* (fake Part 2 + a panel preview); *Proposed* on the real System 1 / System 2 until a VDI run. **Dealing related to
statics** = every dealing case whose Client Number also has a static case (any Sub WorkType), one block per client.
**Link map** = static Sub WorkTypes -> clients -> dealing Types; click a box to follow it and get that selection's own
list. **Copy all** (a table with grid lines for Teams / Outlook, columns for Excel) / **Download Excel** export the list shown (a selection
exports only itself; a dealing Type only its cases): every column of the report + "Linked static Sub WorkTypes".
Each client's table has its own **Copy**. Code: `web/components/explore/`, `web/lib/explore.ts` (self-check
`web/tests/explore.check.ts`, run by `tests/test_ui.py` when Node is installed). *Locally verified* (synthetic data).

**Side bar.** The button beside the logos compresses it to its icons (names on hover, live dots kept); the choice is
remembered on this computer.

**One window per port.** A second `Run.cmd ui` takes the next free port (8766 ...) instead of sharing 8765 with the
first (Windows allowed that by default, and the browser then talked to whichever answered).

**Safety.** Loopback only; another host name is refused; every POST needs the `X-CCLA` header. Uploads: `.xlsx` only,
into the BAM Reports folder, never over an existing file.

**Rebuilding the page** (laptop only, needs Node): `bash ui/web/build.sh <folder outside OneDrive>` builds `ui/web`
into `ui/static`, which is committed - the VDI needs no Node. `ui/web` is Next.js + Tailwind + framer-motion.

**Documents timeline.** Choose one customer by name, number or account and filter by Sub Worktype, received date
or voided status. The timeline places instructions in Sub Worktype rows and groups records within 15 minutes of
the first time in each column on the same date. Voided BAM rows appear as dashed cards without documents. Lines
show which instructions share each document. Click an instruction to focus on it, or Ctrl, Command or Shift-click
to select several and then choose **Focus instructions**.

Click a document to preview the saved PDF, supported image or plain text beside the timeline. The preview lists
the selected customer's instructions that share the document and its likely origin. For formats such as Outlook
`.msg`, and for files that are missing or too large, the preview directs you to System 1.

*Locally verified* (synthetic data, a stand-in run, `tests/test_ui.py`); *Proposed* until a VDI run: the real
pipeline's prompts as cards, the stop from the UI, Edge opening the page.

## Editable files and the copy that runs in the VDI

**ui/web/package.json** lists the tools and build commands for the editable app. **ui/web/tsconfig.json** sets the rules for checking its source. These files are read by the build tools, so their explanations live here. **next.config.mjs** selects how the finished site is packaged, **postcss.config.mjs** prepares the styling, and **build.sh** puts the finished files into **ui/static/**.

The following files in **ui/static/** are created together when the app is built. They are the copy **ui/server.py** serves.

| Finished file or set of files | What it contributes |
|---|---|
| **index.html** | The first page the browser opens. |
| **404.html**, **_not-found.html** | Page layouts the build creates for missing addresses. |
| **index.txt**, **_not-found.txt** | Saved page information the browser can use while moving between views. |
| **__next.__PAGE__.txt**, **__next._full.txt**, **__next._head.txt**, **__next._index.txt**, **__next._tree.txt** | Pieces of the saved opening page. The names identify the page content, full response, browser information, index page and layout structure. |
| **_not-found/__next._full.txt**, **_not-found/__next._head.txt**, **_not-found/__next._index.txt**, **_not-found/__next._not-found.txt**, **_not-found/__next._not-found/__PAGE__.txt**, **_not-found/__next._tree.txt** | The saved information for the missing-page view, split into pieces the browser can load. |
| **_next/static/.../_buildManifest.js**, **_clientMiddlewareManifest.json**, **_ssgManifest.js** | Lists the build uses to track the files and pages that are available and any browser-side request rules. |
| **_next/static/chunks/*.js** | The browser instructions for opening and running the screens. One of these files starts the others. The build gives them filenames based on their contents. |
| **_next/static/chunks/*.css** | The finished appearance rules, including which font files the browser should load. |
| **_next/static/media/*.woff2** | The bundled fonts so the VDI can display them without fetching them from the internet. |
| **brand/ccla.svg**, **brand/fnz.svg**, **brand/icon.svg** | The served copies of the two logos and the app icon. Their editable originals are under **ui/web/public/brand/**. |
