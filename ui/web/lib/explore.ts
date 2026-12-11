// Population module: the BAM report, or the two FrontEnd reports ("All Statics" + "QC Dealing"), turned into
// static and dealing cases linked by Client Number.  Plain functions (no React) so tests/explore.check.ts runs them.

export const DEALING = ["REPURCHASE", "PURCHASE", "TRANSFER"]

export type Table = { headers: string[]; rows: string[][] }
/** kind = the static's Sub WorkType, or the dealing's Type (BAM: Worktype); f = the All cases table's own columns,
 *  read from each case's own report (All Statics and QC Dealing have different columns) */
export type Fields = { assigned: string; stage: string; type: string; account: string; sub: string; fund: string; amount: string }
export type Case = { id: string; client: string; name: string; dealing: boolean; kind: string; values: string[]; f: Fields }
export type Population = { headers: string[]; statics: Case[]; dealing: Case[] }
export type Group = { client: string; name: string; statics: Case[]; dealing: Case[] }

const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "")
export const col = (headers: string[], name: string) => headers.findIndex((h) => norm(h) === norm(name))

/** Comma-separated text (as pasted) -> header row + rows; quoted cells may hold commas; blank lines dropped. */
export function parseCsv(text: string): Table {
  const rows: string[][] = []
  let row: string[] = [], cell = "", quoted = false
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++ }
      else if (ch === '"') quoted = false
      else cell += ch
    } else if (ch === '"') quoted = true
    else if (ch === ",") { row.push(cell.trim()); cell = "" }
    else if (ch === "\n") { row.push(cell.trim()); rows.push(row); row = []; cell = "" }
    else if (ch !== "\r") cell += ch
  }
  row.push(cell.trim())
  rows.push(row)
  const [headers = [], ...rest] = rows.filter((r) => r.some(Boolean))
  return { headers, rows: rest }
}

function read(t: Table, id: string, type: string, sub: string): Case[] {
  const missing = ["Client Number", type, sub].filter((n) => col(t.headers, n) < 0)
  if (missing.length) throw new Error(`No ${missing.join(", ")} column - check the report's first line`)
  const [c, n, ty, s, i] = ["Client Number", "Client Name", type, sub, id].map((h) => col(t.headers, h))
  const first = (...names: string[]) => names.map((h) => col(t.headers, h)).find((k) => k >= 0) ?? -1
  const [as, st, ac, fu, am] = [first("Assigned_to"), first("Stage", "Process Status"), first("Account Number", "Client Account Number"),
    first("Fund Name", "Fund"), first("Amount")]
  const at = (r: string[], k: number) => (k >= 0 && r[k]) || ""
  return t.rows.filter((r) => r[c]).map((r) => {
    const dealing = DEALING.includes((r[ty] || "").trim().toUpperCase())
    return { id: r[i] || "", client: r[c], name: r[n] || "", dealing, kind: (dealing ? r[ty] : r[s]) || "(blank)", values: r,
      f: { assigned: at(r, as), stage: at(r, st), type: at(r, ty), account: at(r, ac), sub: at(r, s), fund: at(r, fu), amount: at(r, am) } }
  })
}

/** BAM report (every row, any Process Status): dealing = Worktype REPURCHASE / PURCHASE / TRANSFER. */
export function fromBam(t: Table): Population {
  const all = read(t, "RequestId", "Worktype", "Sub Worktype")
  return { headers: t.headers, statics: all.filter((x) => !x.dealing), dealing: all.filter((x) => x.dealing) }
}

/** FrontEnd report: drop rows whose Stage is blank or "Static". */
function frontEnd(text: string): Table {
  const t = parseCsv(text)
  const s = col(t.headers, "Stage")
  if (s < 0) throw new Error("No Stage column - check the report's first line")
  return { headers: t.headers, rows: t.rows.filter((r) => r[s] && r[s].toLowerCase() !== "static") }
}

/** Statics come from "All Statics", dealing from the QC Dealing pastes (Repurchases, Purchases, Transfers: same
 *  headers, one paste each); any of them may be empty. */
export function fromFrontEnd(staticsText: string, dealingTexts: string[]): Population {
  const st = staticsText.trim() ? frontEnd(staticsText) : null
  const dl = dealingTexts.filter((t) => t.trim()).map(frontEnd)
  return {
    headers: dl[0]?.headers ?? st?.headers ?? [],
    statics: st ? read(st, "Instruction ID", "Type", "Sub WorkType").filter((x) => !x.dealing) : [],
    dealing: dl.flatMap((t) => read(t, "Instruction ID", "Type", "Sub WorkType").filter((x) => x.dealing)),
  }
}

/** Clients that have both statics and dealing, most dealing first. */
export function linked(p: Population): Group[] {
  const by = new Map<string, Group>()
  const of = (x: Case) => {
    let g = by.get(x.client)
    if (!g) by.set(x.client, (g = { client: x.client, name: "", statics: [], dealing: [] }))
    g.name ||= x.name
    return g
  }
  p.statics.forEach((x) => of(x).statics.push(x))
  p.dealing.forEach((x) => of(x).dealing.push(x))
  return [...by.values()].filter((g) => g.statics.length && g.dealing.length)
    .sort((a, b) => b.dealing.length - a.dealing.length || a.client.localeCompare(b.client))
}

// ---- All cases: every static and dealing case in one table, with filters that combine (AND) ----

/** linked = its Client Number has both a static and a dealing case; shared = its Client Number has 2+ cases;
 *  psdf = Account Number starts with "PS"; qc = Assigned_to is ROLE:QCOfficer. */
export type Row = Case & { linked: boolean; shared: boolean; psdf: boolean; qc: boolean; fundType: string }

/** CCLA's funds (ccla.co.uk, 2026-12): the cash funds are the three Deposit funds - CBF Church of England Deposit,
 *  COIF Charities Deposit and the Public Sector Deposit Fund (PSDF); every other one (Investment, Global Equity,
 *  Property incl. the Local Authorities' Property Fund, Short Duration Bond, UK Equity, Ethical, Multi-Asset ...) is
 *  an investment fund.  A name that fits neither stays blank rather than guessed. */
export function fundType(name: string) {
  if (/deposit|psdf|public sector/i.test(name)) return "Deposit"
  if (/invest|equity|propert|bond|multi.?asset|fixed interest|income|ethical|better world|diversified|lamit|growth|balanced|cautious/i.test(name)) return "Investment"
  return ""
}

export function allCases(p: Population): Row[] {
  const all = [...p.statics, ...p.dealing]
  const n = new Map<string, { s: number; d: number }>()
  all.forEach((x) => { const c = n.get(x.client) ?? { s: 0, d: 0 }; x.dealing ? c.d++ : c.s++; n.set(x.client, c) })
  return all.map((x) => {
    const c = n.get(x.client)!
    return { ...x, linked: c.s > 0 && c.d > 0, shared: c.s + c.d > 1,
      psdf: x.f.account.trim().toUpperCase().startsWith("PS"), qc: norm(x.f.assigned) === "roleqcofficer", fundType: fundType(x.f.fund) }
  })
}

/** Yes / no switches ("" = either) and one value per list column ("" = any). */
export type Filters = { psdf: string; linked: string; shared: string; qc: string; kind: string
  stage: string; type: string; sub: string; text: string }
export const NO_FILTERS: Filters = { psdf: "", linked: "", shared: "", qc: "", kind: "", stage: "", type: "", sub: "", text: "" }
/** The first view after pasting (user, 2026-12-11): dealing, not linked to a static, assigned to ROLE:QCOfficer. */
export const QC_DEALING: Filters = { ...NO_FILTERS, kind: "dealing", linked: "no", qc: "yes" }

export function filterRows(rows: Row[], f: Filters): Row[] {
  const yes = (want: string, v: boolean) => !want || (want === "yes") === v
  const words = f.text.toLowerCase().split(/\s+/).filter(Boolean)
  return rows.filter((r) => yes(f.psdf, r.psdf) && yes(f.linked, r.linked) && yes(f.shared, r.shared) && yes(f.qc, r.qc)
    && (!f.kind || (f.kind === "dealing") === r.dealing)
    && (!f.stage || r.f.stage === f.stage) && (!f.type || r.f.type === f.type) && (!f.sub || r.f.sub === f.sub)
    && words.every((w) => [r.id, r.client, r.name, r.f.account, r.f.assigned].some((v) => v.toLowerCase().includes(w))))
}

/** The All cases table as plain rows, for Copy / Download Excel. */
export function caseTable(rows: Row[]) {
  return {
    headers: ["Assigned to", "Stage", "Type", "Account Number", "PSDF", "Fund Name", "Fund type", "Client Number", "Sub WorkType", "Instruction ID", "Linked static + dealing"],
    rows: rows.map((r) => [r.f.assigned, r.f.stage, r.f.type, r.f.account, r.psdf ? "PSDF" : "", r.f.fund, r.fundType, r.client, r.f.sub, r.id, r.linked ? "Yes" : "No"]),
  }
}

/** What the System 1 side bar gets: the QC Dealing cases, only the fields it shows and System 2 needs. */
export const barRows = (rows: Row[]) => filterRows(rows, QC_DEALING).map((r) => ({
  id: r.id, account: r.f.account, amount: r.f.amount, client: r.client, name: r.name, type: r.f.type, fund: r.f.fund, fundType: r.fundType, psdf: r.psdf }))

/** [label, count] by kind, biggest first. */
export function countBy(cases: Case[]): [string, number][] {
  const m = new Map<string, number>()
  cases.forEach((x) => m.set(x.kind, (m.get(x.kind) || 0) + 1))
  return [...m].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
}

/** One row per linked dealing case: its own columns + the client's static Sub WorkTypes. */
export function exportRows(p: Population, groups: Group[]) {
  const headers = [...p.headers, "Linked static Sub WorkTypes"]
  const rows = groups.flatMap((g) => {
    const link = countBy(g.statics).map(([k, n]) => `${k} (${n})`).join("; ")
    return g.dealing.map((d) => [...p.headers.map((_, i) => d.values[i] ?? ""), link])
  })
  return { headers, rows }
}

/** An HTML table with grid lines: Teams (and Outlook, Word, Excel) paste it as a real table. */
export function toHtml(headers: string[], rows: string[][]) {
  const esc = (s: string) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  const cell = (tag: string, c: string) => `<${tag} style="border:1px solid #8a94a6;padding:4px 8px;text-align:left${tag === "th" ? ";background:#e7eff6" : ""}">${esc(c)}</${tag}>`
  return `<table style="border-collapse:collapse"><tr>${headers.map((h) => cell("th", h)).join("")}</tr>`
    + rows.map((r) => `<tr>${r.map((c) => cell("td", c)).join("")}</tr>`).join("") + "</table>"
}

/** Tab-separated, so a paste into Excel lands in columns. */
export const toTsv = (headers: string[], rows: string[][]) =>
  [headers, ...rows].map((r) => r.map((c) => String(c).replace(/[\t\r\n]+/g, " ")).join("\t")).join("\n")
