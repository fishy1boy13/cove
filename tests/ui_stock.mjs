/* Playwright check for the pantry + chores UI, against its own server on port 8463.
   Run from the project root: NODE_PATH=<node_modules with playwright> node tests/ui_stock.mjs */
import { createRequire } from 'module';
import { spawn } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const PORT = 8463;
const ROOT = path.resolve(import.meta.dirname, '..');
const BASE = 'http://127.0.0.1:' + PORT;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const assert = (cond, msg) => { if (!cond) throw new Error(msg); };
const iso = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
const day = n => { const d = new Date(); d.setDate(d.getDate() + n); return iso(d); };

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
        BACKUP_DIR: path.join(dataDir, 'backups'), },
  stdio: ['ignore', 'pipe', 'pipe'],
});
let serverLog = '';
server.stdout.on('data', d => { serverLog += d; });
server.stderr.on('data', d => { serverLog += d; });

const modal = page => page.locator('.modal').last();

async function addProduct(page, o){
  await page.getByRole('button', {name: '+ Add'}).click();
  const m = modal(page);
  await m.locator('input[aria-label="Product name"]').fill(o.name);
  if (o.qty != null) await m.locator('input[aria-label="Quantity"]').fill(String(o.qty));
  if (o.unit) await m.locator('select[aria-label="Unit"]').selectOption(o.unit);
  if (o.location) await m.locator('select[aria-label="Location"]').selectOption({label: o.location});
  if (o.min != null) await m.locator('input[aria-label="Min stock"]').fill(String(o.min));
  if (o.bestBefore) await m.locator('input[aria-label="Best before"]').fill(o.bestBefore);
  if (o.barcode) await m.locator('input[aria-label="Barcode"]').fill(o.barcode);
  await m.getByRole('button', {name: 'Add', exact: true}).click();
  await page.locator('.stock-list .row', {hasText: o.name}).first().waitFor();
}

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const page = await browser.newPage({viewport: {width: 390, height: 844}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));

  await page.goto(BASE + '/#stock', {waitUntil: 'load'});
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Pantry');
  // Flat list for the row checks; the type tree has its own section below.
  await page.locator('select[aria-label="Sort pantry"]').selectOption('name');

  // Add a product through the form: qty 2 l in the fridge, min 3 -> Low, expires in 2 days.
  await addProduct(page, {name: 'Oat milk', qty: 2, unit: 'l', location: 'Fridge', min: 3,
    bestBefore: day(2), barcode: '1234567890123'});
  const oat = () => page.locator('.stock-list .row', {hasText: 'Oat milk'}).first();
  assert((await oat().textContent()).includes('2 l'), 'row should show 2 l');
  assert(await oat().locator('.badge', {hasText: 'Low'}).count() === 1, 'min 3 with qty 2 should be Low');
  assert(await oat().locator('.badge', {hasText: 'Expires in 2d'}).count() === 1, 'should show the expiring badge');

  // Quick consume / purchase taps update the row in place.
  await page.locator('button[aria-label="Use one Oat milk"]').click();
  await page.waitForFunction(() => [...document.querySelectorAll('.row')].some(r => r.textContent.includes('Oat milk') && r.textContent.includes('1 l')));
  await page.locator('button[aria-label="Add one Oat milk"]').click();
  await page.locator('button[aria-label="Add one Oat milk"]').click();
  await page.waitForFunction(() => [...document.querySelectorAll('.row')].some(r => r.textContent.includes('Oat milk') && r.textContent.includes('3 l')));
  assert(await oat().locator('.badge', {hasText: 'Low'}).count() === 0, 'qty 3 with min 3 is not Low');

  // An expired product gets the Expired badge and the "Use it up" strip lists the expiring one.
  await addProduct(page, {name: 'Old yogurt', qty: 1, unit: 'l', location: 'Pantry', bestBefore: day(-1)});
  assert(await page.locator('.stock-list .row', {hasText: 'Old yogurt'}).first().locator('.badge', {hasText: 'Expired'}).count() === 1, 'past date should be Expired');
  assert(await page.locator('h2', {hasText: 'Use it up'}).count() === 1, 'use-it-up strip should render');
  await page.locator('.useup .row', {hasText: 'Oat milk'}).waitFor();

  // Location chip filters the list; the tools menu offers the catalog enrich.
  await page.locator('.chip', {hasText: 'Fridge'}).click();
  await page.waitForFunction(() => !document.querySelector('.stock-list').textContent.includes('Old yogurt'));
  await page.locator('.chip', {hasText: 'All'}).click();
  await page.locator('.stock-list .row', {hasText: 'Old yogurt'}).first().waitFor();
  await page.locator('button[aria-label="Pantry tools"]').click();
  await modal(page).getByRole('button', {name: 'Fill in photos and brands'}).waitFor();
  await modal(page).getByRole('button', {name: 'Close'}).click();

  await page.screenshot({path: path.join(ROOT, 'shots/stock_ui/pantry.png')});

  // Location grouping and the Type > Item > Brand tree.
  await page.locator('select[aria-label="Sort pantry"]').selectOption('location');
  await page.locator('.stock-list .group', {hasText: 'Fridge'}).first().waitFor();
  await page.locator('select[aria-label="Sort pantry"]').selectOption('type');
  await page.locator('summary', {hasText: 'Dairy & eggs'}).first().waitFor();
  await page.screenshot({path: path.join(ROOT, 'shots/stock_ui/pantry-tree.png')});

  // Detail page from the row tap (back in the flat list).
  await page.locator('select[aria-label="Sort pantry"]').selectOption('name');
  await oat().locator('.grow').click();
  await page.waitForFunction(() => document.body.textContent.includes('Batches'));
  for (const label of ['Consume', 'Open', 'Transfer', 'Adjust', 'Spoiled', 'Delete', 'Add to shopping'])
    assert(await page.getByRole('button', {name: label, exact: true}).count() === 1, 'detail should have ' + label);
  await page.screenshot({path: path.join(ROOT, 'shots/stock_ui/detail.png')});

  // Scan mode: no camera in headless, so the typed-code fallback does the work.
  await page.evaluate(() => { location.hash = '#stock/scan'; });
  const code = page.locator('input[aria-label="Barcode"]');
  await code.waitFor();
  await code.fill('1234567890123');
  await code.press('Enter');
  await page.waitForFunction(() => document.body.textContent.includes('+1 Oat milk'));

  // Unknown code: the modal opens with the code, create the product, the scan repeats.
  await code.fill('UNKNOWN-123');   // not 8-14 digits: no Open Food Facts call, stays offline
  await code.press('Enter');
  const um = modal(page);
  await um.waitFor();
  assert((await um.textContent()).includes('UNKNOWN-123'), 'unknown modal should name the code');
  await um.locator('input[aria-label="Product name"]').fill('Mystery sauce');
  await um.getByRole('button', {name: 'Create product'}).click();
  await page.waitForFunction(() => document.body.textContent.includes('+1 Mystery sauce'), {timeout: 20000});

  // Scanning something on the shopping list ticks it off.
  await fetch(BASE + '/api/lists/shop', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({names: ['Oat milk']})});
  await sleep(2600);   // same code is ignored for 2.5 s
  await code.fill('1234567890123');
  await code.press('Enter');
  await page.waitForFunction(() => document.body.textContent.includes('ticked off your list'));
  const shop = await (await fetch(BASE + '/api/lists/shop')).json();
  assert(shop.items.length === 0, 'the milk task should be closed, got ' + shop.items.length);

  await page.screenshot({path: path.join(ROOT, 'shots/stock_ui/scan.png')});

  // Chores: add, tick with "done by", and an overdue chore sorts first with .late.
  await page.evaluate(() => { location.hash = '#chores'; });
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Chores');
  await page.getByRole('button', {name: '+ Add chore'}).click();
  const cm = modal(page);
  await cm.locator('input[aria-label="Chore name"]').fill('Water plants');
  await cm.locator('input[aria-label="Every days"]').fill('2');
  await cm.locator('input[aria-label="Assignee"]').fill('Jordan');
  await cm.getByRole('button', {name: 'Add', exact: true}).click();
  await page.locator('.pad .row', {hasText: 'Water plants'}).waitFor();

  await page.locator('.pad .row', {hasText: 'Water plants'}).locator('.tick').click();
  await modal(page).locator('input').fill('Alex');
  await modal(page).getByRole('button', {name: 'OK'}).click();
  await page.waitForFunction(() => [...document.querySelectorAll('.row')].some(r => r.textContent.includes('Water plants') && r.textContent.includes('due')));

  await fetch(BASE + '/api/chores', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name: 'Clean fridge', interval_days: 5, assignee: 'Jordan', next_due: day(-1)})});
  await page.evaluate(() => window.Pad.show());
  await page.locator('.pad .row', {hasText: 'Clean fridge'}).locator('.late').waitFor();
  assert(await page.locator('#n').textContent() === '1', 'header count should be 1 due');

  // The log modal shows who did it.
  await page.locator('.pad .row', {hasText: 'Water plants'}).locator('.grow').click();
  await modal(page).getByRole('button', {name: 'Log'}).click();
  await page.locator('.modal', {hasText: 'Alex'}).waitFor();
  await page.locator('.modal').last().getByRole('button', {name: 'Close'}).click();
  await modal(page).getByRole('button', {name: 'Cancel'}).click();

  await page.screenshot({path: path.join(ROOT, 'shots/stock_ui/chores.png')});

  // Dark mode sanity shot of the pantry.
  await page.emulateMedia({colorScheme: 'dark'});
  await page.evaluate(() => { location.hash = '#stock'; });
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Pantry');
  await page.locator('.stock-list .row', {hasText: 'Oat milk'}).first().waitFor();
  await page.screenshot({path: path.join(ROOT, 'shots/stock_ui/pantry-dark.png')});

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
