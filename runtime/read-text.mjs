import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { extname, join } from "node:path";
import { promisify } from "node:util";
import { TextDecoder } from "node:util";

const PROBE_BYTES = 128 * 1024;
const binaryControls = /[\x00-\x08\x0e-\x1f\x7f]/;

function tryDecode(bytes, encoding, stream) {
  try {
    return new TextDecoder(encoding, { fatal: true }).decode(bytes, { stream });
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
  }
}

// Without a BOM, prefer valid UTF-8. Look for consistent ASCII zero padding
// or a CJK run that makes sense in only one byte order, not just any NUL.
function inferUtf16(bytes, stream, utf8) {
  if (bytes.length < 4 || (!stream && bytes.length % 2)) return;
  // ASCII pairs can look like Han in either byte order. A long printable
  // prefix followed by legacy text is not evidence of wide characters.
  if (/^[\t\r\n -~]{16}/.test(bytes.subarray(0, 16).toString("latin1"))) return;
  const matches = [];
  for (const encoding of ["utf-16le", "utf-16be"]) {
    const text = tryDecode(bytes, encoding, stream);
    if (!text || binaryControls.test(text)) continue;
    const padded = text.match(/[\t\r\n -~]/g)?.length ?? 0;
    const supplementary = /[\u{10000}-\u{10ffff}]/u.test(text);
    // A stray NUL in otherwise valid UTF-8 must not turn binary into CJK.
    if (utf8?.includes("\0") && padded < 2 && !supplementary) continue;
    // A string of legacy lead bytes (0x81..0x9f) in the high lane
    // also looks like Han. Require evidence outside that range.
    if (!padded && !supplementary && !/[\u3000-\u30ff\u4e00-\u7fff]/.test(text)) continue;
    const other = text.replace(/[\t\r\n -~\u3000-\u30ff\u4e00-\u9fff\uff01-\uff60]|\p{Extended_Pictographic}/gu, "");
    if (other.length <= text.length / 5) matches.push({ encoding, padded, supplementary });
  }
  if (matches.length === 1) return matches[0].encoding;
  if (matches.length === 2) {
    const [le, be] = matches;
    if (le.padded !== be.padded) return le.padded > be.padded ? le.encoding : be.encoding;
    if (le.supplementary !== be.supplementary) return le.supplementary ? le.encoding : be.encoding;
  }
}

function legacyEncoding(bytes, stream) {
  const japanese = tryDecode(bytes, "shift_jis", stream);
  // Many Shift-JIS sequences are also legal GB18030. Require evidence
  // beyond a successful decode; GBK often looks like half-width kana.
  if (japanese && (/[\u3041-\u3096\u30a1-\u30fa]{2}/.test(japanese) ||
      /(?:[\x88-\x9f][\x40-\x7e\x80-\xfc]){2}/.test(Buffer.from(bytes).toString("latin1")) ||
      tryDecode(bytes, "gb18030", stream) === undefined)) return "shift_jis";
  return "gb18030";
}

function detectEncoding(bytes, stream, atStart) {
  const [a, b, c, d] = bytes;
  if (!atStart) {
    // Only ASCII has been emitted. BOMs and UTF-16 are meaningful at byte zero.
    return { encoding: tryDecode(bytes, "utf-8", stream) === undefined ? legacyEncoding(bytes, stream) : "utf-8" };
  }
  if ((a === 0x50 && b === 0x4b && ((c === 3 && d === 4) || (c === 5 && d === 6) || (c === 7 && d === 8))) ||
      (a === 0x89 && b === 0x50 && c === 0x4e && d === 0x47)) {
    throw new Error("Cannot read binary data as text.");
  }
  if ((a === 0xff && b === 0xfe && c === 0 && d === 0) ||
      (a === 0 && b === 0 && c === 0xfe && d === 0xff)) {
    throw new Error("UTF-32 text is not supported by read.");
  }
  if (a === 0xff && b === 0xfe) return { encoding: "utf-16le", bom: true };
  if (a === 0xfe && b === 0xff) return { encoding: "utf-16be", bom: true };
  if (a === 0xef && b === 0xbb && c === 0xbf) return { encoding: "utf-8", bom: true };
  const utf8 = tryDecode(bytes, "utf-8", stream);
  if (utf8 !== undefined && !binaryControls.test(utf8)) return { encoding: "utf-8" };
  const wide = inferUtf16(bytes, stream, utf8);
  if (wide) return { encoding: wide };
  if (utf8 !== undefined) throw new Error("File contains binary control characters. Cannot read it as text.");
  return { encoding: legacyEncoding(bytes, stream) };
}

class InvalidUtf8 extends Error {
  constructor(encoding) {
    super("Invalid UTF-8");
    this.encoding = encoding;
  }
}

async function* decodedChunks(source, state, fallback) {
  let decoder;
  let encoding;
  let bom;
  let atStart = true;

  function start(detected) {
    ({ encoding, bom } = detected);
    decoder = new TextDecoder(encoding, { fatal: true, ignoreBOM: encoding === "utf-8" });
    if (encoding !== "utf-8") state.encoding = encoding;
    state.bom = bom;
  }

  function decode(bytes, stream, first = false) {
    let text;
    try {
      text = decoder.decode(bytes, { stream });
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
      if (encoding === "utf-8" && !bom) {
        throw new InvalidUtf8(bytes ? legacyEncoding(bytes, stream) : "gb18030");
      }
      if (bom) throw new Error("File contains invalid " + encoding.toUpperCase() + " despite its byte-order mark.");
      throw new Error("Cannot decode the file as text. It may use another encoding or contain binary data.");
    }
    if (binaryControls.test(text)) {
      throw new Error("File contains binary control characters. Cannot read it as text.");
    }
    if (encoding !== "utf-8") return Buffer.from(text);
    // Pi edit matches against text without the leading BOM. Ignore only
    // that signature, before measuring the first line or counting offsets.
    return first && bom ? bytes.subarray(3) : bytes;
  }

  // Coalesce even byte-at-a-time input without retaining a list of chunks.
  const probe = Buffer.allocUnsafe(PROBE_BYTES);
  let used = 0;
  for await (const bytes of source()) {
    let offset = 0;
    while (!decoder && offset < bytes.length) {
      const take = Math.min(bytes.length - offset, probe.length - used);
      probe.set(bytes.subarray(offset, offset + take), used);
      offset += take;
      used += take;
      if (used < probe.length) continue;
      const detected = fallback ?? detectEncoding(probe, true, atStart);
      // Keep a split legacy lead byte with its successors. Pure ASCII is
      // common to all three narrow encodings and can be paged immediately.
      if (!fallback && !detected.bom && !detected.encoding.startsWith("utf-16")) {
        const first = probe.toString("latin1").search(/[^\t\n\v\f\r -~]/);
        const ascii = first < 0 ? used : first;
        if (ascii >= PROBE_BYTES / 2) {
          if (detected.encoding !== "utf-8") state.encoding = detected.encoding;
          yield Buffer.from(probe.subarray(0, ascii));
          used -= ascii;
          probe.copyWithin(0, ascii);
          atStart = false;
          continue;
        }
      }
      start(detected);
      yield decode(probe, true, true);
    }
    for (; offset < bytes.length; offset += PROBE_BYTES) {
      yield decode(bytes.subarray(offset, offset + PROBE_BYTES), true);
    }
  }
  if (!decoder) {
    const prefix = probe.subarray(0, used);
    start(fallback ?? detectEncoding(prefix, false, atStart));
    yield decode(prefix, false, true);
  } else {
    const tail = decode(undefined, false);
    if (tail?.length) yield tail;
  }
}

export async function readDecodedText(source, consume) {
  const state = {};
  try {
    return { value: await consume(decodedChunks(source, state)), ...state };
  } catch (error) {
    if (!(error instanceof InvalidUtf8)) throw error;
    return { value: await consume(decodedChunks(source, state, error)), ...state };
  }
}

// Preserve Pi's Array.slice semantics for fractional and negative ranges
// without collecting the entire file. Only an end relative to EOF needs a count.
export async function readTextRange(source, select, startLine, limit, signal) {
  const start = Math.trunc(startLine);
  let end = limit === undefined ? Infinity : Math.trunc(startLine + limit);
  if (end < 0) {
    const { value: lines } = await readDecodedText(source, async chunks => {
      let count = 1;
      for await (const bytes of chunks) {
        signal?.throwIfAborted();
        for (let i = bytes.indexOf(10); i !== -1; i = bytes.indexOf(10, i + 1)) count++;
      }
      return count;
    });
    end += lines;
  }
  return readDecodedText(source, chunks => select(chunks, start, Math.max(0, end - start), signal));
}

export function withEncodingNote(text, encoding, bom) {
  if (!encoding) return text;
  const label = encoding === "gb18030" ? "GB18030 (inferred, GBK-compatible)"
    : encoding === "shift_jis" ? "Shift-JIS (inferred)"
    : (encoding === "utf-16le" ? "UTF-16 LE" : "UTF-16 BE") + (bom ? " (BOM)" : " (inferred, no BOM)");
  return "[Encoding: " + label + ". Preserve the original encoding if you edit this file; use an encoding-aware editor.]\n\n" + text;
}

function lineWindow(charOffset, charLimit, maxBytes) {
  let remaining = charOffset;
  let bytes = 0;
  const result = { text: "", count: 0, hasMore: false, hasNextLine: false };

  function append(text) {
    let start = 0;
    if (remaining >= text.length && !/[\uD800-\uDBFF]/.test(text)) {
      remaining -= text.length;
      return;
    }
    let end = 0;
    for (const character of text) {
      if (remaining) {
        remaining--;
        end += character.length;
        start = end;
        continue;
      }
      const size = Buffer.byteLength(character);
      if (result.count === charLimit || bytes + size > maxBytes) {
        result.hasMore = true;
        break;
      }
      result.count++;
      bytes += size;
      end += character.length;
    }
    if (end > start) result.text += text.slice(start, end);
  }
  return { result, append, get remaining() { return remaining; } };
}

export function firstLinePage(prefix, line, maxBytes, encoding, bom) {
  const window = lineWindow(0, Infinity, maxBytes);
  window.append(prefix);
  return formatPage(window.result, line, 0, encoding, bom);
}

export async function readLineSlice(source, { line, charOffset = 0, charLimit = Infinity, maxBytes, signal }) {
  if (!Number.isSafeInteger(line) || line < 1 || !Number.isSafeInteger(charOffset) || charOffset < 0 ||
      (charLimit !== Infinity && (!Number.isSafeInteger(charLimit) || charLimit < 1))) {
    throw new Error("Line offset must be a positive integer, charOffset a nonnegative integer, and charLimit a positive integer.");
  }
  const { value, encoding, bom } = await readDecodedText(source, async chunks => {
    const decoder = new TextDecoder("utf-8", { ignoreBOM: true });
    const window = lineWindow(charOffset, charLimit, maxBytes);
    let lineNumber = 1;
    for await (const chunk of chunks) {
      signal?.throwIfAborted();
      const text = decoder.decode(chunk, { stream: true });
      let start = 0;
      while (lineNumber < line) {
        const newline = text.indexOf("\n", start);
        if (newline === -1) break;
        lineNumber++;
        start = newline + 1;
      }
      if (lineNumber < line) continue;
      const newline = text.indexOf("\n", start);
      window.result.hasNextLine = newline !== -1;
      window.append(text.slice(start, newline === -1 ? undefined : newline));
      if (window.result.hasMore || window.result.hasNextLine) break;
    }
    if (lineNumber < line) throw new Error(`Offset ${line} is beyond end of file (${lineNumber} lines total)`);
    if (window.remaining) throw new Error(`charOffset ${charOffset} is beyond the end of line ${line}.`);
    return window.result;
  });
  return formatPage(value, line, charOffset, encoding, bom);
}

function formatPage(value, line, charOffset, encoding, bom) {
  const nextCharOffset = value.hasMore ? charOffset + value.count : undefined;
  const nextLine = !value.hasMore && value.hasNextLine ? line + 1 : undefined;
  const resume = value.hasMore ? ` Continue with offset=${line}, charOffset=${nextCharOffset}.`
    : nextLine ? ` End of line. Continue with offset=${nextLine} for the next line.` : " End of line.";
  const text = withEncodingNote(
    `${value.text}\n\n[Line ${line}, character offset ${charOffset}, ${value.count} character(s).${resume}]`, encoding, bom);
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
