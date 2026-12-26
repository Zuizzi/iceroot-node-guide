// Clicks through the app's screens in a browser: dev/serve.py with an empty folder, and test/standin.sh as the servers.
// Usage: node test/ui.js URL USER [FOLDER_FOR_PICTURES]. The app's SSH key has to open the stand-ins.
const { chromium } = require('playwright');
const assert = require('assert');
const [url, user, pics] = process.argv.slice(2);
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: pics ? 2 : 1, colorScheme: 'dark' });
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  p.on('console', m => m.type() === 'error' && errors.push(m.text()));
  const pic = async name => pics && p.screenshot({ path: `${pics}/${name}.png` });
  const yes = async () => { await p.waitForSelector('dialog[open] [data-yes]'); const t = await p.textContent('dialog'); await p.click('dialog [data-yes]'); return t; };
  const out = (text, ms = 30000) => p.waitForFunction(t => [...document.querySelectorAll('section:not([hidden]) [data-out]')].some(o => o.textContent.includes(t)), text, { timeout: ms });
  const call = (name, args) => p.evaluate(([n, a]) => ask(n, a), [name, args ?? {}]);
  const tab = t => p.click(`nav [data-go=${t}]`);
  await p.goto(url);
  // two nodes that run
  for (const [port, role] of [[2299, 'relay'], [2298, 'forger']]) {
    await tab('home');
    await p.waitForSelector(role === 'relay' ? '[data-pick=settings]' : '.card');
    await p.click('[data-go=add]');
    await p.fill('#a-host', '127.0.0.1'); await p.fill('#a-port', String(port)); await p.fill('#a-user', user);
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
  await out('Upgrade available');
  await p.waitForSelector('text=/Upgrade both to/');
  await p.click('text=/Upgrade both to/');
  const q = await p.waitForSelector('dialog[open]').then(d => d.textContent());
  assert.match(q, /The forger stops first/);
  await p.click(q.includes('Upgrade now') ? 'dialog [data-other]' : 'dialog [data-yes]');
  await p.waitForSelector('dialog[open] >> text=/successful/', { timeout: 60000 });
  assert.match(await yes(), /0.2.0-testnet.1 -> .*running/);
  // terminal
  await p.click('[data-term]');
  await p.waitForFunction(() => term?.id);
  await p.waitForTimeout(500);
  await p.keyboard.type('echo $((6*7))x; stty size\n');
  await p.waitForFunction(() => { const x = term.x.buffer.active; let t = ''; for (let i = 0; i < x.length; i++) t += x.getLine(i).translateToString(true) + '\n'; return t.includes('\n42x\n') && t.includes(`\n${term.x.rows} ${term.x.cols}\n`); });
  await pic('terminal');
  await p.click('[data-back]');
  // the relay
  await tab('home'); await p.waitForSelector('.card'); await p.waitForTimeout(1500); await pic('home');
  await p.click('.card >> nth=0'); await p.waitForSelector('.chart'); await pic('relay');
  assert.match(await p.textContent('#n-head'), /41,250/);
  await p.click('[data-call=health]'); await out('finished (exit');
  await p.waitForFunction(() => !document.querySelector('.busy'));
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
  await call('open', { name: `${user}@127.0.0.1:2298` });
  await call('remove', { sure: true });
  await p.evaluate(([, path, name]) => picked('settings', path, name), saved);
  await p.fill('dialog input', 'a long password'); await p.click('dialog [data-yes]');
  await p.waitForSelector('dialog >> text=/New forger/'); await pic('import'); await p.click('dialog [data-yes]');
  await p.waitForSelector('dialog >> text=/1 node added, 1 updated/'); await yes();
  await p.waitForFunction(() => document.querySelectorAll('.card').length === 2);
  // setup: the form is kept, a wrong login is said plainly
  await p.click('[data-setup=relay]'); await p.fill('[data-f=host]', '127.0.0.1'); await p.fill('[data-f=port]', '2299'); await p.fill('[data-f=user]', 'node');
  await p.fill('[data-f=rootpw]', 'x'); await p.fill('[data-f=pw1]', 'password1'); await p.fill('[data-f=pw2]', 'password2');
  await p.click('[data-start]'); assert.match(await yes(), /not the same/);
  await p.fill('[data-f=pw2]', 'password1'); await pic('setup'); await p.click('[data-start]'); assert.match(await yes(), /fresh VPS/);
  await p.waitForSelector('text=Stopped at step 1');
  await p.click('text=Forget and start over'); await yes();
  await p.waitForFunction(() => document.querySelector('[data-f=host]')?.value === '');
  assert.deepStrictEqual(errors, []);
  console.log('ok');
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
