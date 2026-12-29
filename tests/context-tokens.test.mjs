import { workingState, project } from "../runtime/compaction-policy.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { textTokens, sliceByTokens, usagePromptTokens, usageContextTokens, messageTokens, messagesTokens, estimatePressure } from "../runtime/context-tokens.mjs";

test("UTF-8 estimate reflects CJK bytes and keeps Unicode boundaries", () => {
  assert.equal(textTokens(""), 0);
  for (const n of [1000,10000,50000]) {
    assert.equal(textTokens("汉".repeat(n)), Math.ceil(n*3 / 3.5));
    assert.ok(textTokens("汉".repeat(n)) > 3 * Math.ceil(n/4));
  }
  const value = "汉😀字".repeat(1000);
  const clipped = sliceByTokens(value, 128);
  assert.ok(textTokens(clipped) <= 128);
  assert.ok(clipped.isWellFormed());
  assert.ok(textTokens(clipped + [...value.slice(clipped.length)][0]) > 128);
});

test("Pi usage accounting does not double count subsets", () => {
  const usage = { input: 10, output: 20, cacheRead: 30, cacheWrite: 40, reasoning: 99, cacheWrite1h: 70, totalTokens: 0 };
  assert.equal(usagePromptTokens(usage), 80);
  assert.equal(usageContextTokens(usage), 100);
  assert.equal(usageContextTokens({ ...usage, totalTokens: 123 }), 123);
});

test("message accounting ignores details and image payloads", () => {
  const message = { role: "assistant", details: "x".repeat(100000), usage: { input: 999 }, content: [
    { type: "text", text: "hello" },
    { type: "thinking", thinking: "reason" },
    { type: "toolCall", name: "read", arguments: { path: "a" } },
    { type: "image", data: "A".repeat(1000000) },
  ] };
  const count = messageTokens(message, () => 77);
  assert.equal(count, 4 + textTokens("hello") + textTokens("reason") + textTokens("read") + textTokens(JSON.stringify({ path: "a" })) + 77);
  assert.ok(count < 200);
  assert.equal(messageTokens({ role: "toolResult", toolName: "x", details: "private", content: [{ type: "text", text: "visible" }] }), 4 + textTokens("visible"));
});

test("pressure anchors at Pi usage and counts trailing messages once", () => {
  const messages = [
    { role: "user", content: "old" },
    { role: "assistant", content: [{ type: "text", text: "reply" }], usage: { input: 100, output: 50, totalTokens: 150 } },
    { role: "user", content: "new" },
  ];
  const session = { sessionManager: { buildSessionProjection: () => ({ messages }), getBranch: () => [] }, getContextUsage: () => ({ tokens: null }) };
  const p = estimatePressure(session, { estimateProjectedContextTokens: () => ({ lastUsageIndex: 1, usageTokens: 150, trailingTokens: 999 }) });
  assert.equal(p.measuredTokens, 150);
  assert.equal(p.pressureTokens, 150 + messagesTokens([messages[2]]));
  assert.equal(p.displayUsage.tokens, null);
});

test("Chinese plans survive a narrow restoration budget", async () => {
  const state = await workingState([
    {role:"assistant",content:[{type:"toolCall",id:"p",name:"write",arguments:{path:"plan.md",content:"方案😀".repeat(4000)}}]},
    {role:"toolResult",toolName:"write",toolCallId:"p",content:[{type:"text",text:"ok"}]},
  ], {cwd:process.cwd(),budget:320});
  assert.ok(state.includes("方案😀") && state.isWellFormed());
  assert.ok(textTokens(state)<=320);
});

test("cleared results point to archive handles and preserve the latest batches", () => {
  const history = Array.from({length:6},(_,i)=>[
    {role:"assistant",content:[{type:"toolCall",name:"read",id:String(i),arguments:{}}]},
    {role:"toolResult",toolName:"read",toolCallId:String(i),content:[{type:"text",text:"x".repeat(9000)}]},
  ]).flat();
  const output = project(history,{window:1000000,tokens:110000,clearOldResults:true,archiveAvailable:true,
    resolveArchiveRef:m=>m.toolCallId==="0"?{spillId:"sp_example"}:{entryId:"entry2"}});
  assert.match(output[1].content[0].text,/session_archive_expand.*sp_example/);
  assert.match(output[3].content[0].text,/fromEntryId.*entry2/);
  assert.equal(output.at(-1).content[0].text.length,9000);
  assert.equal(history[1].content[0].text.length,9000);
});

test('Pi system sections and added tools count alongside visible content', () => {
  const sections = {intro:'中文', rules:'rules', empty:null};
  const toolsAdded = [{name:'read'}];
  assert.equal(messageTokens({role:'system',content:'',sections,toolsAdded}),
    4 + textTokens('中文') + textTokens('rules') + textTokens(JSON.stringify(toolsAdded)));
});
