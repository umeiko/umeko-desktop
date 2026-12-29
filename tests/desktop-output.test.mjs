import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { boundedState } from "../runtime/desktop-output.mjs";

test("state accounts for escaped JSON, UTF-8 and the whole envelope before adding metadata", () => {
  const mcp = { structuredContent: "🌙".repeat(16000) };
  const large = "\0".repeat(2 * 1024 * 1024 - 1000);
  const state = { type: "state", leafId: "leaf", tree: [], sessions: [], resources: {},
    messages: [{ text: large }, { text: "latest", tools: [{ id: "call", mcp }] }] };
  const reduced = boundedState(state, 2);
  assert.equal(reduced.messages.length, 2);
  assert.equal(reduced.messages[1].tools[0].mcp, undefined);
  assert.ok(Buffer.byteLength(JSON.stringify(reduced) + "\n") <= 12 * 1024 * 1024);
  const overflow = boundedState({ ...state, resources: { text: "🌙".repeat(4096) } }, 2);
  assert.deepEqual(overflow.indexedHistory, { leafId: "leaf", totalMessages: 2 });
  assert.deepEqual(overflow.messages.map(row => row.text), ["latest"]);
});

const moduleURL = new URL("../runtime/desktop-output.mjs", import.meta.url);
const delta = text => ({ type: "delta", text });
const lines = data => data.trimEnd().split("\n").map(line => JSON.parse(line));

// A child owns the singleton and its open spool descriptor, just like a Pi worker.
function run(t, body, { stdout = false, status = 0, wake = false } = {}) {
  const env = { ...process.env };
  if (wake) env.UMEKO_PI_OUTPUT_WAKE = "1";
  else delete env.UMEKO_PI_OUTPUT_WAKE;
  const dir = mkdtempSync(join(tmpdir(), "umeko-writer-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  if (stdout) delete env.UMEKO_PI_OUTPUT_DIR;
  else env.UMEKO_PI_OUTPUT_DIR = dir;
  const source = [
    'import { desktopEventWriter } from ' + JSON.stringify(moduleURL.href) + ';',
    'import assert from "node:assert/strict";',
    'import { readFileSync } from "node:fs";',
    'import childProcess from "node:child_process";',
    'import { syncBuiltinESMExports } from "node:module";',
    'import { PassThrough } from "node:stream";',
    'import { EventEmitter } from "node:events";',
    'import { createInterface } from "node:readline";',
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
  if (wake) assert.equal(result.stdout, "\0umeko-wake-v1\0\0");
  else if (!stdout) assert.equal(result.stdout, "");
  if (status !== 74) return lines(stdout ? result.stdout : readFileSync(join(dir, "0"), "utf8"));
}

test("native stream identity is snapshotted, never serialized or combined across boundaries", t => {
  run(t, () => {
    const update = { contentIndex: 0, partial: { timestamp: 10, responseId: "private" } };
    const source = { type: "message_update", assistantMessageEvent: update, message: { id: "m" } };
    const push = text => emit(delta(text), undefined, source);
    for (const [owner, field, value] of [[update, "contentIndex", 1], [source, "turnId", "t"],
      [source.message, "id", "n"], [update.partial, "timestamp", 11], [update.partial, "responseId", "r"],
      [update, "messageId", "m2"], [source, "sessionId", "s"], [source, "messageId", "m3"]]) {
      push("a");
      push("b");
      push("c");
      owner[field] = value;
      push("d");
      assert.deepEqual(read().slice(-3), [delta("a"), { ...delta("bc"), _umekoChunkSizes: [1, 1] }, delta("d")]);
      emit.flush();
    }
    assert.ok(!readFileSync(path, "utf8").includes("private"));
    const anonymous = { event: { contentIndex: 0 } };
    for (const text of "xyz") emit(delta(text), undefined, anonymous);
    assert.deepEqual(read().slice(-3), ["x", "y", "z"].map(delta));
  });
});

test("interrupts and uncaught exceptions flush before other observers run", t => {
  run(t, () => {
    for (const name of ["SIGINT", "SIGTERM", "uncaughtExceptionMonitor"]) {
      emit(delta("first"));
      emit(delta(name));
      process.once(name, () => assert.deepEqual(read().at(-1), delta(name)));
      process.emit(name);
    }
  });
  assert.deepEqual(run(t, () => {
    emit(delta("first"));
    emit(delta("last"));
    process.emit("SIGINT");
  }, { status: 130 }), [delta("first"), delta("last")]);
});

test("external Pi drains late stdout, including a final unterminated line, before exit", t => {
  const events = run(t, async () => {
    // Model the legal ordering exit -> last pipe data -> close deterministically.
    const proc = Object.assign(new EventEmitter(), {
      stdin: new PassThrough(), stdout: new PassThrough(), stderr: new PassThrough(),
    });
    childProcess.spawn = () => proc;
    syncBuiltinESMExports();
    Object.defineProperty(process, "stdin", { value: new PassThrough() });
    await import(externalBridge);
    const send = event => proc.stdout.write(JSON.stringify(event) + "\n");
    proc.stdin.on("data", chunk => {
      const cmd = JSON.parse(chunk);
      send({ type: "response", id: cmd.id, success: true, data: {} });
      if (cmd.type !== "get_available_thinking_levels") return;
      setImmediate(() => {
        const token = (id, delta, contentIndex = 0) => ({ type: "message_update", messageId: id,
          event: { type: "text_delta", contentIndex, delta } });
        for (const s of "abc") send(token("one", s));
        send(token("one", "d", 1));
        send(token("one", "e", 1));
        send(token("two", "f", 1));
        send({ type: "message_update", messageId: "two", event: { type: "thinking_delta", delta: "h" } });
        send({ type: "message_update", event: { type: "toolcall_delta" } });
        send(token("one", "g"));
        send({ type: "message_end", messageId: "one", message: { role: "assistant" } });
        send({ type: "message_end", messageId: "two", message: { role: "assistant" } });
        send(token(undefined, "legacy"));
        send({ type: "message_end", message: { role: "assistant", timestamp: 42 } });
        proc.stderr.write("private-diagnostic");
        proc.emit("exit", 1, null);
        send(token("three", "x"));
        proc.stdout.end(JSON.stringify(token("three", "y")));
        proc.stdout.once("end", () => proc.emit("close", 1, null));
      });
    });
    process.stdin.emit("data", Buffer.from(JSON.stringify({ type: "warm", workspace: join(path, ".."),
      externalPiPath: "fixture" }) + "\n"));
  });
  assert.deepEqual(events.filter(e => e.type === "delta").map(e => e.text), ["a", "bc", "d", "e", "f", "g", "legacy", "x", "y"]);
  assert.deepEqual(events.filter(e => e.type === "message").map(e => [e.text, e.thinking]),
    [["abcdeg", ""], ["f", "h"], ["legacy", ""]]);
  assert.equal(events.at(-1).type, "exit");
  assert.ok(!JSON.stringify(events).includes("private-diagnostic"));
});

test("desktop EOF lets a real child finish its final burst on stdin close", t => {
  const events = run(t, async () => {
    const spawn = childProcess.spawn;
    const input = new PassThrough();
    Object.defineProperty(process, "stdin", { value: input });
    // Substitute the CLI invocation only. Both directions use real OS pipes.
    childProcess.spawn = (_file, _args, options) => {
      const proc = spawn(process.execPath, ["-e", [
        'const rl = require("node:readline").createInterface({ input: process.stdin });',
        'rl.on("line", line => { const {id, type} = JSON.parse(line);',
        '  console.log(JSON.stringify({ type: "response", id, command: type, data: {} })); });',
        'rl.on("close", () => { for (const delta of "end") console.log(JSON.stringify({',
        '  type: "message_update", messageId: "m", event: {type: "text_delta", contentIndex: 0, delta} })); });',
      ].join("\n")], { ...options, shell: false });
      createInterface({ input: proc.stdout }).on("line", line => {
        if (JSON.parse(line).command === "get_available_thinking_levels") setImmediate(() => input.end());
      });
      return proc;
    };
    syncBuiltinESMExports();
    await import(externalBridge);
    input.write(JSON.stringify({ type: "warm", workspace: join(path, ".."), externalPiPath: "fixture" }) + "\n");
  });
  assert.equal(events.filter(e => e.type === "delta").map(e => e.text).join(""), "end");
});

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
      "toolcall_start", "toolcall_delta", "tool_execution_start", "subagent_event", "agent_end",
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

test("external bridge drains before acknowledging stop and abort without a child", t => {
  const events = run(t, async () => {
    Object.defineProperty(process, "stdin", { value: new PassThrough() });
    await import(externalBridge);
    for (const type of ["stop", "abort"]) {
      emit(delta("head"));
      emit(delta(type));
      process.stdin.emit("data", Buffer.from(JSON.stringify({ type }) + "\n"));
      assert.deepEqual(read().slice(-3), [
        delta(type), { type: "stop_state", state: "cleaning" },
        { type: "stop_state", state: "done", remaining: [], unconfirmed: false },
      ]);
      await nextTurn();
    }
    emit(delta("last"));
    emit(delta("tail"));
    process.stdin.emit("data", Buffer.from('{"type":"shutdown"}\n'));
  });
  const stopped = [
    { type: "stop_state", state: "cleaning" },
    { type: "stop_state", state: "done", remaining: [], unconfirmed: false },
  ];
  assert.deepEqual(events, [delta("head"), delta("stop"), ...stopped,
    delta("head"), delta("abort"), ...stopped, delta("last"), delta("tail")]);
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

test("wakeup bytes are coalesced and never contain event data", t => {
  const events = run(t, () => {
    assert.equal(process.env.UMEKO_PI_OUTPUT_WAKE, undefined);
    for (let i = 0; i < 512; ++i) emit({ type: "tool", i });
  }, { wake: true });
  assert.deepEqual(events.map(e => e.i), Array.from({length: 512}, (_, i) => i));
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
