"use client"
import { AnimatePresence, motion, useReducedMotion } from "framer-motion"
import { Maximize2, Network, Search } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { get, runLabel, spring } from "@/lib/api"
import { Button, Count, Empty, PageHead, RunPicker } from "./ui"
import { laneState, LINKS, LinkSample, MapExplorer, MapFocus } from "./MapExplorer"
import { instructionState, LEGEND, LiveDot, MC_LOOK, McIndex, mcIndex, McState, NowCard, StatePill, useMcRun } from "./McProgress"

const W = 320, ROW = 36, RGAP = 6, TOP = 4, DOTS_X = 200, DOTS_W = 104

function rowsOf(c: any) {
  return (c.sub_worktypes || []).map((t: any) => ({ sub: t.sub_worktype, ids: (t.time_clusters || []).flatMap((k: any) => k.instructions || []) }))
}

/** One customer at a glance: a row per Sub Worktype (= one Mission Control bundle, tinted by its state), its
 *  instructions as dots, joined by the two kinds of link.  Click it to open the full map there. */
export function CustomerCard({ customer, instructions, mc, index = 0, onOpen }: {
  customer: any; instructions: Record<string, any>; mc?: McIndex | null; index?: number; onOpen?: (f: MapFocus) => void
}) {
  const [hover, setHover] = useState<string | null>(null)
  const reduce = useReducedMotion()
  const rows = rowsOf(customer)
  const H = TOP * 2 + rows.length * ROW + (rows.length - 1) * RGAP
  const key = rows.map((r: any) => r.ids.join(",")).join("|")
  const pos = useMemo(() => {
    const out: Record<string, { x: number; y: number }> = {}
    rows.forEach((r: any, i: number) => {
      const n = r.ids.length, step = n > 1 ? Math.min(26, DOTS_W / (n - 1)) : 0
      r.ids.forEach((id: string, j: number) => (out[id] = { x: DOTS_X + 12 + j * step, y: TOP + i * (ROW + RGAP) + ROW / 2 }))
    })
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  const edges = useMemo(() => {
    const out: { a: string; b: string; s: string }[] = []
    Object.keys(pos).forEach((a) => (instructions?.[a]?.related || []).forEach((r: any) => {
      if (a < r.instruction_id && pos[r.instruction_id] && LINKS[r.strength]) out.push({ a, b: r.instruction_id, s: r.strength })
    }))
    return out.sort((x, y) => (x.s === "strong" ? 1 : 0) - (y.s === "strong" ? 1 : 0))
  }, [pos, instructions])
  const lanes = rows.map((r: any) => ({ ...r, ...laneState(r.ids, mc ?? null, instructions || {}) }))
  const live = lanes.find((l: any) => l.state === "reviewing")

  return (
    <motion.div layout="position" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ ...spring, delay: Math.min(index, 12) * 0.04 }}
      whileTap={onOpen ? { scale: 0.985 } : undefined} onClick={() => onOpen?.({ customer: customer.client_number })}
      className={`card group relative p-5 ${onOpen ? "cursor-pointer transition-shadow hover:shadow-[var(--float)]" : ""} ${live ? "mc-live" : ""}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-[15px] font-semibold tracking-[-0.01em]">{customer.client_names?.[0] || `Client ${customer.client_number}`}</div>
          <div className="mt-0.5 text-[12.5px] text-ink-3">{customer.instructions} instructions</div>
        </div>
        {live ? <StatePill s="reviewing" /> : onOpen && <Maximize2 className="mt-1 h-4 w-4 shrink-0 text-ink-3 opacity-0 transition-opacity group-hover:opacity-100" />}
      </div>
      <div className="relative mt-3">
        <svg viewBox={`0 0 ${W} ${H}`} className="block w-full overflow-visible">
          {lanes.map((l: any, i: number) => {
            const y = TOP + i * (ROW + RGAP), d = `M${18},${y} H${W - 18} A18,18 0 0 1 ${W},${y + 18} A18,18 0 0 1 ${W - 18},${y + ROW} H18 A18,18 0 0 1 0,${y + 18} A18,18 0 0 1 18,${y} Z`
            return (
              <g key={l.sub + i}>
                <path d={d} fill={MC_LOOK[l.state as McState].tint} />
                {l.state === "reviewing" && (
                  <>
                    <path d={d} fill="none" stroke="#52aee3" strokeOpacity={0.35} strokeWidth={1.5} />
                    <path d={d} fill="none" stroke="#00517f" strokeWidth={2} strokeLinecap="round" pathLength={100} className="mc-comet" />
                  </>
                )}
              </g>
            )
          })}
          {edges.map((e) => {
            const st = LINKS[e.s]
            const on = !hover || hover === e.a || hover === e.b
            const p = pos[e.a], q = pos[e.b]
            const d = p.y === q.y ? `M${p.x},${p.y} Q${(p.x + q.x) / 2},${p.y - 22} ${q.x},${q.y}` : `M${p.x},${p.y} C${p.x + 26},${p.y} ${q.x + 26},${q.y} ${q.x},${q.y}`
            return (
              <motion.path key={e.a + e.b} d={d} fill="none" stroke={st.stroke} strokeWidth={st.width * 0.8} strokeDasharray={st.dash} strokeLinecap="round"
                initial={{ opacity: 0 }} animate={{ opacity: on ? 1 : 0.12 }} transition={{ duration: 0.25 }} />
            )
          })}
          {Object.entries(pos).map(([id, p]) => {
            const st = instructionState(mc ?? null, id, instructions?.[id]?.status)
            const color = MC_LOOK[st].color
            return (
              <g key={id} onPointerEnter={() => setHover(id)} onPointerLeave={() => setHover((h) => (h === id ? null : h))}
                onClick={(ev) => { if (onOpen) { ev.stopPropagation(); onOpen({ id }) } }}>
                {/* the hover area never moves or grows (a growing target under the pointer made it flicker) */}
                <circle cx={p.x} cy={p.y} r={13} fill="transparent" pointerEvents="all" />
                {st === "reviewing" && !reduce && (
                  <circle cx={p.x} cy={p.y} r={8} fill="none" stroke={color} strokeWidth={1.5} pointerEvents="none">
                    <animate attributeName="r" values="8;15" dur="1.6s" repeatCount="indefinite" />
                    <animate attributeName="opacity" values=".55;0" dur="1.6s" repeatCount="indefinite" />
                  </circle>
                )}
                <circle cx={p.x} cy={p.y} r={hover === id ? 9.5 : 8} fill="white" stroke={color} strokeWidth={2.5} strokeDasharray={st === "held" ? "3 2.5" : undefined}
                  pointerEvents="none" style={{ transition: "r .15s" }} />
                {st !== "held" && <circle cx={p.x} cy={p.y} r={3.5} fill={color} pointerEvents="none" />}
              </g>
            )
          })}
        </svg>
        {/* the row names, in HTML so they truncate cleanly */}
        {lanes.map((l: any, i: number) => (
          <div key={l.sub + i} className="pointer-events-none absolute left-0 flex items-center gap-2 pl-3"
            style={{ top: `${((TOP + i * (ROW + RGAP)) / H) * 100}%`, height: `${(ROW / H) * 100}%`, width: `${((DOTS_X - 4) / W) * 100}%` }}>
            <span className="truncate text-[12.5px] font-medium text-ink-2" title={l.sub}>{l.sub || "Unknown type"}</span>
          </div>
        ))}
        <AnimatePresence>
          {hover && pos[hover] && (
            <motion.div key={hover} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.12 }}
              className="pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full rounded-lg bg-ink px-2 py-1 font-mono text-[11px] whitespace-nowrap text-white shadow-[var(--float)]"
              style={{ left: `${(pos[hover].x / W) * 100}%`, top: `calc(${(pos[hover].y / H) * 100}% - 14px)` }}>
              {instructions?.[hover]?.client_account_number || hover.slice(0, 8)}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </motion.div>
  )
}

/** Mission Control in one line: a segment per bundle, coloured by its state. */
export function McStrip({ ix }: { ix: McIndex }) {
  const done = ix.bundles.filter((b) => b.state === "result").length
  if (!ix.bundles.length) return null
  return (
    <div className="flex items-center gap-4">
      <span className="shrink-0 text-[13px] text-ink-2"><span className="font-semibold text-ink"><Count value={done} /></span> of {ix.bundles.length} bundles reviewed</span>
      <div className="flex h-2 flex-1 gap-[3px]">
        {ix.bundles.map((b) => {
          const st: McState = b.state === "result" ? b.result?.kind || "review" : b.state
          return <span key={b.gid} title={`${b.client} · ${b.sub}`} className={`flex-1 rounded-full transition-colors duration-500 ${st === "reviewing" ? "shimmer" : ""}`}
            style={st === "reviewing" ? undefined : { background: st === "unsent" ? "rgb(17 26 74 / .08)" : MC_LOOK[st]?.color || "rgb(17 26 74 / .08)" }} />
        })}
      </div>
    </div>
  )
}

export function MapView({ runs, focus }: { runs: any[]; focus: string | null }) {
  const withMap = runs.filter((r) => r.hasMap)
  const [run, setRun] = useState<string | null>(null)
  const [map, setMap] = useState<any>(null)
  const [q, setQ] = useState("")
  const [open, setOpen] = useState<MapFocus | null>(null)
  useEffect(() => {                                      // the run asked for, else the newest - once the list is known
    if (!run && withMap.length) setRun(focus && withMap.some((r) => r.name === focus) ? focus : withMap[0].name)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [withMap.length, focus])
  useEffect(() => {
    let alive = true                                    // a slow answer for an earlier run never replaces this one
    setMap(null)
    if (run) get(`map?run=${run}`).then((m) => alive && setMap(m)).catch(() => alive && setMap({ customers: [], instructions: {} }))
    return () => { alive = false }
  }, [run])
  const mcData = useMcRun(run)
  const ix = useMemo(() => (mcData ? mcIndex(mcData) : null), [mcData])

  const customers = useMemo(() => {
    const t = q.trim().toLowerCase()
    return (map?.customers || [])
      .filter((c: any) => c.instructions > 1)
      .filter((c: any) => !t || [c.client_number, ...(c.client_names || []), ...(c.client_account_numbers || [])].join(" ").toLowerCase().includes(t))
      .sort((a: any, b: any) => b.instructions - a.instructions)
  }, [map, q])
  const nameOf = (cust: string) => (map?.customers || []).find((c: any) => c.client_number === cust)?.client_names?.[0]

  if (!withMap.length)
    return (
      <>
        <PageHead eyebrow="Documents map" title="How the instructions fit together" />
        <Empty icon={<Network className="h-6 w-6" />} title="No map yet" text="It appears here after a run has finished its cases." />
      </>
    )

  return (
    <div>
      <PageHead eyebrow="Documents map" title="How the instructions fit together"
        right={<Button onClick={() => setOpen({})} disabled={!map}><Maximize2 className="h-4 w-4" /> Open the full map</Button>} />
      <RunPicker id="map" runs={withMap.map((r) => ({ name: r.name, label: runLabel(r.name) }))} value={run} onChange={setRun} />

      {ix && ix.bundles.length > 0 && (
        <div className="card mb-6 space-y-4 p-5">
          <McStrip ix={ix} />
          <AnimatePresence initial={false}>
            {ix.live.map((b) => (
              <motion.div key={b.gid} initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={spring}>
                <NowCard b={b} client={nameOf(b.client)} onMap={() => setOpen({ gid: b.gid })} />
              </motion.div>
            ))}
          </AnimatePresence>
        </div>
      )}

      <div className="mb-6 flex flex-wrap items-center gap-x-5 gap-y-2">
        {Object.entries(LINKS).map(([k, l]) => <span key={k} className="flex items-center gap-2 text-[13px] text-ink-2"><LinkSample s={k} />{l.label}</span>)}
        <span className="h-4 w-px bg-line" />
        {LEGEND.map((st) => <span key={st} className="flex items-center gap-1.5 text-[13px] text-ink-2"><LiveDot color={MC_LOOK[st].color} live={st === "reviewing"} />{MC_LOOK[st].label}</span>)}
        <label className="ml-auto flex h-10 w-72 items-center gap-2 rounded-xl bg-white px-3 shadow-[var(--lift)] focus-within:ring-2 focus-within:ring-sky">
          <Search className="h-4 w-4 text-ink-3" />
          <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setQ("")}
            placeholder="Find a customer or account" className="w-full bg-transparent text-[14px] outline-none placeholder:text-ink-3" />
        </label>
      </div>
      {!map ? (
        <div className="grid grid-cols-3 gap-4">{[0, 1, 2].map((i) => <div key={i} className="shimmer h-44 rounded-3xl opacity-40" />)}</div>
      ) : (
        <div className="grid grid-cols-3 items-start gap-4">
          {customers.map((c: any, i: number) => (
            <CustomerCard key={c.client_number} customer={c} instructions={map.instructions} mc={ix} index={i}
              onOpen={(f) => setOpen({ customer: c.client_number, ...f })} />
          ))}
        </div>
      )}
      {map && !customers.length && <p className="text-[14px] text-ink-3">No customer with more than one instruction{q ? " matches" : " in this run"}.</p>}
      <AnimatePresence>
        {open && map && <MapExplorer map={map} run={run} focus={open} mc={ix} onClose={() => setOpen(null)} />}
      </AnimatePresence>
    </div>
  )
}
