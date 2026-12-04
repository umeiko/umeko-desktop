// One writer. The desktop removes a segment only after its successor exists
// and the previous segment has been read to EOF.
import { closeSync, existsSync, openSync, writeSync } from "node:fs";
import { join } from "node:path";

const SEGMENT_BYTES = 1024 * 1024;
const SEGMENT_LIMIT = 64;
const EVENT_BYTES = 16 * 1024 * 1024;
export const DESKTOP_OUTPUT_FAILURE = 74;

let writeEvent;

// The bridge and preloaded event observers share one writer and one event order.
export function desktopEventWriter() {
  if (writeEvent) return writeEvent;
  const directory = process.env.UMEKO_PI_OUTPUT_DIR;
  delete process.env.UMEKO_PI_OUTPUT_DIR;
  const spool = directory ? createDesktopOutput(directory) : null;
  writeEvent = (event, flushed) => {
    const line = JSON.stringify(event) + "\n";
    if (!spool) {
      process.stdout.write(line, flushed);
      return;
    }
    try {
      spool(line);
    } catch {
      process.exit(DESKTOP_OUTPUT_FAILURE);
    }
    flushed?.();
  };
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
