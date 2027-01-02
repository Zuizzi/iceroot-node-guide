/* The screens of the app. Everything they show comes from core.py through state(); buttons call its api_* methods. */
"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => "&#" + c.charCodeAt(0) + ";");

// ---------------------------------------------------------------- Android, a PC (node_web.py), or the stand-in of dev/serve.py
const KEY = location.hash.slice(1) || sessionStorage.key_ || "";     // what lets this window, and nothing else, call the app
if (KEY) { sessionStorage.key_ = KEY; history.replaceState(null, "", location.pathname); }
const post = (path, args) => fetch(path, { method: "POST", headers: { "X-Key": KEY }, body: JSON.stringify(args) }).then(r => r.json());
const waiting = new Map();
let callNo = 0;
window.__done = (id, json) => { waiting.get(id)?.(JSON.parse(json)); waiting.delete(id); };
function ask(name, args = {}) {
  if (!window.Native) return post("/call/" + name, args);
  return new Promise(ok => { waiting.set(++callNo, ok); Native.call(callNo, name, JSON.stringify(args)); });
}
const native = (name, ...a) => window.Native ? Native[name](...a) : S.desktop && !window.stub ? PC[name]?.(...a) : (window.stub ??= []).push([name, ...a]);
let barsNow = null;
const PC = {
  open: url => post("/native/open", [url]),
  copy: text => navigator.clipboard.writeText(text),
  bars: dark => dark !== barsNow && post("/native/bars", [barsNow = dark]),
  save: async (path, name) => { const r = await post("/native/save", [path, name]); Object.assign(document.createElement("a"), { href: r.download, download: name }).click(); },
  pick: field => {
    const i = Object.assign(document.createElement("input"), { type: "file" });
    i.onchange = async () => {
      const f = i.files[0];
      if (f.size > 2e6) return toast("This file is too large.");
      const data = await new Promise(ok => { const r = new FileReader(); r.onload = () => ok(r.result.split(",")[1] ?? ""); r.readAsDataURL(f); });
      handle(await post("/native/picked", [field, f.name, data]));
    };
    i.click();
  },
};

// ---------------------------------------------------------------- parts
const ICONS = {
  home: "M4 11l8-7 8 7v9h-5v-6H9v6H4z", validator: "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7zM9 12l2.2 2.2L15.5 10", slotwatch: "M12 3a9 9 0 1 1-6.4 2.7M12 7v5l3.5 2",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 4.5v5M9 14.5v5", plus: "M12 5v14M5 12h14", back: "M15 5l-7 7 7 7", next: "M9 5l7 7-7 7", restart: "M19 12a7 7 0 1 1-2.2-5.1M19 3v4.5h-4.5",
  up: "M12 19V6M6 12l6-6 6 6", log: "M5 6h14M5 12h14M5 18h9", term: "M5 7l5 5-5 5M12 17h7", check: "M5 12.5l4.5 4.5L19 7.5", bad: "M12 5v9M12 18.5v.5", wait: "M12 12m-4 0a4 4 0 1 0 8 0a4 4 0 1 0-8 0", open: "M6 9l6 6 6-6",
  relay: "M12 12m-2.5 0a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0M6.5 6.5a8 8 0 0 0 0 11M17.5 6.5a8 8 0 0 1 0 11", forger: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 12m-2.5 0a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0",
  link: "M9 15l6-6M10.5 6.5l2-2a4.2 4.2 0 0 1 6 6l-2 2M13.5 17.5l-2 2a4.2 4.2 0 0 1-6-6l2-2", file: "M7 3h7l4 4v14H7zM14 3v4h4",
};
const icon = (n, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[n]}"/></svg>`;
const call = (name, args) => `data-call="${name}" data-args="${esc(JSON.stringify(args ?? {}))}"`;
const btn = (text, name, args, cls = "", off = false) => `<button class="b ${cls}" ${call(name, args)} ${off ? "disabled" : ""}>${esc(text)}</button>`;
/** A line of a card. act: the attributes of a button; without it the line only tells something. */
function row(title, { value = "", sub = "", act = "", lead = "", color = "", vcolor = "", end = "next", off = false } = {}) {
  const inner = `${lead ? icon(lead, "m") : ""}<span class="t ${color}">${esc(title)}${sub ? `<small class="${color && color !== "brick" ? color : ""}">${esc(sub)}</small>` : ""}</span><span class="v ${vcolor}">${esc(value)}</span>`;
  return act ? `<button class="r" ${act} ${off ? "disabled" : ""}>${inner}${end ? icon(end, "m s") : ""}</button>` : `<div class="r">${inner}</div>`;
}
const toggle = (title, on, attrs, sub = "") => `<label class="r"><span class="t">${esc(title)}${sub ? `<small>${esc(sub)}</small>` : ""}</span><input type="checkbox" role="switch" ${on ? "checked" : ""} ${attrs}></label>`;
const pick = (title, attrs, options, value) => `<label class="r"><span class="t">${esc(title)}</span><select class="in" ${attrs}>${options.map(([v, t, ok]) => `<option value="${esc(v)}" ${v === value ? "selected" : ""} ${ok === false ? "disabled" : ""}>${esc(t)}</option>`).join("")}</select>${icon("open", "m s")}</label>`;
/** Which network. One that is not open yet is shown, but cannot be chosen. */
const network = attrs => pick("Network", attrs, S.nets ?? [], "testnet");
const card = (...rows) => `<div class="card">${rows.filter(Boolean).join("")}</div>`;
const head = text => `<h2>${esc(text)}</h2>`;
const num = (name, value, sub = "", cls = "") => `<div class="num"><span>${esc(name)}</span><b class="${cls}">${esc(value)}</b>${sub ? `<span>${esc(sub)}</span>` : ""}</div>`;
const notice = (title, text, button = "") => `<div class="card pad note"><h3>${esc(title)}</h3><p>${esc(text)}</p>${button}</div>`;
const seg = (of, list) => `<div class="seg" role="tablist">${list.map(([k, t]) => `<button role="tab" data-tab="${of}" data-to="${k}" aria-selected="${tabOf[of] === k}">${t}</button>`).join("")}</div>`;
const tabOf = { node: "status", validator: "earned", guide: "steps", days: "1", payouts: "day" };
/** Change a part of the page only when it is different, so that nothing flickers and no input loses its text. */
const shown = {};
function put(id, html) {
  if (shown[id] !== html) { shown[id] = html; $(id).innerHTML = html; }
}

// ---------------------------------------------------------------- where we are
const TABS = { home: "Home", validator: "Validator", slotwatch: "Live", settings: "Settings" };
const TITLES = { home: "Slotwatch", validator: "Validator", slotwatch: "Live", settings: "Settings", add: "Add a node", text: "What's new", events: "What happened", alerts: "Alerts",
  countdown: "Slot countdown", tracked: "Tracked validators", move: "Move to another device", sshkey: "SSH key", about: "About", guide: "Validator guide", payouts: "Payout history", version: "Heartwood" };
const NODE = ["node", "version", "log"];
let screen = "home", trail = [], S = {}, outAt = 0, term = null, history_ = null, timer = 0, busyLoop = false, again = false;
let nodeName = "", who = null, opened = false, seeAddress = false;
const seen = {};    // the last page of each screen: shown at once, then brought up to date

function go(to, { keep = true, name = "", at = 0 } = {}) {
  if (to === screen) return;
  if (screen === "log" && S.node?.logs) ask("logs");      // live logs run only while someone looks
  if (TABS[to]) trail = to === "home" ? [] : [["home", 0]];
  else if (keep) trail.push([screen, scrollY]);
  screen = to;
  outAt = -1;
  for (const s of document.querySelectorAll("main>section")) s.hidden = s.id !== to;
  document.body.className = ["terminal", "slotwatch", "log"].includes(to) ? "full " + to : trail.length && !TABS[to] ? "deep" : "";
  if (to === "slotwatch") openWatch(name); else watching()?.pause(true);
  const old = to === "validator" && seen.validator?.validator.who !== who ? null : seen[key()];
  if (old) { S = { ...old, busy: S.busy, effects: [], ask: null }; draw(); } else { S = { ...S, node: null, validator: null }; header(); }
  scrollTo(0, at);
  tick();
}
const key = () => NODE.includes(screen) ? screen + nodeName : screen;
/** Android's back button. False: leave the app. */
window.back = () => {
  if ($("ask").open) { $("ask").querySelector("[data-no]")?.click(); return true; }
  if (screen === "terminal") closeTerm();
  if (screen === "slotwatch" && watching()?.back()) return true;
  if (screen === "setup" && !$("s-form").hidden && step > 0) { step--; showStep(); return true; }
  if (!trail.length) return false;
  const [to, at] = trail.pop(), rest = trail;
  go(to, { keep: false, at });
  if (!TABS[to]) trail = rest;
  return true;
};
function header() {
  const n = S.node, v = S.validator;
  const title = screen === "node" ? n?.title ?? roleOf(nodeName) : screen === "log" ? `${n?.title ?? roleOf(nodeName)} log` : screen === "setup" ? `Set up a ${S.setup?.role ?? "node"}` :
    screen === "terminal" ? term?.title ?? "Terminal" : screen === "home" ? S.title ?? "Slotwatch" : screen === "validator" ? v?.card?.name ?? "Validator" : TITLES[screen];
  const pill = screen === "node" && n ? n.pill : screen === "validator" && v?.card ? [v.card.word, v.card.color] : null;
  put("top", (TABS[screen] ? "" : `<button class="ib" data-back aria-label="Back">${icon("back")}</button>`) + `<h1>${esc(title)}</h1>` +
    (pill ? `<span class="pill ${pill[1]}">${esc(pill[0])}</span>` : "") +
    (screen === "home" && S.cards?.length ? `<button class="quiet" ${call("refresh_all")} aria-label="Check again">${S.checked ? "Checked " + esc(S.checked) : "Checking..."}</button>` : "") +
    (screen === "home" ? `<button class="ib box" data-menu-open="add" aria-label="Add">${icon("plus")}</button>` : ""));
  const on = TABS[screen] ? screen : ["guide", "payouts"].includes(screen) ? "validator" : ["alerts", "countdown", "tracked", "move", "sshkey", "about", "text"].includes(screen) ? "settings" : "home";
  put("tabs", Object.entries(TABS).map(([k, t]) => `<button data-go="${k}" ${k === on ? 'aria-current="page"' : ""}>${icon(k)}<span>${t}</span></button>`).join(""));
  put("busy", S.setup_running && screen !== "setup" ? `<button class="busy" data-go="setup">Setting up a node</button>` :
    S.busy && !["log", "terminal"].includes(screen) ? `<button class="busy" ${S.busy_node ? `data-log="${esc(S.busy_node)}"` : ""}>${esc(S.busy)}</button>` : "");
}
const roleOf = name => seen.home?.cards?.find(c => c.name === name)?.title ?? "Node";

// ---------------------------------------------------------------- the loop
async function tick() {
  clearTimeout(timer);
  if (busyLoop) { again = true; return; }
  busyLoop = true; again = false;
  const at = key();
  try {
    const s = await ask("state", { screen, out: outAt, ...(NODE.includes(screen) ? { name: nodeName } : {}), ...(screen === "validator" ? { who } : {}) });
    if (at === key() && !(NODE.includes(screen) && !s.node)) { S = s; if (s.validator) who = s.validator.who; seen[at] = { ...s, out: null, ask: null, effects: [] }; draw(); }
    (s.effects ?? []).forEach(effect);
  } catch (e) { console.log("state: " + e); }
  busyLoop = false;
  if (!document.hidden) timer = setTimeout(tick, again || at !== key() ? 0 : S.busy || S.setup_running || S.node?.logs || S.node?.reading ? 350 : 1000);
}
document.addEventListener("visibilitychange", () => tick());

function draw() {
  const light = S.theme === "system" ? matchMedia("(prefers-color-scheme:light)").matches : S.theme === "light";
  document.documentElement.dataset.theme = light ? "light" : "dark";
  document.documentElement.classList.toggle("pc", !!S.desktop);
  native("bars", !light);
  header();
  DRAW[screen]?.();
  if (S.out) drawOut(S.out);
  if (S.ask && !$("ask").open && !answered.has(S.ask.id)) dialog(S.ask, S.ask.id);
  if (!opened) { opened = true; setTimeout(() => $("slotwatch").firstChild || openWatch(), 1200); }     // ready before it is asked for
}

function drawOut(o) {
  const box = document.querySelector(`#${screen} [data-out]`);
  if (!box) return;
  const end = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  if (o.reset) box.textContent = "";
  for (const [text, tag] of o.lines) {
    if (!box.firstChild && !text) continue;
    const s = document.createElement("span");
    s.className = tag; s.textContent = text + "\n";
    box.append(s);
  }
  while (box.childElementCount > 3000) box.firstChild.remove();
  outAt = o.next;
  if (end || o.reset) box.scrollTop = box.scrollHeight;
}

// ---------------------------------------------------------------- start screen
function strip(v) {
  if (!v) return "";
  return `<div class="strip" role="img" aria-label="The ${v.cells.length} slots of round ${v.round}">` + v.cells.map((c, i) => `<i class="${c}${v.mines.includes(i + 1) ? " mine" : ""}"></i>`).join("") + "</div>";
}
function drawHome() {
  const none = !S.cards.length && !S.own.length, h = S.hero;
  put("h-hero", none ? `<div class="hero"><p>Look after your heartwood relay and forger, and see when your slot comes.</p></div>` :
    `<div class="hero"><p>${esc(h.top)}</p><div class="big ${h.color}">${esc(h.big)}</div><p>${esc(h.line)}</p>${strip(h.view)}</div>`);
  put("h-body", (S.update ? notice(`Version ${S.update} is here`, `You have ${S.version}.`, btn("Update", "update", {}, "go")) : "") +
    (none ? card(row("Bring your settings", { sub: S.desktop ? "A file from the Android app or another PC" : "A file from the Windows app or another phone", act: 'data-pick="settings"', lead: "file" }), ...ADD()) : "") +
    S.own.map(o => `<button class="card pad own" data-who="${esc(o.address)}"><span class="ttl"><b>${esc(o.name)}</b><span class="${o.color === "ok" ? "" : o.color}">${o.color === "ok" && o.facts.rank ? `Rank ${esc(o.facts.rank[0])} of ${esc(o.facts.rank[1].split(" ")[0])}` : esc(o.word)}</span>${icon("next", "m s")}</span>
      <span class="nums">${num("Earned today", o.facts.earned?.[0] ?? "-", S.unit)}${num("Missed slots", o.facts.missed?.[0] ?? "-", "last 24 hours", o.facts.missed?.[2] === "miss" ? "miss" : "")}</span>${["brick", "ok"].includes(o.ncolor) && o.note ? `<span class="${o.ncolor}">${esc(o.note)}</span>` : ""}</button>`).join("") +
    (S.cards.length ? card(...S.cards.map(c => row(c.title, { sub: c.line, act: `data-open="${esc(c.name)}"`, lead: c.role, color: ["brick", "warn"].includes(c.color) ? c.color : "" }))) : "") +
    (S.cards.length && !S.alerts ? card(row("Alerts are off", { sub: "Get a message when a node stops", act: 'data-go="alerts"' })) : "") +
    (none ? "" : `<div class="h2"><h2>Recent</h2>${S.events.length ? `<button class="link" data-events>See all</button>` : ""}</div>` + (events(S.events) || `<p class="m pad0">Nothing yet.</p>`)));
}
const events = list => list.length ? `<ul class="list">${list.map(([t, x, c]) => `<li><span class="${c}">${esc(x)}</span><span class="m">${esc(t)}</span></li>`).join("")}</ul>` : "";
const ADD = () => [row("A node that already runs", { sub: "Connect with its login", act: 'data-go="add"', lead: "link" }), row("Set up a relay", { sub: "On a fresh VPS", act: 'data-setup="relay"', lead: "relay" }),
  row("Set up a forger", { sub: "On a second VPS, needs a relay", act: 'data-setup="forger"', lead: "forger" }), row("Track a validator", { sub: "By name or address", act: call("track"), lead: "validator" })];
/** A panel from below with lines to choose from. */
function menu(title, rows) {
  const d = $("ask");
  d.innerHTML = `<h2>${esc(title)}</h2><div class="rows">${rows.join("")}</div><div class="row"><button class="b" data-no>Cancel</button></div>`;
  d.onclick = e => { if (e.target === d || e.target.closest(".rows button,[data-no]")) { d.close(); } };
  d.oncancel = null;
  d.showModal();
}

// ---------------------------------------------------------------- Live: the web dashboard (dashboard/), in a frame of its own
const watching = () => $("slotwatch").firstChild?.contentWindow?.slotwatch;
let watchName = "";
async function openWatch(name = "") {
  const box = $("slotwatch"), { own } = await ask("slotwatch"), light = document.documentElement.dataset.theme === "light";
  watchName = name;
  const show = () => screen === "slotwatch" ? watching()?.show(own, light, watchName) : watching()?.pause(true);
  if (box.firstChild) return show();
  const f = document.createElement("iframe");
  f.title = "Live";
  f.src = "../slotwatch/index.html?" + new URLSearchParams({ app: 1, ...(light ? { light } : {}) }) + "#" + encodeURIComponent(name) + (own.length ? "&own=" + own : "");
  f.onload = show;
  box.append(f);
}
window.openLink = url => native("open", url);

// ---------------------------------------------------------------- a node
function ring(h) {
  const v = h.view, cells = v?.cells ?? Array(53).fill("todo"), n = cells.length, c = 160;
  const segs = cells.map((st, i) => {
    const mine = v?.mines.includes(i + 1);
    let fill = { made: "made", now: "final", todo: "ring" }[st], line = { missed: "miss", late: "slot" }[st];
    if (mine && ["todo", "now", "late"].includes(st)) { fill = "slot"; line = null; } else if (mine) line = "slot";
    const p = (r, g) => { const t = (i + g) / n * 2 * Math.PI - Math.PI / 2; return `${(c + r * Math.cos(t)).toFixed(1)} ${(c + r * Math.sin(t)).toFixed(1)}`; };
    const R = mine ? 158 : 151, r = 125;
    return `<path d="M${p(R, .1)}A${R} ${R} 0 0 1 ${p(R, .9)}L${p(r, .9)}A${r} ${r} 0 0 0 ${p(r, .1)}Z" fill="${fill ? `var(--${fill})` : "none"}" ${line ? `stroke="var(--${line})" stroke-width="1.6"` : ""}/>`;
  }).join("");
  return `<div class="ring"><svg viewBox="0 0 320 320" aria-hidden="true">${segs}</svg><div><span>${esc(h.top)}</span><b class="${h.color} ${h.big.length > 7 ? "long" : ""}">${esc(h.big)}</b><span>${esc(h.line)}</span></div></div>`;
}
const MARK = { true: ["check", "ok"], false: ["bad", "brick"], wait: ["wait", "warn"], null: ["wait", "mute"] };
const short = v => v.split("-")[0];
let checksOpen = false;

function drawNode() {
  const n = S.node;
  if (!n) return;
  const relay = n.role === "relay", off = !!S.busy, tab = tabOf.node;
  $("node").dataset.tab = tab;
  put("n-tabs", seg("node", [["status", "Status"], ["history", relay ? "History" : "Blocks"], ["server", "Server"]]));
  put("n-note", tab !== "status" ? "" :
    (n.pill[2] ? notice(n.pill[0], n.pill[2], n.stopped && !relay ? btn("Start the forger", "start_forger", {}, "go", off) : n.stopped ? btn("Start the relay", "restart", { sure: true }, "go", off) : "") : "") +
    (n.reboot ? notice("Restart the server", `Ubuntu installed updates that need it. Restarting only the ${n.role} is not enough.`, btn(n.reboot_wait ? "Restart the server safely" : "Restart the server", "reboot", {}, "go", off)) : ""));
  put("n-top", tab !== "status" ? "" : relay ? `<div class="hero"><p>Height</p><div class="big ink mid">${esc(n.height)}</div><p class="${n.words[1]}">${esc(n.words[0])}</p></div>` : ring(n.hero));
  put("n-body", { status: nodeStatus, history: relay ? relayHistory : forgerBlocks, server: nodeServer }[tab](n, relay, off));
}
function nodeStatus(n, relay, off) {
  const quick = (name, ic, attrs, dot = false, dis = false) => `<button ${attrs} ${dis ? "disabled" : ""}><span class="${dot ? "dot" : ""}">${icon(ic)}</span>${name}</button>`;
  const [text, color, wait] = n.guard, b = n.day.bars, top = Math.max(12, n.day.most ?? 0);
  const good = n.checks?.filter(c => c[2] === true).length, fail = n.checks?.some(c => c[2] === false);
  const open = checksOpen || fail;
  return (relay && n.day.most !== null ? `<button class="card pad" data-tab="node" data-to="history"><span class="ttl s"><span class="m">Blocks behind, 24 hours</span><span>${n.day.most.toLocaleString("en")} at most</span></span>
      <span class="bars" aria-hidden="true">${b.map(x => `<i style="height:${x === null ? 2 : Math.max(4, Math.round(x / top * 48))}px" class="${x === null ? "none" : ""}"></i>`).join("")}</span></button>` : "") +
    `<div class="quick">${quick("Restart", "restart", call("restart"), false, off)}${quick("Upgrade", "up", call("upgrade"), n.can_upgrade, off)}${quick("Log", "log", `data-log="${esc(n.name)}"`)}${quick("Terminal", "term", "data-term")}</div>
    <p class="guard ${color}">${esc(text)}${wait ? ` <button class="link" ${call("cancel_wait")}>Cancel</button>` : ""}</p>` +
    card(...(relay ? [n.peers && row("Peers", { value: n.peers }), n.disk && row("Disk", { value: n.disk, sub: n.forecast, vcolor: n.disk_bad ? "warn" : "" }), n.mem && row("Memory", { value: n.mem })] :
      [row("Ready to sign", { value: `${good} of ${n.checks.length} checks`, vcolor: fail ? "brick" : "", act: "data-checks", end: "open" }), open && `<ul class="checks">${n.checks.map(([, name, ok, sub, act]) =>
        `<li class="${ok === false ? "brick" : ""}">${icon(MARK[ok][0], MARK[ok][1])}<span>${esc(name)}<small>${esc(sub)}</small>${act ? btn(act === "fix" ? "Fix the first start" : "Remove --never-signed", act) : ""}</span></li>`).join("")}</ul>`,
      row("Last block", { value: n.block[0], sub: n.block[1], act: 'data-tab="node" data-to="history"' })]),
    row("Heartwood", { value: n.can_upgrade ? `${short(n.latest).replace(/^v/, "")} is out` : n.version ? short(n.version) + (n.known ? ", latest" : "") : "-", vcolor: n.can_upgrade ? "warn" : "", act: 'data-go="version"' })) +
    `<p class="foot">${n.reading ? "Checking..." : n.checked ? "Checked " + esc(n.checked) : ""} <button class="link" ${call("refresh")}>Check again</button></p>`;
}
function forgerBlocks(n, _relay, off) {
  return card(row("Uptime", { value: n.day.up || "Not recorded yet", sub: n.day.up ? "" : "Turn on alerts to record it" })) + head("Latest blocks") +
    (n.blocks.length ? `<table class="card pad"><tr><th>Time</th><th>Round</th><th>Height</th><th>State</th></tr>${n.blocks.map(x => `<tr>${x.map(y => `<td>${esc(y)}</td>`).join("")}</tr>`).join("")}</table>` : `<p class="m pad0">None to show yet.</p>`) +
    card(row("Block report", { sub: "The forger's log of 7 days, compared with the chain", act: call("blocks"), off }));
}
function nodeServer(n, relay, off) {
  const fns = n.relay && seen.home?.cards?.find(c => c.name === n.relay);
  return card(seeAddress ? row("Address", { sub: `${n.user}@${n.host}, port ${n.port}`, act: "data-address", end: "eye" }) : row("Address", { sub: `Hidden. ${S.desktop ? "Click" : "Tap"} to show`, act: "data-address", end: "eye" }),
      row("Network", { value: n.network }), fns && row("Its relay", { value: fns.title, act: `data-open="${esc(n.relay)}"` }),
      toggle("Alerts for this node", n.watch, `data-set="watch_node"`, n.alerts ? "" : "Alerts are off in Settings")) +
    head("Passwords and keys") + card(relay && row("Back up key and passphrase", { act: "data-backup", off }), row("Login password", { value: "Change", act: call("user_password"), off }),
      row("Key passphrase", { value: "Change", act: call("key_passphrase"), off }), row("Key login", { value: "Set up again", act: call("key_login"), off })) +
    head("Maintenance") + card(relay ? row("Health check", { act: call("health"), off }) : row("Run doctor", { act: call("doctor"), off }), relay && row("Install the health command", { sub: "For the terminal: type health", act: call("install_health"), off }),
      relay ? toggle("Back up before an upgrade", n.backup_db, `data-opt="backup_db"`, "The database, on the server") : n.never_signed && toggle("Remove --never-signed by itself", n.auto_drop, `data-opt="auto_drop"`, "After the first block"),
      row("Update Ubuntu", { act: call("update_ubuntu"), off }), row("Restart the server", { act: call("reboot"), off })) +
    card(relay && row("Reset the database", { act: call("reset_db"), color: "brick", off }), row(`Remove from this ${HERE()}`, { act: call("remove"), color: "brick", off }));
}
function relayHistory(n) {
  return seg("days", [["1", "24 hours"], ["7", "7 days"], ["30", "30 days"]]) + chart();
}
function chart() {
  const h = history_, days = +tabOf.days;
  if (!h) return `<p class="m pad0">Reading...</p>`;
  if (!h.points.length) return `<p class="m pad0">Nothing recorded in this time yet. Every check is recorded, also those in the background while alerts are on.</p>`;
  const W = 640, span = h.to - h.from, gap = Math.max(900, span / 100);
  const line = (i, lo, hi, color) => {
    let d = "", last = 0;
    for (const p of h.points) {
      if (p[i] === null) { last = 0; continue; }
      const x = (p[0] - h.from) / span * W, y = 116 - (Math.min(p[i], hi) - lo) / (hi - lo || 1) * 108;
      d += `${last && p[0] - last < gap ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}h.01`;
      last = p[0];
    }
    const at = i => new Date((h.from + span * i / 4) * 1000), t = i => i === 4 ? "Now" : days === 1 ? at(i).toTimeString().slice(0, 5) : `${at(i).getDate()}.${at(i).getMonth() + 1}.`;
    return `<svg class="chart" viewBox="0 0 640 120" preserveAspectRatio="none" aria-hidden="true"><path d="M0 118H640" stroke="var(--rule)" vector-effect="non-scaling-stroke"/><path d="${d}" fill="none" stroke="var(--${color})" stroke-width="2" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg><div class="axis">${[0, 1, 2, 3, 4].map(i => `<span>${t(i)}</span>`).join("")}</div>`;
  };
  const b = h.points.map(p => p[1]).filter(x => x !== null), p = h.points.map(q => q[2]).filter(x => x !== null), most = Math.max(0, ...b);
  const box = (name, value, svg) => `<div class="card pad"><div class="ttl s"><span class="m">${name}</span><span>${value}</span></div>${svg}</div>`;
  return box("Blocks behind the network", `${most.toLocaleString("en")} at most`, line(1, 0, Math.max(most, 10), "made")) +
    box("Peers", p.length ? `${Math.min(...p)} to ${Math.max(...p)}` : "not recorded", line(2, 0, Math.max(1, ...p), "final")) + card(row("Uptime", { value: h.uptime }));
}
async function loadHistory() {
  const name = nodeName, days = tabOf.days;
  const got = await ask("history", { days: +days });
  if (!got.error && name === nodeName && days === tabOf.days) { history_ = got; if (screen === "node") drawNode(); }
}
async function openNode(name) {
  if (name !== nodeName) { history_ = null; checksOpen = false; }
  nodeName = name; seeAddress = false; tabOf.node = "status";
  if (screen === "node") { trail.pop(); screen = ""; }
  for (const id of ["n-note", "n-top", "n-body"]) if (!seen["node" + name]) put(id, "");
  const open = ask("open", { name });
  go("node", { keep: screen !== "" });
  await open;
  tick();
}
function drawVersion() {
  const n = S.node, off = !!S.busy;
  if (!n) return;
  put("version", `<div class="hero"><p>${esc(n.title)} runs</p><div class="big ink mid">${esc(short(n.version || "-"))}</div><p>${n.can_upgrade ? `${esc(n.latest)} is out` : n.known ? "This is the latest release" : esc(n.version)}</p></div>` +
    (n.can_upgrade ? `<div class="row">${btn(n.pair ? "Upgrade relay and forger" : "Upgrade", "upgrade", {}, "go", off)}</div>` : `<div class="row">${btn("Look for a new release", "upgrade", {}, "", off)}</div>`) +
    card(n.known && row("Release notes", { act: call("notes") }), toggle("Back up before an upgrade", n.backup_db, `data-opt="backup_db"`, "The relay's database, on its server")) +
    `<p class="m pad0">The relay and its forger are upgraded together, forger last, and the forger is stopped meanwhile.</p>`);
}
function drawLog() {
  const n = S.node;
  if (!n) return;
  const [text, color] = S.task ?? ["", ""];
  put("l-head", `<span class="t ${color}">${esc(text || "What the app did on this server")}</span>${btn(n.logs ? "Stop live log" : "Live log", "logs", {}, n.logs ? "go" : "")}`);
}
async function openLog(name, live) {
  if (name !== nodeName) { nodeName = name; await ask("open", { name }); }
  go("log");
  if (live && !S.busy) run("logs");
}

// ---------------------------------------------------------------- add a node
function drawAdd() {
  const relays = (seen.home?.cards ?? []).filter(c => c.role === "relay");
  $("add").innerHTML = `<p class="m pad0">For a relay or forger that runs already.</p>
    <label class="f"><span>Server address</span><input id="a-host" autocapitalize="off" autocomplete="off" spellcheck="false"></label>
    <div class="two"><label class="f"><span>User name</span><input id="a-user" autocapitalize="off" autocomplete="off" spellcheck="false"></label>
    <label class="f"><span>SSH port</span><input id="a-port" inputmode="numeric" value="22"></label></div>
    <label class="f"><span>Password of that user</span><input id="a-pw" type="password" autocomplete="off"></label>
    <p class="hint">Used once, to put this app's key on the server. Not stored. Leave it empty when the key is there already.</p>
    <div class="card">${network('id="a-net"')}${pick("It is a", 'id="a-role"', [["relay", "Relay"], ["forger", "Forger"]], "relay")}<div id="a-rel" hidden>${pick("Its relay", 'id="a-relay"', relays.map(r => [r.name, r.title]), "")}</div></div>
    <div class="row"><button class="b go" id="a-go">Connect and save</button></div>`;
  $("a-role").onchange = e => $("a-rel").hidden = e.target.value !== "forger";
  $("a-go").onclick = () => run("add_node", { host: $("a-host").value, port: $("a-port").value, user: $("a-user").value, role: $("a-role").value, relay: $("a-relay").value, network: $("a-net").value, password: $("a-pw").value });
}

// ---------------------------------------------------------------- setup: short pages, then the progress
let formKey = "", typed = {}, formTimer = 0, step = 0, plan = "", logOpen = false, allSteps = false;
const input = (key, label, hint = "", attrs = "") => {
  const secret = ["rootpw", "pw1", "pw2", "relaypw", "kpass"].includes(key);
  return `<label class="f"><span>${label}</span><input data-f="${key}" ${secret ? `type="password" autocomplete="off" placeholder="${S.setup.secrets[key] ? "kept, sealed by this phone" : ""}"` : `value="${esc(S.setup.form[key])}" autocapitalize="off" autocomplete="off" spellcheck="false"`} ${attrs}></label>${hint ? `<p class="hint">${hint}</p>` : ""}`;
};
const file = (key, label, hint) => {
  const v = S.setup.form[key];
  return card(row(label, { sub: v ? "" : hint, value: v ? v.split("/").pop() : "", act: `data-pick="${key}"` }), v && row("Do not use this file", { act: call("unpick", { field: key }), end: "" }));
};
const PAGES = {
  server: () => ["Your server", "A fresh Ubuntu VPS. Your provider sent you these.", input("host", "Server address") + `<div class="two">${input("admin", "Admin login")}${input("port", "SSH port", "", 'inputmode="numeric"')}</div>` +
    input("rootpw", "Admin password", "Used during the setup only. The login is root at most providers, ubuntu at some.") + file("adminkey", "Key file instead", "If the provider gave you a .pem or OpenSSH key") + card(network('data-f="network"'))],
  relay: s => ["Its relay", "The forger reaches the network only through your relay.", (s.relays.length ? card(pick("Relay", 'data-f="f_relay"', s.relays, s.form.f_relay), pick("Link", 'data-f="link"', [["wireguard", "Private tunnel"], ["public", "Public addresses"]], s.form.link)) :
    `<p class="brick">A forger needs a relay. Set up or add a relay first.</p>`) + input("relaypw", "Password of the relay's user", "For the private WireGuard tunnel (recommended) and its firewall rule. Not needed with public addresses.")],
  validator: () => ["Your validator", "From the Desktop Wallet, where you registered it.", input("f_address", "Validator account address") + file("f_ckey", "Consensus key file", "name-consensus.key. Goes to the forger only") +
    input("kpass", "Passphrase of the key file", "Saved on the forger, readable only for its service.") + file("f_nkey", "Node key file (optional)", "name-node.key. Goes to the relay")],
  user: s => ["A user for the node", "The app makes it on the server and logs in with it.", input("user", "User name") + input("pw1", "Password", "At least 8 characters. Save it in your password manager.") + input("pw2", "Repeat the password") +
    card(toggle("Only key login after setup", s.form.harden, 'data-f="harden"', "Safer. Export your settings afterwards, so that the key is not only on this phone"))],
  check: () => ["Last check", "", `<div class="card pad"><p class="pre" id="s-plan"></p></div>`],
};
const pagesOf = s => s.role === "forger" ? ["server", "relay", "validator", "user", "check"] : ["server", "user", "check"];
const bar = (n, k) => `<div class="prog">${Array.from({ length: n }, (_, i) => `<i class="${i < k ? "on" : ""}"></i>`).join("")}</div>`;
function showStep() {
  $("toast").hidden = true;
  const all = pagesOf(S.setup);
  for (const [i, e] of [...$("s-form").querySelectorAll("[data-page]")].entries()) e.hidden = i !== step;
  if ($("s-plan")) $("s-plan").textContent = plan;
  $("s-bar").innerHTML = bar(all.length, step + 1);
  drawSetup();
  scrollTo(0, 0);
}
async function nextStep() {
  const all = pagesOf(S.setup), f = { ...S.setup.form, ...Object.fromEntries([...$("s-form").querySelectorAll("[data-f]")].map(i => [i.dataset.f, i.value])) };
  const need = { server: ["host"], validator: ["f_address"], user: ["user"] }[all[step]] ?? [];
  if (need.some(k => !f[k])) return toast("Fill in the empty fields first.");
  await sendForm();
  if (all[step + 1] === "check") {
    const r = await ask("setup_start", { fields: {} });
    if (r.error) return handle(r);
    plan = r.confirm.text;
  }
  step++;
  showStep();
}
function drawSetup() {
  const s = S.setup, f = s.form, form = !s.running && !s.done && (s.failed === null || step > 0 || formKey.startsWith("edit"));
  const fk = (formKey.startsWith("edit") ? "edit" : "") + [s.role, f.adminkey, f.f_ckey, f.f_nkey, s.relays.join()].join("|");
  if (fk !== formKey || !$("s-bar")) {
    formKey = fk;
    shown["s-form"] = null;
    put("s-form", `<div id="s-bar"></div>` + pagesOf(s).map(k => { const [t, sub, html] = PAGES[k](s); return `<div data-page="${k}"><h2 class="big2">${t}</h2><p class="m pad0">${sub}</p>${html}</div>`; }).join(""));
    typed = {};
    showStep();
    return;
  }
  $("s-form").hidden = !form;
  $("s-run").hidden = form;
  const last = pagesOf(s)[step] === "check", at = s.steps.findIndex(x => x[1] === "run"), now = at >= 0 ? at : s.failed ?? s.steps.length - 1;
  const list = allSteps ? s.steps : s.steps.slice(Math.max(0, Math.min(now - 1, s.steps.length - 4)), Math.max(0, Math.min(now - 1, s.steps.length - 4)) + 4);
  if (!form) put("s-run", s.done ? `<div class="hero"><div class="big ink mid">${s.role === "relay" ? "Relay" : "Forger"} is ready</div><p>${esc(s.note)}</p></div>` +
      card(s.role === "relay" && row("Save the node key", { act: call("setup_save", { what: "node.key" }) }), s.role === "relay" && row("Save its passphrase", { act: call("setup_save", { what: "pass" }), sub: "In another place than the key" }), row("Save the setup report", { act: call("setup_save", { what: "report" }) }), s.node_id && row("Node ID", { sub: s.node_id })) :
    `<div class="hero"><p>${s.running ? `Step ${now + 1} of ${s.steps.length}` : `Stopped at step ${now + 1} of ${s.steps.length}`}</p><div class="big mid ${s.running ? "ink" : "brick"}">${esc(s.steps[now]?.[0])}</div><p>${esc(s.running && !s.stopping ? "You can use other apps. You get a message when it is done." : s.note)}</p></div>` + bar(s.steps.length, now) +
    `<div class="card pad"><ul class="checks">${list.map(([t, st]) => `<li class="${st === "todo" ? "mute" : st === "fail" ? "brick" : st === "run" ? "now" : ""}">${icon({ ok: "check", fail: "bad" }[st] ?? "wait", st === "run" ? "warn" : st === "ok" ? "ok" : "m")}<span>${esc(t)}</span></li>`).join("")}</ul></div>` +
    card(row(allSteps ? "Show fewer steps" : "Show all steps", { act: "data-steps", end: "open" })));
  $("s-out").hidden = form || !(logOpen || s.failed !== null && !s.running);
  put("s-go", `<div class="row">` + (s.running ? `<button class="b" data-slog>${logOpen ? "Hide log" : "Show log"}</button>` + btn(s.stopping ? "Stopping..." : "Stop after this step", "setup_stop", {}, "", s.stopping) :
    s.done ? btn("Open the " + s.role, "setup_node", {}, "go") :
      form ? `<button class="b go" ${last ? "data-start" : "data-next"}>${last ? s.failed ? `Continue with step ${s.failed + 1}` : "Start the setup" : "Next"}</button>` :
        `<button class="b" data-edit>Change the details</button><button class="b go" data-start>Continue</button>`) + "</div>" +
    (!s.running && !s.done && (s.failed !== null || f.host && step === 0) ? `<p class="foot"><button class="link" ${call("setup_forget")}>Forget and start over</button></p>` : ""));
}
$("s-form").addEventListener("input", e => {
  const k = e.target.dataset.f;
  if (!k) return;
  typed[k] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  clearTimeout(formTimer);
  formTimer = setTimeout(sendForm, 700);
});
const sendForm = () => { clearTimeout(formTimer); const f = typed; typed = {}; return Object.keys(f).length ? ask("setup_form", { fields: f }) : null; };
const freshForm = () => { formKey = ""; step = 0; plan = ""; allSteps = logOpen = false; };
async function openSetup(role) {
  await ask("setup_open", { role });
  freshForm();
  go("setup");
}

// ---------------------------------------------------------------- validator
function drawValidator() {
  const v = S.validator, tab = tabOf.validator;
  if (!v) return;
  if (!v.who) return put("validator", `<div class="hero"><p>Track any validator: what it earns, its seat and its slots. The validators of your forgers come here by themselves.</p></div>` +
    card(row("Track a validator", { sub: "By name or address", act: call("track"), lead: "validator" }), row("Validator guide", { sub: "From registration to the first block", act: 'data-go="guide"', lead: "file" })));
  put("validator", (v.names.length > 1 ? `<div class="chips">${v.names.map(([a, n]) => `<button data-whom="${esc(a)}" aria-pressed="${a === v.who}">${esc(n)}</button>`).join("")}</div>` : "") +
    seg("validator", [["earned", "Earned"], ["seat", "Seat"], ["voters", "Voters"]]) + { earned: vEarned, seat: vSeat, voters: vVoters }[tab](v, !!S.busy));
}
const blocks = n => `${n.toLocaleString("en")} block${n === 1 ? "" : "s"}`;
function vEarned(v) {
  const e = v.earned, d = v.days, top = Math.max(1, ...(d?.rows ?? []).map(r => r[1]));
  return `<div class="hero"><p>Earned today</p><div class="big ink">${esc(e?.today[0] ?? "-")} <small>${esc(S.unit)}</small></div><p>${e ? blocks(e.today[1]) : "Reading the blocks..."}</p></div>` +
    `<div class="nums">${num("Last 7 days", e?.week[0] ?? "-", e ? blocks(e.week[1]) : "")}${num("In total", e?.total[0] ?? "-", e ? blocks(e.total[1]) : "")}</div>` +
    (d ? `<div class="card pad"><div class="ttl s"><span class="m">Slots, 7 days</span><span class="${d.missed ? "miss" : ""}">${esc(d.text)}</span></div>${d.rows.length ? `<div class="days">${d.rows.map(([t, n, ms], i) => `<div><span class="miss">${ms.length || ""}</span><i style="height:${Math.round(n / top * 72)}px" class="${i === d.rows.length - 1 ? "now" : ""}"></i><b>${n}</b><span>${esc(t)}</span></div>`).join("")}</div>` : ""}
      ${d.rows.filter(r => r[2].length).map(([t, , ms]) => `<p class="s m">Missed ${esc(t)}: ${ms.slice(-6).join(", ")}</p>`).join("")}</div>` : "") +
    card(v.day && row("A full day at this rank", { value: `${v.day} ${S.unit}` }), row("Validator guide", { act: 'data-go="guide"' }));
}
function vSeat(v) {
  const f = v.card.facts, gap = f.margin ?? f.short;
  return `<div class="hero"><p>Rank</p><div class="big ${v.card.color === "ok" ? "ink" : v.card.color}">${esc(f.rank?.[0] ?? "-")} <small>${f.rank ? "of " + esc(f.rank[1]) : ""}</small></div><p class="${v.card.ncolor === "mute" ? "" : v.card.ncolor}">${esc(v.card.note)}</p></div>` +
    card(gap && row(f.margin ? "Votes ahead" : "Votes short", { value: `${gap[0]} ${S.unit}`, sub: gap[1].replace(S.unit + " ", ""), vcolor: gap[2] === "brick" ? "brick" : "" }), f.filled && row("Slots filled", { value: f.filled[0], sub: f.filled[1] }),
      f.missed && row("Missed slots", { value: f.missed[0], sub: f.missed[1], vcolor: f.missed[2] === "miss" ? "miss" : "" })) +
    card(row("Show it in the live view", { act: `data-watch="${esc(v.card.name)}"` }), v.tracked && row("Stop tracking it", { act: call("untrack", { address: v.who }), color: "brick" }));
}
/** Voter rewards: how the payouts from the relay are going. */
function vVoters(v, off) {
  const p = v.pay;
  if (!p) return `<div class="hero"><p>Your voters can get their share of your rewards once a day, paid by your relay. That works for a validator whose forger and relay are in this app.</p></div>`;
  const again = `<p class="s" data-again>${p.reading ? "Checking..." : p.checked ? "Checked " + esc(p.checked) : ""} <button class="link" ${call("payout_refresh")}>Check again</button></p>`;
  if (!p.head) return `<p class="m pad0">${p.down && !p.reading ? "Your relay did not answer." : "Reading the relay..."}</p>` + again;
  const f = p.facts;
  return `<div class="hero"><p>Voter rewards</p><div class="big mid ${p.color === "mute" || p.color === "ok" ? "ink" : p.color}">${esc(p.head)}</div><p>${esc(p.text)}</p>${again}</div>` +
    (p.on ? card(row("Your share", { value: f.share[0], sub: f.share[1], vcolor: f.share[3] }), row("Payout wallet", { value: f.balance[0], sub: f.balance[1], vcolor: f.balance[3] }), row("Next payout", { value: f.next[0], sub: f.next[1] }), row("Last payout", { value: f.last[0], sub: f.last[1] }), row("Payout history", { sub: "The last 7 days, and each voter's total", act: "data-payouts" })) +
      `<div class="card pad"><p class="s m">Payout address</p><pre id="pay-addr">${esc(p.wallet)}</pre><button class="link" data-copy="pay-addr">Copy</button></div>` : `<div class="row">${btn("Set up", "payout_settings", {}, "go", off)}</div>`) +
    card(row("Preview a payout", { sub: "From live figures. Sends nothing", act: call("payout_preview"), off }), p.on && row("Payout settings", { act: call("payout_settings"), off }), p.on && row("Recovery phrase", { act: call("payout_phrase"), off }));
}
/** What each voter got: a tab for each day, and one for all time. */
let payouts = null, payDay = "";
async function loadPayouts(look) {
  const r = await ask("payout_history", { look });
  if (screen !== "payouts") return;
  if (r.error) { window.back(); return handle(r); }
  payouts = r;
  drawPayouts();
  if (r.reading) setTimeout(() => screen === "payouts" && loadPayouts(false), 700);
}
function openPayouts() {
  payouts = null; tabOf.payouts = "day"; payDay = $("p-find").value = "";
  go("payouts"); drawPayouts(); loadPayouts(true);
}
const NO_DAY = { label: "Last 7 days", total: "0.00", color: "mute", text: "No payout in this time", note: "", rows: [] };
function drawPayouts() {
  const p = payouts, reading = !p || p.reading;
  if (p && !p.days.length && !p.all.rows.length) {
    $("p-find").hidden = true; put("p-list", "");
    return put("p-head", `<p class="m pad0 ${p.problem ? "brick" : ""}">${esc(p.problem || (reading ? "Reading the payments..." : "No payout yet. The first one shows here when it is done, with what each voter got."))}</p>`);
  }
  if (!p) { $("p-find").hidden = true; put("p-list", ""); return put("p-head", `<p class="m pad0">Reading the payments...</p>`); }
  const all = tabOf.payouts === "all", t = all ? p.all : p.days.find(x => x.key === payDay) ?? p.days[0] ?? NO_DAY, find = $("p-find").value.trim().toLowerCase();
  put("p-head", seg("payouts", [["day", "By day"], ["all", "All time"]]) + (all || !p.days.length ? "" : `<div class="chips">${p.days.map(x => `<button data-pday="${x.key}" aria-pressed="${x === t}">${esc(x.tab)}</button>`).join("")}</div>`) + `
    <div class="hero"><p>${esc(t.label)}</p><div class="big ink">${esc(t.total)} <small>${esc(S.unit)}</small></div><p class="${t.color}">${esc(t.text)}</p>${reading ? `<p class="s">Reading new payments...</p>` : p.problem ? `<p class="s brick">${esc(p.problem)}</p>` : ""}</div>` + (t.note ? `<p class="m">${esc(t.note)}</p>` : ""));
  document.querySelector("#p-head .chips [aria-pressed=true]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  $("p-find").hidden = t.rows.length < 12;
  const hits = find && t.rows.length >= 12 ? t.rows.filter(([a, n]) => a.includes(find) || n.toLowerCase().includes(find)) : t.rows;
  put("p-list", hits.length ? `<div class="card">${hits.map(([a, n, x, count]) => row(n || `${a.slice(0, 12)}...${a.slice(-6)}`, { value: x, sub: [n && `${a.slice(0, 12)}...${a.slice(-6)}`, all && `${count} payout${count === 1 ? "" : "s"}`].filter(Boolean).join(", "), act: `data-url="${esc(p.explorer.replace("ADDRESS", a))}"` })).join("")}</div>` : t.rows.length ? `<p class="m pad0">No voter found.</p>` : "");
}
$("p-find").addEventListener("input", drawPayouts);

// ---------------------------------------------------------------- the way to a validator
let vKey = "", vView = 0;
function drawGuide() {
  const v = S.guide, tab = tabOf.guide;
  if (!v) return;
  put("v-tabs", seg("guide", [["steps", "Steps"], ["checks", "Checks"], ["text", "Texts"], ["form", "Details"]]));
  for (const t of ["steps", "checks", "text", "form"]) $("v-" + t).hidden = t !== tab;
  const key = v.relays.join() + v.node;
  if (key !== vKey) {
    vKey = key;
    put("v-form", `<label class="f"><span>Validator account address</span><input data-v="address" value="${esc(v.form.address)}" autocapitalize="off" autocomplete="off" spellcheck="false"></label><p class="hint">tice1... from the Desktop Wallet. The account key stays in the wallet, never on a server.</p>
      <label class="f"><span>Validator name (optional)</span><input data-v="name" value="${esc(v.form.name)}" autocapitalize="off" autocomplete="off" spellcheck="false"></label>
      <label class="f"><span>P2P port</span><input data-v="p2p" inputmode="numeric" value="${esc(v.form.p2p || "17668")}"></label>
      ${card(v.relays.length ? pick("Relay", 'data-v="node"', v.relays, v.node) : row("Relay", { value: "Add one first" }))}`);
    put("v-text", `<div class="card">${pick("Text", 'id="v-view"', v.views.map((t, i) => [i, t]), vView)}</div><div class="card pad"><pre id="v-pre"></pre></div><div class="row"><button class="b" data-copy="v-pre">Copy</button></div>`);
    $("v-view").onchange = e => { vView = +e.target.value; vText(); };
    vText();
  }
  put("v-acts", card(row("Sync proof", { sub: "Is the relay synced and reachable? For the application", act: call("v_proof"), off: !!S.busy }), row("Validator status", { sub: "What the network says about it", act: call("v_status"), off: !!S.busy }), row("Onboarding check", { sub: "heartwood doctor", act: call("v_doctor"), off: !!S.busy })));
  put("v-steps", card(...v.steps.map(([k, t, on]) => toggle(t, on, `data-v="step_${k}"`))) + head("Links") + card(...v.links.map(t => row(t, { act: call("v_link", { text: t }) }))) + `<p class="s m pad0">${esc(v.clock)}</p>`);
}
async function vText() { const t = await ask("v_text", { view: S.guide?.views[vView] ?? seen.guide.views[vView] }); if ($("v-pre")) $("v-pre").textContent = t.text ?? t.error; }

// ---------------------------------------------------------------- settings: a list, each with a page of its own
function drawSettings() {
  const s = S.settings, a = s.alerts;
  put("settings", card(row("Alerts", { value: a.enabled ? `Every ${a.interval} min` : "Off", act: 'data-go="alerts"' }), row("Slot countdown", { value: s.countdown ? "On" : "Off", act: 'data-go="countdown"' }), row("Tracked validators", { value: s.more.length || "None", act: 'data-go="tracked"' }), network("data-net")) +
    head(`This ${HERE()}`) + card(row("Move to another device", { act: 'data-go="move"' }), row("SSH key", { act: 'data-go="sshkey"' }), pick("Theme", 'data-opt="theme"', [["system", `Like the ${HERE()}`], ["light", "Light"], ["dark", "Dark"]], s.theme)) +
    head("About") + card(row("Version " + S.version, { value: S.update ? `${S.update} is out` : "", vcolor: "warn", act: 'data-go="about"' }), row("Validator guide", { act: 'data-go="guide"' })) +
    `<p class="s m pad0">Unofficial community app by Zuizzi, not affiliated with or endorsed by IceRoot. Use at your own risk.</p>`);
}
const HERE = () => S.desktop ? "PC" : "phone";
const PHONE = [["battery", "Battery settings", "Let the app run without limits, or alerts can be late"], ["notifications", "Notification settings", ""]];
function drawAlerts() {
  const s = S.settings, a = s.alerts;
  put("alerts", card(toggle("Check my nodes in the background", a.enabled, 'data-a="enabled"', "A message when a node stops, a server is not reachable, the chain is wrong or peers are gone, and when it recovers"),
      pick("How often", 'data-a="interval"', [...(S.desktop ? [2] : []), 5, 10, 15, 30, 60].map(m => [m, `Every ${m} min`]), a.interval)) +
    (s.nodes.length ? head("Nodes") + card(...s.nodes.map(([n, t, on]) => toggle(t, on, `data-wn="${esc(n)}"`))) : "") +
    head("Also tell me about") + card(toggle("Relay falling behind", a.behind, 'data-a="behind"', `More than ${s.behind_blocks} blocks`), toggle("Disk almost full", a.disk, 'data-a="disk"', `From ${a.disk_pct}%`), toggle("New heartwood release", a.release, 'data-a="release"'),
      toggle("Changes of my validator", s.validator, 'data-v="watch"', s.v_line)) +
    head(`On this ${HERE()}`) + (S.desktop ? card(toggle("Keep running when the window is closed", a.tray, 'data-a="tray"', "As an icon beside the clock, while the checks are on"), toggle("Start with Windows", a.autostart, 'data-a="autostart"', "Without a window")) + `<p class="s m pad0">The checks run only while the app runs.</p>` :
      card(...PHONE.map(([k, t, sub]) => row(t, { sub, act: `data-native="${k}"` }))) + `<p class="s m pad0">While the phone sleeps, Android can delay a check by about 10 minutes.</p>`));
}
function drawCountdown() {
  put("countdown", card(toggle("Show the time to my slot", S.settings.countdown, 'data-a="countdown"', S.desktop ? "In a small window that stays on top" : "In a lasting notification")) + (S.desktop ? "" : `<p class="m pad0">It reads the round about every 8 seconds, so it uses more battery and data.</p>` + card(...PHONE.map(([k, t, sub]) => row(t, { sub, act: `data-native="${k}"` })))));
}
function drawTracked() {
  put("tracked", `<p class="m pad0">The validators of your forgers are tracked by themselves. These are the others.</p>` + (S.settings.more.length ? card(...S.settings.more.map(([a, n]) => row(n, { value: "Stop tracking", act: call("untrack", { address: a }), end: "" }))) : "") + `<div class="row">${btn("Track a validator", "track")}</div>`);
}
function drawMove() {
  put("move", `<p class="m pad0">One encrypted file with your nodes, SSH keys, validator details and alert rules. It works in the Android app and in the Windows app.</p>` +
    card(row("Export settings", { sub: "With the SSH keys: the other device can log in at once", act: call("export", { keys: true }) }), row("Export without SSH keys", { act: call("export", { keys: false }) })) + card(row("Import settings", { sub: "Adds to what is here. Removes nothing", act: 'data-pick="settings"' })));
}
function drawKey() {
  const k = S.settings.key;
  put("sshkey", `<p class="m pad0">With this key the app logs in to your servers. This is its public half: you can show it to anyone.</p>` + (k ? `<div class="card pad"><pre id="pub">${esc(k)}</pre></div><div class="row"><button class="b" data-copy="pub">Copy</button></div>` : `<div class="row">${btn("Make the key now", "make_key")}</div>`));
}
function drawAbout() {
  put("about", `<div class="hero"><p>Slotwatch</p><div class="big ink mid">${esc(S.version)}</div><p>${S.store ? "Google Play keeps the app up to date." : esc(S.update_text)}</p></div>${S.store ? "" : `<div class="row">${S.update ? btn(`Update to ${S.update}`, "update", {}, "go") : btn("Check for updates", "update_check")}</div>`}` +
    card(row("What's new", { act: "data-news" })) + head("Guides") + card(...[["Official testnet node guide", "https://docs.iceroot.com/network/run-a-testnet-node/"], ["Our web guide", S.site], ["Live view in the browser", S.site + "dashboard/"], ["Privacy policy", S.site + "privacy/"]].map(([t, u]) => row(t, { act: `data-url="${u}"` }))));
}
const DRAW = { home: drawHome, validator: drawValidator, settings: drawSettings, node: drawNode, version: drawVersion, log: drawLog, alerts: drawAlerts, countdown: drawCountdown, tracked: drawTracked, move: drawMove, sshkey: drawKey, about: drawAbout, guide: drawGuide, payouts: () => {}, setup: () => S.setup && drawSetup() };

// ---------------------------------------------------------------- terminal
const KEYS = [["Esc", "\x1b"], ["Tab", "\t"], ["Ctrl", null], ["↑", "\x1b[A"], ["↓", "\x1b[B"], ["←", "\x1b[D"], ["→", "\x1b[C"], ["|", "|"], ["/", "/"], ["-", "-"], ["~", "~"], ["^C", "\x03"], ["Paste", "paste"]];
async function openTerm() {
  if (term) closeTerm();
  const t = term = { x: new Terminal({ fontSize: 13, fontFamily: "ui-monospace,'Droid Sans Mono',monospace", cursorBlink: true, scrollback: 4000, theme: { background: "#041b28", foreground: "#d9ebf2", cursor: "#ffb633" } }), fit: new FitAddon.FitAddon(), id: 0, title: "Connecting...", ctrl: false, queue: Promise.resolve() };
  go("terminal");
  $("term").textContent = "";
  t.x.loadAddon(t.fit);
  t.x.open($("term"));
  t.fit.fit();
  put("keys", ""); if (!S.desktop) put("keys", KEYS.map(([k], i) => `<button data-key="${i}">${k}</button>`).join(""));
  const got = await ask("term_open", { cols: t.x.cols, rows: t.x.rows });
  if (term !== t) { if (got.id) ask("term_close", { id: got.id }); return; }
  if (got.error) { t.x.write(got.error); return; }
  Object.assign(t, { id: got.id, title: got.title });
  header();
  t.x.onData(d => {
    if (t.ctrl && d.length === 1) { d = String.fromCharCode(d.toUpperCase().charCodeAt(0) & 31); ctrl(false); }
    send(d);
  });
  t.x.onResize(({ cols, rows }) => ask("term_resize", { id: t.id, cols, rows }));
  t.x.focus();
  while (term === t) {
    const r = await ask("term_read", { id: t.id });
    if (term !== t) return;
    if (r.end || r.error) { t.x.write("\r\n[The connection has ended]\r\n"); return; }
    if (r.data) t.x.write(Uint8Array.from(atob(r.data), c => c.charCodeAt(0)));
  }
}
const send = d => { const t = term; if (t?.id) t.queue = t.queue.then(() => ask("term_write", { id: t.id, data: d })); };   // one after the other: keys keep their order
function ctrl(on) { term.ctrl = on; $("keys").querySelector('[data-key="2"]').setAttribute("aria-pressed", on); }
function closeTerm() { const t = term; term = null; if (t?.id) ask("term_close", { id: t.id }); t?.x.dispose(); shown.keys = null; }
window.pasted = text => term?.x.paste(text);
addEventListener("resize", () => term?.fit.fit());

// ---------------------------------------------------------------- questions, results
const answered = new Set();     // an answer to state() can still carry a question that was answered meanwhile
/** c: {title, text, ok, cancel, fields, call, args, danger, other, good, log, link}. id: a question of a running task, or its result. */
function dialog(c, id) {
  const d = $("ask");
  d.innerHTML = `<h2>${c.good === undefined ? "" : icon(c.good ? "check" : "bad", "badge " + (c.good ? "ok" : "brick"))}${esc(c.title)}</h2><p>${esc(c.text)}</p>${(c.fields ?? []).map(f => `<label class="f"><span>${esc(f.label)}</span>${f.options ? `<select data-k="${f.key}">${f.options.map(([k, t]) => `<option value="${esc(k)}" ${k === f.value ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>` :
    `<input data-k="${f.key}" type="${f.kind === "secret" ? "password" : "text"}" value="${esc(f.value)}" autocomplete="off" autocapitalize="off" spellcheck="false">`}</label>`).join("")}
    ${c.link ? `<button class="link" data-link>${esc(c.link.label)}</button>` : ""}<p class="err" hidden></p>${c.other ? `<div class="row"><button class="b" data-other>${esc(c.other.label)}</button></div>` : ""}<div class="row">${c.log ? `<button class="b" data-show>Show log</button>` : ""}${c.cancel === "" ? "" : `<button class="b" data-no>${esc(c.cancel ?? "Cancel")}</button>`}<button class="b ${c.danger ? "bad" : "go"}" ${c.cancel === "" ? "data-no" : ""} data-yes>${esc(c.ok)}</button></div>`;
  const end = async (yes, args) => {
    const values = {};
    for (const i of d.querySelectorAll("[data-k]")) values[i.dataset.k] = i.value;
    if (yes && c.fields?.some(f => !f.optional && !values[f.key])) return err("Fill in every field.");
    if (id) { answered.add(id); d.close(); d.innerHTML = ""; S.ask = null; return handle(await ask("answer", { id, yes })); }
    if (!yes || !c.call) { d.close(); d.innerHTML = ""; return; }
    for (const b of d.querySelectorAll("button")) b.disabled = true;
    const r = await ask(c.call, { ...(args ?? c.args), ...values });
    if (r.error && c.fields?.length) { for (const b of d.querySelectorAll("button")) b.disabled = false; return err(r.error); }
    d.close(); d.innerHTML = "";
    handle(r);
  };
  const err = t => { const e = d.querySelector(".err"); e.textContent = t; e.hidden = false; };
  d.onclick = e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.matches("[data-yes]")) end(true); else if (b.matches("[data-other]")) end(true, c.other.args); else if (b.matches("[data-no]")) end(false);
    else if (b.matches("[data-link]")) native("open", c.link.url); else if (b.matches("[data-show]")) { end(true); openLog(c.log); }
  };
  d.oncancel = e => { e.preventDefault(); d.querySelector("[data-no]")?.click(); };
  if (!d.open) d.showModal();
}
let toastTimer = 0;
function toast(text) { $("toast").textContent = text; $("toast").hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => $("toast").hidden = true, 3500); }

function effect(r) {
  if (r.save) native("save", r.save.path, r.save.name);
  if (r.open) native("open", r.open);
  if (r.install) native("install", r.install);
  if (r.permission) native("permission");
  if (r.go === "node") { trail = [["home", 0]]; if (!TABS[screen]) screen = "home"; openNode(r.name); } else if (r.go) { if (r.go === "setup") freshForm(); who = null; go(r.go); }
  if (r.reload) freshForm();
}
/** Shows what an api_* method answered. False when it was an error. */
function handle(r) {
  if (r.error) { dialog({ title: "Not done", text: r.error, ok: "OK", cancel: "" }); return false; }
  if (r.confirm) { dialog(r.confirm); return true; }
  effect(r);
  tick();
  return true;
}
const run = async (name, args) => handle(await ask(name, args));
/** Called by Android: a file was chosen (path is a private copy), or something was done. */
window.picked = (field, path, name) => ask("picked", { field, path, name }).then(handle);
window.said = toast;

// ---------------------------------------------------------------- touches
document.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b || $("ask").contains(b) && !b.closest(".rows")) return;
  const d = b.dataset;
  if (d.back !== undefined) window.back();
  else if (d.menuOpen) menu("Add", ADD());
  else if (d.tab) {
    tabOf[d.tab] = d.to;
    if (d.tab === "payouts") { scrollTo(0, 0); return drawPayouts(); }
    DRAW[screen]();
    if (d.tab === "node" && d.to === "history" || d.tab === "days") { if (d.tab === "days") history_ = null; drawNode(); if (S.node?.role === "relay") loadHistory(); }
  }
  else if (d.go) { if (d.go === "add") drawAdd(); go(d.go); }
  else if (d.open) openNode(d.open);
  else if (d.who) { who = d.who; go("validator"); }
  else if (d.whom) { who = d.whom; tick(); }
  else if (d.watch) { trail = [[screen, scrollY]]; const back = trail; go("slotwatch", { name: d.watch }); trail = back; }
  else if (d.log) openLog(d.log, !S.busy);
  else if (d.setup) openSetup(d.setup);
  else if (d.next !== undefined) nextStep();
  else if (d.edit !== undefined) { formKey = "edit"; step = 0; drawSetup(); }
  else if (d.slog !== undefined) { logOpen = !logOpen; drawSetup(); }
  else if (d.steps !== undefined) { allSteps = !allSteps; drawSetup(); }
  else if (d.start !== undefined) { await sendForm(); if (await run("setup_start", { fields: {}, sure: true })) { step = 0; formKey = ""; } }
  else if (d.checks !== undefined) { checksOpen = !checksOpen; drawNode(); }
  else if (d.address !== undefined) { seeAddress = !seeAddress; drawNode(); }
  else if (d.backup !== undefined) menu("Save to two different places", [row("Node key", { sub: "Who has the key and its passphrase can act as your node", act: call("download", { what: "node.key" }) }), row("Passphrase", { act: call("download", { what: "pass" }) })]);
  else if (d.pday) { payDay = d.pday; drawPayouts(); }
  else if (d.payouts !== undefined) openPayouts();
  else if (d.events !== undefined) { const r = await ask("events"); put("events", events(r.events)); go("events"); }
  else if (d.call) run(d.call, JSON.parse(d.args));
  else if (d.pick) { await sendForm(); native("pick", d.pick); }
  else if (d.term !== undefined) openTerm();
  else if (d.key) {
    const v = KEYS[d.key][1];
    if (v === null) ctrl(!term.ctrl); else if (v === "paste") native("paste"); else send(v);
    term.x.focus();
  }
  else if (d.copy) { native("copy", $(d.copy).textContent); toast("Copied"); }
  else if (d.url) native("open", d.url);
  else if (d.native) native(d.native);
  else if (d.news !== undefined) { const t = await ask("changelog"); put("t-text", esc(t.text)); go("text"); }
});

document.addEventListener("change", e => {
  const t = e.target, d = t.dataset, v = t.type === "checkbox" ? t.checked : t.value;
  if (d.set) run(d.set, { on: v });
  else if (d.opt) run("option", { key: d.opt, value: v });
  else if (d.a) run("alerts", { [d.a]: v });
  else if (d.wn) run("watch_named", { name: d.wn, on: v });
  else if (d.v) run("v_set", { key: d.v, value: v }).then(() => screen === "guide" && vText());
});
// a PC's ways back
document.addEventListener("keydown", e => {
  if (e.key === "ArrowLeft" && e.altKey || e.key === "Escape" && !$("ask").open && screen !== "terminal" && !e.target.matches?.("input,select")) { e.preventDefault(); if (trail.length) window.back(); }
});
document.addEventListener("mouseup", e => { if (e.button === 3 && trail.length) { e.preventDefault(); window.back(); } });
screen = "";
go("home");
