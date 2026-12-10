"use client"
import { useEffect, useRef } from "react"

/* The landing hero's moving art (the "Clearing Light" glass slats, drawn live): a band of light travels slowly along
 * the queue of slats and leans towards the mouse; the slats rise and fall in travelling waves.  Cream light on black only.
 * Reduced motion: drawn once, still.  The loop pauses while the hero is off screen. */
const N = 44
const CREAM = "245,244,240"

export function HeroField({ className }: { className?: string }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const cv = ref.current!
    const ctx = cv.getContext("2d")!
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches
    const seed = Array.from({ length: N }, (_, i) => Math.sin(i * 12.9898) * 0.5)   // fixed per-slat variation
    let w = 0, h = 0, raf = 0, visible = true
    let light = 0.52, target = 0.52, mouse: number | null = null
    const size = () => {
      const r = cv.getBoundingClientRect(), d = Math.min(devicePixelRatio || 1, 2)
      w = r.width; h = r.height
      cv.width = Math.round(w * d); cv.height = Math.round(h * d)
      ctx.setTransform(d, 0, 0, d, 0, 0)
    }
    const draw = (t: number) => {
      ctx.clearRect(0, 0, w, h)
      const horizon = h * 0.7, x0 = w * 0.3, pitch = (w * 0.985 - x0) / N, sw = pitch * 0.74
      // the light's own drift (one pass every ~14 s) unless the mouse leads it; eased, never jumps
      target = mouse ?? 0.52 + 0.3 * Math.sin(t / 14000 * Math.PI * 2)
      light += (target - light) * (calm ? 1 : 0.035)
      const glow = ctx.createRadialGradient(x0 + light * (w * 0.985 - x0), horizon, 0, x0 + light * (w * 0.985 - x0), horizon, w * 0.32)
      glow.addColorStop(0, "rgba(120,118,112,.16)"); glow.addColorStop(1, "rgba(0,0,0,0)")
      ctx.fillStyle = glow; ctx.fillRect(0, 0, w, h)
      for (let i = 0; i < N; i++) {
        const k = i / (N - 1), x = x0 + i * pitch
        // two waves travel across the queue (user: bars clearly growing up and down, wavey)
        const wave = calm ? 0 : 0.045 * Math.sin(t / 1500 - k * 7.5) + 0.02 * Math.sin(t / 2400 + k * 12.5)   // user: wavy, but a calm range
        const hh = h * Math.max(0.05, 0.22 + 0.08 * Math.sin(k * Math.PI * 1.15 + 0.35) + 0.006 * seed[i] + wave)
        const lit = Math.exp(-(((k - light) / 0.2) ** 2))
        const y0 = horizon - hh
        const body = ctx.createLinearGradient(0, y0, 0, horizon)
        body.addColorStop(0, `rgba(${CREAM},${0.01 + 0.03 * lit})`); body.addColorStop(1, `rgba(${CREAM},${0.05 + 0.16 * lit})`)
        ctx.fillStyle = body; ctx.fillRect(x, y0, sw, hh)
        ctx.fillStyle = `rgba(${CREAM},${0.28 + 0.6 * lit})`
        ctx.fillRect(x, y0, 1, hh)                                    // the lit edge
        ctx.fillStyle = `rgba(${CREAM},${0.1 + 0.3 * lit})`
        ctx.fillRect(x + sw - 1, y0, 1, hh)
        ctx.shadowColor = `rgba(${CREAM},${0.6 * lit})`; ctx.shadowBlur = 14 * lit
        ctx.fillStyle = `rgba(${CREAM},${0.45 + 0.55 * lit})`
        ctx.fillRect(x, y0 - 1, sw, 1.5)                              // the top catches the light
        ctx.shadowBlur = 0
        const refl = ctx.createLinearGradient(0, horizon + 3, 0, horizon + 3 + hh * 0.3)
        refl.addColorStop(0, `rgba(${CREAM},${0.04 + 0.14 * lit})`); refl.addColorStop(1, "rgba(0,0,0,0)")
        ctx.fillStyle = refl; ctx.fillRect(x, horizon + 3, sw, hh * 0.3)
      }
      ctx.fillStyle = `rgba(${CREAM},.12)`; ctx.fillRect(w * 0.22, horizon, w * 0.78, 1)
    }
    const loop = (t: number) => { draw(t); raf = visible ? requestAnimationFrame(loop) : 0 }
    size()
    if (calm) draw(0)
    else raf = requestAnimationFrame(loop)
    const ro = new ResizeObserver(() => { size(); if (calm) draw(0) })
    ro.observe(cv)
    const io = new IntersectionObserver(([e]) => {
      visible = e.isIntersecting
      if (visible && !calm && !raf) raf = requestAnimationFrame(loop)
    })
    io.observe(cv)
    const move = (e: PointerEvent) => {
      const r = cv.getBoundingClientRect(), x0 = r.left + r.width * 0.3, x1 = r.left + r.width * 0.985
      mouse = e.clientY > r.bottom ? null : Math.min(1, Math.max(0, (e.clientX - x0) / (x1 - x0)))
    }
    const leave = () => { mouse = null }
    if (!calm) { addEventListener("pointermove", move); document.addEventListener("pointerleave", leave) }
    return () => {
      cancelAnimationFrame(raf); ro.disconnect(); io.disconnect()
      removeEventListener("pointermove", move); document.removeEventListener("pointerleave", leave)
    }
  }, [])
  return <canvas ref={ref} aria-hidden className={className} />
}
