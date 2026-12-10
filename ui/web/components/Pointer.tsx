"use client"
import { motion, useMotionValue, useSpring, useTransform } from "framer-motion"
import { useEffect, useRef, useState } from "react"
import { createPortal } from "react-dom"

/* The app's own cursor (iPadOS-style, translated for a mouse).  It replaces the system arrow:
 *  - a cream DOT is the pointer itself: moved on every mouse event, never on a spring (no lag, ever)
 *  - a soft RING trails it on a critically damped spring (Apple: damping 1.0, response 0.15 s)
 *  - over anything clickable the ring grows a little (response 0.28 s); it never fills or covers the control
 *  - small controls lean towards the mouse by a few pixels and settle back when it leaves (interruptible)
 *  - over a text field the dot becomes a text bar inside the ring, so you still see where you will type
 *    (a native scrollbar always shows the system arrow - the paste boxes hide theirs; the wheel still scrolls)
 *  - cards and `.spot` surfaces light up from where the mouse is (CSS --mx / --my / --spot)
 * Mouse only (touch keeps the system behaviour).  The system arrow is hidden only while this layer runs
 * (`html.own-cursor`), so if the script never starts the arrow stays.  Reduced motion: the ring follows
 * without trailing or morphing and nothing leans; the cursor itself stays. */

const FOLLOW = { stiffness: 1750, damping: 84 }        // response 0.15 s, damping ratio 1 (no overshoot)
const MORPH = { stiffness: 500, damping: 45 }          // response 0.28 s, damping ratio 1
const INSTANT = { stiffness: 100000, damping: 2000 }   // reduced motion: there at once
const HIT = 'button:not(:disabled), a[href], [role="button"], [role="tab"], summary, select, label:has(input[type="file"]), label:has(input[type="checkbox"]), [data-cursor="snap"]'
const TEXT = 'input:not([type="checkbox"]):not([type="radio"]):not([type="file"]):not(:disabled), textarea:not(:disabled), [contenteditable="true"]'
const SPOT = ".card, .spot"
const RING = 28
const HOVER = 40                                       // the ring over something clickable
const LEAN_MAX = { w: 220, h: 60 }                     // only small controls lean
const LEAN = 2.5                                       // px at the control's edge

type Lean = { el: HTMLElement; x: number; y: number; tx: number; ty: number }
type Mode = "away" | "free" | "hover" | "text"

export function Pointer() {
  const [fine, setFine] = useState(false)
  const [calm, setCalm] = useState(false)
  useEffect(() => {
    const f = matchMedia("(hover: hover) and (pointer: fine)")
    const c = matchMedia("(prefers-reduced-motion: reduce)")
    const set = () => { setFine(f.matches); setCalm(c.matches) }
    set()
    f.addEventListener("change", set)
    c.addEventListener("change", set)
    return () => { f.removeEventListener("change", set); c.removeEventListener("change", set) }
  }, [])
  return fine ? <Layer key={calm ? "calm" : "fluid"} calm={calm} /> : null
}

function Layer({ calm }: { calm: boolean }) {
  const cx = useMotionValue(-200), cy = useMotionValue(-200)
  const size = useMotionValue(1), press = useMotionValue(1)
  const x = useSpring(cx, calm ? INSTANT : FOLLOW), y = useSpring(cy, calm ? INSTANT : FOLLOW)
  const ss = useSpring(size, calm ? INSTANT : MORPH), sp = useSpring(press, MORPH)
  // the ring grows by scale only (transform: no layout, no repaint - smooth on every page)
  const scale = useTransform([ss, sp], ([a, b]: number[]) => a * b)
  const [mode, setMode] = useState<Mode>("away")
  const dot = useRef<HTMLDivElement>(null)
  const last = useRef({ x: -100, y: -100 })

  useEffect(() => {
    let px = -1, py = -1, raf = 0, inside = false, first = true
    let hot: HTMLElement | null = null
    let lean: Lean | null = null
    const letting: Lean[] = []                          // controls settling back after the mouse left them
    const free = new WeakMap<Element, boolean>()        // false = the element already uses CSS translate: never lean it
    const root = document.documentElement
    const aura = calm ? null : document.querySelector<HTMLElement>(".aura")
    root.classList.add("own-cursor")

    const schedule = () => { if (!raf) raf = requestAnimationFrame(frame) }
    const canLean = (el: Element) => {
      if (calm) return false
      if (!free.has(el)) free.set(el, getComputedStyle(el).translate === "none")
      return free.get(el)!
    }
    const setSpot = (el: HTMLElement | null) => {
      if (el === hot) return
      hot?.style.setProperty("--spot", "0")
      el?.style.setProperty("--spot", "1")
      hot = el
    }
    const release = () => {
      if (lean) { lean.tx = lean.ty = 0; letting.push(lean); lean = null }
    }
    const place = (nx: number, ny: number, grow: number) => {
      if (first) { x.jump(nx); y.jump(ny) }             // arriving from outside the window: appear in place, never fly in
      cx.set(nx); cy.set(ny); size.set(grow)
    }

    function frame() {
      raf = 0
      let again = false
      if (inside) {
        const el = document.elementFromPoint(px, py) as HTMLElement | null
        // the light on cards
        const card = el?.closest(SPOT) as HTMLElement | null
        setSpot(card)
        if (card) {
          const b = card.getBoundingClientRect()
          card.style.setProperty("--mx", `${px - b.left}px`)
          card.style.setProperty("--my", `${py - b.top}px`)
        }
        // the background glow drifts against the mouse: only its own layer moves (never a variable on the page root,
        // which made the browser restyle the whole page on every move)
        if (aura) aura.style.transform = `translate3d(${(0.5 - px / innerWidth) * 28}px, ${(0.5 - py / innerHeight) * 18}px, 0)`
        const target = el?.closest(HIT) as HTMLElement | null
        if (el?.closest(TEXT)) {
          setMode("text"); release()
          place(px, py, 1)
        } else if (target) {
          // Over something clickable the ring stays a circle round the dot and grows a little (no fill, never
          // covering the control: user, 2026-12-10); small controls still lean towards the mouse.
          const b = target.getBoundingClientRect()
          setMode("hover")
          place(px, py, HOVER / RING)
          if (b.width <= LEAN_MAX.w && b.height <= LEAN_MAX.h && canLean(target)) {
            const nx = (px - (b.left + b.width / 2)) / (b.width / 2), ny = (py - (b.top + b.height / 2)) / (b.height / 2)
            if (lean?.el !== target) {
              release()
              const back = letting.findIndex((l) => l.el === target)      // caught while settling: carry on from there
              lean = back >= 0 ? letting.splice(back, 1)[0] : { el: target, x: 0, y: 0, tx: 0, ty: 0 }
            }
            lean.tx = Math.max(-1, Math.min(1, nx)) * LEAN
            lean.ty = Math.max(-1, Math.min(1, ny)) * LEAN * 0.7
          } else release()
        } else {
          setMode("free"); release()
          place(px, py, 1)
        }
        first = false
      }
      // ease each leaning control towards its target (exponential smoothing: no overshoot, any time interruptible)
      for (const l of lean ? [lean, ...letting] : [...letting]) {
        l.x += (l.tx - l.x) * 0.22
        l.y += (l.ty - l.y) * 0.22
        const settled = Math.abs(l.tx - l.x) < 0.05 && Math.abs(l.ty - l.y) < 0.05
        if (settled && l !== lean) {
          l.el.style.translate = ""
          letting.splice(letting.indexOf(l), 1)
        } else {
          l.el.style.translate = `${l.x.toFixed(2)}px ${l.y.toFixed(2)}px`
          if (!settled) again = true
        }
      }
      if (again) schedule()
    }

    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return
      px = e.clientX; py = e.clientY
      last.current = { x: px, y: py }                   // kept for a re-draw (moving into or out of a dialog)
      // the dot IS the pointer: moved right here, in the event, not a frame later
      if (dot.current) dot.current.style.transform = `translate3d(${px}px, ${py}px, 0)`
      if (!inside) { inside = true; first = true }
      schedule()
    }
    const away = () => {
      inside = false
      setMode("away"); setSpot(null); release(); schedule()
    }
    const onOut = (e: PointerEvent) => { if (!e.relatedTarget) away() }
    // A click often moves things (a step changes, a panel opens): keep measuring for a moment after it, so the ring
    // follows the control to its new place instead of wrapping where it used to be.  Data refreshes can move content
    // too, so a still mouse is looked at again a few times a second.
    let followUntil = 0
    const follow = () => {
      if (inside && performance.now() < followUntil) { schedule(); requestAnimationFrame(follow) }
    }
    const idle = setInterval(() => { if (inside) schedule() }, 250)
    const onDown = (e: PointerEvent) => { if (e.pointerType === "mouse") { press.set(0.9); root.classList.add("own-cursor-down") } }
    const onUp = () => {
      press.set(1); root.classList.remove("own-cursor-down")
      followUntil = performance.now() + 900
      requestAnimationFrame(follow)
    }
    const onScroll = () => { if (inside) schedule() }   // what is under the mouse changes while scrolling
    addEventListener("pointermove", onMove, { passive: true })
    addEventListener("pointerdown", onDown, { passive: true })
    addEventListener("pointerup", onUp, { passive: true })
    addEventListener("pointercancel", onUp, { passive: true })
    document.addEventListener("pointerout", onOut)
    addEventListener("blur", away)
    addEventListener("scroll", onScroll, { passive: true, capture: true })
    return () => {
      cancelAnimationFrame(raf)
      clearInterval(idle)
      followUntil = 0
      root.classList.remove("own-cursor", "own-cursor-down")
      removeEventListener("pointermove", onMove)
      removeEventListener("pointerdown", onDown)
      removeEventListener("pointerup", onUp)
      removeEventListener("pointercancel", onUp)
      document.removeEventListener("pointerout", onOut)
      removeEventListener("blur", away)
      removeEventListener("scroll", onScroll, { capture: true })
      setSpot(null)
      for (const l of lean ? [lean, ...letting] : letting) l.el.style.translate = ""
    }
  }, [calm, cx, cy, size, press, x, y])

  // An open modal <dialog> (the full documents map) sits in the browser's top layer, above any z-index: the cursor is
  // drawn inside the newest open dialog so it stays on top there too.
  const [host, setHost] = useState<HTMLElement | null>(null)
  useEffect(() => {
    const pick = () => setHost([...document.querySelectorAll<HTMLElement>("dialog[open]")].pop() ?? document.body)
    pick()
    const watch = new MutationObserver(pick)
    watch.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["open"] })
    return () => watch.disconnect()
  }, [])
  if (!host) return null
  return createPortal(
    <div aria-hidden className="own-cursor-layer" data-mode={mode}>
      <motion.div className="pointer-ring" style={{ x, y }}>
        <motion.div className="pointer-ring-body" style={{ width: RING, height: RING, marginLeft: -RING / 2, marginTop: -RING / 2, scale }} />
      </motion.div>
      <div ref={dot} className="pointer-dot" style={{ transform: `translate3d(${last.current.x}px, ${last.current.y}px, 0)` }}><span /></div>
    </div>,
    host,
  )
}
