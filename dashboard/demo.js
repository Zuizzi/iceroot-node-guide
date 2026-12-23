'use strict';
/* A made-up chain with the same answers as the testnet API, loaded only with ?demo in the address. */
window.slotwatchDemo = CONFIG => {
  const N = CONFIG.seats;
  const hash = n => { let x = Math.imul(n ^ 0x9e3779b9, 0x85ebca6b); x ^= x >>> 13; x = Math.imul(x, 0xc2b2ae35); return (x ^ x >>> 16) >>> 0; };
  const hex = n => hash(n).toString(16).padStart(8, '0').repeat(8);
  const A = 'aurora birch cobalt drift ember fjord glacier harbor isbre juniper kelp larch moraine nordlys osprey pebble quartz rime sleet tundra umber vesper willow yarrow zephyr'.split(' ');
  const B = ['', 'node', 'forge', 'works'];
  const vals = Array.from({ length: 71 }, (_, i) => ({
    name: A[i % 25] + B[Math.floor(i / 25)], address: `tice1demo${hex(i + 7).slice(0, 50)}`, status: i > 68 ? 'resigned_temporary' : 'active', registration_height: 1,
    ranking: { rank: i > 68 ? undefined : i + 1, vote_weight: String(BigInt(910000 - i * 11800 + hash(i) % 9000) * 10n ** 18n), voters: 140 - i + hash(i) % 30 },
    attestation: i % 9 === 4 ? undefined : { round: 1, software_version: i % 7 === 3 ? '0.2.0' : '0.2.1', release: i % 7 === 3 ? 'v0.2.0-testnet.1' : 'v0.2.1-testnet.1' },
    terms: i % 3 ? undefined : { share_basis_points: 5000, interval_days: 7 },
  }));
  const orderOf = round => {
    const o = vals.slice(0, N);
    for (let i = N - 1; i > 0; i--) { const j = hash(round * 97 + i) % (i + 1); [o[i], o[j]] = [o[j], o[i]]; }
    return o;
  };
  const slotAt = ms => Math.floor((ms - CONFIG.epochMs) / CONFIG.slotMs);
  const round = slot => 1 + Math.floor(slot / N);
  const producer = slot => orderOf(round(slot))[slot % N];
  const missed = slot => hash(slot * 31) % 1000 < (vals.indexOf(producer(slot)) % 17 === 5 ? 550 : 12);
  const start = slotAt(Date.now()) - 900;
  const chain = [];
  const gaps = [];
  let next = start;
  const grow = () => {
    for (const end = slotAt(Date.now() - 900); next <= end; next++) missed(next) ? gaps.push(next) : chain.push({ height: 100000 + chain.length, slot: next });
  };
  const id = b => ({ index: b.height, hash: hex(b.height) });
  const ts = slot => CONFIG.epochMs + slot * CONFIG.slotMs;
  const txs = b => { const x = hash(b.height * 13) % 100; return x < 62 ? 0 : x < 90 ? 1 + x % 4 : 5 + x % 14; };
  const TYPES = ['TRANSFER', 'TRANSFER', 'TRANSFER', 'VOTE', 'TRANSFER', 'BURN', 'NAME_REGISTER'];
  const block = b => ({
    block_identifier: id(b), parent_block_identifier: id({ height: b.height - 1 }), timestamp: ts(b.slot),
    transactions: Array.from({ length: txs(b) }, (_, i) => ({ metadata: { kind: 'transaction', type_name: TYPES[hash(b.height + i * 7) % 7], sender: `tice1demo${hex(b.height + i)}` } })),
    metadata: { producer: producer(b.slot).address, number_of_transactions: txs(b), round: round(b.slot) },
  });
  const who = v => ({ name: v.name, address: v.address });
  const page = (all, { offset = 0, limit = 100 }) => ({ rows: all.slice(offset, offset + limit), total_count: all.length, ...(offset + limit < all.length ? { next_offset: offset + limit } : {}) });

  return async (base, path, q) => {
    await new Promise(r => setTimeout(r, 60 + Math.random() * 120));
    grow();
    const tip = chain[chain.length - 1];
    const stamp = { block_identifier: id(tip), timestamp: ts(tip.slot) };
    const target = vals.find(v => v.address === q.validator_identifier?.address);
    switch (path) {
      case '/network/configuration': return { epoch_unix: CONFIG.epochMs / 1000, milestone: { blockTime: CONFIG.slotMs / 1000 } };
      case '/network/status': return { current_block_identifier: id(tip), current_block_timestamp: ts(tip.slot), metadata: { round: round(tip.slot), seats: N, finalized_height: tip.height - 71 - tip.slot % 5 } };
      case '/finality/stall': return { ...stamp, enforced: true, level: 'ok', rounds_since_progress: 0 };
      case '/finality/election': return { ...stamp, enforced: true, round: round(tip.slot), change: { entering: vals[N].address, leaving: vals[N - 1].address } };
      case '/mempool': return { total_count: hash(tip.height) % 5 };
      case '/block': {
        const b = q.block_identifier.index ? chain[q.block_identifier.index - 100000] : tip;
        return { block: block(b) };
      }
      case '/round/validators': return { ...stamp, round: round(tip.slot), seats: N, validators: orderOf(round(tip.slot)).map((v, i) => ({ ...who(v), rank: vals.indexOf(v) + 1, forging_position: i })) };
      case '/validator/list': { const p = page(vals, q); return { ...stamp, validators: p.rows, total_count: p.total_count, next_offset: p.next_offset }; }
      case '/search/blocks': {
        const p = page(chain.filter(b => b.height <= (q.max_block ?? Infinity) && b.height >= (q.min_block ?? 0) && (!target || producer(b.slot) === target)).reverse(), q);
        return { ...stamp, blocks: p.rows.map(b => ({ block_identifier: id(b), timestamp: ts(b.slot), producer: producer(b.slot).address, round: round(b.slot), number_of_transactions: txs(b), forger_payout: String(1710000000000000000n + BigInt(txs(b)) * 990000000000000n) })), total_count: p.total_count, next_offset: p.next_offset };
      }
      case '/search/missed-slots': {
        const p = page(gaps.filter(s => ts(s) >= (q.min_time_ms ?? 0) && (!target || producer(s) === target)).reverse(), q);
        return { ...stamp, missed_slots: p.rows.map(s => ({ slot: s, time_ms: ts(s), validator: who(producer(s)) })), next_offset: p.next_offset };
      }
      case '/validator/reliability': { const m = 3 + hash(vals.indexOf(target)) % 60; return { ...stamp, windows: [{ days: 30, produced: 2300 - m, missed: m }] }; }
      case '/validator/declarations': return { ...stamp, declarations: [], ...(vals.indexOf(target) % 2 ? {} : { current: { operator: 'Example Operator', host: 'Example Hosting', country: 'HR' } }) };
      case '/validator/snapshot': {
        const p = page(vals, q);
        return { ...stamp, next_offset: p.next_offset, validators: p.rows.map((v, i) => { const m = 3 + hash(i) % 110; return { ...who(v), production: { forged: 2300 - m, assigned: 2300 }, declarations: i % 2 ? undefined : { operator: 'Example Operator', host: ['Example Hosting', 'North Servers', 'Polar Cloud'][i % 3], country: ['HR', 'DE', 'FI', 'NO'][i % 4], complete: true } }; }) };
      }
      case '/finality/rounds': { const r = q.min_round; return { ...stamp, rounds: [{ round: r, change: hash(r) % 3 ? null : { entering: vals[N + hash(r) % 5].address, leaving: vals[N - 1 - hash(r) % 4].address } }] }; }
      case '/search/votes': return { ...stamp, votes: Array.from({ length: 7 }, (_, i) => ({ timestamp: Date.now() - (i * i + 1) * 900000, voter: `tice1demo${hex(i + 900)}`, votes: Array(i === 4 ? 0 : 20 + i * 3).fill({}) })) };
      case '/asset': { const e = 10n ** 18n; const made = BigInt(tip.height) * 2n; return { ...stamp, asset: { counters: { burned: String(11076n * e) }, supply: String((100000000n + made - 11076n) * e), root: { block_rewards: String(made * e), burned_fees: String(11009n * e), donations: String(made / 10n * e) } } }; }
      case '/asset/list': return { ...stamp, total_count: 4, assets: ['Example Coin', 'Demo Points', 'Sample Token'].map((name, i) => ({ name, currency: { symbol: ['EXC', 'DEMO', 'SMPL'][i], decimals: 2 }, supply: String(10 ** (8 + i)), supply_policy: 'fixed' })) };
      default: throw new Error(`The simulation has no ${path}`);
    }
  };
};
