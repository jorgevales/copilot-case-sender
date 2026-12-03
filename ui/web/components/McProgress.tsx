"use client"
import { AnimatePresence, motion } from "framer-motion"
import { Download, ExternalLink, FileSpreadsheet } from "lucide-react"
import { useEffect, useState } from "react"
import { KIND, post, spring } from "@/lib/api"
import { Button, Count, cx, Spinner, Verdict } from "./ui"

/** A case's Mission Control state, from the bundle it is in. */
export function caseStates(mc: any): Record<string, { state: string; kind?: string }> {
  const out: Record<string, { state: string; kind?: string }> = {}
  for (const b of mc?.bundles || [])
    for (const iid of b.instructions || []) out[iid] = { state: b.state, kind: b.result?.kind }
  return out
}

export function McBadge({ s }: { s?: { state: string; kind?: string } }) {
  if (!s) return null
  if (s.state === "result" && s.kind) return <Verdict kind={s.kind as any} />
  if (s.state === "reviewing")
    return <span className="inline-flex h-6 items-center gap-1.5 rounded-full bg-sky/15 px-2.5 text-[11.5px] font-semibold text-deep"><Spinner className="h-3 w-3" /> In review</span>
  if (s.state === "queued") return <span className="inline-flex h-6 items-center rounded-full bg-ink/[.06] px-2.5 text-[11.5px] font-medium text-ink-2">Next in line</span>
  if (s.state === "uncertain") return <span className="inline-flex h-6 items-center rounded-full bg-review/12 px-2.5 text-[11.5px] font-medium text-review">Check MC</span>
  return <span className="inline-flex h-6 items-center rounded-full bg-ink/[.05] px-2.5 text-[11.5px] font-medium text-ink-3">Bundled</span>
}

export function Elapsed({ since }: { since: string }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  const t = Date.parse(since)
  if (!t) return null
  const s = Math.max(0, Math.round((now - t) / 1000))
  return <span className="tabular">{Math.floor(s / 60)}:{String(s % 60).padStart(2, "0")}</span>
}

/** The final report: Mission Control's results workbook, opened in Excel here or downloaded. */
export function ResultsFile({ run, wb, compact }: { run: string; wb: any; compact?: boolean }) {
  const [err, setErr] = useState("")
  const [opening, setOpening] = useState(false)
  if (!wb)
    return (
      <div className={cx("flex items-center gap-3 rounded-2xl bg-canvas px-4 py-3 text-[13px] text-ink-3", compact && "py-2")}>
        <FileSpreadsheet className="h-5 w-5 shrink-0 opacity-50" strokeWidth={1.6} />
        The results file appears here once Mission Control has sent back a result.
      </div>
    )
  const open = async () => {
    setOpening(true)
    setErr("")
    try { await post("mc/open-workbook", { run }) } catch (e: any) { setErr(e.message) } finally { setTimeout(() => setOpening(false), 900) }
  }
  return (
    <motion.div layout initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={spring}
      className="flex items-center gap-4 rounded-2xl bg-pass/[.07] px-4 py-3 ring-1 ring-pass/20">
      <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-[#1d6f42] text-white shadow-[0_4px_12px_-4px_rgb(29_111_66/.6)]">
        <FileSpreadsheet className="h-5 w-5" strokeWidth={1.8} />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-[14px] font-semibold">{wb.name}</div>
        <div className="text-[12px] text-ink-3">{err || `Updated ${new Date(wb.mtime * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`}</div>
      </div>
      <Button size="sm" onClick={open} disabled={opening}>{opening ? <Spinner className="h-3.5 w-3.5" /> : <ExternalLink className="h-3.5 w-3.5" />} Open in Excel</Button>
      <a href={`/api/mc/workbook?run=${run}`} download
        className="inline-flex h-8 items-center gap-2 rounded-[10px] bg-white px-3 text-[13px] font-medium shadow-[0_0_0_1px_rgb(17_26_74/.1)] hover:shadow-[0_0_0_1px_rgb(17_26_74/.2)]">
        <Download className="h-3.5 w-3.5" /> Download
      </a>
    </motion.div>
  )
}

const SEG: Record<string, string> = { unsent: "bg-ink/[.08]", queued: "bg-sky/25", uncertain: "bg-review/50", pass: "bg-pass", review: "bg-review", fail: "bg-fail" }

/** Where Mission Control is with this run: one segment per bundle, the one in review now, and the results file. */
export function McPanel({ mc, run }: { mc: any; run: string }) {
  const bundles: any[] = mc?.bundles || []
  if (!bundles.length) return null
  const done = bundles.filter((b) => b.state === "result")
  const now = bundles.filter((b) => b.state === "reviewing")
  const queued = bundles.filter((b) => b.state === "queued").length
  const tally = done.reduce((t: any, b) => ({ ...t, [b.result.kind]: (t[b.result.kind] || 0) + 1 }), {})
  const order = [...bundles].sort((a, b) => rank(a) - rank(b))
  return (
    <div className="card mt-6 p-6">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="eyebrow text-deep">Mission Control</div>
          <div className="title mt-1 text-[20px] font-medium">
            <Count value={done.length} /> of {bundles.length} bundles reviewed
            {now.length > 0 && <span className="text-ink-3"> · {now.length} in review{queued ? `, ${queued} next` : ""}</span>}
          </div>
        </div>
        <div className="flex gap-2">{(["pass", "review", "fail"] as const).filter((k) => tally[k]).map((k) => <Verdict key={k} kind={k}>{tally[k]} {KIND[k].label.toLowerCase()}</Verdict>)}</div>
      </div>

      <div className="mt-5 flex h-3 gap-[3px]">
        {order.map((b) => {
          const key = b.state === "result" ? b.result.kind : b.state
          return (
            <motion.div key={b.gid} layout transition={spring} title={`${b.client} - ${b.sub}`}
              className={cx("relative flex-1 overflow-hidden rounded-full transition-colors duration-500", b.state === "reviewing" ? "shimmer" : SEG[key] || SEG.unsent)} />
          )
        })}
      </div>

      <AnimatePresence initial={false}>
        {now.map((b) => (
          <motion.div key={b.gid} initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring} className="overflow-hidden">
            <div className="mt-4 flex items-center gap-3 rounded-2xl bg-sky/[.08] px-4 py-3">
              <span className="relative grid h-8 w-8 place-items-center rounded-full bg-white text-deep shadow-[var(--lift)]"><Spinner /></span>
              <div className="min-w-0 flex-1">
                <div className="truncate text-[14px] font-semibold">In review now: {b.client} - {b.sub}</div>
                <div className="text-[12px] text-ink-3">{b.instructions.length} case{b.instructions.length === 1 ? "" : "s"} · {b.documents ?? "?"} documents · Mission Control can take up to 45 minutes</div>
              </div>
              <span className="text-[15px] font-semibold text-deep"><Elapsed since={b.sentAt} /></span>
            </div>
          </motion.div>
        ))}
      </AnimatePresence>

      <div className="mt-4"><ResultsFile run={run} wb={mc.workbook} /></div>
    </div>
  )
}

function rank(b: any) {
  return b.state === "result" ? 0 : b.state === "reviewing" ? 1 : b.state === "queued" ? 2 : b.state === "uncertain" ? 3 : 4
}
