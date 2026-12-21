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
  browser = await chromium.launch();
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
