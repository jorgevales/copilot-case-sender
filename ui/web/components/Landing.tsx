"use client"
import { motion } from "framer-motion"
import { ArrowRight, BarChart3, ClipboardCheck, FileText, Globe2, History, KeyRound, LayoutGrid, ShieldCheck, Timer, UserCheck, Workflow } from "lucide-react"
import { ReactNode, useRef, useState } from "react"
import { cx, Logo } from "./ui"
import { HeroField } from "./HeroField"

/* The landing page (a presentation of the whole site, no data) and the tools page it opens.  Plain, internal wording:
 * it is read by the processors and managers who use the tools, not sold to anyone. */

const EASE = [0.16, 1, 0.3, 1] as const
const inView = (delay = 0) => ({
  initial: { opacity: 0, y: 26, filter: "blur(8px)" },
  whileInView: { opacity: 1, y: 0, filter: "blur(0px)", transitionEnd: { filter: "none" } },
  viewport: { once: true, amount: 0.25 },
  transition: { duration: 0.8, ease: EASE, delay },
})
// hero pieces arrive once the intro's curtain has lifted
const reveal = (ready: boolean, delay: number, blur = 20) => ({
  initial: false as const,
  animate: ready ? { opacity: 1, y: 0, filter: "blur(0px)" } : { opacity: 0, y: 30, filter: `blur(${blur}px)` },
  transition: { duration: 1, ease: EASE, delay: ready ? delay : 0 },
})

export function Tag({ children }: { children: ReactNode }) {
  return <span className="eyebrow inline-flex h-7 items-center rounded-full bg-white/[.05] px-3 text-ink-3 shadow-[inset_0_0_0_1px_rgb(255_255_255/.07)]">{children}</span>
}

function Head({ tag, title, side }: { tag: string; title: string; side?: string }) {
  return (
    <div className="mb-14 flex flex-col gap-8 md:flex-row md:items-end md:justify-between">
      <div>
        <motion.div {...inView()}><Tag>{tag}</Tag></motion.div>
        <motion.h2 {...inView(0.06)} className="display mt-5 whitespace-pre-line text-[clamp(34px,4.4vw,56px)] font-light">{title}</motion.h2>
      </div>
      {side && <motion.p {...inView(0.12)} className="max-w-xs text-[15px] leading-relaxed text-ink-2">{side}</motion.p>}
    </div>
  )
}

export function Brand({ small }: { small?: boolean }) {
  return (
    <span className="flex items-center gap-2.5 text-ink">
      <Logo src="/brand/ccla.svg" label="CCLA" className={small ? "h-[20px] w-[53px]" : "h-[26px] w-[69px]"} />
      <span className="text-[12px] font-light text-ink-3">×</span>
      <Logo src="/brand/fnz.svg" label="FNZ" className={small ? "h-[15px] w-[44px]" : "h-[19px] w-[56px]"} />
    </span>
  )
}

export function TestBadge() {
  return <span className="inline-flex h-6 items-center gap-1.5 rounded-full bg-review/12 px-2.5 text-[12px] font-semibold text-review">
    <span className="h-1.5 w-1.5 rounded-full bg-review" /> Test environment</span>
}

const STEPS = [
  { n: "01", title: "Gather", art: "/art/step-gather.webp", text: "The tool collects what each case needs: the documents, the audit trail and the account details." },
  { n: "02", title: "Check", art: "/art/step-check.webp", text: "AI compares the instruction with the documents and the account, point by point." },
  { n: "03", title: "Review", art: "/art/step-review.webp", text: "You see each result as pass, review or fail, with the reasons. Nothing is changed without you." },
  { n: "04", title: "Report", art: "/art/step-report.webp", text: "A daily report shows what was checked, what passed and what needs a second look." },
]

export function Landing({ ready, test, lost, onTools, onSettings }: { ready: boolean; test: boolean; lost: boolean; onTools: () => void; onSettings: () => void }) {
  const scroller = useRef<HTMLDivElement>(null)
  const [scrolled, setScrolled] = useState(false)          // the bar gets its glass once content slides under it
  const to = (id: string) => scroller.current?.querySelector(`#${id}`)?.scrollIntoView({ behavior: "smooth" })
  return (
    <div ref={scroller} className="h-screen overflow-y-auto" onScroll={(e) => setScrolled(e.currentTarget.scrollTop > 24)}>
      {/* top bar: floats over the hero */}
      <motion.header {...reveal(ready, 0.25, 8)} className={cx("fixed inset-x-0 top-0 z-30 flex h-16 items-center gap-6 border-b px-6 transition-[background-color,border-color,backdrop-filter] duration-300 md:px-12", scrolled ? "glass border-line" : "border-transparent")}>
        <Brand />
        {test && <TestBadge />}
        <nav className="ml-auto hidden items-center gap-1 md:flex">
          {[["platform", "Platform"], ["how", "How it works"], ["automation", "Automation"], ["safety", "Safety"]].map(([id, label]) => (
            <button key={id} onClick={() => to(id)} className="h-9 rounded-full px-3.5 text-[13.5px] text-ink-2 transition-colors hover:text-ink">{label}</button>
          ))}
          <button onClick={onSettings} className="h-9 rounded-full px-3.5 text-[13.5px] text-ink-2 transition-colors hover:text-ink">Settings</button>
        </nav>
        <button onClick={onTools} className="h-9 rounded-full bg-white/[.07] px-4 text-[13.5px] font-medium shadow-[inset_0_0_0_1px_rgb(255_255_255/.1)] backdrop-blur transition-colors hover:bg-[#fbfaf7]/[.12]">Tools</button>
      </motion.header>

      {/* hero */}
      <section className="relative h-screen min-h-[640px] overflow-hidden">
        <motion.div className="absolute inset-0 bg-[radial-gradient(70rem_40rem_at_66%_62%,#1a1a19,var(--color-night)_70%)]"
          initial={false} animate={{ scale: ready ? 1.04 : 0.9, opacity: ready ? 1 : 0.6 }}
          transition={{ duration: 2.2, ease: EASE }}>
          <HeroField className="absolute inset-0 h-full w-full" />
        </motion.div>
        <div className="absolute inset-x-0 bottom-0 h-[62%] bg-[linear-gradient(to_top,var(--color-night)_0%,var(--color-night)_16%,rgb(10_10_10/.82)_36%,rgb(10_10_10/.4)_62%,transparent_100%)]" />
        <div className="absolute inset-x-0 bottom-0 h-[22%] backdrop-blur-md [mask-image:linear-gradient(to_top,black,transparent)]" />
        <div className="absolute inset-x-0 bottom-0 z-10 px-6 pb-14 md:px-12">
          <motion.h1 {...reveal(ready, 0)} className="display text-[clamp(38px,5.4vw,84px)] font-light">
            <span className="whitespace-nowrap">Daily tools for CCLA × FNZ</span><br /><span className="whitespace-nowrap">operations teams, globally.</span>
          </motion.h1>
          <motion.p {...reveal(ready, 0.1, 12)} className="mt-6 max-w-xl text-[17px] leading-relaxed text-ink-2">
            AI-assisted checks, live progress and daily reports for the operations team, in one place.
          </motion.p>
          <div className="mt-9 flex flex-wrap items-center gap-x-10 gap-y-6">
            <motion.button {...reveal(ready, 0.18, 12)} onClick={onTools} whileTap={{ scale: 0.97 }}
              className="inline-flex h-12 items-center gap-2 rounded-full bg-ink px-6 text-[15px] font-medium text-night shadow-[0_10px_30px_-12px_rgb(214_211_204/.7)] transition-colors hover:bg-[#fbfaf7]">
              Open the tools <ArrowRight className="h-4 w-4" />
            </motion.button>
            {["End-to-end checks", "People stay in control", "Built for daily turnover"].map((s, i) => (
              <motion.div key={s} {...reveal(ready, 0.26 + i * 0.08, 12)} className="flex items-center gap-2.5 text-[14px] text-ink-2">
                <span className="h-1.5 w-1.5 rounded-full bg-sky" /> {s}
              </motion.div>
            ))}
          </div>
          {lost && <p className="mt-6 text-[13px] text-fail">The CCLA AI window lost its server. Is Run.cmd still open?</p>}
        </div>
      </section>

      <div className="relative">
        {/* what the platform does */}
        <section id="platform" className="relative px-6 py-32 md:px-12 lg:px-20">
          <div className="mx-auto max-w-6xl">
            <Head tag="PLATFORM" title={"One place for the\nteam's daily tools."}
              side="Each tool takes over a part of the daily workload, so the team can turn it around sooner." />
            <div className="grid grid-cols-12 gap-3">
              <motion.div {...inView()} className="card spot relative col-span-12 min-h-[260px] overflow-hidden p-9">
                <img src="/art/orbit.webp" alt="" aria-hidden className="absolute inset-0 h-full w-full object-cover object-right" />
                <div className="absolute inset-0 bg-[linear-gradient(90deg,var(--color-surface)_18%,rgb(22_22_22/.6)_48%,transparent_80%)]" />
                <div className="relative max-w-md">
                  <Icon><LayoutGrid className="h-[18px] w-[18px]" strokeWidth={1.6} /></Icon>
                  <h3 className="title mt-6 text-[22px] font-normal">Your tools, side by side</h3>
                  <p className="mt-3 text-[15px] leading-relaxed text-ink-2">
                    Open a tool from one page, see what it is doing while it runs, and come back to the results when it is done.
                  </p>
                </div>
              </motion.div>
              {[
                { icon: Timer, title: "Faster daily turnover", text: "Repetitive checks run in the background while you work on the cases that need a person." },
                { icon: ClipboardCheck, title: "Clear status at a glance", text: "See what is done, what is in progress and what needs attention, without asking around." },
                { icon: Globe2, title: "Same steps in every team", text: "Operations teams in every location use the same tools and get the same checks." },
              ].map((c, i) => (
                <motion.div key={c.title} {...inView(0.08 + i * 0.05)} className="card spot col-span-12 min-h-[210px] p-8 md:col-span-4">
                  <Icon><c.icon className="h-[18px] w-[18px]" strokeWidth={1.6} /></Icon>
                  <h3 className="title mt-5 text-[18px] font-normal">{c.title}</h3>
                  <p className="mt-2 text-[14.5px] leading-relaxed text-ink-2">{c.text}</p>
                </motion.div>
              ))}
            </div>
          </div>
        </section>

        {/* how AI helps */}
        <section id="how" className="relative border-t border-line px-6 py-32 md:px-12 lg:px-20">
          <div className="mx-auto max-w-6xl">
            <Head tag="HOW AI HELPS" title={"From a case in the queue\nto a checked result."}
              side="The AI does the reading and comparing. You make the decisions." />
            <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
              {STEPS.map((s, i) => <StepCard key={s.n} {...s} delay={i * 0.07} />)}
            </div>
          </div>
        </section>

        {/* automation, stats and reporting */}
        <section id="automation" className="relative border-t border-line px-6 py-32 md:px-12 lg:px-20">
          <div className="mx-auto grid max-w-6xl gap-14 md:grid-cols-[1fr_1.1fr]">
            <div>
              <motion.div {...inView()}><Tag>AUTOMATION · STATS · REPORTING</Tag></motion.div>
              <motion.h2 {...inView(0.06)} className="display mt-5 text-[clamp(34px,4.4vw,56px)] font-light">Less manual work.<br />Clearer numbers.</motion.h2>
              <motion.p {...inView(0.12)} className="mt-6 max-w-sm text-[15px] leading-relaxed text-ink-2">
                For processors, fewer repetitive steps. For managers, a clear view of what was done each day.
              </motion.p>
            </div>
            <div className="flex flex-col gap-3">
              {[
                { icon: Workflow, title: "Automation", text: "Downloads, account snapshots and hand-overs run on their own once a run is started." },
                { icon: BarChart3, title: "Stats", text: "Counts of cases checked, held and sent, updated live while a run is going." },
                { icon: FileText, title: "Reporting", text: "Results saved to Excel and a daily report, ready to share with the team." },
              ].map((r, i) => (
                <motion.div key={r.title} {...inView(0.06 + i * 0.06)} className="card spot flex items-start gap-5 p-7">
                  <Icon><r.icon className="h-[18px] w-[18px]" strokeWidth={1.6} /></Icon>
                  <div>
                    <h3 className="title text-[18px] font-normal">{r.title}</h3>
                    <p className="mt-1.5 text-[14.5px] leading-relaxed text-ink-2">{r.text}</p>
                  </div>
                </motion.div>
              ))}
            </div>
          </div>
        </section>

        {/* safe by design */}
        <section id="safety" className="relative border-t border-line px-6 py-32 md:px-12 lg:px-20">
          <div className="mx-auto max-w-6xl">
            <Head tag="SAFE BY DESIGN" title={"You stay in control\nof every step."} />
            <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
              {[
                { icon: UserCheck, title: "People decide", text: "Nothing is sent or changed unless a person starts it." },
                { icon: ShieldCheck, title: "Inside the company", text: "The tools run in the company environment and its shared drive." },
                { icon: History, title: "Every step recorded", text: "Each run keeps a record of what was done and when." },
                { icon: KeyRound, title: "You sign in yourself", text: "Sign-in stays manual. The tools never keep passwords." },
              ].map((c, i) => (
                <motion.div key={c.title} {...inView(i * 0.06)} className="card spot min-h-[200px] p-7">
                  <Icon><c.icon className="h-[18px] w-[18px]" strokeWidth={1.6} /></Icon>
                  <h3 className="title mt-5 text-[17px] font-normal">{c.title}</h3>
                  <p className="mt-2 text-[14px] leading-relaxed text-ink-2">{c.text}</p>
                </motion.div>
              ))}
            </div>
          </div>
        </section>

        {/* closing band */}
        <section className="relative border-t border-line px-6 py-28 md:px-12 lg:px-20">
          <motion.div {...inView()} className="card relative mx-auto flex max-w-6xl flex-col items-start gap-8 overflow-hidden p-12 md:flex-row md:items-center md:justify-between">
            <div className="pointer-events-none absolute -top-32 -right-20 h-[360px] w-[560px] rounded-full bg-[radial-gradient(closest-side,rgb(138_135_128/.3),transparent)]" />
            <h2 className="display relative text-[clamp(30px,3.6vw,44px)] font-light">Ready for today's work?</h2>
            <button onClick={onTools} className="relative inline-flex h-12 items-center gap-2 rounded-full bg-ink px-6 text-[15px] font-medium text-night transition-colors hover:bg-[#fbfaf7]">
              Open the tools <ArrowRight className="h-4 w-4" />
            </button>
          </motion.div>
          <footer className="mx-auto mt-20 flex max-w-6xl items-center justify-between text-[13px] text-ink-3">
            <Brand small />
            <span>CCLA AI · Operations tools</span>
          </footer>
        </section>
      </div>
    </div>
  )
}

function Icon({ children }: { children: ReactNode }) {
  return <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-white/[.04] text-mist shadow-[inset_0_0_0_1px_rgb(255_255_255/.1)] backdrop-blur">{children}</div>
}

function StepCard({ n, title, text, art, delay }: { n: string; title: string; text: string; art: string; delay: number }) {
  return (
    <motion.div {...inView(delay)} className="card spot relative flex min-h-[340px] flex-col overflow-hidden">
      <img src={art} alt="" aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-56 w-full object-cover object-top [mask-image:linear-gradient(to_bottom,black_30%,transparent_85%)]" />
      <span className="eyebrow relative p-7 text-ink-3">{n}</span>
      <div className="relative mt-auto px-7 pt-16 pb-7">
        <h3 className="title text-[24px] font-light">{title}</h3>
        <p className="mt-3 text-[14px] leading-relaxed text-ink-2">{text}</p>
      </div>
    </motion.div>
  )
}

/* ------------------------------------------------------------------ the tools page */

export type ToolCard = { id: string; title: string; text: string; art: string; screens: string[]; open: () => void }

export function Tools({ tools }: { tools: ToolCard[] }) {
  return (
    <div className="mx-auto max-w-6xl px-6 pt-12 pb-24 md:px-12">
      <motion.div {...reveal(true, 0)}><Tag>TOOLS</Tag></motion.div>
      <motion.h1 {...reveal(true, 0.05)} className="display mt-5 text-[clamp(38px,5vw,64px)] font-light">Pick a tool to start.</motion.h1>
      <motion.p {...reveal(true, 0.1, 10)} className="mt-4 max-w-xl text-[16px] leading-relaxed text-ink-2">
        Each tool opens on its own screens. The bar at the top always brings you back here.
      </motion.p>
      <div className={cx("mt-14 grid grid-cols-1 gap-3", tools.length > 1 && "md:grid-cols-2")}>
        {tools.map((t, i) => (
          <motion.button key={t.id} onClick={t.open} {...reveal(true, 0.14 + i * 0.07, 10)} whileTap={{ scale: 0.985 }}
            className="card spot group relative flex min-h-[420px] flex-col overflow-hidden text-left transition-shadow duration-500 hover:shadow-[0_24px_60px_-24px_rgb(0_0_0/.8),0_0_0_1px_rgb(214_211_204/.35)]">
            <img src={t.art} alt="" aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-64 w-full object-cover object-top transition-transform duration-700 ease-[cubic-bezier(.16,1,.3,1)] group-hover:scale-[1.03] [mask-image:linear-gradient(to_bottom,black_35%,transparent_88%)]" />
            <span className="eyebrow relative p-8 text-ink-3">{String(i + 1).padStart(2, "0")}</span>
            <div className="relative mt-auto px-8 pt-20 pb-8">
              <div className="flex items-end justify-between gap-6">
                <h2 className="title text-[30px] font-light">{t.title}</h2>
                <span className="mb-1 grid h-10 w-10 shrink-0 place-items-center rounded-full bg-white/[.06] text-ink shadow-[inset_0_0_0_1px_rgb(255_255_255/.1)] transition-colors group-hover:bg-ink group-hover:text-night">
                  <ArrowRight className="h-4 w-4" />
                </span>
              </div>
              <p className="mt-3 max-w-lg text-[15px] leading-relaxed text-ink-2">{t.text}</p>
              <div className="mt-6 flex flex-wrap gap-1.5">
                {t.screens.map((s) => <span key={s} className="rounded-full bg-white/[.05] px-2.5 py-1 text-[12px] text-ink-3">{s}</span>)}
              </div>
            </div>
          </motion.button>
        ))}
      </div>
    </div>
  )
}
