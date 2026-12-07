const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
let playwright;
try { playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright'); }
catch (error) { playwright = require(path.join(path.dirname(path.dirname(process.execPath)), 'node_modules', 'playwright')); }
const { chromium } = playwright;
(async () => {
  const executablePath = process.env.CHROME_EXE || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
  const browser = await chromium.launch({headless:true, executablePath});
  try {
    const page = await browser.newPage();
    const html = fs.readFileSync('core_pjt/web/workflow.html','utf8').replace(/<script type="module">[\s\S]*?<\/script>/,'');
    await page.setContent(html);
    const result = await page.evaluate(async () => {
      CAMERA_RETRY_DELAY_MS = 20;
      let attempts = 0;
      window.fetch = async () => {
        attempts++;
        if (attempts === 1) return {ok:false};
        const bytes = new TextEncoder().encode('--FRAME\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\nabc\r\n');
        return {ok:true, headers:new Headers({'content-type':'multipart/x-mixed-replace; boundary=FRAME'}),
          body:new ReadableStream({start(controller) {controller.enqueue(bytes);}})};
      };
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const box = fragment.querySelector('.cam-box');
      document.body.appendChild(fragment);
      const camera = createRaspberryCameraController(box,'192.168.0.9');
      await new Promise(resolve => setTimeout(resolve,200));
      const value = {attempts,status:box.querySelector('.cam-status-text').textContent,
                     display:box.querySelector('.cam-img').style.display};
      camera.stop();
      return value;
    });
    assert.ok(result.attempts >= 2, 'a failed connection must be retried');
    assert.equal(result.status, '스트리밍 중', 'recovered stream must update the status');
    assert.equal(result.display, 'block', 'recovered frame must be displayed');
    const afterStreamEnds = await page.evaluate(async () => {
      CAMERA_RETRY_DELAY_MS = 20;
      let attempts = 0;
      window.fetch = async () => {
        attempts++;
        const closeStream = attempts === 1;
        const bytes = new TextEncoder().encode('--FRAME\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\nabc\r\n');
        return {ok:true, headers:new Headers({'content-type':'multipart/x-mixed-replace; boundary=FRAME'}),
          body:new ReadableStream({start(controller) {controller.enqueue(bytes); if (closeStream) controller.close();}})};
      };
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const box = fragment.querySelector('.cam-box');
      document.body.appendChild(fragment);
      const camera = createRaspberryCameraController(box,'192.168.0.11');
      await new Promise(resolve => setTimeout(resolve,200));
      const value = {attempts,status:box.querySelector('.cam-status-text').textContent};
      camera.stop();
      return value;
    });
    assert.ok(afterStreamEnds.attempts >= 2, 'an established stream must reconnect after it ends');
    assert.equal(afterStreamEnds.status, '스트리밍 중');
    const stopped = await page.evaluate(async () => {
      CAMERA_RETRY_DELAY_MS = 60;
      let attempts = 0;
      window.fetch = async () => {attempts++; return {ok:false};};
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const box = fragment.querySelector('.cam-box');
      document.body.appendChild(fragment);
      const camera = createRaspberryCameraController(box,'192.168.0.10');
      await new Promise(resolve => setTimeout(resolve,20));
      camera.stop();
      await new Promise(resolve => setTimeout(resolve,180));
      return attempts;
    });
    assert.equal(stopped,1,'unregistered camera must not reconnect');
    console.log('PASS camera retries failures, recovers and stops retrying on removal');
  } finally {await browser.close();}
})().catch(error => {console.error(error);process.exitCode=1;});
