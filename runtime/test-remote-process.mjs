import assert from "node:assert/strict";
import test from "node:test";
import { remoteLoginEnvironment, restoreShellFunctions, runRemoteProcess } from "./remote-process.mjs";

const info = { platformOs: "linux", cwd: "file:///home/test", userHomeDir: "file:///home/test", shell: "/bin/bash" };
const output = (seq, text) => ({ seq, stream: "stdout", chunk: Buffer.from(text).toString("base64") });
const shellCommand = { argv: ["/bin/sh", "-c", "true"] };

test("remote process reads acknowledge the last received output sequence", async () => {
  const reads = [];
  const connection = {
    waitForReady: async () => ({ platformOs: "linux", cwd: "file:///home/test", userHomeDir: "file:///home/test" }),
    async rpc(method, params) {
      if (method === "process/start") return {};
      assert.equal(method, "process/read");
      reads.push(params.afterSeq);
      if (reads.length === 1) return { chunks: [output(1, "first\n")], nextSeq: 2 };
      return {
        chunks: params.afterSeq < 2 ? [output(2, "last\n")] : [],
        nextSeq: 4, exited: true, exitCode: 7, closed: true,
      };
    },
  };
  const result = await runRemoteProcess(connection, "linux", { argv: ["/bin/sh", "-c", "true"] });
  assert.deepEqual(reads, [null, 1, 2]);
  assert.equal(result.stdout, "first\nlast\n");
  assert.equal(result.exitCode, 7);
});

test("foreground processes drain several retained pages after the exit event", async () => {
  const payload = ["a".repeat(65536), "b".repeat(65536), "last\n"];
  const connection = {
    waitForReady: async () => info,
    async rpc(method, { afterSeq, maxBytes }) {
      if (method === "process/start") return {};
      assert.equal(method, "process/read");
      assert.equal(maxBytes, 65536);
      const offset = afterSeq ?? 0;
      return { chunks: offset < payload.length ? [output(offset + 1, payload[offset])] : [],
        exited: true, closed: true, exitCode: 7 };
    },
  };
  const result = await runRemoteProcess(connection, "linux", shellCommand);
  assert.equal(result.stdout.length, 131077);
  assert.equal(result.stdout.slice(-5), "last\n");
  assert.equal(result.exitCode, 7);
});

test("foreground processes wait for stream closure when exit arrives first", async () => {
  const pages = [
    { chunks: [], exited: true, closed: false, exitCode: 7 },
    { chunks: [output(1, "after exit\n")], exited: true, closed: true, exitCode: 7 },
    { chunks: [], exited: true, closed: true, exitCode: 7 },
  ];
  const connection = {
    waitForReady: async () => info,
    async rpc(method) { return method === "process/start" ? {} : pages.shift(); },
  };
  const result = await runRemoteProcess(connection, "linux", shellCommand);
  assert.equal(result.stdout, "after exit\n");
  assert.equal(result.exitCode, 7);
  assert.equal(pages.length, 0);
});

test("foreground drain is bounded if a child keeps the output pipes open", async context => {
  context.mock.timers.enable({ apis: ["Date"], now: 1000 });
  const calls = [];
  const connection = {
    waitForReady: async () => info,
    async rpc(method, params) {
      calls.push(method);
      if (method !== "process/read") return {};
      assert.ok(calls.length < 5, "drain kept reading after its deadline");
      const chunks = params.afterSeq === null ? [output(1, "before exit\n")] : [];
      if (!chunks.length) context.mock.timers.setTime(11_000);
      return { chunks, exited: true, closed: false, exitCode: 7 };
    },
  };
  const result = await runRemoteProcess(connection, "linux", shellCommand);
  assert.equal(result.stdout, "before exit\n");
  assert.equal(result.exitCode, 7);
  assert.equal(result.truncated, true);
  assert.ok(calls.includes("process/terminate"));
});

function loginCaptureFixture(failure, functions = "example () { :; }\n", argMax = 131072) {
  let starts = 0, text;
  const connection = {
    sessionGeneration: 1,
    waitForReady: async () => info,
    async rpc(method, params) {
      if (method === "process/start") {
        if (++starts === 1 && failure) throw failure;
        const id = params.argv.at(-1).match(/'([a-f0-9-]+)-environment'/)[1];
        text = `\0${id}-environment\0PATH=/home/test/bin\0\0${id}-functions\0${argMax}\nshopt -u extglob\n${functions}\0${id}-end\0`;
        return {};
      }
      assert.equal(method, "process/read");
      return { closed: true, exited: true, chunks: params.afterSeq === null ? [output(1, text)] : [] };
    },
  };
  return { connection, starts: () => starts };
}

for (const transport of [true, false]) {
  test(`login capture retries after a transient ${transport ? "transport" : "RPC"} error`, async () => {
    const { connection, starts } = loginCaptureFixture(Object.assign(new Error("capture interrupted"), { transport }));
    assert.equal(await remoteLoginEnvironment(connection, info), null);
    const captured = await Promise.all(Array.from({ length: 8 }, () => remoteLoginEnvironment(connection, info)));
    assert.ok(captured.every(value => value === captured[0]));
    assert.equal(captured[0]?.env.PATH, "/home/test/bin");
    assert.equal(starts(), 2);
  });
}

test("large UTF-8 login function dumps keep the captured variables", async () => {
  const { connection } = loginCaptureFixture(null, "中".repeat(32769));
  const result = await remoteLoginEnvironment(connection, info);
  const env = {};
  restoreShellFunctions(info.shell, result, env);
  assert.equal(result.env.PATH, "/home/test/bin");
  assert.deepEqual(env, {});
});

test("the full nvm-sized function set fits a regular Linux argument budget", async () => {
  const functions = "x".repeat(247624);
  const { connection } = loginCaptureFixture(null, functions, 2097152);
  const result = await remoteLoginEnvironment(connection, info);
  assert.equal(result.functions, functions);
});

test("captured variables are sent once and Bash restores extglob after eval", async () => {
  const env = {};
  const setup = restoreShellFunctions(info.shell, { functions: "broken () {", extglob: false }, env);
  assert.match(setup, /eval[^]*>\/dev\/null[^]*\nbuiltin shopt -u extglob\n$/);
  const connection = {
    waitForReady: async () => info,
    async rpc(method, params) {
      if (method === "process/start") {
        assert.deepEqual(params.env, { PATH: "/home/test/bin" });
        assert.deepEqual(params.envPolicy.set, {});
        return {};
      }
      return { closed: true, exited: true, chunks: [] };
    },
  };
  await runRemoteProcess(connection, "linux", { ...shellCommand, env: { PATH: "/home/test/bin" } });
});
