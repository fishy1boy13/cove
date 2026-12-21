/* Seed a throwaway server and screenshot every tab at phone and desktop size into shots/.
   Run: NODE_PATH=<node_modules with playwright> node tools/screens.mjs [phone|desktop] */
import {spawn} from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
import {createRequire} from 'node:module'; import {fileURLToPath} from 'node:url';
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 8466, BASE = 'http://127.0.0.1:' + PORT;
const {chromium} = createRequire(import.meta.url)('playwright');
const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'fp-shots-'));
const srv = spawn('python3', ['-I', 'app/server.py'], {cwd: ROOT, env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: dataDir}, stdio: 'ignore'});
const api = async (m, p, b) => { const r = await fetch(BASE + p, {method: m, headers: {'Content-Type': 'application/json'}, body: b ? JSON.stringify(b) : undefined}); return r.json().catch(() => ({})); };
try {
  for (let i = 0; i < 100; i++){ try { if ((await fetch(BASE + '/api/health')).ok) break; } catch(e){} await new Promise(r => setTimeout(r, 100)); }
  await api('POST', '/api/lists/shop', {names: ['milk', 'bananas', '2 cups flour', 'chicken thighs', 'rice', 'dish soap']});
  await api('POST', '/api/lists/todo', {names: ['Call plumber', 'Renew car tags', 'Water plants']});
  const texts = [
    'Pancakes\nServes 4\nIngredients\n2 cups flour\n2 eggs\n1 1/2 cups milk\n1 tbsp sugar\nInstructions\nMix everything.\nFry in a pan 3 minutes per side.',
    'Chicken fried rice\nServes 3\nIngredients\n2 cups rice\n1 lb chicken thighs\n2 eggs\n1 cup peas\n3 tbsp soy sauce\nInstructions\nCook the rice.\nFry chicken, add rice and eggs.',
    'Tomato soup\nServes 4\nIngredients\n2 cans tomato sauce\n1 onion\n2 cups broth\nInstructions\nSimmer 20 minutes.'];
  const ids = [];
  for (const t of texts){ const d = await api('POST', '/api/recipes/import-text', {text: t}); const r = await api('POST', '/api/recipes', d); ids.push(r.id); }
  for (const q of ['3 cups flour', '1 cup milk', '6 eggs', '1 lb rice', '2 cans tomato sauce', '1 gallon milk', '2 lb chicken thighs']) await api('POST', '/api/stock/quick-add', {text: q});
  const today = new Date().toISOString().slice(0, 10);
  await api('POST', '/api/plan', {date: today, slot: 'dinner', recipe_id: ids[0]});
  await api('POST', '/api/chores', {name: 'Wipe counters', interval_days: 2}); await api('POST', '/api/chores', {name: 'Vacuum', interval_days: 7});
  const which = process.argv[2];
  const sizes = {phone: {width: 390, height: 844}, desktop: {width: 1500, height: 900}};
  const browser = await chromium.launch({headless: true, executablePath: '/usr/bin/chromium'});
  fs.mkdirSync(path.join(ROOT, 'shots'), {recursive: true});
  for (const [name, vp] of Object.entries(sizes)){
    if (which && which !== name) continue;
    const page = await (await browser.newContext({viewport: vp})).newPage();
    page.on('pageerror', e => console.log(name, 'page error:', e.message));
    await page.goto(BASE + '/'); await page.waitForTimeout(600);
    const tabs = await page.$$eval('#nav button', bs => bs.map(b => b.dataset.id));
    for (const id of tabs){ await page.evaluate(i => Pad.open(i), id); await page.waitForTimeout(500); await page.screenshot({path: path.join(ROOT, 'shots', name + '-' + id + '.png')}); }
    console.log(name, tabs.join(','));
  }
  await browser.close();
} finally { srv.kill(); fs.rmSync(dataDir, {recursive: true, force: true}); }
