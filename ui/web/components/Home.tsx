"use client"
import { motion } from "framer-motion"
import { ArrowRight } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { spring } from "@/lib/api"
import { cx, Eyebrow } from "./ui"
import { mcIndex, useMcRun } from "./McProgress"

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
  { id: "bam", x: 7, y: 50, title: "BAM Report", sub: "Cases with Process Status Ended" },
  { id: "s1", x: 29, y: 18, title: "{s1}", sub: "Documents + Audit Trail" },
  { id: "s2", x: 29, y: 82, title: "{s2}", sub: "Account snapshots" },
  { id: "hand", x: 51, y: 50, title: "Complete cases", sub: "Handed over only when whole" },
  { id: "mc", x: 73, y: 50, title: "Mission Control", sub: "Bundles, 2 runs at a time" },
  { id: "out", x: 93, y: 50, title: "Results", sub: "Pass · Review · Fail" },
]
const EDGES: [string, string][] = [["bam", "s1"], ["bam", "s2"], ["s1", "hand"], ["s2", "hand"], ["hand", "mc"], ["mc", "out"]]
const W = 1000
const H = 300
const GAP = 16                                          // the wire stops just short of each status circle

function path(a: any, b: any) {
  const ax = (a.x / 100) * W + GAP, ay = (a.y / 100) * H
  const bx = (b.x / 100) * W - GAP, by = (b.y / 100) * H
  const mx = (ax + bx) / 2
  return `M${ax},${ay} C${mx},${ay} ${mx},${by} ${bx},${by}`
}

// The run's flow: each system is a status circle on the wire with its number, name and one line - no boxes, no icons.
function SystemsDiagram({ live, overview, mcBusy }: { live: any; overview: any; mcBusy?: boolean }) {
  const st = states(live, overview, mcBusy)
  const names = overview?.names
  const [reduced, setReduced] = useState(false)
  useEffect(() => setReduced(matchMedia("(prefers-reduced-motion: reduce)").matches), [])
  const byId = Object.fromEntries(NODES.map((n) => [n.id, n]))
  return (
    <div className="relative w-full pb-24" >
      <div className="relative w-full" style={{ aspectRatio: `${W} / ${H}` }}>
        <svg viewBox={`0 0 ${W} ${H}`} className="absolute inset-0 h-full w-full overflow-visible">
          <defs>
            <radialGradient id="pulse">
              <stop offset="0" stopColor="#f5f4f0" stopOpacity="1" />
              <stop offset="1" stopColor="#f5f4f0" stopOpacity="0" />
            </radialGradient>
          </defs>
          {EDGES.map(([a, b], i) => {
            const d = path(byId[a], byId[b])
            const hot = st[b] === "work" || st[a] === "work"
            return (
              <g key={a + b}>
                <motion.path d={d} fill="none" stroke="#f5f4f0" strokeOpacity={hot ? 0.55 : 0.22} strokeWidth={hot ? 1.6 : 1.1} strokeLinecap="round"
                  initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 1.1, delay: 0.15 + i * 0.12, ease: [0.22, 1, 0.36, 1] }} />
                {!reduced && st[b] !== "off" && (
                  <motion.g key={hot ? "hot" : "calm"} initial={{ opacity: 0 }} animate={{ opacity: hot ? 1 : 0.5 }} transition={{ duration: 0.6, delay: 1.1 }}>
                    {[0, 1, 2].map((k) => (
                      <circle key={k} r={hot ? 4.5 : 3} fill="url(#pulse)">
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
          const ring = { work: "bg-ink shadow-[0_0_0_6px_rgb(245_244_240/.12),0_0_24px_rgb(245_244_240/.5)]", done: "bg-pass shadow-[0_0_0_5px_rgb(60_207_145/.14)]",
            wait: "bg-review shadow-[0_0_0_5px_rgb(232_169_58/.16)]", off: "border border-dashed border-ink/30", idle: "border-[1.5px] border-ink/55 bg-night" }[s]
          return (
            <motion.div key={n.id} className="absolute w-[180px] -translate-x-1/2" style={{ left: `${n.x}%`, top: `${n.y}%` }}
              initial={{ opacity: 0, y: 8, filter: "blur(6px)" }} animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
              transition={{ ...spring, delay: 0.05 + i * 0.07 }}>
              <span className={cx("absolute left-1/2 top-0 block h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full transition-[background-color,box-shadow] duration-500", ring)}>
                {(s === "work" || s === "wait") && <span className={cx("absolute inset-0 animate-ping rounded-full opacity-50 motion-reduce:hidden", s === "work" ? "bg-ink" : "bg-review")} />}
              </span>
              <div className="pt-6 text-center">
                <div className="eyebrow text-ink-3">{String(i + 1).padStart(2, "0")}</div>
                <div className="mt-1.5 truncate text-[16px] font-light tracking-[-0.01em]">{n.title.replace("{s1}", names?.system1 || "System 1").replace("{s2}", names?.system2 || "System 2")}</div>
                <div className="mt-1 text-[12.5px] leading-snug text-ink-3">{s === "wait" ? "Waiting for sign-in" : s === "off" ? "Not set up" : s === "work" ? "Working now" : n.sub}</div>
              </div>
            </motion.div>
          )
        })}
      </div>
    </div>
  )
}

const EASE = [0.16, 1, 0.3, 1] as const
const inView = (delay = 0) => ({
  initial: { opacity: 0, y: 24, filter: "blur(8px)" },
  whileInView: { opacity: 1, y: 0, filter: "blur(0px)", transitionEnd: { filter: "none" } },
  viewport: { once: true, amount: 0.2 },
  transition: { duration: 0.8, ease: EASE, delay },
})
const SCREENS = [
  { id: "run", title: "New run", text: "Pick the BAM Report and the cases, then start. Nothing runs until you press Start." },
  { id: "live", title: "Live run", text: "Follow each case as its documents and snapshots arrive." },
  { id: "mc", title: "Mission Control", text: "Choose the bundles to send for review and read the results." },
  { id: "map", title: "Documents map", text: "See how each client's instructions and documents fit together." },
  { id: "report", title: "Daily report", text: "The day's summary: what was checked, held and sent." },
  { id: "clean", title: "Clear all", text: "Remove this tool's output when you want a fresh start." },
]

// The tool's own landing page: a full-width hero with one clear action, the run's live flow, then what is inside.
export function Home({ overview, live, go }: { overview: any; live: any; go: (v: any, run?: string | null) => void }) {
  const mapRun = (overview?.runs || []).find((r: any) => r.hasMap)
  const mcData = useMcRun(mapRun?.name)                 // a send started from the console still lights Mission Control
  const ix = useMemo(() => (mcData ? mcIndex(mcData) : null), [mcData])
  const running = live?.job && live.job.code === null

  return (
    <div>
      <section className="relative flex min-h-[560px] h-[calc(100vh-56px)] items-end overflow-hidden">
        <motion.img src="/art/step-review.webp" alt="" aria-hidden className="absolute inset-0 h-full w-full object-cover object-[50%_30%]"
          initial={{ scale: 0.94, opacity: 0 }} animate={{ scale: 1.03, opacity: 1 }} transition={{ duration: 2, ease: EASE }} />
        <div className="absolute inset-0 bg-[linear-gradient(to_top,var(--color-night)_4%,rgb(10_10_10/.8)_34%,rgb(10_10_10/.25)_70%,transparent)]" />
        <div className="relative mx-auto flex w-full max-w-[1280px] flex-wrap items-end justify-between gap-10 px-10 pb-16">
          <div className="max-w-3xl">
            <motion.div {...inView()}><Eyebrow>AI Statics Review</Eyebrow></motion.div>
            <motion.h1 {...inView(0.05)} className="display mt-6 text-[clamp(44px,5.6vw,84px)]">
              Every instruction,<br />checked end to end.
            </motion.h1>
            <motion.p {...inView(0.12)} className="mt-6 max-w-xl text-[17px] leading-relaxed text-ink-2">
              Documents, account snapshots and the Mission Control review, in one connected flow.
            </motion.p>
          </div>
          <motion.button {...inView(0.2)} onClick={() => go(running ? "live" : "run")} whileTap={{ scale: 0.97 }}
            className="inline-flex h-16 shrink-0 items-center gap-3 rounded-full bg-ink px-10 text-[18px] font-medium text-night shadow-[0_14px_40px_-14px_rgb(245_244_240/.55)] transition-colors hover:bg-[#fbfaf7]">
            {running ? "Open the live run" : "Start a run"} <ArrowRight className="h-5 w-5" />
          </motion.button>
        </div>
      </section>

      <section className="mx-auto max-w-[1280px] border-t border-line px-10 pt-24">
        <div className="mb-14 flex flex-wrap items-end justify-between gap-6">
          <div>
            <motion.div {...inView()}><Eyebrow>How a run works</Eyebrow></motion.div>
            <motion.h2 {...inView(0.05)} className="display mt-5 text-[clamp(32px,3.6vw,48px)]">From the BAM Report<br />to a checked result.</motion.h2>
          </div>
          <motion.p {...inView(0.1)} className="max-w-xs text-[15px] leading-relaxed text-ink-2">The circles light up live while a run is going.</motion.p>
        </div>
        <SystemsDiagram live={live} overview={overview} mcBusy={!!ix?.live.length} />
      </section>

      <section className="mx-auto max-w-[1280px] border-t border-line px-10 py-24">
        <motion.div {...inView()}><Eyebrow>Inside this tool</Eyebrow></motion.div>
        <motion.h2 {...inView(0.05)} className="display mt-5 mb-14 text-[clamp(32px,3.6vw,48px)]">Everything for the daily review.</motion.h2>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {SCREENS.map((s, i) => (
            <motion.button key={s.id} {...inView(0.04 * i)} onClick={() => go(s.id)} whileTap={{ scale: 0.985 }}
              className="card spot group flex min-h-[190px] flex-col p-7 text-left transition-shadow duration-500 hover:shadow-[0_0_0_1px_rgb(255_255_255/.16)]">
              <div className="flex items-center justify-between">
                <span className="eyebrow text-ink-3">{String(i + 1).padStart(2, "0")}</span>
                <ArrowRight className="h-4 w-4 text-ink-3 transition-transform duration-300 group-hover:translate-x-0.5 group-hover:text-ink" />
              </div>
              <h3 className="title mt-auto text-[22px] font-light">{s.title}</h3>
              <p className="mt-2 text-[14px] leading-relaxed text-ink-2">{s.text}</p>
            </motion.button>
          ))}
        </div>
      </section>
    </div>
  )
}
