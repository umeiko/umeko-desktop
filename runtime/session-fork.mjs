// Strictly read-only snapshot fork for live and idle Pi JSONL sessions.
// Never mutates the source session file or prunes the source session's spills.
import {
  closeSync,
  existsSync,
  mkdirSync,
  openSync,
  readFileSync,
  renameSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { join, resolve } from "node:path";
import { randomBytes, randomUUID } from "node:crypto";
import { GATEWAY_TIMEOUT_MARKER } from "./network-retry.mjs";
import {
  collectReferencedSpillIds,
  copyReferencedSpills,
  removeOwnedSpills,
} from "./session-archive-files.mjs";

export const SNAPSHOT_SESSION_VERSION = 3;

const TRANSIENT_CONTINUE_CUSTOM_TYPES = new Set([
  "umeko-gateway-continue-context",
  "umeko-gateway-continue",
  "umeko-write-too-large-recovery",
  "umeko-output-continuation",
]);

const NON_RETRYABLE_ERROR_RE = /insufficient_quota|out of budget|quota exceeded|billing|GoUsageLimitError|FreeUsageLimitError|Monthly usage limit reached|available balance|subscription_sharing_usage_limit_exceeded|subscription_sharing_workplace_individual_usage_limit_exceeded|"code"\s*:\s*"?1308(?![0-9])|invalid.?api.?key|unauthorized|authentication|\b401\b|\b403\b|额度不足|余额不足/i;
const CONTEXT_OVERFLOW_RE = /prompt is too long|exceeds.*context (?:window|length|limit)|maximum context length|context.?window.?exceeded|request_too_large|tokens to keep from the initial prompt|\b413\b/i;
const RETRYABLE_ERROR_RE = /overloaded|server_busy|servers are currently busy|currently experiencing high demand|model is at capacity|rate.?limit|too many requests|(?<![a-z0-9])(?:429|500|502|503|504|520|524)(?![a-z0-9])|service.?(?:is.?)?(?:temporarily.?)?unavailable|server.?error|internal.?error|provider.?returned.?(?:an.?)?error|unable to forward upstream|upstream.?request.?failed|upstream_stream_read_error|stream was interrupted|http\/?2 stream failed|network.?error|connection.?error|connection.?refused|connection.?lost|other side closed|fetch failed|getaddrinfo|ENOTFOUND|EAI_AGAIN|upstream.?connect|reset before headers|socket hang up|socket connection was closed|timed? out|timeout|terminated|websocket.?(?:closed|error)|ended without|stream ended before|stream disconnected before completion|cut short after the reply had begun|pending stream has been canceled|retry delay|you can retry your request|try your request again|please retry your request|ResourceExhausted|subscription_sharing_u(?:sage|ser)_unavailable/i;

function defaultUuidv7() {
  const bytes = randomBytes(16);
  const now = BigInt(Date.now());
  bytes[0] = Number((now >> 40n) & 0xffn);
  bytes[1] = Number((now >> 32n) & 0xffn);
  bytes[2] = Number((now >> 24n) & 0xffn);
  bytes[3] = Number((now >> 16n) & 0xffn);
  bytes[4] = Number((now >> 8n) & 0xffn);
  bytes[5] = Number(now & 0xffn);
  bytes[6] = (bytes[6] & 0x0f) | 0x70;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = bytes.toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function defaultIsRetryableSnapshotError(message) {
  if (!message || message.stopReason !== "error") return false;
  const raw = typeof message.errorMessage === "string" ? message.errorMessage : "";
  if (!raw) return false;
  if (raw.includes(GATEWAY_TIMEOUT_MARKER)) return true;
  const scrubbed = raw.replace(/\[Umeko:[a-f0-9-]{36}\]/gi, "[Umeko report]");
  if (NON_RETRYABLE_ERROR_RE.test(scrubbed)) return false;
  if (CONTEXT_OVERFLOW_RE.test(scrubbed)) return false;
  return RETRYABLE_ERROR_RE.test(scrubbed);
}

function generateShortId(existingIds) {
  for (let i = 0; i < 100; i++) {
    const id = randomUUID().slice(0, 8);
    if (!existingIds.has(id)) return id;
  }
  return randomUUID();
}

function textOfContent(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter(block => block && block.type === "text" && typeof block.text === "string")
    .map(block => block.text)
    .join("\n");
}

function migrateSnapshotEntriesInMemory(entries) {
  const header = entries[0];
  const version = header?.version ?? 1;
  if (version >= SNAPSHOT_SESSION_VERSION) return;
  if (version < 2) {
    const ids = new Set();
    let prevId = null;
    for (const entry of entries) {
      if (entry.type === "session") {
        entry.version = 2;
        continue;
      }
      entry.id = generateShortId(ids);
      ids.add(entry.id);
      entry.parentId = prevId;
      prevId = entry.id;
      if (entry.type === "compaction" && typeof entry.firstKeptEntryIndex === "number") {
        const target = entries[entry.firstKeptEntryIndex];
        if (target && target.type !== "session") {
          entry.firstKeptEntryId = target.id;
        }
        delete entry.firstKeptEntryIndex;
      }
    }
  }
  if (version < 3) {
    for (const entry of entries) {
      if (entry.type === "session") {
        entry.version = 3;
        continue;
      }
      if (entry.type === "message" && entry.message?.role === "hookMessage") {
        entry.message.role = "custom";
      }
    }
  }
}

/**
 * Read a session JSONL file strictly read-only, parsing ONLY complete
 * `\n`-terminated valid JSONL lines so a concurrently appending writer can
 * never cause torn-line reads or file mutation.
 */
export function readSnapshotEntries(filePath) {
  const raw = readFileSync(filePath, "utf8");
  const lastNewline = raw.lastIndexOf("\n");
  if (lastNewline < 0) return null;
  const complete = raw.slice(0, lastNewline);
  const parsed = [];
  for (const rawLine of complete.split("\n")) {
    const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
    if (!line.trim()) continue;
    try {
      const entry = JSON.parse(line);
      if (entry && typeof entry === "object" && !Array.isArray(entry)) {
        parsed.push(entry);
      }
    } catch {
      // Skip malformed lines identically to Pi's loadEntriesFromFile().
    }
  }
  if (parsed.length === 0) return null;
  const header = parsed[0];
  if (header.type !== "session" || typeof header.id !== "string" || !header.id) {
    throw new Error(`Session file is not a valid session: ${filePath}`);
  }
  migrateSnapshotEntriesInMemory(parsed);

  const byId = new Map();
  const labelsById = new Map();
  const labelTimestampsById = new Map();
  const entries = [];
  let rawLeafId = null;
  let latestSessionName;

  for (let i = 1; i < parsed.length; i++) {
    const entry = parsed[i];
    if (entry.type === "session") continue;
    entries.push(entry);
    if (typeof entry.id === "string" && entry.id) {
      byId.set(entry.id, entry);
      rawLeafId = entry.id;
    }
    if (entry.type === "label") {
      if (entry.label) {
        labelsById.set(entry.targetId, entry.label);
        labelTimestampsById.set(entry.targetId, entry.timestamp);
      } else {
        labelsById.delete(entry.targetId);
        labelTimestampsById.delete(entry.targetId);
      }
    }
    if (entry.type === "session_info") {
      latestSessionName = typeof entry.name === "string" && entry.name.trim() ? entry.name.trim() : undefined;
    }
  }

  return {
    header,
    entries,
    byId,
    labelsById,
    labelTimestampsById,
    rawLeafId,
    latestSessionName,
  };
}

export function buildBranchPath(byId, leafId) {
  if (!leafId) return [];
  const path = [];
  const seen = new Set();
  let current = byId.get(leafId);
  while (current && !seen.has(current.id)) {
    seen.add(current.id);
    path.push(current);
    current = current.parentId ? byId.get(current.parentId) : undefined;
  }
  path.reverse();
  return path;
}

function isSubstantiveBoundary(entry) {
  if (!entry) return false;
  if (entry.type === "message") {
    return ["user", "assistant", "bashExecution"].includes(entry.message?.role);
  }
  return entry.type === "compaction" || entry.type === "branch_summary" || entry.type === "custom_message";
}

function isRunningSyncCompaction(entry, settledEventIds) {
  if (entry?.type !== "custom" || entry.customType !== "umeko-compaction") return false;
  const data = entry.data;
  if (!data || data.version !== 2 || data.state !== "running") return false;
  return !(typeof data.eventId === "string" && data.eventId && settledEventIds.has(data.eventId));
}

/**
 * Walk back from the tip of a branch past any trailing in-flight / transient
 * state (unresolved assistant toolUse batch without all matching toolResults,
 * trailing running sync umeko-compaction, trailing transient continuation
 * prompts, or trailing transient retryable stopReason="error" entry and its
 * context_edit omission). Returns the clean leaf entry ID, or null if none.
 */
export function resolveCleanSnapshotLeaf(branch, { isRetryableError = defaultIsRetryableSnapshotError } = {}) {
  if (!Array.isArray(branch) || branch.length === 0) return null;
  let end = branch.length - 1;

  while (end >= 0) {
    let trimmed = false;

    // 1. Trim trailing running sync umeko-compaction without a terminal entry.
    const settledCompactions = new Set();
    for (let i = 0; i <= end; i++) {
      const e = branch[i];
      if (
        e?.type === "custom" &&
        e.customType === "umeko-compaction" &&
        e.data?.version === 2 &&
        e.data.state !== "running" &&
        typeof e.data.eventId === "string" &&
        e.data.eventId
      ) {
        settledCompactions.add(e.data.eventId);
      }
    }
    for (let i = end; i >= 0; i--) {
      const e = branch[i];
      if (isRunningSyncCompaction(e, settledCompactions)) {
        end = i - 1;
        trimmed = true;
        break;
      }
      if (isSubstantiveBoundary(e)) break;
    }
    if (trimmed) continue;

    // 2. Find the last substantive boundary and inspect trailing toolResults /
    //    context_edits after it.
    const toolResultIds = new Set();
    const omittedTargetIds = new Set();
    let boundaryIdx = -1;
    for (let i = end; i >= 0; i--) {
      const e = branch[i];
      if (e?.type === "message" && e.message?.role === "toolResult") {
        if (typeof e.message.toolCallId === "string" && e.message.toolCallId) {
          toolResultIds.add(e.message.toolCallId);
        }
        continue;
      }
      if (e?.type === "context_edit" && e.replacement === null && typeof e.targetId === "string") {
        omittedTargetIds.add(e.targetId);
        continue;
      }
      if (isSubstantiveBoundary(e)) {
        boundaryIdx = i;
        break;
      }
    }

    if (boundaryIdx < 0) {
      if (toolResultIds.size > 0) {
        // Orphaned toolResult with no preceding assistant message.
        return null;
      }
      break;
    }

    const boundary = branch[boundaryIdx];

    // 2a. Trailing internal continuation custom_message (in-flight retry/continuation).
    if (boundary.type === "custom_message" && TRANSIENT_CONTINUE_CUSTOM_TYPES.has(boundary.customType)) {
      end = boundaryIdx - 1;
      continue;
    }

    // 2b. Trailing assistant message checks.
    if (boundary.type === "message" && boundary.message?.role === "assistant") {
      const message = boundary.message;
      const calls = Array.isArray(message.content)
        ? message.content.filter(block => block?.type === "toolCall")
        : [];
      const missingToolResult = calls.some(call => typeof call?.id !== "string" || !call.id || !toolResultIds.has(call.id));
      const unresolvedToolUse =
        (message.stopReason === "toolUse" && (calls.length === 0 || missingToolResult)) ||
        (calls.length > 0 && !message.stopReason && missingToolResult);
      if (unresolvedToolUse) {
        end = boundaryIdx - 1;
        continue;
      }

      if (message.stopReason === "error") {
        const isTransient = Boolean(isRetryableError(message)) || (
          omittedTargetIds.has(boundary.id) &&
          !CONTEXT_OVERFLOW_RE.test(String(message.errorMessage || ""))
        );
        if (isTransient) {
          end = boundaryIdx - 1;
          continue;
        }
      }
    } else if (toolResultIds.size > 0) {
      // Orphaned toolResults after a non-assistant boundary.
      end = boundaryIdx;
      continue;
    }

    break;
  }

  return end >= 0 ? branch[end].id : null;
}

export function computeForkTitle(sourceTitle, existingSessions = []) {
  const base = String(sourceTitle || "").replace(/[\r\n]+/g, " ").trim() || "新会话";
  const stripped = base.replace(/^(?:\(Fork\d+\)\s*)+/i, "").trim() || "新会话";
  let number = 1;
  for (const session of existingSessions || []) {
    const name = String(session?.name || "").replace(/[\r\n]+/g, " ").trim();
    const match = /^\(Fork(\d+)\)\s+(.*)$/i.exec(name);
    if (match && match[2] === stripped) {
      number = Math.max(number, Number(match[1]) + 1);
    }
  }
  return `(Fork${number}) ${stripped}`;
}

/**
 * Create a brand-new forked session file and copy its branch-referenced spills
 * from a strictly read-only snapshot of `targetFile`.
 */
export async function createReadOnlySnapshotFork({
  targetFile,
  sessionDir,
  cwdOverride,
  defaultCwd,
  entryId,
  createSessionId = defaultUuidv7,
  resolvePath = resolve,
  listSessions,
  isRetryableError = defaultIsRetryableSnapshotError,
} = {}) {
  if (!targetFile) throw new Error("缺少源会话文件路径");
  const resolvedTargetFile = resolvePath(targetFile);
  if (!existsSync(resolvedTargetFile)) {
    throw new Error("Pi 会话文件不存在，未创建替代会话");
  }

  const snapshot = readSnapshotEntries(resolvedTargetFile);
  if (!snapshot || !snapshot.rawLeafId) {
    throw new Error("会话内容尚未落盘，请稍候再试");
  }

  let targetLeafId;
  if (entryId) {
    if (!snapshot.byId.has(entryId)) {
      throw new Error(`Invalid entry ID for forking: ${entryId}`);
    }
    targetLeafId = entryId;
  } else {
    const fullBranch = buildBranchPath(snapshot.byId, snapshot.rawLeafId);
    targetLeafId = resolveCleanSnapshotLeaf(fullBranch, { isRetryableError });
    if (!targetLeafId) {
      throw new Error("当前会话尚无稳定的已落盘记录，请稍候再试");
    }
  }

  const path = buildBranchPath(snapshot.byId, targetLeafId);
  if (path.length === 0) {
    throw new Error(`Entry ${targetLeafId} not found`);
  }

  // Match Pi SessionManager.createBranchedSession semantics:
  // strip inline label entries, re-chain parentId, rewrite compaction.firstKeptEntryId.
  const pathWithoutLabels = [];
  const replacementByLabelId = new Map();
  const pendingLabelIds = [];
  let pathParentId = null;
  for (const entry of path) {
    if (entry.type === "label") {
      pendingLabelIds.push(entry.id);
      continue;
    }
    for (const labelId of pendingLabelIds) {
      replacementByLabelId.set(labelId, entry.id);
    }
    pendingLabelIds.length = 0;
    pathWithoutLabels.push(
      entry.type === "compaction"
        ? {
            ...entry,
            parentId: pathParentId,
            firstKeptEntryId:
              entry.firstKeptEntryId === entry.id
                ? entry.id
                : (replacementByLabelId.get(entry.firstKeptEntryId) ?? entry.firstKeptEntryId),
          }
        : { ...entry, parentId: pathParentId },
    );
    pathParentId = entry.id;
  }

  if (pathWithoutLabels.length === 0) {
    throw new Error("当前会话尚无稳定的已落盘记录，请稍候再试");
  }

  const firstUserInBranch = pathWithoutLabels.find(e => e.type === "message" && e.message?.role === "user");
  const firstUserAnywhere = firstUserInBranch || snapshot.entries.find(e => e.type === "message" && e.message?.role === "user");
  const sourceTitle =
    snapshot.latestSessionName ||
    textOfContent(firstUserAnywhere?.message?.content).slice(0, 28) ||
    "新会话";
  const existingSessions = listSessions ? await listSessions() : [];
  const forkTitle = computeForkTitle(sourceTitle, existingSessions);

  const newSessionId = createSessionId();
  const timestamp = new Date().toISOString();
  const fileTimestamp = timestamp.replace(/[:.]/g, "-");
  const resolvedSessionDir = resolvePath(sessionDir);
  mkdirSync(resolvedSessionDir, { recursive: true });
  const newSessionFile = join(resolvedSessionDir, `${fileTimestamp}_${newSessionId}.jsonl`);
  const branchCwd = resolvePath(
    cwdOverride ?? (typeof snapshot.header.cwd === "string" && snapshot.header.cwd ? snapshot.header.cwd : defaultCwd || process.cwd()),
  );

  const newHeader = {
    type: "session",
    version: SNAPSHOT_SESSION_VERSION,
    id: newSessionId,
    timestamp,
    cwd: branchCwd,
    parentSession: resolvedTargetFile,
  };

  // Recreate resolved labels for entries retained on this branch.
  const pathEntryIds = new Set(pathWithoutLabels.map(e => e.id));
  const usedIds = new Set(pathEntryIds);
  let parentId = pathWithoutLabels[pathWithoutLabels.length - 1]?.id ?? null;
  const labelEntries = [];
  for (const [targetId, label] of snapshot.labelsById) {
    if (!pathEntryIds.has(targetId)) continue;
    const id = generateShortId(usedIds);
    usedIds.add(id);
    labelEntries.push({
      type: "label",
      id,
      parentId,
      timestamp: snapshot.labelTimestampsById.get(targetId) || timestamp,
      targetId,
      label,
    });
    parentId = id;
  }

  const sanitizedName = forkTitle.replace(/[\r\n]+/g, " ").trim();
  const sessionInfoEntry = {
    type: "session_info",
    id: generateShortId(usedIds),
    parentId,
    timestamp: new Date().toISOString(),
    name: sanitizedName,
  };
  usedIds.add(sessionInfoEntry.id);

  const outputEntries = [newHeader, ...pathWithoutLabels, ...labelEntries, sessionInfoEntry];
  const serialized = outputEntries.map(entry => JSON.stringify(entry)).join("\n") + "\n";

  const tempFile = join(resolvedSessionDir, `.fork-${newSessionId}-${randomUUID().slice(0, 8)}.tmp`);
  let fd;
  let renamed = false;
  let spillsCopied = false;
  try {
    fd = openSync(tempFile, "wx", 0o600);
    writeFileSync(fd, serialized, "utf8");
    closeSync(fd);
    fd = undefined;

    const spillIds = collectReferencedSpillIds(pathWithoutLabels);
    let copiedSpills = [];
    if (spillIds.size > 0) {
      spillsCopied = true;
      const copied = await copyReferencedSpills(resolvedTargetFile, newSessionFile, spillIds);
      if (copied.missing.length) {
        throw new Error("分支归档文件缺失：" + copied.missing.join(", "));
      }
      copiedSpills = copied.copied;
    }

    renameSync(tempFile, newSessionFile);
    renamed = true;

    return {
      id: newSessionId,
      file: newSessionFile,
      title: sanitizedName,
      cwd: branchCwd,
      sourceFile: resolvedTargetFile,
      leafId: targetLeafId,
      copiedSpills,
    };
  } catch (error) {
    if (fd !== undefined) {
      try { closeSync(fd); } catch {}
    }
    try { rmSync(tempFile, { force: true }); } catch {}
    if (spillsCopied || renamed) {
      await removeOwnedSpills(newSessionFile).catch(() => {});
    }
    if (renamed) {
      try { rmSync(newSessionFile, { force: true }); } catch {}
    }
    throw error;
  }
}
