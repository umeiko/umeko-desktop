import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { createBatch } from "../runtime/batch.mjs";
import { createSubagentAdmission } from "../runtime/subagent-admission.mjs";

const slices = Array.from({length:6}, (_,i) => ({
  name:"slice-" + i, paths:["part-" + i], goal:"Inspect or change", check:i ? ["test"] : [], readOnly:i === 0,
}));

function harness({approval=true, conflict, pause, cancelled, rejectStart=false, free=10, navigation=[]} = {}) {
  const events = [], snapshots = [], hooks = {}, dialogs = [], admitted = [], waiting = [];
  const control = new AbortController();
  let tool, live = 0, peak = 0, tools = ["read","ls","subagent","write","bash",...navigation];
  const admission = createSubagentAdmission(({action,ticket}) => {
    if (action === "acquire") {
      if (admitted.length === free) waiting.push(ticket);
      else { admitted.push(ticket); admission.reply({ticket,state:"granted"}); }
    } else if (action === "release") {
      admitted.splice(admitted.indexOf(ticket),1);
      if (waiting.length) {
        const next = waiting.shift();
        admitted.push(next);
        admission.reply({ticket:next,state:"granted"});
      }
    }
  });
  const batch = createBatch({english:()=>true, ask:async (...args) => {
    dialogs.push(args);
    return dialogs.length === 1 ? approval : false;
  }, emit(event) {
    events.push(event);
    const {action, index, id} = event;
    if (!action) return;
    const value = {
      inspect:{repository:"repo",cwd:"repo"},
      plan:{version:"v1",repository:"repo",ref:"refs/heads/main",head:"base",branches:slices.map((s,i)=>i ? "work-"+i : null)},
      create:{cwd:index ? "work-"+index : "repo"},
      finish:{status:event.status === "cancelled" ? "cancelled" : index ? "passed" : "read"},
      merge:{status:index === conflict ? "conflict" : index === pause ? "paused" : "merged",head:"new"},
    }[action];
    batch.reply({id, value, error:rejectStart && action === "start" ? "changed" : ""});
  }});
  batch.install({registerTool:t=>tool=t, on:(name,fn)=>hooks[name]=fn,
    appendEntry:(name,data)=>snapshots.push({name,...data})}, async (id,slice,signal,ctx,prepare) => {
    let record;
    await admission.run({signal}, async () => {
      peak = Math.max(++live,peak);
      const cwd = await prepare();
      assert.equal(cwd, slice.readOnly ? "repo" : "work-" + slice.name.at(-1));
      await setImmediate();
      live--;
      record = {status:slice.name === cancelled ? "stopped" : "completed"};
    });
    return record;
  });
  const invoke = () => tool.execute("call", {slices}, control.signal);
  const session = {
    getAllTools:()=>[tool], getActiveToolNames:()=>tools, setActiveToolsByName:next=>tools=next,
    async prompt(text, options) {
      if (!text.startsWith("/batch ")) return text;
      assert.equal(options.expandPromptTemplates,false);
      assert.deepEqual(tools,["read","ls",...navigation,"batch_plan"]);
      for (const toolName of navigation) assert.equal(hooks.tool_call({toolName}), undefined);
      for (const toolName of ["edit","write","bash"]) assert.equal(hooks.tool_call({toolName}).block, true);
      assert.match(hooks.before_agent_start({systemPrompt:""}).systemPrompt,/independent slices/);
      assert.equal(hooks.tool_call({toolName:"subagent"}).block,true);
      assert.equal(hooks.tool_call({toolName:"read"}),undefined);
      return invoke();
    },
  };
  return {run:(text="/batch update")=>batch.prompt(session,text,{expandPromptTemplates:true}),
    peak:()=>peak, tools:()=>tools, snapshots, events, dialogs, invoke};
}

test("planning allows active code navigation tools and blocks mutation", async () => {
  await harness({approval:false, navigation:["symbol_outline","find_references"]}).run();
});

test("only a slash request enables the skill, ordinary consent cannot start slices", async () => {
  const h = harness({approval:false});
  assert.equal(await h.run("确认"),"确认");
  await assert.rejects(h.invoke(),/No pending/);
  await h.run();
  assert.deepEqual(h.events.map(e=>e.action),["inspect","plan"]);
  assert.match(h.dialogs[0][1],/repo\nrefs\/heads\/main\nbase\nv1/);
  assert.match(h.dialogs[0][1],/slice-5/);
  assert.equal(h.snapshots.length,0);
  assert.ok(h.tools().includes("write"));
  await assert.rejects(h.invoke(),/No pending/);
});

test("a changed target invalidates start before any child or checkout", async () => {
  const h = harness({rejectStart:true});
  await assert.rejects(h.run(),/changed/);
  assert.equal(h.peak(),0);
  assert.ok(h.tools().includes("subagent"));
});

test("default cap is four and all workers finish before ordered integration", async () => {
  const h = harness({conflict:2,cancelled:"slice-4"});
  const result = await h.run();
  assert.equal(h.peak(),4);
  assert.deepEqual(h.events.filter(e=>e.action==="merge").map(e=>e.index),[1,2,3,5]);
  assert.ok(h.events.findLastIndex(e=>e.action==="finish") < h.events.findIndex(e=>e.action==="merge"));
  assert.match(result.content[0].text,/conflict.*work-2/);
  assert.match(result.content[0].text,/cancelled.*work-4/);
  assert.ok(h.snapshots.some(s=>/interrupted.*work-3/.test(s.text)));
  assert.doesNotMatch(h.snapshots.at(-1).text,/interrupted/);
  assert.equal(h.events.some(e=>e.action==="remove"),false);
});

test("desktop slots constrain the approved cap, a changed target pauses every later merge", async () => {
  const h = harness({free:2,approval:"5",pause:2});
  const result = await h.run();
  assert.equal(h.peak(),2);
  assert.deepEqual(h.events.filter(e=>e.action==="merge").map(e=>e.index),[1,2]);
  assert.equal(result.content[0].text.match(/paused/g).length,4);
  assert.equal(h.dialogs[1][0],"Confirm changed target");
});

test("the user may lower the per-batch limit without changing desktop admission", async () => {
  const h = harness({approval:"1"});
  await h.run();
  assert.equal(h.peak(),1);
});
