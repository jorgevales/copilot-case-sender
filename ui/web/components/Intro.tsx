"use client"
import { motion, useReducedMotion } from "framer-motion"
import { useEffect, useState } from "react"
import { Logo } from "./ui"

/* The opening: CCLA, ×, FNZ rise out of a blur one after the other, a thin light draws beneath them, they lift away
 * and the black curtain retracts upwards onto the landing page.  Plays on every open of the site (the user's rule:
 * always, not skippable); moving between screens inside the site never replays it. */
const EASE_IN = [0.16, 1, 0.3, 1] as const
const CURTAIN = [0.76, 0, 0.24, 1] as const
export const INTRO = { out: 3.5, curtain: 3.9, reveal: 4.5, done: 5.6 }     // seconds (user: slow, unhurried)

export function Intro({ onReveal }: { onReveal: () => void }) {
  const calm = useReducedMotion()
  const [phase, setPhase] = useState<"in" | "out" | "up" | "done">("in")
  useEffect(() => {
    const k = 1                                       // full length always (the VDI reports reduced motion); calm = fade only
    const t = [
      setTimeout(() => setPhase("out"), INTRO.out * 1000 * k),
      setTimeout(() => setPhase("up"), INTRO.curtain * 1000 * k),
      setTimeout(onReveal, INTRO.reveal * 1000 * k),
      setTimeout(() => setPhase("done"), INTRO.done * 1000 * k),
    ]
    return () => t.forEach(clearTimeout)
  }, [calm, onReveal])
  if (phase === "done") return null

  const out = phase !== "in"
  const mark = (delay: number, outDelay: number) => ({
    initial: calm ? { opacity: 0 } : { opacity: 0, y: 40, filter: "blur(24px)" },
    animate: out
      ? (calm ? { opacity: 0 } : { opacity: 0, y: -18, filter: "blur(10px)" })
      : { opacity: 1, y: 0, filter: "blur(0px)" },
    transition: out
      ? { duration: 0.6, ease: [0.4, 0, 1, 1] as const, delay: outDelay }
      : { duration: 1.5, ease: EASE_IN, delay },
  })

  return (
    <div className="fixed inset-0 z-[200]" aria-hidden="true">
      <motion.div className="absolute inset-0 bg-night" initial={false}
        animate={{ clipPath: phase === "up" ? "inset(0 0 100% 0)" : "inset(0 0 0% 0)" }}
        transition={{ duration: 1.5, ease: CURTAIN }}>
        <div className="absolute inset-0 bg-[radial-gradient(60rem_34rem_at_50%_58%,rgb(90_88_84/.28),transparent_70%)]" />
      </motion.div>
      <div className="absolute inset-0 grid place-items-center">
        <div className="flex flex-col items-center">
          <div className="flex items-center gap-[clamp(28px,4.6vw,80px)] text-ink">
            <motion.div {...mark(0.2, 0)}><Logo src="/brand/ccla.svg" label="CCLA" className="h-[clamp(90px,13.6vw,226px)] w-[clamp(240px,36vw,600px)]" /></motion.div>
            <motion.span {...mark(0.75, 0.08)} className="text-[clamp(30px,4.4vw,72px)] font-light text-ink-3">×</motion.span>
            <motion.div {...mark(1.1, 0.16)}><Logo src="/brand/fnz.svg" label="FNZ" className="h-[clamp(72px,10.9vw,182px)] w-[clamp(210px,31.8vw,530px)]" /></motion.div>
          </div>
          <motion.div className="mt-14 h-px w-[min(900px,72vw)] origin-left bg-gradient-to-r from-transparent via-ink/60 to-transparent"
            initial={{ scaleX: 0, opacity: 0 }}
            animate={out ? { opacity: 0 } : { scaleX: 1, opacity: 1 }}
            transition={out ? { duration: 0.5 } : { duration: 1.8, ease: EASE_IN, delay: 1.5 }} />
        </div>
      </div>
    </div>
  )
}
