# CCLA AI - Statics Daily Oversight (the UI)

A window for the same pipeline as the menu. **`Run.cmd ui`** starts `ui/server.py` (stdlib only, the embedded Python,
this computer only: `127.0.0.1:8765`) and opens it in the browser. Keep that console window open while you use it.

| Screen | What it does | Same as |
|---|---|---|
| Overview | Live diagram of the connected systems + the latest run's documents map (customers Mission Control is working on first) | - |
| New run | BAM Report (newest in the folder, a list, or drag and drop) -> what to run -> which cases (the 10 run choices) -> done before -> Start; full run: "send to Mission Control when ready" | menu 1-4 |
| Live run | Flow with counters, case cards (in progress / complete / held + why), activity, console, hold-to-stop | the run's console |
| Mission Control | A prepared run's bundles biggest first; tick and send (one run at a time); results red / yellow / green with a details sheet | menu 5 |
| Documents map | Per customer, one lane per Sub Worktype (= one Mission Control bundle) coloured by its state; instructions linked "Same document" / "Related", with the reasons; instructions that arrived together sit closer | `relationship_map.json` + the run's Mission Control files |
| Daily report | "Needs you" first, then every BAM Report row and why | `daily-report-<run>.csv` |

**How it drives the pipeline.** It starts `orchestrator/run_pipeline.py run --mode ... --report ... --scope ... --again
... [--send-too yes|no]` and `3_mission_control/mission_control.py send --run <run> --groups <ids>` with
`DAILY_REVIEW_UI=1`: their lines arrive at once, and every question they ask (press Enter after signing in, a refused
token ...) appears as a card whose answer goes to their stdin. Progress comes from the files described in
`shared/pipeline.py`. Stop = the run's `control\stop.json` (the same safe stop as the parts use). One job at a time.
Setup, Check and Clean stay in the console (menu 6-8).

**Mission Control states, the same on every screen.** Not sent (grey) · Waiting (light blue) · In Mission Control
(dark blue, a light running round its edge + a clock) · Pass / Review / Fail (green / amber / red; each instruction
also gets its own colour from the result) · Not finished / Check in Mission Control (amber). A bundle sent more than
50 minutes ago with no result, and no send running, shows "Not finished" (never a clock counting for ever). The state
is read from the files, so a send started from menu 5 in the console shows too.

**One window per port.** A second `Run.cmd ui` takes the next free port (8766 ...) instead of sharing 8765 with the
first (Windows allowed that by default, and the browser then talked to whichever answered).

**Safety.** Loopback only; another host name is refused; every POST needs the `X-CCLA` header. Uploads: `.xlsx` only,
into the BAM Reports folder, never over an existing file.

**Rebuilding the page** (laptop only, needs Node): `bash ui/web/build.sh <folder outside OneDrive>` builds `ui/web`
into `ui/static`, which is committed - the VDI needs no Node. `ui/web` is Next.js + Tailwind + framer-motion.

**Prototype: documents map timeline** (`ui/prototypes/documents-map-timeline.html`, open it in a browser; made-up data,
~100 instructions). The agreed next look for the Documents map, built from the detailed BAM report + the documents
tables after System 1: one client at a time (type or pick the client number; Sub Worktype dropdown; Date received
dropdown, as a client can send different types on different days; hide voided), rows = Sub Worktype, columns = date +
time (within 15 min share a left edge, headed e.g. "Thu 3 Dec · 10:02 – 10:05"), voided instructions dashed and without
documents. One line out of each instruction; instructions in the same column sharing a document share one line;
arms branch into each document near the end; every piece of line lights only for the links it really carries.
Click = focus on one instruction, Ctrl + click = pick several; a document opens its preview in a panel on the right
("Unable to preview this document type, please review in System 1" when it cannot be shown). Not wired to real data
yet - *Proposed*.

*Locally verified* (synthetic data, a stand-in run, `tests/test_ui.py`); *Proposed* until a VDI run: the real
pipeline's prompts as cards, the stop from the UI, Edge opening the page.
