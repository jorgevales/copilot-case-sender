"use client"
import { animate, AnimatePresence, motion, useMotionTemplate, useMotionValue, useMotionValueEvent } from "framer-motion"
import { Maximize2, Minus, Plus, Search, X } from "lucide-react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { runLabel, spring } from "@/lib/api"
import { cx } from "./ui"

/** The two links a reviewer needs; "same customer only" is left out (every card in a group already shares it). */
export const LINKS: Record<string, { label: string; stroke: string; width: number; dash?: string }> = {
  strong: { label: "Same document", stroke: "#00517f", width: 3 },
  likely: { label: "Related", stroke: "#52aee3", width: 2, dash: "7 6" },
}

/** The map's reasons in a few plain words each. */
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

const CW = 200, CH = 64, GX = 56, GY = 22, PAD = 26, HEAD = 58, COLHEAD = 28, GAP = 90, MAXW = 2700

function when(text?: string) {
  const m = text?.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})\s*(\d{1,2}:\d{2})?/)
  if (!m) return text || ""
  return `${+m[1]} ${"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[+m[2] - 1]}${m[4] ? `, ${m[4]}` : ""}`
}

function layout(customers: any[]) {
  const clusters: any[] = [], cards: Record<string, any> = {}
  let x = 0, y = 0, rowH = 0, width = 0
  for (const c of customers) {
    const cols = (c.sub_worktypes || []).map((t: any) => ({ sub: t.sub_worktype, ids: (t.time_clusters || []).flatMap((k: any) => k.instructions || []) }))
    const rows = Math.max(1, ...cols.map((k: any) => k.ids.length))
    const w = PAD * 2 + cols.length * CW + (cols.length - 1) * GX
    const h = HEAD + COLHEAD + rows * CH + (rows - 1) * GY + PAD
    if (x > 0 && x + w > MAXW) { x = 0; y += rowH + GAP; rowH = 0 }
    const heads = cols.map((k: any, j: number) => ({ sub: k.sub, x: x + PAD + j * (CW + GX), y: y + HEAD }))
    cols.forEach((k: any, j: number) => k.ids.forEach((id: string, r: number) => {
      cards[id] = { id, x: x + PAD + j * (CW + GX), y: y + HEAD + COLHEAD + r * (CH + GY), customer: c.client_number }
    }))
    clusters.push({ c, x, y, w, h, heads })
    width = Math.max(width, x + w)
    x += w + GAP
    rowH = Math.max(rowH, h)
  }
  return { clusters, cards, width, height: y + rowH }
}

function linkPath(a: any, b: any) {
  if (a.x === b.x) {                                      // same column: a loop out to the right
    const bend = CW + 34 + Math.abs(b.y - a.y) * 0.12
    return `M${a.x + CW},${a.y + CH / 2} C${a.x + bend},${a.y + CH / 2} ${b.x + bend},${b.y + CH / 2} ${b.x + CW},${b.y + CH / 2}`
  }
  const [l, r] = a.x < b.x ? [a, b] : [b, a]
  const mx = (l.x + CW + r.x) / 2
  return `M${l.x + CW},${l.y + CH / 2} C${mx},${l.y + CH / 2} ${mx},${r.y + CH / 2} ${r.x},${r.y + CH / 2}`
}

export function MapExplorer({ map, run, focus, onClose }: { map: any; run?: string | null; focus?: { customer?: string; id?: string } | null; onClose: () => void }) {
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

  const view = useRef<HTMLDivElement>(null)
  const x = useMotionValue(0), y = useMotionValue(0), k = useMotionValue(1)
  const transform = useMotionTemplate`translate(${x}px, ${y}px) scale(${k})`
  const [zoom, setZoom] = useState(100)
  useMotionValueEvent(k, "change", (v) => setZoom(Math.round(v * 100)))
  const [sel, setSel] = useState<string | null>(focus?.id ?? null)
  const [hover, setHover] = useState<string | null>(null)
  const [q, setQ] = useState("")
  const [touched, setTouched] = useState(false)
  const reduce = typeof window !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches
  const fly = reduce ? { duration: 0 } : { type: "spring" as const, bounce: 0, duration: 0.7 }

  const flyTo = useCallback((r: { x: number; y: number; w: number; h: number }, max = 1.25) => {
    const el = view.current
    if (!el) return
    const vw = el.clientWidth - (sel ? 380 : 0), vh = el.clientHeight
    const nk = Math.min(max, (vw - 120) / r.w, (vh - 200) / r.h)
    animate(k, nk, fly)
    animate(x, vw / 2 - (r.x + r.w / 2) * nk, fly)
    animate(y, vh / 2 + 30 - (r.y + r.h / 2) * nk, fly)
  }, [sel, fly])
  const fitAll = useCallback(() => flyTo({ x: 0, y: 0, w: L.width || 1, h: L.height || 1 }, 1), [L, flyTo])
  const clusterOf = (cust?: string) => L.clusters.find((c: any) => c.c.client_number === cust)

  useEffect(() => {                                     // open on the customer it was opened from, else everything
    const c = clusterOf(focus?.customer ?? (focus?.id ? inst[focus.id]?.client_number : undefined))
    const t = setTimeout(() => (c ? flyTo(c) : fitAll()), 30)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [L])

  const zoomBy = (f: number, cx_?: number, cy_?: number) => {
    const el = view.current!
    const px = cx_ ?? el.clientWidth / 2, py = cy_ ?? el.clientHeight / 2
    const nk = Math.min(2.5, Math.max(0.15, k.get() * f))
    const r = nk / k.get()
    if (cx_ === undefined) {
      animate(k, nk, fly); animate(x, px - (px - x.get()) * r, fly); animate(y, py - (py - y.get()) * r, fly)
    } else {
      k.set(nk); x.set(px - (px - x.get()) * r); y.set(py - (py - y.get()) * r)
    }
  }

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
  })

  // drag = move the map with the pointer; let go and it glides on with the hand's speed
  const drag = useRef<{ card: string | null; sx: number; sy: number; ox: number; oy: number; moved: boolean; hist: { t: number; x: number; y: number }[] } | null>(null)
  const onDown = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("[data-ui]")) return
    x.stop(); y.stop(); k.stop()
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    drag.current = { card: (e.target as HTMLElement).closest("[data-card]")?.getAttribute("data-card") ?? null, sx: e.clientX, sy: e.clientY, ox: x.get(), oy: y.get(), moved: false, hist: [{ t: performance.now(), x: e.clientX, y: e.clientY }] }
  }
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d) return
    const dx = e.clientX - d.sx, dy = e.clientY - d.sy
    if (!d.moved && Math.hypot(dx, dy) < 4) return
    d.moved = true
    setTouched(true)
    x.set(d.ox + dx); y.set(d.oy + dy)
    d.hist.push({ t: performance.now(), x: e.clientX, y: e.clientY })
    if (d.hist.length > 6) d.hist.shift()
  }
  const onUp = (e: React.PointerEvent) => {
    const d = drag.current
    drag.current = null
    if (!d) return
    if (!d.moved) {
      setSel(d.card)                                  // the card under the press (the capture hides it on release)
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
      if (e.key === "Escape") (sel ? setSel(null) : onClose())
      if (e.key === "+" || e.key === "=") zoomBy(1.25)
      if (e.key === "-") zoomBy(0.8)
      if (e.key === "0") fitAll()
    }
    addEventListener("keydown", key)
    return () => removeEventListener("keydown", key)
  })

  const pick = (id: string) => {
    setSel(id)
    const c = L.cards[id]
    if (c) {
      const el = view.current!
      const kk = Math.max(k.get(), 0.8)
      animate(k, kk, fly)
      animate(x, (el.clientWidth - 380) / 2 - (c.x + CW / 2) * kk, fly)
      animate(y, el.clientHeight / 2 - (c.y + CH / 2) * kk, fly)
    }
  }

  const focusId = sel ?? hover
  const near = useMemo(() => {
    if (!focusId) return null
    const s = new Set([focusId])
    links.forEach((l) => { if (l.a === focusId) s.add(l.b); if (l.b === focusId) s.add(l.a) })
    return s
  }, [focusId, links])
  const results = q.trim() ? customers.filter((c) => [c.client_number, ...(c.client_names || []), ...(c.client_account_numbers || [])].join(" ").toLowerCase().includes(q.trim().toLowerCase())).slice(0, 7) : []
  const s = sel ? inst[sel] : null
  const related = (s?.related || []).filter((r: any) => LINKS[r.strength])

  // on the page itself (not inside the main area), so it covers the sidebar too
  return createPortal(
    <motion.div className="fixed inset-0 z-50 overflow-hidden bg-canvas"
      initial={{ opacity: 0, scale: 0.985, filter: "blur(8px)" }} animate={{ opacity: 1, scale: 1, filter: "blur(0px)", transitionEnd: { filter: "none" } }}
      exit={{ opacity: 0, scale: 0.985, filter: "blur(8px)" }} transition={spring}>
      <div className="aura" />
      <div ref={view} className="absolute inset-0 cursor-grab touch-none select-none active:cursor-grabbing"
        onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={() => (drag.current = null)}>
        <motion.div className="absolute top-0 left-0 origin-top-left" style={{ transform, width: L.width, height: L.height }}>
          {L.clusters.map((cl: any) => (
            <div key={cl.c.client_number} className="absolute rounded-[28px] bg-white/70 shadow-[0_0_0_1px_rgb(17_26_74/.07)]" style={{ left: cl.x, top: cl.y, width: cl.w, height: cl.h }}>
              <div className="px-[26px] pt-4">
                <div className="truncate text-[18px] font-semibold tracking-[-0.015em]">{cl.c.client_names?.[0] || `Client ${cl.c.client_number}`}</div>
                <div className="font-mono text-[11px] text-ink-3">{cl.c.client_number}</div>
              </div>
              {cl.heads.map((h: any) => (
                <div key={h.sub} className="absolute truncate text-[12px] font-medium text-ink-2" style={{ left: h.x - cl.x, top: h.y - cl.y + 4, width: CW }}>{h.sub || "Unknown type"}</div>
              ))}
            </div>
          ))}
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
            return (
              <div key={c.id} data-card={c.id} onPointerEnter={() => setHover(c.id)} onPointerLeave={() => setHover((h) => (h === c.id ? null : h))}
                className={cx("absolute cursor-pointer rounded-2xl bg-white px-4 py-3 transition-[opacity,box-shadow] duration-200",
                  sel === c.id ? "shadow-[0_0_0_2.5px_#52aee3,0_12px_30px_-10px_rgb(0_81_127/.45)]" : "shadow-[0_1px_2px_rgb(17_26_74/.06),0_0_0_1px_rgb(17_26_74/.1)] hover:shadow-[0_0_0_1.5px_rgb(82_174_227/.7),0_8px_20px_-8px_rgb(0_81_127/.3)]",
                  dim && "opacity-35")}
                style={{ left: c.x, top: c.y, width: CW, height: CH }}>
                <div className="truncate font-mono text-[13.5px] font-medium">{i.client_account_number}</div>
                <div className="mt-0.5 truncate text-[12px] text-ink-3">{when(i.received_date)}{i.source ? ` · ${i.source}` : ""}</div>
              </div>
            )
          })}
        </motion.div>
      </div>

      {/* top bar */}
      <div data-ui className="glass absolute top-5 left-5 right-5 flex h-14 items-center gap-5 rounded-2xl px-5 shadow-[var(--float)]">
        <div className="min-w-0">
          <span className="text-[15px] font-semibold">Relationship map</span>
          {run && <span className="ml-2 text-[13px] text-ink-3">{runLabel(run)}</span>}
        </div>
        <div className="flex items-center gap-5 text-[13px] text-ink-2">
          {Object.entries(LINKS).map(([key, l]) => <span key={key} className="flex items-center gap-2"><LinkSample s={key} />{l.label}</span>)}
        </div>
        <div className="relative ml-auto w-72">
          <label className="flex h-9 items-center gap-2 rounded-xl bg-white/80 px-3 ring-1 ring-line focus-within:ring-2 focus-within:ring-sky">
            <Search className="h-4 w-4 text-ink-3" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a customer or account" className="w-full bg-transparent text-[13px] outline-none"
              onKeyDown={(e) => { if (e.key === "Enter" && results[0]) { flyTo(clusterOf(results[0].client_number)); setQ("") } }} />
          </label>
          <AnimatePresence>
            {results.length > 0 && (
              <motion.div initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.15 }}
                className="absolute top-11 right-0 left-0 overflow-hidden rounded-xl bg-white p-1 shadow-[var(--float)]">
                {results.map((c) => (
                  <button key={c.client_number} onClick={() => { flyTo(clusterOf(c.client_number)); setQ("") }}
                    className="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-[13px] hover:bg-canvas">
                    <span className="truncate font-medium">{c.client_names?.[0] || c.client_number}</span>
                    <span className="shrink-0 text-ink-3">{c.instructions}</span>
                  </button>
                ))}
              </motion.div>
            )}
          </AnimatePresence>
        </div>
        <button onClick={onClose} aria-label="Close the map" className="grid h-9 w-9 place-items-center rounded-xl hover:bg-ink/5"><X className="h-5 w-5" /></button>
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
            className="glass pointer-events-none absolute bottom-6 left-6 rounded-xl px-4 py-2.5 text-[13px] text-ink-2 shadow-[var(--float)]">
            Drag to move · scroll to zoom · click a card
          </motion.div>
        )}
      </AnimatePresence>
      {singles > 0 && <div className="absolute bottom-7 left-1/2 -translate-x-1/2 text-[12px] text-ink-3">{singles} customer{singles === 1 ? "" : "s"} with a single instruction not shown</div>}

      {/* the chosen instruction */}
      <AnimatePresence>
        {s && (
          <motion.aside data-ui key="panel" initial={{ x: 400 }} animate={{ x: 0 }} exit={{ x: 400 }} transition={{ type: "spring", bounce: 0, duration: 0.4 }}
            className="absolute top-24 right-5 bottom-5 flex w-[360px] flex-col overflow-hidden rounded-3xl bg-white shadow-[var(--float)]">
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
            </div>
            <div className="scroll-thin flex-1 overflow-y-auto p-6">
              <div className="mb-3 text-[13px] font-semibold text-ink-2">{related.length ? "Belongs with" : "No link to another instruction"}</div>
              <div className="space-y-2">
                {related.map((r: any) => (
                  <button key={r.instruction_id} onClick={() => pick(r.instruction_id)} className="block w-full rounded-2xl bg-canvas p-3.5 text-left transition-colors hover:bg-sky/10">
                    <div className="flex items-center gap-2.5">
                      <LinkSample s={r.strength} w={22} />
                      <span className="font-mono text-[13px] font-medium">{r.client_account_number}</span>
                      <span className="ml-auto truncate text-[12px] text-ink-3">{r.sub_worktype}</span>
                    </div>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {plainReasons(r.reasons).map((p) => <span key={p} className="rounded-full bg-white px-2.5 py-0.5 text-[12px] text-ink-2">{p}</span>)}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          </motion.aside>
        )}
      </AnimatePresence>
    </motion.div>,
    document.body,
  )
}

function ZoomBtn({ children, onClick, label }: { children: React.ReactNode; onClick: () => void; label: string }) {
  return (
    <motion.button whileTap={{ scale: 0.92 }} onClick={onClick} aria-label={label} title={label}
      className="grid h-8 w-8 place-items-center rounded-lg text-ink-2 hover:bg-ink/5 hover:text-ink">{children}</motion.button>
  )
}
