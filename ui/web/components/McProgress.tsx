"use client"
import { AnimatePresence, motion } from "framer-motion"
import { Download, ExternalLink, FileSpreadsheet } from "lucide-react"
import { useEffect, useState } from "react"
import { get, Kind, KIND, post, spring, usePoll } from "@/lib/api"
import { Button, Count, cx, Spinner, Verdict } from "./ui"

/* ------------------------------------------------------------------ one status language for every screen */

export type McState = "held" | "unsent" | "queued" | "reviewing" | "uncertain" | "unfinished" | Kind

/** Plain words + one colour per state.  Same everywhere: map, Mission Control list, live run. */
export const MC_LOOK: Record<McState, { label: string; color: string; tint: string }> = {
  held: { label: "Held", color: "#a3a9bd", tint: "rgb(17 26 74 / .035)" },
  unsent: { label: "Not sent", color: "#a3a9bd", tint: "rgb(17 26 74 / .035)" },
  queued: { label: "Waiting", color: "#52aee3", tint: "rgb(82 174 227 / .08)" },
  reviewing: { label: "In Mission Control", color: "#00517f", tint: "rgb(82 174 227 / .13)" },
  uncertain: { label: "Check in Mission Control", color: "#b7791f", tint: "rgb(183 121 31 / .09)" },
  unfinished: { label: "Not finished", color: "#b7791f", tint: "rgb(183 121 31 / .09)" },
  pass: { label: "Pass", color: "#13895f", tint: "rgb(19 137 95 / .08)" },
  review: { label: "Review", color: "#b7791f", tint: "rgb(183 121 31 / .1)" },
  fail: { label: "Fail", color: "#cf3d3d", tint: "rgb(207 61 61 / .08)" },
}
export const LEGEND: McState[] = ["queued", "reviewing", "pass", "review", "fail", "unsent"]

export function bundleState(b: any): McState {
  if (b?.state === "result" && b.result) return (b.result.kind as Kind) || "review"
  return b?.state in MC_LOOK ? b.state : "unsent"
}

export type McIndex = {
  bundles: any[]
  byIid: Record<string, { b: any; state: McState; own?: Kind }>
  live: any[]                                      // in Mission Control right now
  waiting: number
}

/** Instruction -> its bundle and state (its own verdict once the result is back). */
export function mcIndex(mc: any): McIndex {
  const bundles: any[] = mc?.bundles || []
  const byIid: McIndex["byIid"] = {}
  for (const b of bundles) {
    const state = bundleState(b)
    for (const iid of b.instructions || []) byIid[iid] = { b, state, own: b.result?.byInstruction?.[iid] }
  }
  return { bundles, byIid, live: bundles.filter((b) => b.state === "reviewing"), waiting: bundles.filter((b) => b.state === "queued").length }
}

/** An instruction's state on the map: its own verdict, else its bundle's, else held / not in a bundle. */
export function instructionState(ix: McIndex | null, iid: string, mapStatus?: string): McState {
  const e = ix?.byIid[iid]
  if (e) return e.own || e.state
  return mapStatus && mapStatus !== "ready" && mapStatus !== "complete" ? "held" : "unsent"
}

/** A run's Mission Control view, kept fresh (nothing when the run has no bundles). */
export function useMcRun(run?: string | null, ms = 2500) {
  return usePoll(() => (run ? get(`mc/run?name=${run}`).catch(() => null) : Promise.resolve(null)), ms, [run]).data
}

/** The small status pill: a live dot while Mission Control works on it. */
export function StatePill({ s, since, className }: { s: McState; since?: string; className?: string }) {
  const l = MC_LOOK[s]
  const live = s === "reviewing"
  return (
    <span className={cx("inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full pl-2 pr-2.5 text-[11.5px] font-semibold whitespace-nowrap", className)}
      style={{ background: l.tint, color: s === "unsent" || s === "held" ? "rgb(17 26 74 / .55)" : l.color }}>
      <LiveDot color={l.color} live={live} />
      {l.label}
      {live && since && <span className="tabular font-medium opacity-70"><Elapsed since={since} /></span>}
    </span>
  )
}

export function LiveDot({ color, live, size = 7 }: { color: string; live?: boolean; size?: number }) {
  return (
    <span className="relative inline-flex shrink-0" style={{ width: size, height: size }}>
      {live && <span className="mc-ping absolute inset-0 rounded-full" style={{ background: color }} />}
      <span className="relative inline-flex rounded-full" style={{ width: size, height: size, background: color }} />
    </span>
  )
}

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
  return <StatePill s={(s.state in MC_LOOK ? s.state : "unsent") as McState} />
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
export type WorkbookInfo = { name: string; mtime: number }

export function ResultsFile({ run, wb, compact }: { run?: string; wb?: WorkbookInfo | null; compact?: boolean }) {
  const [err, setErr] = useState("")
  const [opening, setOpening] = useState(false)
  if (!wb)
    return (
      <div className={cx("flex items-center gap-3 rounded-2xl bg-canvas px-4 py-3 text-[13px] text-ink-3", compact && "py-2")}>
        <FileSpreadsheet className="h-5 w-5 shrink-0 opacity-50" strokeWidth={1.6} />
        The results file appears here once Mission Control has sent back a result.
      </div>
    )
  const selector: Record<string, string> = run ? { run } : { file: wb.name }
  const open = async () => {
    setOpening(true)
    setErr("")
    try { await post("mc/open-workbook", selector) } catch (e: any) { setErr(e.message) } finally { setOpening(false) }
  }
  return (
    <motion.div layout initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={spring}
      className="flex items-center gap-4 rounded-2xl bg-pass/[.07] px-4 py-3 ring-1 ring-pass/20">
      <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-[#1d6f42] text-white shadow-[0_4px_12px_-4px_rgb(29_111_66/.6)]">
        <FileSpreadsheet className="h-5 w-5" strokeWidth={1.8} />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-[14px] font-semibold" title={wb.name}>{wb.name}</div>
        <div className="text-[12px] text-ink-3" role={err ? "alert" : undefined}>{err ||
          new Date(wb.mtime * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}</div>
      </div>
      <Button size="sm" onClick={open} disabled={opening}>{opening ? <Spinner className="h-3.5 w-3.5" /> : <ExternalLink className="h-3.5 w-3.5" />} Open in Excel</Button>
      <a href={"/api/mc/workbook?" + new URLSearchParams(selector)} download
        className="inline-flex h-8 items-center gap-2 rounded-[10px] bg-white px-3 text-[13px] font-medium shadow-[0_0_0_1px_rgb(17_26_74/.1)] hover:shadow-[0_0_0_1px_rgb(17_26_74/.2)]">
        <Download className="h-3.5 w-3.5" /> Download
      </a>
    </motion.div>
  )
}

const SEG: Record<string, string> = { unsent: "bg-ink/[.08]", queued: "bg-sky/25", uncertain: "bg-review/50", unfinished: "bg-review/50", pass: "bg-pass", review: "bg-review", fail: "bg-fail" }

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
          <motion.div key={b.gid} initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={spring}>
            <div className="pt-4"><NowCard b={b} /></div>
          </motion.div>
        ))}
      </AnimatePresence>

      <div className="mt-4"><ResultsFile run={run} wb={mc.workbook} /></div>
    </div>
  )
}

function rank(b: any) {
  return b.state === "result" ? 0 : b.state === "reviewing" ? 1 : b.state === "queued" ? 2 : b.state === "uncertain" || b.state === "unfinished" ? 3 : 4
}

/** The bundle Mission Control is working on: a light runs round its edge, the clock counts, a bar fills towards 45 min. */
export function NowCard({ b, client, onMap }: { b: any; client?: string; onMap?: () => void }) {
  return (
    <div className="mc-live relative flex items-center gap-4 rounded-2xl bg-sky/[.08] px-4 py-3.5">
      <span className="relative grid h-10 w-10 shrink-0 place-items-center rounded-full bg-white text-deep shadow-[var(--lift)]">
        <Spinner className="h-[18px] w-[18px]" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="eyebrow text-deep">In Mission Control now</div>
        <div className="mt-0.5 truncate text-[15px] font-semibold">{client || b.client} · {b.sub}</div>
        <div className="mt-2 flex items-center gap-3">
          <WaitBar since={b.sentAt} />
          <span className="shrink-0 text-[12px] text-ink-3">{b.instructions.length} instruction{b.instructions.length === 1 ? "" : "s"}</span>
        </div>
      </div>
      <span className="tabular text-[22px] font-semibold tracking-[-0.02em] text-deep"><Elapsed since={b.sentAt} /></span>
      {onMap && <Button size="sm" kind="ghost" onClick={onMap}>Show on map</Button>}
    </div>
  )
}

/** Time used of Mission Control's 45 minutes (it is normal to take a while). */
function WaitBar({ since }: { since: string }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 5000)
    return () => clearInterval(t)
  }, [])
  const t = Date.parse(since)
  const p = t ? Math.min(1, Math.max(0.02, (now - t) / (45 * 60 * 1000))) : 0.02
  return (
    <div className="relative h-1.5 flex-1 overflow-hidden rounded-full bg-deep/10" title="Mission Control can take up to 45 minutes">
      <motion.div className="absolute inset-y-0 left-0 rounded-full bg-gradient-to-r from-deep to-sky" initial={false} animate={{ width: `${p * 100}%` }} transition={spring} />
    </div>
  )
}
