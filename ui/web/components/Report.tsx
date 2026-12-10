"use client"
import { FileSpreadsheet } from "lucide-react"
import { get, usePoll } from "@/lib/api"
import { ResultsFile, WorkbookInfo } from "./McProgress"
import { Empty, PageHead, Spinner } from "./ui"

// Show the saved Mission Control workbooks and make them available to open or download.
export function Report() {
  const { data: files, error } = usePoll(() => get<WorkbookInfo[]>("mc/workbooks"), 5000)

  // Display the available files and explain when there are no results or the list could not be loaded.
  return (
    <div>
      <PageHead eyebrow="Daily report" title="Mission Control reports" />
      {error && <p role="alert" className="mb-4 text-sm text-fail">Could not load Mission Control reports.</p>}
      {files?.length ? (
        <ul className="space-y-3" aria-label="Saved Mission Control reports">
          {files.map((file) => <li key={file.name}><ResultsFile wb={file} /></li>)}
        </ul>
      ) : files ? (
        <Empty icon={<FileSpreadsheet className="size-6" />} title="No saved reports yet"
          text="Completed Mission Control reports will appear here when their Excel files are saved." />
      ) : !error && (
        <p role="status" className="flex items-center gap-2 text-sm text-ink-2"><Spinner /> Loading reports…</p>
      )}
    </div>
  )
}
