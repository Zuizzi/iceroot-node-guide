// Clicks through the app's screens, with test/standin.sh as the servers.
// In a browser, against dev/serve.py:  node test/ui.js http://127.0.0.1:8765/ 127.0.0.1 USER SETTINGS [PICTURES]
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
  if (!device) await p.goto(where);
  // the SSH key comes from a file that the desktop tool made
  await p.waitForSelector('[data-pick=settings]');
  await p.evaluate(path => picked('settings', path, 'desktop.iceroot'), seed);
  await p.fill('dialog input', 'a long password'); await p.click('dialog [data-yes]');
  await p.waitForSelector('dialog >> text=/Import/'); await yes();
  await p.waitForSelector('dialog >> text=/Settings imported/'); await yes();
  // two nodes that run
  for (const [port, role] of [[2299, 'relay'], [2298, 'forger']]) {
    await tab('home');
    await p.waitForSelector(role === 'relay' ? '[data-pick=settings]' : '#h-cards .card');
    await p.click('[data-go=add]');
    await p.fill('#a-host', host); await p.fill('#a-port', String(port)); await p.fill('#a-user', user);
    await p.selectOption('#a-role', role);
    await p.click('#a-go');
    assert.match(await yes(), /SHA256:/);
    await p.waitForSelector('#node:not([hidden]) #n-acts button');
  }
  await p.waitForFunction(() => document.querySelector('#n-body')?.textContent.includes('Signing record is written'));
  await pic('forger');
  // restart, and the wait for a safe moment
  await p.click('[data-call=restart]');
  assert.match(await yes(), /Restart the forger now/);
  await out('finished (exit 0)');
  await p.waitForFunction(() => !document.querySelector('.busy'));
  // logs
  await p.click('[data-call=logs]'); await out('Received new block'); await p.click('text=Stop live logs'); await out('live logs stopped');
  // upgrade of both, from the forger's page
  await p.click('text=Check for upgrade');
  // GitHub's newest heartwood release, or the one given to dev/serve.py. GitHub answers a shared address only so often.
  const got = await p.waitForFunction(() => /Upgrade available|HTTP Error (403|429)|urlopen error/.exec(document.querySelector('section:not([hidden]) [data-out]').textContent)?.[0]);
  if (await got.jsonValue() !== 'Upgrade available') console.log('SKIPPED the upgrade: GitHub did not answer');
  else {
    await p.waitForSelector('text=/Upgrade both to/');
    await p.click('text=/Upgrade both to/');
    const q = await p.waitForSelector('dialog[open]').then(d => d.textContent());
    assert.match(q, /The forger stops first/);
    await p.click(q.includes('Upgrade now') ? 'dialog [data-other]' : 'dialog [data-yes]');
    await p.waitForSelector('dialog[open] >> text=/successful/', { timeout: 60000 });
    assert.match(await yes(), /0.2.0-testnet.1 -> .*running/);
  }
  // terminal
  await p.click('[data-term]');
  await p.waitForFunction(() => term?.id);
  await p.waitForTimeout(500);
  await p.keyboard.type('echo $((6*7))x; stty size\n');
  await p.waitForFunction(() => { const x = term.x.buffer.active; let t = ''; for (let i = 0; i < x.length; i++) t += x.getLine(i).translateToString(true) + '\n'; return t.includes('\n42x\n') && t.includes(`\n${term.x.rows} ${term.x.cols}\n`); });
  await pic('terminal');
  await p.click('[data-back]');
  // the forger's validator on the start screen, and one more; both in Slotwatch (live testnet data)
  await tab('home');
  await p.waitForFunction(() => /Rank\d+.*Slot this round.*Missed slots\d+/.test(document.querySelector('#h-own .card')?.textContent), null, { timeout: 45000 });
  const mine = await p.textContent('#h-own .card b'), other = await p.evaluate(m => ask('state').then(s => s.own.length === 1 && m), mine);
  assert.strictEqual(other, mine);
  await p.click('[data-call=track]'); await p.fill('dialog input', 'no such validator'); await p.click('dialog [data-yes]');
  assert.match(await (await p.waitForSelector('dialog .err:not([hidden])')).textContent(), /No validator/); await p.click('dialog [data-no]');
  await tab('slotwatch');
  const sw = await (await p.waitForSelector('#slotwatch iframe')).contentFrame();
  await sw.waitForFunction(() => /^[\d,]+$/.test(document.querySelector('#sHeight')?.textContent), null, { timeout: 45000 });
  const more = await sw.evaluate(m => [...S.vals.values()].find(v => v.name !== m).name, mine);
  await pic('slotwatch');
  await tab('home'); await p.click('[data-call=track]'); await p.fill('dialog input', more); await p.click('dialog [data-yes]');
  await p.waitForFunction(() => document.querySelectorAll('#h-own .card').length === 2);
  assert.strictEqual(await sw.evaluate(() => S.paused), true);
  await p.click('#h-own .card >> nth=1');
  await sw.waitForFunction(n => document.querySelector('#dlg[open] h2')?.textContent === n, more);
  assert.strictEqual(await sw.evaluate(() => S.tracked.size >= 2 && !S.paused), true);
  assert.deepStrictEqual(await p.evaluate(() => [back(), screen]), [true, 'home']);
  await tab('settings'); await p.click('text=/Stop tracking/'); await tab('home');
  await p.waitForFunction(() => document.querySelectorAll('#h-own .card').length === 1);
  // the relay
  await tab('home'); await p.waitForSelector('.card'); await p.waitForTimeout(1500); await pic('home');
  await p.click('#h-cards .card >> nth=0'); await p.waitForSelector('.chart'); await pic('relay');
  assert.match(await p.textContent('#n-head'), /41,250/);
  await p.click('[data-call=health]'); await out('finished (exit');
  await p.waitForFunction(() => !document.querySelector('.busy'));
  // voter rewards: a preview from live data, then the real installation when the stand-in's user may use sudo
  await p.click('[data-call=payout_preview]'); assert.strictEqual(await p.inputValue('dialog input'), '25'); await p.click('dialog [data-yes]');
  await out('25% for the voters', 90000); await out('From the payout wallet');
  await p.waitForFunction(() => !document.querySelector('.busy'));
  assert.match(await p.textContent('#n-pay'), /Not set up/);
  await p.evaluate(() => document.querySelector('#n-pay').scrollIntoView()); await pic('payout-preview');
  if (process.env.SUDO_PASSWORD) {
    await p.click('[data-call=payout_settings]'); await p.fill('[data-k=password]', process.env.SUDO_PASSWORD);
    await p.fill('[data-k=limit]', 'much'); await p.click('dialog [data-yes]');
    assert.match(await (await p.waitForSelector('dialog .err:not([hidden])')).textContent(), /number of ROOT/);
    await p.fill('[data-k=limit]', '200'); await p.selectOption('[data-k=mode]', 'live'); await p.click('dialog [data-yes]');
    await p.waitForFunction(() => /declared with this payout wallet/.test(document.querySelector('dialog .err').textContent));
    await p.selectOption('[data-k=mode]', 'preview'); await pic('payout-settings'); await p.click('dialog [data-yes]');
    await p.waitForSelector('dialog >> text=/Recovery phrase:/', { timeout: 90000 });
    const [, address, phrase] = /Payout address:\s+(tice1\w+)\s+Recovery phrase:\s+((?:[a-z]+ ){23}[a-z]+)/.exec(await yes());
    await p.waitForFunction(a => document.querySelector('#pay-addr')?.textContent === a, address);
    assert.ok(!(await p.textContent('#n-out')).includes(phrase));
    // the validator is a random one: it has declared no share yet, or one with a payout address of its own
    assert.match(await p.textContent('#n-pay'), /One step left: declare your share|Needs you\s*Your declared payout address is not this payout wallet/);
    await p.waitForFunction(() => !document.querySelector('.busy')); await pic('payout');
  } else console.log('SKIPPED the payout setup: no SUDO_PASSWORD');
  await p.click('text=Save node key'); await p.waitForFunction(() => window.stub?.some(s => s[0] === 'save' && s[2] === 'node.key'));
  await p.click('text=Reset database'); await p.fill('dialog input', 'no'); await p.click('dialog [data-yes]');
  await p.waitForSelector('dialog .err:not([hidden])'); await p.click('dialog [data-no]');
  // validator
  await tab('validator'); await p.waitForSelector('#v-pre:not(:empty)'); await p.click('text=Check sync proof'); await out('chain id 17668');
  await p.waitForFunction(() => !document.querySelector('.busy')); await p.selectOption('#v-view', '3'); await p.waitForFunction(() => document.querySelector('#v-pre').textContent.includes('Upgrade order')); await pic('validator');
  // settings: a file for another device, and back
  await tab('settings'); await p.waitForSelector('text=Export settings'); await pic('settings');
  await p.click('#settings >> text="Export settings"');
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
  await p.waitForFunction(() => document.querySelectorAll('#h-cards .card').length === 2);
  // setup: the form is kept, a wrong login is said plainly
  await p.click('[data-setup=relay]'); await p.fill('[data-f=host]', host); await p.fill('[data-f=port]', '2299'); await p.fill('[data-f=user]', 'node');
  await p.fill('[data-f=rootpw]', 'x'); await p.fill('[data-f=pw1]', 'password1'); await p.fill('[data-f=pw2]', 'password2');
  await p.click('[data-start]'); assert.match(await yes(), /not the same/);
  await p.fill('[data-f=pw2]', 'password1'); await pic('setup'); await p.click('[data-start]'); assert.match(await yes(), /fresh VPS/);
  await p.waitForSelector('text=Stopped at step 1');
  await p.click('text=Forget and start over'); await yes();
  await p.waitForFunction(() => document.querySelector('[data-f=host]')?.value === '');
  assert.deepStrictEqual(errors, []);
  console.log('ok');
  await (b ?? phone).close();
})().catch(async e => {
  console.error(String(e).split("Call log")[0], e.stack?.match(/ui.js:\d+/g), await p?.evaluate(() => (document.querySelector('dialog[open]')?.textContent ?? '') + '\n' + [...document.querySelectorAll('section:not([hidden]) [data-out]')].map(o => o.textContent.slice(-600)).join('\n')).catch(String));
  process.exit(1); });
