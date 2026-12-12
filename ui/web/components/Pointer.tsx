"use client"
import { useEffect } from "react"

/* The app's own cursor (user, 2026-12-12): the cream dot inside its ring is now a WINDOWS cursor image (globals.css,
 * html.own-cursor) - it moves on your own computer, as fast as the normal arrow, even when the VDI is slow.  The
 * page-drawn dot, the trailing spring ring, the leaning controls and the drifting background glow were removed: each
 * waited for the remote picture and lagged.  Kept: cards and `.spot` surfaces light up from where the mouse is
 * (CSS --mx / --my / --spot), measured at most once a frame.  Mouse only (touch keeps the system behaviour); the system
 * arrow stays if this script never starts. */

const SPOT = ".card, .spot"

export function Pointer() {
  useEffect(() => {
    if (!matchMedia("(hover: hover) and (pointer: fine)").matches) return
    const root = document.documentElement
    root.classList.add("own-cursor")
    let px = -1, py = -1, raf = 0, hot: HTMLElement | null = null
    const setSpot = (el: HTMLElement | null) => {
      if (el === hot) return
      hot?.style.setProperty("--spot", "0")
      el?.style.setProperty("--spot", "1")
      hot = el
    }
    const frame = () => {
      raf = 0
      const card = (document.elementFromPoint(px, py) as HTMLElement | null)?.closest(SPOT) as HTMLElement | null
      setSpot(card)
      if (card) {
        const b = card.getBoundingClientRect()
        card.style.setProperty("--mx", `${px - b.left}px`)
        card.style.setProperty("--my", `${py - b.top}px`)
      }
    }
    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return
      px = e.clientX; py = e.clientY
      if (!raf) raf = requestAnimationFrame(frame)
    }
    const away = (e?: PointerEvent) => { if (!e || !e.relatedTarget) setSpot(null) }
    addEventListener("pointermove", onMove, { passive: true })
    document.addEventListener("pointerout", away)
    const onBlur = () => away()
    addEventListener("blur", onBlur)
    return () => {
      cancelAnimationFrame(raf)
      root.classList.remove("own-cursor")
      removeEventListener("pointermove", onMove)
      document.removeEventListener("pointerout", away)
      removeEventListener("blur", onBlur)
      setSpot(null)
    }
  }, [])
  return null
}
