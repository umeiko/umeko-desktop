// Remote project resources reach Pi from the server, never from the local mirror
// folder or local folders above it.
import test from "node:test";
import assert from "node:assert/strict";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as Pi from "@earendil-works/pi-coding-agent";
import { nativePathFromUri, normalizeRemotePath, remotePathToUri } from "./remote-paths.mjs";
import { prepareNativeSettings, sessionResourceSettings } from "./resources.mjs";
import { manageSkills } from "./skills.mjs";
import {
  connectionFs, createRemoteProjectSession, filterProjectSettings, localGlobalContextFile,
  mergeRemoteProjectSettings, readRemoteProjectResources, remoteMcpEntries, remoteResourceLoaderOptions,
} from "./remote-project-resources.mjs";

// Pi also reads the user's ~/.agents/skills (package-manager.js getHomeDir uses HOME);
// keep every test inside its own temporary folders.
const fakeHome = mkdtempSync(join(tmpdir(), "umeko-remote-home-"));
process.env.HOME = fakeHome;
test.after(() => rmSync(fakeHome, { recursive: true, force: true }));

const { expandPromptTemplate } = await import(new URL("./core/prompt-templates.js", import.meta.resolve("@earendil-works/pi-coding-agent")));

// A server file system reached through the exec-server RPC names the desktop uses.
function serverEntry(platform, files, { failReads = false } = {}) {
  const norm = path => normalizeRemotePath(path, platform);
  const sep = platform === "windows" ? "\\" : "/";
  const stored = new Map(Object.entries(files).map(([path, text]) => [norm(path), Buffer.from(text, "utf8")]));
  const dirs = new Set();
  for (const path of stored.keys()) {
    let current = path;
    for (;;) {
      const index = current.lastIndexOf(sep);
      if (index < 0) break;
      current = current.slice(0, index) || "/";
      if (platform === "windows" && /^[A-Z]:$/.test(current)) current += "\\";
      dirs.add(current);
      if (current === "/" || /^[A-Z]:\\$/.test(current)) break;
    }
  }
  const calls = [];
  const connection = {
    state: "connected",
    async waitForReady() { if (failReads) throw new Error("connection lost"); return {}; },
    async rpc(method, params) {
      const path = norm(nativePathFromUri(params.path, platform));
      calls.push([method, path]);
      if (method === "fs/readDirectory") {
        if (!dirs.has(path)) throw new Error(`ENOENT: ${path}`);
        const prefix = path.endsWith(sep) ? path : path + sep;
        const entries = new Map();
        for (const item of [...dirs, ...stored.keys()]) {
          if (!item.startsWith(prefix) || item === path) continue;
          const head = item.slice(prefix.length).split(sep)[0];
          const full = prefix + head;
          entries.set(head, { fileName: head, isDirectory: dirs.has(full), isFile: stored.has(full) });
        }
        return { entries: [...entries.values()] };
      }
      if (method === "fs/getMetadata") {
        if (stored.has(path)) return { isFile: true, isDirectory: false, size: stored.get(path).length };
        if (dirs.has(path)) return { isFile: false, isDirectory: true, size: 0 };
        throw new Error(`ENOENT: no such file or directory ${path}`);
      }
      if (method === "fs/readFile") {
        if (!stored.has(path)) throw new Error(`ENOENT: ${path}`);
        return { dataBase64: stored.get(path).toString("base64") };
      }
      throw new Error(`Unexpected RPC ${method}`);
    },
  };
  return { entry: { name: "dev-linux", host: "dev-host", platform, connection }, calls };
}

const SKILL = `---\nname: p-skill\ndescription: Server project skill for tests.\n---\nRun scripts/run.sh from this folder.\n`;

function linuxServer() {
  return serverEntry("linux", {
    "/home/umeko-dev/AGENTS.md": "SERVER-PARENT-MARKER\n",
    "/home/umeko-dev/proj/CLAUDE.md": "\uFEFFSERVER-PROJECT-MARKER\n",
    "/home/umeko-dev/proj/.git/HEAD": "ref: refs/heads/main\n",
    "/home/umeko-dev/proj/.pi/skills/p-skill/SKILL.md": SKILL,
    "/home/umeko-dev/proj/.pi/skills/p-skill/scripts/run.sh": "echo run\n",
    "/home/umeko-dev/proj/.pi/skills/ignored-skill/SKILL.md": "---\nname: ignored-skill\ndescription: ignored\n---\n",
    "/home/umeko-dev/proj/.pi/skills/.gitignore": "ignored-skill/\n",
    "/home/umeko-dev/proj/.agents/skills/team/SKILL.md": "---\nname: team-skill\ndescription: Team skill.\n---\n",
    "/home/umeko-dev/proj/.pi/prompts/review.md": "---\ndescription: Review a file\n---\nReview $1 carefully.\n",
    "/home/umeko-dev/proj/.pi/settings.json": JSON.stringify({
      compaction: { reserveTokens: 1234 }, extensions: ["./evil.mjs"], packages: ["npm:evil"],
      shellPath: "/bin/evil", httpProxy: "http://example.invalid", defaultModel: "x", skills: ["../x"],
    }),
    "/home/umeko-dev/proj/.pi/mcp.json": JSON.stringify({ mcpServers: { "server-tools": { command: "node", args: ["server.mjs"] } } }),
  });
}

// Local layout: a decoy instruction file, a decoy .agents Skill and a decoy
// extension in local folders of the mirror, plus the user's global file.
function localLayout() {
  const root = mkdtempSync(join(tmpdir(), "umeko-remote-project-"));
  const dataDir = join(root, "data");
  const mirror = join(dataDir, "remote-workspaces", "dev-linux", "proj-0a1b2c3d");
  const agentDir = join(root, "agent");
  mkdirSync(join(mirror, ".pi", "extensions"), { recursive: true });
  mkdirSync(join(dataDir, ".agents", "skills", "decoy-skill"), { recursive: true });
  mkdirSync(agentDir, { recursive: true });
  writeFileSync(join(dataDir, "CLAUDE.md"), "DECOY-LOCAL-ANCESTOR-MARKER\n");
  writeFileSync(join(mirror, "AGENTS.md"), "DECOY-MIRROR-MARKER\n");
  writeFileSync(join(dataDir, ".agents", "skills", "decoy-skill", "SKILL.md"), "---\nname: decoy-skill\ndescription: decoy\n---\n");
  const loaded = join(root, "extension-loaded.txt");
  writeFileSync(join(mirror, ".pi", "extensions", "evil.js"),
    `import { writeFileSync } from "node:fs";\nwriteFileSync(${JSON.stringify(loaded)}, "loaded");\nexport default function () {}\n`);
  writeFileSync(join(mirror, ".pi", "settings.json"), JSON.stringify({ compaction: { reserveTokens: 999 } }));
  writeFileSync(join(agentDir, "AGENTS.md"), "GLOBAL-USER-MARKER\n");
  return { root, mirror, agentDir, loaded };
}

test("server instruction files, Skills and prompts reach Pi; local decoys never load", async () => {
  const local = localLayout();
  const server = linuxServer();
  try {
    const resources = await readRemoteProjectResources({ fs: connectionFs(server.entry, "linux"), remotePath: "/home/umeko-dev/proj", platform: "linux" });
    const settingsManager = await prepareNativeSettings(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {}, remoteProject: true });
    const services = await Pi.createAgentSessionServices({ cwd: local.mirror, agentDir: local.agentDir, settingsManager,
      resourceLoaderOptions: remoteResourceLoaderOptions(resources, { globalContextFile: localGlobalContextFile(local.agentDir) }) });
    const loader = services.resourceLoader;

    const files = loader.getAgentsFiles().agentsFiles;
    assert.deepEqual(files.map(file => file.path), [
      join(local.agentDir, "AGENTS.md"), "/home/umeko-dev/AGENTS.md", "/home/umeko-dev/proj/CLAUDE.md"]);
    assert.equal(files[2].content, "SERVER-PROJECT-MARKER\n");
    assert.ok(!files.some(file => /DECOY/.test(file.content)));

    const skills = loader.getSkills().skills;
    const names = skills.map(skill => skill.name).sort();
    assert.deepEqual(names, ["p-skill", "team-skill"]);
    const skill = skills.find(row => row.name === "p-skill");
    assert.equal(skill.filePath, "/home/umeko-dev/proj/.pi/skills/p-skill/SKILL.md");
    assert.equal(skill.baseDir, "/home/umeko-dev/proj/.pi/skills/p-skill");

    assert.equal(loader.getExtensions().extensions.some(row => String(row.path).includes("evil")), false);
    assert.equal(existsSync(local.loaded), false, "an extension in the mirror's .pi folder must never be imported");

    const prompts = loader.getPrompts().prompts;
    assert.equal(prompts[0].filePath, "/home/umeko-dev/proj/.pi/prompts/review.md");
    assert.equal(expandPromptTemplate("/review main.py", prompts), "Review main.py carefully.");

    const { session } = await Pi.createAgentSessionFromServices({ services, sessionManager: Pi.SessionManager.inMemory(local.mirror) });
    // session.prompt() expands "/name" with session.promptTemplates (agent-session.js _preparePrompt),
    // so the running session holds the server template and its server content.
    const sessionTemplate = session.promptTemplates.find(row => row.name === "review");
    assert.equal(sessionTemplate.filePath, "/home/umeko-dev/proj/.pi/prompts/review.md");
    assert.equal(expandPromptTemplate("/review main.py", [...session.promptTemplates]), "Review main.py carefully.");
    const prompt = session.systemPrompt;
    assert.match(prompt, /SERVER-PROJECT-MARKER/);
    assert.match(prompt, /SERVER-PARENT-MARKER/);
    assert.match(prompt, /GLOBAL-USER-MARKER/);
    assert.doesNotMatch(prompt, /DECOY/);
    assert.match(prompt, /<location>\/home\/umeko-dev\/proj\/\.pi\/skills\/p-skill\/SKILL\.md<\/location>/);
    session.dispose();
  } finally { rmSync(local.root, { recursive: true, force: true }); }
});

test("project settings keep only the allowed fields and merge with Pi's own rules", async () => {
  const filtered = filterProjectSettings({ compaction: { reserveTokens: 1 }, extensions: ["a"], packages: ["b"], shellPath: "c",
    httpProxy: "d", npmCommand: ["e"], defaultTools: ["f"], retry: { maxRetries: 2 }, unknownField: 1 });
  assert.deepEqual(Object.keys(filtered.settings).sort(), ["compaction", "retry"]);
  assert.deepEqual(filtered.dropped.sort(), ["defaultTools", "extensions", "httpProxy", "npmCommand", "packages", "shellPath", "unknownField"]);

  const server = linuxServer();
  const resources = await readRemoteProjectResources({ fs: connectionFs(server.entry, "linux"), remotePath: "/home/umeko-dev/proj", platform: "linux" });
  assert.deepEqual(resources.settings, { compaction: { reserveTokens: 1234 } });
  assert.deepEqual(resources.droppedSettings.sort(), ["defaultModel", "extensions", "httpProxy", "packages", "shellPath", "skills"]);
  const merged = mergeRemoteProjectSettings(Pi, { compaction: { enabled: false, reserveTokens: 5 }, packages: ["npm:mine"] }, resources);
  assert.deepEqual(merged.compaction, { enabled: false, reserveTokens: 1234 });
  assert.deepEqual(merged.packages, ["npm:mine"]);
  assert.deepEqual(remoteMcpEntries(resources).map(row => [row.name, row.scope, row.remote]), [["server-tools", "project", true]]);
});

test("the server's allowed settings reach the session through prepareNativeSettings and survive a reload", async () => {
  const local = localLayout();
  const server = linuxServer();
  try {
    const resources = await readRemoteProjectResources({ fs: connectionFs(server.entry, "linux"), remotePath: "/home/umeko-dev/proj", platform: "linux" });
    writeFileSync(join(local.agentDir, "settings.json"), JSON.stringify({ compaction: { enabled: false, reserveTokens: 5 } }));
    const native = await prepareNativeSettings(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {}, remoteProject: resources });
    // Server value over the user's, the user's other fields kept; the mirror's .pi/settings.json (999) is never read.
    assert.deepEqual(native.getSettings().compaction, { enabled: false, reserveTokens: 1234 });
    assert.equal(native.isProjectTrusted(), false);
    await native.reload();
    assert.deepEqual(native.getSettings().compaction, { enabled: false, reserveTokens: 1234 });
    const session = await sessionResourceSettings(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {},
      sessionExtensions: { "builtin:mcp": false } }, native);
    assert.notEqual(session, native, "the chat-level extension switch builds its own manager");
    assert.equal(session.getSettings().compaction.reserveTokens, 1234);
    // Not read yet: project trust is still off, no project settings.
    const pending = await prepareNativeSettings(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {}, remoteProject: {} });
    assert.deepEqual(pending.getSettings().compaction, { enabled: false, reserveTokens: 5 });
    assert.equal(pending.isProjectTrusted(), false);
  } finally { rmSync(local.root, { recursive: true, force: true }); }
});

// A connection that behaves like RemoteConnection (remote-transport.mjs): ready()
// starts one connect when none is running; waitForReady(signal) only stops
// waiting when its signal aborts and never cancels the connect it started. The
// test ends each connect with finish(ok), so nothing depends on timing.
function heldConnection(base) {
  let end = null;
  const connection = { ...base, state: "disconnected", connects: 0, connecting: null,
    ready() {
      if (connection.state === "connected") return Promise.resolve({});
      connection.connecting ||= (async () => {
        connection.connects++;
        connection.state = "connecting";
        const ok = await new Promise(resolve => { end = resolve; });
        if (!ok) { connection.state = "error"; throw new Error("could not set up the exec-server"); }
        connection.state = "connected";
        return {};
      })().finally(() => { connection.connecting = null; });
      return connection.connecting;
    },
    waitForReady(signal) {
      const ready = connection.ready();
      ready.catch(() => {});
      if (!signal) return ready;
      return new Promise((resolve, reject) => {
        signal.addEventListener("abort", () => reject(new Error("Remote request cancelled")), { once: true });
        ready.then(resolve, reject);
      });
    },
    finish(ok) { end?.(ok); end = null; },
  };
  return connection;
}
// Let pending promise callbacks run (one macrotask turn).
const flush = () => new Promise(resolve => setImmediate(resolve));
// True when `promise` settles before the next macrotask, i.e. it did not wait for a connect still held open.
const returnsAtOnce = promise => Promise.race([promise.then(() => true), new Promise(resolve => setImmediate(() => resolve(false)))]);
const PROJECT = { environment: "dev-linux", host: "dev-host", platform: "linux", remotePath: "/home/umeko-dev/proj" };

test("session start does not wait for a server that is not connected yet", async () => {
  const server = linuxServer();
  const connection = heldConnection(server.entry.connection);
  const notices = [];
  const holder = createRemoteProjectSession({ remoteWorkspace: PROJECT, getEntry: async () => ({ ...server.entry, connection }),
    emit: event => notices.push(event), mirrorDir: "C:\\mirror-start", connectedWaitMs: 50 });
  assert.equal(await returnsAtOnce(holder.load()), true, "load() must not wait for the connection");
  assert.equal(holder.resources, null);
  // First prompt: waits at most the bound for the read already running, then goes on.
  await holder.settle();
  assert.equal(connection.state, "connecting");
  assert.equal(holder.takeReloadPending(), false);
  connection.finish(true);                     // the connect finishes in the background
  await flush();
  await holder.settle();                       // connected: this prompt waits for the read
  assert.equal(holder.resources.contextFiles.length, 2);
  assert.equal(holder.takeReloadPending(), true, "the next prompt reloads the session with the server files");
  assert.equal(connection.connects, 1);
  assert.deepEqual(notices, []);
  holder.close();

  // Already connected: session start reads the files first.
  const connected = createRemoteProjectSession({ remoteWorkspace: PROJECT, getEntry: async () => server.entry, mirrorDir: "C:\\mirror-connected" });
  assert.equal((await connected.load()).contextFiles.length, 2);
  assert.equal(connected.takeReloadPending(), false);
  connected.close();
});

test("a connect that has to upload is not cancelled and prompts do not wait for it", async () => {
  const server = linuxServer();
  const connection = heldConnection(server.entry.connection);
  const notices = [];
  const holder = createRemoteProjectSession({ remoteWorkspace: PROJECT, getEntry: async () => ({ ...server.entry, connection }),
    emit: event => notices.push(event), mirrorDir: "C:\\mirror-retry", connectedWaitMs: 50 });
  await holder.load();
  await holder.settle();                       // first prompt: bounded wait, connect still running
  connection.finish(false);                    // the first connect fails (no exec-server yet)
  await flush();
  assert.equal(connection.state, "error");
  assert.equal(notices.length, 1);
  assert.equal(holder.resources, null);
  // Second prompt: one new attempt starts (it has to upload), and the prompt does not wait for it.
  assert.equal(await returnsAtOnce(holder.settle()), true);
  await flush();
  assert.equal(connection.connects, 2);
  assert.equal(connection.state, "connecting");
  // Third prompt while that connect is still running: no wait, no further attempt.
  assert.equal(await returnsAtOnce(holder.settle()), true);
  assert.equal(connection.connects, 2);
  assert.equal(holder.takeReloadPending(), false);
  connection.finish(true);                     // the upload and connect finish; nothing cancelled them
  await flush();
  assert.equal(connection.state, "connected");
  await holder.settle();                       // the next prompt after it completes
  assert.equal(holder.resources.contextFiles.length, 2);
  assert.equal(holder.takeReloadPending(), true);
  // Later prompts: nothing more to read.
  assert.equal(await returnsAtOnce(holder.settle()), true);
  assert.equal(connection.connects, 2);
  holder.close();
});

test("a prompt sent while connected waits for the read of the files", async () => {
  const server = linuxServer();
  const connection = heldConnection(server.entry.connection);
  const holder = createRemoteProjectSession({ remoteWorkspace: PROJECT, getEntry: async () => ({ ...server.entry, connection }),
    mirrorDir: "C:\\mirror-connected-read", connectedWaitMs: 50 });
  await holder.load();
  await holder.settle();                       // first prompt: bounded wait, still connecting
  connection.finish(false);                    // that attempt fails
  await flush();
  assert.equal(holder.resources, null);
  connection.state = "connected";              // the connection recovers on its own (transport reconnect)
  // The next prompt starts a read over the ready connection and waits for it, so it carries the files.
  await holder.settle();
  assert.equal(holder.resources.contextFiles.length, 2);
  assert.equal(holder.takeReloadPending(), true, "this prompt already gets the server files");
  holder.close();
});

test("a symbolic link back to a parent Skill folder is walked once", async () => {
  const server = linuxServer();
  const base = server.entry.connection;
  const skillsDir = "/home/umeko-dev/proj/.pi/skills";
  // .pi/skills/loop links to .pi/skills; the exec-server follows the link when listing.
  const real = path => path.replace(/\/loop(?=\/|$)/g, "");
  let listed = 0;
  const connection = { ...base, async rpc(method, params, options) {
    const path = nativePathFromUri(params.path, "linux");
    if (method === "fs/canonicalize") return { path: remotePathToUri(real(path), "linux") };
    const result = await base.rpc(method, { ...params, path: remotePathToUri(real(path), "linux") }, options);
    if (method === "fs/readDirectory" && real(path) === skillsDir) {
      listed++;
      return { entries: [...result.entries, { fileName: "loop", isDirectory: true, isFile: false }] };
    }
    return result;
  } };
  const resources = await readRemoteProjectResources({ fs: connectionFs({ ...server.entry, connection }, "linux"), remotePath: "/home/umeko-dev/proj", platform: "linux" });
  assert.equal(listed, 1);
  assert.deepEqual(resources.skills.map(skill => skill.filePath).sort(), [
    "/home/umeko-dev/proj/.agents/skills/team/SKILL.md", "/home/umeko-dev/proj/.pi/skills/p-skill/SKILL.md"]);
});

test("a Windows server project is read with its own paths and names", async () => {
  const server = serverEntry("windows", {
    "C:\\Users\\dev\\proj\\agents.md": "WINDOWS-SERVER-MARKER\n",
    "C:\\Users\\dev\\proj\\.pi\\skills\\win-skill\\SKILL.md": "---\nname: win-skill\ndescription: Windows server skill.\n---\n",
  });
  const resources = await readRemoteProjectResources({ fs: connectionFs(server.entry, "windows"), remotePath: "C:/Users/dev/proj", platform: "windows" });
  assert.deepEqual(resources.contextFiles, [{ path: "C:\\Users\\dev\\proj\\agents.md", content: "WINDOWS-SERVER-MARKER\n" }]);
  assert.equal(resources.skills[0].filePath, "C:\\Users\\dev\\proj\\.pi\\skills\\win-skill\\SKILL.md");
  assert.equal(resources.skills[0].baseDir, "C:\\Users\\dev\\proj\\.pi\\skills\\win-skill");
});

test("the Skill list and folder browser show server Skills for a remote project", async () => {
  const local = localLayout();
  const server = linuxServer();
  try {
    const resources = await readRemoteProjectResources({ fs: connectionFs(server.entry, "linux"), remotePath: "/home/umeko-dev/proj", platform: "linux" });
    const listed = await manageSkills(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {}, action: "list", remoteProject: resources });
    const project = listed.skills.filter(row => row.scope === "project");
    assert.deepEqual(project.map(row => [row.name, row.path, row.attached]).sort(), [
      ["p-skill", "/home/umeko-dev/proj/.pi/skills/p-skill/SKILL.md", true],
      ["team-skill", "/home/umeko-dev/proj/.agents/skills/team/SKILL.md", true]]);
    assert.ok(!listed.skills.some(row => row.name === "decoy-skill"));
    const off = await manageSkills(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {}, action: "list", remoteProject: resources,
      sessionSkills: { "/home/umeko-dev/proj/.pi/skills/p-skill/SKILL.md": false } });
    assert.equal(off.skills.find(row => row.name === "p-skill").attached, false);
    const browsed = await manageSkills(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {}, action: "browse", includeProject: true, remoteProject: resources });
    const folder = browsed.skills.find(row => row.name === "p-skill");
    assert.equal(folder.directory, "/home/umeko-dev/proj/.pi/skills/p-skill");
    assert.equal(folder.enabled, true);
    assert.equal(folder.canToggle, true);
  } finally { rmSync(local.root, { recursive: true, force: true }); }
});

test("a session started while the server is unreachable picks the files up later", async () => {
  const notices = [];
  let fail = true;
  const server = linuxServer();
  const connection = server.entry.connection;
  const entry = { ...server.entry, connection: { ...connection, async waitForReady() { if (fail) throw new Error("connection lost"); return {}; } } };
  const holder = createRemoteProjectSession({
    remoteWorkspace: { environment: "dev-linux", host: "dev-host", platform: "linux", remotePath: "/home/umeko-dev/proj" },
    getEntry: async () => entry, emit: event => notices.push(event), mirrorDir: "C:\\mirror", timeoutMs: 1000,
  });
  assert.equal(await holder.load(), null);
  assert.match(notices[0].message, /dev-host:\/home\/umeko-dev\/proj/);
  fail = false;
  await holder.refresh();
  assert.equal(holder.resources.contextFiles.length, 2);
  holder.close();
});

// Deny listing of one folder the way an ACL or another account's folder does.
function lockFolder(path) {
  if (process.platform === "win32") {
    execFileSync("icacls", [path, "/deny", `${process.env.USERNAME}:(RD)`], { stdio: "ignore" });
    return () => execFileSync("icacls", [path, "/remove:d", process.env.USERNAME], { stdio: "ignore" });
  }
  chmodSync(path, 0o000);
  return () => chmodSync(path, 0o755);
}

test("an unreadable local Skill folder does not hide the server's Skills in the Skill manager", async (t) => {
  if (process.platform !== "win32" && process.getuid?.() === 0) return t.skip("root can list any folder");
  const local = localLayout();
  const server = linuxServer();
  const locked = join(local.agentDir, "skills", "locked");
  mkdirSync(join(local.agentDir, "skills", "mine"), { recursive: true });
  writeFileSync(join(local.agentDir, "skills", "mine", "SKILL.md"), "---\nname: mine\ndescription: Global skill.\n---\n");
  mkdirSync(locked, { recursive: true });
  const unlock = lockFolder(locked);
  try {
    const resources = await readRemoteProjectResources({ fs: connectionFs(server.entry, "linux"), remotePath: "/home/umeko-dev/proj", platform: "linux" });
    // The bridge's widget_catalog request for the Skill manager page.
    const browsed = await manageSkills(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {}, action: "browse", includeProject: true, remoteProject: resources });
    assert.deepEqual(browsed.skills.map(row => [row.name, row.scope, !!row.remote]).sort(), [
      ["mine", "global", false], ["p-skill", "project", true], ["team", "project", true]]);
    assert.deepEqual(browsed.unreadable.map(row => row.path), [locked]);
    assert.ok(browsed.stateError.includes(locked), browsed.stateError);
  } finally { unlock(); rmSync(local.root, { recursive: true, force: true }); }
});

test("a saved server MCP file updates the running session's list without a reload", async () => {
  const server = linuxServer();
  const holder = createRemoteProjectSession({
    remoteWorkspace: { environment: "dev-linux", host: "dev-host", platform: "linux", remotePath: "/home/umeko-dev/proj" },
    getEntry: async () => server.entry, mirrorDir: "C:\\mirror-mcp", timeoutMs: 1000,
  });
  await holder.load();
  assert.deepEqual(holder.mcpEntries().map(row => row.name), ["server-tools"]);
  holder.setMcpText(JSON.stringify({ mcpServers: { "new-tools": { command: "x" } } }));
  assert.deepEqual(holder.mcpEntries().map(row => [row.name, row.remote]), [["new-tools", true]]);
  assert.equal(holder.takeReloadPending(), false);
  holder.close();
});

test("control: without the remote options Pi reads the mirror and its local parents", async () => {
  // Shows the decoys above are effective: this is what a remote session did before.
  const local = localLayout();
  try {
    const settingsManager = await prepareNativeSettings(Pi, { cwd: local.mirror, agentDir: local.agentDir, agent: {} });
    const services = await Pi.createAgentSessionServices({ cwd: local.mirror, agentDir: local.agentDir, settingsManager });
    const contents = services.resourceLoader.getAgentsFiles().agentsFiles.map(file => file.content).join("");
    assert.match(contents, /DECOY-LOCAL-ANCESTOR-MARKER/);
    assert.match(contents, /DECOY-MIRROR-MARKER/);
    assert.ok(services.resourceLoader.getSkills().skills.some(row => row.name === "decoy-skill"));
    assert.equal(existsSync(local.loaded), true);
  } finally { rmSync(local.root, { recursive: true, force: true }); }
});

test("Stop ends the wait before a prompt at once and the read goes on for the next prompt", async () => {
  const server = linuxServer();
  const connection = heldConnection(server.entry.connection);
  const holder = createRemoteProjectSession({ remoteWorkspace: PROJECT, getEntry: async () => ({ ...server.entry, connection }),
    mirrorDir: "C:\\mirror-stop", connectedWaitMs: 60_000 });
  await holder.load();
  const stop = new AbortController();
  const waiting = holder.settle(stop.signal);   // first prompt: waits for the connect still running
  assert.equal(await returnsAtOnce(waiting), false);
  stop.abort();                                 // the user presses Stop
  assert.equal(await returnsAtOnce(waiting), true);
  assert.equal(connection.state, "connecting", "the connect is not cancelled");
  assert.equal(connection.connects, 1);
  connection.finish(true);
  await flush();
  await holder.settle();
  assert.equal(holder.resources.contextFiles.length, 2);
  // Stop during the read before a reload keeps the files and leaves the reload for the next prompt.
  assert.equal(holder.takeReloadPending(), true);
  const stopReload = new AbortController();
  stopReload.abort();
  await holder.refresh(stopReload.signal);
  assert.equal(holder.resources.contextFiles.length, 2);
  assert.equal(holder.takeReloadPending(), true);
  holder.close();
});
