"use client"
import { animate, AnimatePresence, motion, useIsPresent, useMotionValue, useSpring, useTransform } from "framer-motion"
import { ReactNode, useEffect, useRef, useState } from "react"
import { KIND, Kind, post, snappy, spring } from "@/lib/api"

// Combine the appearance choices that apply to a piece of the screen.
export function cx(...c: (string | number | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ")
}

/** Mono label that types itself in once; its caret blinks twice and rests (no endless loop pulling the eye). */
export function Eyebrow({ children, caret = false, className }: { children: ReactNode; caret?: boolean; className?: string }) {
  return (
    <div className={cx("eyebrow inline-flex items-center gap-1 text-deep", className)}>
      <motion.span
        initial={{ clipPath: "inset(0 100% 0 0)" }}
        animate={{ clipPath: "inset(0 0% 0 0)" }}
        transition={{ duration: 0.7, ease: [0.22, 1, 0.36, 1] }}
        className="whitespace-nowrap"
      >
        {children}
      </motion.span>
      {caret && (
        <motion.span
          className="ml-0.5 inline-block h-3 w-1.5 rounded-[2px] bg-deep"
          initial={{ opacity: 0 }}
          animate={{ opacity: [1, 1, 0, 0, 1, 1, 0, 0, 0.55] }}
          transition={{ duration: 2.4, times: [0, 0.22, 0.22, 0.45, 0.45, 0.67, 0.67, 0.85, 1], delay: 0.6 }}
        />
      )}
    </div>
  )
}

/** Press feedback on pointer-down (scale), never waiting for the click. */
// Keep the appearance and behaviour of ordinary buttons consistent.
export function Button({
  children, onClick, kind = "primary", disabled, className, type = "button", size = "md",
}: {
  children: ReactNode; onClick?: () => void; kind?: "primary" | "ghost" | "soft" | "danger"; disabled?: boolean
  className?: string; type?: "button" | "submit"; size?: "sm" | "md" | "lg"
}) {
  const look = {
    primary: "bg-ink bg-[linear-gradient(180deg,rgb(255_255_255/.09),transparent_55%)] text-white shadow-[0_1px_2px_rgb(17_26_74/.2),inset_0_1px_0_rgb(255_255_255/.14)] hover:bg-[#1a2560] hover:shadow-[0_8px_22px_-10px_rgb(17_26_74/.55),inset_0_1px_0_rgb(255_255_255/.16)]",
    ghost: "bg-white/70 text-ink shadow-[0_0_0_1px_rgb(17_26_74/.1)] hover:bg-white hover:shadow-[0_4px_14px_-8px_rgb(17_26_74/.25),0_0_0_1px_rgb(17_26_74/.16)] backdrop-blur",
    soft: "bg-deep/8 text-deep hover:bg-deep/12",
    danger: "bg-fail text-white shadow-[0_1px_2px_rgb(207_61_61/.3),inset_0_1px_0_rgb(255_255_255/.16)] hover:bg-[#b93333] hover:shadow-[0_8px_22px_-10px_rgb(207_61_61/.6)]",
  }[kind]
  const sizes = { sm: "h-8 px-3 text-[13px] rounded-[10px]", md: "h-10 px-4 text-[14px] rounded-xl", lg: "h-12 px-6 text-[15px] rounded-2xl" }[size]
  return (
    <motion.button
      type={type}
      whileTap={disabled ? undefined : { scale: 0.97 }}
      transition={snappy}
      onClick={onClick}
      disabled={disabled}
      className={cx(
        "relative inline-flex select-none items-center justify-center gap-2 whitespace-nowrap font-medium transition-[background,box-shadow,opacity] duration-150",
        sizes, look, disabled && "pointer-events-none opacity-40", className,
      )}
    >
      {children}
    </motion.button>
  )
}

// Show a short label using the style appropriate to its meaning.
export function Chip({ children, tone = "plain", className }: { children: ReactNode; tone?: "plain" | "blue" | Kind | "muted"; className?: string }) {
  const look =
    tone === "blue" ? "bg-sky/12 text-deep" :
    tone === "muted" ? "bg-ink/5 text-ink-3" :
    tone === "plain" ? "bg-ink/[.05] text-ink-2" : `${KIND[tone].bg} ${KIND[tone].fg}`
  return <span className={cx("inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-[12px] font-medium whitespace-nowrap", look, className)}>{children}</span>
}

export function Dot({ tone, pulse }: { tone: "idle" | "work" | "ok" | "warn" | "off" | "fail"; pulse?: boolean }) {
  const c = { idle: "bg-ink/25", work: "bg-sky", ok: "bg-pass", warn: "bg-review", off: "bg-ink/15", fail: "bg-fail" }[tone]
  return (
    <span className="relative inline-flex h-2 w-2">
      {pulse && <span className={cx("absolute inset-0 animate-ping rounded-full opacity-60 motion-reduce:hidden", c)} />}
      <span className={cx("relative inline-flex h-2 w-2 rounded-full", c)} />
    </span>
  )
}

export function Verdict({ kind, children }: { kind: Kind; children?: ReactNode }) {
  return (
    <span className={cx("inline-flex h-7 items-center gap-1.5 rounded-full pl-2 pr-3 text-[13px] font-semibold", KIND[kind].bg, KIND[kind].fg)}>
      <span className={cx("h-2 w-2 rounded-full", KIND[kind].dot)} />
      {children ?? KIND[kind].label}
    </span>
  )
}

// Show that the app is still waiting for information.
export function Spinner({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={cx("h-4 w-4 animate-spin motion-reduce:animate-none", className)} fill="none">
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity=".18" strokeWidth="2.5" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  )
}

/** A number that glides to its new value (spring), tabular so the width never jumps. */
export function Count({ value, className }: { value: number; className?: string }) {
  const mv = useSpring(value, { bounce: 0, duration: 600 })
  const text = useTransform(mv, (v) => Math.round(v).toLocaleString())
  useEffect(() => mv.set(value), [mv, value])
  return <motion.span className={cx("tabular", className)}>{text}</motion.span>
}

/** Press and hold for `ms` to confirm; letting go early springs the fill back (interruptible). */
// Require a deliberate press before carrying out a sensitive action.
export function HoldButton({ label, onConfirm, ms = 1100, disabled }: { label: string; onConfirm: () => void; ms?: number; disabled?: boolean }) {
  const p = useMotionValue(0)
  const ctrl = useRef<ReturnType<typeof animate> | null>(null)
  const [done, setDone] = useState(false)
  const width = useTransform(p, (v) => `${v * 100}%`)
  useEffect(() => () => ctrl.current?.stop(), [])
  const start = () => {
    if (disabled || done) return
    ctrl.current?.stop()
    ctrl.current = animate(p, 1, {
      duration: (ms / 1000) * (1 - p.get()), ease: "linear",
      onComplete: () => { setDone(true); onConfirm() },
    })
  }
  const cancel = () => {
    if (done) return
    ctrl.current?.stop()
    ctrl.current = animate(p, 0, spring)
  }
  return (
    <motion.button
      onPointerDown={start} onPointerUp={cancel} onPointerLeave={cancel} onPointerCancel={cancel}
      type="button"
      onKeyDown={(e) => {
        if (e.key !== " " && e.key !== "Enter") return
        e.preventDefault()
        if (!e.repeat) start()
      }}
      onKeyUp={cancel} onBlur={cancel}
      whileTap={{ scale: 0.97 }} transition={snappy}
      disabled={disabled}
      className={cx("relative h-10 overflow-hidden rounded-xl bg-fail/10 px-4 text-[14px] font-medium text-fail select-none touch-none", disabled && "opacity-40")}
    >
      <motion.span style={{ width }} className="absolute inset-y-0 left-0 bg-fail/20" />
      <span className="relative flex items-center gap-2">
        <span className="h-2.5 w-2.5 rounded-[3px] bg-fail" />
        {done || disabled ? "Stopping safely…" : label}
      </span>
    </motion.button>
  )
}

// Ask the running job to stop and show when that request is waiting.
export function StopJob({ job }: { job: { id: string; stopRequested?: boolean } }) {
  const [attempt, setAttempt] = useState(0)
  const [error, setError] = useState("")
  async function requestStop() {
    setError("")
    try {
      await post("stop", { job: job.id })
    } catch (e: any) {
      setError(e.message)
      setAttempt((n) => n + 1)
    }
  }
  return <div className="flex flex-col items-end gap-1">
    <HoldButton key={attempt} label="Hold to stop" onConfirm={requestStop} disabled={job.stopRequested} />
    {error && !job.stopRequested && <p role="alert" className="max-w-60 text-xs text-fail">{error}</p>}
  </div>
}

/** Bottom sheet: rises from the bottom, drag it down (or flick) to dismiss; grab it mid-flight any time. */
// Open a details panel on top of the current screen.
export function Sheet({ open, onClose, children, title }: { open: boolean; onClose: () => void; children: ReactNode; title?: ReactNode }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose()
    if (open) addEventListener("keydown", k)
    return () => removeEventListener("keydown", k)
  }, [open, onClose])
  return (
    <AnimatePresence>
      {open && (
        <>
          <Scrim onClick={onClose} />
          <motion.div
            role="dialog" aria-modal
            className="fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[86vh] w-full max-w-4xl flex-col rounded-t-[28px] bg-white shadow-[0_-20px_60px_-20px_rgb(17_26_74/.35)]"
            initial={{ y: "100%" }} animate={{ y: 0 }} exit={{ y: "100%" }}
            transition={{ type: "spring", bounce: 0, duration: 0.42 }}
            drag="y" dragConstraints={{ top: 0, bottom: 0 }} dragElastic={{ top: 0.04, bottom: 0.9 }}
            onDragEnd={(_, i) => {
              const projected = i.offset.y + (i.velocity.y / 1000) * 0.998 / (1 - 0.998)
              if (projected > 260) onClose()
            }}
          >
            <div className="flex cursor-grab justify-center pt-3 pb-1 active:cursor-grabbing">
              <span className="h-1.5 w-10 rounded-full bg-ink/15" />
            </div>
            {title && <div className="px-8 pt-2 pb-4">{title}</div>}
            <div className="scroll-thin overflow-y-auto px-8 pb-10" onPointerDownCapture={(e) => e.stopPropagation()}>
              {children}
            </div>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  )
}

/** The dimmed page behind a sheet; while it fades away, clicks already reach the page (no swallowed click). */
function Scrim({ onClick }: { onClick: () => void }) {
  const present = useIsPresent()
  return (
    <motion.div
      className="fixed inset-0 z-40 bg-ink/20 backdrop-blur-[2px]" style={{ pointerEvents: present ? "auto" : "none" }}
      initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={spring}
      onClick={onClick}
    />
  )
}

// Explain what the user is seeing when a screen has no items to show.
export function Empty({ icon, title, text, action }: { icon: ReactNode; title: string; text: string; action?: ReactNode }) {
  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={spring}
      className="card flex flex-col items-center px-10 py-16 text-center">
      <div className="mb-5 grid h-14 w-14 place-items-center rounded-2xl bg-gradient-to-br from-deep via-sky to-mist text-white shadow-[0_8px_24px_-8px_rgb(0_81_127/.6)]">{icon}</div>
      <div className="title text-[20px] font-semibold">{title}</div>
      <p className="mt-2 max-w-md text-[15px] text-ink-2">{text}</p>
      {action && <div className="mt-6">{action}</div>}
    </motion.div>
  )
}

/** Each screen's large title: eyebrow, title and sub arrive one after the other, rising out of a slight blur. */
const rise = (delay: number) => ({
  initial: { opacity: 0, y: 10, filter: "blur(6px)" },
  animate: { opacity: 1, y: 0, filter: "blur(0px)", transitionEnd: { filter: "none" } },
  transition: { ...spring, delay },
})
export function PageHead({ eyebrow, title, sub, right }: { eyebrow: string; title: ReactNode; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-9 flex items-end justify-between gap-6">
      <div className="min-w-0">
        <Eyebrow caret>{eyebrow}</Eyebrow>
        <motion.h1 {...rise(0.05)} className="display mt-3 text-[40px] font-medium">{title}</motion.h1>
        {sub && <motion.p {...rise(0.12)} className="mt-2.5 max-w-2xl text-[16px] leading-relaxed text-ink-2">{sub}</motion.p>}
      </div>
      {right && <motion.div {...rise(0.16)} className="flex shrink-0 items-center gap-2">{right}</motion.div>}
    </div>
  )
}

/** A box whose height follows its content on a spring, so a step or panel swap never jumps. */
export function AutoHeight({ children, className }: { children: ReactNode; className?: string }) {
  const inner = useRef<HTMLDivElement>(null)
  const [h, setH] = useState<number | "auto">("auto")
  useEffect(() => {
    const el = inner.current
    if (!el) return
    const ro = new ResizeObserver(() => setH(el.offsetHeight))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return (
    <motion.div initial={false} animate={{ height: h }} transition={spring} className={className}>
      <div ref={inner} className="relative">{children}</div>
    </motion.div>
  )
}

/** Run chooser: chips that slide a highlight to the chosen one. */
// Give screens a shared control for choosing an earlier run.
export function RunPicker({ runs, value, onChange, id }: { runs: { name: string; label: string; hint?: string }[]; value?: string | null; onChange: (n: string) => void; id: string }) {
  if (!runs.length) return null
  return (
    <div className="scroll-thin -mx-1 mb-6 flex gap-1 overflow-x-auto px-1 pb-1">
      {runs.map((r) => (
        <button key={r.name} onClick={() => onChange(r.name)}
          className={cx("relative h-9 shrink-0 rounded-xl px-3.5 text-[13px] font-medium transition-colors", value === r.name ? "text-ink" : "text-ink-3 hover:text-ink-2")}>
          {value === r.name && <motion.span layoutId={`pick-${id}`} transition={spring} className="absolute inset-0 rounded-xl bg-white shadow-[var(--lift)]" />}
          <span className="relative">{r.label}{r.hint && <span className="ml-1.5 text-ink-3">{r.hint}</span>}</span>
        </button>
      ))}
    </div>
  )
}

export function Logo({ src, className, label }: { src: string; className?: string; label: string }) {
  return <span role="img" aria-label={label} className={cx("brand inline-block", className)} style={{ ["--src" as any]: `url(${src})` }} />
}
