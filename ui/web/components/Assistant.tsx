"use client"
import { AnimatePresence, LayoutGroup, motion } from "framer-motion"
import { Check, ChevronDown, ChevronLeft, ChevronRight, CircleAlert, CircleX, Copy, Inbox } from "lucide-react"
import { ReactNode, useEffect, useMemo, useRef, useState } from "react"
import { get, post, snappy, usePoll } from "@/lib/api"
import { cx, Dot, Empty, Spinner } from "@/components/ui"
import { FullAccount, KeyFacts, Parties } from "@/components/Account"

// My cases (user, 2026-12-12, draft A): a slim queue on the left (the cases needing you first) and ONE case filling the
// page, decision first - what needs you, the steps, the facts the processor decides on, the interested parties, the AI
// review in a line; the full account and the activity folded.  Next / Previous (or J / K) walk the queue.

type Needs = { ready: boolean; reasons: string[]; waiting?: boolean }
type Case = { id: string; account: string; type: string; fund?: string; amount?: string; client?: string; name?: string
  state: string; note?: string; needs: Needs; checks?: { id: string; label: string; state: string; detail?: string }[]
  log?: { at: string; text: string }[]; steps?: string[]; prep?: { state?: string; note?: string }; mc?: any; capture?: any; fill?: any }

const FILTERS = [["needs", "Needs you"], ["ready", "Ready"], ["all", "All"]] as const
const kindOf = (c: Case) => c.needs.ready ? "ready" : c.needs.reasons.length ? "needs" : "working"
const STEPS: [string, string][] = [["documents", "Documents"], ["audit", "Audit trail"], ["duplicates", "Multiple & Duplicates"],
  ["capture", "Capture"], ["allgood", "All good"], ["mc", "AI review"]]
// Multiple And Duplicates, said plainly (user, 2026-12-12): no warning = green "No multiple or duplicate instructions"
const MD = "Multiple And Duplicates"
const mdStep = (c: Case): ["done" | "warn" | "todo", string] => {
  const steps = c.steps || [], note = (c.prep?.note || "").split(";").map((n) => n.trim()).find((n) => n.includes(MD))
  if (note) return ["warn", note.includes("warning remains") ? "Multiple & Duplicates: warning remains - review it" : note.replace(/^check by hand:\s*/, "")]
  if (steps.includes("duplicates")) return ["done", "No duplicates - PROCEED clicked"]
  if (steps.includes("md-clear")) return ["done", "No multiple or duplicate instructions"]
  return ["todo", "Multiple & Duplicates"]
}
// #assistant/<case> opens that case, #assistant/needs the cases needing you (a clicked Windows notification)
const fromHash = () => decodeURIComponent(location.hash.split("/")[1] || "")
const time = (at?: string) => at ? new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""   // stored in UTC
const title = (t?: string) => (t || "").charAt(0) + (t || "").slice(1).toLowerCase()
const reasonOf = (c: Case) => c.needs.reasons[0] || (kindOf(c) === "ready" ? "Ready for you" : c.prep?.state === "running" ? "Preparing…"
  : c.state === "queued" || c.state === "running" ? "Snapshot on its way" : "Not prepared yet")

export function Assistant({ system2 }: { system2: string }) {
  const list = usePoll(() => get<{ cases: Case[] }>("assistant/cases"), 2000)
  const [gone, setGone] = useState<string[]>([])  // ended here: hidden at once (the assistant takes it out of My cases)
  const cases = (list.data?.cases || []).filter((c) => !gone.includes(c.id))
  const [filter, setFilter] = useState<string>("needs")
  const [pick, setPick] = useState<string>(() => fromHash() === "needs" ? "" : fromHash())
  const mainRef = useRef<HTMLDivElement>(null)
  const top = () => (mainRef.current?.closest("main") as HTMLElement | null)?.scrollTo({ top: 0 })
  useEffect(() => {                                 // the side bar's Details moves this one tab to #assistant/<id>
    const follow = () => {
      const id = fromHash()
      if (id === "needs") { setFilter("needs"); setPick("") }
      else if (id) setPick(id)
      if (id) top()
    }
    addEventListener("hashchange", follow)
    return () => removeEventListener("hashchange", follow)
  }, [])
  const counts = useMemo(() => ({ all: cases.length, needs: cases.filter((c) => kindOf(c) === "needs").length,
    ready: cases.filter((c) => kindOf(c) === "ready").length }), [cases])
  const view = filter === "needs" && !counts.needs && cases.length ? "all" : filter   // nothing needs you: show them all
  const shown = cases.filter((c) => view === "all" || kindOf(c) === view)
  const chosen = (pick && cases.find((c) => c.id === pick)) || shown[0]
  const at = chosen ? shown.findIndex((c) => c.id === chosen.id) : -1
  const go = (step: number) => { const n = shown[at + step]; if (n) { setPick(n.id); top() } }
  const ended = (id: string) => {                  // Case ended: out of every list, on to the next case in this view
    const i = shown.findIndex((c) => c.id === id), next = shown.filter((c) => c.id !== id)[Math.max(0, i)]
    setGone((g) => [...g, id]); setPick(next?.id || ""); top()
    post("assistant/ended", { id }).catch((e) => { setGone((g) => g.filter((x) => x !== id)); alert(String(e.message || e)) })
  }
  useEffect(() => {                                 // J / K: next / previous (not while typing)
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (e.metaKey || e.ctrlKey || e.altKey || t.closest("input,textarea,select,[contenteditable=true]")) return
      if (e.key === "j" || e.key === "J") go(1)
      if (e.key === "k" || e.key === "K") go(-1)
    }
    addEventListener("keydown", key)
    return () => removeEventListener("keydown", key)
  })

  if (!list.data) return <div className="flex justify-center py-24"><Spinner /></div>
  if (!cases.length) return <div className="mx-auto max-w-[720px] px-10 py-16"><Empty icon={<Inbox className="h-6 w-6" />} title="No cases yet"
    text="Assign cases to yourself in the side bar (or extract them when they are already yours). They show here with everything the assistant does." /></div>
  return (
    <div ref={mainRef} className="flex min-h-full">
      <aside className="sticky top-0 flex h-[calc(100vh-3.5rem)] w-[260px] shrink-0 flex-col border-r border-white/[.07] px-3 pb-3 pt-5">
        <LayoutGroup id="queue-filter">
          <div className="mb-3 flex gap-1 rounded-full bg-white/[.05] p-1 text-[11.5px]">
            {FILTERS.map(([id, label]) => (
              <button key={id} onClick={() => { setFilter(id); setPick("") }}
                className={cx("relative flex-auto whitespace-nowrap rounded-full px-2 py-1.5 transition-colors active:scale-[.97]", view === id ? "text-night" : "text-ink-2 hover:text-ink")}>
                {view === id && <motion.span layoutId="queue-pill" transition={snappy} className="absolute inset-0 rounded-full bg-ink" />}
                <span className="relative">{label} <span className="tabular-nums opacity-60">{counts[id]}</span></span>
              </button>
            ))}
          </div>
        </LayoutGroup>
        <div className="-mx-1 min-h-0 flex-1 overflow-y-auto px-1">
          {shown.map((c) => (
            <button key={c.id} onClick={() => { setPick(c.id); top() }}
              className={cx("relative flex w-full items-start gap-2.5 rounded-xl px-3 py-2.5 text-left transition-colors", chosen?.id === c.id ? "" : "hover:bg-white/[.03]")}>
              {chosen?.id === c.id && <motion.span layoutId="queue-row" transition={snappy} className="absolute inset-0 rounded-xl bg-white/[.07]" />}
              <span className="relative mt-1.5"><Dot tone={kindOf(c) === "ready" ? "ok" : kindOf(c) === "needs" ? "warn" : "work"} pulse={c.prep?.state === "running"} /></span>
              <span className="relative min-w-0 flex-1">
                <span className="flex items-baseline justify-between gap-2"><span className="truncate font-mono text-[13px]">{c.account || c.id}</span>
                  <span className="shrink-0 text-[10.5px] text-ink-3">{title(c.type)}</span></span>
                <span className="block truncate text-[11.5px] text-ink-3">{reasonOf(c)}</span>
              </span>
            </button>
          ))}
          {!shown.length && <p className="px-3 py-6 text-[12.5px] text-ink-3">Nothing here.</p>}
        </div>
        <div className="px-3 pt-3 text-[11px] text-ink-3"><kbd className="font-mono">J</kbd> next · <kbd className="font-mono">K</kbd> previous</div>
      </aside>
      <div className="min-w-0 flex-1 px-10 pb-16 pt-7">
        <AnimatePresence mode="wait" initial={false}>
          {chosen && <motion.div key={chosen.id} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, transition: { duration: 0.08 } }} transition={snappy} className="mx-auto max-w-[1180px]">
            <CasePage c={chosen} system2={system2} at={at} total={shown.length} label={view === "needs" ? "needing you" : view === "ready" ? "ready" : "cases"}
              prev={at > 0 ? () => go(-1) : undefined} next={at < shown.length - 1 ? () => go(1) : undefined} ended={ended} />
          </motion.div>}
        </AnimatePresence>
      </div>
    </div>
  )
}

function Verdict({ c }: { c: Case }) {
  const k = kindOf(c)
  return <span className={cx("inline-flex items-center gap-2 text-[13.5px] font-medium", k === "ready" ? "text-[#a6f0cf]" : k === "needs" ? "text-[#f6d39a]" : "text-ink-3")}>
    <Dot tone={k === "ready" ? "ok" : k === "needs" ? "warn" : "work"} pulse={c.prep?.state === "running"} />
    {k === "ready" ? "Ready for you" : k === "needs" ? `Needs you · ${c.needs.reasons.length}` : reasonOf(c)}</span>
}

const PARTS = [["needs", "Needs you"], ["facts", "Key facts"], ["parties", "Parties"], ["ai", "AI review"], ["account", "Full account"], ["activity", "Activity"]]

function CasePage({ c, system2, at, total, label, prev, next, ended }: { c: Case; system2: string; at: number; total: number; label: string
  prev?: () => void; next?: () => void; ended: (id: string) => void }) {
  const one = usePoll(() => get<{ case: Case; snapshot: any; snapshotNote?: string }>(`assistant/case?id=${encodeURIComponent(c.id)}`), 4000, [c.id])
  const [copied, setCopied] = useState(false), [aiOpen, setAiOpen] = useState(false)
  const snap = one.data?.snapshot
  const jump = (id: string) => document.getElementById("part-" + id)?.scrollIntoView({ behavior: "smooth", block: "start" })
  const noSnap = !one.data ? (one.error ? `Could not load this case: ${one.error}` : "Loading…")
    : one.data.snapshotNote ? `The ${system2} snapshot: ${one.data.snapshotNote}.` : `No ${system2} snapshot for this case yet.`
  return (
    <div className="grid gap-6">
      <header className="flex flex-wrap items-end justify-between gap-5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="font-mono text-[30px] font-semibold tracking-[-0.02em]">{c.account || "-"}</h1>
            <span className="rounded-full border border-white/[.14] px-2.5 py-0.5 text-[12px] text-ink-2">{title(c.type)}</span>
            <Verdict c={c} />
          </div>
          <button onClick={() => navigator.clipboard.writeText(c.id).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1200) })}
            className="mt-1.5 inline-flex items-center gap-1.5 font-mono text-[12.5px] text-ink-3 transition-colors hover:text-ink">
            {c.id} {copied ? <Check className="h-3 w-3 text-[#3ccf91]" /> : <Copy className="h-3 w-3" />}</button>
        </div>
        <div className="flex items-center gap-2.5 text-[13px]">
          <button onClick={() => ended(c.id)} title="Into today's ended table and out of My cases (as the side bar's Case ended)"
            className="h-9 rounded-full border border-white/[.12] px-4 text-ink-2 transition-colors hover:text-ink active:scale-[.97]">Case ended</button>
          <span className="ml-2 tabular-nums text-ink-3">{at + 1} of {total} {label}</span>
          <button onClick={prev} disabled={!prev} aria-label="Previous case (K)"
            className="grid h-9 w-9 place-items-center rounded-full border border-white/[.12] transition-colors hover:bg-white/[.05] active:scale-[.95] disabled:opacity-30">
            <ChevronLeft className="h-4 w-4" /></button>
          <button onClick={next} disabled={!next} title="Next case (J)"
            className="flex h-9 items-center gap-1 rounded-full bg-ink pl-4 pr-3 font-medium text-night transition-transform active:scale-[.97] disabled:opacity-30">
            Next <ChevronRight className="h-4 w-4" /></button>
        </div>
      </header>

      <nav className="sticky top-0 z-10 flex flex-wrap gap-1 border-b border-white/[.07] bg-night/80 px-2 py-2 text-[12.5px] backdrop-blur-md">
        {PARTS.map(([id, name]) => <button key={id} onClick={() => jump(id)} className="rounded-full px-3 py-1 text-ink-3 transition-colors hover:bg-white/[.05] hover:text-ink">{name}</button>)}
      </nav>

      <div id="part-needs" className="grid scroll-mt-16 gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <section className={cx("min-w-0 rounded-2xl border p-5", c.needs.reasons.length ? "border-[rgb(232_169_58/.28)] bg-[rgb(232_169_58/.05)]" : "border-white/[.08] bg-white/[.02]")}>
          <div className={cx("text-[11px] uppercase tracking-[.08em]", c.needs.reasons.length ? "text-[#f2c37a]" : "text-ink-3")}>
            {c.needs.reasons.length ? `Needs you · ${c.needs.reasons.length}` : "Needs you"}</div>
          {c.needs.reasons.length ? <ul className="mt-3 grid gap-2 text-[14px]">{c.needs.reasons.map((r, i) =>
            <li key={i} className="flex gap-2.5"><CircleAlert className="mt-[3px] h-3.5 w-3.5 shrink-0 text-[#e8a93a]" /><span className="min-w-0 [overflow-wrap:anywhere]">{r}</span></li>)}</ul>
            : <p className="mt-3 text-[14px] text-ink-2">{kindOf(c) === "ready" ? "Nothing - it is ready for you to submit." : "Nothing yet - the assistant is still working on it."}</p>}
        </section>
        <section className="min-w-0 rounded-2xl border border-white/[.08] bg-white/[.02] p-5">
          <div className="text-[11px] uppercase tracking-[.08em] text-ink-3">Steps</div>
          <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-2 text-[13px]">
            {STEPS.map(([id, name]) => {
              const [state, text] = id === "duplicates" ? mdStep(c) : [(c.steps || []).includes(id) ? "done" : "todo", name]
              return <li key={id} className={cx("flex items-center gap-1.5", state === "done" ? "text-[#7fe0b4]" : state === "warn" ? "text-[#f2c37a]" : "text-ink-3")}>
                {state === "done" ? <Check className="h-3.5 w-3.5" /> : state === "warn" ? <CircleAlert className="h-3.5 w-3.5" /> : <span className="h-1.5 w-1.5 rounded-full bg-white/25" />}
                <span className="[overflow-wrap:anywhere]">{text}</span></li>
            })}
          </ul>
        </section>
      </div>

      <div id="part-facts" className="scroll-mt-16">{snap ? <KeyFacts snap={snap} checks={c.checks} />
        : <p className="rounded-2xl border border-white/[.08] p-5 text-[13px] text-ink-3">{noSnap}</p>}</div>

      <section id="part-parties" className="scroll-mt-16 rounded-2xl border border-white/[.08] bg-white/[.02] p-5">
        <div className="mb-3 text-[11px] uppercase tracking-[.08em] text-ink-3">Interested parties · signatories first</div>
        {snap ? <Parties snap={snap} /> : <p className="text-[13px] text-ink-3">{noSnap}</p>}
      </section>

      <section id="part-ai" className="scroll-mt-16 rounded-2xl border border-white/[.08] bg-white/[.02]">
        <button onClick={() => setAiOpen(!aiOpen)} className="flex w-full items-center gap-4 p-5 text-left">
          <AiLine mc={c.mc} />
          <ChevronDown className={cx("ml-auto h-4 w-4 shrink-0 text-ink-3 transition-transform", !aiOpen && "-rotate-90")} />
        </button>
        {aiOpen && <div className="border-t border-white/[.06] p-5"><AiReview mc={c.mc} id={c.id} fill={c.fill} /></div>}
      </section>

      <section id="part-account" className="scroll-mt-16 rounded-2xl border border-white/[.08] bg-white/[.02] px-5 py-2">
        <div className="pb-1 pt-3 text-[11px] uppercase tracking-[.08em] text-ink-3">Full account</div>
        {snap ? <FullAccount snap={snap} /> : <p className="pb-3 text-[13px] text-ink-3">{noSnap}</p>}
      </section>

      <section id="part-activity" className="scroll-mt-16 rounded-2xl border border-white/[.08] bg-white/[.02] p-5">
        <div className="mb-3 text-[11px] uppercase tracking-[.08em] text-ink-3">Activity · {(c.log || []).length}</div>
        <Activity log={c.log || []} />
      </section>
    </div>
  )
}

/** The AI review in one line: its decision and summary (all of it when opened). */
function AiLine({ mc }: { mc?: any }) {
  if (!mc?.state) return <span className="text-[13px] text-ink-3">AI review not sent (switched on in the side bar, Repurchases only)</span>
  const r = mc.review
  if (!r) return <span className="text-[13px] text-ink-2">AI review: {mc.state === "running" ? "running…" : `${words(mc.state)}${mc.note ? " - " + mc.note : ""}`}</span>
  const [label, tone] = OUTCOME[r.overall_outcome] || [r.overall_outcome, "plain"]
  return <span className="flex min-w-0 items-center gap-3"><span className={cx("shrink-0 rounded-full px-3 py-1 text-[13px] font-semibold", TONE[tone])}>{label}</span>
    <span className="min-w-0 truncate text-[13.5px] text-ink-2">{r.summary}</span></span>
}

function Activity({ log }: { log: { at: string; text: string }[] }) {
  const [all, setAll] = useState(false)
  if (!log.length) return <p className="text-[13px] text-ink-3">Nothing yet.</p>
  const items = [...log].reverse(), shown = all ? items : items.slice(0, 5)
  return (
    <div>
      <ol className="relative grid gap-3 before:absolute before:bottom-2 before:left-[4px] before:top-2 before:w-px before:bg-white/[.08]">
        {shown.map((e, i) => (
          <li key={e.at + e.text + i} className="relative grid grid-cols-[9px_auto_minmax(0,1fr)] items-baseline gap-3 text-[13px]">
            <span className={cx("relative top-0.5 h-[9px] w-[9px] rounded-full border-2 border-night", i === 0 ? "bg-ink" : "bg-white/25")} />
            <span className="whitespace-nowrap font-mono text-[11.5px] text-ink-3">{time(e.at)}</span>
            <span className={cx("[overflow-wrap:anywhere]", i === 0 ? "" : "text-ink-2")}>{e.text}</span>
          </li>
        ))}
      </ol>
      {items.length > 5 && <button onClick={() => setAll(!all)} className="mt-3 text-[12.5px] text-ink-3 hover:text-ink">{all ? "Show less" : `Show all ${items.length}`}</button>}
    </div>
  )
}

const OUTCOME: Record<string, [string, string]> = {
  GOOD_TO_GO: ["Good to go", "good"], GOOD_TO_GO_WITH_REGISTER_ACTIONS: ["Good to go with Register actions", "mid"],
  REFER_TO_CCLA: ["Refer to CCLA", "bad"], REINDEX: ["Reindex", "bad"], PEND: ["Pend", "mid"], MANUAL_REVIEW_REQUIRED: ["Manual review required", "bad"] }
const TONE: Record<string, string> = { good: "bg-[rgb(60_207_145/.14)] text-[#a6f0cf]", mid: "bg-[rgb(232_169_58/.14)] text-[#f6d39a]",
  bad: "bg-[rgb(242_107_107/.14)] text-[#ffb4b4]", plain: "bg-white/[.06] text-ink-2" }
const RESULT_TONE: Record<string, string> = { PASS: "good", SUFFICIENT: "good", FAIL: "bad", INSUFFICIENT: "bad", BORDERLINE: "mid",
  UNVERIFIABLE: "mid", UNCLEAR_IN_SOURCE: "mid", NOT_APPLICABLE: "plain" }
const ALL_GOOD: Record<number, string> = { 1: "Yes", 2: "Yes", 3: "Yes", 4: "No", 5: "No", 6: "Not Applicable", 7: "No", 8: "Yes", 9: "No", 10: "Not Applicable" }
const TIMING: Record<string, string> = { before_capture: "Before capture", after_end: "After End", verify: "Verify" }
const words = (t?: string) => (t || "").replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase())

function Pill({ tone = "plain", children }: { tone?: string; children: ReactNode }) {
  return <span className={cx("inline-flex rounded-full px-2.5 py-0.5 text-[12px] font-medium", TONE[tone] || TONE.plain)}>{children}</span>
}
function Card({ title, right, children }: { title: string; right?: ReactNode; children: ReactNode }) {
  return <section className="card p-6"><div className="mb-4 flex items-center justify-between gap-3"><h3 className="text-[15px] font-semibold">{title}</h3>{right}</div>{children}</section>
}
function CopyBtn({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  return <button onClick={() => navigator.clipboard.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1400) })}
    className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-white/[.06] px-3 py-1 text-[12px] text-ink-2 transition-colors hover:text-ink active:scale-[.97]">
    {done ? <Check className="h-3.5 w-3.5 text-[#3ccf91]" /> : <Copy className="h-3.5 w-3.5" />}{done ? "Copied" : label}</button>
}
function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-x-6 gap-y-3 text-[13px]">
    {rows.filter(([, v]) => v !== "" && v !== undefined && v !== null).map(([k, v]) => <div key={k}><dt className="text-[11.5px] text-ink-3">{k}</dt><dd className="mt-0.5 break-words">{v}</dd></div>)}
  </dl>
}
function Lines({ items }: { items?: string[] }) {
  return items?.length ? <ul className="grid gap-1.5 text-[13px]">{items.map((x, i) => <li key={i} className="flex gap-2"><span className="text-ink-3">•</span>{x}</li>)}</ul> : null
}

/** The Repurchase reviewer's answer, decision first (user, 2026-12-11). */
function AiReview({ mc, id, fill }: { mc?: any; id: string; fill?: any }) {
  const [ticked, setTicked] = useState<Record<string, boolean>>(() => JSON.parse(localStorage.getItem("ccla-actions-" + id) || "{}"))
  const tick = (k: string) => setTicked((t) => { const n = { ...t, [k]: !t[k] }; localStorage.setItem("ccla-actions-" + id, JSON.stringify(n)); return n })
  if (!mc?.state) return <p className="card p-6 text-[13px] text-ink-3">Not sent. The AI review is switched on in the side bar (Repurchases only, testing).</p>
  const r = mc.review
  if (!r) return (
    <section className="card p-6">
      <div className="mb-3 text-[13px] text-ink-2">{mc.state === "running" ? "Running…" : `${words(mc.state)}${mc.note ? " - " + mc.note : ""}`}</div>
      {mc.text && <div className="whitespace-pre-wrap text-[13.5px] leading-relaxed">{mc.text}</div>}
    </section>)
  const [label, tone] = OUTCOME[r.overall_outcome] || [r.overall_outcome, "plain"]
  const adhoc = (r.adhoc_reasons || []).map((a: any) => `${a.number}. ${a.text}`).join("\n")
  const d = r.deal || {}, suf = r.sufficiency || {}, sig = r.signatories || {}, sc = r.snapshot_check || {}, pend = r.pend_recommendation || {}
  return (
    <div className="grid gap-5">
      <section className="card p-6">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className={cx("rounded-full px-3.5 py-1 text-[14px] font-semibold", TONE[tone])}>{label}</span>
          <Pill>{r.confidence} confidence</Pill>
          {fill?.state && <Pill tone={fill.state === "failed" ? "bad" : fill.state === "done" ? "good" : "mid"}>
            {{ waiting: "Checklists will be updated", running: "Updating checklists…", done: "Checklists updated ✓", failed: "Checklists not updated" }[fill.state as string]}</Pill>}
        </div>
        <p className="mt-3 text-[15px] leading-relaxed">{r.summary}</p>
        {pend.recommended && <p className="mt-3 text-[13px] text-[#f6d39a]">Pend until {pend.pend_until}: {pend.reason}</p>}
        <div className="mt-4 flex flex-wrap gap-2 text-[12px]">
          <Pill tone={sc.account_matches ? "good" : "bad"}>{sc.account_matches ? "Snapshot account matches" : "Snapshot account does not match"}</Pill>
          {sc.stale && <Pill tone="bad">Snapshot older than the instruction</Pill>}
          {sc.older_deals_not_captured && <Pill tone="mid">Older deals not captured</Pill>}
        </div>
      </section>

      {r.adhoc_reasons?.length > 0 && <Card title={`Referral reasons · ${r.adhoc_reasons.length}`} right={<CopyBtn text={adhoc} label="Copy all" />}>
        <ol className="grid gap-3">{r.adhoc_reasons.map((a: any) => (
          <li key={a.number} className="flex items-start gap-3 text-[13.5px]">
            <span className="mt-0.5 w-5 shrink-0 font-mono text-[12px] text-ink-3">{a.number}.</span>
            <span className="min-w-0 flex-1"><span className="block text-[11.5px] text-ink-3">{words(a.reason_category)}</span>{a.text}</span>
            <CopyBtn text={a.text} />
          </li>))}</ol>
      </Card>}

      {r.register_actions?.length > 0 && <Card title={`Register actions · ${r.register_actions.length}`}>
        <ul className="grid gap-2">{[...r.register_actions].sort((a: any, b: any) => a.order - b.order).map((a: any) => {
          const k = `${a.order}-${a.action}`
          return <li key={k}><button onClick={() => tick(k)} className="flex w-full items-start gap-3 rounded-lg p-2 text-left text-[13.5px] transition-colors hover:bg-white/[.03] active:scale-[.995]">
            <span className={cx("mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-md shadow-[inset_0_0_0_1.5px_rgb(255_255_255/.25)] transition-colors", ticked[k] && "bg-[#3ccf91] shadow-none")}>
              {ticked[k] && <Check className="h-3.5 w-3.5 text-night" />}</span>
            <span className={cx("min-w-0", ticked[k] && "text-ink-3 line-through")}><Pill>{TIMING[a.timing] || a.timing}</Pill> <span className="ml-1">{a.action}</span>
              <span className="mt-0.5 block text-[12.5px] text-ink-3 no-underline">{a.reason}</span></span>
          </button></li>})}</ul>
      </Card>}

      <Card title="Studio answers">
        <div className="overflow-x-auto"><table className="w-full text-left text-[13px]">
          <tbody>{(r.studio_answers || []).map((a: any) => {
            const differs = ALL_GOOD[a.number] && ALL_GOOD[a.number] !== a.value
            return <tr key={a.number} className="border-t border-white/[.06] align-top first:border-0">
              <td className="py-2.5 pr-3 font-mono text-[12px] text-ink-3">Q{a.number}</td>
              <td className="py-2.5 pr-4"><div>{a.question}</div><div className="mt-0.5 text-[12.5px] text-ink-3">{a.reasoning}</div></td>
              <td className="whitespace-nowrap py-2.5 text-right"><Pill tone={differs ? "mid" : "plain"}>{a.value}</Pill>
                {differs && <div className="mt-1 text-[11px] text-ink-3">All good: {ALL_GOOD[a.number]}</div>}</td>
            </tr>})}</tbody>
        </table></div>
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Deal"><Facts rows={[["Account", d.account_number], ["Register name", d.register_account_name], ["Instrument", d.register_instrument],
          ["ISIN", d.isin], ["Fund category", d.fund_category], ["Trade basis", words(d.trade_basis)], ["Capture basis", d.capture_basis], ["Amount", d.amount],
          ["Received", d.received_time], ["Cut-off", d.cut_off], ["Expected VP", d.expected_vp_date], ["Indicative settlement", d.indicative_settlement_date],
          ["Studio workstep", d.studio_workstep], ["Process status", d.studio_process_status]]} /></Card>
        <div className="grid gap-5">
          <Card title="Sufficiency" right={<Pill tone={RESULT_TONE[suf.result]}>{words(suf.result)}</Pill>}>
            <p className="font-mono text-[13px]">{suf.calculation}</p>
            <div className="mt-3"><Facts rows={[["Holding", suf.holding], ["Unsettled buys", suf.unsettled_buys], ["Sells in progress", suf.sells_in_progress], ["Available", suf.available], ["Requested", suf.requested]]} /></div>
          </Card>
          <Card title="Signatories" right={<Pill tone={sig.psdf_not_enforced ? "plain" : Number(sig.valid_count) >= Number(((sig.required_number || "").match(/\d+/) || [])[0] || NaN) ? "good" : "bad"}>{sig.valid_count} valid · {sig.required_number || "?"} required</Pill>}>
            {sig.psdf_not_enforced && <p className="mb-2 text-[12.5px] text-ink-3">PSDF - signatures not enforced</p>}
            <ul className="grid gap-2 text-[13px]">{(sig.signers || []).map((x: any, i: number) => (
              <li key={i} className="flex items-start gap-2.5">{x.valid ? <Check className="mt-0.5 h-4 w-4 text-[#3ccf91]" /> : <CircleX className="mt-0.5 h-4 w-4 text-[#f26b6b]" />}
                <span><span>{x.name_on_form}</span><span className="block text-[12px] text-ink-3">{x.matched_ip ? `matches ${x.matched_ip}` : "no matching party"} · signatory {x.signatory_ticked} · AML vetted/pass {x.aml_vetted_pass}</span></span></li>))}</ul>
          </Card>
        </div>
      </div>

      {r.comparison?.length > 0 && <Card title="Form against snapshot">
        <div className="overflow-x-auto"><table className="w-full text-left text-[12.5px]">
          <thead><tr className="text-ink-3">{["Item", "On the form", "In the snapshot", ""].map((h) => <th key={h} className="pb-2 pr-4 font-medium">{h}</th>)}</tr></thead>
          <tbody>{r.comparison.map((c: any, i: number) => <tr key={i} className="border-t border-white/[.06] align-top">
            <td className="py-2 pr-4">{words(c.item)}</td><td className="py-2 pr-4">{c.form_value}</td>
            <td className="py-2 pr-4">{c.snapshot_value}<div className="font-mono text-[11px] text-ink-3">{c.snapshot_path}</div></td>
            <td className="py-2 text-right"><Pill tone={RESULT_TONE[c.result]}>{words(c.result)}</Pill></td></tr>)}</tbody>
        </table></div>
      </Card>}

      {r.checks?.length > 0 && <details className="card group p-6">
        <summary className="flex cursor-pointer list-none items-center justify-between text-[15px] font-semibold">All checks · {r.checks.length}
          <span className="text-[12px] font-normal text-ink-3 group-open:hidden">Show</span></summary>
        <ul className="mt-4 grid gap-3">{r.checks.map((c: any, i: number) => (
          <li key={i} className="grid grid-cols-[52px_1fr_auto] items-start gap-3 text-[13px]">
            <span className="font-mono text-[12px] text-ink-3">{c.check_ref}</span>
            <span><span>{c.check_name}</span>{c.comment && <span className="block text-ink-2">{c.comment}</span>}<span className="block text-[12px] text-ink-3">{c.evidence}</span></span>
            <Pill tone={RESULT_TONE[c.result]}>{words(c.result)}</Pill></li>))}</ul>
      </details>}

      {(r.red_flags?.length || r.unverifiable_items?.length || r.manual_review_reasons?.length || r.other_deals_on_form?.length) ? (
        <div className="grid gap-5 lg:grid-cols-2">
          {r.red_flags?.length > 0 && <Card title="Red flags"><Lines items={r.red_flags} /></Card>}
          {r.manual_review_reasons?.length > 0 && <Card title="Manual review reasons"><Lines items={r.manual_review_reasons} /></Card>}
          {r.unverifiable_items?.length > 0 && <Card title="Could not be verified"><Lines items={r.unverifiable_items} /></Card>}
          {r.other_deals_on_form?.length > 0 && <Card title="Other deals on the form"><Lines items={r.other_deals_on_form.map((o: any) =>
            `${o.description} - ${o.account} ${o.amount} (Studio job: ${words(o.studio_job_found)})`)} /></Card>}
        </div>) : null}
    </div>
  )
}
