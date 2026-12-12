# Copilot.md — Automatic daily statics review 2 (System 1 + System 2 + Mission Control)

Handoff for new Copilot sessions. Read this first; it should be enough to start working.
User is a medium beginner: plain language, minimal jargon. Push each finished change to `live`, the only branch (user rule).

<!-- This opening section gives coding assistants the order of the review and the role of each part. -->
## What this project is

The daily statics review as ONE pipeline of three parts running at the same time: **System 1** (Part 1) downloads
each case's documents + Audit Trail (UI, one tab, systems Edge on port 9223), **System 2** (Part 2) fetches every
account's snapshot in bulk (requests with the systems Edge's cookies), **Mission Control** (Part 3) packs the complete
cases into bundles, sends each (files inside; the combined flow converts them) with at most 2 MC runs at once and reads the results back. A coordinator hands each case
over the moment it is complete.

**2026-12-01 (user): Mission Control is the ONLY reviewer.** The Copilot sender, the Azure reviewer, the case-timing
module, the guidance files, the result contract and the Copilot results workbook were deleted (git history has
them; a stash `azure-reviewer-wip` is parked). The shared core moved from `3_copilot_sender/copilot_case_sender.py` to
**`shared/core.py`** (only what Systems 1, 2 and Mission Control use; pruned by reachability, pyflakes clean). An older
`sender_config.json` with Copilot/Azure keys still loads; save drops them.

- **Menu** (`orchestrator/run_pipeline.py`, `Run.cmd`): 1 full / 2 System 1 / 3 System 2 / 4 System 1+2 / 5 Mission
  Control send / 6 setup / 7 check / 8 clean everything (`clean_everything`: tool output only, after typing CLEAN) (`P.MODES`: `full`=123, `s1`, `s2`, `s12`, `s3`). Systems 1+2 always in parallel.
  Menu 5 runs inside the menu's own Python (`MC.main(["send"])`).
- **Input** = the BAM Report `.xlsx` only (`shared/bam_report.py`): first sheet, headers in row 5, columns by header
  NAME; needed RequestId, Client Account Number, Process Status, Sub Worktype. Voided/invalid/duplicate rows =
  "excluded automatically", listed at the start and the end.
- **Run choices** (`shared/run_scope.py`, 10 options, `--scope` one-line form). **System names** in setup (git-ignored
  config), redacted back to "System 1/2" in shareable logs.
- **Already-done log** (`shared/done_log.py`): `RUNTIME_ROOT\already_done_log\<writer>.jsonl` + `CASES_ROOT\Already
  sent log.xlsx` (via `shared/xlsx_writer.py`). Enter = run again (user rule), 1 = skip (whole bundle, `same_bundle`),
  2 = list; run again MOVES earlier files to `pipeline\older\<run>\`. `add_many` = one write per bundle.
- **Mission Control** (`3_mission_control/README.md` is authoritative): bundles per Client Number + System 1 Sub
  Worktype (`bundles.py`, allow-list `mission_control_in_scope`, whole bundle held if any instruction not ready, only
  the bundle's own accounts' snapshots). Menu 1 prepares (per case, cached per Document ID) and, if the user says so
  at the start, **sends at the end** (`ask_send_too` -> `send --run <run> --all`). Menu 5 lists a run's unsent bundles
  biggest first, `pick`, then **at most 2 MC runs at once** (2026-12-04, user: 2 conversions / 1 review + 1 conversion / 2 reviews; `Slots`, reviews first; `send_bundles` follows each review in a daemon thread, the main thread converts the next bundle meanwhile; one bundle in memory). 3 flows, addresses
  only in setup: flow 3 combined `mission_control_url` (main), flow 1 conversion `mission_control_convert_url`, flow 2
  review-only `mission_control_review_url`. Route per bundle: request <= `mission_control_inline_mb` (5) = INLINE,
  files inside, to flow 3; bigger, or inline `OutOfMemoryException` = PRE-CONVERTED (`converted_bundle`: each unique
  SHA-256 file through flow 1 (`Converter`, 2 workers), verified cache reused first (E: `cache_lookup`, shared `RUNTIME_ROOT\mission-control-cache\converted`, sha256+sha512+bytes+fileType+ext+flow+text hash+block format), big files looked at later (F: `pace_of`), menu 1 `EarlyConversion` (A, send-too + token file), OOM -> once more after 60 s, header lines rewritten per instruction,
  `documents: []`, text to flow 3, or flow 2 when `mission_control_text_review` = "2"). Never the same body twice.
  Read until Completed/Failed/Cancelled up to 45 min (`RUN_WAIT`; over = `NOT_FINISHED` label, never resent); 5
  unknown looks in a row = "check Mission Control by hand"; 120 s read timeout; `poll_log.csv` per look. Earlier runs
  still going are waited for first. Failed-in-MC bundles re-offered in menu 5's list only (never `--all`).
  `run_log.csv` one line per run (route, version, status, seconds, documents, unique files, MB, request MB, CONVERSION
  FAILED / blank-page counts, file warning). No workflow-name check (user: trust the setup). Prepare side:
  images -> A4-max PDF pages (`images_to_pdf`, 2480 px, JPEG 85), PDFs > 10 pages split (`split_long_pdf`),
  `bundles.run_documents` = exactly 7 fields ("unknown" when empty) + drop same bytes + same instructionId. Saved +
  `CASES_ROOT\Mission Control results <run>.xlsx`. Timeout = uncertain, never auto-resent; `sent_log.csv` lets a
  stopped run resume. `bundle_index.json` per run = summaries so listing never opens the
  big bundle files; sizes come from the file size (2026-12-01 VDI MemoryError: never `B.body()` just to measure, never
  hold many big bundles in parallel). CSV logs kept open per menu 5 (`append_row`, `close_files`).
- **Tokens** (user, 2026-12-01): `mission_control_tokens.txt` beside `sender_config.json` (git-ignored, VDI only;
  `access_token=` / `refresh_token=`). Read + refresh-tested in a BACKGROUND thread as menu 1 / menu 5 open
  (`early_sign_in` / `finish_sign_in`; ROUTE AUTOMATIC / MANUAL). Renewed pair written back (`save_tokens`). On
  401/403 (`with_token` -> `renew`): highlighted ALERT (no beep - user), re-read the file, self-refresh, new access
  token from the file, then ask; refused tokens never retried. Pasted tokens are SHOWN (`shown_input`, paste echoed in
  one burst). Refresh exchange: `mission_control_token_url` / `_client_id` / `_scope`, else from the JWT.
- **Console** (user, 2026-12-01: clean and readable): runs shown as "1 Dec 2026, 17:10" (`run_label`), bundles as
  "<client> - <Sub Worktype>" (`bundle_label`), progress lines without `note=` (`Log`, `PHASE_LABELS`), results
  coloured (`paint`, `verdict_kind`): red = fail, yellow = review / warning, green = pass or nothing to review.
- **Documents table + maps** (2026-11-26): Part 1 reads only the table whose header has "Document ID"
  (`DOCUMENTS_TABLE_JS`, run in Node by the tests); files `<DocumentID>_<Document Name>`; a Document ID already saved
  this run is COPIED; `_Documents Table.json` per case; `Handover._close` writes the document map + relationship map
  BEFORE closing the feed; document origin from BAM `Created Date` (*Proposed* until a VDI run).
- **Part 1 speed**: copies + direct fetches side by side (FETCH_PARALLEL 8); never leave Documents before every file
  arrived (VDI 2026-11-26); Playwright listeners must be plain functions.
- **The original of this notes file stays on the laptop only** (`.git/info/exclude`); the repo carries `Copilot.md`,
  regenerated from it by the local `pre-commit` hook (the user's in-company Copilot reads it). Never name the original
  in committed files; no Co-Authored-By lines (local `commit-msg` hook removes them).

- **Modules, one environment** (2026-12-11, user): the site is modular - **AI Statics Review** (Systems 1+2+3, a small
  "Testing" label: `testing: true` in page.tsx MODULES) and **Population** (`ui/web/components/explore/`). No test/live split
  any more (no LIVE / LIVE_ROUTES / environment()): every module everywhere, same settings. ONE branch since 2026-12-11:
  `live` (the user's S: folder is a checkout of it; `main` was removed). Push every change to `live`; never publish from inside the VDI.
  Population's first view = **All cases** (`explore/CasesTable.tsx`, 2026-12-11, user): colours + combined
  filters (`allCases` / `filterRows` / `caseTable` in `lib/explore.ts`, checked by `web/tests/explore.check.ts`).
  Opens on the QC Dealing view (`QC_DEALING`); `fundType` = CCLA fund rule; **System 1 side bar** (test AND live, `qc-bar/` in LIVE_ROUTES):
  `orchestrator/qc_bar.py` + `qc_bar.js` (binding `__qcBar`: list / run / resume), server `qc-bar/start` writes
  `RUNTIME_ROOT\qc-bar\queue.json`; Run = a Part 2 run via `RP.start_part`; a review run writes `qc-bar\stop`.
  Bar shows on pages starting like `system1_url` (`start_of`); `serve` redraws on every load/navigation, `keep_joined`
  rejoins a restarted systems Edge; report `logs\qc-bar-report-<time>.txt` + `qc-bar\state.json` (app status line).
  Systems Edge on `systems_cdp_port` always opens (user, 2026-12-11) with a remembered profile per port
  (`edge_profile`: 9223 = `profile-systems`, else `profile-systems-<port>`); the app opens there too (`server.open_app`).
  Using the user's own profile was tried and dropped: Edge cannot open a port while the normal Edge runs.
  One side bar at a time (`qc-bar\<user>\owner`). The side bar = the **assistant** (2026-12-11): Extract all cases
  (`qc_extract.js` steps), All good Repo/Purchase (`qc_allgood.js`), Assign to me -> My cases -> background Part 2 ->
  Fill capture (System 2 only: Company Details > Customer ID, Account header > Instrument / Account Code), Case ended ->
  ended table (Copy new). Panel <-> qc_bar.py via console.debug + page.evaluate (bindings do not reach foreign tabs).
  Never commit the user's `Combined JavaScript file (.js).js` (real hosts; the repo is public).
  **Prepare all instructions** (TESTING, `qc_prepare.py`): Part 1's S1 functions (search_open, section, download_documents,
  download_audit, return_to_my_inbox) + Capture (`qc_fill.js`) + Checklists/Open All + All good (Transfer = Repo).
  **2026-12-12 (user):** Details = ONE app tab (`Bar.show_app`: the systems Edge's open app tab moves to
  `#assistant/<id>` + `bring_to_front`; a new tab only when none). Case card = account, ID + Copy, live status, warnings,
  then Details / Prepare again / ⋯ (Fill capture, Case ended, Fetch snapshot again, Unassign). Multiple And Duplicates
  said in the flow: step `md-clear` (no warning, PROCEED not needed) / `duplicates` (PROCEED clicked) / note "warning
  remains" (review needed). Snapshot path that went away (Part 2 sets aside `.incomplete.json`, Snapshot test
  `.replaced-*`) -> `snapshot_file` falls back to the account's newest; never "ready" without the file. Toasts:
  `notify.py` = app-look ToastGeneric (`orchestrator/toast/*.png`, made with sharp) + C# compiled in memory to hear the
  click (PS 5.1 cannot subscribe WinRT events) -> `focus.txt` -> `focus_worker` -> `#assistant/needs` or the case
  (*Locally verified* build/show; click *Proposed*). App cursor = CSS cursor images (no page-drawn dot/spring: lagged in VDI).
  Stored on S: and kept after the app closes: snapshots `RUNTIME_ROOT\pipeline\snapshots\<day>\` (only Clean everything
  removes them), prepared files `qc-bar\<user>\prepared\` until Case ended / Unassign / Prepare again.
  **Settings screen** = the setup as a form (`settings_view` / `save_settings_form`: only NEW problems block).
- **Site redesign** (2026-12-10, user): black/grey + the template's cream type (no navy/purple/pink), CCLA × FNZ logo
  intro on every open (`Intro.tsx`), landing page (`Landing.tsx`, plain internal wording) -> "Open the tools" -> one
  card per module -> slim top bar with the module's screens as tabs (no side menu). Art in `ui/web/public/art/`.
  `/api/env` also returns the system names (every module, test and live); `Run.cmd setup` in the Live folder asks
  only the two names (`core.names_setup_command`).
  Settings page (gear in the top bar, "Settings" on the landing; test AND live, route `settings` in LIVE_ROUTES): drop
  the sender_config.json -> preview (names + count, never values) -> Save replaces this folder's settings, keeping
  only keys in DEFAULTS/REQUIRED (`server.save_settings`). Landing hero = live canvas (`HeroField.tsx`, calm waves).

Real runs happen on the work VDI, everything on `S:`. The repo is PUBLIC: every page address, host and brand pattern
of System 1/2 lives only in the git-ignored config (pasted once in setup) - never put one in the code.

<!-- Use this list to find the files responsible for different jobs. -->
## Files

| Path | Role |
|---|---|
| `Run.cmd` | Launcher: menu (default) -> `orchestrator/run_pipeline.py`; `setup` / `check` -> `shared/core.py`; `test-bundle` -> Mission Control; `ui` -> `ui/server.py`. Always `-B -E -s`. |
| `ui/` | CCLA AI - Statics Daily Oversight (2026-12-03, demo UI): `server.py` (stdlib, 127.0.0.1:8765, runs `run_pipeline.py run ... --send-too` / `mission_control.py send --groups` with `DAILY_REVIEW_UI=1` = line-buffered UTF-8 + prompts answered via stdin as cards), `static/` (built, committed), `web/` (Next.js source; `bash ui/web/build.sh <dir outside OneDrive>`). CCLA + FNZ logos pushed (user's choice). 2026-12-04: documents map = lanes per customer + Sub Worktype (= bundle) with live MC state (`McProgress.tsx` `MC_LOOK` is the one status language; `.mc-live` = the "being processed" light); server: `unfinished` after RUN_WAIT+5 min, `byInstruction` verdicts, exclusive port bind. 2026-12-04 (user: see progress right after MC starts, a bar per document/call, no crowding): `MC.Progress` writes `<run>\live\<gid>.json` (a step per flow-1 file + the review) from the moment a bundle opens; `server.mc_view` = "reviewing" while it is live (`live_now`), row `live`; `NowCard` = overview bar + counts + Calls/Instructions lists (folded), `SendQueue` for multi-bundle sends. See `ui/README.md`. |
| `orchestrator/run_pipeline.py` | The menu and a run: BAM Report -> run choice -> plan -> systems Edge -> Parts 1+2 (background) -> Mission Control's console -> daily report. |
| `orchestrator/handover.py` | No browser: `build_plan`, `Handover.step` (complete case -> snapshot copied in -> one rename from `.work` into CASES_ROOT), daily/pipeline reports. |
| `shared/core.py` | Settings (`DEFAULTS`, setup, `validate_config`, `check`), path policy (S: = UNC), storage + write guard, redaction, `Log`, dependencies, the fast Playwright start (`driver_command`, `start_driver`, `DriverCache`), loopback DevTools helpers, `PipelineFeed`, `StdinLines`. |
| `shared/pipeline.py` | THE contract between parts (stdlib only): report readers, `Paths`, `Control`, daily report rows. Read its header first. |
| `1_system1_documents/` | Part 1 (+ `studio_visual_cursor.py`, the purple pointer). Its README has the rules. |
| `2_system2_snapshots/` | Part 2 (party profile, nine detail pages, customer summary). Its README has the rules. |
| `3_mission_control/` | `mission_control.py` (`run --pipeline` prepares, `send` = menu 5, `check`), `bundles.py`, `ccla_prepare_documents.py`, `results_workbook.py`. |
| `shared/bam_report.py`, `run_scope.py`, `done_log.py`, `document_map.py`, `relationship_map.py`, `xlsx_writer.py` | BAM Report, run choices, already-done log, maps, the small xlsx writer. |
| `tests/` | `test_core.py`, `test_pipeline.py`, `test_account_details.py`, `test_customer_summary.py`, `test_document_map.py`, `test_daily_update.py`, `test_mission_control.py`, `test_code_checks.py`. |

Tests: `set SENDER_TEST_ROOT=<folder>` then `<python> -B -m pytest -p no:cacheprovider tests` (155 pass, 67 skipped
without requests/bs4/jsdom; pypdf tests skip without pypdf).

<!-- Use these rules to see what the stages rely on from one another. -->
## Pipeline rules that must not break

- Mission Control only ever sees COMPLETE cases: Part 1 writes into `CASES_ROOT\.work`, the coordinator moves a folder
  in only with documents + Audit Trail + snapshot. Missing anything = held with a plain reason, never sent half-done.
- Only Process Status "Ended" is reviewed; System 1's Sub Worktype wins over the report's (warned).
- One systems Edge (9223, its own persistent profile). Part 1 touches only tabs on System 1's host; Part 2 has no tab.
- Nothing starts before the user's Enter + every part's own sign-in check (`MissionFeed.confirm_ready`).
- System 2 Access Denied after one retry = shared stop. Expired System 2 sign-in = pause, resumed by Enter.
- Parts talk ONLY through `shared/pipeline.py` files. Parts 1/2 use the core's storage bootstrap and driver start
  (`from shared import core as sender`; never their own Playwright start path).
- My Inbox search: fixed `SEARCH_WAIT` 1.5 s kept (user rule); `settle_search` up to 10 s; "Your inbox is empty" /
  several results = held (no retry).
- Reports and captures keep whole page copies (user's choice) but open with `P.REVIEWER_NOTE`. Everything for review
  goes to `RUNTIME_ROOT\logs` (`pipeline-report-<run>`, `events-*.txt`, `captures\<run>\`); web addresses cut before `?`.
  The user reviews runs by attaching files to the in-company Copilot (it cannot see the VDI).
- Part 1 program errors are never retried and keep their trace; the same one on a second case stops Part 1. Every new
  browser-side step needs a test that RUNS it (VDI 2026-11-02: a line no test executed failed every case).
- Part 1 documents: viewer address paired by document ID; the View fallback clicks View once and NEVER inside the
  document; it closes every window it opened.

<!-- This section records changes that previously caused startup or storage problems. -->
## Do not do (startup on the network drive; README "Startup on the network drive" has the evidence)

- Don't `.resolve()` / `realpath()` a path that goes to the Playwright driver: it turns `S:` into `\\server\share`.
- Don't launch the driver through UNC: Node's missing-module walk reaches `\\server\node_modules` (~80 s per lookup).
  `driver_command()` is the ONE place deciding the driver path for both `check` and the run.
- Don't fall back to UNC when no mapped drive covers it: stop with "Map the drive, then run again".
- Don't remove `DRIVER_ENV` (`WS_NO_BUFFER_UTIL`, `WS_NO_UTF_8_VALIDATE`, driver process only); not in `os.environ`.
- Don't touch `HOME` / `USERPROFILE` / `NODE_PATH` / `NODE_OPTIONS` for startup: proven not the cause.
- Keep `check`'s five timing steps and step 3's `[FAIL]` rules as the regression test.

<!-- These are the everyday outcomes to preserve when changing the project. -->
## Behaviour that must not break

- **Storage:** every write inside `approved_root` (audit hook blocks others); no blind UNC conversion; lost storage
  stops the run. **Never write to the system drive** (per-user quota, no admin). Only exception: the Playwright driver
  copy in `driver_cache_dir` on a local non-system disk (`DriverCache`, `WRITE_GUARD['extra']`). *VDI confirmed*: the
  drive-letter start took the driver from 82.7 s to 2.1 s.
- **Logs/console are redacted** (aliases only); real paths only in `RUNTIME_ROOT\state\`. The event log file stays open
  (one open on S:, flushed per line).
- **Purple pointer (Part 1) never outlives Part 1**: System 1 tabs only; removed on every exit; then `sweep_pointer`
  in the coordinator after Part 1 has ended.
- Python launches with `-B -E -s`; no venv, no global pip, no registry/PATH changes. Sign-in and MFA are always manual.
  Never read or copy `.env`/credentials.

<!-- This section records the project's progress at the time these notes were written. -->
## Status

- Git repo on `main`. Locally verified only (fakes + real processes); real System 1/2 pages, the DevTools cookie read
  and real Mission Control endpoints are *Proposed* until the user runs them on the VDI (the combined flow's run
  field for its version is a guess: `workflowVersion` / `version` / `workflow.version`).
- Best Edge/VDI/S: knowledge: the workspace's `VDI and S Drive Knowledge\` folder.

<!-- These are the local instructions for working on the project. -->
## Working rules for this project

- Minimal, targeted changes; match the existing numbered-section style and comment density.
- Label evidence as *VDI confirmed* / *Locally verified* / *Proposed*.
- Run the tests after every change; push to main when green.
- Do not hand-edit `Copilot handoff/` output.
- Write files with the Write/Edit tools or a script file: shell heredocs here turn `\n` / `\\` into real characters.

<!-- This section explains how to look up connections in the local code map. -->
## graphify

`graphify` is not on PATH. Use `"..\..\.tools\graphify\.venv\Scripts\graphify.exe"` (relative to this folder) wherever the rules below say `graphify`.

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).

<!-- This section describes when the local map is regenerated. -->
## Keeping the graph fresh

- `graphify-out/` and `.copilot/` are git-ignored on purpose (local only). Commit them only if the user asks.
- Keep ONLY the newest graph (user, 2026-12-01): delete older copies/backups in `graphify-out/` after each refresh.
- Refresh the graph every time new code or docs land (after edits, a commit, or pulling a push): `graphify update .` for code (no cost); after doc changes (README, this file) also run `graphify extract . --backend copilot-cli --max-concurrency 1`, then `graphify cluster-only . --backend=copilot-cli`. Use the executable path given above.
- Git hooks (post-commit, post-checkout) are installed locally via `graphify hook install` and rebuild the code graph automatically after each commit/checkout. Doc changes still need the manual `extract` step above. Hooks live in `.git/hooks` and are not pushed; reinstall them after a fresh clone.
