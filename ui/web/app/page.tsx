"use client"
import { AnimatePresence, LayoutGroup, motion, MotionConfig } from "framer-motion"
import { Activity, FileText, LayoutGrid, Network, Play, Send, Trash2 } from "lucide-react"
import { useCallback, useState } from "react"
import { get, spring, usePoll } from "@/lib/api"
import { cx, Dot, Logo } from "@/components/ui"
import { QuestionCard } from "@/components/QuestionCard"
import { Home } from "@/components/Home"
import { NewRun } from "@/components/NewRun"
import { LiveRun } from "@/components/LiveRun"
import { MissionControl } from "@/components/MissionControl"
import { MapView } from "@/components/MapView"
import { Report } from "@/components/Report"
import { ClearAll } from "@/components/ClearAll"

export type View = "home" | "run" | "live" | "mc" | "map" | "report" | "clean"

const NAV: { id: View; label: string; icon: any }[] = [
  { id: "home", label: "Overview", icon: LayoutGrid },
  { id: "run", label: "New run", icon: Play },
  { id: "live", label: "Live run", icon: Activity },
  { id: "mc", label: "Mission Control", icon: Send },
  { id: "map", label: "Documents map", icon: Network },
  { id: "report", label: "Daily report", icon: FileText },
  { id: "clean", label: "Clear all", icon: Trash2 },
]

export default function Page() {
  const [view, setView] = useState<View>("home")
  const [focusRun, setFocusRun] = useState<string | null>(null)
  const overview = usePoll(() => get("overview"), 5000)
  const live = usePoll(() => get("live?since=0"), 1000)
  const job = live.data?.job
  const running = job && job.code === null
  const names = overview.data?.names
  const go = useCallback((v: View, run?: string | null) => {
    if (run !== undefined) setFocusRun(run)
    setView(v)
  }, [])

  return (
    <MotionConfig reducedMotion="user" transition={spring}>
      <div className="aura" />
      <div className="grain" />
      <div className="relative flex h-screen overflow-hidden">
        <aside className="glass relative z-20 flex w-[272px] shrink-0 flex-col border-r border-line">
          <div className="px-6 pt-7 pb-6">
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
          <LayoutGroup id="nav">
            <nav className="flex flex-col gap-0.5 px-3">
              {NAV.map(({ id, label, icon: Icon }) => {
                const on = view === id
                return (
                  <motion.button key={id} onClick={() => go(id)} whileTap={{ scale: 0.98 }}
                    className={cx("relative flex h-10 items-center gap-3 rounded-xl px-3 text-left text-[14px] transition-colors", on ? "text-ink" : "text-ink-2 hover:text-ink")}>
                    {on && <motion.span layoutId="nav-pill" className="absolute inset-0 rounded-xl bg-white shadow-[var(--lift)]" />}
                    <Icon className={cx("relative h-[18px] w-[18px]", on ? "text-deep" : "text-ink-3")} strokeWidth={1.8} />
                    <span className="relative flex-1 font-medium">{label}</span>
                    {id === "live" && running && job?.kind === "run" && <span className="relative"><Dot tone="work" pulse /></span>}
                    {id === "mc" && running && job?.kind === "send" && <span className="relative"><Dot tone="work" pulse /></span>}
                  </motion.button>
                )
              })}
            </nav>
          </LayoutGroup>
          <div className="mt-auto px-6 pb-6">
            <div className="eyebrow mb-3 text-ink-3">Connected systems</div>
            <SystemRow label={names?.system1 || "System 1"} tone={running && job?.kind === "run" ? "work" : "idle"} />
            <SystemRow label={names?.system2 || "System 2"} tone={running && job?.kind === "run" ? "work" : "idle"} />
            <SystemRow label="Mission Control" tone={!overview.data ? "idle" : !overview.data.mc?.combined ? "off" : running && job?.kind === "send" ? "work" : "ok"}
              note={overview.data && !overview.data.mc?.combined ? "not set up" : undefined} />
            {overview.error && <p className="mt-3 text-[12px] text-fail">The CCLA AI window lost its server. Is Run.cmd ui still open?</p>}
          </div>
        </aside>

        <main className="scroll-thin relative z-10 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1280px] px-10 py-10">
            <AnimatePresence mode="wait" initial={false}>
              <motion.div key={view}
                initial={{ opacity: 0, y: 10, filter: "blur(4px)" }}
                animate={{ opacity: 1, y: 0, filter: "blur(0px)", transitionEnd: { filter: "none", transform: "none" } }}
                exit={{ opacity: 0, y: -6, filter: "blur(2px)", transition: { duration: 0.14 } }}>
                {view === "home" && <Home overview={overview.data} live={live.data} go={go} />}
                {view === "run" && <NewRun overview={overview.data} busy={!!running} onStarted={() => go("live")} />}
                {view === "live" && <LiveRun live={live.data} overview={overview.data} go={go} />}
                {view === "mc" && <MissionControl names={names} job={job} focus={focusRun} />}
                {view === "map" && <MapView runs={overview.data?.runs || []} focus={focusRun} system1={names?.system1 || "System 1"} />}
                {view === "report" && <Report />}
                {view === "clean" && <ClearAll job={job} onNewRun={() => go("run")} />}
              </motion.div>
            </AnimatePresence>
          </div>
        </main>
      </div>
      <QuestionCard job={job} />
    </MotionConfig>
  )
}

function SystemRow({ label, tone, note }: { label: string; tone: "idle" | "work" | "ok" | "off"; note?: string }) {
  return (
    <div className="flex h-8 items-center gap-2.5 text-[13px]">
      <Dot tone={tone} pulse={tone === "work"} />
      <span className="flex-1 truncate text-ink-2">{label}</span>
      <span className="text-[12px] text-ink-3">{note ?? { idle: "idle", work: "working", ok: "ready", off: "off" }[tone]}</span>
    </div>
  )
}
