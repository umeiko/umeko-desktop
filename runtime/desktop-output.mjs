// One writer. The desktop removes a segment only after its successor exists
// and the previous segment has been read to EOF.
import { closeSync, existsSync, openSync, writeSync } from "node:fs";
import { join } from "node:path";

const SEGMENT_BYTES = 1024 * 1024;
const SEGMENT_LIMIT = 64;
const EVENT_BYTES = 16 * 1024 * 1024;
const BURST_SIZE = 8;
// Bound both pending memory and worst-case JSON escaping well below EVENT_BYTES.
const MAX_CHUNK = 4096;
export const DESKTOP_OUTPUT_FAILURE = 74;

let writeEvent;

function plainDelta(event) {
  if (!event || Object.getPrototypeOf(event) !== Object.prototype ||
      Object.getOwnPropertyDescriptor(event, "type")?.value !== "delta" ||
      Reflect.ownKeys(event).length !== 2) return false;
  const text = Object.getOwnPropertyDescriptor(event, "text");
  return text?.enumerable && typeof text.value === "string" && text.value.length > 0 &&
    text.value.length <= MAX_CHUNK && text.value.isWellFormed() && event.propertyIsEnumerable("type");
}

// The bridge and preloaded event observers share one writer and one event order.
export function desktopEventWriter() {
  if (writeEvent) return writeEvent;
  const directory = process.env.UMEKO_PI_OUTPUT_DIR;
  delete process.env.UMEKO_PI_OUTPUT_DIR;
  if (!directory) {
    writeEvent = (event, flushed) => { process.stdout.write(JSON.stringify(event) + "\n", flushed); };
    return writeEvent;
  }

  const spool = createDesktopOutput(directory);
  function send(event) {
    const line = JSON.stringify(event) + "\n";
    try {
      spool(line);
    } catch {
      process.exit(DESKTOP_OUTPUT_FAILURE);
    }
  }

  let pending = [], drain;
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
    flush();
  }
  process.once("exit", endBurst);
  writeEvent = (event, flushed) => {
    if (!drain) {
      // Write before even checking eligibility. Slow streams never wait for a timer.
      send(event);
      if (flushed === undefined && plainDelta(event)) drain = setImmediate(endBurst);
      flushed?.();
      return;
    }
    if (flushed === undefined && plainDelta(event)) {
      pending.push(event.text);
      if (pending.length === BURST_SIZE) flush();
      return;
    }
    endBurst();
    send(event);
    flushed?.();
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
