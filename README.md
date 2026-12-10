# Daily statics review — System 1 documents + System 2 snapshots + Mission Control

Three parts work **at the same time**; Mission Control (the company's review workflow) is the only reviewer (user,
2026-12-01: the Copilot sender and the Azure reviewer were removed).

| Folder | Part | What it does | Where it works |
|---|---|---|---|
| `1_system1_documents/` | **System 1** | Per case: every Received Document + the Audit Trail from System 1 | the ONE System 1 tab of the **systems Edge** (port 9223) |
| `2_system2_snapshots/` | **System 2** | All account snapshots from System 2, in bulk (usually done before case 1) | signed-in requests with the systems Edge's cookies (no tab) |
| `3_mission_control/` | **Mission Control** | Packs the run's cases into **bundles** (one customer + one Sub Worktype each), sends each one with its files to the combined flow (which converts them; a big bundle is converted first by the conversion flow), 2 runs at most at once, and reads the results back (see its README) | no browser |
| `orchestrator/` | Coordinator | The **menu**; asks for the BAM Report and the run choice, starts everything, hands complete cases over, writes the reports | no browser |
| `shared/core.py` | Core | Settings + setup + check, storage rules and write guard, redaction, the console log, the fast Playwright start on S:, the hand-over feed | — |
| `shared/pipeline.py` | Contract | The small files the parts use to work together (read its header) | — |
| `shared/bam_report.py` | BAM Report | Reads the BAM Report `.xlsx` (first sheet, headers in row 5) | — |
| `shared/run_scope.py` | Run choices | The 10 ways to choose which cases a run works on | — |
| `shared/done_log.py` | Already-done log | Every case downloaded / captured / sent, kept on S:; `Already sent log.xlsx` for you | — |
| `shared/document_map.py`, `shared/relationship_map.py` | Maps | The run's document map and relationship map (Mission Control's bundles carry their part) | — |
| `shared/xlsx_writer.py` | Excel | A small `.xlsx` writer (no extra package) | — |

All paths below are **symbolic labels** (`CASES_ROOT`, `RUNTIME_ROOT`, …): the real ones are typed once in setup and
stay in your local, git-ignored `sender_config.json`.

> **Do not do** (each one brings back an ~80 s startup delay or breaks a storage rule; see
> [Startup on the network drive](#startup-on-the-network-drive)):
> - Don't `.resolve()` / `os.path.realpath()` any path that goes to the Playwright driver (they turn `S:` into UNC).
> - Don't launch anything through `\\server\share`; start it through the mapped drive letter.
> - Don't fall back to the UNC path when the drive letter is missing: stop and say "map the drive".
> - Don't remove the `ws` add-on settings (`DRIVER_ENV`: `WS_NO_BUFFER_UTIL`, `WS_NO_UTF_8_VALIDATE`).
> - Don't change `HOME` / `USERPROFILE` / `NODE_PATH` to fix startup: they were never the cause.
> - Don't write anything to the system drive (per-user quota: "No space left on device").

<!-- Start here if the project has never run on this computer. -->
## Quick start (Windows, no admin rights)

1. Keep this whole folder together on `S:`.
2. Double-click `Run.cmd`. It asks once for `PYTHON_EXECUTABLE` (paste the path; quotes are fine) and starts `setup`
   the first time.
3. `setup` goes through **5 numbered steps** (Enter alone keeps the value in [brackets]; nothing is saved until the
   end): 1 folders and programs (`CASES_ROOT`, `PYTHON_EXECUTABLE`, `EDGE_EXECUTABLE`, `RUNTIME_ROOT`, the BAM Reports
   folder), 2 + 3 the pages the tool connects to (your original Part 1 / Part 2 scripts have each one), 4 Mission
   Control, 5 speed and screen options:
   - **System 1** (case documents): its inbox page (My Inbox), the document viewer marker (optional; without it
     documents are opened one by one, slower) and the brand control pattern(s).
   - **System 2** (account snapshots): a page that shows "logout" when signed in, the account summary page (with
     `{account}`), the party profile link text, the party links page (with `{party}`), the nine account-detail pages
     (each with `{account}`) and the customer summary page (with `{customer}`; see `2_system2_snapshots/README.md`).
   - **A name for each system** (shown on screen, in the menu and in your own `Already sent log.xlsx`; the shareable
     reports keep "System 1" / "System 2").
   - **Mission Control**: the trigger address of each of its 3 flows - **flow 3, combined** (the main one: every
     bundle goes here; empty = bundles are prepared and saved, not sent), **flow 1, conversion only** and **flow 2,
     review only** (the backup route for a bundle over the size limit or out of memory; optional) - which flow reviews
     the backup route's text (3 = combined, recommended; or 2), the size limit (default 5 MB), how to sign in
     (`token`, `key` or `none`), where the token file is (default `mission_control_tokens.txt` beside `Run.cmd`; setup never asks for a token),
     the automatic renewal values from Insomnia's Auth tab (Access Token URL = the web address where tokens are
     renewed, Client ID, Scope; optional, a token pasted there is refused) and which Sub Worktypes it reviews.

   These stay only in your local, git-ignored `sender_config.json`, so **updating the project (git pull) never
   changes them**. **No System 1 / System 2 address is written in the code.** Run setup again at any time (menu 6, or
   `Run.cmd setup`).
4. **Tokens:** put both Mission Control tokens in `mission_control_tokens.txt` beside `Run.cmd` (or the file setup points
   to; git-ignored, VDI only):
   `access_token=...` and `refresh_token=...` on two lines. Menu 1 and menu 5 read it and test the refresh at once.
5. Menu 7 / `Run.cmd check` validates everything (nothing is sent). The first run installs the pinned packages
   (`playwright`, `requests`, `beautifulsoup4`, and `pypdf` + `pillow` for Mission Control) into `RUNTIME_ROOT\deps`.

<!-- Use this section to match the numbered choices to their jobs. -->
## The menu (double-click `Run.cmd`)

```
  1  Full run - <System 1> + <System 2>, then the Mission Control bundles
  2  <System 1> only - download the case documents
  3  <System 2> only - capture the account snapshots
  4  <System 1> + <System 2> - documents and snapshots, no review
  5  Mission Control - send the bundles a full run prepared
  6  Setup          7  Check          8  Clean everything          0  Exit
```

- Systems 1 and 2 **always run in parallel** when both are in the run.
- **Full run**: each case's files are prepared the moment it is complete; once System 1 and System 2 have finished
  **every** case, the run's cases are packed into **bundles**. At the start it asks whether to **send them at the end
  of the run too** (tokens from the token file; the refresh is tested before anything is retrieved). Otherwise
  **menu 5** sends them: it lists them biggest first, you choose which, then they go with at most 2 Mission Control runs at once (a
  big bundle's files convert while the bundle before it is reviewed) - each result read back (up to 45 minutes) (coloured: red = fail, yellow = review,
  green = pass) into `CASES_ROOT\Mission Control results <run>.xlsx`. See `3_mission_control/README.md`.
- **Clean everything** (menu 8 or **Clear all** in the app): a fresh start. It lists what will go - in RUNTIME_ROOT the pipeline runs,
  downloads, snapshots, Mission Control bundles / results / logs, the already-done log, logs, reports and tmp; in
  CASES_ROOT the case folders the tool made (`<instruction ID> - <account>`), `.work`, `_Document maps`, `Mission
  Control results *.xlsx` and `Already sent log.xlsx` - and deletes them only when you type `CLEAN` (S: has no
  Recycle Bin). Your settings, the token file, the BAM Reports folder, the systems Edge profile and the installed
  tools are kept.
- **System 1 only / System 2 only**: what the other system already made is used. A case is moved into CASES_ROOT as
  soon as both halves exist; the rest is reported as **not complete yet** (not a problem). Without System 2 in the
  run, the newest snapshot of the account (any day) is used.

Every run option (except 5) then asks for:

1. **The BAM Report** (`.xlsx`). The newest file in your BAM Reports folder is offered - press Enter to use it, or
   paste / drag another file into the window. Only the **first sheet** is read; rows 1-4 are skipped and the **headers
   are in row 5**. Columns are found **by their header name** (31 columns is normal; another count is only a warning):

   | Column | Header | Used for |
   |---|---|---|
   | A | `RequestId` | the instruction ID (**needed**) |
   | K | `Received Date` | Mission Control, the daily report, run choice 10 |
   | N | `Client Account Number` | the account (**needed**) |
   | O / P | `Client Name` / `Client Number` | run choice 5, Mission Control |
   | Q / R | `Fund` / `Fund Type` | run choice 8, Mission Control |
   | V | `Process Status` | **needed**: `Ended` = reviewed; `Voided` (and anything else) = **excluded automatically** |
   | Y / Z | `Source` / `Email Subject` | Email / Post / blank; run choice 9, Mission Control |
   | AA | `Sub Worktype` | **needed** |
   | (by name) | `Created Date` | optional: each document's likely origin (see [Documents table and document map](#documents-table-and-document-map)) |

   Every excluded row (Voided, an invalid or repeated RequestId, no account) is listed under **AUTOMATICALLY
   EXCLUDED** before anything starts and again at the end.
2. **Which cases** - the run choices:

   | # | Choice | Then asks |
   |---|---|---|
   | 1 | Just one case | its RequestId (Enter = the first case) |
   | 2 | The first few cases | how many |
   | 3 | Every case in the report | - (Enter = this one) |
   | 4 | Cases I paste in | the RequestIds, one per line; an empty line ends |
   | 5 | All cases for a client | pick Client Number(s) from a list (with the client's name) |
   | 6 | All cases for an account | pick Client Account Number(s) |
   | 7 | All cases of one type | pick Sub Worktype(s) |
   | 8 | All cases for a fund | pick Fund(s) |
   | 9 | Cases that came by email or post | pick Email / Post / (blank) |
   | 10 | Cases received between two dates | from / to (dd/mm/yyyy) |
3. **Cases already done before.** Every download (System 1), snapshot (System 2) and Mission Control send is written
   to the **already-done log** on S: (`RUNTIME_ROOT\already_done_log\`, shown as `CASES_ROOT\Already sent log.xlsx`).
   When the chosen cases include some already done: **Enter = run them all again**, `1` = skip them, `2` = show the
   list first. Running a case again archives its earlier files in `RUNTIME_ROOT\pipeline\older\<run>\` by default.
   To permanently delete the files this rerun replaces, type `DELETE` when prompted in the menu. In the app,
   select the deletion option, then type `DELETE` before starting.
   `1` = skip works per **bundle**: a case already sent skips every chosen case of its bundle, so a bundle is never
   split.

Choose the run mode from the numbered menu or open the CCLA AI window with `Run.cmd ui`.

<!-- Use this section to trace the downloaded documents into the maps shown to reviewers. -->
## Documents table and document map

Added 2026-11-26. System 1's **Received Documents** table is captured for every case, and every run gets one
**document map** saying which documents belong to which instructions.

- **Reading the table.** Only the table whose header row has a **Document ID** column is read, with or without the
  "Received Documents" heading around it. Columns are found by their header text, never by position. Only the value
  part of each cell is read, not the repeated column label. Per row: Type, Document Name, Metadata (split on its first
  two commas into account, client number, client name - a client name may contain commas or `&`), Document ID and Date
  Created (also given as ISO text, e.g. `2026-01-01T13:37:00`).
- **File names** start with the Document ID: `<Document ID>_<Document Name>` (a very long name is shortened). A row
  with no Document ID keeps its plain name and is marked in the table. A different account in a row's Metadata is
  only recorded.
- **The same document in several instructions.** Document IDs are unique, so when a later instruction of the same run
  has a document already saved for an earlier one, the file is **copied** on S: from that earlier case folder instead
  of being fetched from System 1 again (faster). If the copy fails, it is downloaded as usual. Every case folder stays
  complete.
- **Likely origin of each document.** Documents can only be added after the instruction was created. Each document's
  Date Created is compared with the instruction's **Created Date** (BAM Report):
  - within **2 minutes** = **probable customer document** (most likely came with the customer's request, uploaded
    when the case was made);
  - later = **probable processor upload** (most likely added by a processor);
  - **origin unknown** when a date is missing, or the document is dated before the instruction (a clock mismatch).

  This is a likelihood only. The case's Audit Trail confirms who added each document, and every label says so. The
  same document can be a customer document in one instruction and a later addition in another. A report without
  Created Date still runs (a note at the start; every origin is then "unknown").
- **Per instruction:** `_Documents Table.json` in the case folder (one record per row: the values above, the saved
  file name, and whether it was downloaded or copied from which instruction, plus the client details from System 1's
  Overview). The same table is in `RUNTIME_ROOT\pipeline\downloads\<id>.json`. Mission Control gets its rows inside
  the bundle.
- **The run's document map** (`RUNTIME_ROOT\pipeline\runs\<run>\document_map.json`, copied to
  `CASES_ROOT\_Document maps\<run>.json`). The coordinator writes it once every case of the run is settled. It is one
  JSON file made to be read by an AI agent on its own, starting with a short `how_to_read` guide:
  - `run_details`: the BAM Report file, the run choice, which systems ran;
  - `instructions`: every instruction of the run in report order, each complete on its own (account, client number
    and name, Sub Worktype, fund, dates, source, email subject, every column of its BAM Report row, what System 1
    showed, its status in this run, its case folder and files, its documents with their likely origin and the other
    instructions that share each one, its related instructions and its group);
  - `documents`: one entry per Document ID, with every instruction that has it and the file name there;
  - `groups`: instructions connected through shared documents (A shares with B, B with C: one group), with their
    accounts, client numbers and Sub Worktypes;
  - `documents_without_id`, and `table_recorded: false` for cases downloaded before this was added.
- **The run's relationship map** (`relationship_map.json` beside the document map, copied to
  `CASES_ROOT\_Document maps\<run>-relationships.json`, made by `shared/relationship_map.py`). It is guidance for the
  agent on which instructions of the **same customer** probably belong together. For example, 10 instructions from
  one Client Number on 10 accounts, where a document in one supports a change in another:
  - a tree: **customer** (Client Number; System 1's when the report has none) -> **Sub Worktype** -> **time
    cluster** (instructions received within `relationship_hours` of each other, chained; a setting, default 2 hours);
  - for every instruction, the other instructions of the same customer, each labelled **strong** (they share a
    document), **likely** (received within the window, or the same Sub Worktype and the same Source, or the same
    email subject ignoring case, spaces and RE:/FW:/FWD:) or **possible** (same customer only), with every reason
    that matched. The email subject is **supporting evidence only**: it never makes a pair strong, and different
    subjects count against nothing. Instructions of **different** customers are never linked here.
- **Mission Control** gets no separate map send: each bundle carries the part of both maps that concerns it
  (`documentMap`, `groupMap`). If either map could not be made, no bundle is built that run.

<!-- Follow a case through the normal run from the input report to its finished folder. -->
## A daily run, step by step

1. **The BAM Report, the run choice and the already-done question** (above).
2. **The plan.** For each chosen case: *download*, *complete already*, *skipped by your choice*, or *held* (for
   example, a folder for that ID already in CASES_ROOT that this tool did not make).
3. **Edge opens** - the **systems Edge** (System 1 + System 2, its own remembered profile).
4. **Sign in, then press Enter** in this window. Part 1 checks there is exactly one System 1 tab showing My Inbox;
   Part 2 checks the System 2 page shows "logout". If something is missing it is named, and Enter checks again.
5. **The work.** Part 2 fetches every snapshot; Part 1 downloads case after case into `CASES_ROOT\.work`. The
   coordinator moves a case into CASES_ROOT only when its documents, Audit Trail and snapshot are all there, so
   Mission Control never sees a half-downloaded case. Once every case is settled it writes the run's document and
   relationship maps, and Mission Control builds the bundles (and sends them, when you said so at the start).
6. **The daily report** - on screen (what needs you) and as `RUNTIME_ROOT\reports\daily-report-<run>.csv`: one line per
   BAM Report row (prepared / sent / held + why / excluded + why).

**Files for review** (all in `RUNTIME_ROOT\logs`, attach them after a run): `pipeline-report-<run>.md` (what System 1
and System 2 saw), `events-<time>.txt` (every progress line), `captures\<run>\` (only on a failure or hold). Mission
Control's own records are in `RUNTIME_ROOT\mission-control\<run>\` (see its README).

<!-- This section records the conditions that let the browser support program start quickly on the VDI. -->
## Startup on the network drive

Placeholders: `<drive>:` = the mapped network drive the tool lives on, `\\<server>\<share>` = its UNC form.

**What was proven on the VDI (2026-10-30)**

| # | Fact | Evidence |
|---|---|---|
| F1 | `node.exe` started through its **UNC path**: Node's search for a missing module walks past the share root to `\\<server>\node_modules`; Windows treats that as a request for a *share* named `node_modules` and fails only after ~80 s (`UNKNOWN`). | check: that one folder 80.7 s `UNKNOWN`, every other folder 0.0 s `ENOENT` |
| F2 | Every missing-module lookup paid that ~80 s. | whole `bufferutil` lookup 80.7 s; probe step 163.4 s = 2 x 80.7 s |
| F3 | Started through the **mapped drive letter** the walk stops at `<drive>:\node_modules`; the server root is never touched. | check: 15 folders, all 0.0 s; whole lookup 0.0 s |
| F4 | The home folder is not involved (`USERPROFILE`, `HOMEDRIVE`+`HOMEPATH`, Node's homedir all local; `HOME`, `NODE_PATH`, `NODE_OPTIONS` unset). | home-folder entries 0.0 s |
| F5 | Telling the `ws` library not to look for its optional add-ons removed the lookups that triggered F1: driver start ~83 s -> ~2-4 s. | earlier runs vs later checks (2.1, 2.8, 3.8 s) |
| F6 | `node.exe` alone ~1.5-2 s, reading the two driver bundles (6.4 MB) ~2.5 s, Python importing Playwright ~0.7-2 s: normal network-drive costs. | check steps 1, 2, 4 |
| F7 | The VDI has no local non-system disk, so no fast local driver copy (`driver_cache_dir` unset). | check |
| - | Ruled out: a run-from-swap `node.exe` copy (85.8 s, removed) and a driver copy on the system drive (user quota). | check / run report |

**Rules kept in the code** (`driver_command()` in section 7 is the one place that decides the driver path, for
`check` and the run alike):
- The driver (`node.exe` + `cli.js`) starts through the mapped drive letter (`drive_letter_spelling`); Playwright's
  package is put on `sys.path` through the drive letter too; the working folder is moved to the drive letter.
- No `.resolve()` / `realpath()` on those paths (they turn a mapped drive back into UNC); `HERE` uses `abspath`.
- No mapped drive covering the driver in this session = **stop** ("Map the drive, then run again"), never a UNC start.
- `DRIVER_ENV` (`WS_NO_BUFFER_UTIL=1`, `WS_NO_UTF_8_VALIDATE=1`) goes to the driver process only, as a second guard.
- `HOME` / `USERPROFILE` / `NODE_PATH` / `NODE_OPTIONS` are left alone; nothing system-wide, no admin rights.

**`Run.cmd check` is the regression test.** Healthy values on the VDI:

| Step | Measures | Healthy | Investigate if |
|---|---|---|---|
| 1/5 | `node.exe` alone | ~1.5-2.5 s | > 5 s |
| 2/5 | Node reads the 2 driver bundles | ~2-3 s | > 6 s |
| 3/5 | Every folder Node searches for a missing module (real paths: sanitise before sharing) | every folder 0.0 s, 15 folders | any folder > 0.5 s, any `UNKNOWN`, any `\\` entry (17 folders = UNC is back) -> `[FAIL]` |
| 4/5 | Python imports Playwright | ~0.7-2 s | > 5 s |
| 5/5 | Playwright driver starts | ~2-4 s | > 5 s |

`check` also marks `[FAIL]` if `node.exe`, `cli.js`, the working folder or the Playwright package is on a UNC path,
and notes it if Python itself was started by UNC path.

**Change log:** 2026-10-30 - driver launched through the mapped drive letter; a UNC launch caused an ~80 s
server-root share lookup per missing module. Driver start ~83 s -> ~2-4 s. Logs are `.txt` (attachable anywhere);
nothing is written to the system drive.

<!-- Use these notes to understand where the project can keep its files and why locations are checked. -->
## Storage, S: and UNC

* `approved_root` (default: the drive/share root of `RUNTIME_ROOT`) defines **approved storage**. Cases, dependency folder,
  runtime, config and every tool write must be inside it. Executables
  (python/edge/node) are read/execute only and may live anywhere (e.g. `C:`).
* Identity is a tuple of *path components*: a mapped drive is resolved with `WNetGetUniversalNameW` (buffer resized,
  errors raised not swallowed); `S:\x` and `\\server\share\x` get the same identity. If discovery is unavailable you
  can set `approved_unc_root`; if both exist and disagree the tool refuses to start. Containment compares components
  (`S:\ab` is not inside `S:\a`), resolves `..`, and a junction/link whose **real** target leaves approved storage is
  rejected. Unrelated UNC shares are rejected.
* Paths are never blindly converted to UNC. Edge is launched with the path as you entered it; if no debugging endpoint
  appears it retries once with the UNC spelling and remembers the winner.
* If storage disappears the run stops starting cases, a failed listing is an error (never an empty queue), nothing is
  written elsewhere, and Edge is left alone.

### What is and is not guaranteed about `C:`
Controlled: process-local `TEMP/TMP/TMPDIR`, `tempfile`, bytecode (`-B`, `sys.pycache_prefix`), pip/npm/Playwright
caches, logs, state, Edge user-data/cache/crash/download locations, and an **audit hook that blocks any
Python-level write outside approved storage**. `USERPROFILE/APPDATA/LOCALAPPDATA` are *not* rewritten.
**Not** guaranteed: Windows, Edge itself (e.g. component/policy/GPU caches), security software, OneDrive/AV or other
system services may still write on `C:`; child processes (Edge, Node, pip) are redirected by environment/flags but are
not sandboxed. Where the `.crdownload` temp of an Edge download lands must be verified in your environment.

<!-- This section explains what the project needs installed and how it finds those tools. -->
## Embedded Python and dependencies

No `py` launcher, no `venv`, no global pip/npm, no PATH/registry changes, no `--user`. The launcher runs
`python -B -E -s` (no bytecode, ignore `PYTHON*` variables, no user site). `check` reports version/bitness and
inspects `pythonXY._pth` **without changing it** (stdlib entries preserved; a warning appears if `import site` is on).
The dependency folder is added to `sys.path` explicitly.

First launch (not during cases) installs `playwright==1.64.1` (pinned in `REQUIREMENTS`) with the **configured**
interpreter into `RUNTIME_ROOT\deps` (or `dependency_directory`), pip cache and temp under `RUNTIME_ROOT`. Embedded
Python has no pip, so the official pip wheel is fetched (checksum-verified) and run from the wheel. If wheels for your
Python version are unavailable it stops with a clear message. **Offline alternative:** on any machine run
`python -m pip install --target <DEPENDENCY_DIR> playwright==1.64.1` for the same Python version/architecture and set
`dependency_directory`. Node: set `node_executable` (exported as `PLAYWRIGHT_NODEJS_PATH` before Playwright starts)
or the copy bundled in the package is used – `check` shows which.

<!-- Use this section to find the logs that help explain problems. -->
## Diagnostics and sharing

Console + `RUNTIME_ROOT\logs\events-*.txt` (one JSON event per line) use aliases and labels only; paths, IDs, URLs and
exception text are redacted. Real paths exist **only** in `RUNTIME_ROOT\state\` (local).

<!-- This section shows how to start the browser view and how it fits the same review. -->
## The CCLA AI window (UI)

`Run.cmd ui` opens **CCLA AI - Statics Daily Oversight** in the browser: the same runs as menu 1-4 (a step-by-step
form), a live board while a run goes, Mission Control's bundles to tick and send (menu 5), the documents map (the
relationship map drawn per customer and Sub Worktype, each lane showing its bundle's Mission Control state live) and
the daily report. Every question the pipeline asks appears as a card. No Node or install on the VDI; see
[ui/README.md](ui/README.md).


### Files the project produces for navigation

The optional local **graphify-out** folder describes how the source files connect. The review itself starts from Run.cmd and uses the files listed above.

- **GRAPH_REPORT.md** is the written overview. **graph.html** is the visual map. **graph.json** is the saved list of items and links used to draw and search the map.
- **manifest.json** records files Graphify has seen. **.graphify_root** records the project folder the map belongs to.
- **.graphify_analysis.json** stores analysis used to build the map. **.graphify_labels.json** stores labels for the groups shown in it. **.graphify_labels.json.sig** helps Graphify track the label file it is using. **.graphify_semantic_marker** records the state of the extra analysis used by the map.
- **cache/ast/** holds saved readings of the source code. **cache/semantic/** holds saved analysis of what parts of the project mean. **cache/stat-index.json** helps track the files in the cache and **cache/last_query_stamp** tracks recent query activity.

Local settings files such as **sender_config.json** and **.claude/settings.json** use a format that does not accept comments. The first supplies the review's settings. The second supplies settings for the local coding assistant. The README's Setup section and the assistant guides explain where those settings are used.

<!-- Use this section to check the project with example cases before relying on a change. -->
## Tests

```
set SENDER_TEST_ROOT=<a folder on approved storage>
<PYTHON_EXECUTABLE> -B -m pytest -p no:cacheprovider tests
```
Needs `pytest`; refuses to run without `SENDER_TEST_ROOT` (never uses system Temp). The Part 2 tests need `requests` +
`beautifulsoup4`; without them they are skipped, not failed.

| File | What it covers |
|---|---|
| `tests/test_core.py` | path policy (S: = UNC, junctions), storage + write guard, redaction, settings, console, the Playwright driver start |
| `tests/test_pipeline.py` | the BAM / CSV reading, plan, hand-over, control signals, the hand-over feed, Part 1 + Part 2 logic, the pointer, one whole run with real processes |
| `tests/test_account_details.py`, `tests/test_customer_summary.py` | Part 2's nine account-detail pages and the customer summary page |
| `tests/test_document_map.py` | the documents table, document map and relationship map |
| `tests/test_daily_update.py` | BAM Report, run choices, already-done log, menu, whole runs with a fake Mission Control |
| `tests/test_mission_control.py` | bundles, file preparation (image pages, PDF parts), one-run-at-a-time sending, results, tokens, the index and memory limits |
| `tests/test_code_checks.py` | code checks (keyword clashes, every part parses) |

Real System 1 / System 2 pages, the cookie read over DevTools and the real Mission Control endpoints: **need your VDI**.
