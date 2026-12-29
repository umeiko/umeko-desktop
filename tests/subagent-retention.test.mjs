import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createJiti } from "../runtime/node_modules/jiti/lib/jiti.mjs";

test("completed child retention uses short defaults and preserves saved overrides", async () => {
  const cwd = mkdtempSync(join(tmpdir(), "subagent-retention-"));
  try {
    const agentDir = join(cwd, "agent");
    mkdirSync(agentDir);
    const jiti = createJiti(import.meta.url, { moduleCache: false, tryNative: false, fsCache: false });
    const { SettingsManager } = await jiti.import(new URL("../runtime/subagent-settings.mjs", import.meta.url).href);
    const settings = new SettingsManager({ cwd, agentDir, emit() {} });

    settings.load();
    assert.equal(settings.consumedSessionRetentionMinutes, 1);
    assert.equal(settings.unconsumedSessionRetentionMinutes, 1);
    assert.equal(settings.maxConcurrent, Number.MAX_SAFE_INTEGER);
    assert.equal(settings.abortAllOnInterrupt, false);

    const file = join(agentDir, "subagents.json");
    const saved = JSON.stringify({ consumedSessionRetentionMinutes: 7, unconsumedSessionRetentionMinutes: 12,
      maxConcurrent: 2, abortAllOnInterrupt: true });
    writeFileSync(file, saved);
    settings.load();
    assert.equal(settings.consumedSessionRetentionMinutes, 7);
    assert.equal(settings.unconsumedSessionRetentionMinutes, 12);
    assert.equal(settings.abortAllOnInterrupt, false, "Desktop Stop belongs to the main agent");
    assert.equal(settings.maxConcurrent, 2);
    assert.equal(readFileSync(file, "utf8"), saved);

    writeFileSync(file, JSON.stringify({ consumedSessionRetentionMinutes: 5, maxConcurrent: 2 }));
    settings.load();
    assert.equal(settings.consumedSessionRetentionMinutes, 5);
    assert.equal(settings.unconsumedSessionRetentionMinutes, 1);
    assert.equal(settings.maxConcurrent, 2);
  } finally {
    rmSync(cwd, { recursive: true, force: true });
  }
});
