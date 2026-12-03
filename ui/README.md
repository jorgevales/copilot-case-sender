# CCLA AI - Statics Daily Oversight (the UI)

A window for the same pipeline as the menu. **`Run.cmd ui`** starts `ui/server.py` (stdlib only, the embedded Python,
this computer only: `127.0.0.1:8765`) and opens it in the browser. Keep that console window open while you use it.

| Screen | What it does | Same as |
|---|---|---|
| Overview | Live diagram of the connected systems + the latest run's instruction mapping | - |
| New run | BAM Report (newest in the folder, a list, or drag and drop) -> what to run -> which cases (the 10 run choices) -> done before -> Start; full run: "send to Mission Control when ready" | menu 1-4 |
| Live run | Flow with counters, case cards (in progress / complete / held + why), activity, console, hold-to-stop | the run's console |
| Mission Control | A prepared run's bundles biggest first; tick and send (one run at a time); results red / yellow / green with a details sheet | menu 5 |
| Relationship map | Per customer: instructions linked strong / likely / possible, with the reasons | `relationship_map.json` |
| Daily report | "Needs you" first, then every BAM Report row and why | `daily-report-<run>.csv` |

**How it drives the pipeline.** It starts `orchestrator/run_pipeline.py run --mode ... --report ... --scope ... --again
... [--send-too yes|no]` and `3_mission_control/mission_control.py send --run <run> --groups <ids>` with
`DAILY_REVIEW_UI=1`: their lines arrive at once, and every question they ask (press Enter after signing in, a refused
token ...) appears as a card whose answer goes to their stdin. Progress comes from the files described in
`shared/pipeline.py`. Stop = the run's `control\stop.json` (the same safe stop as the parts use). One job at a time.
Setup, Check and Clean stay in the console (menu 6-8).

**Safety.** Loopback only; another host name is refused; every POST needs the `X-CCLA` header. Uploads: `.xlsx` only,
into the BAM Reports folder, never over an existing file.

**Rebuilding the page** (laptop only, needs Node): `bash ui/web/build.sh <folder outside OneDrive>` builds `ui/web`
into `ui/static`, which is committed - the VDI needs no Node. `ui/web` is Next.js + Tailwind + framer-motion.

*Locally verified* (synthetic data, a stand-in run, `tests/test_ui.py`); *Proposed* until a VDI run: the real
pipeline's prompts as cards, the stop from the UI, Edge opening the page.
