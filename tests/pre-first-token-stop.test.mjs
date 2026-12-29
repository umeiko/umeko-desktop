import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { existsSync, mkdtempSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createQuoteMemory } from "../runtime/quotemem.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const release = join(root, "runtime/releases/coding-1.5.2");
const MODEL = "demo-model";

async function startBridge(t, { onRequest } = {}) {
  assert.deepEqual(readFileSync(join(release, "bridge.mjs")), readFileSync(join(root, "runtime/bridge.mjs")),
    "Run prepare_runtime.py before testing a changed bridge");
  const dir = mkdtempSync(join(tmpdir(), "umeko-pre-first-token-stop-"));
  const agentDir = join(dir, "agent");
  mkdirSync(agentDir, { recursive: true });
  const requests = [];
  const server = createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const body = raw ? JSON.parse(raw) : {};
    const entry = { req, res, body, closed: false };
    req.on("close", () => { entry.closed = true; });
    res.on("close", () => { entry.closed = true; });
    requests.push(entry);
    if (onRequest) {
      await onRequest(entry, requests.length);
      return;
    }
    const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: MODEL };
    const chunk = (delta, finish = null) =>
      `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`;
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.end(chunk({ role: "assistant", content: "ok" }) + chunk({}, "stop") + "data: [DONE]\n\n");
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");

  const bridge = spawn(process.execPath, [join(release, "bridge.mjs")], {
    cwd: dir,
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });
  const events = [];
  let buffer = "", stderr = "";
  bridge.stderr.on("data", value => { stderr = (stderr + value).slice(-2000); });
  bridge.stdout.on("data", value => {
    buffer += value;
    let index;
    while ((index = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, index);
      buffer = buffer.slice(index + 1);
      if (line.startsWith("{")) {
        const event = JSON.parse(line);
        events.push(event);
        if (event.type === "loop_review") send({ type: "loop_review_response", id: event.id });
      }
    }
  });
  const send = payload => bridge.stdin.write(JSON.stringify(payload) + "\n");
  const wait = async (predicate, label, timeoutMs = 20000) => {
    const deadline = Date.now() + timeoutMs;
    while (!predicate()) {
      if (bridge.exitCode !== null) throw new Error(`Bridge exited (${bridge.exitCode}) waiting for ${label}: ${stderr}`);
      if (Date.now() > deadline) {
        throw new Error(`Timed out waiting for ${label}: ${JSON.stringify(events.slice(-8))} ${stderr}`);
      }
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  };
  const basePayload = {
    gateway: `http://127.0.0.1:${server.address().port}/`,
    token: "fixture",
    workspace: dir,
    defaultCwd: dir,
    agentDir,
    sessionDir: join(dir, "sessions"),
    model: MODEL,
    models: [{ id: MODEL, contextWindow: 128000 }],
    agent: { safeMode: true },
    reasoningEffort: "off",
  };
  t.after(async () => {
    for (const item of requests) if (!item.res.writableEnded) item.res.destroy();
    if (bridge.exitCode === null) {
      try { send({ type: "shutdown" }); } catch {}
      await Promise.race([once(bridge, "exit"), new Promise(resolve => setTimeout(resolve, 2000))]);
      if (bridge.exitCode === null) bridge.kill();
    }
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true, maxRetries: 12, retryDelay: 100 });
  });
  return { dir, bridge, requests, events, send, wait, basePayload };
}

test("bridge stops promptly when upstream holds headers before first SSE byte and stays reusable", { timeout: 60000 }, async t => {
  const run = await startBridge(t, {
    onRequest(entry, count) {
      if (count === 1) {
        // Hold open before sending headers or any SSE byte (pre-first-token stall).
        return;
      }
      const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: MODEL };
      const chunk = (delta, finish = null) =>
        `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`;
      entry.res.writeHead(200, { "Content-Type": "text/event-stream" });
      entry.res.end(chunk({ role: "assistant", content: "recovered" }) + chunk({}, "stop") + "data: [DONE]\n\n");
    },
  });

  run.send({ type: "prompt", text: "First prompt that stalls pre-TTFT", ...run.basePayload });
  await run.wait(() => run.requests.length === 1, "first stalled upstream request");

  const t0 = Date.now();
  run.send({ type: "abort" });
  await run.wait(() => run.events.some(e => e.type === "done" && e.action === "prompt"), "first prompt done after abort", 4000);
  const stopMs = Date.now() - t0;
  assert.ok(stopMs < 3500, `Pre-TTFT stop should settle quickly, took ${stopMs}ms`);

  const stopStates = run.events.filter(e => e.type === "stop_state").map(e => e.state);
  assert.ok(stopStates.includes("cleaning"), `Expected cleaning stop_state, got ${JSON.stringify(stopStates)}`);
  assert.ok(stopStates.includes("done"), `Expected done stop_state, got ${JSON.stringify(stopStates)}`);
  assert.equal(run.events.filter(e => e.type === "error").length, 0, "Unexpected error events on clean stop");
  await run.wait(() => run.requests[0].closed, "aborted upstream connection closed", 3000);

  // Follow-up prompt on the same bridge proves stopWork was not left latched.
  const doneBefore = run.events.filter(e => e.type === "done").length;
  run.send({ type: "prompt", text: "Second prompt after stop", model: MODEL, reasoningEffort: "off" });
  await run.wait(() => run.events.filter(e => e.type === "done").length > doneBefore, "second prompt done");
  assert.equal(run.requests.length, 2);
  assert.ok(run.events.some(e => e.type === "delta" && e.text.includes("recovered")));
});

test("bridge aborts cleanly during hanging QuoteMem recall without leaking an upstream request", { timeout: 60000 }, async t => {
  const run = await startBridge(t);
  const enteredMarker = join(run.dir, "quotemem-entered.flag");
  const hooksFile = join(run.dir, "mock-quotemem-hooks.mjs");
  const dataDir = join(run.dir, "qm-data");
  mkdirSync(dataDir, { recursive: true });
  writeFileSync(hooksFile, `
import { writeFileSync } from "node:fs";
export function resolveSettings() { return {}; }
export function makeLog() { return () => {}; }
export class HookMemory {
  async prompt() {
    writeFileSync(${JSON.stringify(enteredMarker)}, "entered");
    await new Promise(() => {}); // Hang forever unless cancelled by AbortSignal
  }
  async reply() {
    await new Promise(() => {});
  }
  async end() {}
}
`, "utf8");

  run.send({
    type: "prompt",
    text: "Prompt waiting in QuoteMem",
    ...run.basePayload,
    quoteMem: { url: "http://127.0.0.1:8181", data: dataDir, hooks: hooksFile, text: "Prompt waiting in QuoteMem" },
  });
  await run.wait(() => existsSync(enteredMarker), "QuoteMem prompt hook entered");

  const t0 = Date.now();
  run.send({ type: "abort" });
  await run.wait(() => run.events.some(e => e.type === "done" && e.action === "prompt"), "prompt done after QuoteMem abort", 4000);
  const stopMs = Date.now() - t0;
  assert.ok(stopMs < 3500, `QuoteMem pre-prompt abort should settle quickly, took ${stopMs}ms`);
  assert.equal(run.requests.length, 0, "Aborted QuoteMem turn must never issue an upstream model fetch");
  assert.equal(run.events.filter(e => e.type === "error").length, 0);
  assert.equal(run.events.filter(e => e.type === "notice" && String(e.message || "").includes("长期记忆")).length, 0);
  const stopStates = run.events.filter(e => e.type === "stop_state").map(e => e.state);
  assert.ok(stopStates.includes("done"), `Expected stop_state done, got ${JSON.stringify(stopStates)}`);

  // Next prompt (without hanging quoteMem) works on the same bridge.
  const doneBefore = run.events.filter(e => e.type === "done").length;
  run.send({ type: "prompt", text: "Prompt after QuoteMem abort", model: MODEL, reasoningEffort: "off" });
  await run.wait(() => run.events.filter(e => e.type === "done").length > doneBefore, "follow-up prompt done");
  assert.equal(run.requests.length, 1);
});

test("bridge handles abort arriving during cold init() without leaking upstream requests", { timeout: 60000 }, async t => {
  const run = await startBridge(t);
  run.send({ type: "prompt", text: "Cold start prompt aborted immediately", ...run.basePayload });
  // Send abort immediately before init() emits ready.
  run.send({ type: "abort" });
  await run.wait(() => run.events.some(e => e.type === "done" && e.action === "prompt"), "done after init abort", 15000);
  assert.equal(run.requests.length, 0, "Cold init abort must never send an upstream model request");
  assert.equal(run.events.filter(e => e.type === "error").length, 0);
  assert.equal(run.events.filter(e => e.type === "ready").length, 0, "Cancelled init must not emit ready");
});

test("quotemem.run aborts promptly on AbortSignal during open, prompt, and reply", async () => {
  const session = {
    sessionManager: { getSessionId: () => "qm-abort" },
    subscribe: () => () => {},
  };
  const client = { text: "hello", data: "/store", hooks: "/hooks", url: "http://127.0.0.1:8181" };

  // 1) Abort during open()
  {
    const ac = new AbortController();
    let warned = 0, sent = 0;
    const memory = createQuoteMemory({
      open: () => new Promise(() => {}),
      warn: () => { warned++; },
    });
    const pending = memory.run(client, session, () => ac.signal.aborted, () => { sent++; }, ac.signal);
    setTimeout(() => ac.abort(), 20);
    await pending;
    assert.equal(sent, 0);
    assert.equal(warned, 0);
  }

  // 2) Abort during memory.prompt()
  {
    const ac = new AbortController();
    let warned = 0, sent = 0;
    const memory = createQuoteMemory({
      open: async () => ({
        memory: {
          prompt: () => new Promise(() => {}),
          reply: () => new Promise(() => {}),
        },
      }),
      warn: () => { warned++; },
    });
    const pending = memory.run(client, session, () => ac.signal.aborted, () => { sent++; }, ac.signal);
    setTimeout(() => ac.abort(), 20);
    await pending;
    assert.equal(sent, 0);
    assert.equal(warned, 0);
  }

  // 3) Abort during hanging memory.reply()
  {
    const ac = new AbortController();
    let warned = 0, replyCalled = 0;
    const memory = createQuoteMemory({
      open: async () => ({
        memory: {
          prompt: async () => ({ context: "ctx", kind: "recall" }),
          reply: () => { replyCalled++; return new Promise(() => {}); },
        },
      }),
      warn: () => { warned++; },
    });
    const pending = memory.run(client, session, () => ac.signal.aborted, async () => {
      ac.abort();
    }, ac.signal);
    await pending;
    assert.equal(replyCalled, 1);
    assert.equal(warned, 0);
  }
});

test("external-pi-bridge cancels pre-prompt setup without sending RPC prompt, clears ui_request and controlPending", { timeout: 30000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-ext-pi-abort-"));
  const fakeScript = join(dir, "fake-pi.mjs");
  const promptMarker = join(dir, "rpc-prompt-received.flag");
  const setModelMarker = join(dir, "rpc-set-model-entered.flag");

  writeFileSync(fakeScript, `
import { createInterface } from "node:readline";
import { writeFileSync } from "node:fs";

const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", line => {
  if (!line.trim()) return;
  const cmd = JSON.parse(line);
  const respond = (data = {}) => process.stdout.write(JSON.stringify({ type: "response", id: cmd.id, success: true, data }) + "\\n");
  if (cmd.type === "get_state") {
    respond({ sessionId: "ext-1", sessionFile: "", sessionName: "Ext", isStreaming: false, model: { provider: "p1", id: "m1" }, thinkingLevel: "off" });
  } else if (cmd.type === "get_available_models") {
    respond([{ provider: "p1", id: "m1", name: "m1" }, { provider: "p2", id: "m2", name: "m2" }]);
  } else if (cmd.type === "get_available_thinking_levels") {
    respond(["off", "high"]);
  } else if (cmd.type === "set_model") {
    writeFileSync(${JSON.stringify(setModelMarker)}, "1");
    // Emit a pending extension_ui_request and delay set_model response so abort arrives pre-prompt.
    process.stdout.write(JSON.stringify({ type: "extension_ui_request", id: "ui-pre-1", method: "confirm", title: "Confirm", message: "Proceed?" }) + "\\n");
    setTimeout(() => respond({}), 300);
  } else if (cmd.type === "prompt") {
    writeFileSync(${JSON.stringify(promptMarker)}, String(cmd.message || ""));
    respond({});
    process.stdout.write(JSON.stringify({ type: "agent_start" }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "message_start", message: { role: "assistant" } }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "message_update", assistantMessageEvent: { type: "text_delta", delta: "turn2-ok" } }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "message_end", message: { role: "assistant", content: [{ type: "text", text: "turn2-ok" }], stopReason: "stop" } }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "agent_end" }) + "\\n");
  } else if (cmd.type === "abort") {
    respond({});
  } else {
    respond({});
  }
});
`, "utf8");

  let launcher = fakeScript;
  if (process.platform === "win32") {
    launcher = join(dir, "fake-pi.cmd");
    writeFileSync(launcher, `@echo off\r\n"${process.execPath}" "${fakeScript}" %*\r\n`, "utf8");
  } else {
    launcher = join(dir, "fake-pi.sh");
    writeFileSync(launcher, `#!/bin/sh\nexec "${process.execPath}" "${fakeScript}" "$@"\n`, { mode: 0o755 });
  }

  const bridge = spawn(process.execPath, [join(root, "runtime/external-pi-bridge.mjs")], {
    cwd: dir,
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });
  const events = [];
  let buffer = "", stderr = "";
  bridge.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-2000); });
  bridge.stdout.on("data", chunk => {
    buffer += chunk;
    let idx;
    while ((idx = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 1);
      if (line.startsWith("{")) events.push(JSON.parse(line));
    }
  });
  const send = payload => bridge.stdin.write(JSON.stringify(payload) + "\n");
  const wait = async (predicate, label, timeoutMs = 15000) => {
    const deadline = Date.now() + timeoutMs;
    while (!predicate()) {
      if (bridge.exitCode !== null) throw new Error(`External bridge exited (${bridge.exitCode}) waiting for ${label}: ${stderr}`);
      if (Date.now() > deadline) throw new Error(`Timed out waiting for ${label}: ${JSON.stringify(events.slice(-8))} ${stderr}`);
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  };
  t.after(async () => {
    if (bridge.exitCode === null) {
      try { send({ type: "shutdown" }); } catch {}
      await Promise.race([once(bridge, "exit"), new Promise(resolve => setTimeout(resolve, 3000))]);
      if (bridge.exitCode === null) bridge.kill();
    }
    await rm(dir, { recursive: true, force: true, maxRetries: 12, retryDelay: 100 });
  });

  // First warm up so external Pi is initialized on model p1/m1.
  send({
    type: "warm",
    externalPiPath: launcher,
    workspace: dir,
    defaultCwd: dir,
    dataDir: dir,
    sessionDir: join(dir, "sessions"),
  });
  await wait(() => events.some(e => e.type === "done" && e.action === "warm"), "warm done");

  // Send prompt requesting model switch p2/m2; abort while set_model is in flight (pre-prompt).
  send({
    type: "prompt",
    text: "Should never reach external Pi prompt RPC",
    externalProvider: "p2",
    externalModel: "m2",
    reasoningEffort: "high",
  });
  await wait(() => existsSync(setModelMarker) && events.some(e => e.type === "ui_request" && e.id === "ui-pre-1"),
    "set_model entered and ui_request emitted");

  send({ type: "abort" });
  await wait(() => events.some(e => e.type === "done" && e.action === "prompt"), "synthesized done after pre-prompt abort", 4000);
  // Immediately submit Turn 2 while Turn 1's delayed set_model is still settling;
  // Turn 1's late cleanup must NEVER emit a duplicate done or kill Turn 2.
  send({
    type: "prompt",
    text: "Turn 2 after pre-prompt abort",
    externalProvider: "p1",
    externalModel: "m1",
    reasoningEffort: "off",
  });
  await wait(() => events.filter(e => e.type === "done" && e.action === "prompt").length >= 2,
    "Turn 2 done on reused external-pi-bridge", 6000);
  await new Promise(resolve => setTimeout(resolve, 450));

  const promptDones = events.filter(e => e.type === "done" && e.action === "prompt");
  assert.equal(promptDones.length, 2, `Expected exactly 1 done per turn (total 2), got ${promptDones.length}`);
  assert.equal(readFileSync(promptMarker, "utf8").trim(), "Turn 2 after pre-prompt abort",
    "Only Turn 2 should reach external Pi prompt RPC, never aborted Turn 1");
  assert.ok(events.some(e => e.type === "ui_request_cleared" && e.id === "ui-pre-1"), "Pending ui_request must be cleared on abort");
  const stopStates = events.filter(e => e.type === "stop_state").map(e => e.state);
  assert.ok(stopStates.includes("cleaning"), `Expected cleaning stop_state, got ${JSON.stringify(stopStates)}`);
  assert.ok(stopStates.includes("done"), `Expected done stop_state, got ${JSON.stringify(stopStates)}`);
});

test("external-pi-bridge cold ensureStarted abort cleans up child so Turn 2 emits ready and succeeds", { timeout: 30000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-ext-pi-cold-abort-"));
  const fakeScript = join(dir, "fake-pi-cold.mjs");
  const modelsEnteredMarker = join(dir, "models-entered.flag");
  const spawnCountFile = join(dir, "spawn-count.log");

  writeFileSync(fakeScript, `
import { createInterface } from "node:readline";
import { appendFileSync, existsSync, writeFileSync } from "node:fs";

appendFileSync(${JSON.stringify(spawnCountFile)}, process.pid + "\\n");
const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", line => {
  if (!line.trim()) return;
  const cmd = JSON.parse(line);
  const respond = (data = {}) => process.stdout.write(JSON.stringify({ type: "response", id: cmd.id, success: true, data }) + "\\n");
  if (cmd.type === "get_state") {
    respond({ sessionId: "ext-cold-1", sessionFile: "", sessionName: "ExtCold", isStreaming: false, model: { provider: "p1", id: "m1" }, thinkingLevel: "off" });
  } else if (cmd.type === "get_available_models") {
    if (!existsSync(${JSON.stringify(modelsEnteredMarker)})) {
      writeFileSync(${JSON.stringify(modelsEnteredMarker)}, "1");
      // First cold start stalls here so abort arrives mid-ensureStarted before ready.
      setTimeout(() => respond([{ provider: "p1", id: "m1", name: "m1" }]), 4000);
    } else {
      respond([{ provider: "p1", id: "m1", name: "m1" }]);
    }
  } else if (cmd.type === "get_available_thinking_levels") {
    respond(["off"]);
  } else if (cmd.type === "prompt") {
    respond({});
    process.stdout.write(JSON.stringify({ type: "agent_start" }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "message_start", message: { role: "assistant" } }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "message_update", assistantMessageEvent: { type: "text_delta", delta: "cold-turn-2-ok" } }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "message_end", message: { role: "assistant", content: [{ type: "text", text: "cold-turn-2-ok" }], stopReason: "stop" } }) + "\\n");
    process.stdout.write(JSON.stringify({ type: "agent_end" }) + "\\n");
  } else {
    respond({});
  }
});
`, "utf8");

  let launcher = fakeScript;
  if (process.platform === "win32") {
    launcher = join(dir, "fake-pi-cold.cmd");
    writeFileSync(launcher, `@echo off\r\n"${process.execPath}" "${fakeScript}" %*\r\n`, "utf8");
  } else {
    launcher = join(dir, "fake-pi-cold.sh");
    writeFileSync(launcher, `#!/bin/sh\nexec "${process.execPath}" "${fakeScript}" "$@"\n`, { mode: 0o755 });
  }

  const bridge = spawn(process.execPath, [join(root, "runtime/external-pi-bridge.mjs")], {
    cwd: dir,
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });
  const events = [];
  let buffer = "", stderr = "";
  bridge.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-2000); });
  bridge.stdout.on("data", chunk => {
    buffer += chunk;
    let idx;
    while ((idx = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 1);
      if (line.startsWith("{")) events.push(JSON.parse(line));
    }
  });
  const send = payload => bridge.stdin.write(JSON.stringify(payload) + "\n");
  const wait = async (predicate, label, timeoutMs = 15000) => {
    const deadline = Date.now() + timeoutMs;
    while (!predicate()) {
      if (bridge.exitCode !== null) throw new Error(`External bridge exited (${bridge.exitCode}) waiting for ${label}: ${stderr}`);
      if (Date.now() > deadline) throw new Error(`Timed out waiting for ${label}: ${JSON.stringify(events.slice(-8))} ${stderr}`);
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  };
  t.after(async () => {
    if (bridge.exitCode === null) {
      try { send({ type: "shutdown" }); } catch {}
      await Promise.race([once(bridge, "exit"), new Promise(resolve => setTimeout(resolve, 3000))]);
      if (bridge.exitCode === null) bridge.kill();
    }
    await rm(dir, { recursive: true, force: true, maxRetries: 12, retryDelay: 100 });
  });

  const coldBase = {
    externalPiPath: launcher,
    workspace: dir,
    defaultCwd: dir,
    dataDir: dir,
    sessionDir: join(dir, "sessions"),
  };
  send({ type: "prompt", text: "Cold turn 1 aborted mid-init", ...coldBase });
  await wait(() => existsSync(modelsEnteredMarker), "cold ensureStarted entered get_available_models");

  send({ type: "abort" });
  await wait(() => events.filter(e => e.type === "done" && e.action === "prompt").length === 1,
    "cold turn 1 done after abort", 5000);
  assert.equal(events.filter(e => e.type === "ready").length, 0, "Aborted cold turn 1 must not emit ready");

  // Turn 2 must cleanly spawn fresh external Pi, emit external_pi_info + ready, and complete.
  send({ type: "prompt", text: "Cold turn 2", ...coldBase });
  await wait(() => events.filter(e => e.type === "done" && e.action === "prompt").length === 2,
    "cold turn 2 done", 10000);
  assert.equal(events.filter(e => e.type === "ready").length, 1, "Turn 2 must emit ready once");
  assert.ok(events.some(e => e.type === "external_pi_info"), "Turn 2 must emit external_pi_info");
  assert.ok(events.some(e => e.type === "delta" && e.text.includes("cold-turn-2-ok")));
  const spawnedPids = readFileSync(spawnCountFile, "utf8").trim().split(/\r?\n/).filter(Boolean);
  assert.equal(spawnedPids.length, 2, `Expected exactly 2 spawns (aborted Turn 1 + fresh Turn 2), got ${spawnedPids.length}`);
});

test("external-pi-bridge clears pending /control requests on abort", { timeout: 30000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "umeko-ext-pi-ctrl-abort-"));
  const fakeScript = join(dir, "fake-pi-ctrl.mjs");
  const controlResultFile = join(dir, "control-result.json");

  writeFileSync(fakeScript, `
import { createInterface } from "node:readline";
import { writeFileSync } from "node:fs";

const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", line => {
  if (!line.trim()) return;
  const cmd = JSON.parse(line);
  const respond = (data = {}) => process.stdout.write(JSON.stringify({ type: "response", id: cmd.id, success: true, data }) + "\\n");
  if (cmd.type === "get_state") {
    respond({ sessionId: "ext-ctrl-1", sessionFile: "", sessionName: "ExtCtrl", isStreaming: false, model: { provider: "p1", id: "m1" }, thinkingLevel: "off" });
  } else if (cmd.type === "get_available_models") {
    respond([{ provider: "p1", id: "m1", name: "m1" }]);
  } else if (cmd.type === "get_available_thinking_levels") {
    respond(["off"]);
  } else if (cmd.type === "prompt") {
    respond({});
    process.stdout.write(JSON.stringify({ type: "agent_start" }) + "\\n");
    fetch(process.env.UMEKO_EXT_PI_CONTROL_URL + "/control", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + process.env.UMEKO_EXT_PI_TOKEN,
      },
      body: JSON.stringify({ operation: "sessions.list", arguments: {} }),
    }).then(r => r.json()).then(data => {
      writeFileSync(${JSON.stringify(controlResultFile)}, JSON.stringify(data));
      process.stdout.write(JSON.stringify({ type: "agent_end" }) + "\\n");
    }).catch(err => {
      writeFileSync(${JSON.stringify(controlResultFile)}, JSON.stringify({ ok: false, error: String(err) }));
    });
  } else {
    respond({});
  }
});
`, "utf8");

  let launcher = fakeScript;
  if (process.platform === "win32") {
    launcher = join(dir, "fake-pi-ctrl.cmd");
    writeFileSync(launcher, `@echo off\r\n"${process.execPath}" "${fakeScript}" %*\r\n`, "utf8");
  } else {
    launcher = join(dir, "fake-pi-ctrl.sh");
    writeFileSync(launcher, `#!/bin/sh\nexec "${process.execPath}" "${fakeScript}" "$@"\n`, { mode: 0o755 });
  }

  const bridge = spawn(process.execPath, [join(root, "runtime/external-pi-bridge.mjs")], {
    cwd: dir,
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });
  const events = [];
  let buffer = "", stderr = "";
  bridge.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-2000); });
  bridge.stdout.on("data", chunk => {
    buffer += chunk;
    let idx;
    while ((idx = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 1);
      if (line.startsWith("{")) events.push(JSON.parse(line));
    }
  });
  const send = payload => bridge.stdin.write(JSON.stringify(payload) + "\n");
  const wait = async (predicate, label, timeoutMs = 15000) => {
    const deadline = Date.now() + timeoutMs;
    while (!predicate()) {
      if (bridge.exitCode !== null) throw new Error(`External bridge exited (${bridge.exitCode}) waiting for ${label}: ${stderr}`);
      if (Date.now() > deadline) throw new Error(`Timed out waiting for ${label}: ${JSON.stringify(events.slice(-8))} ${stderr}`);
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  };
  t.after(async () => {
    if (bridge.exitCode === null) {
      try { send({ type: "shutdown" }); } catch {}
      await Promise.race([once(bridge, "exit"), new Promise(resolve => setTimeout(resolve, 3000))]);
      if (bridge.exitCode === null) bridge.kill();
    }
    await rm(dir, { recursive: true, force: true, maxRetries: 12, retryDelay: 100 });
  });

  send({
    type: "prompt",
    text: "Trigger control call",
    externalPiPath: launcher,
    workspace: dir,
    defaultCwd: dir,
    dataDir: dir,
    sessionDir: join(dir, "sessions"),
  });
  await wait(() => events.some(e => e.type === "umeko_request" && e.operation === "sessions.list"), "control request emitted");

  // Abort without answering umeko_response — controlPending must resolve immediately with ok:false.
  send({ type: "abort" });
  await wait(() => existsSync(controlResultFile) && events.some(e => e.type === "done" && e.action === "prompt"),
    "control resolved and done emitted", 4000);
  const controlResult = JSON.parse(readFileSync(controlResultFile, "utf8"));
  assert.equal(controlResult.ok, false);
  assert.match(String(controlResult.error || ""), /stopped/i);
});

test("bridge aborts cleanly when database turn context is attached before session.prompt()", { timeout: 60000 }, async t => {
  const run = await startBridge(t, {
    onRequest() {
      // Hold upstream open if anything were ever sent.
    },
  });
  // Warm up first so session + database MCP transport exist.
  run.send({ type: "warm", ...run.basePayload, databaseEnabled: true, databaseInstalled: true });
  await run.wait(() => run.events.some(e => e.type === "ready" && e.warm === true), "warm ready");

  const enteredMarker = join(run.dir, "qm-db-entered.flag");
  const hooksFile = join(run.dir, "mock-qm-db.mjs");
  const qmData = join(run.dir, "qm-db-data");
  mkdirSync(qmData, { recursive: true });
  writeFileSync(hooksFile, `
import { writeFileSync } from "node:fs";
export function resolveSettings() { return {}; }
export function makeLog() { return () => {}; }
export class HookMemory {
  async prompt() {
    writeFileSync(${JSON.stringify(enteredMarker)}, "1");
    await new Promise(resolve => setTimeout(resolve, 150));
    return { context: null, kind: null };
  }
  async reply() {}
  async end() {}
}
`, "utf8");

  run.send({
    type: "prompt",
    text: "Analyze ordinary file",
    model: MODEL,
    reasoningEffort: "off",
    databaseOrdinaryFiles: [join(run.dir, "notes.txt")],
    quoteMem: { url: "http://127.0.0.1:8181", data: qmData, hooks: hooksFile, text: "Analyze ordinary file" },
  });
  await run.wait(() => existsSync(enteredMarker), "quotemem entered before databaseContext");
  run.send({ type: "abort" });
  await run.wait(() => run.events.some(e => e.type === "done" && e.action === "prompt"), "done after databaseContext pre-prompt abort", 4000);
  await new Promise(resolve => setTimeout(resolve, 250));
  assert.equal(run.requests.length, 0, "Zero upstream requests should be leaked after pre-prompt abort");
});

test("bridge clears blockedSessions on user-initiated compact after a stopped turn", { timeout: 60000 }, async t => {
  const run = await startBridge(t, {
    onRequest(entry, count) {
      const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: MODEL };
      const chunk = (delta, finish = null) =>
        `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`;
      if (count === 3) {
        // Hold third turn pre-TTFT so we abort it cleanly and seal blockedSessions.
        return;
      }
      entry.res.writeHead(200, { "Content-Type": "text/event-stream" });
      const text = count <= 2
        ? ("Detailed analysis section " + count + ": " + "context ".repeat(120))
        : "## Goal\nCompacted summary.";
      entry.res.end(chunk({ role: "assistant", content: text }) + chunk({}, "stop") + "data: [DONE]\n\n");
    },
  });
  // Configure a low keepRecentTokens threshold (with safeMode disabled so settings.json loads)
  // so manual compaction actually calls the summary model through configurePayload/prepareRequest.
  writeFileSync(join(run.basePayload.agentDir, "settings.json"),
    JSON.stringify({ compaction: { reserveTokens: 16384, keepRecentTokens: 100 } }));

  // Two turns populate enough real transcript history for manual compaction to call the model.
  run.send({ type: "prompt", text: "older history ".repeat(1000), ...run.basePayload, agent: { autoCompaction: false } });
  await run.wait(() => run.events.filter(e => e.type === "done" && e.action === "prompt").length === 1, "turn 1 done");
  run.send({ type: "prompt", text: "recent history ".repeat(80), model: MODEL, reasoningEffort: "off" });
  await run.wait(() => run.events.filter(e => e.type === "done" && e.action === "prompt").length === 2, "turn 2 done");

  // Turn 3 stalls pre-TTFT and is aborted -> seals blockedSessions on this warm bridge.
  const doneBeforeAbort = run.events.filter(e => e.type === "done").length;
  run.send({ type: "prompt", text: "Turn 3 stalled and aborted", model: MODEL, reasoningEffort: "off" });
  await run.wait(() => run.requests.length === 3, "turn 3 stalled request");
  run.send({ type: "abort" });
  await run.wait(() => run.events.filter(e => e.type === "done").length > doneBeforeAbort, "turn 3 aborted done", 4000);

  // User-initiated compact on the same warm bridge must unblock blockedSessions and call the summary model.
  const doneBeforeCompact = run.events.filter(e => e.type === "done").length;
  run.send({ type: "compact", model: MODEL, reasoningEffort: "off" });
  await run.wait(() => run.events.filter(e => e.type === "done").length > doneBeforeCompact, "compact done", 10000);
  const compactErrors = run.events.filter(e => e.type === "error" && /stopped/i.test(String(e.message || "")));
  assert.deepEqual(compactErrors, [], "Compact after stopped turn must not be rejected by blockedSessions");
  assert.ok(run.requests.length >= 4, `Expected compaction summary request to reach upstream, got ${run.requests.length}`);
  assert.ok(run.events.some(e => e.type === "compaction_event" && e.state === "success"),
    `Expected successful compaction_event, got ${JSON.stringify(run.events.filter(e => e.type === "compaction_event"))}`);
});

test("bridge serializes Turn 2 prompt behind an in-flight idle abort stopWork", { timeout: 60000 }, async t => {
  const run = await startBridge(t);
  run.send({ type: "warm", ...run.basePayload });
  await run.wait(() => run.events.some(e => e.type === "ready" && e.warm === true), "warm ready");

  // Send idle abort immediately followed by a prompt on the next line without waiting.
  run.send({ type: "abort" });
  run.send({ type: "prompt", text: "Turn 2 immediately after idle abort", model: MODEL, reasoningEffort: "off" });

  await run.wait(() => run.events.some(e => e.type === "done" && e.action === "prompt"), "prompt done after idle abort", 10000);
  assert.equal(run.requests.length, 1, "Prompt after idle abort must reach upstream cleanly");
  assert.deepEqual(run.events.filter(e => e.type === "error"), [], "No busy/overlap error should be emitted");
  assert.ok(run.events.some(e => e.type === "delta" && e.text.includes("ok")));
});

test("explicit inputs reopen a stopped bridge without reviving the aborted turn", {timeout:90000}, async t => {
  const run = await startBridge(t);
  let sequence = 0;
  const notification = wake => ({id:(++sequence).toString(16).padStart(32,"0"),
    widgetId:"inbox", message:"incoming", data:{}, wake});
  for (const type of ["silent", "wake", "follow-up", "steer", "native-steer", "terminal-follow-up", "terminal-steer"]) {
    const events = run.events;
    const start = events.length;
    run.send({type:"prompt", text:"before stop", ...run.basePayload});
    await run.wait(() => events.slice(start).some(e => e.type === "done"), "initial turn");
    const stop = events.length;
    const racing = notification(true);
    run.bridge.stdin.write([{"type":"abort"}, {type:"widget-notify", notification:racing},
      {type:"steer",text:"racing"}].map(item => JSON.stringify(item) + "\n").join(""));
    await run.wait(() => events.slice(stop).some(e => e.type === "queue_rejected"), "active stop rejection");
    await run.wait(() => events.slice(stop).some(e => e.type === "stop_state" && e.state === "done"), "stop");
    assert.ok(events.some(e => e.id === racing.id && e.status === "cancelled"));
    const offset = events.length, count = run.requests.length;
    const update = notification(type !== "silent");
    const widget = ["silent","wake"].includes(type);
    run.send(widget ? {type:"widget-notify", notification:update} : {type, text:"new input"});
    await run.wait(() => events.slice(offset).some(e => e.type === "queue_rejected" ||
      (e.id === update.id && e.status === "cancelled") ||
      (type === "silent" ? e.id === update.id && e.status === "delivered" : e.type === "done")), type);
    const result = events.slice(offset);
    assert.deepEqual(result.filter(e => e.type === "queue_rejected" || e.status === "cancelled" || e.type === "error"), []);
    if (widget) assert.ok(result.some(e => e.id === update.id && e.status === "delivered"));
    assert.equal(run.requests.length, count + Number(type !== "silent"));
  }
});

test("standalone silent notification completes on cold and reused workers without inference", async t => {
  const run = await startBridge(t);
  for (const id of ["a".repeat(32), "b".repeat(32)]) {
    const start = run.events.length;
    run.send({...run.basePayload, type:"widget-notify", standaloneNotification:true,
      notification:{id, widgetId:"inbox", message:"record", wake:false, data:{}}});
    await run.wait(() => run.events.slice(start).some(e => e.type === "done"), "notification done");
    assert.ok(run.events.some(e => e.id === id && e.status === "delivered"));
    assert.equal(run.requests.length, 0);
  }
});

test("silent first delivery survives shutdown and deduplicates on restart", {timeout:60000}, async t => {
  const first = await startBridge(t);
  const notification = {id:"d".repeat(32), widgetId:"inbox", message:"record", data:{}, wake:false};
  const payload = {type:"widget-notify", standaloneNotification:true, notification};
  first.send({...first.basePayload, ...payload});
  await first.wait(() => first.events.some(e => e.status === "delivered"), "silent receipt");
  first.send({type:"shutdown"});
  await once(first.bridge, "exit");
  const sessionDir = first.basePayload.sessionDir;
  const file = readdirSync(sessionDir).find(name => name.endsWith(".jsonl"));
  assert.ok(file, "silent delivery must create a transcript");
  const sessionFile = join(sessionDir, file);
  const second = await startBridge(t);
  second.send({...second.basePayload, ...payload, workspace:first.dir, sessionDir, sessionFile});
  await second.wait(() => second.events.some(e => e.id === notification.id && e.status === "delivered"), "duplicate");
  assert.equal(first.requests.length + second.requests.length, 0);
  assert.equal(readFileSync(sessionFile, "utf8").trim().split("\n")
    .filter(line => JSON.parse(line).details?.widgetEventId === notification.id).length, 1);
});

test("concurrent cold widget replays wait for large history recovery", {timeout:60000}, async t => {
  const run = await startBridge(t);
  const {sessionDir, workspace} = run.basePayload;
  mkdirSync(sessionDir, {recursive:true});
  const sessionFile = join(sessionDir, "history.jsonl");
  const timestamp = new Date().toISOString();
  const ids = ["a".repeat(32), "b".repeat(32)];
  const rows = [{type:"session", version:3, id:crypto.randomUUID(), cwd:workspace, timestamp}];
  for (let i = 1; i < 15000; i++) {
    rows.push({type:"custom_message", id:String(i), parentId:i === 1 ? null : String(i-1), timestamp,
      customType:"umeko-widget-update", display:true, content:"previous", details:{widgetEventId:ids[i-1]}});
  }
  writeFileSync(sessionFile, rows.map(row => JSON.stringify(row)).join("\n") + '\n{"type":');
  const order = [...ids, ids[0]];
  run.bridge.stdin.write(order.map(id => JSON.stringify({...run.basePayload, sessionFile, type:"widget-notify",
    notification:{id, widgetId:"inbox", message:"repeat", data:{}}})).join("\n") + "\n");
  await run.wait(() => run.events.some(e => e.type === "done"), "replay completion");
  assert.deepEqual(run.events.filter(e => e.type === "error"), []);
  assert.deepEqual(run.events.filter(e => e.status === "delivered").map(e => e.id), order);
  assert.equal(run.requests.length, 0);
  const history = readFileSync(sessionFile, "utf8");
  for (const id of ids) assert.equal(history.split(id).length - 1, 1);
});

test("persisted cold replays bypass a stalled wake and survive abort", {timeout:60000}, async t => {
  const run = await startBridge(t, {onRequest: () => {}});
  const {sessionDir, workspace} = run.basePayload;
  mkdirSync(sessionDir);
  const sessionFile = join(sessionDir, "history.jsonl");
  const timestamp = new Date().toISOString();
  const [a, b, c] = ["a", "b", "c"].map(x => x.repeat(32));
  const rows = [{type:"session", version:3, id:crypto.randomUUID(), cwd:workspace, timestamp},
    ...[a, b].map((id, i) => ({type:"custom_message", id:String(i+1), parentId:i ? "1" : null,
      timestamp, customType:"umeko-widget-update", display:true, content:"previous", details:{widgetEventId:id}}))];
  writeFileSync(sessionFile, rows.map(row => JSON.stringify(row)).join("\n") + "\n");
  const payload = id => ({...run.basePayload, sessionFile, type:"widget-notify",
    notification:{id, widgetId:"inbox", message:"wake", data:{}, wake:true}});
  run.bridge.stdin.write([a,c,b,a].map(id => JSON.stringify(payload(id))).join("\n") + "\n");
  await run.wait(() => run.requests.length === 1, "stalled wake");
  run.send(payload(b));
  const delivered = () => run.events.filter(e => e.status === "delivered").map(e => e.id);
  await run.wait(() => delivered().length === 5, "all receipts before abort");
  assert.deepEqual(delivered().sort(), [a,a,b,b,c]);
  run.send({type:"abort"});
  await run.wait(() => run.events.some(e => e.type === "done"), "abort");
  assert.equal(run.requests.length, 1);
  assert.ok(!run.events.some(e => [a,b].includes(e.id) && e.status === "cancelled"));
});

test("abort during initialization cancels the first notification by ID", {timeout:60000}, async t => {
  const run = await startBridge(t);
  const id = "f".repeat(32);
  run.send({...run.basePayload, type:"widget-notify",
    notification:{id, widgetId:"inbox", message:"wake", data:{}, wake:true}});
  run.send({type:"abort"});
  await run.wait(() => run.events.some(e => e.type === "done"), "cold abort");
  assert.deepEqual(run.events.filter(e => e.type === "widget_delivery" && e.id === id)
    .map(e => e.status), ["cancelled"]);
  assert.equal(run.requests.length, 0);
});

test("unreadable history fails the first and queued notification by ID", {timeout:60000}, async t => {
  const run = await startBridge(t);
  const ids = ["d".repeat(32), "e".repeat(32)];
  run.bridge.stdin.write(ids.map(id => JSON.stringify({...run.basePayload, sessionFile:run.dir,
    type:"widget-notify", notification:{id, widgetId:"inbox", message:"wake", data:{}, wake:true}})).join("\n") + "\n");
  await run.wait(() => run.events.some(e => e.type === "done"), "initialization failure");
  assert.deepEqual(run.events.filter(e => e.type === "widget_delivery" && e.status === "failed")
    .map(e => e.id).sort(), ids);
  assert.equal(run.requests.length, 0);
});

test("cold redelivery acknowledges a persisted widget without another turn", {timeout:60000}, async t => {
  const first = await startBridge(t);
  const notification = {id:"c".repeat(32), widgetId:"session-group", message:"hello", data:{groupChat:true}};
  first.send({...first.basePayload, type:"widget-notify", notification});
  await first.wait(() => first.events.some(e => e.type === "done"), "original delivery");
  first.send({type:"shutdown"});
  await once(first.bridge, "exit");
  const dir = first.basePayload.sessionDir;
  const sessionFile = join(dir, readdirSync(dir).find(name => name.endsWith(".jsonl")));
  const second = await startBridge(t);
  second.send({...second.basePayload, workspace:first.dir, sessionDir:dir, sessionFile, type:"widget-notify", notification});
  await second.wait(() => second.events.some(e => e.type === "done"), "replayed delivery");
  assert.ok(second.events.some(e => e.id === notification.id && e.status === "delivered"));
  assert.equal(first.requests.length + second.requests.length, 1);
  const entries = readFileSync(sessionFile, "utf8").trim().split("\n").map(line => JSON.parse(line));
  assert.equal(entries.filter(e => e.details?.widgetEventId === notification.id).length, 1);
});

test("a background job from the aborted turn is recorded without waking a reopened session", {timeout:60000}, async t => {
  const run = await startBridge(t, {onRequest({res}, count) {
    if (count === 2) return; // Hold the parent open after the job started.
    const command = 'node -e \'setInterval(()=>{if(require("node:fs").existsSync("release-job")) {console.log("cancelled"+"-output");process.exit(0)}},30)\'';
    const delta = count === 1 ? {role:"assistant", content:null, tool_calls:[{id:"job", index:0, type:"function",
      function:{name:"background_job", arguments:JSON.stringify({action:"start", command})}}]} : {role:"assistant",content:"ok"};
    const chunk = (delta, finish_reason) => "data: " + JSON.stringify({id:"fixture", model:MODEL,
      object:"chat.completion.chunk", created:1, choices:[{index:0,delta,finish_reason}]}) + "\n\n";
    res.writeHead(200, {"Content-Type":"text/event-stream"});
    res.end(chunk(delta, null) + chunk({}, count === 1 ? "tool_calls" : "stop") + "data: [DONE]\n\n");
  }});
  run.send({...run.basePayload, agent:{}, type:"prompt", text:"launch job"});
  await run.wait(() => run.requests.length === 2, "parent waiting");
  assert.ok(run.events.some(e => e.type === "tool" && e.name === "background_job" && e.state === "done"));
  run.send({type:"abort"});
  await run.wait(() => run.events.some(e => e.type === "done" && e.action === "prompt"), "parent stopped");
  writeFileSync(join(run.dir, "release-job"), "");
  await run.wait(() => run.events.some(e => e.type === "background_job_receipt"), "job recorded");
  assert.equal(run.events.some(e => e.type === "done" && e.action === "background-job-results"), false);
  const start = run.events.length;
  run.send({type:"prompt", text:"unrelated fresh task", model:MODEL});
  await run.wait(() => run.events.slice(start).some(e => e.type === "done"), "new turn");
  const messages = JSON.stringify(run.requests[2].body.messages);
  assert.match(messages, /unrelated fresh task/);
  assert.doesNotMatch(messages, /Continue the user's task|Background command results|cancelled-output/);
  assert.equal(run.events.some(e => e.type === "agent_run"), false);
  assert.equal(run.requests.length, 3);
});
