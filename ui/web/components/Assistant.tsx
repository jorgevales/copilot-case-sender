"use client"
import { AnimatePresence, LayoutGroup, motion } from "framer-motion"
import { Check, CircleAlert, CircleHelp, CircleX, Copy, Inbox } from "lucide-react"
import { ReactNode, useEffect, useMemo, useState } from "react"
import { get, snappy, usePoll } from "@/lib/api"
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
const STEPS: [string, string][] = [["documents", "Documents"], ["audit", "Audit trail"], ["duplicates", "PROCEED"],
  ["capture", "Capture filled"], ["allgood", "All good"], ["mc", "AI review"]]
const time = (at?: string) => at ? new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""   // stored in UTC
const title = (t?: string) => (t || "").charAt(0) + (t || "").slice(1).toLowerCase()

export function Assistant({ system2 }: { system2: string }) {
  const list = usePoll(() => get<{ cases: Case[] }>("assistant/cases"), 2000)
  const cases = list.data?.cases || []
  const [filter, setFilter] = useState<string>("all")
  const [pick, setPick] = useState<string>(() => decodeURIComponent(location.hash.split("/")[1] || ""))
  useEffect(() => {                                 // the side bar's Details opens #assistant/<id>
    const follow = () => { const id = decodeURIComponent(location.hash.split("/")[1] || ""); if (id) setPick(id) }
    addEventListener("hashchange", follow)
    return () => removeEventListener("hashchange", follow)
  }, [])
  const counts = useMemo(() => ({ all: cases.length, needs: cases.filter((c) => kindOf(c) === "needs").length,
    ready: cases.filter((c) => kindOf(c) === "ready").length, working: cases.filter((c) => kindOf(c) === "working").length }), [cases])
  const shown = cases.filter((c) => filter === "all" || kindOf(c) === filter)
  const chosen = cases.find((c) => c.id === pick) || shown[0]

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
                exit={{ opacity: 0, transition: { duration: 0.1 } }} transition={snappy}><Detail c={chosen} system2={system2} /></motion.div>}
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

function Detail({ c, system2 }: { c: Case; system2: string }) {
  const [tab, setTab] = useState("overview")
  const one = usePoll(() => get<{ case: Case; snapshot: any; files: string[] }>(`assistant/case?id=${encodeURIComponent(c.id)}`).catch(() => null), 4000, [c.id])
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
          <Verdict c={c} big />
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
          {tab === "snapshot" && (one.data?.snapshot ? <SnapshotView snap={one.data.snapshot} />
            : <p className="card p-6 text-[13px] text-ink-3">{one.data ? `No ${system2} snapshot for this case yet.` : "Loading…"}</p>)}
          {tab === "ai" && <AiReview mc={c.mc} />}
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
          {STEPS.map(([id, label]) => (
            <li key={id} className="flex items-center gap-3 text-[13.5px]">
              <span className={cx("grid h-5 w-5 place-items-center rounded-full", done.has(id) ? "bg-[rgb(60_207_145/.15)]" : "bg-white/[.05]")}>
                {done.has(id) ? <Check className="h-3 w-3 text-[#3ccf91]" /> : <span className="h-1.5 w-1.5 rounded-full bg-white/20" />}
              </span>
              <span className={done.has(id) ? "" : "text-ink-3"}>{label}</span>
            </li>
          ))}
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

function AiReview({ mc }: { mc?: any }) {
  if (!mc?.state) return <p className="card p-6 text-[13px] text-ink-3">Not sent. The AI review is switched on in the side bar (Repurchases only, testing).</p>
  return (
    <section className="card p-6">
      <div className="mb-3 text-[13px] text-ink-2">{mc.state === "done" ? "Answer received" : mc.state === "running" ? "Running…" : `${title(mc.state)}${mc.note ? " - " + mc.note : ""}`}</div>
      {mc.text && <div className="whitespace-pre-wrap text-[13.5px] leading-relaxed">{mc.text}</div>}
    </section>
  )
}
