"use client"
import { AnimatePresence, motion } from "framer-motion"
import { CornerDownLeft, MessageSquareText } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { post } from "@/lib/api"
import { Button, StopJob } from "./ui"

/** Whatever the pipeline asks (press Enter after signing in, a fresh token ...) - answered straight into it. */
// Turn a question from the running program into a card the user can answer.
export function QuestionCard({ job }: { job: any }) {
  const q = job?.question
  const [text, setText] = useState("")
  const [sending, setSending] = useState(false)
  const [err, setErr] = useState("")
  const [hidden, setHidden] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const key = q ? job.id + "|" + q.text + "|" + (q.context || []).join("|") : ""
  const open = !!q && hidden !== key

  useEffect(() => {
    setText("")
    setErr("")
    if (open) setTimeout(() => input.current?.focus(), 250)
  }, [key, open])

  // Return the answer to the waiting program and show a problem if that fails.
  const send = async (answer: string) => {
    setSending(true)
    setErr("")
    try {
      await post("answer", { job: job.id, text: answer })
      setHidden(key)
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setSending(false)
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-[60] grid place-items-center p-6" initial={{ opacity: 1 }} exit={{ opacity: 1 }}>
          <motion.div className="absolute inset-0 bg-ink/25 backdrop-blur-[3px]"
            initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} />
          <motion.form
            onSubmit={(e) => { e.preventDefault(); send(text) }}
            initial={{ opacity: 0, scale: 0.96, y: 12, filter: "blur(10px)" }}
            animate={{ opacity: 1, scale: 1, y: 0, filter: "blur(0px)" }}
            exit={{ opacity: 0, scale: 0.97, y: 8, filter: "blur(6px)" }}
            transition={{ type: "spring", bounce: 0, duration: 0.42 }}
            className="relative w-full max-w-[620px] overflow-hidden rounded-[28px] bg-surface p-8 shadow-[var(--float)]"
          >
            <div className="absolute inset-x-0 top-0 h-1 bg-gradient-to-r from-deep via-sky to-mist" />
            <div className="flex items-center gap-2 text-deep">
              <MessageSquareText className="h-4 w-4" strokeWidth={2} />
              <span className="eyebrow">The pipeline is asking</span>
            </div>
            {q.context?.length > 0 && (
              <div className="mt-5 space-y-1 rounded-2xl bg-canvas px-4 py-3 font-mono text-[12.5px] leading-relaxed text-ink-2">
                {q.context.map((l: string, i: number) => <div key={i} className="whitespace-pre-wrap">{l}</div>)}
              </div>
            )}
            <p className="title mt-5 text-[21px] font-medium">{q.text}</p>
            <input
              ref={input} value={text} onChange={(e) => setText(e.target.value)}
              placeholder="Type an answer, or just press Continue (= Enter)"
              autoComplete="off" spellCheck={false}
              className="mt-5 h-12 w-full rounded-2xl bg-canvas px-4 font-mono text-[14px] outline-none ring-1 ring-line transition focus:bg-surface focus:ring-2 focus:ring-sky"
            />
            {err && <p className="mt-3 text-[13px] text-fail">{err}</p>}
            <div className="mt-6 flex flex-wrap items-start justify-between gap-2">
              <button type="button" onClick={() => setHidden(key)} className="text-[13px] text-ink-3 hover:text-ink-2">Hide for now</button>
              <div className="flex gap-2">
                <StopJob key={job.id} job={job} />
                {text && <Button kind="ghost" onClick={() => send("")} disabled={sending}>Continue without it</Button>}
                <Button type="submit" disabled={sending}>
                  {text ? "Send answer" : "Continue"} <CornerDownLeft className="h-4 w-4 opacity-60" />
                </Button>
              </div>
            </div>
          </motion.form>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
