import test from 'node:test';
import assert from 'node:assert/strict';
import { heal, validateWire, onset, project, focusSection, replayBody, workingState,
  idleEligible, idleDeadline, summarize, registerPolicy, compactionExtension } from '../runtime/compaction-policy.mjs';

const call = id => ({type:'toolCall',id,name:'read',arguments:{path:'a'}});
const assistant = (...ids) => ({role:'assistant',content:ids.map(call)});
const result = (id,text='a') => ({role:'toolResult',toolCallId:id,toolName:'read',content:[{type:'text',text}]});
const user = {role:'user',content:'continue'};

test('large policy, native reserve, independent idle conditions',()=>{
 assert.equal(onset(1048576,{}),367000);
 assert.equal(onset(128000,{}),111616);
 assert.equal(onset(1000000,{early:false}),983616);
 assert.equal(onset(1000000,{targetWindow:500000}),467000);
 assert.equal(onset(1000000,{},700000),300000);
 const yes={auto:true,interactive:true,ttl:3600,tokens:200000,precompute:true};
 assert.ok(idleEligible(yes));
 const request=100;
 assert.equal(idleDeadline(request), request+yes.ttl*1000-90000);
 for(const no of [{auto:false},{ttl:300},{interactive:false},{precompute:false},{tokens:199999}])
   assert.ok(!idleEligible({...yes,...no}));
});

test('repair by occurrence before conversion and check wire read only',()=>{
 const dirty=[assistant('x','y'),result('y'),user,result('x'),result('x'),assistant('x'),result('x'),result('z'),assistant('q')];
 const clean=heal(dirty);
 assert.deepEqual(clean.map(x=>x.role),['assistant','toolResult','toolResult','user','assistant','toolResult','assistant','toolResult']);
 assert.equal(clean.at(-1).isError,true);
 assert.deepEqual(heal(clean),clean);
 const body={messages:[{role:'assistant',tool_calls:[{id:'x'}]},{role:'tool',tool_call_id:'x'}]};
 const before=JSON.stringify(body);
 validateWire(body);
 assert.equal(JSON.stringify(body),before);
 assert.throws(()=>validateWire({messages:body.messages.slice(1)}));
});

test('interrupted batches own their results but never replay them or placeholders',()=>{
 for(const stopReason of ['aborted','error']){
  const interrupted={...assistant('shared','unfinished'),stopReason};
  const history=[user,assistant('shared'),interrupted,result('shared','stale'),user,
    assistant('shared','other'),result('other','second'),result('shared','first')];
  const before=structuredClone(history);
  const clean=project(history,{window:128000});
  assert.equal(clean[2].isError,true);
  assert.equal(clean[2].toolCallId,clean[1].content[0].id);
  assert.deepEqual(clean.map(m=>m.role),['user','assistant','toolResult','user','assistant','toolResult','toolResult']);
  assert.deepEqual(clean.slice(5).map(m=>m.content[0].text),['first','second']);
  assert.deepEqual(clean.slice(5).map(m=>m.toolCallId),clean[4].content.map(c=>c.id));
  assert.deepEqual(heal(clean),clean);
  assert.deepEqual(history,before);
 }
});

test('restore is ephemeral, bounded, latest only and never stacks',async()=>{
 const history=[];
 for(let i=0;i<7;i++)history.push({role:'assistant',content:[{...call(String(i)),arguments:{path:'file'+i}}]},result(String(i),'x'.repeat(30000)));
 const state=await workingState(history,{cwd:process.cwd(),budget:50000});
 assert.ok(state.includes('file6') && !state.includes('file0'));
 assert.ok(state.length<32000);
 let messages=[user];
 for(let i=0;i<3;i++)messages=project(messages,{restore:state,window:1000000});
 assert.equal(messages.filter(m=>m.umekoRestore).length,1);
 assert.deepEqual(history.at(-1).content[0].text.length,30000);
});

test('whole-batch clearing and emergency tail are independent',()=>{
 const m=[user,...Array.from({length:6},(_,i)=>[assistant(String(i)),result(String(i),'a'.repeat(9000))]).flat()];
 assert.deepEqual(project(m,{window:1000000}),m);
 const cleared=project(m,{window:1000000,tokens:110000,clearOldResults:true});
 assert.ok(cleared[2].content[0].text.length<100);
 assert.deepEqual(cleared.slice(-6),m.slice(-6));
 const huge=project([user,assistant('x'),result('x','z'.repeat(500000))],{window:128000});
 assert.ok(huge.at(-1).content[0].text.length<8192);
});

test('focus and replay preserve the complete request prefix',()=>{
 assert.equal(focusSection('# Guide\n## Compact Instructions\nKeep blockers.\n## Other\nx'),'Keep blockers.');
 const p={model:'a',messages:[user],tools:[{type:'function'}],max_tokens:4915};
 const s=replayBody(p,'handoff');
 assert.equal(s._umeko_auxiliary,true);
 assert.equal(p._umeko_auxiliary,undefined);
 assert.deepEqual(s.messages.slice(0,-1),p.messages);
 assert.equal(s.max_tokens,4915);
 assert.deepEqual(s.tools,p.tools);
 assert.equal(p.messages.length,1);
});

test("child facade dispatches the public hook, no private compaction override", async t=>{
  const {mkdtemp,rm}=await import("node:fs/promises");
  const {tmpdir}=await import("node:os");
  const {join}=await import("node:path");
  const cwd=await mkdtemp(join(tmpdir(),"child-compact-"));
  const pi=await import("../runtime/subagent-sdk.mjs");
  const {AuthStorage}=await import("../runtime/node_modules/@earendil-works/pi-coding-agent/dist/core/auth-storage.js");
  const models=await pi.ModelRuntime.create({credentials:AuthStorage.inMemory(),modelsPath:null,allowModelNetwork:false,refreshOnCreate:false});
  const key=Symbol.for("umeko:compaction");
  const previous=globalThis[key];
  let session, seen=0;
  t.after(async()=>{
    globalThis[key]=previous;
    await session?.dispose();
    await models.dispose?.();
    await rm(cwd,{recursive:true,force:true});
  });
  globalThis[key]={extension:{...compactionExtension,factory(api){
    api.on("session_before_compact",({preparation})=>{
      seen++;
      return {compaction:{summary:"child handoff",tokensBefore:preparation.tokensBefore,firstKeptEntryId:preparation.firstKeptEntryId}};
    });
  }}};
  models.registerProvider("umeko",{api:"openai-completions",baseUrl:"http://127.0.0.1:36138/v1",apiKey:"fixture",
    models:[{id:"test",name:"test",api:"openai-completions",reasoning:false,input:["text"],contextWindow:128000,maxTokens:128,
      cost:{input:0,output:0,cacheRead:0,cacheWrite:0}}]});
  await models.refresh({allowNetwork:false});
  const settingsManager=pi.SettingsManager.inMemory({compaction:{enabled:false,keepRecentTokens:10},cacheWarming:"off"});
  const resourceLoader=new pi.DefaultResourceLoader({cwd,agentDir:cwd,settingsManager,noExtensions:true,noContextFiles:true,noSkills:true,noThemes:true,noPromptTemplates:true});
  await resourceLoader.reload();
  const sessionManager=pi.SessionManager.inMemory(cwd);
  for(const n of [1,2,3]) sessionManager.appendMessage({...user,content:"child history ".repeat(90),timestamp:n});
  ({session}=await pi.createAgentSession({cwd,agentDir:cwd,settingsManager,resourceLoader,modelRuntime:models,model:models.getModel("umeko","test"),sessionManager,tools:["read"]}));
  await session.bindExtensions({});
  const value=await session.compact("focus");
  assert.equal(value.summary,"child handoff");
  assert.equal(seen,1);
});

test("nonexecuting stream rejects tools, empty or incomplete summaries, preserving focus",async()=>{
  for (const response of [assistant("never"),{...assistant(),stopReason:"stop"},{...assistant(),stopReason:"length"}]){
    let sent=0, fallback=0;
    const result=await summarize({payload:{messages:[user]},focus:"Keep decisions",window:128000,
      signal:new AbortController().signal,report:()=>{},
      send:async body=>{sent++;assert.match(body.messages.at(-1).content,/Keep decisions/);return response;},
      fallback:async()=>{fallback++;return {summary:"safe"};}});
    assert.equal(result.summary,"safe");
    assert.equal(sent,1);
    assert.equal(fallback,1);
  }
});

test("first summary overflow replaces the oversized tail before trimming old messages",async()=>{
  const payload={messages:[user,{role:"assistant",tool_calls:[{id:"x"}]},{role:"tool",tool_call_id:"x",content:"x".repeat(160000)}]};
  let tries=0;
  const r=await summarize({payload,focus:"",window:128000,report:()=>{},signal:new AbortController().signal,
    send:async body=>{
      validateWire(body);
      if (++tries===1)throw Error("context_length_exceeded");
      assert.equal(body.messages[0],user);
      assert.ok(body.messages[2].content.length<100);
      return {stopReason:"stop",content:[{type:"text",text:"done"}]};
    },fallback:()=>assert.fail()});
  assert.equal(r.summary,"done");assert.equal(tries,2);
});

test("overflow walks independent retention budgets and preserves the user's intent",async()=>{
  const {boundedPreparation}=await import("../runtime/compaction-policy.mjs");
  const budgets=[];
  const branch=[{type:"message",id:"current",message:user},{type:"message",id:"tail",message:result("x","x".repeat(50000))}];
  const initial={settings:{keepRecentTokens:20000,reserveTokens:2000},firstKeptEntryId:"tail"};
  const api={prepareCompaction:(_,s)=>{budgets.push(s.keepRecentTokens);return initial;}};
  const chosen=boundedPreparation(api,branch,initial,8000,true,()=>{});
  assert.deepEqual(budgets,[10000,5000,0]);
  assert.equal(chosen.firstKeptEntryId,"current");
  assert.equal(initial.settings.keepRecentTokens,20000);
});

test("turn end waits for settlement and does not race pending user input",async()=>{
  const {createAsyncCompactionController}=await import("../runtime/async-compaction.mjs");
  const events=[];
  const settings={enabled:true,reserveTokens:16384,keepRecentTokens:20000};
  const model={id:"test",contextWindow:1048576};
  const session={model,isIdle:true,autoCompactionEnabled:true,
    settingsManager:{getCompactionSettings:()=>settings},
    getContextUsage:()=>({tokens:367000}),
    sessionManager:{getBranch:()=>[{id:"a"}],getLeafId:()=>"a",getSessionId:()=>"s"}};
  const policy={usage:u=>u,early:()=>true,threshold:()=>367000,observe(){},idle(){},canStage:()=>true,external:()=>false,
    run:()=>new Promise(()=>{})};
  let queued=true;
  const control=createAsyncCompactionController({session,isEnabled:()=>false,getPolicy:()=>policy,
    hasInput:()=>queued,emit:event=>events.push(event),
    compactionApi:{prepareCompaction:()=>({tokensBefore:367000,firstKeptEntryId:"a",messagesToSummarize:[user]})}});
  control.observeEvent({type:"turn_end"});await Promise.resolve();
  assert.equal(events.length,0);
  control.observeEvent({type:"agent_settled"});await Promise.resolve();
  assert.equal(events.length,0);
  queued=false;
  control.observeEvent({type:"agent_settled"});await Promise.resolve();
  assert.equal(events[0].state,"running");
  control.observeEvent({type:"agent_start"});
  assert.equal(events.at(-1).state,"cancelled");
  control.dispose();
});

test("reports a reduced checkpoint before suspending a stalled frontier",async()=>{
  const messages=[{role:"user",content:"keep this request",timestamp:1},assistant("x"),result("x","a".repeat(58000))];
  const branch=messages.map((message,i)=>({type:"message",id:String(i),message}));
  const prep={firstKeptEntryId:"0",settings:{keepRecentTokens:20000,reserveTokens:2000},
    tokensBefore:16000,fileOps:{},messagesToSummarize:messages,turnPrefixMessages:[]};
  const manager={getSessionId:()=>"thrash",getCwd:()=>".",getBranch:()=>branch,getLeafId:()=>branch.at(-1).id,
    buildSessionProjection:()=>({messages})};
  const api={estimateMessagesTokens:()=>16000,prepareCompaction:()=>prep,
    computeFileLists:()=>({readFiles:[],modifiedFiles:[]}),formatFileOperations:()=>"",
    compact:async()=>({summary:"checkpoint",details:{}})};
  const session={agent:{},model:{contextWindow:17000,id:"test"},sessionManager:manager,
    settingsManager:{getCompactionSettings:()=>prep.settings},_getSummarizationRequestAuth:async()=>({})};
  const policy=registerPolicy(session,{api,config:()=>({})});
  try {
    const opts={preparation:prep,reason:"overflow",signal:new AbortController().signal};
    await policy.run(opts);
    branch.push({type:"compaction",id:"c1"});
    await policy.committed();
    await policy.run(opts);
    branch.push({type:"compaction",id:"c2"});
    await policy.committed();
    await assert.rejects(policy.run(opts),/exhausted/);
    const detail=policy.details();
    assert.ok(detail.desktopNotes.includes("trimmed") && detail.desktopNotes.includes("exhausted"));
  } finally {policy.dispose();}
});

test("working block uses approved skill text, current plan and live identifiers with caps",async()=>{
  const history=[{role:"user",content:'<skill name="check" location="skills/check/SKILL.md">\n'+'z'.repeat(24000)+'\n</skill>'},
    {role:"assistant",content:[{...call("p"),name:"update_plan",arguments:{
      plan:[{step:"RETAIN_PLAN",status:"pending"}]}}]}, {...result("p"),toolName:"update_plan"}];
  const state=await workingState(history,{cwd:process.cwd(),jobs:[{kind:"child",id:"childA"}],budget:50000});
  assert.match(state,/childA/);assert.match(state,/RETAIN_PLAN/);
  assert.equal(state.split('z').length-1,20000);
});

test('invalid historical update_plan calls cannot replace the last valid working plan', async () => {
  const pair = (id,args) => [{role:"assistant",content:[{...call(id),name:"update_plan",arguments:args}]},
    {...result(id),toolName:"update_plan"}];
  const valid = {plan:[{step:"Keep this",status:"pending"}]};
  const options = {cwd:process.cwd(),budget:50000};
  const steps = (count,length) => Array.from({length:count},()=>({step:"界".repeat(length),status:"pending"}));
  for (const bad of [{plan:"RETAIN_PLAN"},{plan:steps(33,1)},{plan:steps(10,300)}]) {
    const state = await workingState([...pair("a",valid),...pair("b",bad)],options);
    assert.ok(state.includes(JSON.stringify(valid)));
    assert.doesNotMatch(state,/RETAIN_PLAN|界/);
  }
});

test('compaction restores only a schema-valid, bounded historical plan', async () => {
  const valid = {plan:[{step:"Inspect",status:"in_progress"}],explanation:"Review changes"};
  const entry = details => ({type:"message",message:{...result("p"),toolName:"update_plan",details}});
  const steps = (n, length) => Array.from({length:n},()=>({step:"界".repeat(length),status:"pending"}));
  const session = {agent:{},model:{contextWindow:128000},sessionManager:{getSessionId:()=>"plan"}};
  const policy = registerPolicy(session,{api:{},config:()=>({}),beforeCompact:()=>({summary:"Summary"})});
  try {
    for (const bad of [{plan:steps(33,1)}, {plan:steps(10,300)}, {plan:steps(1,301)},
      {...valid,explanation:"x".repeat(501)}, {plan:[null]}, {plan:[{step:"x",status:"unknown"}]},
      {plan:[...valid.plan,...valid.plan]}, {plan:[]}, {...valid,extra:"untrusted"}]) {
      const {summary} = await policy.run({reason:"manual",branchEntries:[entry(valid),entry(bad)]});
      assert.equal(summary, "Summary\n\nupdate_plan\n"+JSON.stringify(valid));
    }
  } finally { policy.dispose(); }
});

test('post-compaction toolUse preserves provider usage and unknown state', async () => {
  const history = [{type:'message',message:{role:'assistant',content:[{...call('r'),arguments:{path:'file6'}}]}},
    {type:'message',message:result('r','old')},{type:'compaction',id:'c'}];
  const session = {agent:{},model:{contextWindow:128000},
    settingsManager:{getCompactionSettings:()=>({reserveTokens:2000})},
    sessionManager:{getSessionId:()=>'usage',getCwd:()=>process.cwd(),getBranch:()=>history,
      buildSessionProjection:()=>({messages:[]})}};
  const policy = registerPolicy(session,{api:{},config:()=>({})});
  try {
    await policy.committed();
    assert.ok((await session.agent.transformContext([])).some(m=>m.umekoRestore));
    policy.observe({type:'message_end',message:{role:'assistant',stopReason:'toolUse'}});
    for (const tokens of [null, 12345]) {
      const usage = {tokens};
      assert.equal(policy.usage(usage), usage);
    }
  } finally { policy.dispose(); }
});
