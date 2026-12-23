'use strict';
/* Slotwatch, second part: the panels below the rings, replay, sound, alerts and delegate pictures.
   Uses the state and helpers of app.js and hooks into its events. */
const DAY = 86400000;
const ELECTION_EVERY = 3; // rounds; finality.electionCheckRounds since height 36,000
const VOTES_NEEDED = 36;  // of 53 seats
const MAINNET = Date.UTC(2027, 1, 5); // planned date, an estimate by the IceRoot team
const GENESIS_SUPPLY = 1e8;
const long = ms => {
  const m = Math.max(0, Math.floor(ms / 60000));
  const d = Math.floor(m / 1440);
  const h = Math.floor(m / 60) % 24;
  return d ? `${d} day${d > 1 ? 's' : ''}${d < 10 ? ` ${h} h` : ''}` : h ? `${h} h ${m % 60} min` : `${m} min`;
};
const day = ms => new Date(ms).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
const seatedNow = () => [...S.vals.values()].filter(v => S.seated?.has(v.address));
const votesOf = v => root(v.ranking?.vote_weight);
const roots = x => x.toLocaleString('en-US', { maximumFractionDigits: x < 10 ? 2 : 0 });
function openable(addr, text) {
  const b = el('button', 'nm', text ?? nameOf(addr));
  b.type = 'button';
  b.onclick = () => openDelegate(addr);
  return b;
}
// Runs a loader once its section comes near the screen, then again every so many rounds.
const lazy = [];
function whenSeen(ids, everyRounds, load) {
  const job = { seen: false, last: -1e9, everyRounds, load };
  lazy.push(job);
  const io = new IntersectionObserver(entries => {
    if (!entries.some(e => e.isIntersecting)) return;
    io.disconnect();
    job.seen = true;
    runLazy();
  }, { rootMargin: '500px' });
  for (const id of [].concat(ids)) io.observe($(id));
}
async function runLazy() {
  if (!S.tip) return;
  const round = roundOf(S.tip.slot);
  for (const job of lazy) {
    if (!job.seen || round - job.last < job.everyRounds) continue;
    job.last = round;
    try { await job.load(); } catch { job.last = round - job.everyRounds + 1; } // try again next round
  }
}

/* ---------- Race for the last seats ---------- */
function drawRace() {
  const active = [...S.vals.values()].filter(v => v.status === 'active' || S.seated?.has(v.address));
  const inside = active.filter(v => S.seated?.has(v.address)).sort((a, b) => votesOf(b) - votesOf(a));
  const outside = active.filter(v => !S.seated?.has(v.address)).sort((a, b) => votesOf(b) - votesOf(a));
  const last = inside[inside.length - 1];
  const first = outside[0];
  if (!last) return;
  const gap = first ? votesOf(last) - votesOf(first) : 0;
  put('raceLead', !first ? 'Nobody is waiting for a seat right now.'
    : gap >= 0 ? `${last.name} holds the last seat. ${first.name} needs ${roots(gap)} more ROOT in votes to pass it.`
      : `${first.name} has ${roots(-gap)} ROOT more in votes than ${last.name} and can take its seat.`);
  const shown = [...inside.slice(-7), ...outside.slice(0, 6)];
  const top = Math.max(...shown.map(votesOf), 1);
  $('ladder').replaceChildren(...shown.map(v => {
    const seated = S.seated.has(v.address);
    const li = el('li', seated ? '' : 'out');
    if (v === first) li.classList.add('cut');
    const bar = el('i');
    bar.style.width = `${Math.max(.6, 100 * votesOf(v) / top)}%`;
    const track = el('span', 'track');
    track.append(bar);
    const name = openable(v.address);
    const note = v.vote_offline ? 'offline' : '';
    li.append(name, track, el('span', 'val', roots(votesOf(v))), el('span', 'off', note));
    return li;
  }));
}
function nextCheck() {
  const round = roundOf(slotAt(now()));
  return (Math.floor(round / ELECTION_EVERY) + 1) * ELECTION_EVERY;
}
async function loadChanges() {
  const found = [];
  let r = nextCheck() - ELECTION_EVERY;
  for (let i = 0; i < 16 && found.length < 5 && r > 0; i++, r -= ELECTION_EVERY) {
    const res = await patient(() => indexer('/finality/rounds', { min_round: r, max_round: r, limit: 1 }));
    const change = res.rounds[0]?.change;
    if (change) found.push([r, change]);
  }
  $('changes').replaceChildren(...(found.length ? found.map(([round, c]) => {
    const li = el('li');
    li.append(openable(c.entering), ' in for ', openable(c.leaving), el('span', 'n', ` ${long(now() - slotStart(firstSlotOf(round)))} ago`));
    return li;
  }) : [el('li', 'n', 'None in the last 16 checks, about six hours.')]));
}

/* ---------- Finality ---------- */
// For every block that is not final yet: how many different delegates have built on it so far.
function buildersAbove() {
  const out = [];
  const seen = new Set();
  for (let h = S.tip.height; h > S.final; h--) {
    const b = S.byHeight.get(h);
    if (!b) return [];
    seen.add(b.producer);
    out.push([h, seen.size]);
  }
  return out.reverse();
}
function svg(tag, attrs, ...kids) {
  const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  n.append(...kids);
  return n;
}
function drawFreeze() {
  const box = $('freezeChart');
  const data = S.final ? buildersAbove() : [];
  if (data.length < 2 || !box.clientWidth) return;
  const strong = data.filter(d => d[1] >= VOTES_NEEDED).length;
  put('freezeLead', `Every new block is also a vote for the blocks under it. A block needs the support of ${VOTES_NEEDED} of the ${CONFIG.seats} delegates, and then that support has to be confirmed by another ${VOTES_NEEDED}. ${data.length} blocks are on their way, and ${strong} already have ${VOTES_NEEDED} delegates on top of them.`);
  const W = box.clientWidth;
  const H = Math.max(300, Math.min(520, innerHeight - 380));
  const L = 34; const R = 12; const T = 24; const B = 28;
  const x = i => L + (W - L - R) * i / data.length;
  const y = n => T + (H - T - B) * (1 - n / CONFIG.seats);
  const w = (W - L - R) / data.length;
  const g = svg('svg', { width: W, height: H, role: 'img', 'aria-label': `Delegates that have built on each of the ${data.length} blocks that are not final. ${strong} blocks have ${VOTES_NEEDED} or more.` });
  data.forEach(([h, n], i) => {
    const bar = svg('rect', { x: x(i), y: y(n), width: Math.max(1, w - (w > 5 ? 2 : 1)), height: y(0) - y(n), rx: Math.min(3, w / 3), class: n >= VOTES_NEEDED ? 'ok' : 'low' });
    bar.append(svg('title', {}, `Block ${fmt(h)}: ${n} delegates have built on it`));
    g.append(bar);
  });
  g.append(svg('line', { x1: L, x2: W - R, y1: y(VOTES_NEEDED), y2: y(VOTES_NEEDED), class: 'need' }),
    svg('text', { x: W - R, y: y(VOTES_NEEDED) - 7, 'text-anchor': 'end', class: 'needt' }, `${VOTES_NEEDED} needed`),
    svg('text', { x: L - 8, y: y(CONFIG.seats) + 5, 'text-anchor': 'end' }, String(CONFIG.seats)),
    svg('text', { x: L - 8, y: y(0) + 4, 'text-anchor': 'end' }, '0'),
    svg('text', { x: L, y: H - 6 }, `${fmt(data[0][0])}, next to be final`),
    svg('text', { x: W - R, y: H - 6, 'text-anchor': 'end' }, `${fmt(S.tip.height)}, newest`));
  box.replaceChildren(g);
}

/* ---------- ROOT, milestones ---------- */
async function loadEconomy() {
  const { asset } = await relay('/asset', { asset_id: '0'.repeat(64) });
  const paid = root(asset.root.block_rewards);
  const burned = root(asset.counters.burned);
  const fees = root(asset.root.burned_fees);
  const supply = root(asset.supply);
  put('eReward', roots(paid));
  put('eRewardN', `${roots(root(asset.root.donations))} of it to the two network funds`);
  put('eBurn', roots(burned));
  put('eBurnN', `${roots(fees)} from fees, ${roots(burned - fees)} burned by holders`);
  put('eSupply', roots(supply));
  put('eSupplyN', `up ${(100 * (supply - GENESIS_SUPPLY) / GENESIS_SUPPLY).toFixed(3)}% since genesis`);
}
function drawMiles() {
  if (!S.tip) return;
  const h = S.tip.height;
  const step = h < 200000 ? 5000 : 50000;
  const target = (Math.floor(h / step) + 1) * step;
  const known = [...S.byHeight.values()].reduce((a, b) => a && a.height < b.height ? a : b, null);
  const pace = known.height < h ? (S.tip.ts - known.ts) / (h - known.height) : CONFIG.slotMs;
  const ms = now();
  const items = [
    ['Next round', `in ${Math.max(0, Math.ceil((slotStart(firstSlotOf(roundOf(slotAt(ms)) + 1)) - ms) / 1000))} s`],
    [`Block ${fmt(target)}`, `in about ${long((target - h) * pace)}`],
    ['Testnet running for', long(ms - CONFIG.epochMs)],
    [`Mainnet, planned for ${day(MAINNET)}`, MAINNET > ms ? `in ${long(MAINNET - ms)}` : 'see the official site'],
  ];
  const list = $('miles');
  while (list.children.length < items.length) { const li = el('li'); li.append(el('span'), el('b')); list.append(li); }
  items.forEach(([a, b], i) => {
    const [x, y] = list.children[i].children;
    if (x.textContent !== a) x.textContent = a;
    if (y.textContent !== b) y.textContent = b;
  });
  const c = nextCheck();
  put('check', inTime(slotStart(firstSlotOf(c)) - ms));
  put('checkN', `at the start of round ${fmt(c)}, then every ${ELECTION_EVERY} rounds`);
}

/* ---------- Shares of the network ---------- */
function shares(id, rows, total, unit = '') {
  $(id).replaceChildren(...rows.map(([label, n, tone]) => {
    const row = el('div', 'share');
    const bar = el('i', tone);
    bar.style.width = `${Math.max(.8, 100 * n / total)}%`;
    const track = el('span', 'track');
    track.append(bar);
    row.append(el('span', '', label), el('b', '', `${roots(n)}${unit}`), track);
    return row;
  }));
}
const tally = (list, key) => {
  const m = new Map();
  for (const x of list) { const k = key(x); if (k) m.set(k, (m.get(k) || 0) + 1); }
  return [...m].sort((a, b) => b[1] - a[1]);
};
function drawShares() {
  const seated = seatedNow();
  if (!seated.length) return;
  const by = seated.map(votesOf).sort((a, b) => b - a);
  const all = by.reduce((a, b) => a + b, 0) || 1;
  const part = (from, to) => 100 * by.slice(from, to).reduce((a, b) => a + b, 0) / all;
  shares('power', [['Top 10 delegates', part(0, 10)], ['Next 20', part(10, 30)], [`Other ${seated.length - 30}`, part(30)]].map(([l, n]) => [l, Math.round(n)]), 100, '%');
  const versions = tally(seated, v => v.attestation?.release || v.attestation?.software_version || 'Not reported');
  shares('versions', versions, seated.length);
}
function drawDiversity() {
  const seated = seatedNow().map(v => S.month.get(v.address)?.declarations);
  const told = seated.filter(d => d?.complete);
  const box = $('diversity');
  const lead = el('p', '', `${told.length} of ${seated.length} seated delegates ${told.length === 1 ? 'has' : 'have'} published operator, hosting and country.`);
  const link = el('a', '', 'How to publish yours');
  link.href = 'https://docs.iceroot.com/network/validators/';
  link.rel = 'noopener';
  const list = el('ol', 'lines two');
  const known = seated.filter(Boolean);
  for (const [label, key] of [['Hosting', 'host'], ['Country', 'country']]) {
    const top = tally(known, d => d[key]).slice(0, 5).map(([k, n]) => `${k.slice(0, 40)} (${n})`).join(', ');
    if (top) { const li = el('li'); li.append(el('span', '', label), el('b', '', top)); list.append(li); }
  }
  box.replaceChildren(lead, list, link);
}
async function loadMonth() {
  const month = new Map();
  for (let offset = 0; offset !== undefined;) {
    const page = await patient(() => indexer('/validator/snapshot', { limit: 100, offset }), 7);
    for (const v of page.validators) month.set(v.address, v);
    offset = page.next_offset;
  }
  S.month = month;
  refresh();
  drawDiversity();
}
async function loadVotes() {
  const { votes } = await patient(() => indexer('/search/votes', { limit: 7 }));
  $('votes').replaceChildren(...votes.map(v => {
    const li = el('li');
    const n = v.votes.length;
    li.append(el('span', '', `${nameOf(v.voter)} ${n ? `voted for ${n} delegates` : 'withdrew its votes'}`), el('b', 'n', `${long(now() - v.timestamp)} ago`));
    return li;
  }));
}
async function loadAssets() {
  const page = await relay('/asset/list', { limit: 100 });
  const own = page.assets.filter(a => a.supply_policy !== 'protocol');
  put('assetsN', `${fmt(page.total_count - 1)} created besides ROOT. Anyone can create one, so a familiar name proves nothing.`);
  $('assets').replaceChildren(...own.slice(-6).reverse().map(a => {
    const li = el('li');
    const units = Number(BigInt(a.supply)) / 10 ** a.currency.decimals;
    li.append(el('span', '', `${a.name || 'No name'} (${a.currency.symbol})`), el('b', 'n', `${units.toLocaleString('en-US', { notation: 'compact', maximumFractionDigits: 1 })} supply`));
    return li;
  }));
}

/* ---------- Earnings and the delegate picture ---------- */
// Rank tiers of the block reward: 10, 11, 11, 11 and 10 seats.
function earns(v) {
  if (!S.reward || !S.seated?.has(v.address) || !v.seatRank) return 0;
  const tier = [10, 21, 32, 43, 53].findIndex(top => v.seatRank <= top);
  return tier < 0 ? 0 : S.reward[tier] * DAY / (CONFIG.slotMs * CONFIG.seats) * (filledOf(v.address) ?? 1);
}
/* What a delegate really earned: the indexer gives the payout of every block it made (reward less the
   part for the two network funds, plus its share of the fees). Rewards began at height 32,437.
   Until all its blocks are read, the figures are estimates and say so. */
const REWARDS_FROM = 32437;
const EARNED = new Map(); // address -> { blocks: [[height, time, payout]], done, count }
const dayStart = () => new Date(now()).setHours(0, 0, 0, 0);
const sumOf = blocks => root(blocks.reduce((sum, b) => sum + BigInt(b[2]), 0n));

function earnedFigures(addr) {
  const e = EARNED.get(addr);
  if (!e || (!e.done && !e.blocks.length)) return null;
  const oldest = e.blocks.length ? e.blocks[e.blocks.length - 1][1] : 0;
  const since = from => {
    const known = sumOf(e.blocks.filter(b => b[1] >= from));
    if (e.done) return [known, false];
    if (oldest < from) return [known, e.stale]; // a saved list still lacks its newest blocks
    return [known * (now() - from) / Math.max(1, now() - oldest), true];
  };
  const all = sumOf(e.blocks);
  return {
    today: since(dayStart()),
    week: since(now() - 7 * DAY),
    total: e.done ? [all, false] : [all * e.count / e.blocks.length, true],
  };
}
function drawEarned(addr) {
  const box = $('dEarned');
  if (opened !== addr || !box) return;
  const e = EARNED.get(addr);
  const f = earnedFigures(addr);
  const say = ([x, guess]) => `${guess ? 'Est. ' : ''}${x.toLocaleString('en-US', { maximumFractionDigits: guess ? 0 : 2 })}`;
  const daily = earns(S.vals.get(addr));
  const items = f ? [['Today', say(f.today)], ['Last 7 days', say(f.week)], ['Since rewards began', say(f.total)]] : [];
  if (daily) items.push(['Per day at this rank', `Est. ${daily.toFixed(0)}`]);
  const note = e?.failed ? 'Not every block could be read, so figures marked Est. are estimates.'
    : !e?.done ? 'Adding up its blocks.'
      : e.blocks.length ? `From ${fmt(e.blocks.length)} blocks, after the part for the network funds. Testnet ROOT has no value.`
        : 'No rewarded blocks yet.';
  box.replaceChildren(el('h3', '', 'ROOT earned'), pairs(items), el('p', 'n', note));
}
async function loadEarned(addr) {
  let e = EARNED.get(addr);
  if (e?.loading) { drawEarned(addr); return; }
  const key = `slotwatch.earned.${addr}`;
  const saved = e?.done ? e.blocks : DEMO ? [] : readStore(key, []);
  // Blocks that are not final could still change, so they are read again.
  const kept = Array.isArray(saved) ? saved.filter(b => b[0] <= S.final) : [];
  const from = kept.length ? kept[0][0] + 1 : REWARDS_FROM;
  if (!e?.done) e = { blocks: kept, done: false, stale: kept.length > 0, count: kept.length };
  e.loading = true;
  e.failed = false;
  EARNED.set(addr, e);
  drawEarned(addr);
  const fresh = [];
  try {
    for (let max; ;) {
      const page = await patient(() => indexer('/search/blocks', {
        validator_identifier: { address: addr }, min_block: from, limit: 100, ...(max ? { max_block: max } : {}),
      }), 6);
      if (!max) e.count = kept.length + page.total_count;
      for (const b of page.blocks) fresh.push([b.block_identifier.index, b.timestamp, b.forger_payout]);
      if (!e.done && !kept.length) e.blocks = fresh;
      drawEarned(addr);
      if (page.blocks.length < 100) break;
      max = fresh[fresh.length - 1][0] - 1;
      if (opened !== addr && !kept.length) throw new Error('closed'); // stop reading for a closed window
    }
    e.blocks = fresh.concat(kept);
    e.done = true;
    if (!DEMO) writeStore(key, e.blocks);
  } catch {
    e.failed = !e.done;
  }
  e.loading = false;
  drawEarned(addr);
}

function saveCard(addr) {
  const v = S.vals.get(addr);
  const c = document.createElement('canvas');
  c.width = 1200; c.height = 630;
  const k = c.getContext('2d');
  const text = (s, x, y, size, color, w = 400) => { k.font = `${w} ${size}px Saira, sans-serif`; k.fillStyle = color; k.fillText(s, x, y); };
  k.fillStyle = COLOR.deep; k.fillRect(0, 0, 1200, 630);
  // The recent rounds of this delegate, drawn as the same rings.
  const cur = roundOf(S.tip.slot);
  for (let d = 0; d < CONFIG.rings; d++) {
    const r1 = 300 - d * 32;
    for (let p = 0; p < CONFIG.seats; p++) {
      const slot = firstSlotOf(cur - d) + p;
      const st = stateOf(slot, slotAt(now()));
      const mine = dueIn(slot) === addr;
      k.beginPath();
      const a = angle(p) + .006; const b = angle(p + 1) - .006;
      k.arc(890, 315, r1, a, b); k.arc(890, 315, r1 - 28, b, a, true); k.closePath();
      k.fillStyle = mine ? (st === 'missed' ? COLOR.miss : COLOR.forge) : st === 'made' ? '#1d5b78' : '#0d3347';
      k.fill();
    }
  }
  let size = 76;
  do { k.font = `700 ${size}px Saira, sans-serif`; size -= 4; } while (k.measureText(v.name).width > 500);
  k.fillStyle = COLOR.ink; k.fillText(v.name, 60, 150);
  text(S.seated?.has(addr) ? 'Seated on the IceRoot testnet' : 'Delegate on the IceRoot testnet', 60, 200, 28, COLOR.mute);
  const facts = [['Rank', v.ranking?.rank ?? '–'], ['Slots filled, 30 days', percent(filledOf(addr))], ['Voters', fmt(v.ranking?.voters ?? 0)], ['Votes', `${roots(votesOf(v))} ROOT`]];
  facts.forEach(([a, b], i) => {
    const x = 60 + (i % 2) * 260; const y = 300 + Math.floor(i / 2) * 120;
    text(a, x, y, 22, COLOR.mute); text(String(b), x, y + 48, 44, COLOR.ink, 600);
  });
  text(`Slotwatch, unofficial community view. ${day(now())}`, 60, 580, 20, COLOR.mute);
  c.toBlob(blob => {
    const a = el('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${v.name}-slotwatch.png`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  });
}

/* ---------- Replay ---------- */
const PER_SLOT = 55;
function stopReplay() {
  FX.replay = null;
  FX.round = null;
  $('replay').setAttribute('aria-pressed', 'false');
  $('replay').textContent = 'Replay';
}
function startReplay() {
  if (!S.tip || !Number.isFinite(S.firstSlot)) return;
  if (view !== 'live') location.hash = '#/live';
  const from = Math.max(S.firstSlot, firstSlotOf(roundOf(S.tip.slot) - CONFIG.rings + 1));
  const start = performance.now();
  let last = from - 1;
  FX.round = null;
  FX.replay = t => {
    const at = from + Math.max(0, t - start) / PER_SLOT;
    if (at >= S.tip.slot) { stopReplay(); return null; }
    for (; last < Math.floor(at); last++) {
      const b = S.bySlot.get(last);
      if (b) { FX.landed.set(b.slot, t); if (b.txs) FX.land(b); }
      if (S.sound) b ? chime(b, .3) : thud(.3);
    }
    return { ms: slotStart(at) };
  };
  $('replay').setAttribute('aria-pressed', 'true');
  $('replay').textContent = 'Stop replay';
  $('stage').scrollIntoView({ behavior: REDUCED.matches ? 'auto' : 'smooth' });
}
$('replay').onclick = () => FX.replay ? stopReplay() : startReplay();

/* ---------- Sound: each seat has its own note ---------- */
let audio = null;
const NOTES = [0, 3, 5, 7, 10];
function tone(freq, length, volume, type = 'sine', delay = 0) {
  const t = audio.currentTime + delay;
  const o = audio.createOscillator();
  const v = audio.createGain();
  o.type = type;
  o.frequency.value = freq;
  v.gain.setValueAtTime(0, t);
  v.gain.linearRampToValueAtTime(volume, t + .012);
  v.gain.exponentialRampToValueAtTime(.0001, t + length);
  o.connect(v).connect(audio.destination);
  o.start(t);
  o.stop(t + length + .05);
}
function chime(b, gain = 1) {
  const p = placeOf(b.slot) % 15;
  const f = 220 * 2 ** ((NOTES[p % 5] + 12 * Math.floor(p / 5)) / 12);
  tone(f, 1.6, .13 * gain);
  tone(f * 2.76, .7, .035 * gain);
  for (let i = 0; i < Math.min(6, b.txs); i++) tone(f * 4, .3, .04 * gain, 'triangle', .12 + i * .09);
}
const thud = (gain = 1) => tone(62, .5, .3 * gain, 'triangle');
$('sound').onclick = async () => {
  S.sound = !S.sound;
  if (S.sound) { audio ||= new AudioContext(); await audio.resume(); chime({ slot: 5, txs: 1 }); }
  $('sound').setAttribute('aria-pressed', S.sound);
  $('sound').textContent = S.sound ? 'Sound on' : 'Sound';
};

/* ---------- Alerts for tracked delegates ---------- */
function toast(text) {
  const n = el('p', '', text);
  $('toasts').append(n);
  while ($('toasts').children.length > 4) $('toasts').firstChild.remove();
  setTimeout(() => n.remove(), 12000);
}
function alertUser(text) {
  if (!S.watchHidden) return;
  toast(text);
  // Phones refuse this call from a plain page; the message on the page is then the only one.
  try { if (Notification.permission === 'granted') new Notification('Slotwatch', { body: text }); } catch { /* message already shown */ }
}
$('alerts').onclick = async () => {
  S.watchHidden = !S.watchHidden;
  $('alerts').setAttribute('aria-pressed', S.watchHidden);
  $('alerts').textContent = S.watchHidden ? 'Alerts on' : 'Alerts';
  if (!S.watchHidden) return;
  if ('Notification' in window && Notification.permission === 'default') await Notification.requestPermission().catch(() => {});
  const n = S.tracked.size;
  toast(n ? `You will hear when a delegate you track misses a slot, or gains or loses its seat. Keep this tab open. Tracking ${n}.` : 'Star a delegate in the table first. Alerts cover the delegates you track, while this tab is open.');
};

/* ---------- Wiring ---------- */
// The indexer needs a moment to take in a new block.
HOOKS.block.push(b => { if (opened === b.producer) setTimeout(() => opened === b.producer && loadEarned(b.producer), 3000); });
HOOKS.block.push(b => { if (S.sound && !FX.replay) chime(b); drawFreeze(); });
HOOKS.missed.push((slot, who) => {
  if (S.sound && !FX.replay) thud();
  if (who && S.tracked.has(who)) alertUser(`${nameOf(who)} missed its slot at ${clock(slotStart(slot))}`);
});
HOOKS.round.push((round, before) => {
  if (before) for (const a of S.tracked) {
    if (before.has(a) && !S.seated.has(a)) alertUser(`${nameOf(a)} lost its seat in round ${fmt(round)}`);
    if (!before.has(a) && S.seated.has(a)) alertUser(`${nameOf(a)} has a seat from round ${fmt(round)}`);
  }
  setTimeout(() => { drawRace(); drawShares(); runLazy(); }, 4000); // the delegate list is reloaded meanwhile
});
HOOKS.tick.push(drawMiles);
// Outside the live view, one line keeps the current forger in sight.
HOOKS.tick.push(() => {
  const slot = slotAt(now());
  put('mini', view === 'live' ? '' : `Round ${fmt(roundOf(slot))}, slot ${placeOf(slot) + 1}: ${nameOf(dueIn(slot)) || 'drawing the order'}`);
});
HOOKS.view.push(name => {
  if (name === 'finality') drawFreeze();
  if (name !== 'live' && FX.replay) stopReplay();
  if (name === 'live') put('mini', '');
});
HOOKS.ready.push(() => {
  drawRace();
  drawShares();
  drawFreeze();
  whenSeen(['delegates', 'state'], 6, loadMonth);
  whenSeen('race', 3, loadChanges);
  whenSeen('state', 1, loadEconomy);
  whenSeen('votes', 2, loadVotes);
  whenSeen('assets', 20, loadAssets);
});
let resizing;
addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(() => S.tip && drawFreeze(), 150); });
