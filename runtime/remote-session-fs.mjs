// Server file access for runtime tools in a remote project session. Pi's cwd is
// a local mirror folder; tools that show, read or create files must use the
// server's files instead. A server file is shown through a local copy in the
// shared preview cache, and the server path stays the file's identity (the same
// approach as dsh-remote's file references: download a copy, keep the remote path).
import { createHash, randomUUID } from "node:crypto";
import { chmod, mkdir, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import {
  nativePathFromUri,
  normalizeRemotePath,
  remotePathToUri,
  resolveRemoteWorkspacePath,
} from "./remote-paths.mjs";

export const REMOTE_SESSION_FS = Symbol.for("umeko:remote-session-fs");
// Files above this size get a card without a local copy; the desktop downloads
// them when the user opens the card.
export const REMOTE_PREVIEW_DOWNLOAD_LIMIT = 64 * 1024 * 1024;

const isMissingError = error => /ENOENT|not found|no such file|cannot find|os error 2\b|os error 3\b|系统找不到指定的文件|系统找不到指定的路径/i.test(String(error?.message ?? error));

/** The remote fs of the current bridge session, or null for a local session. */
export function currentRemoteSessionFs() {
  try {
    return globalThis[REMOTE_SESSION_FS]?.() || null;
  } catch {
    return null;
  }
}

// Same rule as the desktop's cache file name, so both sides share one copy:
// basename on the server platform, reserved characters replaced, 120 characters.
export function remotePreviewName(serverPath, platform) {
  const value = String(serverPath ?? "");
  let name;
  if (platform === "windows") {
    const rest = value.replace(/^[A-Za-z]:/, "");
    name = rest.slice(Math.max(rest.lastIndexOf("/"), rest.lastIndexOf("\\")) + 1);
  } else {
    name = value.slice(value.lastIndexOf("/") + 1);
  }
  name ||= "preview.txt";
  const safe = Array.from(name, ch => '<>:"/\\|?*'.includes(ch) ? "_" : ch).slice(0, 120).join("");
  return safe || "preview.txt";
}

export function remotePreviewCachePath(dataDir, environment, serverPath, platform) {
  const digest = createHash("sha256").update(`${environment}:${serverPath}`, "utf8").digest("hex").slice(0, 16);
  return join(dataDir, "cache", "remote-previews", digest, remotePreviewName(serverPath, platform));
}

async function writable(path) {
  await chmod(path, 0o666).catch(() => {});
}

export function createRemoteSessionFs({ remoteWorkspace, getEntry, dataDir }) {
  if (!remoteWorkspace?.environment || !remoteWorkspace?.remotePath) {
    throw new Error("remoteWorkspace requires environment and remotePath");
  }
  if (!dataDir) throw new Error("A data directory is required for remote previews");
  const { environment, host, platform: configuredPlatform, remotePath } = remoteWorkspace;
  let known;
  const installs = new Map();

  async function context(signal) {
    const entry = await getEntry(environment, signal);
    const platform = entry.platform || configuredPlatform || "linux";
    const remoteRoot = normalizeRemotePath(remotePath, platform);
    const info = typeof entry.connection.waitForReady === "function"
      ? await entry.connection.waitForReady(signal)
      : await entry.connection.ready();
    const home = info?.userHomeDir || info?.cwd;
    const homeDir = home ? nativePathFromUri(home, platform) : "";
    known = { platform, remoteRoot, homeDir };
    return { entry, platform, remoteRoot, homeDir };
  }

  const currentPlatform = () => known?.platform || configuredPlatform || "linux";

  async function resolve(raw, { mirrorDir = "" } = {}, signal) {
    const { platform, remoteRoot, homeDir } = await context(signal);
    return resolveRemoteWorkspacePath(remoteRoot, raw, { mirrorDir, platform, homeDir });
  }

  // For synchronous callers: uses the last connection facts, never waits.
  function resolveKnown(raw, { mirrorDir = "" } = {}) {
    const platform = currentPlatform();
    return resolveRemoteWorkspacePath(normalizeRemotePath(remotePath, platform), raw,
      { mirrorDir, platform, homeDir: known?.homeDir || "" });
  }

  async function stat(serverPath, signal) {
    const { entry, platform } = await context(signal);
    try {
      return await entry.connection.rpc("fs/getMetadata", {
        path: remotePathToUri(serverPath, platform), followSymlinks: true,
      }, { signal });
    } catch (error) {
      if (isMissingError(error)) return null;
      throw error;
    }
  }

  function cachePath(serverPath) {
    return remotePreviewCachePath(dataDir, environment, serverPath, configuredPlatform || currentPlatform());
  }

  // Whole-file download through the chunked transfer, which checks SHA-256 and
  // replaces the cache file atomically. The copy is read-only like the desktop's.
  async function download(serverPath, signal) {
    const { entry, platform } = await context(signal);
    const target = cachePath(serverPath);
    await mkdir(dirname(target), { recursive: true });
    await writable(target);
    let source = serverPath;
    try {
      // The transfer does not follow symbolic links; download the real file.
      const canon = await entry.connection.rpc("fs/canonicalize", { path: remotePathToUri(serverPath, platform) }, { signal });
      if (canon?.path) source = normalizeRemotePath(nativePathFromUri(canon.path, platform), platform);
    } catch (error) {
      signal?.throwIfAborted();
      if (isMissingError(error)) throw error;
    }
    await entry.files.execute({ action: "download", path: source, localPath: target }, { signal, cwd: dirname(target) });
    await chmod(target, 0o444).catch(() => {});
    return target;
  }

  // Chunked upload; parent folders are created on the server.
  async function upload(source, serverPath, signal) {
    const { entry } = await context(signal);
    const args = Buffer.isBuffer(source)
      ? { action: "write", path: serverPath, content: source.toString("base64"), encoding: "base64" }
      : { action: "upload", path: serverPath, localPath: source };
    await entry.files.execute(args, { signal, cwd: dataDir });
    return serverPath;
  }

  // Store bytes that are already known (for example a generated file) as the
  // cache copy of a server path.
  async function writeCache(serverPath, data) {
    const target = cachePath(serverPath);
    await mkdir(dirname(target), { recursive: true });
    // Each write has its own temporary name, so writers of the same copy never
    // remove or rename each other's file. Installs of one copy run one after
    // another: on Windows a rename over a copy another write has just made
    // read-only fails.
    const temporary = join(dirname(target), `.${randomUUID()}.part`);
    try {
      await writeFile(temporary, data);
      const previous = installs.get(target) || Promise.resolve();
      const current = previous.catch(() => {}).then(async () => {
        await writable(target);
        await rename(temporary, target);
        await chmod(target, 0o444).catch(() => {});
      });
      installs.set(target, current);
      try { await current; } finally { if (installs.get(target) === current) installs.delete(target); }
    } finally {
      await rm(temporary, { force: true });
    }
    return target;
  }

  async function remove(serverPath, signal) {
    const { entry, platform } = await context(signal);
    await entry.connection.rpc("fs/remove", {
      path: remotePathToUri(serverPath, platform), recursive: false, force: true, followSymlinks: false,
    }, { signal, retry: false });
  }

  function sourceFields(serverPath) {
    const label = host || environment;
    return { source: "remote", environment, host: label, platform: currentPlatform(), serverPath, display: `${label}:${serverPath}` };
  }

  return {
    environment, context, resolve, resolveKnown, stat, cachePath, download, upload, writeCache, remove, sourceFields,
    get platform() { return currentPlatform(); },
  };
}
