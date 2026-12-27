import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const moduleURL = new URL("../runtime/desktop-output.mjs", import.meta.url);
const delta = text => ({ type: "delta", text });
const lines = data => data.trimEnd().split("\n").map(line => JSON.parse(line));

// A child owns the singleton and its open spool descriptor, just like a Pi worker.
function run(t, body, { stdout = false, status = 0 } = {}) {
  const env = { ...process.env };
  const dir = mkdtempSync(join(tmpdir(), "umeko-writer-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  if (stdout) delete env.UMEKO_PI_OUTPUT_DIR;
  else env.UMEKO_PI_OUTPUT_DIR = dir;
  const source = [
    'import { desktopEventWriter } from ' + JSON.stringify(moduleURL.href) + ';',
    'import assert from "node:assert/strict";',
    'import { readFileSync } from "node:fs";',
    'import { join } from "node:path";',
    'import { setImmediate as nextTurn } from "node:timers/promises";',
    'const path = join(process.env.UMEKO_PI_OUTPUT_DIR || ".", "0");',
    'const delta = ' + delta.toString() + ';',
    'const lines = ' + lines.toString() + ';',
    'const read = () => lines(readFileSync(path, "utf8"));',
    'const emit = desktopEventWriter();',
    'const externalBridge = ' + JSON.stringify(new URL("external-pi-bridge.mjs", moduleURL).href) + ';',
    'assert.equal(process.env.UMEKO_PI_OUTPUT_DIR, undefined);',
    'await (' + body.toString() + ')()',
  ].join("\n");
  const result = spawnSync(process.execPath, ["--input-type=module", "-e", source],
    { env, encoding: "utf8", windowsHide: true, timeout: 10000 });
  assert.equal(result.status, status, result.stderr);
  assert.equal(result.stderr, "");
  if (!stdout) assert.equal(result.stdout, "");
  if (status === 0) return lines(stdout ? result.stdout : readFileSync(join(dir, "0"), "utf8"));
}

test("first token and each isolated token are synchronous, partial burst drains next turn", t => {
  const events = run(t, async () => {
    for (const token of ["首", "🙂", "a"]) {
      emit(delta(token));
      assert.deepEqual(read().at(-1), delta(token));
      await nextTurn();
    }
    emit(delta("x"));
    emit(delta("👩‍💻"));
    emit(delta("e\u0301"));
    assert.deepEqual(read().at(-1), delta("x"));
    await nextTurn();
    assert.deepEqual(read().at(-1), { ...delta("👩‍💻e\u0301"), _umekoChunkSizes: [3, 2] });
  });
  assert.equal(events.length, 5);
});

test("one shared writer, at most eight chunks, no mutation or trailing loss on explicit exit", t => {
  const events = run(t, () => {
    const observer = desktopEventWriter();
    assert.equal(emit, observer);
    const event = delta("0");
    for (let i = 0; i < 20; i++) {
      event.text = String(i);
      (i % 2 ? observer : emit)(event);
    }
    assert.equal(read().length, 3);
    process.exit(0);
  });
  assert.deepEqual(events.map(e => e._umekoChunkSizes?.length || 1), [1, 8, 8, 3]);
  assert.equal(events.map(e => e.text).join(""), Array.from({ length: 20 }, (_, i) => i).join(""));
});

test("all control, tool, thinking, retry and session boundaries drain synchronously", t => {
  run(t, () => {
    for (const type of ["tool_call", "tool_result", "tool", "thinking_delta", "message_end",
      "turn_end", "network_retry", "error", "stop", "abort", "session", "done", "exit"]) {
      emit(delta("a"));
      emit(delta("b"));
      emit(delta("c"));
      const boundary = { type, text: type };
      emit(boundary);
      assert.deepEqual(read().slice(-3), [delta("a"), { ...delta("bc"), _umekoChunkSizes: [1, 1] }, boundary]);
    }
  });
});

test("silent cancel or switch drains before side effects and restarts first-token delivery", t => {
  run(t, () => {
    for (const id of ["old", "new", "after abort"]) {
      emit(delta(id));
      assert.deepEqual(read().at(-1), delta(id));
      emit(delta("tail"));
      emit.flush();
      assert.deepEqual(read().at(-1), delta("tail"));
    }
  });
});

test("callbacks observe their own write before reentrant events", t => {
  const events = run(t, () => {
    emit(delta("first"));
    emit(delta("pending"));
    emit(delta("callback"), () => {
      assert.deepEqual(read(), ["first", "pending", "callback"].map(delta));
      emit(delta("nested"));
      assert.deepEqual(read().at(-1), delta("nested"));
    });
    emit({ type: "done" });
  });
  assert.deepEqual(events, [...["first", "pending", "callback", "nested"].map(delta), { type: "done" }]);
});

test("external bridge drains on incoming stop and abort even without a reply", t => {
  const events = run(t, async () => {
    await import(externalBridge);
    for (const type of ["stop", "abort"]) {
      emit(delta("head"));
      emit(delta(type));
      process.stdin.emit("data", Buffer.from(JSON.stringify({ type }) + "\n"));
      assert.deepEqual(read().at(-1), delta(type));
    }
    emit(delta("last"));
    emit(delta("tail"));
    process.stdin.emit("data", Buffer.from('{"type":"shutdown"}\n'));
  });
  assert.deepEqual(events, ["head", "stop", "head", "abort", "last", "tail"].map(delta));
});

test("metadata, non-strings, unpaired surrogates, large chunks and custom serialization pass through", t => {
  run(t, () => {
    for (const event of [{ ...delta("a"), sessionId: "other" }, { ...delta("b"), id: undefined },
      delta(""), delta(null), delta(123), delta("\ud800"), delta("\udc00"), delta("💡".repeat(2500)),
      { ...delta("private"), toJSON: () => delta("[redacted]") }]) {
      emit(delta("first"));
      emit(delta("tail"));
      emit(event);
      assert.deepEqual(read().slice(-3), [delta("first"), delta("tail"), JSON.parse(JSON.stringify(event))]);
    }
    assert.ok(!readFileSync(path, "utf8").includes("private"));
  });
});

test("stdout remains one event per call", t => {
  assert.deepEqual(run(t, () => {
    for (const s of ["1", "2", "3"]) emit(delta(s));
  }, { stdout: true }), ["1", "2", "3"].map(delta));
});

test("oversized events retain the failure exit code without printing payloads", t => {
  run(t, () => {
    emit(delta("first"));
    emit(delta("tail"));
    emit(delta("x".repeat(16 * 1024 * 1024)));
  }, { status: 74 });
});
