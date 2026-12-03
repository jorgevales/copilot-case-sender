"use client"
import { motion } from "framer-motion"
import { FileText, Search } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { get, runLabel, spring } from "@/lib/api"
import { Chip, cx, Empty, PageHead, RunPicker } from "./ui"

function tone(outcome: string): "pass" | "review" | "fail" | "blue" | "muted" {
  const o = outcome.toLowerCase()
  if (o.startsWith("sent to mission control") || o.startsWith("ready") || o.startsWith("already")) return "pass"
  if (o.startsWith("prepared")) return "blue"
  if (o.includes("excluded") || o.startsWith("not for")) return "muted"
  if (o.includes("fail") || o.startsWith("held") || o.includes("uncertain")) return "fail"
  return "review"
}

export function Report({ runs, focus }: { runs: any[]; focus: string | null }) {
  const [run, setRun] = useState<string | null>(focus ?? runs[0]?.name ?? null)
  const [data, setData] = useState<any>(null)
  const [q, setQ] = useState("")
  const [only, setOnly] = useState<string | null>(null)
  useEffect(() => {
    if (!run && runs[0]) setRun(runs[0].name)
  }, [runs[0]?.name])
  useEffect(() => {
    setData(null)
    if (run) get(`report?run=${run}`).then(setData).catch(() => setData({ rows: [], workload: "The report could not be read." }))
  }, [run])

  const rows: any[] = data?.rows || []
  const counts = useMemo(() => rows.reduce((m: any, r) => ({ ...m, [r.outcome]: (m[r.outcome] || 0) + 1 }), {}), [rows])
  const needs = rows.filter((r) => r.needsYou)
  const shown = rows.filter((r) => (!only || r.outcome === only) &&
    (!q || Object.values(r).join(" ").toLowerCase().includes(q.toLowerCase())))

  if (!runs.length)
    return (
      <>
        <PageHead eyebrow="Daily report" title="One line per BAM Report row" />
        <Empty icon={<FileText className="h-6 w-6" />} title="No run yet" text="After a run, every row of its BAM Report is listed here: prepared, sent, held or excluded - and why." />
      </>
    )

  return (
    <div>
      <PageHead eyebrow="Daily report" title="One line per BAM Report row" sub={data?.workload} />
      <RunPicker id="report" runs={runs.map((r) => ({ name: r.name, label: runLabel(r.name) }))} value={run} onChange={setRun} />

      {needs.length > 0 && (
        <section className="mb-8">
          <div className="mb-3 flex items-center gap-2"><span className="h-2 w-2 rounded-full bg-fail" /><span className="text-[15px] font-semibold">Needs you · {needs.length}</span></div>
          <div className="grid grid-cols-2 gap-3">
            {needs.slice(0, 12).map((r, i) => (
              <motion.div key={r.row} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ ...spring, delay: i * 0.03 }} className="card p-4">
                <div className="flex items-center justify-between gap-3">
                  <span className="font-mono text-[12.5px]">{r.client_account_number} · row {r.row}</span>
                  <Chip tone={tone(r.outcome) as any}>{r.outcome}</Chip>
                </div>
                <p className="mt-2 text-[13px] leading-snug text-ink-2">{r.detail || "—"}</p>
              </motion.div>
            ))}
          </div>
        </section>
      )}

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <button onClick={() => setOnly(null)} className={cx("h-8 rounded-full px-3 text-[13px] font-medium", !only ? "bg-ink text-white" : "bg-white text-ink-2 shadow-[var(--lift)]")}>All {rows.length}</button>
        {Object.entries(counts).map(([o, n]) => (
          <button key={o} onClick={() => setOnly(only === o ? null : o)} className={cx("h-8 max-w-[340px] truncate rounded-full px-3 text-[13px] font-medium", only === o ? "bg-ink text-white" : "bg-white text-ink-2 shadow-[var(--lift)]")}>
            {o} <span className="opacity-60">{n as number}</span>
          </button>
        ))}
        <label className="ml-auto flex h-9 w-64 items-center gap-2 rounded-xl bg-white px-3 shadow-[var(--lift)]">
          <Search className="h-4 w-4 text-ink-3" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search the rows" className="w-full bg-transparent text-[13px] outline-none" />
        </label>
      </div>

      <div className="card overflow-hidden">
        <div className="scroll-thin max-h-[62vh] overflow-auto">
          <table className="w-full text-left text-[13px]">
            <thead className="glass sticky top-0 z-10 text-[12px] text-ink-3">
              <tr>{["Row", "Account", "Client", "Sub Worktype", "Received", "Outcome", "Why"].map((h) => <th key={h} className="px-4 py-3 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody>
              {shown.slice(0, 500).map((r) => (
                <tr key={r.row} className="border-t border-line align-top hover:bg-canvas/60">
                  <td className="tabular px-4 py-3 text-ink-3">{r.row}</td>
                  <td className="px-4 py-3 font-mono">{r.client_account_number}</td>
                  <td className="px-4 py-3">{r.client_number}</td>
                  <td className="px-4 py-3">{r.sub_worktype}</td>
                  <td className="px-4 py-3 text-ink-2">{r.received_date}</td>
                  <td className="px-4 py-3"><Chip tone={tone(r.outcome) as any}>{r.outcome}</Chip></td>
                  <td className="max-w-[380px] px-4 py-3 text-ink-2">{r.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!data && <div className="shimmer m-4 h-24 rounded-xl opacity-40" />}
        </div>
      </div>
    </div>
  )
}
