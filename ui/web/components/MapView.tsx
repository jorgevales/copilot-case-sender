"use client"
import { motion } from "framer-motion"
import { Network, Search } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { get, runLabel, spring } from "@/lib/api"
import { Chip, cx, Empty, PageHead, RunPicker, Sheet } from "./ui"

const PALETTE = ["#00517f", "#52aee3", "#167e6c", "#6b8cff", "#8fc9f5", "#2f4a8a", "#5fb3a4"]
const STRENGTH: Record<string, { stroke: string; width: number; dash?: string; label: string; tone: any }> = {
  strong: { stroke: "#00517f", width: 2.4, label: "Strong · share a document", tone: "blue" },
  likely: { stroke: "#52aee3", width: 1.8, dash: "6 5", label: "Likely · same window, type or subject", tone: "plain" },
  possible: { stroke: "rgb(17 26 74 / .25)", width: 1.2, dash: "2 5", label: "Possible · same customer", tone: "muted" },
}

function idsOf(c: any): string[] {
  return (c.sub_worktypes || []).flatMap((t: any) => (t.time_clusters || []).flatMap((k: any) => k.instructions || []))
}

/** One customer as a small graph: its instructions on a ring (coloured by Sub Worktype), linked by strength. */
export function CustomerCard({ customer, instructions, index = 0, compact, show = { strong: true, likely: true, possible: true }, onPick }: {
  customer: any; instructions: Record<string, any>; index?: number; compact?: boolean
  show?: Record<string, boolean>; onPick?: (id: string) => void
}) {
  const [hover, setHover] = useState<string | null>(null)
  const ids = idsOf(customer)
  const subs = (customer.sub_worktypes || []).map((t: any) => t.sub_worktype)
  const W = compact ? 280 : 320, H = compact ? 168 : 200
  const pos = useMemo(() => {
    const out: Record<string, { x: number; y: number }> = {}
    const n = ids.length
    ids.forEach((id, i) => {
      if (n === 1) return (out[id] = { x: W / 2, y: H / 2 })
      const a = -Math.PI / 2 + (i / n) * Math.PI * 2
      out[id] = { x: W / 2 + Math.cos(a) * (W / 2 - 34), y: H / 2 + Math.sin(a) * (H / 2 - 26) }
    })
    return out
  }, [ids.join(","), W, H])
  const edges = useMemo(() => {
    const out: { a: string; b: string; s: string }[] = []
    ids.forEach((a) => (instructions?.[a]?.related || []).forEach((r: any) => {
      if (a < r.instruction_id && pos[r.instruction_id]) out.push({ a, b: r.instruction_id, s: r.strength })
    }))
    return out.sort((x, y) => ["possible", "likely", "strong"].indexOf(x.s) - ["possible", "likely", "strong"].indexOf(y.s))
  }, [ids.join(","), instructions, pos])
  const subColor = (id: string) => PALETTE[Math.max(0, subs.indexOf(instructions?.[id]?.sub_worktype ?? "")) % PALETTE.length]
  const name = (customer.client_names || [])[0]

  return (
    <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ ...spring, delay: Math.min(index, 12) * 0.04 }}
      className="card group overflow-hidden p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-[15px] font-semibold tracking-[-0.01em]">{name || `Client ${customer.client_number}`}</div>
          <div className="mt-0.5 font-mono text-[11.5px] text-ink-3">
            {customer.client_number} · {customer.instructions} instruction{customer.instructions === 1 ? "" : "s"} · {(customer.client_account_numbers || []).length} account{(customer.client_account_numbers || []).length === 1 ? "" : "s"}
          </div>
        </div>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 w-full overflow-visible">
        {edges.map((e, i) => {
          const st = STRENGTH[e.s] || STRENGTH.possible
          const on = !hover || hover === e.a || hover === e.b
          if (!show[e.s]) return null
          const p = pos[e.a], q = pos[e.b]
          const mx = (p.x + q.x) / 2 + (W / 2 - (p.x + q.x) / 2) * 0.25, my = (p.y + q.y) / 2 + (H / 2 - (p.y + q.y) / 2) * 0.25
          return (
            <motion.path key={e.a + e.b} d={`M${p.x},${p.y} Q${mx},${my} ${q.x},${q.y}`} fill="none" stroke={st.stroke}
              strokeWidth={st.width} strokeDasharray={st.dash} strokeLinecap="round"
              // a dashed link fades in (drawing it would replace its dashes)
              initial={st.dash ? { opacity: 0 } : { pathLength: 0, opacity: 0 }}
              animate={st.dash ? { opacity: on ? 1 : 0.12 } : { pathLength: 1, opacity: on ? 1 : 0.12 }}
              transition={{ pathLength: { duration: 0.9, delay: 0.25 + i * 0.03, ease: [0.22, 1, 0.36, 1] }, opacity: { duration: 0.2 } }} />
          )
        })}
        {ids.map((id, i) => {
          const p = pos[id]
          const on = !hover || hover === id || edges.some((e) => (e.a === hover && e.b === id) || (e.b === hover && e.a === id))
          return (
            <motion.g key={id} style={{ originX: `${p.x}px`, originY: `${p.y}px` }}
              initial={{ scale: 0, opacity: 0 }} animate={{ scale: hover === id ? 1.18 : 1, opacity: on ? 1 : 0.3 }}
              transition={{ type: "spring", bounce: 0.3, duration: 0.5, delay: hover ? 0 : 0.1 + i * 0.035 }}
              onPointerEnter={() => setHover(id)} onPointerLeave={() => setHover(null)}
              onClick={() => onPick?.(id)} className={onPick ? "cursor-pointer" : ""}>
              <circle cx={p.x} cy={p.y} r={compact ? 9 : 11} fill="white" stroke={subColor(id)} strokeWidth={2.5} />
              <circle cx={p.x} cy={p.y} r={compact ? 4 : 5} fill={subColor(id)} />
              {hover === id && (
                <text x={p.x} y={p.y - 17} textAnchor="middle" className="fill-ink font-mono text-[10px]">
                  {instructions?.[id]?.client_account_number || id.slice(0, 8)}
                </text>
              )}
            </motion.g>
          )
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {subs.slice(0, compact ? 3 : 6).map((s: string, i: number) => (
          <span key={s} className="inline-flex items-center gap-1.5 rounded-full bg-ink/[.04] px-2 py-0.5 text-[11.5px] text-ink-2">
            <span className="h-1.5 w-1.5 rounded-full" style={{ background: PALETTE[i % PALETTE.length] }} />
            <span className="max-w-[160px] truncate">{s || "Unknown type"}</span>
          </span>
        ))}
      </div>
    </motion.div>
  )
}

export function MapView({ runs, focus }: { runs: any[]; focus: string | null }) {
  const withMap = runs.filter((r) => r.hasMap)
  const [run, setRun] = useState<string | null>(focus && withMap.some((r) => r.name === focus) ? focus : withMap[0]?.name ?? null)
  const [map, setMap] = useState<any>(null)
  const [q, setQ] = useState("")
  const [show, setShow] = useState({ strong: true, likely: true, possible: true })
  const [pick, setPick] = useState<string | null>(null)
  const [limit, setLimit] = useState(36)
  useEffect(() => {
    if (!run && withMap[0]) setRun(withMap[0].name)
  }, [withMap.length])
  useEffect(() => {
    if (run) get(`map?run=${run}`).then(setMap).catch(() => setMap(null))
  }, [run])

  const customers = useMemo(() => {
    const t = q.trim().toLowerCase()
    return (map?.customers || [])
      .filter((c: any) => !t || [c.client_number, ...(c.client_names || []), ...(c.client_account_numbers || [])].join(" ").toLowerCase().includes(t))
      .sort((a: any, b: any) => b.instructions - a.instructions)
  }, [map, q])
  const sum = map?.summary || {}
  const inst = pick ? map?.instructions?.[pick] : null

  if (!withMap.length)
    return (
      <>
        <PageHead eyebrow="Relationship map" title="Which instructions belong together" />
        <Empty icon={<Network className="h-6 w-6" />} title="No map yet" text="A run writes its relationship map once every case is settled. Start a run and it appears here." />
      </>
    )

  return (
    <div>
      <PageHead eyebrow="Relationship map" title="Which instructions belong together"
        sub="Per customer: the run's instructions, linked when they share a document (strong), arrived close together or match by type, source or subject (likely), or only share the customer (possible). Guidance only: the Audit Trail confirms." />
      <RunPicker id="map" runs={withMap.map((r) => ({ name: r.name, label: runLabel(r.name) }))} value={run} onChange={setRun} />
      <div className="mb-6 flex flex-wrap items-center gap-3">
        <div className="card flex flex-1 items-center gap-6 px-6 py-4 text-[14px]">
          <Stat n={sum.instructions} label="instructions" />
          <Stat n={sum.customers} label="customers" />
          <Stat n={sum.customers_with_several_instructions} label="with several" />
          <span className="h-8 w-px bg-line" />
          {(["strong", "likely", "possible"] as const).map((s) => (
            <button key={s} onClick={() => setShow((v) => ({ ...v, [s]: !v[s] }))}
              className={cx("flex items-center gap-2 rounded-lg px-2 py-1 transition-opacity", !show[s] && "opacity-35")}>
              <svg width="26" height="6"><line x1="1" y1="3" x2="25" y2="3" stroke={STRENGTH[s].stroke} strokeWidth={STRENGTH[s].width} strokeDasharray={STRENGTH[s].dash} strokeLinecap="round" /></svg>
              <span className="tabular font-semibold">{sum.pairs?.[s] ?? 0}</span>
              <span className="text-ink-3">{s}</span>
            </button>
          ))}
        </div>
        <label className="card flex h-[60px] w-72 items-center gap-2 px-4">
          <Search className="h-4 w-4 text-ink-3" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Client, name or account" className="w-full bg-transparent text-[14px] outline-none placeholder:text-ink-3" />
        </label>
      </div>
      <div className="grid grid-cols-3 gap-4">
        {customers.slice(0, limit).map((c: any, i: number) => (
          <CustomerCard key={c.client_number} customer={c} instructions={map.instructions} index={i} show={show} onPick={setPick} />
        ))}
      </div>
      {customers.length > limit && (
        <div className="mt-6 text-center"><button onClick={() => setLimit((l) => l + 36)} className="text-[14px] font-medium text-deep">Show {Math.min(36, customers.length - limit)} more customers</button></div>
      )}
      <Sheet open={!!inst} onClose={() => setPick(null)} title={inst && (
        <div>
          <div className="eyebrow text-deep">Instruction</div>
          <div className="title mt-1 font-mono text-[18px]">{inst.instruction_id}</div>
          <div className="mt-3 flex flex-wrap gap-2">
            <Chip>{inst.client_name || inst.client_number}</Chip>
            <Chip>Account {inst.client_account_number}</Chip>
            <Chip tone="blue">{inst.sub_worktype || "Unknown type"}</Chip>
            {inst.received_date && <Chip>Received {inst.received_date}</Chip>}
            {inst.source && <Chip>{inst.source}</Chip>}
          </div>
          {inst.email_subject && <p className="mt-3 text-[14px] text-ink-2">Subject: {inst.email_subject}</p>}
        </div>
      )}>
        {inst && (inst.related?.length ? (
          <div className="space-y-2">
            {inst.related.map((r: any) => (
              <button key={r.instruction_id} onClick={() => setPick(r.instruction_id)} className="block w-full rounded-2xl bg-canvas p-4 text-left transition-colors hover:bg-sky/8">
                <div className="flex items-center gap-3">
                  <Chip tone={STRENGTH[r.strength]?.tone}>{r.strength}</Chip>
                  <span className="font-mono text-[13px]">{r.client_account_number}</span>
                  <span className="text-[13px] text-ink-2">{r.sub_worktype}</span>
                  <span className="ml-auto font-mono text-[11px] text-ink-3">{r.instruction_id.slice(0, 12)}…</span>
                </div>
                <ul className="mt-2 space-y-0.5 pl-1 text-[13px] text-ink-2">
                  {r.reasons.map((x: string, i: number) => <li key={i}>· {x}</li>)}
                </ul>
              </button>
            ))}
          </div>
        ) : <p className="text-[14px] text-ink-2">No other instruction of this customer in the run.</p>)}
      </Sheet>
    </div>
  )
}

function Stat({ n, label }: { n?: number; label: string }) {
  return <div><span className="tabular text-[20px] font-semibold tracking-[-0.02em]">{n ?? 0}</span> <span className="text-ink-3">{label}</span></div>
}
