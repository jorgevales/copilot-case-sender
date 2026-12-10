"use client"
import { AnimatePresence, motion } from "framer-motion"
import { Check, Download, ExternalLink, FileSearch, FileSpreadsheet, FileText, X } from "lucide-react"
import { ReactNode, useEffect, useState } from "react"
import { get, Kind, KIND, post, spring, usePoll } from "@/lib/api"
import { Button, Count, cx, Spinner, Verdict } from "./ui"

/* ------------------------------------------------------------------ one status language for every screen */

export type McState = "held" | "unsent" | "queued" | "reviewing" | "uncertain" | "unfinished" | Kind

/** Plain words + one colour per state.  Same everywhere: map, Mission Control list, live run. */
// Keep the words and colours for review states consistent across the screens.
export const MC_LOOK: Record<McState, { label: string; color: string; tint: string }> = {
  held: { label: "Held", color: "#8f8d87", tint: "rgb(17 26 74 / .035)" },
  unsent: { label: "Not sent", color: "#8f8d87", tint: "rgb(17 26 74 / .035)" },
  queued: { label: "Waiting", color: "#d6d3cc", tint: "rgb(214 211 204 / .08)" },
  reviewing: { label: "In Mission Control", color: "#8a8780", tint: "rgb(214 211 204 / .13)" },
  uncertain: { label: "Check in Mission Control", color: "#e8a93a", tint: "rgb(232 169 58 / .09)" },
  unfinished: { label: "Not finished", color: "#e8a93a", tint: "rgb(232 169 58 / .09)" },
  pass: { label: "Pass", color: "#3ccf91", tint: "rgb(60 207 145 / .08)" },
  review: { label: "Review", color: "#e8a93a", tint: "rgb(232 169 58 / .1)" },
  fail: { label: "Fail", color: "#f26b6b", tint: "rgb(242 107 107 / .08)" },
}
export const LEGEND: McState[] = ["queued", "reviewing", "pass", "review", "fail", "unsent"]

// Choose the status users should see for a bundle from the available progress and result.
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
// Organise review information so a screen can quickly find the bundle for an instruction.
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
// Find the review state for one instruction using the information currently available.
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
// Show the common review status badge wherever the app needs it.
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

// Give the user access to the saved review workbook.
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
        className="inline-flex h-8 items-center gap-2 rounded-[10px] bg-surface px-3 text-[13px] font-medium shadow-[0_0_0_1px_rgb(255_255_255/.1)] hover:shadow-[0_0_0_1px_rgb(255_255_255/.2)]">
        <Download className="h-3.5 w-3.5" /> Download
      </a>
    </motion.div>
  )
}

const SEG: Record<string, string> = { unsent: "bg-ink/[.08]", queued: "bg-sky/25", uncertain: "bg-review/50", unfinished: "bg-review/50", pass: "bg-pass", review: "bg-review", fail: "bg-fail" }

/** Where Mission Control is with this run: one segment per bundle, the one in review now, and the results file. */
// Show current review work for a run in a compact panel.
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

/** The bundle Mission Control is working on: a light runs round its edge, the clock counts, and every call to Mission
 *  Control (each file the conversion flow converts, then the review run) has its own bar - from b.live, the sender's
 *  live file.  Built for big bundles: one overview bar + one line of counts, the step running now in full, problems
 *  always shown, finished steps folded into one line, the waiting ones shortened (Show all). */
// Explain what is happening to a particular bundle right now.
export function NowCard({ b, client, onMap, account }: { b: any; client?: string; onMap?: () => void; account?: (iid: string) => string | undefined }) {
  const steps: Step[] = b.live?.steps || []
  const n = b.live?.instructions?.length || b.instructions.length
  return (
    <div className="mc-live relative rounded-2xl bg-sky/[.08] px-4 py-3.5">
      <div className="flex items-center gap-4">
        <span className="relative grid h-10 w-10 shrink-0 place-items-center rounded-full bg-surface text-deep shadow-[var(--lift)]">
          <Spinner className="h-[18px] w-[18px]" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="eyebrow text-deep">In Mission Control now</div>
          <div className="mt-0.5 flex min-w-0 items-center gap-2">
            <span className="truncate text-[15px] font-semibold">{client || b.client} · {b.sub}</span>
            {b.live?.route && <span className="shrink-0 rounded-full bg-surface/70 px-2 py-0.5 text-[11px] font-medium text-ink-2">{ROUTE[b.live.route] || b.live.route}</span>}
          </div>
          {!steps.length && (
            <div className="mt-2 flex items-center gap-3">
              <WaitBar since={b.sentAt} />
              <span className="shrink-0 text-[12px] text-ink-3">{n} instruction{n === 1 ? "" : "s"}</span>
            </div>
          )}
        </div>
        <span className="tabular text-[22px] font-semibold tracking-[-0.02em] text-deep"><Elapsed since={b.sentAt} /></span>
        {onMap && <Button size="sm" kind="ghost" onClick={onMap}>Show on map</Button>}
      </div>
      {steps.length > 0 && <Steps steps={steps} instructions={b.live?.instructions?.length ? b.live.instructions : b.instructions} account={account} />}
    </div>
  )
}

/* ------------------------------------------------------------------ the steps of one bundle (mission_control.Progress) */

type Step = {
  key: string; kind: "convert" | "review" | "open"; name: string; doc?: string; for?: string[]; flow?: string
  state: "waiting" | "running" | "done" | "failed" | "stopped"; status?: string; note?: string
  startedAt?: string; endedAt?: string; limit?: number; attempt?: number
}

const ROUTE: Record<string, string> = { inline: "Files inside the review", "pre-converted": "Backup route: files converted first", earlier: "Sent earlier" }
const FLOW: Record<string, string> = { combined: "combined flow", "review-only": "review-only flow", conversion: "conversion flow" }
const STEP_FILL: Record<string, string> = { done: "bg-pass", failed: "bg-fail", stopped: "bg-review" }

function stepWord(s: Step): string {
  if (s.state === "waiting") return "Waiting"
  if (s.state === "running") return s.status === "Sending" ? "Sending…" : s.status || "Pending"
  if (s.state === "done") return s.note === "converted earlier" ? "Converted earlier" : s.kind === "convert" ? "Converted" : "Reviewed"
  if (s.state === "stopped") return "Stopped"
  return s.kind === "convert" ? "Not converted" : s.status && s.status !== "Completed" ? s.status : "Failed"
}

/** Calls (files + review) or Instructions: a summary line, an overview bar, then the list. */
// Switch between a view of the review steps and a view grouped by instruction.
function Steps({ steps, instructions, account }: { steps: Step[]; instructions: string[]; account?: (iid: string) => string | undefined }) {
  const [view, setView] = useState<"calls" | "instructions">("calls")
  const files = steps.filter((s) => s.kind === "convert")
  const done = files.filter((s) => s.state === "done").length
  const bad = steps.filter((s) => s.state === "failed" || s.state === "stopped").length
  const now = steps.find((s) => s.state === "running")
  const at = now ? steps.indexOf(now) + 1 : steps.filter((s) => s.state !== "waiting").length
  const line = now?.kind === "convert" ? `Converting file ${files.indexOf(now) + 1} of ${files.length}`
    : now?.kind === "review" ? (files.length ? `All ${files.length} files handled · review running` : "Review running")
    : at === steps.length ? "Every call answered" : "Getting ready"
  return (
    <div className="mt-3 rounded-xl bg-surface/75 p-3 shadow-[var(--lift)]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12.5px]">
        <span className="font-semibold text-deep">{line}</span>
        <span className="text-ink-3">step {Math.max(1, at)} of {steps.length}</span>
        {files.length > 0 && <span className="text-ink-3">· {done} converted</span>}
        {bad > 0 && <span className="font-medium text-fail">· {bad} with a problem</span>}
        {instructions.length > 1 && (
          <span className="ml-auto inline-flex rounded-lg bg-ink/[.05] p-0.5" role="tablist">
            {(["calls", "instructions"] as const).map((v) => (
              <button key={v} role="tab" aria-selected={view === v} onClick={() => setView(v)}
                className={cx("h-6 rounded-md px-2 text-[11.5px] font-medium transition-colors", view === v ? "bg-surface text-ink shadow-[var(--lift)]" : "text-ink-3 hover:text-ink-2")}>
                {v === "calls" ? `Calls (${steps.length})` : `Instructions (${instructions.length})`}
              </button>
            ))}
          </span>
        )}
      </div>
      <Overview steps={steps} />
      {view === "calls" ? <CallList steps={steps} /> : <InstructionList steps={steps} instructions={instructions} account={account} />}
    </div>
  )
}

/** One thin segment per call, in order: the whole bundle at a glance however many files it has. */
function Overview({ steps }: { steps: Step[] }) {
  return (
    <div className={cx("mt-2.5 flex h-2", steps.length > 60 ? "gap-px" : "gap-[3px]")} aria-hidden>
      {steps.map((s) => (
        <span key={s.key} title={`${s.name} - ${stepWord(s)}`}
          className={cx("min-w-[2px] flex-1 rounded-full transition-colors duration-500", s.kind === "review" && "flex-[2]",
            s.state === "running" ? "shimmer" : STEP_FILL[s.state] || "bg-ink/[.08]")} />
      ))}
    </div>
  )
}

const FEW = 6

/** The step running now, every problem, the next few waiting; finished ones folded into one line. */
// Show the individual file and review calls for this bundle.
function CallList({ steps }: { steps: Step[] }) {
  const [all, setAll] = useState(false)
  if (all || steps.length <= FEW)
    return (
      <div className={cx("mt-2 space-y-0.5", steps.length > 12 && "scroll-thin max-h-80 overflow-y-auto pr-1")}>
        {steps.map((s) => <StepRow key={s.key} s={s} />)}
        {steps.length > FEW && <MoreButton onClick={() => setAll(false)}>Show less</MoreButton>}
      </div>
    )
  const finished = steps.filter((s) => s.state === "done")
  const waiting = steps.filter((s) => s.state === "waiting")
  const shown = steps.filter((s) => s.state === "running" || s.state === "failed" || s.state === "stopped" || waiting.slice(0, 3).includes(s))
  const hidden = waiting.length - waiting.slice(0, 3).length
  return (
    <div className="mt-2 space-y-0.5">
      {finished.length > 0 && (
        <div className="flex items-center gap-2 px-2 py-1 text-[12.5px] text-pass">
          <Check className="h-3.5 w-3.5" strokeWidth={3} /> {finished.length} call{finished.length === 1 ? "" : "s"} finished
        </div>
      )}
      <AnimatePresence initial={false}>
        {shown.map((s) => (
          <motion.div key={s.key} layout="position" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, height: 0 }} transition={spring}>
            <StepRow s={s} />
          </motion.div>
        ))}
      </AnimatePresence>
      <MoreButton onClick={() => setAll(true)}>Show all {steps.length}{hidden > 0 ? ` (${hidden} more waiting)` : ""}</MoreButton>
    </div>
  )
}

function MoreButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return <button onClick={onClick} className="px-2 py-1 text-[12px] font-medium text-deep hover:underline">{children}</button>
}

function StepRow({ s }: { s: Step }) {
  const live = s.state === "running"
  const n = s.for?.length || 0
  const meta = [s.kind === "convert" ? s.doc : FLOW[s.flow || ""], s.kind === "convert" && n > 1 ? `for ${n} instructions` : "",
    s.attempt && s.attempt > 1 ? "2nd try" : "", s.note].filter(Boolean).join(" · ")
  return (
    <div className={cx("grid grid-cols-[18px_minmax(0,1fr)_minmax(80px,160px)_92px] items-center gap-3 rounded-lg px-2 py-1.5", live && "bg-sky/[.08]")}>
      <StepIcon s={s} />
      <div className="min-w-0">
        <div className={cx("truncate text-[13px]", s.kind === "review" ? "font-semibold" : "font-medium", s.state === "waiting" && "text-ink-3")} title={s.name}>{s.name}</div>
        {meta && <div className={cx("truncate text-[11.5px]", s.state === "failed" ? "text-fail" : "text-ink-3")} title={meta}>{meta}</div>}
      </div>
      <StepBar s={s} />
      <div className="text-right text-[11.5px] leading-tight">
        <div className={cx("font-medium", s.state === "failed" ? "text-fail" : s.state === "done" ? "text-pass" : s.state === "stopped" ? "text-review" : live ? "text-deep" : "text-ink-3")}>{stepWord(s)}</div>
        {s.startedAt && <div className="tabular text-ink-3">{s.endedAt ? duration(s.startedAt, s.endedAt) : <Elapsed since={s.startedAt} />}</div>}
      </div>
    </div>
  )
}

function StepIcon({ s }: { s: Step }) {
  if (s.state === "running") return <Spinner className="h-3.5 w-3.5 text-deep" />
  if (s.state === "done") return <Check className="h-3.5 w-3.5 text-pass" strokeWidth={3} />
  if (s.state === "failed") return <X className="h-3.5 w-3.5 text-fail" strokeWidth={3} />
  if (s.state === "stopped") return <span className="h-2.5 w-2.5 rounded-[3px] bg-review" />
  return s.kind === "review" ? <FileSearch className="h-3.5 w-3.5 text-ink-3" /> : <FileText className="h-3.5 w-3.5 text-ink-3" />
}

/** A call's own bar.  Mission Control gives no percentage, so a running call fills with its time used - quickly at
 *  first, slowing as it nears its limit (15 min a file, 45 min a review) - and never looks finished until it is. */
function StepBar({ s }: { s: Step }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    if (s.state !== "running") return
    const t = setInterval(() => setNow(Date.now()), 2000)
    return () => clearInterval(t)
  }, [s.state])
  const since = Date.parse(s.startedAt || "")
  const tau = ((s.limit || 2700) * 1000) / 6
  const p = s.state === "waiting" ? 0 : s.state === "running" ? (since ? Math.min(0.95, Math.max(0.04, 1 - Math.exp(-(now - since) / tau))) : 0.04) : 1
  return (
    <div className="relative h-1.5 overflow-hidden rounded-full bg-deep/10">
      <motion.div className={cx("absolute inset-y-0 left-0 rounded-full", s.state === "running" ? "bg-gradient-to-r from-deep to-sky" : STEP_FILL[s.state])}
        initial={false} animate={{ width: `${p * 100}%` }} transition={spring} />
      {s.state === "running" && <span className="shimmer absolute inset-0 opacity-60" />}
    </div>
  )
}

/** Each instruction of the bundle: how many of ITS files are ready, then its review. */
// Group the progress display by instruction so a person can follow one case.
function InstructionList({ steps, instructions, account }: { steps: Step[]; instructions: string[]; account?: (iid: string) => string | undefined }) {
  const review = [...steps].reverse().find((s) => s.kind === "review")
  return (
    <div className={cx("mt-2 space-y-0.5", instructions.length > 10 && "scroll-thin max-h-80 overflow-y-auto pr-1")}>
      {instructions.map((iid) => {
        const own = steps.filter((s) => s.kind === "convert" && s.for?.includes(iid))
        const ready = own.filter((s) => s.state === "done").length
        const bad = own.filter((s) => s.state === "failed").length
        const total = own.length + 1
        const reviewed = review?.state === "done" ? 1 : 0
        const p = (ready + bad + reviewed) / total
        const word = review?.state === "running" ? "In review" : review?.state === "done" ? "Reviewed" : review?.state === "failed" ? "Review failed"
          : own.length ? `Files ${ready + bad} of ${own.length} ready` : "Waiting for review"
        const live = review?.state === "running" || own.some((s) => s.state === "running")
        return (
          <div key={iid} className={cx("grid grid-cols-[18px_minmax(0,1fr)_minmax(80px,160px)_118px] items-center gap-3 rounded-lg px-2 py-1.5", live && "bg-sky/[.08]")}>
            {live ? <Spinner className="h-3.5 w-3.5 text-deep" /> : reviewed ? <Check className="h-3.5 w-3.5 text-pass" strokeWidth={3} /> : <FileText className="h-3.5 w-3.5 text-ink-3" />}
            <div className="min-w-0">
              <div className="truncate font-mono text-[12.5px]" title={iid}>{account?.(iid) || iid}</div>
              {bad > 0 && <div className="text-[11.5px] text-fail">{bad} file{bad === 1 ? "" : "s"} could not be converted - the review is told</div>}
            </div>
            <div className="relative h-1.5 overflow-hidden rounded-full bg-deep/10">
              <motion.div className={cx("absolute inset-y-0 left-0 rounded-full", reviewed ? "bg-pass" : "bg-gradient-to-r from-deep to-sky")}
                initial={false} animate={{ width: `${Math.max(live ? 0.04 : 0, p) * 100}%` }} transition={spring} />
              {live && <span className="shimmer absolute inset-0 opacity-50" />}
            </div>
            <div className={cx("text-right text-[11.5px] font-medium", reviewed ? "text-pass" : live ? "text-deep" : "text-ink-3")}>{word}</div>
          </div>
        )
      })}
    </div>
  )
}

function duration(a: string, b: string) {
  const s = Math.max(0, Math.round((Date.parse(b) - Date.parse(a)) / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`
}

/** A send of several bundles: where it is (one segment per bundle, in the order they go) and what comes next. */
// Show the order of the bundles in the current send.
export function SendQueue({ mc, nameOf }: { mc: any; nameOf?: (client: string) => string | undefined }) {
  const groups: string[] = mc?.sendGroups || []
  if (groups.length < 2) return null
  const list = (mc.bundles || []).filter((b: any) => groups.includes(b.gid)).sort((a: any, b: any) => a.mb - b.mb)   // smallest first, as sent
  const now = list.findIndex((b: any) => b.state === "reviewing")
  const finished = list.filter((b: any) => b.state === "result" || b.state === "uncertain" || b.state === "unfinished").length
  const next = list.filter((b: any) => b.state === "queued")
  const label = (b: any) => `${nameOf?.(b.client) || b.client} · ${b.sub}`
  return (
    <div className="card mb-4 px-5 py-4">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-[14px] font-semibold">Bundle {now >= 0 ? now + 1 : Math.min(finished + 1, list.length)} of {list.length} in this send</span>
        <span className="text-[12.5px] text-ink-3">{finished} finished · {next.length} waiting · 2 runs at a time</span>
      </div>
      <div className={cx("mt-3 flex h-2.5", list.length > 60 ? "gap-px" : "gap-[3px]")}>
        {list.map((b: any) => {
          const st = bundleState(b)
          return <span key={b.gid} title={`${label(b)} - ${MC_LOOK[st].label}`}
            className={cx("min-w-[2px] flex-1 rounded-full transition-colors duration-500", st === "reviewing" && "shimmer")}
            style={st === "reviewing" ? undefined : { background: st === "queued" ? "rgb(214 211 204 / .25)" : MC_LOOK[st].color }} />
        })}
      </div>
      {next.length > 0 && (
        <div className="mt-2.5 truncate text-[12.5px] text-ink-3">
          Up next: <span className="text-ink-2">{next.slice(0, 3).map(label).join("  ·  ")}</span>{next.length > 3 ? `  +${next.length - 3} more` : ""}
        </div>
      )}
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
