"use client"
import { useEffect, useRef } from "react"

/* The landing hero's art, "Orbit field": soft clouds of cream light drift, thin orbits turn in opposite directions
 * with points of light travelling on them, over a fading dot grid; the whole field leans a little towards the mouse.
 * All motion is CSS keyframes on transform/opacity (globals.css, .orbit-*): it runs in the browser's own animation
 * engine, so it keeps moving on the VDI where a script-driven loop did not (user: it must always move). */
const RINGS = [
  { r: 120, dash: "", dur: 70, rev: false, dots: 1 },
  { r: 190, dash: "2 10", dur: 95, rev: true, dots: 2 },
  { r: 265, dash: "", dur: 120, rev: false, dots: 1 },
  { r: 345, dash: "60 26 4 26", dur: 150, rev: true, dots: 3 },
  { r: 430, dash: "", dur: 190, rev: false, dots: 2 },
  { r: 520, dash: "1 14", dur: 230, rev: true, dots: 0 },
]

export function HeroField({ className }: { className?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = ref.current!
    const move = (e: PointerEvent) => {                // the lean: a CSS transition does the easing
      el.style.setProperty("--px", `${(e.clientX / innerWidth - 0.5) * -26}px`)
      el.style.setProperty("--py", `${(e.clientY / innerHeight - 0.5) * -18}px`)
    }
    addEventListener("pointermove", move)
    return () => removeEventListener("pointermove", move)
  }, [])
  return (
    <div ref={ref} aria-hidden className={`orbit-field ${className || ""}`}>
      <div className="orbit-grid" />
      <div className="orbit-lean">
        <span className="orbit-cloud orbit-cloud-a" />
        <span className="orbit-cloud orbit-cloud-b" />
        <span className="orbit-cloud orbit-cloud-c" />
        <svg className="orbit-rings" viewBox="-560 -560 1120 1120">
          {RINGS.map((g, i) => (
            <g key={g.r} className="orbit-spin" style={{ animationDuration: `${g.dur}s`, animationDirection: g.rev ? "reverse" : "normal" }}>
              <circle r={g.r} fill="none" stroke="#f5f4f0" strokeOpacity={0.16 + (i % 2) * 0.1} strokeWidth={1.6} strokeDasharray={g.dash || undefined} />
              {Array.from({ length: g.dots }, (_, k) => {
                const a = (k / g.dots) * Math.PI * 2 + i
                return <circle key={k} className="orbit-dot" cx={Math.cos(a) * g.r} cy={Math.sin(a) * g.r} r={i < 2 ? 3 : 2.4}
                  style={{ animationDelay: `${-(i * 1.3 + k * 2.1)}s` }} />
              })}
            </g>
          ))}
          <circle r="5" fill="#f5f4f0" className="orbit-core" />
        </svg>
      </div>
    </div>
  )
}
