"use client"
import { Check, FileText, Image, Mail, X } from "lucide-react"
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react"
import { get } from "@/lib/api"
import { arrangeTimeline, CARD_HEIGHT, CARD_WIDTH, dateLabel, dateTime, DOC_HEIGHT, LABEL_WIDTH } from "@/lib/timeline"
import type { Instruction, Timeline, TimelineDocument } from "@/lib/timeline"
import { instructionState, McIndex, StatePill } from "./McProgress"
import { Button, cx } from "./ui"

const ALL_DATES = "*"
const INPUT = "rounded-lg border border-line bg-surface px-3 py-2 text-[13px] text-ink shadow-[var(--lift)]"
// Turn the stored document origin labels into words reviewers can read.
const ORIGIN: Record<string, string> = {
  customer: "Probably from the customer",
  processor: "Probably uploaded by a processor",
  mixed: "Likely origin varies by instruction",
  unknown: "Origin unknown",
}
export type TimelineFocus = { customer?: string; id?: string; gid?: string }

// Give each column a readable date or range label.
function columnTitle(first: number, last: number) {
  if (!Number.isFinite(first)) return "Date unknown"
  const start = new Date(first * 60000).toISOString()
  const end = new Date(last * 60000).toISOString()
  return dateLabel(start.slice(0, 10), true) + " · " + start.slice(11, 16)
    + (first === last ? "" : " – " + end.slice(11, 16))
}

function DocIcon({ kind }: { kind: string }) {
  const Icon = kind === "email" ? Mail : kind === "image" ? Image : FileText
  return <span className="timeline-file-icon" data-kind={kind}><Icon className="size-4" aria-hidden="true" /></span>
}

// Show the selected customer's instructions and documents and let the reviewer narrow what is visible.
export function DocumentsTimeline({ data, mc, system1, focus, onCustomer }: {
  data: Timeline; mc: McIndex | null; system1: string; focus?: TimelineFocus; onCustomer?: (id: string) => void
}) {
  const byCustomer = useMemo(() => {
    const groups = new Map<string, Instruction[]>()
    for (const i of data.instructions) {
      const group = groups.get(i.cust) ?? []
      group.push(i)
      groups.set(i.cust, group)
    }
    return groups
  }, [data.instructions])
  const customers = useMemo(() => [...byCustomer.keys()].sort((a, b) => a.localeCompare(b, "en", { numeric: true })), [byCustomer])
  const focusedBundle = focus?.gid ? mc?.bundles.find((b) => b.gid === focus.gid) : undefined
  const [customer, setCustomer] = useState(() => [
    data.instructions.find((i) => i.id === focus?.id)?.cust, focusedBundle?.client, focus?.customer,
    data.instructions.find((i) => mc?.live.some((b) => b.instructions?.includes(i.id)))?.cust, customers[0],
  ].find((id) => byCustomer.has(id || "")) || "")
  const [customerInput, setCustomerInput] = useState("")
  const [invalidCustomer, setInvalidCustomer] = useState(false)
  const [sub, setSub] = useState("")
  const [day, setDay] = useState(ALL_DATES)
  const [hideVoided, setHideVoided] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [focused, setFocused] = useState<string[] | null>(() => {
    const group = byCustomer.get(customer) || []
    const ids = group.filter((i) => i.id === focus?.id || focusedBundle?.instructions?.includes(i.id)).map((i) => i.id)
    return ids.length ? ids : null
  })
  const [hover, setHover] = useState<{ instruction?: string; document?: string } | null>(null)
  const [pinned, setPinned] = useState<string | null>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const previewTrigger = useRef<HTMLButtonElement>(null)
  const filterId = useId()
  const instructions = byCustomer.get(customer) ?? []
  const byId = useMemo(() => new Map(instructions.map((i) => [i.id, i])), [instructions])
  const types = [...new Set(instructions.map((i) => i.sub))].sort()
  const days = [...new Set(instructions.map((i) => i.day))].sort((a, b) => (a || "~").localeCompare(b || "~"))
  const shown = useMemo(() => instructions.filter((i) =>
    (!sub || i.sub === sub) && (day === ALL_DATES || i.day === day) &&
    !(hideVoided && i.voided) && (!focused || focused.includes(i.id))), [instructions, sub, day, hideVoided, focused])
  const docs = useMemo(() => {
    const visible = new Set(shown.filter((i) => !i.voided).map((i) => i.id))
    return data.documents.filter((d) => d.in.some((id) => visible.has(id)))
      .map((d) => ({ ...d, in: d.in.filter((id) => byId.has(id)) }))
  }, [data.documents, shown, byId])
  const layout = useMemo(() => arrangeTimeline(shown, docs), [shown, docs])
  const preview = docs.find((d) => d.id === pinned)
  const active = hover || (preview ? { document: preview.id } : null)
  const lit = (link: { instruction: string; document: string }) =>
    active?.instruction === link.instruction || active?.document === link.document
  const relatedDocs = new Set(docs.filter((d) => d.id === active?.document || d.in.includes(active?.instruction ?? "")).map((d) => d.id))
  const relatedCards = new Set(docs.find((d) => d.id === active?.document)?.in ?? [])
  useEffect(() => { onCustomer?.(customer) }, [customer, onCustomer])

  useLayoutEffect(() => {
    const viewport = scroll.current
    const tile = previewTrigger.current
    if (!pinned || !viewport || !tile) return
    const bounds = viewport.getBoundingClientRect()
    const selectedTile = tile.getBoundingClientRect()
    if (selectedTile.right > bounds.left + viewport.clientWidth) {
      viewport.scrollLeft += selectedTile.right - bounds.left - viewport.clientWidth + 12
    }
  }, [pinned])

  function resetView() {
    setFocused(null)
    setSelected([])
    setPinned(null)
    setHover(null)
    scroll.current?.scrollTo(0, 0)
  }

  function closePreview() {
    setPinned(null)
    setHover(null)
    previewTrigger.current?.focus()
  }

  function customerLabel(id: string) {
    return id === "?" ? "Customer number unknown" : [id, data.customers[id]].filter(Boolean).join(" · ")
  }

  function chooseCustomer(value: string) {
    const query = value.trim().toLowerCase()
    if (!query) {
      setCustomerInput("")
      setInvalidCustomer(false)
      return
    }
    const exact = customers.find((id) => id.toLowerCase() === query || customerLabel(id).toLowerCase() === query)
    const matches = customers.filter((id) => customerLabel(id).toLowerCase().includes(query) ||
      byCustomer.get(id)?.some((i) => i.acc.toLowerCase() === query))
    const found = exact ?? (matches.length === 1 ? matches[0] : undefined)
    setInvalidCustomer(found === undefined)
    if (found === undefined) return
    setCustomer(found)
    setCustomerInput(customerLabel(found))
    setSub("")
    setDay(ALL_DATES)
    resetView()
  }

  if (!customers.length) return <p className="text-sm text-ink-3">This run has no instructions to show.</p>

  return (
    <section aria-label="Documents timeline" onKeyDown={(e) => {
      if (e.key !== "Escape" || e.defaultPrevented) return
      if (preview || focused || selected.length) {
        e.preventDefault()
        if (preview) closePreview()
        else resetView()
      }
    }}>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-xs font-semibold text-ink-2">Customer
          <input type="search" list={filterId + "-customers"} value={customerInput}
            placeholder={customerLabel(customer)} aria-invalid={invalidCustomer}
            aria-describedby={invalidCustomer ? filterId + "-error" : undefined}
            className={cx(INPUT, "w-64 max-w-full")} onChange={(e) => {
              const value = e.target.value
              setCustomerInput(value)
              setInvalidCustomer(false)
              if (customers.some((id) => customerLabel(id) === value)) chooseCustomer(value)
            }} onBlur={() => { if (customerInput && customerInput !== customerLabel(customer)) chooseCustomer(customerInput) }}
            onKeyDown={(e) => { if (e.key === "Enter") chooseCustomer(customerInput) }} />
          <datalist id={filterId + "-customers"}>
            {customers.map((id) => <option key={id} value={customerLabel(id)} />)}
          </datalist>
        </label>
        <label className="grid gap-1 text-xs font-semibold text-ink-2">Sub Worktype
          <select className={INPUT} value={sub} onChange={(e) => { setSub(e.target.value); resetView() }}>
            <option value="">All Sub Worktypes</option>
            {types.map((s) => <option key={s}>{s}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs font-semibold text-ink-2">Date received
          <select className={INPUT} value={day} onChange={(e) => { setDay(e.target.value); resetView() }}>
            <option value={ALL_DATES}>Every date</option>
            {days.map((d) => <option key={d} value={d}>{dateLabel(d, true)}</option>)}
          </select>
        </label>
        <label className="flex h-9 items-center gap-2 text-[13px] text-ink-2">
          <input type="checkbox" className="accent-deep" checked={hideVoided}
            onChange={(e) => { setHideVoided(e.target.checked); resetView() }} /> Hide voided
        </label>
      </div>
      {invalidCustomer && <p id={filterId + "-error"} role="status" className="mb-3 text-sm text-fail">Choose a matching customer or enter their customer number.</p>}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h2 className="min-w-0 break-words text-xl font-semibold">{customer === "?" ? customerLabel(customer) :
          [data.customers[customer], customer].filter(Boolean).join(" · ")}</h2>
        <div className="flex min-h-9 flex-wrap items-center gap-2">
          {selected.length > 0 && <Button onClick={() => {
            setFocused(selected); setSelected([]); setPinned(null); setHover(null); scroll.current?.scrollTo(0, 0)
          }}>Focus {selected.length} {selected.length === 1 ? "instruction" : "instructions"}</Button>}
          {(focused || selected.length > 0) && <Button onClick={resetView}>Clear focus</Button>}
          <span className="text-xs text-ink-3">{shown.length} of {instructions.length} instructions</span>
        </div>
      </div>
      {!data.hasMap && <p className="mb-3 text-[13px] text-ink-3">This run has no saved document map.</p>}
      <div className="timeline-workspace">
        {shown.length ? <div ref={scroll} className="timeline-scroll scroll-thin" tabIndex={0} aria-label="Scrollable instruction and document timeline">
          <div className={cx("timeline-stage", !!active && "timeline-dim")} style={{ width: layout.width, height: layout.height }}>
            {layout.columns.map((c) => <div key={c.first} className="timeline-column" style={{ left: c.x }}>
              <span>{columnTitle(c.first, c.last)}</span>
            </div>)}
            {layout.rows.map((r) => <div key={r.sub} className="timeline-row" style={{ top: r.y, height: r.height }}>
              <button className="timeline-type" title={r.sub} data-sub={r.sub} aria-pressed={sub === r.sub} onClick={() => {
                setSub(sub === r.sub ? "" : r.sub); resetView()
              }}>{r.sub}{sub === r.sub ? " ×" : ""}</button>
            </div>)}
            {!!docs.length && <div className="timeline-row timeline-doc-row" style={{ top: layout.documentsY - 10 }}>Documents</div>}
            <svg className="timeline-wires" width={layout.width} height={layout.height} aria-hidden="true">
              {layout.wires.map((wire) => <path key={wire.path} d={wire.path} className={cx(active && wire.links.some(lit) && "timeline-lit")} />)}
            </svg>
            {shown.map((i) => {
              const p = layout.cards.get(i.id)!
              const picked = selected.includes(i.id)
              const state = instructionState(mc, i.id, i.status)
              return <button key={i.id} type="button" aria-pressed={picked} title={i.id + " · " + i.sub}
                className={cx("timeline-node timeline-instruction", i.voided && "timeline-voided", picked && "timeline-selected",
                  (active?.instruction === i.id || relatedCards.has(i.id)) && "timeline-lit", state === "reviewing" && !i.voided && "mc-live")}
                style={{ left: p.x, top: p.y, width: CARD_WIDTH, height: CARD_HEIGHT }}
                onPointerEnter={(e) => { if (e.pointerType !== "touch") setHover({ instruction: i.id }) }}
                onPointerLeave={() => setHover(null)}
                onClick={(e) => {
                  setHover(null)
                  if (e.ctrlKey || e.metaKey || e.shiftKey) {
                    setSelected((ids) => ids.includes(i.id) ? ids.filter((id) => id !== i.id) : [...ids, i.id])
                  } else {
                    setSelected([]); setPinned(null)
                    setFocused(focused?.length === 1 && focused[0] === i.id ? null : [i.id])
                    scroll.current?.scrollTo(0, 0)
                  }
                }}>
                <span className="timeline-meta flex justify-between gap-2"><span>Instruction {i.id.slice(0, 8)}</span><span>{dateTime(i)}</span></span>
                <strong className="block truncate">{data.customers[i.cust] || "Customer " + i.cust}{i.acc && " · " + i.acc}</strong>
                <span className="flex items-center justify-between gap-1">
                  <span className="timeline-type timeline-card-type" title={i.sub} data-sub={i.voided ? undefined : i.sub}>{i.sub}</span>
                  {i.voided ? <span className="timeline-meta font-semibold">Voided</span> :
                    <StatePill s={state} className="timeline-state" />}
                </span>
                {picked && <span className="timeline-check"><Check className="size-3" aria-hidden="true" /></span>}
              </button>
            })}
            {docs.map((d) => {
              const p = layout.tiles.get(d.id)!
              return <button key={d.id} type="button" title={d.name} aria-label={"Preview " + d.name} aria-pressed={pinned === d.id}
                className={cx("timeline-node timeline-doc", relatedDocs.has(d.id) && "timeline-lit")}
                style={{ left: p.x, top: p.y, width: CARD_WIDTH, height: DOC_HEIGHT }}
                onPointerEnter={(e) => { if (e.pointerType !== "touch") setHover({ document: d.id }) }}
                onPointerLeave={() => setHover(null)}
                onClick={(e) => { previewTrigger.current = e.currentTarget; setPinned(pinned === d.id ? null : d.id) }}>
                <DocIcon kind={d.kind} />
                <span className="min-w-0">
                  <strong className="block truncate">{d.name}</strong>
                  <span className="timeline-meta block truncate">{dateTime(d)} · In {d.in.length} {d.in.length === 1 ? "instruction" : "instructions"}</span>
                </span>
              </button>
            })}
          </div>
        </div> : <div className="rounded-lg border border-line bg-surface/70 p-5 text-sm text-ink-3">No instructions match these filters.</div>}
        {preview && <DocumentPreview key={preview.id} document={preview} run={data.run} customer={customer}
          instructions={byId} system1={system1} onClose={closePreview} />}
      </div>
      {shown.length > 0 && <p className="mt-2 text-xs text-ink-3">Click an instruction to focus it. Ctrl, Command or Shift-click to select several.</p>}
    </section>
  )
}

// Open the timeline in its larger view with the same underlying data.
export function TimelineExplorer({ run, data, mc, system1, focus, onClose }: {
  run: string; data?: Timeline | null; mc: McIndex | null; system1: string; focus: TimelineFocus; onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [loaded, setLoaded] = useState<Timeline | null>(null)
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const titleId = useId()
  useEffect(() => {
    const element = dialog.current!
    element.showModal()
    return () => { element.close() }
  }, [])
  useEffect(() => {
    if (data?.run === run) return
    let active = true
    get<Timeline>("timeline?" + new URLSearchParams({ run })).then((result) => {
      if (active) setLoaded(result)
    }).catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [data, run, attempt])
  const timeline = data?.run === run ? data : loaded?.run === run ? loaded : null

  return <dialog ref={dialog} aria-labelledby={titleId}
    className="timeline-explorer fixed inset-0 m-0 h-dvh max-h-none w-screen max-w-none overflow-y-auto bg-canvas px-6 py-5 text-ink"
    onCancel={(e) => { e.preventDefault(); onClose() }}>
    <header className="mb-5 flex items-center justify-between gap-4">
      <h2 id={titleId} className="text-2xl font-semibold">Documents timeline</h2>
      <Button onClick={onClose} kind="ghost"><X className="size-4" /> Close map</Button>
    </header>
    {timeline ? <DocumentsTimeline key={run} data={timeline} mc={mc} system1={system1} focus={focus} /> :
      error ? <div className="flex items-center gap-3">
        <p role="alert" className="text-sm text-fail">Could not load the documents timeline.</p>
        <Button onClick={() => { setError(false); setAttempt((n) => n + 1) }}>Try again</Button>
      </div> : <p role="status" className="text-sm text-ink-2">Loading documents timeline…</p>}
  </dialog>
}

type Preview = { status: "loading" | "unavailable" } | { status: "text" | "image" | "pdf"; value: string }

// Show the chosen document and the instructions that refer to it.
function DocumentPreview({ document: doc, run, customer, instructions, system1, onClose }: {
  document: TimelineDocument; run: string; customer: string; instructions: Map<string, Instruction>; system1: string; onClose: () => void
}) {
  const references = doc.in.map((id) => doc.references[id])
  const canPreview = references.some((ref) => ref.preview)
  const origins = [...new Set(references.map((ref) => ref.by).filter((x) => x !== "unknown"))]
  const [preview, setPreview] = useState<Preview>({ status: canPreview ? "loading" : "unavailable" })
  const closeButton = useRef<HTMLButtonElement>(null)
  useEffect(() => { closeButton.current?.focus({ preventScroll: true }) }, [])
  useEffect(() => {
    if (!canPreview) return
    const request = new AbortController()
    let objectUrl: string | undefined
    const query = new URLSearchParams({ run, doc: doc.id, customer })
    async function load() {
      try {
        const response = await fetch("/api/doc?" + query, { signal: request.signal, cache: "no-store" })
        if (!response.ok) throw new Error("Preview unavailable")
        const type = response.headers.get("Content-Type") || ""
        if (type.startsWith("text/plain")) {
          const value = await response.text()
          if (!request.signal.aborted) setPreview({ status: "text", value })
        } else if (type === "application/pdf" || type.startsWith("image/")) {
          const blob = await response.blob()
          if (request.signal.aborted) return
          objectUrl = URL.createObjectURL(blob)
          setPreview({ status: type === "application/pdf" ? "pdf" : "image", value: objectUrl })
        } else {
          throw new Error("Unsupported preview")
        }
      } catch {
        if (!request.signal.aborted) setPreview({ status: "unavailable" })
      }
    }
    void load()
    return () => {
      request.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [canPreview, run, doc.id, customer])

  return <aside className="timeline-preview scroll-thin" aria-label="Document preview">
    <div className="flex items-start gap-3">
      <DocIcon kind={doc.kind} />
      <div className="min-w-0 flex-1">
        <h3 className="break-words font-semibold text-ink">{doc.name}</h3>
        <p className="mt-1 break-words text-xs text-ink-3">{[
          doc.type, doc.unidentified ? "No document ID" : "Doc " + doc.id, dateTime(doc),
          ORIGIN[origins.length > 1 ? "mixed" : origins[0] || "unknown"],
        ].filter(Boolean).join(" · ")}</p>
      </div>
      <button ref={closeButton} className="rounded-lg p-1 text-ink-2 hover:bg-ink/5" onClick={onClose} aria-label="Close preview"><X className="size-5" /></button>
    </div>
    <ul className="my-3 flex flex-wrap gap-1.5 text-xs text-ink-2" aria-label="Instructions sharing this document">
      {doc.in.map((id) => <li key={id} className="rounded-full bg-deep/8 px-2.5 py-1" title={id}>
        {[id.slice(0, 8), instructions.get(id)?.acc].filter(Boolean).join(" · ")}
      </li>)}
    </ul>
    {preview.status === "loading" && <p role="status" className="text-sm text-ink-3">Loading preview…</p>}
    {preview.status === "unavailable" && <p role="status" className="rounded-lg bg-ink/5 p-4 text-sm text-ink-2">
      {canPreview ? "Preview unavailable." : "Unable to preview this document type."} Please review in {system1}.
    </p>}
    {preview.status === "text" && <pre className="rounded-lg bg-ink/5 p-3 text-xs whitespace-pre-wrap break-words">{preview.value}</pre>}
    {preview.status === "image" && <img className="w-full rounded-lg object-contain" src={preview.value} alt={doc.name}
      onError={() => setPreview({ status: "unavailable" })} />}
    {preview.status === "pdf" && <iframe className="h-[55vh] w-full rounded-lg border border-line" src={preview.value} title={doc.name} />}
  </aside>
}
