// Self-check for lib/explore.ts (run: node ui/web/tests/explore.check.ts - Node 22.18+ reads TypeScript; run by tests/test_ui.py)
import assert from "node:assert/strict"
import { exportRows, fromBam, fromFrontEnd, linked, parseCsv, toHtml } from "../lib/explore.ts"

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
console.log("explore checks passed")
