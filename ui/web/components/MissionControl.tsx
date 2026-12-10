"use client"
import { AnimatePresence, motion } from "framer-motion"
import { AlertTriangle, Check, FileWarning, Network, Package, Send } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { get, Kind, KIND, post, runLabel, spring, usePoll } from "@/lib/api"
import { Button, cx, Empty, PageHead, RunPicker, Sheet, Spinner, StopJob, Verdict } from "./ui"
import { Console } from "./LiveRun"
import { bundleState, mcIndex, NowCard, ResultsFile, SendQueue, StatePill } from "./McProgress"
import { TimelineExplorer, TimelineFocus } from "./DocumentsTimeline"

// List bundles for the selected run and let the user choose and send them.
export function MissionControl({ names, job, focus }: { names: any; job: any; focus: string | null }) {
  const runs = usePoll(() => get("mc/runs"), 6000)
  const [run, setRun] = useState<string | null>(focus)
  useEffect(() => {
    const list = runs.data || []
    if (list.length && (!run || !list.some((r: any) => r.name === run))) setRun(list[0].name)
  }, [runs.data])
  const view = usePoll(() => (run ? get(`mc/run?name=${run}`) : Promise.resolve(null)), 2000, [run])
  const [sel, setSel] = useState<string[]>([])
  const [err, setErr] = useState("")
  const [sending, setSending] = useState(false)
  const [open, setOpen] = useState<any>(null)
  const [map, setMap] = useState<any>(null)
  const [onMap, setOnMap] = useState<TimelineFocus | null>(null)
  useEffect(() => setSel([]), [run])
  useEffect(() => {                                     // the run's documents map: customer names + "show on map"
    let alive = true
    setMap(null)
    if (run) get(`map?run=${run}`).then((m) => alive && setMap(m?.customers?.length ? m : null)).catch(() => {})
    return () => { alive = false }
  }, [run])
  const ix = useMemo(() => (view.data ? mcIndex(view.data) : null), [view.data])
  const nameOf = (cust: string) => (map?.customers || []).find((c: any) => c.client_number === cust)?.client_names?.[0]

  const bundles: any[] = view.data?.bundles || []
  const sendable = bundles.filter((b) => b.state === "unsent" || b.result?.outcome === "failed")
  const busy = job && job.code === null
  const chosen = bundles.filter((b) => sel.includes(b.gid))
  const mb = chosen.reduce((s, b) => s + b.mb, 0)
  const tally = bundles.reduce((t: any, b) => (b.result ? { ...t, [b.result.kind]: (t[b.result.kind] || 0) + 1 } : t), {})

  const send = async () => {
    setSending(true)
    setErr("")
    try {
      // only what can still be sent (a bundle sent meanwhile from the console is never sent twice)
      await post("send", { run, groups: sel.filter((g) => sendable.some((b) => b.gid === g)) })
      setSel([])
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setSending(false)
    }
  }

  if (runs.data && !runs.data.length)
    return (
      <>
        <PageHead eyebrow="Mission Control" title="No bundles yet" />
        <Empty icon={<Package className="h-6 w-6" />} title="A full run prepares the bundles" text="Each bundle is one customer and one Sub Worktype. Once a full run has finished every case, its bundles appear here to send." />
      </>
    )

  return (
    <div className="pb-28">
      <PageHead eyebrow="Mission Control" title="Bundles for review"
        sub="One customer + one Sub Worktype per bundle, biggest first. Choose which to send: up to 2 Mission Control runs go at once (big bundles convert while the one before is reviewed), and every result is read back."
        right={Object.keys(tally).length ? (
          <div className="flex gap-2">{(["pass", "review", "fail"] as Kind[]).filter((k) => tally[k]).map((k) => <Verdict key={k} kind={k}>{tally[k]} {KIND[k].label.toLowerCase()}</Verdict>)}</div>
        ) : null}
      />
      {job?.kind === "send" && (busy || job.stopRequested) && <div className="card mb-4 flex items-center justify-between gap-3 p-4">
        <p role="status" className="text-sm text-ink-2">{job.stopRequested ?
          (busy ? "Stopping the send. Any accepted bundle continues in Mission Control." :
            "Send stopped. You can send more bundles. Any accepted bundle continues in Mission Control.") :
          job.label}</p>
        {busy && <StopJob key={job.id} job={job} />}
      </div>}
      <RunPicker id="mc" runs={(runs.data || []).map((r: any) => ({ name: r.name, label: runLabel(r.name), hint: `${r.sent}/${r.bundles}` }))} value={run} onChange={setRun} />
      {run && view.data && <div className="mb-4"><ResultsFile run={run} wb={view.data.workbook} /></div>}

      <SendQueue mc={view.data} nameOf={nameOf} />
      <AnimatePresence initial={false}>
        {ix?.live.map((b) => (
          <motion.div key={b.gid} initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={spring} className="mb-4">
            <NowCard b={b} client={nameOf(b.client)} onMap={map ? () => setOnMap({ gid: b.gid }) : undefined}
              account={(iid) => map?.instructions?.[iid]?.client_account_number} />
          </motion.div>
        ))}
      </AnimatePresence>

      <div className="card overflow-hidden">
        <div className="grid grid-cols-[44px_1fr_90px_60px_60px_230px] items-center gap-3 border-b border-line px-5 py-3 text-[12px] font-medium text-ink-3">
          <SelectBox on={sendable.length > 0 && sendable.every((b) => sel.includes(b.gid))} some={sel.length > 0}
            onClick={() => setSel(sel.length ? [] : sendable.map((b) => b.gid))} disabled={!sendable.length || busy} label="Choose every bundle not sent yet" />
          <span>Customer · Sub Worktype</span><span className="text-right">Size</span><span className="text-right">Docs</span><span className="text-right">Cases</span><span>Status</span>
        </div>
        {!view.data && <div className="space-y-px p-2">{[0, 1, 2].map((i) => <div key={i} className="shimmer h-14 rounded-xl opacity-40" />)}</div>}
        {bundles.map((b, i) => {
          const can = b.state === "unsent" || b.result?.outcome === "failed"
          const on = sel.includes(b.gid)
          const now = b.state === "reviewing"
          const name = nameOf(b.client)
          return (
            <motion.div key={b.gid} layout="position" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ ...spring, delay: Math.min(i, 15) * 0.025 }}
              className={cx("group relative grid grid-cols-[44px_1fr_90px_60px_60px_230px] items-center gap-3 px-5 py-3.5 transition-colors duration-300",
                now ? "bg-sky/[.08]" : on ? "bg-sky/[.06]" : "hover:bg-canvas/70", i && "border-t border-line")}>
              {now && <span className="shimmer absolute inset-y-0 left-0 w-[3px]" />}
              <SelectBox on={on} disabled={!can || busy} onClick={() => setSel((s) => (s.includes(b.gid) ? s.filter((g) => g !== b.gid) : [...s, b.gid]))} label={`Choose ${name || b.client} - ${b.sub}`} />
              <div className="flex min-w-0 items-center gap-2">
                <div className="min-w-0">
                  <div className="truncate text-[14px] font-medium">{b.client ? <>{name || b.client} <span className="text-ink-3">·</span> {b.sub}</> : b.gid}</div>
                  <div className="mt-0.5 flex items-center gap-2 text-[12px] text-ink-3">
                    {name && <span className="font-mono">{b.client}</span>}
                    {b.big && <span className="text-review">backup route (over {view.data.limit} MB)</span>}
                    {b.route && <span>{b.route}{b.seconds ? ` · ${Math.round(+b.seconds / 60)} min` : ""}</span>}
                  </div>
                </div>
                {map && (
                  <button onClick={() => setOnMap({ gid: b.gid })} aria-label="Show on the map" title="Show on the map"
                    className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-ink-3 opacity-0 transition-opacity group-hover:opacity-100 hover:bg-ink/5 hover:text-deep focus-visible:opacity-100">
                    <Network className="h-4 w-4" />
                  </button>
                )}
              </div>
              <span className="tabular text-right text-[13.5px]">{b.mb.toFixed(2)} MB</span>
              <span className="tabular text-right text-[13.5px] text-ink-2">{b.documents ?? "?"}</span>
              <span className="tabular text-right text-[13.5px] text-ink-2">{b.instructions.length || "?"}</span>
              <div><Status b={b} onOpen={() => setOpen(b)} /></div>
            </motion.div>
          )
        })}
        {view.data?.held?.length > 0 && (
          <div className="flex items-center gap-2 border-t border-line bg-review/[.06] px-5 py-3 text-[13px] text-review">
            <AlertTriangle className="h-4 w-4" /> {view.data.held.length} bundle{view.data.held.length === 1 ? "" : "s"} held - failed a check before sending, never sent.
          </div>
        )}
      </div>
      {busy && job.kind === "send" && <div className="mt-6"><Console lines={job.lines || []} /></div>}

      {/* the send bar: rises once something is chosen */}
      <AnimatePresence>
        {sel.length > 0 && (
          <motion.div initial={{ y: 90, opacity: 0, filter: "blur(8px)" }} animate={{ y: 0, opacity: 1, filter: "blur(0px)" }} exit={{ y: 90, opacity: 0, filter: "blur(8px)" }}
            transition={{ type: "spring", bounce: 0, duration: 0.42 }}
            className="glass fixed bottom-8 left-[calc(50%+var(--side-half,136px))] z-30 flex -translate-x-1/2 items-center gap-6 rounded-[22px] py-3 pr-3 pl-6 shadow-[var(--float)]">
            <div className="text-[14px]"><span className="font-semibold">{sel.length}</span> bundle{sel.length === 1 ? "" : "s"} · <span className="tabular">{mb.toFixed(2)} MB</span></div>
            {err && <span className="max-w-xs text-[13px] text-fail">{err}</span>}
            <Button onClick={send} disabled={sending || busy}>{sending ? <Spinner /> : <Send className="h-4 w-4" />} Send to Mission Control</Button>
          </motion.div>
        )}
      </AnimatePresence>

      <ResultSheet run={run} b={open} onClose={() => setOpen(null)} inst={map?.instructions} name={open ? nameOf(open.client) : undefined} />
      {onMap && run && <TimelineExplorer run={run} system1={names?.system1 || "System 1"}
        focus={onMap} mc={ix} onClose={() => setOnMap(null)} />}
    </div>
  )
}

// Show the current selection, partial selection or unavailable state for a bundle.
function SelectBox({ on, some, disabled, onClick, label }: { on: boolean; some?: boolean; disabled?: boolean; onClick: () => void; label: string }) {
  return (
    <button onClick={onClick} disabled={disabled} aria-pressed={on} aria-label={label}
      className={cx("grid h-[22px] w-[22px] place-items-center rounded-[7px] transition-colors duration-150", on ? "bg-deep" : "bg-white shadow-[inset_0_0_0_1.5px_rgb(17_26_74/.2)]", disabled && "opacity-30")}>
      <AnimatePresence>
        {(on || some) && (
          <motion.span initial={{ scale: 0.4, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.4, opacity: 0 }} transition={{ type: "spring", bounce: 0.35, duration: 0.3 }}>
            {on ? <Check className="h-3.5 w-3.5 text-white" strokeWidth={3.2} /> : <span className="block h-[2px] w-2.5 rounded bg-deep" />}
          </motion.span>
        )}
      </AnimatePresence>
    </button>
  )
}

// Show where the bundle has reached and open details when available.
function Status({ b, onOpen }: { b: any; onOpen: () => void }) {
  if (b.state === "result" && b.result) {
    const counts = Object.entries(b.result.statuses || {}).map(([k, v]) => `${v} ${k}`).join(", ")
    return (
      <button onClick={onOpen} className="flex min-w-0 items-center gap-2 rounded-full text-left transition-opacity hover:opacity-80" title="See the result">
        <Verdict kind={b.result.kind} />
        <span className="truncate text-[12px] text-ink-3">{b.result.outcome === "reviewed" ? counts : "failed"}</span>
      </button>
    )
  }
  return <StatePill s={bundleState(b)} since={b.sentAt} />
}

// Show the review findings and related details for one bundle.
function ResultSheet({ run, b, onClose, inst, name }: { run: string | null; b: any; onClose: () => void; inst?: Record<string, any>; name?: string }) {
  const [r, setR] = useState<any>(null)
  useEffect(() => {
    setR(null)
    if (b && run) get(`mc/result?run=${run}&gid=${b.gid}`).then(setR).catch(() => setR({ error: "The result could not be read." }))
  }, [b?.gid, run])
  const instructions: any[] = r?.review?.instructions || []
  return (
    <Sheet open={!!b} onClose={onClose} title={b && (
      <div className="flex items-start justify-between gap-6">
        <div>
          <div className="eyebrow text-deep">Mission Control result</div>
          <div className="title mt-1 text-[24px] font-medium">{b.client ? `${name || b.client} · ${b.sub}` : b.gid}</div>
          <div className="mt-1 text-[13px] text-ink-3">{b.instructions.length} instruction{b.instructions.length === 1 ? "" : "s"} · {b.documents ?? "?"} documents · {b.mb.toFixed(2)} MB{b.route ? ` · ${b.route}` : ""}</div>
        </div>
        {b.result && <Verdict kind={b.result.kind} />}
      </div>
    )}>
      {!r ? <div className="flex items-center gap-2 py-6 text-ink-2"><Spinner /> Reading the result…</div> : (
        <div className="space-y-4">
          {r.fileWarning && r.fileWarning !== "none" && (
            <div className="flex gap-3 rounded-2xl bg-review/10 p-4 text-[14px] text-review"><FileWarning className="h-5 w-5 shrink-0" />{r.fileWarning}</div>
          )}
          {r.error && <div className="rounded-2xl bg-fail/10 p-4 text-[14px] text-fail">{r.error}</div>}
          {instructions.map((ins, i) => {
            const s = String(ins.status || "").toLowerCase()
            const kind: Kind = ["fail", "failed", "incorrect"].includes(s) ? "fail" : ["pass", "passed", "correct", ""].includes(s) ? "pass" : "review"
            const { status, instructionId, ...rest } = ins
            return (
              <motion.div key={instructionId || i} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ ...spring, delay: i * 0.05 }} className="rounded-3xl bg-canvas p-5">
                <div className="flex items-center justify-between gap-4">
                  <span className="truncate font-mono text-[13px]">{inst?.[instructionId]?.client_account_number || instructionId || `Instruction ${i + 1}`}</span>
                  <Verdict kind={kind}>{String(status || KIND[kind].label)}</Verdict>
                </div>
                <div className="mt-3 space-y-3"><Fields obj={rest} /></div>
              </motion.div>
            )
          })}
          {r.review && !instructions.length && <Fields obj={r.review} />}
        </div>
      )}
    </Sheet>
  )
}

/** Whatever the review returns, readable: text as text, lists as lists, objects as labelled groups. */
function Fields({ obj }: { obj: any }) {
  if (obj == null || obj === "") return null
  if (typeof obj !== "object") return <p className="text-[14px] leading-relaxed text-ink-2 whitespace-pre-wrap">{String(obj)}</p>
  if (Array.isArray(obj))
    return (
      <ul className="space-y-2">
        {obj.map((x, i) => (
          <li key={i} className="rounded-2xl bg-white p-3.5 text-[14px] shadow-[var(--lift)]">
            {typeof x === "object" ? <div className="space-y-1.5"><Fields obj={x} /></div> : String(x)}
          </li>
        ))}
      </ul>
    )
  return (
    <>
      {Object.entries(obj).filter(([, v]) => v != null && v !== "" && !(Array.isArray(v) && !v.length)).map(([k, v]) => (
        <div key={k}>
          <div className="eyebrow mb-1 text-ink-3">{k.replace(/([a-z])([A-Z])/g, "$1 $2")}</div>
          <Fields obj={v} />
        </div>
      ))}
    </>
  )
}
