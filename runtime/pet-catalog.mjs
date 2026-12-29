// Only the host supplies a destination in a private temporary directory.
import {setTimeout as sleep} from 'node:timers/promises';
import {open, unlink} from 'node:fs/promises';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {updateRequest} from './update-engine.mjs';

const defaultBase = 'https://raw.githubusercontent.com/umeiko/umeko-desktop-pets/main/';
const mib = 1024 * 1024;

function normalizeBase(rawBase) {
  const candidate = rawBase === undefined ? defaultBase : rawBase;
  if (typeof candidate !== 'string' || !candidate.startsWith('https://') || !candidate.endsWith('/'))
    throw Error('Invalid origin');
  let parsed;
  try { parsed = new URL(candidate); } catch { throw Error('Invalid origin'); }
  if (parsed.protocol !== 'https:' || parsed.username || parsed.password || parsed.search || parsed.hash)
    throw Error('Invalid origin');
  if (parsed.href !== candidate) throw Error('Invalid origin');
  return candidate;
}

const transient = new Set(['ECONNRESET', 'ETIMEDOUT', 'EPIPE', 'EAI_AGAIN', 'EINCOMPLETE',
  'ERR_STREAM_PREMATURE_CLOSE', 'ECONNABORTED']);
const knownCodes = new Set([...transient, 'PROXY', 'ENOTFOUND', 'ECONNREFUSED', 'EACCES',
  'EPERM', 'ENOSPC', 'EEXIST', 'ENOENT', 'SELF_SIGNED_CERT_IN_CHAIN', 'DEPTH_ZERO_SELF_SIGNED_CERT',
  'UNABLE_TO_GET_ISSUER_CERT_LOCALLY', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE', 'CERT_HAS_EXPIRED',
  'CERT_NOT_YET_VALID', 'ERR_TLS_CERT_ALTNAME_INVALID', 'CERT_REVOKED']);
const permanent = new Set(['Invalid origin', 'Invalid path', 'Invalid limit', 'Redirect blocked',
  'Size limit exceeded', 'Unexpected response']);

function diagnostic(error) {
  if (knownCodes.has(error?.code)) return error.code;
  if (permanent.has(error?.message) || /^HTTP [1-5][0-9]{2}$/.test(error?.message)) return error.message;
  return 'Download failed';
}

async function writeAll(file, chunk) {
  for (let offset = 0; offset < chunk.length;) {
    const {bytesWritten} = await file.write(chunk, offset, chunk.length - offset);
    if (!bytesWritten) throw Error('Write failed');
    offset += bytesWritten;
  }
}

export async function fetchPet({url, base, destination, limit, retryDelay = sleep}, request = updateRequest) {
  const allowedBase = normalizeBase(base);
  if (typeof url !== 'string' || !url.startsWith(allowedBase) || new URL(url).href !== url)
    throw Error('Invalid origin');
  const name = url.slice(allowedBase.length);
  if (!/^(catalog\.json|preview\/(?:[\w-][\w.-]*\/)*[\w-][\w.-]*\.png|dist\/(?:[\w-][\w.-]*\/)*[\w-][\w.-]*\.zip)$/.test(name))
    throw Error('Invalid path');
  const maximum = name.startsWith('dist/') ? 128 * mib : 4 * mib;
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > maximum) throw Error('Invalid limit');
  const delays = [500, 1500];
  for (let attempt = 0; ; attempt++) {
    let response, file;
    let reading = false;
    try {
      response = await request(url, {rejectRedirects:true, headers:{'User-Agent':'Umeko-Pets'}});
      if (response.statusCode !== 200) throw Error('HTTP ' + response.statusCode);
      if (Number(response.headers?.['content-length']) > limit) throw Error('Unexpected response');
      file = await open(destination, 'wx', 0o600);
      let size = 0;
      reading = true;
      for await (const chunk of response) {
        reading = false;
        size += chunk.length;
        if (size > limit) throw Error('Size limit exceeded');
        await writeAll(file, chunk);
        reading = true;
      }
      if (response.complete === false)
        throw Object.assign(Error('Incomplete response'), {code:'EINCOMPLETE'});
      return;
    } catch (error) {
      const aborted = reading && !error.code && (response.aborted || error.message === 'aborted');
      if (attempt >= delays.length || (response && !reading) || error.retryable === false ||
          permanent.has(error.message) || (!transient.has(error.code) && !aborted)) throw error;
    } finally {
      response?.destroy?.();
      await file?.close();
    }
    if (file) await unlink(destination).catch(() => {});
    await retryDelay(delays[attempt]);
  }
}

function isMain() {
  if (!process.argv[1]) return false;
  try {
    return fs.realpathSync(fileURLToPath(import.meta.url)) === fs.realpathSync(path.resolve(process.argv[1]));
  } catch { return false; }
}

if (isMain()) {
  try {
    let size = 0;
    const chunks = [];
    for await (const chunk of process.stdin) {
      size += chunk.length;
      if (size > 16384) { process.exitCode = 2; break; }
      chunks.push(chunk);
    }
    if (!process.exitCode) await fetchPet(JSON.parse(Buffer.concat(chunks).toString('utf8')));
  } catch (error) {
    process.stderr.write(diagnostic(error) + '\n');
    process.exitCode = 1;
  }
}
