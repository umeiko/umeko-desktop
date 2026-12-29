import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const release = join(root, "runtime/releases/coding-1.5.2");
const CHILD_HINT = "notify_parent";

const chunk = (delta, finish = null) => `data: ${JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1,
  model: "test-model", choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`;
const call = (id, name, args) => chunk({ tool_calls: [{ index: 0, id, type: "function", function: { name, arguments: JSON.stringify(args) } }] })
  + chunk({}, "tool_calls") + "data: [DONE]\n\n";
const prompt = (dir, agentDir, server, text) => ({ type: "prompt", text, gateway: `http://127.0.0.1:${server.address().port}/`,
  token: "fixture", workspace: dir, defaultCwd: dir, agentDir, sessionDir: join(dir, "sessions"), permissionMode: "ask",
  model: "test-model", models: [{ id: "test-model", contextWindow: 128000 }], agent: { safeMode: true } });

async function startBridge(t, dir, server, beforeShutdown = () => {}) {
  assert.deepEqual(readFileSync(join(release, "bridge.mjs")), readFileSync(join(root, "runtime/bridge.mjs")),
    "Run prepare_runtime.py before testing a changed bridge");
  server.listen(0, "127.0.0.1"); await once(server, "listening");
  const bridge = spawn(process.execPath, [join(release, "bridge.mjs")], { cwd: dir, stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
  let stderr = "", pending;
  bridge.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-1500); });
  const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
  const events = [];
  const send = payload => bridge.stdin.write(JSON.stringify(payload) + "\n");
  const until = async (predicate, label) => {
    const deadline = Date.now() + 20000;
    for (;;) {
      const found = events.find(predicate);
      if (found) return found;
      pending ||= lines.next();
      let timer;
      const next = await Promise.race([pending, new Promise(resolve => { timer = setTimeout(resolve, Math.max(0, deadline - Date.now())); })]);
      clearTimeout(timer);
      assert.ok(next, `Timed out waiting for ${label}: ${JSON.stringify(events.slice(-6))}`);
      pending = undefined;
      assert.ok(!next.done, "Bridge exited: " + stderr);
      if (next.value.startsWith("{")) events.push(JSON.parse(next.value));
    }
  };
  t.after(async () => {
    beforeShutdown();
    if (bridge.exitCode === null) { send({ type: "shutdown" }); await once(bridge, "exit"); }
    server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
    rmSync(dir, { recursive: true, force: true });
  });
  return { send, until, events };
}

// A background subagent waits for a write approval while the main run is
// still streaming. "Send now" interrupts the main run; the child's approval
// must stay pending and still decide the child's tool call afterwards.
test("send-now interrupts the main run without dropping a background subagent's approval", { timeout: 90000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-subagent-approval-")), agentDir = join(dir, "agent");
  mkdirSync(agentDir);
  let releaseParent, parentStreaming;
  const parentGate = new Promise(resolve => { releaseParent = resolve; });
  const streaming = new Promise(resolve => { parentStreaming = resolve; });
  const parents = [], children = [];
  const server = createServer(async (req, res) => {
    let raw = ""; for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    const system = body.messages.filter(m => ["system", "developer"].includes(m.role)).map(m => String(m.content || "")).join("\n");
    const child = system.includes(CHILD_HINT);
    (child ? children : parents).push(body.messages);
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(chunk({ role: "assistant" }));
    if (child) {
      if (children.length === 1) res.end(call("child-write", "write", { path: "child-marker.txt", content: "approved" }));
      else res.end(chunk({ content: "child done" }) + chunk({}, "stop") + "data: [DONE]\n\n");
    } else if (parents.length === 1) {
      res.end(call("call-subagent", "subagent", { prompt: "child task", description: "Background writer",
        subagent_type: "general-purpose", run_in_background: true }));
    } else if (parents.length === 2) {
      res.write(chunk({ content: "still working" }));
      parentStreaming();
      await Promise.race([parentGate, once(res, "close")]);
      if (!res.destroyed) res.end(chunk({}, "stop") + "data: [DONE]\n\n");
    } else res.end(chunk({ content: `parent ${parents.length}` }) + chunk({}, "stop") + "data: [DONE]\n\n");
  });
  const { send, until, events } = await startBridge(t, dir, server, () => releaseParent());
  send(prompt(dir, agentDir, server, "delegate"));
  const approval = await until(e => e.type === "ui_request" && e.subagent === true, "the child's approval");
  await streaming;
  send({ type: "steer", messageId: "now", text: "send this now" });
  await until(e => e.type === "done" && e.action === "prompt", "the main run after send-now");
  assert.ok(parents.at(-1).some(m => m.role === "user" && JSON.stringify(m.content).includes("send this now")),
    "The send-now message reached the model");
  await new Promise(resolve => setTimeout(resolve, 500));
  assert.equal(children.length, 1, "The child is still waiting for its approval");
  assert.ok(!events.some(e => e.type === "ui_request_cleared"), "The desktop keeps showing the child's approval");
  assert.equal(existsSync(join(dir, "child-marker.txt")), false);
  send({ type: "ui_response", id: approval.id, value: true });
  const deadline = Date.now() + 20000;
  while (!existsSync(join(dir, "child-marker.txt")) && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
  assert.equal(readFileSync(join(dir, "child-marker.txt"), "utf8"), "approved", "The kept approval still decides the child's write");
});

// The main turn waits for its own write approval. Send-now resolves that
// dialog in Pi, so the desktop must be told to close it.
test("send-now closes the main turn's own approval dialog", { timeout: 90000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-main-approval-")), agentDir = join(dir, "agent");
  mkdirSync(agentDir);
  const requests = [];
  const server = createServer(async (req, res) => {
    let raw = ""; for await (const piece of req) raw += piece;
    requests.push(JSON.parse(raw).messages);
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(chunk({ role: "assistant" }));
    if (requests.length === 1) res.end(call("main-write", "write", { path: "main-marker.txt", content: "written" }));
    else res.end(chunk({ content: `reply ${requests.length}` }) + chunk({}, "stop") + "data: [DONE]\n\n");
  });
  const { send, until } = await startBridge(t, dir, server);
  send(prompt(dir, agentDir, server, "write a file"));
  const approval = await until(e => e.type === "ui_request" && !e.subagent, "the main turn's approval");
  send({ type: "steer", messageId: "now", text: "send this now" });
  await until(e => e.type === "ui_request_cleared" && e.id === approval.id, "the dialog to close");
  await until(e => e.type === "done" && e.action === "prompt", "the main run after send-now");
  assert.ok(requests.at(-1).some(m => m.role === "user" && JSON.stringify(m.content).includes("send this now")),
    "The send-now message reached the model");
  assert.equal(existsSync(join(dir, "main-marker.txt")), false, "The unanswered write did not run");
});
