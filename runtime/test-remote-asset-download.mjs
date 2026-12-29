import test from "node:test";
import assert from "node:assert/strict";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createHash } from "node:crypto";
import http from "node:http";
import { ASSET_DOWNLOAD_RETRY_DELAYS_MS, ASSET_STALL_TIMEOUT_MS, DEFAULT_RECONNECT_DELAYS_MS, RemoteConnection, downloadReleaseAsset, remoteExecAsset } from "./remote-transport.mjs";
import { updateRequest } from "./update-engine.mjs";

// The upload lease (remote-bootstrap-lock.mjs uploadLeaseScript) is granted at once by a fake server.
const leaseReply = source => source.includes("upload.lease") && source.includes("acquired") ? "acquired" : undefined;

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
    assert.match(calls[0], new RegExp(`/releases/download/${manifest.releaseTag}/${linuxAsset.name}$`));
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
    assert.equal(await remoteExecAsset("linux", "arm64", { assetsDir, cacheDir, assetSha256: sha("cached"), downloadAsset: never }), join(cacheDir, arm));
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a cached file with the wrong digest is deleted, reported and downloaded again", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const target = join(cacheDir, linuxAsset.name), progress = [];
  let downloads = 0;
  try {
    await mkdir(cacheDir, { recursive: true });
    await writeFile(target, "truncated copy");
    const path = await remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, assetSha256: sha("release bytes"), onProgress: event => progress.push(event),
      downloadAsset: async (url, asset, { onStart, onData }) => {
        downloads++;
        onStart(13);
        await writeFile(asset.temporary, "release bytes");
        onData(13);
      },
    });
    assert.equal(path, target);
    assert.equal(downloads, 1);
    assert.equal(await readFile(target, "utf8"), "release bytes");
    assert.deepEqual(progress[0], { asset: linuxAsset.name, cacheDir, received: 0, total: 0, discarded: true });
    assert.ok(progress.every(event => event.discarded === true));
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
    if (leaseReply(source)) return leaseReply(source);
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

// A download that never receives a byte: it only ends when the step aborts it.
function silent(calls) {
  return (url, _target, { signal }) => new Promise((_resolve, reject) => {
    calls.push(url);
    signal.addEventListener("abort", () => reject(Object.assign(new Error("下载已暂停"), { name: "AbortError", code: "ABORT_ERR" })), { once: true });
  });
}

test("the whole asset step stops after the idle limit without a byte, retries included", async () => {
  assert.equal(ASSET_STALL_TIMEOUT_MS, 60_000);
  const { root, assetsDir, cacheDir } = await folders();
  const calls = [];
  const started = Date.now();
  try {
    const error = await remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, downloadAsset: silent(calls), assetStallTimeoutMs: 300,
    }).then(() => null, failure => failure);
    const elapsed = Date.now() - started;
    assert.ok(error);
    assert.equal(error.code, "REMOTE_ASSET_DOWNLOAD");
    assert.equal(error.stalled, true);
    assert.equal(calls.length, 1, "no retry starts once the step has run out of time");
    assert.ok(elapsed >= 280 && elapsed < 1_500, `ended after ${elapsed} ms`);
    assert.ok(error.message.includes("秒内没有收到数据") && error.message.includes(cacheDir), error.message);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("the idle limit also covers the wait between attempts", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const calls = [];
  const started = Date.now();
  try {
    const error = await remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, downloadAsset: unreachable(calls), assetStallTimeoutMs: 300, assetRetryDelaysMs: [5_000],
    }).then(() => null, failure => failure);
    assert.equal(error.code, "REMOTE_ASSET_DOWNLOAD");
    assert.equal(calls.length, 1);
    assert.ok(Date.now() - started < 1_500);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a slow download that keeps receiving data runs past the idle limit and succeeds", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const started = Date.now();
  try {
    const path = await remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, assetStallTimeoutMs: 300,
      downloadAsset: async (_url, target, { signal, onData }) => {
        for (let i = 0; i < 10; i++) {
          await new Promise(resolve => setTimeout(resolve, 100));
          assert.equal(signal.aborted, false, "a progressing download is not cut off");
          onData(1024);
        }
        await writeFile(target.temporary, "slow payload");
      },
    });
    assert.ok(Date.now() - started >= 900, "ran longer than the idle limit");
    assert.equal(await readFile(path, "utf8"), "slow payload");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("release download reports each chunk and stops when the step is aborted mid-body (local server)", async () => {
  const payload = Buffer.from("exec-server payload");
  const sha256 = createHash("sha256").update(payload).digest("hex");
  let stall = false;
  const server = http.createServer((req, res) => {
    res.writeHead(200, { "content-length": String(payload.length * 2) });
    res.write(payload);
    if (!stall) res.end(payload);
  });
  await new Promise(resolve => server.listen(34110, "127.0.0.1", resolve));
  const port = server.address().port;
  assert.ok(port > 0);
  const request = (url, options) => updateRequest(url, { ...options, allowHttp: true, environment: {} });
  const root = await mkdtemp(join(tmpdir(), "umeko-asset-release-test-"));
  try {
    const sizes = [];
    const twice = Buffer.concat([payload, payload]);
    await downloadReleaseAsset(`http://127.0.0.1:${port}/a`, { sha256: createHash("sha256").update(twice).digest("hex"), temporary: join(root, "ok") },
      { request, onData: size => sizes.push(size) });
    assert.equal(sizes.reduce((a, b) => a + b, 0), twice.length);
    assert.equal(await readFile(join(root, "ok"), "utf8"), twice.toString());
    stall = true;
    const controller = new AbortController();
    const pending = downloadReleaseAsset(`http://127.0.0.1:${port}/b`, { sha256, temporary: join(root, "stalled") },
      { request, signal: controller.signal, onData: () => setTimeout(() => controller.abort(), 50) });
    const started = Date.now();
    await assert.rejects(pending);
    assert.ok(Date.now() - started < 2_000);
  } finally {
    server.closeAllConnections?.();
    server.close();
    await rm(root, { recursive: true, force: true });
  }
});

test("an unreachable host ends within the idle limit through the connection's error state", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const states = [], calls = [];
  const connection = new RemoteConnection({ host: "linux-alias", platform: "linux" }, {
    sshCommand: process.execPath, assetsDir, cacheDir, downloadAsset: silent(calls), assetStallTimeoutMs: 300,
    onState: (state, detail) => states.push({ state, ...detail }),
  });
  connection._selectSsh = async () => {};
  connection._ssh = async source => leaseReply(source) ?? ["x64", "/home/test/r", "/home/test/r/codex-exec-server", "false", "false"].join("\n");
  const started = Date.now();
  try {
    const error = await connection.ready().then(() => null, failure => failure);
    assert.equal(error.code, "REMOTE_ASSET_DOWNLOAD");
    assert.ok(Date.now() - started < 1_500);
    assert.deepEqual(states.map(row => row.state), ["connecting", "error"]);
  } finally {
    connection.close();
    await rm(root, { recursive: true, force: true });
  }
});

test("download progress names the asset, cache folder, bytes received and total", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const progress = [];
  try {
    await remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, assetProgressIntervalMs: 0, onProgress: row => progress.push(row),
      downloadAsset: async (_url, target, { onStart, onData }) => {
        onStart(3072);
        for (let i = 0; i < 3; i++) onData(1024);
        await writeFile(target.temporary, "payload");
      },
    });
    assert.deepEqual(progress.map(row => row.received), [0, 1024, 2048, 3072]);
    assert.deepEqual(progress[3], { asset: linuxAsset.name, cacheDir, received: 3072, total: 3072 });
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("progress reaches the state at most once per interval", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const progress = [];
  try {
    await remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, assetProgressIntervalMs: 60_000, onProgress: row => progress.push(row.received),
      downloadAsset: async (_url, target, { onStart, onData }) => {
        onStart(0);
        for (let i = 0; i < 50; i++) onData(10);
        await writeFile(target.temporary, "payload");
      },
    });
    assert.deepEqual(progress, [0]);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

function slowDownload(state) {
  return (_url, _target, { signal, onData }) => new Promise((_resolve, reject) => {
    const timer = setInterval(() => onData(1), 20);
    signal.addEventListener("abort", () => { state.aborted = true; clearInterval(timer); reject(signal.reason); }, { once: true });
  });
}
const sha = text => createHash("sha256").update(text).digest("hex");

test("a complete file placed in the cache folder during a slow download is used at once", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const started = Date.now(), state = {};
  try {
    const pending = remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, assetProgressIntervalMs: 50, assetSha256: sha("placed by hand"), downloadAsset: slowDownload(state),
    });
    await new Promise(resolve => setTimeout(resolve, 150));
    await writeFile(join(cacheDir, linuxAsset.name), "placed by hand");
    const path = await pending;
    assert.equal(path, join(cacheDir, linuxAsset.name));
    assert.equal(await readFile(path, "utf8"), "placed by hand");
    assert.ok(state.aborted, "the running download was stopped");
    assert.ok(Date.now() - started < 1_500);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a copy still being written, or a different file, is not taken", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const state = {};
  const target = join(cacheDir, linuxAsset.name);
  try {
    const pending = remoteExecAsset("linux", "x64", {
      assetsDir, cacheDir, assetProgressIntervalMs: 50, assetSha256: sha("complete payload"), downloadAsset: slowDownload(state),
    });
    let settled = false;
    pending.then(() => { settled = true; }, () => { settled = true; });
    await new Promise(resolve => setTimeout(resolve, 100));
    // Partial copy: grows every 30 ms, digest does not match yet.
    for (const part of ["comp", "complete", "complete pay"]) {
      await writeFile(target, part);
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    await new Promise(resolve => setTimeout(resolve, 250));
    assert.equal(settled, false, "a partial file was used");
    assert.equal(state.aborted, undefined);
    await writeFile(target, "complete payload");
    assert.equal(await pending, target);
    assert.ok(state.aborted);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a cache folder that cannot be written ends at once, before any download", async t => {
  const { root, assetsDir, cacheDir } = await folders();
  const calls = [];
  try {
    // A plain file where the cache folder should be makes the folder unusable
    // on every platform, like a folder whose ACL denies writing.
    await mkdir(root, { recursive: true });
    await writeFile(cacheDir, "not a folder");
    const started = Date.now();
    const error = await remoteExecAsset("linux", "x64", { assetsDir, cacheDir, downloadAsset: silent(calls) }).then(() => null, failure => failure);
    assert.ok(error);
    assert.equal(error.code, "REMOTE_ASSET_DOWNLOAD");
    assert.equal(error.unwritable, true);
    assert.equal(error.transport, false);
    assert.equal(calls.length, 0, "no download was started");
    assert.ok(error.message.startsWith(`本机缓存目录 ${cacheDir} 无法写入（`), error.message);
    assert.ok(error.message.includes(linuxAsset.name));
    assert.ok(Date.now() - started < 1_000);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("a second caller of the same download receives its progress too", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const first = [], second = [];
  let release;
  try {
    const download = async (_url, target, { onStart, onData }) => {
      onStart(2);
      await new Promise(resolve => { release = resolve; });
      onData(2);
      await writeFile(target.temporary, "shared");
    };
    const a = remoteExecAsset("linux", "x64", { assetsDir, cacheDir, assetProgressIntervalMs: 0, downloadAsset: download, onProgress: row => first.push(row.received) });
    await new Promise(resolve => setTimeout(resolve, 50));
    const b = remoteExecAsset("linux", "x64", { assetsDir, cacheDir, assetProgressIntervalMs: 0, downloadAsset: download, onProgress: row => second.push(row.received) });
    await new Promise(resolve => setTimeout(resolve, 50));
    release();
    assert.equal(await a, await b);
    assert.deepEqual(first, [0, 2]);
    assert.deepEqual(second, [2]);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("the connection state carries download progress while connecting", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const states = [];
  const connection = new RemoteConnection({ host: "linux-alias", platform: "linux" }, {
    sshCommand: process.execPath, assetsDir, cacheDir, assetProgressIntervalMs: 0, assetStallTimeoutMs: 300,
    downloadAsset: async (_url, _target, { onStart, onData }) => { onStart(4096); onData(1024); throw Object.assign(new Error("boom"), { fatal: true }); },
    onState: (state, detail) => states.push({ state, ...detail }),
  });
  connection._selectSsh = async () => {};
  connection._ssh = async source => leaseReply(source) ?? ["x64", "/home/test/r", "/home/test/r/codex-exec-server", "false", "false"].join("\n");
  try {
    await connection.ready().then(() => null, failure => failure);
    const downloads = states.filter(row => row.download);
    assert.ok(downloads.length >= 2);
    assert.ok(downloads.every(row => row.state === "connecting"));
    assert.deepEqual(downloads.at(-1).download, { asset: linuxAsset.name, cacheDir, received: 1024, total: 4096 });
    assert.equal(states.at(-1).state, "error");
    assert.equal(states.at(-1).download, undefined);
  } finally {
    connection.close();
    await rm(root, { recursive: true, force: true });
  }
});

test("once the asset is ready the state goes back to connecting without download progress", async () => {
  const { root, assetsDir, cacheDir } = await folders();
  const states = [];
  const connection = new RemoteConnection({ host: "linux-alias", platform: "linux" }, {
    sshCommand: process.execPath, assetsDir, cacheDir, assetProgressIntervalMs: 0,
    downloadAsset: async (_url, target, { onStart, onData }) => { onStart(4); onData(4); await writeFile(target.temporary, "data"); },
    onState: (state, detail) => states.push({ state, ...detail }),
  });
  connection._selectSsh = async () => {};
  connection._ssh = async (source, options = {}) => {
    if (leaseReply(source)) return leaseReply(source);
    if (source.includes("uname -m")) return ["x64", "/home/test/r", "/home/test/r/codex-exec-server", "false", "false", "-1"].join("\n");
    // The upload step: by now the picker must no longer show download progress.
    if (options.inputFile) throw Object.assign(new Error("stop here"), { fatal: true });
    return "";
  };
  connection._sftpUpload = async () => { throw Object.assign(new Error("stop here"), { fatal: true }); };
  try {
    await connection.ready().then(() => null, failure => failure);
    const last = states.findLastIndex(row => row.download);
    assert.ok(last >= 0);
    assert.equal(states[last + 1].state, "connecting");
    assert.equal(states[last + 1].download, undefined);
  } finally {
    connection.close();
    await rm(root, { recursive: true, force: true });
  }
});
