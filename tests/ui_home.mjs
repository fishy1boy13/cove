/* Playwright smoke test for the Home tab and the shared custom-fields helper.
   Run from the project root with Playwright on NODE_PATH, e.g.
     node tests/ui_home.mjs  (needs playwright resolvable)
   It starts its own server on port 8467 with a throwaway DATA_DIR, drives the UI and writes
   390px-wide screenshots into shots/home_ui/. The server is stopped by its own pid at the end. */
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 8467;
const BASE = 'http://127.0.0.1:' + PORT;
const SHOTS = path.join(ROOT, 'shots', 'home_ui');
const DATA = fs.mkdtempSync(path.join(os.tmpdir(), 'fridgepad-home-ui-'));

let server = null, browser = null;
const ok = (cond, msg) => {
  if (!cond) throw new Error('FAIL: ' + msg);
  console.log('ok - ' + msg);
};
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function waitForServer(){
  for (let i = 0; i < 120; i++){
    try { const r = await fetch(BASE + '/api/health'); if (r.ok) return; } catch(e){}
    await sleep(100);
  }
  throw new Error('server did not start on ' + BASE);
}

try {
  fs.mkdirSync(SHOTS, {recursive:true});
  server = spawn('python3', ['-I', 'app/server.py'], {
    cwd: ROOT,
    env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: DATA},
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverErr = '';
  server.stderr.on('data', d => { serverErr += d; });
  await waitForServer();

  browser = await chromium.launch();
  const page = await browser.newPage({viewport:{width:390, height:844}});
  const pageErrors = [];
  page.on('pageerror', e => pageErrors.push(e.message));
  await page.goto(BASE);
  await page.waitForSelector('#nav .morebtn');
  await page.click('#nav .morebtn');   // phone: secondary tabs live behind More
  await page.click('#nav button[data-id="home"]');
  await page.waitForSelector('text=+ Add battery');
  ok(true, 'Home tab renders');

  /* battery: add one with a 30 day interval, then charge it */
  await page.getByRole('button', {name:'+ Add battery'}).click();
  const bm = page.locator('.modal');
  await bm.getByLabel('Name').fill('AA remote');
  await bm.getByLabel('Kind').fill('AA');
  await bm.getByLabel('Location').fill('Living room');
  await bm.getByLabel('Remind every days').fill('30');
  await bm.getByRole('button', {name:'Add', exact:true}).click();
  await page.waitForSelector('.row:has-text("AA remote")');
  ok(await page.locator('.row:has-text("AA remote")').count() === 1, 'battery added');

  const bRow = page.locator('.row', {hasText:'AA remote'});
  await bRow.getByRole('button', {name:'Charged'}).click();
  await page.waitForSelector('.row:has-text("charged today")');
  ok((await page.locator('.row:has-text("AA remote")').innerText()).includes('1 cycle'), 'battery charged, cycle counted');
  await page.screenshot({path: path.join(SHOTS, 'home-1.png'), fullPage:true});

  /* equipment: add one with a warranty ending soon, then upload a tiny PDF manual */
  await page.getByRole('button', {name:'+ Add equipment'}).click();
  const em = page.locator('.modal');
  await em.getByLabel('Name').fill('Dishwasher');
  await em.getByLabel('Location').fill('Kitchen');
  await em.getByLabel('Model').fill('X1');
  const soon = new Date(Date.now() + 20 * 864e5).toISOString().slice(0, 10);
  await em.getByLabel('Warranty until').fill(soon);
  await em.getByRole('button', {name:'Add', exact:true}).click();
  await page.waitForSelector('.row:has-text("Dishwasher")');
  ok((await page.locator('.row:has-text("Dishwasher")').innerText()).includes('Warranty'), 'equipment added with warranty badge');

  const eRow = page.locator('.row', {hasText:'Dishwasher'});
  await eRow.locator('input[type=file]').setInputFiles({name:'manual.pdf', mimeType:'application/pdf', buffer: Buffer.from('%PDF-1.4\n% tiny test manual\n')});
  await page.waitForSelector('a:has-text("Manual file")');
  ok(true, 'equipment manual uploaded through the file input');
  await page.screenshot({path: path.join(SHOTS, 'home-2.png'), fullPage:true});

  /* custom field: define one in the UI, attach it to a product via the API, read it through attach() */
  const ufSection = page.locator('details[data-sec="userfields"]');
  if (!(await ufSection.evaluate(d => d.open))) await ufSection.locator('summary').click();
  await ufSection.getByLabel('Field label').fill('Warranty months');
  await ufSection.getByLabel('Field type').selectOption('number');
  await ufSection.getByRole('button', {name:'Add field'}).click();
  await page.waitForSelector('.row:has-text("Warranty months")');
  ok(true, 'custom field defined in the UI');

  const api = page.request;
  const pr = await api.post(BASE + '/api/products', {data:{name:'Toaster', unit:'pcs'}});
  ok(pr.ok(), 'product created through the API');
  const product = await pr.json();
  const vr = await api.put(BASE + '/api/userfields/values/product/' + product.id, {data:{warranty_months:24}});
  ok(vr.ok(), 'custom value saved through the API');

  const attached = await page.evaluate(async id => {
    const holder = document.createElement('div');
    holder.id = 'uf-holder';
    document.getElementById('view').append(holder);
    await window.Pad.userfields.attach('product', id, holder);
    const input = holder.querySelector('input');
    return {heading: (holder.querySelector('h3') || {}).textContent || '', value: input ? input.value : null, type: input ? input.type : null};
  }, product.id);
  ok(attached.heading === 'Custom fields', 'attach() renders the block');
  ok(attached.type === 'number' && attached.value === '24', 'attach() shows the stored value in a number input');

  const ufInput = page.locator('#uf-holder input');
  await ufInput.fill('36');
  await ufInput.blur();
  await sleep(400);
  const after = await (await api.get(BASE + '/api/userfields/values/product/' + product.id)).json();
  ok(String(after.warranty_months) === '36', 'attach() saves an edited value on change');

  const bulk = await page.evaluate(async id => {
    const all = await window.Pad.userfields.bulk('product');
    return all[String(id)] || null;
  }, product.id);
  ok(bulk && String(bulk.warranty_months) === '36', 'bulk() returns values keyed by record id');

  /* reorder and delete definitions */
  await ufSection.getByLabel('Field label').fill('Purchase date');
  await ufSection.getByLabel('Field type').selectOption('date');
  await ufSection.getByRole('button', {name:'Add field'}).click();
  await page.waitForSelector('.row:has-text("Purchase date")');
  await ufSection.getByLabel('Move up').nth(1).click();
  await page.waitForFunction(() => {
    const rows = [...document.querySelectorAll('details[data-sec="userfields"] .row')];
    return rows.length === 2 && rows[0].textContent.includes('Purchase date');
  });
  const order = await (await api.get(BASE + '/api/userfields?entity=product')).json();
  ok(order.map(f => f.label).join(',') === 'Purchase date,Warranty months', 'reorder saves new sort order');

  await ufSection.locator('.row', {hasText:'Purchase date'}).getByRole('button', {name:'Delete'}).click();
  await page.locator('.modal').getByRole('button', {name:'Yes'}).click();
  await page.waitForFunction(() => ![...document.querySelectorAll('details[data-sec="userfields"] .row')].some(r => r.textContent.includes('Purchase date')));
  ok(((await (await api.get(BASE + '/api/userfields?entity=product')).json()).length) === 1, 'delete removes the definition');

  await page.screenshot({path: path.join(SHOTS, 'home-3.png'), fullPage:true});
  await page.emulateMedia({colorScheme:'dark'});
  await page.screenshot({path: path.join(SHOTS, 'home-4-dark.png'), fullPage:true});
  await page.emulateMedia({colorScheme:'light'});

  ok(pageErrors.length === 0, 'no page errors' + (pageErrors.length ? ': ' + pageErrors.join('; ') : ''));
  console.log('OK');
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server && server.exitCode == null){
    server.kill('SIGTERM');
    await new Promise(r => server.once('exit', r));
  }
  fs.rmSync(DATA, {recursive:true, force:true});
}
