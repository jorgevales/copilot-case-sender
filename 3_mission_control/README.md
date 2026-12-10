# System 3 — Mission Control (bundles)

`mission_control.py` packs the run's cases into **bundles** for the company's Mission Control workflow and sends them
to its trigger. It is the default System 3 (setting `reviewer = mission_control`). Agreed with the user on 2026-11-30.

**Mission Control has 3 flows** (2026-12-03). Setup (menu 6, step 4) asks for each one's trigger address; none is
in the code:

| Flow | Setting | What it does | Used for |
|---|---|---|---|
| 3 - Combined (main) | `mission_control_url` | converts the files AND reviews them | every bundle, first |
| 1 - Conversion only | `mission_control_convert_url` | turns ONE file into text | the backup route |
| 2 - Review only | `mission_control_review_url` | reviews text already converted | the backup route, only when chosen |

**Route per bundle** (after the 3 Dec live run, `CCLA_Conversion_Script_Changes_for_Claude (1).md`):
- **inline**: the whole request is `mission_control_inline_mb` (default 5 MB) or less: the bundle goes as it was
  prepared, its files inside (`documents[].contentBase64`), to flow 3.
- **pre-converted** (the backup route; needs flow 1): the request is bigger, or an inline run ended `Failed` with
  `OutOfMemoryException`. Each **unique** file (SHA-256 of its bytes) goes through flow 1, **2 at a time, or 1
  beside a review** (its 7 fields); `convertedDocument` is read from the run. Each instruction gets the text in its own
  `instructions[].documents[].markdown`, with **its own header lines** (`=== DOCUMENT`, `instructionId:`,
  `fileName:`, `uploadedAt:`, `mapOriginLabel:`, `=== END DOCUMENT`; `conversion:` and `CONTENT:` untouched). Then
  the text alone (`"documents": []`) goes for review to flow 3 - or flow 2 when setup says
  `mission_control_text_review = 2` (default 3: every case is judged by the same agents). A conversion that ends out
  of memory is sent once more after 60 s; any other failure gets the `CONVERSION FAILED` note under the same header
  lines, and the script adds the file warning to the group's result and log line (the flow cannot see it). Converted
  text is kept (see **Converted cache** below), so no run converts the same file twice; `conversion_log.csv` has one
  line per conversion, reuse or refused cache entry (IDs and status only).
- Without flow 1 every bundle goes inline, whatever its size (a warning is shown), and nothing is ever sent twice.
- **Speed** (2026-12-04, from the VDI logs; user's rules): **at most 2 Mission Control runs at once** (2026-12-04): 2 conversions, 1 review + 1 conversion, or 2 reviews (`Slots`,
  `RUNS_AT_ONCE`). Bundle 1's files convert 2 at a time; its review then goes, and while it runs the NEXT bundle's
  files convert one at a time (then the one after, ...). A bundle whose files are all converted is reviewed as soon as
  a slot is free - beside the first review if that is still going. A review waiting for a slot always goes before
  conversions waiting. This computer holds one bundle at a time (the one converting); a bundle in review is followed
  by its run ID in its own thread.
- **Early conversion in menu 1** (A; `EarlyConversion`): when menu 1 also SENDS ("send too") and the tokens come from
  the token file, a bundle whose prepared files ALONE are already over the size limit (so it is certainly a backup-
  route bundle) has its files converted while Systems 1 and 2 still download - 2 at a time. Menu 1 waits for them
  before the send starts, which then finds them in the cache. Prepare-only runs never call Mission Control.
- **Converted cache** (E; `cache_save` / `cache_lookup`): `<run>\converted\` and the shared
  `RUNTIME_ROOT\mission-control-cache\converted\` keep, per file, `<sha256>.md` (the text exactly as the flow returned
  it) and `<sha256>.json` (what it was made from). A text is reused - in this run or any later one - ONLY when ALL of
  these match: cache version; SHA-256 of the base64; SHA-256 **and** SHA-512 of the decoded bytes and their length;
  `fileType`; file extension; the conversion flow's address; the text's own SHA-256 and length (not changed since it
  was saved); and the text is a whole block (`=== DOCUMENT` first, `CONTENT:` inside, `=== END DOCUMENT` last, no
  `CONVERSION FAILED`). Any doubt = converted again, with the reason in `conversion_log.csv` ("cache refused: ...").
  A text that is not a whole block is used for that send but never kept. Clean everything (menu 8) empties it.
- **Slower looks at big conversions** (F): a file of 2 MB or more is first looked at after 2 s per MB (at most 20 s),
  then every 4 s (each look downloads the whole run: 4-24 MB for one 10 MB file on the VDI).
- **Live progress for the UI** (2026-12-04, `Progress`): the moment a bundle is opened, `<run>\live\<groupId>.json`
  lists one step per call to Mission Control - each unique file through flow 1 (backup route), then the review run -
  with its state (waiting / running / done / failed / stopped), Mission Control's status (Sending, Pending, Running
  ...), times, run ID and which instructions it serves. Rewritten at every change and every 30 s while a run is read;
  names, IDs and times only, never a file's text. A stopped send marks its running steps "stopped" (an accepted run
  goes on in Mission Control). A failed write never stops the send.

*Proposed* until the first VDI run.

| File | What it does |
|---|---|
| `mission_control.py` | `run --pipeline` (menu 1: prepares), `send` (menu 5; `send --run <name> --all` = menu 1 "send too"), `check` (menu 7) |

**Menu 1 can send too** (user, 2026-12-01). Right after the plan, before any retrieval starts: "Send the bundles to
Mission Control at the end of this run too? Enter = yes, n = prepare only". Yes = both tokens are pasted now (shown),
the **refresh is tested at once** and the route printed — `ROUTE: AUTOMATIC` (the refresh worked; the token renews
itself) or `ROUTE: MANUAL` (no / refused refresh token: paste a fresh token when asked). Once System 1 + 2 are done
and the bundles are built, every bundle of the run is sent and its result read (2 runs at most at once), with no more questions (`send --run <run> --all`; the tokens go to that process's environment only, never a
file). A stopped run sends nothing: use menu 5. Menu 5 does the same refresh test the moment the tokens are given.

**Token file** (user, 2026-12-01, no pasting): `mission_control_tokens.txt` beside `Run.cmd` by default
(setup step 4 asks where it is; git-ignored - VDI only). Setup never asks for a token itself. Two lines: `access_token=...` and `refresh_token=...` (also accepted:
`Access token: ...`, the OAuth JSON answer, or just the two tokens on two lines; `#` lines are notes). Menu 1 and
menu 5 read it and run the refresh test IN THE BACKGROUND the moment they open, while you answer the other
questions; nothing is asked. A renewed pair is written back to the file, so the next run starts fresh. When a token
is refused: a highlighted ALERT line (no sound), the file is re-read, the refresh is tried by the script itself (with
the file's refresh token when it changed), then a new access token from the file; only then you are asked (paste,
or update the file and press Enter). A token once refused is never tried again. No file = the old questions.

**Speed and memory for ~1000 instructions** (user, 2026-12-01). Bundles are built 6 at a time at the end of menu 1.
Sending is at most 2 runs at once (2026-12-04; it was ONE until then - scanned pages take a lot of memory in
Mission Control). Menu 5 never opens
the big bundle files to list them: their summaries are in `<run>\bundle_index.json` (a bundle missing there is read
once and added). The CSV logs stay open for the whole menu 5 (one open on S:, flushed per row), the already-done log
takes a bundle in one write, and the console's event log file stays open. A run is looked at after 1, 2, 3 s, then
every 4 s. Menu 5 runs inside the menu's own Python (no second start from S:). A pasted token is echoed in one go.
| `bundles.py` | Groups the instructions, builds each bundle, checks it before it may be sent |
| `results_workbook.py` | `Mission Control results <run>.xlsx` from the results read back |
| `ccla_prepare_documents.py` | Turns each case file into the entries the workflow expects (also usable on its own: `python ccla_prepare_documents.py <file> ...`) |

<!-- Follow the work from preparing complete cases to submitting the chosen bundles. -->
## The two steps

1. **Menu 1 (full run) prepares.** Nothing is sent. While System 1 is still downloading later cases, each finished
   case is prepared at once: its files (once per Document ID, in parallel) and its Audit Trail text. These are saved
   in `RUNTIME_ROOT\mission-control\<run>\prepared\`. When **every** case of the run is settled (the document map and
   relationship map are written), the bundles are built, checked and saved **in full**:
   - `RUNTIME_ROOT\mission-control\<run>\bundles\<groupId>.json`: ready to send;
   - `RUNTIME_ROOT\mission-control\<run>\held\<groupId>.json`: failed a check; never sent.
2. **Menu 5 sends.** Pick a prepared run (Enter = the newest). The bundles not sent yet are listed **biggest
   first**: number, size of its files (MB), documents, instructions, bundle name, and `big: backup route` when its
   request will likely be over the size limit (files + a third for base64; the exact size is measured at send time).
   Then choose which to send:

   | Type | Sends |
   |---|---|
   | Enter or `all` | all of them |
   | `1,3,5-8` | those numbers |
   | `first 3` / `last 3` | the 3 biggest / the 3 smallest |
   | `not 2,4` | all except those |
   | `under 5` / `over 5` | those up to / above 5 MB |
   | `none` | nothing |

   You confirm the choice (Enter = yes, `n` = choose again). Only then is the token asked. The chosen bundles go
   **smallest first**, **2 runs at most at once** (see Speed above). The ones not chosen stay ready for the next menu 5. No BAM Report
   question.
   - **Each bundle (since 2026-12-03)**: sent by its route (above). Then its run is read (step 3) until it is `Completed`,
     `Failed` or `Cancelled`, **up to 45 minutes** (Mission Control can restart a run from the start, so long waits
     are normal), and only then does the next bundle go. A group is never re-sent while its run is Pending/Running.
   - **Out of memory**: the same body is never sent twice. An inline run that ends `Failed` with
     `OutOfMemoryException` goes once more by the backup route (when flow 1 is set up); failing again, it is logged as
     failed and the next bundle goes. **Any other failure is not re-sent**: logged, and the next bundle goes.
   - **Over 45 minutes**: labelled `Run didn't complete in more than 45 minutes. Please review inside Mission
     Control` (results file + workbook "Not finished"); never sent again by itself.
   - **`run_log.csv`** beside `sent_log.csv`: one line per run - `groupId, runId, route` (inline / pre-converted),
     `workflowVersion, status, seconds, documents` (number of `documents[]` entries), `uniqueFiles`, `filesMB` (before
     base64), `requestMB` (the whole request), the count of `CONVERSION FAILED` and of `[Page N: blank or unreadable`
     in the final output, and `fileWarning` (yes/no). The same line is shown on screen. Where the run carries its
     version is *Proposed* (`workflowVersion`, `version` or `workflow.version`; else `unknown`).
   - **`poll_log.csv`**: every look at a run - what came back (its status, else the HTTP code or error), its size in
     bytes and how long it took.
   - **The token** (`mission_control_auth = token`, the default) is taken from `MC_TOKEN` if it is set, else you
     paste it when asked. What you paste is SHOWN (user, 2026-12-01: to check it is the right one), then one check
     line: its length, first/last characters and when it expires (an old, expired token says so). Never saved or
     logged. A pasted `Bearer ` prefix is removed.
   - **The refresh token** (optional, asked right after; or `MC_REFRESH_TOKEN`; Enter = none): on 401/403 the script
     renews the access token by itself, as Insomnia does (`grant_type=refresh_token` to the token address; a new
     refresh token that comes back replaces the old one, in memory only). The token address, client ID and scope come
     from setup (`mission_control_token_url` / `_client_id` / `_scope`: Insomnia's Auth tab, OAuth 2.0 fields Access
     Token URL, Client ID, Scope; a token pasted there is refused) or, when empty, from the access token itself (issuer, `azp`/`appid`, `scp`). If the renewal is refused, the reason is
     printed and you are asked to paste a fresh token as before.
   - **HTTP 401/403** (token wrong or expired; it now lasts while you stay signed in to Mission Control): with no
     working refresh token you are asked ONCE for a fresh token (shown), whichever bundle met it, and the work goes on where it stopped (started
     runs are read again, never re-sent). Enter with no token stops; choose menu 5 again later: bundles already sent
     are skipped, runs still going are waited for first.
   - **Test one bundle:** `Run.cmd test-bundle "<path of a bundles\<groupId>.json file>"` (same as
     `mission_control.py send --bundle <file>`): send and read that one bundle, with IDs, statuses and timings on
     screen. Its answer is saved as `<run>\<groupId>.test-result.json`; nothing else is written (no sent_log,
     run_log, already-done log, results or workbook), so the bundle still counts as not sent.
3. **Results** (always, since 2026-12-01: the flows used are already approved). Menu 5 brings each run's final
   answer back:
   - first the runs sent by an earlier menu 5 that have no result yet are waited for (up to 45 minutes each), then
     each bundle is sent and its run read every 4 s until it is `Completed` / `Failed` / `Cancelled`. Any other
     status is shown once and waited on. Ctrl+C stops menu 5: a run already started goes on in Mission Control and
     the next menu 5 waits for it first. A look that times out or gets an error is **unknown** (never "Running"),
     shown each time with its HTTP code or error; **5 unknown looks in a row** = stop waiting, labelled `check Mission
     Control by hand: <runId>` (workbook "Not finished"). Reading waits up to 120 s (a run's details hold its whole
     input twice: slow).
   - the address: `GET .../api/mission-control/teams/<team>/workflow-runs/<runId>`, the server and team taken from the
     trigger address (it must be the standard `.../integrations/teams/<team>/workflows/<workflow>/trigger`), the same
     token. The first answer's top-level keys (never data) are shown, because the shape is not verified yet.
   - the review: the `finalOutput` variable, else the `Return final file` End node's text. A run that `Failed`, or
     that took the technical-failure route, is **failed in MC**: menu 5's list shows it again (marked) so you can pick
     it; menu 1's automatic "send too" never re-sends it (user, 2026-12-03).
   - **file warning**: the workflow's own `fileWarning`, kept as it comes.
   - saved: `RUNTIME_ROOT\mission-control\<run>\results\<groupId>.json` (the review and the whole run) and
     **`CASES_ROOT\Mission Control results <run>.xlsx`**, rewritten at the end of every menu 5 (open in Excel -> a
     time-stamped copy beside it). Aptos 11, two Excel tables:
     - **Review**: one row per instruction, those that need a person first (Fail, MC failed, Review / Not finished,
       Still running, Pass): status coloured, case, client, work type, accounts, received / completed, within SLA (No in red),
       processor, authoriser, comment, number of findings, challenger note, file check (a warning in amber: someone
       must read that file by hand), date checked, bundle.
     - **Findings**: one row per finding: case, status, finding, expected value, register value, client, account
       (from the run's plan, else the review's accounts), work type. Table style Dark 9 without banded rows: each
       instruction's rows share one fill, alternating #F2F2F2 / #E9F2FB per instruction; Status keeps its colours.
   - Customer data: it stays on the approved storage; never committed or uploaded. The already-done log still only
     says "sent".

<!-- Use the grouping rules here to understand why cases are reviewed together. -->
## Which instructions go together

- **One bundle = one customer (Client Number) + one Sub Worktype** (System 1's value, compared loosely).
  `groupingRules` = `["same_client_id", "same_sub_worktype"]`.
- Only the Sub Worktypes in `mission_control_in_scope` are bundled. The default list is Change of Signature,
  Change of Correspondent, Change of Mandate, Change of Bank Details and Change of Address; you can edit it in setup.
  Other types (for example CDD Mandate) are still downloaded, so the maps stay complete, but they are reported as
  **not for Mission Control** and never sent.
- An instruction whose BAM Report `Workstep` is not `END` is left out.
- **Whole bundle or nothing.** If any instruction of a bundle is not ready after System 1's usual retry (held,
  waiting, not handed over), or has no Client Number or documents table, the **whole bundle is held** and none of it
  is sent.
- A document shared with **another Sub Worktype** of the same customer: the bundles stay apart. The link is listed in
  `groupMap.crossBundleLinks`. A document shared with **another customer** is listed in
  `documentMap.crossCustomerSharedDocuments`. Bundles are never merged.

<!-- Use this list to see the information Mission Control receives for one group. -->
## What a bundle holds

`groupId` (`<run>-<client number>-<sub-worktype>`), `clientId`, `subWorktype`, `groupingRules`, `reviewDate` (the
run's day), `documentMap`, `groupMap`, `instructions`, `documents`, `registerSnapshots`, `registerSupportingEvidence`
(always `[]`).

- `instructions[]`: `instructionId`, `studioWorkTypeLabel`, `studioCreatedAt` / `receivedDate` / `endDate` (from the
  UK `dd/mm/yyyy hh:mm AM` dates to ISO; still UK local time, day and month never swapped), `auditHistory` (the Audit
  Trail PDF's text, page by page), `documents` (metadata only: `documentId`, `fileName`, `uploadedAt`,
  `mapOriginLabel` = `customer_likely` / `processor_likely` / `unknown`).
- `documents[]`: sent as saved. Each entry has exactly 7 fields, none missing or empty: `documentId`,
  `instructionId`, `fileName`, `fileType`, `uploadedAt`, `mapOriginLabel`, `contentBase64` (an unknown value is
  `"unknown"`: a missing one shows as literal `{{doc.…}}` text in the file's header; only an unreadable file's
  `contentBase64` is `""`).
  - **One entry per instruction**: the workflow's Interpreter only uses documents whose `instructionId` matches its
    instruction, so a file of two instructions is sent twice, once with each `instructionId`. Only **exact
    duplicates** are dropped: the same file bytes (SHA-256) with the same `instructionId` (`bundles.run_documents`).
  - **`fileType`** is one of: `application/pdf`, the `.xlsx` and `.docx` types, `text/csv`, `text/html`,
    `text/plain`, `application/json`. The merged workflow has **no image route**: every image is wrapped in a PDF
    (without Pillow it goes as the image and is flagged: CONVERSION FAILED); ppt/pptx become PDF (LibreOffice); old
    Office files become xlsx/docx (LibreOffice); `.eml` becomes text plus one entry per attachment. Anything else is
    sent as it is and the workflow marks it CONVERSION FAILED.
  - **Images in PDF** (run c445b681: a 4000×3000 px photo at 72 dpi made a 55×41-inch page, rejected as
    `image_parse_error`): a side over 2480 px is scaled down to 2480 px (proportions kept, LANCZOS), each page RGB or
    L stored as JPEG quality 85, PDF resolution `max(longest side px / 11.69, 150)` - every page of a multi-page TIFF
    too. pypdf then checks every page's MediaBox is at most 842 pt on its longest side (else a `fileIssue`).
  - **Long PDFs** (a 34-page scan became about 34 MB of page images in Mission Control): over 10 pages = parts of up
    to 10 pages, each its own entry with the same `documentId`, `instructionId`, `uploadedAt`, `mapOriginLabel`, and
    `fileName` `<original name> (pages 11-20 of 34)` (page markers restart at 1 in each part). A PDF pypdf cannot
    read is sent whole.
- **Audit Trail without text:** the PDF is sent as document `AUDIT-<instructionId>` and `auditHistory` says
  `AUDIT TRAIL SUPPLIED AS DOCUMENT AUDIT-<id> (text extraction failed)`. A case file whose name contains "Audit"
  (it starts with a Document ID) is an ordinary document.
- **Locked or damaged files** (empty, password-protected PDF or Office file, damaged PDF/image, unsupported type) are
  still sent as they are, so Mission Control reports them as unreadable. They are listed for the agents in
  `documentMap.fileIssues` (`documentId`, `instructionId`, `fileName`, `issue`). They **never** hold the bundle.
- `registerSnapshots[]`: one per account of the bundle's **own** instructions (never every account of the customer):
  `accountRef`, `customerId`, `snapshotTakenAt` (the profile's own `retrievedUtc`; if it is missing, the file's time
  with `snapshotTimeApproximate: true`), `profile` (the `_Complete_Account_Profile.json`, unchanged).
- `documentMap`: this bundle's instructions and documents from the run's document map (without the BAM row, folder
  paths and System 1 warnings), its groups, `crossCustomerSharedDocuments`, `fileIssues`.
- `groupMap`: the customer's entry and each instruction's entry from the relationship map, plus `crossBundleLinks`.
- A file in the case folder that is not in its documents table is **not** sent (noted on the console).

<!-- These are the conditions a bundle must pass before the sender can submit it. -->
## Checks before a bundle may be sent

Required fields present; `documents` is a list; every document belongs to an instruction of the bundle; every
`contentBase64` decodes; every `documentId` matches the start of its file name (`AUDIT-`, `NOID-` and e-mail
attachments `-ATT<n>` excepted); every instruction has the bundle's client and Sub Worktype. A failed check holds
**that bundle only** (saved in `held\`); the others go.

<!-- Follow what happens from selecting bundles to receiving review results. -->
## The send

```
POST <mission_control_url>           (the workflow's /trigger address, from its Endpoint button)
Content-Type: application/json
Authorization: Bearer <token>
{"triggerInput": "<the bundle as ONE JSON string>"}      ->  202 {"runId": ..., "status": "Pending"}
```

The workflow is asynchronous: each run is read back by GET (step 3). `RUNTIME_ROOT\mission-control\<run>\sent_log.csv` keeps
`groupId, runId, httpStatus, sentAt` (IDs only). Every instruction of a sent bundle goes in the already-done log.

| Outcome | Meaning |
|---|---|
| sent | Mission Control accepted it (2xx); its `runId` is logged |
| uncertain | no answer in time after sending: it may have arrived. It is never re-sent by itself; check Mission Control, then delete its line in `sent_log.csv` to send it again |
| failed | refused (4xx) or unreachable after 3 tries; the next bundle goes |
| refused | 401/403 and no fresh token given: sending stops (menu 5 again later) |

<!-- This section explains the report produced alongside the collection work. -->
## Daily report (menu 1)

| Outcome | Meaning |
|---|---|
| prepared in a Mission Control bundle (send with menu 5) | in a bundle that passed its checks |
| held - its Mission Control bundle is incomplete | another instruction of its bundle was not retrieved |
| not for Mission Control (Sub Worktype not in scope) | downloaded, never sent |
| NOT sent to Mission Control - failed | the maps could not be made, or its bundle failed a check |

<!-- This section lists the extra tools this part needs for handling documents. -->
## Packages

`pypdf` (Audit Trail text, locked-PDF check, long-PDF split, page-size check) and `Pillow` (images to PDF) are
installed by setup into `RUNTIME_ROOT\deps`, next to the other packages. They are optional: if they cannot be
installed, each Audit Trail is sent as a document, long PDFs go whole and each image as itself (CONVERSION FAILED). Temporary files (LibreOffice, `.msg`) go to `RUNTIME_ROOT\tmp`, never the
system drive. `.msg` e-mails need `extract_msg`, which is not installed. Without it they are sent as they are.

`Run.cmd check` (menu 7) shows whether `pypdf` is available and whether the endpoint answers. Nothing is sent.

<!-- This section records work the existing workflow does not cover. -->
## Not done yet

- Approval to
  send real customer data, and long-lived credentials (a service account): see the brief's blockers.
- The read answer's shape is taken from a downloaded run trace, not yet from a real GET.
