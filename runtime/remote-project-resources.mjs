// Project resources of a remote workspace, read from the server.
//
// A remote project's local working directory is only a mirror folder. Pi's
// resource loader reads the project's instruction files, Skills, prompt
// templates and settings relative to its cwd and the cwd's ancestors, so in a
// remote session it would read the mirror and local folders above it instead of
// the server project. This module reads the same files from the server, with the
// discovery and parsing rules of the pinned Pi release, and hands them to Pi
// through DefaultResourceLoader options. Nothing read here runs code locally.
import { existsSync, readFileSync, realpathSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { joinRemotePath, nativePathFromUri, normalizeRemotePath, remoteDirname, remotePathToUri } from "./remote-paths.mjs";

const piEntry = import.meta.resolve("@earendil-works/pi-coding-agent");
const { parseFrontmatter } = await import(new URL("./utils/frontmatter.js", piEntry));
// Pi's own dependency, resolved from Pi so the same version applies its ignore rules.
const ignore = createRequire(piEntry)("ignore");

// Pi 1.5.2 dist/core/resource-loader.js loadContextFileFromDir: first match per directory.
export const CONTEXT_FILE_NAMES = ["AGENTS.override.md", "AGENTS.md", "AGENTS.MD", "CLAUDE.md", "CLAUDE.MD"];
// Pi 1.5.2 dist/core/package-manager.js IGNORE_FILE_NAMES.
const IGNORE_FILE_NAMES = [".gitignore", ".ignore", ".fdignore"];
// The desktop's remote readFile limit (app/workspace_executor.py workspace.readFile).
export const MAX_FILE_BYTES = 2 * 1024 * 1024;
// The same bounds as the local Skill folder browser (runtime/skills.mjs browseSkillFolders).
const LIMITS = { depth: 24, entries: 20000, skills: 5000 };
// Pi 1.5.2 dist/core/skills.js validateName / validateDescription.
const MAX_NAME_LENGTH = 64;
const MAX_DESCRIPTION_LENGTH = 1024;

// Project settings fields that only change session behaviour or display. Every
// other field of .pi/settings.json is dropped for a remote project: it would load
// or run code on this computer (extensions, packages, shellPath, npmCommand, ...),
// change local network use (httpProxy, timeouts), point at local paths (skills,
// prompts, themes, sessionDir), send data out (analytics, share), or is a setting
// Pi or Umeko only accept globally (models, trust, cacheWarming, defaultTools).
export const PROJECT_SETTINGS_FIELDS = Object.freeze([
  "compaction", "branchSummary", "retry", "steeringMode", "followUpMode", "transport",
  "thinkingBudgets", "defaultThinkingLevel", "modelThinkingLevels", "images", "enableSkillCommands",
  "markdown", "warnings", "hideThinkingBlock", "showCacheMissNotices", "quietStartup", "collapseChangelog",
  "treeFilterMode", "doubleEscapeAction", "editorPaddingX", "outputPad", "autocompleteMaxVisible",
  "showHardwareCursor", "terminal", "tuiMode", "fullscreenExitOutput", "fullscreenScrollbar",
  "fullscreenCopyOnSelect", "fullscreenWheelScrollLines", "codemode",
]);
const ALLOWED_SETTINGS = new Set(PROJECT_SETTINGS_FIELDS);

export function filterProjectSettings(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return { settings: {}, dropped: [] };
  const settings = {}, dropped = [];
  for (const [key, item] of Object.entries(value)) {
    if (ALLOWED_SETTINGS.has(key)) settings[key] = structuredClone(item);
    else dropped.push(key);
  }
  return { settings, dropped };
}

const platformOf = platform => platform === "windows" ? "windows" : "linux";
const sameName = (platform, a, b) => platform === "windows" ? a.toLowerCase() === b.toLowerCase() : a === b;
const isMissing = error => /ENOENT|not found|no such file|cannot find|os error 2\b|os error 3\b|系统找不到指定的/i.test(String(error?.message ?? error));

/** Wrap an exec-server connection (remote-environments entry) as the small fs used here. */
export function connectionFs(entry, platform, signal) {
  const uri = path => remotePathToUri(path, platform);
  return {
    async readDir(path) {
      const listing = await entry.connection.rpc("fs/readDirectory", { path: uri(path) }, { signal });
      return (listing?.entries || [])
        .filter(item => item?.fileName && item.fileName !== "." && item.fileName !== ".." && !/[\\/\0]/.test(item.fileName))
        .map(item => ({ name: item.fileName, isDirectory: item.isDirectory === true, isFile: item.isFile === true }));
    },
    async stat(path) {
      try {
        const meta = await entry.connection.rpc("fs/getMetadata", { path: uri(path), followSymlinks: true }, { signal });
        return { exists: true, isFile: meta?.isFile === true, isDirectory: meta?.isDirectory === true, size: Number(meta?.size) || 0 };
      } catch (error) {
        if (isMissing(error)) return { exists: false };
        throw error;
      }
    },
    async readFile(path) {
      const result = await entry.connection.rpc("fs/readFile", { path: uri(path), followSymlinks: true }, { signal });
      return Buffer.from(result?.dataBase64 || "", "base64");
    },
    /** The folder with links resolved (remote-environments.mjs browse uses the same call); the path itself if that fails. */
    async realPath(path) {
      try {
        const result = await entry.connection.rpc("fs/canonicalize", { path: uri(path) }, { signal });
        if (result?.path) return normalizeRemotePath(nativePathFromUri(result.path, platform), platform);
      } catch {}
      return normalizeRemotePath(path, platform);
    },
  };
}

function ancestors(root, platform) {
  const dirs = [];
  let current = normalizeRemotePath(root, platform);
  while (current && !dirs.includes(current)) {
    dirs.push(current);
    const parent = remoteDirname(current, platform);
    if (!parent || parent === current) break;
    current = parent;
  }
  return dirs;
}

async function listOrEmpty(fs, path) {
  try { return await fs.readDir(path); } catch { return null; }
}

async function readText(fs, path, diagnostics, label) {
  const info = await fs.stat(path);
  if (!info.exists || !info.isFile) return null;
  if (info.size > MAX_FILE_BYTES) {
    diagnostics.push({ type: "warning", message: `${label} is larger than ${MAX_FILE_BYTES} bytes and was not loaded`, path });
    return null;
  }
  const data = await fs.readFile(path);
  // Pi reads these files as UTF-8 and strips a BOM (utils/text.js stripBom).
  return data.toString("utf8").replace(/^﻿/, "");
}

function findName(entries, name, platform, predicate = entry => entry.isFile) {
  return entries?.find(entry => sameName(platform, entry.name, name) && predicate(entry));
}

// Pi 1.5.2 dist/core/skills.js loadSkillFromFile, on text read from the server.
function parseSkill(filePath, content, baseDir, platform, diagnostics) {
  const isDeclaredSkill = /(^|[\\/])SKILL\.md$/.test(filePath);
  let frontmatter;
  try { ({ frontmatter } = parseFrontmatter(content)); }
  catch (error) {
    if (isDeclaredSkill) diagnostics.push({ type: "warning", message: error?.message || "failed to parse skill file", path: filePath });
    return null;
  }
  const description = frontmatter.description;
  const hasDescription = typeof description === "string" && description.trim() !== "";
  if (!isDeclaredSkill && !hasDescription) return null;
  if (!hasDescription) diagnostics.push({ type: "warning", message: "description is required", path: filePath });
  else if (description.length > MAX_DESCRIPTION_LENGTH)
    diagnostics.push({ type: "warning", message: `description exceeds ${MAX_DESCRIPTION_LENGTH} characters (${description.length})`, path: filePath });
  const parent = baseDir.split(/[\\/]/).filter(Boolean).pop() || "";
  const name = typeof frontmatter.name === "string" && frontmatter.name ? frontmatter.name : parent;
  if (name.length > MAX_NAME_LENGTH) diagnostics.push({ type: "warning", message: `name exceeds ${MAX_NAME_LENGTH} characters (${name.length})`, path: filePath });
  if (!/^[a-z0-9-]+$/.test(name)) diagnostics.push({ type: "warning", message: "name contains invalid characters (must be lowercase a-z, 0-9, hyphens only)", path: filePath });
  if (name.startsWith("-") || name.endsWith("-")) diagnostics.push({ type: "warning", message: "name must not start or end with a hyphen", path: filePath });
  if (name.includes("--")) diagnostics.push({ type: "warning", message: "name must not contain consecutive hyphens", path: filePath });
  if (!hasDescription) return null;
  return { name, description, filePath, baseDir, disableModelInvocation: frontmatter["disable-model-invocation"] === true };
}

// Pi 1.5.2 dist/core/package-manager.js prefixIgnorePattern.
function ignorePatterns(text, prefix) {
  return (text || "").split(/\r?\n/).map(line => {
    const trimmed = line.trim();
    if (!trimmed || (trimmed.startsWith("#") && !trimmed.startsWith("\\#"))) return null;
    let pattern = line, negated = false;
    if (pattern.startsWith("!")) { negated = true; pattern = pattern.slice(1); }
    else if (pattern.startsWith("\\!")) pattern = pattern.slice(1);
    if (pattern.startsWith("/")) pattern = pattern.slice(1);
    return (negated ? "!" : "") + prefix + pattern;
  }).filter(Boolean);
}

// Pi 1.5.2 dist/core/package-manager.js collectSkillEntries (with addIgnoreRules), on the server.
async function collectSkillEntries(fs, dir, mode, platform, state, ig = ignore(), root = dir, depth = 0) {
  if (depth > LIMITS.depth) { state.truncated = true; return []; }
  // The exec-server's fs/readDirectory follows symbolic links, as Pi does locally
  // (package-manager.js collectSkillEntries stats a link and walks into it), so a
  // link back to a parent would loop. Walk each real folder once; Pi's loadSkills
  // likewise keeps one copy per real path (skills.js getResourcePathKey).
  if (typeof fs.realPath === "function") {
    const real = await fs.realPath(dir);
    const key = platform === "windows" ? real.toLowerCase() : real;
    (state.visited ||= new Set());
    if (state.visited.has(key)) return [];
    state.visited.add(key);
  }
  const entries = await listOrEmpty(fs, dir);
  if (!entries) return [];
  state.entries += entries.length;
  if (state.entries > LIMITS.entries) { state.truncated = true; return []; }
  const rel = path => path.slice(root.length).replace(/^[\\/]+/, "").split(/[\\/]+/).join("/");
  const prefix = dir === root ? "" : `${rel(dir)}/`;
  for (const name of IGNORE_FILE_NAMES) {
    if (!findName(entries, name, platform)) continue;
    try {
      const text = await readText(fs, joinRemotePath(dir, name, platform), state.diagnostics, name);
      const patterns = ignorePatterns(text, prefix);
      if (patterns.length) ig.add(patterns);
    } catch {}
  }
  const skillFile = entries.find(entry => entry.name === "SKILL.md" && entry.isFile);
  if (skillFile) {
    const fullPath = joinRemotePath(dir, skillFile.name, platform);
    if (!ig.ignores(rel(fullPath))) return [fullPath];
  }
  const found = [];
  for (const entry of entries) {
    if (entry.name.startsWith(".") || entry.name === "node_modules") continue;
    const fullPath = joinRemotePath(dir, entry.name, platform);
    const relPath = rel(fullPath);
    if (entry.isFile && entry.name.endsWith(".md") && !ig.ignores(relPath)
        && ((mode === "pi" && dir === root) || (mode === "agents" && dir !== root))) {
      found.push(fullPath);
      continue;
    }
    if (!entry.isDirectory || ig.ignores(`${relPath}/`)) continue;
    found.push(...await collectSkillEntries(fs, fullPath, mode, platform, state, ig, root, depth + 1));
    if (found.length >= LIMITS.skills) { state.truncated = true; break; }
  }
  return found;
}

// Pi 1.5.2 dist/core/prompt-templates.js loadTemplateFromFile, on text read from the server.
function parsePrompt(filePath, content, diagnostics) {
  let frontmatter, body;
  try { ({ frontmatter, body } = parseFrontmatter(content)); }
  catch (error) {
    diagnostics.push({ type: "warning", message: error?.message || "failed to parse prompt template file", path: filePath });
    return null;
  }
  const name = filePath.split(/[\\/]/).pop().replace(/\.md$/, "");
  let description = typeof frontmatter.description === "string" ? frontmatter.description : "";
  if (!description) {
    const firstLine = body.split("\n").find(line => line.trim());
    if (firstLine) description = firstLine.slice(0, 60) + (firstLine.length > 60 ? "..." : "");
  }
  const argumentHint = typeof frontmatter["argument-hint"] === "string" ? frontmatter["argument-hint"] : undefined;
  return { name, description, ...(argumentHint ? { argumentHint } : {}), content: body, filePath };
}

/**
 * Read a remote project's instruction files, Skills, prompt templates, settings
 * and MCP configuration from the server.
 * fs: { readDir(path), stat(path), readFile(path) } on server paths.
 */
export async function readRemoteProjectResources({ fs, remotePath, platform: rawPlatform }) {
  const platform = platformOf(rawPlatform);
  const root = normalizeRemotePath(remotePath, platform);
  const diagnostics = [];
  const state = { entries: 0, truncated: false, diagnostics };
  const chain = ancestors(root, platform);
  const listings = new Map();
  for (const dir of chain) listings.set(dir, await listOrEmpty(fs, dir));

  // Instruction files: remotePath and every ancestor, the root's file first.
  const contextFiles = [];
  for (const dir of chain) {
    for (const name of CONTEXT_FILE_NAMES) {
      const listing = listings.get(dir);
      if (listing && !findName(listing, name, platform)) continue;
      const path = joinRemotePath(dir, listing ? findName(listing, name, platform).name : name, platform);
      try {
        const content = await readText(fs, path, diagnostics, name);
        if (content === null) continue;
        contextFiles.unshift({ path, content });
        break;
      } catch (error) {
        diagnostics.push({ type: "warning", message: error?.message || String(error), path });
      }
    }
  }

  const piDir = joinRemotePath(root, ".pi", platform);
  const skillPaths = [];
  skillPaths.push(...await collectSkillEntries(fs, joinRemotePath(piDir, "skills", platform), "pi", platform, state));
  // Project .agents/skills from remotePath up to the git root (Pi collectAncestorAgentsSkillDirs).
  const gitRoot = chain.find(dir => listings.get(dir)?.some(entry => entry.name === ".git"));
  for (const dir of chain) {
    if (listings.get(dir)?.some(entry => entry.name === ".agents" && entry.isDirectory)) {
      skillPaths.push(...await collectSkillEntries(fs, joinRemotePath(joinRemotePath(dir, ".agents", platform), "skills", platform), "agents", platform, state));
    }
    if (gitRoot && dir === gitRoot) break;
  }
  const skills = [], names = new Set();
  for (const filePath of skillPaths.slice(0, LIMITS.skills)) {
    try {
      const content = await readText(fs, filePath, diagnostics, "Skill");
      if (content === null) continue;
      const skill = parseSkill(filePath, content, remoteDirname(filePath, platform), platform, diagnostics);
      if (!skill) continue;
      if (names.has(skill.name)) {
        diagnostics.push({ type: "collision", message: `name "${skill.name}" collision`, path: filePath });
        continue;
      }
      names.add(skill.name);
      skills.push(skill);
    } catch (error) {
      diagnostics.push({ type: "warning", message: error?.message || String(error), path: filePath });
    }
  }

  const prompts = [];
  const promptsDir = joinRemotePath(piDir, "prompts", platform);
  const promptEntries = await listOrEmpty(fs, promptsDir);
  const promptIgnore = ignore();
  for (const entry of promptEntries || []) {
    if (!IGNORE_FILE_NAMES.includes(entry.name) || !entry.isFile) continue;
    try {
      const text = await readText(fs, joinRemotePath(promptsDir, entry.name, platform), diagnostics, entry.name);
      const patterns = ignorePatterns(text, "");
      if (patterns.length) promptIgnore.add(patterns);
    } catch {}
  }
  for (const entry of promptEntries || []) {
    if (entry.name.startsWith(".") || !entry.isFile || !entry.name.endsWith(".md") || promptIgnore.ignores(entry.name)) continue;
    const filePath = joinRemotePath(promptsDir, entry.name, platform);
    try {
      const content = await readText(fs, filePath, diagnostics, "Prompt template");
      const prompt = content === null ? null : parsePrompt(filePath, content, diagnostics);
      if (prompt && !prompts.some(row => row.name === prompt.name)) prompts.push(prompt);
    } catch (error) {
      diagnostics.push({ type: "warning", message: error?.message || String(error), path: filePath });
    }
  }

  const settingsPath = joinRemotePath(piDir, "settings.json", platform);
  let settings = {}, droppedSettings = [];
  try {
    const text = await readText(fs, settingsPath, diagnostics, "settings.json");
    if (text !== null) ({ settings, dropped: droppedSettings } = filterProjectSettings(JSON.parse(text)));
  } catch (error) {
    diagnostics.push({ type: "warning", message: `Could not read project settings: ${error?.message || error}`, path: settingsPath });
  }

  const mcpPath = joinRemotePath(piDir, "mcp.json", platform);
  let mcpText = null;
  try { mcpText = await readText(fs, mcpPath, diagnostics, "mcp.json"); }
  catch (error) { diagnostics.push({ type: "warning", message: error?.message || String(error), path: mcpPath }); }

  return {
    remotePath: root, platform, contextFiles, skills, prompts, settings, settingsPath, droppedSettings,
    mcp: { path: mcpPath, text: mcpText }, truncated: state.truncated, diagnostics, readAt: Date.now(),
  };
}

/** Pi skill objects for resources read from the server; paths stay server paths. */
export function remoteSkillObjects(resources) {
  return (resources?.skills || []).map(skill => ({
    name: skill.name, description: skill.description, filePath: skill.filePath, baseDir: skill.baseDir,
    disableModelInvocation: skill.disableModelInvocation === true,
    sourceInfo: { path: skill.filePath, source: "local", scope: "project", origin: "top-level", baseDir: skill.baseDir, remote: true },
  }));
}

function remotePromptObjects(resources) {
  return (resources?.prompts || []).map(prompt => ({
    ...prompt,
    sourceInfo: { path: prompt.filePath, source: "local", scope: "project", origin: "top-level", remote: true },
  }));
}

// Project resources win over same-name user resources, as in Pi's own order
// (package-manager.js addAutoDiscoveredResources adds project entries first).
function prependProject(project, current, kind) {
  const names = new Set(project.map(item => item.name));
  const kept = [], diagnostics = [];
  for (const item of current) {
    if (!names.has(item.name)) { kept.push(item); continue; }
    const winner = project.find(row => row.name === item.name);
    diagnostics.push({ type: "collision", message: `name "${kind === "prompt" ? "/" : ""}${item.name}" collision`, path: item.filePath,
      collision: { resourceType: kind, name: item.name, winnerPath: winner.filePath, loserPath: item.filePath } });
  }
  return { items: [...project, ...kept], diagnostics };
}

/**
 * DefaultResourceLoader options for a remote session.
 * - noContextFiles: Pi does not read instruction files from the mirror folder or
 *   any local folder above it; agentsFilesOverride supplies the user's global file
 *   (agentDir) and the server's files instead.
 * - skillsOverride/promptsOverride add the server project's Skills and prompt
 *   templates in front of the user's own, before the chat-level Skill switches
 *   (base.skillsOverride) run.
 * The local settings manager of a remote session is created with project trust
 * off, so Pi never reads the mirror's .pi folder or loads extensions from it.
 */
export function remoteResourceLoaderOptions(source, { globalContextFile, base = {} } = {}) {
  // `source` is the resources object or a function returning the current one, so
  // a /reload after the server files were read again uses the new values.
  const current = () => (typeof source === "function" ? source() : source) || null;
  const baseSkills = base.skillsOverride;
  const basePrompts = base.promptsOverride;
  const baseAgents = base.agentsFilesOverride;
  return {
    noContextFiles: true,
    agentsFilesOverride: loaded => {
      const files = [...(globalContextFile ? [globalContextFile] : []), ...(current()?.contextFiles || [])];
      const value = { ...loaded, agentsFiles: files.map(file => ({ path: file.path, content: file.content })) };
      return baseAgents ? baseAgents(value) : value;
    },
    skillsOverride: result => {
      const merged = prependProject(remoteSkillObjects(current()), result.skills, "skill");
      const value = { ...result, skills: merged.items, diagnostics: [...result.diagnostics, ...merged.diagnostics] };
      return baseSkills ? baseSkills(value) : value;
    },
    promptsOverride: result => {
      const merged = prependProject(remotePromptObjects(current()), result.prompts, "prompt");
      const value = { ...result, prompts: merged.items, diagnostics: [...result.diagnostics, ...merged.diagnostics] };
      return basePrompts ? basePrompts(value) : value;
    },
  };
}

/** The user's global instruction file from the local agentDir, as Pi loads it for any project. */
export function localGlobalContextFile(agentDir) {
  for (const name of CONTEXT_FILE_NAMES) {
    const path = join(agentDir, name);
    try {
      if (!existsSync(path) || !statSync(path).isFile()) continue;
      return { path, content: readFileSync(path, "utf8").replace(/^\uFEFF/, "") };
    } catch {}
  }
  return null;
}

// Same wait as the desktop's remote file reads (app/workspace_executor.py, 60 s).
export const REMOTE_READ_TIMEOUT_MS = 60_000;
// Longest wait at session start or before a prompt, only while the connection is
// already up or a read is already running: the SSH connect timeout of
// remote-transport.mjs (sshArgs ConnectTimeout=10, handshakeTimeoutMs 10 s).
export const CONNECTED_WAIT_MS = 10_000;

/**
 * Server resources for one remote Pi session. Session start waits for them only
 * when this process is already connected to the server, and then at most
 * CONNECTED_WAIT_MS. Otherwise the read runs in the background, the session
 * starts at once, and the next prompt waits briefly for a read still running,
 * then reloads the session with the server files (Pi's session.reload() runs
 * the resource loader again, and its overrides read the current resources).
 */
export function createRemoteProjectSession({ remoteWorkspace, getEntry, emit, mirrorDir, timeoutMs = REMOTE_READ_TIMEOUT_MS,
  connectedWaitMs = CONNECTED_WAIT_MS }) {
  const state = { resources: null, error: "", reloadPending: false, waiting: null, closed: false, entry: null, prompted: false };
  async function read(signal) {
    const entry = state.entry = await getEntry(remoteWorkspace.environment, signal);
    const platform = entry.platform || remoteWorkspace.platform || "linux";
    if (typeof entry.connection.waitForReady === "function") await entry.connection.waitForReady(signal);
    else await entry.connection.ready();
    return readRemoteProjectResources({ fs: connectionFs(entry, platform, signal), remotePath: remoteWorkspace.remotePath, platform });
  }
  function store(resources) {
    state.resources = resources;
    state.error = "";
    rememberRemoteProject(mirrorDir, resources);
  }
  function notice() {
    emit?.({ type: "notice", message: `暂未读到服务器上的项目文件（${remoteWorkspace.host || remoteWorkspace.environment}:${remoteWorkspace.remotePath}）：${state.error}。连接就绪后会自动加入，并在下一条消息前重新加载。` });
  }
  function waitInBackground(report = false) {
    if (state.waiting || state.closed) return;
    state.waiting = (async () => {
      try {
        // The connection's own reconnect rules decide how long this waits.
        const resources = await read();
        if (state.closed) return;
        store(resources);
        state.reloadPending = true;
      } catch (error) {
        state.error = error?.message || String(error);
        if (report) notice();
      } finally { state.waiting = null; }
    })();
  }
  return {
    get resources() { return state.resources; },
    get error() { return state.error; },
    async load() {
      // Already waiting for the connection: do not hold up another session start.
      if (state.waiting) return state.resources;
      let entry = null;
      try { entry = state.entry = await getEntry(remoteWorkspace.environment, AbortSignal.timeout(connectedWaitMs)); } catch {}
      if (entry?.connection?.state !== "connected") {
        waitInBackground(true);
        return state.resources;
      }
      try {
        store(await read(AbortSignal.timeout(connectedWaitMs)));
      } catch (error) {
        state.error = error?.message || String(error);
        notice();
        waitInBackground();
      }
      return state.resources;
    },
    /**
     * Before a prompt; never waits longer than CONNECTED_WAIT_MS.
     * - Server files never read and no read running (the last one failed): start
     *   one background read; wait for it only when the connection is up. Waiting for the connection
     *   calls RemoteConnection.ready() (remote-transport.mjs waitForReady), which
     *   starts a new connect when none is running; the prompt never cancels it,
     *   so a connect that has to upload the exec-server finishes on its own and
     *   the next prompt reloads with the files. At most one read per prompt.
     * - A read is running: the first prompt of the session waits for it up to the
     *   bound (session start did not); later prompts wait only while the
     *   connection is up and the files are being read, not while it is still
     *   connecting, reconnecting or uploading.
     * Pi applies resources read later on the next reload (agent-session.js reload).
     */
    async settle(signal) {
      if (state.closed || signal?.aborted) return;
      const first = !state.prompted;
      state.prompted = true;
      if (!state.waiting) {
        if (state.resources) return;
        waitInBackground();
      }
      // Connected: the read only has to read the files, so this prompt waits for it.
      if (!first && state.entry?.connection?.state !== "connected") return;
      const waiting = state.waiting;
      if (!waiting) return;
      // Stop ends this wait at once; the read itself goes on for the next prompt.
      let timer, stopped;
      await Promise.race([waiting, new Promise(resolve => {
        timer = setTimeout(resolve, connectedWaitMs);
        stopped = resolve;
        signal?.addEventListener("abort", resolve, { once: true });
      })]);
      clearTimeout(timer);
      signal?.removeEventListener("abort", stopped);
    },
    /** Read again before /reload; keep the previous values if the server is unreachable. */
    async refresh(signal) {
      const timeout = AbortSignal.timeout(timeoutMs);
      // Stopped after the read: the caller skips the reload, so the next prompt does it.
      try { store(await read(signal ? AbortSignal.any([timeout, signal]) : timeout)); state.reloadPending = Boolean(signal?.aborted); }
      catch (error) {
        // Stopped: keep the files read earlier and reload on the next prompt.
        if (signal?.aborted) { state.reloadPending = true; return state.resources; }
        state.error = error?.message || String(error); waitInBackground();
      }
      return state.resources;
    },
    takeReloadPending() { const pending = state.reloadPending; state.reloadPending = false; return pending; },
    /** The desktop just wrote the server's .pi/mcp.json; show it without reloading the session. */
    setMcpText(text) {
      if (!state.resources || typeof text !== "string") return;
      store({ ...state.resources, mcp: { ...(state.resources.mcp || {}), text } });
    },
    loaderOptions(options) { return remoteResourceLoaderOptions(() => state.resources, options); },
    mcpEntries() { return remoteMcpEntries(state.resources); },
    close() { state.closed = true; rememberRemoteProject(mirrorDir, null); },
  };
}

/** Pi's own merge of the user's global settings with the server project's allowed settings. */
export function mergeRemoteProjectSettings(Pi, globalSettings, resources) {
  const project = resources?.settings && Object.keys(resources.settings).length ? resources.settings : null;
  if (!project) return structuredClone(globalSettings || {});
  const data = { global: JSON.stringify(globalSettings || {}), project: JSON.stringify(project) };
  const storage = { withLock(scope, fn) { const next = fn(data[scope]); if (typeof next === "string") data[scope] = next; } };
  return Pi.SettingsManager.fromStorage(storage, { projectTrusted: true }).getSettings();
}

/** The project MCP servers configured on the server, for display only; never started here. */
export function remoteMcpEntries(resources) {
  const text = resources?.mcp?.text;
  if (!text) return [];
  try {
    const servers = JSON.parse(text)?.mcpServers;
    if (!servers || typeof servers !== "object" || Array.isArray(servers)) return [];
    return Object.entries(servers).map(([name, config]) => ({ name, scope: "project", remote: true, config: config && typeof config === "object" ? config : {} }));
  } catch { return []; }
}

// Process-local record of the server resources per mirror folder, so sub-agent
// loaders created by the community package see the same server project as the
// main session.
const registryKey = Symbol.for("umeko:remote-project-resources");
const registry = globalThis[registryKey] ||= new Map();
const mirrorKey = path => {
  let raw = String(path || "");
  if (raw) {
    try { raw = realpathSync(raw); } catch {}
  }
  return process.platform === "win32" ? raw.replaceAll("/", "\\").toLowerCase() : raw;
};
export function rememberRemoteProject(mirrorDir, value) {
  if (value) registry.set(mirrorKey(mirrorDir), value); else registry.delete(mirrorKey(mirrorDir));
}
export function remoteProjectFor(mirrorDir) {
  return mirrorDir ? registry.get(mirrorKey(mirrorDir)) : undefined;
}
