import {execFileSync} from 'node:child_process';
import {join} from 'node:path';
import {TextDecoder} from 'node:util';
import iconv from 'iconv-lite';
import {chardet, detectAll} from 'jschardet';

const malformed = /\ufffd|[\uD800-\uDFFF]/u;
const binaryControls = /[\x00-\x08\x0e-\x1f\x7f]/u;
const utf8Bom = Buffer.from([0xef, 0xbb, 0xbf]);
const utf16LeBom = Buffer.from([0xff, 0xfe]);
const utf16BeBom = Buffer.from([0xfe, 0xff]);
const utf32LeBom = Buffer.from([0xff, 0xfe, 0, 0]);
const utf32BeBom = Buffer.from([0, 0, 0xfe, 0xff]);
const legacyEncodings = ['GB18030', 'Big5', 'Shift_JIS', 'EUC-KR'];
const minimumConfidence = chardet.MINIMUM_THRESHOLD;
const minimumGb2312Share = 0.85;
// VS Code limits the sample supplied to jschardet to 64 KiB.
const detectionBytes = 64 * 1024;
let cachedAnsiCodePage;

export function windowsAnsiCodePage() {
  if (process.platform !== 'win32') return null;
  if (cachedAnsiCodePage !== undefined) return cachedAnsiCodePage;
  try {
    const reg = join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'reg.exe');
    const output = execFileSync(reg, [
      'query', 'HKLM\\SYSTEM\\CurrentControlSet\\Control\\Nls\\CodePage', '/v', 'ACP',
    ], {encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'ignore']});
    cachedAnsiCodePage = Number(output.match(/^\s*ACP\s+REG_SZ\s+(\d+)\s*$/mi)?.[1]) || null;
  } catch {
    cachedAnsiCodePage = null;
  }
  return cachedAnsiCodePage;
}

function startsWith(bytes, bom) {
  return bytes.subarray(0, bom.length).equals(bom);
}

function decode(bytes, encoding) {
  return new TextDecoder(encoding, {fatal: true, ignoreBOM: true}).decode(bytes);
}

function canDecode(bytes, encoding) {
  try {
    decode(bytes, encoding);
    return true;
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    return false;
  }
}

function legacyEncodingProblem(bytes) {
  const results = detectAll(bytes.subarray(0, detectionBytes), {
    detectEncodings: legacyEncodings, minimumThreshold: 0,
  });
  const top = results[0];
  const gb = results.find(result => result.encoding === 'GB18030')?.confidence ?? 0;
  if (top?.encoding && top.encoding !== 'GB18030' &&
      top.confidence >= minimumConfidence && top.confidence > gb) {
    return 'The legacy bytes are more likely to be ' + top.encoding + ' than GB18030.';
  }
  if (top?.encoding === 'GB18030' && gb >= minimumConfidence) return null;

  // Strict GB18030 decoding has already validated these character boundaries.
  let pairs = 0;
  let gb2312Pairs = 0;
  let couldBeEucKr = true;
  for (let i = 0; i < bytes.length; i++) {
    const lead = bytes[i];
    if (lead < 0x81) {
      if (lead === 0x80) couldBeEucKr = false;
      continue;
    }
    const trail = bytes[++i];
    if (trail >= 0x30 && trail <= 0x39) {
      i += 2;
      couldBeEucKr = false;
      continue;
    }
    pairs++;
    if (lead >= 0xa1 && lead <= 0xf7 && trail >= 0xa1 && trail <= 0xfe) gb2312Pairs++;
    if (lead < 0xa1 || trail < 0xa1) couldBeEucKr = false;
  }
  if (gb2312Pairs >= minimumGb2312Share * pairs) return null;

  // GBK extension pairs can occur in small files, too short to score. Exclude
  // alternative byte layouts before identifying these as GB by structure.
  if (!couldBeEucKr && ['big5', 'cp950', 'shift_jis'].every(encoding =>
    malformed.test(iconv.decode(bytes, encoding, {stripBOM: false})))) return null;
  return 'Too few byte pairs are in the GB2312 region to infer GB18030.';
}

export function decodeEditableText(bytes, path, ansiCodePage) {
  const fail = reason => new Error('Cannot edit ' + path + ': ' + reason +
    ' The file was left unchanged. Confirm its encoding with the user before retrying or converting it.');
  if (startsWith(bytes, utf32LeBom) || startsWith(bytes, utf32BeBom)) throw fail('UTF-32 is unsupported.');

  let encoding = 'utf-8';
  let writer = 'utf-8';
  let bom = Buffer.alloc(0);
  if (startsWith(bytes, utf8Bom)) bom = utf8Bom;
  else if (startsWith(bytes, utf16LeBom)) { encoding = writer = 'utf-16le'; bom = utf16LeBom; }
  else if (startsWith(bytes, utf16BeBom)) { encoding = writer = 'utf-16be'; bom = utf16BeBom; }
  else if (!canDecode(bytes, 'utf-8')) {
    if ((ansiCodePage ?? windowsAnsiCodePage()) !== 936) {
      throw fail('Legacy text without a byte-order mark requires Windows ANSI code page 936.');
    }
    encoding = writer = 'gb18030';
  }

  const body = bytes.subarray(bom.length);
  let text;
  try {
    text = decode(body, encoding);
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    throw fail('The file is not valid ' + (bom.length ? encoding : 'UTF-8 or GB18030') + '.');
  }
  if (malformed.test(text) || binaryControls.test(text)) throw fail('The file contains replacement characters or binary controls.');

  // Preserve the GBK subset if the original has no GB18030-only bytes.
  if (encoding === 'gb18030' && iconv.encode(text, 'cp936').equals(body)) writer = 'cp936';
  if (!iconv.encode(text, writer).equals(body)) throw fail('The original bytes do not round-trip in ' + encoding + '.');
  if (encoding === 'gb18030') {
    const problem = legacyEncodingProblem(body);
    if (problem) throw fail(problem);
  }

  return {
    text,
    encode(next) {
      if (malformed.test(next) || binaryControls.test(next)) throw fail('The replacement contains invalid text characters.');
      const updated = iconv.encode(next, writer);
      // Decode as read would, and as the chosen writer would. iconv can
      // otherwise silently substitute a question mark for unmappable input.
      if (iconv.decode(updated, writer, {stripBOM: false}) !== next || decode(updated, encoding) !== next) {
        throw fail('The replacement cannot be represented in ' + (writer === 'cp936' ? 'GBK (CP936)' : encoding) + '.');
      }
      return bom.length ? Buffer.concat([bom, updated]) : updated;
    },
  };
}
