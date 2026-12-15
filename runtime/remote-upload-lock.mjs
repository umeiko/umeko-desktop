// One upload of the remote executor per server from this machine at a time.
//
// The desktop service (remote-service.mjs) and every Pi session (bridge.mjs)
// run in their own process with their own RemoteConnection. When several of
// them connect to a server that has no executor yet, each one used to upload
// the full executor to its own staging file in parallel (remote-transport.mjs
// _bootstrap; the server-side bootstrap lock only serializes the install).
// This lock makes the others wait for the first upload and then use the
// installed executor.
//
// The lock follows proper-lockfile (npm, v4): an atomic mkdir is the lock, the
// owner refreshes the directory's mtime while it holds it, and a lock whose
// mtime is older than the stale limit belongs to a process that is gone.
import { mkdir, rmdir, stat, utimes } from "node:fs/promises";
import { createHash } from "node:crypto";
import { tmpdir } from "node:os";
import { join } from "node:path";

const STALE_MS = 30_000;
const POLL_MS = 1_000;

const abortError = () => Object.assign(new Error("The operation was aborted"), { name: "AbortError" });
const sleep = (ms, signal) => new Promise((resolve, reject) => {
  if (signal?.aborted) { reject(abortError()); return; }
  const abort = () => { clearTimeout(timer); reject(abortError()); };
  const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, ms);
  signal?.addEventListener("abort", abort, { once: true });
});

/** Lock path for one server target (host alias and executor folder). */
export function uploadLockPath(host, root, directory = join(tmpdir(), "umeko-remote-exec-locks")) {
  return join(directory, createHash("sha256").update(`${host}\n${root}`).digest("hex").slice(0, 32));
}

/**
 * Waits until this caller holds the upload lock. `waited` is true when another
 * process held it first; that process may have installed the executor, so the
 * caller checks the server again before uploading.
 */
export async function acquireUploadLock(path, { signal, staleMs = STALE_MS, pollMs = POLL_MS } = {}) {
  await mkdir(join(path, ".."), { recursive: true });
  let waited = false;
  for (;;) {
    if (signal?.aborted) throw abortError();
    try { await mkdir(path); break; }
    catch (error) {
      if (error.code !== "EEXIST") throw error;
    }
    const info = await stat(path).catch(() => null);
    if (info && Date.now() - info.mtimeMs > staleMs) {
      await rmdir(path).catch(() => {});
      continue;
    }
    waited = true;
    await sleep(pollMs, signal);
  }
  const refresh = setInterval(() => {
    const now = new Date();
    utimes(path, now, now).catch(() => {});
  }, Math.max(10, Math.floor(staleMs / 3)));
  refresh.unref?.();
  let released = false;
  return {
    waited,
    async release() {
      if (released) return;
      released = true;
      clearInterval(refresh);
      await rmdir(path).catch(() => {});
    },
  };
}
