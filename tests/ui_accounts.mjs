/* Accounts UI end-to-end test with Playwright against a throwaway server.
   Run from the project root: node tests/ui_accounts.mjs
   Playwright is not a project dependency; point PLAYWRIGHT_DIR at a node_modules folder that has it. */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 8465;
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = path.join(ROOT, 'shots/accounts_ui');

const require = createRequire(import.meta.url);
function loadPlaywright(){
  for (const base of [process.env.PLAYWRIGHT_DIR, path.join(ROOT, 'node_modules')].filter(Boolean)){
    try { return require(require.resolve('playwright', {paths: [base]})); } catch(e){}
  }
  try { return require('playwright'); } catch(e){}
  throw new Error('playwright not found: set PLAYWRIGHT_DIR to a node_modules folder that has it');
}

async function waitForServer(){
  for (let i = 0; i < 100; i++){
    try { const r = await fetch(BASE + '/api/health'); if (r.ok) return; } catch(e){}
    await new Promise(r => setTimeout(r, 100));
  }
  throw new Error('server did not start on ' + BASE);
}

async function main(){
  const { chromium } = loadPlaywright();
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'fridgepad-ui-'));
  const server = spawn('python3', ['-I', 'app/server.py'], {
    cwd: ROOT,
    env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: dataDir,
      BACKUP_DIR: path.join(dataDir, 'backup')},
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverErr = '';
  server.stderr.on('data', d => { serverErr += d; });
  let browser;
  try {
    await waitForServer();
    try { browser = await chromium.launch({headless: true}); }
    catch(e){ browser = await chromium.launch({headless: true, executablePath: process.env.CHROMIUM || '/usr/bin/chromium'}); }
    const page = await (await browser.newContext({viewport: {width: 390, height: 844}})).newPage();
    page.on('pageerror', e => console.log('  page error:', e.message));
    const shot = async name => { fs.mkdirSync(SHOTS, {recursive: true}); await page.screenshot({path: path.join(SHOTS, name)}); console.log('  shot', name); };
    const modal = () => page.locator('.modal');

    console.log('households tab, no login anywhere');
    await page.goto(BASE + '/');
    await page.locator('#nav .morebtn').click();
    await page.locator('#nav button[data-id="people"]').click();
    await page.locator('h2', {hasText: 'Households'}).waitFor();
    assert.equal(await page.getByRole('button', {name: 'Log in'}).count(), 0, 'no login overlay');
    assert.equal(await page.locator('input[type=password]').count(), 0, 'no pin field');
    await shot('open.png');

    console.log('add household and switch');
    await page.getByRole('button', {name: 'Add household'}).click();
    await modal().locator('input').nth(0).fill('beach');
    await modal().locator('input').nth(1).fill('Beach');
    await modal().getByRole('button', {name: 'Save'}).click();
    await page.locator('#hhslot .chip', {hasText: 'Beach'}).waitFor();
    await page.locator('#hhslot .chip', {hasText: 'Beach'}).click();
    await page.locator('#hhslot .chip[aria-pressed="true"]', {hasText: 'Beach'}).waitFor();
    await shot('beach.png');
    console.log('OK');
  } finally {
    if (browser) await browser.close();
    server.kill();
    if (serverErr.trim()) console.log('server stderr:\n' + serverErr.trim());
    fs.rmSync(dataDir, {recursive: true, force: true});
  }
}

main().catch(e => { console.error('FAIL:', e.message); process.exit(1); });
