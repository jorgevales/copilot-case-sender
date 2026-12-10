"use client"
import { AnimatePresence, LayoutGroup, motion } from "framer-motion"
import { Activity, ArrowRight, ChevronDown, FileText, KeyRound, Network, Send, Terminal } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { get, runLabel, spring, usePoll } from "@/lib/api"
import { Button, Chip, Count, cx, Dot, Empty, PageHead, RunPicker, StopJob } from "./ui"
import { caseStates, McBadge, McPanel } from "./McProgress"

const COLUMNS = [
  { id: "work", title: "In progress", stages: ["queued", "working"] },
  { id: "complete", title: "Complete", stages: ["complete"] },
  { id: "held", title: "Held", stages: ["held"] },
]
const VISIBLE = 40

// Show what is happening in the current run and let the user stop it at a safe point.
export function LiveRun({ live, overview, go }: { live: any; overview: any; go: (v: any, run?: string | null) => void }) {
  const job = live?.job
  const running = job && job.code === null
  const fromJob = live?.runView || null              // a run, or the run whose bundles Mission Control is reviewing
  const runs = overview?.runs || []
  const [pick, setPick] = useState<string | null>(null)
  const picked = usePoll(() => (pick && !fromJob ? get(`run?name=${pick}`) : Promise.resolve(null)), 4000, [pick, !!fromJob])
  useEffect(() => {
    if (!pick && runs[0]) setPick(runs[0].name)
  }, [runs[0]?.name])
  const rv = fromJob || (!running && !job?.stopRequested ? picked.data : null)
  const names = overview?.names
  const mc = usePoll(() => (rv?.name && rv.mode === "full" ? get(`mc/run?name=${rv.name}`).catch(() => null) : Promise.resolve(null)), 2000, [rv?.name, rv?.mode])
  const mcCases = useMemo(() => caseStates(mc.data), [mc.data])

  const stopped = job?.stopRequested || (job?.kind === "run" && fromJob?.control?.stopped)
  if (!rv && !running && !stopped)
    return (
      <>
        <PageHead eyebrow="Live run" title="Nothing is running" />
        <Empty icon={<Activity className="h-6 w-6" />} title="Start a run to watch it here" text="Each case appears as a card that fills up as its documents and snapshot arrive, then glides into Complete."
          action={<Button onClick={() => go("run")}>New run <ArrowRight className="h-4 w-4" /></Button>} />
      </>
    )

  const ended = job && job.code !== null && (fromJob || stopped)
  return (
    <div>
      <PageHead
        eyebrow={running && job.kind === "run" ? "Live run" : "Run"}
        title={rv ? <>{modeTitle(rv.mode, names)} <span className="text-ink/35">· {runLabel(rv.name)}</span></> :
          job?.kind === "send" ? "Mission Control send" : stopped ? "Run stopped" : "Starting…"}
        sub={rv ? `${rv.bam} · ${rv.scope}` : job?.label}
        right={running && job.kind !== "clean" ? <StopJob key={job.id} job={job} /> : null}
      />
      {!fromJob && runs.length > 0 && (
        <RunPicker id="live" runs={runs.map((r: any) => ({ name: r.name, label: runLabel(r.name), hint: `${r.cases}` }))} value={pick} onChange={setPick} />
      )}

      <AnimatePresence>
        {running && job.kind === "run" && rv && !rv.control?.go && !stopped && (
          <Banner key="sign" tone="blue" icon={<KeyRound className="h-4 w-4" />}>
            Sign in to {[rv.parts?.part1 && (names?.system1 || "System 1"), rv.parts?.part2 && (names?.system2 || "System 2")].filter(Boolean).join(" and ")} in the systems Edge window, then press Continue on the card.
          </Banner>
        )}
        {running && !stopped && rv?.control?.paused && <Banner key="pause" tone="review" icon={<KeyRound className="h-4 w-4" />}>Paused: {rv.control.paused.reason}. Fix it, then press Continue on the card.</Banner>}
        {running && stopped && <Banner key="stop" tone="review">Stopping safely. You can start another job when this one closes.</Banner>}
        {ended && (
          <Banner key="end" tone={job.code === 0 ? "pass" : "review"}>
            <span className="flex flex-1 flex-wrap items-center justify-between gap-4">
              <span>{stopped ? "Stopped. You can start a new run or send more bundles." :
                job.code === 0 ? "The run has finished." : `The run ended (code ${job.code}) - the console below says why.`}</span>
              <span className="flex gap-2">
                {stopped && <Button size="sm" kind="ghost" onClick={() => go("run")}>New run</Button>}
                {fromJob && <Button size="sm" kind="ghost" onClick={() => go("report")}><FileText className="h-3.5 w-3.5" /> Daily report</Button>}
                {fromJob?.hasMap && <Button size="sm" kind="ghost" onClick={() => go("map", fromJob.name)}><Network className="h-3.5 w-3.5" /> Map</Button>}
                {(stopped || fromJob?.mode === "full") && <Button size="sm" onClick={() => go("mc", job.run)}><Send className="h-3.5 w-3.5" /> Mission Control</Button>}
              </span>
            </span>
          </Banner>
        )}
      </AnimatePresence>

      {rv && <Flow rv={rv} names={names} mc={mc.data} />}
      {rv && mc.data && <McPanel mc={mc.data} run={rv.name} />}

      <div className="mt-8 grid grid-cols-[1fr_340px] gap-6">
        {rv ? <Board cases={rv.cases} mc={mcCases} /> : <div className="card h-64 shimmer" />}
        <div className="space-y-6">
          <Feed events={rv?.events || []} />
          {job && <Console lines={job.lines || []} />}
        </div>
      </div>
    </div>
  )
}

// Summarise the Mission Control stage for the run diagram.
function mcStation(rv: any, mc: any) {
  const bundles: any[] = mc?.bundles || []
  const done = bundles.filter((b) => b.state === "result").length
  const busy = bundles.some((b) => b.state === "reviewing" || b.state === "queued")
  if (bundles.length && (done || busy))
    return { label: "Mission Control", n: done, sub: `of ${bundles.length} bundles reviewed`, state: busy ? "work" : "done" }
  return { label: "Mission Control", n: rv.mc.bundles || rv.mc.prepared, sub: rv.mc.bundles ? `bundle${rv.mc.bundles === 1 ? "" : "s"} ready${rv.sendAfter ? " · sent at the end" : ""}` : "cases prepared", state: rv.mc.bundles ? "done" : rv.mc.prepared ? "work" : "idle" }
}

function modeTitle(mode: string, names: any) {
  const s1 = names?.system1 || "System 1", s2 = names?.system2 || "System 2"
  return ({ full: "Full run", s1: `${s1} only`, s2: `${s2} only`, s12: `${s1} + ${s2}` } as any)[mode] || "Run"
}

function Banner({ children, tone, icon }: { children: React.ReactNode; tone: "blue" | "review" | "fail" | "pass"; icon?: React.ReactNode }) {
  const look = { blue: "bg-sky/12 text-deep", review: "bg-review/12 text-review", fail: "bg-fail/10 text-fail", pass: "bg-pass/10 text-pass" }[tone]
  return (
    <motion.div layout initial={{ opacity: 0, height: 0, marginBottom: 0 }} animate={{ opacity: 1, height: "auto", marginBottom: 16 }} exit={{ opacity: 0, height: 0, marginBottom: 0 }} className="overflow-hidden">
      <div className={cx("flex items-center gap-3 rounded-2xl px-5 py-3.5 text-[14px] font-medium", look)}>{icon}{children}</div>
    </motion.div>
  )
}

/** The pipeline as one line of stations, each with its running count. */
// Show the collection and review stages as a connected sequence.
function Flow({ rv, names, mc }: { rv: any; names: any; mc: any }) {
  const cases = rv.cases || []
  const inRun = cases.filter((c: any) => c.needs === "download" || c.needs === "send").length
  const fin = rv.control?.finished || {}
  const go = rv.control?.go
  const st = [
    { label: "In this run", n: inRun, sub: `${rv.excluded} excluded · ${rv.counts.done} done before`, state: "done" },
    rv.parts?.part1 && { label: names?.system1 || "System 1", n: cases.filter((c: any) => c.s1).length, sub: "documents + Audit Trail", state: fin.part1 ? "done" : go ? "work" : "wait" },
    rv.parts?.part2 && { label: names?.system2 || "System 2", n: cases.filter((c: any) => c.s2).length, sub: "account snapshots", state: fin.part2 ? "done" : go ? "work" : "wait" },
    { label: "Complete", n: rv.counts.complete, sub: `${rv.counts.held} held`, state: rv.control?.feedClosed ? "done" : rv.counts.complete ? "work" : "idle" },
    rv.mode === "full" && mcStation(rv, mc),
  ].filter(Boolean) as any[]
  return (
    <div className="card flex items-stretch overflow-hidden p-2">
      {st.map((s, i) => (
        <div key={s.label} className="flex flex-1 items-center">
          <div className={cx("relative flex-1 rounded-[18px] px-5 py-4 transition-colors duration-500", s.state === "work" && "bg-sky/[.07]")}>
            <div className="flex items-center gap-2">
              <Dot tone={s.state === "work" ? "work" : s.state === "done" ? "ok" : s.state === "wait" ? "warn" : "idle"} pulse={s.state === "work"} />
              <span className="truncate text-[13px] font-medium text-ink-2">{s.label}</span>
            </div>
            <div className="mt-2 text-[34px] font-semibold leading-none tracking-[-0.035em]"><Count value={s.n} /></div>
            <div className="mt-1.5 truncate text-[12px] text-ink-3">{s.state === "wait" ? "waiting for sign-in" : s.sub}</div>
          </div>
          {i < st.length - 1 && (
            <svg width="28" height="16" viewBox="0 0 28 16" className="mx-1 shrink-0 text-ink/20">
              <path d="M2 8h20m-5-5 5 5-5 5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          )}
        </div>
      ))}
    </div>
  )
}

// Group cases by their progress so the user can see what still needs attention.
function Board({ cases, mc }: { cases: any[]; mc: Record<string, any> }) {
  return (
    <LayoutGroup id="board">
      <div className="grid grid-cols-3 gap-4">
        {COLUMNS.map((col) => {
          const list = cases.filter((c) => col.stages.includes(c.stage))
            .sort((a, b) => (a.stage === "working" ? -1 : 0) - (b.stage === "working" ? -1 : 0))
          return (
            <div key={col.id} className="min-w-0">
              <div className="mb-3 flex items-center justify-between px-1">
                <span className="text-[13px] font-semibold text-ink-2">{col.title}</span>
                <span className="tabular rounded-full bg-ink/[.06] px-2 py-0.5 text-[12px] font-medium text-ink-2"><Count value={list.length} /></span>
              </div>
              <div className="space-y-2.5">
                <AnimatePresence mode="popLayout" initial={false}>
                  {list.slice(0, VISIBLE).map((c) => <CaseCard key={c.iid} c={c} mc={mc[c.iid]} />)}
                </AnimatePresence>
                {list.length > VISIBLE && <div className="py-2 text-center text-[12px] text-ink-3">+ {list.length - VISIBLE} more</div>}
                {!list.length && <div className="rounded-2xl border border-dashed border-ink/10 py-8 text-center text-[12px] text-ink-3">None yet</div>}
              </div>
            </div>
          )
        })}
      </div>
    </LayoutGroup>
  )
}

// Show what has happened to one case and what may be holding it.
function CaseCard({ c, mc }: { c: any; mc?: any }) {
  const working = c.stage === "working"
  return (
    <motion.div layout layoutId={c.iid}
      initial={{ opacity: 0, scale: 0.96 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0, scale: 0.96 }}
      transition={{ type: "spring", bounce: 0.12, duration: 0.5 }}
      className={cx("card relative rounded-[18px] p-3.5 transition-shadow duration-500", c.stage === "complete" && "shadow-[0_0_0_1px_rgb(60_207_145/.25)]",
        mc?.state === "reviewing" && "mc-live")}>
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-mono text-[12.5px] font-medium">{c.account}</span>
        {mc && c.stage === "complete" ? <McBadge s={mc} /> :
          c.stage === "complete" ? <Chip tone="pass" className="h-5 px-2 text-[11px]">complete</Chip> :
          c.stage === "held" ? <Chip tone="fail" className="h-5 px-2 text-[11px]">held</Chip> :
            working ? <Dot tone="work" pulse /> : <Dot tone="idle" />}
      </div>
      <div className="mt-1 truncate text-[13.5px] font-medium">{c.clientName || `Client ${c.client}`}</div>
      <div className="truncate text-[12px] text-ink-3">{c.sub}</div>
      {c.stage === "held" ? (
        <p className="mt-2 line-clamp-3 text-[12px] leading-snug text-fail/90">{c.reason}</p>
      ) : (
        <div className="mt-3 grid grid-cols-2 gap-1.5">
          <Pip on={c.s1} working={working && !c.s1} label={c.s1 ? `${c.documents} doc${c.documents === 1 ? "" : "s"}${c.audit ? " + audit" : ""}` : "documents"} />
          <Pip on={c.s2} working={working && !c.s2} label="snapshot" />
        </div>
      )}
    </motion.div>
  )
}

function Pip({ on, working, label }: { on: boolean; working: boolean; label: string }) {
  return (
    <div className="relative h-6 overflow-hidden rounded-lg bg-ink/[.05]">
      <motion.div className={cx("absolute inset-y-0 left-0", working ? "shimmer" : "bg-gradient-to-r from-deep to-sky")}
        initial={false} animate={{ width: on ? "100%" : working ? "100%" : "0%", opacity: on || working ? 1 : 0 }} transition={spring} />
      <span className={cx("relative flex h-full items-center px-2 text-[11px] font-medium", on ? "text-night" : "text-ink-3")}>{label}</span>
    </div>
  )
}

// Put the latest recorded run activity on screen.
function Feed({ events }: { events: any[] }) {
  // a stable key per line, even when the same line arrives twice in one second
  const list = useMemo(() => {
    const seen: Record<string, number> = {}
    return events.map((e) => {
      const k = e.at + e.part + e.text
      seen[k] = (seen[k] || 0) + 1
      return { ...e, key: `${k}#${seen[k]}` }
    }).reverse().slice(0, 14)
  }, [events])
  return (
    <div className="card p-5">
      <div className="eyebrow mb-3 text-ink-3">Activity</div>
      {!list.length && <p className="text-[13px] text-ink-3">Progress lines appear here.</p>}
      <div className="space-y-2.5">
        <AnimatePresence initial={false}>
          {list.map((e) => (
            <motion.div key={e.key} layout initial={{ opacity: 0, y: -8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} className="flex gap-3">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-sky" />
              <div className="min-w-0">
                <div className="text-[13px] leading-snug text-ink">{e.text}</div>
                <div className="mt-0.5 font-mono text-[10.5px] text-ink-3">{partName(e.part)} · {new Date(e.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</div>
              </div>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </div>
  )
}

function partName(p: string) {
  return ({ part1: "System 1", part2: "System 2", part3: "Mission Control", coordinator: "Coordinator" } as any)[p] || p
}

// Show the running program's own messages inside the app.
export function Console({ lines }: { lines: string[] }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const stick = useRef(true)                       // follow new lines only while the reader is at the bottom
  useEffect(() => {
    if (open && box.current && stick.current) box.current.scrollTop = box.current.scrollHeight
  }, [lines.length, open])
  return (
    <div className="card overflow-hidden">
      <button onClick={() => { stick.current = true; setOpen(!open) }} aria-expanded={open} className="flex w-full items-center gap-2 px-5 py-4 text-left">
        <Terminal className="h-4 w-4 text-ink-3" />
        <span className="eyebrow flex-1 text-ink-3">Console</span>
        <span className="truncate pl-4 font-mono text-[11px] text-ink-3">{!open && lines[lines.length - 1]}</span>
        <motion.span animate={{ rotate: open ? 180 : 0 }}><ChevronDown className="h-4 w-4 text-ink-3" /></motion.span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0 }} animate={{ height: 320 }} exit={{ height: 0 }} transition={spring} className="overflow-hidden">
            <div ref={box} onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24 }}
              className="scroll-thin h-[320px] overflow-y-auto bg-[#050505] px-5 py-4 font-mono text-[11.5px] leading-relaxed text-[#cfe4f7]">
              {lines.map((l, i) => <div key={i} className="whitespace-pre-wrap">{l || " "}</div>)}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
