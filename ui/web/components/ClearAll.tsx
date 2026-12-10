"use client"
import { ArrowRight, Trash2 } from "lucide-react"
import { useEffect, useState } from "react"
import { get, post, usePoll } from "@/lib/api"
import { Console } from "./LiveRun"
import { Button, PageHead, Spinner } from "./ui"

type Preview = { count: number; caseFolders: number; locations: string[] }

// Show the files that would be removed and track the cleanup job.
export function ClearAll({ job, onNewRun }: { job: any; onNewRun: () => void }) {
  const { data, error } = usePoll(() => get<Preview>("clean"), 5000)
  const [confirmation, setConfirmation] = useState("")
  const [errorStarting, setErrorStarting] = useState("")
  const [submitted, setSubmitted] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const current = job?.kind === "clean" ? job : null
  const busy = job?.code === null
  const waiting = starting || (submitted !== null && job?.id !== submitted)
  const completed = current?.code === 0
  useEffect(() => {
    if (job?.id === submitted) setSubmitted(null)
  }, [job?.id, submitted])

  // Send the cleanup request after the user confirms it.
  async function clear() {
    setStarting(true)
    setErrorStarting("")
    try {
      const result = await post<{ job: string }>("clean", { confirmation })
      setSubmitted(result.job)
      setConfirmation("")
    } catch (e: any) {
      setErrorStarting(e.message)
    } finally {
      setStarting(false)
    }
  }

  // Show the confirmation, result or error in the same screen.
  return <div>
    <PageHead eyebrow="Maintenance" title="Clear all" />
    <section className="card max-w-3xl space-y-4 p-6">
      <p className="text-sm text-ink-2">Permanently delete the saved output listed below, including case files, bundles, run history and generated reports.</p>
      {error && <p role="alert" className="text-sm text-fail">Could not check which files can be cleared.</p>}
      {data?.count ? <ul className="max-h-64 space-y-2 overflow-auto rounded-xl bg-canvas px-4 py-3 text-sm">
        {!!data.caseFolders && <li>{data.caseFolders} case {data.caseFolders === 1 ? "folder" : "folders"}</li>}
        {data.locations.map((location) => <li key={location} className="break-all font-mono text-xs">{location}</li>)}
      </ul> : data ? <p className="text-sm text-ink-3">There is no saved output to clear.</p> :
        !error && <p role="status" className="flex items-center gap-2 text-sm text-ink-2"><Spinner /> Checking saved output…</p>}
      <p className="text-sm text-ink-3">BAM reports, settings, credentials and the browser profile are kept.</p>
      {busy && !current && <p role="status" className="text-sm text-review">Wait for the active job to finish before clearing output.</p>}
      {data && data.count > 0 && <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => {
        e.preventDefault()
        if (!error && !busy && !waiting && confirmation === "CLEAN") void clear()
      }}>
        <label className="grid gap-1 text-sm font-medium">Type CLEAN to confirm
          <input value={confirmation} onChange={(e) => setConfirmation(e.target.value)} autoComplete="off"
            spellCheck={false} disabled={busy || waiting} className="field font-mono" />
        </label>
        <Button type="submit" kind="danger" disabled={!!error || busy || waiting || confirmation !== "CLEAN"}>
          <Trash2 className="size-4" /> Permanently clear all
        </Button>
      </form>}
      {errorStarting && <p role="alert" className="text-sm text-fail">{errorStarting}</p>}
      {(waiting || current?.code === null) && <p role="status" className="flex items-center gap-2 text-sm text-ink-2"><Spinner /> Clearing saved output…</p>}
      {completed && <div className="flex flex-wrap items-center gap-3">
        <p role="status" className="text-sm text-pass">Cleanup finished.</p>
        <Button onClick={onNewRun}>New run <ArrowRight className="size-4" /></Button>
      </div>}
      {current && current.code !== 0 && current.code !== null && <p role="alert" className="text-sm text-fail">
        Cleanup could not finish. Check the log below before trying again.
      </p>}
    </section>
    {current?.lines?.length > 0 && <div className="mt-6 max-w-3xl"><Console lines={current.lines} /></div>}
  </div>
}
