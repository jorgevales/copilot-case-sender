// Self-check for lib/explore.ts (run: node ui/web/tests/explore.check.ts - Node 22.18+ reads TypeScript; run by tests/test_ui.py)
import assert from "node:assert/strict"
import { allCases, barRows, caseTable, exportRows, filterRows, fromBam, fromFrontEnd, fundType, linked, NO_FILTERS, parseCsv, QC_DEALING, toHtml } from "../lib/explore.ts"

const head = "Stage,Assigned_to,Type,Account Number,Client Number,Received Date,Due Date,Pended Until,Creation Date,Amount,Instruction ID,Fund Name,Client Name,Sub WorkType"
const statics = [head,
  "Review,ann,CHANGE OF ADDRESS,A1,C1,,,,,,S1,F,\"Smith, Jo\",Change of Address",
  "Static,ann,BANK DETAILS,A1,C1,,,,,,S2,F,\"Smith, Jo\",Bank Details",      // Stage Static: dropped
  ",ann,BANK DETAILS,A1,C1,,,,,,S3,F,\"Smith, Jo\",Bank Details",            // blank Stage: dropped
  "",
  "Review,bob,SIGNATORY,A9,C9,,,,,,S4,F,Nobody,Signatory"].join("\r\n")
const dealing = [head,
  "QC,cat,PURCHASE,A1,C1,,,,,100,D1,F,\"Smith, Jo\",Purchase",
  "QC,cat,TRANSFER,A2,C2,,,,,5,D2,F,Other,Transfer",                         // no static for C2: not linked
  "QC,cat,CHANGE OF ADDRESS,A1,C1,,,,,,X1,F,\"Smith, Jo\",Change of Address"].join("\n")   // not a dealing Type

assert.equal(parseCsv('a,"b, c"\n\n1,2').rows.length, 1)
const p = fromFrontEnd(statics, ["", dealing, ""])                 // only Purchases pasted
assert.deepEqual(p.statics.map((x) => x.id), ["S1", "S4"])
assert.deepEqual(p.dealing.map((x) => x.id), ["D1", "D2"])
const three = fromFrontEnd(statics, [head + "\nQC,cat,REPURCHASE,A1,C1,,,,,1,R1,F,x,", dealing, head + "\nQC,cat,TRANSFER,A1,C1,,,,,1,T1,F,x,"])
assert.deepEqual(three.dealing.map((x) => x.id), ["R1", "D1", "D2", "T1"])
assert.ok(toHtml(["A"], [["<b>"]]).includes("<td") && toHtml(["A"], [["<b>"]]).includes("&lt;b&gt;"))
const g = linked(p)
assert.equal(g.length, 1)
assert.equal(g[0].name, "Smith, Jo")
const out = exportRows(p, g)
assert.equal(out.rows.length, 1)
assert.equal(out.rows[0].at(-1), "Change of Address (1)")

const bam = fromBam({ headers: ["RequestId", "Worktype", "Sub Worktype", "Client Number"],
  rows: [["r1", "Statics", "Change of Address", "C1"], ["r2", "purchase", "", "C1"], ["r3", "TRANSFER", "", "C3"]] })
assert.deepEqual(linked(bam).map((x) => x.dealing.map((d) => d.id)), [["r2"]])

// All cases: linked / same client / PSDF / QC Officer, and filters that combine
const mix = fromFrontEnd([head, "Review,ROLE:QCOfficer,CHANGE OF ADDRESS,PS123,C1,,,,,,S1,F,x,Change of Address",
  "Review,bob,SIGNATORY,A9,C9,,,,,,S4,F,y,Signatory", "Review,bob,SIGNATORY,PS9,C7,,,,,,S5,F,z,Signatory",
  "Review,bob,BANK DETAILS,PS8,C7,,,,,,S6,F,z,Bank Details"].join("\n"), ["", dealing, ""])
const rows = allCases(mix)
const by = (id: string) => rows.find((r) => r.id === id)!
assert.deepEqual([by("S1").linked, by("D1").linked, by("D2").linked, by("S4").linked], [true, true, false, false])
assert.deepEqual([by("S1").psdf, by("S1").qc, by("S4").qc, by("S1").f.assigned, by("D1").f.type], [true, true, false, "ROLE:QCOfficer", "PURCHASE"])
assert.deepEqual([by("S5").shared, by("S4").shared, by("D2").shared], [true, false, false])
const ids = (f: Partial<typeof NO_FILTERS>) => filterRows(rows, { ...NO_FILTERS, ...f }).map((r) => r.id).sort()
assert.deepEqual(ids({ psdf: "yes", linked: "no", shared: "yes" }), ["S5", "S6"])
assert.deepEqual(ids({ kind: "dealing", linked: "no" }), ["D2"])
assert.deepEqual(ids({ qc: "yes" }), ["S1"])
assert.deepEqual(ids({ sub: "Signatory", text: "c7" }), ["S5"])
assert.equal(caseTable([by("S1")]).rows[0].join("|"), "ROLE:QCOfficer|Review|CHANGE OF ADDRESS|PS123|PSDF|F||C1|Change of Address|S1|Yes")
assert.deepEqual(["CBF Church of England Deposit Fund", "Public Sector Deposit Fund", "COIF Charities Investment Fund",
  "COIF Charities Property Fund", "Short Duration Bond Fund", "", "F"].map(fundType), ["Deposit", "Deposit", "Investment", "Investment", "Investment", "", ""])
// QC Dealing = dealing, not linked to a static, ROLE:QCOfficer; the side bar gets exactly those
const qc = allCases(fromFrontEnd(statics, ["", [head, "QC,ROLE:QCOfficer,PURCHASE,PS7,C2,,,,,1,Q1,COIF Charities Investment Fund,x,",
  "QC,ROLE:QCOfficer,PURCHASE,A1,C1,,,,,1,Q2,F,x,", "QC,cat,PURCHASE,A5,C5,,,,,1,Q3,F,x,"].join("\n"), ""]))
assert.deepEqual(filterRows(qc, QC_DEALING).map((r) => r.id), ["Q1"])
assert.deepEqual(barRows(qc), [{ id: "Q1", account: "PS7", amount: "1", client: "C2", name: "x", type: "PURCHASE", fund: "COIF Charities Investment Fund", fundType: "Investment", psdf: true }])
console.log("explore checks passed")
