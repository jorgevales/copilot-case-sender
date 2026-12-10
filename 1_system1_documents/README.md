<!-- This guide follows the document collector from opening My Inbox to saving case files and notifying the coordinator. -->
# Part 1 — System 1 documents

`system1_documents.py` downloads, case by case, every **Received Document** and the **Audit Trail** from System 1.
It uses the one System 1 tab in the **systems Edge** (port `systems_cdp_port`, default 9223).

- **Started by** the coordinator (`orchestrator/run_pipeline.py`), never by hand. It runs in the background with no
  console window. Its output goes to `RUNTIME_ROOT\pipeline\runs\<run>\logs\part1.log`, and its progress lines show
  on the sender's console as `system1`.
- **Waits** until you have pressed Enter and every part has confirmed its sign-in. Its own check: exactly ONE System 1
  tab is open and it shows My Inbox.
- **Per case** (CSV order): search the ID → read the result's Sub Worktype (no guidance file for it = the case is
  **held before View is clicked**, nothing downloaded) → open it → verify the exact ID **and** the CSV's account on
  Overview (a different account = the case is held, never downloaded) → download into
  `CASES_ROOT\.work\<id> - <ACCOUNT>` → back to My Inbox.
- **The search** keeps its fixed 1.5 s wait. Without exactly one View then, the page is watched up to 10 s from Enter
  and its state named (each change recorded with the filters that are on): a single View that appears late is used;
  **"Your inbox is empty. There are no tasks available."** = held as "not in My Inbox under the current filters
  (<filters>)", no retry (the same search gives the same answer); several results = held, no retry; a sign-in page,
  a page still loading or anything else after 10 s = a failure, retried once.
- **The documents table** (since 2026-11-26): only the table whose header row has a **Document ID** column is used
  (with or without its "Received Documents" heading). Columns are found by header text, and only each cell's value
  is read, never its repeated label. Per row: Type, Document Name, Metadata (account, client number, client name;
  split on the first two commas), Document ID, Date Created (+ ISO). Each file is saved as
  `<Document ID>_<Document Name>`. A document this run already saved for an earlier instruction (same Document ID) is
  **copied** from that case folder (`.work` or CASES_ROOT); only if the copy fails is it fetched. A row without a
  Document ID is kept and marked. The case's table goes into its folder as `_Documents Table.json` and into
  `downloads\<id>.json` (`documents_table`, plus `system1_identity` = client number / name / account from Overview).
  Each record also gets its likely `origin`: within 2 minutes of the instruction's BAM `Created Date` = probable
  customer document, later = probable processor upload, a missing date = unknown (the Audit Trail confirms).
  The coordinator builds the run's document map from these (`shared/document_map.py`).
- **Speed** (since 2026-11-26, about 100 instructions a run): no fixed wait. The table and its rows are read
  together the moment the rows are there (re-read every 0.1 s only while it is still filling in; an empty table is
  believed after 0.5 s, 10 s at most). Copies of duplicates and direct downloads (8 at a time) run side by side,
  and every file is written to S: in a worker thread, so parallel files never queue behind each other's writes.
  The case stays on Documents until every document has arrived; only then does it go to History for the Audit
  Trail. Fetching the Audit Trail while documents were still arriving was tried on 2026-11-26 and dropped: the VDI
  run fell into the View fallback, most likely because System 1 stops answering a document's link once its page
  has moved on. Each case's `documents-timing` event (diagnostics) gives the times: `tableMs`, `filesMs`,
  `fallbackMs`, `totalMs`.
- **The View fallback's listeners** are plain functions. Playwright stores a marker on every listener, which a
  built-in like `list.append` cannot take (VDI 2026-11-26: `AttributeError ... '_pw_impl_instance_'`). The test
  fakes now handle listeners exactly as Playwright does.
- **The pointer's pretend clicks** (drawing only: nothing on the page is ever clicked by them). Once the
  Documents section is open, the pointer moves to the middle of the page and taps there. Whenever nothing
  visible has happened for 2 s (a slow page, a long download), it taps where it is, again every 2 s, to show the
  run is alive. This doesn't speed anything up. `STUDIO_VISUAL_CURSOR=0` turns it off with the pointer.
- **Each document**, first the **direct route** (no click): its viewer address, paired with its row by the document
  ID it names (by page order only when no address names an ID and the counts match; otherwise no address), fetched with
  the System 1 sign-in. When that address answers with a viewer page instead of the file, the file that page shows
  (iframe / embed / download link) is fetched. A file is saved under the row's name, with the server's extension when
  the row has none (Word, Excel, images are kept as they are). The row's place in the table (`rowIndex`) links the
  downloaded file to its table record.
- **Only if that fails, the View fallback, strict:** View is clicked ONCE. A file that downloads straight away is
  saved. A document window is read in this order: the file at its own address (Edge's PDF viewer shows the PDF's
  address), the file its page shows, a download it starts by itself, then ONE click on its own toolbar Download button
  if it has one. **Nothing inside the document is ever clicked** (no links). Every window this step opened is closed
  again, and if the file was not obtained a screenshot + page copy of the window is kept.
- **For the report**: every request (status, type, size, what the body looked like), the route that worked or why
  not, go to `RUNTIME_ROOT\pipeline\runs\<run>\diagnostics\part1\<id>.json`; a failed or held case also gets a
  screenshot, the visible text and the page file of the System 1 tab in `RUNTIME_ROOT\logs\captures\<run>\`. The
  coordinator turns them into `RUNTIME_ROOT\logs\pipeline-report-<run>.md`. When it is done it writes `RUNTIME_ROOT\pipeline\downloads\<id>.json`. That file lists the
  documents in Received Documents order, the Audit Trail and the Sub Worktype; System 1's Sub Worktype wins over the
  CSV's, and a difference is reported.
- **Retries** a failed case once (the folder is started clean). A hold or a stop is never retried.
- **Never touches** your System 2 tab: it only works in tabs on System 1's host.
- **Stops** when the shared stop signal is set: before the next case, or between the documents and the Audit Trail.
  An unfinished case stays in `.work`.

Kept unchanged from the original script: every UI step, selector and wait, the Audit Trail route, plus
`studio_visual_cursor.py` (the moving purple cursor; `STUDIO_VISUAL_CURSOR=0` turns it off). Since 2026-11-03 (it
stayed in the System 1 and System 2 tabs after runs) it is drawn on System 1 tabs only, removed from every tab when
Part 1 ends in any way (each tab within 3 s; a pointer left by an earlier run is removed too; a page that is left
removes its own), and the coordinator sweeps every systems-Edge tab once Part 1 has ended. Rewritten (VDI run 2026-11-02:
the old popup fallback clicked every link that mentioned "download" or "save" - including links inside the document -
and one-by-position pairing could name a file after the wrong row): the document routes described above.
Changed for the pipeline:
- every System 1 page comes from the config, pasted once in setup (`system1_url`, `system1_viewer_marker`,
  `system1_brand_text`, `system1_brand_html`). None is written in this code (the repository is public). The inbox
  and case pages are recognised as "under the inbox page's address";
- Edge is joined, never launched here;
- Playwright starts the fast way, with Part 3's driver start: the drive letter, the driver-only settings and nothing
  written to the system drive;
- Pillow is only imported by the unused screenshot helpers.
