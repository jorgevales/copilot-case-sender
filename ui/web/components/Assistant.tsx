"use client"
import { AnimatePresence, LayoutGroup, motion } from "framer-motion"
import { Check, CircleAlert, CircleHelp, CircleX, Copy, Inbox } from "lucide-react"
import { ReactNode, useEffect, useMemo, useState } from "react"
import { get, post, snappy, usePoll } from "@/lib/api"
import { cx, Dot, Empty, PageHead, Spinner } from "@/components/ui"
import { SnapshotView } from "@/components/Snapshot"

// The assistant's cases in detail (user, 2026-12-11): the side bar shows a small summary; here every case has its
// "Needs you" verdict, its automatic checks, the steps done, a live activity log, its snapshot and the AI review.

type Needs = { ready: boolean; reasons: string[]; waiting?: boolean }
type Case = { id: string; account: string; type: string; fund?: string; amount?: string; client?: string; name?: string
  state: string; note?: string; needs: Needs; checks?: { id: string; label: string; state: string; detail?: string }[]
  log?: { at: string; text: string }[]; steps?: string[]; prep?: { state?: string; note?: string }; mc?: any; capture?: any }

const FILTERS = [["all", "All"], ["needs", "Needs you"], ["ready", "Ready"], ["working", "In progress"]] as const
const kindOf = (c: Case) => c.needs.ready ? "ready" : c.needs.reasons.length ? "needs" : "working"
const STEPS: [string, string][] = [["documents", "Documents"], ["audit", "Audit trail"], ["duplicates", "Multiple & Duplicates"],
  ["capture", "Capture filled"], ["allgood", "All good"], ["mc", "AI review"]]
// Multiple And Duplicates, said plainly (user, 2026-12-12): why PROCEED was or was not clicked
const MD = "Multiple And Duplicates"
const mdStep = (c: Case): ["done" | "skip" | "warn" | "todo", string] => {
  const steps = c.steps || [], note = (c.prep?.note || "").split(";").map((n) => n.trim()).find((n) => n.includes(MD))
  if (note) return ["warn", note.includes("warning remains") ? "Warning remains: 'No duplicates' not found - review it" : note.replace(/^check by hand:\s*/, "")]
  if (steps.includes("duplicates")) return ["done", "No duplicates - PROCEED clicked"]
  if (steps.includes("md-clear")) return ["done", "No multiple or duplicate instructions"]   // no warning: nothing to proceed
  return ["todo", "Multiple & Duplicates"]
}
// #assistant/<case> opens that case, #assistant/needs the cases needing you (a clicked Windows notification)
const fromHash = () => decodeURIComponent(location.hash.split("/")[1] || "")
const time = (at?: string) => at ? new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""   // stored in UTC
const title = (t?: string) => (t || "").charAt(0) + (t || "").slice(1).toLowerCase()

export function Assistant({ system2 }: { system2: string }) {
  const list = usePoll(() => get<{ cases: Case[] }>("assistant/cases"), 2000)
  const [gone, setGone] = useState<string[]>([])  // ended here: hidden at once (the assistant takes it out of My cases)
  const cases = (list.data?.cases || []).filter((c) => !gone.includes(c.id))
  const [filter, setFilter] = useState<string>(() => fromHash() === "needs" ? "needs" : "all")
  const [pick, setPick] = useState<string>(() => fromHash() === "needs" ? "" : fromHash())
  useEffect(() => {                                 // the side bar's Details moves this one tab to #assistant/<id>
    const follow = () => {
      const id = fromHash()
      if (id === "needs") { setFilter("needs"); setPick("") }
      else if (id) { setFilter("all"); setPick(id) }
      if (id) document.querySelector("main")?.scrollTo({ top: 0 })
    }
    addEventListener("hashchange", follow)
    return () => removeEventListener("hashchange", follow)
  }, [])
  const counts = useMemo(() => ({ all: cases.length, needs: cases.filter((c) => kindOf(c) === "needs").length,
    ready: cases.filter((c) => kindOf(c) === "ready").length, working: cases.filter((c) => kindOf(c) === "working").length }), [cases])
  const shown = cases.filter((c) => filter === "all" || kindOf(c) === filter)
  const chosen = (pick && cases.find((c) => c.id === pick)) || shown[0]
  const ended = (id: string) => {                  // Case ended: out of every list, on to the next case in this view
    const at = shown.findIndex((c) => c.id === id), next = shown.filter((c) => c.id !== id)[Math.max(0, at)]
    setGone((g) => [...g, id]); setPick(next?.id || "")
    post("assistant/ended", { id }).catch((e) => { setGone((g) => g.filter((x) => x !== id)); alert(String(e.message || e)) })
  }

  return (
    <div>
      <PageHead eyebrow="Assistant" title="My cases"
        sub="What the side bar did for each of your cases, what it found and what still needs you. You always submit." />
      {!list.data ? <div className="flex justify-center py-20"><Spinner /></div> : !cases.length ? (
        <Empty icon={<Inbox className="h-6 w-6" />} title="No cases yet"
          text="Assign cases to yourself in the side bar (or extract them when they are already yours). They show here with everything the assistant does." />
      ) : (
        <>
          <LayoutGroup id="assistant-filter">
            <div className="mb-6 inline-flex gap-1 rounded-full bg-white/[.05] p-1 shadow-[inset_0_0_0_1px_rgb(255_255_255/.06)]">
              {FILTERS.map(([id, label]) => (
                <button key={id} onClick={() => setFilter(id)}
                  className={cx("relative rounded-full px-4 py-1.5 text-[13px] transition-colors active:scale-[.97]", filter === id ? "text-night" : "text-ink-2 hover:text-ink")}>
                  {filter === id && <motion.span layoutId="assistant-filter-pill" transition={snappy} className="absolute inset-0 rounded-full bg-ink" />}
                  <span className="relative">{label} <span className={cx("tabular-nums", filter === id ? "text-night/60" : "text-ink-3")}>{counts[id]}</span></span>
                </button>
              ))}
            </div>
          </LayoutGroup>
          <div className="grid grid-cols-[320px_1fr] gap-6">
            <div className="grid h-fit gap-2">
              {shown.map((c) => <CaseRow key={c.id} c={c} on={chosen?.id === c.id} pick={() => setPick(c.id)} />)}
              {!shown.length && <p className="px-2 py-6 text-[13px] text-ink-3">Nothing here.</p>}
            </div>
            <AnimatePresence mode="wait">
              {chosen && <motion.div key={chosen.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, transition: { duration: 0.1 } }} transition={snappy}><Detail c={chosen} system2={system2} ended={ended} /></motion.div>}
            </AnimatePresence>
          </div>
        </>
      )}
    </div>
  )
}

function Verdict({ c, big }: { c: Case; big?: boolean }) {
  const k = kindOf(c)
  return (
    <span className={cx("inline-flex items-center gap-1.5 font-medium", big ? "text-[14px]" : "text-[12.5px]",
      k === "ready" ? "text-[#a6f0cf]" : k === "needs" ? "text-[#f6d39a]" : "text-ink-3")}>
      <Dot tone={k === "ready" ? "ok" : k === "needs" ? "warn" : "work"} pulse={k === "working" && (c.state === "running" || c.prep?.state === "running")} />
      {k === "ready" ? "Ready for you" : k === "needs" ? `Needs you · ${c.needs.reasons.length}` : c.state === "queued" || c.state === "running" ? "Snapshot on its way" : c.prep?.state === "running" ? "Preparing" : "Not prepared yet"}
    </span>
  )
}

function CaseRow({ c, on, pick }: { c: Case; on: boolean; pick: () => void }) {
  const last = (c.log || []).slice(-1)[0]
  return (
    <button onClick={pick} className={cx("relative rounded-xl p-4 text-left transition-colors active:scale-[.99]", on ? "" : "hover:bg-white/[.03]")}>
      {on && <motion.span layoutId="assistant-row" transition={snappy} className="absolute inset-0 rounded-xl bg-white/[.06] shadow-[inset_0_0_0_1px_rgb(255_255_255/.08)]" />}
      <div className="relative flex items-baseline justify-between gap-3">
        <span className="font-mono text-[14px] font-semibold tracking-tight">{c.account || c.id}</span>
        <span className="text-[11.5px] text-ink-3">{title(c.type)}</span>
      </div>
      <div className="relative mt-1.5"><Verdict c={c} /></div>
      {last && <div className="relative mt-1 truncate text-[12px] text-ink-3">{time(last.at)} · {last.text}</div>}
    </button>
  )
}

function Detail({ c, system2, ended }: { c: Case; system2: string; ended: (id: string) => void }) {
  const [tab, setTab] = useState("overview")
  const one = usePoll(() => get<{ case: Case; snapshot: any; snapshotNote?: string; snapshotFile?: string; files: string[] }>(`assistant/case?id=${encodeURIComponent(c.id)}`), 4000, [c.id])
  const tabs = [["overview", "Overview"], ["activity", "Activity"], ["snapshot", `${system2} snapshot`], ["ai", "AI review"]]
  return (
    <div className="grid gap-5">
      <section className="card p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-3">
              <h2 className="font-mono text-[26px] font-semibold tracking-[-0.02em]">{c.account || "-"}</h2>
              <span className="rounded-full bg-white/[.06] px-2.5 py-0.5 text-[12px] text-ink-2">{title(c.type)}</span>
            </div>
            <button onClick={() => navigator.clipboard.writeText(c.id)} className="mt-1 inline-flex items-center gap-1.5 font-mono text-[12.5px] text-ink-3 hover:text-ink">
              {c.id} <Copy className="h-3 w-3" />
            </button>
          </div>
          <div className="flex items-center gap-3">
            <Verdict c={c} big />
            <button onClick={() => ended(c.id)} title="Into today's ended table and out of My cases (as the side bar's Case ended)"
              className="rounded-full bg-white/[.06] px-3.5 py-1.5 text-[12.5px] text-ink-2 transition-colors hover:text-ink active:scale-[.97]">Case ended</button>
          </div>
        </div>
        <dl className="mt-5 grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-x-6 gap-y-3 text-[13px]">
          {[["Fund", c.fund], ["Amount", c.amount], ["Client number", c.client], ["Client", c.name]].filter(([, v]) => v).map(([k, v]) => (
            <div key={k}><dt className="text-[11.5px] text-ink-3">{k}</dt><dd className="mt-0.5">{v}</dd></div>
          ))}
        </dl>
        {c.needs.reasons.length > 0 && (
          <ul className="mt-5 grid gap-1.5 rounded-xl bg-[rgb(232_169_58/.08)] p-4 text-[13px] text-[#f6d39a]">
            {c.needs.reasons.map((r, i) => <li key={i} className="flex gap-2"><CircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />{r}</li>)}
          </ul>
        )}
      </section>

      <LayoutGroup id="assistant-tabs">
        <div className="flex gap-1 border-b border-white/[.06]">
          {tabs.map(([id, label]) => (
            <button key={id} onClick={() => setTab(id)} className={cx("relative px-4 pb-3 pt-1 text-[13.5px] transition-colors", tab === id ? "text-ink" : "text-ink-3 hover:text-ink-2")}>
              {label}
              {tab === id && <motion.span layoutId="assistant-tab-line" transition={snappy} className="absolute inset-x-3 -bottom-px h-[2px] rounded-full bg-ink" />}
            </button>
          ))}
        </div>
      </LayoutGroup>

      <AnimatePresence mode="wait">
        <motion.div key={tab} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0, transition: { duration: 0.08 } }} transition={{ duration: 0.18 }}>
          {tab === "overview" && <Overview c={c} files={one.data?.files || []} />}
          {tab === "activity" && <Activity log={c.log || []} />}
          {tab === "snapshot" && (one.data?.snapshot ? <SnapshotView snap={one.data.snapshot} note={one.data.snapshotFile} />
            : <p className="card p-6 text-[13px] text-ink-3">{!one.data ? (one.error ? `Could not load this case: ${one.error}` : "Loading…")
              : one.data.snapshotNote ? `The ${system2} snapshot: ${one.data.snapshotNote}.` : `No ${system2} snapshot for this case yet.`}</p>)}
          {tab === "ai" && <AiReview mc={c.mc} id={c.id} fill={(c as any).fill} />}
        </motion.div>
      </AnimatePresence>
    </div>
  )
}

const ICON = { ok: <Check className="h-4 w-4 text-[#3ccf91]" />, warn: <CircleAlert className="h-4 w-4 text-[#e8a93a]" />,
  fail: <CircleX className="h-4 w-4 text-[#f26b6b]" />, unknown: <CircleHelp className="h-4 w-4 text-ink-3" /> } as Record<string, ReactNode>

function Overview({ c, files }: { c: Case; files: string[] }) {
  const done = new Set(c.steps || [])
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <section className="card p-6 lg:col-span-2">
        <h3 className="mb-4 text-[15px] font-semibold">Automatic checks</h3>
        {c.checks?.length ? (
          <ul className="grid gap-3">
            {c.checks.map((k) => (
              <li key={k.id} className="flex items-start gap-3 text-[13.5px]">
                <span className="mt-0.5">{ICON[k.state] || ICON.unknown}</span>
                <span className="min-w-0"><span>{k.label}</span>{k.detail && <span className="block text-[12.5px] text-ink-3">{k.detail}</span>}</span>
              </li>
            ))}
          </ul>
        ) : <p className="text-[13px] text-ink-3">{c.type?.toUpperCase() === "REPURCHASE" ? "They run once the snapshot is ready." : "Checks run on Repurchases."}</p>}
      </section>
      <section className="card p-6">
        <h3 className="mb-4 text-[15px] font-semibold">Steps done</h3>
        <ol className="grid gap-2.5">
          {STEPS.map(([id, label]) => {
            const [state, text] = id === "duplicates" ? mdStep(c) : [done.has(id) ? "done" : "todo", label]
            return (
              <li key={id} className="flex items-center gap-3 text-[13.5px]">
                <span className={cx("grid h-5 w-5 shrink-0 place-items-center rounded-full", state === "done" ? "bg-[rgb(60_207_145/.15)]"
                  : state === "warn" ? "bg-[rgb(232_169_58/.16)]" : "bg-white/[.05]")}>
                  {state === "done" ? <Check className="h-3 w-3 text-[#3ccf91]" /> : state === "warn" ? <CircleAlert className="h-3 w-3 text-[#e8a93a]" />
                    : state === "skip" ? <Check className="h-3 w-3 text-ink-3" /> : <span className="h-1.5 w-1.5 rounded-full bg-white/20" />}
                </span>
                <span className={state === "done" ? "" : state === "warn" ? "text-[#f6d39a]" : state === "skip" ? "text-ink-2" : "text-ink-3"}>{text}</span>
              </li>
            )
          })}
        </ol>
      </section>
      <section className="card p-6">
        <h3 className="mb-4 text-[15px] font-semibold">Capture values</h3>
        {c.capture ? (
          <dl className="grid grid-cols-[120px_1fr] gap-y-2 text-[13px]">
            {[["Customer ID", c.capture.customer], ["Account", c.capture.account], ["Fund", c.capture.fund]].map(([k, v]) => [
              <dt key={k + "k"} className="text-ink-3">{k}</dt>, <dd key={k + "v"} className="font-mono">{v}</dd>])}
          </dl>
        ) : <p className="text-[13px] text-ink-3">{c.note || "Not ready yet."}</p>}
        <h3 className="mb-3 mt-6 text-[15px] font-semibold">Prepared files <span className="text-ink-3">{files.length}</span></h3>
        {files.length ? <ul className="grid gap-1 text-[12.5px] text-ink-2">{files.map((f) => <li key={f} className="truncate">{f}</li>)}</ul>
          : <p className="text-[13px] text-ink-3">None yet.</p>}
      </section>
    </div>
  )
}

function Activity({ log }: { log: { at: string; text: string }[] }) {
  if (!log.length) return <p className="card p-6 text-[13px] text-ink-3">Nothing yet.</p>
  return (
    <section className="card p-6">
      <ol className="relative grid gap-4 before:absolute before:bottom-2 before:left-[5px] before:top-2 before:w-px before:bg-white/[.08]">
        {[...log].reverse().map((e, i) => (
          <motion.li key={e.at + e.text} initial={i === 0 ? { opacity: 0, y: -4 } : false} animate={{ opacity: 1, y: 0 }} transition={snappy}
            className="relative grid grid-cols-[11px_52px_1fr] items-baseline gap-3 text-[13px]">
            <span className={cx("relative top-0.5 h-[11px] w-[11px] rounded-full border-2 border-night", i === 0 ? "bg-ink" : "bg-white/25")} />
            <span className="font-mono text-[12px] text-ink-3">{time(e.at)}</span>
            <span className={i === 0 ? "" : "text-ink-2"}>{e.text}</span>
          </motion.li>
        ))}
      </ol>
    </section>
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
