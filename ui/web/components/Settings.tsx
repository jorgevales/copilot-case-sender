"use client"
import { Check, FileJson } from "lucide-react"
import { useRef, useState } from "react"
import { post } from "@/lib/api"
import { Button, cx, PageHead } from "./ui"

/* Settings for every tool in this folder (test or live): drop the settings file (sender_config.json) used for the AI
 * system and it becomes this folder's settings - the System 1 / System 2 names and every other detail come from it.
 * Two steps: drop shows what the file holds (names and count only, never values), then Save replaces the settings. */
type Names = { system1: string; system2: string }

export function Settings({ names, configured, onSaved }: { names: Names; configured?: boolean; onSaved: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)
  const [picked, setPicked] = useState<{ name: string; data: Record<string, unknown> } | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  async function load(f?: File) {
    setMsg(null)
    if (!f) return
    try {
      const data = JSON.parse(await f.text())
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error()
      setPicked({ name: f.name, data })
    } catch {
      setPicked(null)
      setMsg({ ok: false, text: `${f.name} is not a settings file (a .json file with the settings is expected).` })
    }
  }
  async function save() {
    if (!picked) return
    setBusy(true)
    try {
      const r = await post<{ saved: number; ignored: number; names: Names }>("settings", picked.data)
      setMsg({ ok: true, text: `Saved ${r.saved} settings. ${r.names.system1} and ${r.names.system2} are now used in every tool.` +
        (r.ignored ? ` Left out ${r.ignored} ${r.ignored === 1 ? "entry" : "entries"} these tools do not use.` : "") })
      setPicked(null)
      onSaved()
    } catch (e: any) {
      setMsg({ ok: false, text: e.message })
    } finally {
      setBusy(false)
    }
  }
  const s = (k: string) => (typeof picked?.data[k] === "string" && (picked.data[k] as string).trim()) || null

  return (
    <div>
      <PageHead eyebrow="Settings" title="Settings"
        sub="Drop the settings file used for the AI system. It is saved in this folder only and every tool here uses it: the System 1 and System 2 names come from it." />
      <div className="grid grid-cols-[1fr_340px] items-start gap-4">
        <label onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); load(e.dataTransfer.files?.[0]) }}
          className={cx("card flex min-h-56 flex-col items-center justify-center p-8 text-center transition-shadow", drag && "shadow-[0_0_0_2px_#d6d3cc]")}>
          <input ref={input} type="file" accept=".json,application/json" className="hidden"
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; load(f) }} />
          <FileJson className={cx("h-8 w-8", drag ? "text-ink" : "text-ink-3")} strokeWidth={1.4} />
          <span className="mt-3 text-[16px] font-medium">{picked ? picked.name : "Drop the settings file"}</span>
          <span className="mt-1 text-[13px] text-ink-3">{picked ? "or drop another to replace it" : "or click to choose the .json file (sender_config.json)"}</span>
        </label>
        <div className="card p-6">
          <div className="eyebrow text-ink-3">In use now</div>
          <dl className="mt-4 grid gap-3 text-[14px]">
            <div className="flex justify-between gap-4"><dt className="text-ink-3">System 1</dt><dd className="font-medium">{names.system1}</dd></div>
            <div className="flex justify-between gap-4"><dt className="text-ink-3">System 2</dt><dd className="font-medium">{names.system2}</dd></div>
            <div className="flex justify-between gap-4"><dt className="text-ink-3">Settings file</dt><dd className="font-medium">{configured ? "Saved" : "Not set yet"}</dd></div>
          </dl>
        </div>
      </div>
      {picked && (
        <div className="card mt-4 flex items-center justify-between gap-6 p-6">
          <div className="text-[14px] text-ink-2">
            <span className="font-medium text-ink">{Object.keys(picked.data).length} entries</span>
            {s("system1_name") && <> · System 1: <span className="text-ink">{s("system1_name")}</span></>}
            {s("system2_name") && <> · System 2: <span className="text-ink">{s("system2_name")}</span></>}
            <div className="mt-1 text-[12.5px] text-ink-3">Saving replaces this folder's current settings.</div>
          </div>
          <div className="flex shrink-0 gap-2">
            <Button kind="ghost" onClick={() => setPicked(null)}>Cancel</Button>
            <Button onClick={save} disabled={busy}>{busy ? "Saving…" : "Save these settings"}</Button>
          </div>
        </div>
      )}
      {msg && <p role="status" className={cx("mt-4 flex items-center gap-2 text-[14px]", msg.ok ? "text-pass" : "text-fail")}>
        {msg.ok && <Check className="h-4 w-4" strokeWidth={2.5} />}{msg.text}</p>}
    </div>
  )
}
