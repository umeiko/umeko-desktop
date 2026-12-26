import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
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
        prompt: () => new Promise(() => {}),
        reply: () => new Promise(() => {}),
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
        prompt: async () => ({ context: "ctx", kind: "recall" }),
        reply: () => { replyCalled++; return new Promise(() => {}); },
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
    writeFileSync(${JSON.stringify(promptMarker)}, "PROMPT_LEAKED");
    respond({});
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
  // Wait past the delayed set_model response to verify prompt is NEVER sent afterwards.
  await new Promise(resolve => setTimeout(resolve, 450));

  assert.equal(existsSync(promptMarker), false, "Aborted external-pi prompt must never send RPC prompt");
  assert.ok(events.some(e => e.type === "ui_request_cleared" && e.id === "ui-pre-1"), "Pending ui_request must be cleared on abort");
  const stopStates = events.filter(e => e.type === "stop_state").map(e => e.state);
  assert.ok(stopStates.includes("cleaning"), `Expected cleaning stop_state, got ${JSON.stringify(stopStates)}`);
  assert.ok(stopStates.includes("done"), `Expected done stop_state, got ${JSON.stringify(stopStates)}`);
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

