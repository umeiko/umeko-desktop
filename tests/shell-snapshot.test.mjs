import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { test } from "node:test";
import { cleanupSessionResources, registerSessionResourceCleanup } from "../runtime/node_modules/@earendil-works/pi-ai/dist/index.js";
import { createShellSnapshots, parseCapturedEnvironment, preferRealExecutables, mergeWindowsRegistry, readWindowsRegistry, windowsEnvironment } from "../runtime/shell-snapshot.mjs";

test("self-reference expands the inherited path first", () => {
  const env = windowsEnvironment({PATH: "%PATH%;C:\\Tools"}, {Path: "%SystemRoot%\\System32", SystemRoot: "C:\\Windows"});
  assert.equal(env.PATH, "C:\\Windows\\System32;C:\\Tools");
});

test("redirected profile paths survive validation", () => {
  const paths = {APPDATA: "\\\\fileserver\\profiles\\roaming", USERPROFILE: "\\\\fileserver\\users\\alice"};
  const env = windowsEnvironment(paths, {});
  for (const [key, value] of Object.entries(paths)) assert.equal(env[key], value);
});

test("profile too long for derived paths uses short defaults", () => {
  for (const values of [{APPDATA: "%MISSING%"}, {}]) {
    const env = windowsEnvironment(values, {USERPROFILE: "C:\\" + "a".repeat(32764)});
    assert.equal(env.APPDATA, "C:\\Users\\Default\\AppData\\Roaming");
    assert.ok(!Object.values(env).includes("%MISSING%"));
  }
});

test("user self-reference preserves machine literal", () => {
  const machine = [{name: "REVIEW_VAR", value: "%SystemDrive%\\Literal", kind: "REG_SZ"}];
  const user = [{name: "REVIEW_VAR", value: "%REVIEW_VAR%\\Extra", kind: "REG_EXPAND_SZ"}];
  assert.equal(mergeWindowsRegistry({machine, user}, {SystemDrive: "C:"}).REVIEW_VAR, "%SystemDrive%\\Literal\\Extra");
});

test("Windows overlays resolve nested references without changing unrelated percent signs", () => {
  const env = windowsEnvironment({
    PROGRAMDATA: "old", ProgramData: "%data%", data: "%SystemDrive%\\ProgramData",
    Path: "%systemroot%\\System32", SystemRoot: "%systemdrive%\\Windows",
    A: "%B%", B: "%a%", TEMP: "%a%", TMP: "%missing%", label: "50% off %unknown%",
  }, {SYSTEMDRIVE: "D:", Temp: "D:\\Temp", TMP: "D:\\Tmp"});
  assert.equal(env.ProgramData, "D:\\ProgramData");
  assert.equal(env.PROGRAMDATA, undefined);
  assert.equal(env.Path, "D:\\Windows\\System32");
  assert.equal(env.TEMP, "D:\\Temp");
  assert.equal(env.TMP, "D:\\Tmp");
  assert.equal(env.label, "50% off %unknown%");
  const inherited = {SystemDrive: "D:", ProgramData: "%missing%", PASSWORD: "%SystemDrive%"};
  const clean = windowsEnvironment(inherited, inherited);
  assert.equal(clean.ProgramData, "D:\\ProgramData");
  assert.equal(clean.PASSWORD, "%SystemDrive%");
});

test("Windows PowerShell receives expanded core paths in a clean working directory", {
  skip: process.platform !== "win32",
}, async t => {
  const cwd = await mkdtemp(join(tmpdir(), "shell-paths-"));
  t.after(() => rm(cwd, {recursive: true, force: true}));
  const shell = join(process.env.SystemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  const snapshots = createShellSnapshots({
    cwd, getShellConfig: () => null, getPowerShellConfig: () => ({shell}),
    readRegistry: () => ({
      PROGRAMDATA: "old", ProgramData: "%SystemDrive%\\ProgramData", Path: "%SystemRoot%\\System32",
      LOCALAPPDATA: "%USERPROFILE%\\AppData\\Local", TEMP: "%A%", A: "%B%", B: "%A%",
    }),
  });
  assert.equal((await snapshots.refresh("paths")).powershell, "captured");
  const env = await snapshots.environment("powershell", "paths");
  const keys = ["SystemDrive", "SystemRoot", "WINDIR", "ProgramData", "LOCALAPPDATA", "APPDATA",
    "USERPROFILE", "TEMP", "TMP", "ComSpec"];
  for (const key of keys) {
    assert.deepEqual(Object.keys(env).filter(k => k.toUpperCase() === key.toUpperCase()), [key]);
    assert.doesNotMatch(env[key], /%[^%]+%/);
  }
  assert.equal(env.ProgramData, process.env.SystemDrive + "\\ProgramData");
  assert.equal(env.LOCALAPPDATA, process.env.USERPROFILE + "\\AppData\\Local");
  const check = keys.map(key => "if (!(Test-Path -LiteralPath $env:" + key + ")) { exit 1 }").join("; ");
  execFileSync(shell, ["-NoProfile", "-NonInteractive", "-Command", check], {cwd, env, windowsHide: true});
  assert.equal(existsSync(join(cwd, "%SystemDrive%")), false);
});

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

test("starting another session preserves registry PATH history for explicit refresh", {
  skip: process.platform !== "win32",
}, async () => {
  const original = process.env.PATH;
  const first = Promise.withResolvers();
  const second = Promise.withResolvers();
  const reads = [first.promise, second.promise, { Path: "C:/Keep;C:/New" }];
  const snapshots = createShellSnapshots({
    getShellConfig: () => null,
    getPowerShellConfig: () => ({ commandTransport: "stdin" }),
    readRegistry: () => reads.shift(),
  });
  try {
    process.env.PATH = "C:/Removed;C:/Keep";
    const a = snapshots.environment("bash", "a");
    snapshots.begin("b");
    const b = snapshots.environment("bash", "b");
    first.resolve({ Path: process.env.PATH });
    await a;
    await snapshots.refresh("a");
    second.resolve({ Path: process.env.PATH });
    await b;
    const env = await snapshots.environment("bash", "a");
    assert.equal(env.Path ?? env.PATH, "C:/Keep;C:/New");
  } finally {
    process.env.PATH = original;
  }
});

test("a late registry probe cannot replace inherited PATH after invalidation", {
  skip: process.platform !== "win32",
}, async () => {
  const original = process.env.PATH;
  const inherited = "C:\\Inherited";
  const first = Promise.withResolvers();
  let probes = 0;
  const snapshots = createShellSnapshots({
    getShellConfig: () => null,
    getPowerShellConfig: () => ({ commandTransport: "stdin" }),
    readRegistry: () => ++probes === 1 ? first.promise : { Path: "C:\\Current" },
  });
  try {
    process.env.PATH = inherited;
    const stale = snapshots.environment("bash", "s");
    snapshots.invalidate();
    await snapshots.environment("bash", "s");
    first.resolve({ Path: inherited, SNAP_STALE: "yes" });
    const late = await stale;
    await snapshots.refresh("s");
    const env = await snapshots.environment("bash", "s");
    assert.ok((env.Path ?? env.PATH).split(";").includes(inherited));
    assert.equal(late.SNAP_STALE, undefined);
    assert.equal(probes, 3);
  } finally {
    process.env.PATH = original;
  }
});

test("a superseded registry failure cannot evict a successful explicit refresh", {
  skip: process.platform !== "win32",
}, async () => {
  const first = Promise.withResolvers();
  let probes = 0;
  const snapshots = createShellSnapshots({
    getShellConfig: () => null,
    getPowerShellConfig: () => ({ commandTransport: "stdin" }),
    readRegistry: () => ++probes === 1 ? first.promise : { SNAP_CURRENT: "ready" },
  });
  const stale = snapshots.environment("bash", "s");
  await snapshots.refresh("s");
  first.reject(new Error("late failure"));
  await stale;
  assert.equal((await snapshots.environment("bash", "s")).SNAP_CURRENT, "ready");
  assert.equal(probes, 2);
});

test("a failed registry probe falls back once and retries on demand", {
  skip: process.platform !== "win32",
}, async () => {
  let probes = 0;
  const snapshots = createShellSnapshots({
    getShellConfig: () => null,
    getPowerShellConfig: () => ({ commandTransport: "stdin" }),
    readRegistry() {
      if (++probes === 1) throw new Error("temporarily unavailable");
      return { SNAP_RETRY: "ready" };
    },
  });
  assert.equal((await snapshots.environment("bash", "s")).SNAP_RETRY, undefined);
  assert.equal((await snapshots.environment("bash", "s")).SNAP_RETRY, "ready");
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

test("Windows references use prior values once and abandon cycles and oversized expansions", () => {
  const values = {Path: "%PATH%;C:\\Tools", A: "%B%", B: "%A%", SELF: "%SELF%;x"};
  const env = windowsEnvironment(values, {PATH: "D:\\Base"}, {expandable: new Set(["A", "B", "SELF"])});
  assert.equal(env.Path, "D:\\Base;C:\\Tools");
  for (const key of ["A", "B", "SELF"]) assert.equal(env[key], values[key]);
  assert.equal(windowsEnvironment(values, {}).Path, values.Path);
  assert.equal(windowsEnvironment({Path: "%PATH%".repeat(10000)}, {Path: "C:\\Base"}).Path, "C:\\Base");
});

test("Windows fills missing core paths in dependency order and rejects relative parents", () => {
  const env = windowsEnvironment({USERPROFILE: "%bad%", APPDATA: "%USERPROFILE%\\Roaming",
    LOCALAPPDATA: "%USERPROFILE%\\Local"}, {SystemDrive: "D:", SystemRoot: "relative", ComSpec: "invalid"});
  assert.equal(env.ComSpec, "D:\\Windows\\System32\\cmd.exe");
  assert.equal(env.LOCALAPPDATA, env.USERPROFILE + "\\Local");
  assert.equal(env.APPDATA, env.USERPROFILE + "\\Roaming");
  assert.equal(Object.keys(env).length, 10);
  for (const [key, value] of Object.entries(env)) {
    assert.match(value, key === "SystemDrive" ? /^D:$/ : /^D:\\/);
    assert.ok(!value.includes("%"));
  }
});

test("Windows registry expansion follows winning type and preserves custom literals", () => {
  const literals = {TEMPLATE: "%USERNAME%", DISPLAY_PATTERN: "%TEMP%/report", PASSPHRASE: "%SystemDrive%",
    CUSTOMPATH: "%TEMP%", FMT: "%s", RATE: "100%"};
  const machine = [{name: "Path", value: "%SystemDrive%\\Base", kind: "REG_EXPAND_SZ"},
    {name: "TEMPLATE", value: "%TEMP%", kind: "REG_EXPAND_SZ"}];
  const user = [{name: "PATH", value: "%Path%;C:\\Tools", kind: "REG_EXPAND_SZ"},
    {name: "Expanded", value: "%TEMP%/report", kind: "REG_EXPAND_SZ"},
    ...Object.entries(literals).map(([name, value]) => ({name, value, kind: "REG_SZ"}))];
  assert.deepEqual(mergeWindowsRegistry({machine, user}, {SystemDrive: "D:", TEMP: "D:\\Tmp", USERNAME: "user"}),
    {...literals, Path: "D:\\Base;C:\\Tools", Expanded: "D:\\Tmp/report"});
});

test("real Windows PowerShell registry reads preserve raw ExpandString and merge both hives", {
  skip: process.platform !== "win32",
}, async () => {
  const shell = join(process.env.SystemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  const {machine, user} = await readWindowsRegistry(shell, process.env, tmpdir());
  assert.ok(machine.some(row => row.kind === "REG_EXPAND_SZ" && /%[^%]+%/.test(row.value)));
  assert.ok(user.length > 0);
  const path = rows => rows.find(row => /^path$/i.test(row.name))?.value;
  assert.ok(path(machine));
  const merged = mergeWindowsRegistry({machine, user}, process.env);
  const base = windowsEnvironment({Path: path(machine)}, process.env).Path;
  const extra = path(user);
  const expected = extra ? windowsEnvironment({Path: extra}, {...process.env, PATH: base}).Path : "";
  assert.equal(merged.Path, extra && /%PATH%/i.test(extra) ? expected : [base, expected].filter(Boolean).join(";"));
});
