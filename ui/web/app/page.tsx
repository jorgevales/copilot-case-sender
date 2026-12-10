"use client"
import { AnimatePresence, LayoutGroup, motion, MotionConfig, useScroll, useTransform } from "framer-motion"
import { Activity, FileText, LayoutGrid, Network, PanelLeftClose, PanelLeftOpen, Play, Send, Telescope, Trash2 } from "lucide-react"
import { Fragment, useCallback, useEffect, useRef, useState } from "react"
import { get, spring, usePoll } from "@/lib/api"
import { cx, Dot, Logo } from "@/components/ui"
import { Pointer } from "@/components/Pointer"
import { QuestionCard } from "@/components/QuestionCard"
import { Home } from "@/components/Home"
import { NewRun } from "@/components/NewRun"
import { LiveRun } from "@/components/LiveRun"
import { MissionControl } from "@/components/MissionControl"
import { MapView } from "@/components/MapView"
import { Report } from "@/components/Report"
import { ClearAll } from "@/components/ClearAll"
import { BamExplorer } from "@/components/explore/BamExplorer"

export type View = "home" | "run" | "live" | "mc" | "map" | "report" | "clean" | "explore"

const WIDE = 272, NARROW = 76                       // the sidebar open / compressed to its icons

// Each module is a headed group in the side bar; a new module adds its screens with its own group name.
const NAV: { id: View; label: string; icon: any; group: string }[] = [
  { id: "home", label: "Overview", icon: LayoutGrid, group: "AI Statics Review" },
  { id: "run", label: "New run", icon: Play, group: "AI Statics Review" },
  { id: "live", label: "Live run", icon: Activity, group: "AI Statics Review" },
  { id: "mc", label: "Mission Control", icon: Send, group: "AI Statics Review" },
  { id: "map", label: "Documents map", icon: Network, group: "AI Statics Review" },
  { id: "report", label: "Daily report", icon: FileText, group: "AI Statics Review" },
  { id: "clean", label: "Clear all", icon: Trash2, group: "AI Statics Review" },
  { id: "explore", label: "Explore the BAM report", icon: Telescope, group: "Population" },
]

// Keep track of the open screen and share the current job across the app.
export default function Page() {
  const [view, setView] = useState<View>("home")
  const [focusRun, setFocusRun] = useState<string | null>(null)
  const overview = usePoll(() => get("overview"), 5000)
  const live = usePoll(() => get("live?since=0"), 1000)
  const job = live.data?.job
  const running = job && job.code === null
  const names = overview.data?.names
  const [narrow, setNarrow] = useState(false)          // remembered on this computer
  useEffect(() => setNarrow(localStorage.getItem("ccla-sidebar") === "narrow"), [])
  // Remember whether the user prefers the navigation panel folded away.
  const fold = () => setNarrow((n) => {
    localStorage.setItem("ccla-sidebar", n ? "wide" : "narrow")
    return !n
  })
  // Open a screen and carry over a selected run if the user arrived from another screen.
  const go = useCallback((v: View, run?: string | null) => {
    if (run !== undefined) setFocusRun(run)
    setView(v)
  }, [])
  // The large title collapses into a small glass bar once it scrolls away (wayfinding on long screens).
  const mainRef = useRef<HTMLElement>(null)
  const { scrollY } = useScroll({ container: mainRef })
  const barOpacity = useTransform(scrollY, [70, 110], [0, 1])
  const barY = useTransform(scrollY, [70, 110], [-8, 0])
  const barEvents = useTransform(barOpacity, (o) => (o > 0.5 ? "auto" : "none"))
  const here = NAV.find((n) => n.id === view)!

  // Show the navigation and the section selected in it.
  return (
    <MotionConfig reducedMotion="user" transition={spring}>
      <div className="aura" />
      <div className="grain" />
      <div className="relative flex h-screen overflow-hidden" style={{ ["--side-half" as any]: `${(narrow ? NARROW : WIDE) / 2}px` }}>
        <motion.aside initial={false} animate={{ width: narrow ? NARROW : WIDE }} transition={{ type: "spring", bounce: 0, duration: 0.35 }}
          className="glass relative z-20 flex shrink-0 flex-col overflow-hidden border-r border-line">
          <div className={cx("relative pt-7 pb-6", narrow ? "px-0" : "px-6")}>
            {narrow ? (
              <div className="flex justify-center"><img src="/brand/icon.svg" alt="CCLA AI" className="h-[30px] w-[30px]" /></div>
            ) : (
              <div className="w-[224px]">
                <div className="flex items-center gap-3 text-ink">
                  <Logo src="/brand/ccla.svg" label="CCLA" className="h-[26px] w-[69px]" />
                  <span className="text-[13px] font-light text-ink-3">×</span>
                  <Logo src="/brand/fnz.svg" label="FNZ" className="h-[19px] w-[56px]" />
                </div>
                <div className="mt-4 leading-tight">
                  <div className="text-[15px] font-semibold tracking-[-0.01em]">CCLA AI</div>
                  <div className="text-[13px] text-ink-3">Statics Daily Oversight</div>
                </div>
              </div>
            )}
            <button onClick={fold} aria-label={narrow ? "Open the side bar" : "Compress the side bar"} title={narrow ? "Open the side bar" : "Compress the side bar"}
              aria-expanded={!narrow}
              className={cx("grid h-8 w-8 place-items-center rounded-lg text-ink-3 transition-colors hover:bg-ink/5 hover:text-deep",
                narrow ? "mx-auto mt-4" : "absolute top-6 right-3")}>
              {narrow ? <PanelLeftOpen className="h-[18px] w-[18px]" strokeWidth={1.8} /> : <PanelLeftClose className="h-[18px] w-[18px]" strokeWidth={1.8} />}
            </button>
          </div>
          <LayoutGroup id="nav">
            <nav className="flex flex-col gap-0.5 px-3">
              {NAV.map(({ id, label, icon: Icon, group }, i) => {
                const on = view === id
                const heading = group !== NAV[i - 1]?.group && (narrow ? <div className={cx("mx-auto my-2 h-px w-8 bg-line", !i && "hidden")} />
                  : <div className={cx("eyebrow px-3 pb-1.5 text-ink-3", i ? "pt-5" : "pt-1")}>{group}</div>)
                return <Fragment key={id}>{heading}
                  <motion.button onClick={() => go(id)} whileTap={{ scale: 0.98 }} title={narrow ? label : undefined} aria-label={label}
                    className={cx("relative flex h-10 items-center gap-3 rounded-xl text-left text-[14px] transition-colors", narrow ? "justify-center px-0" : "px-3",
                      on ? "text-ink" : "text-ink-2 hover:text-ink")}>
                    {on && <motion.span layoutId="nav-pill" className="absolute inset-0 rounded-xl bg-white shadow-[var(--lift)]" />}
                    <Icon className={cx("relative h-[18px] w-[18px] shrink-0", on ? "text-deep" : "text-ink-3")} strokeWidth={1.8} />
                    {!narrow && <span className="relative flex-1 whitespace-nowrap font-medium">{label}</span>}
                    {((id === "live" && job?.kind === "run") || (id === "mc" && job?.kind === "send")) && running &&
                      <span className={cx(narrow ? "absolute top-2 right-2" : "relative")}><Dot tone="work" pulse /></span>}
                  </motion.button></Fragment>
              })}
            </nav>
          </LayoutGroup>
          <div className={cx("mt-auto pb-6", narrow ? "px-0" : "px-6")}>
            {!narrow && <div className="eyebrow mb-3 text-ink-3">Connected systems</div>}
            <SystemRow narrow={narrow} label={names?.system1 || "System 1"} tone={running && job?.kind === "run" ? "work" : "idle"} />
            <SystemRow narrow={narrow} label={names?.system2 || "System 2"} tone={running && job?.kind === "run" ? "work" : "idle"} />
            <SystemRow narrow={narrow} label="Mission Control" tone={!overview.data ? "idle" : !overview.data.mc?.combined ? "off" : running && job?.kind === "send" ? "work" : "ok"}
              note={overview.data && !overview.data.mc?.combined ? "not set up" : undefined} />
            {overview.error && (narrow ? <p className="mt-3 text-center text-[16px] text-fail" title="The CCLA AI window lost its server. Is Run.cmd ui still open?">!</p>
              : <p className="mt-3 text-[12px] text-fail">The CCLA AI window lost its server. Is Run.cmd ui still open?</p>)}
          </div>
        </motion.aside>

        <main ref={mainRef} className="scroll-thin relative z-10 flex-1 overflow-y-auto">
          <div className="sticky top-0 z-30 h-0">
            <motion.div style={{ opacity: barOpacity, y: barY, pointerEvents: barEvents as any }}
              className="glass flex h-14 items-center gap-3 border-b border-line px-10 shadow-[0_8px_24px_-18px_rgb(17_26_74/.35)]">
              <here.icon className="h-4 w-4 text-deep" strokeWidth={1.9} />
              <span className="text-[14px] font-semibold tracking-[-0.01em]">{here.label}</span>
              <span className="flex-1" />
              {running && view !== (job?.kind === "send" ? "mc" : "live") && (
                <button onClick={() => go(job?.kind === "send" ? "mc" : "live")}
                  className="flex h-8 items-center gap-2 rounded-full bg-sky/12 px-3 text-[12.5px] font-medium text-deep transition-colors hover:bg-sky/20">
                  <Dot tone="work" pulse /> {job?.kind === "send" ? "Sending to Mission Control" : "Run in progress"}
                </button>
              )}
              <button onClick={() => mainRef.current?.scrollTo({ top: 0, behavior: "smooth" })}
                className="h-8 rounded-full px-3 text-[12.5px] font-medium text-ink-3 transition-colors hover:text-ink">Back to top</button>
            </motion.div>
          </div>
          <div className="mx-auto max-w-[1280px] px-10 py-10">
            <AnimatePresence mode="wait" initial={false} onExitComplete={() => mainRef.current?.scrollTo({ top: 0 })}>
              <motion.div key={view}
                initial={{ opacity: 0, y: 12, filter: "blur(4px)" }}
                animate={{ opacity: 1, y: 0, filter: "blur(0px)", transitionEnd: { filter: "none", transform: "none" } }}
                exit={{ opacity: 0, y: -4, filter: "blur(2px)", transition: { duration: 0.12 } }}>
                {view === "home" && <Home overview={overview.data} live={live.data} go={go} />}
                {view === "run" && <NewRun overview={overview.data} busy={!!running} onStarted={() => go("live")} />}
                {view === "live" && <LiveRun live={live.data} overview={overview.data} go={go} />}
                {view === "mc" && <MissionControl names={names} job={job} focus={focusRun} />}
                {view === "map" && <MapView runs={overview.data?.runs || []} focus={focusRun} system1={names?.system1 || "System 1"} />}
                {view === "report" && <Report />}
                {view === "clean" && <ClearAll job={job} onNewRun={() => go("run")} />}
                {view === "explore" && <BamExplorer />}
              </motion.div>
            </AnimatePresence>
          </div>
        </main>
      </div>
      <QuestionCard job={job} />
      <Pointer />
    </MotionConfig>
  )
}

// Show a small status row for one of the connected systems.
function SystemRow({ label, tone, note, narrow }: { label: string; tone: "idle" | "work" | "ok" | "off"; note?: string; narrow?: boolean }) {
  const word = note ?? { idle: "idle", work: "working", ok: "ready", off: "off" }[tone]
  if (narrow) return <div className="flex h-8 items-center justify-center" title={`${label}: ${word}`}><Dot tone={tone} pulse={tone === "work"} /></div>
  return (
    <div className="flex h-8 items-center gap-2.5 text-[13px]">
      <Dot tone={tone} pulse={tone === "work"} />
      <span className="flex-1 truncate text-ink-2">{label}</span>
      <span className="text-[12px] text-ink-3">{word}</span>
    </div>
  )
}
