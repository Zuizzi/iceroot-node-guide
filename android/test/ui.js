// Clicks through the app's screens, with test/standin.sh as the servers.
// In a browser, against dev/serve.py:  node test/ui.js http://127.0.0.1:8765/ui/index.html 127.0.0.1 USER SETTINGS [PICTURES]
// The same for the PC app, with the address that `iceroot_node_tool.pyw --serve PORT` prints.
// In the app on an emulator:           node test/ui.js device 10.0.2.2 USER SETTINGS [PICTURES]
// SETTINGS is a file from test/seed.py (password "a long password") that brings the SSH key; the app reads its own
// copy of it. PICTURES is a folder for screenshots.
const { chromium, _android } = require('playwright');
const assert = require('assert');
const [where, host, user, seed, pics] = process.argv.slice(2);
const device = where === 'device', PKG = 'io.github.zuizzi.nodetool';
let p;
(async () => {
  let b, phone;
  if (device) {
    [phone] = await _android.devices();
    p = await (await phone.webView({ pkg: PKG })).page();
    // no file dialogs here: device.sh goes through those once
    await p.evaluate(() => { const n = window.Native; window.stub = [];
      window.Native = new Proxy({}, { get: (_t, k) => (...a) => ['save', 'pick'].includes(k) ? window.stub.push([k, ...a]) : n[k](...a) }); });
  } else {
    b = await chromium.launch();
    p = await b.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: pics ? 2 : 1, colorScheme: 'dark' });
  }
  p.setDefaultTimeout(device ? 30000 : 12000);
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  p.on('console', m => m.type() === 'error' && !m.location().url.startsWith('https://api-testnet.') && errors.push(`${m.text()} ${m.location().url}`));
  const pic = async name => pics && (phone ?? p).screenshot({ path: `${pics}/${name}.png` });
  const yes = async () => { await p.waitForSelector('dialog[open] [data-yes]'); const t = await p.textContent('dialog'); await p.click('dialog [data-yes]'); return t; };
  const out = (text, ms = 30000) => p.waitForFunction(t => [...document.querySelectorAll('section:not([hidden]) [data-out]')].some(o => o.textContent.includes(t)), text, { timeout: ms });
  const call = (name, args) => p.evaluate(([n, a]) => ask(n, a), [name, args ?? {}]);
  const tab = t => p.click(`nav [data-go=${t}]`);
  if (!device) { await p.addInitScript(() => { window.stub = []; }); await p.goto(where); }
  // the SSH key comes from a file that the desktop tool made
  await p.waitForSelector('[data-pick=settings]');
  await p.evaluate(path => picked('settings', path, 'desktop.iceroot'), seed);
  await p.fill('dialog input', 'a long password'); await p.click('dialog [data-yes]');
  await p.waitForFunction(() => !document.querySelector('dialog input')); await yes();
  await p.waitForSelector('dialog >> text=/Settings imported/'); await yes();
  // two nodes that run. Each question and each result is a panel from below
  const idle = () => p.waitForFunction(() => !S.busy && !document.querySelector('.busy'), null, { timeout: 60000 });
  const open = async role => { await tab('home'); await p.click(`#h-body .r:has-text("${role}")`); await p.waitForSelector('#node:not([hidden]) .quick'); };
  const part = t => p.click(`#n-tabs [data-to=${t}]`);
  for (const [port, role] of [[2299, 'relay'], [2298, 'forger']]) {
    await tab('home'); await p.click('[data-menu-open=add]'); await p.click('dialog [data-go=add]');
    await p.fill('#a-host', host); await p.fill('#a-port', String(port)); await p.fill('#a-user', user);
    await p.selectOption('#a-role', role);
    await p.click('#a-go');
    assert.match(await yes(), /SHA256:/);
    await p.waitForSelector('#node:not([hidden]) .quick');
  }
  await p.waitForFunction(() => S.node?.checks?.find(c => c[0] === 'record')[2] === true);
  await p.click('[data-checks]'); await p.waitForSelector('text=Signing record is written');
  await pic('forger');
  // restart: asked with what it means for the slot, and the result is said
  await p.click('[data-call=restart]');
  const q0 = await (await p.waitForSelector('dialog[open]')).textContent(); assert.match(q0, /Restart the forger\?/);
  await p.click(q0.includes('Restart now') ? 'dialog [data-other]' : 'dialog [data-yes]');
  await p.waitForSelector('dialog >> text=/Forger restarted|needs a look/', { timeout: 60000 }); await pic('restarted');
  assert.match(await p.textContent('dialog'), /Forger restarted.*Running again after \d+ seconds/);
  await p.click('dialog [data-show]'); await p.waitForSelector('#log:not([hidden])'); await out('finished (exit 0)');
  // the live log, which stops when one leaves it
  await p.click('#l-head [data-call=logs]'); await out('Received new block'); await pic('log'); await p.click('[data-back]');
  await p.waitForFunction(() => screen === 'node' && S.node && !S.node.logs);
  // upgrade of both, from the forger's page
  await p.click('.quick [data-call=upgrade]');
  // GitHub's newest heartwood release, or the one given to dev/serve.py. GitHub answers a shared address only so often.
  const got = await (await p.waitForSelector('dialog[open] >> text=/is out|up to date|not done|No release/', { timeout: 60000 })).textContent();
  if (!got.includes('is out')) { console.log('SKIPPED the upgrade: ' + await p.textContent('dialog')); await yes(); }
  else {
    await yes();
    await p.waitForSelector('dialog >> text=/The forger stops first/');
    const q = await p.textContent('dialog'); await pic('upgrade');
    await p.click(q.includes('Upgrade now') ? 'dialog [data-other]' : 'dialog [data-yes]');
    await p.waitForSelector('dialog[open] >> text=/successful/', { timeout: 60000 });
    const t = await yes(); assert.match(t, /0.2.0-testnet.1 -> .*running/); assert.ok(!t.includes(host), t);
  }
  // terminal
  await p.click('[data-term]');
  await p.waitForFunction(() => term?.id);
  await p.waitForTimeout(500);
  await p.keyboard.type('echo $((6*7))x; stty size\n');
  await p.waitForFunction(() => { const x = term.x.buffer.active; let t = ''; for (let i = 0; i < x.length; i++) t += x.getLine(i).translateToString(true) + '\n'; return t.includes('\n42x\n') && t.includes(`\n${term.x.rows} ${term.x.cols}\n`); });
  await pic('terminal');
  await p.click('[data-back]');
  // the server part: the address shows only when asked; a wrong password is said; each node has its own log
  await part('server'); await pic('server');
  assert.ok(!(await p.innerText('body')).includes(`${user}@`)); await p.click('[data-address]'); assert.ok((await p.textContent('#n-body')).includes(`${user}@${host}`));
  await p.evaluate(() => scrollTo(0, 9999)); const at = await p.evaluate(() => scrollY);
  await p.click('#n-body [data-call=doctor]'); await out('finished (exit'); await idle();
  await p.click('[data-back]'); await p.waitForFunction(y => screen === 'node' && Math.abs(scrollY - y) < 3, at);
  await p.click('#n-body [data-call=reboot]'); await p.fill('dialog input', 'wrong password');
  await p.click(await p.$('dialog [data-other]') ? 'dialog [data-other]' : 'dialog [data-yes]');
  await p.waitForSelector('dialog >> text="Wrong password"', { timeout: 30000 }); await yes();
  await part('history'); await p.waitForSelector('text=Uptime');
  await p.click('#n-body [data-call=blocks]'); await out('finished', 60000).catch(() => {}); await idle(); await p.click('[data-back]');
  // the forger's validator, and one more; both in the live view (live testnet data)
  await tab('home');
  await p.waitForFunction(() => /Rank \d+ of \d+\s*Earned today(Est. )?[\d,.]+tROOT\s*Missed slots\d+/.test(document.querySelector('.own')?.textContent), null, { timeout: 45000 });
  assert.ok(!(await p.textContent('#home')).includes(host)); await pic('home');
  const mine = await p.textContent('.own b');
  await p.click('.own'); await p.waitForSelector('#validator:not([hidden]) .days', { timeout: 30000 }); await pic('validator');
  await p.click('[data-tab=validator][data-to=seat]'); await p.waitForSelector('text=Slots filled'); await pic('seat');
  await tab('home'); await p.click('[data-menu-open=add]'); await p.click('dialog [data-call=track]');
  await p.waitForSelector('dialog input'); await p.fill('dialog input', 'no such validator'); await p.click('dialog [data-yes]');
  assert.match(await (await p.waitForSelector('dialog .err:not([hidden])')).textContent(), /No validator/); await p.click('dialog [data-no]');
  const sw = await (await p.waitForSelector('#slotwatch iframe', { state: 'attached' })).contentFrame();
  await sw.waitForFunction(() => /^[\d,]+$/.test(document.querySelector('#sHeight')?.textContent), null, { timeout: 45000 });   // read before the screen is opened
  assert.strictEqual(await sw.evaluate(() => S.paused), true);
  await tab('slotwatch'); await sw.waitForFunction(() => !S.paused && document.querySelector('#cv').clientWidth > 200); await pic('live');
  for (const [v, a] of [['seats', '#race'], ['network', '#freeze']]) { await sw.click(`#views [href="#/${v}"]`); await sw.waitForSelector(a); await pic('live-' + v); }
  const more = await sw.evaluate(m => [...S.vals.values()].find(v => v.name !== m).name, mine);
  await tab('settings'); await p.click('[data-go=tracked]'); await p.click('#tracked [data-call=track]'); await p.waitForSelector('dialog input'); await p.fill('dialog input', more); await p.click('dialog [data-yes]');
  await p.waitForFunction(n => screen === 'validator' && S.validator?.names.length === 2 && S.validator.card.name === n, more);
  await p.click('[data-tab=validator][data-to=seat]'); await p.click('#validator [data-watch]');
  await sw.waitForFunction(n => document.querySelector('#dlg[open] h2')?.textContent === n, more);
  assert.strictEqual(await sw.evaluate(() => S.tracked.size >= 2 && !S.paused), true);
  assert.deepStrictEqual(await p.evaluate(() => [back(), screen]), [true, 'validator']);
  await p.click('#validator [data-call=untrack]'); await p.waitForFunction(() => S.validator?.names.length === 1);
  // the relay
  await open('Relay'); assert.match(await p.textContent('#n-top'), /41,250/); await pic('relay');
  const logs = await p.evaluate(async () => { await ask('open', { name: nodeName }); return (await ask('state', { screen: 'log' })).out.lines.map(l => l[0]).join('\n'); });
  assert.ok(!/forger active|Doctor|Received new block/.test(logs), 'the relay\'s log has lines of the forger');
  await part('history'); await p.waitForSelector('.chart'); await p.click('[data-tab=days][data-to="7"]'); await p.waitForSelector('.chart'); await pic('history');
  await part('server'); await p.click('#n-body [data-call=health]'); await out('finished (exit'); await idle(); await p.click('[data-back]');
  // voter rewards: a preview from live data, then the real installation when the stand-in's user may use sudo
  await tab('validator'); await p.click('[data-tab=validator][data-to=voters]'); await p.waitForSelector('text=Not set up');
  await p.click('#validator [data-call=payout_refresh]'); await p.waitForFunction(() => S.validator.pay.reading); await p.waitForFunction(() => !S.validator.pay.reading && /^Checked \d/.test(document.querySelector('#validator [data-again]').textContent), null, { timeout: 30000 });
  await p.click('[data-call=payout_preview]'); await p.waitForSelector('dialog input'); assert.strictEqual(await p.inputValue('dialog input'), '25'); await p.click('dialog [data-yes]');
  await out('25% for the voters', 90000); await out('From the payout wallet'); await idle(); await pic('payout-preview'); await p.click('[data-back]');
  if (process.env.SUDO_PASSWORD) {
    await p.click('[data-call=payout_settings]'); await p.fill('[data-k=password]', process.env.SUDO_PASSWORD);
    await p.fill('[data-k=limit]', 'much'); await p.click('dialog [data-yes]');
    assert.match(await (await p.waitForSelector('dialog .err:not([hidden])')).textContent(), /number of tROOT/);
    await p.fill('[data-k=limit]', '200'); assert.strictEqual(await p.inputValue('[data-k=alert]'), '100'); await p.fill('[data-k=alert]', '150'); await p.selectOption('[data-k=mode]', 'live'); await p.click('dialog [data-yes]');
    await p.waitForFunction(() => /declared with this payout wallet/.test(document.querySelector('dialog .err').textContent));
    await p.selectOption('[data-k=mode]', 'preview'); await pic('payout-settings'); await p.click('dialog [data-yes]');
    await p.waitForSelector('dialog >> text=/Recovery phrase:/', { timeout: 90000 });
    const [, address, phrase] = /Payout address:\s+(tice1\w+)\s+Recovery phrase:\s+((?:[a-z]+ ){23}[a-z]+)/.exec(await yes());
    await p.waitForFunction(a => document.querySelector('#pay-addr')?.textContent === a, address);
    assert.ok(!(await p.evaluate(() => ask('state', { screen: 'log' }).then(s => JSON.stringify(s.out)))).includes(phrase));
    // the stand-in's validator has declared no share (android.yml picks such a one)
    assert.match(await p.textContent('#validator'), /One step left: declare your share/);
    await idle(); await pic('payout');
    await p.click('[data-payouts]'); await p.waitForSelector('#p-head >> text=/No payout yet/', { timeout: 30000 }); await p.click('[data-back]');
  } else console.log('SKIPPED the payout setup: no SUDO_PASSWORD');
  await open('Relay'); await part('server'); await p.click('[data-backup]'); await p.click('dialog >> text="Node key"');
  await p.waitForFunction(() => window.stub?.some(s => s[0] === 'save' && s[2] === 'node.key')); await idle();
  await p.click('#n-body [data-call=reset_db]'); await p.waitForSelector('dialog input'); await p.fill('dialog input', 'no'); await p.click('dialog [data-yes]');
  await p.waitForSelector('dialog .err:not([hidden])'); await p.click('dialog [data-no]');
  // the way to a validator
  await tab('settings'); await p.click('#settings [data-go=guide]'); await pic('guide');
  await p.click('#v-tabs [data-to=checks]'); await p.click('#v-acts [data-call=v_proof]'); await out('chain id 17668'); await idle();
  await p.click('#v-tabs [data-to=text]'); await p.selectOption('#v-view', '3'); await p.waitForFunction(() => document.querySelector('#v-pre').textContent.includes('Upgrade order'));
  // settings: every page, then a file for another device, and back
  await tab('settings'); await pic('settings');
  assert.deepStrictEqual(await p.evaluate(() => [...document.querySelectorAll('#settings [data-net] option')].map(o => [o.value, o.disabled])), [['testnet', false], ['mainnet', true]]);
  assert.match((await call('add_node', { host, port: 22, user, role: 'relay', network: 'mainnet' })).error, /not open/);
  for (const t of ['alerts', 'countdown', 'sshkey', 'about']) { await p.click(`#settings [data-go=${t}]`); await p.waitForSelector(`#${t}:not([hidden]) .card`); await pic(t); await p.click('[data-back]'); }
  // no label of the menu runs into the next one, on a small phone with large letters
  if (!device) {
    await p.setViewportSize({ width: 320, height: 640 }); await p.addStyleTag({ content: 'nav button{font-size:16.9px!important}' });
    assert.ok(await p.evaluate(() => [...document.querySelectorAll('nav span')].every((s, i, a) => s.scrollWidth <= s.clientWidth + 1 && (!i || a[i - 1].getBoundingClientRect().right <= s.getBoundingClientRect().left))));
    await p.setViewportSize({ width: 390, height: 844 });
  }
  await p.click('#settings [data-go=move]'); await p.click('text="Export settings"'); await p.waitForSelector('dialog input');
  await p.fill('dialog input >> nth=0', 'short'); await p.fill('dialog input >> nth=1', 'short'); await p.click('dialog [data-yes]');
  assert.match(await (await p.waitForSelector('dialog .err:not([hidden])')).textContent(), /at least 10/);
  for (const i of [0, 1]) await p.fill(`dialog input >> nth=${i}`, 'a long password');
  await p.click('dialog [data-yes]');
  const saved = await p.waitForFunction(() => window.stub.find(s => s[0] === 'save' && s[2].endsWith('.iceroot'))).then(h => h.jsonValue());
  await call('open', { name: `${user}@${host}:2298` });
  await call('remove', { sure: true });
  await p.evaluate(([, path, name]) => picked('settings', path, name), saved);
  await p.fill('dialog input', 'a long password'); await p.click('dialog [data-yes]');
  await p.waitForSelector('dialog >> text=/New forger/'); await pic('import'); await p.click('dialog [data-yes]');
  await p.waitForSelector('dialog >> text=/1 node added, 1 updated/'); await yes();
  await p.waitForFunction(() => document.querySelectorAll('#h-body [data-open]').length === 2);
  // setup: page by page, the form is kept, a wrong login is said plainly
  await p.click('[data-menu-open=add]'); await p.click('dialog [data-setup=relay]');
  await p.click('[data-next]'); await p.waitForSelector('#toast:not([hidden])');
  await p.fill('[data-f=host]', host); await p.fill('[data-f=port]', '2299'); await p.fill('[data-f=rootpw]', 'x'); await pic('setup'); await p.click('[data-next]');
  await p.fill('[data-f=user]', 'node'); await p.fill('[data-f=pw1]', 'password1'); await p.fill('[data-f=pw2]', 'password2');
  await p.click('[data-next]'); assert.match(await yes(), /not the same/);
  await p.evaluate(() => back()); assert.strictEqual(await p.isVisible('[data-f=host]'), true); await p.click('[data-next]');
  await p.fill('[data-f=pw2]', 'password1'); await p.click('[data-next]'); await p.waitForFunction(() => /fresh VPS/.test(document.querySelector('#s-plan').textContent)); await pic('setup-check');
  await p.click('[data-start]');
  await p.waitForSelector('text=/Stopped at step 1/'); await pic('setup-stopped');
  await p.click('text=Forget and start over'); await yes();
  await p.waitForFunction(() => document.querySelector('[data-f=host]')?.value === '');
  assert.deepStrictEqual(errors, []);
  console.log('ok');
  await (b ?? phone).close();
})().catch(async e => {
  console.error(String(e).split("Call log")[0], e.stack?.match(/ui.js:\d+/g), await p?.evaluate(() => (document.querySelector('dialog[open]')?.textContent ?? '') + '\n' + [...document.querySelectorAll('section:not([hidden]) [data-out]')].map(o => o.textContent.slice(-600)).join('\n')).catch(String));
  process.exit(1); });
