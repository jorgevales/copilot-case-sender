"use client"
import { animate, AnimatePresence, motion, useIsPresent, useMotionTemplate, useMotionValue, useMotionValueEvent } from "framer-motion"
import { Maximize2, Minus, Plus, Search, X } from "lucide-react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { runLabel, spring } from "@/lib/api"
import { cx } from "./ui"
import { instructionState, LEGEND, LiveDot, MC_LOOK, McIndex, McState, StatePill } from "./McProgress"

/** The two links a reviewer needs; "same customer only" is left out (every card in a group already shares it). */
// Give each kind of relationship a consistent name and line style.
export const LINKS: Record<string, { label: string; stroke: string; width: number; dash?: string }> = {
  strong: { label: "Same document", stroke: "#8a8780", width: 3 },
  likely: { label: "Related", stroke: "#d6d3cc", width: 2, dash: "7 6" },
}

/** The map's reasons in a few plain words each. */
// Translate the saved relationship clues into words readers can use.
export function plainReasons(reasons: string[] = []): string[] {
  const out: string[] = []
  for (const r of reasons) {
    const m = r.match(/^share (\d+) document/)
    if (m) out.push(+m[1] === 1 ? "Same document" : `${m[1]} same documents`)
    else if (r.startsWith("same email subject")) out.push("Same email subject")
    else if (r.startsWith("received ")) out.push("Arrived " + r.replace(/^received /, "").replace(/ \(.*\)$/, ""))
    else if (r.startsWith("same Sub Worktype")) out.push("Same type")
    else if (r.startsWith("same Source")) out.push(`Same source (${r.split(": ")[1] || ""})`)
  }
  return out
}

export function LinkSample({ s, w = 28 }: { s: string; w?: number }) {
  const l = LINKS[s]
  return <svg width={w} height="8" className="shrink-0"><line x1="2" y1="4" x2={w - 2} y2="4" stroke={l.stroke} strokeWidth={l.width} strokeDasharray={l.dash} strokeLinecap="round" /></svg>
}

/** Which state wins when a lane holds instructions of more than one bundle: what is happening now comes first. */
const URGENCY: McState[] = ["reviewing", "queued", "uncertain", "unfinished", "fail", "review", "pass", "unsent", "held"]

/** A lane (one customer's Sub Worktype = one Mission Control bundle): its state and the bundle it is. */
// Summarise the review state of the cases shown in one lane.
export function laneState(ids: string[], ix: McIndex | null, inst: Record<string, any>): { state: McState; b?: any } {
  let best: { state: McState; b?: any } = { state: "held" }
  for (const id of ids) {
    const e = ix?.byIid[id]
    const s: McState = e ? e.state : instructionState(ix, id, inst[id]?.status)
    if (URGENCY.indexOf(s) < URGENCY.indexOf(best.state)) best = { state: s, b: e?.b }
  }
  return best
}

export function when(text?: string) {
  const m = text?.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})\s*(\d{1,2}:\d{2})?\s*([AaPp][Mm])?/)
  if (!m) return text || ""
  let time = m[4]
  if (time && m[5]) {                                       // "2:05 PM" -> "14:05"
    const [h, mm] = time.split(":").map(Number)
    time = `${(h % 12) + (/p/i.test(m[5]) ? 12 : 0)}:${String(mm).padStart(2, "0")}`
  }
  return `${+m[1]} ${"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[+m[2] - 1]}${time ? `, ${time}` : ""}`
}

const CW = 208, CH = 58, LP = 12, LW = CW + LP * 2, LHEAD = 62, GX = 56, GY = 10, GT = 30, PAD = 24, HEAD = 66, GAP = 96, MAXW = 2800
const PANEL = 392                                           // the instruction panel's width + its margin

// Work out where to place customers and instructions in the larger map.
function layout(customers: any[]) {
  const clusters: any[] = [], cards: Record<string, any> = {}, lanes: any[] = []
  let x = 0, y = 0, rowH = 0, width = 0
  for (const c of customers) {
    // each lane keeps its arrival groups: cards that came in together sit close, a wider gap between groups
    const cols = (c.sub_worktypes || []).map((t: any) => ({ sub: t.sub_worktype, groups: (t.time_clusters || []).map((k: any) => k.instructions || []).filter((g: string[]) => g.length) }))
    const laneH = (col: any) => LHEAD + col.groups.reduce((h: number, g: string[], i: number) => h + g.length * CH + (g.length - 1) * GY + (i ? GT : 0), 0) + LP
    const inner = Math.max(...cols.map(laneH), LHEAD + CH + LP)
    const w = PAD * 2 + cols.length * LW + (cols.length - 1) * GX
    const h = HEAD + inner + PAD
    if (x > 0 && x + w > MAXW) { x = 0; y += rowH + GAP; rowH = 0 }
    cols.forEach((col: any, j: number) => {
      const lx = x + PAD + j * (LW + GX), ly = y + HEAD
      let cy = ly + LHEAD
      const ids: string[] = []
      col.groups.forEach((g: string[], gi: number) => {
        if (gi) cy += GT - GY
        g.forEach((id) => { cards[id] = { id, x: lx + LP, y: cy, customer: c.client_number, lane: `${c.client_number}|${j}` }; ids.push(id); cy += CH + GY })
      })
      lanes.push({ key: `${c.client_number}|${j}`, customer: c.client_number, sub: col.sub, x: lx, y: ly, w: LW, h: laneH(col), ids })
    })
    clusters.push({ c, x, y, w, h })
    width = Math.max(width, x + w)
    x += w + GAP
    rowH = Math.max(rowH, h)
  }
  return { clusters, cards, lanes, width, height: y + rowH }
}

function linkPath(a: any, b: any) {
  if (a.x === b.x) {                                      // same lane: a loop out to the right
    const bend = CW + 30 + Math.abs(b.y - a.y) * 0.1
    return `M${a.x + CW},${a.y + CH / 2} C${a.x + bend},${a.y + CH / 2} ${b.x + bend},${b.y + CH / 2} ${b.x + CW},${b.y + CH / 2}`
  }
  const [l, r] = a.x < b.x ? [a, b] : [b, a]
  const mx = (l.x + CW + r.x) / 2
  return `M${l.x + CW},${l.y + CH / 2} C${mx},${l.y + CH / 2} ${mx},${r.y + CH / 2} ${r.x},${r.y + CH / 2}`
}

export type MapFocus = { customer?: string; id?: string; gid?: string }

// Let the user explore the map with search, zoom and navigation to related items.
export function MapExplorer({ map, run, focus, mc, onClose }: { map: any; run?: string | null; focus?: MapFocus | null; mc?: McIndex | null; onClose: () => void }) {
  const present = useIsPresent()                      // while it closes, clicks already reach the page under it
  const inst = map?.instructions || {}
  const customers = useMemo(() => [...(map?.customers || [])].filter((c) => c.instructions > 1).sort((a, b) => b.instructions - a.instructions), [map])
  const singles = (map?.customers || []).length - customers.length
  const L = useMemo(() => layout(customers), [customers])
  const links = useMemo(() => {
    const out: { a: string; b: string; s: string }[] = []
    for (const a of Object.keys(L.cards))
      for (const r of inst[a]?.related || [])
        if (a < r.instruction_id && L.cards[r.instruction_id] && LINKS[r.strength]) out.push({ a, b: r.instruction_id, s: r.strength })
    return out.sort((p, q) => (p.s === "strong" ? 1 : 0) - (q.s === "strong" ? 1 : 0))
  }, [L, inst])
  const lanes = useMemo(() => L.lanes.map((l: any) => ({ ...l, ...laneState(l.ids, mc ?? null, inst) })), [L, mc, inst])
  const live = lanes.filter((l: any) => l.state === "reviewing")
  const nameOf = (cust: string) => customers.find((c) => c.client_number === cust)?.client_names?.[0] || `Client ${cust}`

  const view = useRef<HTMLDivElement>(null)
  const x = useMotionValue(0), y = useMotionValue(0), k = useMotionValue(1)
  const transform = useMotionTemplate`translate(${x}px, ${y}px) scale(${k})`
  const [zoom, setZoom] = useState(100)
  useMotionValueEvent(k, "change", (v) => setZoom(Math.round(v * 100)))
  const [sel, setSel] = useState<string | null>(focus?.id ?? null)
  const selRef = useRef(sel)
  selRef.current = sel
  const [hover, setHover] = useState<string | null>(null)
  const [flash, setFlash] = useState<{ key: string; n: number } | null>(null)
  const [q, setQ] = useState("")
  const [touched, setTouched] = useState(false)
  const [reduce] = useState(() => typeof window !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches)
  const fly = useMemo(() => (reduce ? { duration: 0 } : { type: "spring" as const, bounce: 0, duration: 0.7 }), [reduce])

  /** Moves the camera so the box fills the free area (the part not under the panel). */
  const flyTo = useCallback((r?: { x: number; y: number; w: number; h: number }, max = 1.25, panel = !!selRef.current) => {
    const el = view.current
    if (!el || !r) return
    const vw = el.clientWidth - (panel ? PANEL : 0), vh = el.clientHeight
    const nk = Math.max(0.15, Math.min(max, (vw - 120) / r.w, (vh - 220) / r.h))
    animate(k, nk, fly)
    animate(x, vw / 2 - (r.x + r.w / 2) * nk, fly)
    animate(y, vh / 2 + 30 - (r.y + r.h / 2) * nk, fly)
  }, [fly, k, x, y])
  const fitAll = useCallback(() => flyTo({ x: 0, y: 0, w: L.width || 1, h: L.height || 1 }, 1), [L, flyTo])
  const clusterOf = useCallback((cust?: string) => L.clusters.find((c: any) => c.c.client_number === cust), [L])
  const laneOfBundle = useCallback((gid?: string) => {
    const b = mc?.bundles.find((x) => x.gid === gid)
    return b ? lanes.find((l: any) => l.ids.some((id: string) => b.instructions.includes(id))) : undefined
  }, [mc, lanes])
  const showLane = useCallback((lane: any) => {
    if (!lane) return
    setSel(null)
    flyTo(clusterOf(lane.customer), 1.25, false)
    setFlash((f) => ({ key: lane.key, n: (f?.n || 0) + 1 }))
  }, [flyTo, clusterOf])

  useEffect(() => {                                     // open where it was opened from: a bundle, a customer, else everything
    const t = setTimeout(() => {
      const lane = focus?.gid ? laneOfBundle(focus.gid) : undefined
      if (lane) return showLane(lane)
      const c = clusterOf(focus?.customer ?? (focus?.id ? inst[focus.id]?.client_number : undefined))
      c ? flyTo(c) : fitAll()
    }, 30)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [L])

  const zoomBy = useCallback((f: number, cx_?: number, cy_?: number) => {
    const el = view.current
    if (!el) return
    const px = cx_ ?? el.clientWidth / 2, py = cy_ ?? el.clientHeight / 2
    const nk = Math.min(2.5, Math.max(0.15, k.get() * f))
    const r = nk / k.get()
    if (cx_ === undefined) {
      animate(k, nk, fly); animate(x, px - (px - x.get()) * r, fly); animate(y, py - (py - y.get()) * r, fly)
    } else {
      x.stop(); y.stop(); k.stop()
      k.set(nk); x.set(px - (px - x.get()) * r); y.set(py - (py - y.get()) * r)
    }
  }, [fly, k, x, y])

  // wheel = zoom around the pointer (1:1, no easing); needs a non-passive listener to keep the page still
  useEffect(() => {
    const el = view.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      setTouched(true)
      const b = el.getBoundingClientRect()
      zoomBy(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0016)), e.clientX - b.left, e.clientY - b.top)
    }
    el.addEventListener("wheel", onWheel, { passive: false })
    return () => el.removeEventListener("wheel", onWheel)
  }, [zoomBy])

  /** Brings a card into the free area if it is hidden (under the panel or off screen); otherwise the map stays still. */
  const reveal = useCallback((id: string, always = false) => {
    const c = L.cards[id], el = view.current
    if (!c || !el) return
    const kk = always ? Math.max(k.get(), 0.8) : k.get()
    const sx = x.get() + c.x * k.get(), sy = y.get() + c.y * k.get()
    const free = el.clientWidth - PANEL
    if (!always && sx > 40 && sx + CW * kk < free - 20 && sy > 90 && sy + CH * kk < el.clientHeight - 20) return
    animate(k, kk, fly)
    animate(x, free / 2 - (c.x + CW / 2) * kk, fly)
    animate(y, el.clientHeight / 2 - (c.y + CH / 2) * kk, fly)
  }, [L, fly, k, x, y])

  // drag = move the map with the pointer; let go and it glides on with the hand's speed
  const drag = useRef<{ card: string | null; sx: number; sy: number; ox: number; oy: number; moved: boolean; hist: { t: number; x: number; y: number }[] } | null>(null)
  const onDown = (e: React.PointerEvent) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest("[data-ui]")) return
    x.stop(); y.stop(); k.stop()
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    drag.current = { card: (e.target as HTMLElement).closest("[data-card]")?.getAttribute("data-card") ?? null, sx: e.clientX, sy: e.clientY, ox: x.get(), oy: y.get(), moved: false, hist: [{ t: performance.now(), x: e.clientX, y: e.clientY }] }
  }
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d) return
    const dx = e.clientX - d.sx, dy = e.clientY - d.sy
    if (!d.moved && Math.hypot(dx, dy) < 5) return
    if (!d.moved) setHover(null)                           // no hover highlight while the map moves
    d.moved = true
    setTouched(true)
    x.set(d.ox + dx); y.set(d.oy + dy)
    d.hist.push({ t: performance.now(), x: e.clientX, y: e.clientY })
    if (d.hist.length > 6) d.hist.shift()
  }
  const onUp = () => {
    const d = drag.current
    drag.current = null
    if (!d) return
    if (!d.moved) {
      setSel(d.card)                                  // the card under the press (the capture hides it on release)
      if (d.card) requestAnimationFrame(() => reveal(d.card!))
      return
    }
    const a = d.hist[0], b = d.hist[d.hist.length - 1], dt = Math.max(1, b.t - a.t)
    if (reduce || performance.now() - b.t > 80) return
    animate(x, x.get(), { type: "inertia", velocity: ((b.x - a.x) / dt) * 1000, power: 0.35, timeConstant: 320 })
    animate(y, y.get(), { type: "inertia", velocity: ((b.y - a.y) / dt) * 1000, power: 0.35, timeConstant: 320 })
  }

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT") return
      if (e.key === "Escape") (selRef.current ? setSel(null) : onClose())
      if (e.key === "+" || e.key === "=") zoomBy(1.25)
      if (e.key === "-") zoomBy(0.8)
      if (e.key === "0") fitAll()
    }
    addEventListener("keydown", key)
    return () => removeEventListener("keydown", key)
  }, [onClose, zoomBy, fitAll])

  const pick = (id: string) => {
    setSel(id)
    reveal(id, true)
  }

  // hovering only highlights a card that has links (so moving across the map never makes it flicker)
  const hoverId = hover && links.some((l) => l.a === hover || l.b === hover) ? hover : null
  const focusId = sel ?? hoverId
  const near = useMemo(() => {
    if (!focusId) return null
    const s = new Set([focusId])
    links.forEach((l) => { if (l.a === focusId) s.add(l.b); if (l.b === focusId) s.add(l.a) })
    return s
  }, [focusId, links])
  const t = q.trim().toLowerCase()
  const results = t ? customers.filter((c) => [c.client_number, ...(c.client_names || []), ...(c.client_account_numbers || [])].join(" ").toLowerCase().includes(t)).slice(0, 7) : []
  const s = sel ? inst[sel] : null
  const sState = sel ? instructionState(mc ?? null, sel, s?.status) : "unsent"
  const sBundle = sel ? mc?.byIid[sel]?.b : undefined
  const related = (s?.related || []).filter((r: any) => LINKS[r.strength])
  const goTo = (cust: string) => { setQ(""); setSel(null); flyTo(clusterOf(cust), 1.25, false) }

  // on the page itself (not inside the main area), so it covers the sidebar too
  return createPortal(
    <motion.div className="fixed inset-0 z-50 overflow-hidden bg-canvas" style={{ pointerEvents: present ? "auto" : "none" }} role="dialog" aria-modal aria-label="Documents map"
      initial={{ opacity: 0, scale: 0.985 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0, scale: 0.985 }} transition={spring}>
      <div className="aura" />
      <div ref={view} className="absolute inset-0 cursor-grab touch-none select-none active:cursor-grabbing"
        onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={() => (drag.current = null)}>
        <motion.div className="absolute top-0 left-0 origin-top-left" style={{ transform, width: L.width, height: L.height }}>
          {L.clusters.map((cl: any) => (
            <div key={cl.c.client_number} className="absolute rounded-[30px] bg-surface/75 shadow-[0_0_0_1px_rgb(255_255_255/.07),0_10px_40px_-24px_rgb(0_0_0/.25)]" style={{ left: cl.x, top: cl.y, width: cl.w, height: cl.h }}>
              <div className="px-[24px] pt-[18px]">
                <div className="truncate text-[19px] font-semibold tracking-[-0.018em]">{cl.c.client_names?.[0] || `Client ${cl.c.client_number}`}</div>
                <div className="font-mono text-[11px] text-ink-3">{cl.c.client_number}</div>
              </div>
            </div>
          ))}
          {lanes.map((l: any) => {
            const look = MC_LOOK[l.state as McState]
            return (
              <div key={l.key + (flash && flash.key === l.key ? `-${flash.n}` : "")}
                className={cx("absolute rounded-[20px]", l.state === "reviewing" && "mc-live", flash?.key === l.key && "flash")}
                style={{ left: l.x, top: l.y, width: l.w, height: l.h, background: look.tint }}>
                <div className="px-3 pt-2.5">
                  <div className="truncate text-[13px] font-semibold text-ink" title={l.sub}>{l.sub || "Unknown type"}</div>
                  <StatePill s={l.state} since={l.b?.sentAt} className="mt-1.5" />
                </div>
              </div>
            )
          })}
          <svg className="pointer-events-none absolute top-0 left-0 overflow-visible" width={L.width} height={L.height}>
            {links.map((l) => {
              const st = LINKS[l.s]
              const on = !focusId || l.a === focusId || l.b === focusId
              return <path key={l.a + l.b} d={linkPath(L.cards[l.a], L.cards[l.b])} fill="none" stroke={st.stroke} strokeWidth={on && focusId ? st.width + 1 : st.width}
                strokeDasharray={st.dash} strokeLinecap="round" style={{ opacity: on ? 1 : 0.1, transition: "opacity .2s, stroke-width .2s" }} />
            })}
          </svg>
          {Object.values(L.cards).map((c: any) => {
            const i = inst[c.id] || {}
            const dim = near && !near.has(c.id)
            const st = instructionState(mc ?? null, c.id, i.status)
            const verdict = st === "pass" || st === "review" || st === "fail"
            return (
              <div key={c.id} data-card={c.id} onPointerEnter={() => !drag.current && setHover(c.id)} onPointerLeave={() => setHover((h) => (h === c.id ? null : h))}
                className={cx("absolute flex cursor-pointer items-center gap-3 rounded-2xl bg-surface px-3.5 transition-[opacity,box-shadow] duration-200",
                  sel === c.id ? "shadow-[0_0_0_2.5px_#d6d3cc,0_12px_30px_-10px_rgb(214_211_204/.45)]" : "shadow-[0_1px_2px_rgb(0_0_0/.06),0_0_0_1px_rgb(255_255_255/.1)] hover:shadow-[0_0_0_1.5px_rgb(214_211_204/.7),0_8px_20px_-8px_rgb(214_211_204/.3)]",
                  st === "held" && "bg-surface/60 shadow-[0_0_0_1px_rgb(255_255_255/.12)]",
                  dim && "opacity-30")}
                style={{ left: c.x, top: c.y, width: CW, height: CH }}>
                <div className="min-w-0 flex-1">
                  <div className={cx("truncate font-mono text-[14px] font-medium", st === "held" && "text-ink-3")}>{i.client_account_number || c.id.slice(0, 8)}</div>
                  <div className="truncate text-[12px] text-ink-3">{st === "held" ? "Held · not sent" : when(i.received_date)}</div>
                </div>
                {verdict && <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: MC_LOOK[st].color }} title={MC_LOOK[st].label} />}
              </div>
            )
          })}
        </motion.div>
      </div>

      {/* top bar */}
      <div data-ui className="glass absolute top-5 left-5 right-5 flex h-14 bg-surface/[.88] items-center gap-5 rounded-2xl px-5 shadow-[var(--float)]">
        <div className="min-w-0 shrink-0">
          <span className="text-[15px] font-semibold">Documents map</span>
          {run && <span className="ml-2 text-[13px] text-ink-3">{runLabel(run)}</span>}
        </div>
        <div className="flex items-center gap-5 text-[13px] text-ink-2">
          {Object.entries(LINKS).map(([key, l]) => <span key={key} className="flex items-center gap-2 whitespace-nowrap"><LinkSample s={key} />{l.label}</span>)}
        </div>
        {live.length > 0 && (
          <motion.button initial={{ opacity: 0, scale: 0.96 }} animate={{ opacity: 1, scale: 1 }} transition={spring} whileTap={{ scale: 0.97 }}
            onClick={() => showLane(live[0])}
            className="mc-live relative flex h-9 min-w-0 items-center gap-2 rounded-xl bg-sky/[.12] px-3 text-[13px] font-semibold text-deep">
            <LiveDot color={MC_LOOK.reviewing.color} live />
            <span className="truncate">In Mission Control: {nameOf(live[0].customer)} · {live[0].sub}</span>
          </motion.button>
        )}
        <div className="relative ml-auto w-72 shrink-0">
          <label className="flex h-9 items-center gap-2 rounded-xl bg-surface/80 px-3 ring-1 ring-line focus-within:ring-2 focus-within:ring-sky">
            <Search className="h-4 w-4 text-ink-3" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a customer or account" className="w-full bg-transparent text-[13px] outline-none"
              onKeyDown={(e) => {
                if (e.key === "Enter" && results[0]) goTo(results[0].client_number)
                if (e.key === "Escape") { setQ(""); (e.target as HTMLInputElement).blur() }
              }} />
          </label>
          <AnimatePresence>
            {results.length > 0 && (
              <motion.div initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.15 }}
                className="absolute top-11 right-0 left-0 overflow-hidden rounded-xl bg-surface p-1 shadow-[var(--float)]">
                {results.map((c) => (
                  <button key={c.client_number} onClick={() => goTo(c.client_number)}
                    className="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-[13px] hover:bg-canvas">
                    <span className="truncate font-medium">{c.client_names?.[0] || c.client_number}</span>
                    <span className="shrink-0 text-ink-3">{c.instructions}</span>
                  </button>
                ))}
              </motion.div>
            )}
            {t && !results.length && (
              <motion.div initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.15 }}
                className="absolute top-11 right-0 left-0 rounded-xl bg-surface px-4 py-3 text-[13px] text-ink-3 shadow-[var(--float)]">No match</motion.div>
            )}
          </AnimatePresence>
        </div>
        <button onClick={onClose} aria-label="Close the map" title="Close (Esc)" className="grid h-9 w-9 shrink-0 place-items-center rounded-xl hover:bg-ink/5"><X className="h-5 w-5" /></button>
      </div>

      {/* what the colours mean */}
      <div data-ui className="glass absolute bottom-6 left-6 flex items-center gap-4 rounded-2xl px-4 py-2.5 text-[12.5px] text-ink-2 shadow-[var(--float)]">
        {LEGEND.map((st) => (
          <span key={st} className="flex items-center gap-1.5 whitespace-nowrap"><LiveDot color={MC_LOOK[st].color} live={st === "reviewing"} />{MC_LOOK[st].label}</span>
        ))}
      </div>

      {/* zoom */}
      <div data-ui className={cx("glass absolute bottom-6 flex items-center gap-1 rounded-2xl p-1.5 shadow-[var(--float)] transition-[right] duration-300", sel ? "right-[404px]" : "right-6")}>
        <ZoomBtn label="Zoom out" onClick={() => zoomBy(0.8)}><Minus className="h-4 w-4" /></ZoomBtn>
        <span className="tabular w-12 text-center text-[12px] text-ink-2">{zoom}%</span>
        <ZoomBtn label="Zoom in" onClick={() => zoomBy(1.25)}><Plus className="h-4 w-4" /></ZoomBtn>
        <span className="mx-1 h-5 w-px bg-line" />
        <ZoomBtn label="Show everything" onClick={fitAll}><Maximize2 className="h-4 w-4" /></ZoomBtn>
      </div>

      <AnimatePresence>
        {!touched && (
          <motion.div data-ui initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0, transition: { delay: 0.8 } }} exit={{ opacity: 0 }}
            className="glass pointer-events-none absolute bottom-20 left-6 rounded-xl px-4 py-2.5 text-[13px] text-ink-2 shadow-[var(--float)]">
            Drag to move · scroll to zoom · click an instruction
          </motion.div>
        )}
      </AnimatePresence>
      {singles > 0 && <div className="pointer-events-none absolute bottom-[82px] left-1/2 -translate-x-1/2 text-[12px] text-ink-3">{singles} customer{singles === 1 ? "" : "s"} with a single instruction not shown</div>}

      {/* the chosen instruction */}
      <AnimatePresence>
        {s && sel && (
          <motion.aside data-ui key="panel" initial={{ x: 420 }} animate={{ x: 0 }} exit={{ x: 420 }} transition={{ type: "spring", bounce: 0, duration: 0.4 }}
            className="absolute top-24 right-5 bottom-5 flex w-[372px] flex-col overflow-hidden rounded-3xl bg-surface shadow-[var(--float)]">
            <div className="border-b border-line p-6">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="truncate text-[13px] text-ink-3">{s.client_name || `Client ${s.client_number}`}</div>
                  <div className="mt-1 font-mono text-[20px] font-medium">{s.client_account_number}</div>
                </div>
                <button onClick={() => setSel(null)} aria-label="Close" className="grid h-8 w-8 shrink-0 place-items-center rounded-lg hover:bg-ink/5"><X className="h-4 w-4" /></button>
              </div>
              <div className="mt-3 text-[14px] font-medium">{s.sub_worktype || "Unknown type"}</div>
              <div className="mt-0.5 text-[13px] text-ink-3">{when(s.received_date)}{s.source ? ` · ${s.source}` : ""}</div>
              <div className={cx("mt-4", sState === "reviewing" && "mc-live relative rounded-full")}>
                <StatePill s={sState} since={sBundle?.sentAt} className="h-7 px-3 text-[12.5px]" />
              </div>
            </div>
            <div className="scroll-thin flex-1 overflow-y-auto p-6">
              <div className="mb-3 text-[13px] font-semibold text-ink-2">{related.length ? "Belongs with" : "Not linked to another instruction"}</div>
              <div className="space-y-2">
                {related.map((r: any) => {
                  const rs = instructionState(mc ?? null, r.instruction_id, r.status)
                  return (
                    <button key={r.instruction_id} onClick={() => pick(r.instruction_id)} className="block w-full rounded-2xl bg-canvas p-3.5 text-left transition-colors hover:bg-sky/10">
                      <div className="flex items-center gap-2.5">
                        <LinkSample s={r.strength} w={22} />
                        <span className="font-mono text-[13px] font-medium">{r.client_account_number}</span>
                        <span className="ml-auto flex min-w-0 items-center gap-1.5">
                          <span className="truncate text-[12px] text-ink-3">{r.sub_worktype}</span>
                          <LiveDot color={MC_LOOK[rs].color} live={rs === "reviewing"} />
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {plainReasons(r.reasons).map((p) => <span key={p} className="rounded-full bg-surface px-2.5 py-0.5 text-[12px] text-ink-2">{p}</span>)}
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>
          </motion.aside>
        )}
      </AnimatePresence>
    </motion.div>,
    document.body,
  )
}

// Provide a consistent control for changing how much of the map is visible.
function ZoomBtn({ children, onClick, label }: { children: React.ReactNode; onClick: () => void; label: string }) {
  return (
    <motion.button whileTap={{ scale: 0.92 }} onClick={onClick} aria-label={label} title={label}
      className="grid h-8 w-8 place-items-center rounded-lg text-ink-2 hover:bg-ink/5 hover:text-ink">{children}</motion.button>
  )
}
