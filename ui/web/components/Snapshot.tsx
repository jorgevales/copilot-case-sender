"use client"
import { AnimatePresence, motion } from "framer-motion"
import { Camera, Copy } from "lucide-react"
import { ReactNode, useEffect, useMemo, useState } from "react"
import { get, post, snappy, usePoll } from "@/lib/api"
import { Button, cx, Dot, Empty, PageHead, Spinner } from "@/components/ui"

// Snapshot test (user, 2026-12-11): ONE account through the real System 2 snapshot (orchestrator/snapshot_test.py), then
// the snapshot shown with a side list of its blocks and sections and the chosen one read out as tables on the right.

type Test = { state?: string; text?: string; account?: string; running?: boolean; snapshot?: any; fileName?: string; seq?: number }
const BLOCK_PARTIES = "Interested Parties linked to the account", BLOCK_LINKS = "Interested Party links to other account numbers"
const BLOCK_DETAILS = "Nine Account Detail Sections"

const OK = ["Extracted successfully", "Confirmed empty"]
const tone = (outcome?: string) => outcome === "Extracted successfully" ? "ok" : outcome === "Confirmed empty" ? "idle" : outcome ? "fail" : "off"

export function Snapshot({ system2 }: { system2: string }) {
  const [account, setAccount] = useState(""), [client, setClient] = useState(""), [keep, setKeep] = useState(false)
  const [problem, setProblem] = useState("")
  const poll = usePoll(() => get<Test>("snapshot/test").catch(() => ({} as Test)), 1500)
  const t = poll.data || {}
  const busy = !!t.running
  const start = () => {
    setProblem("")
    post("snapshot/test", { account, client, keep }).then(() => poll.setData({ state: "checking", text: "Starting", account: account.trim().toUpperCase(), running: true })).catch((e) => setProblem(String(e.message || e)))
  }
  const snap = t.snapshot

  return (
    <div>
      <PageHead eyebrow={system2} title="Snapshot test"
        sub={`Fetch one account's ${system2} snapshot exactly as a run does - every block and section, Portfolio and Deals included - and read it here.`} />
      <section className="card mb-6 flex flex-wrap items-end gap-4 p-5">
        <label className="grid gap-1.5 text-[12.5px] text-ink-2">Account number
          <input value={account} onChange={(e) => setAccount(e.target.value)} onKeyDown={(e) => e.key === "Enter" && account && !busy && start()}
            spellCheck={false} className="field h-10 w-56 text-[13.5px]" placeholder="e.g. PS1234567" />
        </label>
        <label className="grid gap-1.5 text-[12.5px] text-ink-2">Client Number (optional)
          <input value={client} onChange={(e) => setClient(e.target.value)} spellCheck={false} className="field h-10 w-48 text-[13.5px]"
            placeholder="for the customer page" />
        </label>
        <label className="flex h-10 items-center gap-2 text-[12.5px] text-ink-2">
          <input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> Reuse today's snapshot if there is one
        </label>
        <Button onClick={start} disabled={!account.trim() || busy}>{busy ? "Fetching…" : "Fetch snapshot"}</Button>
        {(t.state || problem) && (
          <div className={cx("flex basis-full items-center gap-2.5 text-[13px]", problem || t.state === "failed" ? "text-[#ffb4b4]" : "text-ink-2")}>
            {busy && t.state !== "paused" && <Spinner />}
            <span>{problem || `${t.account ? t.account + " - " : ""}${t.text || t.state}`}</span>
            {t.state === "paused" && <Button size="sm" kind="soft" onClick={() => post("snapshot/test/resume").then(() => poll.setData({ ...t, state: "running", text: "Continuing" }))}>Continue</Button>}
          </div>
        )}
      </section>

      {!snap ? (
        <Empty icon={<Camera className="h-6 w-6" />} title={busy ? "Fetching the snapshot…" : "No snapshot yet"}
          text={busy ? `Sign in to ${system2} in the systems Edge if it asks. The snapshot shows here when it is ready.`
            : `Type an account number and press Fetch snapshot. It opens ${system2} in the systems Edge if needed.`} />
      ) : (
        <SnapshotView snap={snap} note={t.fileName} failedNote={t.state === "failed"} />
      )}
    </div>
  )
}

/** A snapshot read out: a side list of its blocks and sections (a dot per outcome) and the chosen one as tables. */
export function SnapshotView({ snap, note, failedNote }: { snap: any; note?: string; failedNote?: boolean }) {
  const [pick, setPick] = useState("summary")
  const items = useMemo(() => {
    const details = snap[BLOCK_DETAILS] || {}
    return [
      { id: "summary", label: "Account Summary", sub: "", tone: "ok" },
      { id: "parties", label: "Interested Parties", sub: `${(snap[BLOCK_PARTIES] || []).length}`, tone: "ok" },
      { id: "links", label: "Party links", sub: `${(snap[BLOCK_LINKS] || []).length}`, tone: "ok" },
      ...Object.entries(details).map(([name, e]: [string, any]) => ({ id: "d:" + name, label: name, sub: e?.completeness?.outcome || "", tone: tone(e?.completeness?.outcome) })),
    ]
  }, [snap])
  useEffect(() => { if (!items.some((i) => i.id === pick)) setPick("summary") }, [items, pick])
  const shown = pick === "summary" ? snap["Account Summary"] : pick === "parties" ? snap[BLOCK_PARTIES]
    : pick === "links" ? snap[BLOCK_LINKS] : (snap[BLOCK_DETAILS] || {})[pick.slice(2)]
  const failed = items.filter((i) => i.id.startsWith("d:") && !OK.includes(i.sub)).length
  return (
    <div className="grid grid-cols-[270px_1fr] gap-6">
      <aside className="card sticky top-6 h-fit p-2">
        {(note || failedNote) && <div className="break-all px-3 pb-2 pt-2.5 text-[12px] text-ink-3">
          {note}{failedNote && <div className="mt-1 text-[#ffb4b4]">Not saved for runs: {failed} section{failed === 1 ? "" : "s"} not captured</div>}
        </div>}
        {items.map((i) => (
          <button key={i.id} onClick={() => setPick(i.id)}
            className={cx("relative flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-[13px] transition-colors",
              pick === i.id ? "text-ink" : "text-ink-2 hover:text-ink")}>
            {pick === i.id && <motion.span layoutId="snap-pick" transition={snappy} className="absolute inset-0 rounded-lg bg-white/[.07]" />}
            <span className="relative"><Dot tone={i.tone as any} /></span>
            <span className="relative min-w-0 flex-1 truncate">{i.label}</span>
            {i.sub && !i.id.startsWith("d:") && <span className="relative text-[11.5px] text-ink-3">{i.sub}</span>}
          </button>
        ))}
        <button onClick={() => navigator.clipboard.writeText(JSON.stringify(snap, null, 1))}
          className="mt-2 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[12.5px] text-ink-3 hover:text-ink">
          <Copy className="h-3.5 w-3.5" /> Copy the whole snapshot (JSON)
        </button>
      </aside>
      <AnimatePresence mode="wait">
        <motion.section key={pick} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, transition: { duration: 0.1 } }}
          transition={snappy} className="card min-w-0 p-6">
          <h2 className="mb-1 text-[20px] font-semibold">{items.find((i) => i.id === pick)?.label}</h2>
          {pick.startsWith("d:") ? <Section entry={shown} /> : <Value v={shown} />}
        </motion.section>
      </AnimatePresence>
    </div>
  )
}

/** One account-detail section: its outcome and reason, then its data. */
function Section({ entry }: { entry: any }) {
  const c = entry?.completeness || {}
  return (
    <div>
      <div className="mb-5 flex flex-wrap items-center gap-2 text-[12.5px]">
        <span className={cx("rounded-full px-2.5 py-1", OK.includes(c.outcome) ? "bg-[rgb(60_207_145/.12)] text-[#a6f0cf]" : "bg-[rgb(242_107_107/.13)] text-[#ffb4b4]")}>{c.outcome || "?"}</span>
        <span className="text-ink-3">{entry?.captureStatus}</span>
        {c.optionalSectionsNotShown?.length > 0 && <span className="text-ink-3">· not shown on the page: {c.optionalSectionsNotShown.join(", ")}</span>}
      </div>
      <Value v={entry?.data} />
    </div>
  )
}

const isGrid = (v: any) => v && typeof v === "object" && Array.isArray(v.columns) && Array.isArray(v.rows)
const plain = (v: any) => v === true ? "Yes" : v === false ? "No" : v === null || v === undefined ? "-" : v === "" ? "" : String(v)

/** Any snapshot value, readable: grids as tables, objects as label / value lists (nested ones as sub-sections), lists
 * one after another. */
function Value({ v, depth = 0 }: { v: any; depth?: number }): ReactNode {
  if (isGrid(v)) return <Grid g={v} />
  if (Array.isArray(v)) {
    if (!v.length) return <p className="text-[13px] text-ink-3">None</p>
    return <div className="grid gap-4">{v.map((x, i) => <div key={i} className={cx(depth < 3 && "rounded-xl bg-white/[.03] p-4")}><Value v={x} depth={depth + 1} /></div>)}</div>
  }
  if (v && typeof v === "object") {
    const entries = Object.entries(v)
    if (!entries.length) return <p className="text-[13px] text-ink-3">Empty</p>
    const simple = entries.filter(([, x]) => x === null || typeof x !== "object")
    const nested = entries.filter(([, x]) => x !== null && typeof x === "object")
    return (
      <div className="grid gap-5">
        {simple.length > 0 && (
          <dl className="grid grid-cols-[minmax(160px,34%)_1fr] gap-x-5 gap-y-1.5 text-[13px]">
            {simple.map(([k, x]) => [<dt key={k + "k"} className="text-ink-3">{k}</dt>, <dd key={k + "v"} className="break-words">{plain(x)}</dd>])}
          </dl>
        )}
        {nested.map(([k, x]) => (
          <div key={k}>
            <div className={cx("mb-2 font-semibold", depth ? "text-[13px] text-ink-2" : "text-[15px]")}>{k}</div>
            <Value v={x} depth={depth + 1} />
          </div>
        ))}
      </div>
    )
  }
  return <span className="text-[13px]">{plain(v)}</span>
}

function Grid({ g }: { g: any }) {
  return (
    <div>
      {g.heading && <div className="mb-2 text-[13px] font-semibold text-ink-2">{g.heading}</div>}
      {g.rows.length ? (
        <div className="overflow-x-auto rounded-lg shadow-[inset_0_0_0_1px_rgb(255_255_255/.08)]">
          <table className="w-full text-left text-[12.5px]">
            <thead><tr>{g.columns.map((c: string) => <th key={c} className="whitespace-nowrap bg-white/[.04] px-3 py-2 font-medium text-ink-2">{c}</th>)}</tr></thead>
            <tbody>{g.rows.map((r: any, i: number) => (
              <tr key={i} className="border-t border-white/[.06]">{g.columns.map((c: string) => <td key={c} className="px-3 py-1.5 align-top">{plain(r[c])}</td>)}</tr>
            ))}</tbody>
          </table>
        </div>
      ) : <p className="text-[13px] text-ink-3">No rows</p>}
      {g.message && <p className="mt-1.5 text-[12px] text-ink-3">{g.message}</p>}
    </div>
  )
}
