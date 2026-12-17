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

test("Pi persists an automatic title during an unfinished reply", { timeout: 30000 }, async t => {
  const root = mkdtempSync(join(tmpdir(), "umeko-titles-"));
  const agentDir = join(root, "agent"), sessionDir = join(root, "sessions");
  for (const dir of [agentDir, sessionDir]) mkdirSync(dir);
  const server = createServer();
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const bridge = fileURLToPath(new URL("../runtime/releases/coding-1.5.2/bridge.mjs", import.meta.url));
  assert.deepEqual(readFileSync(bridge), readFileSync(new URL("../runtime/bridge.mjs", import.meta.url)));
  const child = spawn(process.execPath, [bridge], { cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"] });
  const send = data => child.stdin.write(JSON.stringify(data) + "\n");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  async function until(type) {
    while (true) {
      const line = await lines.next();
      assert.ok(!line.done);
      const event = JSON.parse(line.value);
      assert.notEqual(event.type, "error", event.message);
      if (event.type === type) return event;
      if (event.type === "done") assert.fail("Unexpected end of turn before " + type);
    }
  }
  t.after(async () => {
    server.closeAllConnections();
    server.close();
    if (child.exitCode === null) {
      send({type: "shutdown"});
      await once(child, "exit");
    }
    rmSync(root, { recursive: true, force: true, maxRetries: 5 });
  });
  const request = once(server, "request");
  send({type: "prompt", workspace: root, defaultCwd: root, agentDir, sessionDir, model: "fixture",
    models: [{id: "fixture", contextWindow: 128000}], gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    agent: {}, titleKey: "key", text: "What is in the log?", fallbackTitle: "What is in the log?"});
  const { session, titleFile } = await until("session");
  assert.equal(session.title, "What is in the log?");
  assert.ok(titleFile);
  const [req, res] = await request;
  req.resume();
  res.writeHead(200, {"Content-Type": "text/event-stream"});
  res.write('data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Reading "},"finish_reason":null}]}\n\n');
  await until("delta");
  const title = {type: "auto-title", key: "key", file: titleFile, id: session.id, expected: session.title, title: "Log contents"};
  send({...title, id: "wrong"});
  send(title);
  assert.deepEqual(await until("auto-title"), title);
  res.end('data: {"choices":[{"index":0,"delta":{"content":"logs"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
  assert.equal((await until("state")).session.title, title.title);
  await until("done");
  const rows = readFileSync(titleFile, "utf8").trim().split("\n").map(line => JSON.parse(line));
  assert.equal(rows.filter(row => row.type === "session_info").at(-1).name, title.title);
});
