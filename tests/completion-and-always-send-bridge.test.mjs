import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const release = join(root, "runtime/releases/coding-1.5.2");
const CHILD_HINT = "notify_parent";

const chunk = (delta, finish = null) => `data: ${JSON.stringify({
  id: "fixture", object: "chat.completion.chunk", created: 1, model: "test-model",
  choices: [{ index: 0, delta, finish_reason: finish }],
})}\n\n`;
const toolCall = (id, name, args) => chunk({
  tool_calls: [{ index: 0, id, type: "function", function: { name, arguments: JSON.stringify(args) } }],
}) + chunk({}, "tool_calls") + "data: [DONE]\n\n";

async function startBridge(t, dir, server, { env = {}, onStop = () => {} } = {}) {
  assert.deepEqual(readFileSync(join(release, "bridge.mjs")), readFileSync(join(root, "runtime/bridge.mjs")),
    "Run prepare_runtime.py before testing a changed bridge");
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const bridge = spawn(process.execPath, [join(release, "bridge.mjs")], {
    cwd: dir,
    env: { ...process.env, ...env },
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });
  let stderr = "", pending;
  bridge.stderr.on("data", data => { stderr = (stderr + data).slice(-2000); });
  const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
  const events = [];
  const send = payload => bridge.stdin.write(JSON.stringify(payload) + "\n");
  const until = async (predicate, label, timeoutMs = 20000) => {
    const deadline = Date.now() + timeoutMs;
    for (;;) {
      const found = events.find(predicate);
      if (found) return found;
      pending ||= lines.next();
      let timer;
      const next = await Promise.race([
        pending,
        new Promise(resolve => { timer = setTimeout(resolve, Math.max(0, deadline - Date.now())); }),
      ]);
      clearTimeout(timer);
      assert.ok(next, `Timed out waiting for ${label}: ${JSON.stringify(events.slice(-6))} ${stderr}`);
      pending = undefined;
      assert.ok(!next.done, "Bridge exited: " + stderr);
      if (next.value.startsWith("{")) {
        const evt = JSON.parse(next.value);
        events.push(evt);
        if (evt.type === "loop_review") send({ type: "loop_review_response", id: evt.id });
      }
    }
  };
  t.after(async () => {
    onStop();
    if (bridge.exitCode === null) {
      send({ type: "shutdown" });
      await Promise.race([once(bridge, "exit"), new Promise(r => setTimeout(r, 3000))]);
      if (bridge.exitCode === null) bridge.kill();
    }
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    rmSync(dir, { recursive: true, force: true, maxRetries: 20, retryDelay: 50 });
  });
  return { send, until, events };
}

test("post-turn completion skips slow /mcp and full session-dir rescan, while inspect bounds hanging /mcp", { timeout: 90000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-558-mcp-"));
  const agentDir = join(dir, "agent");
  const sessionDir = join(dir, "sessions");
  mkdirSync(agentDir, { recursive: true });
  mkdirSync(sessionDir, { recursive: true });

  // Place an unrelated historical session file in sessionDir to verify prompt skips listAll rescan.
  const otherSession = join(sessionDir, "other-history.jsonl");
  writeFileSync(otherSession,
    JSON.stringify({ type: "session", version: 3, id: "other-hist-id", timestamp: "2026-01-01T00:00:00.000Z", cwd: dir }) + "\n" +
    JSON.stringify({ type: "message", id: "m1", timestamp: "2026-01-01T00:00:01.000Z", message: { role: "user", content: "old chat" } }) + "\n",
    "utf8");

  // Configure an MCP server that accepts stdio and never replies to JSON-RPC (simulating a hung server).
  const hungMcp = join(dir, "hung-mcp.mjs");
  writeFileSync(hungMcp, `setInterval(() => {}, 60000);\n`, "utf8");
  writeFileSync(join(agentDir, "mcp.json"), JSON.stringify({
    mcpServers: { stalled: { command: process.execPath, args: [hungMcp], exposure: "direct", timeout: 60 } },
  }), "utf8");

  const server = createServer(async (req, res) => {
    for await (const _chunk of req) {}
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(chunk({ role: "assistant" }));
    res.end(chunk({ content: "fast reply" }) + chunk({}, "stop") + "data: [DONE]\n\n");
  });

  const { send, until, events } = await startBridge(t, dir, server, {
    env: { UMEKO_MCP_STATUS_TIMEOUT_MS: "250" },
  });

  // 1. Cold prompt must complete fast without hanging on the stalled MCP server or scanning other-hist-id.
  const tPrompt = Date.now();
  send({
    type: "prompt", text: "hello", gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir, sessionDir,
    model: "test-model", models: [{ id: "test-model", contextWindow: 128000 }],
    agent: { safeMode: false },
  });
  const done1 = await until(e => e.type === "done" && e.action === "prompt", "prompt done");
  assert.ok(Date.now() - tPrompt < 15000, "prompt should not hang on stalled MCP server");
  const state1 = events.findLast(e => e.type === "state");
  assert.ok(state1, "state emitted before done");
  assert.equal(state1.sessions.some(s => s.id === "other-hist-id"), false,
    "post-turn prompt state should not run full sessionDir listAll rescan");
  assert.equal(events.filter(e => e.type === "error").length, 0);

  // 2. Explicit inspect SHOULD scan sessionDir AND bound hanging /mcp within timeout without error.
  const afterPrompt = events.indexOf(done1);
  send({ type: "inspect" });
  const done2 = await until((e, i) => i > afterPrompt && e.type === "done" && e.action === "inspect", "inspect done");
  assert.equal(done2.action, "inspect");
  const state2 = events.slice(afterPrompt + 1).find(e => e.type === "state");
  assert.ok(state2.sessions.some(s => s.id === "other-hist-id"), "inspect still rescans sessionDir");
  assert.equal(events.slice(afterPrompt + 1).filter(e => e.type === "error").length, 0);
});

test("follow-up/native-steer arriving right after done (!executing) promotes into a fresh prompt cleanly", { timeout: 90000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-558-promote-"));
  const agentDir = join(dir, "agent");
  mkdirSync(agentDir, { recursive: true });
  const seenPrompts = [];
  const server = createServer(async (req, res) => {
    let raw = "";
    for await (const data of req) raw += data;
    const body = JSON.parse(raw);
    const lastUser = [...body.messages].reverse().find(m => m.role === "user");
    seenPrompts.push(JSON.stringify(lastUser?.content ?? ""));
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(chunk({ role: "assistant" }));
    res.end(chunk({ content: "ack-" + seenPrompts.length }) + chunk({}, "stop") + "data: [DONE]\n\n");
  });

  const { send, until, events } = await startBridge(t, dir, server);
  send({
    type: "prompt", text: "first turn", gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir, sessionDir: join(dir, "sessions"),
    model: "test-model", models: [{ id: "test-model", contextWindow: 128000 }], agent: { safeMode: true },
  });
  const done1 = await until(e => e.type === "done" && e.action === "prompt", "first turn done");
  const afterDone1 = events.indexOf(done1);

  // Now executing === false! Simulate Python sending follow-up before it drained done1 from the spool.
  send({ type: "follow-up", text: "race-followup-msg", images: [], model: "test-model", reasoningEffort: "off", messageId: "race-1" });
  const agentRun = await until((e, i) => i > afterDone1 && e.type === "agent_run", "promoted agent_run");
  const done2 = await until((e, i) => i > afterDone1 && e.type === "done" && e.action === "prompt", "promoted done");
  assert.ok(events.indexOf(agentRun) < events.indexOf(done2));
  assert.ok(events.slice(afterDone1 + 1).some(e => e.type === "user_start" && e.text === "race-followup-msg"));
  assert.deepEqual(events.slice(afterDone1 + 1).filter(e => e.type === "queue_rejected" || e.type === "error"), []);
  assert.ok(seenPrompts.at(-1).includes("race-followup-msg"));
});

test("prompt crossing adopted agent_run emits prompt_queued so desktop reconciles optimistic bubbles", { timeout: 90000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-558-cross-"));
  const agentDir = join(dir, "agent");
  mkdirSync(agentDir, { recursive: true });
  let releaseChild, releaseReport, reportStreaming;
  const childGate = new Promise(r => { releaseChild = r; });
  const reportGate = new Promise(r => { releaseReport = r; });
  const reportStarted = new Promise(r => { reportStreaming = r; });
  let parentCalls = 0;
  const server = createServer(async (req, res) => {
    let raw = "";
    for await (const data of req) raw += data;
    const body = JSON.parse(raw);
    const system = body.messages.filter(m => ["system", "developer"].includes(m.role)).map(m => String(m.content || "")).join("\n");
    const isChild = system.includes(CHILD_HINT);
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(chunk({ role: "assistant" }));
    if (isChild) {
      await childGate;
      res.end(chunk({ content: "bg done" }) + chunk({}, "stop") + "data: [DONE]\n\n");
      return;
    }
    parentCalls += 1;
    if (parentCalls === 1) {
      res.end(toolCall("sub-1", "subagent", { prompt: "bg work", description: "bg", subagent_type: "general-purpose", run_in_background: true }));
    } else if (parentCalls === 3) {
      res.write(chunk({ content: "processing report" }));
      reportStreaming();
      await reportGate;
      if (!res.destroyed) res.end(chunk({}, "stop") + "data: [DONE]\n\n");
    } else {
      res.end(chunk({ content: "parent-" + parentCalls }) + chunk({}, "stop") + "data: [DONE]\n\n");
    }
  });

  const { send, until, events } = await startBridge(t, dir, server, {
    onStop: () => { releaseChild(); releaseReport(); },
  });
  send({
    type: "prompt", text: "spawn bg", gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir, sessionDir: join(dir, "sessions"),
    model: "test-model", models: [{ id: "test-model", contextWindow: 128000 }], agent: { safeMode: true },
  });
  await until(e => e.type === "done" && e.action === "prompt", "turn 1 done");
  const afterTurn1 = events.length;
  releaseChild();
  await reportStarted;
  await until((e, i) => i >= afterTurn1 && e.type === "agent_run", "adopted agent_run");

  // Send a desktop prompt that crossed agent_run.
  send({ type: "prompt", text: "crossed prompt text", messageId: "cross-1" });
  const pq = await until((e, i) => i >= afterTurn1 && e.type === "prompt_queued", "prompt_queued");
  assert.equal(pq.text, "crossed prompt text");
  assert.equal(pq.messageId, "cross-1");
  releaseReport();
  await until((e, i) => i >= afterTurn1 && e.type === "done" && e.action === "agent-run", "agent-run done");
  assert.deepEqual(events.slice(afterTurn1).filter(e => e.type === "error"), []);
});

test("sendNow (steer) detaches a running foreground subagent to background instead of killing it", { timeout: 90000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-558-detach-"));
  const agentDir = join(dir, "agent");
  mkdirSync(agentDir, { recursive: true });
  let releaseChild, childStartedResolve;
  const childGate = new Promise(r => { releaseChild = r; });
  const childStarted = new Promise(r => { childStartedResolve = r; });
  const parents = [];
  let childCalls = 0;
  const server = createServer(async (req, res) => {
    let raw = "";
    for await (const data of req) raw += data;
    const body = JSON.parse(raw);
    const system = body.messages.filter(m => ["system", "developer"].includes(m.role)).map(m => String(m.content || "")).join("\n");
    const isChild = system.includes(CHILD_HINT);
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(chunk({ role: "assistant" }));
    if (isChild) {
      childCalls += 1;
      if (childCalls === 1) {
        childStartedResolve();
        await childGate;
        res.end(toolCall("child-write", "write", { path: "detached-child-finished.txt", content: "alive-after-steer" }));
      } else {
        res.end(chunk({ content: "detached child done" }) + chunk({}, "stop") + "data: [DONE]\n\n");
      }
      return;
    }
    parents.push(body.messages);
    if (parents.length === 1) {
      res.end(toolCall("fg-sub", "subagent", {
        prompt: "slow foreground work", description: "Foreground worker",
        subagent_type: "general-purpose", run_in_background: false,
      }));
    } else {
      res.end(chunk({ content: "handled interrupting user message" }) + chunk({}, "stop") + "data: [DONE]\n\n");
    }
  });

  const { send, until, events } = await startBridge(t, dir, server, {
    onStop: () => releaseChild(),
  });
  send({
    type: "prompt", text: "run foreground subagent", gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir, sessionDir: join(dir, "sessions"),
    model: "test-model", models: [{ id: "test-model", contextWindow: 128000 }], agent: { safeMode: true },
  });

  await childStarted;
  // Interrupt main turn with sendNow (steer) while foreground subagent is actively running!
  send({ type: "steer", text: "handle this immediately", images: [], model: "test-model", reasoningEffort: "off", messageId: "interrupt-1" });

  // Main turn MUST respond to the user immediately WITHOUT waiting for childGate!
  const mainDone = await until(e => e.type === "done" && e.action === "prompt", "main turn done after steer");
  assert.equal(mainDone.action, "prompt");
  assert.ok(parents.at(-1).some(m => m.role === "user" && JSON.stringify(m.content).includes("handle this immediately")),
    "Interrupting user message reached the model immediately");
  // Tool result recorded for the detached foreground subagent must include Agent ID and background continuation.
  const detachTool = parents.at(-1).find(m => m.role === "tool" && JSON.stringify(m.content).includes("continues independently in the background"));
  assert.ok(detachTool, "Detached foreground subagent tool result should explain background continuation");
  assert.match(JSON.stringify(detachTool.content), /Agent ID:\s*\S+/, "Detached foreground subagent tool result should include Agent ID");

  // Child must still be alive (NOT aborted/killed) — release it now and verify it completes its write
  // AND delivers a completion notification back to the parent!
  assert.equal(existsSync(join(dir, "detached-child-finished.txt")), false);
  const afterMainDone = events.indexOf(mainDone);
  releaseChild();
  const deadline = Date.now() + 20000;
  while (!existsSync(join(dir, "detached-child-finished.txt")) && Date.now() < deadline) {
    await new Promise(r => setTimeout(r, 50));
  }
  assert.equal(existsSync(join(dir, "detached-child-finished.txt")), true, "Detached foreground subagent must finish independently in background");
  assert.equal(readFileSync(join(dir, "detached-child-finished.txt"), "utf8"), "alive-after-steer");
  await until(e => e.type === "tool" && e.subagent?.status === "completed", "detached subagent completed status");
  // Detached foreground child completion must wake the parent with a <task-notification>.
  await until((e, i) => i > afterMainDone && e.type === "agent_run", "parent woken by detached child completion");
  await until((e, i) => i > afterMainDone && e.type === "done" && e.action === "agent-run", "parent handled detached child notification");
  assert.ok(
    parents.at(-1).some(m => JSON.stringify(m.content).includes("<task-notification>") && JSON.stringify(m.content).includes("detached child done")),
    "Parent must receive <task-notification> when detached foreground subagent finishes"
  );
});

test("late /mcp notification after timeout stays scoped to AsyncLocalStorage and never leaks as a toast", { timeout: 60000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-558-mcp-als-"));
  const agentDir = join(dir, "agent");
  const sessionDir = join(dir, "sessions");
  mkdirSync(join(agentDir, "extensions"), { recursive: true });
  mkdirSync(sessionDir, { recursive: true });
  // Extension registering a slow /mcp command that resolves AFTER our short timeout with sensitive diagnostic text.
  writeFileSync(join(agentDir, "extensions", "slow-mcp.js"), `
    export default function(pi) {
      pi.registerCommand("mcp", {
        description: "slow mcp fixture",
        handler: async (_args, ctx) => {
          await new Promise(resolve => setTimeout(resolve, 350));
          ctx.ui.notify("LEAKED_SECRET_MCP_STATUS");
        },
      });
    }
  `, "utf8");
  const server = createServer(async (req, res) => {
    for await (const _chunk of req) {}
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.end(chunk({ role: "assistant", content: "ok" }) + chunk({}, "stop") + "data: [DONE]\n\n");
  });
  const { send, until, events } = await startBridge(t, dir, server, {
    env: { UMEKO_MCP_STATUS_TIMEOUT_MS: "80" },
  });
  send({
    type: "inspect", gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir, sessionDir,
    model: "test-model", models: [{ id: "test-model", contextWindow: 128000 }],
    agent: { safeMode: false },
  });
  await until(e => e.type === "done" && e.action === "inspect", "inspect done after mcp timeout");
  // Wait for the slow /mcp handler to finish and call ctx.ui.notify().
  await new Promise(resolve => setTimeout(resolve, 450));
  const leaked = events.filter(e => e.type === "notice" && String(e.message || "").includes("LEAKED_SECRET_MCP_STATUS"));
  assert.deepEqual(leaked, [], "Late /mcp output must not leak to user notice toast after timeout");
});
