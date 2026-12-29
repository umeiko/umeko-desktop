import test from "node:test";
import assert from "node:assert/strict";
import {createInputQueue} from "../runtime/input-queue.mjs";

// A session double with Pi's two native queues. The running turn waits on a
// gate so each test controls when the task's prompt boundary arrives.
function fixture() {
  let release;
  const gate=new Promise(resolve=>{release=resolve;});
  const calls=[],steered=[],followed=[],returned=[],publications=[],aborted=[],edited=[];
  let followUps=[],steering=[],queue;
  const session={
    model:{id:"choice-a"},isIdle:false,
    getSteeringMessages:()=>steering,
    getFollowUpMessages:()=>followUps,
    clearQueue(){followUps=[];steering=[];queue.sync(steering,followUps);},
    async followUp(text,images){followed.push({text,images});followUps.push(text);queue.sync(steering,followUps);},
    async steer(text,images){steered.push({text,images});steering.push(text);queue.sync(steering,followUps);},
    async abort(){aborted.push(session.model.id);release();},
  };
  queue=createInputQueue({getSession:()=>session,isRunning:()=>true,
    onQueue:(_steering,_followUp,items)=>publications.push(items),
    onReturned:items=>returned.push(...items),onEdited:item=>edited.push(item)});
  const first={id:"first",text:"Running turn",model:"choice-a",reasoningEffort:"off"};
  const run=queue.run(first,async input=>{
    calls.push(input);
    session.model={id:input.model};
    if (input===first) await gate;
  });
  return {queue,run,release,calls,steered,followed,returned,publications,aborted,edited,
    nativeSteering:()=>steering,nativeFollowUps:()=>followUps};
}
const same={model:"choice-a",reasoningEffort:"off"};
test("OCR files wait for a prompt boundary and survive priority and follow-up delivery",async()=>{
  for (const type of ["steer","native-steer","follow-up"]) {
    const f=fixture();
    await f.queue.submit({...same,type,messageId:"ocr",text:"read this",ocrFiles:["image.png"]});
    f.release();
    await f.run;
    assert.deepEqual(f.calls[1].ocrFiles,["image.png"]);
    assert.deepEqual(f.followed,[]);
    assert.deepEqual(f.steered,[]);
  }
});
const rows=items=>items.map(({id,mode,deferred})=>({id,mode,...(deferred ? {deferred} : {})}));

test("native-steer goes to Pi's steering queue and is shown as a steering row",async()=>{
  const f=fixture();
  try {
    await f.queue.submit({...same,type:"native-steer",messageId:"steer",text:"Check the tests first",
      images:[{type:"image",data:"fixture-image",mimeType:"image/png"}]});
    await f.queue.submit({...same,type:"follow-up",messageId:"later",text:"Then summarise"});
    assert.deepEqual(f.steered.map(item=>item.text),["Check the tests first"]);
    assert.deepEqual(f.steered[0].images,[{type:"image",data:"fixture-image",mimeType:"image/png"}]);
    assert.deepEqual(f.followed.map(item=>item.text),["Then summarise"]);
    assert.deepEqual(rows(f.publications.at(-1)),[{id:"steer",mode:"steering"},{id:"later",mode:"followUp"}]);
    assert.deepEqual(f.aborted,[]);
  } finally { f.release(); await f.run; }
});

test("a model change defers steering to the prompt boundary with its own model",async()=>{
  const f=fixture();
  try {
    await f.queue.submit({type:"native-steer",messageId:"switch",text:"Use the second model",model:"choice-b",reasoningEffort:"off"});
    assert.deepEqual(f.steered,[]);
    assert.deepEqual(rows(f.publications.at(-1)),[{id:"switch",mode:"steering",deferred:true}]);
    f.release();
    await f.run;
    assert.deepEqual(f.calls.map(({text,model})=>({text,model})),[
      {text:"Running turn",model:"choice-a"},{text:"Use the second model",model:"choice-b"}]);
  } finally { f.release(); await f.run; }
});

test("steering waits behind an earlier deferred item to keep FIFO order",async()=>{
  const f=fixture();
  try {
    await f.queue.submit({type:"follow-up",messageId:"model-b",text:"Earlier on another model",model:"choice-b",reasoningEffort:"off"});
    await f.queue.submit({...same,type:"native-steer",messageId:"steer",text:"Later steering"});
    assert.deepEqual(f.steered,[]);
    assert.deepEqual(rows(f.queue.items),[{id:"model-b",mode:"followUp",deferred:true},{id:"steer",mode:"steering",deferred:true}]);
    f.release();
    await f.run;
    assert.deepEqual(f.calls.slice(1).map(item=>item.text),["Earlier on another model","Later steering"]);
  } finally { f.release(); await f.run; }
});

test("terminal commands and literal slash text stay at the idle boundary",async()=>{
  const f=fixture();
  try {
    await f.queue.submit({...same,type:"terminal-follow-up",messageId:"shell",text:"!git status"});
    await f.queue.submit({...same,type:"native-steer",messageId:"steer",text:"After the command"});
    assert.deepEqual(f.steered,[]);
    assert.deepEqual(rows(f.queue.items),[{id:"shell",mode:"followUp",deferred:true},{id:"steer",mode:"steering",deferred:true}]);
  } finally { f.release(); await f.run; }
});

async function queueMixed(f) {
  await f.queue.submit({...same,type:"native-steer",messageId:"s1",text:"Steer one"});
  await f.queue.submit({...same,type:"follow-up",messageId:"f1",text:"Follow one"});
  await f.queue.submit({...same,type:"native-steer",messageId:"s2",text:"Steer two"});
  await f.queue.submit({...same,type:"follow-up",messageId:"f2",text:"Follow two"});
}

test("deleting and editing a queued row keeps every other row's mode",async()=>{
  const f=fixture();
  try {
    await queueMixed(f);
    await f.queue.submit({type:"delete-queue",id:"f1"});
    assert.deepEqual(f.nativeSteering(),["Steer one","Steer two"]);
    assert.deepEqual(f.nativeFollowUps(),["Follow two"]);
    await f.queue.submit({type:"edit-queue",id:"s1"});
    assert.deepEqual(f.edited.map(item=>item.id),["s1"]);
    assert.deepEqual(f.nativeSteering(),["Steer two"]);
    assert.deepEqual(f.nativeFollowUps(),["Follow two"]);
    assert.deepEqual(rows(f.queue.items),[{id:"s2",mode:"steering"},{id:"f2",mode:"followUp"}]);
  } finally { f.release(); await f.run; }
});

for (const type of ["steer-queued","promote-queue"]) {
  test(`${type} interrupts with one row and keeps the others' modes`,async()=>{
    const f=fixture();
    try {
      await queueMixed(f);
      await f.queue.submit(type==="steer-queued" ? {type,id:"f1"} : {type});
      const chosen=type==="steer-queued" ? "Follow one" : "Steer one";
      assert.deepEqual(f.aborted,["choice-a"]);
      assert.deepEqual(f.nativeSteering(),["Steer one","Steer two"].filter(text=>text!==chosen));
      assert.deepEqual(f.nativeFollowUps(),["Follow one","Follow two"].filter(text=>text!==chosen));
      await f.run;
      assert.equal(f.calls[1].text,chosen);
    } finally { f.release(); await f.run; }
  });
}

test("a priority steer keeps queued steering rows as steering",async()=>{
  const f=fixture();
  try {
    await queueMixed(f);
    await f.queue.submit({...same,type:"steer",messageId:"now",text:"Send now"});
    assert.deepEqual(f.nativeSteering(),["Steer one","Steer two"]);
    assert.deepEqual(f.nativeFollowUps(),["Follow one","Follow two"]);
    await f.run;
    assert.equal(f.calls[1].text,"Send now");
  } finally { f.release(); await f.run; }
});

test("a deferred steering row keeps its mode after an earlier deferred row is deleted",async()=>{
  const f=fixture();
  try {
    await f.queue.submit({type:"follow-up",messageId:"model-b",text:"Earlier on another model",model:"choice-b",reasoningEffort:"off"});
    await f.queue.submit({...same,type:"native-steer",messageId:"steer",text:"Later steering"});
    await f.queue.submit({type:"delete-queue",id:"model-b"});
    assert.deepEqual(f.nativeSteering(),["Later steering"]);
    assert.deepEqual(rows(f.queue.items),[{id:"steer",mode:"steering"}]);
  } finally { f.release(); await f.run; }
});

test("stop returns queued rows with their images",async()=>{
  const f=fixture();
  try {
    await f.queue.submit({...same,type:"native-steer",messageId:"pic",text:"See the picture",
      images:[{type:"image",data:"fixture-image",mimeType:"image/png"}]});
    f.queue.cancel();
    assert.deepEqual(f.returned.map(({id,images})=>({id,images})),[
      {id:"pic",images:[{type:"image",data:"fixture-image",mimeType:"image/png"}]}]);
  } finally { f.release(); await f.run; }
});

test("follow-up and native-steer defer cleanly when isRunning is true but session.isIdle is true",async()=>{
  let release;
  const gate=new Promise(resolve=>{release=resolve;});
  const calls=[],followed=[],steered=[],publications=[];
  let followUps=[],steering=[],queue;
  // Simulate pre-prompt setup / post-prompt teardown / manual compaction where bridge is executing but session.isIdle is true.
  const session={
    model:{id:"choice-a"},isIdle:true,
    getSteeringMessages:()=>steering,
    getFollowUpMessages:()=>followUps,
    clearQueue(){followUps=[];steering=[];queue.sync(steering,followUps);},
    async followUp(text){followed.push(text);followUps.push(text);queue.sync(steering,followUps);},
    async steer(text){steered.push(text);steering.push(text);queue.sync(steering,followUps);},
    async abort(){release();},
  };
  queue=createInputQueue({getSession:()=>session,isRunning:()=>true,
    onQueue:(_s,_f,items)=>publications.push(items)});
  const first={id:"first",text:"Initial setup",model:"choice-a",reasoningEffort:"off"};
  const run=queue.run(first,async input=>{
    calls.push(input.text);
    if (input===first) await gate;
  });
  try {
    await queue.submit({...same,type:"follow-up",messageId:"m1",text:"queued during idle boundary"});
    await queue.submit({...same,type:"native-steer",messageId:"m2",text:"steered during idle boundary"});
    assert.deepEqual(followed,[]);
    assert.deepEqual(steered,[]);
    assert.deepEqual(rows(publications.at(-1)),[
      {id:"m1",mode:"followUp",deferred:true},
      {id:"m2",mode:"steering",deferred:true},
    ]);
    assert.equal(queue.hasInterrupts,true);
    release();
    await run;
    assert.deepEqual(calls,["Initial setup","queued during idle boundary","steered during idle boundary"]);
  } finally {
    release();
    await run;
  }
});
