const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fs = require('fs');
const path = require('path');
const assert = require('assert');

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME_EXE, headless: true});
  try {
    const page = await browser.newPage();
    const html = fs.readFileSync(path.resolve('core_pjt/web/workflow.html'));
    const bundle = fs.readFileSync(path.resolve('source/2회차_web/mediapipe/vision_bundle.mjs'));
    let requested;
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.pathname === '/') return route.fulfill({status: 200, contentType: 'text/html', body: html});
      if (url.pathname === '/mediapipe/vision_bundle.mjs') {
        requested = url;
        // Simulate the old text/plain cache at the original URL; an asset
        // version must route the page to a new cache entry.
        return route.fulfill({status: 200, contentType: url.search ? 'text/javascript' : 'text/plain', body: bundle});
      }
      return route.fulfill({status: 404, body: 'not found'});
    });
    await page.goto('http://test.local/', {waitUntil: 'load'});
    await page.waitForTimeout(1000);
    const gestureAvailable = await page.evaluate(() => typeof window.recognizeGesture === 'function');
    assert.ok(requested && requested.search, 'module must use a new cache key');
    assert.ok(gestureAvailable, 'gesture module must load despite cached old MIME');
    console.log('PASS gesture module loads with a fresh URL despite cached text/plain');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
