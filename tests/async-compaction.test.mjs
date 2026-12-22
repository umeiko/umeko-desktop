import test from "node:test";
import assert from "node:assert/strict";
import { computeAsyncCompactionPolicy, createAsyncCompactionController } from "../runtime/async-compaction.mjs";

const piEntry = new URL("../runtime/node_modules/@earendil-works/pi-coding-agent/dist/index.js", import.meta.url);
const { SessionManager } = await import(piEntry);
const { prepareCompaction, estimateMessagesTokens, estimateProjectedContextTokens } =
  await import(new URL("./core/compaction/index.js", piEntry));

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function makeMessage(role, text, usageTokens = 0, timestamp = Date.now()) {
  if (role === "user") {
    return { role: "user", content: [{ type: "text", text }], timestamp };
  }
  return {
    role: "assistant",
    content: [{ type: "text", text }],
    api: "openai-completions",
    provider: "umeko",
    model: "test-model",
    usage: {
      input: usageTokens,
      output: 50,
      cacheRead: 0,
      cacheWrite: 0,
      totalTokens: usageTokens + 50,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    },
    stopReason: "stop",
    timestamp,
  };
}

function createFakeSession({ contextWindow = 4000, reserveTokens = 500, keepRecentTokens = 200 } = {}) {
  const sessionManager = SessionManager.inMemory("/tmp/async-compaction-test");
  const model = { id: "test-model", provider: "umeko", contextWindow, maxTokens: 1024 };
  let reportedTokens = 0;
  let isIdle = true;
  let isStreaming = false;
  let isCompacting = false;
  const agent = {
    state: { messages: [] },
    streamFunction: null,
    replaceMessages(messages) {
      this.state.messages = messages;
    },
  };
  const session = {
    model,
    sessionManager,
    agent,
    autoCompactionEnabled: true,
    get isIdle() { return isIdle; },
    set isIdle(v) { isIdle = v; },
    get isStreaming() { return isStreaming; },
    set isStreaming(v) { isStreaming = v; },
    get isCompacting() { return isCompacting; },
    set isCompacting(v) { isCompacting = v; },
    setReportedTokens(n) { reportedTokens = n; },
    _limitsModel() { return model; },
    getContextUsage() {
      return {
        tokens: reportedTokens,
        contextWindow,
        percent: reportedTokens === null ? null : (reportedTokens / contextWindow) * 100,
      };
    },
    settingsManager: {
      getCompactionSettings() {
        return { enabled: true, reserveTokens, keepRecentTokens };
      },
      getRetrySettings() {
        return { enabled: false, maxRetries: 0 };
      },
    },
    _refreshFinalizedContext() {
      agent.state.messages = sessionManager.buildSessionProjection().messages;
    },
    async _getSummarizationRequestAuth(selectedModel) {
      return { model: selectedModel, apiKey: "test-key", headers: {}, env: {}, thinkingLevel: "off" };
    },
    async _compactBeforeNextAssistantResponse(context) {
      return { ...context, messages: sessionManager.buildSessionProjection().messages };
    },
    async _checkCompaction() {
      return false;
    },
  };
  return session;
}

test("computeAsyncCompactionPolicy scales adaptively across context windows and stays below sync threshold", () => {
  assert.equal(computeAsyncCompactionPolicy(0), null);
  assert.equal(computeAsyncCompactionPolicy(-1000), null);

  const windows = [32_000, 64_000, 128_000, 200_000, 256_000, 400_000, 1_000_000];
  let previousTrigger = 0;
  for (const w of windows) {
    const policy = computeAsyncCompactionPolicy(w, { reserveTokens: 16384, keepRecentTokens: 20000 });
    assert.ok(policy, `expected policy for ${w}`);
    const syncThreshold = w - 16384;
    assert.ok(policy.triggerTokens > previousTrigger, `trigger should increase with window ${w}`);
    assert.ok(policy.triggerTokens < syncThreshold, `trigger ${policy.triggerTokens} must be < syncThreshold ${syncThreshold} for ${w}`);
    assert.ok(policy.keepRecentTokens > 0 && policy.keepRecentTokens < policy.triggerTokens);
    previousTrigger = policy.triggerTokens;
  }

  // Spot check representative windows with default settings
  const p128 = computeAsyncCompactionPolicy(128_000);
  assert.equal(p128.triggerTokens, Math.round(128_000 * 0.68));
  assert.equal(p128.keepRecentTokens, 20_000);

  const p200 = computeAsyncCompactionPolicy(200_000);
  assert.equal(p200.triggerTokens, Math.round(200_000 * 0.72));

  const p1m = computeAsyncCompactionPolicy(1_000_000);
  assert.equal(p1m.triggerTokens, Math.round(1_000_000 * 0.78));

  // Large custom reserveTokens clamps async trigger safely below sync threshold
  const custom = computeAsyncCompactionPolicy(128_000, { reserveTokens: 60_000, keepRecentTokens: 20_000 });
  assert.ok(custom.triggerTokens < 68_000);
});

test("async compaction runs in background while new messages arrive and splices them at the bottom", async () => {
  const session = createFakeSession({ contextWindow: 4000, reserveTokens: 500, keepRecentTokens: 200 });
  const events = [];
  let contextPublishes = 0;
  const gate = deferred();
  const compactCalls = [];

  for (let i = 1; i <= 4; i++) {
    session.sessionManager.appendMessage(makeMessage("user", `Old user task ${i}: ${"material ".repeat(45)}`, 0, 1000 + i * 2));
    session.sessionManager.appendMessage(makeMessage("assistant", `Old assistant reply ${i}: ${"response ".repeat(45)}`, 2700, 1000 + i * 2 + 1));
  }
  session._refreshFinalizedContext();
  session.setReportedTokens(2700); // > 62% of 4000 (2480)

  const controller = createAsyncCompactionController({
    session,
    compactionApi: {
      prepareCompaction,
      estimateMessagesTokens,
      estimateProjectedContextTokens,
      compact: async (preparation, _model, _apiKey, _headers, _custom, signal) => {
        compactCalls.push(preparation);
        await gate.promise;
        signal.throwIfAborted();
        return {
          summary: "## Background Summary\nRetained old tasks 1-3.",
          firstKeptEntryId: preparation.firstKeptEntryId,
          tokensBefore: preparation.tokensBefore,
          details: { readFiles: [], modifiedFiles: [] },
        };
      },
    },
    isEnabled: () => true,
    emit: event => events.push(event),
    publishContext: () => { contextPublishes++; },
  });

  // Trigger after turn_end
  controller.observeEvent({ type: "turn_end" });
  await new Promise(resolve => queueMicrotask(resolve));

  assert.equal(compactCalls.length, 1);
  assert.equal(controller.active, true);
  assert.equal(events.length, 1);
  assert.equal(events[0].type, "async_compaction");
  assert.equal(events[0].state, "running");

  // Simulate an active new turn arriving while background compaction is still running!
  session.isIdle = false;
  session.isStreaming = true;
  session.sessionManager.appendMessage(makeMessage("user", "NEW_USER_DURING_COMPACTION", 0, 2000));
  session.sessionManager.appendMessage(makeMessage("assistant", "NEW_ASSISTANT_DURING_COMPACTION", 2900, 2001));

  // Background summarization completes while session is streaming: must NOT commit mid-stream!
  gate.resolve();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(events.filter(e => e.type === "compaction_event").length, 0);
  assert.equal(controller.active, true);

  // Next safe boundary: _compactBeforeNextAssistantResponse commits BEFORE Pi runs sync compaction!
  const nextContext = await session._compactBeforeNextAssistantResponse({ messages: [] });
  assert.equal(controller.active, false);
  assert.equal(contextPublishes, 1);

  const completion = events.find(e => e.type === "compaction_event");
  assert.ok(completion, "expected persisted compaction_event receipt");
  assert.equal(completion.async, true);
  assert.equal(completion.state, "success");
  assert.equal(completion.mode, "auto");
  assert.match(completion.summary, /Background Summary/);

  // Verify bottom-spliced projection: summary first, then kept tail, then newly arrived messages at the bottom!
  const texts = nextContext.messages.map(m =>
    m.role === "compactionSummary"
      ? m.summary || ""
      : typeof m.content === "string"
        ? m.content
        : (m.content || []).map(b => b.text || "").join("")
  );
  assert.equal(nextContext.messages[0].role, "compactionSummary");
  assert.match(nextContext.messages[0].summary, /Background Summary/);
  assert.ok(texts.some(t => t.includes("NEW_USER_DURING_COMPACTION")), "new user message must be spliced at bottom");
  assert.ok(texts.some(t => t.includes("NEW_ASSISTANT_DURING_COMPACTION")), "new assistant message must be spliced at bottom");
  assert.equal(texts.at(-2), "NEW_USER_DURING_COMPACTION");
  assert.equal(texts.at(-1), "NEW_ASSISTANT_DURING_COMPACTION");

  controller.dispose();
});

test("a ready async summary preserves native recovery for the latest assistant response", async t => {
  for (const [stopReason, startsRecovery] of [["error", true], ["length", true], ["error", false], ["stop", false]]) {
    await t.test(`${stopReason}, native recovery: ${startsRecovery}`, async () => {
      const session = createFakeSession();
      for (let i = 0; i < 4; i++) {
        session.sessionManager.appendMessage(makeMessage("user", "material ".repeat(55)));
        session.sessionManager.appendMessage(makeMessage("assistant", "response ".repeat(55), 2700));
      }
      session.setReportedTokens(2700);
      session.isIdle = false;
      const events = [];
      const compactionEvents = () => events.filter(event => event.type === "compaction_event");
      session._checkCompaction = async message => {
        assert.equal(message.stopReason, stopReason);
        assert.equal(compactionEvents().length, stopReason === "stop" ? 1 : 0);
        if (startsRecovery) controller.observeEvent({ type: "compaction_start", reason: "overflow" });
        return startsRecovery;
      };
      const controller = createAsyncCompactionController({
        session,
        compactionApi: {
          prepareCompaction,
          estimateMessagesTokens,
          estimateProjectedContextTokens,
          compact: async preparation => ({
            summary: "Background summary",
            firstKeptEntryId: preparation.firstKeptEntryId,
            tokensBefore: preparation.tokensBefore,
          }),
        },
        isEnabled: () => true,
        emit: event => events.push(event),
      });
      try {
        assert.equal(controller.maybeTrigger(), true);
        await controller.inFlightPromise;
        const response = { ...makeMessage("assistant", "", 0), stopReason };
        session.sessionManager.appendMessage(response);
        assert.equal(await session._checkCompaction(response), startsRecovery);
        if (startsRecovery) {
          assert.equal(events.at(-1).state, "cancelled");
          assert.equal(compactionEvents().length, 0);
        } else {
          session.isIdle = true;
          controller.observeEvent({ type: "agent_settled" });
          await new Promise(resolve => queueMicrotask(resolve));
          assert.equal(compactionEvents().length, 1);
        }
        assert.equal(controller.active, false);
      } finally {
        controller.dispose();
      }
    });
  }
});

test("manual or sync compaction cancels in-flight async compaction without double-committing", async () => {
  const session = createFakeSession({ contextWindow: 4000, reserveTokens: 500, keepRecentTokens: 200 });
  const events = [];
  const gate = deferred();
  let aborted = false;

  for (let i = 1; i <= 4; i++) {
    session.sessionManager.appendMessage(makeMessage("user", `Task ${i} ${"abc ".repeat(60)}`, 0, 1000 + i * 2));
    session.sessionManager.appendMessage(makeMessage("assistant", `Reply ${i} ${"xyz ".repeat(60)}`, 2700, 1000 + i * 2 + 1));
  }
  session.setReportedTokens(2700);

  const controller = createAsyncCompactionController({
    session,
    compactionApi: {
      prepareCompaction,
      estimateMessagesTokens,
      estimateProjectedContextTokens,
      compact: async (_prep, _m, _k, _h, _c, signal) => {
        signal.addEventListener("abort", () => { aborted = true; });
        await gate.promise;
        signal.throwIfAborted();
        return { summary: "stale", firstKeptEntryId: _prep.firstKeptEntryId, tokensBefore: _prep.tokensBefore };
      },
    },
    isEnabled: () => true,
    emit: event => events.push(event),
  });

  assert.equal(controller.maybeTrigger(), true);
  assert.equal(controller.active, true);
  await new Promise(resolve => setTimeout(resolve, 10));

  // Manual compaction starts -> cancels async compaction immediately
  controller.observeEvent({ type: "compaction_start", reason: "manual" });
  assert.equal(aborted, true);
  assert.equal(controller.active, false);
  assert.equal(events.at(-1).type, "async_compaction");
  assert.equal(events.at(-1).state, "cancelled");

  gate.resolve();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(events.filter(e => e.type === "compaction_event").length, 0);
  controller.dispose();
});

test("failure emits failure cleanup and respects cooldown", async () => {
  const session = createFakeSession({ contextWindow: 4000, reserveTokens: 500, keepRecentTokens: 200 });
  const events = [];
  let clock = 100_000;
  let attempts = 0;

  for (let i = 1; i <= 4; i++) {
    session.sessionManager.appendMessage(makeMessage("user", `Task ${i} ${"abc ".repeat(60)}`, 0, 1000 + i * 2));
    session.sessionManager.appendMessage(makeMessage("assistant", `Reply ${i} ${"xyz ".repeat(60)}`, 2700, 1000 + i * 2 + 1));
  }
  session.setReportedTokens(2700);

  const controller = createAsyncCompactionController({
    session,
    compactionApi: {
      prepareCompaction,
      estimateMessagesTokens,
      estimateProjectedContextTokens,
      compact: async () => {
        attempts++;
        throw new Error("temporary network failure");
      },
    },
    isEnabled: () => true,
    emit: event => events.push(event),
    now: () => clock,
  });

  assert.equal(controller.maybeTrigger(), true);
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(attempts, 1);
  assert.equal(controller.active, false);
  assert.equal(events.at(-1).type, "async_compaction");
  assert.equal(events.at(-1).state, "failure");

  // Within 30s cooldown: should NOT retry
  clock += 5_000;
  assert.equal(controller.maybeTrigger(), false);
  assert.equal(attempts, 1);

  // After cooldown: can retry again
  clock += 35_000;
  assert.equal(controller.maybeTrigger(), true);
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(attempts, 2);

  controller.dispose();
});

async function pendingDesktop(tokens=2700) {
  const session=createFakeSession();
  session.isIdle=false;
  session.setReportedTokens(tokens);
  for(let i=0;i<4;i++){
    session.sessionManager.appendMessage(makeMessage('user','history '.repeat(80)));
    session.sessionManager.appendMessage(makeMessage('assistant','reply '.repeat(80),tokens));
  }
  const events=[];
  const policy={usage:u=>u,early:()=>false,warm:()=>true,canStage:()=>true,external:()=>false,
    committed(){},details:()=>({}),observe(){},idle(){},
    run:async({preparation:p})=>({summary:'checkpoint',firstKeptEntryId:p.firstKeptEntryId,tokensBefore:tokens})};
  const control=createAsyncCompactionController({session,isEnabled:()=>true,getPolicy:()=>policy,
    emit:e=>events.push(e),compactionApi:{prepareCompaction,estimateMessagesTokens,estimateProjectedContextTokens}});
  assert.ok(control.maybeTrigger());
  await control.inFlightPromise;
  return {control,session,count:()=>events.filter(e=>e.type==='compaction_event' && e.state==='success').length};
}

test('desktop defers all three tool boundaries until settlement',async()=>{
  const {session,control,count}=await pendingDesktop();
  await session._compactBeforeNextAssistantResponse({});
  control.beforePrepareRequest();
  await session._checkCompaction({stopReason:'toolUse'});
  assert.equal(count(),0);
  assert.ok(control.active);
  session.isIdle=true;
  control.observeEvent({type:'agent_settled'});
  await Promise.resolve();
  control.beforePrepareRequest();
  assert.equal(count(),1);
  control.dispose();
});

test('hard capacity takes priority with Pi or the usage fallback',async()=>{
  for(const native of [true,false]){
    const {session,control,count}=await pendingDesktop();
    await session._checkCompaction({stopReason:'toolUse'});
    assert.equal(count(),0);
    if(native) session._exceedsCompactionThreshold=(m,p)=>m===session.model && p.messages.length>0;
    else session.setReportedTokens(3501);
    control.beforePrepareRequest();
    assert.equal(count(),1);
    control.dispose();
  }
});

test('changing the summary model discards only speculative checkpoints',async()=>{
  for (const tokens of [2300,2700]) {
    const {control}=await pendingDesktop(tokens);
    control.discardStaged();
    assert.equal(control.active,tokens===2700);
    control.dispose();
  }
});

test('a model change discards a warm staged result below onset',async()=>{
  const {session,control,count}=await pendingDesktop(2300);
  session.model={...session.model,id:'second'};
  session.isIdle=true;
  control.beforePrepareRequest();
  assert.equal(control.active,false);
  assert.equal(count(),0);
  control.dispose();
});
