"use client"
import { AnimatePresence, LayoutGroup, motion, MotionConfig } from "framer-motion"
import { Settings2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { get, spring, usePoll } from "@/lib/api"
import { cx, Dot } from "@/components/ui"
import { Pointer } from "@/components/Pointer"
import { QuestionCard } from "@/components/QuestionCard"
import { Intro } from "@/components/Intro"
import { Brand, Landing, Testing, Tools } from "@/components/Landing"
import { Home } from "@/components/Home"
import { NewRun } from "@/components/NewRun"
import { LiveRun } from "@/components/LiveRun"
import { MissionControl } from "@/components/MissionControl"
import { MapView } from "@/components/MapView"
import { Report } from "@/components/Report"
import { ClearAll } from "@/components/ClearAll"
import { BamExplorer } from "@/components/explore/BamExplorer"
import { Settings } from "@/components/Settings"
import { Snapshot } from "@/components/Snapshot"
import { Assistant } from "@/components/Assistant"

const VIEWS = ["landing", "tools", "settings", "home", "run", "live", "mc", "map", "report", "snapshot", "clean", "explore", "assistant"] as const
export type View = (typeof VIEWS)[number]
// Each screen is a step in the browser's history (#mc, #run ...), so the browser's Back / Forward move between screens.
const fromHash = (): View => { const v = location.hash.slice(1).split("/")[0]; return (VIEWS as readonly string[]).includes(v) ? v as View : "landing" }   // #assistant/<case>
type Names = { system1: string; system2: string }

// Each module is a card on the tools page; its screens become the tabs of the top bar once it is open.
// One environment (user, 2026-12-11): every module everywhere; `testing` puts a small "Testing" label on a module.
const MODULES: { group: string; title: (n: Names) => string; text: (n: Names) => string; art: string; testing?: boolean
  screens: { id: View; label: string }[] }[] = [
  {
    group: "AI Statics Review", title: () => "AI Statics Review", art: "/art/step-report.webp", testing: true,
    text: (n) => `Checks each day's static changes end to end: ${n.system1} documents, ${n.system2} snapshots and the Mission Control review.`,
    screens: [
      { id: "home", label: "Overview" },
      { id: "run", label: "New run" },
      { id: "live", label: "Live run" },
      { id: "mc", label: "Mission Control" },
      { id: "map", label: "Documents map" },
      { id: "report", label: "Daily report" },
      { id: "snapshot", label: "Snapshot test" },
      { id: "clean", label: "Clear all" },
    ],
  },
  {
    group: "Processor assistant", title: () => "Processor assistant", art: "/art/step-check.webp", testing: true,
    text: (n) => `Everything the ${n.system1} side bar does for your cases: what needs you, the automatic checks, a live activity log and the snapshot.`,
    screens: [{ id: "assistant", label: "My cases" }],
  },
  {
    group: "Population", title: (n) => `Explore ${n.system1} queues`, art: "/art/step-gather.webp",
    text: (n) => `Drop the BAM report or paste the ${n.system1} reports to see every dealing case whose client also has a static case.`,
    screens: [{ id: "explore", label: "Explore queues" }],
  },
]
const PLAIN: Names = { system1: "System 1", system2: "System 2" }

// Keep track of the open screen and share the current job across the app.
export default function Page() {
  const [view, setView] = useState<View>("landing")
  const [ready, setReady] = useState(false)                 // the intro's curtain has lifted
  const reveal = useCallback(() => setReady(true), [])
  const [focusRun, setFocusRun] = useState<string | null>(null)
  const envPoll = usePoll(() => get<{ names?: Names; configured?: boolean }>("env"), 5000)
  const [saved, setSaved] = useState<Names | null>(null)    // names from a settings file just dropped, until the polls catch up
  const env = !!envPoll.data                               // the server has answered
  const modules = MODULES
  const overview = usePoll(() => get("overview").catch(() => null), 5000)
  const live = usePoll(() => get("live?since=0").catch(() => null), 1000)
  const job = live.data?.job
  const running = job && job.code === null
  const names: Names = saved || overview.data?.names || envPoll.data?.names || PLAIN
  // Open a screen and carry over a selected run if the user arrived from another screen.
  const go = useCallback((v: View, run?: string | null) => {
    if (run !== undefined) setFocusRun(run)
    if (v !== fromHash()) history.pushState(null, "", v === "landing" ? location.pathname + location.search : `#${v}`)
    setView(v)
  }, [])
  useEffect(() => {                                       // open the screen in the address, and follow Back / Forward
    const follow = () => setView(fromHash())
    follow()
    addEventListener("popstate", follow)
    return () => removeEventListener("popstate", follow)
  }, [])
  const mainRef = useRef<HTMLElement>(null)
  const mod = modules.find((m) => m.screens.some((s) => s.id === view))
  const screen = view === "landing" || view === "tools" || view === "settings" || mod                // a tool screen only if its module is allowed here
  useEffect(() => {                                       // an address naming a screen that does not exist
    if (env && !screen) { history.replaceState(null, "", location.pathname + location.search); setView("landing") }
  }, [env, screen])

  return (
    <MotionConfig reducedMotion="user" transition={spring}>
      <div className="aura" />
      <div className="grain" />
      <AnimatePresence mode="wait" initial={false}>
        {view === "landing" ? (
          <motion.div key="landing" className="relative" exit={{ opacity: 0, transition: { duration: 0.25 } }}>
            <Landing ready={ready} lost={!!envPoll.error} onTools={() => go("tools")} onSettings={() => go("settings")} />
          </motion.div>
        ) : (
          <motion.div key="app" className="relative flex h-screen flex-col" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
            <TopBar module={mod} view={view} go={go} job={job} running={!!running} lost={!!envPoll.error} />
            <main ref={mainRef} className="relative z-10 flex-1 overflow-y-auto">
              <AnimatePresence mode="wait" initial={false} onExitComplete={() => mainRef.current?.scrollTo({ top: 0 })}>
                {screen && <motion.div key={view}
                  initial={{ opacity: 0, y: 8 }}                 // no blur: a blurred whole screen is slow to draw in the VDI
                  animate={{ opacity: 1, y: 0, transitionEnd: { transform: "none" } }}
                  exit={{ opacity: 0, transition: { duration: 0.1 } }}>
                  {view === "tools" ? (
                    <Tools tools={modules.map((m) => ({
                      id: m.group, title: m.title(names), text: m.text(names), art: m.art, testing: m.testing,
                      screens: m.screens.map((s) => s.label), open: () => go(m.screens[0].id),
                    }))} />
                  ) : (
                    <div className={view === "home" || view === "assistant" ? "h-full" : "mx-auto max-w-[1280px] px-10 py-10"}>   {/* My cases: its own queue + full-width case */}   {/* the Overview is a full-width landing */}
                      {view === "home" && <Home overview={overview.data} live={live.data} go={go} />}
                      {view === "run" && <NewRun overview={overview.data} busy={!!running} onStarted={() => go("live")} />}
                      {view === "live" && <LiveRun live={live.data} overview={overview.data} go={go} />}
                      {view === "mc" && <MissionControl names={overview.data?.names} job={job} focus={focusRun} />}
                      {view === "map" && <MapView runs={overview.data?.runs || []} focus={focusRun} system1={names.system1} />}
                      {view === "report" && <Report />}
                      {view === "snapshot" && <Snapshot system2={names.system2} />}
                      {view === "assistant" && <Assistant system2={names.system2} />}
                      {view === "clean" && <ClearAll job={job} onNewRun={() => go("run")} />}
                      {view === "explore" && <BamExplorer system1={names.system1} system2={names.system2} />}
                      {view === "settings" && <Settings names={names} configured={envPoll.data?.configured}
                        onSaved={() => get<{ names: Names }>("env").then((e) => setSaved(e.names))} />}
                    </div>
                  )}
                </motion.div>}
              </AnimatePresence>
            </main>
          </motion.div>
        )}
      </AnimatePresence>
      <Intro onReveal={reveal} />
      <QuestionCard job={job} />
      <Pointer />
    </MotionConfig>
  )
}

/** The slim bar over every tool screen: logos (home), Tools, the open module's screens as tabs (+ its Testing label), run status. */
function TopBar({ module: mod, view, go, job, running, lost }: {
  module?: (typeof MODULES)[number]; view: View; go: (v: View) => void; job: any; running: boolean; lost: boolean
}) {
  const busyOn = job?.kind === "send" ? "mc" : "live"
  return (
    <header className="glass relative z-30 flex h-14 shrink-0 items-center gap-2 border-b border-line px-6">
      <button onClick={() => go("landing")} aria-label="Back to the start page" className="mr-2 rounded-lg px-1 py-1"><Brand small /></button>
      <span className="h-5 w-px bg-line" />
      <button onClick={() => go("tools")}
        className={cx("h-8 rounded-full px-3 text-[13px] font-medium transition-colors", view === "tools" ? "bg-white/[.08] text-ink" : "text-ink-2 hover:text-ink")}>Tools</button>
      {mod && <>
        <span className="text-[13px] text-ink-3">/</span>
        {mod.testing && <Testing />}
        <LayoutGroup id="tabs">
          <nav className="scroll-thin flex min-w-0 items-center gap-0.5 overflow-x-auto">
            {mod.screens.map(({ id, label }) => {
              const on = view === id
              return (
                <motion.button key={id} onClick={() => go(id)} whileTap={{ scale: 0.97 }} aria-current={on ? "page" : undefined}
                  className={cx("relative flex h-8 shrink-0 items-center gap-2 rounded-full px-3 text-[13px] font-medium transition-colors", on ? "text-ink" : "text-ink-2 hover:text-ink")}>
                  {on && <motion.span layoutId="tab-pill" className="absolute inset-0 rounded-full bg-white/[.09] shadow-[inset_0_0_0_1px_rgb(255_255_255/.08)]" />}
                  <span className="relative whitespace-nowrap">{label}</span>
                  {((id === "live" && job?.kind === "run") || (id === "mc" && job?.kind === "send")) && running && <span className="relative"><Dot tone="work" pulse /></span>}
                </motion.button>
              )
            })}
          </nav>
        </LayoutGroup>
      </>}
      <span className="flex-1" />
      {running && view !== busyOn && (
        <button onClick={() => go(busyOn)}
          className="flex h-8 shrink-0 items-center gap-2 rounded-full bg-sky/12 px-3 text-[12.5px] font-medium text-sky transition-colors hover:bg-sky/20">
          <Dot tone="work" pulse /> {job?.kind === "send" ? "Sending to Mission Control" : "Run in progress"}
        </button>
      )}
      {lost && <span className="shrink-0 text-[12px] text-fail" title="The CCLA AI window lost its server. Is Run.cmd still open?">Server lost: is Run.cmd still open?</span>}
      <button onClick={() => go("settings")} aria-label="Settings" title="Settings"
        className={cx("grid h-8 w-8 shrink-0 place-items-center rounded-full transition-colors", view === "settings" ? "bg-white/[.09] text-ink" : "text-ink-3 hover:text-ink")}>
        <Settings2 className="h-[17px] w-[17px]" strokeWidth={1.8} />
      </button>
    </header>
  )
}
