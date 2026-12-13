import test from "node:test";
import assert from "node:assert/strict";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ASSET_DOWNLOAD_RETRY_DELAYS_MS, DEFAULT_RECONNECT_DELAYS_MS, RemoteConnection, remoteExecAsset } from "./remote-transport.mjs";

const manifest = JSON.parse(await readFile(new URL("./remote-exec-assets.json", import.meta.url), "utf8"));
const linuxAsset = manifest.assets["linux-x64"];

async function folders() {
  const root = await mkdtemp(join(tmpdir(), "umeko-asset-download-test-"));
  return { root, assetsDir: join(root, "packaged"), cacheDir: join(root, "cache") };
}

function unreachable(calls) {
  return async url => {
    calls.push(url);
    throw Object.assign(new Error("下载连接超时"), { code: "ETIMEDOUT" });
  };
}

test("download retry count comes from the first reconnect delay", () => {
  assert.deepEqual(ASSET_DOWNLOAD_RETRY_DELAYS_MS, [DEFAULT_RECONNECT_DELAYS_MS[0]]);
  assert.deepEqual(ASSET_DOWNLOAD_RETRY_DELAYS_MS, [2_000]);
});

test("an unreachable release server ends after one retry with the asset and cache folder named", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const calls = [], sleeps = [];
  try {
    const error = await remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, downloadAsset: unreachable(calls), reconnectSleep: async ms => { sleeps.push(ms); },
    }).then(() => null, failure => failure);
    assert.ok(error, "the download must fail");
    assert.equal(calls.length, 2);
    assert.match(calls[0], new RegExp(`/releases/download/${manifest.version}/${linuxAsset.name}$`));
    assert.deepEqual(sleeps, [2_000]);
    assert.equal(error.code, "REMOTE_ASSET_DOWNLOAD");
    assert.equal(error.transport, false);
    assert.equal(error.attempts, 2);
    assert.equal(error.cacheDir, cacheDir);
    assert.ok(error.message.includes(linuxAsset.name), error.message);
    assert.ok(error.message.includes(cacheDir), error.message);
    assert.ok(error.message.includes("下载连接超时"), error.message);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a digest mismatch is not retried", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  let calls = 0;
  try {
    await assert.rejects(remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, reconnectSleep: async () => assert.fail("no retry after a digest mismatch"),
      downloadAsset: async () => { calls++; throw Object.assign(new Error("Official exec-server release digest mismatch"), { fatal: true }); },
    }), /digest mismatch/);
    assert.equal(calls, 1);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a transient failure followed by a good download stores the asset in the cache", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  let calls = 0;
  try {
    const path = await remoteExecAsset("linux", "arm64", {
      assetsDir, cacheDir, reconnectSleep: async () => {},
      downloadAsset: async (_url, target) => {
        calls++;
        if (calls === 1) throw Object.assign(new Error("socket hang up"), { code: "ECONNRESET" });
        await writeFile(target.temporary, "synthetic payload");
      },
    });
    assert.equal(calls, 2);
    assert.equal(path, join(cacheDir, manifest.assets["linux-arm64"].name));
    assert.equal(await readFile(path, "utf8"), "synthetic payload");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("bundled and cached assets are used without a download", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const never = async () => assert.fail("no download when the asset is present");
  try {
    await mkdir(assetsDir, { recursive: true });
    await writeFile(join(assetsDir, linuxAsset.name), "bundled");
    assert.equal(await remoteExecAsset("linux", "x64", { assetsDir, cacheDir, downloadAsset: never }), join(assetsDir, linuxAsset.name));
    await mkdir(cacheDir, { recursive: true });
    const arm = manifest.assets["linux-arm64"].name;
    await writeFile(join(cacheDir, arm), "cached");
    assert.equal(await remoteExecAsset("linux", "arm64", { assetsDir, cacheDir, downloadAsset: never }), join(cacheDir, arm));
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a failed executor download ends the connection in the error state, not in reconnecting", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const states = [], calls = [], sleeps = [];
  const connection = new RemoteConnection({ host: "linux-alias", platform: "linux" }, {
    sshCommand: process.execPath, assetsDir, cacheDir, downloadAsset: unreachable(calls),
    reconnectSleep: async ms => { sleeps.push(ms); },
    onState: (state, detail) => states.push({ state, ...detail }),
  });
  connection._selectSsh = async () => {};
  connection._ssh = async source => {
    assert.ok(!source.includes("cat >"), "nothing is uploaded without an asset");
    return ["x64", "/home/test/.local/share/umeko/remote-exec/rust", "/home/test/.local/share/umeko/remote-exec/rust/codex-exec-server", "false", "false"].join("\n");
  };
  try {
    const error = await connection.ready().then(() => null, failure => failure);
    assert.ok(error);
    assert.equal(error.code, "REMOTE_ASSET_DOWNLOAD");
    assert.equal(calls.length, 2);
    assert.deepEqual(sleeps, [2_000]);
    assert.deepEqual(states.map(row => row.state), ["connecting", "error"]);
    assert.ok(states.at(-1).message.includes(cacheDir));
    assert.ok(states.at(-1).message.includes(linuxAsset.name));
    assert.equal(connection.outageStartedAt, undefined);
  } finally {
    connection.close();
    await rm(root, { recursive: true, force: true });
  }
});
