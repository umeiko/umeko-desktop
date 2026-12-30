// One visible retry budget; the provider SDK must not add hidden attempts.
// Align retry count (5) with Codex CLI and backoff with Pi's exponential schedule.
export const NETWORK_RETRY = Object.freeze({ enabled: true, maxRetries: 5, baseDelayMs: 2000, maxAgentDelayMs: 30000 });
export const GATEWAY_CONTINUATION_DELAYS = Object.freeze([5000, 10000, 30000]);
export const GATEWAY_TIMEOUT_MARKER = '[Umeko:gateway_timeout]';
export const LARGE_WRITE_STREAM_BYTES = 8 * 1024;
export const MAX_LARGE_WRITE_RECOVERIES = GATEWAY_CONTINUATION_DELAYS.length;
export const WRITE_TOOL_NAMES = Object.freeze(new Set(['write', 'edit', 'apply_patch', 'remote_files']));
export const MAX_STREAM_MAX_RETRIES = 100;
// Disable Pi's own loopback HTTP idle timeout so the local gateway's per-provider
// streamIdleTimeoutMs (default 300s) is the single source of truth.
export const GATEWAY_HTTP_IDLE_TIMEOUT_MS = 0;

export function normalizeStreamMaxRetries(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return NETWORK_RETRY.maxRetries;
  const rounded = Math.round(value);
  return rounded >= 0 && rounded <= MAX_STREAM_MAX_RETRIES ? rounded : NETWORK_RETRY.maxRetries;
}

// Error.cause and AggregateError.errors are often non-enumerable. A JSON
// replacer based on the outer error's keys loses codes in nested failures.
export function describeFailure(error, seen = new Set()) {
  if (!error || typeof error !== 'object') return String(error);
  if (seen.has(error)) return '[Circular error]';
  seen.add(error);
  return {name: error.name, message: error.message, code: error.code, stack: error.stack,
    ...(error.cause ? {cause: describeFailure(error.cause, seen)} : {}),
    ...(error.errors ? {errors: Array.from(error.errors, item => describeFailure(item, seen))} : {})};
}

function failureText(error, seen = new Set()) {
  if (!error || typeof error !== 'object') return String(error);
  if (seen.has(error)) return '';
  seen.add(error);
  // Stack paths are not evidence of a network or certificate failure.
  return [error.message, error.code, error.cause && failureText(error.cause, seen),
    ...(error.errors || []).map(item => failureText(item, seen))].filter(Boolean).join(' ');
}

export function certificateFailure(error) {
  const pending = [error], seen = new Set(), codes = [];
  while (pending.length) {
    const current = pending.pop();
    if (!current || typeof current !== 'object' || seen.has(current)) continue;
    seen.add(current);
    // Error messages and stacks can contain filenames or provider content.
    // Certificate recovery must depend on the transport's structured code.
    for (const value of [current.code, current.tlsCode]) {
      if (typeof value === 'string' && /^(?:ERR_TLS_CERT_[A-Z_]+|UMEKO_CA_[A-Z_]+|CERT_[A-Z_]+|CERTIFICATE_VERIFY_FAILED|SELF_SIGNED_CERT_IN_CHAIN|DEPTH_ZERO_SELF_SIGNED_CERT|UNABLE_TO_VERIFY_LEAF_SIGNATURE|UNABLE_TO_GET_ISSUER_CERT(?:_LOCALLY)?)$/i.test(value)) codes.push(value.toUpperCase());
    }
    pending.push(current.cause, ...(current.errors || []));
  }
  const trustCode = code => /^(?:SELF_SIGNED_CERT_IN_CHAIN|DEPTH_ZERO_SELF_SIGNED_CERT|UNABLE_TO_VERIFY_LEAF_SIGNATURE|UNABLE_TO_GET_ISSUER_CERT(?:_LOCALLY)?|CERT_UNTRUSTED)$/.test(code);
  const fatal = codes.find(code => !trustCode(code));
  const code = fatal || codes[0];
  return code ? {code, recoverable: !fatal} : null;
}

export function transientFailure(error, http = []) {
  if (certificateFailure(error)) return false;
  const text = failureText(error);
  const responses = http.map(item => item.response).filter(Boolean);
  const detail = text + ' ' + JSON.stringify(responses.filter(r => Number(r.status) >= 400).map(r => r.body));
  if (/insufficient_quota|quota exceeded|out of budget|billing|usage limit reached|invalid.?api.?key|unauthorized|authentication|额度不足|余额不足/i.test(detail)) return false;
  const status = Number(responses.findLast(r => r.status)?.status);
  if (status >= 400 && status < 500 && ![408, 425, 429].includes(status)) return false;
  if ([408, 425, 429].includes(status) || status >= 500) return true;
  return /ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|UND_ERR_(?:SOCKET|CONNECT_TIMEOUT|HEADERS_TIMEOUT|BODY_TIMEOUT)|network.?error|fetch failed|connection (?:reset|lost|closed|refused)|socket (?:hang up|closed)|timed? out|timeout|terminated|incomplete.?read|premature|stream (?:interrupted|ended|failed)|overloaded|rate.?limit|server_busy|temporarily unavailable|供应商流已中断|供应商请求超时|等待模型输出超时|发出请求后等待响应头超时|收到响应头后等待首条模型输出超时|流式输出中途长时间未收到数据而超时|接收模型输出时连接中断|接收模型输出时未收到正常结束标记即断流|请求超时|连接.*(?:中断|重置|超时)|网络.*(?:中断|超时)/i.test(detail);
}

export function upstreamFailure(error) {
  const retryable = error?.retryable === true;
  return { type: 'upstream_error', code: error?.tlsCode ? 'umeko_tls_certificate' : retryable ? 'umeko_stream_interrupted' : 'umeko_request_failed', retryable,
    ...(error?.tlsCode ? {tlsCode: error.tlsCode} : {}),
    message: (retryable ? 'Network error: stream interrupted. ' : '') + (error?.reportId ? error.message : 'Provider request failed; check request details') };
}

export function retryOmissions(branch) {
  const edits = new Map(branch.filter(e => e.type === 'context_edit').map(e => [e.targetId, e.replacement]));
  return new Set(branch.filter(e => e.type === 'message' && e.message.role === 'assistant' && e.message.stopReason === 'error' && edits.has(e.id) && edits.get(e.id) === null).map(e => e.id));
}

export const STREAM_DISCONNECT_MARKER = '[Umeko:stream_disconnect]';
export const QUOTA_MARKER = '[Umeko:model_quota]';

export function displayError(error) {
  return redactRecoveryText(error.replaceAll(QUOTA_MARKER, '').replaceAll(GATEWAY_TIMEOUT_MARKER, '')
    .replaceAll(STREAM_DISCONNECT_MARKER, '').trim());
}

// A disconnected stream may end before the closing quote. Stop at the line boundary.
// A truncated value can end mid-escape, including just before a diagnostic line.
const QUOTED_VALUE = /(?:"(?:\\[^\r\n]|[^"\\\r\n])*(?:"|\\?(?=[\r\n]|$))|'(?:\\[^\r\n]|[^'\\\r\n])*(?:'|\\?(?=[\r\n]|$)))/;
const BEARER = new RegExp(String.raw`\bBearer\s+(?:${QUOTED_VALUE.source}|[^\s"',;]+)`, 'gi');
const SECRET_FLAG = new RegExp(String.raw`--(?:api[_-]?key|token|access[-_]?token|refresh[-_]?token|secret)(?:=|\s+)(?:${QUOTED_VALUE.source}|[^\s"';&]+)`, 'gi');
const SECRET_FIELD = new RegExp(String.raw`\b(?:api[-_]?key|access[-_]?token|refresh[-_]?token|token|secret)["']?\s*(?:=|:(?!\s*(?:\d{3}|expired|missing|invalid|required|unauthorized|forbidden)(?:[\s,;:)]|\.(?=\s|$)|$)))\s*(?:${QUOTED_VALUE.source}|[^\s"',;&]+)`, 'gi');

export function redactRecoveryText(text) {
  return text
    .replace(/(\b[a-z][a-z0-9+.-]*:\/\/)[^/\s?#@]+@/gi, '$1[redacted]@')
    .replace(/([?&](?:api[_-]?key|key|token|access_token|refresh_token|secret)=)[^&\s"'<>]+/gi, '$1[redacted]')
    .replace(BEARER, '[redacted]')
    .replace(SECRET_FLAG, '[redacted]')
    .replace(SECRET_FIELD, '[redacted]')
    .replace(/\bsk-[A-Za-z0-9._-]{8,}/gi, '[redacted]');
}

function summarizeToolTarget(args) {
  if (!args || typeof args !== 'object') return '';
  for (const key of ['path', 'file_path', 'filePath', 'command', 'url']) {
    const value = args[key];
    if (typeof value === 'string' && value.trim()) {
      const compact = redactRecoveryText(value).replace(/\s+/g, ' ').trim();
      return compact.length > 80 ? compact.slice(0, 77) + '...' : compact;
    }
  }
  return '';
}

function assistantTextOf(content) {
  if (typeof content === 'string') return content.trim();
  if (!Array.isArray(content)) return '';
  return content.filter(block => block?.type === 'text' && typeof block.text === 'string').map(block => block.text).join('\n').trim();
}

export function buildStagedContinuation(branch = []) {
  const omitted = retryOmissions(branch);
  let start = 0;
  for (let i = branch.length - 1; i >= 0; i--) {
    if (branch[i]?.type === 'message' && branch[i]?.message?.role === 'user') {
      start = i;
      break;
    }
  }
  const slice = branch.slice(start).filter(entry => entry && !omitted.has(entry.id));
  const results = new Map();
  for (const entry of slice) {
    if (entry.type === 'message' && entry.message?.role === 'toolResult' && entry.message.toolCallId) {
      results.set(entry.message.toolCallId, entry.message);
    }
  }
  const confirmedTools = [];
  const failedTools = [];
  const unconfirmedTools = [];
  let partialOutput = '';
  for (const entry of slice) {
    if (entry.type !== 'message' || entry.message?.role !== 'assistant') continue;
    const message = entry.message;
    const content = Array.isArray(message.content) ? message.content : [];
    for (const block of content) {
      if (block?.type !== 'toolCall' || !block.id) continue;
      const target = summarizeToolTarget(block.arguments);
      const name = redactRecoveryText(String(block.name || 'tool'));
      const label = target ? `${name}(${target})` : name;
      const result = results.get(block.id);
      if (result) {
        if (result.isError) failedTools.push(label);
        else confirmedTools.push(label);
      } else {
        unconfirmedTools.push(label);
      }
    }
    if (message.stopReason === 'error') {
      const text = assistantTextOf(message.content);
      if (text) partialOutput = redactRecoveryText(text);
    }
  }
  const lines = [
    'The previous model response timed out or was interrupted. Continue the same task in small, incremental stages from the last confirmed milestone.',
  ];
  if (partialOutput) {
    const excerpt = partialOutput.length > 400 ? partialOutput.slice(0, 397) + '...' : partialOutput;
    lines.push('Partial output preserved as incomplete: the preceding interrupted assistant reply is NOT complete. Do not treat it as finished, and do not blindly repeat what was already delivered. Interrupted excerpt: ' + JSON.stringify(excerpt));
  }
  if (confirmedTools.length) {
    lines.push('Already confirmed tool results (DO NOT re-execute or repeat these completed writes/operations): ' + confirmedTools.slice(-12).join(', ') + '.');
  } else {
    lines.push('Do not repeat any tool calls or file writes that already succeeded earlier in this conversation.');
  }
  if (unconfirmedTools.length) {
    lines.push('Operations with uncertain execution state (VERIFY actual current state first before modifying anything): ' + unconfirmedTools.slice(-8).join(', ') + '.');
  } else {
    lines.push('For any write, command, or side-effecting step whose completion status is uncertain, verify the current state on disk or in the workspace before acting.');
  }
  if (failedTools.length) {
    lines.push('Previously failed tool calls to take into account: ' + failedTools.slice(-6).join(', ') + '.');
  }
  lines.push('Break the remaining work into short, self-contained stages (smaller responses or smaller writes per turn) so each stage finishes well within the timeout and the user can stop between stages at any time. Stop as soon as the original task is complete.');
  return {
    content: lines.join('\n'),
    details: {
      version: 1,
      hasPartialOutput: Boolean(partialOutput),
      confirmedTools: confirmedTools.slice(-12),
      unconfirmedTools: unconfirmedTools.slice(-8),
    },
  };
}

const TERMINAL_RECOVERY_ERROR = /\[Umeko:model_quota\]|umeko_tls_certificate|insufficient_quota|quota exceeded|out of budget|billing|usage limit reached|invalid.?api.?key|unauthorized|authentication|\b(?:abort(?:ed|error)?|cancel(?:led|ed|error)?)\b|invalid.?request|invalid.?token|auth.?error|permission.?denied|forbidden|umeko_request_failed|额度不足|余额不足|ERR_TLS_CERT_|UMEKO_CA_|CERTIFICATE_VERIFY_FAILED|SELF_SIGNED_CERT|CERT_UNTRUSTED/i;
// Accept leading or labelled statuses without treating transport counts as HTTP errors.
const HTTP_ERROR_STATUS = /(?:^\s*|\b(?:HTTP(?:\/[\d.]+)?|(?:http[_-]?)?status(?:[ _-]?code)?|code|error)\b["']?\s*[:=]?\s*["']?)4(?:00|01|03|04|22)\b(?!\s*(?:bytes?|more|ms|chars?|lines?|tokens?|items?)\b)/i;
const HTTP_ERROR_REASON = /\b(?:400\s+Bad Request|401\s+Unauthorized|403\s+Forbidden|404\s+Not Found|422\s+Unprocessable (?:Entity|Content))\b/i;
const PAYLOAD_SIZE_WRITE_ERROR = /\b413\b|payload.?too.?large|entity.?too.?large|request.?too.?large|content.?too.?large|body.?too.?large|too.?large|too.?long|max_tokens|output.?token.?limit|length.?limit|truncat|内容过长|请求体过大|超出.*(?:长度|大小|限制)|单次.*(?:过长|过大)/i;

export function isWriteToolCall(name, args = null, rawPrefix = '') {
  if (!WRITE_TOOL_NAMES.has(name)) return false;
  if (name !== 'remote_files') return true;
  if (args && typeof args === 'object') {
    if (args.action === 'write') return true;
    if (typeof args.action === 'string' && args.action && args.action !== 'write') return false;
    if (typeof args.content === 'string') return true;
  }
  if (typeof rawPrefix === 'string' && rawPrefix) {
    if (/"action"\s*:\s*"write"/i.test(rawPrefix)) return true;
    if (/"action"\s*:\s*"(?!write")[^"]+"/i.test(rawPrefix)) return false;
    if (/"content"\s*:/i.test(rawPrefix)) return true;
  }
  return false;
}

export function extractWritePath(name, args = null, rawPrefix = '') {
  if (args && typeof args === 'object') {
    for (const key of ['path', 'file_path', 'filePath']) {
      if (typeof args[key] === 'string' && args[key].trim()) return args[key].trim();
    }
    if (name === 'apply_patch' && typeof args.patch === 'string') {
      const m = args.patch.match(/^\*\*\*\s+(?:Add|Update)\s+File:\s*(.+)$/m);
      if (m?.[1]?.trim()) return m[1].trim();
    }
  }
  if (typeof rawPrefix === 'string' && rawPrefix) {
    const jsonMatch = rawPrefix.match(/"(?:path|file_path|filePath)"\s*:\s*"((?:\\.|[^"\\])*)"/);
    if (jsonMatch?.[1]) {
      try {
        const decoded = JSON.parse(`"${jsonMatch[1]}"`);
        if (typeof decoded === 'string' && decoded.trim()) return decoded.trim();
      } catch {
        return jsonMatch[1].trim();
      }
    }
    if (name === 'apply_patch') {
      const patchMatch = rawPrefix.match(/\*\*\*\s+(?:Add|Update)\s+File:\s*([^\r\n\\"]+)/);
      if (patchMatch?.[1]?.trim()) return patchMatch[1].trim();
    }
  }
  return '';
}

export function isTerminalRecoveryError(errorMessage = '') {
  const text = String(errorMessage || '').replaceAll(STREAM_DISCONNECT_MARKER, '').replaceAll(GATEWAY_TIMEOUT_MARKER, '').trimStart();
  return TERMINAL_RECOVERY_ERROR.test(text) || HTTP_ERROR_STATUS.test(text) || HTTP_ERROR_REASON.test(text);
}

export function isPayloadSizeWriteError(errorMessage = '') {
  return PAYLOAD_SIZE_WRITE_ERROR.test(String(errorMessage || ''));
}

export function formatKiB(bytes) {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes <= 0) return '';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const kib = bytes / 1024;
  return `${kib >= 10 ? kib.toFixed(0) : kib.toFixed(1)} KiB`;
}

export function formatWriteInterruptedToolResult({ name = 'write', path = '', bytes = 0 } = {}) {
  const size = formatKiB(bytes);
  const target = path ? `（${path}）` : '';
  const sizePart = size ? `（已传输约 ${size}）` : '';
  return `单次 ${name} 写入内容过长${target}${sizePart}，被网关中断，文件未写入。已将失败原因反馈给智能体，正在自动改用分段写入策略。`;
}

export function buildLargeWriteRecoveryMessage({ name = 'write', path = '', bytes = 0, reason = 'gateway', attempt = 1, maxAttempts = MAX_LARGE_WRITE_RECOVERIES } = {}) {
  const target = path ? `${name}(${path})` : name;
  const size = formatKiB(bytes);
  const sizeNote = size ? ` (~${size} streamed before cutoff)` : '';
  const cause = reason === 'length'
    ? `the single write was too long and hit the model output token limit (stopReason=length)`
    : `the single write payload was too large${sizeNote} and was cut off/rejected by the gateway`;
  return [
    `[Tool Error: ${target} failed — single write too large]`,
    `Your previous ${target} tool call FAILED and was NOT executed because ${cause}.`,
    `Nothing was written to disk by that failed call (verify current file state first if unsure).`,
    `Do NOT retry writing the entire file in a single ${name} call again (recovery attempt ${attempt}/${maxAttempts}).`,
    `Switch to an incremental writing strategy immediately:`,
    `- Keep each write / edit / apply_patch tool call small (recommended under ~12-16 KiB per call).`,
    `- For a large new file, first create a concise skeleton or the first section with write, then append or fill remaining sections across multiple small edit / apply_patch calls; or assemble/generate the file via a short script in bash / powershell.`,
    `Continue the original task now using this chunked approach.`,
  ].join('\n');
}
