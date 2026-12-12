// The assistant: a side bar on every System 1 queue page, drawn by orchestrator/qc_bar.py (user, 2026-12-11).
// Its own closed shadow root: System 1's styles never reach it, and it reads or clicks System 1 only when YOU press one
// of its buttons (Extract all cases, All good Repo / Purchase, Fill capture).
// Built element by element (no innerHTML, no inline <style>): pages with Trusted Types / CSP would refuse those.
// Placeholders filled by qc_bar.py: ORIGIN (start of system1_url), ANYWHERE (System 1 is in a frame of this page),
// SYSTEM1 / SYSTEM2 (your names), LOGOS (the CCLA and FNZ logos as element trees) and the ALL_GOOD scripts.
(() => {
  const ORIGIN = __ORIGIN__, ANYWHERE = __ANYWHERE__, S2 = __SYSTEM2__, S1 = __SYSTEM1__, LOGOS = __LOGOS__, VERSION = __VERSION__
  if (window.top !== window || !(ANYWHERE || location.href.startsWith(ORIGIN))) return
  const there = document.getElementById("ccla-qc-bar")
  if ((there && there.dataset.v === VERSION) || window.__cclaQcBarMounting) return
  if (window.__cclaQcBarRemove) window.__cclaQcBarRemove()        // an earlier panel (thrown away, or an older version)
  if (document.getElementById("ccla-qc-bar")) document.getElementById("ccla-qc-bar").remove()
  window.__cclaQcBarMounting = true
  /*__ALLGOOD__*/
  const OUTCOMES = { GOOD_TO_GO: "Good to go", GOOD_TO_GO_WITH_REGISTER_ACTIONS: "Good to go + Register actions", REFER_TO_CCLA: "Refer to CCLA",
    REINDEX: "Reindex", PEND: "Pend", MANUAL_REVIEW_REQUIRED: "Manual review" }
  const KEY = "ccla-qc-bar", W = 420, DEALING = ["REPURCHASE", "PURCHASE", "TRANSFER"]
  const CSS = `
    :host { all: initial }
    * { box-sizing: border-box; margin: 0; font-family: "IBM Plex Sans", "Segoe UI", system-ui, sans-serif }
    .bar, .tab { position: fixed; z-index: 2147483647 }
    .bar { top: 0; right: 0; height: 100vh; width: ${W}px; display: flex; flex-direction: column; font-size: 13px; color: #f5f4f0;
      background: rgb(14 14 14 / .96); backdrop-filter: blur(24px) saturate(160%);
      box-shadow: -1px 0 0 rgb(255 255 255 / .08), -24px 0 60px -30px rgb(0 0 0 / .8); transition: transform .42s cubic-bezier(.22,1,.36,1) }
    .bar.shut { transform: translateX(${W}px) }
    .tab { top: 50%; right: 0; transform: translateY(-50%); width: 32px; padding: 16px 0; border: 0; cursor: pointer;
      background: #101010; color: #f5f4f0; border-radius: 8px 0 0 8px; writing-mode: vertical-rl; letter-spacing: .04em;
      font: 600 12px/1 "IBM Plex Sans", "Segoe UI", system-ui, sans-serif;
      box-shadow: -1px 0 0 rgb(255 255 255 / .1), -8px 0 24px -12px rgb(0 0 0 / .7); transition: transform .42s cubic-bezier(.22,1,.36,1), opacity .2s }
    .tab:active { transform: translateY(-50%) scale(.96) }
    .tab.hide { opacity: 0; pointer-events: none; transform: translateY(-50%) translateX(32px) }
    header { padding: 16px 18px 12px; display: flex; align-items: center; gap: 10px }
    .brand { display: flex; align-items: center; gap: 8px }
    .brand svg { height: 18px; width: auto; display: block }
    .brand svg :is(path, polygon, circle, ellipse, polyline) { fill: #f5f4f0 }
    .x { font-size: 11px; color: rgb(245 244 240 / .46) }
    .you { margin-left: auto; border: 0; background: none; color: rgb(245 244 240 / .55); font-size: 12px; cursor: pointer; max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
    .you:hover { color: #f5f4f0 }
    .icon { width: 30px; height: 30px; border: 0; border-radius: 6px; cursor: pointer; background: rgb(255 255 255 / .06); color: #f5f4f0; font-size: 16px; flex: none }
    .icon:hover { background: rgb(255 255 255 / .12) }
    .intro { position: absolute; inset: 0; z-index: 5; display: grid; place-content: center; justify-items: center; gap: 18px; background: #0e0e0e;
      animation: curtain .5s cubic-bezier(.4,0,1,1) 1.3s forwards }
    .intro .brand svg { height: 30px; opacity: 0; animation: rise .8s cubic-bezier(.22,1,.36,1) forwards }
    .intro .brand .x { opacity: 0; animation: rise .8s cubic-bezier(.22,1,.36,1) .15s forwards }
    .intro .brand svg:last-child { animation-delay: .3s }
    .intro .line { width: 160px; height: 1px; background: linear-gradient(90deg, transparent, #f5f4f0, transparent); transform: scaleX(0); animation: draw .9s cubic-bezier(.22,1,.36,1) .4s forwards }
    @keyframes rise { from { opacity: 0; transform: translateY(14px); filter: blur(10px) } to { opacity: 1; transform: none; filter: none } }
    @keyframes draw { to { transform: scaleX(1) } }
    @keyframes curtain { to { opacity: 0; visibility: hidden } }
    .ask { position: absolute; inset: 0; z-index: 4; display: grid; place-content: center; gap: 12px; padding: 40px; background: #0e0e0e; text-align: center }
    .ask p { color: rgb(245 244 240 / .6); font-size: 12.5px; line-height: 1.5 }
    .ask h2 { font-size: 19px; font-weight: 400; letter-spacing: -.02em }
    .eyebrow { font: 500 10.5px/1 "IBM Plex Mono", Consolas, monospace; letter-spacing: .08em; text-transform: uppercase; color: rgb(245 244 240 / .46) }
    .body { flex: 1; overflow-y: auto; scrollbar-width: thin; scrollbar-color: rgb(255 255 255 / .15) transparent; padding-bottom: 8px }
    .sec { padding: 12px 18px; border-top: 1px solid rgb(255 255 255 / .07) }
    .head { margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; gap: 8px }
    .actions { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px }
    .tag { margin-left: 8px; padding: 1px 6px; border-radius: 4px; background: rgb(232 169 58 / .2); color: #8a5a00; font-size: 10px; font-weight: 700; letter-spacing: .03em; vertical-align: 1px }
    .act { height: 36px; border: 0; border-radius: 7px; cursor: pointer; background: rgb(255 255 255 / .07); color: #f5f4f0; font-size: 12.5px; font-weight: 600;
      box-shadow: inset 0 0 0 1px rgb(255 255 255 / .08); transition: background .15s, transform .1s ease-out }
    .act:hover { background: rgb(255 255 255 / .12) } .act:active { transform: scale(.98) }
    .act.main { grid-column: span 3; background: #f3efe6; color: #1c1b18; box-shadow: none } .act.main:hover { background: #fbfaf7 }
    .act:disabled { opacity: .4; pointer-events: none }
    .note { margin-top: 8px; font-size: 12px; color: rgb(245 244 240 / .6); display: flex; gap: 8px; align-items: center }
    .msg { margin: 10px 18px 0; padding: 10px 12px; border-radius: 7px; font-size: 12.5px; line-height: 1.45; white-space: pre-wrap; display: flex; gap: 10px }
    .msg.ok { background: rgb(60 207 145 / .12); color: #a6f0cf } .msg.bad { background: rgb(242 107 107 / .13); color: #ffb4b4 }
    .msg button { margin-left: auto; align-self: flex-start; border: 0; background: none; color: inherit; cursor: pointer; font-size: 14px }
    .warn { margin: 10px 18px 0; padding: 8px 12px; border-radius: 7px; background: rgb(232 169 58 / .14); color: #f6d39a; font-size: 12.5px; font-weight: 600 }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px }
    .chip { height: 26px; padding: 0 10px; border: 0; border-radius: 6px; cursor: pointer; background: rgb(255 255 255 / .06); color: rgb(245 244 240 / .7); font-size: 12px; font-weight: 600 }
    .chip.on { background: #f3efe6; color: #1c1b18 }
    .field { width: 100%; height: 34px; border: 0; border-radius: 7px; padding: 0 10px; background: rgb(255 255 255 / .06); color: #f5f4f0; font-size: 12.5px; outline: none;
      box-shadow: inset 0 0 0 1px rgb(255 255 255 / .1) }
    .field:focus { box-shadow: inset 0 0 0 1.5px #f3efe6 }
    .tools { display: flex; align-items: center; gap: 10px; padding: 10px 2px 4px; color: rgb(245 244 240 / .68); font-size: 12.5px }
    .tools label { display: flex; align-items: center; gap: 9px; cursor: pointer } .tools span:last-child { margin-left: auto }
    input[type=checkbox] { appearance: none; width: 16px; height: 16px; border-radius: 4px; flex: none; cursor: pointer; margin: 0;
      box-shadow: inset 0 0 0 1.5px rgb(255 255 255 / .3); display: grid; place-content: center }
    input[type=checkbox]:checked, input[type=checkbox]:indeterminate { background: #f3efe6; box-shadow: none }
    input[type=checkbox]:checked::after { content: ""; width: 8px; height: 4px; border: solid #1c1b18; border-width: 0 0 2px 2px; transform: translateY(-1px) rotate(-45deg) }
    input[type=checkbox]:indeterminate::after { content: ""; width: 8px; height: 2px; background: #1c1b18 }
    ul { list-style: none; padding: 0 }
    li.case { display: grid; grid-template-columns: 16px 1fr auto; gap: 5px 11px; align-items: center; padding: 10px; margin: 0 -10px; border-radius: 7px; cursor: pointer }
    li.case:hover { background: rgb(255 255 255 / .04) } li.case.on { background: rgb(243 239 230 / .07) }
    li.case > input { grid-row: span 3; align-self: start; margin-top: 2px }
    .top { display: flex; align-items: center; gap: 8px; min-width: 0 }
    .acct { font: 600 12.5px "IBM Plex Mono", Consolas, monospace; padding: 2px 6px; margin-left: -6px; border-radius: 4px }
    .acct.psdf { background: #15234a; color: #bccbff }
    .amount { font: 500 12.5px "IBM Plex Mono", Consolas, monospace; color: rgb(245 244 240 / .85) }
    .type { font-size: 11.5px; font-weight: 600; letter-spacing: .02em; color: rgb(245 244 240 / .75); text-align: right }
    .who { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: rgb(245 244 240 / .55); font-size: 12px }
    .fund { justify-self: end; font-size: 11px; font-weight: 600; padding: 2px 6px; border-radius: 4px; background: rgb(255 255 255 / .06); color: rgb(245 244 240 / .75) }
    .fund.inv { background: rgb(240 200 80 / .14); color: #f3dc8a }
    .idline { grid-column: 2 / 4; display: flex; align-items: center; gap: 6px }
    .iid { font: 500 11.5px "IBM Plex Mono", Consolas, monospace; color: rgb(245 244 240 / .8); user-select: all }
    .copy { border: 0; border-radius: 5px; padding: 2px 7px; cursor: pointer; background: rgb(255 255 255 / .07); color: rgb(245 244 240 / .75); font-size: 11px; font-weight: 600 }
    .copy:hover { background: rgb(255 255 255 / .14) }
    .empty { padding: 14px 2px; color: rgb(245 244 240 / .46); line-height: 1.5; font-size: 12.5px }
    .assign { width: 100%; margin-top: 10px; height: 40px; border: 0; border-radius: 8px; cursor: pointer; background: #f3efe6; color: #1c1b18; font-size: 13.5px; font-weight: 600 }
    .assign:disabled { opacity: .35; cursor: not-allowed }
    li.mine { padding: 10px; margin: 0 -10px 8px; border-radius: 7px; background: rgb(255 255 255 / .04); display: grid; gap: 7px }
    .row2 { display: flex; gap: 8px; align-items: center; flex-wrap: wrap }
    .state { font-size: 11.5px; display: flex; gap: 7px; align-items: center; color: rgb(245 244 240 / .6) }
    .state.failed { color: #ffb4b4 } .state.ready { color: #a6f0cf } .state.check { color: #f6d39a }
    .btns { display: flex; gap: 6px; align-items: center; margin-top: 2px }
    .morewrap { margin-left: auto }
    .small.more { width: 30px; padding: 0; font-size: 15px; letter-spacing: .04em; background: none; color: rgb(245 244 240 / .7) }
    .small.more:hover, .small.more.on { background: rgb(255 255 255 / .1); color: #f5f4f0 }
    .menu { position: absolute; z-index: 6; min-width: 188px; padding: 4px; border-radius: 10px; display: grid; background: rgb(30 30 30 / .98);
      box-shadow: inset 0 0 0 1px rgb(255 255 255 / .09), 0 14px 36px -10px rgb(0 0 0 / .8); transform-origin: top right }
    .menu.pop { animation: pop .16s cubic-bezier(.22,1,.36,1) }
    @keyframes pop { from { opacity: 0; transform: scale(.96) } }
    .menu button { height: 32px; padding: 0 10px; border: 0; border-radius: 6px; cursor: pointer; text-align: left; background: none;
      color: rgb(245 244 240 / .78); font-size: 12.5px; font-weight: 500 }
    .menu button:hover { background: rgb(255 255 255 / .08); color: #f5f4f0 }
    .menu button.main { color: #f5f4f0; font-weight: 600 }
    .menu hr { margin: 4px 6px; border: 0; border-top: 1px solid rgb(255 255 255 / .08) }
    .small { height: 30px; padding: 0 12px; border: 0; border-radius: 6px; cursor: pointer; background: rgb(255 255 255 / .08); color: #f5f4f0; font-weight: 600; font-size: 12px }
    .small.light { background: #f3efe6; color: #1c1b18 } .small:disabled { opacity: .4; pointer-events: none }
    table { width: 100%; border-collapse: collapse; font-size: 11.5px }
    th { text-align: left; font-weight: 500; color: rgb(245 244 240 / .46); padding: 4px 4px }
    td { padding: 5px 4px; border-top: 1px solid rgb(255 255 255 / .06); font-family: "IBM Plex Mono", Consolas, monospace }
    tr.new td { color: #f5f4f0 } tr.old td { color: rgb(245 244 240 / .45) }
    .verdict { margin-top: 8px; display: flex; gap: 7px; align-items: center; font-size: 12.5px; font-weight: 600; line-height: 1.35 }
    .verdict.ready { color: #a6f0cf } .verdict.needs { color: #f6d39a } .verdict.wait { color: rgb(245 244 240 / .6); font-weight: 500 }
    .meta { margin-top: 4px; display: flex; gap: 10px; font-size: 11.5px; color: rgb(245 244 240 / .5); white-space: nowrap; overflow: hidden }
    .meta span:last-child { overflow: hidden; text-overflow: ellipsis } .meta .okc { color: #a6f0cf } .meta .warnc { color: #f6d39a }
    .switch { display: flex; align-items: center; gap: 10px; margin-top: 10px; padding: 9px 12px; border-radius: 7px; background: rgb(255 255 255 / .05); font-size: 12.5px }
    .switch .note { margin: 0 }
    .switch button { margin-left: auto; flex: none; width: 44px; height: 24px; border: 0; border-radius: 12px; cursor: pointer; position: relative;
      background: rgb(255 255 255 / .18); transition: background .2s }
    .switch button::after { content: ""; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%; background: #f5f4f0; transition: transform .2s cubic-bezier(.22,1,.36,1) }
    .switch button.on { background: #3ccf91 } .switch button.on::after { transform: translateX(20px) }
    .ai { margin-top: 6px; padding: 8px 10px; border-radius: 6px; background: rgb(255 255 255 / .05); font-size: 12px; line-height: 1.45; white-space: pre-wrap; cursor: pointer; max-height: 4.4em; overflow: hidden }
    .ai.open { max-height: none; cursor: default }
    .ai:has(.badge) { max-height: none; cursor: default; display: grid; gap: 4px }
    .badge { justify-self: start; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; letter-spacing: .02em }
    .badge.good { background: rgb(60 207 145 / .16); color: #a6f0cf } .badge.mid { background: rgb(232 169 58 / .16); color: #f6d39a }
    .badge.bad { background: rgb(242 107 107 / .16); color: #ffb4b4 } .ai .conf { font-size: 11px; color: rgb(245 244 240 / .5) }
    .link { border: 0; background: none; color: rgb(245 244 240 / .55); font-size: 11.5px; cursor: pointer; text-decoration: underline }
    footer { padding: 10px 18px 14px; border-top: 1px solid rgb(255 255 255 / .08) }
    .status { display: none; gap: 9px; align-items: flex-start; padding: 9px 12px; border-radius: 6px; line-height: 1.45; font-size: 12.5px; background: rgb(255 255 255 / .05) }
    .status.show { display: flex }
    .status.done { background: rgb(60 207 145 / .12); color: #a6f0cf } .status.failed { background: rgb(242 107 107 / .13); color: #ffb4b4 }
    .status.paused { background: rgb(232 169 58 / .13); color: #f6d39a }
    .status button { margin-left: auto; flex: none; border: 0; border-radius: 6px; padding: 5px 10px; cursor: pointer; background: #f3efe6; color: #1c1b18; font-weight: 600; font-size: 12px }
    .spin { width: 13px; height: 13px; flex: none; border-radius: 50%; border: 2px solid rgb(255 255 255 / .2); border-top-color: #f5f4f0; animation: s .8s linear infinite }
    @keyframes s { to { transform: rotate(360deg) } }
    @media (prefers-reduced-motion: reduce) { .menu.pop { animation: none } .bar, .tab { transition: opacity .2s } .intro, .intro * { animation-duration: .01s !important; animation-delay: 0s !important } }`

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e }
  const svg = ([tag, attrs, kids]) => {                      // a logo from its element tree (no HTML parsing anywhere)
    const e = document.createElementNS("http://www.w3.org/2000/svg", tag)
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v)
    kids.forEach((k) => e.append(svg(k)))
    return e
  }
  const brand = () => { const b = el("span", "brand"); b.append(svg(LOGOS.ccla), el("span", "x", "×"), svg(LOGOS.fnz)); return b }
  const norm = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "")
  const fundType = (n) => /deposit|psdf|public sector/i.test(n) ? "Deposit"
    : /invest|equity|propert|bond|multi.?asset|fixed interest|income|ethical|better world|diversified|lamit|growth|balanced|cautious/i.test(n) ? "Investment" : ""
  const title = (t) => String(t || "").toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase())
  let data = { rows: [], status: { state: "idle" }, extract: {}, signin: null, mine: [], ended: [], name: "", prep: {}, assign: {}, busy: null, counts: {} }, last = "", lost = false, loaded = false, msg = null, naming = false
  let menuFor = null, menuFresh = false; const filling = new Set()   // the open ⋯ menu (one case), Fill capture running
  let sel = new Set(JSON.parse(sessionStorage.getItem(KEY + "-sel") || "[]"))
  let view = sessionStorage.getItem(KEY + "-view") || "qc", kind = sessionStorage.getItem(KEY + "-kind") || "", q = ""
  let mode = sessionStorage.getItem(KEY + "-mode") || "queue", lastWarn = ""   // queue = the dealing list, mine = only your cases
  let open = localStorage.getItem(KEY + "-open") !== "0"
  // Talking to qc_bar.py: a request is a console.debug line it reads; it answers by calling __cclaQcAnswer in the page
  // (the purple pointer's channel on System 1).  The link counts as lost only after 30 s without any answer (the
  // assistant restarting after a new version, or busy for a moment, is not a lost link); an error answer is not either.
  const ASK = "__ccla_qc__:", waiting = new Map(); let seq = 0
  window.__cclaQcAnswer = (id, r) => { const done = waiting.get(id); if (done) { waiting.delete(id); done(r) } }
  const ask = (action, payload) => new Promise((resolve, reject) => {
    const id = `${++seq}-${Math.random().toString(36).slice(2, 8)}`
    waiting.set(id, resolve)
    console.debug(ASK + JSON.stringify({ id, action, payload }))
    setTimeout(() => { if (waiting.delete(id)) reject(new Error("no answer")) }, 15000)
  })
  let heard = Date.now(), ever = false             // ever: the assistant has answered this panel once (it may still be starting)
  const call = async (action, payload) => {
    try { const r = await ask(action, payload); if (r) { heard = Date.now(); ever = true }; lost = Date.now() - heard > (ever ? 30000 : 120000); return r && !r.error ? r : null }
    catch { lost = Date.now() - heard > (ever ? 30000 : 120000); return null }
  }

  const mount = () => {
    if (!document.documentElement || !document.body) return setTimeout(mount, 50)   // init scripts run before the page exists
    try {
    const host = el("div"); host.id = "ccla-qc-bar"; host.dataset.v = VERSION
    const root = host.attachShadow({ mode: "closed" })
    try { const sheet = new CSSStyleSheet(); sheet.replaceSync(CSS); root.adoptedStyleSheets = [sheet] } catch { root.append(el("style", "", CSS)) }
    const tab = el("button", "tab", "Assistant"); tab.title = "Show the assistant"
    const you = el("button", "you"); you.title = "Your name in the ended-cases table - click to change it"
    const icon = el("button", "icon", "›"); icon.title = "Hide (the tab on the right brings it back)"; icon.setAttribute("aria-label", "Hide")
    const header = el("header"); header.append(brand(), you, icon)
    const msgBox = el("div"), warn = el("div"), body = el("div", "body")
    // automations, always on top
    const acts = el("div", "sec"), grid = el("div", "actions"), extractNote = el("div", "note")
    const bExtract = el("button", "act main", "Extract all cases"), bRepo = el("button", "act", "All good Repo"), bPurchase = el("button", "act", "All good Purchase")
    const bTransfer = el("button", "act", "All good Transfer"), bPrepare = el("button", "act main"), prepNote = el("div", "note")
    const counts = el("div", "note"), assignNote = el("div", "note")
    bTransfer.title = "A Transfer has the same checklist questions and answers as a Repurchase (All good Repo)"
    bPrepare.title = `For each of your cases not prepared yet: documents + audit trail, Capture (System 2 values), Checklists > Open All > All good, then back to My Inbox`
    bExtract.title = `Reads every case in this ${S1} queue with the filters set now (Statics, Repurchases / Purchases / Transfers in QC, or none = all) and keeps them in the app`
    // Mission Control (TESTING): OFF at every start; ON = each prepared Repurchase goes to the converter, then the AI reviewer
    const mcRow = el("div", "switch"), mcBtn = el("button"), mcText = el("div")
    mcBtn.setAttribute("role", "switch"); mcBtn.title = "Send each prepared Repurchase to Mission Control (converter, then the Repurchase AI reviewer)"
    mcRow.append(mcText, mcBtn)
    mcBtn.onclick = () => call("mc", { on: !data.mcOn }).then((r) => { if (r) { data = { ...data, ...r }; if (!r.mcOn && r.mcProblem && !data.mcOn) say(r.mcProblem, false) } paint() })
    grid.append(bExtract, bPrepare, bRepo, bPurchase, bTransfer); acts.append(grid, mcRow, extractNote, counts, prepNote, assignNote)
    // dealing cases from the extraction
    const modes = el("div", "chips"), modeSec = el("div", "sec"); modeSec.append(modes)
    const listSec = el("div", "sec"), listHead = el("div", "head"), views = el("div", "chips"), kinds = el("div", "chips")
    const search = el("input", "field"); search.placeholder = "Search instruction ID, account or client number"; search.spellcheck = false
    const all = el("input"); all.type = "checkbox"; const label = el("label"); label.append(all, " Select all")
    const count = el("span"), tools = el("div", "tools"); tools.append(label, count)
    const list = el("ul"), assign = el("button", "assign", "Assign to me")
    listSec.append(listHead, views, kinds, search, tools, list, assign)
    const mineSec = el("div", "sec"), mineHead = el("div", "head"), mineList = el("ul"); mineSec.append(mineHead, mineList)
    const endSec = el("div", "sec"), endHead = el("div", "head"), endTable = el("table"), endBtns = el("div", "btns")
    endSec.append(endHead, endTable, endBtns)
    body.append(acts, modeSec, listSec, mineSec, endSec)
    const box = el("div", "status"), footer = el("footer"); footer.append(box)
    const bar = el("aside", "bar"); bar.setAttribute("aria-label", "CCLA assistant"); bar.append(header, msgBox, warn, body, footer)
    // your name, asked once (after the logo intro) and remembered for your Windows user
    const ask = el("div", "ask"), nameIn = el("input", "field"), nameOk = el("button", "small light", "Save")
    nameIn.placeholder = "Your name"; nameIn.maxLength = 80
    ask.append(el("div", "eyebrow", "Assistant"), el("h2", "", "What is your name?"), el("p", "", "It goes in the 'Completed' column of the cases you end. You can change it later at the top."), nameIn, nameOk)
    const saveName = () => { const n = nameIn.value.trim(); if (!n) return nameIn.focus(); call("name", { name: n }).then((r) => { naming = false; if (r) data = { ...data, ...r }; paint() }) }
    nameOk.onclick = saveName; nameIn.onkeydown = (e) => { if (e.key === "Enter") saveName() }
    you.onclick = () => { naming = true; nameIn.value = data.name || ""; paint(); setTimeout(() => nameIn.focus(), 50) }
    bar.append(ask)
    // the app's opening (logos rise out of a blur, a light draws, it lifts): the first time in a tab, on every reload, and
    // whenever a new version of the assistant shows - not while System 1 moves between its own pages
    const reload = (performance.getEntriesByType("navigation")[0] || {}).type === "reload"
    if (reload || sessionStorage.getItem(KEY + "-intro") !== VERSION) {
      sessionStorage.setItem(KEY + "-intro", VERSION)
      const intro = el("div", "intro"); intro.append(brand(), el("div", "line"), el("div", "eyebrow", "Assistant"))
      bar.append(intro); setTimeout(() => intro.remove(), 2000)
    }
    root.append(tab, bar)
    document.documentElement.appendChild(host)
    const watch = new MutationObserver(() => { if (!host.isConnected && document.documentElement) document.documentElement.appendChild(host) })
    watch.observe(document.documentElement, { childList: true })
    window.__cclaQcBarRemove = () => { watch.disconnect(); host.remove(); clearInterval(timer); document.removeEventListener("click", shut); window.__cclaQcBarRemove = null }

    const say = (text, ok) => { msg = { text, ok }; paint() }
    const show = (v) => { open = v; localStorage.setItem(KEY + "-open", v ? "1" : "0"); bar.classList.toggle("shut", !v); tab.classList.toggle("hide", v) }
    const keep = () => sessionStorage.setItem(KEY + "-sel", JSON.stringify([...sel]))
    const copyText = (text, btn, label) => navigator.clipboard.writeText(text).then(() => { if (btn) { btn.textContent = "Copied"; setTimeout(() => (btn.textContent = label), 1200) } return true },
      () => { say("The browser blocked copying - select the text and press Ctrl+C.", false); return false })
    const copyBtn = (text, label = "Copy") => { const b = el("button", "copy", label); b.onclick = (e) => { e.stopPropagation(); copyText(text, b, label) }; return b }

    // the dealing cases with what the views need (the app's rules: linked = its Client Number also has a static case;
    // QC = ROLE:QCOfficer; PSDF = account starting PS)
    const cases = () => {
      const rows = data.rows.map((r) => ({ ...r, dealing: DEALING.includes(String(r.type || "").trim().toUpperCase()) }))
      const statics = new Set(rows.filter((r) => !r.dealing).map((r) => r.client))
      return rows.filter((r) => r.dealing).map((r) => ({ ...r, linked: statics.has(r.client), qc: norm(r.assigned) === "roleqcofficer",
        psdf: String(r.account || "").trim().toUpperCase().startsWith("PS"), fundType: fundType(r.fund) }))
    }
    const shown = (every) => {
      const words = q.toLowerCase().split(/\s+/).filter(Boolean)
      return every.filter((r) => (view === "qc" ? !r.linked && r.qc : view === "linked" ? r.linked : true)
        && (!kind || String(r.type).toUpperCase() === kind)
        && words.every((w) => [r.id, r.account, r.client].some((v) => String(v || "").toLowerCase().includes(w))))
    }
    const chips = (box, items, value, set) => box.replaceChildren(...items.map(([v, l]) => {
      const b = el("button", "chip" + (value === v ? " on" : ""), l); b.onclick = () => { set(v); paint() }; return b }))

    const caseItem = (r) => {
      const li = el("li", "case" + (sel.has(r.id) ? " on" : ""))
      const cb = el("input"); cb.type = "checkbox"; cb.checked = sel.has(r.id); cb.tabIndex = -1
      const top = el("span", "top"); top.append(el("span", "acct" + (r.psdf ? " psdf" : ""), r.account || "no account"))
      if (r.amount) top.append(el("span", "amount", r.amount))
      const idl = el("div", "idline"); idl.append(el("span", "iid", r.id || "no instruction ID"), copyBtn(r.id))
      li.append(cb, top, el("span", "type", title(r.type)), el("span", "who", [r.client, r.name].filter(Boolean).join(" - ")),
        el("span", "fund" + (r.fundType === "Investment" ? " inv" : ""), r.fundType || ""), idl)
      li.title = r.fund || ""
      li.onclick = () => { sel.has(r.id) ? sel.delete(r.id) : sel.add(r.id); keep(); paint() }
      return li
    }
    const mineItem = (m) => {
      const li = el("li", "mine"), top = el("div", "row2")
      top.append(el("span", "acct", m.account || ""), el("span", "type", title(m.type)))
      const idl = el("div", "row2"); idl.append(el("span", "iid", m.id), copyBtn(m.id))
      li.append(top, idl)
      // a small summary (user, 2026-12-11): the verdict, the latest activity, the checks; the details live in the app
      const prep = m.prep || {}, needs = m.needs || {}, last = (m.log || []).slice(-1)[0]
      const busy = m.state === "queued" || m.state === "running" || prep.state === "running"
      const verdict = el("div", "verdict " + (needs.ready ? "ready" : needs.reasons && needs.reasons.length ? "needs" : "wait"))
      if (busy) verdict.append(el("span", "spin"))
      verdict.append(el("span", "", needs.ready ? "Ready for you to submit" : needs.reasons && needs.reasons.length
        ? `Needs you · ${needs.reasons[0]}` + (needs.reasons.length > 1 ? ` (+${needs.reasons.length - 1})` : "")
        : m.state === "queued" ? (data.signin === false ? `Waiting - sign in to ${S2}` : `${S2} snapshot waiting`)
        : m.state === "running" ? `${S2} snapshot running` : prep.state === "running" ? "Preparing…" : "Not prepared yet"))
      if (needs.reasons && needs.reasons.length) verdict.title = needs.reasons.join("\n")
      li.append(verdict)
      const ck = m.checks || []
      if (ck.length || last) {
        const meta = el("div", "meta")
        if (ck.length) { const bad = ck.filter((c) => c.state === "fail" || c.state === "warn").length
          meta.append(el("span", bad ? "warnc" : "okc", `Checks ${ck.length - bad}/${ck.length}`)); meta.lastChild.title = ck.map((c) => `${c.state === "ok" ? "✓" : c.state === "unknown" ? "?" : "!"} ${c.label}${c.detail ? " - " + c.detail : ""}`).join("\n") }
        if (last) meta.append(el("span", "", `${new Date(last.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} ${last.text}`))
        li.append(meta)
      }
      const mc = m.mc || {}
      if (mc.state) {                               // Mission Control's AI review, for this case
        const look = { running: ["", "AI review: " + (mc.note || "running…")], done: ["ready", "AI review ✓" + (mc.note ? ` - ${mc.note}` : "")],
          unknown: ["check", "AI review: " + (mc.note || "no answer yet")], failed: ["failed", "AI review failed: " + (mc.note || "")] }[mc.state] || ["", mc.state]
        const a = el("div", "state " + look[0]); if (mc.state === "running") a.append(el("span", "spin")); a.append(el("span", "", look[1])); li.append(a)
        const rv = mc.review
        if (rv) {                                   // the Repurchase reviewer: outcome, its summary line, the counts
          const o = rv.overall_outcome || "", good = o === "GOOD_TO_GO", warnish = o === "GOOD_TO_GO_WITH_REGISTER_ACTIONS" || o === "PEND"
          const box = el("div", "ai"), badge = el("span", "badge " + (good ? "good" : warnish ? "mid" : "bad"), OUTCOMES[o] || o)
          const n = [(rv.adhoc_reasons || []).length && `${rv.adhoc_reasons.length} referral reason${rv.adhoc_reasons.length > 1 ? "s" : ""}`,
            (rv.register_actions || []).length && `${rv.register_actions.length} Register action${rv.register_actions.length > 1 ? "s" : ""}`].filter(Boolean).join(" · ")
          box.append(badge, el("span", "conf", `${rv.confidence || "?"} confidence`), el("div", "", rv.summary || ""))
          if (n) box.append(el("div", "conf", n))
          const fill = m.fill || {}
          if (fill.state) box.append(el("div", "conf", { waiting: "Checklists will be updated from these answers", running: "Updating the checklists…", done: "Checklists updated from these answers ✓", failed: "Checklists not updated: " + (fill.note || "") }[fill.state] || ""))
          li.append(box)
        } else if (mc.text) { const t = el("div", "ai", mc.text); t.title = "Click to show all of it"; t.onclick = () => t.classList.add("open"); li.append(t) }
      }
      // the buttons (user, 2026-12-12): only Details and Prepare again in sight; everything else in the ⋯ menu
      const btns = el("div", "btns")
      const d = el("button", "small", "Details"); d.title = "Everything about this case in the app (checks, activity, snapshot) - in the app's one tab"
      d.onclick = () => call("details", { id: m.id }).then((r) => {   // the open app tab moves to this case (qc_bar.py)
        if (!(r && r.shown) && data.app) window.open(data.app.replace(/#.*$/, "") + "#assistant/" + encodeURIComponent(m.id), "ccla-app") })
      btns.append(d)
      const preparing = (data.prep || {}).state === "running" && ((data.prep || {}).ids || []).includes(m.id)
      if (["done", "check", "failed"].includes(prep.state) && !preparing) {
        const ag = el("button", "small", "Prepare again"); ag.title = "Testing: prepares this case again now, every step (and Mission Control, when it is on)"
        ag.onclick = () => { ag.disabled = true; ag.textContent = "Starting…"; call("again", { id: m.id }).then(refresh) }; btns.append(ag)
      }
      const items = []                              // [label, title, action, main?]
      if (m.state === "ready" && m.capture) {
        const many = (m.capture.funds || []).length > 1
        items.push([filling.has(m.id) ? "Filling…" : "Fill capture", `In ${S1}'s Capture section: fills Client Number, Client Account Number and Fund Name`
          + (many ? `\nThis account holds ${m.capture.funds.length} funds in ${S2}; the first one (${m.capture.fund}) is used.` : ""), () => {
          if (filling.has(m.id)) return
          filling.add(m.id); paint()
          call("fill", { id: m.id }).then((r) => { filling.delete(m.id)
            const problems = r ? r.filled || [] : ["the assistant did not answer"]
            if (problems.length) say("Capture autofill partially completed.\n\n" + problems.join("\n"), false)
            else say("Capture filled ✓", true) }) }, true])
      }
      items.push(["Case ended", "Moves it to today's ended-cases table", () => {
        if (!data.name) { naming = true; paint(); return say("Add your name first - it goes in the 'Completed' column.", false) }
        call("ended", { id: m.id }).then(refresh) }, true])
      items.push([m.state === "failed" ? "Retry snapshot" : "Fetch snapshot again", `Fetches this case's ${S2} snapshot again`, () => call("retry", { id: m.id }).then(refresh)])
      items.push(["Unassign", `Takes it out of your cases (back to the queue list); nothing changes in ${S1}`, () => call("unassign", { id: m.id }).then(refresh)])
      const more = el("button", "small more" + (menuFor === m.id ? " on" : ""), "⋯"); more.title = "More: " + items.map((i) => i[0]).join(", ")
      more.setAttribute("aria-haspopup", "menu"); more.setAttribute("aria-expanded", menuFor === m.id ? "true" : "false")
      more.onclick = (e) => { e.stopPropagation(); menuFor = menuFor === m.id ? null : m.id; menuFresh = true; paint() }
      const wrap = el("span", "morewrap"); wrap.append(more)
      if (menuFor === m.id) {
        const menu = el("div", "menu" + (menuFresh ? " pop" : "")); menu.setAttribute("role", "menu"); menuFresh = false
        menu.onclick = (e) => e.stopPropagation()
        let group = true
        for (const [label, tip, act, main] of items) {
          if (group && !main) { menu.append(el("hr")); group = false }
          const b = el("button", main ? "main" : "", label); b.title = tip; b.setAttribute("role", "menuitem")
          b.onclick = (e) => { e.stopPropagation(); menuFor = null; act(); paint() }; menu.append(b)
        }
        wrap.append(menu)
        requestAnimationFrame(() => {             // under the ⋯ (above it when the bar's bottom is near); the list never clips it
          const r = more.getBoundingClientRect(), b = bar.getBoundingClientRect(), h = menu.offsetHeight
          menu.style.right = `${b.right - r.right}px`
          menu.style.top = `${r.bottom + 6 + h > b.bottom - 8 ? r.top - b.top - h - 6 : r.bottom - b.top + 6}px`
          if (r.bottom + 6 + h > b.bottom - 8) menu.style.transformOrigin = "bottom right"
        })
      }
      btns.append(wrap); li.append(btns)
      return li
    }
    const endedRows = (rows) => rows.map((r) => [r.account, r.worktype, r.completed, r.referred, r.status].join("\t")).join("\n")

    const paint = () => {
      const every = cases(), busy = data.busy
      if (loaded) sel = new Set([...sel].filter((id) => every.some((r) => r.id === id)))   // cases that left are dropped
      ask.style.display = naming || (loaded && !data.name && !sessionStorage.getItem(KEY + "-skipname")) ? "grid" : "none"
      you.textContent = data.name ? `You: ${data.name}` : "Add your name"
      msgBox.replaceChildren(); msgBox.className = ""
      if (msg) { msgBox.className = "msg " + (msg.ok ? "ok" : "bad"); const x = el("button", "", "✕"); x.onclick = () => { msg = null; paint() }; msgBox.append(el("span", "", msg.text), x) }
      const signedOut = data.signin === false
      warn.className = signedOut ? "warn" : ""; warn.textContent = signedOut ? `${S2} sign in needed` : ""
      const ex = data.extract || {}
      bExtract.disabled = ex.state === "running" || lost || !!busy
      bExtract.textContent = ex.state === "running" ? "Extracting…" : data.rows.length ? "Extract all cases again" : "Extract all cases"
      const prep = data.prep || {}, toPrepare = data.mine.filter((m) => !["done", "check"].includes((m.prep || {}).state)).length
      const stopping = prep.state === "running" && /^Stop/.test(prep.text || "")
      bPrepare.replaceChildren(prep.state === "running" ? (stopping ? "Stopping…" : "Stop preparing") : `Prepare all instructions${toPrepare ? ` (${toPrepare})` : ""}`, el("span", "tag", "TESTING"))
      bPrepare.disabled = lost || (prep.state === "running" ? stopping : !toPrepare || !!busy)
      mcBtn.className = data.mcOn ? "on" : ""; mcBtn.setAttribute("aria-checked", data.mcOn ? "true" : "false")
      mcText.replaceChildren(el("div", "", "AI review (Mission Control)"), el("div", "note", data.mcOn ? "On - Repurchases only, after each is prepared" : "Off"))
      mcText.firstChild.append(el("span", "tag", "TESTING"))
      const c = data.counts || {}
      counts.replaceChildren(); counts.style.display = c.statics || c.dealing ? "" : "none"
      if (c.statics || c.dealing) counts.append(el("span", "", `In the queue: ${c.statics} Statics · ${c.dealing} dealing`))
      const as = data.assign || {}
      assignNote.replaceChildren(); assignNote.style.display = as.text ? "" : "none"
      if (as.text) { if (as.state === "running") assignNote.append(el("span", "spin")); assignNote.append(el("span", "", as.text)) }
      const warnText = (as.warnings || []).join("\n")
      if (as.state !== "running" && warnText && warnText !== lastWarn) { lastWarn = warnText; msg = { text: "Not assigned:\n" + warnText, ok: false } }
      if (msg) { msgBox.className = "msg " + (msg.ok ? "ok" : "bad"); const x = el("button", "", "✕"); x.onclick = () => { msg = null; paint() }; msgBox.replaceChildren(el("span", "", msg.text), x) }
      chips(modes, [["queue", `Queue · ${every.length}`], ["mine", `My cases · ${data.mine.length}`]], mode, (v) => { mode = v; sessionStorage.setItem(KEY + "-mode", v) })
      modeSec.style.display = every.length || data.mine.length ? "" : "none"
      prepNote.replaceChildren(); prepNote.style.display = prep.text ? "" : "none"
      if (prep.text) { if (prep.state === "running") prepNote.append(el("span", "spin")); prepNote.append(el("span", "", prep.text)) }
      extractNote.replaceChildren()
      if (ex.text) { if (ex.state === "running") extractNote.append(el("span", "spin")); extractNote.append(el("span", "", ex.text)) }
      // dealing list
      listSec.style.display = mode === "queue" && every.length ? "" : "none"
      listHead.replaceChildren(el("span", "eyebrow", `Dealing cases · ${every.length}`))
      chips(views, [["qc", "QC Dealing"], ["all", "All dealing"], ["linked", "Linked to statics"]], view, (v) => { view = v; sessionStorage.setItem(KEY + "-view", v) })
      chips(kinds, [["", "All types"], ["REPURCHASE", "Repurchase"], ["PURCHASE", "Purchase"], ["TRANSFER", "Transfer"]], kind, (v) => { kind = v; sessionStorage.setItem(KEY + "-kind", v) })
      const rows = shown(every)
      list.replaceChildren(...(rows.length ? rows.map(caseItem) : [el("li", "empty", "No case in this view.")]))
      const visible = rows.filter((r) => sel.has(r.id)).length, picked = sel.size
      all.checked = rows.length > 0 && visible === rows.length; all.indeterminate = visible > 0 && visible < rows.length
      count.textContent = picked ? `${picked} selected` : ""
      assign.disabled = !picked || lost || !!busy
      assign.textContent = `Assign to me${picked ? ` (${picked})` : ""}`
      assign.title = `Opens each one in ${S1} and clicks Take ownership (never Steal); then they move to My cases and their ${S2} snapshots start` + (signedOut ? " once you are signed in" : "")
      // my cases
      mineSec.style.display = mode === "mine" && data.mine.length ? "" : "none"
      // while Prepare all instructions runs: only the cases it is preparing
      const preparing = (data.prep || {}).state === "running" && Array.isArray(data.prep.ids)
      const shownMine = preparing ? data.mine.filter((m) => data.prep.ids.includes(m.id)) : data.mine
      mineHead.replaceChildren(el("span", "eyebrow", preparing ? `Being prepared · ${shownMine.length}` : `My cases · ${data.mine.length}`))
      mineList.replaceChildren(...shownMine.map(mineItem))
      // today's ended cases, for Excel: Account Number, Worktype, Completed, Referred, Status
      const ended = data.ended, fresh = ended.filter((r) => !r.copied)
      endSec.style.display = mode === "mine" && ended.length ? "" : "none"
      endHead.replaceChildren(el("span", "eyebrow", `Ended today · ${ended.length}`), el("span", "note", fresh.length ? `${fresh.length} not copied yet` : "all copied"))
      const th = el("tr"); ["Account", "Worktype", "Completed", "Referred", "Status"].forEach((h) => th.append(el("th", "", h)))
      endTable.replaceChildren(th, ...ended.map((r) => { const tr = el("tr", r.copied ? "old" : "new"); [r.account, r.worktype, r.completed, r.referred, r.status].forEach((v) => tr.append(el("td", "", v))); return tr }))
      const cNew = el("button", "small light", `Copy new (${fresh.length})`); cNew.disabled = !fresh.length
      cNew.title = "Copies only the rows not copied yet (paste them under your Excel sheet), then marks them copied"
      cNew.onclick = () => copyText(endedRows(fresh), null).then((ok) => ok && call("copied", { ids: fresh.map((r) => r.id) }).then(refresh).then(() => say(`${fresh.length} row${fresh.length > 1 ? "s" : ""} copied - paste them in Excel.`, true)))
      const cAll = el("button", "link", "Copy all today"); cAll.onclick = () => copyText(endedRows(ended), null).then((ok) => ok && say(`All ${ended.length} rows of today copied.`, true))
      endBtns.replaceChildren(cNew, cAll)
      // the snapshot run going now
      // no running log here (it stays in the report on S:): only a lost link, or a pause that needs your Continue
      const st = data.status, needed = lost || st.state === "paused"
      box.className = "status" + (needed ? " show " + (lost ? "failed" : st.state) : "")
      footer.style.display = needed ? "" : "none"
      box.replaceChildren()
      if (lost) box.append(el("span", "", "The assistant has not answered for 30 s. If Run.cmd ui is closed, start it again; otherwise it reconnects by itself."))
      else if (needed) {
        box.append(el("span", "", st.text))
        const b = el("button", "", "Continue"); b.onclick = () => call("resume").then(refresh); box.append(b)
      }
    }
    let asking = false                              // one question at a time: they piled up on a slow VDI
    const refresh = async () => {
      if (!host.isConnected) document.documentElement.appendChild(host)
      if (asking) return
      asking = true
      let res
      try { res = await call("list") } finally { asking = false }
      if (!res) return paint()
      const now = JSON.stringify(res)
      if (now !== last) { last = now; loaded = true; data = { ...data, ...res }; paint() }
    }

    all.onchange = () => { const rows = shown(cases()); rows.forEach((r) => all.checked ? sel.add(r.id) : sel.delete(r.id)); keep(); paint() }
    search.oninput = () => { q = search.value; paint() }
    assign.onclick = () => { const rows = cases().filter((r) => sel.has(r.id)); sel = new Set(); keep()
      mode = "mine"; sessionStorage.setItem(KEY + "-mode", mode)               // after assigning: only your cases
      data.assign = { state: "running", text: "Taking ownership…", warnings: [] }; data.busy = "assign"; paint()
      call("assign", { rows }).then(refresh) }
    bExtract.onclick = () => { data.extract = { state: "running", text: "Reading the queue…" }; paint(); call("extract").then(refresh) }
    bRepo.onclick = () => ALL_GOOD.repo(bRepo, say)
    bPurchase.onclick = () => ALL_GOOD.purchase(bPurchase, say)
    bTransfer.onclick = () => ALL_GOOD.repo(bTransfer, say)
    bPrepare.onclick = () => { const running = (data.prep || {}).state === "running"
      if (!running) { mode = "mine"; sessionStorage.setItem(KEY + "-mode", mode)      // My cases, only the ones being prepared
        data.prep = { state: "running", text: "Preparing… (leave this tab to the assistant until it ends)",
                      ids: data.mine.filter((m) => !["done", "check"].includes((m.prep || {}).state)).map((m) => m.id) }; paint() }
      if (running) { data.prep = { ...data.prep, text: "Stopping…" }; paint() }
      call(running ? "prepare-stop" : "prepare").then(refresh) }
    const shut = () => { if (menuFor) { menuFor = null; paint() } }   // the ⋯ menu closes on any other click, Escape or scroll
    document.addEventListener("click", shut); body.addEventListener("scroll", shut, { passive: true })
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") shut() })
    icon.onclick = () => show(false)
    tab.onclick = () => show(true)
    // My Inbox: System 1's top header (logo, My Inbox, the instruction search, notifications, profile) stays uncovered - the
    // bar starts under it.  The header = a fixed/sticky (or <header> / banner) block at the very top, spanning most of the
    // width.  Inside an instruction (its section sidebar is there) the bar keeps its full height (user, 2026-12-11).
    const headerBottom = () => {
      const side = document.getElementById("aua-hub-sidebar-sections")
      if (side && side.getClientRects().length) return 0
      let bottom = 0
      for (const x of [0.1, 0.3, 0.5]) {
        for (let n of document.elementsFromPoint(innerWidth * x, 4)) {
          for (; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
            if (n === host) break
            const r = n.getBoundingClientRect(), pos = getComputedStyle(n).position
            if (r.top <= 1 && r.height >= 30 && r.height <= 200 && r.width >= innerWidth * 0.6
                && (pos === "fixed" || pos === "sticky" || n.tagName === "HEADER" || n.getAttribute("role") === "banner")) bottom = Math.max(bottom, r.bottom)
          }
        }
      }
      return Math.round(bottom)
    }
    const fit = () => { const top = headerBottom(); bar.style.top = top + "px"; bar.style.height = `calc(100vh - ${top}px)` }
    window.addEventListener("resize", fit)
    const timer = setInterval(() => { fit(); refresh() }, 1500)
    fit()
    show(open); paint(); refresh()
    } catch (e) {                                   // tell qc_bar.py (it goes into the report), never break the page
      try { console.debug("__ccla_qc__:" + JSON.stringify({ id: "error", action: "error", payload: String((e && e.message) || e) })) } catch {}
    } finally { window.__cclaQcBarMounting = false }
  }
  mount()
})()
