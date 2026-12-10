type Dated = { day: string; t: string }

export type Instruction = Dated & {
  id: string; cust: string; acc: string; sub: string; status?: string; voided?: boolean
}

export type TimelineDocument = Dated & {
  id: string; name: string; type: string; kind: string; unidentified: boolean; in: string[]
  references: Record<string, { by: string; preview: boolean }>
}

export type Timeline = {
  run: string; customers: Record<string, string>; instructions: Instruction[]; documents: TimelineDocument[]; hasMap: boolean
}

// Use shared sizes so the timeline can place cards, labels and documents together.
export const CARD_WIDTH = 246
export const CARD_HEIGHT = 92
export const DOC_HEIGHT = 48
export const LABEL_WIDTH = 164
const GAP = 84
const TOP = 38
const JOIN = 15
const RADIUS = 8

type Position = { x: number; y: number; column: number }
type Link = { instruction: string; document: string }
type Wire = { path: string; links: Link[] }

const timestamp = ({ day, t }: Dated) => day && t ? Date.parse(day + "T" + t + ":00Z") / 60000 : Infinity
const chronological = (a: Dated, b: Dated) => timestamp(a) - timestamp(b)
// Show file and instruction dates in a readable form.
export const dateLabel = (day: string, long = false) => day
  ? new Date(day + "T12:00:00").toLocaleDateString("en-GB", {
    weekday: long ? "short" : undefined, day: "numeric", month: "short", year: long ? "numeric" : undefined,
  })
  : "Date unknown"
export const dateTime = ({ day, t }: Dated) => day ? [dateLabel(day), t].filter(Boolean).join(" ") : "Date unknown"

// Place the instructions and documents in date order and work out where each item fits.
export function arrangeTimeline(instructions: Instruction[], documents: TimelineDocument[]) {
  const times = [...new Set([...instructions, ...documents].map(timestamp))].sort((a, b) => a - b)
  const columns: { x: number; first: number; last: number }[] = []
  const columnOf = new Map<number, number>()
  for (const minute of times) {
    const last = columns.at(-1)
    // Midnight always starts a new column. Missing dates share a column of their own.
    if (!last || minute - last.first > JOIN || Math.floor(minute / 1440) !== Math.floor(last.first / 1440)) {
      columns.push({ x: LABEL_WIDTH + columns.length * (CARD_WIDTH + GAP), first: minute, last: minute })
    } else {
      last.last = minute
    }
    columnOf.set(minute, columns.length - 1)
  }
  const position = (item: Dated, y: number): Position => {
    const column = columnOf.get(timestamp(item))!
    return { x: columns[column].x, y, column }
  }
  const cards = new Map<string, Position>()
  const rows: { sub: string; y: number; height: number }[] = []
  const byType = new Map<string, Instruction[]>()
  for (const item of [...instructions].sort(chronological)) {
    const group = byType.get(item.sub) ?? []
    group.push(item)
    byType.set(item.sub, group)
  }
  let y = TOP
  for (const [sub, items] of byType) {
    let nextLane = 0
    for (const voided of [false, true]) {
      const used = new Map<number, number>()
      const start = nextLane
      for (const item of items.filter((i) => Boolean(i.voided) === voided)) {
        const p = position(item, 0)
        const lane = used.get(p.column) ?? start
        p.y = y + 10 + lane * (CARD_HEIGHT + 10)
        cards.set(item.id, p)
        used.set(p.column, lane + 1)
        nextLane = Math.max(nextLane, lane + 1)
      }
    }
    const height = nextLane * (CARD_HEIGHT + 10) + 10
    rows.push({ sub, y, height })
    y += height
  }
  const documentsY = y + 20
  const tiles = new Map([...documents].sort(chronological).map((d, i) => [d.id, position(d, documentsY + i * (DOC_HEIGHT + 8))]))
  return {
    columns, rows, cards, tiles, documentsY,
    width: Math.max(640, LABEL_WIDTH + columns.length * (CARD_WIDTH + GAP)),
    height: documents.length ? documentsY + documents.length * (DOC_HEIGHT + 8) + 8 : y + 12,
    wires: routeLinks(documents, cards, tiles, columns),
  }
}

// Draw connections between each document and the instructions that refer to it.
function routeLinks(documents: TimelineDocument[], cards: Map<string, Position>, tiles: Map<string, Position>, columns: { x: number }[]) {
  const parent = new Map<string, string>()
  const linksByInstruction = new Map<string, Link[]>()
  const root = (id: string) => {
    let current = id
    while (parent.has(current)) current = parent.get(current)!
    return current
  }
  for (const doc of documents) {
    const representative = new Map<number, string>()
    for (const instruction of doc.in) {
      const p = cards.get(instruction)
      if (!p) continue
      const links = linksByInstruction.get(instruction) ?? []
      links.push({ instruction, document: doc.id })
      linksByInstruction.set(instruction, links)
      const previous = representative.get(p.column)
      if (previous === undefined) representative.set(p.column, instruction)
      else if (root(instruction) !== root(previous)) parent.set(root(instruction), root(previous))
    }
  }
  const groups = new Map<string, string[]>()
  for (const id of linksByInstruction.keys()) {
    const key = root(id)
    const members = groups.get(key) ?? []
    members.push(id)
    groups.set(key, members)
  }
  const cardMiddle = (id: string) => cards.get(id)!.y + CARD_HEIGHT / 2
  const docMiddle = (id: string) => tiles.get(id)!.y + DOC_HEIGHT / 2
  const byColumn = columns.map(() => [] as string[][])
  for (const members of groups.values()) {
    members.sort((a, b) => cardMiddle(a) - cardMiddle(b))
    byColumn[cards.get(members[0])!.column].push(members)
  }
  const wires: Wire[] = []
  byColumn.forEach((groups, column) => {
    groups.sort((a, b) => cardMiddle(a[0]) - cardMiddle(b[0]))
    const step = Math.min(9, (GAP - 28) / Math.max(1, groups.length - 1))
    groups.forEach((members, index) => {
      const edge = columns[column].x + CARD_WIDTH
      const x = edge + 14 + (groups.length - 1 - index) * step
      const byDocument = new Map<string, Link[]>()
      for (const id of members) {
        const y = cardMiddle(id)
        const links = linksByInstruction.get(id)!
        wires.push({ path: ["M", edge, y, "H", x - RADIUS, "Q", x, y, x, y + RADIUS].join(" "), links })
        for (const link of links) {
          const incoming = byDocument.get(link.document) ?? []
          incoming.push(link)
          byDocument.set(link.document, incoming)
        }
      }
      // Each shared section carries only the links between cards above it and documents below it.
      const stops = [...new Set([
        ...members.map((id) => cardMiddle(id) + RADIUS),
        ...Array.from(byDocument.keys(), (id) => docMiddle(id) - RADIUS),
      ])].sort((a, b) => a - b)
      const all = [...byDocument.values()].flat()
      for (let i = 1; i < stops.length; i++) {
        const a = stops[i - 1], b = stops[i]
        const links = all.filter((l) => cardMiddle(l.instruction) + RADIUS <= a && docMiddle(l.document) - RADIUS >= b)
        if (links.length) wires.push({ path: ["M", x, a, "V", b].join(" "), links })
      }
      for (const [id, links] of byDocument) {
        const y = docMiddle(id), left = tiles.get(id)!.x
        const end = left < x ? left + CARD_WIDTH : left
        const direction = Math.sign(end - x)
        wires.push({ path: ["M", x, y - RADIUS, "Q", x, y, x + direction * RADIUS, y, "H", end].join(" "), links })
      }
    })
  })
  return wires
}
