// Read operations for Pi's read tool on a remote workspace.
//
// Pi's local read (pi-coding-agent 1.5.2 dist/core/tools/read.js) checks access,
// sniffs the image type from the first 4100 bytes (dist/utils/mime.js), streams
// text through createReadStream so memory stays bounded, and reads images whole.
// These operations do the same over the exec-server: metadata first, one
// fs/readFile only for small files, and fs/open + fs/readBlock blocks for larger
// ones, so no reply comes near the 32 MiB WebSocket message limit.
import { randomUUID } from "node:crypto";

// codex rust-v0.172.0 codex-rs/file-system/src/lib.rs FILE_READ_CHUNK_SIZE:
// the largest block fs/readBlock accepts.
export const REMOTE_READ_BLOCK_BYTES = 1024 * 1024;
// Files up to this size keep the single fs/readFile request (the same bound as
// remote-environments.mjs readFile); larger files are read in blocks.
export const REMOTE_WHOLE_READ_BYTES = 4 * 1024 * 1024;
// codex rust-v0.172.0 exec-server/src/local_file_system_read.rs
// MAX_READ_FILE_BYTES: the server's own limit for reading a whole file.
export const REMOTE_READ_MAX_BYTES = 512 * 1024 * 1024;
// pi-coding-agent dist/utils/mime.js IMAGE_TYPE_SNIFF_BYTES.
const IMAGE_SNIFF_BYTES = 4100;

const tooLarge = () => new Error(`file is too large to read: limit is ${REMOTE_READ_MAX_BYTES} bytes`);
// Same test as remote-files.mjs handleLost.
const handleLost = error => error?.code === "REMOTE_SESSION_CHANGED" || /(?:unknown|invalid|missing|not found|closed).*handle|handle.*(?:unknown|invalid|missing|not found|closed)|session.*(?:replaced|expired)/i.test(error?.message || "");

export function createRemoteReadOperations({ connection, uri, displayPath, signal, sniffImageMime }) {
  let metadata;
  let whole;
  let handle;
  let opening;
  let closed = false;

  const stat = async () => {
    metadata ??= await connection.rpc("fs/getMetadata", { path: uri, followSymlinks: true }, { signal });
    return metadata;
  };
  // A missing size keeps the single fs/readFile request, as before.
  const sizeOf = async () => {
    const size = Number((await stat())?.size);
    return Number.isFinite(size) ? size : 0;
  };
  const small = async () => await sizeOf() <= REMOTE_WHOLE_READ_BYTES;
  const readWhole = async () => {
    if (whole) return whole;
    const res = await connection.rpc("fs/readFile", { path: uri, followSymlinks: true }, { signal });
    whole = Buffer.from(res.dataBase64, "base64");
    return whole;
  };

  // fs/open is not replayed by the transport. A read-only open whose reply was
  // lost is safe to repeat with a new handle id (remote-files.mjs readHandle).
  const open = async () => {
    for (let attempt = 0; ; attempt++) {
      const handleId = randomUUID().replaceAll("-", "");
      try {
        await connection.rpc("fs/open", { handleId, path: uri, mode: "read" }, { signal });
        handle = { id: handleId, generation: connection.sessionGeneration };
        return handle;
      } catch (error) {
        if (attempt >= 2 || !error?.transport || signal?.aborted || error.code === "REMOTE_RECONNECT_TIMEOUT") throw error;
        await connection.waitForReady?.(signal);
      }
    }
  };

  // The block read ahead and the current one share a single open.
  const ensureHandle = () => handle ?? (opening ??= open().finally(() => { opening = undefined; }));

  const readBlock = async (offset, len) => {
    for (let attempt = 0; ; attempt++) {
      const current = await ensureHandle();
      try {
        const block = await connection.rpc("fs/readBlock", { handleId: current.id, offset, len }, { signal, sessionGeneration: current.generation });
        return { bytes: Buffer.from(block.chunk ?? "", "base64"), eof: block.eof === true };
      } catch (error) {
        // A new executor session drops server-side handles; reopen and read the same offset again.
        if (attempt >= 2 || closed || signal?.aborted || !handleLost(error)) throw error;
        if (handle === current) handle = undefined;
      }
    }
  };

  // Like Pi's readLocalFileChunks: read up to the size seen at the start, so a
  // growing file still ends. One block is requested ahead to overlap latency.
  async function* blocks(size) {
    const request = offset => {
      const pending = readBlock(offset, Math.min(REMOTE_READ_BLOCK_BYTES, size - offset));
      pending.catch(() => {});
      return pending;
    };
    let offset = 0;
    let next = size > 0 ? request(0) : undefined;
    while (next) {
      const { bytes, eof } = await next;
      offset += bytes.length;
      next = !eof && bytes.length && offset < size ? request(offset) : undefined;
      if (bytes.length) yield bytes;
    }
  }

  return {
    operations: {
      access: async () => {
        const meta = await stat();
        if (meta?.isDirectory) throw new Error(`EISDIR: illegal operation on a directory, read '${displayPath}'`);
      },
      detectImageMimeType: async () => {
        if (await small()) return sniffImageMime(await readWhole());
        const { bytes } = await readBlock(0, IMAGE_SNIFF_BYTES);
        return sniffImageMime(bytes);
      },
      readFile: async () => {
        if (await small()) return readWhole();
        const size = await sizeOf();
        if (size > REMOTE_READ_MAX_BYTES) throw tooLarge();
        const pieces = [];
        for await (const bytes of blocks(size)) {
          signal?.throwIfAborted();
          pieces.push(bytes);
        }
        return Buffer.concat(pieces);
      },
      createReadStream: (_path, options = {}) => (async function* () {
        if (await small()) {
          yield await readWhole();
          return;
        }
        for await (const bytes of blocks(await sizeOf())) {
          if (options.signal?.aborted || signal?.aborted) throw new Error("Operation aborted");
          yield bytes;
        }
      })(),
    },
    async close() {
      closed = true;
      const current = handle;
      handle = undefined;
      if (!current) return;
      await connection.rpc("fs/close", { handleId: current.id }, { retry: false, wait: false, sessionGeneration: current.generation }).catch(() => {});
    },
  };
}
