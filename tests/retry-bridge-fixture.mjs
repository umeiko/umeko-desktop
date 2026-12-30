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

export async function fixture(t, { compaction = false, streamMaxRetries = 5, realClock = false, observeSession } = {}) {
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
    ${observeSession ? `(${observeSession})(AgentSession.prototype);` : ""}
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
      res.writeHead(next ? next.status || 503 : 400, { "Content-Type": "application/json" });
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
