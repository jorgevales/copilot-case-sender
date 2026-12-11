"use client"
import { AnimatePresence, motion } from "framer-motion"
import { Check, ClipboardCopy, Download, FileSpreadsheet, UploadCloud } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { get, post, spring, usePoll } from "@/lib/api"
import { col, countBy, exportRows, fromBam, fromFrontEnd, Group, linked, Population, Table, toHtml, toTsv } from "@/lib/explore"
import { Button, Chip, cx, Empty, PageHead, Spinner } from "../ui"
import { CasesTable } from "./CasesTable"

type Source = { bam?: { name: string; table: Table }; statics: string; dealing: string[]; extracted?: string }   // extracted = when the assistant read them
const NONE = ["", "", ""]                                // the QC Dealing pastes: Repurchases, Purchases, Transfers
const PASTES: [("statics" | number), string][] = [["statics", "All Statics"], [0, "Repurchases"], [1, "Purchases"], [2, "Transfers"]]
let kept: Source = { statics: "", dealing: NONE }        // survives switching screens (the page unmounts this one)

// Columns shown for each dealing case, whichever report it came from (all columns go to the export)
const SHOWN = ["Instruction ID", "RequestId", "Type", "Worktype", "Sub WorkType", "Account Number", "Client Account Number",
  "Amount", "Fund Name", "Fund", "Stage", "Process Status", "Assigned_to", "Received Date", "Due Date"]

export function BamExplorer({ system1 }: { system1: string; system2?: string }) {
  const [src, setSrc] = useState<Source>(kept)
  const set = (s: Source) => { kept = s; setSrc(s) }
  // the assistant's "Extract all cases" fills the paste boxes by itself (each category as it was last extracted today)
  const extracted = usePoll(() => get<{ at: string; statics: string; dealing: string[] }>("explore/extracted").catch(() => null), 3000).data
  useEffect(() => {
    if (extracted?.at && extracted.at !== kept.extracted) set({ statics: extracted.statics, dealing: extracted.dealing, extracted: extracted.at })
  }, [extracted?.at])
  const [tab, setTab] = useState<"cases" | "list" | "map">("cases")
  const result = useMemo(() => {
    try {
      const p = src.bam ? fromBam(src.bam.table) : [src.statics, ...src.dealing].some((t) => t.trim()) ? fromFrontEnd(src.statics, src.dealing) : null
      return { p, groups: p ? linked(p) : [], error: "" }
    } catch (e: any) {
      return { p: null, groups: [], error: e.message as string }
    }
  }, [src])
  const { p, groups, error } = result

  return (
    <div>
      <PageHead eyebrow="Population" title={`Explore ${system1} queues`}
        sub={`Drop the BAM report, or paste the ${system1} reports, to see every case with filters, and every dealing case whose client also has a static case.`} />
      <Sources src={src} set={set} system1={system1} />
      {src.extracted && <p className="mt-3 text-[13px] text-ink-3">Filled from the assistant's Extract all cases in {system1}, last at {new Date(src.extracted).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.</p>}
      {error && <p role="alert" className="mt-4 text-[14px] text-fail">{error}</p>}
      {p && <>
        <div className="mt-8 flex flex-wrap items-end justify-between gap-4">
          <Totals p={p} groups={groups} />
        </div>
        <div className="mt-6 mb-5 flex gap-1">
          {([["cases", "Cases"], ["list", "Dealing related to statics"], ["map", "Link map"]] as const).map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)} className={cx("relative h-9 rounded-xl px-4 text-[13.5px] font-medium transition-colors", tab === k ? "text-ink" : "text-ink-3 hover:text-ink-2")}>
              {tab === k && <motion.span layoutId="explore-tab" transition={spring} className="absolute inset-0 rounded-xl bg-surface shadow-[var(--lift)]" />}
              <span className="relative">{label}</span>
            </button>
          ))}
        </div>
        {tab !== "cases" && groups.length > 0 && <div className="mb-5 flex justify-end"><Actions table={() => exportRows(p, groups)} count={groups.length} /></div>}
        {tab !== "cases" && !groups.length ? <Empty icon={<FileSpreadsheet className="h-6 w-6" />} title="No dealing linked to a static"
          text="No Client Number has both a static case and a dealing case in this population." /> :
          <AnimatePresence mode="wait" initial={false}>
            <motion.div key={tab} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4, transition: { duration: 0.12 } }} transition={spring}>
              {tab === "cases" ? <CasesTable p={p} actions={(t, n) => <Actions table={() => t} count={n} file="Cases" />} />
                : tab === "list" ? <Clients p={p} groups={groups} /> : <LinkMap p={p} groups={groups} />}
            </motion.div>
          </AnimatePresence>}
      </>}
    </div>
  )
}

/** Either the BAM report (.xlsx, dropped or chosen) or the System 1 reports pasted from the clipboard. */
function Sources({ src, set, system1 }: { src: Source; set: (s: Source) => void; system1: string }) {
  const [drag, setDrag] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState("")
  const file = useRef<HTMLInputElement>(null)
  const load = async (f?: File) => {
    if (!f) return
    setBusy(true)
    setErr("")
    try {
      set({ bam: { name: f.name, table: await post<Table>("explore/bam", undefined, f) }, statics: "", dealing: NONE })
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="grid grid-cols-[1fr_2.4fr] gap-4">
      <label onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); load(e.dataTransfer.files?.[0]) }}
        className={cx("card flex min-h-44 flex-col items-center justify-center p-6 text-center transition-shadow",
          drag && "shadow-[0_0_0_2px_#d6d3cc]", src.bam && "shadow-[0_0_0_1.5px_rgb(60_207_145/.5)]")}>
        <input ref={file} type="file" accept=".xlsx" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; load(f) }} />
        {busy ? <Spinner className="h-6 w-6 text-deep" /> : src.bam ? <Check className="h-7 w-7 text-pass" strokeWidth={2} /> :
          <UploadCloud className={cx("h-7 w-7", drag ? "text-deep" : "text-ink-3")} strokeWidth={1.5} />}
        <span className="mt-2 text-[15px] font-medium">{src.bam ? src.bam.name : "Drop the BAM report"}</span>
        <span className="text-[12.5px] text-ink-3">{src.bam ? "or drop another to replace it" : "or click to choose the .xlsx file"}</span>
        {err && <span className="mt-2 text-[13px] text-fail">{err}</span>}
      </label>
      <div className="card p-5">
        <div className="mb-3 flex text-[13px] text-ink-2">
          <span className="w-1/4">Or paste the {system1} reports (click a box, then Ctrl+V)</span>
          <span className="flex-1 pl-3 text-ink-3">QC Dealing - paste the ones you have</span>
        </div>
        <div className="grid grid-cols-4 gap-3">
          {PASTES.map(([k, label]) => {
            const text = k === "statics" ? src.statics : src.dealing[k]
            const change = (v: string) => set(k === "statics" ? { ...src, bam: undefined, statics: v }
              : { ...src, bam: undefined, dealing: src.dealing.map((d, i) => (i === k ? v : d)) })
            return (
              <label key={label} className="grid gap-1.5">
                <span className="flex items-center gap-2 text-[13px] font-semibold">{label}
                  {text.trim() && <Check className="h-3.5 w-3.5 text-pass" strokeWidth={3} />}</span>
                <textarea value={text} onChange={(e) => change(e.target.value)} spellCheck={false}
                  placeholder="Paste here" className="field h-28 resize-none py-2.5 font-mono text-[11.5px] leading-snug [scrollbar-width:none]" />
              </label>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function Totals({ p, groups }: { p: Population; groups: Group[] }) {
  const dealing = groups.reduce((n, g) => n + g.dealing.length, 0)
  const items: [number, string][] = [[p.statics.length, "static cases"], [p.dealing.length, "dealing cases"],
    [groups.length, "clients with both"], [dealing, "dealing related to statics"]]
  return (
    <div className="flex gap-8">
      {items.map(([n, label], i) => (
        <div key={label}>
          <div className={cx("text-[30px] font-semibold leading-none tracking-[-0.03em] tabular", i === 3 && "text-deep")}>{n.toLocaleString()}</div>
          <div className="mt-1.5 text-[12.5px] text-ink-3">{label}</div>
        </div>
      ))}
    </div>
  )
}

/** Copies the given dealing cases as a table with grid lines (Teams, Outlook) and as columns (Excel, plain text). */
function CopyButton({ table, count, size = "md", label = "Copy" }: { table: () => Table; count: number; size?: "sm" | "md"; label?: string }) {
  const [copied, setCopied] = useState(false)
  const [err, setErr] = useState("")
  const copy = async () => {
    const { headers, rows } = table()
    setErr("")
    try {
      await navigator.clipboard.write([new ClipboardItem({
        "text/html": new Blob([toHtml(headers, rows)], { type: "text/html" }),
        "text/plain": new Blob([toTsv(headers, rows)], { type: "text/plain" }),
      })])
    } catch {
      return setErr("The browser blocked copying - use Download Excel.")
    }
    setCopied(true)
    setTimeout(() => setCopied(false), 1600)
  }
  return <>
    {err && <span className="text-[13px] text-fail">{err}</span>}
    <Button kind="ghost" size={size} onClick={copy} disabled={!count}>
      {copied ? <Check className="h-4 w-4 text-pass" /> : <ClipboardCopy className="h-4 w-4" />} {copied ? "Copied" : label}</Button>
  </>
}

/** Copy or download a small .xlsx of the given table (`name` = the link-map choice, in the file name). */
function Actions({ table, count, name, file = "Dealing related to statics" }: { table: () => Table; count: number; name?: string; file?: string }) {
  const [err, setErr] = useState("")
  const download = async () => {
    setErr("")
    const r = await fetch("/api/explore/xlsx", { method: "POST", headers: { "X-CCLA": "1", "Content-Type": "application/json" }, body: JSON.stringify(table()) })
    if (!r.ok) return setErr("The Excel file could not be made.")
    const a = document.createElement("a")
    a.href = URL.createObjectURL(await r.blob())
    a.download = `${file}${name ? " - " + name.replace(/[\\/:*?"<>|]/g, "") : ""}.xlsx`
    a.click()
    URL.revokeObjectURL(a.href)
  }
  return (
    <div className="flex items-center gap-2">
      {err && <span className="text-[13px] text-fail">{err}</span>}
      <CopyButton table={table} count={count} label="Copy all" />
      <Button onClick={download} disabled={!count}><Download className="h-4 w-4" /> Download Excel</Button>
    </div>
  )
}

/** One block per Client Number: its statics as chips, its dealing cases as rows, its own Copy. */
function Clients({ p, groups }: { p: Population; groups: Group[] }) {
  const headers = p.headers
  const shown = SHOWN.map((h) => col(headers, h)).filter((i, k, all) => i >= 0 && all.indexOf(i) === k
    && groups.some((g) => g.dealing.some((d) => d.values[i])))       // a column empty for every dealing case is left out
  return (
    <div className="space-y-4">
      {groups.map((g) => (
        <div key={g.client} className="card overflow-hidden">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 pt-4 pb-3">
            <div className="min-w-0 flex-1">
              <div className="truncate text-[15px] font-semibold tracking-[-0.01em]">{g.name || g.client}</div>
              <div className="font-mono text-[12px] text-ink-3">{g.client}</div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {countBy(g.statics).map(([k, n]) => <Chip key={k} tone="blue">{k} · {n}</Chip>)}
            </div>
            <CopyButton table={() => exportRows(p, [g])} count={g.dealing.length} size="sm" />
          </div>
          <div className="scroll-thin overflow-x-auto border-t border-line">
            <table className="w-full text-left text-[12.5px]">
              <thead className="text-ink-3">
                <tr>{shown.map((i) => <th key={i} className="px-3 py-2 font-medium whitespace-nowrap first:pl-5">{headers[i]}</th>)}</tr>
              </thead>
              <tbody>
                {g.dealing.map((d, r) => (
                  <tr key={r} className="border-t border-line">
                    {shown.map((i) => <td key={i} className="px-3 py-2 whitespace-nowrap tabular first:pl-5">{d.values[i]}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  )
}

const ROW = 40, NODE = 32, W = 1000, COLS = [{ x: 0, w: 230 }, { x: 385, w: 230 }, { x: 790, w: 210 }]
type Pick = { col: 0 | 1 | 2; key: string } | null

/** Static Sub WorkTypes -> Client Numbers -> dealing Types; line width = number of cases.  Click a box to follow it. */
function LinkMap({ p, groups }: { p: Population; groups: Group[] }) {
  const [pick, setPick] = useState<Pick>(null)
  const m = useMemo(() => {
    const subs = countBy(groups.flatMap((g) => g.statics))
    const types = countBy(groups.flatMap((g) => g.dealing))
    const rank = new Map(subs.map(([k], i) => [k, i]))
    // clients sit next to their biggest Sub WorkType, so lines cross less
    const clients = [...groups].sort((a, b) => rank.get(countBy(a.statics)[0][0])! - rank.get(countBy(b.statics)[0][0])!)
    const tall = Math.max(subs.length, clients.length, types.length) * ROW
    const ys = (n: number) => (i: number) => (tall - n * ROW) / 2 + i * ROW + NODE / 2
    const y = [new Map(subs.map(([k], i) => [k, ys(subs.length)(i)])), new Map(clients.map((g, i) => [g.client, ys(clients.length)(i)])),
      new Map(types.map(([k], i) => [k, ys(types.length)(i)]))]
    const left = clients.flatMap((g) => countBy(g.statics).map(([k, n]) => ({ a: k, b: g.client, n })))
    const right = clients.flatMap((g) => countBy(g.dealing).map(([k, n]) => ({ a: g.client, b: k, n })))
    return { subs, types, clients, tall, y, left, right }
  }, [groups])

  // what stays lit for the chosen box
  const on = (g: Group) => !pick || (pick.col === 0 ? g.statics.some((x) => x.kind === pick.key) :
    pick.col === 1 ? g.client === pick.key : g.dealing.some((x) => x.kind === pick.key))
  const litClients = new Set(m.clients.filter(on).map((g) => g.client))
  const litLeft = (e: { a: string; b: string }) => litClients.has(e.b) && (pick?.col !== 0 || e.a === pick.key)
  const litRight = (e: { a: string; b: string }) => litClients.has(e.a) && (pick?.col !== 2 || e.b === pick.key)
  const litSubs = new Set(m.left.filter(litLeft).map((e) => e.a))
  const litTypes = new Set(m.right.filter(litRight).map((e) => e.b))
  // the list (and its copy / download) under the map: only the chosen clients; a chosen dealing Type keeps only its cases
  const picked = m.clients.filter(on).map((g) => pick?.col === 2 ? { ...g, dealing: g.dealing.filter((d) => d.kind === pick.key) } : g)
  const choose = (c: 0 | 1 | 2, key: string) => setPick(pick?.col === c && pick.key === key ? null : { col: c, key })
  const curve = (x1: number, y1: number, x2: number, y2: number) => `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`

  const node = (c: 0 | 1 | 2, key: string, label: string, sub: string, n: number, lit: boolean) => (
    <button key={key} onClick={() => choose(c, key)} title={label}
      style={{ left: COLS[c].x, top: m.y[c].get(key)! - NODE / 2, width: COLS[c].w, height: NODE }}
      className={cx("absolute flex items-center gap-2 rounded-[10px] px-3 text-left text-[12.5px] transition-[opacity,box-shadow,background-color] duration-200",
        pick?.col === c && pick.key === key ? "bg-ink text-night shadow-[0_6px_18px_-8px_rgb(0_0_0/.6)]" : "bg-surface shadow-[var(--lift)] hover:shadow-[0_0_0_1px_rgb(214_211_204/.35)]",
        !lit && "opacity-30")}>
      <span className="min-w-0 flex-1 truncate font-medium">{label}{sub && <span className="font-normal opacity-60"> · {sub}</span>}</span>
      <span className="tabular text-[11.5px] opacity-70">{n}</span>
    </button>
  )
  const lines = (edges: { a: string; b: string; n: number }[], from: 0 | 1, lit: (e: { a: string; b: string }) => boolean) =>
    edges.map((e) => {
      const hot = lit(e)
      return <path key={from + e.a + "|" + e.b} d={curve(COLS[from].x + COLS[from].w, m.y[from].get(e.a)!, COLS[from + 1].x, m.y[from + 1].get(e.b)!)}
        fill="none" strokeLinecap="round" strokeWidth={Math.min(1.5 + e.n, 7)} className="transition-[stroke,opacity] duration-200"
        stroke={pick && hot ? "#8a8780" : "#d6d3cc"} opacity={!pick ? 0.35 : hot ? 0.75 : 0.06} />
    })

  return (
    <div>
      <div className="card scroll-thin overflow-x-auto p-6">
        <div className="mb-3 grid text-[11px] font-medium tracking-[0.06em] text-ink-3 uppercase" style={{ width: W, gridTemplateColumns: `${COLS[1].x}px ${COLS[2].x - COLS[1].x}px 1fr` }}>
          <span>Static Sub WorkType</span><span>Client</span><span>Dealing Type</span>
        </div>
        <div className="relative" style={{ width: W, height: m.tall }}>
          <svg className="absolute inset-0" width={W} height={m.tall}>{lines(m.left, 0, litLeft)}{lines(m.right, 1, litRight)}</svg>
          {m.subs.map(([k, n]) => node(0, k, k, "", n, !pick || litSubs.has(k)))}
          {m.clients.map((g) => node(1, g.client, g.client, g.name, g.statics.length + g.dealing.length, litClients.has(g.client)))}
          {m.types.map(([k, n]) => node(2, k, k, "", n, !pick || litTypes.has(k)))}
        </div>
      </div>
      <p className="mt-3 text-[13px] text-ink-3">{pick ? "Click the box again to see everything." : "Click any box to follow its links; its instructions are listed below."}</p>
      {pick && <div className="mt-6">
        <div className="mb-4 flex items-center justify-between gap-4">
          <div className="title text-[20px] font-medium">{pick.key} <span className="text-ink-3">· {picked.reduce((n, g) => n + g.dealing.length, 0)} dealing</span></div>
          <Actions table={() => exportRows(p, picked)} count={picked.length} name={pick.key} />
        </div>
        <Clients p={p} groups={picked} />
      </div>}
    </div>
  )
}
