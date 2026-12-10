"use client"
import { AnimatePresence, LayoutGroup, motion } from "framer-motion"
import { ArrowRight, CheckCircle2, FileSpreadsheet, FolderInput, Layers, ScanSearch, Send } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { get, runLabel, spring } from "@/lib/api"
import { Button, cx, Dot, Eyebrow } from "./ui"
import { CustomerCard } from "./MapView"
import { laneState } from "./MapExplorer"
import { TimelineExplorer, TimelineFocus } from "./DocumentsTimeline"
import { mcIndex, NowCard, useMcRun } from "./McProgress"

type State = "idle" | "work" | "wait" | "done" | "off"

/** Where each system is right now, from the job and its run's control files. */
// Work out how to label each system using what the current run is doing.
function states(live: any, overview: any, mcBusy = false): Record<string, State> {
  const job = live?.job
  const rv = live?.runView
  const running = job && job.code === null
  const s: Record<string, State> = { bam: "idle", s1: "idle", s2: "idle", hand: "idle", mc: overview?.mc?.combined ? "idle" : "off", out: "idle" }
  if ((running && job.kind === "send") || mcBusy) Object.assign(s, { mc: "work", out: "work" })   // also when menu 5 sends from the console
  if (running && job.kind === "run") {
    s.bam = "done"
    if (rv) {
      const go = rv.control?.go
      const fin = rv.control?.finished || {}
      s.s1 = rv.parts?.part1 ? (fin.part1 ? "done" : go ? "work" : "wait") : "idle"
      s.s2 = rv.parts?.part2 ? (fin.part2 ? "done" : go ? "work" : "wait") : "idle"
      s.hand = rv.counts?.complete ? "work" : "idle"
      if (rv.mode === "full" && (rv.mc?.prepared || rv.mc?.bundles)) s.mc = "work"
    } else s.s1 = s.s2 = "wait"
  }
  return s
}

const NODES = [
  { id: "bam", x: 8, y: 50, icon: FileSpreadsheet, title: "BAM Report", sub: "Cases with Process Status Ended" },
  { id: "s1", x: 31, y: 22, icon: FolderInput, title: "{s1}", sub: "Documents + Audit Trail" },
  { id: "s2", x: 31, y: 78, icon: ScanSearch, title: "{s2}", sub: "Account snapshots" },
  { id: "hand", x: 53.5, y: 50, icon: Layers, title: "Complete cases", sub: "Handed over only when whole" },
  { id: "mc", x: 75, y: 50, icon: Send, title: "Mission Control", sub: "Bundles, 2 runs at a time" },
  { id: "out", x: 93, y: 50, icon: CheckCircle2, title: "Results", sub: "Pass · Review · Fail" },
]
const EDGES: [string, string][] = [["bam", "s1"], ["bam", "s2"], ["s1", "hand"], ["s2", "hand"], ["hand", "mc"], ["mc", "out"]]
const W = 1000
const H = 360

function path(a: any, b: any) {
  const ax = (a.x / 100) * W + 70, ay = (a.y / 100) * H
  const bx = (b.x / 100) * W - 70, by = (b.y / 100) * H
  const mx = (ax + bx) / 2
  return `M${ax},${ay} C${mx},${ay} ${mx},${by} ${bx},${by}`
}

// Draw the overview of the systems and how the review moves between them.
export function SystemsDiagram({ live, overview, mcBusy }: { live: any; overview: any; mcBusy?: boolean }) {
  const st = states(live, overview, mcBusy)
  const names = overview?.names
  const [reduced, setReduced] = useState(false)
  useEffect(() => setReduced(matchMedia("(prefers-reduced-motion: reduce)").matches), [])
  const byId = Object.fromEntries(NODES.map((n) => [n.id, n]))
  return (
    <div className="relative w-full" style={{ aspectRatio: `${W} / ${H}` }}>
      <svg viewBox={`0 0 ${W} ${H}`} className="absolute inset-0 h-full w-full overflow-visible">
        <defs>
          <linearGradient id="wire" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2={W} y2="0">
            <stop offset="0" stopColor="#8a8780" stopOpacity=".35" />
            <stop offset="1" stopColor="#d6d3cc" stopOpacity=".35" />
          </linearGradient>
          <radialGradient id="pulse">
            <stop offset="0" stopColor="#d6d3cc" stopOpacity="1" />
            <stop offset="1" stopColor="#d6d3cc" stopOpacity="0" />
          </radialGradient>
        </defs>
        {EDGES.map(([a, b], i) => {
          const d = path(byId[a], byId[b])
          const hot = st[b] === "work" || st[a] === "work"
          return (
            <g key={a + b}>
              <motion.path d={d} fill="none" stroke="url(#wire)" strokeWidth={hot ? 2 : 1.4} strokeLinecap="round"
                initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 1.1, delay: 0.15 + i * 0.12, ease: [0.22, 1, 0.36, 1] }} />
              {!reduced && st[b] !== "off" && (
                <motion.g key={hot ? "hot" : "calm"} initial={{ opacity: 0 }} animate={{ opacity: hot ? 1 : 0.55 }} transition={{ duration: 0.6, delay: 1.1 }}>
                  {[0, 1, 2].map((k) => (
                    <circle key={k} r={hot ? 5 : 3.5} fill="url(#pulse)">
                      {/* negative begin: every pulse is already on its way, none waits at the corner */}
                      <animateMotion dur={hot ? "1.8s" : "4.6s"} begin={`-${k * (hot ? 0.6 : 1.53) + i * 0.37}s`} repeatCount="indefinite" path={d}
                        keyPoints="0;1" keyTimes="0;1" calcMode="spline" keySplines="0.45 0 0.55 1" />
                    </circle>
                  ))}
                </motion.g>
              )}
            </g>
          )
        })}
      </svg>
      {NODES.map((n, i) => {
        const s = st[n.id]
        const Icon = n.icon
        return (
          <motion.div key={n.id}
            initial={{ opacity: 0, scale: 0.92, filter: "blur(6px)" }} animate={{ opacity: 1, scale: 1, filter: "blur(0px)" }}
            transition={{ ...spring, delay: 0.05 + i * 0.07 }}
            className="absolute w-[148px] -translate-x-1/2 -translate-y-1/2" style={{ left: `${n.x}%`, top: `${n.y}%` }}>
            <div className={cx("glass spot rounded-xl p-3.5 shadow-[var(--float)] transition-[box-shadow,translate] duration-500 ease-[cubic-bezier(.22,1,.36,1)] hover:-translate-y-0.5 hover:shadow-[0_18px_44px_-14px_rgb(0_0_0/.28),0_0_0_1px_rgb(255_255_255/.06)]",
              s === "work" && "shadow-[0_0_0_1.5px_rgb(214_211_204/.7),0_16px_40px_-14px_rgb(214_211_204/.45)]")}>
              <div className="flex items-center justify-between">
                <div className={cx("grid h-9 w-9 place-items-center rounded-lg text-ink-2",
                  s === "off" ? "bg-ink/20" : "bg-white/[.04] text-mist shadow-[inset_0_0_0_1px_rgb(255_255_255/.1)]")}>
                  <Icon className="h-[18px] w-[18px]" strokeWidth={1.9} />
                </div>
                <Dot tone={s === "work" ? "work" : s === "done" ? "ok" : s === "wait" ? "warn" : s === "off" ? "off" : "idle"} pulse={s === "work" || s === "wait"} />
              </div>
              <div className="mt-3 truncate text-[14px] font-semibold tracking-[-0.01em]">{n.title.replace("{s1}", names?.system1 || "System 1").replace("{s2}", names?.system2 || "System 2")}</div>
              <div className="mt-0.5 text-[11.5px] leading-snug text-ink-3">
                {s === "wait" ? "Waiting for sign-in" : s === "off" ? "Not set up" : n.sub}
              </div>
            </div>
          </motion.div>
        )
      })}
    </div>
  )
}

// Show the most recent run, customer activity and shortcuts into the rest of the app.
export function Home({ overview, live, go }: { overview: any; live: any; go: (v: any, run?: string | null) => void }) {
  const mapRun = (overview?.runs || []).find((r: any) => r.hasMap)
  const [map, setMap] = useState<any>(null)
  const [open, setOpen] = useState<TimelineFocus | null>(null)
  useEffect(() => {
    let alive = true
    if (mapRun) get(`map?run=${mapRun.name}`).then((m) => alive && setMap(m)).catch(() => alive && setMap(null))
    return () => { alive = false }
  }, [mapRun?.name])
  const mcData = useMcRun(mapRun?.name)
  const ix = useMemo(() => (mcData ? mcIndex(mcData) : null), [mcData])
  // the customers Mission Control is working on come first, then the biggest
  const customers = useMemo(() => {
    const busy = (c: any) => (c.sub_worktypes || []).some((t: any) => laneState((t.time_clusters || []).flatMap((k: any) => k.instructions || []), ix, map?.instructions || {}).state === "reviewing")
    return (map?.customers || []).filter((c: any) => c.instructions > 1)
      .map((c: any) => ({ c, busy: busy(c) }))
      .sort((a: any, b: any) => (b.busy ? 1 : 0) - (a.busy ? 1 : 0) || b.c.instructions - a.c.instructions)
      .slice(0, 6).map((e: any) => e.c)
  }, [map, ix])
  const nameOf = (cust: string) => (map?.customers || []).find((c: any) => c.client_number === cust)?.client_names?.[0]
  const running = live?.job && live.job.code === null

  return (
    <div>
      <section className="spot relative overflow-hidden rounded-2xl bg-surface px-12 pt-12 pb-8 shadow-[var(--lift)]">
        <div className="pointer-events-none absolute -top-40 -right-24 h-[420px] w-[620px] rounded-full bg-[radial-gradient(closest-side,rgb(255_255_255/.05),transparent)]" />
        <div className="relative flex items-start justify-between gap-10">
          <div className="max-w-[620px]">
            <Eyebrow caret>Statics daily oversight</Eyebrow>
            <h1 className="display mt-5 text-[46px] font-normal">
              Every instruction, checked end to end.{" "}
              <span className="text-ink/35">Documents, snapshots and review in one connected flow.</span>
            </h1>
          </div>
          <div className="flex shrink-0 flex-col items-end gap-2 pt-2">
            <Button size="lg" onClick={() => go(running ? "live" : "run")}>
              {running ? "Open the live run" : "Start a run"} <ArrowRight className="h-4 w-4" />
            </Button>
            <span className="text-[12px] text-ink-3">{running ? live.job.label : "Choose the BAM Report and the cases"}</span>
          </div>
        </div>
        <div className="relative mt-6 -mx-2">
          <SystemsDiagram live={live} overview={overview} mcBusy={!!ix?.live.length} />
        </div>
      </section>

      <section className="mt-10">
        <div className="mb-5 flex items-end justify-between">
          <div>
            <Eyebrow>Documents map</Eyebrow>
            <h2 className="title mt-2 text-[24px] font-medium">
              How the instructions fit together
              {mapRun && <span className="text-ink-3"> · {runLabel(mapRun.name)}</span>}
            </h2>
          </div>
          {mapRun && <Button kind="ghost" onClick={() => go("map", mapRun.name)}>Open the documents map <ArrowRight className="h-4 w-4" /></Button>}
        </div>
        <AnimatePresence initial={false}>
          {ix?.live.map((b) => (
            <motion.div key={b.gid} initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={spring} className="mb-4">
              <NowCard b={b} client={nameOf(b.client)} onMap={map ? () => setOpen({ gid: b.gid }) : undefined}
                account={(iid) => map?.instructions?.[iid]?.client_account_number} />
            </motion.div>
          ))}
        </AnimatePresence>
        {customers.length ? (
          <LayoutGroup id="home-map">
            <div className="grid grid-cols-3 items-start gap-4">
              {customers.map((c: any, i: number) => (
                <CustomerCard key={c.client_number} customer={c} instructions={map.instructions} mc={ix} index={i}
                  onOpen={(f) => setOpen({ customer: c.client_number, ...f })} />
              ))}
            </div>
          </LayoutGroup>
        ) : (
          <div className="card px-8 py-10 text-[15px] text-ink-2">
            {mapRun ? "The latest run has no customer with more than one instruction." :
              "The mapping appears here after the first run has downloaded its cases (the coordinator writes it once every case is settled)."}
          </div>
        )}
      </section>
      {open && mapRun && <TimelineExplorer run={mapRun.name} system1={overview?.names?.system1 || "System 1"}
        focus={open} mc={ix} onClose={() => setOpen(null)} />}
    </div>
  )
}
