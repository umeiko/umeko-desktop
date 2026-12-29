import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { createHash, randomUUID } from "node:crypto";

export const ARCHIVE_GREP = "session_archive_grep";
export const ARCHIVE_EXPAND = "session_archive_expand";
export const ARCHIVE_VERSION = 1;

// The bridge can publish a new manager before its asynchronous copy finishes.
const archiveCopies = new WeakMap();
export function waitForArchiveCopy(manager) {
  return archiveCopies.get(manager);
}

export function copySessionArchive(source, manager, { output, branchOnly = false, fork = false } = {}) {
  const target = output ?? manager.getSessionFile();
  if (!source || !target || canonical(source) === canonical(target)) return;
  const entries = branchOnly ? manager.getBranch() : manager.getEntries();
  const ids = collectReferencedSpillIds(entries);
  const copy = copyReferencedSpills(source, target, ids).then(result => {
    if (fork && result.missing.length) throw new Error("分支归档文件缺失：" + result.missing.join(", "));
    return result;
  });
  if (!output) archiveCopies.set(manager, copy);
  return copy;
}
export const ARCHIVE_DETAILS_KEY = "umekoArchive";
export const SPILL_ID_RE = /^sp_[a-f0-9]{16,64}$/;

const EXTENSIONS = new Set(["json", "jsonl", "csv", "tsv", "md", "txt"]);
const MAX_TOKENS = 4096;
const resolved = value => path.resolve(String(value));
const spillDirectory = file => `${resolved(file)}.spills`;
const object = value => value && typeof value === "object" && !Array.isArray(value);

function canonical(value) {
  let result = path.normalize(resolved(value));
  if (process.platform === "win32") result = result.toLowerCase();
  return result;
}

export function archiveCacheDir(dataDir, sessionFile) {
  const key = createHash("sha256").update(canonical(sessionFile), "utf8").digest("hex").slice(0, 24);
  let directory = resolved(dataDir);
  for (const segment of ["cache", "session-archive-v1", key]) {
    directory = path.join(directory, segment);
    noSymlink(directory);
  }
  return directory;
}

export function spillPath(sessionFile, spillId) {
  if (typeof spillId !== "string" || !SPILL_ID_RE.test(spillId)) return undefined;
  const directory = spillDirectory(sessionFile);
  noSymlink(directory);
  for (const ext of EXTENSIONS) {
    const file = path.join(directory, spillId + "." + ext);
    const stat = fs.lstatSync(file, { throwIfNoEntry: false });
    if (stat?.isFile() && stat.nlink === 1) return file;
  }
  return undefined;
}

export function tokenBytes(maxTokens, defaultTokens = 2048) {
  const value = Number.isFinite(maxTokens) ? Math.floor(maxTokens) : defaultTokens;
  return Math.max(1, Math.floor(Math.min(MAX_TOKENS, Math.max(1, value)) * 3.5));
}

export function utf8Prefix(text, bytes) {
  const buffer = Buffer.from(String(text), "utf8");
  let end = Math.max(0, Math.min(buffer.length, Math.floor(Number(bytes) || 0)));
  while (end > 0 && end < buffer.length && (buffer[end] & 0xc0) === 0x80) end--;
  return buffer.subarray(0, end).toString("utf8");
}

function boundary(buffer, offset) {
  return offset >= buffer.length || (buffer[offset] & 0xc0) !== 0x80;
}
const snapStart = (buffer, offset) => { while (offset < buffer.length && !boundary(buffer, offset)) offset++; return offset; };
const snapEnd = (buffer, offset) => { while (offset > 0 && !boundary(buffer, offset)) offset--; return offset; };

function startsOf(buffer) {
  const starts = [0];
  for (let i = 0; i < buffer.length; i++) if (buffer[i] === 10) starts.push(i + 1);
  return starts;
}
function lineAt(starts, byte) {
  let low = 0, high = starts.length - 1;
  while (low <= high) { const mid = (low + high) >> 1; if (starts[mid] <= byte) low = mid + 1; else high = mid - 1; }
  return Math.max(1, high + 1);
}
function validate(id) { if (typeof id !== "string" || !SPILL_ID_RE.test(id)) throw new Error("spillId 无效"); }
function noSymlink(target) {
  if (fs.lstatSync(target, { throwIfNoEntry: false })?.isSymbolicLink())
    throw new Error("归档路径包含符号链接");
}
function ensureDir(directory) {
  noSymlink(directory);
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  if (!fs.lstatSync(directory).isDirectory()) throw new Error("归档目录无效");
}
export function ensureArchiveCacheDir(dataDir, sessionFile) {
  const directory = archiveCacheDir(dataDir, sessionFile);
  ensureDir(directory);
  return directory;
}

export async function saveSpill({ sessionFile, text, ext, spillId } = {}) {
  let fd, temporary;
  try {
    if (!EXTENSIONS.has(ext)) throw new Error("spill 扩展名无效");
    spillId ??= "sp_" + randomUUID().replaceAll("-", ""); validate(spillId);
    const directory = spillDirectory(sessionFile);
    ensureDir(directory);
    const finalPath = path.join(directory, `${spillId}.${ext}`);
    if (fs.lstatSync(finalPath, { throwIfNoEntry: false })) throw new Error("归档文件已存在");
    temporary = path.join(directory, ".tmp." + randomUUID());
    fd = fs.openSync(temporary, "wx", 0o600);
    fs.writeFileSync(fd, String(text ?? ""), "utf8"); fs.closeSync(fd); fd = undefined;
    fs.renameSync(temporary, finalPath);
    try { fs.chmodSync(finalPath, 0o444); }
    catch (error) {
      if (process.platform !== "win32") { fs.unlinkSync(finalPath); throw error; }
    }
    return { ok: true, spillId, path: finalPath, ext };
  } catch (error) {
    if (fd !== undefined) try { fs.closeSync(fd); } catch {}
    if (temporary) try { fs.rmSync(temporary, { force: true }); } catch {}
    return { ok: false, error: error?.message || String(error) };
  }
}

export async function readSpillSlice({
  sessionFile, spillId, startLine = 1, lineCount, query, contextLines = 5, byteOffset, maxTokens = 2048, jsonBudget = false,
} = {}) {
  try {
    validate(spillId);
    const file = spillPath(sessionFile, spillId);
    if (!file) return { ok: false, code: "archive_missing", error: "归档文件不存在：" + spillId };
    const buffer = await fsp.readFile(file);
    const starts = startsOf(buffer), budget = jsonBudget ? 1024 * 1024 : tokenBytes(maxTokens);
    let start = 0, end = buffer.length;
    let resume;
    if (byteOffset !== undefined) {
      if (!Number.isSafeInteger(byteOffset) || byteOffset < 0) throw new Error("字节偏移量无效");
      start = snapStart(buffer, Math.min(byteOffset, buffer.length));
    } else if (typeof query === "string" && query.length) {
      const text = buffer.toString("utf8");
      const match = new RegExp(query.replace(/[.*+?^$()|[\]\\{}]/g, "\\$&"), "iu").exec(text);
      if (!match) return { ok: false, code: "archive_no_match", error: "未找到匹配文本" };
      const at = Buffer.byteLength(text.slice(0, match.index));
      const length = Buffer.byteLength(match[0]);
      const line = lineAt(starts, at) - 1;
      const context = Number.isInteger(contextLines) ? Math.max(0, contextLines) : 5;
      start = starts[Math.max(0, line - context)];
      end = starts[line + context + 1] ?? buffer.length;
      const lineEnd = text.indexOf("\n", match.index);
      const lineStart = match.index ? text.lastIndexOf("\n", match.index - 1) + 1 : 0;
      if (starts.length === 1 || (lineEnd < 0 ? text.length : lineEnd) - lineStart > 4096 ||
          at + length > start + budget) {
        start = snapStart(buffer, Math.max(start, at - Math.max(0, Math.floor((budget - length) / 2))));
      }
    } else {
      if (!Number.isSafeInteger(startLine) || startLine < 1 || startLine > starts.length)
        throw new Error("起始行超出范围");
      start = starts[startLine - 1];
      if (Number.isSafeInteger(lineCount) && lineCount > 0) {
        resume = starts[startLine - 1 + lineCount];
        if (resume !== undefined) {
          end = resume - 1;
          if (end > start && buffer[end - 1] === 13) end--;
        }
      }
    }
    const limit = end;
    end = snapEnd(buffer, Math.min(limit, start + budget));
    if (end === start && start < limit) end = snapStart(buffer, start + 1);
    const truncated = end < limit;
    const next = truncated ? end : resume ?? end;
    const hasMore = next < buffer.length;
    return {
      ok: true, spillId, content: buffer.toString("utf8", start, end),
      actualStartLine: lineAt(starts, start), actualEndLine: lineAt(starts, Math.max(start, end - 1)),
      actualStartByte: start, actualEndByte: end,
      nextLine: hasMore ? lineAt(starts, next) : undefined, nextByteOffset: hasMore ? next : undefined,
      totalLines: starts.length, totalBytes: buffer.length, hasMore, truncated,
    };
  } catch (error) {
    return { ok: false, code: error.code === "ENOENT" ? "archive_missing" : "archive_error", error: error.message };
  }
}

export function extractSpillRef(entry) {
  const details = entry?.type === "message" && entry.message?.role === "toolResult" && entry.message?.details?.[ARCHIVE_DETAILS_KEY];
  return object(details) && typeof details.spillId === "string" && SPILL_ID_RE.test(details.spillId || "") ? { ...details, spillId: details.spillId } : undefined;
}
export function collectReferencedSpillIds(entries) {
  const result = new Set(); for (const entry of entries || []) { const ref = extractSpillRef(entry); if (ref) result.add(ref.spillId); } return result;
}

export async function copyReferencedSpills(sourceSessionFile, targetSessionFile, spillIds) {
  const copied = [], missing = [], directory = spillDirectory(targetSessionFile);
  for (const id of new Set(spillIds)) {
    if (typeof id !== "string" || !SPILL_ID_RE.test(id)) continue;
    const source = spillPath(sourceSessionFile, id);
    if (!source) { missing.push(id); continue; }
    ensureDir(directory);
    const target = path.join(directory, path.basename(source));
    const temporary = path.join(directory, ".tmp." + randomUUID());
    try {
      const existing = fs.lstatSync(target, { throwIfNoEntry: false });
      if (existing && (!existing.isFile() || existing.nlink !== 1)) throw new Error("归档目标无效");
      await fsp.copyFile(source, temporary, fs.constants.COPYFILE_EXCL);
      if (existing && process.platform === "win32") await fsp.chmod(target, 0o600);
      try { await fsp.rename(temporary, target); }
      finally {
        if (existing && process.platform === "win32") await fsp.chmod(target, 0o444);
      }
      await fsp.chmod(target, 0o444);
      copied.push(id);
    } catch (error) {
      await fsp.chmod(temporary, 0o600).catch(() => {});
      await fsp.rm(temporary, { force: true }).catch(() => {});
      if (error.code !== "ENOENT") throw error;
      missing.push(id);
    }
  }
  return { copied, missing };
}

async function cleanDirectory(directory, { cache = false, keep } = {}) {
  noSymlink(directory);
  const removed = [];
  let rows;
  try { rows = await fsp.readdir(directory, { withFileTypes: true }); }
  catch (error) { if (error.code === "ENOENT") return { removed }; throw error; }
  for (const row of rows) {
    const name = row.name;
    const id = path.parse(name).name;
    const owned = cache ? /^index-[\w-]+\.sqlite(?:-wal|-shm|-journal)?$/.test(name)
      : name.startsWith(".tmp.") || (SPILL_ID_RE.test(id) && EXTENSIONS.has(path.extname(name).slice(1)));
    if (!owned || keep?.has(id)) continue;
    const target = path.join(directory, name);
    const stat = await fsp.lstat(target);
    if (stat.isSymbolicLink()) {
      if (!keep) await fsp.unlink(target);
      continue;
    }
    if (!stat.isFile() || stat.nlink !== 1) continue;
    if (!cache && process.platform === "win32") await fsp.chmod(target, 0o600);
    await fsp.unlink(target);
    removed.push(name);
  }
  // An unexpected child keeps deletion retryable without ever traversing it.
  if (!keep) await fsp.rmdir(directory);
  return { removed };
}

export function removeOwnedSpills(sessionFile) {
  return cleanDirectory(spillDirectory(sessionFile));
}

export function removeOwnedArchiveCache(dataDir, sessionFile) {
  return cleanDirectory(archiveCacheDir(dataDir, sessionFile), { cache: true });
}

export function pruneOrphanSpills(sessionFile, allTreeEntries, activeSpillIds = new Set()) {
  const keep = new Set([...collectReferencedSpillIds(allTreeEntries), ...activeSpillIds]);
  return cleanDirectory(spillDirectory(sessionFile), { keep });
}
