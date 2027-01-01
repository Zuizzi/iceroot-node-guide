/* The screens of the app. Everything they show comes from core.py through state(); buttons call its api_* methods. */
"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => "&#" + c.charCodeAt(0) + ";");
const TABS = { home: "Home", slotwatch: "Slotwatch", validator: "Validator", settings: "Settings" };

// ---------------------------------------------------------------- Android, or the stand-in of dev/serve.py
const waiting = new Map();
let callNo = 0;
window.__done = (id, json) => { waiting.get(id)?.(JSON.parse(json)); waiting.delete(id); };
function ask(name, args = {}) {
  if (!window.Native) return fetch("/call/" + name, { method: "POST", body: JSON.stringify(args) }).then(r => r.json());
  return new Promise(ok => { waiting.set(++callNo, ok); Native.call(callNo, name, JSON.stringify(args)); });
}
const native = (name, ...a) => window.Native ? Native[name](...a) : (window.stub ??= []).push([name, ...a]);

// ---------------------------------------------------------------- where we are
let screen = "home", trail = [], S = {}, outAt = 0, term = null, history = null, days = 1, timer = 0, busyLoop = false;

function go(to, keep = true, name = "") {
  if (to === screen) return;
  if (TABS[to]) trail = to === "home" ? [] : ["home"];
  else if (keep) trail.push(screen);
  screen = to;
  outAt = -1;
  for (const s of document.querySelectorAll("main>section")) s.hidden = s.id !== to;
  document.body.classList.toggle("term", to === "terminal");
  document.body.classList.toggle("watch", to === "slotwatch");
  if (to === "slotwatch") openWatch(name); else watching()?.pause(true);
  scrollTo(0, 0);
  header();
  tick();
}
/** Android's back button. False: leave the app. */
window.back = () => {
  if ($("ask").open) { $("ask").querySelector("[data-no]")?.click(); return true; }
  if (screen === "terminal") closeTerm();
  if (screen === "slotwatch" && watching()?.back()) return true;
  if (!trail.length) return false;
  go(trail.pop(), false);
  return true;
};
const titles = { home: "IceRoot Node Tool", slotwatch: "Slotwatch", add: "Add a node that runs", validator: "Validator", settings: "Settings", text: "What's new" };
function header() {
  const t = screen === "node" ? S.node?.name ?? "" : screen === "setup" ? `Set up a ${S.setup?.role ?? "node"}` :
    screen === "terminal" ? term?.title ?? "Terminal" : titles[screen];
  put("top", (TABS[screen] ? "" : `<button class="back" data-back aria-label="Back">‹</button>`) + `<h1>${esc(t)}</h1>`);
  put("tabs", Object.entries(TABS).map(([k, v]) =>
    `<button data-go="${k}" ${k === (TABS[screen] ? screen : "home") ? 'aria-current="page"' : ""}>${v}</button>`).join(""));
}

/** Change a part of the page only when it is different, so that nothing flickers and no input loses its text. */
const shown = {};
function put(id, html) {
  if (shown[id] !== html) { shown[id] = html; $(id).innerHTML = html; }
}
const btn = (text, call, args, cls = "", off = false) =>
  `<button class="b ${cls}" data-call="${call}" data-args="${esc(JSON.stringify(args ?? {}))}" ${off ? "disabled" : ""}>${esc(text)}</button>`;
const facts = (list, names) => `<dl class="facts">` + Object.entries(names).filter(([k]) => list[k]).map(([k, name]) =>
  `<div><dt>${name}</dt><dd><b class="${list[k][2]}">${esc(list[k][0])}</b><span class="${list[k][3]}">${esc(list[k][1])}</span></dd></div>`).join("") + "</dl>";
const check = (text, on, attrs) => `<label class="check"><input type="checkbox" ${on ? "checked" : ""} ${attrs}><span>${text}</span></label>`;

// ---------------------------------------------------------------- the loop
async function tick() {
  clearTimeout(timer);
  if (busyLoop) return;
  busyLoop = true;
  const at = screen;
  try {
    const s = await ask("state", { screen: at, out: outAt });
    if (at === screen) { S = s; draw(); }
    (s.effects ?? []).forEach(effect);
  } catch (e) { console.log("state: " + e); }
  busyLoop = false;
  if (!document.hidden) timer = setTimeout(tick, at !== screen ? 0 : S.busy || S.setup_running || S.node?.logs || S.node?.reading ? 350 : 1000);
}
document.addEventListener("visibilitychange", tick);

function draw() {
  document.documentElement.dataset.theme = S.theme === "system" ? (matchMedia("(prefers-color-scheme:light)").matches ? "light" : "dark") : S.theme;
  native("bars", document.documentElement.dataset.theme === "dark");
  header();
  ({ home: drawHome, node: drawNode, setup: drawSetup, validator: drawValidator, settings: drawSettings }[screen] ?? (() => {}))();
  if (S.out) drawOut(S.out);
  if (S.ask && !$("ask").open && !answered.has(S.ask.id)) dialog(S.ask, S.ask.id);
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
function words(slot) {
  const [a, b, color, line] = slot.words;
  return `<div class="hero"><div class="big"><span class="${color === "miss" ? "miss" : ""}">${esc(a)}</span> <span class="slot">${esc(b)}</span></div><p>${esc(line)}</p></div>`;
}
function strip(v) {
  if (!v) return "";
  return `<div class="strip" role="img" aria-label="Slots of round ${v.round}">` +
    v.cells.map((c, i) => `<i class="${c}${(v.mines ?? [v.mine]).includes(i + 1) ? " mine" : ""}"></i>`).join("") + "</div>";
}
const NAMES = { height: "Height", peers: "Peers", disk: "Disk", block: "Last block", missed: "Missed slots", earned: "Earned today", link: "Relay link" };
const busyLine = () => S.busy || S.setup_running ? `<div class="busy">${esc(S.setup_running ? "Setting up a node" : S.busy)}</div>` : "";

const OWN = { rank: "Rank", margin: "Votes ahead", short: "Votes short", slot: "Slot this round", missed: "Missed slots", earned: "Earned today", filled: "Slots filled" };

function drawHome() {
  const none = !S.cards.length;
  put("h-own", none && !S.own.length ? "" : `<h2>${S.own.length === 1 ? "Your validator" : "Your validators"}</h2>` + S.own.map(o =>
    `<button class="card" data-watch="${esc(o.name)}"><div class="t"><b>${esc(o.name)}</b><span class="${o.color}">${esc(o.word)}</span></div>${facts(o.facts, OWN)}${o.note ? `<div class="s note ${o.ncolor}">${esc(o.note)}</div>` : ""}</button>`).join("") +
    `<div class="row" style="margin-top:12px">${btn("Track another validator", "track")}</div>` + (none ? "" : "<h2>Your nodes</h2>"));
  put("h-hero", none && !S.own.length ? `<p class="m" style="margin-top:10px">Set up and look after a heartwood testnet relay and forger, each on its own VPS.</p>`
    : words(S.slot) + strip(S.slot.view));
  put("h-cards", busyLine() + (S.update ? `<div class="panel"><h3>Version ${esc(S.update)} is available</h3><p>You have ${esc(S.version)}.</p><button class="b go" data-go="settings">Open updates</button></div>` : "") +
    (none ? "" : `<p class="${S.overall[1]}" >${esc(S.overall[0])}</p>`) +
    S.cards.map(c => `<button class="card" data-open="${esc(c.name)}"><div class="t"><b>${c.role === "relay" ? "Relay" : "Forger"}</b><span class="${c.color}">${esc(c.word)}</span></div>
      <div class="m s">${esc(c.name)}</div>${facts(c.facts, NAMES)}
      <div class="up">${c.bar.map(b => `<i class="${b === null ? "" : b ? "y" : "n"}"></i>`).join("")}</div><div class="s ${c.ncolor}">${esc(c.note)}</div></button>`).join(""));
  put("h-events", (none ? "" : `<h2>What happened</h2><ul class="list">` + (S.events.map(([t, x, c]) => `<li><span class="k">${esc(t)}</span><span class="${c}">${esc(x)}</span></li>`).join("") ||
    `<li class="m">Nothing yet. Alerts, upgrades, restarts and missed slots will be listed here.</li>`) + "</ul>") +
    `<h2>${none ? "Start" : "Add a node"}</h2><div class="row">${none ? `<button class="b go" style="flex-basis:100%" data-pick="settings">Import settings from the Windows tool</button>` : ""}
      <button class="b" data-go="add">Add one that runs</button><button class="b" data-setup="relay">Set up a relay</button><button class="b" data-setup="forger">Set up a forger</button>${none && !S.own.length ? btn("Track a validator", "track") : ""}</div>` +
    (none || S.alerts ? "" : `<div class="panel"><h3>Alerts are off</h3><p>The app can check your nodes in the background and tell you when one stops.</p><button class="b" data-go="settings">Open alerts</button></div>`));
}

// ---------------------------------------------------------------- Slotwatch: the web dashboard (dashboard/), in a frame of its own
const watching = () => $("slotwatch").firstChild?.contentWindow?.slotwatch;
async function openWatch(name = "") {
  const box = $("slotwatch"), { own } = await ask("slotwatch"), light = document.documentElement.dataset.theme === "light";
  if (!box.firstChild) {
    const f = document.createElement("iframe");
    f.title = "Slotwatch";
    f.src = "../slotwatch/index.html?" + new URLSearchParams({ app: 1, ...(light ? { light } : {}) }) + "#" + encodeURIComponent(name) + (own.length ? "&own=" + own : "");
    box.append(f);
  } else watching()?.show(own, light, name);
  if (screen !== "slotwatch") watching()?.pause(true);
}
window.openLink = url => native("open", url);

// ---------------------------------------------------------------- a node
function ring(slot) {
  const v = slot.view, cells = v?.cells ?? Array(53).fill("todo"), n = cells.length, c = 165;
  const [a, b, color] = slot.words;
  let top = a, big = b, under = "", cls = "slot";
  if (b) under = v ? `Slot ${v.mine} of ${v.seats}` : "";
  else {
    big = { "Your block is made": "Made", "You missed your slot": "Missed", "No slot this round": "No slot" }[a] ?? (v ? v.pos : "-");
    top = v ? "Round " + v.round.toLocaleString("en") : a;
    under = v ? `Next round in ${Math.floor(v.round_left / 60)}:${String(v.round_left % 60).padStart(2, "0")}` : "";
    cls = color === "miss" ? "miss" : "ink";
  }
  const seg = cells.map((st, i) => {
    const mine = v?.mine === i + 1;
    let fill = { made: "made", now: "final", todo: "ring" }[st], line = { missed: "miss", late: "slot" }[st];
    if (mine && ["todo", "now", "late"].includes(st)) { fill = "slot"; line = null; } else if (mine) line = "slot";
    const p = (r, g) => { const t = (i + g) / n * 2 * Math.PI - Math.PI / 2; return `${(c + r * Math.cos(t)).toFixed(1)} ${(c + r * Math.sin(t)).toFixed(1)}`; };
    const R = c * (mine ? .99 : .92), r = c * .74;
    return `<path d="M${p(R, .09)}A${R} ${R} 0 0 1 ${p(R, .91)}L${p(r, .91)}A${r} ${r} 0 0 0 ${p(r, .09)}Z" fill="${fill ? `var(--${fill})` : "none"}" ${line ? `stroke="var(--${line})" stroke-width="1.6"` : ""}/>`;
  }).join("");
  return `<svg class="ring" viewBox="0 0 330 330" role="img" aria-label="${esc(top + " " + big + " " + under)}">${seg}<text x="165" y="124" style="font-size:16px">${esc(top)}</text>
    <text class="n" x="165" y="180" style="fill:var(--${cls});${String(big).length > 5 ? "font-size:32px" : ""}">${esc(big)}</text><text x="165" y="212" style="font-size:16px">${esc(under)}</text></svg>`;
}
const MARK = { true: ["✓", "ok"], false: ["!", "brick"], wait: ["…", "warn"], null: ["?", "mute"] };

function drawNode() {
  const n = S.node;
  if (!n) return;
  const relay = n.role === "relay", off = !!S.busy;
  put("n-head", busyLine() + (relay ? `<div class="head"><div class="m">Height</div><div class="big">${esc(n.facts.height[0])}</div><b class="${n.head[1]}">${esc(n.head[0])}</b></div>` +
    facts({ ...n.facts, version: [n.version.split("-")[0] || "-", (n.version.split("-")[1] ?? "") + (n.can_upgrade ? `, ${n.latest} is out` : ""), "ink", n.can_upgrade ? "warn" : "mute"] }, { peers: "Peers", disk: "Disk", version: "Version" })
    : ring(S.slot) + `<p class="s m" style="text-align:center">heartwood ${esc(n.version || "version not known yet")}${n.can_upgrade ? `, <span class="warn">${esc(n.latest)} is out</span>` : ""}</p>`) +
    (n.state[2] ? `<p class="brick" style="margin-top:12px">${esc(n.state[2])}</p>` : ""));
  const [title, text, wait] = n.guard;
  put("n-guard", `<div class="panel"><h3>${esc(title)}</h3><p>${esc(text)}</p><div class="row">` +
    (wait ? btn(wait, wait === "Cancel" ? "cancel_wait" : "restart_wait", {}, "go") : "") + btn("Restart now", "restart", {}, "", off) + "</div></div>");
  put("n-acts", `<div class="row" style="margin-top:16px">` + btn(n.reading ? "Reading..." : "Refresh", "refresh", {}, "", n.reading) +
    btn(n.logs ? "Stop live logs" : "Live logs", "logs", {}, n.logs ? "go" : "") + btn(n.upgrade, "upgrade", {}, n.can_upgrade ? "go" : "", off) +
    `<button class="b" data-term>SSH terminal</button>` + (relay ? btn("Health check", "health", {}, "", off) : btn("Run doctor", "doctor", {}, "", off) + btn("Block report", "blocks", {}, "", off)) + "</div>");
  put("n-body", relay ? "" : `<h2>Can it sign?</h2><ul class="list">` + n.checks.map(([, name, ok, sub, act]) => {
    const [m, c] = MARK[ok];
    return `<li><span class="mark ${c}">${m}</span><span class="${ok === false ? "brick" : ""}">${esc(name)}${act ? `<br><button class="link" data-call="${act}" data-args="{}">${act === "fix" ? "Fix first start..." : "Remove --never-signed"}</button>` : ""}</span><span class="v ${ok === false ? "brick" : ""}">${esc(sub)}</span></li>`;
  }).join("") + `</ul><h2>Earned</h2>` + facts(n.earned, { today: "Today", week: "Last 7 days", total: "In total", day: "A day at this rank" }) +
    `<h2>Your slots, last 7 days</h2><p class="m s">${esc(n.days.text)}</p><ul class="days">` + n.days.rows.map(([d, made, missed, part]) => `<li><span>${d}</span><span class="bar">${made ? `<i style="left:0;width:${(part * 100).toFixed(1)}%"></i>` : ""}${missed.map(x => `<i class="x" style="left:${(x * 100).toFixed(1)}%"></i>`).join("")}</span><span class="${missed.length ? "miss" : ""}" style="text-align:right">${missed.length ? missed.length + " missed" : made ? made + " made" : "no slots"}</span></li>`).join("") + "</ul>" +
    (n.days.blocks.length ? `<h2>Latest blocks</h2><table><tr><th>Time</th><th>Round</th><th>Height</th><th>State</th></tr>${n.days.blocks.map(b => `<tr>${b.map(x => `<td>${x}</td>`).join("")}</tr>`).join("")}</table>` : ""));
  put("n-chart", relay ? chart() : "");
  put("n-pay", relay ? payouts(n.payout, off) : "");
  put("n-server", `<h2>Server</h2><p class="m s">${esc(n.user)}@${esc(n.host)}, port ${n.port}${n.relay ? `, relay ${esc(n.relay)}` : ""}</p>` +
    check("Watch with alerts", n.watch, `data-set="watch_node"`) +
    (relay ? check("Back up the database before an upgrade", n.backup_db, `data-opt="backup_db"`) : check("Remove --never-signed by itself after the first block", n.auto_drop, `data-opt="auto_drop"`)) +
    `<div class="row" style="margin-top:8px">` + btn("Update Ubuntu", "update_ubuntu", {}, "", off) + btn("Reboot server", "reboot", {}, "", off) +
    (relay ? btn("Install health check", "install_health", {}, "", off) + btn("Save node key", "download", { what: "node.key" }, "", off) + btn("Save passphrase", "download", { what: "pass" }, "", off)
      : btn("Start forger", "start_forger", {}, "", off) + (n.relay ? `<button class="b" data-open="${esc(n.relay)}">Open its relay</button>` : "")) +
    btn("Change user password", "user_password", {}, "", off) + btn("Change key passphrase", "key_passphrase", {}, "", off) + btn("Release notes", "notes") +
    btn("Set up key login", "key_login", {}, "", off) + (relay ? btn("Reset database", "reset_db", {}, "bad", off) : "") + btn("Remove node", "remove", {}, "bad", off) + "</div>");
}

/** Voter rewards: how the payouts from the relay are going. */
function payouts(v, off) {
  return `<h2>Voter rewards</h2>` + (v.head ? `<p class="${v.color}"><b>${esc(v.head)}</b></p>` : "") + `<p class="m s">${esc(v.text)}</p>` +
    (v.on ? facts(v.facts, { share: "Declared share", balance: "Payout wallet", next: "Next payout", last: "Last payout" }) +
      `<p class="m s" style="margin-top:12px">Payout address</p><div class="box"><pre id="pay-addr">${esc(v.wallet)}</pre></div>` : "") +
    `<div class="row" style="margin-top:12px">` + btn("Preview a payout", "payout_preview", {}, "", off) + btn(v.on ? "Settings" : "Set up", "payout_settings", {}, v.on ? "" : "go", off) +
    (v.on ? `<button class="b" data-copy="pay-addr">Copy payout address</button>` + btn("Recovery phrase", "payout_phrase", {}, "", off) : "") + "</div>" +
    (v.days.length ? `<ul class="list" style="margin-top:12px">` + v.days.map(([at, total, text, c]) => `<li><span class="k">${esc(at)}</span><span>${esc(total)}<br><small class="${c}">${esc(text)}</small></span></li>`).join("") + "</ul>" : "");
}

function chart() {
  const h = history, seg = `<div class="seg">${[[1, "24 hours"], [7, "7 days"], [30, "30 days"]].map(([d, t]) => `<button class="b" data-days="${d}" aria-pressed="${d === days}">${t}</button>`).join("")}</div>`;
  if (!h) return seg;
  if (!h.points.length) return seg + `<p class="m s">No history for this range yet. Every check is recorded: a refresh here, and the background checks while Alerts are on.</p>`;
  const W = 640, span = h.to - h.from, gap = Math.max(900, span / 100);
  const line = (i, y0, y1, lo, hi, color) => {
    let d = "", last = 0;
    for (const p of h.points) {
      if (p[i] === null) { last = 0; continue; }
      const x = (p[0] - h.from) / span * W, y = y1 - (Math.min(p[i], hi) - lo) / (hi - lo || 1) * (y1 - y0);
      d += `${last && p[0] - last < gap ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}h.01`;
      last = p[0];
    }
    return `<path d="${d}" fill="none" stroke="var(--${color})" stroke-width="2.5" stroke-linecap="round"/>`;
  };
  const b = h.points.map(p => p[1]).filter(x => x !== null), p = h.points.map(q => q[2]).filter(x => x !== null);
  const most = Math.max(0, ...b), peers = Math.max(1, ...p);
  const at = i => new Date((h.from + span * i / 4) * 1000), t = i => days === 1 ? at(i).toTimeString().slice(0, 5) : `${at(i).getDate()}.${at(i).getMonth() + 1}.`;
  return seg + `<p class="s">Blocks behind the network <span class="m">${most.toLocaleString("en")} at most</span></p>
    <svg class="chart" viewBox="0 0 640 90"><path d="M0 88H640" stroke="var(--rule)"/>${line(1, 6, 86, 0, Math.max(most, 10), "made")}</svg>
    <p class="s" style="margin-top:8px">Responsive peers <span class="m">${p.length ? `between ${Math.min(...p)} and ${Math.max(...p)}` : "no peer checks"}</span></p>
    <svg class="chart" viewBox="0 0 640 112"><path d="M0 88H640" stroke="var(--rule)"/>${line(2, 6, 86, 0, peers, "final")}${[0, 1, 2, 3, 4].map(i => `<text x="${i * 160}" y="108" style="font-size:20px" text-anchor="${["start", "middle", "middle", "middle", "end"][i]}">${i === 4 ? "Now" : t(i)}</text>`).join("")}</svg>
    <p class="s m">Up in ${esc(h.uptime)}</p>`;
}
async function loadHistory() {
  if (S.node?.role === "forger") return;
  const got = await ask("history", { days });
  if (!got.error) { history = got; if (screen === "node" && S.node) put("n-chart", S.node.role === "relay" ? chart() : ""); }
}
async function openNode(name) {
  history = null; S.node = null;
  for (const id of ["n-head", "n-chart", "n-guard", "n-acts", "n-body", "n-pay", "n-server"]) put(id, "");
  if (screen === "node") trail.pop();
  await ask("open", { name });
  if (screen === "node") { outAt = -1; scrollTo(0, 0); tick(); } else go("node");
  loadHistory();
}

// ---------------------------------------------------------------- add a node
function drawAdd() {
  const relays = (S.cards ?? []).filter(c => c.role === "relay").map(c => c.name);
  $("add").innerHTML = `<p class="m">For a relay or forger that you set up before.</p>
    <label><span>VPS IP / host</span><input id="a-host" autocapitalize="off" autocomplete="off" spellcheck="false"></label>
    <div class="two"><label><span>SSH port</span><input id="a-port" inputmode="numeric" value="22"></label>
    <label><span>Username</span><input id="a-user" autocapitalize="off" autocomplete="off" spellcheck="false"></label></div>
    <label><span>Role</span><select id="a-role"><option value="relay">Relay</option><option value="forger">Forger</option></select></label>
    <label id="a-rel" hidden><span>Its relay</span><select id="a-relay">${relays.map(r => `<option>${esc(r)}</option>`).join("")}</select></label>
    <label><span>Password of that user</span><input id="a-pw" type="password" autocomplete="off"></label>
    <p class="hint">Used once, to add the app's SSH key to the server. Not stored. Leave it empty when the key is on the server already: Settings shows the key to copy.</p>
    <div class="row" style="margin-top:20px"><button class="b go" id="a-go">Connect and save</button></div>`;
  $("a-role").onchange = e => $("a-rel").hidden = e.target.value !== "forger";
  $("a-go").onclick = async () => {
    if ((await run("add_node", { host: $("a-host").value, port: $("a-port").value, user: $("a-user").value, role: $("a-role").value, relay: $("a-relay").value, password: $("a-pw").value }, true)) !== false) toast("Connecting...");
  };
}

// ---------------------------------------------------------------- setup
let formKey = "", typed = {}, formTimer = 0;
const input = (key, label, hint = "", attrs = "") => {
  const secret = key in S.setup.secrets || ["rootpw", "pw1", "pw2", "relaypw", "kpass"].includes(key);
  return `<label><span>${label}</span><input data-f="${key}" ${secret ? `type="password" autocomplete="off" placeholder="${S.setup.secrets[key] ? "kept, sealed by this phone" : ""}"` : `value="${esc(S.setup.form[key])}" autocapitalize="off" autocomplete="off" spellcheck="false"`} ${attrs}></label>${hint ? `<p class="hint">${hint}</p>` : ""}`;
};
const file = (key, label, hint) => {
  const v = S.setup.form[key];
  return `<label><span>${label}</span></label><div class="row"><button class="b" data-pick="${key}">${v ? esc(v.split("/").pop()) : "Choose a file"}</button>${v ? btn("Clear", "unpick", { field: key }) : ""}</div><p class="hint">${hint}</p>`;
};
function drawSetup() {
  const s = S.setup, f = s.form, forger = s.role === "forger";
  const key = [s.role, s.running, s.done, f.adminkey, f.f_ckey, f.f_nkey, s.relays.join()].join("|");
  if (key !== formKey) {
    formKey = key;
    put("s-form", s.running || s.done ? "" : `<h2>Your fresh VPS</h2>` + input("host", "VPS IP / host") +
      `<div class="two">${input("port", "SSH port", "", 'inputmode="numeric"')}${input("admin", "Admin login")}</div><p class="hint">root on most providers; ubuntu on AWS, Oracle and some others.</p>` +
      input("rootpw", "Admin password", "From your VPS provider. Used during setup only.") + file("adminkey", "Admin key file (optional)", "A provider's .pem or OpenSSH key.") +
      (forger ? `<h2>Relay and link</h2>` + (s.relays.length ? `<label><span>Relay this forger uses</span><select data-f="f_relay">${s.relays.map(r => `<option ${r === f.f_relay ? "selected" : ""}>${esc(r)}</option>`).join("")}</select></label>` :
        `<p class="brick">A forger needs a relay. Set up or add a relay first.</p>`) +
        `<label><span>Link</span><select data-f="link"><option value="wireguard" ${f.link === "wireguard" ? "selected" : ""}>Private WireGuard tunnel (recommended)</option><option value="public" ${f.link === "public" ? "selected" : ""}>Public addresses, no tunnel</option></select></label>` +
        input("relaypw", "Relay user's password (sudo)", "For the tunnel and its firewall rule on the relay. Not needed with public addresses.") +
        `<h2>Validator</h2>` + input("f_address", "Validator account address") + file("f_ckey", "Consensus key file", "&lt;name&gt;-consensus.key, saved by the Desktop Wallet at registration. Copied to the forger only.") +
        file("f_nkey", "Node key file (optional)", "&lt;name&gt;-node.key from the wallet. Copied to the relay, which then presents the registered node key.") +
        input("kpass", "Key file passphrase", "Saved on the forger as ~/heartwood-forger.pass (mode 600) for the service.") : "") +
      `<h2>New user for the node</h2>` + input("user", "Username") + input("pw1", "Password", "At least 8 characters. For sudo. Save it in your password manager.") + input("pw2", "Repeat password") +
      check("Key login only after setup<br><small class='m'>Turns off SSH password logins (safer). Export the settings afterwards, so that the key is not only on this phone.</small>", f.harden, 'data-f="harden"'));
    typed = {};
  }
  put("s-go", (s.note ? `<p style="margin-top:14px" class="${s.failed !== null && !s.running ? "warn" : s.done ? "ok" : ""}">${esc(s.note)}</p>` : "") + (s.done && s.node_id ? `<p class="s m" style="overflow-wrap:anywhere">Node ID ${esc(s.node_id)}</p>` : "") +
    `<div class="row" style="margin-top:16px">` + (s.running ? btn(s.stopping ? "Stopping..." : "Stop", "setup_stop", {}, "", s.stopping) :
      s.done ? (forger ? "" : btn("Save node key", "setup_save", { what: "node.key" }) + btn("Save passphrase", "setup_save", { what: "pass" })) + btn("Save setup report", "setup_save", { what: "report" }) + btn("Open the node", "setup_node", {}, "go")
        : `<button class="b go" data-start>${s.failed ? `Continue with step ${s.failed + 1}` : "Start setup"}</button>` + (s.failed !== null || f.host ? btn("Forget and start over", "setup_forget", {}) : "")) + "</div>");
  put("s-steps", `<h2>Steps</h2><ul class="list">` + s.steps.map(([t, st]) => {
    const [m, c] = { ok: ["✓", "ok"], run: ["•", "slot"], fail: ["!", "brick"], todo: ["", "mute"] }[st] ?? ["", "mute"];
    return `<li><span class="mark ${c}">${m}</span><span class="${st === "todo" ? "mute" : st === "fail" ? "brick" : ""}" ${st === "run" ? 'style="font-weight:700"' : ""}>${esc(t)}</span></li>`;
  }).join("") + "</ul>");
}
$("s-form").addEventListener("input", e => {
  const k = e.target.dataset.f;
  if (!k) return;
  typed[k] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  clearTimeout(formTimer);
  formTimer = setTimeout(sendForm, 700);
});
const sendForm = () => { clearTimeout(formTimer); const f = typed; typed = {}; return Object.keys(f).length ? ask("setup_form", { fields: f }) : null; };
async function openSetup(role) {
  await ask("setup_open", { role });
  formKey = "";
  go("setup");
}

// ---------------------------------------------------------------- validator
let vKey = "", vView = 0;
function drawValidator() {
  const v = S.validator;
  const key = v.relays.join() + v.node;
  if (key !== vKey) {
    vKey = key;
    put("v-form", `<label><span>Relay node</span><select data-v="node">${v.relays.map(r => `<option ${r === v.node ? "selected" : ""}>${esc(r)}</option>`).join("") || "<option value=''>Add a relay first</option>"}</select></label>
      <label><span>Validator account address</span><input data-v="address" value="${esc(v.form.address)}" autocapitalize="off" autocomplete="off" spellcheck="false"></label><p class="hint">tice1... from the Desktop Wallet. The account key stays in the wallet, never on a server.</p>
      <div class="two"><label><span>P2P port</span><input data-v="p2p" inputmode="numeric" value="${esc(v.form.p2p || "17668")}"></label><label><span>Validator name (optional)</span><input data-v="name" value="${esc(v.form.name)}" autocapitalize="off" autocomplete="off" spellcheck="false"></label></div>`);
    put("v-text", `<h2>Texts to copy</h2><select id="v-view">${v.views.map((t, i) => `<option value="${i}">${esc(t)}</option>`).join("")}</select><div class="box"><pre id="v-pre"></pre></div><div class="row"><button class="b" data-copy="v-pre">Copy</button></div>`);
    $("v-view").value = vView;
    $("v-view").onchange = e => { vView = +e.target.value; vText(); };
    vText();
  }
  put("v-watch", check("Watch this validator (seat, rank, status, forger)", v.watch, 'data-v="watch"') + `<p class="hint">${esc(v.line)}</p>`);
  put("v-acts", busyLine() + `<div class="row" style="margin-top:14px">` + btn("Check sync proof", "v_proof", {}, "go", !!S.busy) + btn("Validator status", "v_status", {}, "", !!S.busy) + btn("Doctor (onboarding)", "v_doctor", {}, "", !!S.busy) + "</div>");
  put("v-steps", `<h2>Next steps</h2>` + v.steps.map(([k, t, on]) => check(esc(t), on, `data-v="step_${k}"`)).join("") +
    `<h2>Links</h2><div class="row">${v.links.map(t => btn(t, "v_link", { text: t })).join("")}</div><p class="s m" style="margin-top:14px">${esc(v.clock)}</p>`);
}
async function vText() { const t = await ask("v_text", { view: S.validator.views[vView] }); if ($("v-pre")) $("v-pre").textContent = t.text ?? t.error; }

// ---------------------------------------------------------------- settings
function drawSettings() {
  const s = S.settings, a = s.alerts;
  put("settings", `<h2>Alerts</h2>` + check("Check watched nodes in the background", a.enabled, 'data-a="enabled"') +
    `<label style="margin-top:4px"><span>Every</span><select data-a="interval">${[5, 10, 15, 30, 60].map(m => `<option value="${m}" ${m === a.interval ? "selected" : ""}>${m} minutes</option>`).join("")}</select></label>
    <p class="hint">Always reported: a node stops, a server cannot be reached, wrong chain, no peers, and when it recovers. While the phone sleeps, Android can delay a check by about 10 minutes.</p>` +
    check(`Also when the relay falls behind (more than ${s.behind_blocks} blocks)`, a.behind, 'data-a="behind"') + check(`Also when the disk is ${a.disk_pct}% full`, a.disk, 'data-a="disk"') +
    check("Also when a new heartwood release is out", a.release, 'data-a="release"') +
    (s.nodes.length ? `<h2>Watched nodes</h2>` + s.nodes.map(([n, r, on]) => check(`${r === "relay" ? "Relay" : "Forger"} <span class="m">${esc(n)}</span>`, on, `data-wn="${esc(n)}"`)).join("") : "") +
    (s.more.length ? `<h2>Tracked validators</h2><p class="m s">Besides those of your forgers.</p>` + s.more.map(([a, n]) => `<div class="row" style="margin-top:8px">${btn(`Stop tracking ${n.length > 30 ? n.slice(0, 12) + "..." : n}`, "untrack", { address: a })}</div>`).join("") : "") +
    `<h2>Slot countdown</h2>` + check("Show the time to my slot in a lasting notification<br><small class='m'>Reads the round about every 8 seconds, so it uses more battery and data.</small>", s.countdown, 'data-a="countdown"') +
    `<div class="row" style="margin-top:8px"><button class="b" data-native="battery">Battery settings</button><button class="b" data-native="notifications">Notification settings</button></div>
    <p class="hint">Some phones stop background apps to save battery. Allow this app to run without limits there, or alerts can be late.</p>
    <h2>Move settings between this phone and the Windows tool</h2><p class="m s">One encrypted file with your nodes, SSH keys, validator page and alert rules.</p>
    <div class="row" style="margin-top:10px">${btn("Export settings", "export", { keys: true }, "go")}<button class="b" data-pick="settings">Import settings</button>${btn("Export without SSH keys", "export", { keys: false })}</div>
    <h2>SSH key of this app</h2>` + (s.key ? `<div class="box"><pre id="pub">${esc(s.key)}</pre></div><div class="row"><button class="b" data-copy="pub">Copy public key</button></div>` : `<p class="m s">Made at the first login or setup.</p><div class="row" style="margin-top:8px">${btn("Make the key now", "make_key")}</div>`) +
    `<h2>Theme</h2><div class="seg" style="margin-top:4px">${["system", "light", "dark"].map(t => `<button class="b" data-theme-to="${t}" aria-pressed="${t === s.theme}">${t[0].toUpperCase() + t.slice(1)}</button>`).join("")}</div>
    <h2>Version ${esc(S.version)}</h2><p class="m s">${esc(S.update_text)}</p><div class="row" style="margin-top:8px">${S.update ? btn(`Update to ${S.update}`, "update", {}, "go") : btn("Check for updates", "update_check")}<button class="b" data-news>What's new</button></div>
    <div style="margin-top:14px">${[["Slotwatch in the browser", "https://zuizzi.github.io/iceroot-node-guide/dashboard/"], ["Official testnet node guide", "https://docs.iceroot.com/network/run-a-testnet-node/"], ["Web guide", "https://zuizzi.github.io/iceroot-node-guide/"]].map(([t, u]) => `<button class="link" style="display:block" data-url="${u}">${t}</button>`).join("")}</div>
    <p class="s m" style="margin-top:12px">Unofficial community tool by Zuizzi, not affiliated with or endorsed by IceRoot. Use at your own risk.</p>`);
}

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
  put("keys", ""); put("keys", KEYS.map(([k], i) => `<button data-key="${i}">${k}</button>`).join(""));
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
/** c: {title, text, ok, cancel, fields, call, args, danger, other}. id: a question of a running task. */
function dialog(c, id) {
  const d = $("ask");
  d.innerHTML = `<h2>${esc(c.title)}</h2><p>${esc(c.text)}</p>${(c.fields ?? []).map(f => `<label><span>${esc(f.label)}</span>${f.options ? `<select data-k="${f.key}">${f.options.map(([k, t]) => `<option value="${esc(k)}" ${k === f.value ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>` :
    `<input data-k="${f.key}" type="${f.kind === "secret" ? "password" : "text"}" value="${esc(f.value)}" autocomplete="off" autocapitalize="off" spellcheck="false">`}</label>`).join("")}
    <p class="err" hidden></p><div class="row">${c.cancel === "" ? "" : `<button class="b" data-no>${esc(c.cancel ?? "Cancel")}</button>`}${c.other ? `<button class="b" data-other>${esc(c.other.label)}</button>` : ""}<button class="b ${c.danger ? "bad" : "go"}" ${c.cancel === "" ? "data-no" : ""} data-yes>${esc(c.ok)}</button></div>`;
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
    if (e.target.matches("[data-yes]")) end(true); else if (e.target.matches("[data-other]")) end(true, c.other.args); else if (e.target.matches("[data-no]")) end(false);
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
  if (r.go === "node") openNode(r.name); else if (r.go) { formKey = ""; go(r.go); }
  if (r.reload) formKey = "";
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
window.picked = (field, path, name) => ask("picked", { field, path, name }).then(r => { formKey = ""; handle(r); });
window.said = toast;

// ---------------------------------------------------------------- touches
document.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b || $("ask").contains(b)) return;
  const d = b.dataset;
  if (d.back !== undefined) window.back();
  else if (d.go) { if (d.go === "add") drawAdd(); go(d.go); }
  else if (d.open) openNode(d.open);
  else if (d.watch) go("slotwatch", true, d.watch);
  else if (d.setup) openSetup(d.setup);
  else if (d.start !== undefined) { clearTimeout(formTimer); const f = typed; typed = {}; run("setup_start", { fields: f }); }
  else if (d.call) run(d.call, JSON.parse(d.args));
  else if (d.pick) { await sendForm(); native("pick", d.pick); }
  else if (d.days) { days = +d.days; loadHistory(); }
  else if (d.term !== undefined) openTerm();
  else if (d.key) {
    const v = KEYS[d.key][1];
    if (v === null) ctrl(!term.ctrl); else if (v === "paste") native("paste"); else send(v);
    term.x.focus();
  }
  else if (d.copy) { native("copy", $(d.copy).textContent); toast("Copied"); }
  else if (d.url) native("open", d.url);
  else if (d.native) native(d.native);
  else if (d.themeTo) run("option", { key: "theme", value: d.themeTo });
  else if (d.news !== undefined) { const t = await ask("changelog"); put("t-text", esc(t.text)); go("text"); }
});

document.addEventListener("change", e => {
  const t = e.target, d = t.dataset, v = t.type === "checkbox" ? t.checked : t.value;
  if (d.set) run(d.set, { on: v });
  else if (d.opt) run("option", { key: d.opt, value: v });
  else if (d.a) run("alerts", { [d.a]: v });
  else if (d.wn) run("watch_named", { name: d.wn, on: v });
  else if (d.v) run("v_set", { key: d.v, value: v }).then(vText);
});
screen = "";
go("home");
