import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, rmSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { once } from "node:events";
import { fileURLToPath } from "node:url";

function startBridgeFixture(t) {
  const root = mkdtempSync(join(tmpdir(), "umeko-titles-"));
  const agentDir = join(root, "agent"), sessionDir = join(root, "sessions");
  for (const dir of [agentDir, sessionDir]) mkdirSync(dir);
  const server = createServer();
  const bridge = fileURLToPath(new URL("../runtime/releases/coding-1.5.2/bridge.mjs", import.meta.url));
  assert.deepEqual(readFileSync(bridge), readFileSync(new URL("../runtime/bridge.mjs", import.meta.url)));
  const child = spawn(process.execPath, [bridge], { cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"] });
  const send = data => child.stdin.write(JSON.stringify(data) + "\n");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const seen = [];
  async function until(type, { allowDone = false } = {}) {
    while (true) {
      const line = await lines.next();
      assert.ok(!line.done);
      const event = JSON.parse(line.value);
      seen.push(event);
      assert.notEqual(event.type, "error", event.message);
      if (event.type === type) return event;
      if (!allowDone && event.type === "done") assert.fail("Unexpected end of turn before " + type);
    }
  }
  t.after(async () => {
    server.closeAllConnections();
    server.close();
    if (child.exitCode === null) {
      send({ type: "shutdown" });
      await once(child, "exit");
    }
    rmSync(root, { recursive: true, force: true, maxRetries: 5 });
  });
  return { root, agentDir, sessionDir, server, child, send, until, seen };
}

test("Pi persists an automatic title during an unfinished reply", { timeout: 30000 }, async t => {
  const { root, agentDir, sessionDir, server, send, until } = startBridgeFixture(t);
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const request = once(server, "request");
  send({
    type: "prompt", workspace: root, defaultCwd: root, agentDir, sessionDir, model: "fixture",
    models: [{ id: "fixture", contextWindow: 128000 }], gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    agent: {}, titleKey: "key", text: "What is in the log?", fallbackTitle: "What is in the log?",
  });
  const { session, titleFile } = await until("session");
  assert.equal(session.title, "What is in the log?");
  assert.ok(titleFile);
  const [req, res] = await request;
  req.resume();
  res.writeHead(200, { "Content-Type": "text/event-stream" });
  res.write('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Reading "},"finish_reason":null}]}\n\n');
  await until("delta");
  const title = { type: "auto-title", key: "key", file: titleFile, id: session.id, expected: session.title, title: "Log contents" };
  send({ ...title, id: "wrong" });
  send(title);
  assert.deepEqual(await until("auto-title"), title);
  res.end('data: {"choices":[{"index":0,"delta":{"content":"logs"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  assert.equal((await until("state")).session.title, title.title);
  await until("done");
  const rows = readFileSync(titleFile, "utf8").trim().split("\n").map(line => JSON.parse(line));
  assert.equal(rows.filter(row => row.type === "session_info").at(-1).name, title.title);
});

test("Non-blocking rename succeeds while executing, persists to JSONL, and blocks late auto-title", { timeout: 30000 }, async t => {
  const { root, agentDir, sessionDir, server, send, until, seen } = startBridgeFixture(t);
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const request = once(server, "request");
  send({
    type: "prompt", workspace: root, defaultCwd: root, agentDir, sessionDir, model: "fixture",
    models: [{ id: "fixture", contextWindow: 128000 }], gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    agent: {}, titleKey: "key-running", text: "Investigate slow SQL queries", fallbackTitle: "Investigate slow SQL queries",
  });
  const { session, titleFile } = await until("session");
  const [req, res] = await request;
  req.resume();
  res.writeHead(200, { "Content-Type": "text/event-stream" });
  res.write('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Checking "},"finish_reason":null}]}\n\n');
  await until("delta");

  // Rename while the turn is actively streaming (executing === true).
  send({ type: "rename", id: session.id, key: "key-running", title: "  Production\nSQL\tAudit  ", nonBlocking: true });
  const renamed = await until("rename");
  assert.equal(renamed.ok, true);
  assert.equal(renamed.id, session.id);
  assert.equal(renamed.title, "Production SQL Audit");

  // A late auto-title (whether expecting the old title or even the new manual title) MUST be rejected.
  send({ type: "auto-title", key: "key-running", file: titleFile, id: session.id, expected: session.title, title: "Late Auto Old" });
  send({ type: "auto-title", key: "key-running", file: titleFile, id: session.id, expected: "Production SQL Audit", title: "Late Auto New" });

  // Finish the active stream uninterrupted and verify final state + JSONL keep the manual rename.
  res.end('data: {"choices":[{"index":0,"delta":{"content":"index usage."},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  const finalState = await until("state");
  assert.equal(finalState.session.title, "Production SQL Audit");
  await until("done");
  assert.equal(seen.some(ev => ev.type === "auto-title"), false);
  const rows = readFileSync(titleFile, "utf8").trim().split("\n").map(line => JSON.parse(line));
  assert.equal(rows.filter(row => row.type === "session_info").at(-1).name, "Production SQL Audit");

  // A subsequent turn with titleKey must NOT re-enable auto-title for this manually renamed session.
  const request2 = once(server, "request");
  send({
    type: "prompt", model: "fixture", titleKey: "key-turn2", text: "Next follow-up turn", fallbackTitle: "Production SQL Audit",
  });
  const session2 = await until("session");
  assert.equal(session2.titleFile, false);
  const [req2, res2] = await request2;
  req2.resume();
  res2.writeHead(200, { "Content-Type": "text/event-stream" });
  res2.write('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Done"},"finish_reason":null}]}\n\n');
  await until("delta");
  send({ type: "auto-title", key: "key-turn2", file: titleFile, id: session.id, expected: "Production SQL Audit", title: "Should Not Overwrite" });
  res2.end('data: {"choices":[{"index":0,"delta":{"content":"."},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  const finalState2 = await until("state");
  assert.equal(finalState2.session.title, "Production SQL Audit");
  await until("done");
  assert.equal(seen.some(ev => ev.type === "auto-title"), false);
});

test("Backfill auto-title succeeds on turn 2 when turn 1 never produced a title", { timeout: 30000 }, async t => {
  const { root, agentDir, sessionDir, server, send, until } = startBridgeFixture(t);
  server.listen(0, "127.0.0.1");
  await once(server, "listening");

  // Turn 1: no auto-title sent (simulates attachment-only or failed turn-1 title generation).
  const req1Promise = once(server, "request");
  send({
    type: "prompt", workspace: root, defaultCwd: root, agentDir, sessionDir, model: "fixture",
    models: [{ id: "fixture", contextWindow: 128000 }], gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    agent: {}, text: "screenshot.png", fallbackTitle: "screenshot.png",
  });
  const session1 = await until("session");
  assert.equal(session1.session.title, "screenshot.png");
  const [req1, res1] = await req1Promise;
  req1.resume();
  res1.writeHead(200, { "Content-Type": "text/event-stream" });
  res1.end('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Received image."},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  assert.equal((await until("state")).session.title, "screenshot.png");
  await until("done");

  // Turn 2: re-arms titleKey for backfill and persists concise summary title.
  const req2Promise = once(server, "request");
  send({
    type: "prompt", model: "fixture", titleKey: "backfill-key", text: "Help fix the OOM error in this screenshot",
    fallbackTitle: "screenshot.png",
  });
  const { session: session2, titleFile } = await until("session");
  assert.equal(session2.title, "screenshot.png");
  assert.ok(titleFile);
  const [req2, res2] = await req2Promise;
  req2.resume();
  res2.writeHead(200, { "Content-Type": "text/event-stream" });
  res2.write('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Analyzing "},"finish_reason":null}]}\n\n');
  await until("delta");
  const backfill = {
    type: "auto-title", key: "backfill-key", file: titleFile, id: session2.id,
    expected: "screenshot.png", title: "Fix screenshot OOM error",
  };
  send(backfill);
  assert.deepEqual(await until("auto-title"), backfill);
  res2.end('data: {"choices":[{"index":0,"delta":{"content":"OOM."},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  assert.equal((await until("state")).session.title, "Fix screenshot OOM error");
  await until("done");
  const rows = readFileSync(titleFile, "utf8").trim().split("\n").map(line => JSON.parse(line));
  assert.equal(rows.filter(row => row.type === "session_info").at(-1).name, "Fix screenshot OOM error");
});

test("Rename arriving during cold init wins over fallbackTitle without error", { timeout: 30000 }, async t => {
  const { root, agentDir, sessionDir, server, send, until } = startBridgeFixture(t);
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const reqPromise = once(server, "request");
  // Send prompt + immediate non-blocking rename back-to-back before init() resolves.
  send({
    type: "prompt", workspace: root, defaultCwd: root, agentDir, sessionDir, model: "fixture",
    models: [{ id: "fixture", contextWindow: 128000 }], gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    agent: {}, titleKey: "cold-key", text: "Initial cold prompt text", fallbackTitle: "Initial cold prompt text",
  });
  send({ type: "rename", id: "", key: "cold-key", title: "Renamed During Cold Init", nonBlocking: true });
  const renamed = await until("rename");
  assert.equal(renamed.ok, true);
  assert.equal(renamed.title, "Renamed During Cold Init");
  const sessionEvent = await until("session");
  assert.equal(sessionEvent.session.title, "Renamed During Cold Init");
  assert.equal(sessionEvent.titleFile, false);
  const [req, res] = await reqPromise;
  req.resume();
  res.writeHead(200, { "Content-Type": "text/event-stream" });
  res.end('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Ready."},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  assert.equal((await until("state")).session.title, "Renamed During Cold Init");
  await until("done");
});

test("Bridge rejects control characters and mismatched session IDs on rename with title echoed", { timeout: 30000 }, async t => {
  const { root, agentDir, sessionDir, server, send, until } = startBridgeFixture(t);
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const reqPromise = once(server, "request");
  send({
    type: "prompt", workspace: root, defaultCwd: root, agentDir, sessionDir, model: "fixture",
    models: [{ id: "fixture", contextWindow: 128000 }], gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    agent: {}, text: "Hello", fallbackTitle: "Hello",
  });
  await until("session");
  const [req, res] = await reqPromise;
  req.resume();
  res.writeHead(200, { "Content-Type": "text/event-stream" });
  res.write('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Hi"},"finish_reason":null}]}\n\n');
  await until("delta");

  // Control char \x0b must be rejected before whitespace collapsing and echo title.
  send({ type: "rename", id: "", key: "k1", title: "Bad\x0bTitle", nonBlocking: true });
  const badCtrl = await until("rename");
  assert.equal(badCtrl.ok, false);
  assert.equal(badCtrl.title, "Bad\x0bTitle");

  // Session ID mismatch must return ok:false with title echoed.
  send({ type: "rename", id: "wrong-session-id", key: "k1", title: "Mismatch Title", nonBlocking: true });
  const mismatch = await until("rename");
  assert.equal(mismatch.ok, false);
  assert.equal(mismatch.title, "Mismatch Title");

  res.end('data: {"choices":[{"index":0,"delta":{"content":"!"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  assert.equal((await until("state")).session.title, "Hello");
  await until("done");
});

test("External Pi bridge persists non-blocking rename via set_session_name RPC and reports failures", { timeout: 30000 }, async t => {
  const root = mkdtempSync(join(tmpdir(), "umeko-ext-rename-"));
  const fakeCli = join(root, "fake-pi.mjs");
  const wrapper = join(root, process.platform === "win32" ? "fake-pi.cmd" : "fake-pi.sh");
  const { writeFileSync, chmodSync } = await import("node:fs");
  writeFileSync(fakeCli, `
import { createInterface } from "node:readline";
let sessionName = "Initial Ext";
const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", line => {
  const cmd = JSON.parse(line);
  if (cmd.type === "get_state") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_state", success: true, data: { sessionId: "ext-sess-1", sessionFile: "ext.jsonl", sessionName, model: { provider: "ext", id: "m1" }, thinkingLevel: "off" } }));
  } else if (cmd.type === "get_available_models") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_models", success: true, data: [{ provider: "ext", id: "m1", name: "m1", input: ["text"] }] }));
  } else if (cmd.type === "get_available_thinking_levels") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_thinking_levels", success: true, data: ["off"] }));
  } else if (cmd.type === "set_session_name") {
    if (cmd.name === "FAIL_RPC") {
      console.log(JSON.stringify({ type: "response", id: cmd.id, command: "set_session_name", success: false, error: "RPC rejected" }));
    } else {
      sessionName = cmd.name;
      console.log(JSON.stringify({ type: "response", id: cmd.id, command: "set_session_name", success: true, data: { name: sessionName } }));
    }
  }
});
rl.on("close", () => process.exit(0));
`, "utf8");
  if (process.platform === "win32") {
    writeFileSync(wrapper, `@echo off\r\n"${process.execPath}" "${fakeCli}" %*\r\n`, "utf8");
  } else {
    writeFileSync(wrapper, `#!/usr/bin/env sh\nexec "${process.execPath}" "${fakeCli}" "$@"\n`, "utf8");
    chmodSync(wrapper, 0o755);
  }
  const extBridge = fileURLToPath(new URL("../runtime/external-pi-bridge.mjs", import.meta.url));
  const child = spawn(process.execPath, [extBridge], { cwd: tmpdir(), windowsHide: true, stdio: ["pipe", "pipe", "inherit"] });
  const send = data => child.stdin.write(JSON.stringify(data) + "\n");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  async function until(type) {
    while (true) {
      const line = await lines.next();
      assert.ok(!line.done);
      const event = JSON.parse(line.value);
      if (event.type === type) return event;
    }
  }
  t.after(async () => {
    if (child.exitCode === null) {
      send({ type: "shutdown" });
      await once(child, "exit");
    }
    rmSync(root, { recursive: true, force: true, maxRetries: 20, retryDelay: 50 });
  });
  send({ type: "warm", externalPiPath: wrapper, workspace: root, defaultCwd: root, dataDir: root });
  const ready = await until("ready");
  assert.equal(ready.session.id, "ext-sess-1");

  send({ type: "rename", id: "ext-sess-1", key: "k-ext", title: "  External\nLive  Title  ", nonBlocking: true });
  const okEvent = await until("rename");
  assert.equal(okEvent.ok, true);
  assert.equal(okEvent.title, "External Live Title");

  send({ type: "rename", id: "ext-sess-1", key: "k-ext", title: "FAIL_RPC", nonBlocking: true });
  const failEvent = await until("rename");
  assert.equal(failEvent.ok, false);
  assert.equal(failEvent.title, "FAIL_RPC");
  assert.match(failEvent.error, /RPC rejected/);
});
