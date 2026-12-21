/* Playwright test for the Menu tab (static/planner.js) on a throwaway server.
   Run from the project root:  PLAYWRIGHT_DIR=<node_modules with playwright> node tests/ui_planner.mjs
   Starts app.server on port 8464 with a temp DATA_DIR, seeds recipes and stock through the API,
   drives the plan UI at 390px and writes screenshots into shots/planner_ui/. Stops its own server. */
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 8464;
const BASE = 'http://127.0.0.1:' + PORT;
const SHOTS = path.join(ROOT, 'shots', 'planner_ui');
const TMP = os.tmpdir();

const require = createRequire(import.meta.url);
function loadPlaywright(){
  for (const base of [process.env.PLAYWRIGHT_DIR, path.join(ROOT, 'node_modules')].filter(Boolean)){
    try { return require(require.resolve('playwright', {paths: [base]})); } catch(e){}
  }
  try { return require('playwright'); } catch(e){}
  throw new Error('playwright not found: set PLAYWRIGHT_DIR to a node_modules folder that has it');
}

const sleep = ms => new Promise(r => setTimeout(r, ms));
async function waitFor(fn, label, timeout = 15000){
  const end = Date.now() + timeout;
  while (Date.now() < end){
    try { if (await fn()) return; } catch(e){ /* retry */ }
    await sleep(100);
  }
  throw new Error('timed out waiting for ' + label);
}

const fmt = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
function addDays(iso, n){ const d = new Date(iso + 'T12:00:00'); d.setDate(d.getDate() + n); return fmt(d); }
function weekStart(iso){ const d = new Date(iso + 'T12:00:00'); return addDays(iso, -d.getDay()); }
const TODAY = fmt(new Date());

async function api(method, p, body){
  const r = await fetch(BASE + p, {method, headers: body !== undefined ? {'Content-Type': 'application/json'} : {},
    body: body !== undefined ? JSON.stringify(body) : undefined});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(method + ' ' + p + ' -> ' + r.status + ' ' + JSON.stringify(j));
  return j;
}

let server, browser;
const dataDir = fs.mkdtempSync(path.join(fs.existsSync(TMP) ? TMP : os.tmpdir(), 'fridgepad-planner-'));
try {
  server = spawn('python3', ['-I', 'app/server.py'], {
    cwd: ROOT,
    env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: dataDir},
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverLog = '';
  server.stdout.on('data', d => { serverLog += d; });
  server.stderr.on('data', d => { serverLog += d; });
  await waitFor(async () => (await fetch(BASE + '/api/health')).ok, 'the server on ' + PORT)
    .catch(e => { throw new Error(e.message + '\n' + serverLog); });

  // Seed through the API: three recipes, stock that covers some ingredients.
  await api('POST', '/api/recipes', {title: 'Pasta Bake', servings: 4, total_min: 30,
    ingredients: [{qty: 200, unit: 'g', name: 'pasta'}, {qty: 2, unit: 'cup', name: 'tomato sauce'}], steps: ['Boil pasta', 'Bake']});
  await api('POST', '/api/recipes', {title: 'Tomato Soup', servings: 2, total_min: 20,
    ingredients: [{qty: 3, unit: '', name: 'tomatoes'}, {qty: 1, unit: 'cup', name: 'basil'}], steps: ['Simmer']});
  await api('POST', '/api/recipes', {title: 'Garden Salad', servings: 2, total_min: 10,
    ingredients: [{qty: 1, unit: 'head', name: 'lettuce'}], steps: ['Toss']});
  await api('POST', '/api/products', {name: 'pasta', unit: 'g', qty: 500});
  await api('POST', '/api/products', {name: 'tomatoes', qty: 10});

  const {chromium} = loadPlaywright();
  browser = await chromium.launch({headless: true})
    .catch(() => chromium.launch({headless: true, executablePath: process.env.CHROMIUM || '/usr/bin/chromium'}));
  const page = await (await browser.newContext({viewport: {width: 390, height: 844}})).newPage();
  const pageErrors = [];
  page.on('pageerror', e => pageErrors.push(e.message));

  fs.mkdirSync(SHOTS, {recursive: true});
  const clearToasts = () => waitFor(async () => (await page.locator('.toast').count()) === 0, 'toasts to clear', 8000).catch(() => {});
  const shot = async (name, full = true) => { await clearToasts(); await page.screenshot({path: path.join(SHOTS, name), fullPage: full}); console.log('  shot', name); };
  const day = date => page.locator('[data-testid=plan-day][data-date="' + date + '"]');
  const modal = () => page.locator('.modal-back').last();
  const toast = text => page.locator('.toast', {hasText: text}).first();
  const firstDay = async () => page.getByTestId('plan-day').first().getAttribute('data-date');
  const waitGone = sel => waitFor(async () => (await page.locator(sel).count()) === 0, sel + ' to disappear');

  console.log('week view');
  await page.goto(BASE + '/#plan');
  await page.getByTestId('plan-range').waitFor();
  await waitFor(async () => (await firstDay()) === weekStart(TODAY), 'the Sunday-start week');
  assert.equal(await page.locator('[data-testid=plan-day].today').getAttribute('data-date'), TODAY, 'today is highlighted');
  assert.equal(await page.getByTestId('plan-day').count(), 7, 'seven day rows');
  const range = await page.getByTestId('plan-range').textContent();
  assert.match(range, /[A-Za-z]{3,} \d{1,2} – [A-Za-z]{3,} \d{1,2}/, 'week range shown: ' + range);

  console.log('week arrows');
  await page.getByTestId('plan-next').click();
  await waitFor(async () => (await firstDay()) === addDays(weekStart(TODAY), 7), 'next week');
  assert.notEqual(await page.getByTestId('plan-range').textContent(), range, 'range changes with the week');
  await page.getByTestId('plan-this-week').click();
  await waitFor(async () => (await firstDay()) === weekStart(TODAY), 'back to this week');

  console.log('add a meal from a recipe');
  await day(TODAY).getByTestId('plan-add').click();
  await modal().waitFor();
  await page.getByTestId('recipe-option').filter({hasText: 'Pasta Bake'}).click();
  await page.getByTestId('meal-servings').fill('4');
  await shot('plan-add.png', false);
  await modal().getByRole('button', {name: 'Save'}).click();
  await toast('Planned').waitFor();
  await waitGone('.modal-back');
  await page.locator('[data-testid=plan-meal]', {hasText: 'Pasta Bake'}).waitFor();
  assert.equal((await page.locator('#n').textContent()).trim(), '1', 'header shows one dinner');
  await shot('plan-week.png');

  console.log('sheet: mark cooked');
  await page.getByTestId('plan-meal').first().click();
  await page.getByTestId('sheet-cooked').waitFor();
  await shot('plan-sheet.png', false);
  await page.getByTestId('sheet-cooked').click();
  await toast('Used pasta').waitFor();
  await waitGone('.modal-back');
  await page.locator('[data-testid=plan-meal].done').first().waitFor();
  let planData = await api('GET', '/api/plan?start=' + weekStart(TODAY) + '&days=7');
  const todayMeals = planData.days.find(d => d.date === TODAY).meals;
  assert.equal(todayMeals.length, 1, 'one meal today');
  assert.equal(todayMeals[0].done, true, 'backend has the meal marked done');

  console.log('sheet: edit');
  await page.getByTestId('plan-meal').first().click();
  await page.getByTestId('sheet-edit').click();
  await page.getByTestId('edit-title').fill('Pasta leftovers');
  await page.getByTestId('edit-servings').fill('2');
  await modal().getByRole('button', {name: 'Save'}).click();
  await toast('Meal saved').waitFor();
  await page.locator('[data-testid=plan-meal]', {hasText: 'Pasta leftovers'}).waitFor();

  console.log('sheet: swap recipe');
  await page.getByTestId('plan-meal').first().click();
  await page.getByTestId('sheet-swap').click();
  await page.getByTestId('recipe-option').filter({hasText: 'Tomato Soup'}).click();
  await toast('Swapped to Tomato Soup').waitFor();
  await page.locator('[data-testid=plan-meal]', {hasText: 'Tomato Soup'}).waitFor();

  console.log('sheet: delete');
  await page.getByTestId('plan-meal').first().click();
  await page.getByTestId('sheet-delete').click();
  await modal().getByRole('button', {name: 'Delete'}).click();
  await toast('Meal deleted').waitFor();
  await waitGone('[data-testid=plan-meal]');

  console.log('empty day: tap to add dinner');
  await page.locator('[data-testid=plan-empty-dinner][data-date="' + TODAY + '"]').click();
  await modal().waitFor();
  await page.getByTestId('recipe-option').filter({hasText: 'Tomato Soup'}).click();
  await page.getByTestId('meal-servings').fill('2');
  await modal().getByRole('button', {name: 'Save'}).click();
  await page.locator('[data-testid=plan-meal]', {hasText: 'Tomato Soup'}).waitFor();

  console.log('add a free-text meal');
  const sat = addDays(weekStart(TODAY), 6);
  await day(sat).getByTestId('plan-add').click();
  await page.getByTestId('meal-title').fill('Pizza night');
  await modal().getByRole('button', {name: 'Save'}).click();
  await page.locator('[data-testid=plan-meal]', {hasText: 'Pizza night'}).waitFor();

  console.log('shop the week');
  await page.getByTestId('plan-shop').click();
  await toast(/items? added, \d+ already covered/).waitFor();
  const toastText = await toast(/items? added/).textContent();
  assert.match(toastText, /^1 item added, 1 already covered$/, 'toast counts: ' + toastText);
  const shopList = await api('GET', '/api/lists/shop');
  assert.ok(shopList.items.some(i => /basil/.test(i.content)), 'basil is on the shopping list: ' + JSON.stringify(shopList.items));
  assert.ok(!shopList.items.some(i => /tomato/i.test(i.content)), 'tomatoes covered by stock are not added');
  await shot('plan-shop.png');

  console.log('copy last week');
  await page.getByTestId('plan-next').click();
  await waitFor(async () => (await firstDay()) === addDays(weekStart(TODAY), 7), 'next week');
  await page.getByTestId('plan-copy').click();
  await toast('Copied 2 meals').waitFor();
  await waitFor(async () => (await page.getByTestId('plan-meal').count()) === 2, 'the copied meals');
  await shot('plan-copy.png');
  await page.getByTestId('plan-this-week').click();
  await waitFor(async () => (await firstDay()) === weekStart(TODAY), 'back to this week');

  console.log('suggest and plan one');
  await page.getByTestId('plan-suggest').click();
  await page.getByTestId('suggest-card').first().waitFor();
  const firstCardTitle = (await page.getByTestId('suggest-card').first().locator('.ct div').first().textContent()).trim();
  const reason = (await page.getByTestId('suggest-card').first().locator('.sub').first().textContent()).trim();
  assert.ok(reason.length > 0, 'the card shows a reason');
  await shot('plan-suggest.png');
  await page.getByTestId('suggest-card').first().click();
  await toast('Planned').waitFor();
  await page.locator('[data-testid=plan-meal]', {hasText: firstCardTitle}).first().waitFor();

  console.log('suggest for a chosen day');
  const fri = addDays(weekStart(TODAY), 5);
  await day(fri).click();
  await page.getByTestId('plan-suggest').click();
  await page.getByTestId('suggest-card').first().waitFor();
  await page.getByTestId('suggest-card').first().click();
  await toast('Planned').waitFor();
  await waitFor(async () => (await page.locator('[data-testid=plan-meal][data-date="' + fri + '"]').count()) >= 1, 'a meal on Friday');

  console.log('dark mode');
  await page.emulateMedia({colorScheme: 'dark'});
  await page.getByTestId('plan-suggest').click();
  await page.getByTestId('suggest-card').first().waitFor();
  await shot('plan-dark.png');

  assert.deepEqual(pageErrors, [], 'no page errors');
  console.log('OK: planner UI test passed (screenshots in shots/planner_ui/)');
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server && server.pid) server.kill('SIGTERM');
  fs.rmSync(dataDir, {recursive: true, force: true});
}
