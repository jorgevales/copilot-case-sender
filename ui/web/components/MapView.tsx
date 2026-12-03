"use client"
import { AnimatePresence, motion } from "framer-motion"
import { Maximize2, Network, Search } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { get, runLabel, spring } from "@/lib/api"
import { Button, Empty, PageHead, RunPicker } from "./ui"
import { LINKS, LinkSample, MapExplorer } from "./MapExplorer"

const PALETTE = ["#00517f", "#52aee3", "#167e6c", "#6b8cff", "#8fc9f5", "#2f4a8a", "#5fb3a4"]

function idsOf(c: any): string[] {
  return (c.sub_worktypes || []).flatMap((t: any) => (t.time_clusters || []).flatMap((k: any) => k.instructions || []))
}

/** One customer at a glance: its instructions as dots (coloured by type), joined by the two kinds of link.
 *  Click it to open the full map there. */
export function CustomerCard({ customer, instructions, index = 0, compact, onOpen }: {
  customer: any; instructions: Record<string, any>; index?: number; compact?: boolean; onOpen?: (id?: string) => void
}) {
  const [hover, setHover] = useState<string | null>(null)
  const [entered, setEntered] = useState(false)          // the staggered entrance delay only applies once
  useEffect(() => {
    const t = setTimeout(() => setEntered(true), 1200)
    return () => clearTimeout(t)
  }, [])
  const ids = idsOf(customer)
  const subs = (customer.sub_worktypes || []).map((t: any) => t.sub_worktype)
  const W = compact ? 280 : 320, H = compact ? 168 : 190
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
      if (a < r.instruction_id && pos[r.instruction_id] && LINKS[r.strength]) out.push({ a, b: r.instruction_id, s: r.strength })
    }))
    return out.sort((x, y) => (x.s === "strong" ? 1 : 0) - (y.s === "strong" ? 1 : 0))
  }, [ids.join(","), instructions, pos])
  const subColor = (id: string) => PALETTE[Math.max(0, subs.indexOf(instructions?.[id]?.sub_worktype ?? "")) % PALETTE.length]

  return (
    <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ ...spring, delay: Math.min(index, 12) * 0.04 }}
      whileTap={onOpen ? { scale: 0.985 } : undefined} onClick={() => onOpen?.()}
      className={`card group overflow-hidden p-5 ${onOpen ? "cursor-pointer transition-shadow hover:shadow-[var(--float)]" : ""}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-[15px] font-semibold tracking-[-0.01em]">{customer.client_names?.[0] || `Client ${customer.client_number}`}</div>
          <div className="mt-0.5 text-[12.5px] text-ink-3">{customer.instructions} instructions</div>
        </div>
        {onOpen && <Maximize2 className="h-4 w-4 shrink-0 text-ink-3 opacity-0 transition-opacity group-hover:opacity-100" />}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 w-full overflow-visible">
        {edges.map((e, i) => {
          const st = LINKS[e.s]
          const on = !hover || hover === e.a || hover === e.b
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
            // the hover area never moves or grows (a growing target under the pointer made it flicker); only the dot scales
            <motion.g key={id} initial={{ opacity: 0 }} animate={{ opacity: on ? 1 : 0.3 }}
              transition={{ duration: 0.2, delay: entered ? 0 : 0.1 + i * 0.035 }}
              onPointerEnter={() => setHover(id)} onPointerLeave={() => setHover((h) => (h === id ? null : h))}
              onClick={(ev) => { if (onOpen) { ev.stopPropagation(); onOpen(id) } }}>
              <circle cx={p.x} cy={p.y} r={compact ? 15 : 17} fill="transparent" pointerEvents="all" />
              <motion.g style={{ originX: 0.5, originY: 0.5 }} pointerEvents="none"
                initial={{ scale: 0 }} animate={{ scale: hover === id ? 1.18 : 1 }}
                transition={{ type: "spring", bounce: 0.3, duration: 0.45, delay: entered ? 0 : 0.1 + i * 0.035 }}>
                <circle cx={p.x} cy={p.y} r={compact ? 9 : 11} fill="white" stroke={subColor(id)} strokeWidth={2.5} />
                <circle cx={p.x} cy={p.y} r={compact ? 4 : 5} fill={subColor(id)} />
              </motion.g>
              {hover === id && (
                <text x={p.x} y={p.y - 19} textAnchor="middle" pointerEvents="none" className="fill-ink font-mono text-[10px]">
                  {instructions?.[id]?.client_account_number || id.slice(0, 8)}
                </text>
              )}
            </motion.g>
          )
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {subs.slice(0, compact ? 3 : 5).map((s: string, i: number) => (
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
  const [open, setOpen] = useState<{ customer?: string; id?: string } | null>(null)
  useEffect(() => {
    if (!run && withMap[0]) setRun(withMap[0].name)
  }, [withMap.length])
  useEffect(() => {
    if (run) get(`map?run=${run}`).then(setMap).catch(() => setMap(null))
  }, [run])

  const customers = useMemo(() => {
    const t = q.trim().toLowerCase()
    return (map?.customers || [])
      .filter((c: any) => c.instructions > 1)
      .filter((c: any) => !t || [c.client_number, ...(c.client_names || []), ...(c.client_account_numbers || [])].join(" ").toLowerCase().includes(t))
      .sort((a: any, b: any) => b.instructions - a.instructions)
  }, [map, q])

  if (!withMap.length)
    return (
      <>
        <PageHead eyebrow="Relationship map" title="Which instructions belong together" />
        <Empty icon={<Network className="h-6 w-6" />} title="No map yet" text="It appears here after a run has finished its cases." />
      </>
    )

  return (
    <div>
      <PageHead eyebrow="Relationship map" title="Which instructions belong together"
        right={<Button onClick={() => setOpen({})} disabled={!map}><Maximize2 className="h-4 w-4" /> Open the full map</Button>} />
      <RunPicker id="map" runs={withMap.map((r) => ({ name: r.name, label: runLabel(r.name) }))} value={run} onChange={setRun} />
      <div className="mb-6 flex items-center gap-6">
        {Object.entries(LINKS).map(([k, l]) => <span key={k} className="flex items-center gap-2 text-[14px] text-ink-2"><LinkSample s={k} />{l.label}</span>)}
        <label className="ml-auto flex h-10 w-72 items-center gap-2 rounded-xl bg-white px-3 shadow-[var(--lift)]">
          <Search className="h-4 w-4 text-ink-3" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a customer or account" className="w-full bg-transparent text-[14px] outline-none placeholder:text-ink-3" />
        </label>
      </div>
      <div className="grid grid-cols-3 gap-4">
        {customers.map((c: any, i: number) => (
          <CustomerCard key={c.client_number} customer={c} instructions={map.instructions} index={i}
            onOpen={(id) => setOpen({ customer: c.client_number, id })} />
        ))}
      </div>
      {map && !customers.length && <p className="text-[14px] text-ink-3">No customer with more than one instruction{q ? " matches" : " in this run"}.</p>}
      <AnimatePresence>
        {open && map && <MapExplorer map={map} run={run} focus={open} onClose={() => setOpen(null)} />}
      </AnimatePresence>
    </div>
  )
}
