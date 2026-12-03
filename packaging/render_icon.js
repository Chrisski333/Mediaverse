// Rendert assets/icon.svg zu PNG-Dateien (node packaging/render_icon.js).
'use strict';

const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');

async function main() {
  const svg = fs.readFileSync(path.join(ROOT, 'assets', 'icon.svg'), 'utf8');
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1024, height: 1024 } });
  await page.setContent(`<html><body style="margin:0;background:transparent">${svg}</body></html>`);
  const outputs = [[1024, 'assets/icon.png'], [256, 'renderer/img/icon-256.png'], [64, 'renderer/img/icon-64.png']];
  for (const [size, rel] of outputs) {
    await page.setViewportSize({ width: size, height: size });
    await page.evaluate((s) => { const el = document.querySelector('svg'); el.setAttribute('width', s); el.setAttribute('height', s); }, size);
    fs.mkdirSync(path.dirname(path.join(ROOT, rel)), { recursive: true });
    await page.locator('svg').screenshot({ path: path.join(ROOT, rel), omitBackground: true });
    console.log(`${rel} (${size}×${size})`);
  }
  await browser.close();
}

main().catch((e) => { console.error(e); process.exit(1); });
