// One part of windows.ps1, in the running app's window.
const { chromium } = require('playwright-core');
const assert = require('assert');
(async () => {
  let b;
  for (let i = 0; !b; i++) b = await chromium.connectOverCDP('http://127.0.0.1:9222').catch(async e => { if (i > 20) throw e; await new Promise(ok => setTimeout(ok, 1000)); });
  const pages = () => b.contexts().flatMap(c => c.pages());
  let p;
  for (let i = 0; !p && i < 60; i++) { p = pages().find(x => x.url().includes('/ui/index.html')); if (!p) await new Promise(ok => setTimeout(ok, 500)); }
  p.setDefaultTimeout(20000);
  const yes = async () => { await p.waitForSelector('dialog[open] [data-yes]'); const t = await p.textContent('dialog'); await p.click('dialog [data-yes]'); return t; };
  const pic = n => p.screenshot({ path: `pictures/${n}.png` });
  const settings = async page => { await p.click('nav [data-go=settings]'); await p.click(`#settings [data-go=${page}]`); await p.waitForSelector(`#${page}:not([hidden]) .card`); };
  const flip = async (a, on) => { if (await p.isChecked(`[data-a=${a}]`) !== on) await p.click(`[data-a=${a}]`); await p.waitForFunction(([k, v]) => (k === 'countdown' ? S.settings.countdown : S.settings.alerts[k]) === v, [a, on]); };
  const parts = {
    async first() {
      await p.waitForSelector('#h-body [data-open]');        // the node of the old version's settings
      assert.strictEqual(await p.evaluate(() => S.desktop), true);
      assert.ok(!p.url().includes('#'), 'the key stays in the address');
      assert.ok(await p.evaluate(() => document.fonts.check('16px Saira') && getComputedStyle(document.querySelector('nav')).flexDirection === 'column'));
      assert.ok(await p.evaluate(() => outerWidth <= window.screen.availWidth && outerHeight <= window.screen.availHeight && screenX >= 0 && screenX + outerWidth <= window.screen.availWidth + 1), 'not all of it is on the screen');
      await pic('home');
      await p.click('[data-menu-open=add]'); await p.click('dialog [data-call=track]'); await p.fill('dialog input', 'zuizzi'); await p.click('dialog [data-yes]');
      await p.waitForFunction(() => screen === 'validator' && S.validator?.card?.name === 'zuizzi', null, { timeout: 60000 });
      await p.waitForFunction(() => S.validator.earned, null, { timeout: 60000 }); await pic('validator');
      await p.click('nav [data-go=slotwatch]');
      const f = await (await p.waitForSelector('#slotwatch iframe')).contentFrame();
      await f.waitForFunction(() => /^[\d,]+$/.test(document.querySelector('#sHeight')?.textContent), null, { timeout: 60000 }); await p.waitForTimeout(3000); await pic('live');
      await settings('about'); await p.click('[data-news]'); await p.waitForFunction(() => document.querySelector('#t-text').textContent.includes('2.7.0')); await p.keyboard.press('Escape');
      await p.waitForSelector('#about:not([hidden])');
    },
    async 'countdown-on'() { await settings('countdown'); await flip('countdown', true); },
    async 'countdown-off'() {
      const m = pages().find(x => x.url().includes('mini.html')); assert.ok(m, 'no small page'); await m.waitForFunction(() => document.querySelector('.big')?.textContent && document.querySelectorAll('.strip i').length === 53);
      await settings('countdown'); await flip('countdown', false);
    },
    async export() {
      await settings('move'); await p.click('text="Export settings"'); await p.waitForSelector('dialog input');
      for (const i of [0, 1]) await p.fill(`dialog input >> nth=${i}`, 'a long password');
      await p.click('dialog [data-yes]');
    },
    async import() {
      await settings('move');
      const [chooser] = await Promise.all([p.waitForEvent('filechooser'), p.click('[data-pick=settings]')]);
      await chooser.setFiles(process.env.SETTINGS_FILE);
      await p.fill('dialog input', 'a long password'); await p.click('dialog [data-yes]');
      await p.waitForFunction(() => document.querySelector('dialog [data-yes]')?.textContent === 'Import'); await yes();
      await p.waitForSelector('dialog >> text=/Settings imported/'); await yes();
    },
    async 'alerts-on'() { await settings('alerts'); for (const k of ['enabled', 'tray', 'autostart']) await flip(k, true); await pic('alerts'); },
    async 'alerts-off'() { await settings('alerts'); for (const k of ['autostart', 'enabled']) await flip(k, false); },
    async again() { await p.waitForSelector('#h-body [data-open]'); },
  };
  await parts[process.argv[2]]();
  console.log('ok: ' + process.argv[2]);
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
