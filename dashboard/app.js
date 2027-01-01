'use strict';
/* Slotwatch: reads the public IceRoot testnet API and draws the round as it is forged.
   Routes: heartwood-core docs/spec/api.md (relay) and docs/spec/indexer.md (indexer).
   To put a cache or proxy in front of the API, change the two addresses in CONFIG. */
const CONFIG = {
  relay: 'https://api-testnet.iceroot.com/api',
  indexer: 'https://api-testnet.iceroot.com/indexer/api',
  network: { blockchain: 'iceroot', network: 'testnet' },
  epochMs: Date.UTC(2026, 11, 11, 18), // replaced by /network/configuration
  slotMs: 8000,
  seats: 53,
  rings: 7, // the current round and six before it
};
const UNIT = CONFIG.network.network === 'testnet' ? 'tROOT' : 'ROOT'; // the API says ROOT on both
const PARAMS = new URLSearchParams(location.search);
const DEMO = PARAMS.has('demo');
const APP = PARAMS.has('app'); // a screen of the Android app (android/README.md)
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)');
// more.js adds its panels here: each list holds functions called when that thing happens.
const HOOKS = { ready: [], block: [], missed: [], round: [], tick: [], view: [] };
const tell = (what, ...args) => HOOKS[what].forEach(fn => { try { fn(...args); } catch (e) { console.error(e); } });
const $ = id => document.getElementById(id);
// The release a delegate's forger reports. While a network upgrade is announced, forgers since 0.2.1 sign it into
// the version ("0.3.0+at.36000.3.r.testnet.1" is v0.3.0-testnet.1), and an older relay hands that text on as it is.
function versionOf(v) {
  const a = v.attestation || {};
  if (a.release) return a.release;
  const m = /^([^+]+)\+at\.[1-9]\d*\.[1-9]\d*(?:(\.r)(?:\.(.+))?)?$/.exec(a.software_version || '');
  if (!m) return a.software_version || null;
  return m[2] ? `v${m[1]}${m[3] ? '-' + m[3] : ''}` : m[1];
}
const fmt = n => Number(n).toLocaleString('en-US');
const sleep = ms => new Promise(r => setTimeout(r, ms));

const S = {
  offset: 0,            // server time minus this computer's time
  roundShift: 0,        // corrects our round number if the API counts differently
  tip: null,            // newest block we hold
  final: 0,
  finalShown: 0,
  level: 'ok',
  bySlot: new Map(),    // slot -> block
  byHeight: new Map(),  // height -> block
  missedBy: new Map(),  // slot -> validator address
  orders: new Map(),    // round -> addresses in forging order
  firstSlot: Infinity,  // oldest slot of the unbroken history we hold
  vals: new Map(),      // address -> validator
  pool: null,
  filter: 'seated',
  query: '',
  sort: 'rank',
  sortDir: 1,           // 1 ascending, -1 descending
  watchHidden: false,   // keep following while the tab is in the background (alerts are on)
  reward: null,         // block reward by seated rank tier
  month: new Map(),     // address -> 30-day record from the indexer
  tracked: new Set(readStore('slotwatch.tracked', [])),
  paused: false,        // the app shows another screen
};

function readStore(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
}
function writeStore(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode: nothing is kept */ }
}

/* ---------- API ---------- */
class ApiError extends Error {
  constructor(status, body) {
    super(body?.message || `HTTP ${status}`);
    this.status = status;
    this.retryAfter = body?.details?.retry_after_seconds;
  }
}
async function http(base, path, body) {
  const res = await fetch(base + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(15000),
  });
  const json = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, json);
  return json;
}
let transport = http;
const ask = (base, path, body = {}) => transport(base, path, { network_identifier: CONFIG.network, ...body });
const relay = (path, body) => ask(CONFIG.relay, path, body);
// The indexer allows one large search per visitor at a time, so its requests go one after another.
let indexerQueue = Promise.resolve();
const indexer = (path, body) => {
  const mine = indexerQueue.then(() => ask(CONFIG.indexer, path, body));
  indexerQueue = mine.catch(() => {});
  return mine;
};
// The indexer answers 503 when its few search places are taken, so wait a little and ask again.
async function patient(fn, tries = 4) {
  for (let i = 0; ; i++) {
    try { return await fn(); } catch (e) {
      if (i + 1 >= tries || (e.status && e.status !== 503 && e.status !== 429)) throw e;
      await sleep((e.retryAfter ? e.retryAfter * 1000 : 1500 * (i + 1)) + Math.random() * 800);
    }
  }
}

/* ---------- Slots and rounds ---------- */
const now = () => Date.now() + S.offset;
const slotAt = ms => Math.floor((ms - CONFIG.epochMs) / CONFIG.slotMs);
const slotStart = slot => CONFIG.epochMs + slot * CONFIG.slotMs;
const roundOf = slot => 1 + Math.floor(slot / CONFIG.seats) + S.roundShift;
const firstSlotOf = round => (round - 1 - S.roundShift) * CONFIG.seats;
const placeOf = slot => ((slot % CONFIG.seats) + CONFIG.seats) % CONFIG.seats;
const nameOf = addr => S.vals.get(addr)?.name || (addr ? addr.slice(0, 9) + '…' + addr.slice(-4) : '');

// Who was due in a slot, if we know.
function dueIn(slot) {
  return S.bySlot.get(slot)?.producer || S.missedBy.get(slot) || S.orders.get(roundOf(slot))?.[placeOf(slot)] || null;
}
// made | missed | forging | late | todo | unknown
function stateOf(slot, nowSlot) {
  if (S.bySlot.has(slot)) return 'made';
  if (S.tip && slot < S.tip.slot) return slot >= S.firstSlot ? 'missed' : 'unknown';
  if (slot === nowSlot) return 'forging';
  return slot < nowSlot ? 'late' : 'todo';
}

/* ---------- Chain data ---------- */
function addBlock(raw) {
  const height = raw.block_identifier.index;
  const b = {
    height, hash: raw.block_identifier.hash, ts: raw.timestamp, slot: slotAt(raw.timestamp),
    producer: raw.producer ?? raw.metadata.producer,
    txs: raw.number_of_transactions ?? raw.metadata.number_of_transactions,
  };
  const old = S.byHeight.get(height);
  if (old) S.bySlot.delete(old.slot);
  S.byHeight.set(height, b);
  S.bySlot.set(b.slot, b);
  if (!S.tip || height >= S.tip.height) S.tip = b;
  return b;
}
function dropFrom(height) {
  for (const [h, b] of S.byHeight) if (h >= height) { S.byHeight.delete(h); S.bySlot.delete(b.slot); }
  S.tip = null;
  for (const b of S.byHeight.values()) if (!S.tip || b.height > S.tip.height) S.tip = b;
}
function measureHistory() {
  if (!S.tip) return;
  let h = S.tip.height;
  while (S.byHeight.has(h - 1)) h--;
  S.firstSlot = S.byHeight.get(h).slot;
}
function prune() {
  const oldest = firstSlotOf(roundOf(S.tip.slot) - CONFIG.rings);
  for (const [h, b] of S.byHeight) if (b.slot < oldest) { S.byHeight.delete(h); S.bySlot.delete(b.slot); }
  for (const slot of S.missedBy.keys()) if (slot < oldest) S.missedBy.delete(slot);
  for (const r of S.orders.keys()) if (firstSlotOf(r) < oldest) S.orders.delete(r);
}
function saveHistory() {
  if (DEMO) return;
  writeStore('slotwatch.blocks', { epoch: CONFIG.epochMs, blocks: [...S.byHeight.values()], orders: [...S.orders] });
}
function loadSaved() {
  if (DEMO) return;
  const saved = readStore('slotwatch.blocks', null);
  if (saved?.epoch !== CONFIG.epochMs || !Array.isArray(saved.blocks)) return;
  // Only final blocks can be trusted to still be on the chain.
  for (const b of saved.blocks) if (b.height <= S.final) { S.byHeight.set(b.height, b); S.bySlot.set(b.slot, b); }
  for (const [r, o] of saved.orders || []) S.orders.set(r, o);
}

async function loadHistory(tip) {
  const oldest = firstSlotOf(roundOf(tip.slot) - CONFIG.rings + 1);
  let max = tip.height;
  while (max > 1) {
    while (S.byHeight.has(max)) max--;
    if (max < 1) break;
    const above = S.byHeight.get(max + 1);
    if (above && above.slot <= oldest) break;
    const page = await patient(() => indexer('/search/blocks', { max_block: max, limit: 100 }));
    if (!page.blocks.length) break;
    page.blocks.forEach(addBlock);
    max = page.blocks[page.blocks.length - 1].block_identifier.index - 1;
    measureHistory();
    refresh();
  }
  measureHistory();
}
async function loadMissed() {
  const min = slotStart(firstSlotOf(roundOf(S.tip.slot) - CONFIG.rings + 1));
  for (let offset = 0; offset !== undefined && offset < 500;) {
    const page = await patient(() => indexer('/search/missed-slots', { min_time_ms: min, limit: 100, offset }));
    for (const m of page.missed_slots) S.missedBy.set(slotAt(m.time_ms), m.validator.address);
    offset = page.next_offset;
  }
}
async function loadRound() {
  const r = await relay('/round/validators');
  const order = [];
  for (const v of r.validators) order[v.forging_position] = v.address;
  const isNew = !S.orders.has(r.round);
  S.orders.set(r.round, order);
  S.seated = new Set(order);
  for (const v of r.validators) {
    const known = S.vals.get(v.address) || { address: v.address, status: 'active', ranking: {} };
    S.vals.set(v.address, { ...known, name: v.name, seatRank: v.rank });
  }
  return isNew ? r.round : 0;
}
async function loadValidators() {
  const seen = new Map();
  for (let offset = 0; offset !== undefined;) {
    const page = await patient(() => relay('/validator/list', { limit: 100, offset }));
    for (const v of page.validators) seen.set(v.address, v);
    offset = page.next_offset;
  }
  S.vals = seen;
}
// Fill the activity list with what happened just before the page opened.
async function loadActivity() {
  const from = S.tip.slot - 24;
  for (let s = from; s < S.tip.slot; s++) {
    if (stateOf(s, S.tip.slot) === 'missed') feedMiss(s);
  }
  const recent = [...S.byHeight.values()].filter(b => b.height < S.tip.height).sort((a, b) => b.height - a.height);
  const busy = recent.filter(b => b.txs).slice(0, 8);
  for (const b of recent) if (b.slot >= from && !b.txs) feed('', b.ts, `${nameOf(b.producer)} made block ${fmt(b.height)}`, `b${b.height}`);
  for (const b of busy) feedBlock((await relay('/block', { block_identifier: { index: b.height } })).block);
}
async function loadChange(round) {
  const e = await relay('/finality/election', { limit: 1 });
  if (e.enforced && e.round === round && e.change) {
    feed('key', slotStart(firstSlotOf(round)), `Seat change coming: ${nameOf(e.change.entering)} replaces ${nameOf(e.change.leaving)}`);
  }
}
async function loadVitals() {
  const [status, stall, pool] = await Promise.all([
    relay('/network/status'), relay('/finality/stall').catch(() => null), relay('/mempool', { limit: 1 }).catch(() => null),
  ]);
  if (stall?.level && stall.level !== S.level) {
    if (stall.level !== 'ok') feed('miss', now(), `Finality ${stall.level}: ${stall.rounds_since_progress} rounds without progress`);
    else feed('key', now(), 'Finality is moving again');
    S.level = stall.level;
  }
  if (pool) S.pool = pool.total_count;
  setFinal(status.metadata.finalized_height);
  return status;
}
function setFinal(height) {
  if (!Number.isFinite(height) || height <= S.final) return;
  S.finalShown = S.final || height;
  S.final = height;
  FX.freezeAt = performance.now();
}

/* ---------- Feed ---------- */
const clock = ms => new Date(ms).toLocaleTimeString('en-GB');
function feed(kind, ms, text, key) {
  if (key && [...$('feed').children].some(x => x.dataset.key === key)) return false;
  const li = document.createElement('li');
  const t = document.createElement('time');
  const s = document.createElement('span');
  li.className = 'in';
  li.dataset.ms = ms;
  if (key) li.dataset.key = key;
  t.textContent = clock(ms);
  s.className = kind;
  s.textContent = text;
  li.append(t, s);
  const list = $('feed');
  const older = [...list.children].find(x => Number(x.dataset.ms) <= ms);
  list.insertBefore(li, older || null);
  while (list.children.length > 60) list.lastChild.remove();
  return true;
}
const TX = {
  TRANSFER: 'sent a transfer', BURN: 'burned tokens', VOTE: 'voted', VALIDATOR_REGISTRATION: 'registered a validator',
  VALIDATOR_REGISTER: 'registered a validator', VALIDATOR_RESIGN: 'changed a validator resignation', VALIDATOR_UPDATE: 'updated validator keys',
  SHARE_DECLARE: 'declared reward sharing', NAME_REGISTER: 'registered a name', ASSET_CREATE: 'created an asset', SWAP: 'made a swap',
  EVIDENCE: 'reported double signing',
};
function feedMiss(slot) {
  const who = dueIn(slot);
  feed('miss', slotStart(slot), who ? `${nameOf(who)} missed a slot` : 'A slot was missed', `s${slot}`);
}
function feedBlock(raw) {
  const txs = raw.transactions.filter(t => t.metadata?.kind !== 'block');
  const height = raw.block_identifier.index;
  const isNew = feed('', raw.timestamp, `${nameOf(raw.metadata.producer)} made block ${fmt(height)}${txs.length ? ` with ${txs.length} transaction${txs.length > 1 ? 's' : ''}` : ''}`, `b${height}`);
  if (!isNew) return;
  for (const t of txs.slice(0, 6)) {
    const m = t.metadata || {};
    const what = TX[m.type_name] || `sent a transaction (${String(m.type_name || 'unknown type').toLowerCase().replaceAll('_', ' ')})`;
    feed(m.type_name === 'EVIDENCE' ? 'miss' : 'key', raw.timestamp, `${nameOf(m.sender)} ${what}`);
  }
}

/* ---------- Following the tip ---------- */
async function takeTip() {
  const { block } = await relay('/block', { block_identifier: {} });
  const height = block.block_identifier.index;
  if (S.tip && height === S.tip.height && block.block_identifier.hash === S.tip.hash) return false;
  if (S.tip && height > S.tip.height + 40) { // the tab slept: rebuild instead of walking
    addBlock(block);
    await loadHistory(S.tip);
    loadMissed().then(refresh, () => {});
    return true;
  }
  const chain = [block];
  // Walk back until the new blocks join the ones we hold; this also covers a reorganisation.
  while (S.tip && chain.length < 60) {
    const first = chain[chain.length - 1];
    const parent = first.parent_block_identifier;
    const held = S.byHeight.get(parent.index);
    if (parent.index < 2 || held?.hash === parent.hash) break;
    chain.push((await relay('/block', { block_identifier: { index: parent.index } })).block);
  }
  const lowest = chain[chain.length - 1].block_identifier.index;
  if (S.tip && lowest <= S.tip.height) dropFrom(lowest);
  for (const raw of chain.reverse()) {
    const before = S.tip;
    const b = addBlock(raw);
    if (before) {
      for (let s = Math.max(before.slot + 1, b.slot - 60); s < b.slot; s++) {
        feedMiss(s);
        tell('missed', s, dueIn(s));
      }
    }
    FX.land(b);
    feedBlock(raw);
    tell('block', b, raw);
  }
  syncClock();
  return true;
}
// Slots run on the network's clock. If this computer's clock is off, new blocks show it.
const delays = [];
function syncClock() {
  delays.push(Date.now() - S.tip.ts);
  if (delays.length > 6) delays.shift();
  const least = Math.min(...delays);
  if (least < 0) S.offset = 600 - least;
  else if (delays.length >= 4 && least > CONFIG.slotMs + 2000) S.offset = 1500 - least;
  else if (least < CONFIG.slotMs) S.offset = 0;
}

function conn(state, text) {
  $('conn').dataset.state = state;
  $('conn').lastElementChild.textContent = text;
}
function notice(text) {
  $('notice').hidden = !text;
  $('notice').textContent = text || '';
}

async function boot() {
  const [config, status] = await Promise.all([relay('/network/configuration'), relay('/network/status')]);
  if (config.epoch_unix) CONFIG.epochMs = config.epoch_unix * (config.epoch_unix > 1e11 ? 1 : 1000);
  if (config.milestone?.blockTime) CONFIG.slotMs = config.milestone.blockTime * 1000;
  const tiers = config.milestone?.['reward.tiers'];
  if (tiers) {
    const given = (config.milestone.donations || []).reduce((sum, d) => sum + d.basisPoints, 0);
    S.reward = tiers.map(t => root(t) * (1 - given / 10000));
  }
  CONFIG.seats = status.metadata.seats || CONFIG.seats;
  S.roundShift = status.metadata.round - roundOf(slotAt(status.current_block_timestamp));
  setFinal(status.metadata.finalized_height);
  await loadValidators();
  await loadRound();
  loadSaved();
  S.tip = null;
  await takeTip();
  measureHistory();
  refresh();
  keepHistory();
  await loadVitals();
  tell('ready');
}

// Loads the earlier rounds, and comes back later when the indexer is too busy.
async function keepHistory() {
  for (let i = 0; ; i++) {
    try {
      await loadHistory(S.tip);
      refresh();
      await loadMissed();
      refresh();
      saveHistory();
      if (!DEMO) notice('');
      await loadActivity().catch(() => {});
      return;
    } catch {
      if (i === 1) notice('The history service is busy, so earlier rounds are still missing. The current round is live, and the rest will fill in.');
      await sleep(15000 + 10000 * Math.min(i, 5));
    }
  }
}

async function follow() {
  let failures = 0;
  for (;;) {
    if (S.paused || (document.hidden && !S.watchHidden)) { await sleep(1000); continue; }
    try {
      const got = await takeTip();
      if (got) {
        const round = roundOf(S.tip.slot);
        if (!S.orders.has(round)) {
          const before = S.seated;
          await loadRound();
          tell('round', round, before);
          feed('key', slotStart(firstSlotOf(round)), `Round ${fmt(round)} started`);
          loadChange(round).catch(() => {});
          loadValidators().then(loadRound).then(refresh).catch(() => {});
          prune();
          saveHistory();
        }
        measureHistory();
        await loadVitals();
      }
      failures = 0;
      const quiet = now() - S.tip.ts;
      if (DEMO) conn('demo', 'Simulated data');
      else if (quiet > 60000) conn('late', `No new block for ${Math.round(quiet / 1000)} s`);
      else conn('live', 'Live');
      refresh();
      // Ask just after the next slot opens; if a block is overdue, look again every two seconds.
      const due = slotStart(slotAt(now())) + 1300;
      const wait = S.tip.slot >= slotAt(now()) ? due + CONFIG.slotMs - now() : 2000;
      await sleep(Math.max(700, wait) + Math.random() * 300);
    } catch (e) {
      failures++;
      if (failures > 1) conn('down', e.status === 429 ? 'Too many requests, waiting' : 'Lost the API, retrying');
      await sleep(e.retryAfter ? e.retryAfter * 1000 : Math.min(60000, 2000 * 2 ** failures));
    }
  }
}

/* ---------- The core: rings of slots ---------- */
const cv = $('cv');
const g = cv.getContext('2d');
const DARK = { deep: '#062536', line: '#1f4c63', made: '#3b9cc6', final: '#dff3fa', forge: '#ffb633', forging: '#5a4a26', miss: '#ff7a66', ink: '#eaf6fa', mute: '#9dbccb', todo: '#123f56', unknown: '#0a2d40', flash: '#ffffff' };
const LIGHT = { deep: '#e8f3f7', line: '#c3dae4', made: '#3b8fb7', final: '#0b4966', forge: '#e08a00', forging: '#f0d9ae', miss: '#c9412a', ink: '#062536', mute: '#456474', todo: '#cfe3ec', unknown: '#dceaf0', flash: '#062536' };
const COLOR = { ...DARK };
let geo = null;
const FX = {
  landed: new Map(), sparks: [], freezeAt: -1e9, round: null, turnAt: -1e9, hover: null,
  land(b) {
    const t = performance.now();
    this.landed.set(b.slot, t);
    for (const [slot, at] of this.landed) if (t - at > 4000) this.landed.delete(slot);
    if (REDUCED.matches) return;
    // One spark for the block and one for each transaction, falling into the core.
    for (let i = 0; i < Math.min(24, 1 + b.txs); i++) {
      this.sparks.push({ place: placeOf(b.slot), at: t + i * 70, life: 1100 + Math.random() * 500, swing: (Math.random() - .5) * .7, tx: i > 0 });
    }
  },
};
function resize() {
  const w = $('core').clientWidth;
  if (!w) return; // another view is open
  const dpr = Math.min(2, devicePixelRatio || 1);
  cv.width = cv.height = Math.round(w * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const names = w >= 620;
  const outer = w / 2 - (names ? w * .118 : 14);
  const band = outer * .1;
  const hub = outer * (names ? .4 : .44);
  geo = { w, c: w / 2, names, outer, band, gap: outer * .022, step: (outer - band - outer * .022 - hub) / (CONFIG.rings - 1), hub };
}
// Outer and inner edge of a ring; depth 0 is the current round, and depth moves smoothly at a round change.
function ringAt(depth) {
  const { outer, band, gap, step } = geo;
  const first = [outer, outer - band];
  if (depth <= 0) return [outer - depth * band, outer - band - depth * band];
  const inner = d => { const top = outer - band - gap - (d - 1) * step; return [top, top - step + 2]; };
  if (depth >= 1) return inner(depth);
  const one = inner(1);
  return [first[0] + (one[0] - first[0]) * depth, first[1] + (one[1] - first[1]) * depth];
}
const TAU = Math.PI * 2;
const angle = place => -Math.PI / 2 + place / CONFIG.seats * TAU;
function wedge(place, r1, r0, part = 1) {
  const pad = 1 / ((r1 + r0) / 2);
  const a = angle(place) + pad;
  const b = a + (TAU / CONFIG.seats - pad * 2) * part;
  g.beginPath();
  g.arc(geo.c, geo.c, r1, a, b);
  g.arc(geo.c, geo.c, r0, b, a, true);
  g.closePath();
}
function mix(a, b, t) {
  const p = c => [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16));
  const [x, y] = [p(a), p(b)];
  return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * t)).join(',')})`;
}
const ease = t => t < 0 ? 0 : t > 1 ? 1 : 1 - (1 - t) ** 3;

function draw(t) {
  if (!geo) return;
  const { w, c, names, outer } = geo;
  g.clearRect(0, 0, w, w);
  const replayed = FX.replay?.(t);
  const ms = replayed ? replayed.ms : now();
  const nowSlot = slotAt(ms);
  const round = roundOf(nowSlot);
  const seen = slot => !replayed ? stateOf(slot, nowSlot) : slot > nowSlot ? 'todo' : slot === nowSlot ? 'forging' : stateOf(slot, nowSlot);
  if (FX.round !== round) {
    if (FX.round !== null && !REDUCED.matches) FX.turnAt = t;
    FX.round = round;
  }
  const turn = ease((t - FX.turnAt) / 1600);
  const freeze = REDUCED.matches ? 1 : ease((t - FX.freezeAt) / 1400);

  for (let back = CONFIG.rings - (turn < 1 ? 0 : 1); back >= 0; back--) {
    const depth = back - (1 - turn);
    const [r1, r0] = ringAt(depth);
    g.globalAlpha = back === 0 ? turn : back === CONFIG.rings ? 1 - turn : 1;
    const base = firstSlotOf(round - back);
    for (let p = 0; p < CONFIG.seats; p++) {
      const slot = base + p;
      const st = seen(slot);
      const who = back === 0 || S.tracked.size ? dueIn(slot) : null;
      if (st === 'made') {
        const b = S.bySlot.get(slot);
        const isFinal = b.height <= S.final;
        const k = isFinal ? (b.height > S.finalShown ? freeze : 1) : 0;
        const landed = FX.landed.has(slot) ? 1 - ease((t - FX.landed.get(slot)) / 1500) : 0;
        wedge(p, r1 + landed * 7, r0);
        g.fillStyle = landed > 0 ? mix(COLOR.made, COLOR.flash, landed) : mix(COLOR.made, COLOR.final, k);
        g.fill();
      } else if (st === 'missed' || st === 'late') {
        wedge(p, r1 - 1, r0 + 1);
        g.strokeStyle = st === 'missed' ? COLOR.miss : COLOR.forge;
        g.lineWidth = 1.4;
        g.stroke();
        if (st === 'missed') { // a crack across the cell, so it does not rely on colour
          const a = angle(p) + .018;
          const b = angle(p + 1) - .018;
          g.beginPath();
          g.moveTo(c + Math.cos(a) * (r1 - 2), c + Math.sin(a) * (r1 - 2));
          g.lineTo(c + Math.cos(b) * (r0 + 2), c + Math.sin(b) * (r0 + 2));
          g.stroke();
        }
      } else if (st === 'forging') {
        wedge(p, r1, r0);
        g.fillStyle = COLOR.forging;
        g.fill();
        wedge(p, r1 + 5, r0, Math.min(1, (ms - slotStart(slot)) / CONFIG.slotMs));
        g.fillStyle = COLOR.forge;
        g.fill();
      } else {
        wedge(p, r1, r0);
        g.fillStyle = st === 'todo' ? COLOR.todo : COLOR.unknown;
        g.fill();
      }
      if (who && S.tracked.has(who)) {
        const a = angle(p + .5);
        const r = (r1 + r0) / 2;
        g.beginPath();
        g.arc(c + Math.cos(a) * r, c + Math.sin(a) * r, Math.min(4, (r1 - r0) / 5), 0, TAU);
        g.fillStyle = st === 'made' ? COLOR.deep : COLOR.ink;
        g.fill();
      }
      if (FX.hover === slot) {
        wedge(p, r1 + 2, r0 - 2);
        g.strokeStyle = COLOR.ink;
        g.lineWidth = 2;
        g.stroke();
      }
    }
  }
  g.globalAlpha = 1;

  // The beam from the hub to the seat that is due now.
  const here = placeOf(nowSlot);
  const [, inner] = ringAt(0);
  const beam = g.createRadialGradient(c, c, geo.hub * .9, c, c, inner);
  beam.addColorStop(0, 'rgba(255,182,51,0)');
  beam.addColorStop(1, 'rgba(255,182,51,.34)');
  g.beginPath();
  g.arc(c, c, inner - 1, angle(here), angle(here + 1));
  g.arc(c, c, geo.hub * .9, angle(here + 1), angle(here), true);
  g.fillStyle = beam;
  g.fill();

  if (names) {
    g.textBaseline = 'middle';
    const size = Math.min(14, Math.max(12, w * .0155));
    for (let p = 0; p < CONFIG.seats; p++) {
      const slot = firstSlotOf(round) + p;
      const who = dueIn(slot);
      if (!who) continue;
      const st = seen(slot);
      const a = angle(p + .5);
      const flip = Math.cos(a) < 0;
      g.save();
      g.translate(c + Math.cos(a) * (outer + 11), c + Math.sin(a) * (outer + 11));
      g.rotate(flip ? a + Math.PI : a);
      g.textAlign = flip ? 'right' : 'left';
      g.font = `${st === 'forging' || S.tracked.has(who) ? 700 : 500} ${size}px Saira, sans-serif`;
      if ('fontStretch' in g) g.fontStretch = 'semi-condensed';
      g.fillStyle = st === 'forging' || st === 'late' ? COLOR.forge : st === 'missed' ? COLOR.miss : st === 'made' ? COLOR.ink : COLOR.mute;
      g.globalAlpha = turn;
      let name = nameOf(who);
      const room = c - outer - 14;
      while (name.length > 4 && g.measureText(name).width > room) name = name.replace(/…$/, '').slice(0, -1) + '…';
      g.fillText(name, 0, 0);
      g.restore();
    }
  }

  FX.sparks = FX.sparks.filter(s => t < s.at + s.life);
  for (const s of FX.sparks) {
    const k = (t - s.at) / s.life;
    if (k < 0) continue;
    const trail = [0, .035, .07, .105];
    trail.forEach((lag, i) => {
      const q = Math.max(0, k - lag) ** 1.7;
      const r = inner + (geo.hub * .75 - inner) * q;
      const a = angle(s.place + .5) + s.swing * q;
      g.beginPath();
      g.arc(c + Math.cos(a) * r, c + Math.sin(a) * r, (s.tx ? 3.2 : 4.6) - i * .7, 0, TAU);
      g.globalAlpha = (1 - k) * (1 - i * .24);
      g.fillStyle = s.tx ? COLOR.forge : COLOR.flash;
      g.fill();
    });
  }
  g.globalAlpha = 1;
  drawHub(ms, nowSlot, round, replayed);
}

function drawHub(ms, nowSlot, round, replayed) {
  if (replayed) {
    put('hubRound', `Replay, round ${fmt(round)}`);
    put('hubName', nameOf(dueIn(nowSlot)) || 'Not known');
    put('hubSub', clock(ms));
    return;
  }
  const who = dueIn(nowSlot);
  const done = S.bySlot.has(nowSlot);
  const left = Math.ceil((slotStart(nowSlot + 1) - ms) / 1000);
  put('hubRound', `Round ${fmt(round)}, slot ${placeOf(nowSlot) + 1} of ${CONFIG.seats}`);
  put('hubName', who ? nameOf(who) : S.tip ? 'Drawing the order' : 'Loading');
  put('hubSub', done ? `made block ${fmt(S.bySlot.get(nowSlot).height)}` : who ? `forging, ${left} s left` : S.tip ? 'waiting for the first block' : '');
}
function put(id, text) {
  const el = $(id);
  if (el.textContent !== text) el.textContent = text;
}

let last = 0;
let second = 0;
function frame(t) {
  requestAnimationFrame(frame);
  if (S.paused) return;
  const busy = FX.replay || FX.sparks.length || t - FX.turnAt < 1700 || t - FX.freezeAt < 1500 || FX.landed.size;
  if (t - last < (busy ? 15 : 45)) return;
  last = t;
  if (geo && S.tip && view === 'live') draw(t);
  const s = Math.floor(now() / 1000);
  if (s !== second && S.tip) { second = s; drawNext(); tell('tick'); }
}

/* ---------- Views ---------- */
// The address holds the open view (#/race) or, for shared links, a delegate's name (#zuizzi).
let view = 'live';
// The app has three views; two of them hold two of the page's.
const GROUPS = APP ? { seats: ['race', 'delegates'], network: ['network', 'finality'] } : {};
const inView = name => (GROUPS[view] ?? [view]).includes(name);
function openView(name) {
  const known = [...document.querySelectorAll('[data-view]')];
  view = Object.keys(GROUPS).find(g => g === name || GROUPS[g].includes(name)) ?? (known.some(n => n.dataset.view === name) ? name : 'live');
  for (const n of known) n.hidden = !inView(n.dataset.view);
  for (const a of $('views').children) {
    if (a.hash === `#/${view}`) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  refresh();
  tell('view', view);
}
function readAddress() {
  const hash = decodeURIComponent(location.hash.slice(1));
  if (!hash || hash.startsWith('/')) {
    if ($('dlg').open) $('dlg').close();
    openView(hash.slice(1));
    return;
  }
  const v = [...S.vals.values()].find(x => x.name === hash);
  openView('delegates');
  if (v) openDelegate(v.address);
}

/* ---------- Panels ---------- */
const inTime = ms => {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 60 ? `in ${s} s` : `in ${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;
};
function drawNext() {
  const ms = now();
  const nowSlot = slotAt(ms);
  const end = firstSlotOf(roundOf(nowSlot) + 1);
  const order = S.orders.get(roundOf(nowSlot));
  const picks = [];
  for (let s = nowSlot + 1; s < end && order; s++) {
    const mine = S.tracked.has(order[placeOf(s)]);
    if (picks.length < 5 || mine) picks.push([s, mine]);
  }
  const list = $('next');
  while (list.children.length > Math.max(1, picks.length)) list.lastChild.remove();
  const line = (i, a, b, color) => {
    let li = list.children[i];
    if (!li) { li = document.createElement('li'); li.append(document.createElement('b'), document.createElement('span')); list.append(li); }
    if (li.firstChild.textContent !== a) li.firstChild.textContent = a;
    li.firstChild.style.color = color;
    li.lastChild.textContent = b;
  };
  if (!picks.length) line(0, 'A new round draws a new order', inTime(slotStart(end) - ms), '');
  picks.forEach(([s, mine], i) => line(i, nameOf(order[placeOf(s)]), inTime(slotStart(s) - ms), mine ? 'var(--forge)' : ''));
}

function refresh() {
  if (!S.tip) return;
  const nowSlot = slotAt(now());
  put('sHeight', fmt(S.tip.height));
  put('sHeightN', S.pool === null ? '' : S.pool ? `${fmt(S.pool)} waiting in the pool` : 'pool is empty');
  put('sFinal', S.final ? fmt(S.final) : '–');
  put('sFinalN', !S.final ? '' : S.level === 'ok' ? `${S.tip.height - S.final} blocks behind the tip` : `finality ${S.level}`);
  const round = roundOf(S.tip.slot);
  let made = 0; let missed = 0;
  for (let s = firstSlotOf(round); s <= S.tip.slot; s++) {
    const st = stateOf(s, nowSlot);
    if (st === 'made') made++;
    if (st === 'missed') missed++;
  }
  put('sRound', `${made} of ${CONFIG.seats}`);
  put('sRoundN', missed ? `${missed} missed so far` : 'none missed');
  let filled = 0; let gone = 0;
  const from = Math.max(S.firstSlot, firstSlotOf(round - CONFIG.rings + 1));
  for (let s = from; s <= S.tip.slot; s++) S.bySlot.has(s) ? filled++ : gone++;
  put('sRel', filled ? `${(100 * filled / (filled + gone)).toFixed(1)}%` : '–');
  put('sRelN', `${fmt(gone)} missed of the last ${fmt(filled + gone)}`);
  if (view === 'live') drawBars(nowSlot);
  if (inView('delegates')) drawTable(nowSlot);
}
function drawBars(nowSlot) {
  const n = innerWidth < 500 ? 53 : 106;
  const box = $('bars');
  while (box.children.length > n) box.lastChild.remove();
  while (box.children.length < n) box.append(document.createElement('i'));
  let top = 1; let sum = 0;
  const slots = Array.from({ length: n }, (_, i) => S.tip.slot - n + 1 + i);
  for (const s of slots) { const x = S.bySlot.get(s)?.txs || 0; top = Math.max(top, x); sum += x; }
  slots.forEach((s, i) => {
    const el = box.children[i];
    const b = S.bySlot.get(s);
    el.className = b ? (b.height <= S.final ? 'f' : '') : s >= S.firstSlot ? 'm' : '';
    el.style.height = b ? `${Math.max(3, 100 * b.txs / top)}%` : '';
    el.title = b ? `Block ${fmt(b.height)} by ${nameOf(b.producer)}: ${b.txs} transactions` : stateOf(s, nowSlot) === 'missed' ? 'Missed slot' : '';
  });
  put('barsN', `${fmt(sum)} in the last ${n} slots, busiest block ${top === 1 && !sum ? 0 : top}`);
}

/* ---------- Delegates ---------- */
const root = v => Number(BigInt(v || 0) / 10n ** 14n) / 10000;
const weight = v => { const x = root(v); return x.toLocaleString('en-US', { maximumFractionDigits: x < 100 ? 2 : 0 }); };
const STATUS = { made: 'Made its block', missed: 'Missed', forging: 'Forging now', late: 'Block overdue', todo: 'Up next', unknown: 'Not known' };
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}
function histOf(addr, rounds) {
  const nowSlot = slotAt(now());
  const cur = roundOf(nowSlot);
  const out = [];
  for (let r = cur - rounds; r < cur; r++) {
    let state = 'none';
    for (let s = firstSlotOf(r), e = s + CONFIG.seats; s < e; s++) {
      if (dueIn(s) !== addr) continue;
      const b = S.bySlot.get(s);
      state = b ? (b.height <= S.final ? 'final' : 'made') : stateOf(s, nowSlot) === 'missed' ? 'missed' : 'none';
      break;
    }
    out.push([r, state]);
  }
  return out;
}
const HIST = { final: 'made its block, final', made: 'made its block', missed: 'missed', none: 'no seat or not known' };

// Share of assigned slots filled in 30 days, or null without a record.
function filledOf(addr) {
  const p = S.month.get(addr)?.production;
  return p?.assigned ? p.forged / p.assigned : null;
}
// Each column: the value it sorts by (null when there is none) and the direction of the first click.
const SORT = {
  tracked: [v => S.tracked.has(v.address) ? 1 : 0, -1],
  rank: [v => v.ranking?.rank ?? null, 1],
  name: [v => v.name || '', 1],
  place: [(v, order) => { const p = order.indexOf(v.address); return p < 0 ? null : p; }, 1],
  recent: [v => { const h = histOf(v.address, CONFIG.rings - 1).filter(x => x[1] !== 'none'); return h.length ? h.filter(x => x[1] === 'missed').length : null; }, -1],
  month: [v => filledOf(v.address), -1],
  daily: [v => earns(v) || null, -1],
  weight: [v => root(v.ranking?.vote_weight), -1],
  voters: [v => v.ranking?.voters ?? 0, -1],
  version: [v => versionOf(v), -1],
};
const byValue = (a, b) => typeof a === 'string' ? a.localeCompare(b, 'en', { numeric: true }) : a - b;
// Delegates without a value stay at the end in both directions; ties fall back to rank, then name.
function sortDelegates(list, order) {
  const value = SORT[S.sort][0];
  const rows = list.map(v => ({ v, key: value(v, order), rank: v.ranking?.rank ?? 1e9 }));
  rows.sort((a, b) => (a.key === null) - (b.key === null)
    || (a.key === null ? 0 : byValue(a.key, b.key) * S.sortDir)
    || a.rank - b.rank || byValue(a.v.name || '', b.v.name || ''));
  return rows.map(r => r.v);
}
const percent = x => x === null ? '–' : `${(100 * x).toFixed(1)}%`;

function drawTable(nowSlot) {
  const order = S.orders.get(roundOf(nowSlot)) || S.orders.get(roundOf(S.tip.slot)) || [];
  const base = firstSlotOf(S.orders.has(roundOf(nowSlot)) ? roundOf(nowSlot) : roundOf(S.tip.slot));
  const q = S.query.trim().toLowerCase();
  const list = sortDelegates([...S.vals.values()].filter(v => {
    const seated = order.includes(v.address);
    if (S.filter === 'seated' && !seated) return false;
    if (S.filter === 'waiting' && (seated || v.status !== 'active')) return false;
    if (S.filter === 'tracked' && !S.tracked.has(v.address)) return false;
    return !q || (v.name || '').includes(q) || v.address.includes(q);
  }), order);

  const body = $('rows');
  const focus = document.activeElement?.dataset?.key;
  const rows = list.map(v => {
    const tr = el('tr');
    const place = order.indexOf(v.address);
    const st = place < 0 ? null : stateOf(base + place, nowSlot);
    if (st === 'forging') tr.className = 'now';

    const star = el('button', 'star', S.tracked.has(v.address) ? '★' : '☆');
    star.type = 'button';
    star.dataset.track = v.address;
    star.dataset.key = 't' + v.address;
    star.setAttribute('aria-pressed', S.tracked.has(v.address));
    star.setAttribute('aria-label', `Track ${v.name}`);
    const name = el('button', 'nm', v.name);
    name.type = 'button';
    name.dataset.open = v.address;
    name.dataset.key = 'o' + v.address;

    const state = el('span', 'st');
    if (st) {
      const isFinal = st === 'made' && S.bySlot.get(base + place).height <= S.final;
      state.append(el('i', 'k ' + (isFinal ? 'final' : st)), el('span', '', st === 'todo' ? inTime(slotStart(base + place) - now()).replace(/ min.*/, ' min') : STATUS[st]));
    } else {
      state.append(el('span', 'n', v.status === 'active' ? 'Waiting for a seat' : v.resignation ? 'Paused for inactivity' : 'Resigned'));
    }
    const hist = el('span', 'hist');
    const h = histOf(v.address, CONFIG.rings - 1);
    for (const [r, s] of h) { const k = el('i', 'k ' + s); k.title = `Round ${fmt(r)}: ${HIST[s]}`; hist.append(k); }
    hist.setAttribute('role', 'img');
    hist.setAttribute('aria-label', `${h.filter(x => x[1] === 'made' || x[1] === 'final').length} made, ${h.filter(x => x[1] === 'missed').length} missed in the last ${h.length} rounds`);

    const cells = [[star], [v.ranking?.rank ?? '–', 'r'], [name], [state], [hist], [percent(filledOf(v.address)), 'r'], [earns(v) ? `Est. ${earns(v).toFixed(0)}` : '–', 'r c-w'], [weight(v.ranking?.vote_weight), 'r c-w'], [fmt(v.ranking?.voters ?? 0), 'r c-v'],
      [versionOf(v) || 'not reported', 'c-x']];
    for (const [content, cls] of cells) { const td = el('td', cls); td.append(content); tr.append(td); }
    return tr;
  });
  body.replaceChildren(...rows);
  if (focus) body.querySelector(`[data-key="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
  $('empty').hidden = rows.length > 0;
  put('empty', S.filter === 'tracked' && !q ? 'Press the star next to a delegate to track it. Tracked delegates are marked in the rings and listed under Next to forge.' : 'No delegate matches.');
}
function track(addr) {
  S.tracked.has(addr) ? S.tracked.delete(addr) : S.tracked.add(addr);
  writeStore('slotwatch.tracked', [...S.tracked]);
  refresh();
  drawNext();
}

let opened = null;
function pairs(items) {
  const dl = el('dl');
  for (const [k, v] of items) { const d = el('div'); d.append(el('dt', '', k), el('dd', '', v)); dl.append(d); }
  return dl;
}
async function openDelegate(addr) {
  const v = S.vals.get(addr);
  if (!v) return;
  opened = addr;
  const body = $('dBody');
  const title = el('h2', '', v.name);
  title.id = 'dName';
  const btn = el('button', 'trk', S.tracked.has(addr) ? 'Stop tracking' : 'Track this delegate');
  btn.type = 'button';
  btn.onclick = () => { track(addr); btn.textContent = S.tracked.has(addr) ? 'Stop tracking' : 'Track this delegate'; };
  const card = el('button', 'trk alt', 'Save as picture');
  card.type = 'button';
  card.onclick = () => saveCard(addr);
  const earnings = el('div');
  earnings.id = 'dEarned';
  const more = el('div');
  more.append(el('p', 'n', 'Loading reliability and declaration'));
  body.replaceChildren(title, el('p', 'addr', addr), pairs([
    ['Rank', v.ranking?.rank ? String(v.ranking.rank) : 'none'],
    ['Seat this round', S.seated?.has(addr) ? 'Yes' : 'No'],
    ['Vote weight', `${weight(v.ranking?.vote_weight)} ${UNIT}`],
    ['Voters', fmt(v.ranking?.voters ?? 0)],
    ['Shares with voters', v.terms ? `${v.terms.share_basis_points / 100}% every ${v.terms.interval_days} d` : 'Nothing declared'],
    ['Forger version', versionOf(v) || 'Not reported'],
  ]), earnings, more, btn, card);
  if (!$('dlg').open) $('dlg').showModal();
  history.replaceState(null, '', `${location.search}#${v.name}`);
  loadEarned(addr);

  const who = { validator_identifier: { address: addr } };
  const [rel, decl, miss] = await Promise.allSettled([
    patient(() => indexer('/validator/reliability', { ...who, windows: [30] })),
    patient(() => indexer('/validator/declarations', { ...who, limit: 1 })),
    patient(() => indexer('/search/missed-slots', { ...who, limit: 5 })),
  ]);
  if (opened !== addr) return;
  const parts = [];
  if (rel.status === 'fulfilled') {
    const w = rel.value.windows[0];
    const all = w.produced + w.missed;
    parts.push(el('h3', '', 'Last 30 days'), pairs([
      ['Blocks made', fmt(w.produced)], ['Slots missed', fmt(w.missed)], ['Filled', all ? `${(100 * w.produced / all).toFixed(2)}%` : 'No slots yet'],
    ]));
  }
  if (decl.status === 'fulfilled') {
    const d = decl.value.current;
    parts.push(el('h3', '', 'Declared by the operator'), d
      ? pairs([['Operator', d.operator || 'not given'], ['Hosting', d.host || 'not given'], ['Country', d.country || 'not given']])
      : el('p', 'n', 'No declaration published'));
  }
  if (miss.status === 'fulfilled' && miss.value.missed_slots.length) {
    const ul = el('ul');
    for (const m of miss.value.missed_slots) ul.append(el('li', '', new Date(m.time_ms).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'medium' })));
    parts.push(el('h3', '', 'Latest missed slots'), ul);
  }
  more.replaceChildren(...(parts.length ? parts : [el('p', 'n', 'The history service is busy. Close this and try again in a moment.')]));
}

/* ---------- Pointer and controls ---------- */
function slotUnder(e) {
  if (!geo) return null;
  const box = cv.getBoundingClientRect();
  const x = e.clientX - box.left - geo.c;
  const y = e.clientY - box.top - geo.c;
  const r = Math.hypot(x, y);
  const place = Math.floor(((Math.atan2(y, x) + Math.PI / 2 + TAU) % TAU) / TAU * CONFIG.seats);
  for (let d = 0; d < CONFIG.rings; d++) {
    const [r1, r0] = ringAt(d);
    if (r <= r1 + (d ? 1 : geo.names ? geo.c - geo.outer : 14) && r >= r0 - 1) return { slot: firstSlotOf(FX.round - d) + place, x: x + geo.c, y: y + geo.c };
  }
  return null;
}
function hover(e) {
  const hit = S.tip && slotUnder(e);
  const tip = $('tip');
  FX.hover = hit ? hit.slot : null;
  tip.hidden = !hit;
  cv.style.cursor = hit && dueIn(hit.slot) ? 'pointer' : '';
  if (!hit) return;
  const who = dueIn(hit.slot);
  const b = S.bySlot.get(hit.slot);
  const st = stateOf(hit.slot, slotAt(now()));
  const text = b ? `Block ${fmt(b.height)}, ${b.txs} transaction${b.txs === 1 ? '' : 's'}${b.height <= S.final ? ', final' : ''}`
    : st === 'todo' ? inTime(slotStart(hit.slot) - now()).replace(/^i/, 'I') : STATUS[st];
  tip.replaceChildren(el('b', '', who ? nameOf(who) : 'Not known yet'), el('span', '', text), el('br'), el('span', '', `Round ${fmt(roundOf(hit.slot))}, ${clock(slotStart(hit.slot))}`));
  const left = hit.x + 16 + tip.offsetWidth > geo.w ? hit.x - 16 - tip.offsetWidth : hit.x + 16;
  tip.style.left = `${Math.max(0, left)}px`;
  tip.style.top = `${Math.min(geo.w - tip.offsetHeight, hit.y + 14)}px`;
}
cv.addEventListener('pointermove', hover);
cv.addEventListener('pointerleave', () => { FX.hover = null; $('tip').hidden = true; });
cv.addEventListener('click', e => {
  hover(e);
  if (matchMedia('(hover: none)').matches) return; // on touch the first tap shows the tooltip
  const who = FX.hover !== null && dueIn(FX.hover);
  if (who) openDelegate(who);
});
$('rows').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (b?.dataset.track) track(b.dataset.track);
  if (b?.dataset.open) openDelegate(b.dataset.open);
});
$('tabs').addEventListener('click', e => {
  const f = e.target.dataset.f;
  if (!f) return;
  S.filter = f;
  for (const b of $('tabs').children) b.setAttribute('aria-pressed', b.dataset.f === f);
  refresh();
});
document.querySelector('thead').addEventListener('click', e => {
  const by = e.target.closest('[data-sort]')?.dataset.sort;
  if (!by) return;
  S.sortDir = by === S.sort ? -S.sortDir : SORT[by][1];
  S.sort = by;
  for (const b of document.querySelectorAll('[data-sort]')) b.closest('th').setAttribute('aria-sort', b.dataset.sort !== by ? 'none' : S.sortDir > 0 ? 'ascending' : 'descending');
  refresh();
});
$('q').addEventListener('input', e => {
  S.query = e.target.value;
  if (S.query && S.filter === 'seated') $('tabs').querySelector('[data-f=all]').click();
  else refresh();
});
$('dlg').addEventListener('close', () => { opened = null; history.replaceState(null, '', `${location.search}#/${view}`); });
$('dlg').addEventListener('click', e => { if (e.target === $('dlg')) $('dlg').close(); });
$('home').addEventListener('click', () => scrollTo(0, 0));
$('wall').addEventListener('click', () => $('stage').requestFullscreen?.());
if (!document.fullscreenEnabled) $('wall').hidden = true;
new ResizeObserver(resize).observe($('core'));

/* ---------- Opened by the Node Tool ---------- */
// The tool adds ?light and "&own=address,address" after the #, where it is not sent to the web server.
function dress(own, light) {
  document.documentElement.classList.toggle('light', light);
  Object.assign(COLOR, light ? LIGHT : DARK);
  for (const a of own) S.tracked.add(a);
}
{
  const [hash, own = ''] = location.hash.split('&own=');
  if (own) history.replaceState(null, '', location.pathname + location.search + hash);
  dress(own.split(',').filter(a => /^tice1[a-z0-9]+$/.test(a)), PARAMS.has('light'));
}
if (APP) {
  let direct = location.hash.length > 1; // a delegate was opened from the app's start screen
  document.documentElement.classList.add('app');
  $('views').innerHTML = '<a href="#/live">Round</a><a href="#/seats">Seats</a><a href="#/network">Network</a>';
  // The app calls these when its screen changes, and for Android's back button (true: handled here).
  window.slotwatch = {
    pause(on) { S.paused = on; },
    show(own, light, name) {
      S.paused = false;
      dress(own, light);
      direct = !!name;
      if (name) { history.replaceState(null, '', `${location.search}#${encodeURIComponent(name)}`); readAddress(); }
      refresh();
    },
    back() {
      const open = $('dlg').open;
      if (open) $('dlg').close();
      const stay = open && !direct;
      direct = false;
      return stay;
    },
  };
  $('dlg').addEventListener('close', () => { direct = false; });
  document.addEventListener('click', e => {
    const a = e.target.closest('a[href^="http"]');
    if (a) { e.preventDefault(); parent.openLink(a.href); }
  });
}

/* ---------- Start ---------- */
addEventListener('hashchange', () => { readAddress(); scrollTo(0, 0); });
(async () => {
  readAddress();
  resize();
  if (DEMO) {
    await new Promise((ok, no) => document.head.append(Object.assign(document.createElement('script'), { src: 'demo.js', onload: ok, onerror: no })));
    transport = window.slotwatchDemo(CONFIG);
    notice('This is a simulation with made-up delegates, for trying the page out. Remove ?demo from the address for the real testnet.');
  }
  requestAnimationFrame(frame);
  for (let i = 0; ; i++) {
    try { await boot(); break; } catch (e) {
      conn('down', 'Cannot reach the testnet API, retrying');
      if (i === 1) notice('The testnet API is not answering this page. It may be down or busy. The page keeps trying by itself.');
      await sleep(Math.min(60000, e.retryAfter ? e.retryAfter * 1000 : 3000 * 2 ** i));
    }
  }
  if (!DEMO) notice('');
  if (location.hash && !location.hash.startsWith('#/')) readAddress(); // a delegate link needs the list
  follow();
})();
