import assert from "node:assert/strict";
import test from "node:test";
import { runRemoteProcess } from "./remote-process.mjs";

test("remote process reads acknowledge the last received output sequence", async () => {
  const output = (seq, text) => ({ seq, stream: "stdout", chunk: Buffer.from(text).toString("base64") });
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
  assert.deepEqual(reads, [null, 1]);
  assert.equal(result.stdout, "first\nlast\n");
  assert.equal(result.exitCode, 7);
});