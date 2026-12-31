import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createInterface } from "node:readline";
import { once } from "node:events";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const release = join(root,"runtime/releases/coding-1.5.2");
const profile = process.env.UMEKO_COMPACTION_TEST_ROOT || "C:/UmekoTests/pr3-direction-20261029";

async function fixture(t, {autoCompaction=false, hook="", legacy=false, summaryError=false, plans=[], limits=null, keepRecentTokens=100}={}) {
  mkdirSync(profile,{recursive:true});
  const temp = mkdtempSync(join(profile,"bridge-"));
  const agentDir = join(temp,"agent");
  mkdirSync(join(agentDir,"extensions"),{recursive:true});
  writeFileSync(join(agentDir,"settings.json"),JSON.stringify({compaction:{reserveTokens:16384,keepRecentTokens}}));
  writeFileSync(join(agentDir,"extensions/probe.js"),`export default pi => {
    pi.registerCommand("probe-compaction", {description:"test settings",handler:async (_args,ctx) => ctx.ui.notify(JSON.stringify({model:ctx.model.id,compaction:pi.getSettings().compaction}))});
    ${hook}
  };`);
  // Run the prepared release as-is. Other suites may have its files open on Windows.
  const calls = [];
  const server = createServer(async (req,res) => {
    let raw=""; for await (const chunk of req) raw+=chunk;
    const body=JSON.parse(raw); calls.push(body);
    if (Object.hasOwn(body,"_umeko_compaction")) server.emit("summaryRequest",body);
    const summary = !body.tools?.length;
    if (limits) {
      const used = Math.ceil(Buffer.byteLength(JSON.stringify(body.messages))/4);
      if (used>limits.cap || (limits.rejectProbe && !summary)) {
        res.writeHead(400,{"Content-Type":"application/json"});
        res.end(JSON.stringify({error:{code:"context_length_exceeded",type:"invalid_request_error",
          message:"This model's maximum context length is "+limits.cap+" tokens. You requested "+used+" tokens."}}));
        return;
      }
    }
    if(summary&&summaryError){res.writeHead(400,{"Content-Type":"application/json"});res.end(JSON.stringify({error:{message:"fixture compaction failure",type:"invalid_request_error"}}));return;}
    if (!summary && plans.length) {
      const args = plans.shift();
      const delta = {role:"assistant",tool_calls:[{index:0,id:"call_"+calls.length,type:"function",
        function:{name:"update_plan",arguments:JSON.stringify(args)}}]};
      res.writeHead(200,{"Content-Type":"text/event-stream"});
      for (const choice of [{delta,finish_reason:null},{delta:{},finish_reason:"tool_calls"}])
        res.write("data: "+JSON.stringify({id:"plan",model:body.model,choices:[{index:0,...choice}]})+"\n\n");
      res.end("data: [DONE]\n\n");
      return;
    }
    const content = summary ? "NATIVE_SUMMARY_FIXTURE" : "fixture answer";
    const input = summary ? 100 : body.model === "small" ? 50000 : 1800;
    const common = {id:"fixture",object:"chat.completion.chunk",created:1,model:body.model};
    res.writeHead(200,{"Content-Type":"text/event-stream"});
    res.end(`data: ${JSON.stringify({...common,choices:[{index:0,delta:{role:"assistant",content},finish_reason:null}]})}\n\ndata: ${JSON.stringify({...common,choices:[{index:0,delta:{},finish_reason:"stop"}],usage:{prompt_tokens:input,completion_tokens:5,total_tokens:input+5}})}\n\ndata: [DONE]\n\n`);
  });
  server.listen(0,"127.0.0.1"); await once(server,"listening");
  let process, lines, stderr="";
  const start=() => {
    const preload=globalThis.process.env.UMEKO_WINDOWS_HIDE_PRELOAD;
    process=spawn(globalThis.process.execPath,[...(preload?["--import",preload]:[]),join(release,"bridge.mjs")],{stdio:["pipe","pipe","pipe"],windowsHide:true});
    process.stderr.on("data",chunk=>stderr+=chunk);
    lines=createInterface({input:process.stdout})[Symbol.asyncIterator]();
  };
  const send=payload=>process.stdin.write(JSON.stringify(payload)+"\n");
  const command=async (payload,{errors=false,until=event=>event.type==="done"}={}) => {
    send(payload); const events=[];
    for (;;) {
      let timer;
      const next=await Promise.race([lines.next(),new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error("Bridge timed out: "+stderr)),20000);timer.unref();})]);
      clearTimeout(timer);
      assert.ok(!next.done,"Bridge exited: "+stderr);
      const event=JSON.parse(next.value); events.push(event);
      if(until(event))break;
    }
    if(!errors)assert.deepEqual(events.filter(e=>e.type==="error"),[],JSON.stringify(events));
    return events;
  };
  const stop=async()=>{if(process.exitCode===null){send({type:"shutdown"});await once(process,"exit");}};
  start();
  t.after(async()=>{await stop();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));rmSync(temp,{recursive:true,force:true});});
  const init={type:"inspect",gateway:`http://127.0.0.1:${server.address().port}/`,token:"fixture-only",workspace:temp,defaultCwd:temp,agentDir,sessionDir:join(temp,"sessions"),
    models:[{id:"wide",contextWindow:128000},{id:"small",contextWindow:64000}],model:"wide",agent:{autoCompaction}};
  if(legacy){
    init.sessionFile=join(temp,"legacy.jsonl");
    const stamp="2026-10-27T00:00:00.000Z";
    const entries=[{type:"session",version:3,id:"legacy-fixture",timestamp:stamp,cwd:temp},
      {type:"message",id:"old-user",parentId:null,timestamp:stamp,message:{role:"user",content:"legacy question",timestamp:1000}},
      {type:"custom",customType:"umeko-compaction",id:"old-receipt",parentId:"old-user",timestamp:stamp,data:{version:1,mode:"manual",before:200,after:100,afterEstimated:true}}];
    writeFileSync(init.sessionFile,entries.map(JSON.stringify).join("\n")+"\n");
  }
  const summaryRequest=async()=>calls.find(c=>Object.hasOwn(c,"_umeko_compaction")) ??
    (await once(server,"summaryRequest",{signal:AbortSignal.timeout(15000)}))[0];
  return {calls,command,send,init,summaryRequest,restart:async()=>{await stop();start();}};
}

function assertCompactionRequest(body, effort) {
  assert.equal(body._umeko_auxiliary,true);
  assert.equal(body._umeko_compaction,effort);
  for (const field of ["_umeko_reasoning_effort","reasoning_effort","enable_thinking"]) {
    assert.ok(!Object.hasOwn(body,field), "Unexpected chat field on summary: "+field);
  }
}

function lifecycle(events, mode, terminal) {
  const transitions=events.filter(e=>e.type==="compaction_event");
  assert.deepEqual(transitions.map(e=>e.state),["running",terminal]);
  assert.equal(transitions[0].mode,mode);assert.equal(transitions[1].mode,mode);
  assert.equal(transitions[0].eventId,transitions[1].eventId);
  assert.notEqual(transitions[0].entryId,transitions[1].entryId);
  assert.ok(!events.some(e=>e.type==="message"&&e.customType==="umeko-compaction"),"Timeline emitted an extra assistant message");
  return transitions;
}

test("manual lifecycle preserves native settings, summary, original position, resume and v1 receipt", async t=>{
  const f=await fixture(t,{legacy:true});
  const initial=await f.command(f.init);
  assert.equal(initial.find(e=>e.type==="state").messages.find(m=>m.entryId==="old-receipt").text,"已压缩：200 → 100 tokens");
  const probe=async model=>{const events=await f.command({type:"mcp-command",text:"/probe-compaction",model});return JSON.parse(events.find(e=>e.type==="notice"&&e.message.startsWith("{")).message);};
  for(const model of ["wide","small"]){
    const settings=await probe(model);
    assert.equal(settings.model,model);
    assert.deepEqual(settings.compaction,{reserveTokens:16384,keepRecentTokens:100,enabled:false});
  }
  await f.command({type:"prompt",text:"older history ".repeat(1000),model:"wide"});
  await f.command({type:"prompt",text:"recent history ".repeat(80)});
  const output=await f.command({type:"compact",customInstructions:"PRESERVE_EXACT_COMPACTION_MARKER"});
  const [start,result]=lifecycle(output,"manual","success");
  assert.ok(result.before>0&&result.after>0);assert.equal(result.afterEstimated,true);
  assert.equal(result.summary,"NATIVE_SUMMARY_FIXTURE");assert.equal(result.error,"");
  assert.ok(f.calls.filter(c=>!c.tools?.length).some(c=>JSON.stringify(c.messages).includes("PRESERVE_EXACT_COMPACTION_MARKER")));
  assertCompactionRequest(f.calls.at(-1),"");
  const state=output.find(e=>e.type==="state");
  const rows=state.messages.filter(m=>m.compaction?.eventId===result.eventId);
  assert.equal(rows.length,1);assert.equal(rows[0].entryId,start.entryId);assert.equal(rows[0].timestamp,start.timestamp);
  assert.equal(rows[0].text,"");assert.equal(rows[0].compaction.state,"success");assert.equal(rows[0].compaction.summary,result.summary);
  const entries=readFileSync(state.session.file,"utf8").trim().split("\n").map(JSON.parse);
  const persisted=entries.filter(e=>e.data?.eventId===result.eventId);
  assert.equal(persisted.length,2);assert.ok(persisted.every(e=>e.type==="custom"));
  assert.ok(entries.findIndex(e=>e.id===start.entryId)<entries.findIndex(e=>e.type==="compaction"));
  assert.equal(f.calls.find(c=>c.tools?.length).max_tokens,32768);
  await f.command({type:"prompt",text:"after compaction"});
  assert.ok(!Object.hasOwn(f.calls.at(-1),"_umeko_compaction"));
  assert.equal(f.calls.at(-1)._umeko_reasoning_effort,"off");
  assert.ok(!JSON.stringify(f.calls).includes(result.eventId),"Timeline metadata leaked into model context");
  await f.restart();
  const resumed=await f.command({...f.init,sessionFile:state.session.file});
  const replay=resumed.find(e=>e.type==="state").messages.find(m=>m.compaction?.eventId===result.eventId);
  assert.equal(replay.entryId,start.entryId);assert.equal(replay.compaction.state,"success");
  assert.deepEqual((await probe("small")).compaction,{reserveTokens:16384,keepRecentTokens:100,enabled:false});
});

test("manual too-small failure gets one terminal lifecycle without a model call", async t=>{
  const f=await fixture(t);await f.command(f.init);
  const events=await f.command({type:"compact"},{errors:true});
  const [,failure]=lifecycle(events,"manual","failure");
  assert.match(failure.error,/Nothing to compact/);assert.equal(failure.summary,"");assert.equal(failure.after,null);
  assert.equal(events.filter(e=>e.type==="error").length,1);assert.equal(f.calls.length,0);
});

test("automatic lifecycle follows native effective window and adds no model input", async t=>{
  const f=await fixture(t,{autoCompaction:true});await f.command(f.init);
  const native=await f.command({type:"prompt",model:"wide",text:"older automatic history ".repeat(1000)});
  assert.ok(!native.some(e=>e.type==="compaction_event"),"Obsolete threshold still changes native auto policy");
  const events=await f.command({type:"prompt",model:"small",reasoningEffort:"high",text:"recent automatic history ".repeat(80)});
  const [start,result]=lifecycle(events,"auto","success");
  assert.ok(result.before>0&&result.after>0);assert.match(result.summary,/NATIVE_SUMMARY_FIXTURE$/);
  assert.equal(f.calls.filter(c=>c.tools?.length).length,2,"Timeline triggered an extra model reply");
  assert.equal(f.calls.filter(c=>!c.tools?.length).length,1,"Timeline caused repeated summarization");
  assertCompactionRequest(f.calls.find(c=>!c.tools?.length),"high");
  assert.ok(!JSON.stringify(f.calls).includes(result.eventId));
  const rows=events.find(e=>e.type==="state").messages.filter(m=>m.compaction?.eventId===result.eventId);
  assert.equal(rows.length,1);assert.equal(rows[0].entryId,start.entryId);
  const entries=readFileSync(events.find(e=>e.type==="state").session.file,"utf8").trim().split("\n").map(JSON.parse);
  assert.equal(result.summary,entries.findLast(e=>e.type==="compaction").summary);
});

for(const failure of ["cancel","error"]){
  test(`automatic ${failure} produces a visible failure lifecycle`,async t=>{
    const hook=failure==="cancel"?'pi.on("session_before_compact",()=>({cancel:true}));':"";
    const f=await fixture(t,{autoCompaction:true,hook,summaryError:failure==="error"});await f.command(f.init);
    await f.command({type:"prompt",text:"older history ".repeat(1000)});
    const events=await f.command({type:"prompt",model:"small",text:"recent history ".repeat(80)});
    const [,result]=lifecycle(events,"auto","failure");
    assert.match(result.error,failure==="cancel"?/cancelled/:/fixture compaction failure/);
    assert.equal(result.summary,"");assert.equal(f.calls.filter(c=>!c.tools?.length).length,failure==="cancel"?0:1);
    assert.equal(events.find(e=>e.type==="state").messages.find(m=>m.compaction?.eventId===result.eventId).compaction.state,"failure");
  });
}

test("desktop public hook replays the exact healed OpenAI prefix and output limit", async t=>{
  const f=await fixture(t);
  Object.assign(f.init.models[0],{providerApi:"openai",wireApi:"openai",prefixCacheMode:"automatic"});
  await f.command(f.init);
  await f.command({type:"prompt",text:"older ".repeat(1000)});
  await f.command({type:"prompt",text:"latest ".repeat(80),reasoningEffort:"low"});
  const prior=f.calls.at(-1);
  f.send({type:"reasoning_effort",value:"high"});
  const output=await f.command({type:"compact",customInstructions:"KEEP_HANDOFF"});
  lifecycle(output,"manual","success");
  const summary=f.calls.at(-1);
  assert.ok(prior._umeko_image_session);
  assert.equal(prior._umeko_auxiliary,undefined);
  assert.equal(prior._umeko_reasoning_effort,"low");
  assert.equal(prior.reasoning_effort,"low");
  assertCompactionRequest(summary,"high");
  assert.equal(summary._umeko_image_session,prior._umeko_image_session);
  assert.ok(summary.tools?.length, "expected cached summary with tools");
  assert.deepEqual(summary.messages.slice(0,-1),prior.messages);
  assert.deepEqual(summary.tools,prior.tools);
  assert.equal(summary.max_tokens,prior.max_tokens);
  assert.match(JSON.stringify(summary.messages.at(-1)),/KEEP_HANDOFF/);
});

test("rejected cached tool call falls back to both Pi split summaries with the latest effort", async t=>{
  const plans=[];
  const f=await fixture(t,{plans,keepRecentTokens:1});
  Object.assign(f.init.models[0],{providerApi:"openai",prefixCacheMode:"automatic"});
  await f.command(f.init);
  await f.command({type:"prompt",text:"older ".repeat(1000)});
  await f.command({type:"prompt",text:"latest ".repeat(80),reasoningEffort:"high"});
  const prior=f.calls.length;
  // The bridge must decline to execute a tool from a replayed summary. Keeping
  // only the final assistant message forces Pi to serialize both history and prefix.
  plans.push({plan:[{step:"must not be executed",status:"in_progress"}]});
  const events=await f.command({type:"compact",reasoningEffort:"off"});
  const [,receipt]=lifecycle(events,"manual","success");
  const calls=f.calls.slice(prior);
  assert.match(receipt.summary,/Turn Context \(split turn\)/);
  assert.equal(calls.length,3);
  assert.ok(calls[0].tools?.length);
  assert.ok(calls.slice(1).every(c=>!c.tools?.length));
  for (const call of calls) assertCompactionRequest(call,"off");
});

test("live compaction selection bypasses the main wire cache and resetting restores it", async t=>{
  const f=await fixture(t);
  Object.assign(f.init.models[0],{providerID:"chat",prefixCacheMode:"automatic"});
  f.init.models[1].providerID="summary";
  await f.command(f.init);
  for (const selection of [{provider:"summary",alias:"small"}, null]) {
    await f.command({type:"prompt",text:"earlier ".repeat(1000)});
    await f.command({type:"prompt",text:"latest ".repeat(80)});
    assert.equal(f.calls.at(-1).model,"wide");
    f.send({type:"compaction_model",selection});
    lifecycle(await f.command({type:"compact",reasoningEffort:"high"}),"manual","success");
    assert.equal(f.calls.at(-1).model,selection ? "small" : "wide");
    assertCompactionRequest(f.calls.at(-1),selection ? "" : "high");
    assert.equal(!!f.calls.at(-1).tools?.length,!selection);
  }
});

test("an idle resident child applies its new model and effort before manual compaction", async t=>{
  const f=await fixture(t,{legacy:true});
  // Generate the native child transcript through the same prepared Pi bridge.
  const {sessionFile,...childInit}=f.init;
  await f.command(childInit);
  await f.command({type:"prompt",text:"child history ".repeat(1000)});
  const child=await f.command({type:"prompt",text:"recent child history ".repeat(80)});
  const outputFile=child.find(e=>e.type==="state").session.file;
  await f.restart();
  const id="resident-child";
  const entry={type:"custom",id:"child-record",parentId:"old-receipt",timestamp:new Date().toISOString(),
    customType:"umeko-subagent",data:{version:1,tool:{id:"subagent:"+id,name:"subagent",
      subagent:{id,type:"Explore",status:"completed",outputFile}}}};
  writeFileSync(sessionFile,JSON.stringify(entry)+"\n",{flag:"a"});
  await f.command({...f.init,reasoningEffort:"low"});
  const action=(action,options={},until=e=>e.type==="subagent_command" && e.requestId===action)=>
    f.command({type:"subagent-command",action,id,requestId:action,...options},{until});
  await action("watch",{},e=>e.type==="subagent_usage" && e.id===id && e.usage.model==="wide");
  assert.equal((await action("set-model",{model:"small",effort:"high"})).at(-1).ok,true);
  const prior=f.calls.length;
  const reply=(await action("compact")).at(-1);
  assert.equal(reply.ok,true,reply.message);
  assert.equal(f.calls.length,prior+1);
  assert.equal(f.calls.at(-1).model,"small");
  assertCompactionRequest(f.calls.at(-1),"high");
});

test("automatic compaction uses the stored selection but the main model threshold", async t=>{
  const f=await fixture(t,{autoCompaction:true});
  f.init.models[0].providerID="summary";
  f.init.compactionModel={provider:"summary",alias:"wide"};
  await f.command(f.init);
  await f.command({type:"prompt",text:"older history ".repeat(1000)});
  const result=await f.command({type:"prompt",model:"small",reasoningEffort:"high",text:"recent history ".repeat(80)});
  lifecycle(result,"auto","success");
  assert.deepEqual(f.calls.map(c=>c.model),["wide","small","wide"]);
  assertCompactionRequest(f.calls.at(-1),"");
});

test("a missing pinned provider never reroutes the summary to a reused alias", async t=>{
  const f=await fixture(t);
  f.init.compactionModel={provider:"removed",alias:"small"};
  f.init.models[1].providerID="other";
  await f.command(f.init);
  await f.command({type:"prompt",text:"older ".repeat(1000)});
  await f.command({type:"prompt",text:"recent ".repeat(80)});
  const [,result]=lifecycle(await f.command({type:"compact"},{errors:true}),"manual","failure");
  assert.match(result.error,/压缩模型不可用/);
  assert.equal(f.calls.length,2);
});

test("a wide session starts a real checkpoint at settlement with async disabled", async t=>{
  const f=await fixture(t,{autoCompaction:true});
  Object.assign(f.init.models[1],{contextWindow:1048576,providerApi:"openai",prefixCacheMode:"automatic"});
  f.init.agent.compaction={targetWindow:80000};
  await f.command(f.init);
  await f.command({type:"prompt",text:"earlier context ".repeat(1000)});
  const events=await f.command({type:"prompt",text:"next question ".repeat(80),model:"small"});
  const start=events.findIndex(e=>e.type==="async_compaction" && e.state==="running");
  const answer=events.findIndex(e=>e.type==="message" && e.role==="assistant");
  assert.ok(answer>=0 && start>answer,JSON.stringify(events.map(e=>[e.type,e.state,e.role])));
  assert.equal(events[start].threshold,47000);
  assert.equal(events[start].contextWindow,1048576);
  assertCompactionRequest(await f.summaryRequest(),"");
});

test("warm precomputation uses its own chat effort below the commit threshold", async t=>{
  const f=await fixture(t,{autoCompaction:true});
  Object.assign(f.init.models[1],{contextWindow:1048576,providerApi:"openai",prefixCacheMode:"automatic",cacheTtlSec:3600});
  f.init.agent.asyncAutoCompaction=true;
  f.init.agent.compaction={targetWindow:123000,precomputeCompactionEnabled:true};
  await f.command(f.init);
  await f.command({type:"prompt",text:"earlier context ".repeat(1000)});
  const events=await f.command({type:"prompt",text:"next question ".repeat(80),model:"small",reasoningEffort:"high"});
  const staged=events.find(e=>e.type==="async_compaction" && e.state==="running");
  assert.ok(staged && staged.before<staged.threshold);
  const summary=await f.summaryRequest();
  assert.equal(summary.model,"small");
  assertCompactionRequest(summary,"high");
});

for (const single of [true,false]) test("emergency recovery verifies and resumes "+(single?"one huge input":"history after a gateway limit decrease"),async t=>{
  const limits={cap:128000};
  const f=await fixture(t,{limits});
  await f.command(f.init);
  if (!single) for (let i=0;i<8;i++) await f.command({type:"prompt",text:"history"+i+"a".repeat(21700)});
  limits.cap=single?32768:16384;
  const failed=await f.command({type:"prompt",text:"original-intent-"+ "z".repeat(single?152000:1600)},{errors:true});
  const {id,file}=failed.find(e=>e.type==="state").session;
  const original=readFileSync(file,"utf8");
  const n=f.calls.length;
  const events=await f.command({type:"compact",reasoningEffort:"high",recovery:{id,window:0}},{errors:true});
  const receipt=events.filter(e=>e.type==="compaction_event").at(-1);
  assert.equal(receipt.state,"success",JSON.stringify(receipt));
  assert.equal(receipt.window,limits.cap);
  assert.equal(receipt.verified,true);
  const summaries=f.calls.slice(n,-1);
  assert.ok(summaries.length>2);
  assert.ok(summaries.every(c=>!c.tools?.length && c.messages[0].role==="system" && c.messages[0].content.includes("checkpoint")));
  for (const summary of summaries) assertCompactionRequest(summary,"high");
  const probe=f.calls.at(-1);
  assert.equal(probe._umeko_auxiliary,true);
  assert.equal(probe._umeko_reasoning_effort,"high");
  assert.equal(probe.reasoning_effort,"high");
  assert.ok(!Object.hasOwn(probe,"_umeko_compaction"));
  assert.ok(probe.tools?.length && probe.messages[0].role==="system");
  assert.match(JSON.stringify(probe.messages),/Connectivity check only/);
  assert.doesNotMatch(JSON.stringify(probe.messages),/original-intent-/);
  assert.ok(readFileSync(file,"utf8").startsWith(original));
  await f.restart();
  await f.command({...f.init,sessionFile:file});
  const resumed=await f.command({type:"prompt",text:"Can this session continue?"});
  assert.equal(resumed.find(e=>e.type==="state").session.id,id);
  assert.ok(f.calls.at(-1).max_tokens<=limits.cap/5,"restored output budget");
  assert.ok(resumed.some(e=>e.type==="message" && e.text==="fixture answer"));
  assert.match(JSON.stringify(f.calls.at(-1).messages),/NATIVE_SUMMARY_FIXTURE/);
  assert.doesNotMatch(JSON.stringify(f.calls.at(-1).messages),/original-intent-/);
});

test("emergency recovery leaves original projection intact if verification fails", async t=>{
  const limits={cap:32768};
  const f=await fixture(t,{limits});
  await f.command(f.init);
  const saved=await f.command({type:"prompt",text:"remember-original-history"});
  const {id,file}=saved.find(e=>e.type==="state").session;
  limits.rejectProbe=true;
  const events=await f.command({type:"compact",recovery:{id,window:16384}},{errors:true});
  assert.equal(lifecycle(events,"manual","failure")[1].recoveryError,"verify");
  assert.ok(!readFileSync(file,"utf8").split("\n").filter(Boolean).some(line=>JSON.parse(line).type==="compaction"));
  limits.rejectProbe=false;
  await f.command({type:"prompt",text:"still here?"});
  assert.match(JSON.stringify(f.calls.at(-1).messages),/remember-original-history/);
});

test("update_plan accepts inclusive limits and rejects oversized replacements", async t => {
  const steps = (count, size) => Array.from({length:count}, () => ({step:"x".repeat(size), status:"pending"}));
  const exact = {plan:steps(32, 215), explanation:"界"};
  exact.explanation += "x".repeat(8192 - Buffer.byteLength(JSON.stringify(exact)));
  const first = {plan:steps(1, 300), explanation:"x".repeat(500)};
  const f = await fixture(t, {plans:[first, exact, {plan:steps(33, 1)}, {plan:steps(1, 301)},
    {...first, explanation:"x".repeat(501)}, {...exact, explanation:exact.explanation+"x"}]});
  await f.command(f.init);
  await f.command({type:"prompt",text:"Plan the task. ".repeat(500)});
  const results = f.calls.at(-1).messages.filter(m => m.role === "tool");
  assert.equal(results.length, 6);
  assert.deepEqual(JSON.parse(results[0].content), first);
  assert.deepEqual(JSON.parse(results[1].content), exact);
  for (const [index, limit] of [[2,32],[3,300],[4,500],[5,8192]])
    assert.match(results[index].content, new RegExp(String(limit)));
  await f.command({type:"prompt",text:"Keep the current plan. ".repeat(80)});
  const [,result] = lifecycle(await f.command({type:"compact"}),"manual","success");
  assert.deepEqual(JSON.parse(result.summary.split("\nupdate_plan\n").at(-1).split("\n")[0]), exact);
});

test("native update_plan preserves the last successful plan across manual compaction", async t => {
  const plan = [{step:"Inspect",status:"completed"},{step:"Implement",status:"in_progress"},
    {step:"Verify",status:"pending"}];
  const latest = {plan,explanation:"Ready for review"};
  const f = await fixture(t,{plans:[{plan:[plan[0]]}, latest, {plan:[plan[1],plan[1]]},
    {plan:[{step:" ",status:"pending"}]}, {plan:[]}, {plan:"bad"}, {plan:[{step:"Check",status:"unknown"}]}]});
  await f.command({...f.init,permissionMode:"ask"});
  await f.command({type:"prompt",text:"Plan the task. ".repeat(500)});
  const results = f.calls.at(-1).messages.filter(m => m.role === "tool");
  assert.equal(results.length,7);
  assert.deepEqual(JSON.parse(results[1].content),latest);
  assert.match(results[2].content,/Only one step/);
  assert.match(results[3].content,/non-empty text/);
  assert.match(results[4].content,/non-empty plan/);
  assert.match(results[5].content,/array/i);
  assert.match(results[6].content,/Validation failed.*update_plan/i);
  await f.command({type:"prompt",text:"Keep the current plan. ".repeat(80)});
  const output = await f.command({type:"compact"});
  const [,result] = lifecycle(output,"manual","success");
  assert.deepEqual(JSON.parse(result.summary.split("\nupdate_plan\n").at(-1).split("\n")[0]), latest);
});
