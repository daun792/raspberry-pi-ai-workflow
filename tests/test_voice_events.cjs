const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
let playwright;
try { playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright'); }
catch (error) {
  if (process.env.PLAYWRIGHT_MODULE || error.code !== 'MODULE_NOT_FOUND') throw error;
  playwright = require(path.join(path.dirname(path.dirname(process.execPath)), 'node_modules', 'playwright'));
}
const { chromium } = playwright;

(async () => {
  const chrome = process.platform === 'win32' ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : '/usr/bin/google-chrome';
  const executablePath = process.env.CHROME_EXE || (fs.existsSync(chrome) ? chrome : undefined);
  const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
  try {
    const html = fs.readFileSync('core_pjt/web/workflow.html', 'utf8').replace(/<script type="module">[\s\S]*?<\/script>/, '');
    const page = await browser.newPage();
    await page.setContent(html);
    const observed = await page.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel');
      document.body.appendChild(fragment);
      devices.events = { ip: '192.168.0.9' };
      window.setInterval = fn => { window.__eventsPoll = fn; return 1; };
      const calls = [];
      const urls = [];
      let release;
      runWorkflow = async (p, id, text) => {
        calls.push(text);
        if (text === '하나') await new Promise(resolve => { release = resolve; });
      };
      const responses = [
        { kind: 'voice-events', body: { seq: 10, events: [], overflow: false, reset: true, session_id: 'a' } },
        { kind: 'voice-events', body: { session_id: 'a', seq: 13, reset: false, overflow: false,
          events: [{ seq: 11, text: '하나' }, { seq: 12, text: '' }, { seq: 13, text: '둘' }] } },
        { kind: 'voice-events', body: { session_id: 'a', seq: 13, reset: false, overflow: false,
          events: [{ seq: 11, text: '하나' }, { seq: 13, text: '둘' }] } },
        { kind: 'voice-events', body: { session_id: 'a', seq: 17, reset: false, overflow: true,
          events: [{ seq: 17, text: '넷' }] } },
        { kind: 'voice-events', body: { session_id: 'b', seq: 2, reset: true, overflow: false, events: [] } },
        { kind: 'voice-events', body: { session_id: 'b', seq: 3, reset: false, overflow: false,
          events: [{ seq: 3, text: '새 발화' }] } }
      ];
      window.fetch = async url => {
        urls.push(String(url));
        const response = responses.shift();
        if (!response || !String(url).includes(response.kind)) throw new Error('unexpected endpoint ' + url);
        return { ok: true, status: 200, json: async () => response.body };
      };
      setupPromptAnswer(panel, 'events');
      for (let i=0;i<4;i++) { window.__eventsPoll(); await new Promise(r => setTimeout(r, 12)); }
      const status = panel.querySelector('[data-role="voice-status"]').textContent;
      if (release) release();
      await new Promise(r => setTimeout(r, 60));
      for (let i=0;i<2;i++) { window.__eventsPoll(); await new Promise(r => setTimeout(r, 12)); }
      await new Promise(r => setTimeout(r, 80));
      return { calls, urls, status };
    });
    assert.deepEqual(observed.calls, ['하나', '둘', '넷', '새 발화']);
    assert.match(observed.status, /누락|유실/);
    assert.match(observed.urls[1], /after=10/);
    assert.match(observed.urls[2], /after=13/);
    await page.close();

    const initialPage = await browser.newPage();
    await initialPage.setContent(html);
    const initial = await initialPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.initial={ip:'192.168.0.5'};
      window.setInterval=fn=>{window.__initialPoll=fn;return 1;};
      const calls=[];runWorkflow=async (p,id,text)=>calls.push(text);
      window.fetch=async()=>({ok:true,status:200,json:async()=>({seq:5,events:[],overflow:false,reset:true,session_id:'old'})});
      setupPromptAnswer(panel,'initial');
      const before=panel.querySelector('[data-role="voice-status"]').textContent;
      window.__initialPoll();await new Promise(r=>setTimeout(r,20));
      return {before,after:panel.querySelector('[data-role="voice-status"]').textContent,calls};
    });
    assert.match(initial.before,/연결 준비 중/,'voice connection must show its initial readiness');
    assert.match(initial.after,/첫 음성 연결 확인 전 발화.*처리되지 않/,'ignored initial history must be disclosed');
    assert.deepEqual(initial.calls,[],'initial history must not be replayed');
    await initialPage.close();

    const bootstrapPage = await browser.newPage();
    await bootstrapPage.setContent(html);
    const bootstrap = await bootstrapPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.bootstrap={ip:'192.168.0.11'};
      window.setInterval=fn=>{window.__bootstrapPoll=fn;return 1;};
      const calls=[], urls=[];runWorkflow=async (p,id,text)=>calls.push(text);
      const responses=[
        {session_id:'s',seq:9,events:[],overflow:false,reset:true,has_more:false},
        {session_id:'s',seq:10,events:[{seq:10,text:'새 음성'}],overflow:false,reset:false,has_more:false}
      ];
      window.fetch=async url=>{
        urls.push(String(url));
        if(String(url).includes('/api/voice-poll'))return {ok:false,status:502};
        return {ok:true,status:200,json:async()=>responses.shift()};
      };
      setupPromptAnswer(panel,'bootstrap');
      for(let i=0;i<2;i++){window.__bootstrapPoll();await new Promise(r=>setTimeout(r,20));}
      return {calls,urls,status:panel.querySelector('[data-role="voice-status"]').textContent};
    });
    assert.deepEqual(bootstrap.calls,['새 음성'],'oversize D4 must not block a supported event feed');
    assert.ok(bootstrap.urls.every(url=>url.includes('/api/voice-events')),'bootstrap must not fetch the potentially large latest text');
    assert.match(bootstrap.status,/연결 확인 전 발화/);
    await bootstrapPage.close();

    const paginationPage = await browser.newPage();
    await paginationPage.setContent(html);
    const pagination = await paginationPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.pages={ip:'192.168.0.10'};
      window.setInterval=fn=>{window.__pagesPoll=fn;return 1;};
      const calls=[],urls=[];runWorkflow=async (p,id,text)=>calls.push(text);
      const responses=[
        {session_id:'s',seq:0,events:[],overflow:false,reset:true},
        {session_id:'s',seq:4,events:[{seq:1,text:'첫째'},{seq:2,text:'둘째'}],overflow:false,reset:false,has_more:true},
        {session_id:'s',seq:4,events:[{seq:3,text:'',too_large:true},{seq:4,text:'넷째'}],overflow:false,reset:false,has_more:false}
      ];
      window.fetch=async url=>{urls.push(String(url));return {ok:true,status:200,json:async()=>responses.shift()};};
      setupPromptAnswer(panel,'pages');
      for(let i=0;i<2;i++){window.__pagesPoll();await new Promise(r=>setTimeout(r,20));}
      const afterFirst=panel.querySelector('[data-role="voice-status"]').textContent;
      window.__pagesPoll();await new Promise(r=>setTimeout(r,50));
      return {calls,urls,afterFirst,afterFinal:panel.querySelector('[data-role="voice-status"]').textContent};
    });
    assert.doesNotMatch(pagination.afterFirst,/누락|유실/,'has_more means later events are pending, not lost');
    assert.match(pagination.urls[2],/after=2/,'the next cursor is the last received event, not the latest seq');
    assert.deepEqual(pagination.calls,['첫째','둘째','넷째'],'oversize event must never execute and later events must continue');
    assert.match(pagination.afterFinal,/누락|유실/,'oversize event must be explicitly reported');
    await paginationPage.close();

    const legacyPage = await browser.newPage();
    await legacyPage.setContent(html);
    const legacy = await legacyPage.evaluate(async () => {
      const fragment = document.getElementById('device-panel-template').content.cloneNode(true);
      const panel = fragment.querySelector('.subtab-panel'); document.body.appendChild(fragment);
      devices.legacy = { ip: '192.168.0.8' };
      window.setInterval = fn => { window.__legacyPoll = fn; return 1; };
      const calls = [], urls = [];
      runWorkflow = async (p,id,text) => calls.push(text);
      const data = [{seq:4,text:'과거',session_id:'old'}, {seq:5,text:'새 음성',session_id:'old'},
                    {seq:6,text:'다음 음성',session_id:'old'}];
      window.fetch = async url => {
        urls.push(String(url));
        if (String(url).includes('/api/voice-events')) return {ok:false,status:404};
        return {ok:true,status:200,json:async()=>data.shift()};
      };
      setupPromptAnswer(panel,'legacy');
      for(let i=0;i<3;i++){window.__legacyPoll();await new Promise(r=>setTimeout(r,20));}
      return {calls, urls};
    });
    assert.deepEqual(legacy.calls,['새 음성','다음 음성']);
    assert.equal(legacy.urls.filter(url=>url.includes('/api/voice-events')).length,1);
    await legacyPage.close();

    const restartPage = await browser.newPage();
    await restartPage.setContent(html);
    const afterRestart = await restartPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.restart={ip:'192.168.0.7'};
      window.setInterval=fn=>{window.__restartPoll=fn;return 1;};
      const calls=[];let release;
      runWorkflow=async (p,id,text)=>{calls.push(text);if(text==='진행 중')await new Promise(r=>{release=r;});};
      const responses=[
        {session_id:'old',seq:0,events:[],overflow:false,reset:true},
        {session_id:'old',seq:2,events:[{seq:1,text:'진행 중'},{seq:2,text:'이전 대기'}],overflow:false,reset:false},
        {session_id:'new',seq:1,events:[],overflow:false,reset:true}
      ];
      window.fetch=async()=>({ok:true,status:200,json:async()=>responses.shift()});
      setupPromptAnswer(panel,'restart');
      for(let i=0;i<3;i++){window.__restartPoll();await new Promise(r=>setTimeout(r,15));}
      if(release)release();await new Promise(r=>setTimeout(r,60));
      return {calls,status:panel.querySelector('[data-role="voice-status"]').textContent};
    });
    assert.deepEqual(afterRestart.calls,['진행 중'],'queued utterances from a restarted device must not be replayed');
    assert.match(afterRestart.status,/누락|유실/,'discarded queued utterances must be reported');
    await restartPage.close();

    const resetGapPage = await browser.newPage();
    await resetGapPage.setContent(html);
    const resetGap = await resetGapPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.resetGap={ip:'192.168.0.6'};
      window.setInterval=fn=>{window.__resetGapPoll=fn;return 1;};
      const calls=[];runWorkflow=async (p,id,text)=>calls.push(text);
      const responses=[
        {session_id:'old',seq:5,events:[],overflow:false,reset:true},
        {session_id:'new',seq:2,events:[],overflow:false,reset:true},
        {session_id:'new',seq:3,events:[{seq:3,text:'새 발화'}],overflow:false,reset:false}
      ];
      window.fetch=async()=>({ok:true,status:200,json:async()=>responses.shift()});
      setupPromptAnswer(panel,'resetGap');
      for(let i=0;i<2;i++){window.__resetGapPoll();await new Promise(r=>setTimeout(r,15));}
      const status=panel.querySelector('[data-role="voice-status"]').textContent;
      window.__resetGapPoll();await new Promise(r=>setTimeout(r,50));
      return {calls,status};
    });
    assert.match(resetGap.status,/누락|유실/,'new-session utterances skipped at reset must be reported');
    assert.deepEqual(resetGap.calls,['새 발화'],'new-session baseline must not replay old utterances');
    await resetGapPage.close();

    const staleVoicePage = await browser.newPage();
    await staleVoicePage.setContent(html);
    const staleVoice = await staleVoicePage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.stale={ip:'192.168.0.4'};
      const state=getConversationState(panel.querySelector('.box.workflow'));
      state.history=[{role:'user',content:'이전 질문'},{role:'assistant',content:'이전 응답'}];
      state.awaitingFollowUp=true;
      const before=JSON.stringify(state);
      window.setInterval=fn=>{window.__stalePoll=fn;return 1;};
      captureSnapshotBlob=async()=>null;delay=async()=>{};
      const outputs=[];requestDeviceOutputs=async (ip,dir)=>{outputs.push({ip,dir});return {oled:true,led:true};};
      let release;
      requestLlmAnswer=()=>new Promise(resolve=>{release=resolve;});
      const responses=[{session_id:'old',seq:0,events:[],overflow:false,reset:true},
        {session_id:'old',seq:1,events:[{seq:1,text:'오른쪽'}],overflow:false,reset:false},
        {session_id:'new',seq:0,events:[],overflow:false,reset:true}];
      window.fetch=async()=>({ok:true,status:200,json:async()=>responses.shift()});
      setupPromptAnswer(panel,'stale');
      for(let i=0;i<3;i++){window.__stalePoll();await new Promise(r=>setTimeout(r,20));}
      if(release)release({tool:'move',args:{direction:'right',steps:1},then:[],needMoreInfo:false,message:'이동',userContent:'오른쪽'});
      await new Promise(r=>setTimeout(r,50));
      return {outputs,before,after:JSON.stringify(state)};
    });
    assert.deepEqual(staleVoice.outputs,[],'old-session voice must not trigger device output after reset');
    assert.equal(staleVoice.after,staleVoice.before,'canceled voice must preserve conversation state');
    await staleVoicePage.close();

    const unregisterPage = await browser.newPage();
    await unregisterPage.setContent(html);
    const afterUnregister = await unregisterPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.old={ip:'192.168.0.3'};
      captureSnapshotBlob=async()=>null;delay=async()=>{};
      let release;requestLlmAnswer=()=>new Promise(resolve=>{release=resolve;});
      const outputs=[];requestDeviceOutputs=async (ip,dir)=>{outputs.push({ip,dir});return {oled:true,led:true};};
      const promise=runWorkflow(panel,'old','오른쪽','text');
      await new Promise(r=>setTimeout(r,20));
      panel.remove();delete devices.old;devices.old={ip:'192.168.0.55'};
      if(release)release({tool:'move',args:{direction:'right',steps:1},then:[],needMoreInfo:false,message:'이동',userContent:'오른쪽'});
      await promise;return outputs;
    });
    assert.deepEqual(afterUnregister,[],'a removed device must never receive a late text output');
    await unregisterPage.close();

    const sequencePage = await browser.newPage();
    await sequencePage.setContent(html);
    const staleSequence = await sequencePage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.sequence={ip:'192.168.0.2'};
      const state=getConversationState(panel.querySelector('.box.workflow'));
      state.history=[{role:'user',content:'이전 질문'},{role:'assistant',content:'이전 응답'}];
      const before=JSON.stringify(state);
      captureSnapshotBlob=async()=>null;delay=async()=>{};
      requestLlmAnswer=async()=>({tool:'move',args:{direction:'right',steps:1},then:[{direction:'up',steps:1}],needMoreInfo:false,message:'이동',userContent:'오른쪽 다음 위'});
      let release;const outputs=[];
      requestDeviceOutputs=async (ip,dir)=>{outputs.push({ip,dir});if(dir==='right')await new Promise(r=>{release=r;});return {oled:true,led:dir==='right'?true:null};};
      const promise=runWorkflow(panel,'sequence','오른쪽 다음 위','text');
      await new Promise(r=>setTimeout(r,20));devices.sequence={ip:'192.168.0.77'};
      if(release)release();await promise;
      return {outputs,before,after:JSON.stringify(state)};
    });
    assert.deepEqual(staleSequence.outputs,[{ip:'192.168.0.2',dir:'right'}],'remaining sequence outputs must stop after device replacement');
    assert.equal(staleSequence.after,staleSequence.before,'canceled sequence must restore conversation state');
    await sequencePage.close();

    const multiPage = await browser.newPage();
    await multiPage.setContent(html);
    const multi = await multiPage.evaluate(async () => {
      const polls=[], calls=[]; let release;
      window.setInterval=fn=>{polls.push(fn);return polls.length;};
      runWorkflow=async (panel,id,text)=>{
        calls.push(id+':'+text);
        if (text === 'A1') await new Promise(resolve=>{release=resolve;});
      };
      window.fetch=async url=>{
        const u=new URL(String(url),'http://test');
        const a=u.searchParams.get('ip')==='192.168.0.1';
        const session=a?'a':'b';
        if (u.searchParams.get('session_id')==='__voice_bootstrap__') return {ok:true,status:200,json:async()=>({session_id:session,seq:0,events:[],overflow:false,reset:true})};
        const events=a?[{seq:1,text:'A1'},{seq:2,text:'A2'}]:[{seq:1,text:'B1'}];
        return {ok:true,status:200,json:async()=>({session_id:session,seq:events.length,events,overflow:false,reset:false})};
      };
      for(const [id,ip] of [['a','192.168.0.1'],['b','192.168.0.2']]){
        const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
        const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
        devices[id]={ip};setupPromptAnswer(panel,id);
      }
      for(const i of [0,1,0,1]){polls[i]();await new Promise(r=>setTimeout(r,15));}
      const before=[...calls];if(release)release();await new Promise(r=>setTimeout(r,50));
      return {before,calls};
    });
    assert.deepEqual(multi.before,['a:A1','b:B1']);
    assert.deepEqual(multi.calls,['a:A1','b:B1','a:A2']);
    await multiPage.close();

    const invalidPage = await browser.newPage();
    await invalidPage.setContent(html);
    const invalid = await invalidPage.evaluate(async () => {
      const fragment=document.getElementById('device-panel-template').content.cloneNode(true);
      const panel=fragment.querySelector('.subtab-panel');document.body.appendChild(fragment);
      devices.invalid={ip:'192.168.0.9'};
      window.setInterval=fn=>{window.__invalidPoll=fn;return 1;};
      window.fetch=async url=>new URL(String(url),'http://test').searchParams.get('session_id')==='__voice_bootstrap__'
        ? {ok:true,status:200,json:async()=>({session_id:'s',seq:0,events:[],overflow:false,reset:true})}
        : {ok:true,status:200,json:async()=>({session_id:'s',seq:1,events:'bad',overflow:false,reset:false})};
      setupPromptAnswer(panel,'invalid');
      for(let i=0;i<6;i++){window.__invalidPoll();await new Promise(r=>setTimeout(r,12));}
      return panel.querySelector('[data-role="voice-status"]').textContent;
    });
    assert.match(invalid,/연결 끊김/,'repeated malformed event data must be treated as failures');
    await invalidPage.close();
    console.log('Voice event cursor, FIFO, overflow, session reset and legacy fallback passed');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode=1; });
