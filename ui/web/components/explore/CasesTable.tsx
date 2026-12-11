"use client"
import { motion } from "framer-motion"
import { Check, ChevronDown, ChevronUp, PanelRight, Search, X } from "lucide-react"
import { ReactNode, useMemo, useState } from "react"
import { get, post, spring, usePoll } from "@/lib/api"
import { allCases, barRows, caseTable, filterRows, Filters, NO_FILTERS, Population, QC_DEALING, Row } from "@/lib/explore"
import { Button, cx } from "../ui"

// The Population module's first view: every static and dealing case in one table, coloured, sortable, with filters
// that combine (e.g. PSDF + not linked + same customer).  Colours (user, 2026-12-11): linked static + dealing = soft
// red row, ROLE:QCOfficer = violet, PSDF = the account cell in navy, Investment fund = soft yellow, a Client Number with
// 2+ cases = its own soft colour.  Filter bar cream, the table a much lighter cream (user, 2026-12-11); the System 1 side bar\n// stays black.  Opens on the
// "QC Dealing" view (dealing, not linked, QC Officer).

type Table = { headers: string[]; rows: string[][] }
const PAGE = 150                                          // rows drawn at once (a BAM report can hold thousands)
let keptFilters: Filters = QC_DEALING                     // survives switching screens, like the pasted reports

const COLS: [string, string, (r: Row) => string][] = [
  ["assigned", "Assigned to", (r) => r.f.assigned], ["stage", "Stage", (r) => r.f.stage], ["type", "Type", (r) => r.f.type],
  ["account", "Account number", (r) => r.f.account], ["fund", "Fund type", (r) => r.fundType],
  ["client", "Client number", (r) => r.client], ["sub", "Sub WorkType", (r) => r.f.sub], ["id", "Instruction ID", (r) => r.id],
]
const VIEWS: [string, Filters][] = [["QC Dealing", QC_DEALING], ["All cases", NO_FILTERS]]
const NAVY = "bg-[#dce5fb] text-[#1d2f66]"                    // light cream table: soft light blue, navy type
const GOLD = "bg-[#fbefc2] text-[#6b5200]"
const QC = "bg-[#ebe3ff] text-[#4a2a99] shadow-[inset_0_0_0_1px_rgb(124_92_214/.3)]"
const pill = "inline-flex h-6 items-center rounded-full px-2.5 text-[12px] font-medium whitespace-nowrap"
const hue = (i: number) => (i * 137.508 + 200) % 360   // golden angle: neighbouring clients get far-apart colours
const same = (a: Filters, b: Filters) => (Object.keys(a) as (keyof Filters)[]).every((k) => a[k] === b[k])

export function CasesTable({ p, actions, names }: { p: Population; actions: (t: Table, count: number) => ReactNode; names: { system1: string; system2: string } }) {
  const rows = useMemo(() => allCases(p), [p])
  const [f, setF] = useState<Filters>(keptFilters)
  const [sort, setSort] = useState({ k: "client", up: true })
  const [limit, setLimit] = useState(PAGE)
  const put = (x: Filters) => { keptFilters = x; setF(x); setLimit(PAGE) }
  const set = (x: Partial<Filters>) => put({ ...f, ...x })

  // one soft colour per Client Number that has 2+ cases
  const colour = useMemo(() => {
    const shared = [...new Set(rows.filter((r) => r.shared).map((r) => r.client))].sort()
    return new Map(shared.map((c, i) => [c, hue(i)]))
  }, [rows])
  const choices = useMemo(() => {
    const of = (get: (r: Row) => string) => {
      const m = new Map<string, number>()
      rows.forEach((r) => { const v = get(r); if (v) m.set(v, (m.get(v) || 0) + 1) })
      return [...m].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    }
    return { stage: of((r) => r.f.stage), type: of((r) => r.f.type), sub: of((r) => r.f.sub) }
  }, [rows])
  const shown = useMemo(() => {
    const get = COLS.find((c) => c[0] === sort.k)![2]
    const cmp = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" })
    return filterRows(rows, f).sort((a, b) => (sort.up ? 1 : -1) * cmp(get(a), get(b)) || cmp(a.client, b.client) || cmp(a.id, b.id))
  }, [rows, f, sort])
  const view = VIEWS.find(([, v]) => same(v, f))?.[0]

  return (
    <div>
      {/* cream bar: the one light surface on the page, so the filters are the first thing the eye finds */}
      <div className="rounded-2xl bg-[#f3efe6] p-5 text-[#1c1b18] shadow-[0_1px_2px_rgb(0_0_0/.3),0_18px_40px_-24px_rgb(0_0_0/.8)] [color-scheme:light]">
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <span className="eyebrow mr-1 text-[#7a7468]">View</span>
          {VIEWS.map(([name, v]) => (
            <button key={name} onClick={() => put(v)}
              className={cx("h-8 rounded-lg px-3.5 text-[13px] font-semibold transition-[background,color,box-shadow] duration-150",
                view === name ? "bg-[#1c1b18] text-[#f5f4f0] shadow-[0_4px_12px_-6px_rgb(0_0_0/.5)]" : "text-[#4f4b43] hover:bg-black/[.06]")}>
              {name}</button>
          ))}
          {!view && <span className="ml-1 text-[12.5px] text-[#7a7468]">Your own filters</span>}
          <QcBarButton rows={rows} names={names} />
        </div>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <Seg label="Case" value={f.kind} set={(v) => set({ kind: v })} options={[["", "All"], ["static", "Static"], ["dealing", "Dealing"]]} />
          <Seg label="Static + dealing" red value={f.linked} set={(v) => set({ linked: v })} options={[["", "All"], ["yes", "Linked"], ["no", "Not linked"]]} />
          <Seg label="Assigned" value={f.qc} set={(v) => set({ qc: v })} options={[["", "All"], ["yes", "QC Officer"], ["no", "Others"]]} />
          <Seg label="Account" value={f.psdf} set={(v) => set({ psdf: v })} options={[["", "All"], ["yes", "PSDF"], ["no", "Not PSDF"]]} />
          <Seg label="Customer" value={f.shared} set={(v) => set({ shared: v })} options={[["", "All"], ["yes", "Same client (2+)"], ["no", "Single case"]]} />
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <label className="relative min-w-60 flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-[#7a7468]" />
            <input value={f.text} onChange={(e) => set({ text: e.target.value })} spellCheck={false}
              placeholder="Search instruction ID, account, client or person" className={cx(INPUT, "w-full pl-9")} />
          </label>
          <Pick label="Every stage" value={f.stage} set={(v) => set({ stage: v })} options={choices.stage} />
          <Pick label="Every type" value={f.type} set={(v) => set({ type: v })} options={choices.type} />
          <Pick label="Every Sub WorkType" value={f.sub} set={(v) => set({ sub: v })} options={choices.sub} />
          {!same(f, NO_FILTERS) && <button onClick={() => put(NO_FILTERS)}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg px-3 text-[13px] font-medium text-[#4f4b43] transition-colors hover:bg-black/[.06] hover:text-[#1c1b18]">
            <X className="h-3.5 w-3.5" /> Clear filters</button>}
        </div>
      </div>

      <div className="mt-5 mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[12.5px] text-ink-3">
          <span className="text-[13.5px] text-ink-2"><span className="font-semibold text-ink tabular">{shown.length.toLocaleString()}</span> of {rows.length.toLocaleString()} cases</span>
          <Key swatch={<span className="h-3 w-5 rounded-[4px] bg-[#f8dcd6] shadow-[inset_2px_0_0_#d9534f]" />}>Linked static + dealing</Key>
          <Key swatch={<span className={cx(pill, QC, "h-4 px-1.5 text-[10px]")}>QC</span>}>ROLE:QCOfficer</Key>
          <Key swatch={<span className={cx("h-3 w-5 rounded-[4px]", NAVY)} />}>PSDF account</Key>
          <Key swatch={<span className={cx("h-3 w-5 rounded-[4px]", GOLD)} />}>Investment fund</Key>
          <Key swatch={<span className="flex">{[0, 1, 2].map((i) => <span key={i} className="-ml-1 h-3 w-3 rounded-full first:ml-0 ring-2 ring-night" style={{ background: `hsl(${hue(i)} 65% 82%)` }} />)}</span>}>Same client, 2+ cases</Key>
        </div>
        {actions(caseTable(shown), shown.length)}
      </div>

      <div className="overflow-hidden rounded-2xl bg-[#fcfaf5] text-[#1c1b18] shadow-[0_1px_2px_rgb(0_0_0/.3),0_18px_40px_-24px_rgb(0_0_0/.8)]">
        <div className="scroll-thin max-h-[72vh] overflow-auto">
          <table className="w-full text-left text-[12.5px]">
            <thead className="sticky top-0 z-10 bg-[#f3efe6]/95 text-[#6b665b] backdrop-blur-md">
              <tr>{COLS.map(([k, label]) => (
                <th key={k} className="px-3 py-2.5 font-medium whitespace-nowrap first:pl-5 last:pr-5">
                  <button onClick={() => setSort({ k, up: sort.k === k ? !sort.up : true })}
                    className={cx("inline-flex items-center gap-1 transition-colors hover:text-[#1c1b18]", sort.k === k && "text-[#1c1b18]")}>
                    {label}{sort.k === k && (sort.up ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />)}
                  </button>
                </th>))}
              </tr>
            </thead>
            <tbody>
              {shown.slice(0, limit).map((r, n) => {
                const h = colour.get(r.client)
                return (
                  <tr key={n + r.id + r.client} className={cx("border-t border-black/[.06] transition-colors duration-150",
                    r.linked ? "bg-[#f8dcd6] hover:bg-[#f4d0c8]" : "hover:bg-black/[.03]")}>
                    <td className={cx("py-2 pr-3 pl-5 whitespace-nowrap", r.linked && "shadow-[inset_3px_0_0_#d9534f]")}>
                      {r.qc ? <span className={cx(pill, QC)} title={r.f.assigned}>QC Officer</span> : <span className="text-[#4f4b43]">{r.f.assigned}</span>}
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap text-[#4f4b43]">{r.f.stage}</td>
                    <td className={cx("px-3 py-2 whitespace-nowrap", r.dealing ? "font-semibold" : "text-[#4f4b43]")}>{r.f.type}</td>
                    <td className={cx("px-3 py-2 font-mono text-[12px] whitespace-nowrap", r.psdf && NAVY)} title={r.psdf ? "PSDF account" : undefined}>{r.f.account}</td>
                    <td className={cx("px-3 py-2 whitespace-nowrap", r.fundType === "Investment" ? GOLD : "text-[#4f4b43]")} title={r.f.fund}>{r.fundType}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {h !== undefined ? <span className={cx(pill, "font-mono text-[12px]")} title={r.name}
                        style={{ background: `hsl(${h} 65% 88%)`, color: `hsl(${h} 55% 25%)`, boxShadow: `inset 0 0 0 1px hsl(${h} 45% 68% / .5)` }}>{r.client}</span>
                        : <span className="font-mono text-[12px] text-[#4f4b43]" title={r.name}>{r.client}</span>}
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap text-[#4f4b43]">{r.f.sub}</td>
                    <td className="py-2 pr-5 pl-3 font-mono text-[12px] whitespace-nowrap tabular">{r.id}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {!shown.length && <p className="px-5 py-12 text-center text-[13.5px] text-[#6b665b]">No case matches these filters.</p>}
        </div>
        {shown.length > limit && (
          <div className="flex items-center justify-center gap-3 border-t border-black/[.06] py-3 text-[13px] text-[#6b665b]">
            Showing {limit.toLocaleString()} of {shown.length.toLocaleString()}
            <button onClick={() => setLimit(limit + PAGE * 2)} className="rounded-lg px-3 py-1.5 font-medium text-[#1c1b18] transition-colors hover:bg-black/[.05]">Show more</button>
            <button onClick={() => setLimit(shown.length)} className="rounded-lg px-3 py-1.5 font-medium text-[#1c1b18] transition-colors hover:bg-black/[.05]">Show all</button>
          </div>
        )}
      </div>
    </div>
  )
}

const INPUT = "h-9 rounded-lg bg-white px-3 text-[13px] text-[#1c1b18] placeholder:text-[#8f897c] outline-none shadow-[inset_0_0_0_1px_rgb(0_0_0/.1)] transition-shadow hover:shadow-[inset_0_0_0_1px_rgb(0_0_0/.22)] focus:shadow-[inset_0_0_0_2px_#1c1b18]"

type BarState = { state?: string; step?: string; problem?: string; report?: string; running?: boolean; port?: number; needsReopen?: boolean
  tabs?: { tabs: number; system1: number; withBar: number } }
type Names = { system1: string; system2: string }

/** Sends the QC Dealing cases to the side bar on your System 1 pages and opens it (test and live).  The bar lives in the
 *  Edge with the debugging port from Settings (your own profile); an Edge open without it is reopened only after you
 *  confirm here (your tabs - this one too - come back). */
function QcBarButton({ rows, names }: { rows: Row[]; names: Names }) {
  const [state, setState] = useState<"" | "busy" | "ok">("")
  const [err, setErr] = useState("")
  const [ask, setAsk] = useState<number | null>(null)        // the port, while asking to reopen Edge
  const open = async (reopenEdge = false) => {
    setState("busy"); setErr(""); setAsk(null)
    try {
      const r = await post<{ needsReopen?: boolean; port?: number }>("qc-bar/start", { rows: barRows(rows), reopenEdge })
      if (r.needsReopen) { setAsk(r.port ?? 0); setState(""); return }
      setState("ok"); setTimeout(() => setState(""), 2500)
    } catch (e: any) {
      setState(""); setErr(e.message)
    }
  }
  // what the bar last saw (qc_bar.py writes it every 3 s): where it is, how many System 1 tabs show it, or why not
  const st = usePoll(() => get<BarState>("qc-bar/status").catch(() => null), 3000).data
  const tabs = st?.tabs
  const line = !st?.state ? "" : st.state === "failed" ? `Side bar stopped: ${st.problem || st.step}`
    : !st.running ? "Side bar is off"
    : st.state !== "ready" ? "Side bar starting…"
    : !tabs?.system1 ? `Side bar ready - open ${names.system1} in this Edge (port ${st.port})`
    : `Side bar showing on ${tabs.withBar} of ${tabs.system1} ${names.system1} tab${tabs.system1 > 1 ? "s" : ""}`
  return (
    <span className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
      {err && <span className="text-[12.5px] text-[#b42318]">{err}</span>}
      {ask !== null ? <>
        <span className="max-w-md text-right text-[12.5px] text-[#4f4b43]">Edge is open without the debugging port {ask}. It closes and opens again
          with your own profile and all your tabs (this one too), so you stay signed in.</span>
        <Button size="sm" kind="ghost" onClick={() => setAsk(null)} className="!bg-transparent !text-[#4f4b43] !shadow-[inset_0_0_0_1px_rgb(0_0_0/.15)]">Not now</Button>
        <Button size="sm" onClick={() => open(true)} className="!bg-[#1c1b18] !text-[#f5f4f0] !shadow-none hover:!bg-black">Reopen Edge</Button>
      </> : <>
        {line && <span className={cx("text-[12.5px]", st?.state === "failed" || (st?.running && tabs?.system1 && tabs.withBar < tabs.system1) ? "text-[#b42318]" : "text-[#4f4b43]")}
          title={st?.report ? `Report for Copilot: RUNTIME_ROOT\\logs\\${st.report}` : undefined}>{line}</span>}
        <Button size="sm" onClick={() => open(!!st?.needsReopen && st.state === "failed")} disabled={state === "busy"} className="!bg-[#1c1b18] !text-[#f5f4f0] !shadow-none hover:!bg-black">
          {state === "ok" ? <Check className="h-4 w-4" /> : <PanelRight className="h-4 w-4" />}
          {state === "ok" ? "Side bar updated" : `Show in ${names.system1} side bar`}
        </Button>
      </>}
    </span>
  )
}
/** A small segmented switch on the cream bar; the chosen part slides.  `red`: the chosen part is soft red. */
function Seg({ label, value, set, options, red }: { label: string; value: string; set: (v: string) => void; options: [string, string][]; red?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <span className="eyebrow text-[#7a7468]">{label}</span>
      <div className="flex rounded-[10px] bg-black/[.06] p-0.5">
        {options.map(([v, l]) => (
          <button key={v} onClick={() => set(v)}
            className={cx("relative h-7 rounded-lg px-2.5 text-[12.5px] font-medium whitespace-nowrap transition-colors",
              value === v ? (red && v ? "text-[#8a2c22]" : "text-[#1c1b18]") : "text-[#6b665b] hover:text-[#1c1b18]")}>
            {value === v && <motion.span layoutId={"seg-" + label} transition={spring}
              className={cx("absolute inset-0 rounded-lg shadow-[0_1px_2px_rgb(0_0_0/.12),0_0_0_1px_rgb(0_0_0/.04)]", red && v ? "bg-[#f6d6cf]" : "bg-white")} />}
            <span className="relative">{l}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

/** One value of a list column (with its count), or every value. */
function Pick({ label, value, set, options }: { label: string; value: string; set: (v: string) => void; options: [string, number][] }) {
  return (
    <label className="relative">
      <select value={value} onChange={(e) => set(e.target.value)}
        className={cx(INPUT, "max-w-56 appearance-none pr-8", !value && "text-[#6b665b]")}>
        <option value="">{label}</option>
        {options.map(([v, n]) => <option key={v} value={v}>{v} ({n})</option>)}
      </select>
      <ChevronDown className="pointer-events-none absolute top-1/2 right-2.5 h-4 w-4 -translate-y-1/2 text-[#7a7468]" />
    </label>
  )
}

function Key({ swatch, children }: { swatch: ReactNode; children: ReactNode }) {
  return <span className="inline-flex items-center gap-2">{swatch}{children}</span>
}
