import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const release = join(root, "runtime/releases/coding-1.5.2");

async function fixture(t, { compaction = false, streamMaxRetries = 5, realClock = false } = {}) {
  const dir = mkdtempSync(join(tmpdir(), "umeko-retry-")), agentDir = join(dir, "agent");
  mkdirSync(agentDir);
  writeFileSync(join(agentDir, "settings.json"), JSON.stringify({
    compaction: { reserveTokens: 16384, keepRecentTokens: 100 },
  }));
  writeFileSync(join(dir, "fixture.txt"), "fixture");
  // Observe real Pi events without modifying the installed SDK. Also keep any
  // native subprocesses invisible on Windows, like the bridge process itself.
  const observer = join(dir, "observer.mjs");
  writeFileSync(observer, `
    import cp from 'node:child_process';
    import {syncBuiltinESMExports} from 'node:module';
    for (const name of ['spawn','spawnSync','execFile','execFileSync']) {
      const original = cp[name];
      cp[name] = function(file, args, options, ...rest) {
        if (Array.isArray(args)) return original.call(this, file, args, {...options, windowsHide:true}, ...rest);
        return original.call(this, file, {...args, windowsHide:true}, options, ...rest);
      };
    }
    syncBuiltinESMExports();
    const {AgentSession} = await import(${JSON.stringify(pathToFileURL(join(release, "node_modules/@earendil-works/pi-coding-agent/dist/core/agent-session.js")).href)});
    const emit = AgentSession.prototype._emit;
    AgentSession.prototype._emit = function(event) {
      if (['turn_start','message_start','message_end','tool_execution_start','tool_execution_end','agent_end',
           'auto_retry_start','auto_retry_end','summarization_retry_scheduled',
           'summarization_retry_attempt_start','summarization_retry_finished'].includes(event.type))
        process.stdout.write(JSON.stringify({type:'pi_event', event:event.type,
          role:event.message?.role, stopReason:event.message?.stopReason,
          attempt:event.attempt, success:event.success, retryAttempt:this.retryAttempt})+'\\n');
      return emit.call(this, event);
    };
  `);
  // Parallel unittest modules share this prepared release. Never truncate a
  // bridge file that another worker may be importing.
  assert.deepEqual(readFileSync(join(release, "bridge.mjs")), readFileSync(join(root, "runtime/bridge.mjs")),
    "Run prepare_runtime.py before testing a changed bridge");
  const replies = [], calls = [];
  const server = createServer(async (req, res) => {
    let raw = ""; for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw); calls.push({ summary: !body.tools?.length, body });
    const next = replies.shift();
    if (next?.input) {
      child.stdin.write(JSON.stringify(next.input) + "\n");
      if (next.input.type === "abort") return;
      await next.queued;
    }
    if (next?.delayMs) await new Promise(resolve => setTimeout(resolve, next.delayMs));
    if (!next || next.error) {
      if (next?.partialToolCall) {
        const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: "test-model" };
        const { id: callId = "write-big-1", name = "write", rawArgs = "" } = next.partialToolCall;
        res.writeHead(200, { "Content-Type": "text/event-stream" });
        res.write(`data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: { role: "assistant", tool_calls: [{ index: 0, id: callId, type: "function", function: { name, arguments: "" } }] }, finish_reason: null }] })}\n\n`);
        for (let offset = 0; offset < rawArgs.length; offset += 8192) {
          const piece = rawArgs.slice(offset, offset + 8192);
          res.write(`data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: { tool_calls: [{ index: 0, function: { arguments: piece } }] }, finish_reason: null }] })}\n\n`);
        }
        res.end(`data: ${JSON.stringify({ type: "error", error: { message: next.error } })}\n\n`);
        return;
      }
      if (next?.partialText) {
        const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: "test-model" };
        res.writeHead(200, { "Content-Type": "text/event-stream" });
        res.write(`data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: { role: "assistant", content: next.partialText }, finish_reason: null }] })}\n\n`);
        res.end(`data: ${JSON.stringify({ type: "error", error: { message: next.error } })}\n\n`);
        return;
      }
      res.writeHead(next?.status || 503, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: { message: next?.error || "Unexpected fixture request" } }));
      return;
    }
    if (next.lengthToolCall) {
      const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: "test-model" };
      const { id: callId = "write-len-1", name = "write", rawArgs = "" } = next.lengthToolCall;
      res.writeHead(200, { "Content-Type": "text/event-stream" });
      res.write(`data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: { role: "assistant", tool_calls: [{ index: 0, id: callId, type: "function", function: { name, arguments: rawArgs } }] }, finish_reason: null }] })}\n\n`);
      res.end(`data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: {}, finish_reason: "length" }], usage: { prompt_tokens: 1800, completion_tokens: 4096, total_tokens: 5896 } })}\n\ndata: [DONE]\n\n`);
      return;
    }
    const delta = next.writeTool ? { role: "assistant", tool_calls: [{ index: 0, id: next.writeTool.id || "write-small-1",
      type: "function", function: { name: "write", arguments: JSON.stringify({ path: join(dir, next.writeTool.path), content: next.writeTool.content }) } }] }
      : next.tool ? { role: "assistant", tool_calls: [{ index: 0, id: next.tool,
      type: "function", function: { name: "read", arguments: JSON.stringify({ path: join(dir, "fixture.txt") }) } }] }
      : { role: "assistant", content: next.content ?? "fixture success", reasoning_content: next.thinking };
    const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: "test-model" };
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.end(`data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta, finish_reason: null }] })}\n\n` +
      `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: {}, finish_reason: next.finish ?? ((next.tool || next.writeTool) ? "tool_calls" : "stop") }],
        usage: { prompt_tokens: 1800, completion_tokens: 5, total_tokens: 1805 } })}\n\ndata: [DONE]\n\n`);
  });
  server.listen(0, "127.0.0.1"); await once(server, "listening");
  const child = spawn(process.execPath, ["--import", pathToFileURL(observer).href,
    ...(realClock ? [] : ["--import", new URL("./retry-clock.mjs", import.meta.url).href]), join(release, "bridge.mjs")], {
    cwd: dir, stdio: ["pipe", "pipe", "pipe"], windowsHide: true,
    env: { ...process.env, QT_QPA_PLATFORM: "offscreen", QT_QUICK_BACKEND: "software" },
  });
  let stderr = "";
  child.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-1500); });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const command = async (payload, responses = [], onEvent) => {
    replies.push(...responses);
    child.stdin.write(JSON.stringify(payload) + "\n");
    const events = [];
    for (;;) {
      const next = await lines.next();
      assert.ok(!next.done, "Bridge exited: " + stderr);
      const event = JSON.parse(next.value); events.push(event);
      onEvent?.(event, input => child.stdin.write(JSON.stringify(input) + "\n"));
      if (event.type === "done") break;
    }
    assert.deepEqual(events.filter(e => e.type === "error"), []);
    assert.equal(replies.length, 0, "Pi consumed the expected request sequence");
    return events;
  };
  t.after(async () => {
    if (child.exitCode === null) {
      child.stdin.write('{"type":"shutdown"}\n'); await once(child, "exit");
    }
    server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
    rmSync(dir, { recursive: true, force: true });
  });
  await command({ type: "inspect", gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir, sessionDir: join(dir, "sessions"),
    model: "test-model", models: [{ id: "test-model", contextWindow: 128000, streamMaxRetries }],
    agent: { autoCompaction: false, safeMode: !compaction } });
  return { command, calls, dir };
}

const stopFixture = t => fixture(t, { realClock: true });

test("empty stop after read continues once, including whitespace and thinking alone", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  for (const [id, reply] of [["empty", { content: "" }], ["spaces", { content: " \n " }],
    ["thinking", { content: "", thinking: "Reviewing the file" }]]) {
    const start = f.calls.length;
    const events = await f.command({ type: "prompt", text: "Read the file: " + id },
      [{ tool: id }, reply, { content: "Read successfully" }]);
    assert.equal(f.calls.length - start, 3);
    const result = f.calls[start + 1].body.messages.at(-1);
    assert.equal(result.role, "tool");
    assert.equal(result.tool_call_id, id);
    assert.match(JSON.stringify(result.content), /fixture/);
    assert.match(JSON.stringify(f.calls[start + 2].body.messages.at(-1)), /Continue the original task from the tool result/);
    assert.ok(events.some(e => e.type === "pi_event" && e.role === "toolResult" && e.event === "message_end"));
    assert.ok(events.some(e => e.type === "message" && e.role === "assistant" && e.text === "Read successfully"));
    if (reply.thinking) assert.ok(events.some(e => e.thinking === reply.thinking));
  }
});

test("empty stop budget survives a second empty stop and resets only for new input", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  const empty = { content: "" };
  await f.command({ type: "prompt", text: "Read twice" }, [{ tool: "first" }, empty, empty]);
  assert.equal(f.calls.length, 3);
  await f.command({ type: "prompt", text: "Plain chat" }, [empty]);
  assert.equal(f.calls.length, 4);
  await f.command({ type: "prompt", text: "Read again" }, [{ tool: "second" }, empty, {}]);
  assert.equal(f.calls.length, 7);
  await f.command({ type: "prompt", text: "Visible reply" }, [{ tool: "third" }, { content: " Done " }]);
  assert.equal(f.calls.length, 9);
});

test("empty stop and length have independent budgets within one prompt", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  const empty = { content: "" };
  await f.command({ type: "prompt", text: "Read and continue" }, [
    { tool: "read-limit" }, empty, { content: "Partial", finish: "length" }, empty,
  ]);
  assert.equal(f.calls.length, 4);
  assert.match(JSON.stringify(f.calls[3].body.messages.at(-1)), /stopReason=length/);
});

test("empty stop recovery leaves errors and in-flight cancellation alone", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  for (const [reason, reply] of [["error", { status: 400, error: "Invalid request" }],
    ["aborted", { input: { type: "abort" } }]]) {
    const start = f.calls.length;
    const events = await f.command({ type: "prompt", text: "Read before " + reason }, [{ tool: reason }, reply]);
    assert.equal(f.calls.length - start, 2);
    assert.ok(events.some(e => e.type === "pi_event" && e.event === "message_end" && e.stopReason === reason));
  }
});

test("empty stop yields to queued user input after read", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  for (const type of ["native-steer", "follow-up"]) {
    const start = f.calls.length;
    const { promise, resolve } = Promise.withResolvers();
    const input = { type, text: "New instruction " + type, messageId: type };
    await f.command({ type: "prompt", text: "Read before " + type },
      [{ tool: type }, { content: "", input, queued: promise }, {}], event => {
        if (event.type === "queue" && event.items.some(item => item.id === type)) resolve();
      });
    assert.equal(f.calls.length - start, 3);
    const messages = f.calls[start + 2].body.messages;
    assert.ok(JSON.stringify(messages.at(-1)).includes(input.text));
    assert.doesNotMatch(JSON.stringify(messages), /Continue the original task from the tool result/);
  }
});

const failure = { error: "Network error: stream interrupted" };
const timeout = { error: "[Umeko:gateway_timeout] Network error: the read operation timed out [Umeko:12345678-1234-1234-1234-123456789123]",
  partialText: "Interrupted draft" };
const continuationWaits = events => events.filter(e => e.type === "network_retry" && e.continuation).map(e => e.delayMs);
const assistantErrors = events => events.filter(e => e.type === "message" && e.role === "assistant" && e.error);
const attempts = events => events.filter(e => e.type === "pi_event" && e.event === "auto_retry_start").map(e => e.attempt);

function recovered(events) {
  let active = false, awaitingStart = false, sawRecovery = false;
  for (const e of events) {
    if (e.type === "network_retry") { active = e.active; if (active && e.waiting) awaitingStart = true; }
    if (e.type === "assistant_start" && awaitingStart) {
      assert.equal(e.retry, true, "Recovered draft still replaces the failed assistant draft");
      assert.equal(active, false, "New attempt replaces the retry indicator, like Pi's interactive UI");
      awaitingStart = false; sawRecovery = true;
    }
    if (e.type === "delta") assert.equal(active, false, "Successful streaming must not show Reconnecting");
  }
  assert.ok(sawRecovery);
  assert.equal(active, false);
  assert.equal(events.findLast(e => e.type === "pi_event" && e.event === "agent_end").retryAttempt, 0);
}

test("N transient failures then success hides retry before streaming; exhausted retries retain the final error", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const events = await f.command({ type: "prompt", text: "fixture" }, [failure, failure, {}]);
  assert.deepEqual(attempts(events), [1, 2]);
  recovered(events);
  const final = await f.command({ type: "prompt", text: "exhausted" }, Array(6).fill(failure));
  assert.deepEqual(attempts(final), [1, 2, 3, 4, 5]);
  assert.equal(final.filter(e => e.type === "message" && e.role === "assistant" && e.error).length, 1);
  assert.equal(final.find(e => e.type === "pi_event" && e.event === "auto_retry_end").success, false);
  assert.equal(final.findLast(e => e.type === "network_retry").active, false);
});

test("reconnecting status stays visible while retry HTTP request is in flight", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const events = await f.command({ type: "prompt", text: "slow reconnect" }, [failure, { delayMs: 80 }]);
  assert.deepEqual(attempts(events), [1]);
  const reconnecting = events.findIndex(e => e.type === "network_retry" && e.active === true && e.waiting === false);
  const cleared = events.findIndex((e, i) => i > reconnecting && e.type === "network_retry" && e.active === false);
  const started = events.findLastIndex(e => e.type === "assistant_start");
  assert.ok(reconnecting >= 0, "Expected in-flight reconnecting state");
  assert.ok(cleared > reconnecting && cleared < started, "Reconnecting should clear right before assistant_start");
  recovered(events);
});

test("one session, three turns: each interruption starts at one and each stream hides retry", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  for (let turn = 0; turn < 3; turn++) {
    const events = await f.command({ type: "prompt", text: `turn ${turn}` }, [failure, {}]);
    assert.deepEqual(attempts(events), [1]); recovered(events);
  }
});

test("several tool calls: a mid-turn interruption hides retry and resets before the next interruption", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const events = await f.command({ type: "prompt", text: "tool sequence" }, [
    { tool: "read-1" }, { tool: "read-2" }, failure, { tool: "read-3" }, failure, {},
  ]);
  assert.deepEqual(attempts(events), [1, 1]);
  const toolEnds = events.filter(e => e.type === "pi_event" && e.event === "tool_execution_end");
  assert.equal(toolEnds.length, 3);
  assert.ok(events.indexOf(toolEnds[1]) < events.findIndex(e => e.type === "network_retry"));
  recovered(events);
});

test("compaction retries replace the retry indicator at attempt start and restart their count", { timeout: 60000 }, async t => {
  const f = await fixture(t, { compaction: true });
  for (let round = 0; round < 2; round++) {
    await f.command({ type: "prompt", text: "older history ".repeat(1000) }, [{}]);
    await f.command({ type: "prompt", text: "recent history ".repeat(80) }, [{}]);
    const events = await f.command({ type: "compact" }, [failure, {}]);
    assert.deepEqual(events.filter(e => e.type === "pi_event" && e.event === "summarization_retry_scheduled").map(e => e.attempt), [1]);
    const start = events.findIndex(e => e.type === "pi_event" && e.event === "summarization_retry_attempt_start");
    const finished = events.findIndex(e => e.type === "pi_event" && e.event === "summarization_retry_finished");
    assert.ok(start >= 0 && finished > start);
    const between = events.slice(start + 1, finished);
    assert.ok(between.some(e => e.type === "network_retry" && e.active === false), "Pi restores its compaction indicator when the attempt starts");
    assert.equal(events.findLast(e => e.type === "compaction_event").state, "success");
  }
  assert.equal(f.calls.filter(c => c.summary).length, 4);
});

test("provider streamMaxRetries caps retries and staged-continue preserves partial reply without re-running confirmed tools", { timeout: 60000 }, async t => {
  const f = await fixture(t, { streamMaxRetries: 2 });
  const partialFailure = { error: "Network error: stream interrupted", partialText: "Partial stage draft..." };
  // Step 1 succeeds with a confirmed read tool; Step 2 fails with partial output and exhausts streamMaxRetries=2 (3 attempts total).
  const failed = await f.command({ type: "prompt", text: "staged task" }, [
    { tool: "read-confirmed" },
    partialFailure,
    partialFailure,
    partialFailure,
  ]);
  assert.deepEqual(attempts(failed), [1, 2]);
  const toolEnds = failed.filter(e => e.type === "pi_event" && e.event === "tool_execution_end");
  assert.equal(toolEnds.length, 1);
  const failedState = failed.findLast(e => e.type === "state");
  assert.ok(failedState.messages.some(m => m.role === "assistant" && m.error && m.text.includes("Partial stage draft...")));

  // Trigger staged-continue in the same conversation.
  const continued = await f.command({ type: "staged-continue" }, [{ content: "Stage 2 completed cleanly." }]);
  assert.equal(continued.filter(e => e.type === "pi_event" && e.event === "tool_execution_end").length, 0);
  const continuationCall = f.calls[f.calls.length - 1].body;
  const serialized = JSON.stringify(continuationCall.messages);
  assert.match(serialized, /Partial output preserved as incomplete/);
  assert.match(serialized, /DO NOT re-execute.*read\(/);
  assert.match(serialized, /Partial stage draft/);
  const finalState = continued.findLast(e => e.type === "state");
  assert.ok(finalState.messages.some(m => m.role === "assistant" && m.error && m.text.includes("Partial stage draft...")));
  assert.ok(finalState.messages.some(m => m.role === "assistant" && !m.error && m.text.includes("Stage 2 completed cleanly.")));
});

test("gateway timeout sends continue at 5s, 10s and 30s without replaying completed tools", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const events = await f.command({ type: "prompt", text: "finish this task" }, [
    { tool: "completed-tool" }, timeout, failure, timeout, { content: "Completed after resume" },
  ]);
  assert.deepEqual(continuationWaits(events), [5000, 10000, 30000]);
  assert.deepEqual(attempts(events), []);
  assert.deepEqual(assistantErrors(events), []);
  const tags = events.filter(e => e.type === "gateway_continuation");
  assert.equal(tags.length, 3);
  assert.ok(tags.every(e => e.targetId && !Object.hasOwn(e, "diagnosticId")));
  assert.equal(events.filter(e => e.type === "pi_event" && e.event === "tool_execution_end").length, 1);
  for (const { body } of f.calls.slice(-3)) {
    assert.equal(body._umeko_gateway_continuation, true);
    const last = body.messages.at(-1);
    assert.equal(last.role, "user");
    assert.match(JSON.stringify(last.content), /continue/);
    assert.ok(body.messages.some(message => message.role === "tool"));
  }
  assert.ok(events.findLast(e => e.type === "state").messages.some(m => m.text === "Completed after resume"));
});

test("gateway timeout reports only the third failed continuation and gives the next prompt a fresh budget", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const events = await f.command({ type: "prompt", text: "initial task" }, [timeout, timeout, timeout, timeout]);
  assert.deepEqual(continuationWaits(events), [5000, 10000, 30000]);
  assert.deepEqual(attempts(events), []);
  const errors = assistantErrors(events);
  assert.equal(errors.length, 1);
  assert.match(errors[0].error, /The read operation timed out/i);
  assert.doesNotMatch(errors[0].error, /gateway_timeout/);
  const next = await f.command({ type: "prompt", text: "next task" }, [timeout, { content: "Resumed" }]);
  assert.deepEqual(continuationWaits(next), [5000]);
  assert.deepEqual(assistantErrors(next), []);
});

test("stopping during a gateway continuation delay prevents the next request", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const events = await f.command({ type: "prompt", text: "cancel this" }, [timeout], (event, send) => {
    if (event.type === "network_retry" && event.continuation) send({ type: "abort" });
  });
  assert.equal(f.calls.length, 1);
  assert.deepEqual(assistantErrors(events), []);
  assert.ok(!events.some(event => event.type === "gateway_continuation"));
});

test("72 KiB write cut off mid-stream turns into a write tool error and lets the agent switch to chunked writes", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const hugePartial = `{"path":"big.html","content":"${"x".repeat(72 * 1024)}`;
  const events = await f.command({ type: "prompt", text: "generate big.html" }, [
    {
      partialToolCall: { id: "write-72k", name: "write", rawArgs: hugePartial },
      error: "Network error: stream interrupted. 接收模型输出时未收到正常结束标记即断流，请稍后重试",
    },
    { writeTool: { id: "write-chunk-1", path: "big.html", content: "<html>chunked</html>" } },
    { content: "已改为分段写入 big.html。" },
  ]);
  assert.deepEqual(attempts(events), [], "Must not blindly auto-retry the same oversized write");
  assert.deepEqual(assistantErrors(events), [], "Task must not stop with a fatal assistant error");
  assert.deepEqual(continuationWaits(events), [], "Large-write recovery continues immediately without gateway backoff");
  const failedTool = events.find(e => e.type === "tool" && e.name === "write" && e.state === "error");
  assert.ok(failedTool, "Expected visible write error tool event");
  assert.equal(failedTool.args?.path, "big.html");
  assert.match(failedTool.result, /单次 write 写入内容过长.*big\.html.*72 KiB.*未写入/);
  const recoveryCall = f.calls[1].body;
  const serialized = JSON.stringify(recoveryCall.messages);
  assert.match(serialized, /Tool Error: write\(big\.html\) failed — single write too large/);
  assert.match(serialized, /Do NOT retry writing the entire file in a single write call/);
  assert.equal(readFileSync(join(f.dir, "big.html"), "utf8"), "<html>chunked</html>");
  const state = events.findLast(e => e.type === "state");
  assert.ok(state.messages.some(m => (m.tools || []).some(tool => tool.name === "write" && tool.state === "error" && /72 KiB/.test(tool.result))));
  assert.ok(state.messages.some(m => m.text === "已改为分段写入 big.html。"));
});

test("large-write gateway recovery is bounded at 3 attempts and does not mask quota errors or small writes", { timeout: 60000 }, async t => {
  const f = await fixture(t, { streamMaxRetries: 1 });
  const hugePartial = `{"path":"loop.txt","content":"${"a".repeat(24 * 1024)}`;
  const cutoff = { partialToolCall: { id: "w-loop", name: "write", rawArgs: hugePartial }, error: "Stream ended without finish_reason" };
  const exhausted = await f.command({ type: "prompt", text: "looping write" }, [cutoff, cutoff, cutoff, cutoff]);
  assert.equal(exhausted.filter(e => e.type === "tool" && e.name === "write" && e.state === "error").length, 3);
  assert.equal(assistantErrors(exhausted).length, 1);

  const quota = await f.command({ type: "prompt", text: "quota write" }, [{
    partialToolCall: { id: "w-quota", name: "write", rawArgs: hugePartial },
    error: "[Umeko:model_quota] insufficient_quota",
  }]);
  assert.equal(quota.filter(e => e.type === "tool" && e.name === "write" && e.state === "error").length, 0);
  assert.equal(assistantErrors(quota).length, 1);

  const tinyPartial = `{"path":"tiny.txt","content":"hello"}`;
  const smallRetry = await f.command({ type: "prompt", text: "small write" }, [
    { partialToolCall: { id: "w-small", name: "write", rawArgs: tinyPartial }, error: "Network error: stream interrupted" },
    { content: "Retried small write normally" },
  ]);
  assert.deepEqual(attempts(smallRetry), [1], "Small write (<8 KiB) keeps normal transient retry");
  assert.equal(smallRetry.filter(e => e.type === "tool" && e.name === "write" && e.state === "error").length, 0);
});

test("output token limit mid-write guides the agent to switch to chunked writes", { timeout: 60000 }, async t => {
  const f = await fixture(t);
  const truncated = `{"path":"report.md","content":"${"b".repeat(20 * 1024)}`;
  const events = await f.command({ type: "prompt", text: "write report.md" }, [
    { lengthToolCall: { id: "write-len", name: "write", rawArgs: truncated } },
    { writeTool: { id: "write-part-1", path: "report.md", content: "# Part 1\n" } },
    { content: "分段写入完成。" },
  ]);
  assert.deepEqual(assistantErrors(events), []);
  const secondCall = JSON.stringify(f.calls[1].body.messages);
  assert.match(secondCall, /Tool Error: write\(report\.md\) failed — single write too large/);
  assert.match(secondCall, /stopReason=length/);
  assert.match(secondCall, /Switch to an incremental writing strategy/);
  assert.equal(readFileSync(join(f.dir, "report.md"), "utf8"), "# Part 1\n");
});
