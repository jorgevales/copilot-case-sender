"use client"
import { useEffect, useRef, useState } from "react"

/** The pipeline's own words come back as-is; only the transport lives here. */
// Ask the local program for information to show on screen.
export async function get<T = any>(path: string): Promise<T> {
  const r = await fetch(`/api/${path}`, { cache: "no-store" })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.error || r.statusText)
  return j
}

// Send a user action or an uploaded file back to the local program.
export async function post<T = any>(path: string, body?: unknown, file?: File): Promise<T> {
  const r = await fetch(`/api/${path}`, {
    method: "POST",
    headers: { "X-CCLA": "1", ...(file ? { "X-Name": encodeURIComponent(file.name) } : { "Content-Type": "application/json" }) },
    body: file ?? JSON.stringify(body ?? {}),
  })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.error || r.statusText)
  return j
}

/** Polls `fn` every `ms` (paused while the tab is hidden, looks again the moment it is shown); keeps the last good
 *  answer on a failed look.  New `deps` (another run chosen) drop the old answer at once: never the wrong run's data. */
// Refresh screen information regularly as the underlying work changes.
export function usePoll<T>(fn: () => Promise<T>, ms: number, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const fnRef = useRef(fn)
  fnRef.current = fn
  const first = useRef(true)
  useEffect(() => {
    let alive = true
    let timer: ReturnType<typeof setTimeout>
    if (!first.current) setData(null)
    first.current = false
    const onShow = () => {
      if (!document.hidden && alive) {
        clearTimeout(timer)
        tick()
      }
    }
    const tick = async () => {
      if (!document.hidden) {
        try {
          const d = await fnRef.current()
          if (alive) {
            setData(d)
            setError(null)
          }
        } catch (e: any) {
          if (alive) setError(e.message)
        }
      }
      if (alive) {
        clearTimeout(timer)
        timer = setTimeout(tick, ms)
      }
    }
    tick()
    document.addEventListener("visibilitychange", onShow)
    return () => {
      alive = false
      clearTimeout(timer)
      document.removeEventListener("visibilitychange", onShow)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, ...deps])
  return { data, error, setData }
}

// Keep the timing of common screen movements consistent.
export const spring = { type: "spring", bounce: 0, duration: 0.4 } as const
export const snappy = { type: "spring", bounce: 0, duration: 0.28 } as const
export const bouncy = { type: "spring", bounce: 0.22, duration: 0.45 } as const

// Turn the saved run name into a more readable label for the app.
export function runLabel(name?: string | null) {
  const m = name?.match(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/)
  if (!m) return name || ""
  const months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")
  return `${+m[3]} ${months[+m[2] - 1]} ${m[1]}, ${m[4]}:${m[5]}`
}

// Give the new-run screen a short description of each review choice.
export const MODES: Record<string, { title: string; text: string }> = {
  full: { title: "Full run", text: "Documents and snapshots, then the Mission Control bundles" },
  s1: { title: "{s1} only", text: "Download the case documents and Audit Trail" },
  s2: { title: "{s2} only", text: "Capture the account snapshots" },
  s12: { title: "{s1} + {s2}", text: "Documents and snapshots, no review" },
}

export function named(text: string, names?: Record<string, string>) {
  return text.replace("{s1}", names?.system1 || "System 1").replace("{s2}", names?.system2 || "System 2")
}

export type Kind = "pass" | "review" | "fail"
// Keep the words and colours for returned decisions consistent.
export const KIND: Record<Kind, { label: string; fg: string; bg: string; dot: string }> = {
  pass: { label: "Pass", fg: "text-pass", bg: "bg-pass/10", dot: "bg-pass" },
  review: { label: "Review", fg: "text-review", bg: "bg-review/12", dot: "bg-review" },
  fail: { label: "Fail", fg: "text-fail", bg: "bg-fail/10", dot: "bg-fail" },
}
