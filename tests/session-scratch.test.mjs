import assert from "node:assert/strict";
import { once } from "node:events";
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import test from "node:test";
import { beginHygiene, createScratch, createScratchManager, scratchPrompt } from "../runtime/session-scratch.mjs";

function setup(t) {
  const root = mkdtempSync(join(realpathSync.native(tmpdir()), "Pi 中文 "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const cwd = join(root, "workspace");
  mkdirSync(cwd);
  return { cwd, dataDir: join(root, "profile") };
}

test("unsafe and duplicate IDs stay isolated, with no dynamic path in guidance", t => {
  const input = setup(t);
  const first = createScratch(input, input.cwd, "../../evil");
  const second = createScratch(input, input.cwd, "../../evil");
  const root = join(input.dataDir, "tmp", "session-scratch");
  assert.equal(dirname(first.path), root);
  assert.match(basename(first.path), /^[a-zA-Z0-9_-]+$/);
  assert.notEqual(first.path, second.path);
  assert.match(scratchPrompt(first.path), /\$UMEKO_SCRATCH_DIR/);
  assert.equal(scratchPrompt(first.path), scratchPrompt(second.path));
  assert.equal(scratchPrompt(), "");
  assert.equal(createScratch({ ...input, remoteWorkspace: { environment: "ssh", remotePath: "/project" } },
    input.cwd, "remote"), undefined);
  const sandbox = createScratch(input, input.cwd, "sandbox", { enabled: true, temp: join(input.dataDir, "sandbox") });
  assert.equal(dirname(sandbox.path), join(input.dataDir, "sandbox", "session-scratch"));
  sandbox.dispose();
  first.dispose();
  assert.ok(existsSync(second.path));
  second.dispose();
});

test("cleanup skips links to the workspace and sweeps only exited owners", t => {
  const input = setup(t);
  const first = createScratch(input, input.cwd, "test");
  const root = dirname(first.path);
  const sentinel = join(input.cwd, "keep");
  writeFileSync(sentinel, "keep");
  rmSync(first.path, { recursive: true });
  symlinkSync(input.cwd, first.path, process.platform === "win32" ? "junction" : "dir");
  first.dispose();
  assert.equal(readFileSync(sentinel, "utf8"), "keep");
  const pid = execFileSync(process.execPath, ["-p", "process.pid"], { windowsHide: true, encoding: "utf8" }).trim();
  const stale = join(root, "pi-" + pid + "-old-abc123");
  mkdirSync(stale);
  writeFileSync(join(stale, ".umeko-scratch-owner.json"), JSON.stringify({
    marker: "umeko-session-scratch", pid: Number(pid), createdAt: Date.now(), instanceId: "old",
  }));
  const active = createScratch(input, input.cwd, "active");
  assert.ok(!existsSync(stale));
  assert.ok(existsSync(first.path));
  active.dispose();
});

test("never allocate under the repo even for a nested project and in-tree data", t => {
  const { cwd } = setup(t);
  execFileSync("git", ["init", "-q"], { cwd, windowsHide: true });
  mkdirSync(join(cwd, "src"));
  const dataDir = join(cwd, "profile");
  const scratch = createScratch({ dataDir }, join(cwd, "src"), "session");
  t.after(() => scratch.dispose());
  assert.ok(!existsSync(dataDir));
  assert.ok(!scratch.path.startsWith(cwd));
});

test("only new temporary paths in a modified Git submission generate a notice", async t => {
  const { cwd } = setup(t);
  assert.equal(await beginHygiene(cwd), undefined);
  execFileSync("git", ["init", "-q"], { cwd, windowsHide: true });
  writeFileSync(join(cwd, "_repro.py"), "");
  mkdirSync(join(cwd, "src"));
  const read = await beginHygiene(cwd);
  const change = await beginHygiene(cwd);
  read.tool("read");
  change.tool("edit");
  writeFileSync(join(cwd, "src/feature.py"), "");
  assert.equal(await change.finish(), undefined);
  const write = await beginHygiene(cwd);
  write.tool("write");
  writeFileSync(join(cwd, "src/_repro.py"), "");
  assert.equal(await read.finish(), undefined);
  assert.equal(await write.finish(), 'Review new untracked temporary files: "src/_repro.py"');
});

test("sweep preserves a live sibling's files and unmarked directories while reclaiming dead leases",
  { timeout: 15000 }, async t => {
    const input = setup(t);
    const script = 'import {createScratch} from "./runtime/session-scratch.mjs";' +
      'const input = JSON.parse(process.argv[1]);' +
      'const lease = createScratch(input, input.cwd, "worker");' +
      'console.log(lease.path); if (process.argv[2]) process.stdin.resume();';
    const args = ["--input-type=module", "-e", script, JSON.stringify(input)];
    const options = { windowsHide: true, cwd: new URL("../", import.meta.url) };
    const worker = spawn(process.execPath, [...args, "hold"], options);
    const exited = once(worker, "exit");
    try {
      const [line] = await once(worker.stdout, "data");
      const live = line.toString().trim();
      const ownerFile = join(live, ".umeko-scratch-owner.json");
      const owner = readFileSync(ownerFile, "utf8");
      assert.equal(JSON.parse(owner).pid, worker.pid);
      writeFileSync(join(live, "work"), "busy");
      const dead = execFileSync(process.execPath, args, options).toString().trim();
      const unmarked = dead.replace("-worker-", "-unknown-");
      mkdirSync(unmarked);
      writeFileSync(join(unmarked, "keep"), "keep");
      const sweep = createScratch(input, input.cwd, "second");
      assert.equal(worker.exitCode, null);
      assert.equal(readFileSync(ownerFile, "utf8"), owner);
      assert.equal(readFileSync(join(live, "work"), "utf8"), "busy");
      assert.equal(readFileSync(join(unmarked, "keep"), "utf8"), "keep");
      assert.ok(!existsSync(dead));
      sweep.dispose();
    } finally {
      worker.stdin.end();
      await exited;
    }
  });

test("releaseAllScratch preserves an unmarked replacement at the original path", t => {
  const input = setup(t);
  const manager = createScratchManager();
  t.after(manager.releaseAllScratch);
  manager.selectScratch(input, input.cwd, "main");
  const path = process.env.UMEKO_SCRATCH_DIR;
  renameSync(path, path + "-moved");
  mkdirSync(path);
  writeFileSync(join(path, "keep"), "keep");
  manager.releaseAllScratch();
  assert.ok(existsSync(path));
  assert.equal(readFileSync(join(path, "keep"), "utf8"), "keep");
});

test("dispose refuses another allocation's marker even for the same session", t => {
  const input = setup(t);
  const first = createScratch(input, input.cwd, "same");
  const second = createScratch(input, input.cwd, "same");
  const file = ".umeko-scratch-owner.json";
  writeFileSync(join(first.path, file), readFileSync(join(second.path, file)));
  first.dispose();
  assert.ok(existsSync(first.path));
  second.dispose();
});

test("main reallocation preserves child scratch until childSessionFinished", t => {
  const input = setup(t);
  const manager = createScratchManager();
  t.after(manager.releaseAllScratch);
  manager.selectScratch(input, input.cwd, "main");
  const old = process.env.UMEKO_SCRATCH_DIR;
  const child = manager.commandScratch(input, input.cwd, "child");
  assert.equal(manager.commandScratch(input, input.cwd, "child"), child);
  writeFileSync(join(child, "work"), "busy");
  const sandbox = { enabled: true, temp: join(input.dataDir, "sandbox") };
  manager.selectScratch(input, input.cwd, "main", sandbox, true);
  assert.ok(!existsSync(old));
  const next = manager.commandScratch(input, input.cwd, "child", sandbox);
  assert.notEqual(next, child);
  assert.equal(dirname(next), join(sandbox.temp, "session-scratch"));
  assert.equal(manager.commandScratch(input, input.cwd, "child", sandbox), next);
  assert.equal(readFileSync(join(child, "work"), "utf8"), "busy");
  manager.childSessionFinished("child");
  assert.ok(!existsSync(child));
  assert.ok(!existsSync(next));
  assert.ok(existsSync(process.env.UMEKO_SCRATCH_DIR));
});

test("bridge exit releases retained child directories across sandbox root changes", t => {
  const input = setup(t);
  const manager = createScratchManager();
  t.after(manager.releaseAllScratch);
  const paths = [];
  for (const name of ["one", "two", "three"]) {
    const sandbox = { enabled: true, temp: join(input.dataDir, name) };
    manager.selectScratch(input, input.cwd, "main", sandbox, true);
    const path = manager.commandScratch(input, input.cwd, "child", sandbox);
    assert.equal(dirname(path), join(sandbox.temp, "session-scratch"));
    paths.push(path);
  }
  assert.ok(paths.every(path => existsSync(path)));
  manager.releaseAllScratch();
  assert.ok(paths.every(path => !existsSync(path)));
});

test("hygiene distinguishes temporary basenames and known scratch subdirectories from source files", async t => {
  const { cwd } = setup(t);
  execFileSync("git", ["init", "-q"], { cwd, windowsHide: true });
  const add = path => {
    mkdirSync(dirname(join(cwd, path)), { recursive: true });
    writeFileSync(join(cwd, path), "");
  };
  const normal = await beginHygiene(cwd);
  normal.tool("write");
  for (const path of ["src/data_reproduction.py", "src/tmp_manager.py", "tests/test_reproduction.py",
    ".umeko/settings.json", "repro_dir/feature.py"]) add(path);
  assert.equal(await normal.finish(), undefined);
  for (const path of ["_repro.py", "bug_repro.py", "_tmp_log.txt", ".umeko/shims/asyncore.py",
    "repro.js", "repro_bug.py", "_tmp.txt", "foo.tmp", "bar.bak", "src/file.orig"]) {
    const change = await beginHygiene(cwd);
    change.tool("write");
    add(path);
    assert.equal(await change.finish(), "Review new untracked temporary files: " + JSON.stringify(path));
  }
});
