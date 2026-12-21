/* Playwright check for the lists + settings UI, against its own server on port 8461.
   Run from the project root: NODE_PATH=<node_modules with playwright> node tests/ui_lists.mjs */
import { createRequire } from 'module';
import { spawn } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const PORT = 8461;
const ROOT = path.resolve(import.meta.dirname, '..');
const BASE = 'http://127.0.0.1:' + PORT;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const assert = (cond, msg) => { if (!cond) throw new Error(msg); };

async function waitForServer(){
  for (let i = 0; i < 100; i++){
    try { const r = await fetch(BASE + '/api/health'); if (r.ok) return; } catch(e){}
    await sleep(150);
  }
  throw new Error('server did not start on ' + BASE);
}

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'fridgepad-ui-'));
const server = spawn('python3', ['-I', 'app/server.py'], {
  cwd: ROOT,
  env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: dataDir,
        BACKUP_DIR: path.join(dataDir, 'backups')},
  stdio: ['ignore', 'pipe', 'pipe'],
});
let serverLog = '';
server.stdout.on('data', d => { serverLog += d; });
server.stderr.on('data', d => { serverLog += d; });

let browser;
try {
  await waitForServer();
  browser = await chromium.launch({executablePath: process.env.CHROMIUM || undefined});
  const page = await browser.newPage({viewport: {width: 390, height: 844}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));

  await page.goto(BASE + '/', {waitUntil: 'load'});
  await page.locator('form.add input[type=text]').waitFor();

  // Service worker: active and the app shell is precached.
  const swState = await page.evaluate(async () => {
    if (!('serviceWorker' in navigator)) return 'none';
    const reg = await navigator.serviceWorker.ready;
    const w = reg.active || reg.waiting || reg.installing;
    if (!w) return 'none';
    if (w.state !== 'activated') await new Promise(res => {
      const t = setTimeout(res, 5000);
      w.addEventListener('statechange', () => { if (w.state === 'activated' || w.state === 'redundant'){ clearTimeout(t); res(); } });
    });
    return w.state;
  });
  assert(swState === 'activated', 'service worker should be activated, got ' + swState);
  const cached = await page.evaluate(async () => {
    const out = [];
    for (const key of await caches.keys()) out.push(...(await (await caches.open(key)).keys()).map(r => new URL(r.url).pathname));
    return out;
  });
  assert(cached.includes('/lists.js') && cached.includes('/core.js') && cached.includes('/'), 'shell should be precached, got ' + cached);

  // Shopping: comma-split add, aisle grouping, header count.
  await page.locator('form.add input[type=text]').fill('milk, apples, eggs');
  await page.locator('form.add input[type=text]').press('Enter');
  await page.locator('.pad .row', {hasText: 'apples'}).waitFor();
  assert(await page.locator('#n').textContent() === '3', 'header count should be 3');
  let groups = await page.locator('.pad .group').allTextContents();
  assert(groups[0] === 'Produce', 'first aisle group should be Produce, got ' + groups);
  assert(groups.includes('Dairy & eggs'), 'milk/eggs should be under Dairy & eggs, got ' + groups);

  // Tick without stocking: the row goes away and no product is created.
  const stockBox = page.locator('label input[type=checkbox]');
  assert(await stockBox.isChecked(), 'stock on tick should default to on');
  await stockBox.uncheck();
  await page.locator('.pad .row', {hasText: 'eggs'}).locator('.tick').click();
  await sleep(900);
  assert(await page.locator('.pad .row', {hasText: 'eggs'}).count() === 0, 'ticked row should be removed');
  let products = await (await fetch(BASE + '/api/products')).json();
  assert(!products.some(p => /egg/i.test(p.name)), 'eggs should not be stocked with the checkbox off');

  // Tick with stocking: pantry gets the item, the emptied aisle group disappears.
  await stockBox.check();
  await page.locator('.pad .row', {hasText: 'milk'}).locator('.tick').click();
  await sleep(900);
  products = await (await fetch(BASE + '/api/products')).json();
  assert(products.some(p => /milk/i.test(p.name)), 'milk should be stocked when ticked');
  groups = await page.locator('.pad .group').allTextContents();
  assert(!groups.includes('Dairy & eggs'), 'empty aisle group should be removed, got ' + groups);
  assert(await page.locator('#n').textContent() === '1', 'header count should be 1');

  // To-do: optional due date, overdue styling.
  await page.evaluate(() => { location.hash = '#todo'; });
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Shared to-do');
  await page.locator('form.add input[type=text]').fill('water the plants');
  await page.locator('form.add input[type=date]').fill('2020-01-01');
  await page.locator('form.add input[type=text]').press('Enter');
  await page.locator('.row .sub.late').waitFor();
  assert(await page.locator('#n').textContent() === '1', 'to-do count should be 1');

  // Numbered circles, tick -> renumber -> done list with date and time; same on the private list.
  for (const [tab, title] of [['todo', 'Shared to-do'], ['mine', 'My to-do']]){
    await page.evaluate(t => { location.hash = '#' + t; }, tab);
    await page.waitForFunction(t => document.getElementById('title').textContent === t, title);
    for (const name of ['alpha ' + tab, 'beta ' + tab]){
      await page.locator('form.add input[type=text]').fill(name);
      await page.locator('form.add input[type=text]').press('Enter');
      await page.locator('.pad .row', {hasText: name}).waitFor();
    }
    const nums = await page.locator('.pad .tick').allTextContents();
    assert(nums.join() === nums.map((_, i) => i + 1).join(), tab + ' circles should count up, got ' + nums);
    if (tab === 'todo') await page.screenshot({path: path.join(ROOT, 'shots/lists_ui/todo.png')});
    await page.locator('.pad .row', {hasText: 'alpha ' + tab}).locator('.tick').click();
    await sleep(900);
    const after = await page.locator('.pad .tick').allTextContents();
    assert(after.length === nums.length - 1 && after.join() === after.map((_, i) => i + 1).join(), tab + ' should renumber, got ' + after);
    await page.locator('#act button').click();
    await page.waitForFunction(t => document.getElementById('title').textContent === t + ': done', title);
    const row = page.locator('.pad .row', {hasText: 'alpha ' + tab});
    await row.waitFor();
    assert(await page.locator('.pad .row').count() === 1, tab + ' done list should only hold its own item');
    assert(/Finished .*20\d\d.*\d:\d\d/.test(await row.textContent()), 'done row needs date and time, got ' + await row.textContent());
    await row.getByRole('button', {name: 'Undo: alpha ' + tab}).click();
    await page.getByText('Nothing finished yet.').waitFor();
    assert(await page.locator('#n').textContent() === '0', 'undo should update the done count');
    await page.locator('#act button').click();
    await page.locator('.pad .row', {hasText: 'alpha ' + tab}).locator('.tick').click();
    await sleep(900);
    await page.locator('#act button').click();
    await row.waitFor();
    await page.screenshot({path: path.join(ROOT, 'shots/lists_ui/done.png')});
    await page.locator('#act button').click();
    await page.locator('.pad .row', {hasText: 'beta ' + tab}).waitFor();
  }
  await page.evaluate(() => { location.hash = '#shop'; });
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Shopping');

  // Checked-off shopping: today's page first, one page per day, newest to oldest.
  const post = (p, body) => fetch(BASE + p, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}).then(r => r.json());
  for (const [name, at] of [['old rice', '2026-03-01T17:00:00Z'], ['old salt', '2026-03-01T18:00:00Z'], ['older tea', '2026-02-10T17:00:00Z']]){
    const id = (await post('/api/lists/shop', {names: [name]})).added[0].id;
    await post('/api/lists/shop/' + id + '/close', {at});
  }
  await page.locator('#act button').click();
  await page.locator('.daylabel').waitFor();
  const rows = () => page.locator('.pad .row .grow').allTextContents();
  assert((await page.locator('.daylabel').textContent()).startsWith('Today'), 'first page should be today');
  assert((await rows()).sort().join() === 'eggs,milk', 'today should hold eggs and milk, got ' + await rows());
  const older = page.getByRole('button', {name: 'Older day'}), newer = page.getByRole('button', {name: 'Newer day'});
  assert(await newer.isDisabled(), 'no newer day than the first page');
  await page.screenshot({path: path.join(ROOT, 'shots/lists_ui/shopdone.png')});
  await older.click();
  assert((await rows()).join() === 'old salt,old rice', 'second page is one day only, got ' + await rows());
  assert(/Mar 1, 2026/.test(await page.locator('.daylabel').textContent()), 'page shows its date');
  await page.evaluate(() => window.Pad.refresh());
  await sleep(400);
  assert((await rows()).join() === 'old salt,old rice', 'a refresh stays on the same day, got ' + await rows());
  await older.click();
  assert((await rows()).join() === 'older tea' && await older.isDisabled(), 'last page is the oldest day');
  // Undo empties the oldest day: its page goes away and the next day shows.
  await page.getByRole('button', {name: 'Undo: older tea'}).click();
  await page.locator('.pad .row', {hasText: 'old salt'}).waitFor();
  assert((await rows()).length === 2 && await older.isDisabled(), 'the emptied day should be gone');
  await newer.click();
  await page.getByRole('button', {name: 'Undo: milk'}).click();
  await page.getByText('Back on the list, out of the pantry').waitFor();
  assert((await rows()).join() === 'eggs', 'only milk goes back, got ' + await rows());
  const stocked = await (await fetch(BASE + '/api/products')).json();
  assert(!stocked.some(p => /milk/i.test(p.name) && p.qty > 0), 'undo should take the milk out of the pantry');
  await page.locator('#act button').click();
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Shopping');
  await page.locator('.pad .row', {hasText: 'milk'}).waitFor();
  await page.locator('.pad .row', {hasText: 'older tea'}).waitFor();

  // More tab: offline queue, aisle editor, version.
  await page.evaluate(() => { location.hash = '#more'; });
  await page.waitForFunction(() => document.body.textContent.includes('Offline queue'));
  assert(await page.locator('h2', {hasText: 'Aisles'}).count() === 1, 'aisle editor should render');
  assert(await page.locator('.an').first().inputValue() === 'Produce', 'aisle editor should be prefilled');
  await page.waitForFunction(() => document.body.textContent.includes('Cove 0.1.0'));

  // Back to shopping for the 390px screenshot.
  await page.evaluate(() => { location.hash = '#shop'; });
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Shopping');
  await page.locator('form.add input[type=text]').fill('bread, chicken, tomatoes');
  await page.locator('form.add input[type=text]').press('Enter');
  await page.locator('.pad .row', {hasText: 'bread'}).waitFor();
  await page.screenshot({path: path.join(ROOT, 'shots/lists_ui/shot.png')});

  assert(errors.length === 0, 'page errors: ' + errors.join(' | '));
  console.log('OK');
} catch(e){
  console.error('FAIL', e.message);
  if (serverLog) console.error('server log:\n' + serverLog);
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  if (server.exitCode === null){ server.kill('SIGTERM'); await new Promise(r => server.once('exit', r)); }
  fs.rmSync(dataDir, {recursive: true, force: true});
}
