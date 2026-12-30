import fs from 'node:fs';
import path from 'node:path';
import { tmpdir } from 'node:os';
import { createHash, randomUUID } from 'node:crypto';
import { ARCHIVE_DETAILS_KEY, ARCHIVE_VERSION, ARCHIVE_EXPAND, ARCHIVE_GREP,
  extractSpillRef, saveSpill } from './session-archive-files.mjs';
import { resolveActiveBranch } from './session-archive-index.mjs';

export const STRUCTURED_MIN_BYTES = 8192, GENERIC_MIN_TOKENS = 4096, GENERIC_PREVIEW_TOKENS = 1024;
export const STRUCTURED_HEAD_SAMPLES = 3, STRUCTURED_TAIL_SAMPLES = 2;
export const SAMPLE_MAX_CHARS = 360, MAX_SCHEMA_FIELDS = 24;
export const STRUCTURED_STUB_MAX_TOKENS = 1200, REPEAT_PAGE_STUB_MAX_TOKENS = 256;

const managed = new Set([ARCHIVE_EXPAND, ARCHIVE_GREP, 'read', 'bash', 'powershell', 'background_job',
  'subagent', 'get_subagent_result', 'steer_subagent', 'submit_to_chatbox', 'apply_patch',
  'image_gen', 'voice_gen', 'video_gen', 'analyze_image', 'analyze_audio', 'analyze_video',
  'audio_recognition', 'umeko_desktop', 'super_agent', 'tool_search']);
const remoteReads = new Map([
  ['remote_files', ['read', 'read_file', 'slice', 'page']],
  ['remote_command', ['read', 'read_output', 'poll', 'logs']],
]);

export function shouldExemptTool(event) {
  if (event.parentToolCallId !== undefined) return { exempt: true, reason: 'nested' };
  if (event.isError === true) return { exempt: true, reason: 'error' };
  const name = event.toolName;
  if (typeof name !== 'string') return { exempt: true, reason: 'unknown' };
  if (!Array.isArray(event.content) || (!name.startsWith('mcp__') && event.content.some(b => b?.type !== 'text')))
    return { exempt: true, reason: 'media' };
  if (managed.has(name) || /skill/i.test(name) || name.startsWith('mcp__umeko_database__'))
    return { exempt: true, reason: 'managed' };
  if (remoteReads.get(name)?.includes(event.input?.action)) return { exempt: true, reason: 'remote' };
  return { exempt: false };
}

const object = value => value !== null && typeof value === 'object';
// Project only explicit text fields. Never serialize media, links or an MCP
// envelope (including private server and block metadata) as the spill source.
const joined = blocks => blocks.map(b => b?.type === 'text' ? b.text :
  b?.type === 'resource' ? b.resource?.text : undefined).filter(text => typeof text === 'string').join('\n');
const size = text => Buffer.byteLength(text, 'utf8');

const graphemes = new Intl.Segmenter(undefined, { granularity: "grapheme" });
export function clipText(value, count, tail = false) {
  if (count <= 0) return "";
  if (value.length <= count) return value.toWellFormed();
  // Move the cut inward, keeping the UTF-16 budget even for long clusters.
  const cut = tail ? value.length - count : count;
  const { index, segment } = graphemes.segment(value).containing(cut);
  const start = index === cut ? cut : index + segment.length;
  return (tail ? value.slice(start) : value.slice(0, index)).toWellFormed();
}

// UTF-8 never takes fewer bytes than UTF-16 units. Decode only a bounded
// window to locate the cut, then resolve it against the *original* text:
// a decoded prefix or suffix alone cannot reveal a split cluster.
export function clipBytes(value, bytes, tail = false) {
  if (bytes <= 0) return '';
  const window = Buffer.from(tail ? value.slice(-bytes) : value.slice(0, bytes));
  if (window.length <= bytes) return clipText(value, bytes, tail);
  let cut = tail ? window.length - bytes : bytes;
  while ((window[cut] & 0xc0) === 0x80) cut += tail ? 1 : -1;
  const units = tail ? window.toString('utf8', cut).length
    : window.toString('utf8', 0, cut).length;
  return clipText(value, units, tail);
}

// Stop at the first clipped block so later text cannot fill a partial cluster's space.
export function toolPreview(content) {
  const blocks = typeof content === 'string' ? [{ type: 'text', text: content }] : content;
  if (!Array.isArray(blocks)) return '';
  let preview = '', separator = '';
  for (const block of blocks) {
    if (block?.umekoHookFeedback === true) continue;
    if (block?.type !== 'text' || typeof block.text !== 'string') continue;
    if (preview.length === 8192) {
      // The next separator would form a single CRLF with a trailing CR.
      if (preview.endsWith('\r')) preview = preview.slice(0, -1);
      break;
    }
    preview += separator;
    const room = 8192 - preview.length;
    // One full code point beyond the cut suffices to detect a boundary.
    preview += clipText(block.text.slice(0, room + 2), room);
    if (block.text.length > room) break;
    separator = '\n';
  }
  return preview;
}

function trustedOutput(file, roots) {
  if (typeof file !== 'string' || !path.isAbsolute(file)) return;
  const absolute = path.resolve(file);
  const inside = (base, target) => {
    const rel = path.relative(base, target);
    return rel && !path.isAbsolute(rel) && rel !== '..' && !rel.startsWith('..' + path.sep);
  };
  try {
    const realFile = fs.realpathSync.native(absolute);
    if (!roots.some(root => {
      let realRoot;
      try { realRoot = fs.realpathSync.native(root); } catch { return false; }
      if (!inside(realRoot, realFile)) return false;
      const base = [root, realRoot].find(dir => inside(dir, absolute));
      if (!base) return false;
      let current = base;
      for (const part of path.relative(base, absolute).split(path.sep)) {
        current = path.join(current, part);
        if (fs.lstatSync(current).isSymbolicLink()) return false;
      }
      return true;
    })) return;
    const stat = fs.lstatSync(absolute);
    if (!stat.isFile() || stat.nlink !== 1 || stat.size > 64 * 1024 ** 2) return;
    const fd = fs.openSync(absolute, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW ?? 0));
    try {
      const current = fs.fstatSync(fd);
      if (!current.isFile() || current.nlink !== 1 || stat.dev !== current.dev || stat.ino !== current.ino || current.size !== stat.size) return;
      const data = fs.readFileSync(fd);
      if (data.length === stat.size) return new TextDecoder('utf8', { fatal: true, ignoreBOM: true }).decode(data);
    } finally { fs.closeSync(fd); }
  } catch { /* Missing, inaccessible, or invalid UTF-8. Keep Pi's original result. */ }
}

export function resolveFullToolSource(event, { trustedTempDirs = [tmpdir()] } = {}) {
  const visible = joined(event.content);
  const file = event.details?.fullOutputPath;
  const mcp = event.toolName.startsWith('mcp__');
  const truncated = event.details?.truncated === true || file !== undefined ||
    ((mcp || event.toolName === 'codemode') && visible.includes('Warning: truncated output'));
  const full = text => ({ recoverable: true, upstreamTruncated: truncated, text });
  const raw = event.structuredContent;
  if (mcp && (object(raw) || typeof raw === 'string')) {
    const blocks = Array.isArray(raw.content) ? raw.content : [];
    const text = joined(blocks);
    if (text && (truncated || size(text) > size(visible))) return full(text);
    if (blocks.some(b => b?.type !== 'text')) {
      const decoded = trustedOutput(file, trustedTempDirs);
      if (decoded !== undefined) return full(decoded);
    }
    // An envelope with no text blocks can still carry private client metadata.
    const envelope = object(raw) && (Array.isArray(raw.content) || '_meta' in raw || 'structuredContent' in raw);
    const payload = envelope ? raw.structuredContent : raw;
    if (typeof payload === 'string' || object(payload)) {
      const serialized = typeof payload === 'string' ? payload : JSON.stringify(payload);
      if (truncated || size(serialized) > size(visible)) return full(serialized);
    }
  }
  if (event.toolName === 'codemode' || mcp) {
    const text = trustedOutput(file, trustedTempDirs);
    if (text !== undefined) return full(text);
  }
  return truncated ? { recoverable: false, upstreamTruncated: true } : full(visible);
}

// A closing quote may only be followed by a separator, newline or EOF.
function delimited(text, sep) {
  const rows = [];
  let row = [], cell = '', quoted = false, closed = false;
  for (let i = 0; i <= text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === undefined) return;
      if (c !== '"') cell += c;
      else if (text[i + 1] === '"') { cell += '"'; i++; }
      else { quoted = false; closed = true; }
    } else if (c === sep || c === '\r' || c === '\n' || c === undefined) {
      row.push(cell);
      cell = '';
      closed = false;
      if (c !== sep) {
        if (row.length > 1 || row[0]) rows.push(row);
        row = [];
        if (c === '\r' && text[i + 1] === '\n') i++;
      }
    } else if (closed) return;
    else if (c === '"') {
      if (cell) return;
      quoted = true;
    } else cell += c;
  }
  return rows;
}

function pipeRow(line) {
  const cells = [''];
  for (let i = 0; i < line.length; i++) {
    if (line[i] === '\\' && line[i + 1] === '|') cells[cells.length - 1] += line[++i];
    else if (line[i] === '|') cells.push('');
    else cells[cells.length - 1] += line[i];
  }
  if (line.startsWith('|')) cells.shift();
  if (line.endsWith('|') && cells.at(-1) === '') cells.pop();
  return cells.map(s => s.trim());
}

function schema(rows, header) {
  const fields = new Map();
  function add(name, value) {
    if (!fields.has(name) && fields.size >= MAX_SCHEMA_FIELDS) return;
    const type = value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value;
    fields.set(name, fields.has(name) && fields.get(name) !== type ? 'mixed' : type);
  }
  for (const row of rows) {
    if (header) header.slice(0, MAX_SCHEMA_FIELDS).forEach((name, i) => add(name, row[i]));
    else if (object(row) && !Array.isArray(row)) {
      for (const [key, value] of Object.entries(row)) add(key, value);
    } else add('value', row);
  }
  return Array.from(fields, ([name, type]) => ({ name, type }));
}

function dataset(format, ext, rows, header) {
  const samples = rows.slice(0, STRUCTURED_HEAD_SAMPLES)
    .concat(rows.slice(Math.max(STRUCTURED_HEAD_SAMPLES, rows.length - STRUCTURED_TAIL_SAMPLES)));
  return { format, ext, rows: rows.length, fields: schema(rows, header),
    samples: samples.map(row => clipText(JSON.stringify(row), SAMPLE_MAX_CHARS)), pageComplete: true, datasetComplete: true };
}

function envelope(parsed) {
  const arrays = [], scalars = [], pending = [[parsed, '']];
  while (pending.length) {
    const [obj, prefix] = pending.pop();
    for (const [key, value] of Object.entries(obj)) {
      const name = prefix + key;
      if (Array.isArray(value)) arrays.push({ name, value, bytes: size(JSON.stringify(value)) });
      else if (object(value)) pending.push([value, name + '.']);
      else scalars.push([name, value]);
    }
  }
  const [best, next] = arrays.sort((a, b) => b.bytes - a.bytes);
  const totalBytes = size(JSON.stringify(parsed));
  if (!best || best.bytes < totalBytes * .5 ||
      (next && next.bytes >= totalBytes * .35 && next.bytes >= best.bytes * .7)) return null;
  const data = dataset('json-envelope', 'json', best.value);
  data.wrapperKey = best.name;
  data.metadata = Object.fromEntries(scalars);
  const aliases = {
    page: ['page'], pageSize: ['pageSize', 'per_page', 'limit'], total: ['total', 'totalCount', 'total_count'],
    totalPages: ['totalPages', 'total_pages'], hasMore: ['hasMore', 'has_more'], nextCursor: ['nextCursor', 'next_cursor'],
  };
  for (const [key, names] of Object.entries(aliases)) {
    const pair = scalars.find(([name]) => names.includes(name.split('.').at(-1)));
    if (pair) data[key] = pair[1];
  }
  const { page, pageSize, total, totalPages, hasMore, nextCursor } = data;
  const seen = (Number(page ?? 1) - 1) * Number(pageSize ?? data.rows) + data.rows;
  data.datasetComplete = !(hasMore === true || hasMore === 'true' || nextCursor ||
    Number(page ?? 1) < Number(totalPages) ||
    (totalPages == null && hasMore == null && seen < Number(total)));
  return data;
}

export function detectDataset(rawText, { minBytes = STRUCTURED_MIN_BYTES } = {}) {
  if (size(rawText) < minBytes) return null;
  const trimmed = rawText.trim();
  const body = trimmed.startsWith('=== STDOUT ===') ? trimmed.replace(/^=== STDOUT ===\r?\n/, '').split(/\r?\n=== STDERR ===(?:\r?\n|$)/, 1)[0].trim() : trimmed;
  const text = body.match(/^```[^\n]*\n([\s\S]*?)\r?\n```$/)?.[1]?.trim() ?? body;
  if (/^[\[{]/.test(text)) {
    try {
      const value = JSON.parse(text);
      return Array.isArray(value) ? dataset('json-array', 'json', value) : envelope(value);
    } catch {
      try {
        const rows = text.split(/\r?\n/).filter(s => s.trim()).map(s => JSON.parse(s));
        if (rows.length >= 2 && rows.every(object)) return dataset('jsonl', 'jsonl', rows);
      } catch { /* A broken JSON stream must never be reinterpreted as CSV. */ }
      return null;
    }
  }
  const lines = text.split(/\r?\n/);
  if (lines[0].includes('|') && (text.startsWith('|') || lines[1]?.includes('---'))) {
    const [header, separator, ...rows] = lines.map(s => pipeRow(s.trim()));
    if (header.length < 2 || separator?.length !== header.length ||
        !separator.every(s => /^:?-{3,}:?$/.test(s)) || rows.length < 2 ||
        !rows.every(r => r.length === header.length)) return null;
    return dataset('markdown-table', 'md', rows, header);
  }
  for (const [sep, format] of [['\t', 'tsv'], [',', 'csv']]) {
    if (!text.includes(sep)) continue;
    const [header, ...rows] = delimited(text, sep) ?? [];
    if (!(header?.length >= 2)) continue;
    const valid = rows.filter(r => r.length === header.length);
    if (valid.length >= 2 && valid.length >= rows.length * .85)
      return { ...dataset(format, format, valid, header), rows: rows.length };
  }
  return null;
}

const paging = new Set(['page', 'pageNumber', 'page_number', 'offset', 'cursor', 'after', 'before',
  'pageToken', 'page_token', 'nextCursor', 'next_cursor', 'skip', 'startIndex', 'start_index']);

function stable(value) {
  if (Array.isArray(value)) return value.map(stable);
  if (!object(value)) return value;
  return Object.fromEntries(Object.keys(value).sort().map(key => [key, stable(value[key])]));
}

export function computePageSignature({ toolName, input }, { format, wrapperKey, fields }) {
  // Nested filters (including fields named "page") are part of the query.
  const args = Object.fromEntries(Object.entries(input ?? {}).filter(([key]) => !paging.has(key)));
  const normalizedNonPaginationInput = stable(args);
  const fieldsWithTypes = [...fields].sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
  return createHash('sha256').update(JSON.stringify({
    toolName, format, wrapperKey, fieldsWithTypes, normalizedNonPaginationInput,
  })).digest('hex');
}

export function findBranchPriorPage(sessionManager, signature) {
  if (!sessionManager || !signature) return;
  return resolveActiveBranch(sessionManager).findLast(row => row.spillRef?.pageSignature === signature);
}

// Keep source paths out of previews too, including JSON-escaped Windows separators.
const quotes = { '"': '"', "'": "'", '\x60': '\x60', '“': '”', '‘': '’' };
const pairs = { '(': ')', '[': ']', '{': '}', '（': '）' };

const PATH_APOSTROPHE_BEFORE_RE = /[\p{L}\p{N}\p{M}]$/u;
const PATH_APOSTROPHE_AFTER_RE = /^[\p{L}\p{N}\p{M}]/u;
const CJK_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;
const NEW_PATH_START_RE = /^(?:[A-Za-z]:[\\/]|\\\\|\/(?=\S))/;

function isPathApostrophe(text, idx, openQuote) {
  if (!PATH_APOSTROPHE_BEFORE_RE.test(text.slice(Math.max(0, idx - 8), idx)) ||
      !PATH_APOSTROPHE_AFTER_RE.test(text.slice(idx + 1, idx + 8))) return false;
  const ch = text[idx];
  if (ch === '’' && openQuote === '‘') return /^[^‘’\r\n]*’/.test(text.slice(idx + 1));
  if (ch === "'" && openQuote === "'") {
    // Paired quotes in trailing prose do not extend the path.
    let remainingQuotes = 0, nextQuoteIdx, lastQuoteIdx;
    for (let i = idx + 1; i < text.length; i++) {
      if (text[i] === '\r' || text[i] === '\n') break;
      if (text[i] !== "'") continue;
      if (NEW_PATH_START_RE.test(text.slice(i + 1))) break;
      nextQuoteIdx ??= i;
      remainingQuotes++;
      lastQuoteIdx = i;
    }
    if (!remainingQuotes) return false;
    if (remainingQuotes % 2 === 1) return true;
    const isCjkBefore = CJK_CHAR_RE.test(Array.from(text.slice(Math.max(0, idx - 2), idx)).at(-1));
    const isCjkAfter = CJK_CHAR_RE.test(String.fromCodePoint(text.codePointAt(idx + 1)));
    if (!isCjkBefore && isCjkAfter) return false;

    const tailToLastQuote = text.slice(idx + 1, lastQuoteIdx);
    // A quote after whitespace can introduce a separate label, e.g. then 'OK/Cancel'.
    if (/^[^'\\/]*\s'[^'\\]*$/.test(tailToLastQuote)) return false;
    if (/[\\/\s]/.test(tailToLastQuote)) return true;
    if (/\.[A-Za-z0-9_-]{1,12}$/.test(tailToLastQuote)) return true;
    return !isCjkBefore && !isCjkAfter &&
      /^'(?:s|t|d|m|re|ve|ll)(?![A-Za-z0-9])/i.test(text.slice(nextQuoteIdx));
  }
  return true;
}

function preview(text) {
  // Skip URLs as a unit, including query values that resemble local paths.
  // A drive with a backslash may directly follow a log prefix.
  const roots = /\b[a-z][\w+.-]+:\/\/[^\s"'“”‘’<>\x60]+|[a-z]:\\|(?<!\w)[a-z]:\/|\\\\|(?<=^|[\s"'“”‘’（）(\[={:,;>\x60])\/(?![\s/*"'“”‘’\x60]|$)/gi;
  let output = '', cursor = 0;
  for (let match; (match = roots.exec(text));) {
    if (match[0].includes('://')) continue;
    const openQuote = text[match.index - 1];
    const quote = quotes[openQuote];
    const stack = [];
    let end = roots.lastIndex;
    for (; end < text.length; end++) {
      const ch = text[end];
      if (ch === '\r' || ch === '\n') break;
      // A separately quoted word after a sentence boundary belongs to the prose.
      if (quote === "'" && ch === "'" &&
          /^[\p{L}\p{N}\p{M}]+[。！？.!?]'[\p{L}\p{N}\p{M}]+'(?=\s|$)/u.test(text.slice(end + 1))) break;
      if ((ch === "'" || ch === '’') && isPathApostrophe(text, end, openQuote)) continue;
      if (quote) {
        if (ch === quote) break;
        continue;
      }
      if (/["'“”‘’\x60<>|\t]/.test(ch)) break;
      if (pairs[ch]) stack.push(pairs[ch]);
      if (ch === ')' && stack.at(-1) !== ')' && /^[\\/][^\s\\/"'“”‘’<>|]/.test(text.slice(end + 1))) continue;
      if (/[)\]}）]/.test(ch) && stack.pop() !== ch) break;
      if (stack.length) continue;
      if (/[,;。！？]/.test(ch) || (/[.!?]/.test(ch) && (!text[end + 1] || /\s/.test(text[end + 1])))) break;
      if (ch === ' ' && /^ [(\[]?(?:[a-z]:[\\/]|\\\\|\/|(?:at )?[a-z]+:\/\/)/i.test(text.slice(end))) break;
    }
    const path = text.slice(match.index, end);
    // Require a second separator or a root-level filename, not a slash command.
    if (match[0] === '/' && !/^\/(?:[^/]+\/|[^\s/]+\.\w+|\.\w[\w.-]*(?=\s|$))/u.test(path)) continue;
    if (!quote) {
      const leaf = path.slice(Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\')) + 1);
      const prose = leaf.match(/\.\w+(\s+(?:for|then|and|to|is|was|or)\s+.*)$/iu);
      end -= prose?.[1].length ?? 0;
    }
    output += text.slice(cursor, match.index) + '[path]';
    cursor = roots.lastIndex = end;
  }
  return output + text.slice(cursor);
}

// Only the archived result's preview copy is sanitized. Short MCP results
// retain usable paths in both text and desktop metadata.
function previewDetails(value, ancestors = new Set()) {
  if (typeof value === 'string') return preview(value);
  if (!value || typeof value !== 'object') return value;
  if (ancestors.size >= 32 || ancestors.has(value)) return null;
  ancestors.add(value);
  const visit = item => previewDetails(item, ancestors);
  let result;
  if (Array.isArray(value)) result = value.map(visit);
  else {
    // Reserve existing literal keys before allocating redacted names.
    const used = new Set(Object.keys(value));
    const counters = new Map();
    result = Object.fromEntries(Object.entries(value).map(([key, item]) => {
      const base = preview(key);
      let name = base;
      if (base !== key) {
        let n = counters.get(base) ?? 1;
        while (used.has(name)) name = base + '#' + ++n;
        counters.set(base, n);
        used.add(name);
      }
      return [name, visit(item)];
    }));
  }
  ancestors.delete(value);
  return result;
}

function boundedPreview(value, bytes) {
  return clipBytes(preview(value), bytes);
}

export function buildSpillStub(ref, rawText, data, prior) {
  const { spillId, format, bytes, rows, page, totalPages } = ref;
  const pageInfo = page == null ? '' : ' Page: ' + boundedPreview(String(page), 12) +
    (totalPages == null ? '' : '/' + boundedPreview(String(totalPages), 12));
  const header = [
    '[Archived tool output]', 'Handle: ' + spillId, 'Format: ' + format, 'Size: ' + bytes + ' bytes',
    data ? 'Records: ' + rows + pageInfo : 'Lines: ' + (1 + (rawText.match(/\n/g)?.length ?? 0)),
    ARCHIVE_EXPAND + '({spillId:"' + spillId + '",startLine:1})',
    ARCHIVE_GREP + '({query:"..."})',
  ].join('\n') + '\n';
  if (!data) {
    const marker = '\n…\n';
    const budget = GENERIC_PREVIEW_TOKENS * 3.5 - size(header + marker);
    const head = Math.floor(budget * .65);
    const tail = budget - head;
    // Slicing first can discard the drive or root and expose a path suffix.
    const safe = preview(rawText);
    return header + clipBytes(safe, head) + marker + clipBytes(safe, tail, true);
  }
  const status = 'pageComplete: true, datasetComplete: ' + data.datasetComplete +
    (ref.hasMore == null ? '' : ', hasMore: ' + ref.hasMore);
  if (prior) {
    const names = prior.compacted ? '\nFields: ' + data.fields.map(f => boundedPreview(f.name, 16)).join(', ') : '';
    return clipBytes(header + status + '\nPrior entry: ' + preview(prior.entryId) +
      ' Handle: ' + prior.spillRef.spillId + preview(names), REPEAT_PAGE_STUB_MAX_TOKENS * 3.5);
  }
  const fields = data.fields.map(f => boundedPreview(f.name, 48) + ':' + f.type).join(', ');
  const meta = data.metadata ? '\nEnvelope: ' + clipBytes(JSON.stringify(data.metadata), 512) : '';
  return clipBytes(header + status + preview('\nFields: ' + fields + meta +
    '\nSamples:\n' + data.samples.join('\n')), STRUCTURED_STUB_MAX_TOKENS * 3.5);
}

function mergeDetails(details, ref) {
  const plain = object(details) && [Object.prototype, null].includes(Object.getPrototypeOf(details));
  const result = plain ? { ...details } : details === undefined ? {} : { originalDetails: details };
  delete result.fullOutputPath;
  delete result.structuredContent;
  return { ...previewDetails(result), [ARCHIVE_DETAILS_KEY]: ref };
}

export async function handleToolResultSpill(event, ctx) {
  if (shouldExemptTool(event).exempt || !ctx.enabled || !ctx.sessionFile) return;
  if (extractSpillRef({ type: 'message', message: { role: 'toolResult', details: event.details } })) return;
  const { sessionFile, sessionManager, activeSpillIds } = ctx;
  let spillId;
  try {
    const source = resolveFullToolSource(event, ctx);
    if (!source.recoverable) return;
    const { text } = source;
    if (!text.isWellFormed()) return; // UTF-8 conversion would silently corrupt the archived source.
    const bytes = size(text);
    const data = detectDataset(text);
    // MCP previews can lose their middle before the generic token threshold.
    const clippedMcp = event.toolName.startsWith('mcp__') && (source.upstreamTruncated || text.length > 8192);
    if (!data && !clippedMcp && Math.ceil(bytes / 3.5) <= GENERIC_MIN_TOKENS) return;
    const pageSignature = data && computePageSignature(event, data);
    const prior = findBranchPriorPage(sessionManager, pageSignature);
    spillId = 'sp_' + randomUUID().replaceAll('-', '');
    const ref = { version: ARCHIVE_VERSION, spillId, format: data?.format ?? 'text', ext: data?.ext ?? 'txt', bytes };
    if (data) {
      ref.pageSignature = pageSignature;
      for (const key of ['rows', 'wrapperKey', 'page', 'pageSize', 'total', 'totalPages', 'hasMore',
        'nextCursor', 'pageComplete', 'datasetComplete']) {
        const value = data[key];
        if (value !== undefined) ref[key] = typeof value === 'string' ? boundedPreview(value, 128) : value;
      }
    }
    const result = {
      content: [{ type: 'text', text: buildSpillStub(ref, text, data, prior) },
        ...event.content.filter(block => block?.type === 'image')],
      details: mergeDetails(event.details, ref), structuredContent: event.structuredContent,
      isError: event.isError, usage: event.usage,
    };
    activeSpillIds?.add(spillId);
    if ((await saveSpill({ sessionFile, spillId, text, ext: ref.ext })).ok) return result;
  } catch { /* A spill is optional. Never replace the result if archiving fails. */ }
  finally { if (spillId) activeSpillIds?.delete(spillId); }
}

export function createToolSpillHandler(options) {
  return (event, ctx) => handleToolResultSpill(event, typeof options === 'function' ? options(ctx) : options);
}
