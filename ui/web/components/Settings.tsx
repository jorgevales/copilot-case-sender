"use client"
import { Check, FileJson, RotateCcw } from "lucide-react"
import { ReactNode, useEffect, useMemo, useRef, useState } from "react"
import { get, post } from "@/lib/api"
import { Button, cx, PageHead } from "./ui"

/* Settings for every tool in this folder (test and live), replacing the console setup (user, 2026-12-11): every
 * setting setup asks, in its 5 steps, edited here and saved into this folder's sender_config.json.  Saving checks the
 * answers like setup does; it refuses only a NEW problem (one that is already there is listed, never blocks).
 * A secret is never shown: empty = keep the saved one.  Dropping a whole settings file still works (bottom). */
type Names = { system1: string; system2: string }
type Values = Record<string, any>
type View = { values: Values; secrets: Record<string, boolean>; problems: string[]; configured: boolean }
type Field = { key: string; label: string; hint?: string; kind?: "text" | "number" | "bool" | "list" | "secret" | "pages"
  options?: [string, string][]; when?: (v: Values) => boolean; wide?: boolean }

const PAGES = ["01 Personal Details", "02 Contact Details", "03 Correspondence Details", "04 Trading Details", "05 Banking Details",
  "06 Other Details", "07 Suspended Activity", "08 Future Dated Instructions", "09 Flags and Custom Details", "10 Portfolio", "11 Deals"]

const STEPS: { title: string; text: string; fields: Field[] }[] = [
  { title: "Folders and programs", text: "Where the tool keeps its files and the programs it starts. Paste a path; quotes are fine.", fields: [
    { key: "cases_root", label: "Case folders", hint: "The folder that holds one folder per instruction ID" },
    { key: "runtime_root", label: "The tool's own files", hint: "Logs, bundles, results - on S:, outside the case folders" },
    { key: "python_executable", label: "python.exe", hint: "The embedded Python this tool runs with" },
    { key: "edge_executable", label: "msedge.exe", hint: "Microsoft Edge" },
    { key: "bam_reports_dir", label: "BAM Reports folder", hint: "Where you drop each day's BAM Report (.xlsx)" },
  ] },
  { title: "System 1", text: "Where the case documents come from. Every page address is in your original Part 1 script.", fields: [
    { key: "system1_name", label: "Name shown for System 1" },
    { key: "system1_url", label: "Inbox page address", hint: "The page that shows My Inbox. The side bar shows on every page starting like it", wide: true },
    { key: "system1_viewer_marker", label: "Document viewer marker", hint: "Text naming the viewer page in a document's link (empty = documents opened one by one)" },
    { key: "system1_brand_text", label: "Brand control text pattern", hint: "The top-left logo's name, as in your original script" },
    { key: "system1_brand_html", label: "Logo markup pattern", hint: "Optional" },
  ] },
  { title: "System 2", text: "Where the account snapshots come from. Every page address is in your original Part 2 script.", fields: [
    { key: "system2_name", label: "Name shown for System 2" },
    { key: "system2_url", label: "Signed-in check page", hint: "A page that shows 'logout' when you are signed in", wide: true },
    { key: "system2_account_page", label: "Account summary page", hint: "With {account} where the account number goes", wide: true },
    { key: "system2_party_marker", label: "Party profile link text", hint: "Text found in the links to a linked party's profile page" },
    { key: "system2_party_links_page", label: "Party links page", hint: "With {party} where the party ID goes", wide: true },
    { key: "system2_customer_summary_page", label: "Customer summary page", hint: "With {customer} where the Client Number goes (Charity Commission Number)", wide: true },
    { key: "system2_detail_pages", label: "The account-detail pages", hint: "Each with {account} where the account number (ClAccountID) goes", kind: "pages", wide: true },
  ] },
  { title: "Mission Control", text: "The company's review workflow. Tokens stay in the token file, never here.", fields: [
    { key: "mission_control_url", label: "Flow 3 - combined (main)", hint: "Its trigger address; empty = bundles are prepared, not sent", wide: true },
    { key: "mission_control_convert_url", label: "Flow 1 - conversion only", hint: "Backup route for big bundles (optional)", wide: true },
    { key: "mission_control_review_url", label: "Flow 2 - review only", hint: "Backup route (optional)", wide: true },
    { key: "mission_control_dealing_review_url", label: "Repurchase reviewer (assistant)", hint: "The side bar's AI review: converted text -> the Repurchase agent (Flow 1 converts first)", wide: true },
    { key: "mission_control_text_review", label: "Backup route's text is reviewed by", options: [["3", "Flow 3 - combined (recommended)"], ["2", "Flow 2 - review only"]] },
    { key: "mission_control_inline_mb", label: "Size limit (MB)", kind: "number", hint: "Bigger bundles go by the backup route" },
    { key: "mission_control_auth", label: "Sign-in", options: [["token", "Token (token file)"], ["key", "Key"], ["none", "None"]] },
    { key: "mission_control_token_file", label: "Token file", hint: "Empty = mission_control_tokens.txt beside Run.cmd", when: (v) => v.mission_control_auth === "token" },
    { key: "mission_control_token_url", label: "Token renewal address", hint: "Insomnia's Access Token URL (optional)", when: (v) => v.mission_control_auth === "token" },
    { key: "mission_control_client_id", label: "Client ID", hint: "Optional", when: (v) => v.mission_control_auth === "token" },
    { key: "mission_control_scope", label: "Scope", hint: "Optional", when: (v) => v.mission_control_auth === "token" },
    { key: "mission_control_key", label: "Key", kind: "secret", when: (v) => v.mission_control_auth === "key" },
    { key: "mission_control_key_header", label: "Key header", when: (v) => v.mission_control_auth === "key" },
    { key: "mission_control_timeout", label: "Wait for Mission Control (seconds)", kind: "number" },
    { key: "mission_control_in_scope", label: "Sub Worktypes it reviews", hint: "One per line", kind: "list" },
  ] },
  { title: "Speed and screen", text: "Optional. Leave as they are unless something needs changing.", fields: [
    { key: "console_detail", label: "While running, show", options: [["minimal", "Only the essentials"], ["full", "Every step"]] },
    { key: "console_show_ids", label: "Show real instruction IDs on screen", kind: "bool", hint: "Never in the shareable logs" },
    { key: "relationship_hours", label: "Relationship map window (hours)", kind: "number" },
    { key: "systems_cdp_port", label: "Browser port for System 1 + 2", kind: "number" },
    { key: "node_executable", label: "node.exe", hint: "Only if the browser driver's own copy does not work" },
    { key: "driver_cache_dir", label: "Faster start folder", hint: "On a local disk that is NOT C: (optional)" },
    { key: "dependency_directory", label: "Python packages folder", hint: "Empty = inside the tool's folder" },
    { key: "approved_root", label: "Approved storage root", hint: "Empty = the drive of the tool's folder" },
    { key: "approved_unc_root", label: "Approved root as \\\\server\\share", hint: "Optional" },
  ] },
]

export function Settings({ names, onSaved }: { names: Names; configured?: boolean; onSaved: () => void }) {
  const [view, setView] = useState<View | null>(null)
  const [vals, setVals] = useState<Values>({})
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const load = async () => {
    try {
      const v = await get<View>("settings")
      setView(v); setVals(v.values)
    } catch (e: any) { setMsg({ ok: false, text: e.message }) }
  }
  useEffect(() => { load() }, [])
  const changed = useMemo(() => view ? Object.keys(vals).filter((k) => JSON.stringify(vals[k]) !== JSON.stringify(view.values[k])) : [], [vals, view])
  const set = (k: string, v: any) => { setVals((x) => ({ ...x, [k]: v })); setMsg(null) }

  async function save() {
    setBusy(true); setMsg(null)
    try {
      const r = await post<{ problems: string[]; names: Names }>("settings/form", { values: Object.fromEntries(changed.map((k) => [k, vals[k]])) })
      setMsg({ ok: true, text: `Saved. Every tool in this folder uses the new settings${r.problems.length ? " - still to fix: " + r.problems.join("; ") : ""}.` })
      await load(); onSaved()
    } catch (e: any) {
      setMsg({ ok: false, text: e.message })
    } finally { setBusy(false) }
  }

  return (
    <div className="pb-28">
      <PageHead eyebrow="Settings" title="Settings"
        sub={`Every setting the tools use, for ${names.system1}, ${names.system2} and Mission Control. Saved in this folder only (it is the same file the console setup wrote).`} />
      {view && view.problems.length > 0 && (
        <div className="mb-5 rounded-xl bg-review/10 px-5 py-4 text-[13.5px] text-[#f6d39a]">
          <div className="font-semibold">To fix before a review run</div>
          <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-[13px]">{view.problems.map((p) => <li key={p}>{p}</li>)}</ul>
        </div>
      )}
      {!view ? <p className="text-[14px] text-ink-3">Loading the settings…</p> : (
        <div className="space-y-4">
          {STEPS.map((step, i) => (
            <section key={step.title} className="card p-6">
              <div className="flex items-baseline gap-3">
                <span className="eyebrow text-ink-3">Step {i + 1} of {STEPS.length}</span>
                <h2 className="title text-[19px]">{step.title}</h2>
              </div>
              <p className="mt-1 text-[13px] text-ink-3">{step.text}</p>
              <div className="mt-5 grid grid-cols-2 gap-x-5 gap-y-4">
                {step.fields.filter((f) => !f.when || f.when(vals)).map((f) => (
                  <Input key={f.key} f={f} value={vals[f.key]} set={(v) => set(f.key, v)} secretSet={view.secrets[f.key]} dirty={changed.includes(f.key)} />
                ))}
              </div>
            </section>
          ))}
          <FileDrop onSaved={() => { load(); onSaved() }} />
        </div>
      )}
      {/* stays at the bottom of the window while you scroll */}
      <div className="glass fixed inset-x-0 bottom-0 z-20 border-t border-line">
        <div className="mx-auto flex max-w-[1180px] items-center justify-between gap-4 px-8 py-3.5">
          <p role="status" className={cx("min-w-0 text-[13.5px]", msg ? (msg.ok ? "text-pass" : "text-fail") : "text-ink-3")}>
            {msg ? <span className="inline-flex items-center gap-2">{msg.ok && <Check className="h-4 w-4 shrink-0" strokeWidth={2.5} />}{msg.text}</span>
              : changed.length ? `${changed.length} change${changed.length > 1 ? "s" : ""} not saved yet` : "No changes"}
          </p>
          <div className="flex shrink-0 gap-2">
            <Button kind="ghost" onClick={() => { view && setVals(view.values); setMsg(null) }} disabled={!changed.length || busy}><RotateCcw className="h-4 w-4" /> Undo changes</Button>
            <Button onClick={save} disabled={!changed.length || busy}>{busy ? "Checking and saving…" : "Save settings"}</Button>
          </div>
        </div>
      </div>
    </div>
  )
}

function Label({ f, dirty, children }: { f: Field; dirty: boolean; children: ReactNode }) {
  return (
    <label className={cx("grid content-start gap-1.5", f.wide && "col-span-2")}>
      <span className="flex items-center gap-2 text-[13px] font-medium">{f.label}{dirty && <span className="h-1.5 w-1.5 rounded-full bg-review" title="Changed" />}</span>
      {children}
      {f.hint && <span className="text-[12px] text-ink-3">{f.hint}</span>}
    </label>
  )
}

function Input({ f, value, set, secretSet, dirty }: { f: Field; value: any; set: (v: any) => void; secretSet?: boolean; dirty: boolean }) {
  const field = "field h-10 w-full text-[13.5px]"
  if (f.options) return (
    <Label f={f} dirty={dirty}>
      <select value={String(value ?? "")} onChange={(e) => set(e.target.value)} className={field}>
        {f.options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
    </Label>
  )
  if (f.kind === "bool") return (
    <Label f={f} dirty={dirty}>
      <button type="button" onClick={() => set(!value)} role="switch" aria-checked={!!value}
        className={cx("relative h-6 w-11 rounded-full transition-colors", value ? "bg-pass" : "bg-white/15")}>
        <span className={cx("absolute top-0.5 left-0.5 h-5 w-5 rounded-full bg-white shadow transition-transform duration-200", value && "translate-x-5")} />
      </button>
    </Label>
  )
  if (f.kind === "list") return (
    <Label f={f} dirty={dirty}>
      <textarea value={(Array.isArray(value) ? value : []).join("\n")} onChange={(e) => set(e.target.value.split("\n"))} rows={5}
        className="field w-full resize-y py-2.5 text-[13.5px]" spellCheck={false} />
    </Label>
  )
  if (f.kind === "pages") return (
    <Label f={f} dirty={dirty}>
      <div className="grid gap-2">
        {PAGES.map((name) => (
          <div key={name} className="grid grid-cols-[210px_1fr] items-center gap-3">
            <span className="text-[12.5px] text-ink-2">{name}</span>
            <input value={(value || {})[name] || ""} onChange={(e) => set({ ...(value || {}), [name]: e.target.value })} spellCheck={false} className={field} />
          </div>
        ))}
      </div>
    </Label>
  )
  return (
    <Label f={f} dirty={dirty}>
      <input value={value ?? ""} onChange={(e) => set(f.kind === "number" ? e.target.value : e.target.value)} spellCheck={false}
        type={f.kind === "secret" ? "password" : "text"} inputMode={f.kind === "number" ? "decimal" : undefined}
        placeholder={f.kind === "secret" && secretSet ? "Saved - type a new one to replace it" : undefined} className={field} autoComplete="off" />
    </Label>
  )
}

/** Replace every setting at once with a whole settings file (sender_config.json), as before. */
function FileDrop({ onSaved }: { onSaved: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  async function load(f?: File) {
    setMsg(null)
    if (!f) return
    try {
      const data = JSON.parse(await f.text())
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error()
      const r = await post<{ saved: number; ignored: number }>("settings", data)
      setMsg({ ok: true, text: `Replaced with ${f.name}: ${r.saved} settings saved.` }); onSaved()
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message && e.message !== "" ? e.message : `${f.name} is not a settings file.` })
    }
  }
  return (
    <label onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); load(e.dataTransfer.files?.[0]) }}
      className={cx("card flex cursor-pointer items-center gap-4 p-5 transition-shadow", drag && "shadow-[0_0_0_2px_#d6d3cc]")}>
      <input ref={input} type="file" accept=".json,application/json" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; load(f) }} />
      <FileJson className="h-6 w-6 shrink-0 text-ink-3" strokeWidth={1.4} />
      <span className="text-[13.5px]"><span className="font-medium">Or replace everything with a settings file</span>
        <span className="block text-[12.5px] text-ink-3">Drop a sender_config.json here (or click to choose it). It replaces all the settings above at once.</span></span>
      {msg && <span className={cx("ml-auto text-[13px]", msg.ok ? "text-pass" : "text-fail")}>{msg.text}</span>}
    </label>
  )
}
