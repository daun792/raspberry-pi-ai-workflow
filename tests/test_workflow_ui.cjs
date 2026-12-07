// Browser regression tests run the real page functions; only camera/model I/O is controlled.
// Usage: node tests/test_workflow_ui.cjs [html-file] [new-report-directory]
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

function loadPlaywright() {
  // An explicit module directory is authoritative; a bad override must not be hidden by fallback.
  if (process.env.PLAYWRIGHT_MODULE) return require(path.resolve(process.env.PLAYWRIGHT_MODULE));
  let localModule;
  try { localModule = require.resolve('playwright'); }
  catch (error) { if (error.code !== 'MODULE_NOT_FOUND') throw error; }
  if (localModule) return require(localModule);
  const bundled = 'C:/Users/SSAFY/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright';
  if (fs.existsSync(bundled)) return require(bundled);
  throw new Error('Playwright is missing. Run npm install --save-dev playwright and npx playwright install chromium, or set PLAYWRIGHT_MODULE to its module directory.');
}
const { chromium } = loadPlaywright();
const chromeCandidates = process.platform === 'win32'
  ? [process.env.PROGRAMFILES, process.env['PROGRAMFILES(X86)'], process.env.LOCALAPPDATA]
      .filter(Boolean).map(root => path.join(root,'Google/Chrome/Application/chrome.exe'))
  : process.platform === 'darwin'
    ? ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
    : ['/usr/bin/google-chrome','/usr/bin/google-chrome-stable'];
const chromeExecutable = process.env.CHROME_EXE || chromeCandidates.find(candidate => fs.existsSync(candidate));

const htmlPath = path.resolve(process.argv[2] || 'core_pjt/web/workflow.html');
const output = process.argv[3] && path.resolve(process.argv[3]);
if (output) fs.mkdirSync(output, {recursive: false});
const source = fs.readFileSync(htmlPath, 'utf8');
// MediaPipe is the external model boundary. Keep the full classic application script unchanged.
const html = source.replace(/<script type="module">[\s\S]*?<\/script>/, '');
const results = [];

async function openPage(browser) {
  const page = await browser.newPage({viewport: {width: 1500, height: 1000}});
  await page.setContent(html.replace('<head>', `<head><script>
    window.__frames = []; window.__frame = {handPresent:false};
    window.requestAnimationFrame = fn => { window.__frames.push(fn); return 1; };
    window.initGestureVideo = () => Promise.resolve(() => window.__frame);
  </script>`));
  await page.locator('[data-tab="tab-dashboard"]').click();
  await page.evaluate(() => {
    const video = document.querySelector('#subtab-local-pc .cam-video');
    Object.defineProperties(video, {readyState: {value: 2}, videoWidth: {value: 640}, videoHeight: {value: 480}});
    // No real camera image or model is substituted with fabricated evidence: this is an automated test.
    captureSnapshotBlob = () => Promise.resolve(null);
    delay = () => Promise.resolve();
    window.__requests = []; window.__responses = []; window.__pending = []; window.__signals = [];
    window.fetch = async (url, options) => {
      if (url !== LLM_ANSWER_ENDPOINT) throw new Error('Unexpected test request: ' + url);
      const body = JSON.parse(options.body);
      window.__requests.push(body);
      window.__signals.push(options.signal);
      const response = window.__responses.shift();
      if (response === 'hold') return new Promise(resolve => window.__pending.push(resolve));
      if (response === 'reject') throw new Error('controlled network failure');
      if (!response) throw new Error('No response fixture');
      return {ok: true, json: async () => response};
    };
    walls = {}; robot = {row:1, col:1, prevRow:null, prevCol:null, facing:'up', path:['1-1']};
    logListEl.textContent = ''; logInitialized = false;
    appendLog('자동화 통제 시험: 벽 없는 격자, 카메라·모델 입력 대체');
    renderGrid(); renderInfoPanel();
  });
  return page;
}

async function frame(page, now, value) {
  await page.evaluate(({now,value}) => {
    window.__frame = value;
    const callbacks = window.__frames.splice(0);
    callbacks.forEach(fn => fn(now));
  }, {now,value});
}
const fist = {handPresent:true, categoryName:'Closed_Fist', direction:'right', fingerCount:0};
const pointing = {handPresent:true, categoryName:'Pointing_Up', direction:'right', fingerCount:1};
const fingers = {handPresent:true, categoryName:'None', direction:'right', fingerCount:3};
async function directionStage(page) {
  await frame(page,100,fist); await frame(page,600,fist);
  await frame(page,700,pointing); await frame(page,1200,pointing);
}
async function completeStage(page) {
  await directionStage(page);
  await frame(page,1700,fingers); await frame(page,2200,fingers);
}
async function send(page, text) {
  await page.locator('#subtab-local-pc .prompt-input').fill(text);
  await page.locator('#subtab-local-pc [data-role="prompt-send-btn"]').click();
}
async function settled(page) {
  await page.waitForFunction(() => !document.querySelector('#subtab-local-pc [data-role="prompt-send-btn"]').disabled);
}
async function installRequestClock(page) {
  await page.evaluate(() => {
    const realSetTimeout = window.setTimeout, realClearTimeout = window.clearTimeout;
    const clock = {now:0,next:0,timers:new Map()};
    window.setTimeout = (fn,ms,...args) => {
      if (ms !== 180000) return realSetTimeout(fn,ms,...args);
      const id = 'request-clock-' + (++clock.next);
      clock.timers.set(id,{at:clock.now+ms,fn:() => fn(...args)});
      return id;
    };
    window.clearTimeout = id => { if (!clock.timers.delete(id)) realClearTimeout(id); };
    window.__advanceRequestClock = ms => {
      clock.now += ms;
      for (const [id,timer] of [...clock.timers]) {
        if (timer.at <= clock.now) { clock.timers.delete(id); timer.fn(); }
      }
    };
  });
}
async function advanceRequestClock(page,ms) {
  await page.evaluate(async ms => {
    __advanceRequestClock(ms);
    for (let i=0;i<20;i++) await Promise.resolve();
  },ms);
}
const move = {tool:'move', args:{direction:'right',steps:3}, need_more_info:false,
  message:'오른쪽으로 3칸 이동합니다.', user_content:'[사용자 질문] 오른쪽으로 3칸 이동.'};

(async () => {
  const browser = await chromium.launch({headless:true,
    ...(chromeExecutable ? {executablePath:path.resolve(chromeExecutable)} : {})});
  async function test(name, body) {
    const page = await openPage(browser);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    try {
      await body(page);
      assert.deepEqual(errors, [], 'unexpected browser script errors');
      results.push({name,passed:true}); console.log('PASS ' + name);
    } catch (error) {
      results.push({name,passed:false,error:error.stack}); console.error('FAIL ' + name + '\n' + error.message);
    } finally { await page.close(); }
  }
  try {
    await test('F305 complete sequence sends once and moves exactly three cells', async page => {
      await page.evaluate(response => __responses.push(response), move);
      await completeStage(page);
      await frame(page,2300,{handPresent:false}); await frame(page,2800,{handPresent:false});
      await settled(page);
      const result = await page.evaluate(() => ({requests:__requests, row:robot.row, col:robot.col, path:robot.path}));
      assert.equal(result.requests.length,1);
      assert.equal(result.requests[0].prompt,'오른쪽으로, 3칸 이동.');
      assert.deepEqual([result.row,result.col],[1,4]);
      assert.deepEqual(result.path,['1-1','1-2','1-3','1-4']);
      await frame(page,3300,{handPresent:false});
      assert.equal(await page.evaluate(() => __requests.length),1);
    });
    await test('F305 incomplete input and five-second timeout do not submit', async page => {
      await directionStage(page);
      await frame(page,1300,{handPresent:false}); await frame(page,1800,{handPresent:false});
      assert.equal(await page.locator('#subtab-local-pc .prompt-input').inputValue(),'');
      await frame(page,2000,fist); await frame(page,2500,fist);
      await frame(page,7500,pointing);
      assert.equal(await page.evaluate(() => __requests.length),0);
      assert.match(await page.locator('.gesture-input-msg').textContent(),/5초/);
    });
    await test('F305 completed input waits for hand removal beyond five seconds', async page => {
      await page.evaluate(response => __responses.push(response),move);
      await completeStage(page);
      await frame(page,5700,fingers);
      assert.equal(await page.evaluate(() => __requests.length),0);
      assert.equal(await page.locator('#subtab-local-pc .prompt-input').inputValue(),'오른쪽으로, 3칸 이동.');
      await frame(page,5800,{handPresent:false}); await frame(page,6300,{handPresent:false});
      await settled(page);
      assert.equal(await page.evaluate(() => __requests.length),1);
      assert.equal(await page.evaluate(() => robot.col),4);
    });
    await test('F305 recognition error cannot count as hand removal', async page => {
      await page.evaluate(response => __responses.push(response), move);
      await completeStage(page);
      await frame(page,2300,{handPresent:false,error:true});
      await frame(page,2800,{handPresent:false,error:true});
      assert.equal(await page.evaluate(() => __requests.length),0);
      assert.equal(await page.locator('#subtab-local-pc .prompt-input').inputValue(),'');
    });
    await test('F305 manual request cancels active sequence and blocks automatic duplicate', async page => {
      await directionStage(page);
      await page.evaluate(() => __responses.push('hold','hold'));
      await send(page,'앞에 뭐 있어?');
      await page.waitForFunction(() => __requests.length === 1);
      await frame(page,1700,fingers); await frame(page,2200,fingers);
      await frame(page,2300,{handPresent:false}); await frame(page,2800,{handPresent:false});
      assert.equal(await page.evaluate(() => __requests.length),1);
      assert.equal(await page.locator('#subtab-local-pc .prompt-input').inputValue(),'');
      assert.equal(await page.locator('#subtab-local-pc .box.prompt').evaluate(el => el.classList.contains('gesture-active')),false);
    });
    await test('submission entry rejects duplicate events while request is pending', async page => {
      await page.evaluate(() => __responses.push('hold','hold'));
      await send(page,'오른쪽으로 3칸 가');
      await page.waitForFunction(() => __requests.length === 1);
      await page.evaluate(() => {
        const panel = document.getElementById('subtab-local-pc');
        panel.querySelector('.prompt-input').value = '오른쪽으로 3칸 가';
        panel.querySelector('[data-role="prompt-send-btn"]').dispatchEvent(new Event('click'));
      });
      assert.equal(await page.evaluate(() => __requests.length),1);
    });
    await test('each successful turn retains only its latest pair including final move and describe', async page => {
      await page.evaluate(() => __responses.push(
        {tool:'ask',args:{steps:2},need_more_info:true,message:'어느 쪽으로 2칸 갈까요?',user_content:'[사용자 질문] 저쪽으로 2칸 가'},
        {tool:'move',args:{direction:'right',steps:2},need_more_info:false,message:'오른쪽으로 2칸 이동합니다.',user_content:'[사용자 질문] 오른쪽'},
        {tool:'describe',args:{},need_more_info:false,message:'사람이 있습니다.',user_content:'[사용자 질문] 앞에 뭐 있어?'}));
      await send(page,'저쪽으로 2칸 가'); await settled(page);
      assert.equal(await page.evaluate(() => robot.col),1);
      assert.equal(await page.evaluate(() => getConversationState(document.querySelector('#subtab-local-pc .box.workflow')).awaitingFollowUp),true);
      await send(page,'오른쪽'); await settled(page);
      assert.equal(await page.evaluate(() => robot.col),3);
      const history = await page.evaluate(() => __requests[1].history);
      assert.equal(history.length,2); assert.equal(JSON.parse(history[1].content).args.steps,2);
      await send(page,'앞에 뭐 있어?'); await settled(page);
      assert.equal(await page.evaluate(() => robot.col),3);
      const finalHistory = await page.evaluate(() => __requests[2].history);
      assert.equal(finalHistory.length,2);
      assert.equal(finalHistory[0].content,'[사용자 질문] 오른쪽');
      assert.equal(JSON.parse(finalHistory[1].content).tool,'move');
      const state = await page.evaluate(() => getConversationState(document.querySelector('#subtab-local-pc .box.workflow')));
      assert.equal(state.history.length,2);
      assert.equal(state.history[0].content,'[사용자 질문] 앞에 뭐 있어?');
      assert.equal(state.awaitingFollowUp,false);
      if (output) {
        await page.locator('[data-tab="tab-simulator"]').click();
        await page.screenshot({path:path.join(output,'simulator.png'),fullPage:true});
      }
    });
    await test('repeated ask turns remain bounded to one pair', async page => {
      await page.evaluate(() => {
        for(let i=0;i<14;i++) __responses.push({tool:'ask',args:{steps:2},need_more_info:true,
          message:'어느 쪽으로 2칸 갈까요?',user_content:'[사용자 질문] 방향 불명 '+i});
      });
      for(let i=0;i<14;i++) { await send(page,'방향 불명 '+i); await settled(page); }
      const state = await page.evaluate(() => ({lengths:__requests.map(r => r.history.length),
        history:getConversationState(document.querySelector('#subtab-local-pc .box.workflow')).history}));
      assert.deepEqual(state.lengths,[0,2,2,2,2,2,2,2,2,2,2,2,2,2]);
      assert.equal(state.history.length,2); assert.match(state.history[0].content,/13$/);
    });
    await test('new conversation clears idle context but preserves answers and robot path', async page => {
      await page.evaluate(response => __responses.push(response,
        {tool:'describe',args:{},need_more_info:false,message:'새 질문 답변',user_content:'[사용자 질문] 뭐 있어?'}),move);
      await send(page,'오른쪽으로 3칸 가'); await settled(page);
      const reset = page.locator('#subtab-local-pc [data-role="conversation-reset-btn"]');
      assert.equal(await reset.count(),1,'new conversation control must be present');
      const before = await page.evaluate(() => ({path:robot.path.slice(),log:document.querySelector('#subtab-local-pc [data-role="answer-log"]').textContent}));
      await reset.click();
      const after = await page.evaluate(() => ({path:robot.path.slice(),log:document.querySelector('#subtab-local-pc [data-role="answer-log"]').textContent,
        state:getConversationState(document.querySelector('#subtab-local-pc .box.workflow'))}));
      assert.deepEqual(after.path,before.path); assert.equal(after.log,before.log);
      assert.deepEqual(after.state,{history:[],awaitingFollowUp:false});
      await send(page,'뭐 있어?'); await settled(page);
      assert.deepEqual(await page.evaluate(() => __requests[1].history),[]);
    });
    await test('new conversation cannot reset context while submission is busy', async page => {
      await page.evaluate(() => __responses.push(
        {tool:'ask',args:{steps:2},need_more_info:true,message:'방향?',user_content:'[사용자 질문] 저쪽으로 2칸'},'hold'));
      await send(page,'저쪽으로 2칸'); await settled(page);
      await send(page,'오른쪽');
      await page.waitForFunction(() => __requests.length===2);
      const reset = page.locator('#subtab-local-pc [data-role="conversation-reset-btn"]');
      assert.equal(await reset.count(),1);
      assert.equal(await reset.isDisabled(),true);
      await reset.dispatchEvent('click');
      const state = await page.evaluate(() => getConversationState(document.querySelector('#subtab-local-pc .box.workflow')));
      assert.equal(state.history.length,2); assert.equal(state.awaitingFollowUp,true);
    });
    await test('A3 and A4 time out after 180 seconds without accepting late results', async page => {
      await installRequestClock(page);
      await page.evaluate(() => {
        __imageRequests=[]; __imageResults=[];
        fetch = (url,options) => new Promise(resolve => __imageRequests.push({url,options,resolve}));
        requestYoloDetect(new Blob(['image']),null,document.querySelector('#subtab-local-pc [data-role="yolo-result"]')).then(x=>__imageResults.push(x));
        requestVlmDescribe(new Blob(['image']),document.querySelector('#subtab-local-pc [data-role="vlm-result"]')).then(x=>__imageResults.push(x));
      });
      await advanceRequestClock(page,179999);
      assert.equal(await page.evaluate(() => __imageResults.length),0);
      await advanceRequestClock(page,1);
      assert.equal(await page.evaluate(() => __imageResults.length),2);
      assert.equal(await page.evaluate(() => __imageRequests.every(r=>r.options.signal.aborted)),true);
      await page.evaluate(async () => {
        for(const r of __imageRequests) r.resolve({ok:true,json:async()=>({objects:[],summary:'LATE YOLO',description:'LATE VLM'})});
        for(let i=0;i<10;i++) await Promise.resolve();
      });
      assert.doesNotMatch(await page.locator('#subtab-local-pc [data-role="yolo-result"]').textContent(),/LATE/);
      assert.doesNotMatch(await page.locator('#subtab-local-pc [data-role="vlm-result"]').textContent(),/LATE/);
    });
    await test('A5 timeout unlocks input preserves ask context and ignores late move', async page => {
      await installRequestClock(page);
      await page.evaluate(() => __responses.push(
        {tool:'ask',args:{steps:2},need_more_info:true,message:'방향?',user_content:'[사용자 질문] 저쪽으로 2칸'},'hold'));
      await send(page,'저쪽으로 2칸'); await settled(page);
      await send(page,'오른쪽'); await page.waitForFunction(() => __requests.length===2);
      await advanceRequestClock(page,179999);
      assert.equal(await page.locator('#subtab-local-pc [data-role="prompt-send-btn"]').isDisabled(),true);
      await advanceRequestClock(page,1);
      assert.equal(await page.locator('#subtab-local-pc [data-role="prompt-send-btn"]').isDisabled(),false);
      assert.equal(await page.evaluate(() => __signals[1].aborted),true);
      const state = await page.evaluate(() => getConversationState(document.querySelector('#subtab-local-pc .box.workflow')));
      assert.equal(state.history.length,2); assert.equal(state.awaitingFollowUp,true);
      await page.evaluate(async response => {
        __pending[0]({ok:true,json:async()=>response});
        for(let i=0;i<20;i++) await Promise.resolve();
      },move);
      assert.equal(await page.evaluate(() => robot.col),1);
    });
    await test('unexpected capture rejection unlocks input and preserves context', async page => {
      await page.evaluate(() => {
        getConversationState(document.querySelector('#subtab-local-pc .box.workflow')).history=[
          {role:'user',content:'[사용자 질문] 이전 질문'},{role:'assistant',content:'{}'}];
        captureSnapshotBlob=()=>Promise.reject(new Error('controlled capture failure'));
      });
      await send(page,'오른쪽');
      await page.evaluate(async () => { for(let i=0;i<20;i++) await Promise.resolve(); });
      assert.equal(await page.locator('#subtab-local-pc [data-role="prompt-send-btn"]').isDisabled(),false);
      assert.equal(await page.evaluate(() => getConversationState(document.querySelector('#subtab-local-pc .box.workflow')).history.length),2);
      assert.match(await page.locator('#subtab-local-pc [data-role="llm-answer-text"]').textContent(),/오류|실패/);
    });
    await test('network error preserves pending ask context and unlocks submission', async page => {
      await page.evaluate(() => __responses.push(
        {tool:'ask',args:{steps:2},need_more_info:true,message:'어느 쪽으로 2칸 갈까요?',user_content:'[사용자 질문] 저쪽으로 2칸 가'},'reject'));
      await send(page,'저쪽으로 2칸 가'); await settled(page);
      await send(page,'오른쪽'); await settled(page);
      const state = await page.evaluate(() => getConversationState(document.querySelector('#subtab-local-pc .box.workflow')));
      assert.equal(state.awaitingFollowUp,true); assert.equal(state.history.length,2);
      assert.equal(await page.evaluate(() => robot.col),1);
    });
    await test('8x8 boundary wall stop and backtracking preserve actual path and logs', async page => {
      const state = await page.evaluate(() => {
        applyRobotMove('up',2);
        const boundary = {row:robot.row,col:robot.col,facing:robot.facing};
        walls = {'1-3':true}; applyRobotMove('right',5);
        const blocked = {row:robot.row,col:robot.col,log:logListEl.firstChild.textContent};
        applyRobotMove('left',1);
        return {boundary,blocked,path:robot.path,prev:[robot.prevRow,robot.prevCol],current:[robot.row,robot.col]};
      });
      assert.deepEqual(state.boundary,{row:1,col:1,facing:'up'});
      assert.equal(state.blocked.col,2); assert.match(state.blocked.log,/벽에 막혀/);
      assert.deepEqual(state.path,['1-1','1-2','1-1']);
      assert.deepEqual(state.prev,[1,2]); assert.deepEqual(state.current,[1,1]);
      assert.equal(await page.locator('#sim-grid .sim-cell').count(),64);
    });
    await test('wall generation remains connected when all random attempts fail', async page => {
      const state = await page.evaluate(() => {
        Math.random = () => 0.999999; // identity shuffle repeatedly isolates start at (1,1)
        randomizeWalls();
        return {connected:isFullyConnectedFromStart(walls,64-Object.keys(walls).length),
          start:!!walls['1-1'],current:!!walls[robot.row+'-'+robot.col],count:Object.keys(walls).length,
          log:logListEl.firstChild.textContent};
      });
      assert.equal(state.connected,true);
      assert.equal(state.start,false); assert.equal(state.current,false);
      assert.match(state.log,new RegExp(state.count+'개 칸'));
    });
  } finally { await browser.close(); }
  const report = {created_at:new Date().toISOString(),html:htmlPath,
    evidence_type:'Automated browser test with controlled model/camera inputs; not a real hand recognition demonstration',
    passed:results.every(r=>r.passed),results};
  if (output) fs.writeFileSync(path.join(output,'results.json'),JSON.stringify(report,null,2));
  console.log(`${results.filter(r=>r.passed).length}/${results.length} PASS`);
  process.exitCode = report.passed ? 0 : 1;
})().catch(error => { console.error(error); process.exitCode=1; });
