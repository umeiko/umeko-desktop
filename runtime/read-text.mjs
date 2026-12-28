import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { extname, join } from "node:path";
import { promisify } from "node:util";
import { TextDecoder } from "node:util";

class InvalidUtf8 extends Error {}

async function* decodedChunks(source, state, legacy = false) {
  let prefix = Buffer.alloc(0);
  let decoder;
  let bom;
  let encoding;

  function start(bytes) {
    bom = bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf;
    if ((bytes[0] === 0xff && bytes[1] === 0xfe && bytes[2] === 0 && bytes[3] === 0) ||
        (bytes[0] === 0 && bytes[1] === 0 && bytes[2] === 0xfe && bytes[3] === 0xff)) {
      throw new Error("UTF-32 text is not supported by read.");
    }
    if (bytes[0] === 0xff && bytes[1] === 0xfe) encoding = "utf-16le";
    else if (bytes[0] === 0xfe && bytes[1] === 0xff) encoding = "utf-16be";
    else encoding = legacy ? "gb18030" : "utf-8";
    decoder = new TextDecoder(encoding, { fatal: true, ignoreBOM: encoding === "utf-8" });
    if (encoding !== "utf-8") state.encoding = encoding;
  }

  function decode(bytes, stream) {
    let text;
    try {
      text = decoder.decode(bytes, { stream });
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
      if (encoding === "utf-8" && !bom) throw new InvalidUtf8();
      throw new Error(encoding === "gb18030"
        ? "Cannot decode the file as UTF-8 or GB18030. It may use another encoding or contain binary data."
        : `File contains invalid ${encoding.toUpperCase()} despite its byte-order mark.`);
    }
    if (encoding !== "utf-8" && /[\x00-\x08\x0e-\x1f\x7f]/.test(text)) {
      throw new Error("File contains binary control characters. Cannot read it as text.");
    }
    return text;
  }

  for await (let bytes of source()) {
    if (!decoder) {
      if (prefix.length) bytes = Buffer.concat([prefix, bytes]);
      if (bytes.length < 4) {
        prefix = bytes;
        continue;
      }
      start(bytes);
    }
    const text = decode(bytes, true);
    // Keep native UTF-8 bytes, including the BOM and original line endings.
    yield encoding === "utf-8" ? bytes : Buffer.from(text);
  }
  if (!decoder) {
    start(prefix);
    const text = decode(prefix, false);
    yield encoding === "utf-8" ? prefix : Buffer.from(text);
  } else {
    const text = decode(undefined, false);
    if (text.length && encoding !== "utf-8") yield Buffer.from(text);
  }
}

export async function readDecodedText(source, consume) {
  const state = {};
  try {
    return { value: await consume(decodedChunks(source, state)), encoding: state.encoding };
  } catch (error) {
    if (!(error instanceof InvalidUtf8)) throw error;
    return { value: await consume(decodedChunks(source, state, true)), encoding: state.encoding };
  }
}

export function withEncodingNote(text, encoding) {
  if (!encoding) return text;
  const label = encoding === "gb18030" ? "GB18030 (inferred, GBK-compatible)"
    : encoding === "utf-16le" ? "UTF-16 LE (BOM)" : "UTF-16 BE (BOM)";
  return `[Encoding: ${label}. Preserve the original encoding if you edit this file; use an encoding-aware editor.]\n\n${text}`;
}

export async function readLineSlice(source, { line, charOffset = 0, charLimit = Infinity, maxBytes, signal }) {
  if (!Number.isSafeInteger(line) || line < 1 || !Number.isSafeInteger(charOffset) || charOffset < 0 ||
      (charLimit !== Infinity && (!Number.isSafeInteger(charLimit) || charLimit < 1))) {
    throw new Error("Line offset must be a positive integer, charOffset a nonnegative integer, and charLimit a positive integer.");
  }
  const { value, encoding } = await readDecodedText(source, async chunks => {
    const decoder = new TextDecoder("utf-8", { ignoreBOM: true });
    let lineNumber = 1;
    let remaining = charOffset;
    let count = 0;
    let bytes = 0;
    let hasMore = false;
    let hasNextLine = false;
    const parts = [];

    function select(text) {
      if (hasNextLine) return;
      let start = 0;
      while (lineNumber < line) {
        const newline = text.indexOf("\n", start);
        if (newline === -1) return;
        lineNumber++;
        start = newline + 1;
      }
      const newline = text.indexOf("\n", start);
      hasNextLine = newline !== -1;
      const end = hasNextLine ? newline : text.length;
      if (hasMore || end === start) return;
      let taken = start;
      for (const character of text.slice(start, end)) {
        if (remaining) {
          remaining--;
          taken += character.length;
          start = taken;
          continue;
        }
        const size = Buffer.byteLength(character);
        if (count === charLimit || bytes + size > maxBytes) {
          hasMore = true;
          break;
        }
        count++;
        bytes += size;
        taken += character.length;
      }
      parts.push(text.slice(start, taken));
    }

    // Validate to EOF even after the page fills, so later invalid bytes cannot
    // make a continuation of the same file switch encodings mid-line.
    for await (const chunk of chunks) {
      signal?.throwIfAborted();
      select(decoder.decode(chunk, { stream: true }));
    }
    select(decoder.decode());
    if (lineNumber < line) throw new Error(`Offset ${line} is beyond end of file (${lineNumber} lines total)`);
    if (remaining) throw new Error(`charOffset ${charOffset} is beyond the end of line ${line}.`);
    return { text: parts.join(""), count, hasMore, hasNextLine };
  });

  const nextCharOffset = value.hasMore ? charOffset + value.count : undefined;
  const nextLine = !value.hasMore && value.hasNextLine ? line + 1 : undefined;
  const resume = value.hasMore ? ` Continue with offset=${line}, charOffset=${nextCharOffset}.`
    : nextLine ? ` End of line. Continue with offset=${nextLine} for the next line.` : " End of line.";
  const text = withEncodingNote(
    `${value.text}\n\n[Line ${line}, character offset ${charOffset}, ${value.count} character(s).${resume}]`, encoding);
  return { text, details: { encoding, lineSlice: {
    line, charOffset, characters: value.count, nextCharOffset, nextLine,
  } } };
}

// Consume bytes through Pi's existing read operations, after policy checks.
// Only a bounded private copy goes to the bundled worker, never a caller-supplied path.
export function documentChunks(path, source, signal) {
  const worker = globalThis[Symbol.for("umeko:document-reader")];
  const ext = extname(path).toLowerCase();
  if (!Array.isArray(worker) || !worker.length || ![".docx", ".xlsx", ".pdf"].includes(ext)) return source;
  return async function* () {
    const dir = await mkdtemp(join(tmpdir(), "umeko-read-"));
    try {
      const file = join(dir, "document" + ext);
      async function* bounded() {
        let size = 0;
        for await (const chunk of source()) {
          signal?.throwIfAborted();
          if ((size += chunk.length) > 80 * 1024 * 1024) throw new Error("Document exceeds 80 MiB.");
          yield chunk;
        }
      }
      await writeFile(file, bounded(), {flag:"wx", signal});
      const [exe,...args] = worker;
      await promisify(execFile)(exe, [...args,"document",file,dir,"1","1"],
        {cwd:dir, timeout:20000, windowsHide:true, signal, maxBuffer:65536});
      const result = JSON.parse(await readFile(join(dir,"result.json"),"utf8"));
      if (result.error) throw new Error(result.error);
      yield Buffer.from(result.text);
    } finally {
      await rm(dir, {force:true,recursive:true,maxRetries:3});
    }
  };
}
