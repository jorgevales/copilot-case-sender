"use client"
import { motion } from "framer-motion"
import { ChevronDown, ChevronUp, Search, X } from "lucide-react"
import { ReactNode, useMemo, useState } from "react"
import { spring } from "@/lib/api"
import { allCases, caseTable, filterRows, Filters, NO_FILTERS, Population, Row } from "@/lib/explore"
import { cx } from "../ui"

// The Population module's first view: every static and dealing case in one table, coloured, sortable, with filters
// that combine (e.g. PSDF + not linked + same customer).  Colours (user, 2026-12-11): linked static + dealing = soft
// red row, ROLE:QCOfficer = violet, PSDF account = navy, a Client Number with 2+ cases = its own soft colour (table
// kept black like the rest of the app: user tried cream, 2026-12-11).

type Table = { headers: string[]; rows: string[][] }
const PAGE = 150                                          // rows drawn at once (a BAM report can hold thousands)
let keptFilters: Filters = NO_FILTERS                     // survives switching screens, like the pasted reports

const COLS: [string, string, (r: Row) => string][] = [
  ["assigned", "Assigned to", (r) => r.f.assigned], ["stage", "Stage", (r) => r.f.stage], ["type", "Type", (r) => r.f.type],
  ["account", "Account number", (r) => r.f.account], ["client", "Client number", (r) => r.client],
  ["sub", "Sub WorkType", (r) => r.f.sub], ["id", "Instruction ID", (r) => r.id],
]
const NAVY = "bg-[#15234a] text-[#bccbff] shadow-[inset_0_0_0_1px_rgb(92_122_214/.45)]"
const QC = "bg-violet-500/25 text-violet-100 shadow-[inset_0_0_0_1px_rgb(196_181_253/.45)]"
const pill = "inline-flex h-6 items-center rounded-full px-2.5 text-[12px] font-medium whitespace-nowrap"
const hue = (i: number) => (i * 137.508 + 200) % 360   // golden angle: neighbouring clients get far-apart colours

export function CasesTable({ p, actions }: { p: Population; actions: (t: Table, count: number) => ReactNode }) {
  const rows = useMemo(() => allCases(p), [p])
  const [f, setF] = useState<Filters>(keptFilters)
  const [sort, setSort] = useState({ k: "client", up: true })
  const [limit, setLimit] = useState(PAGE)
  const set = (x: Partial<Filters>) => { keptFilters = { ...f, ...x }; setF(keptFilters); setLimit(PAGE) }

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
  const active = (Object.keys(NO_FILTERS) as (keyof Filters)[]).filter((k) => f[k]).length

  return (
    <div>
      <div className="card p-5">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <Seg label="Account" value={f.psdf} set={(v) => set({ psdf: v })} options={[["", "All"], ["yes", "PSDF"], ["no", "Not PSDF"]]} />
          <Seg label="Static + dealing" value={f.linked} set={(v) => set({ linked: v })} options={[["", "All"], ["yes", "Linked"], ["no", "Not linked"]]} />
          <Seg label="Customer" value={f.shared} set={(v) => set({ shared: v })} options={[["", "All"], ["yes", "Same client (2+)"], ["no", "Single case"]]} />
          <Seg label="Case" value={f.kind} set={(v) => set({ kind: v })} options={[["", "All"], ["static", "Static"], ["dealing", "Dealing"]]} />
          <Seg label="Assigned" value={f.qc} set={(v) => set({ qc: v })} options={[["", "All"], ["yes", "QC Officer"], ["no", "Others"]]} />
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <label className="relative min-w-60 flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-ink-3" />
            <input value={f.text} onChange={(e) => set({ text: e.target.value })} spellCheck={false}
              placeholder="Search instruction ID, account, client or person" className="field h-9 w-full pl-9 text-[13px]" />
          </label>
          <Pick label="Every stage" value={f.stage} set={(v) => set({ stage: v })} options={choices.stage} />
          <Pick label="Every type" value={f.type} set={(v) => set({ type: v })} options={choices.type} />
          <Pick label="Every Sub WorkType" value={f.sub} set={(v) => set({ sub: v })} options={choices.sub} />
          {active > 0 && <button onClick={() => { keptFilters = NO_FILTERS; setF(NO_FILTERS); setLimit(PAGE) }}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg px-3 text-[13px] text-ink-2 transition-colors hover:bg-white/[.05] hover:text-ink">
            <X className="h-3.5 w-3.5" /> Clear {active} filter{active > 1 ? "s" : ""}</button>}
        </div>
      </div>

      <div className="mt-5 mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[12.5px] text-ink-3">
          <span className="text-[13.5px] text-ink-2"><span className="font-semibold text-ink tabular">{shown.length.toLocaleString()}</span> of {rows.length.toLocaleString()} cases</span>
          <Key swatch={<span className="h-3 w-5 rounded-[4px] bg-fail/25 shadow-[inset_2px_0_0_rgb(242_107_107/.8)]" />}>Linked static + dealing</Key>
          <Key swatch={<span className={cx(pill, QC, "h-4 px-1.5 text-[10px]")}>QC</span>}>ROLE:QCOfficer</Key>
          <Key swatch={<span className={cx(pill, NAVY, "h-4 px-1.5 text-[10px]")}>PSDF</span>}>Account starts with PS</Key>
          <Key swatch={<span className="flex">{[0, 1, 2].map((i) => <span key={i} className="-ml-1 h-3 w-3 rounded-full first:ml-0 ring-2 ring-night" style={{ background: `hsl(${hue(i)} 70% 70%)` }} />)}</span>}>Same client, 2+ cases</Key>
        </div>
        {actions(caseTable(shown), shown.length)}
      </div>

      <div className="card overflow-hidden">
        <div className="scroll-thin max-h-[72vh] overflow-auto">
          <table className="w-full text-left text-[12.5px]">
            <thead className="sticky top-0 z-10 bg-surface/90 text-ink-3 backdrop-blur-md">
              <tr>{COLS.map(([k, label]) => (
                <th key={k} className="px-3 py-2.5 font-medium whitespace-nowrap first:pl-5 last:pr-5">
                  <button onClick={() => setSort({ k, up: sort.k === k ? !sort.up : true })}
                    className={cx("inline-flex items-center gap-1 transition-colors hover:text-ink", sort.k === k && "text-ink")}>
                    {label}{sort.k === k && (sort.up ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />)}
                  </button>
                </th>))}
              </tr>
            </thead>
            <tbody>
              {shown.slice(0, limit).map((r, n) => {
                const h = colour.get(r.client)
                return (
                  <tr key={n + r.id + r.client} className={cx("border-t border-line transition-colors duration-150",
                    r.linked ? "bg-fail/[.12] hover:bg-fail/[.17]" : "hover:bg-white/[.03]")}>
                    <td className={cx("py-2 pr-3 pl-5 whitespace-nowrap", r.linked && "shadow-[inset_2px_0_0_rgb(242_107_107/.75)]")}>
                      {r.qc ? <span className={cx(pill, QC)} title={r.f.assigned}>QC Officer</span> : <span className="text-ink-2">{r.f.assigned}</span>}
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap text-ink-2">{r.f.stage}</td>
                    <td className={cx("px-3 py-2 whitespace-nowrap", r.dealing ? "font-medium text-ink" : "text-ink-2")}>{r.f.type}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {r.psdf ? <span className="inline-flex items-center gap-2"><span className={cx(pill, NAVY, "h-5 px-2 text-[10.5px] tracking-[0.04em]")}>PSDF</span>
                        <span className="font-mono text-[12px] text-[#bccbff]">{r.f.account}</span></span>
                        : <span className="font-mono text-[12px]">{r.f.account}</span>}
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {h !== undefined ? <span className={cx(pill, "font-mono text-[12px]")} title={r.name}
                        style={{ background: `hsl(${h} 70% 62% / .15)`, color: `hsl(${h} 85% 82%)`, boxShadow: `inset 0 0 0 1px hsl(${h} 70% 70% / .22)` }}>{r.client}</span>
                        : <span className="font-mono text-[12px] text-ink-2" title={r.name}>{r.client}</span>}
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap text-ink-2">{r.f.sub}</td>
                    <td className="py-2 pr-5 pl-3 font-mono text-[12px] whitespace-nowrap tabular">{r.id}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {!shown.length && <p className="px-5 py-12 text-center text-[13.5px] text-ink-3">No case matches these filters.</p>}
        </div>
        {shown.length > limit && (
          <div className="flex items-center justify-center gap-3 border-t border-line py-3 text-[13px] text-ink-3">
            Showing {limit.toLocaleString()} of {shown.length.toLocaleString()}
            <button onClick={() => setLimit(limit + PAGE * 2)} className="rounded-lg px-3 py-1.5 font-medium text-ink-2 transition-colors hover:bg-white/[.05] hover:text-ink">Show more</button>
            <button onClick={() => setLimit(shown.length)} className="rounded-lg px-3 py-1.5 font-medium text-ink-2 transition-colors hover:bg-white/[.05] hover:text-ink">Show all</button>
          </div>
        )}
      </div>
    </div>
  )
}

/** A small segmented switch; the chosen part slides. */
function Seg({ label, value, set, options }: { label: string; value: string; set: (v: string) => void; options: [string, string][] }) {
  return (
    <div className="flex items-center gap-2.5">
      <span className="eyebrow text-ink-3">{label}</span>
      <div className="flex rounded-[10px] bg-canvas p-0.5 shadow-[inset_0_0_0_1px_rgb(255_255_255/.06)]">
        {options.map(([v, l]) => (
          <button key={v} onClick={() => set(v)}
            className={cx("relative h-7 rounded-lg px-2.5 text-[12.5px] font-medium whitespace-nowrap transition-colors", value === v ? "text-ink" : "text-ink-3 hover:text-ink-2")}>
            {value === v && <motion.span layoutId={"seg-" + label} transition={spring} className="absolute inset-0 rounded-lg bg-surface shadow-[var(--lift)]" />}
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
        className={cx("field h-9 max-w-56 appearance-none pr-8 pl-3 text-[13px]", value ? "text-ink" : "text-ink-3")}>
        <option value="">{label}</option>
        {options.map(([v, n]) => <option key={v} value={v}>{v} ({n})</option>)}
      </select>
      <ChevronDown className="pointer-events-none absolute top-1/2 right-2.5 h-4 w-4 -translate-y-1/2 text-ink-3" />
    </label>
  )
}

function Key({ swatch, children }: { swatch: ReactNode; children: ReactNode }) {
  return <span className="inline-flex items-center gap-2">{swatch}{children}</span>
}
