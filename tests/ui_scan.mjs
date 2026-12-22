/* Playwright check for the camera barcode scanner, against its own server on port 8468.
   A generated barcode video is fed in as the camera, so the whole path runs: video -> detector -> /api/stock/scan.
   Needs zint and ffmpeg. Run from the project root:
   NODE_PATH=<node_modules with playwright> CHROMIUM=/usr/bin/chromium node tests/ui_scan.mjs */
import { createRequire } from 'module';
import { spawn, execFileSync } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';

const { chromium } = createRequire(import.meta.url)('playwright');
const PORT = 8468, BASE = 'http://127.0.0.1:' + PORT;
const ROOT = path.resolve(import.meta.dirname, '..');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const assert = (cond, msg) => { if (!cond) throw new Error(msg); };
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'cove-scan-'));

const post = async (p, body) => (await fetch(BASE + p, {method: 'POST',
  headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})).json();
const products = async () => (await fetch(BASE + '/api/products')).json();

function cameraVideo(symbology, data){
  const png = path.join(tmp, data + '.png'), out = path.join(tmp, data + '.mjpeg');
  execFileSync('zint', ['-b', symbology, '-d', data, '--scale=2', '-o', png]);
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-loop', '1', '-i', png, '-t', '1', '-r', '10',
    '-vf', 'pad=1280:720:(ow-iw)/2:(oh-ih)/2:white,format=yuvj420p', '-q:v', '3', out]);
  return out;
}

const server = spawn('python3', ['-I', 'app/server.py'], {cwd: ROOT, stdio: 'ignore',
  env: {...process.env, PORT: String(PORT), HOST: '127.0.0.1', NO_AUTO_ENRICH: '1', DATA_DIR: path.join(tmp, 'data'),
        BACKUP_DIR: path.join(tmp, 'backups')}});

async function withScanner(video, init, check){
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM || undefined, args: [
    '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', '--use-file-for-fake-video-capture=' + video]});
  try {
    const ctx = await browser.newContext({viewport: {width: 390, height: 844}, permissions: ['camera']});
    if (init) await ctx.addInitScript(init);
    const page = await ctx.newPage();
    const outside = [];
    page.on('request', r => { if (/^https?:/.test(r.url()) && !r.url().startsWith(BASE)) outside.push(r.url()); });
    await page.goto(BASE + '/#stock/scan');
    await check(page);
    assert(!outside.length, 'scanner fetched from outside: ' + outside.join(', '));
  } finally { await browser.close(); }
}

const qtyBecomes = async (page, name, qty) => {
  for (let i = 0; i < 60; i++){
    const p = (await products()).find(x => x.name === name);
    if (p && p.qty >= qty) return;
    await sleep(200);
  }
  throw new Error(name + ' was never scanned; page says: ' + await page.locator('#app, body').first().innerText());
};

let failed = 0;
const test = async (name, fn) => {
  try { await fn(); console.log('ok   ' + name); }
  catch(e){ failed++; console.log('FAIL ' + name + '\n     ' + e.message.replace(/\s+/g, ' ').slice(0, 500)); }
};

try {
  for (let i = 0; i < 100; i++){ try { if ((await fetch(BASE + '/api/health')).ok) break; } catch(e){} await sleep(100); }
  await post('/api/products', {name: 'Test spread', barcode: '3017620422003'});
  await post('/api/products', {name: 'Test cereal', barcode: '016000275263'});
  const ean = cameraVideo('EANX', '3017620422003'), upc = cameraVideo('UPCA', '016000275263');

  await test('EAN-13 in a browser without BarcodeDetector',
    () => withScanner(ean, () => { delete window.BarcodeDetector; }, p => qtyBecomes(p, 'Test spread', 1)));
  await test('UPC-A matches a product saved with 12 digits',
    () => withScanner(upc, () => { delete window.BarcodeDetector; }, p => qtyBecomes(p, 'Test cereal', 1)));
  await test('BarcodeDetector that supports no formats',
    () => withScanner(ean, () => { window.BarcodeDetector = class {
      static async getSupportedFormats(){ return []; }
      async detect(){ throw new Error('service unavailable'); } }; }, p => qtyBecomes(p, 'Test spread', 2)));
  await test('BarcodeDetector that always fails while scanning',
    () => withScanner(ean, () => { window.BarcodeDetector = class {
      static async getSupportedFormats(){ return ['ean_13', 'upc_a']; }
      async detect(){ throw new Error('service unavailable'); } }; }, p => qtyBecomes(p, 'Test spread', 3)));
  await test('BarcodeDetector that never finds anything',
    () => withScanner(ean, () => { window.BarcodeDetector = class {
      static async getSupportedFormats(){ return ['ean_13', 'upc_a']; }
      async detect(){ return []; } }; }, p => qtyBecomes(p, 'Test spread', 4)));
  await test('BarcodeDetector that never answers',
    () => withScanner(ean, () => { window.BarcodeDetector = class {
      static async getSupportedFormats(){ return ['ean_13', 'upc_a']; }
      detect(){ return new Promise(() => {}); } }; }, p => qtyBecomes(p, 'Test spread', 5)));
  await test('camera video is really muted, so autoplay is allowed without a tap',
    () => withScanner(ean, null, async p => {
      await p.waitForSelector('video', {state: 'attached'});
      assert(await p.evaluate(() => document.querySelector('video').muted), 'video.muted is false'); }));
  await test('camera is asked for a sharp picture',
    () => withScanner(ean, () => { delete window.BarcodeDetector; }, async p => {
      await p.waitForFunction(() => { const v = document.querySelector('video'); return v && v.videoWidth > 0; }, null, {timeout: 8000});
      const w = await p.evaluate(() => document.querySelector('video').videoWidth);
      assert(w >= 1280, 'camera picture is only ' + w + ' px wide'); }));
} finally {
  server.kill();
  fs.rmSync(tmp, {recursive: true, force: true});
}
process.exit(failed ? 1 : 0);
