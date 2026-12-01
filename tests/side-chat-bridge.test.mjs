import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {mkdtempSync,mkdirSync,writeFileSync,readFileSync,existsSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const bridge=fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs',import.meta.url));
const SIDE='[Side question]';
const isSide=body=>JSON.stringify(body.messages.at(-1)).includes(SIDE);
const lastText=body=>{const content=body.messages.at(-1).content;return typeof content==='string'?content:JSON.stringify(content);};

// Item-by-item comparison of the main request prefix, as the fake server receives it.
export function prefixVerdict(main,side){
  const problems=[];
  for(const key of ['model','tools','reasoning_effort','tool_choice'])
    if(JSON.stringify(main[key])!==JSON.stringify(side[key]))problems.push(key);
  if(side.messages.length<=main.messages.length)problems.push('length');
  main.messages.forEach((message,index)=>{if(JSON.stringify(message)!==JSON.stringify(side.messages[index]))problems.push('messages['+index+']');});
  return problems;
}

function pairedToolCalls(body){
  const results=new Set(body.messages.filter(m=>m.role==='tool').map(m=>m.tool_call_id));
  return body.messages.flatMap(m=>m.tool_calls||[]).every(call=>results.has(call.id));
}

async function fixture(t){
  const root=mkdtempSync(join(tmpdir(),'umeko-side-chat-')),cwd=join(root,'work'),agentDir=join(root,'agent'),sessions=join(root,'sessions');
  for(const path of [cwd,agentDir,join(agentDir,'extensions'),sessions])mkdirSync(path,{recursive:true});
  const gate=join(root,'release-tool'),executed=join(root,'tool-runs');
  writeFileSync(join(agentDir,'extensions','fixture.mjs'),`import {existsSync,appendFileSync} from 'node:fs';export default pi=>{
    pi.registerTool({name:'slow_probe',label:'Slow probe',description:'Waits until the test releases it',parameters:{type:'object',properties:{path:{type:'string'}}},
      execute:async()=>{appendFileSync(${JSON.stringify(executed)},'run\\n');while(!existsSync(${JSON.stringify(gate)}))await new Promise(r=>setTimeout(r,20));return {content:[{type:'text',text:'probe finished'}]};}});
  };`);
  writeFileSync(join(agentDir,'settings.json'),JSON.stringify({extensions:[join(agentDir,'extensions','fixture.mjs')],compaction:{enabled:false,reserveTokens:16384,keepRecentTokens:100}}));
  const requests=[],sideScripts=[],mainScripts=[];const closed=[];
  const chunk={id:'fixture',object:'chat.completion.chunk',created:1,model:'fixture'};
  const sse=value=>`data: ${JSON.stringify({...chunk,...value})}\n\n`;
  const server=createServer(async(req,res)=>{
    let raw='';for await(const part of req)raw+=part;const body=JSON.parse(raw);requests.push(body);
    res.on('close',()=>{if(!res.writableEnded)closed.push(body);});
    const script=(isSide(body)?sideScripts:mainScripts).shift()||{text:isSide(body)?'side answer':'main answer'};
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    if(script.drop){res.write(sse({choices:[{index:0,delta:{role:'assistant',content:'partial '},finish_reason:null}]}));setTimeout(()=>res.destroy(),30);return;}
    if(script.hold){res.write(sse({choices:[{index:0,delta:{role:'assistant',content:'thinking '},finish_reason:null}]}));return;}
    const args=script.args||'{"path":"README.md"}';
    const delta=script.tool?{role:'assistant',content:script.text||null,tool_calls:[{index:0,id:'call-'+requests.length,type:'function',function:{name:script.tool,arguments:args}}]}:{role:'assistant',content:script.text};
    const input=Math.max(1000,Math.ceil(raw.length/4));
    const usage={prompt_tokens:input,completion_tokens:7,total_tokens:input+7,prompt_tokens_details:{cached_tokens:900}};
    res.end(sse({choices:[{index:0,delta,finish_reason:null}]})+sse({choices:[{index:0,delta:{},finish_reason:script.tool?'tool_calls':'stop'}],usage})+'data: [DONE]\n\n');
  });
  await new Promise(done=>server.listen(0,'127.0.0.1',done));
  const process=spawn(globalThis.process.execPath,[bridge],{cwd,stdio:['pipe','pipe','pipe'],windowsHide:true});
  const events=[];let buffer='',stderr='';process.stderr.on('data',v=>stderr+=v);
  process.stdout.on('data',v=>{buffer+=v;let n;while((n=buffer.indexOf('\n'))>=0){const line=buffer.slice(0,n);buffer=buffer.slice(n+1);if(line)events.push(JSON.parse(line));}});
  const send=value=>process.stdin.write(JSON.stringify(value)+'\n');
  const wait=async(predicate,label='')=>{const until=Date.now()+30000;while(Date.now()<until){const found=predicate();if(found)return found;if(process.exitCode!==null)throw Error('Pi exited: '+stderr);await new Promise(done=>setTimeout(done,20));}throw Error('Timed out '+label+': '+JSON.stringify(events.slice(-4))+' '+stderr);};
  const done=()=>events.filter(e=>e.type==='done').length;
  t.after(async()=>{writeFileSync(gate,'go');if(process.exitCode===null){send({type:'shutdown'});await new Promise(r=>process.once('exit',r));}server.closeAllConnections();await new Promise(r=>server.close(r));rmSync(root,{recursive:true,force:true,maxRetries:5,retryDelay:30});});
  send({type:'inspect',workspace:cwd,defaultCwd:cwd,agentDir,sessionDir:sessions,model:'fixture',models:[{id:'fixture',contextWindow:128000}],gateway:`http://127.0.0.1:${server.address().port}/`,token:'fixture',agent:{}});
  await wait(()=>done()>0,'init');
  const sideDone=id=>wait(()=>events.find(e=>e.type==='side_done'&&e.id===id),id);
  const ask=(id,question,history=[])=>{send({type:'side_question',id,question,history});return sideDone(id);};
  return {root,gate,executed,requests,closed,sideScripts,mainScripts,events,send,wait,done,ask,sideDone,
    mainRequests:()=>requests.filter(body=>!isSide(body)),sideRequests:()=>requests.filter(isSide),
    sessionFile:()=>events.filter(e=>e.type==='state').at(-1)?.session?.file||events.filter(e=>e.type==='session').at(-1)?.session?.file};
}

test('a side question during a running tool keeps the main run, queue and approval unchanged',{timeout:120000},async t=>{
  const f=await fixture(t);
  f.mainScripts.push({tool:'bash',args:'{"command":"echo approved-step"}',text:'I need to run a command.'},
    {tool:'slow_probe',text:'I will probe README.md first.'},{text:'main finished'});
  f.send({type:'tool_permission_mode',mode:'ask',language:'en'});
  const before=f.done();
  f.send({type:'prompt',text:'Run the probe',model:'fixture'});
  const approval=await f.wait(()=>f.events.find(e=>e.type==='ui_request'),'approval');
  const mark=f.events.length;
  const answer=await f.ask('q-approval','What is the main task waiting for?');
  assert.equal(answer.state,'done',JSON.stringify(answer));
  const during=f.events.slice(mark);
  assert.ok(!during.some(e=>['error','done','queue','queue_update','queue_rejected','ui_request','agent_run'].includes(e.type)),JSON.stringify(during.map(e=>e.type)));
  assert.match(lastText(f.sideRequests().at(-1)),/waiting for the user's approval to run: bash/);
  assert.equal(f.events.filter(e=>e.type==='ui_request').length,1,'the approval dialog changed');
  f.send({type:'ui_response',id:approval.id,value:true});
  await f.wait(()=>existsSync(f.executed),'tool start');
  const running=await f.ask('q-tool','现在在做什么');
  const side=f.sideRequests().at(-1),main=f.mainRequests().at(-1);
  assert.deepEqual(prefixVerdict(main,side),[]);
  assert.ok(pairedToolCalls(side),'side request carries an unanswered tool call');
  assert.match(lastText(side),/running a tool: slow_probe\(\{"path":"README.md"\}\)/);
  assert.match(lastText(side),/I will probe README.md first/);
  assert.equal(running.state,'done');
  assert.equal(f.done(),before,'side question finished the main run');
  writeFileSync(f.gate,'go');
  await f.wait(()=>f.done()>before,'main done');
  assert.equal(f.events.filter(e=>e.type==='message'&&e.role==='assistant').at(-1).text,'main finished');
  const next=f.mainRequests().at(-1);
  assert.ok(!JSON.stringify(next).includes(SIDE)&&!JSON.stringify(next).includes('现在在做什么'),'side content entered the main request');
  assert.ok(!f.mainRequests().some(body=>body._umeko_gateway_continuation),'');
  assert.ok(!f.sideRequests().some(body=>'_umeko_gateway_continuation' in body));
  // Side usage is added to the session after the run settles, marked as side chat.
  const usage=await f.wait(()=>f.events.filter(e=>e.type==='side_usage_totals').at(-1)?.side?.input>0&&f.events.filter(e=>e.type==='side_usage_totals').at(-1),'usage');
  assert.equal(usage.side.cacheRead,1800);
  const entries=readFileSync(f.sessionFile(),'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(entries.filter(e=>e.type==='usage'&&e.kind==='side_chat').length,2);
  assert.ok(!entries.some(e=>e.type==='message'&&JSON.stringify(e).includes(SIDE)));
});

test('an idle side question sees the finished reply and earlier side answers, and a tool call is not run',{timeout:120000},async t=>{
  const f=await fixture(t);
  f.mainScripts.push({text:'FINAL_MAIN_REPLY'});
  const before=f.done();f.send({type:'prompt',text:'Say hello',model:'fixture'});await f.wait(()=>f.done()>before);
  f.sideScripts.push({tool:'slow_probe',text:'Let me check.'});
  const answer=await f.ask('q-idle','What did you say?',[{question:'earlier question',answer:'earlier answer'}]);
  assert.deepEqual(answer.tools,['slow_probe']);
  assert.equal(existsSync(f.executed),false,'side tool call was executed');
  const side=f.sideRequests().at(-1),main=f.mainRequests().at(-1);
  assert.deepEqual(prefixVerdict(main,side),[]);
  assert.ok(JSON.stringify(side.messages).includes('FINAL_MAIN_REPLY'));
  assert.deepEqual(side.messages.slice(-3,-1),[{role:'user',content:'earlier question'},{role:'assistant',content:'earlier answer'}]);
  assert.ok(Array.isArray(side.tools)&&side.tools.some(tool=>tool.function.name==='slow_probe'),'tool definitions were not sent');
});

test('the prefix check reports a one-character change',()=>{
  const main={model:'m',tools:[],messages:[{role:'system',content:'abc'},{role:'user',content:'hello'}]};
  const side={...main,messages:[...main.messages,{role:'user',content:'q'}]};
  assert.deepEqual(prefixVerdict(main,side),[]);
  const changed=JSON.parse(JSON.stringify(side));changed.messages[1].content='hellp';
  assert.deepEqual(prefixVerdict(main,changed),['messages[1]']);
});

test('a side question after compaction uses the compacted context',{timeout:120000},async t=>{
  const f=await fixture(t);
  for(const text of ['OLD_HISTORY_MARKER '.repeat(1000),'recent history '.repeat(80)])
    {const before=f.done();f.send({type:'prompt',text,model:'fixture'});await f.wait(()=>f.done()>before);}
  f.mainScripts.push({text:'COMPACTED_SUMMARY_MARKER'});
  const before=f.done();f.send({type:'compact'});await f.wait(()=>f.done()>before,'compact');
  await f.ask('q-compact','After compaction?');
  const side=f.sideRequests().at(-1);
  assert.ok(JSON.stringify(side.messages).includes('COMPACTED_SUMMARY_MARKER'));
  assert.ok(!JSON.stringify(side.messages).includes('OLD_HISTORY_MARKER'));
});

test('a dropped side stream is retried and cancel closes the request',{timeout:120000},async t=>{
  const f=await fixture(t);
  const before=f.done();f.send({type:'prompt',text:'hello',model:'fixture'});await f.wait(()=>f.done()>before);
  f.sideScripts.push({drop:true},{text:'after retry'});
  const answer=await f.ask('q-drop','Retry please');
  assert.equal(answer.state,'done');assert.equal(answer.text,'after retry');
  assert.ok(f.events.some(e=>e.type==='side_retry'&&e.id==='q-drop'));
  const [first,second]=f.sideRequests().slice(-2);
  assert.equal(JSON.stringify(first),JSON.stringify(second),'retry changed the request');
  f.sideScripts.push({hold:true});
  f.send({type:'side_question',id:'q-hold',question:'Hold on',history:[]});
  await f.wait(()=>f.events.some(e=>e.type==='side_delta'&&e.id==='q-hold'));
  f.send({type:'side_cancel',id:'q-hold'});
  const cancelled=await f.sideDone('q-hold');
  assert.equal(cancelled.state,'cancelled');
  await f.wait(()=>f.closed.some(isSide),'server saw the disconnect');
});
