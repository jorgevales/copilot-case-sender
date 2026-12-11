// The System 1 side bar (QC Dealing), drawn by orchestrator/qc_bar.py on every System 1 tab of the systems Edge.
// Its own closed shadow root: System 1's styles never reach it and it never reads or changes System 1's page.
// Every value from the reports is set as text, and the panel is built element by element (no innerHTML, no inline
// <style>): pages with strict security rules (Trusted Types, CSP) would refuse those and the panel would never show.
// ORIGIN = the start of system1_url (qc_bar.start_of): only pages whose address starts like it get the panel.
// The ORIGIN / ANYWHERE placeholders are filled in by qc_bar.py (ANYWHERE = System 1 is inside a frame of this page).
(() => {
  const ORIGIN = __ORIGIN__, ANYWHERE = __ANYWHERE__, S2 = __SYSTEM2__, S1 = __SYSTEM1__   // your names (Settings)
  if (window.top !== window || !(ANYWHERE || location.href.startsWith(ORIGIN))) return
  if (document.getElementById("ccla-qc-bar") || window.__cclaQcBarMounting) return
  if (window.__cclaQcBarRemove) window.__cclaQcBarRemove()        // an earlier panel the page threw away: start clean
  window.__cclaQcBarMounting = true
  const KEY = "ccla-qc-bar", W = 392
  const CSS = `
    :host { all: initial }
    * { box-sizing: border-box; margin: 0; font-family: "IBM Plex Sans", "Segoe UI", system-ui, sans-serif }
    .bar { position: fixed; z-index: 2147483647; top: 0; right: 0; height: 100vh; width: ${W}px; display: flex; flex-direction: column;
      background: rgb(16 16 16 / .94); backdrop-filter: blur(24px) saturate(160%); color: #f5f4f0;
      box-shadow: -1px 0 0 rgb(255 255 255 / .08), -24px 0 60px -30px rgb(0 0 0 / .8);
      transform: translateX(0); transition: transform .42s cubic-bezier(.22,1,.36,1); font-size: 13px }
    .bar.shut { transform: translateX(${W}px) }
    .tab { position: fixed; z-index: 2147483647; top: 50%; right: 0; transform: translateY(-50%); width: 30px; padding: 14px 0; border: 0;
      cursor: pointer; background: #f3efe6; color: #1c1b18; border-radius: 8px 0 0 8px; writing-mode: vertical-rl;
      font: 600 12px/1 "IBM Plex Sans", "Segoe UI", system-ui, sans-serif; letter-spacing: .04em;
      box-shadow: -8px 0 24px -12px rgb(0 0 0 / .6); transition: transform .42s cubic-bezier(.22,1,.36,1), opacity .2s }
    .tab:active { transform: translateY(-50%) scale(.96) }
    .tab.hide { opacity: 0; pointer-events: none; transform: translateY(-50%) translateX(30px) }
    header { padding: 18px 18px 14px; display: flex; align-items: flex-start; gap: 10px }
    .eyebrow { font: 500 10.5px/1 "IBM Plex Mono", Consolas, monospace; letter-spacing: .08em; text-transform: uppercase; color: rgb(245 244 240 / .46) }
    h1 { font-size: 21px; font-weight: 400; letter-spacing: -.02em; margin-top: 7px }
    h1 b { font-weight: 600 }
    .icon { margin-left: auto; width: 30px; height: 30px; border: 0; border-radius: 6px; cursor: pointer; background: rgb(255 255 255 / .06);
      color: #f5f4f0; font-size: 16px; transition: background .15s }
    .icon:hover { background: rgb(255 255 255 / .12) }
    .tools { display: flex; align-items: center; gap: 10px; padding: 9px 18px; border-block: 1px solid rgb(255 255 255 / .08);
      color: rgb(245 244 240 / .68); font-size: 12.5px }
    .tools label { display: flex; align-items: center; gap: 9px; cursor: pointer }
    .tools span:last-child { margin-left: auto }
    input[type=checkbox] { appearance: none; width: 16px; height: 16px; border-radius: 4px; flex: none; cursor: pointer; margin: 0;
      box-shadow: inset 0 0 0 1.5px rgb(255 255 255 / .3); display: grid; place-content: center; transition: background .12s, box-shadow .12s }
    input[type=checkbox]:checked, input[type=checkbox]:indeterminate { background: #f3efe6; box-shadow: none }
    input[type=checkbox]:checked::after { content: ""; width: 8px; height: 4px; border: solid #1c1b18; border-width: 0 0 2px 2px; transform: translateY(-1px) rotate(-45deg) }
    input[type=checkbox]:indeterminate::after { content: ""; width: 8px; height: 2px; background: #1c1b18 }
    ul { list-style: none; padding: 6px 8px; overflow-y: auto; flex: 1; scrollbar-width: thin; scrollbar-color: rgb(255 255 255 / .15) transparent }
    li { display: grid; grid-template-columns: 16px 1fr auto; gap: 4px 11px; align-items: center; padding: 10px; border-radius: 6px; cursor: pointer;
      transition: background .12s }
    li:hover { background: rgb(255 255 255 / .04) }
    li.on { background: rgb(243 239 230 / .07) }
    li > input { grid-row: span 2 }
    .top { display: flex; align-items: center; gap: 8px; min-width: 0 }
    .acct { font: 600 12.5px "IBM Plex Mono", Consolas, monospace; padding: 2px 6px; margin-left: -6px; border-radius: 4px }
    .acct.psdf { background: #15234a; color: #bccbff }
    .amount { font: 500 12.5px "IBM Plex Mono", Consolas, monospace; color: rgb(245 244 240 / .85); font-variant-numeric: tabular-nums }
    .who { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
    .type { font-size: 11.5px; font-weight: 600; letter-spacing: .02em; color: rgb(245 244 240 / .68); text-align: right }
    .meta { grid-column: 2 / 4; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; color: rgb(245 244 240 / .46); font-size: 11.5px }
    .chip { font: 500 11px "IBM Plex Mono", Consolas, monospace; padding: 2px 6px; border-radius: 4px; background: rgb(255 255 255 / .06); color: rgb(245 244 240 / .8) }
    .psdf { background: #15234a; color: #bccbff }
    .inv { background: rgb(240 200 80 / .14); color: #f3dc8a; font-family: inherit }
    .empty { padding: 40px 24px; text-align: center; color: rgb(245 244 240 / .46); line-height: 1.5 }
    footer { padding: 14px 18px 18px; border-top: 1px solid rgb(255 255 255 / .08); display: grid; gap: 10px }
    .run { height: 42px; border: 0; border-radius: 8px; cursor: pointer; background: #f3efe6; color: #1c1b18; font-size: 14px; font-weight: 600;
      transition: transform .1s ease-out, opacity .15s, background .15s }
    .run:hover { background: #fbfaf7 }
    .run:active { transform: scale(.98) }
    .run:disabled { opacity: .35; pointer-events: none }
    .status { display: none; gap: 9px; align-items: flex-start; padding: 10px 12px; border-radius: 6px; line-height: 1.45; font-size: 12.5px;
      background: rgb(255 255 255 / .05) }
    .status.show { display: flex }
    .status.done { background: rgb(60 207 145 / .12); color: #a6f0cf }
    .status.failed { background: rgb(242 107 107 / .13); color: #ffb4b4 }
    .status.paused { background: rgb(232 169 58 / .13); color: #f6d39a }
    .status button { margin-left: auto; flex: none; border: 0; border-radius: 6px; padding: 5px 10px; cursor: pointer; background: #f3efe6; color: #1c1b18; font-weight: 600; font-size: 12px }
    .spin { width: 14px; height: 14px; flex: none; margin-top: 2px; border-radius: 50%; border: 2px solid rgb(255 255 255 / .2); border-top-color: #f5f4f0; animation: s .8s linear infinite }
    @keyframes s { to { transform: rotate(360deg) } }
    @media (prefers-reduced-motion: reduce) { .bar, .tab { transition: opacity .2s } .spin { animation-duration: 2s } }`

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e }
  let rows = [], status = { state: "idle" }, last = "", lost = false, loaded = false
  let sel = new Set(JSON.parse(sessionStorage.getItem(KEY + "-sel") || "[]"))
  let open = localStorage.getItem(KEY + "-open") !== "0"

  const mount = () => {
    if (!document.documentElement || !document.body) return setTimeout(mount, 50)   // init scripts run before the page exists
    try {
    const host = el("div"); host.id = "ccla-qc-bar"
    const root = host.attachShadow({ mode: "closed" })
    try {                                           // a constructed sheet is allowed where an inline <style> is not
      const sheet = new CSSStyleSheet(); sheet.replaceSync(CSS); root.adoptedStyleSheets = [sheet]
    } catch { root.append(el("style", "", CSS)) }
    const tab = el("button", "tab", "QC Dealing"); tab.title = "Show the QC Dealing bar"
    const icon = el("button", "icon", "›"); icon.title = "Hide (the tab on the right brings it back)"; icon.setAttribute("aria-label", "Hide")
    const n = el("span", "n"), count = el("span", "count"), list = el("ul"), box = el("div", "status"), run = el("button", "run", `Run ${S2}`)
    const all = el("input", "all"); all.type = "checkbox"
    const title = el("h1"); title.append(el("b", "", "QC Dealing"), " ", n)
    const head = el("div"); head.append(el("div", "eyebrow", "CCLA AI · Explore queues"), title)
    const header = el("header"); header.append(head, icon)
    const label = el("label"); label.append(all, " Select all")
    const tools = el("div", "tools"); tools.append(label, count)
    const footer = el("footer"); footer.append(box, run)
    const bar = el("aside", "bar"); bar.setAttribute("aria-label", "QC Dealing"); bar.append(header, tools, list, footer)
    root.append(tab, bar)
    document.documentElement.appendChild(host)
    // a page that redraws itself (replaces <body> or everything under <html>) gets the panel back at once
    const watch = new MutationObserver(() => { if (!host.isConnected && document.documentElement) document.documentElement.appendChild(host) })
    watch.observe(document.documentElement, { childList: true })
    window.__cclaQcBarRemove = () => { watch.disconnect(); host.remove(); clearInterval(timer); window.__cclaQcBarRemove = null }

    const show = (v) => {
      open = v; localStorage.setItem(KEY + "-open", v ? "1" : "0")
      bar.classList.toggle("shut", !v); tab.classList.toggle("hide", v); tab.textContent = `QC Dealing · ${rows.length}`
    }
    const keep = () => sessionStorage.setItem(KEY + "-sel", JSON.stringify([...sel]))
    const busy = () => ["checking", "running", "paused"].includes(status.state)

    const paint = () => {
      if (loaded) sel = new Set([...sel].filter((id) => rows.some((r) => r.id === id)))   // a new paste drops cases that left
      n.textContent = `· ${rows.length}`
      tab.textContent = `QC Dealing · ${rows.length}`
      list.replaceChildren(...(rows.length ? rows.map((r) => {
        const li = el("li", sel.has(r.id) ? "on" : "")
        const cb = el("input"); cb.type = "checkbox"; cb.checked = sel.has(r.id); cb.tabIndex = -1
        // user, 2026-12-11: account number + amount first; underneath "Customer number - Customer name", then the fund type
        const top = el("span", "top")
        top.append(el("span", "acct" + (r.psdf ? " psdf" : ""), r.account || "no account"))
        if (r.amount) top.append(el("span", "amount", r.amount))
        const meta = el("div", "meta")
        meta.append(el("span", "who", [r.client, r.name].filter(Boolean).join(" - ")))
        if (r.fundType) meta.append(el("span", "chip" + (r.fundType === "Investment" ? " inv" : ""), r.fundType))
        li.append(cb, top, el("span", "type", r.type), meta)
        li.title = [r.id && `Instruction ${r.id}`, r.fund].filter(Boolean).join(" · ")
        li.onclick = () => { sel.has(r.id) ? sel.delete(r.id) : sel.add(r.id); keep(); paint() }
        return li
      }) : [el("li", "empty", `No QC Dealing cases yet. Paste the reports in the app's Explore queues, then press “Show in ${S1} side bar”.`)]))
      const picked = sel.size
      all.checked = picked > 0 && picked === rows.length; all.indeterminate = picked > 0 && picked < rows.length
      count.textContent = picked ? `${picked} selected` : ""
      run.disabled = !picked || busy() || lost
      run.textContent = busy() ? `${S2} is running…` : `Run ${S2}${picked ? ` for ${picked} case${picked > 1 ? "s" : ""}` : ""}`
      box.className = "status" + (status.state !== "idle" || lost ? " show " + (lost ? "failed" : status.state) : "")
      box.replaceChildren()
      if (lost) box.append(el("span", "", "The side bar lost its link to the app. Open it again from Explore queues."))
      else if (status.state !== "idle") {
        if (["checking", "running"].includes(status.state)) box.append(el("span", "spin"))
        box.append(el("span", "", (status.state === "done" ? "✓ " : "") + status.text))
        if (status.state === "paused") { const b = el("button", "", "Continue"); b.onclick = () => call("resume"); box.append(b) }
      }
    }
    const call = async (action, data) => {
      try { status = await window.__qcBar(action, data); lost = false } catch { lost = true }
      paint()
    }
    const refresh = async () => {
      if (!host.isConnected) document.documentElement.appendChild(host)   // the page redrew itself: put the panel back
      try {
        const res = await window.__qcBar("list")
        const now = JSON.stringify(res)
        lost = false
        if (now !== last) { last = now; loaded = true; rows = res.rows || []; status = res.status || status; paint() }
      } catch { if (!lost) { lost = true; paint() } }
    }
    all.onchange = () => { sel = all.checked ? new Set(rows.map((r) => r.id)) : new Set(); keep(); paint() }
    run.onclick = () => call("run", { rows: rows.filter((r) => sel.has(r.id)) })
    icon.onclick = () => show(false)
    tab.onclick = () => show(true)
    const timer = setInterval(refresh, 2000)
    show(open); paint(); refresh()
    } catch (e) {                                   // tell qc_bar.py (it goes into the report), never break the page
      try { window.__qcBar("error", String((e && e.message) || e)) } catch {}
    } finally { window.__cclaQcBarMounting = false }
  }
  mount()
})()
