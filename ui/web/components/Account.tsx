"use client"
import { ChevronDown, ExternalLink } from "lucide-react"
import { ReactNode, useState } from "react"
import { cx } from "@/components/ui"

// The System 2 snapshot read as an account screen (user, 2026-12-12, draft A): first what the processor checks to decide
// (the fields the userscript highlights + the interested parties, signatories first, with their AML), then everything
// else folded.  The UI only: the snapshot file itself keeps everything (the AI reviewer gets it whole).  Metadata,
// the case rows copied in ("csvMatches"), completeness blocks and hidden ids are never shown; nor the word "value".

const SUMMARY = "Account Summary", PARTIES = "Interested Parties linked to the account"
const LINKS = "Interested Party links to other account numbers", DETAILS = "Nine Account Detail Sections"
const HIDE = /^(_|metadata$|completeness$|captureStatus$|controls$|interestedPartyId$|interested party link tab$|links$|url$|sourceUrl$|retrieval)/i

/** A snapshot cell as text: {value, links, checked} -> its text; booleans Yes / No. */
export const txt = (x: any): string => x == null ? "" : x === true ? "Yes" : x === false ? "No"
  : typeof x === "object" ? ("value" in x ? String(x.value ?? "") + (x.checked ? " ✓" : "") : "") : String(x)
const on = (x: any) => x === true || x?.checked === true || /^(yes|true|ticked|y|on|active)$/i.test(txt(x).trim())
const isCell = (x: any) => x && typeof x === "object" && !Array.isArray(x) && "value" in x
const isGrid = (x: any) => x && typeof x === "object" && Array.isArray(x.columns) && Array.isArray(x.rows)
const pick = (o: any, re: RegExp): any => o && typeof o === "object" ? Object.entries(o).find(([k]) => re.test(k))?.[1] : undefined
function deep(o: any, re: RegExp, depth = 0): any {           // the first field named like `re`, anywhere inside
  if (!o || typeof o !== "object" || depth > 6) return undefined
  for (const [k, x] of Object.entries(o)) if (re.test(k) && (x === null || typeof x !== "object" || isCell(x))) return x
  for (const x of Object.values(o)) { const f = deep(x, re, depth + 1); if (f !== undefined) return f }
  return undefined
}
const detail = (snap: any, name: string) => ((snap?.[DETAILS] || {})[name] || {}).data || {}
const rowsOf = (t: any): any[] => isGrid(t) ? t.rows : Array.isArray(t?.tables) ? t.tables.flatMap(rowsOf) : Array.isArray(t) ? t.flatMap((x: any) => isGrid(x) ? x.rows : [x]) : []
const col = (row: any, re: RegExp) => Object.keys(row || {}).find((k) => re.test(k))

// The userscript's instrument colours: deposit funds green, the Public Sector Deposit Fund blue (and its banner), investment red
const clean = (s: string) => s.toLowerCase().replace(/[^a-z0-9\s]/g, " ").replace(/\s+/g, " ").trim()
const GREEN = ["CBF Church of England Deposit Fund", "COIF Charities Deposit Fund"].map(clean)
const RED = ["CBF Church of England Investment Fund", "CBF Church of England Global Equity Income Fund", "CBF Church of England UK Equity Fund",
  "CBF Church of England Fixed Interest Securities", "CBF Property Fund", "Better world Fund", "COIF Global Equity Income Fund",
  "COIF Ethical Investment Fund", "COIF Investment Fund", "COIF Fixed Interested Fund", "COIF Fixed Interest Fund", "COIF Property Fund"].map(clean)
export function instrumentKind(t: string): "deposit" | "psdf" | "investment" | "" {
  const c = clean(t)
  if (!c) return ""
  if (c.includes(clean("Public Sector Deposit Fund"))) return "psdf"
  if (GREEN.some((p) => c.includes(p))) return "deposit"
  if (RED.some((p) => c.includes(p)) || c.split(" ").includes("investment")) return "investment"
  return ""
}
const amlTone = (t: string) => /pass|vetted|clear|approved/i.test(t) ? "ok" : /refer|fail|reject|declin|match/i.test(t) ? "bad" : t ? "mid" : "off"
const TONE = { ok: "text-[#7fe0b4]", bad: "text-[#ff9a9a]", mid: "text-[#f2c37a]", off: "text-ink-3" } as Record<string, string>

export type Party = { name: string; role: string; signatory: boolean | null; aml: string; extra: string }

/** The interested parties: the account page's table, its AML joined from each party's own profile; signatories first. */
export function parties(snap: any): Party[] {
  const summary = snap?.[SUMMARY]?.sections || {}, profiles: any[] = Array.isArray(snap?.[PARTIES]) ? snap[PARTIES] : []
  const profileAml = (name: string) => {
    const p = profiles.find((x) => clean(String(x?.nameFromAccount || "")) === clean(name))
    const aml = p?.["Security checks"]?.AML || {}
    return [txt(pick(aml, /check status/i)), txt(pick(aml, /check result/i))].filter((x) => x && !/^not available/i.test(x)).join(" · ")
  }
  const rows = rowsOf(pick(summary, /interested part/i))
  const out: Party[] = rows.length ? rows.map((r) => {
    const name = txt(r[col(r, /full name|^name/i) || ""]) || txt(Object.values(r)[0])
    const sigKey = col(r, /signator/i), amlKey = col(r, /aml/i)
    return { name, role: txt(r[col(r, /role|type|relationship|capacity/i) || ""]), signatory: sigKey ? on(r[sigKey]) : null,
      aml: (amlKey ? txt(r[amlKey]) : "") || profileAml(name), extra: "" }
  }) : profiles.map((p) => ({ name: String(p?.nameFromAccount || ""), role: "", signatory: null, aml: profileAml(String(p?.nameFromAccount || "")), extra: "" }))
  return out.filter((p) => p.name).sort((a, b) => Number(b.signatory === true) - Number(a.signatory === true))
}

/** The facts the processor decides on (what the userscript highlights). */
export function keyFacts(snap: any) {
  const summary = snap?.[SUMMARY]?.sections || {}, header = summary["Account header"] || {}
  const aml = txt(deep(pick(summary, /regulatory/i), /aml status/i) ?? deep(summary, /^aml status/i))
  const instrument = txt(pick(header, /^instrument/i))
  const signatories = txt(deep(summary, /number of signator/i))
  const banks: any[] = detail(snap, "05 Banking Details")["Bank Accounts"] || []
  const settle = banks.map((b) => txt(b[col(b, /settlement/i) || ""])).filter(Boolean)
  const flags = Object.entries(detail(snap, "09 Flags and Custom Details")).flatMap(([panel, f]: [string, any]) =>
    f && typeof f === "object" && !Array.isArray(f) ? Object.entries(f).filter(([, x]: [string, any]) => x && typeof x === "object" && x.Active === true).map(([n]) => n) : [])
  const sus = detail(snap, "07 Suspended Activity")
  const suspended = Object.entries(sus).flatMap(([g, x]: [string, any]) => x && typeof x === "object" ? Object.entries(x).filter(([, y]) => y === true).map(([n]) => n) : [])
  const holdings = (detail(snap, "10 Portfolio").Holdings || []).flatMap(rowsOf).map((r: any) => ({
    fund: txt(r[col(r, /fund|instrument|asset|description|name/i) || ""]), amount: txt(r[col(r, /valu/i) || ""]) }))
  const deals = (detail(snap, "11 Deals").Deals || []).slice(-4).reverse().map((d: any) => ({
    date: txt(d["Date Created"] ?? d[col(d, /date/i) || ""]), kind: txt(d[col(d, /^type|transaction|order type|side/i) || ""]),
    fund: txt(d["Fund Name"] ?? d[col(d, /fund/i) || ""]), amount: txt(d["Net Consideration"] ?? d[col(d, /consideration|amount|value/i) || ""]) }))
  return { aml, instrument, kind: instrumentKind(instrument), signatories, banks: banks.length, settle, flags, suspended,
    suspendedRead: Object.keys(sus).length > 0, flagsRead: Object.keys(detail(snap, "09 Flags and Custom Details")).length > 0,
    holdings, deals, dealsRead: Object.keys(detail(snap, "11 Deals")).length > 0 }
}

function Row({ k, children, tone }: { k: string; children: ReactNode; tone?: string }) {
  return <div className="flex items-baseline justify-between gap-4 border-t border-white/[.06] py-2.5 text-[13px] first:border-0 first:pt-1">
    <span className="shrink-0 text-ink-3">{k}</span><span className={cx("min-w-0 text-right [overflow-wrap:anywhere]", tone && TONE[tone])}>{children || "-"}</span></div>
}
function Box({ title, children }: { title: string; children: ReactNode }) {
  return <section className="min-w-0 rounded-2xl border border-white/[.08] bg-white/[.02] p-5">
    <div className="mb-2 text-[11px] uppercase tracking-[.08em] text-ink-3">{title}</div>{children}</section>
}

/** The three cards of draft A: regulatory, banking / flags / suspended, portfolio / latest deals. */
export function KeyFacts({ snap, checks }: { snap: any; checks?: { id: string; state: string }[] }) {
  const f = keyFacts(snap)
  const check = (id: string) => (checks || []).find((c) => c.id === id)?.state
  const managed = f.flags.find((n) => /ccla managed fund/i.test(n))
  return (
    <div className="grid gap-4">
      {f.kind === "psdf" && <div className="rounded-2xl border border-[rgb(232_169_58/.35)] bg-[rgb(232_169_58/.08)] px-5 py-3 text-[13.5px] font-medium text-[#f6d39a]">
        Public Sector Deposit Fund - review the date in the form before proceeding</div>}
      <div className="grid gap-4 lg:grid-cols-3">
        <Box title="Regulatory">
          <Row k="AML status" tone={f.aml ? (/^pass$/i.test(f.aml.trim()) ? "ok" : "bad") : "off"}>{f.aml}</Row>
          <Row k="Instrument" tone={f.kind === "deposit" ? "ok" : f.kind === "psdf" ? "mid" : f.kind === "investment" ? "bad" : undefined}>{f.instrument}</Row>
          <Row k="Number of signatories" tone={f.signatories ? (/^two$/i.test(f.signatories.trim()) ? "ok" : "bad") : "off"}>{f.signatories}</Row>
        </Box>
        <Box title="Banking · flags · suspended">
          <Row k="Settlements account" tone={!f.banks ? "bad" : f.settle.some((s) => /^yes$/i.test(s)) ? "ok" : "bad"}>
            {!f.banks ? "No bank account" : f.settle.some((s) => /^yes$/i.test(s)) ? "Yes" : "No"}</Row>
          <Row k="CCLA Managed Fund flag" tone={!f.flagsRead ? "off" : managed ? "bad" : "ok"}>{!f.flagsRead ? "" : managed ? "Active" : "Not active"}</Row>
          {f.flags.filter((n) => n !== managed).length > 0 && <Row k="Other active flags" tone="mid">{f.flags.filter((n) => n !== managed).join(", ")}</Row>}
          <Row k="Suspended activity" tone={!f.suspendedRead ? "off" : f.suspended.length ? "bad" : "ok"}>{!f.suspendedRead ? "" : f.suspended.length ? f.suspended.join(", ") : "None ticked"}</Row>
        </Box>
        <Box title="Portfolio · latest deals">
          {f.holdings.length ? f.holdings.slice(0, 3).map((h: any, i: number) => <Row key={i} k={h.fund || "Holding"}><span className="font-mono">{h.amount}</span></Row>)
            : <Row k="Holdings">None read</Row>}
          {f.deals.map((d: any, i: number) => <Row key={"d" + i} k={[d.date, d.kind].filter(Boolean).join(" · ") || "Deal"}><span className="font-mono">{d.amount}</span></Row>)}
          {f.dealsRead && !f.deals.length && <Row k="Deals">None</Row>}
          {check("amount") && <Row k="Amount within the holding" tone={check("amount") === "ok" ? "ok" : check("amount") === "fail" ? "bad" : "off"}>
            {check("amount") === "ok" ? "Yes" : check("amount") === "fail" ? "No" : "Unknown"}</Row>}
        </Box>
      </div>
    </div>
  )
}

export function Parties({ snap }: { snap: any }) {
  const list = parties(snap)
  if (!list.length) return <p className="text-[13px] text-ink-3">No interested parties were read.</p>
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] table-fixed text-left text-[13px]">
        <colgroup><col className="w-[40%]" /><col className="w-[26%]" /><col className="w-[14%]" /><col className="w-[20%]" /></colgroup>
        <thead><tr className="text-[11px] uppercase tracking-[.08em] text-ink-3">{["Name", "Role", "Signatory", "AML"].map((h) => <th key={h} className="pb-2 font-normal">{h}</th>)}</tr></thead>
        <tbody>{list.map((p, i) => (
          <tr key={i} className="border-t border-white/[.06] align-top">
            <td className="py-2.5 pr-4 [overflow-wrap:anywhere]">{p.name}</td>
            <td className="py-2.5 pr-4 text-ink-2 [overflow-wrap:anywhere]">{p.role || "-"}</td>
            <td className={cx("py-2.5 pr-4", p.signatory ? "text-ink" : "text-ink-3")}>{p.signatory === null ? "-" : p.signatory ? "Yes" : "No"}</td>
            <td className={cx("py-2.5 [overflow-wrap:anywhere]", TONE[amlTone(p.aml)])}>{p.aml || "Not read"}</td>
          </tr>))}</tbody>
      </table>
    </div>
  )
}

const label = (k: string) => k.replace(/^\d\d\s+/, "")
const isUrl = (s: string) => /^https?:\/\//i.test(s)

/** Any snapshot part, clean: grids and lists of records as tables, records as label / text pairs, nested parts as sub-headings. */
function Show({ v, depth = 0 }: { v: any; depth?: number }): ReactNode {
  if (v == null || v === "") return <span className="text-ink-3">-</span>
  if (isCell(v) || typeof v !== "object") {
    const t = txt(v), link = isCell(v) && v.links?.[0]?.url
    return isUrl(t) ? <a href={t} target="_blank" rel="noreferrer" className="break-all text-ink-2 underline decoration-white/20 underline-offset-2 hover:text-ink">{t}</a>
      : <span className="[overflow-wrap:anywhere]">{t || "-"}{link && <a href={link} target="_blank" rel="noreferrer" aria-label="Open in the system" className="ml-1.5 inline-block align-[-2px] text-ink-3 hover:text-ink"><ExternalLink className="h-3 w-3" /></a>}</span>
  }
  const records = isGrid(v) ? v.rows : Array.isArray(v) && v.length && v.every((x) => x && typeof x === "object" && !Array.isArray(x) && Object.values(x).every((y) => y == null || typeof y !== "object" || isCell(y))) ? v : null
  if (records) {
    if (!records.length) return <span className="text-ink-3">None</span>
    const cols = (isGrid(v) ? v.columns : [...new Set(records.flatMap((r: any) => Object.keys(r)))]).filter((c: string) => c && !HIDE.test(c))
    return <div className="overflow-x-auto"><table className="w-full text-left text-[12.5px]">
      <thead><tr className="text-[11px] text-ink-3">{cols.map((c: string) => <th key={c} className="whitespace-nowrap pb-2 pr-4 font-normal">{c}</th>)}</tr></thead>
      <tbody>{records.map((r: any, i: number) => <tr key={i} className="border-t border-white/[.06] align-top">{cols.map((c: string) =>
        <td key={c} className="max-w-[320px] py-2 pr-4"><Show v={r[c]} depth={depth + 1} /></td>)}</tr>)}</tbody></table></div>
  }
  if (Array.isArray(v)) return v.length ? <div className="grid gap-3">{v.map((x, i) => <div key={i} className="rounded-xl border border-white/[.06] p-4"><Show v={x} depth={depth + 1} /></div>)}</div> : <span className="text-ink-3">None</span>
  // a panel's own wrappers are not shown as headings: "fields" opens into its pairs, "text" is the panel's words
  const entries = Object.entries(v).filter(([k]) => !HIDE.test(k)).flatMap(([k, x]): [string, any][] =>
    k === "fields" && x && typeof x === "object" && !Array.isArray(x) ? Object.entries(x) : [[k, x]])
  const words = typeof v.text === "string" && entries.some(([k]) => k === "text") ? v.text : ""
  if (words && entries.length === 1) return <p className="text-[13px] leading-relaxed text-ink-2 [overflow-wrap:anywhere]">{words}</p>
  if (!entries.length) return <span className="text-ink-3">Empty</span>
  const flat = entries.filter(([k, x]) => k !== "text" && (x == null || typeof x !== "object" || isCell(x))), nested = entries.filter(([, x]) => x && typeof x === "object" && !isCell(x))
  return <div className="grid gap-5">
    {flat.length > 0 && <dl className="grid grid-cols-[minmax(140px,32%)_minmax(0,1fr)] gap-x-5 gap-y-2 text-[13px]">
      {flat.map(([k, x]) => [<dt key={k + "k"} className="text-ink-3 [overflow-wrap:anywhere]">{k}</dt>, <dd key={k + "v"} className="min-w-0"><Show v={x} depth={depth + 1} /></dd>])}</dl>}
    {words && <p className="text-[13px] leading-relaxed text-ink-2 [overflow-wrap:anywhere]">{words}</p>}
    {nested.map(([k, x]) => <div key={k} className="min-w-0">{k !== "tables" && <div className={cx("mb-2 font-medium", depth ? "text-[12.5px] text-ink-2" : "text-[13.5px]")}>{label(k)}</div>}<Show v={x} depth={depth + 1} /></div>)}
  </div>
}

function Fold({ title, sub, children }: { title: string; sub?: string; children: () => ReactNode }) {
  const [open, setOpen] = useState(false)               // drawn only when opened: 80 cases stay quick
  return <div className="border-t border-white/[.06] first:border-0">
    <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-3 py-3 text-left text-[13.5px] transition-colors hover:text-ink">
      <ChevronDown className={cx("h-4 w-4 text-ink-3 transition-transform", !open && "-rotate-90")} />
      <span className="min-w-0 flex-1 truncate">{title}</span>{sub && <span className="text-[12px] text-ink-3">{sub}</span>}
    </button>
    {open && <div className="min-w-0 pb-5 pl-7">{children()}</div>}
  </div>
}

/** Everything else in the snapshot, one fold per part. */
export function FullAccount({ snap }: { snap: any }) {
  const summary = snap?.[SUMMARY]?.sections || {}, profiles: any[] = snap?.[PARTIES] || [], links: any[] = snap?.[LINKS] || []
  const details = Object.entries(snap?.[DETAILS] || {}) as [string, any][]
  return <div>
    <Fold title="Account page" sub={`${Object.keys(summary).length} parts`}>{() => <Show v={summary} />}</Fold>
    {profiles.length > 0 && <Fold title="Interested party profiles" sub={`${profiles.length}`}>{() =>
      <div className="grid gap-2">{profiles.map((p, i) => <Fold key={i} title={String(p?.nameFromAccount || `Party ${i + 1}`)}>{() => <Show v={p} />}</Fold>)}</div>}</Fold>}
    {links.length > 0 && <Fold title="Party links to other accounts" sub={`${links.length}`}>{() =>
      <div className="grid gap-2">{links.map((p, i) => <Fold key={i} title={String(p?.nameFromAccount || `Party ${i + 1}`)}>{() => <Show v={p} />}</Fold>)}</div>}</Fold>}
    {details.map(([name, e]) => <Fold key={name} title={label(name)} sub={e?.completeness?.outcome === "Confirmed empty" ? "empty" : /fail|not found|discrep/i.test(e?.completeness?.outcome || "") ? "not read" : ""}>
      {() => <Show v={e?.data ?? {}} />}</Fold>)}
  </div>
}
