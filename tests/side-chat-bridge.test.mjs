import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {mkdtempSync,mkdirSync,writeFileSync,readFileSync,existsSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const bridge=fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs',import.meta.url));
const isSide = body => body.messages
  .some(message => message.role === 'system' && JSON.stringify(message.content).includes('You are a side-chat assistant'));
const isChild = body => body.messages
  .some(message => message.role === 'system' && JSON.stringify(message.content).includes('notify_parent'));
const snapshot = body => JSON.parse(body.messages.filter(message => message.role === 'tool').at(-1).content);
const toolNames = body => body.tools.map(tool => tool.function.name);

async function fixture(t,models=[{id:'fixture',contextWindow:128000}],sessionFile){
  const root=mkdtempSync(join(tmpdir(),'umeko-side-chat-')),cwd=join(root,'work'),agentDir=join(root,'agent'),sessions=join(root,'sessions');
  for(const path of [cwd,agentDir,join(agentDir,'extensions'),sessions])mkdirSync(path,{recursive:true});
  const gate=join(root,'release-tool'),executed=join(root,'tool-runs');
  writeFileSync(join(agentDir,'extensions','fixture.mjs'),`import {existsSync,appendFileSync} from 'node:fs';export default pi=>{
    pi.registerTool({name:'slow_probe',label:'Slow probe',description:'Waits until the test releases it',parameters:{type:'object',properties:{path:{type:'string'}}},
      execute:async()=>{appendFileSync(${JSON.stringify(executed)},'run\\n');while(!existsSync(${JSON.stringify(gate)}))await new Promise(r=>setTimeout(r,20));return {content:[{type:'text',text:'probe finished'}]};}});
  };`);
  writeFileSync(join(agentDir,'settings.json'),JSON.stringify({extensions:[join(agentDir,'extensions','fixture.mjs')],compaction:{enabled:false,reserveTokens:16384,keepRecentTokens:100}}));
  const requests=[],sideScripts=[],mainScripts=[],childScripts=[];const closed=[];
  const chunk={id:'fixture',object:'chat.completion.chunk',created:1,model:'fixture'};
  const sse=value=>`data: ${JSON.stringify({...chunk,...value})}\n\n`;
  const server=createServer(async(req,res)=>{
    let raw='';for await(const part of req)raw+=part;const body=JSON.parse(raw);requests.push(body);
    res.on('close',()=>{if(!res.writableEnded)closed.push(body);});
    const scripts = isSide(body) ? sideScripts : isChild(body) ? childScripts : mainScripts;
    const script=scripts.shift()||{text:isSide(body)?'side answer':'main answer'};
    if (script.error) {
      res.writeHead(script.status || 503, {'Content-Type':'application/json'});
      res.end(JSON.stringify({error:{message:script.error}}));
      return;
    }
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
  const wait=async(predicate,label='')=>{
    const until=Date.now()+20000;
    while(Date.now()<until){
      const found=predicate();
      if(found)return found;
      if(process.exitCode!==null)throw Error('Pi exited: '+stderr);
      await new Promise(done=>setTimeout(done,20));
    }
    const recent=events.filter(e=>e.type.startsWith('subagent') || e.type.startsWith('side_') || e.type==='error').slice(-12);
    throw Error('Timed out '+label+': '+JSON.stringify(recent).slice(-3000)+' '+stderr);
  };
  const done=()=>events.filter(e=>e.type==='done').length;
  t.after(async()=>{writeFileSync(gate,'go');if(process.exitCode===null){send({type:'shutdown'});await new Promise(r=>process.once('exit',r));}server.closeAllConnections();await new Promise(r=>server.close(r));rmSync(root,{recursive:true,force:true,maxRetries:5,retryDelay:30});});
  send({type:'inspect',workspace:cwd,defaultCwd:cwd,agentDir,sessionDir:sessions,sessionFile,model:'fixture',models,gateway:`http://127.0.0.1:${server.address().port}/`,token:'fixture',agent:{}});
  await wait(()=>done()>0,'init');
  const sideDone=id=>wait(()=>events.find(e=>e.type==='side_done'&&e.id===id),id);
  const ask=(id,question,history=[],model)=>{
    const modelInfo=model ? models.find(row=>row.id===model) ?? {id:model,contextWindow:128000} : undefined;
    send({type:'side_question',id,question,history,model,modelInfo});return sideDone(id);
  };
  return {root,cwd,gate,executed,requests,closed,sideScripts,mainScripts,childScripts,events,send,wait,done,ask,sideDone,
    shutdown:()=>new Promise(resolve=>{process.once('exit',resolve);send({type:'shutdown'});}),
    mainRequests:()=>requests.filter(body=>!isSide(body)),sideRequests:()=>requests.filter(isSide),
    sessionFile:()=>events.filter(e=>e.type==='state').at(-1)?.session?.file||events.filter(e=>e.type==='session').at(-1)?.session?.file};
}

test('side context reflects an approval and a running tool without interrupting the main turn',{timeout:120000},async t=>{
  const f=await fixture(t);
  f.mainScripts.push({tool:'bash',args:'{"command":"echo approved-step"}',text:'I need to run a command.'},
    {tool:'slow_probe',text:'I will probe README.md first.'},{text:'main finished'});
  f.send({type:'tool_permission_mode',mode:'ask',language:'en'});
  const before=f.done();
  f.send({type:'prompt',text:'Run the probe',model:'fixture'});
  const approval=await f.wait(()=>f.events.find(e=>e.type==='ui_request'),'approval');
  const mark=f.events.length;
  f.sideScripts.push({tool:'spec_main_chat',args:'{}'},{text:'Waiting for approval'});
  const answer=await f.ask('q-approval','What is the main task waiting for?');
  assert.equal(answer.state,'done',JSON.stringify(answer));
  assert.ok(!f.events.slice(mark).some(e=>['error','done','queue','queue_update','queue_rejected','ui_request','agent_run'].includes(e.type)));
  const waiting=snapshot(f.sideRequests().at(-1));
  assert.equal(waiting.status,'awaiting_approval');
  assert.equal(waiting.toolCalls.at(-1).name,'bash');
  assert.equal(waiting.userQuestions.at(-1).text,'Run the probe');
  f.send({type:'ui_response',id:approval.id,value:true});
  await f.wait(()=>existsSync(f.executed),'tool start');
  f.sideScripts.push({tool:'spec_main_chat',args:'{}'},{text:'A tool is running'});
  const running=await f.ask('q-tool','现在在做什么');
  const side=f.sideRequests().at(-1),main=f.mainRequests().at(-1);
  assert.deepEqual(toolNames(side).sort(), [...toolNames(main),'spec_main_chat'].sort());
  const latest=snapshot(side);
  assert.equal(latest.status,'running');
  assert.deepEqual(latest.toolCalls.at(-1),{name:'slow_probe',arguments:'{"path":"README.md"}',status:'pending'});
  assert.match(latest.assistantOutput.join(' '),/I will probe README.md first/);
  assert.equal(running.state,'done');
  assert.equal(f.done(),before,'side question finished the main run');
  writeFileSync(f.gate,'go');
  await f.wait(()=>f.done()>before,'main done');
  assert.equal(f.events.filter(e=>e.type==='message'&&e.role==='assistant').at(-1).text,'main finished');
  assert.ok(f.mainRequests().every(body=>!JSON.stringify(body).includes('现在在做什么')));
  const usage=await f.wait(()=>f.events.filter(e=>e.type==='side_usage_totals').at(-1)?.side?.input>0&&f.events.filter(e=>e.type==='side_usage_totals').at(-1),'usage');
  assert.equal(usage.side.cacheRead,3600);
  const entries=readFileSync(f.sessionFile(),'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(entries.filter(e=>e.type==='usage'&&e.kind==='side_chat').length,4);
  assert.ok(!entries.some(e=>e.type==='message'&&JSON.stringify(e).includes('现在在做什么')));
});

test('side chat restores its history, selects its own model, and runs workspace tools',{timeout:120000},async t=>{
  const f=await fixture(t);
  writeFileSync(join(f.cwd,'README.md'),'LOCAL_WORKSPACE_RESULT');
  f.mainScripts.push({text:'FINAL_MAIN_REPLY'});
  const before=f.done();
  f.send({type:'prompt',text:'Say hello',model:'fixture'});
  await f.wait(()=>f.done()>before,'main reply');
  f.sideScripts.push({tool:'spec_main_chat',args:'{}'}, {tool:'read'}, {text:'side finished'});
  const answer=await f.ask('q-idle','What did you say?',[{question:'earlier question',answer:'earlier answer'}],'side-model');
  assert.equal(answer.state,'done',JSON.stringify(answer));
  const [first,context,last]=f.sideRequests();
  assert.equal(first.model,'side-model');
  assert.match(JSON.stringify(first.messages),/Make a habit of calling spec_main_chat/);
  assert.doesNotMatch(JSON.stringify(first.messages),/FINAL_MAIN_REPLY/);
  assert.match(JSON.stringify(first.messages),/earlier question.*earlier answer/);
  assert.match(snapshot(context).assistantOutput.join(' '),/FINAL_MAIN_REPLY/);
  assert.match(JSON.stringify(last.messages),/LOCAL_WORKSPACE_RESULT/);
  assert.ok(f.events.some(e=>e.type==='side_tool'&&e.tool.name==='read'&&e.tool.state==='done'));
  assert.ok(f.mainRequests().every(body=>body.model==='fixture'));
});

test('side chat cancellation closes its running request',{timeout:120000},async t=>{
  const f=await fixture(t);
  f.sideScripts.push({hold:true});
  f.send({type:'side_question',id:'q-hold',question:'Hold on',history:[]});
  await f.wait(()=>f.events.some(e=>e.type==='side_delta'&&e.id==='q-hold'));
  f.send({type:'side_cancel',ids:['q-hold']});
  const cancelled=await f.sideDone('q-hold');
  assert.equal(cancelled.state,'cancelled');
  await f.wait(()=>f.closed.some(isSide),'server saw the disconnect');
});

test('side chat and child tools update only their own session plans',{timeout:120000},async t=>{
  const f=await fixture(t);
  const plan=step=>({tool:'update_plan',args:JSON.stringify({plan:[{step,status:'pending'}]})});
  f.mainScripts.push(plan('parent-only'),{tool:'subagent',args:JSON.stringify({
    prompt:'Prepare your own plan',description:'Plan test',subagent_type:'general-purpose',run_in_background:true,
  })},{text:'Delegated'});
  f.childScripts.push(plan('child-only'),{text:'Child done'});
  f.send({type:'prompt',text:'Plan and delegate'});
  const child=await f.wait(()=>f.events.find(e=>e.type==='tool' && e.subagent?.status==='completed')?.subagent,'child done');
  f.sideScripts.push(plan('side-only'),{text:'Side done'});
  assert.equal((await f.ask('plan','Make your own plan')).state,'done');
  for(const [requests,step] of [[f.requests.filter(isChild),'child-only'],[f.sideRequests(),'side-only']]){
    assert.ok(toolNames(requests[0]).includes('update_plan'));
    assert.deepEqual(snapshot(requests.at(-1)),JSON.parse(plan(step).args));
  }
  const file=f.sessionFile();
  await f.shutdown();
  const reopened=await fixture(t,undefined,file);
  reopened.childScripts.push(plan('resumed-only'),{text:'Resumed child done'});
  reopened.send({type:'subagent-open',command:{action:'send',id:child.id,text:'Revise plan',requestId:'resume-plan'}});
  await reopened.wait(()=>reopened.requests.filter(isChild).length>=2,'resumed child plan');
  const resumed=reopened.requests.filter(isChild);
  assert.ok(toolNames(resumed[0]).includes('update_plan'));
  assert.deepEqual(snapshot(resumed.at(-1)),JSON.parse(plan('resumed-only').args));
  const entries=readFileSync(file,'utf8').trim().split('\n').map(JSON.parse);
  const plans=entries.filter(e=>e.message?.role==='toolResult' && e.message.toolName==='update_plan');
  assert.deepEqual(plans.map(e=>e.message.details.plan),[JSON.parse(plan('parent-only').args).plan]);
});

test('side chat uses its own model setting for apply_patch',{timeout:120000},async t=>{
  const models=[
    {id:'fixture',contextWindow:128000},
    {id:'patch-off',contextWindow:128000,applyPatch:false},
  ];
  const f=await fixture(t,models);
  for(const main of models){
    const before=f.done();
    f.send({type:'prompt',text:'Main model '+main.id,model:main.id});
    await f.wait(()=>f.done()>before,'main reply');
    const mainRequest=f.mainRequests().at(-1);
    assert.equal(mainRequest.model,main.id);
    assert.equal(toolNames(mainRequest).includes('apply_patch'),main.applyPatch!==false);
    for(const side of models){
      const id=main.id+'-'+side.id;
      const answer=await f.ask(id,'Side model '+side.id,[],side.id);
      assert.equal(answer.state,'done',JSON.stringify(answer));
      const request=f.sideRequests().at(-1);
      assert.equal(request.model,side.id);
      assert.ok(toolNames(request).includes('spec_main_chat'));
      assert.equal(toolNames(request).includes('apply_patch'),side.applyPatch!==false,id);
    }
  }
});

const timeout = {error:'[Umeko:gateway_timeout] The read operation timed out'};
const report = '[Umeko:00000000-0000-4000-8000-000000000001]';
const failed = {error:'Provider rejected the request ' + report,status:400};
const submit = {tool:'submit_to_chatbox',args:JSON.stringify({items:[{path:'deliverable.md'}]})};

test('side chat resumes a stalled model, delivers a Markdown card, and preserves failure report IDs',{timeout:30000},async t=>{
  const f=await fixture(t);
  const path=join(f.cwd,'deliverable.md');
  writeFileSync(path,'# Delivered from side chat');
  f.sideScripts.push(timeout,submit,{text:'File delivered'});
  assert.equal((await f.ask('delivery','Show the file')).state,'done');
  assert.equal(f.sideRequests()[1]._umeko_gateway_continuation,true);
  assert.ok(f.sideRequests().every(body=>body._umeko_auxiliary===true));
  assert.ok(f.events.some(e=>e.id==='delivery' && e.type==='side_retry' && e.delayMs===5000 && e.continuation));
  assert.equal(f.events.find(e=>e.type==='side_tool' && e.tool.name===submit.tool && e.tool.state==='done')?.tool.media[0]?.name,'deliverable.md');
  f.sideScripts.push(failed);
  const error=await f.ask('failure','Check failed provider');
  assert.equal(error.state,'error');
  assert.ok(error.error.includes(report));
});

test('child model recovery uses the shared timeout policy and publishes a chatbox card',{timeout:35000},async t=>{
  const f=await fixture(t);
  writeFileSync(join(f.cwd,'deliverable.md'),'# Delivered from child chat');
  f.mainScripts.push({tool:'subagent',args:JSON.stringify({
    prompt:'Show deliverable.md',description:'Delivery test',subagent_type:'general-purpose',run_in_background:true,
  })});
  f.childScripts.push(timeout,submit,{text:'Child file delivered'});
  f.send({type:'prompt',text:'Delegate file delivery'});
  const child=await f.wait(()=>f.events.find(e=>e.type==='tool' && e.subagent?.type==='general-purpose')?.subagent,
    'child spawned');
  await f.wait(()=>f.done()>1,'parent prompt finished');
  f.send({type:'subagent-command',action:'watch',id:child.id,requestId:'watch-child'});
  await f.wait(()=>f.events.some(e=>e.type==='subagent_context' && e.id===child.id),'child watched');
  const media=await f.wait(()=>f.events.find(e=>e.type==='subagent_event' && e.id===child.id &&
    e.event.type==='tool' && e.event.name===submit.tool && e.event.state==='done'),'child media');
  const requests=f.requests.filter(isChild);
  assert.equal(requests[1]._umeko_gateway_continuation,true);
  assert.ok(requests.every(body=>body._umeko_auxiliary===true));
  assert.equal(media.event.media[0].name,'deliverable.md');
  await f.wait(()=>f.events.some(e=>e.type==='tool' && e.subagent?.id===child.id && e.subagent.status==='completed'),
    'recovered child completed');
  f.childScripts.push(failed);
  f.send({type:'subagent-command',action:'send',id:child.id,text:'Check failed provider',requestId:'fail-child'});
  const failure=await f.wait(()=>f.events.find(e=>e.type==='subagent_event' && e.id===child.id &&
    e.event.type==='message' && e.event.error),'child failure report');
  assert.ok(failure.event.errorMessage.includes(report));
});
