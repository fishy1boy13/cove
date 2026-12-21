/* Playwright test for the Money tab (static/money.js) on a throwaway server.
   Run from the project root:  NODE_PATH=<dir with playwright> node tests/ui_money.mjs
   Starts app.server on port 8466 with a temp DATA_DIR, drives the UI at 390px and
   writes screenshots into shots/money_ui/. Stops the server it started, by pid. */
import {createRequire} from 'node:module';
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';

const require = createRequire(import.meta.url);
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 8466;
const BASE = 'http://127.0.0.1:' + PORT;
const SHOTS = path.join(ROOT, 'shots', 'money_ui');
const TMP_BASE = os.tmpdir();
const dataDir = fs.mkdtempSync(path.join(fs.existsSync(TMP_BASE) ? TMP_BASE : os.tmpdir(), 'fridgepad-money-'));

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function waitFor(fn, label, timeout = 15000){
  const end = Date.now() + timeout;
  while (Date.now() < end){
    try { if (await fn()) return; } catch(e){ /* retry */ }
    await sleep(100);
  }
  throw new Error('timed out waiting for ' + label);
}

let server, browser;
try {
  server = spawn('python3', ['-m', 'app.server'], {
    cwd: ROOT,
    env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: dataDir, BACKUP_DIR: path.join(dataDir, 'bk')},
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverLog = '';
  server.stdout.on('data', d => { serverLog += d; });
  server.stderr.on('data', d => { serverLog += d; });
  await waitFor(async () => (await fetch(BASE + '/api/health')).ok, 'the server on ' + PORT).catch(e => { throw new Error(e.message + '\n' + serverLog); });

  browser = await chromium.launch().catch(() => chromium.launch({executablePath: process.env.CHROMIUM || '/usr/bin/chromium'}));
  const page = await browser.newPage({viewport: {width: 390, height: 844}});
  const pageErrors = [];
  page.on('pageerror', e => pageErrors.push(e.message));

  const shot = async name => {
    // Clean documentation shots: drop stacked toasts and the fixed nav (it lands mid-page in a full-page capture).
    await page.evaluate(() => { document.getElementById('toasts').replaceChildren(); document.getElementById('nav').style.visibility = 'hidden'; });
    await page.screenshot({path: path.join(SHOTS, name), fullPage: true});
    await page.evaluate(() => { document.getElementById('nav').style.visibility = ''; });
  };
  const text = async sel => (await page.locator(sel).textContent()) || '';
  const waitText = (sel, needle) => waitFor(async () => (await text(sel)).includes(needle), sel + ' to show ' + needle);
  const waitGone = sel => waitFor(async () => (await page.locator(sel).count()) === 0, sel + ' to disappear');

  await page.goto(BASE + '/#money');
  await page.getByTestId('balances').waitFor();

  // People editor (open mode, no accounts): comma list saved through the UI.
  await page.getByTestId('people-input').fill('Matt, Lark');
  await page.getByTestId('people-save').click();
  await waitFor(async () => (await page.getByTestId('people-input').inputValue()) === 'Matt, Lark', 'people to reload');

  async function openForm(){
    if (!(await page.getByTestId('expense-form').count())) await page.getByTestId('money-add-btn').click();
    await page.getByTestId('expense-form').waitFor();
  }
  async function addExpense({desc, amount, paid, split, shares = {}, category = ''}){
    await openForm();
    await page.getByTestId('expense-desc').fill(desc);
    await page.getByTestId('expense-amount').fill(String(amount));
    await page.getByTestId('expense-paid').selectOption({label: paid});
    if (category) await page.getByTestId('expense-category').fill(category);
    if (split !== 'equal'){
      await page.getByTestId('split-' + split).click();
      for (const [name, value] of Object.entries(shares)){
        await page.locator('[data-testid=share][data-name="' + name + '"]').fill(String(value));
      }
    }
    await page.getByTestId('expense-submit').click();
    await waitGone('[data-testid=expense-form]');
  }

  // 1. Equal: Matt pays 30 for both -> Lark owes Matt 15.
  await addExpense({desc: 'Groceries', amount: 30, paid: 'Matt', split: 'equal', category: 'Food'});
  await waitText('[data-testid=balances]', 'Lark owes Matt $15.00');

  // 2. Percent: Lark pays 40, Matt 25% / Lark 75% -> net Lark owes Matt 5.
  await openForm();
  await page.getByTestId('expense-desc').fill('Internet');
  await page.getByTestId('expense-amount').fill('40');
  await page.getByTestId('expense-paid').selectOption({label: 'Lark'});
  await page.getByTestId('expense-category').fill('Bills');
  await page.getByTestId('split-percent').click();
  await page.locator('[data-testid=share][data-name="Matt"]').fill('25');
  await page.locator('[data-testid=share][data-name="Lark"]').fill('75');
  await waitText('[data-testid=split-preview]', 'Matt $10.00');
  assert.match(await text('[data-testid=split-preview]'), /Lark \$30\.00/);
  await shot('money-add-percent.png');
  await page.getByTestId('expense-submit').click();
  await waitGone('[data-testid=expense-form]');
  await waitText('[data-testid=balances]', 'Lark owes Matt $5.00');

  // 3. Exact: Matt pays 20, Matt 5 / Lark 15 -> Lark owes Matt 20.
  await addExpense({desc: 'Pizza', amount: 20, paid: 'Matt', split: 'exact', shares: {Matt: 5, Lark: 15}, category: 'Food'});
  await waitText('[data-testid=balances]', 'Lark owes Matt $20.00');

  // 4. Shares: Lark pays 30, weights 1:2 -> Matt owes Lark 10.
  await addExpense({desc: 'Taxi', amount: 30, paid: 'Lark', split: 'shares', shares: {Matt: 1, Lark: 2}, category: 'Travel'});
  await waitText('[data-testid=balances]', 'Lark owes Matt $10.00');
  assert.equal(await page.getByTestId('settle').count(), 1, 'exactly one open debt');
  await shot('money-history.png');

  // Filters: search and category narrow the history list (server-side, debounced).
  await page.getByTestId('filter-q').fill('pizza');
  await waitFor(async () => (await page.getByTestId('expense-row').count()) === 1, 'search to narrow the list');
  await page.getByTestId('filter-q').fill('');
  await waitFor(async () => (await page.getByTestId('expense-row').count()) === 4, 'search cleared');
  await page.getByTestId('filter-cat').selectOption({label: 'Food'});
  await waitFor(async () => (await page.getByTestId('expense-row').count()) === 2, 'category filter');
  await page.getByTestId('filter-cat').selectOption({label: 'All categories'});
  await waitFor(async () => (await page.getByTestId('expense-row').count()) === 4, 'category cleared');

  // Edit: tap the Taxi row, rename it, save.
  await page.getByTestId('expense-row').filter({hasText: 'Taxi'}).click();
  await page.locator('.modal-back [data-testid=expense-desc]').fill('Taxi home');
  await page.locator('.modal-back [data-testid=expense-submit]').click();
  await waitGone('.modal-back');
  await waitFor(async () => (await text('body')).includes('Taxi home'), 'the edited row');

  // Delete it again: balances go back to Lark owes Matt 20.
  await page.getByTestId('expense-row').filter({hasText: 'Taxi home'}).click();
  await page.locator('.modal-back [data-testid=expense-delete]').click();
  await page.locator('.modal-back').last().getByRole('button', {name: 'Delete'}).click();
  await waitGone('.modal-back');
  await waitText('[data-testid=balances]', 'Lark owes Matt $20.00');

  // Settle the last debt.
  await page.getByTestId('settle').click();
  await page.locator('.modal-back').getByRole('button', {name: 'Settle up'}).click();
  await waitText('[data-testid=balances]', 'All square');
  assert.match(await text('.count'), /^0/, 'header count is zero open debts');
  await shot('money-settled.png');

  // Summary for this month: 30 + 40 + 20 = 90, two categories, per-person paid/owed.
  await page.getByTestId('view-summary').click();
  await page.getByTestId('summary-total').waitFor();
  assert.equal((await text('[data-testid=summary-total]')).trim(), '$90.00');
  assert.ok(await page.getByTestId('cat-bar').count() >= 2, 'a bar per category');
  await shot('money-summary.png');
  await page.getByTestId('view-history').click();
  await page.getByTestId('expense-row').first().waitFor();

  // Export CSV: the anchor download fires through the browser.
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('export-csv').click()]);
  assert.match(download.suggestedFilename(), /^expenses-\d{4}-\d{2}-\d{2}\.csv$/);

  assert.deepEqual(pageErrors, [], 'no page errors');
  console.log('OK: money UI test passed (screenshots in shots/money_ui/)');
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server && server.pid) server.kill('SIGTERM');
  fs.rmSync(dataDir, {recursive: true, force: true});
}
