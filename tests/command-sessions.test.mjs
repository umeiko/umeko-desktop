import assert from "node:assert/strict";
import { readFile, rm } from "node:fs/promises";
import { test } from "node:test";
import { toolFailureExtension } from "../runtime/tool-failures.mjs";
import { createBackgroundJobsExtension, createJobManager, DEFAULT_YIELD_MS } from "../runtime/background-jobs.mjs";

test("background commands keep interactive stdin while foreground commands start at EOF", async () => {
  const adapter = createBackgroundJobsExtension();
  const jobs = await adapter.getManager("owner");
  const chunks = [];
  try {
    const result = await adapter.foreground({
      sessionId: "owner", command: 'cat; printf "stdin closed\\n"',
      onData: chunk => chunks.push(chunk), cwd: process.cwd(),
    });
    assert.equal(result.exitCode, 0);
    assert.equal(result.commandSession, undefined);
    assert.match(Buffer.concat(chunks).toString(), /stdin closed/);
    const session = await jobs.start({
      command: 'printf "Confirm?\\n"; read -r answer; printf "answer=%s\\n" "$answer"',
      cwd: process.cwd(), stdinOpen: true,
    });
    assert.equal(session.status, "running");
    const other = await adapter.getManager("other");
    try { await assert.rejects(other.write(session.id, "y\n"), /Unknown/); }
    finally { await adapter.dispose("other"); await rm(other.directory, { recursive: true, force: true }); }
    await jobs.write(session.id, "y\n");
    assert.equal((await jobs.wait(session.id)).exitCode, 0);
    assert.match((await jobs.read(session.id)).stdout, /answer=y/);
    assert.match(await readFile(session.stdoutPath, "utf8"), /Confirm\?\nanswer=y/);
  } finally {
    await adapter.disposeAll();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("a fifteen-second command completes in the default foreground window", async t => {
  assert.ok(DEFAULT_YIELD_MS >= 20_000 && DEFAULT_YIELD_MS <= 30_000);
  const adapter = createBackgroundJobsExtension();
  t.after(() => adapter.dispose("medium", { removeDirectory: true }));
  const chunks = [];
  const result = await adapter.foreground({ sessionId: "medium", command: "sleep 15; printf done",
    onData: chunk => chunks.push(chunk) });
  assert.equal(result.exitCode, 0);
  assert.equal(result.commandSession, undefined);
  assert.equal(Buffer.concat(chunks).toString(), "done");
});

test("silent handoff warns without stopping and active streams reset inactivity", async t => {
  const adapter = createBackgroundJobsExtension();
  const jobs = await adapter.getManager("quiet");
  t.after(() => adapter.dispose("quiet", { removeDirectory: true }));
  const chunks = [];
  const { commandSession } = await adapter.foreground({ sessionId: "quiet", command: "sleep 30",
    yieldMs: 500, silentTimeoutMs: 200, onData: chunk => chunks.push(chunk) });
  assert.equal(commandSession.status, "running");
  assert.match(Buffer.concat(chunks).toString(), /No new stdout or stderr.*deadlock/);
  assert.ok(commandSession.silentMs >= 200);
  assert.match(jobs.status(commandSession.id).warning, /deadlock/);
  const quiet = await jobs.wait(commandSession.id, { timeoutMs: 1 });
  assert.equal(quiet.timedOut, true);
  assert.match(quiet.warning, /input prompt/);
  await jobs.kill(commandSession.id);

  for (const stream of ["1", "2"]) {
    const live = await jobs.start({ command: 'while read -r line; do printf x >&' + stream + '; done',
      stdinOpen: true, silentTimeoutMs: 300 });
    const silent = await jobs.wait(live.id, { timeoutMs: 400 });
    assert.ok(silent.warning);
    for (let i = 0; i < 6; i++) {
      await jobs.write(live.id, "tick\n");
      const active = await jobs.wait(live.id, { timeoutMs: 120 });
      assert.equal(active.status, "running");
      assert.equal(active.warning, undefined);
      assert.ok(active.lastOutputAt > silent.lastOutputAt);
    }
    assert.ok((await jobs.wait(live.id, { timeoutMs: 500 })).warning);
    assert.ok((await jobs.read(live.id)).warning);
    await jobs.kill(live.id);
  }
});

test("hard timeout takes precedence over a longer foreground wait", async t => {
  const adapter = createBackgroundJobsExtension();
  t.after(() => adapter.dispose("short", { removeDirectory: true }));
  await assert.rejects(adapter.foreground({ sessionId: "short", command: "sleep 10",
    timeout: 0.3, timeoutMs: 300, yieldMs: 90_000, onData() {} }), /timeout:0.3/);
});

test("repeated failures preserve JSON and reset on success, user input and session changes", () => {
  const handlers = {};
  toolFailureExtension({ on(name, handler) { handlers[name] = handler; } });
  const details = { code: 1 }, structuredContent = { error: "missing" };
  const content = [{ type: "text", text: JSON.stringify(structuredContent) }];
  const fail = (path = "file") => handlers.tool_result({ toolName: "read", input: { path },
    isError: true, details, structuredContent, content });
  assert.equal(fail(), undefined);
  assert.equal(fail(" file "), undefined);
  for (const attempt of [3, 4]) {
    const result = fail();
    assert.equal(result.content.length, 2, String(attempt));
    assert.deepEqual(JSON.parse(result.content[0].text), structuredContent);
    assert.match(result.content[1].text, /re-read.*different approach/);
    assert.equal(result.details, details);
    assert.equal(result.structuredContent, structuredContent);
    assert.equal(content.length, 1);
  }
  assert.equal(fail("other"), undefined);
  handlers.tool_result({ isError: false });
  assert.equal(fail(), undefined);
  assert.equal(fail(), undefined);
  handlers.message_start({ message: { role: "user" } });
  assert.equal(fail(), undefined);
  assert.equal(fail("other"), undefined);
  assert.equal(fail(), undefined);
  assert.ok(fail());
  handlers.session_start();
  assert.equal(fail(), undefined);
});

test("a long explicit timeout remains a hard deadline after yielding", async () => {
  const states = [];
  const adapter = createBackgroundJobsExtension({ onBackgroundChange: (id, job) => states.push({ id, job }) });
  const jobs = await adapter.getManager("deadline");
  try {
    const pending = adapter.foreground({
      sessionId: "deadline", command: "sleep 45", cwd: process.cwd(), onData() {},
      yieldMs: 1000, timeoutMs: 2500,
    });
    const launchDeadline = Date.now() + 5000;
    while (!jobs.list().length && Date.now() < launchDeadline) await new Promise(done => setTimeout(done, 10));
    const [foreground] = jobs.list();
    assert.ok(foreground);
    await assert.rejects(jobs.stopBackground(foreground.id), /foreground/);
    assert.deepEqual(states, []);
    const result = await pending;
    assert.equal(result.commandSession.status, "running");
    assert.equal(states[0].id, "deadline");
    assert.equal(states[0].job.id, result.commandSession.id);
    assert.equal(states[0].job.status, "running");
    await assert.rejects(jobs.write(result.commandSession.id, "y\n"), /Standard input is closed/);
    const completed = await jobs.wait(result.commandSession.id, { timeoutMs: 5000 });
    assert.equal(completed.status, "killed");
    assert.equal(completed.reason, "timeout");
    assert.deepEqual(states.map(({ job }) => [job.status, job.stopping]),
      [["running", false], ["running", true], ["killed", false]]);
  } finally {
    await adapter.disposeAll();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("a completed long command supplies its beginning and end without a session", async () => {
  const adapter = createBackgroundJobsExtension();
  const jobs = await adapter.getManager("large-result");
  const output = [];
  try {
    const result = await adapter.foreground({
      sessionId: "large-result", command: "printf 'FIRST\\n%070000d\\nLAST\\n' 0",
      onData: chunk => output.push(chunk), cwd: process.cwd(),
    });
    const preview = Buffer.concat(output);
    assert.equal(result.exitCode, 0);
    assert.equal(result.commandSession, undefined);
    assert.ok(preview.length <= 50 * 1024);
    assert.match(preview.toString(), /Total output lines: 3/);
    assert.match(preview.toString(), /FIRST[\s\S]*…[0-9]+ tokens truncated…[\s\S]*LAST/);
    assert.match(await readFile(result.outputPreview.fullOutputPath, "utf8"), /LAST/);
  } finally {
    await adapter.disposeAll();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("stopping a session turn kills foreground commands but keeps background jobs running", async () => {
  const adapter = createBackgroundJobsExtension();
  const jobs = await adapter.getManager("keep-bg");
  try {
    const bg = await jobs.start({ command: "sleep 30", cwd: process.cwd(), background: true });
    const fg = await jobs.start({ command: "sleep 30", cwd: process.cwd(), background: false });
    assert.equal(jobs.status(bg.id).status, "running");
    assert.equal(jobs.status(fg.id).status, "running");

    await adapter.stop("keep-bg", { includeBackground: false });

    assert.equal(jobs.status(fg.id).status, "killed");
    assert.equal(jobs.status(bg.id).status, "running");

    await jobs.stopBackground(bg.id);
    assert.equal(jobs.status(bg.id).status, "killed");
  } finally {
    await adapter.disposeAll();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});
