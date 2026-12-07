const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
let playwright;
try { playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright'); }
catch (error) {
  if (process.env.PLAYWRIGHT_MODULE || error.code !== 'MODULE_NOT_FOUND') throw error;
  playwright = require(path.join(path.dirname(path.dirname(process.execPath)), 'node_modules', 'playwright'));
}
const {chromium} = playwright;
(async () => {
  const systemChrome = process.platform === 'win32'
    ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : '/usr/bin/google-chrome';
  const executablePath = process.env.CHROME_EXE || (fs.existsSync(systemChrome) ? systemChrome : undefined);
  const browser = await chromium.launch({headless: true, ...(executablePath ? {executablePath} : {})});
  try {
    const page = await browser.newPage();
    const html = fs.readFileSync('core_pjt/web/workflow.html', 'utf8').replace(/<script type="module">[\s\S]*?<\/script>/, '');
    await page.setContent(html);
    const testPage = await browser.newPage();
    await testPage.setContent(html);
    const fifo = await testPage.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.fifo = {ip:'192.168.0.9'};
      window.setInterval = fn => { window.__pollFifo = fn; return 1; };
      const responses = [
        {seq:0,text:'',session_id:'a'},
        {seq:1,text:'첫 번째',session_id:'a'},
        {seq:2,text:'두 번째',session_id:'a'},
        {seq:3,text:'세 번째',session_id:'a'}
      ];
      window.fetch = async url => String(url).includes('/api/voice-events')
        ? {ok:false,status:404} : {ok:true,json:async()=>responses.shift()};
      const calls = [];
      let release;
      runWorkflow = async (p,id,text) => {
        calls.push(text);
        if (text === '첫 번째') await new Promise(resolve => { release = resolve; });
      };
      setupPromptAnswer(panel,'fifo');
      for (let i=0;i<4;i++) { window.__pollFifo(); await new Promise(r=>setTimeout(r,10)); }
      release();
      await new Promise(r=>setTimeout(r,50));
      return calls;
    });
    assert.deepEqual(fifo,['첫 번째','두 번째','세 번째'],'voice utterances must be processed in FIFO order without dropping queued input');
    await testPage.close();

    const multiPage = await browser.newPage();
    await multiPage.setContent(html);
    const multiDevice = await multiPage.evaluate(async () => {
      const polls=[]; const calls=[]; let release;
      window.setInterval=fn=>{polls.push(fn);return polls.length;};
      const replies={
        '192.168.0.1':[{seq:0,text:''},{seq:1,text:'A1'},{seq:2,text:'A2'},{seq:3,text:'A3'}],
        '192.168.0.2':[{seq:0,text:''},{seq:1,text:'B1'}]
      };
      window.fetch=async url=>String(url).includes('/api/voice-events')
        ? {ok:false,status:404} : {ok:true,json:async()=>replies[decodeURIComponent(String(url).split('ip=')[1])].shift()};
      runWorkflow=async (panel,id,text)=>{
        calls.push(id+':'+text);
        if(text==='A1') await new Promise(resolve=>{release=resolve;});
      };
      for(const [id,ip] of [['a','192.168.0.1'],['b','192.168.0.2']]){
        const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
        const panel=fragment.querySelector('.subtab-panel'); document.body.appendChild(fragment);
        devices[id]={ip}; setupPromptAnswer(panel,id);
      }
      async function poll(i){polls[i]();await new Promise(resolve=>setTimeout(resolve,10));}
      await poll(0); await poll(1); await poll(0); await poll(1); await poll(0); await poll(0);
      const beforeRelease=[...calls]; release(); await new Promise(resolve=>setTimeout(resolve,50));
      return {beforeRelease,calls};
    });
    assert.deepEqual(multiDevice.beforeRelease,['a:A1','b:B1'],'a busy device must not block another device');
    assert.deepEqual(multiDevice.calls,['a:A1','b:B1','a:A2','a:A3'],'each device must keep an independent FIFO');
    await multiPage.close();

    const statusPage = await browser.newPage();
    await statusPage.setContent(html);
    const disconnected = await statusPage.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel'); document.body.appendChild(fragment);
      devices.offline={ip:'192.168.0.9'};
      window.setInterval=fn=>{window.__pollOffline=fn;return 1;};
      window.fetch=async()=>{throw new Error('offline');};
      runWorkflow=async()=>{};
      setupPromptAnswer(panel,'offline');
      for(let i=0;i<5;i++){window.__pollOffline();await new Promise(r=>setTimeout(r,10));}
      panel.querySelector('.prompt-input').value='시험';
      panel.querySelector('[data-role="prompt-send-btn"]').click();
      await new Promise(r=>setTimeout(r,20));
      const badge=panel.querySelector('.voice-badge');
      const voiceStatus=panel.querySelector('[data-role="voice-status"]');
      return {text:badge && badge.textContent, display:badge && badge.style.display,
              voiceStatus:voiceStatus && voiceStatus.textContent};
    });
    assert.match(disconnected.text,/연결 끊김/,'offline state must remain visible after another request');
    assert.notEqual(disconnected.display,'none');
    assert.match(disconnected.voiceStatus || '',/연결 끊김/,'voice connection must have a dedicated visible status');
    await statusPage.close();

    const llmPage = await browser.newPage();
    await llmPage.setContent(html);
    const llmFailure = await llmPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.llmFail={ip:'192.168.0.9'};
      captureSnapshotBlob=async()=>null; delay=async()=>{};
      window.fetch=async()=>({ok:false,status:502,json:async()=>({error:'device_llm_unreachable'})});
      await runWorkflow(panel,'llmFail','오른쪽','text');
      return {answer:panel.querySelector('[data-role="llm-answer-text"]').textContent,
              status:panel.querySelector('[data-role="llm-status"]')?.textContent||''};
    });
    assert.match(llmFailure.answer,/라즈베리파이/,'device text errors should explain the Pi LLM failure');
    assert.match(llmFailure.status,/오류|끊김/,'device panel must display LLM error status');
    await llmPage.close();

    const llmIsolationPage = await browser.newPage();
    await llmIsolationPage.setContent(html);
    const llmIsolation = await llmIsolationPage.evaluate(async () => {
      const panels=[];
      for(const [id,ip] of [['a','192.168.0.1'],['b','192.168.0.2']]){
        const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
        const panel=fragment.querySelector('.subtab-panel'); document.body.appendChild(fragment);
        devices[id]={ip}; panels.push(panel);
      }
      captureSnapshotBlob=async()=>null; delay=async()=>{};
      let release;
      requestLlmAnswer=async (prompt,yolo,vlm,history,source,ip)=>{
        if(ip==='192.168.0.1') return await new Promise(resolve=>{release=resolve;});
        return {tool:'describe',args:{},message:'정상',needMoreInfo:false,userContent:prompt};
      };
      const slow=runWorkflow(panels[0],'a','질문','text');
      await new Promise(resolve=>setTimeout(resolve,10));
      await runWorkflow(panels[1],'b','질문','text');
      const waiting=panels.map(p=>p.querySelector('[data-role="llm-status"]').textContent);
      release({error:true,errorKind:'device_unreachable',message:'연결 오류'});
      await slow;
      return {waiting,after:panels.map(p=>p.querySelector('[data-role="llm-status"]').textContent)};
    });
    assert.match(llmIsolation.waiting[0],/처리 중/);
    assert.match(llmIsolation.waiting[1],/응답 확인/);
    assert.match(llmIsolation.after[0],/연결 오류/);
    assert.match(llmIsolation.after[1],/응답 확인/,'one device LLM failure must not alter another status');
    await llmIsolationPage.close();

    const registrationPage = await browser.newPage();
    await registrationPage.setContent(html);
    const customName = await registrationPage.evaluate(() => {
      const block=document.querySelector('.device-block[data-block-id="1"]');
      const name=block.querySelector('[data-role="name-input"]');
      if (!name) return null;
      block.querySelector('[data-role="block-head"]').click();
      name.value='작업용 Pi';
      block.querySelector('[data-role="ip-input"]').value='192.168.0.1';
      block.querySelector('[data-role="confirm-btn"]').click();
      const result={name:devices['1']?.name,tab:document.querySelector('[data-subtab="subtab-device-1"]')?.textContent};
      unregisterDevice('1');
      result.nameAfterRemoval=name.value;
      block.querySelector('[data-role="ip-input"]').value='192.168.0.2';
      block.querySelector('[data-role="confirm-btn"]').click();
      result.defaultName=devices['1']?.name;
      return result;
    });
    assert.deepEqual(customName,{name:'작업용 Pi',tab:'작업용 Pi',nameAfterRemoval:'',defaultName:'1번 기기'},
      'registered device uses its supplied name and a new registration falls back to its default');
    await registrationPage.close();
    const result = await page.evaluate(async () => {
      if (typeof requestDeviceOutputs !== 'function') return {implemented:false};
      const calls = [];
      window.fetch = async (url, options) => {
        calls.push({url, body:JSON.parse(options.body)});
        return {ok:url !== '/api/robot-signal'};
      };
      const outcome = await requestDeviceOutputs('192.168.0.1', 'left');
      return {implemented:true, calls, outcome};
    });
    assert.equal(result.implemented, true, 'device outputs should be connected');
    assert.deepEqual(result.calls, [
      {url:'/api/oled-display',body:{ip:'192.168.0.1',direction:'left'}},
      {url:'/api/robot-signal',body:{ip:'192.168.0.1',direction:'left'}}
    ]);
    assert.equal(result.outcome.oled, true);
    assert.equal(result.outcome.led, false);
    const upward = await page.evaluate(async () => {
      const calls = [];
      window.fetch = async (url, options) => {
        calls.push({url, body: JSON.parse(options.body)});
        return {ok: true};
      };
      const outcome = await requestDeviceOutputs('192.168.0.1', 'up');
      return {calls, outcome};
    });
    assert.deepEqual(upward.calls, [
      {url:'/api/oled-display',body:{ip:'192.168.0.1',direction:'up'}}
    ]);
    assert.deepEqual(upward.outcome, {oled:true, led:null});
    const timedOut = await page.evaluate(async () => {
      DEVICE_OUTPUT_TIMEOUT_MS = 20;
      window.fetch = () => new Promise(() => {});
      return await requestDeviceOutputs('192.168.0.1', 'down');
    });
    assert.deepEqual(timedOut, {oled:false,led:null}, 'unresponsive device is not reported as successful');

    const llmRequest = await page.evaluate(async () => {
      let request;
      requestJsonWithTimeout = async (url, options) => {
        request = JSON.parse(options.body);
        return {tool:'describe',args:{},message:'확인'};
      };
      await requestLlmAnswer('무엇이 보이나요?', '', '', [], 'text', '192.168.0.1', 'unknown', '');
      return request;
    });
    assert.equal(llmRequest.source, 'device', 'text from a device tab uses its LLM');
    assert.equal(llmRequest.ip, '192.168.0.1');

    const mappedSequence = await page.evaluate(async () => {
      requestJsonWithTimeout = async () => ({tool:'move',args:{direction:'right',steps:2},
        then:[{direction:'up',steps:1}],message:'오른쪽 → 위'});
      return await requestLlmAnswer('오른쪽 2칸 가고 위로 1칸', '', '', [], 'text', '192.168.0.1', 'unknown', '');
    });
    assert.deepEqual(mappedSequence.then, [{direction:'up',steps:1}], 'the response must preserve the remaining moves');

    const sequence = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.sequence = {ip:'192.168.0.1'};
      captureSnapshotBlob = async () => null;
      delay = async () => {};
      requestLlmAnswer = async () => ({tool:'move',args:{direction:'right',steps:2},
        then:[{direction:'up',steps:1}],needMoreInfo:false,message:'오른쪽 → 위',userContent:'연속 이동'});
      const calls = [];
      window.fetch = async (url, options) => {
        calls.push({url,direction:JSON.parse(options.body).direction});
        return {ok:true};
      };
      await runWorkflow(panel, 'sequence', '오른쪽 2칸 가고 위로 1칸', 'text');
      return calls;
    });
    assert.deepEqual(sequence, [
      {url:'/api/oled-display',direction:'right'}, {url:'/api/robot-signal',direction:'right'},
      {url:'/api/oled-display',direction:'up'}
    ], 'device output must follow the sequence and only request the LED for left/right');

    const sequenceFailure = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      const calls = [];
      window.fetch = async (url, options) => {
        calls.push({url,direction:JSON.parse(options.body).direction});
        return {ok:url !== '/api/robot-signal'};
      };
      await runWorkflow(panel, 'sequence', '오른쪽 2칸 가고 위로 1칸', 'text');
      return {calls,failed:panel.querySelectorAll('.workflow-steps .step')[4].classList.contains('failed')};
    });
    assert.deepEqual(sequenceFailure.calls, [
      {url:'/api/oled-display',direction:'right'}, {url:'/api/robot-signal',direction:'right'}
    ], 'a failed output must not send the following movement');
    assert.equal(sequenceFailure.failed, true);

    const simulation = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      walls = {}; robot = {row:4,col:2,prevRow:null,prevCol:null,facing:'up',path:['4-2']};
      await runWorkflow(panel, LOCAL_PC_ROBOT_ID, '오른쪽 2칸 가고 위로 1칸', 'text');
      const moved = {row:robot.row,col:robot.col,path:[...robot.path]};
      walls = {'4-3':true}; robot = {row:4,col:2,prevRow:null,prevCol:null,facing:'up',path:['4-2']};
      await runWorkflow(panel, LOCAL_PC_ROBOT_ID, '오른쪽 2칸 가고 위로 1칸', 'text');
      return {moved,blocked:{row:robot.row,col:robot.col,path:[...robot.path]}};
    });
    assert.deepEqual(simulation.moved, {row:3,col:4,path:['4-2','4-3','4-4','3-4']});
    assert.deepEqual(simulation.blocked, {row:4,col:2,path:['4-2']}, 'a blocked first move stops the sequence');

    const registeredEmpty = await page.evaluate(() => {
      const block = document.querySelector('.device-block[data-block-id="1"]');
      block.querySelector('[data-role="block-head"]').click();
      block.querySelector('[data-role="ip-input"]').value = '';
      block.querySelector('[data-role="confirm-btn"]').click();
      return !!devices['1'];
    });
    assert.equal(registeredEmpty, false, 'an empty address must not create a device');

    const workflow = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.test = {ip:'192.168.0.1'};
      captureSnapshotBlob = async () => null;
      delay = async () => {};
      requestLlmAnswer = async () => ({tool:'move',args:{direction:'right',steps:2},
        needMoreInfo:false,message:'오른쪽으로 2칸',userContent:'오른쪽으로 2칸'});
      window.fetch = async (url) => ({ok:url === '/api/oled-display'});
      await runWorkflow(panel, 'test', '오른쪽으로 2칸', 'text');
      const state = getConversationState(panel.querySelector('.box.workflow'));
      const step = panel.querySelectorAll('.workflow-steps .step')[4];
      return {text:panel.querySelector('[data-role="answer-log"]').textContent,
              failed:step.classList.contains('failed'),done:step.classList.contains('done'),
              history:state.history};
    });
    assert.match(workflow.text, /OLED 전송 완료/);
    assert.match(workflow.text, /LED 전송 실패/);
    assert.equal(workflow.failed, true);
    assert.equal(workflow.done, false);
    assert.equal(workflow.history.length, 0, 'device output failure preserves the previous empty history');

    const followup = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.followup = {ip:'192.168.0.8'};
      const replies = [
        {tool:'ask',args:{steps:2,guess:'right'},needMoreInfo:true,message:'오른쪽으로 갈까요?',userContent:'저쪽으로 2칸'},
        {tool:'ask',args:{steps:2,guess:'left'},needMoreInfo:true,message:'왼쪽으로 갈까요?',userContent:'어디?'},
        {error:true,message:'기기 응답 없음'},
        {tool:'move',args:{direction:'left',steps:2},needMoreInfo:false,message:'왼쪽으로 이동합니다',userContent:'응'},
        {tool:'move',args:{direction:'left',steps:2},needMoreInfo:false,message:'왼쪽으로 이동합니다',userContent:'응'}
      ];
      requestLlmAnswer = async () => replies.shift();
      let outputFails = true;
      window.fetch = async url => ({ok: !(outputFails && url === '/api/robot-signal')});
      const state = getConversationState(panel.querySelector('.box.workflow'));
      await runWorkflow(panel, 'followup', '저쪽으로 2칸', 'voice');
      await runWorkflow(panel, 'followup', '어디?', 'text');
      const waiting = JSON.stringify(state);
      await runWorkflow(panel, 'followup', '응', 'voice');
      const afterLlmError = JSON.stringify(state);
      await runWorkflow(panel, 'followup', '응', 'voice');
      const afterOutputError = JSON.stringify(state);
      outputFails = false;
      await runWorkflow(panel, 'followup', '응', 'voice');
      return {waiting:JSON.parse(waiting),afterLlmError:JSON.parse(afterLlmError),
              afterOutputError:JSON.parse(afterOutputError),final:state};
    });
    assert.equal(followup.waiting.awaitingFollowUp, true);
    assert.equal(followup.waiting.history.length, 2, 'repeated ask retains one latest turn');
    assert.deepEqual(followup.afterLlmError, followup.waiting, 'LLM error keeps pending context');
    assert.deepEqual(followup.afterOutputError, followup.waiting, 'output error keeps pending context');
    assert.deepEqual(followup.final, {history:[],awaitingFollowUp:false}, 'successful device follow-up clears history');

    const followupDescribe = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.describeAfterAsk = {ip:'192.168.0.9'};
      const replies = [
        {tool:'ask',args:{steps:2},needMoreInfo:true,message:'어느 쪽?',userContent:'저쪽 2칸'},
        {tool:'describe',args:{},needMoreInfo:false,message:'상자입니다',userContent:'뭐가 보여?'}
      ];
      requestLlmAnswer = async () => replies.shift();
      await runWorkflow(panel, 'describeAfterAsk', '저쪽 2칸', 'voice');
      await runWorkflow(panel, 'describeAfterAsk', '뭐가 보여?', 'text');
      return getConversationState(panel.querySelector('.box.workflow'));
    });
    assert.deepEqual(followupDescribe, {history:[],awaitingFollowUp:false}, 'a completed non-move follow-up also clears device history');
    const voice = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.voiceTest = {ip:'192.168.0.2'};
      const utterances = [];
      runWorkflow = async (panel, id, text, source) => { utterances.push({id,text,source}); };
      window.setInterval = fn => { window.__voicePoll = fn; return 99; };
      const responses = [
        {seq:5,text:'이전 기록',session_id:'first'},
        {seq:6,text:'첫 발화',session_id:'first'},
        {seq:6,text:'재시작 후 발화',session_id:'second'},
        {seq:0,text:'',session_id:'third'},
        {seq:1,text:'재시작 뒤 발화',session_id:'third'},
        {seq:0,text:''},
        {seq:1,text:'구형 장치 발화'}
      ];
      window.fetch = async url => String(url).includes('/api/voice-events')
        ? {ok:false,status:404} : {ok:true,json:async()=>responses.shift()};
      setupPromptAnswer(panel, 'voiceTest');
      for (let i = 0; i < 7; i++) {
        window.__voicePoll();
        await new Promise(resolve => setTimeout(resolve, 15));
      }
      return utterances;
    });
    assert.deepEqual(voice.map(item => item.text), ['첫 발화','재시작 뒤 발화','구형 장치 발화']);
    assert.ok(voice.every(item => item.id === 'voiceTest' && item.source === 'voice'));
    const isolated = await page.evaluate(async () => {
      const polls = [];
      window.setInterval = fn => { polls.push(fn); return polls.length; };
      const utterances = [];
      runWorkflow = async (panel, id, text) => { utterances.push({id,text}); };
      const replies = {
        '192.168.0.3': [{seq:1,text:'old',session_id:'a'}, {seq:2,text:'A',session_id:'a'}],
        '192.168.0.4': [{seq:1,text:'old',session_id:'b'}, {seq:2,text:'B',session_id:'b'}]
      };
      window.fetch = async url => {
        if (String(url).includes('/api/voice-events')) return {ok:false,status:404};
        const ip = decodeURIComponent(String(url).split('ip=')[1]);
        return {ok:true,json:async()=>replies[ip].shift()};
      };
      for (const [id,ip] of [['a','192.168.0.3'],['b','192.168.0.4']]) {
        const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
        const panel = fragment.querySelector('.subtab-panel');
        document.body.appendChild(fragment);
        devices[id] = {ip};
        setupPromptAnswer(panel,id);
      }
      for (let round = 0; round < 2; round++) {
        polls.forEach(poll => poll());
        await new Promise(resolve => setTimeout(resolve,15));
      }
      return utterances;
    });
    assert.deepEqual(isolated, [{id:'a',text:'A'},{id:'b',text:'B'}]);
    const afterRemoval = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.removed = {ip:'192.168.0.5'};
      window.setInterval = fn => { window.__removedPoll = fn; return 1; };
      const utterances = [];
      runWorkflow = async (panel,id,text) => { utterances.push(text); };
      let release;
      let callCount = 0;
      window.fetch = (url) => {
        if (String(url).includes('/api/voice-events')) return Promise.resolve({ok:false,status:404});
        callCount++;
        if (callCount === 1) return Promise.resolve({ok:true,json:async()=>({seq:1,text:'',session_id:'one'})});
        return new Promise(resolve => { release = () => resolve({ok:true,json:async()=>({seq:2,text:'늦은 발화',session_id:'one'})}); });
      };
      setupPromptAnswer(panel,'removed');
      window.__removedPoll();
      await new Promise(resolve => setTimeout(resolve,15));
      window.__removedPoll();
      window.__removedPoll(); // overlapping polls must not create another request
      panel.remove();
      delete devices.removed;
      release();
      await new Promise(resolve => setTimeout(resolve,15));
      return {utterances,callCount};
    });
    assert.equal(afterRemoval.callCount, 2, 'at most one voice request per device may be in flight');
    assert.deepEqual(afterRemoval.utterances, [], 'late voice from a removed device must not submit');
    console.log('Device output reports OLED success and LED failure independently');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
