import fs from 'node:fs';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { setImmediate as yieldTurn } from 'node:timers/promises';
import {
  ARCHIVE_GREP, ARCHIVE_EXPAND, ensureArchiveCacheDir, extractSpillRef,
  spillPath, tokenBytes, utf8Prefix, waitForArchiveCopy,
} from './session-archive-files.mjs';

const chunkSize = 256 * 1024;
const roles = new Set(['user', 'assistant', 'toolResult', 'bashExecution', 'custom']);

function displayText(message, edit) {
  if (message.role === 'bashExecution')
    return [message.command, message.output].filter(Boolean).join('\n');
  const content = edit ? edit.content : message.content;
  if (typeof content === 'string') return content;
  return Array.isArray(content) ? content.filter(b => b?.type === 'text').map(b => b.text).join('\n') : '';
}

function branchInfo(branch, file) {
  const edits = new Map();
  let compact, editId;
  for (const e of branch) {
    if (e.type === 'compaction') compact = e;
    if (e.type === 'context_edit') {
      edits.set(e.targetId, e.replacement);
      editId = e.id;
    }
  }
  const boundary = compact ? branch.findIndex(e => e.id === compact.firstKeptEntryId) : -1;
  const key = JSON.stringify([file, branch.at(-1)?.id, branch.length, editId, compact?.id]);
  return { edits, boundary, key };
}

function project(rows, entry, i, info) {
  const m = entry.type === 'message' ? entry.message :
    entry.type === 'custom_message' ? { ...entry, role: 'custom' } : null;
  const edit = info.edits.get(entry.id);
  if (!m || edit === null || !roles.has(m.role)) return;
  if (m.role === 'custom' && (!m.display || m.customType === 'umeko-compaction')) return;
  if (m.role === 'toolResult' && [ARCHIVE_GREP, ARCHIVE_EXPAND].includes(m.toolName)) return;
  const text = displayText(m, edit);
  const spillRef = extractSpillRef(entry);
  if (!text && !spillRef) return;
  rows.push({ seq: rows.length + 1, entryId: entry.id, role: m.role, toolName: m.toolName,
    timestamp: entry.timestamp ?? m.timestamp, compacted: i < info.boundary, text, spillRef });
}

export function resolveActiveBranch(sessionManager) {
  const branch = sessionManager.getBranch(), info = branchInfo(branch), rows = [];
  branch.forEach((entry, i) => project(rows, entry, i, info));
  return rows;
}

export function normalizeSearchText(text) {
  return text.replace(/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/gu,
    ' $& ').replace(/\s+/gu, ' ').trim();
}

export function buildFtsQuery(query, operator = 'AND') {
  return query.trim().split(/\s+/u).filter(Boolean)
    .map(word => '"' + normalizeSearchText(word).replaceAll('"', '""') + '"')
    .join(operator === 'OR' ? ' OR ' : ' AND ');
}

function openCache(DatabaseSync, dir) {
  const path = join(dir, 'index-' + randomUUID() + '.sqlite');
  let db;
  try {
    db = new DatabaseSync(path);
    if (!db.prepare("SELECT sqlite_compileoption_used('ENABLE_FTS5') AS enabled").get().enabled) {
      disconnect({ db, path });
      return {};
    }
    db.exec("PRAGMA busy_timeout=1000; PRAGMA journal_mode=WAL;" +
      "CREATE VIRTUAL TABLE docs USING fts5(body, entryId UNINDEXED, spillId UNINDEXED, " +
      "totalBytes UNINDEXED, partialIndexed UNINDEXED, tokenize=\"unicode61 tokenchars '_'\")");
    return { db, path };
  } catch (error) {
    disconnect({ db, path });
    throw error;
  }
}

function disconnect(state) {
  try { state?.db?.close(); } catch { /* The cache is disposable. */ }
  if (!state) return;
  state.db = undefined;
  if (state.path) {
    for (const suffix of ['', '-wal', '-shm']) {
      try { fs.rmSync(state.path + suffix, { force: true }); } catch { /* Locked cache. */ }
    }
    state.path = undefined;
  }
}

// Use a streaming decoder so even a partial index never ends with a split codepoint.
function* chunks(path) {
  const fd = fs.openSync(path, 'r');
  try {
    const decoder = new TextDecoder('utf8', { ignoreBOM: true });
    const buffer = Buffer.allocUnsafe(chunkSize);
    for (;;) {
      const n = fs.readSync(fd, buffer, 0, buffer.length, null);
      if (!n) break;
      yield decoder.decode(buffer.subarray(0, n), { stream: true });
    }
  } finally { fs.closeSync(fd); }
}

function addDocument(state, row, spill = false) {
  let text = row.text;
  const doc = { row };
  if (spill) {
    try {
      const id = row.spillRef.spillId;
      const path = spillPath(state.file, id);
      if (!path) return;
      const size = fs.statSync(path).size;
      doc.spillId = id;
      doc.totalBytes = size;
      doc.partialIndexed = size > chunkSize;
      for (const chunk of chunks(path)) { text = chunk; break; }
      if (!size) return;
    } catch { return; } // A standalone import can legitimately lack the sidecar.
  }
  const id = state.docs.push(doc);
  if (state.db) {
    try {
      state.insert.run(id, normalizeSearchText(text), row.entryId, doc.spillId ?? null,
        doc.totalBytes ?? Buffer.byteLength(text), Number(!!doc.partialIndexed));
    }
    catch { disconnect(state); }
  }
}

function inScope(row, scope) {
  switch (scope) {
    case 'all': return true;
    case 'compacted': return row.compacted;
    case 'conversation': return row.role === 'user' || row.role === 'assistant';
    case 'tool_outputs': return row.role === 'toolResult';
    default: return false;
  }
}

function candidates(state, query, scope) {
  const docs = state.docs.filter(d => inScope(d.row, scope));
  if (!state.db || /[^\p{L}\p{N}_\s]/u.test(query)) return { docs };
  try {
    const search = state.db.prepare('SELECT rowid FROM docs WHERE docs MATCH ? ORDER BY rank');
    for (const op of ['AND', 'OR']) {
      const ranked = search.all(buildFtsQuery(query, op)).map(r => state.docs[r.rowid - 1])
        .filter(d => inScope(d.row, scope));
      if (ranked.length) {
        const selected = new Set(ranked);
        for (const d of docs) if (d.partialIndexed) selected.add(d);
        return { docs: [...selected] };
      }
    }
  } catch { disconnect(state); }
  return { docs };
}

function literal(query) {
  return new RegExp(query.replace(/[.*+?^$()|[\]\\{}]/g, '\\$&'), 'iu');
}

function newlines(text) {
  let count = 0;
  for (let i = text.indexOf('\n'); i >= 0; i = text.indexOf('\n', i + 1)) count++;
  return count;
}

function locate(doc, file, pattern, budget, required = []) {
  let missing = required, first;
  const source = doc.spillId ? chunks(spillPath(file, doc.spillId)) : [doc.row.text];
  let tail = '', bytes = 0, line = 1;
  for (const chunk of source) {
    const text = tail + chunk;
    if (missing.length) missing = missing.filter(word => !word.test(text));
    if (first && !missing.length) return first;
    const match = !first && pattern.exec(text);
    if (match) {
      const before = text.slice(0, match.index);
      const snippetBudget = Math.min(960, budget);
      const room = Math.max(0, snippetBudget - Buffer.byteLength(match[0]));
      let start = Math.max(0, match.index - Math.min(80, Math.floor(room / 4)));
      if (/[\uDC00-\uDFFF]/.test(text[start])) start++;
      const snippet = utf8Prefix(text.slice(start), snippetBudget);
      const { text: _, spillRef, ...metadata } = doc.row;
      first = { ...metadata, spillId: doc.spillId ?? spillRef?.spillId,
        partialIndexed: doc.partialIndexed, line: line + newlines(before),
        byteOffset: bytes + Buffer.byteLength(before), snippet };
      if (!missing.length) return first;
    }
    // Keep enough overlap for a match and its left context across read boundaries.
    let cut = Math.max(0, text.length - pattern.source.length - 80);
    if (/[\uDC00-\uDFFF]/.test(text[cut])) cut++;
    const consumed = text.slice(0, cut);
    bytes += Buffer.byteLength(consumed);
    line += newlines(consumed);
    tail = text.slice(cut);
  }
}

export function createSessionArchiveIndex({ dataDir } = {}) {
  let state, pending, closed = false;
  let queue = Promise.resolve();

  async function sync(manager) {
    if (closed) return;
    const branch = manager.getBranch(), file = manager.getSessionFile?.();
    const info = branchInfo(branch, file);
    if (state?.manager === manager && state.key === info.key &&
        (!state.path || fs.existsSync(state.path))) return state;

    disconnect(state);
    state = undefined;
    const next = pending = { manager, key: info.key, file, rows: [], docs: [] };
    if (file && dataDir) {
      try {
        const { DatabaseSync } = await import('node:sqlite');
        if (closed) return;
        Object.assign(next, openCache(DatabaseSync, ensureArchiveCacheDir(dataDir, file)));
        if (next.db) {
          next.db.exec('BEGIN');
          next.insert = next.db.prepare(
            'INSERT INTO docs(rowid, body, entryId, spillId, totalBytes, partialIndexed) VALUES (?, ?, ?, ?, ?, ?)'
          );
        }
      } catch { disconnect(next); }
    }
    for (let i = 0; i < branch.length; i++) {
      if (i && i % 32 === 0) await yieldTurn();
      if (closed) return;
      const count = next.rows.length;
      project(next.rows, branch[i], i, info);
      if (next.rows.length === count) continue;
      const row = next.rows[count];
      if (row.text) addDocument(next, row);
      if (row.spillRef && file) addDocument(next, row, true);
    }
    try { next.db?.exec('COMMIT'); } catch { disconnect(next); }
    delete next.insert;
    state = next;
    pending = undefined;
    return next;
  }

  // Serialize use of the handle, and recheck the leaf after yielding during indexing.
  function onBranch(manager, action) {
    const task = queue.then(async () => {
      while (!closed) {
        try { await waitForArchiveCopy(manager); }
        catch (error) { return { ok: false, code: 'archive_copy_failed', error: error.message }; }
        const snapshot = await sync(manager);
        if (!snapshot || closed) break;
        if (branchInfo(manager.getBranch(), manager.getSessionFile?.()).key === snapshot.key)
          return action(snapshot);
      }
      return { ok: false, code: 'archive_closed' };
    });
    queue = task.then(() => {}, () => {});
    return task;
  }

  function grep({ sessionManager, query, scope = 'all', limit = 8, maxTokens = 1200 }) {
    return onBranch(sessionManager, snapshot => {
      const hits = [];
      let truncated = false, partial = false;
      query = query.trim();
      if (!query) return { ok: true, hits };
      let budget = tokenBytes(maxTokens, 1200);
      const exact = literal(query);
      const { docs } = candidates(snapshot, query, scope);
      const words = query.split(/\s+/u);
      const required = words.map(literal);
      const anyWord = words.length > 1
        ? new RegExp(required.map(word => word.source).join('|'), 'iu') : null;
      for (const doc of docs) {
        if (hits.length >= limit || budget <= 0) { truncated = true; break; }
        try {
          let hit = locate(doc, snapshot.file, exact, budget);
          if (!hit && anyWord)
            hit = locate(doc, snapshot.file, anyWord, budget, required);
          if (hit?.snippet) {
            hits.push(hit);
            budget -= Buffer.byteLength(hit.snippet);
          }
        } catch (error) {
          if (!doc.spillId) throw error;
          partial = true;
        }
      }
      return { ok: true, hits, truncated, partial };
    });
  }

  function expandEntries({ sessionManager, fromEntryId, toEntryId = fromEntryId, maxTokens = 2048 }) {
    return onBranch(sessionManager, ({ rows }) => {
      const from = rows.findIndex(r => r.entryId === fromEntryId);
      const to = rows.findIndex(r => r.entryId === toEntryId);
      if (from < 0 || to < 0) return { ok: false, code: 'not_in_branch' };
      if (from > to) return { ok: false, code: 'invalid_range' };
      const entries = [];
      let budget = tokenBytes(maxTokens), truncated = false;
      for (let i = from; i <= to; i++) {
        const row = rows[i], text = utf8Prefix(row.text, budget);
        if (text || !row.text) entries.push({ ...row, text });
        budget -= Buffer.byteLength(text);
        if (text.length < row.text.length) { truncated = true; break; }
      }
      return { ok: true, entries, actualStartEntryId: entries[0]?.entryId,
        actualEndEntryId: entries.at(-1)?.entryId, hasMore: truncated, truncated };
    });
  }

  function close() {
    closed = true;
    disconnect(pending);
    disconnect(state);
    pending = state = undefined;
  }

  return { syncBranch: manager => onBranch(manager, () => ({ ok: true })), grep, expandEntries, close };
}
