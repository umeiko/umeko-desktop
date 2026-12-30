import { randomUUID } from "node:crypto";
import { execFile } from "node:child_process";
import { accessSync, constants, existsSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { promisify } from "node:util";
import { sandboxCommand } from "./windows-sandbox.mjs";

const run = promisify(execFile);
const canonical = realpathSync.native;

function outsideProject(path, workspace) {
  for (;;) {
    if (!relative(workspace, path) || existsSync(join(path, ".git"))) return false;
    if (dirname(path) === path) return true;
    path = dirname(path);
  }
}

function safeRoot(base, workspace) {
  // Check the nearest existing ancestor before creating even the parent folders.
  let parent = resolve(base);
  while (!existsSync(parent)) {
    if (dirname(parent) === parent) return;
    parent = dirname(parent);
  }
  if (!outsideProject(canonical(parent), workspace)) return;
  mkdirSync(base, { recursive: true, mode: 0o700 });
  if (lstatSync(base).isSymbolicLink()) return;
  const root = join(canonical(base), "session-scratch");
  const nested = relative(root, workspace);
  if (!(isAbsolute(nested) || nested === ".." || nested.startsWith(".." + sep))) return;
  mkdirSync(root, { recursive: true, mode: 0o700 });
  const stat = lstatSync(root);
  if (process.getuid && (stat.uid !== process.getuid() || (stat.mode & 0o022))) return;
  if (canonical(root) === root && !stat.isSymbolicLink() && !existsSync(join(root, ".git"))) return root;
}

const ownerFile = ".umeko-scratch-owner.json";
const marker = "umeko-session-scratch";
const instanceId = randomUUID();

function contained(root, path) {
  return dirname(path) === root && canonical(root) === root && canonical(path) === path &&
    lstatSync(path).isDirectory();
}

function readOwner(root, path) {
  if (!contained(root, path)) return;
  const file = join(path, ownerFile);
  const stat = lstatSync(file);
  if (!stat.isFile() || stat.size > 1024) return;
  return JSON.parse(readFileSync(file, "utf8"));
}

function remove(root, path, expected) {
  try {
    const owner = readOwner(root, path);
    if (owner?.marker !== marker || owner.pid !== expected.pid ||
        owner.instanceId !== expected.instanceId || owner.createdAt !== expected.createdAt ||
        owner.leaseId !== expected.leaseId) return;
    rmSync(path, { recursive: true });
  } catch { /* Busy files can be reclaimed on a later startup. */ }
}

function sweep(root) {
  for (const name of readdirSync(root)) {
    const match = /^pi-([1-9]\d{0,9})-[a-zA-Z0-9_-]{1,32}-[a-zA-Z0-9]{6}$/.exec(name);
    if (!match) continue;
    const path = join(root, name);
    try {
      const owner = readOwner(root, path);
      if (owner?.marker !== marker || owner.pid !== Number(match[1]) || owner.pid > 0x7fffffff ||
          !Number.isSafeInteger(owner.createdAt) || owner.createdAt <= 0 ||
          typeof owner.instanceId !== "string" || !owner.instanceId.trim()) continue;
      try { process.kill(owner.pid, 0); }
      catch (error) {
        if (error.code === "ESRCH") remove(root, path, owner);
      }
    } catch { /* Unmarked, incomplete or inaccessible directories are not ours to sweep. */ }
  }
}

export function createScratch(input, cwd, id, sandbox) {
  if (input.remoteWorkspace || input.externalPi) return;
  let workspace;
  try { workspace = canonical(cwd); } catch { return; }
  const data = input.dataDir || process.env.UMEKO_DATA_DIR;
  const bases = sandbox?.enabled ? [sandbox.temp] :
    [data && join(data, "tmp"), join(tmpdir(), "umeko-" + (process.getuid?.() ?? "desktop"))];
  for (const base of bases.filter(Boolean)) {
    try {
      const root = safeRoot(base, workspace);
      if (!root) continue;
      sweep(root);
      const label = String(id).replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 32) || "session";
      const path = mkdtempSync(join(root, `pi-${process.pid}-${label}-`));
      const owner = { marker, pid: process.pid, createdAt: Date.now(), instanceId, leaseId: randomUUID() };
      writeFileSync(join(path, ownerFile), JSON.stringify(owner), { flag: "wx", mode: 0o600 });
      const sandboxed = Boolean(sandbox?.enabled);
      const compatible = policy => {
        if (!policy?.enabled) return !sandboxed;
        try {
          return sandboxed && root === join(canonical(policy.temp), "session-scratch");
        } catch { return false; }
      };
      const writable = () => {
        try {
          accessSync(path, constants.W_OK);
          return canonical(path) === path && lstatSync(path).isDirectory();
        } catch { return false; }
      };
      if (writable()) return { path, writable, compatible, dispose: () => remove(root, path, owner) };
      remove(root, path, owner);
    } catch { /* An unwritable profile may still have a usable OS temp area. */ }
  }
}

export function createScratchManager() {
  let main, mainId, controller;
  const children = new Map();

  function releaseMainScratch() {
    main?.dispose();
    main = undefined;
    delete process.env.UMEKO_SCRATCH_DIR;
  }

  function releaseAllScratch() {
    releaseMainScratch();
    for (const id of children.keys()) childSessionFinished(id);
    controller = undefined;
  }

  function selectScratch(input, cwd, id, sandbox, force = false) {
    if (!force && mainId === id && main?.writable()) return;
    const available = Boolean(main);
    if (mainId !== id) controller = undefined;
    releaseMainScratch();
    mainId = id;
    main = createScratch(input, cwd, id, sandbox);
    if (main) process.env.UMEKO_SCRATCH_DIR = main.path;
    if (available !== Boolean(main)) controller?.setScratchGuide(scratchPrompt(main?.path));
  }

  function bindPrompt(target, allowShell) {
    controller = allowShell ? target : undefined;
    controller?.setScratchGuide(scratchPrompt(main?.path));
  }

  function commandScratch(input, cwd, id, sandbox) {
    if (!id || id === mainId) {
      if (main && !main.writable()) selectScratch(input, cwd, mainId, sandbox);
      return main?.path;
    }
    const child = children.get(id);
    if (child?.current.compatible(sandbox) && child.current.writable()) return child.current.path;
    if (!main) return;
    const lease = createScratch(input, cwd, id, sandbox);
    if (!lease) return;
    // Commands already running may still be writing to the previous directory.
    const retained = child?.retained ?? [];
    if (child) retained.push(child.current);
    children.set(id, { current: lease, retained });
    return lease.path;
  }

  function childSessionFinished(id) {
    const child = children.get(id);
    if (!child) return;
    child.current.dispose();
    for (const lease of child.retained) lease.dispose();
    children.delete(id);
  }

  return { selectScratch, bindPrompt, commandScratch, childSessionFinished, releaseAllScratch };
}

export function scratchPrompt(path) {
  return path ? "Keep temporary repro scripts, test shims and intermediate logs in $UMEKO_SCRATCH_DIR instead of the project root." : "";
}

const temporary = /^(?:_?repro(?:[._-].*)?|_tmp(?:[._-].*)?|.*_repro(?:\.[^.]+)?|.*\.(?:tmp|bak|orig))$/i;
const scratchSubdir = /(?:^|\/)\.umeko\/(?:shims|stubs|tracetest|tmp|scratch)\//i;

async function snapshot(cwd, policy) {
  try {
    // Enumerate individual paths even inside previously untracked directories.
    if (policy?.enabled && !policy.gitRoot) return;
    const git = policy?.enabled ? join(policy.gitRoot, "ucrt64", "bin", "git.exe") : "git";
    const args = ["-c", "core.fsmonitor=false", "ls-files", "--others", "--exclude-standard", "-z"];
    const command = sandboxCommand({ file: git, args, cwd, workspace: cwd, policy });
    const { stdout } = await run(command.file, command.args, {
      cwd, windowsHide: true, timeout: 1500, maxBuffer: 1024 * 1024,
    });
    return new Set(stdout.split("\0").filter(path => scratchSubdir.test(path) || temporary.test(path.slice(path.lastIndexOf("/") + 1))));
  } catch { return undefined; }
}

export async function beginHygiene(cwd, getPolicy = () => undefined) {
  const before = await snapshot(cwd, getPolicy());
  if (!before) return;
  let touched = false;
  return {
    tool(name) {
      if (["write", "edit", "apply_patch", "bash", "powershell"].includes(name)) touched = true;
    },
    async finish() {
      if (!touched) return;
      const after = await snapshot(cwd, getPolicy());
      if (!after) return;
      const added = [...after].filter(path => !before.has(path));
      if (added.length) return "Review new untracked temporary files: " +
        added.slice(0, 3).map(path => JSON.stringify(path.slice(0, 120))).join(", ") +
        (added.length > 3 ? " …" : "");
    },
  };
}
