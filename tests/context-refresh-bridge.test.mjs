import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const source = new URL("../runtime/bridge.mjs", import.meta.url);
const bridge = new URL("../runtime/releases/coding-1.5.2/bridge.mjs", import.meta.url);
const probe = new URL("fixtures/context-refresh-events.mjs", import.meta.url);

test("the bridge refreshes context for appended entries that can change model messages", { timeout: 30000 }, async t => {
  assert.deepEqual(readFileSync(bridge), readFileSync(source), "Prepare the changed bridge before testing");
  const dir = mkdtempSync(join(tmpdir(), "umeko-context-refresh-"));
  const child = spawn(process.execPath, ["--import", probe.href, fileURLToPath(bridge)], {
    cwd: dir, stdio: ["pipe", "pipe", "pipe", "ipc"], windowsHide: true,
  });
  let stderr = "";
  child.stderr.on("data", chunk => { stderr += chunk; });
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      const exited = once(child, "exit");
      if (child.connected) child.disconnect();
      child.stdin.end();
      await exited;
    }
    rmSync(dir, { recursive: true, force: true });
  });
  child.stdin.write(JSON.stringify({ type: "inspect", gateway: "http://127.0.0.1:1/", token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir: join(dir, "agent"), sessionDir: join(dir, "sessions"),
    model: "test-model", models: [{ id: "test-model", contextWindow: 128000 }], agent: { safeMode: true },
  }) + "\n");
  const lines = createInterface({ input: child.stdout });
  let ready = false;
  for await (const line of lines) {
    const event = JSON.parse(line);
    assert.notEqual(event.type, "error", event.message);
    if (event.type === "done") { ready = true; break; }
  }
  assert.ok(ready, stderr);
  const observed = async entry => {
    const response = once(child, "message");
    child.send({ type: "entry_appended", entry });
    return (await response)[0];
  };
  for (const customType of ["umeko-subagent", "umeko-subagent-context", "umeko-subagent-link", "umeko-subagent-model"]) {
    assert.deepEqual(await observed({ type: "custom", customType }), { refreshes: 0 }, customType);
  }
  for (const entry of [
    { type: "message", message: { role: "user", content: "test" } },
    { type: "custom_message", customType: "fixture", content: "test", display: false },
    { type: "branch_summary", summary: "test", fromId: "branch" },
    { type: "compaction", summary: "test", tokensBefore: 100 },
    { type: "context_edit" },
  ]) {
    assert.deepEqual(await observed(entry), { refreshes: 1 }, entry.type);
  }
  assert.deepEqual(await observed(undefined), { refreshes: 0 }, "missing entry");
  assert.deepEqual(await observed(null), { refreshes: 0 }, "null entry");
});
