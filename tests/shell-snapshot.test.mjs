import assert from "node:assert/strict";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { test } from "node:test";
import { cleanupSessionResources, registerSessionResourceCleanup } from "../runtime/node_modules/@earendil-works/pi-ai/dist/index.js";
import { createShellSnapshots, parseCapturedEnvironment, preferRealExecutables } from "../runtime/shell-snapshot.mjs";

test("a shell snapshot reads exported values and does not retain secrets or mutable shell state", () => {
  const output = "profile banner\n\0UMEKO_SHELL_ENV\0PATH=a\0VALUE=one=two\nthree\0TEST_API_KEY=secret\0PWD=old\0PI_SESSION_ID=other\0";
  assert.deepEqual({ ...parseCapturedEnvironment(output) }, { PATH: "a", VALUE: "one=two\nthree" });
  assert.throws(() => parseCapturedEnvironment("failure"), /Missing shell environment/);
});

test("a session falls back to its own inherited environment, refreshes, and retains bundled tools", async () => {
  const snapshots = createShellSnapshots({ getShellConfig: () => null, getPowerShellConfig: () => null, bundledBin: "bundled-tools" });
  const key = "UMEKO_SNAPSHOT_TEST_VALUE";
  try {
    process.env[key] = "first";
    const original = await snapshots.environment("bash", "first", { PI_SESSION_ID: "first" });
    assert.equal(original[key], "first");
    assert.equal(original.PI_SESSION_ID, "first");
    assert.equal(Object.entries(original).find(([name]) => name.toUpperCase() === "PATH")[1].split(delimiter)[0], "bundled-tools");
    process.env[key] = "second";
    assert.equal((await snapshots.environment("bash", "first"))[key], "first");
    assert.equal((await snapshots.environment("bash", "second"))[key], "second");
    assert.equal((await snapshots.refresh("first")).bash, "inherited");
    assert.equal((await snapshots.environment("bash", "first"))[key], "second");
  } finally {
    delete process.env[key];
  }
});

test("Windows PATH puts a real executable before a conflicting Store alias", { skip: process.platform !== "win32" }, async () => {
  const root = await mkdtemp(join(tmpdir(), "umeko-shell-path-"));
  const aliases = join(root, "Microsoft", "WindowsApps");
  const real = join(root, "Python");
  try {
    await mkdir(aliases, { recursive: true });
    await mkdir(real);
    await writeFile(join(aliases, "python.exe"), "");
    assert.deepEqual(preferRealExecutables([aliases, real]), [aliases, real]);
    await writeFile(join(real, "python.exe"), "installed");
    assert.deepEqual(preferRealExecutables([aliases, real]), [real, aliases]);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("child commands reuse the parent capture across refresh and invalidation", async t => {
  const paths = [];
  const snapshots = createShellSnapshots({
    getShellConfig: path => { paths.push(path); return null; },
    getPowerShellConfig: () => null,
    registerCleanup: cleanup => t.after(registerSessionResourceCleanup(cleanup)),
  });
  const key = "UMEKO_CHILD_SNAPSHOT_TEST_VALUE";
  try {
    process.env[key] = "original";
    snapshots.begin("parent", "parent-shell");
    for (const id of ["first", "second"]) snapshots.linkChild(id, "parent");
    process.env[key] = "new";
    const childEnv = await snapshots.environment("bash", "first", { PI_SESSION_ID: "first" }, "child-shell");
    assert.equal(childEnv[key], "original");
    assert.equal(childEnv.PI_SESSION_ID, "first");
    assert.deepEqual(paths, ["parent-shell"]);
    await snapshots.refresh("parent");
    assert.equal((await snapshots.environment("bash", "second"))[key], "new");
    snapshots.invalidate();
    process.env[key] = "changed";
    await Promise.all([
      snapshots.environment("bash", "first", null, "child-shell"),
      snapshots.environment("bash", "second", null, "another-shell"),
    ]);
    assert.deepEqual(paths, ["parent-shell", "parent-shell", "parent-shell"]);
    cleanupSessionResources("first");
    assert.equal(snapshots.shellPath("first"), undefined);
    assert.equal(snapshots.shellPath("second"), "parent-shell");
    assert.equal((await snapshots.environment("bash", "parent"))[key], "changed");
  } finally {
    delete process.env[key];
  }
});

test("deferred sessions pin inherited state and coalesce first use until settings change", async () => {
  const paths = [];
  const snapshots = createShellSnapshots({
    deferCapture: true,
    getShellConfig(path) { paths.push(path); return null; },
    getPowerShellConfig: () => null,
  });
  const key = "UMEKO_DEFERRED_TEST";
  try {
    process.env[key] = "initial";
    snapshots.begin("a", "first");
    snapshots.begin("unopened", "other");
    snapshots.linkChild("child", "a");
    assert.deepEqual(paths, []);
    process.env[key] = "updated";
    const results = await Promise.all(["a", "child", "a"].map(id => snapshots.environment("bash", id)));
    assert.ok(results.every(env => env[key] === "initial"));
    assert.deepEqual(paths, ["first"]);
    snapshots.invalidate();
    assert.equal((await snapshots.environment("bash", "a"))[key], "updated");
    snapshots.begin("a", "second");
    await snapshots.environment("bash", "a");
    await snapshots.refresh("a");
    assert.deepEqual(paths, ["first", "first", "second", "second"]);
  } finally {
    delete process.env[key];
  }
});

test("desktop registry values bypass the registry shell while preserving PATH and filtering", {
  skip: process.platform !== "win32",
}, async () => {
  let probes = 0;
  const snapshots = createShellSnapshots({
    getShellConfig: () => null,
    getPowerShellConfig: () => ({ shell: "unused", commandTransport: "stdin" }),
    readRegistry: async () => {
      probes++;
      return { Path: 'C:\\工具;;"C:\\Extra";', SNAP_VALUE: "文字=ok", SNAP_API_KEY: "blocked" };
    },
  });
  const [env] = await Promise.all(["bash", "powershell"].map(name => snapshots.environment(name, "s")));
  const path = Object.entries(env).find(([key]) => key.toUpperCase() === "PATH")[1].split(";");
  assert.ok(path.indexOf("C:\\工具") >= 0 && path.indexOf("C:\\Extra") > path.indexOf("C:\\工具"));
  assert.ok(!path.includes(""));
  assert.equal(env.SNAP_VALUE, "文字=ok");
  assert.equal(env.SNAP_API_KEY, undefined);
  assert.equal(probes, 1);
  await snapshots.refresh("s");
  assert.equal(probes, 2);
});

test("the runtime's bundled Node directory is only a shell fallback", async () => {
  const pathKey = Object.keys(process.env).find(key => key.toUpperCase() === "PATH") || "PATH";
  const original = process.env[pathKey];
  const nodeDir = join(tmpdir(), "bundled-node");
  const real = join(tmpdir(), "user-node");
  const snapshots = createShellSnapshots({ getShellConfig: () => null, getPowerShellConfig: () => null, bundledNodeDir: nodeDir });
  try {
    process.env[pathKey] = [nodeDir, real].join(delimiter);
    const environment = await snapshots.environment("bash", "session");
    assert.equal(environment[pathKey], [real, nodeDir].join(delimiter));
  } finally {
    process.env[pathKey] = original;
  }
});
