// Population module: the BAM report, or the two FrontEnd reports ("All Statics" + "QC Dealing"), turned into
// static and dealing cases linked by Client Number.  Plain functions (no React) so tests/explore.check.ts runs them.

export const DEALING = ["REPURCHASE", "PURCHASE", "TRANSFER"]

export type Table = { headers: string[]; rows: string[][] }
/** kind = the static's Sub WorkType, or the dealing's Type (BAM: Worktype) */
export type Case = { id: string; client: string; name: string; dealing: boolean; kind: string; values: string[] }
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
  return t.rows.filter((r) => r[c]).map((r) => {
    const dealing = DEALING.includes((r[ty] || "").trim().toUpperCase())
    return { id: r[i] || "", client: r[c], name: r[n] || "", dealing, kind: (dealing ? r[ty] : r[s]) || "(blank)", values: r }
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
