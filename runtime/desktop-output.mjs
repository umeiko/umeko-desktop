// One writer. The desktop removes a segment only after its successor exists
// and the previous segment has been read to EOF.
import { closeSync, existsSync, openSync, write, writeSync } from "node:fs";
import { join } from "node:path";

const SEGMENT_BYTES = 1024 * 1024;
const SEGMENT_LIMIT = 64;
const EVENT_BYTES = 16 * 1024 * 1024;
const BURST_SIZE = 8;
// Bound both pending memory and worst-case JSON escaping well below EVENT_BYTES.
const MAX_CHUNK = 4096;
export const DESKTOP_OUTPUT_FAILURE = 74;

let writeEvent;

// Reserve room below the spool ceiling, including UTF-8 expansion, escaping
// and the terminating newline. Only the projected view is reduced.
const STATE_BYTES = EVENT_BYTES * 3 / 4;
const jsonBytes = value => Buffer.byteLength(JSON.stringify(value));

export function boundedState(state, totalMessages) {
  const metadata = [];
  for (const row of state.messages) {
    for (const tool of row.tools ?? []) {
      if (!tool.mcp) continue;
      metadata.push([tool, tool.mcp]);
      delete tool.mcp;
    }
  }
  let remaining = STATE_BYTES - 1 - jsonBytes(state);
  if (remaining >= 0) {
    // A single assistant row can own hundreds of results. Page rows as
    // usual, then spend the remaining bytes on the most recent calls.
    for (let i = metadata.length - 1; i >= 0; i--) {
      const [tool, mcp] = metadata[i];
      const cost = jsonBytes(mcp) + ',"mcp":'.length;
      if (cost > remaining) break;
      tool.mcp = mcp;
      remaining -= cost;
    }
    return state;
  }

  // Oversized non-MCP content can also exhaust the envelope. Leave older
  // rows accessible via the transcript index, including a giant single row.
  state.tree = [];
  state.indexedHistory = { leafId: state.leafId, totalMessages };
  const messages = state.messages;
  state.messages = [];
  remaining = STATE_BYTES - 1 - jsonBytes(state);
  if (remaining < 0) {
    state.sessions = [];
    state.resources = {};
    remaining = STATE_BYTES - 1 - jsonBytes(state);
    if (remaining < 0) return {type: "state", session: {}, sessions: [], resources: {}, messages: [], tree: []};
  }
  let start = messages.length;
  while (start > 0) {
    remaining -= jsonBytes(messages[start - 1]) + (start === messages.length ? 0 : 1);
    if (remaining < 0) break;
    start--;
  }
  state.messages = messages.slice(start);
  return state;
}

function plainDelta(event) {
  if (!event || Object.getPrototypeOf(event) !== Object.prototype ||
      Object.getOwnPropertyDescriptor(event, "type")?.value !== "delta" ||
      Reflect.ownKeys(event).length !== 2) return false;
  const text = Object.getOwnPropertyDescriptor(event, "text");
  return text?.enumerable && typeof text.value === "string" && text.value.length > 0 &&
    text.value.length <= MAX_CHUNK && text.value.isWellFormed() && event.propertyIsEnumerable("type");
}

// Pi reuses mutable partial messages. Snapshot only identity fields, never the
// message body or tool arguments, and keep them out of the desktop protocol.
const unscoped = [];
function deltaScope(source) {
  if (!source) return unscoped;
  const update = source.assistantMessageEvent || source.event;
  const message = source.message, partial = update?.partial;
  const index = update?.contentIndex ?? source.contentIndex;
  if (!Number.isInteger(index) || index < 0) return null;
  const fields = [];
  let identified = false;
  for (const item of [source, update, message, partial]) {
    const id = item?.messageId ?? item?.id ?? item?.responseId;
    if ((typeof id === "string" && id.length > 0) || Number.isFinite(id)) identified = true;
    fields.push(item?.sessionId, item?.runId, item?.turnId, item?.messageId, item?.id,
      item?.responseId, item?.contentIndex);
  }
  fields.push(message?.timestamp, partial?.timestamp);
  // The native SDK's AssistantMessage always has a timestamp. Anonymous RPC
  // updates without even this information must remain separate.
  return identified || Number.isFinite(message?.timestamp) || Number.isFinite(partial?.timestamp) ? fields : null;
}

// The bridge and preloaded event observers share one writer and one event order.
export function desktopEventWriter() {
  if (writeEvent) return writeEvent;
  const directory = process.env.UMEKO_PI_OUTPUT_DIR;
  const notify = process.env.UMEKO_PI_OUTPUT_WAKE === "1";
  delete process.env.UMEKO_PI_OUTPUT_WAKE;
  delete process.env.UMEKO_PI_OUTPUT_DIR;
  if (!directory) {
    writeEvent = (event, flushed) => { process.stdout.write(JSON.stringify(event) + "\n", flushed); };
    return writeEvent;
  }

  const spool = createDesktopOutput(directory);
  // Only the first wake advertises support. Keep one write outstanding and
  // repeat once for events that raced consumption of that write.
  const header = Buffer.from("\0umeko-wake-v1\0");
  const signal = Buffer.from([0]);
  let writing = false, dirty = false, announced = false;
  function wake() {
    if (writing) { dirty = true; return; }
    writing = true;
    write(1, announced ? signal : header, (error, count) => {
      writing = false;
      if (!error && count === header.length) announced = true;
      if (!error && dirty) {
        dirty = false;
        wake();
      }
    });
  }
  function send(event) {
    const line = JSON.stringify(event) + "\n";
    try {
      spool(line);
    } catch {
      process.exit(DESKTOP_OUTPUT_FAILURE);
    }
    if (notify) wake();
  }

  let pending = [], drain, scope;
  function flush() {
    const chunks = pending;
    if (!chunks.length) return;
    pending = [];
    if (chunks.length === 1) send({ type: "delta", text: chunks[0] });
    else {
      // Python indexes Unicode code points. Retain the original boundaries for
      // per-token subscribers without storing a second copy of the text.
      send({ _umekoChunkSizes: chunks.map(s => [...s].length), type: "delta", text: chunks.join("") });
    }
  }
  function endBurst() {
    if (drain) clearImmediate(drain);
    drain = undefined;
    scope = undefined;
    flush();
  }
  process.prependOnceListener("exit", endBurst);
  process.prependListener("uncaughtExceptionMonitor", endBurst);
  for (const [signal, code] of [["SIGINT", 130], ["SIGTERM", 143]]) {
    process.prependListener(signal, () => {
      endBurst();
      // Installing a listener disables Node's default termination behavior.
      if (process.listenerCount(signal) === 1) process.exit(code);
    });
  }
  writeEvent = (event, flushed, source) => {
    const next = flushed === undefined && plainDelta(event) ? deltaScope(source) : null;
    if (drain && (!next || next.length !== scope.length || next.some((v, i) => v !== scope[i]))) endBurst();
    if (!drain) {
      // The first token of every stream is always synchronous.
      send(event);
      if (next) {
        scope = next;
        drain = setImmediate(endBurst);
      }
      flushed?.();
      return;
    }
    pending.push(event.text);
    if (pending.length === BURST_SIZE) flush();
  };
  writeEvent.flush = endBurst;
  return writeEvent;
}

export function createDesktopOutput(directory, segmentBytes = SEGMENT_BYTES, segments = SEGMENT_LIMIT) {
  let index = 0, size = 0, fd;
  return line => {
    const data = Buffer.from(line);
    if (data.length > EVENT_BYTES) throw new Error("Desktop event exceeds the output limit");
    for (let offset = 0; offset < data.length;) {
      if (fd === undefined || size === segmentBytes) {
        if (fd !== undefined) {
          closeSync(fd);
          fd = undefined;
          ++index;
        }
        if (index >= segments && existsSync(join(directory, String(index - segments)))) {
          throw new Error("Desktop output queue is full");
        }
        fd = openSync(join(directory, String(index)), "wx", 0o600);
        size = 0;
      }
      const count = writeSync(fd, data, offset, Math.min(data.length - offset, segmentBytes - size));
      if (!count) throw new Error("Desktop output write made no progress");
      size += count;
      offset += count;
    }
  };
}
