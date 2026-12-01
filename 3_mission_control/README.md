# System 3 — Mission Control (bundles)

`mission_control.py` packs the run's cases into **bundles** for the company's Mission Control review workflow
("CCLA Daily Statics Oversight AI Review") and sends them to its trigger. It is the default System 3 (setting
`reviewer = mission_control`). Agreed with the user on 2026-11-30.

| File | What it does |
|---|---|
| `mission_control.py` | `run --pipeline` (menu 1: prepares), `send` (menu 5; `send --run <name> --all` = menu 1 "send too"), `check` (menu 7) |

**Menu 1 can send too** (user, 2026-12-01). Right after the plan, before any retrieval starts: "Send the bundles to
Mission Control at the end of this run too? Enter = yes, n = prepare only". Yes = both tokens are pasted now (shown),
the **refresh is tested at once** and the route printed — `ROUTE: AUTOMATIC` (the refresh worked; the token renews
itself) or `ROUTE: MANUAL` (no / refused refresh token: paste a fresh token when asked) — and how many bundles at
once. Once System 1 + 2 are done and the bundles are built, every bundle of the run is converted, sent and its result
read, with no more questions (`send --run <run> --all`; the tokens go to that process's environment only, never a
file). A stopped run sends nothing: use menu 5. Menu 5 does the same refresh test the moment the tokens are given.

**Token file** (user, 2026-12-01, no pasting): `mission_control_tokens.txt` in this folder (beside
`sender_config.json`; git-ignored - VDI only). Two lines: `access_token=...` and `refresh_token=...` (also accepted:
`Access token: ...`, the OAuth JSON answer, or just the two tokens on two lines; `#` lines are notes). Menu 1 and
menu 5 read it and run the refresh test IN THE BACKGROUND the moment they open, while you answer the other
questions; nothing is asked. A renewed pair is written back to the file, so the next run starts fresh. When a token
is refused: a highlighted ALERT line (no sound), the file is re-read, the refresh is tried by the script itself (with
the file's refresh token when it changed), then a new access token from the file; only then you are asked (paste,
or update the file and press Enter). A token once refused is never tried again. No file = the old questions.

**Speed for ~1000 instructions** (user, 2026-12-01). Workers side by side: bundles (`mission_control_parallel`,
default 4; menu 5 asks), document conversions for all bundles together (`mission_control_convert_parallel`, 6),
results read (`mission_control_read_parallel`, 8) - and results are read WHILE the bundles are still being sent.
Bundles are built 6 at a time at the end of menu 1. Menu 5 never opens the big bundle files to list them: their
summaries are in `<run>\bundle_index.json` (a bundle missing there is read once and added). The CSV logs stay open
for the whole menu 5 (one open on S:, flushed per row), conversion_log.csv is read once (not before every document),
the already-done log takes a bundle in one write, and the console's event log file stays open. A conversion is looked
at after 1, 2, 3 s, then every 4 s. Menu 5 runs inside the menu's own Python (no second start from S:). A pasted token
is echoed in one go.
| `bundles.py` | Groups the instructions, builds each bundle, checks it before it may be sent |
| `results_workbook.py` | `Mission Control results <run>.xlsx` from the results read back |
| `ccla_prepare_documents.py` | Turns each case file into the entries the workflow expects (also usable on its own: `python ccla_prepare_documents.py <file> ...`) |

## The two steps

1. **Menu 1 (full run) prepares.** Nothing is sent. While System 1 is still downloading later cases, each finished
   case is prepared at once: its files (once per Document ID, in parallel) and its Audit Trail text. These are saved
   in `RUNTIME_ROOT\mission-control\<run>\prepared\`. When **every** case of the run is settled (the document map and
   relationship map are written), the bundles are built, checked and saved **in full**:
   - `RUNTIME_ROOT\mission-control\<run>\bundles\<groupId>.json`: ready to send;
   - `RUNTIME_ROOT\mission-control\<run>\held\<groupId>.json`: failed a check; never sent.
2. **Menu 5 sends.** Pick a prepared run (Enter = the newest). The bundles not sent yet are listed **biggest
   first**: number, size of its files (MB), documents, instructions, bundle name, and a mark when over the warning size.
   Then choose which to send:

   | Type | Sends |
   |---|---|
   | Enter or `all` | all of them |
   | `1,3,5-8` | those numbers |
   | `first 3` / `last 3` | the 3 biggest / the 3 smallest |
   | `not 2,4` | all except those |
   | `under 5` / `over 5` | those up to / above 5 MB |
   | `none` | nothing |

   You confirm the choice (Enter = yes, `n` = choose again). Then: **How many bundles at once?** (Enter = the setting
   `mission_control_parallel`, default 1; try more on the VDI to learn Mission Control's limits). Only then is the
   token asked. The chosen bundles go **smallest first**. The ones not chosen stay ready for the next menu 5. No BAM
   Report question.
   - **Each bundle (since 2026-12-01)**: Mission Control cannot run the conversion workflow from inside the review
     workflow, so this script connects the two:
     1. every unique `documentId` of the bundle goes, one file at a time, to the **conversion workflow** (setting
        `mission_control_convert_url`) as one object `{documentId, instructionId, fileName, fileType, uploadedAt,
        mapOriginLabel, contentBase64}`; the run is read every 4 s (max 15 minutes) and its `convertedDocument`
        variable is the text;
     2. a run that `Failed`, has no text, says `CONVERSION FAILED`, or is not finished in 15 minutes gets the
        workflow's own note, written here (`=== DOCUMENT <id> ===` header, `conversion: CONVERSION FAILED - ...`);
     3. the WHOLE text goes into `instructions[i].documents[j].markdown` of every instruction that lists that
        document; for another instruction only its header line `instructionId: ...` changes. E-mail attachments
        (`<id>-ATT<n>`) and an Audit Trail sent as a document (`AUDIT-<id>`) get their own entry in their
        instruction's `documents`;
     4. the top-level `documents` is sent as `[]`: no file content ever goes to the review workflow;
     5. the review is sent, and the next bundle starts. Every review is read at the end (step 3).
   - Converted text is kept only in `RUNTIME_ROOT\mission-control\<run>\converted\<documentId>.md` (never in a
     log), so a document is converted once per run, even when several bundles hold it. A failed conversion is not
     kept: the next menu 5 tries it again. `conversion_log.csv` beside `sent_log.csv` keeps groupId, documentId,
     runId, status, seconds (IDs only). A conversion started earlier and never finished (stopped, refused token) is
     read again by its runId, never started twice.
   - A bundle whose files are bigger than `mission_control_warn_mb` (default 5 MB) is warned about but still sent.
   - **The token** (`mission_control_auth = token`, the default) is taken from `MC_TOKEN` if it is set, else you
     paste it when asked. What you paste is SHOWN (user, 2026-12-01: to check it is the right one), then one check
     line: its length, first/last characters and when it expires (an old, expired token says so). Never saved or
     logged. A pasted `Bearer ` prefix is removed.
   - **The refresh token** (optional, asked right after; or `MC_REFRESH_TOKEN`; Enter = none): on 401/403 the script
     renews the access token by itself, as Insomnia does (`grant_type=refresh_token` to the token address; a new
     refresh token that comes back replaces the old one, in memory only). The token address, client ID and scope come
     from setup (`mission_control_token_url` / `_client_id` / `_scope`, copied from Insomnia's OAuth 2 tab) or, when
     empty, from the access token itself (issuer, `azp`/`appid`, `scp`). If the renewal is refused, the reason is
     printed and you are asked to paste a fresh token as before.
   - **HTTP 401/403** (token wrong or expired; it now lasts while you stay signed in to Mission Control): with no
     working refresh token you are asked ONCE for a fresh token (shown), whichever bundle met it, and the work goes on where it stopped (started
     runs are read again, never re-sent). Enter with no token stops; choose menu 5 again later: bundles already sent
     are skipped, conversions already done are reused, results not read yet are collected.
   - **Test one bundle:** `Run.cmd test-bundle "<path of a bundles\<groupId>.json file>"` (same as
     `mission_control.py send --bundle <file>`): convert, send and read that one bundle, with IDs, statuses and
     timings on screen. Its answer is saved as `<run>\<groupId>.test-result.json`; nothing else is written (no
     sent_log, already-done log, results or workbook), so the bundle still counts as not sent. Converted text is
     cached as usual.
3. **Results** (always, since 2026-12-01: the flows used are already approved). Menu 5 brings each review's final
   answer back:
   - first one look at the runs sent earlier without a result, then the sending, then every 4 s a look at each sent
     run until it is `Completed` / `Failed` / `Cancelled`. Any other status is shown once and waited on. A run still
     going after 10 minutes, or when you press Ctrl+C, is collected by a later menu 5. Three "not found" answers
     (404) in a row: given up.
   - the address: `GET .../api/mission-control/teams/<team>/workflow-runs/<runId>`, the server and team taken from the
     trigger address (it must be the standard `.../integrations/teams/<team>/workflows/<workflow>/trigger`), the same
     token. The first answer's top-level keys (never data) are shown, because the shape is not verified yet.
   - the review: the `finalOutput` variable, else the `Return final file` End node's text. A run that `Failed`, or
     that took the technical-failure route, is **failed in MC**: menu 5 lists it again (marked) so you can re-send it.
   - **file warning**: the review workflow now always returns `none`. When any conversion of the bundle failed, this
     script sets `fileWarning` to `WARNING - one or more files could not be read. See the 'Unreadable file' findings
     and check those files manually before relying on this review.` and adds `conversionFailures` (documentIds);
     `review` is never changed. A failed document without an `Unreadable file` finding in the review is a **check
     failure**: a `CHECK FAILURE` line on screen and in `conversion_log.csv`.
   - saved: `RUNTIME_ROOT\mission-control\<run>\results\<groupId>.json` (the review and the whole run) and
     **`CASES_ROOT\Mission Control results <run>.xlsx`**, rewritten at the end of every menu 5 (open in Excel -> a
     time-stamped copy beside it). Aptos 11, two Excel tables:
     - **Review**: one row per instruction, those that need a person first (Fail, MC failed, Review, Still running,
       Pass): status coloured, case, client, work type, accounts, received / completed, within SLA (No in red),
       processor, authoriser, comment, number of findings, challenger note, file check (a warning in amber: someone
       must read that file by hand), date checked, bundle.
     - **Findings**: one row per finding: case, status, finding, expected value, register value, client, work type.
   - Customer data: it stays on the approved storage; never committed or uploaded. The already-done log still only
     says "sent".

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

## What a bundle holds

`groupId` (`<run>-<client number>-<sub-worktype>`), `clientId`, `subWorktype`, `groupingRules`, `reviewDate` (the
run's day), `documentMap`, `groupMap`, `instructions`, `documents`, `registerSnapshots`, `registerSupportingEvidence`
(always `[]`).

- `instructions[]`: `instructionId`, `studioWorkTypeLabel`, `studioCreatedAt` / `receivedDate` / `endDate` (from the
  UK `dd/mm/yyyy hh:mm AM` dates to ISO; still UK local time, day and month never swapped), `auditHistory` (the Audit
  Trail PDF's text, page by page), `documents` (metadata only: `documentId`, `fileName`, `uploadedAt`,
  `mapOriginLabel` = `customer_likely` / `processor_likely` / `unknown`).
- `documents[]`: one entry per (instruction, document): the same `documentId` twice when two instructions of the
  bundle hold it, each copy with its own `instructionId`. The file content is in `contentBase64` here only. This is
  the SAVED bundle: menu 5 sends these entries to the conversion workflow, and the review gets `documents: []` with
  the converted text in `instructions[].documents[].markdown`.
  `fileType` is one of the values the workflow routes on. Images are wrapped in a PDF; with LibreOffice installed,
  old Office files are converted; `.eml` is turned into text plus one entry per attachment. Anything else is sent as
  it is (the workflow then marks it CONVERSION FAILED).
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

## Checks before a bundle may be sent

Required fields present; `documents` is a list; every document belongs to an instruction of the bundle; every
`contentBase64` decodes; every `documentId` matches the start of its file name (`AUDIT-`, `NOID-` and e-mail
attachments `-ATT<n>` excepted); every instruction has the bundle's client and Sub Worktype. A failed check holds
**that bundle only** (saved in `held\`); the others go.

## The send

```
POST <mission_control_url>           (the workflow's /trigger address, from its Endpoint button)
Content-Type: application/json
Authorization: Bearer <token>
{"triggerInput": "<the bundle as ONE JSON string>"}      ->  202 {"runId": ..., "status": "Pending"}
```

Both workflows are asynchronous: each run is read back by GET (step 3). `RUNTIME_ROOT\mission-control\<run>\sent_log.csv` keeps
`groupId, runId, httpStatus, sentAt` (IDs only). Every instruction of a sent bundle goes in the already-done log.

| Outcome | Meaning |
|---|---|
| sent | Mission Control accepted it (2xx); its `runId` is logged |
| uncertain | no answer in time after sending: it may have arrived. It is never re-sent by itself; check Mission Control, then delete its line in `sent_log.csv` to send it again |
| failed | refused (4xx) or unreachable after 3 tries; the next bundle goes |
| refused | 401/403 and no fresh token given: sending stops (menu 5 again later) |

## Daily report (menu 1)

| Outcome | Meaning |
|---|---|
| prepared in a Mission Control bundle (send with menu 5) | in a bundle that passed its checks |
| held - its Mission Control bundle is incomplete | another instruction of its bundle was not retrieved |
| not for Mission Control (Sub Worktype not in scope) | downloaded, never sent |
| NOT sent to Mission Control - failed | the maps could not be made, or its bundle failed a check |

## Packages

`pypdf` (Audit Trail text, locked-PDF check) and `Pillow` (images to PDF) are installed by setup into
`RUNTIME_ROOT\deps`, next to the other packages. They are optional: if they cannot be installed, each Audit Trail is
sent as a document and each image as itself. Temporary files (LibreOffice, `.msg`) go to `RUNTIME_ROOT\tmp`, never the
system drive. `.msg` e-mails need `extract_msg`, which is not installed. Without it they are sent as they are.

`Run.cmd check` (menu 7) shows whether `pypdf` is available and whether the endpoint answers. Nothing is sent.

## Not done yet

- Approval to
  send real customer data, and long-lived credentials (a service account): see the brief's blockers.
- The read answer's shape is taken from a downloaded run trace, not yet from a real GET.
