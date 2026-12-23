/* Playwright check for the Recipes tab, against its own server on port 8462.
   Run from the project root: NODE_PATH=<node_modules with playwright> node tests/ui_recipes.mjs */
import { createRequire } from 'module';
import { spawn } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const PORT = 8462;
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

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'fridgepad-recipes-ui-'));
const server = spawn('python3', ['-I', 'app/server.py'], {
  cwd: ROOT,
  env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: dataDir,
        BACKUP_DIR: path.join(dataDir, 'backups'), },
  stdio: ['ignore', 'pipe', 'pipe'],
});
let serverLog = '';
server.stdout.on('data', d => { serverLog += d; });
server.stderr.on('data', d => { serverLog += d; });

async function api(method, p, body){
  const r = await fetch(BASE + p, {
    method,
    headers: body !== undefined ? {'Content-Type': 'application/json'} : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(method + ' ' + p + ': ' + (j.error || r.status));
  return j;
}

const modal = page => page.locator('.modal').last();

let browser;
try {
  await waitForServer();

  /* Seed through the API: one recipe whose ingredients are partly in stock. */
  const recipe = await api('POST', '/api/recipes', {
    title: 'Banana bread', servings: 4, prep_min: 10, cook_min: 45, total_min: 55,
    tags: ['baking', 'sweet'], categories: ['Dessert'], notes: 'Best warm.',
    ingredients: ['2 banana', '1 cup flour', '2 eggs'],
    steps: ['Mash the bananas.', 'Mix and bake for 45 minutes.'],
  });
  await api('POST', '/api/stock/quick-add', {text: '6 banana'});
  await api('POST', '/api/stock/quick-add', {text: '2 cup flour'});

  browser = await chromium.launch();
  const page = await browser.newPage({viewport: {width: 390, height: 844}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));

  /* List: the coverage badge comes from stock, search narrows the grid. */
  await page.goto(BASE + '/#recipes', {waitUntil: 'load'});
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Recipes');
  const card = page.locator('[data-testid="recipe-card"]', {hasText: 'Banana bread'}).first();
  await card.waitFor();
  assert((await card.locator('[data-testid="coverage"]').textContent()) === '2/3', 'list badge should be 2/3');
  await page.screenshot({path: path.join(ROOT, 'shots/recipes_ui/recipes-list.png')});

  const search = page.locator('input[aria-label="Search recipes"]');
  await search.fill('zzz-no-such-recipe');
  await page.locator('.empty', {hasText: 'No recipes match'}).waitFor();
  await search.fill('banana');
  await card.waitFor();

  /* Detail: per-ingredient stock marks. */
  await card.click();
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Banana bread');
  const rows = page.locator('[data-testid="ing-row"]');
  await rows.first().waitFor();
  assert(await rows.count() === 3, 'three ingredient rows, got ' + await rows.count());
  assert(await page.locator('[data-testid="ing-row"] .rc-have').count() === 2, 'two ingredients in stock');
  assert(await page.locator('[data-testid="ing-row"] .rc-need').count() === 1, 'one ingredient missing');

  /* The amount dropdown (0.5x to 8x) rescales quantities live; the old servings stepper is gone. */
  assert(await page.getByRole('button', {name: 'More servings'}).count() === 0, 'servings stepper should be gone');
  const scale = page.getByRole('combobox', {name: 'Amount to cook'});
  assert((await scale.inputValue()) === '1', 'amount starts at 1x');
  const opts = await scale.locator('option').allTextContents();
  assert(opts.join(' ') === '0.5x 1x 1.5x 2x 3x 4x 5x 6x 7x 8x', 'amount options: ' + opts.join(' '));
  assert((await scale.boundingBox()).height >= 44, 'amount dropdown should be 44px tall');
  const hasRow = t => page.waitForFunction(x => [...document.querySelectorAll('[data-testid="ing-row"]')].some(r => r.textContent.includes(x)), t);
  await scale.selectOption('8');
  await hasRow('16 banana');
  assert((await page.locator('[data-testid="makes"]').textContent()) === 'makes 32 servings', '8x makes 32');
  await scale.selectOption('0.5');
  await hasRow('1 banana');
  assert((await page.locator('[data-testid="makes"]').textContent()) === 'makes 2 servings', 'half makes 2');
  await scale.focus();                       // keyboard: arrow keys change a native select
  await page.keyboard.press('ArrowDown');
  assert((await scale.inputValue()) === '1', 'arrow down moves 0.5x to 1x');
  await scale.selectOption('1.5');
  await hasRow('3 banana');

  /* Add what is missing to the shopping list. */
  await page.getByRole('button', {name: 'Add missing to shopping'}).click();
  await page.locator('.toast', {hasText: 'added to shopping'}).waitFor();
  const shop = await api('GET', '/api/lists/shop');
  assert(shop.items.some(i => i.content.includes('egg')), 'eggs should be on the shopping list: ' + JSON.stringify(shop.items));

  /* Rate and favorite. */
  await page.locator('[data-testid="star-4"]').click();
  await page.locator('.toast', {hasText: 'Rated 4 stars'}).waitFor();
  assert((await api('GET', '/api/recipes/' + recipe.id)).rating === 4, 'rating should be 4');
  await page.locator('[data-testid="favorite"]').click();
  await page.locator('[data-testid="favorite"][aria-pressed="true"]').waitFor();
  assert((await api('GET', '/api/recipes/' + recipe.id)).favorite === true, 'recipe should be favorite');

  /* Cook: the confirm lists the pantry ingredients, then stock goes down. */
  await page.getByRole('button', {name: 'Cook this'}).click();
  const cm = modal(page);
  await cm.waitFor();
  assert((await cm.textContent()).includes('banana'), 'cook confirm should list banana');
  await cm.getByRole('button', {name: 'Cook it'}).click();
  await page.locator('.toast', {hasText: 'Used'}).waitFor();
  const banana = (await api('GET', '/api/products?q=banana'))[0];
  assert(banana.qty === 3, '1.5x should use 3 of 6 bananas, left ' + banana.qty);

  /* Add to menu. */
  await page.getByRole('button', {name: 'Add to menu'}).click();
  const mm = modal(page);
  await mm.waitFor();
  const menuScale = mm.getByRole('combobox', {name: 'Menu amount'});
  assert((await menuScale.inputValue()) === '1.5', 'menu amount follows the page');
  await menuScale.selectOption('2');
  await mm.getByRole('button', {name: 'Add', exact: true}).click();
  await page.locator('.toast', {hasText: 'Added to the menu'}).waitFor();
  const plan = await api('GET', '/api/plan?start=' + new Date().toISOString().slice(0, 10) + '&days=1');
  assert(plan.days[0].meals.some(m => m.recipe_id === recipe.id && m.servings === 8), '2x should be planned as 8 servings');

  await sleep(2600);   // let the toast stack clear before the screenshot
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({path: path.join(ROOT, 'shots/recipes_ui/recipes-detail.png')});

  /* Cook mode: big steps, timer chip from "45 minutes", ingredient drawer. */
  await page.getByRole('button', {name: 'Cook mode'}).click();
  await page.locator('[data-testid="cook-step"]', {hasText: 'Mash the bananas'}).waitFor();
  await page.getByRole('button', {name: 'Next →'}).click();
  const timer = page.locator('[data-testid="cook-timer"]').first();
  await timer.waitFor();
  await timer.click();
  await sleep(1200);
  assert(/⏱ \d+:\d\d/.test(await timer.textContent()), 'timer should count down');
  await page.locator('[data-testid="cook-ingredients"]').click();
  await page.screenshot({path: path.join(ROOT, 'shots/recipes_ui/recipes-cook.png')});
  await page.locator('[data-testid="cook-close"]').click();
  assert(await page.locator('.rc-cook').count() === 0, 'cook overlay should close');

  /* Edit: rename through the form, save with PUT. */
  await page.getByRole('button', {name: 'Edit', exact: true}).click();
  const em = modal(page);
  await em.locator('input[aria-label="Title"]').fill('Banana bread deluxe');
  await em.getByRole('button', {name: 'Save'}).click();
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Banana bread deluxe');
  assert((await api('GET', '/api/recipes/' + recipe.id)).title === 'Banana bread deluxe', 'PUT should rename');

  /* Paste-text import: draft in the edit form, then Save creates it. */
  await page.evaluate(() => { location.hash = '#recipes'; });
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Recipes');
  await page.getByRole('button', {name: '+ New'}).click();
  await modal(page).getByRole('button', {name: 'Paste text'}).click();
  await modal(page).locator('textarea[aria-label="Recipe text"]').fill('Tomato Soup\nServes 4\n\nIngredients\n2 tomatoes\n1 cup broth\n\nInstructions\nChop the tomatoes.\nSimmer for 20 minutes.');
  await modal(page).getByRole('button', {name: 'Read it'}).click();
  const tm = modal(page);
  await tm.locator('input[aria-label="Title"]').waitFor();
  assert((await tm.locator('input[aria-label="Title"]').inputValue()) === 'Tomato Soup', 'draft title should be Tomato Soup');
  assert((await tm.locator('textarea[aria-label="Ingredients"]').inputValue()).includes('tomatoes'), 'draft should have ingredients');
  await page.screenshot({path: path.join(ROOT, 'shots/recipes_ui/recipes-import-edit.png')});
  await tm.getByRole('button', {name: 'Save'}).click();
  await page.waitForFunction(() => document.getElementById('title').textContent === 'Tomato Soup');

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
