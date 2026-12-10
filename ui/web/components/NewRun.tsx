"use client"
import { AnimatePresence, motion } from "framer-motion"
import { ArrowLeft, ArrowRight, Check, FileSpreadsheet, History, Play, RotateCcw, SkipForward, UploadCloud } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { MODES, named, post, spring } from "@/lib/api"
import { AutoHeight, Button, Chip, cx, PageHead, Spinner } from "./ui"

const STEPS = ["BAM Report", "What to run", "Which cases", "Done before", "Start"]
const CHOICES: { k: string; t: string; d: string }[] = [
  { k: "all", t: "Every case", d: "All cases in the report" },
  { k: "first", t: "The first few", d: "You say how many" },
  { k: "one", t: "Just one case", d: "Pick its RequestId" },
  { k: "ids", t: "Cases I paste in", d: "RequestIds, one per line" },
  { k: "client", t: "By client", d: "Client Number" },
  { k: "account", t: "By account", d: "Client Account Number" },
  { k: "type", t: "By type", d: "Sub Worktype" },
  { k: "fund", t: "By fund", d: "Fund" },
  { k: "source", t: "Email or post", d: "Source" },
  { k: "received", t: "Received between", d: "Two dates" },
]

const toUk = (iso: string) => (iso ? iso.split("-").reverse().join("/") : "")
const toIso = (uk?: string) => (uk ? uk.split("/").reverse().join("-") : "")

// Guide the user through choosing a report, selecting the work and starting the run.
export function NewRun({ overview, busy, onStarted }: { overview: any; busy: boolean; onStarted: () => void }) {
  const names = overview?.names
  const [step, setStep] = useState(0)
  const [dir, setDir] = useState(1)
  const [report, setReport] = useState<string | null>(null)
  const [info, setInfo] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState("")
  const [mode, setMode] = useState("full")
  const [sendToo, setSendToo] = useState(false)
  const [choice, setChoice] = useState("all")
  const [first, setFirst] = useState(5)
  const [one, setOne] = useState("")
  const [ids, setIds] = useState("")
  const [vals, setVals] = useState<string[]>([])
  const [from, setFrom] = useState("")
  const [to, setTo] = useState("")
  const [scope, setScope] = useState<any>(null)
  const [scopeErr, setScopeErr] = useState("")
  const [again, setAgain] = useState<"again" | "skip">("again")
  const [deletePrevious, setDeletePrevious] = useState(false)
  const [confirmation, setConfirmation] = useState("")
  const [starting, setStarting] = useState(false)

  useEffect(() => {
    if (!report && overview?.reports?.[0]) setReport(overview.reports[0].name)
  }, [overview?.reports?.[0]?.name])

  useEffect(() => {
    if (!report) return
    setLoading(true)
    setErr("")
    setInfo(null)
    post("inspect", { report }).then(setInfo).catch((e) => setErr(e.message)).finally(() => setLoading(false))
  }, [report])

  useEffect(() => setVals([]), [choice])
  useEffect(() => {
    if (info?.lists?.received) {
      setFrom(toIso(info.lists.received.from))
      setTo(toIso(info.lists.received.to))
    }
    if (info?.sample?.[0]) setOne(info.sample[0].iid)
  }, [info])

  const scopeText = useMemo(() => {
    if (choice === "all") return "all"
    if (choice === "first") return `first:${first}`
    if (choice === "one") return `one:${one}`
    if (choice === "ids") return `ids:${ids.split(/[\s,;]+/).filter(Boolean).join(",")}`
    if (choice === "received") return `received:${toUk(from)}-${toUk(to)}`
    return `${choice}:${vals.join(",")}`
  }, [choice, first, one, ids, vals, from, to])

  useEffect(() => {
    if (!report || !info) return
    const t = setTimeout(() => {
      post("scope", { report, scope: scopeText, mode })
        .then((s) => { setScope(s); setScopeErr("") })
        .catch((e) => { setScope(null); setScopeErr(e.message) })
    }, 220)
    return () => clearTimeout(t)
  }, [scopeText, report, info, mode])

  useEffect(() => {
    setDeletePrevious(false)
    setConfirmation("")
  }, [scopeText, mode, report, again])
  const deleteOnStart = !!scope?.done && again === "again" && deletePrevious
  const canNext = [!!info && !loading, !!mode, !!scope && scope.count > 0, true, !busy][step]
  const goStep = (n: number) => { setDir(n > step ? 1 : -1); setStep(n) }
  const start = async () => {
    setStarting(true)
    setErr("")
    try {
      await post("start", { mode, report, scope: scopeText, again, deletePrevious: deleteOnStart, confirmation,
        sendToo: mode === "full" && sendToo,
        label: `${named(MODES[mode].title, names)} · ${scope?.label ?? ""}` })
      onStarted()
    } catch (e: any) {
      setErr(e.message)
      setStarting(false)
    }
  }

  const summary = [
    report ?? "—",
    named(MODES[mode].title, names) + (mode === "full" && sendToo ? " · send at the end" : ""),
    scope ? `${scope.label} · ${scope.count} case${scope.count === 1 ? "" : "s"}` : "—",
    scope?.done ? (again === "again" ? `Run ${scope.done} again · ${deleteOnStart ? "Delete replaced files" : "Archive replaced files"}` :
      `Skip ${scope.done}`) : "None before",
  ]

  return (
    <div>
      <PageHead eyebrow="New run" title="Start the daily review" sub="The same questions as the console, one at a time. Nothing starts until you press Start - and nothing is retrieved until you sign in to the systems Edge." />
      {busy && (
        <div className="mb-6 rounded-2xl bg-review/10 px-5 py-3 text-[14px] text-review">A run is going right now. You can prepare the next one, but Start waits until it ends.</div>
      )}

      {/* the trail: each answer so far, click to go back to it */}
      <div className="mb-6 flex items-center gap-2">
        {STEPS.map((s, i) => (
          <button key={s} onClick={() => i < step && goStep(i)} disabled={i >= step}
            className={cx("group relative flex h-11 min-w-0 flex-1 items-center gap-2.5 rounded-2xl px-3.5 text-left transition-colors",
              i === step ? "text-ink" : i < step ? "text-ink-2 hover:bg-surface/70" : "text-ink-3")}>
            {i === step && <motion.span layoutId="step-pill" transition={spring} className="absolute inset-0 rounded-2xl bg-surface shadow-[var(--lift)]" />}
            <span className={cx("relative grid h-6 w-6 shrink-0 place-items-center rounded-full text-[12px] font-semibold transition-colors",
              i < step ? "bg-deep text-white" : i === step ? "bg-ink text-night" : "bg-ink/8 text-ink-3")}>
              {i < step ? <Check className="h-3.5 w-3.5" strokeWidth={3} /> : i + 1}
            </span>
            <span className="relative min-w-0">
              <span className="block text-[13px] font-semibold">{s}</span>
              {i < step && <span className="block truncate text-[11.5px] text-ink-3">{summary[i]}</span>}
            </span>
          </button>
        ))}
      </div>

      <div className="card relative min-h-[460px] overflow-hidden">
        <AutoHeight>
        <AnimatePresence mode="popLayout" initial={false} custom={dir}>
          <motion.div key={step} custom={dir}
            variants={{ enter: (d: number) => ({ x: d * 48, opacity: 0, filter: "blur(4px)" }), center: { x: 0, opacity: 1, filter: "blur(0px)" }, exit: (d: number) => ({ x: d * -48, opacity: 0, filter: "blur(4px)" }) }}
            initial="enter" animate="center" exit="exit" transition={spring}
            className="p-8">
            {step === 0 && <StepReport overview={overview} report={report} setReport={setReport} info={info} loading={loading} err={err} />}
            {step === 1 && <StepMode names={names} mode={mode} setMode={setMode} sendToo={sendToo} setSendToo={setSendToo} mcReady={!!overview?.mc?.combined} />}
            {step === 2 && (
              <StepCases info={info} choice={choice} setChoice={setChoice} first={first} setFirst={setFirst} one={one} setOne={setOne}
                ids={ids} setIds={setIds} vals={vals} setVals={setVals} from={from} setFrom={setFrom} to={to} setTo={setTo} scope={scope} scopeErr={scopeErr} />
            )}
            {step === 3 && <StepAgain scope={scope} again={again} setAgain={setAgain}
              deletePrevious={deletePrevious} setDeletePrevious={(value: boolean) => {
                setDeletePrevious(value)
                setConfirmation("")
              }} />}
            {step === 4 && <>
              <StepStart summary={summary} scope={scope} names={names} mode={mode} />
              {deleteOnStart && <label className="mt-5 grid max-w-sm gap-2 text-sm font-semibold text-fail">
                Type DELETE to permanently delete the files this run replaces
                <input value={confirmation} onChange={(e) => setConfirmation(e.target.value)} autoComplete="off" spellCheck={false}
                  className="field font-mono text-ink" />
              </label>}
            </>}
          </motion.div>
        </AnimatePresence>
        </AutoHeight>
      </div>

      <div className="mt-6 flex items-center justify-between">
        <Button kind="ghost" onClick={() => goStep(step - 1)} disabled={step === 0}><ArrowLeft className="h-4 w-4" /> Back</Button>
        {err && step === 4 && <span className="text-[14px] text-fail">{err}</span>}
        {step < 4 ? (
          <Button onClick={() => goStep(step + 1)} disabled={!canNext}>Next <ArrowRight className="h-4 w-4" /></Button>
        ) : (
          <Button size="lg" onClick={start} disabled={busy || starting || (deleteOnStart && confirmation !== "DELETE")}>
            {starting ? <Spinner /> : <Play className="h-4 w-4 fill-current" />} Start the run
          </Button>
        )}
      </div>
    </div>
  )
}

// Let the user choose or upload the BAM workbook that lists the cases.
function StepReport({ overview, report, setReport, info, loading, err }: any) {
  const [drag, setDrag] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [upErr, setUpErr] = useState("")
  const file = useRef<HTMLInputElement>(null)
  const upload = async (f?: File) => {
    if (!f) return
    setUploading(true)
    setUpErr("")
    try {
      const r = await post("upload", undefined, f)
      setReport(r.name)
    } catch (e: any) {
      setUpErr(e.message)
    } finally {
      setUploading(false)
    }
  }
  const reports = overview?.reports || []
  return (
    <div className="grid grid-cols-[1fr_340px] gap-8">
      <div>
        <h3 className="title text-[22px] font-medium">Which BAM Report?</h3>
        <p className="mt-1 text-[14px] text-ink-2">Choose an Excel .xlsx file starting with BAM or BAMInstances. The list starts with the newest file.</p>
        <div className="scroll-thin mt-5 max-h-[300px] space-y-1.5 overflow-y-auto pr-1">
          {reports.map((r: any, i: number) => (
            <button key={r.name} onClick={() => setReport(r.name)}
              className={cx("relative flex w-full items-center gap-3 rounded-2xl px-4 py-3 text-left transition-colors", report === r.name ? "" : "hover:bg-canvas")}>
              {report === r.name && <motion.span layoutId="report-pick" transition={spring} className="absolute inset-0 rounded-2xl bg-sky/10 ring-1 ring-sky/40" />}
              <FileSpreadsheet className="relative h-5 w-5 text-teal" strokeWidth={1.7} />
              <span className="relative flex-1 truncate text-[14px] font-medium">{r.name}</span>
              <span className="relative text-[12px] text-ink-3">{i === 0 ? "newest · " : ""}{new Date(r.mtime * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</span>
            </button>
          ))}
          {!reports.length && <p className="rounded-2xl bg-canvas px-4 py-6 text-[14px] text-ink-2">No BAM Report in {overview?.reportsFolder || "the BAM Reports folder"} yet - drop one here.</p>}
        </div>
      </div>
      <div className="flex flex-col gap-4">
        <motion.label
          onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files?.[0]) }}
          animate={{ scale: drag ? 1.02 : 1 }} transition={spring}
          className={cx("flex h-40 cursor-pointer flex-col items-center justify-center rounded-3xl border-[1.5px] border-dashed text-center transition-colors",
            drag ? "border-sky bg-sky/8" : "border-ink/15 hover:border-ink/25")}>
          <input ref={file} type="file" accept=".xlsx" className="hidden" onChange={(e) => {
            const selected = e.target.files?.[0]
            e.target.value = ""
            upload(selected)
          }} />
          {uploading ? <Spinner className="h-6 w-6 text-deep" /> : <UploadCloud className={cx("h-7 w-7 transition-colors", drag ? "text-deep" : "text-ink-3")} strokeWidth={1.5} />}
          <span className="mt-2 text-[14px] font-medium">{drag ? "Drop to add it" : "Drop a BAM Report here"}</span>
          <span className="text-[12px] text-ink-3">or click to choose · copied into the BAM Reports folder</span>
        </motion.label>
        {upErr && <p className="text-[13px] text-fail">{upErr}</p>}
        <div className="rounded-3xl bg-canvas p-5">
          {loading ? (
            <div className="flex items-center gap-2 text-[14px] text-ink-2"><Spinner /> Reading the report…</div>
          ) : err ? (
            <p className="text-[14px] text-fail">{err}</p>
          ) : info ? (
            <div>
              <div className="text-[34px] font-semibold tracking-[-0.03em] tabular">{info.cases}</div>
              <div className="text-[14px] text-ink-2">cases can be reviewed</div>
              <div className="mt-3 text-[13px] text-ink-3">{info.excluded.length} row{info.excluded.length === 1 ? "" : "s"} excluded automatically (Voided, repeated or no account)</div>
              {info.warnings.map((w: string) => <p key={w} className="mt-2 text-[12.5px] text-review">Note: {w}</p>)}
            </div>
          ) : <p className="text-[14px] text-ink-3">Choose a report.</p>}
        </div>
      </div>
    </div>
  )
}

// Let the user decide which parts of the daily review to run.
function StepMode({ names, mode, setMode, sendToo, setSendToo, mcReady }: any) {
  return (
    <div>
      <h3 className="title text-[22px] font-medium">What should this run do?</h3>
      <p className="mt-1 text-[14px] text-ink-2">{named("{s1} and {s2} always work side by side when both are in the run.", names)}</p>
      <div className="mt-6 grid grid-cols-2 gap-3">
        {Object.entries(MODES).map(([k, m]) => (
          <button key={k} onClick={() => setMode(k)} className="relative rounded-3xl p-5 text-left">
            <span className={cx("absolute inset-0 rounded-3xl transition-shadow duration-200", mode === k ? "shadow-[0_0_0_2px_#d6d3cc,0_10px_30px_-12px_rgb(214_211_204/.35)]" : "shadow-[0_0_0_1px_rgb(255_255_255/.08)] hover:shadow-[0_0_0_1px_rgb(255_255_255/.16)]")} />
            <div className="relative flex items-start justify-between">
              <div>
                <div className="text-[16px] font-semibold tracking-[-0.01em]">{named(m.title, names)}</div>
                <div className="mt-1 text-[13.5px] text-ink-2">{named(m.text, names)}</div>
              </div>
              <span className={cx("grid h-5 w-5 place-items-center rounded-full border-[1.5px] transition-colors", mode === k ? "border-sky bg-sky" : "border-ink/20")}>
                {mode === k && <motion.span initial={{ scale: 0 }} animate={{ scale: 1 }} transition={{ type: "spring", bounce: 0.4, duration: 0.35 }} className="h-2 w-2 rounded-full bg-surface" />}
              </span>
            </div>
          </button>
        ))}
      </div>
      <AnimatePresence initial={false}>
        {mode === "full" && (
          <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring} className="overflow-hidden">
            <button onClick={() => mcReady && setSendToo(!sendToo)} disabled={!mcReady}
              className={cx("mt-5 flex w-full items-center gap-4 rounded-3xl bg-canvas px-5 py-4 text-left", !mcReady && "opacity-50")}>
              <Switch on={sendToo && mcReady} />
              <div>
                <div className="text-[15px] font-medium">Send to Mission Control when the bundles are ready</div>
                <div className="text-[13px] text-ink-3">{mcReady ? "Every bundle of this run goes at the end (2 runs at most at once; big bundles start converting during the downloads), with the token file's tokens. Off = prepare only (send later from Mission Control)." : "Mission Control has no address yet - add it in setup (Run.cmd setup)."}</div>
              </div>
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

export function Switch({ on }: { on: boolean }) {
  return (
    <span className={cx("relative h-[30px] w-[50px] shrink-0 rounded-full transition-colors duration-200", on ? "bg-pass" : "bg-ink/15")}>
      <motion.span layout transition={{ type: "spring", bounce: 0.25, duration: 0.35 }}
        className={cx("absolute top-[3px] h-6 w-6 rounded-full bg-surface shadow-[0_2px_6px_rgb(0_0_0/.2)]", on ? "right-[3px]" : "left-[3px]")} />
    </span>
  )
}

// Choose the cases to include from the selected report.
function StepCases({ info, choice, setChoice, first, setFirst, one, setOne, ids, setIds, vals, setVals, from, setFrom, to, setTo, scope, scopeErr }: any) {
  const [q, setQ] = useState("")
  const list = Array.isArray(info?.lists?.[choice]) ? info.lists[choice] : []   // lists.received is a {from, to} range
  const shown = list.filter((e: any) => !q || (e.value + " " + e.label).toLowerCase().includes(q.toLowerCase())).slice(0, 80)
  return (
    <div className="grid grid-cols-[280px_1fr] gap-8">
      <div className="space-y-0.5">
        {CHOICES.map((c) => (
          <button key={c.k} onClick={() => setChoice(c.k)} className="relative flex w-full items-center rounded-xl px-3.5 py-2.5 text-left">
            {choice === c.k && <motion.span layoutId="choice-pill" transition={spring} className="absolute inset-0 rounded-xl bg-sky/10 ring-1 ring-sky/40" />}
            <span className="relative flex-1">
              <span className="block text-[14px] font-medium">{c.t}</span>
              <span className="block text-[12px] text-ink-3">{c.d}</span>
            </span>
          </button>
        ))}
      </div>
      <div className="flex min-h-[380px] flex-col">
        <div className="flex-1">
          {choice === "all" && <Hint>Every case of the report that can be reviewed ({info?.cases ?? 0}).</Hint>}
          {choice === "first" && (
            <div>
              <Hint>How many, from the top of the report?</Hint>
              <div className="mt-4 flex items-center gap-3">
                <Button kind="ghost" onClick={() => setFirst(Math.max(1, first - 1))}>−</Button>
                <input type="number" min={1} value={first} onChange={(e) => setFirst(Math.max(1, +e.target.value || 1))}
                  className="tabular h-12 w-28 rounded-2xl bg-canvas text-center text-[22px] font-semibold outline-none ring-1 ring-line focus:ring-2 focus:ring-sky" />
                <Button kind="ghost" onClick={() => setFirst(first + 1)}>+</Button>
              </div>
            </div>
          )}
          {choice === "one" && (
            <div>
              <Hint>Pick the case.</Hint>
              <div className="scroll-thin mt-4 max-h-[300px] space-y-1 overflow-y-auto pr-1">
                {(info?.sample || []).map((c: any) => (
                  <button key={c.iid} onClick={() => setOne(c.iid)} className={cx("flex w-full items-center gap-3 rounded-xl px-3 py-2 text-left text-[13px]", one === c.iid ? "bg-sky/10 ring-1 ring-sky/40" : "hover:bg-canvas")}>
                    <span className="font-mono text-ink-2">{c.account}</span>
                    <span className="flex-1 truncate">{c.clientName || c.client}</span>
                    <span className="truncate text-ink-3">{c.sub}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {choice === "ids" && (
            <div>
              <Hint>Paste the RequestIds - one per line (or separated by commas).</Hint>
              <textarea value={ids} onChange={(e) => setIds(e.target.value)} rows={9} spellCheck={false}
                className="mt-4 w-full resize-none rounded-2xl bg-canvas p-4 font-mono text-[13px] outline-none ring-1 ring-line focus:ring-2 focus:ring-sky" />
            </div>
          )}
          {["client", "account", "type", "fund", "source"].includes(choice) && (
            <div>
              <div className="flex items-center justify-between">
                <Hint>Choose one or more.</Hint>
                {list.length > 8 && <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter" className="h-9 w-48 rounded-xl bg-canvas px-3 text-[13px] outline-none ring-1 ring-line focus:ring-2 focus:ring-sky" />}
              </div>
              <div className="scroll-thin mt-4 flex max-h-[300px] flex-wrap content-start gap-2 overflow-y-auto">
                {shown.map((e: any) => {
                  const on = vals.includes(e.value)
                  return (
                    <motion.button key={e.value} whileTap={{ scale: 0.96 }} onClick={() => setVals(on ? vals.filter((v: string) => v !== e.value) : [...vals, e.value])}
                      className={cx("inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[13px] transition-colors", on ? "bg-ink text-night" : "bg-canvas text-ink-2 hover:bg-ink/8")}>
                      {on && <Check className="h-3.5 w-3.5" strokeWidth={3} />}
                      <span className="font-medium">{e.value}</span>
                      {e.label && <span className={on ? "text-night/60" : "text-ink-3"}>{e.label}</span>}
                      <span className={cx("tabular", on ? "text-night/60" : "text-ink-3")}>{e.count}</span>
                    </motion.button>
                  )
                })}
              </div>
            </div>
          )}
          {choice === "received" && (
            <div>
              <Hint>From / to (both days included). The report spans {info?.lists?.received ? `${info.lists.received.from} – ${info.lists.received.to}` : "no dates"}.</Hint>
              <div className="mt-4 flex items-center gap-3">
                <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="h-12 rounded-2xl bg-canvas px-4 text-[15px] outline-none ring-1 ring-line focus:ring-2 focus:ring-sky" />
                <span className="text-ink-3">to</span>
                <input type="date" value={to} onChange={(e) => setTo(e.target.value)} className="h-12 rounded-2xl bg-canvas px-4 text-[15px] outline-none ring-1 ring-line focus:ring-2 focus:ring-sky" />
              </div>
            </div>
          )}
        </div>
        <div className="mt-6 flex items-center gap-4 rounded-3xl bg-canvas px-5 py-4">
          <div className="text-[30px] font-semibold tracking-[-0.03em]"><CountText n={scope?.count ?? 0} /></div>
          <div className="min-w-0 flex-1">
            <div className="text-[14px] font-medium">{scope ? scope.label : "No case matches yet"}</div>
            {scopeErr ? <div className="text-[13px] text-review">{scopeErr}</div> :
              scope?.notes?.map((n: string) => <div key={n} className="truncate text-[12.5px] text-ink-3">{n}</div>)}
          </div>
        </div>
      </div>
    </div>
  )
}

function CountText({ n }: { n: number }) {
  return (
    <AnimatePresence mode="popLayout" initial={false}>
      <motion.span key={n} className="tabular inline-block" initial={{ y: 14, opacity: 0, filter: "blur(4px)" }} animate={{ y: 0, opacity: 1, filter: "blur(0px)" }} exit={{ y: -14, opacity: 0, filter: "blur(4px)" }} transition={{ type: "spring", bounce: 0, duration: 0.3 }}>
        {n}
      </motion.span>
    </AnimatePresence>
  )
}

// Ask what to do when the chosen cases have already been worked on.
function StepAgain({ scope, again, setAgain, deletePrevious, setDeletePrevious }: any) {
  if (!scope?.done)
    return (
      <div className="flex h-[380px] flex-col items-center justify-center text-center">
        <div className="grid h-14 w-14 place-items-center rounded-2xl bg-pass/10 text-pass"><Check className="h-6 w-6" strokeWidth={2.5} /></div>
        <h3 className="title mt-5 text-[22px] font-medium">None of these cases was done before</h3>
        <p className="mt-1 text-[14px] text-ink-2">Every chosen case is new for this run's systems.</p>
      </div>
    )
  return (
    <div>
      <div className="flex items-center gap-2 text-review"><History className="h-5 w-5" /><span className="eyebrow">Already done before</span></div>
      <h3 className="title mt-3 text-[22px] font-medium">{scope.done} of the {scope.count} chosen cases were done before</h3>
      <p className="mt-1 text-[14px] text-ink-2">From the already-done log: downloaded, captured or sent to Mission Control in an earlier run.</p>
      <div className="mt-6 grid grid-cols-2 gap-3">
        {[
          { k: "again", icon: RotateCcw, t: "Run them all again", d: "Earlier files are archived by default." },
          { k: "skip", icon: SkipForward, t: "Skip them", d: "A case already sent skips its whole bundle, so a bundle is never split." },
        ].map(({ k, icon: Icon, t, d }) => (
          <button key={k} onClick={() => setAgain(k)} className="relative rounded-3xl p-5 text-left">
            <span className={cx("absolute inset-0 rounded-3xl transition-shadow", again === k ? "shadow-[0_0_0_2px_#d6d3cc]" : "shadow-[0_0_0_1px_rgb(255_255_255/.08)]")} />
            <Icon className="relative h-5 w-5 text-deep" />
            <div className="relative mt-3 text-[16px] font-semibold">{t}</div>
            <div className="relative mt-1 text-[13px] text-ink-2">{d}</div>
          </button>
        ))}
      </div>
      {again === "again" && <label className="mt-5 flex items-start gap-3 rounded-2xl bg-fail/5 p-4">
        <input type="checkbox" checked={deletePrevious} onChange={(e) => setDeletePrevious(e.target.checked)}
          className="mt-1 accent-fail" />
        <span>
          <span className="block text-sm font-semibold">Permanently delete the previously fetched files this run replaces</span>
          <span className="mt-1 block text-xs text-ink-2">Applies to the selected cases and systems. You’ll confirm before starting.</span>
        </span>
      </label>}
    </div>
  )
}

// Summarise the choices before starting the work.
function StepStart({ summary, scope, names, mode }: any) {
  const rows = ["BAM Report", "What to run", "Which cases", "Done before"]
  return (
    <div className="grid grid-cols-[1fr_320px] gap-10">
      <div>
        <h3 className="title text-[22px] font-medium">Ready when you are</h3>
        <div className="mt-5 divide-y divide-line rounded-3xl bg-canvas">
          {rows.map((r, i) => (
            <div key={r} className="flex items-center gap-4 px-5 py-3.5">
              <span className="w-32 shrink-0 text-[13px] text-ink-3">{r}</span>
              <span className="text-[14px] font-medium">{summary[i]}</span>
            </div>
          ))}
        </div>
      </div>
      <div className="rounded-3xl bg-gradient-to-br from-[#3a3936] via-[#262624] to-[#1a1a1a] p-6 text-white shadow-[0_20px_50px_-20px_rgb(0_0_0/.8),0_0_0_1px_rgb(255_255_255/.08)]">
        <div className="eyebrow text-white/70">What happens next</div>
        <ol className="mt-4 space-y-3 text-[14px] leading-snug">
          {mode !== "s3" && <li>1. The systems Edge opens. Sign in to {[mode !== "s2" && (names?.system1 || "System 1"), mode !== "s1" && (names?.system2 || "System 2")].filter(Boolean).join(" and ")} there.</li>}
          <li>2. A card asks you to press Continue - the run starts once every sign-in check passes.</li>
          <li>3. Watch each case fill up on the live board; {scope?.count ?? 0} case{scope?.count === 1 ? "" : "s"} in this run.</li>
        </ol>
      </div>
    </div>
  )
}

function Hint({ children }: { children: React.ReactNode }) {
  return <p className="text-[15px] text-ink-2">{children}</p>
}
