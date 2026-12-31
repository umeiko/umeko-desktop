// Command sessions, bounded collection and yield adapted from OpenAI Codex,
// rust-v0.172.0: codex-rs/core/src/unified_exec/. See licenses/codex-NOTICE.txt.
import { mkdtemp, open, rm, rmdir, lstat, stat } from "node:fs/promises";
import { statSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomUUID } from "node:crypto";
import { createJiti } from "jiti";
import * as piShell from "./node_modules/@earendil-works/pi-coding-agent/dist/utils/shell.js";
import { isUtf8 } from "node:buffer";
import { assertProcessCommandAllowed, blockedProcessCommand } from "./process-guard.mjs";
import { launchCommand } from "./command-process.mjs";
import { clipBytes, clipText } from "./tool-spill.mjs";
import { formatCommandOutput, outputWindow } from "./command-output.mjs";
import { POWERSHELL_DISABLED, sandboxCommand, sandboxFailure, windowsPowerShellEnabled } from "./windows-sandbox.mjs";

const { preparePowerShellScript } = process.platform === "win32" ? await import("./powershell-script.mjs") : {};

const modelBytesPerStream = 20_000;
const monitorBytesPerStream = 32 * 1024;
const segments = new Intl.Segmenter(undefined, { granularity: "grapheme" });
// A normal prompt must be visible before the child waits for stdin.
// Prepend has no JS property escape. Ask the same Unicode segmenter
// whether a plain letter would still belong to this cluster.
function extending(cluster) {
  if (/[\p{Grapheme_Extend}\p{Emoji_Modifier}\p{Mc}\u200d]|[\r\p{Regional_Indicator}]$/u.test(cluster)) return true;
  return segments.segment(cluster + "a").containing(cluster.length).index === 0;
}

const monitorInputLimit = 16 * 1024;
const monitorInputJobs = 32;
const expiredLogs = "BACKGROUND_JOB_LOGS_EXPIRED";
export const DEFAULT_YIELD_MS = 25_000;
const defaultSilentMs = 25_000;

// All launchers write directly to files. Windows can defer mtime updates until
// close, so observe byte growth independently of the reader's byte cursors.
function trackOutput(job) {
  if (!job.silentTimeoutMs) return;
  const interval = Math.min(5000, Math.max(25, Math.floor(job.silentTimeoutMs / 4)));
  async function sample() {
    try {
      const [out, err] = await Promise.all([stat(job.logPath), stat(job.errPath)]);
      const bytes = out.size + err.size;
      if (bytes > job.outputBytes) {
        job.lastOutputAt = Date.now();
        job.outputBytes = bytes;
      }
    } catch {
      // An unavailable log is not evidence of silence.
      job.lastOutputAt = Date.now();
    }
    if (job.status === "running") job.outputTimer = setTimeout(sample, interval).unref();
  }
  job.outputTimer = setTimeout(sample, interval).unref();
}

function activity(job) {
  if (!job.silentTimeoutMs || job.status !== "running" || job.stopping) return {};
  const lastOutputAt = job.lastOutputAt ?? job.startedAt;
  const silentMs = Date.now() - lastOutputAt;
  if (silentMs < job.silentTimeoutMs) return { lastOutputAt };
  // Recheck only a potential warning. Output may have resumed between samples.
  try {
    const bytes = statSync(job.logPath).size + statSync(job.errPath).size;
    if (bytes > job.outputBytes) {
      job.outputBytes = bytes;
      job.lastOutputAt = Date.now();
      return { lastOutputAt: job.lastOutputAt };
    }
  } catch {
    job.lastOutputAt = Date.now();
    return {};
  }
  return { lastOutputAt, silentMs,
    warning: `No new stdout or stderr for ${(silentMs / 1000).toFixed(1)}s. Check for an input prompt or deadlock before waiting longer. The command is still running.` };
}

let gbkDecoder, strictGbkDecoder;
function tryGbk(bytes) {
  try { return (strictGbkDecoder ??= new TextDecoder("gbk", { fatal: true })).decode(bytes); }
  catch { return undefined; }
}
// Follow Codex protocol/src/exec_output.rs: accept UTF-8, then try the
// Windows legacy encoding, and keep a lossy UTF-8 fallback. This port
// recognizes GBK (CP936); explicit output_encoding bypasses detection.
function decodeOutput(bytes, encoding) {
  if (encoding === "gbk") return (gbkDecoder ??= new TextDecoder("gbk")).decode(bytes);
  if (encoding === "auto" && !isUtf8(bytes)) return tryGbk(bytes) ?? bytes.toString("utf8");
  return bytes.toString("utf8");
}
function gbkPageSize(buffer, count, bytesRead, finished) {
  let i = 0;
  while (i < count) {
    const lead = buffer[i];
    if (lead < 0x81 || lead > 0xfe) { i++; continue; }
    if (i + 1 >= bytesRead) return finished ? i + 1 : i;
    const trail = buffer[i + 1];
    let width = 1;
    if (trail >= 0x30 && trail <= 0x39) {
      // GB18030 四字节字符的第二和第四个字节都是数字。
      const third = buffer[i + 2];
      const fourth = buffer[i + 3];
      const thirdIsLead = third >= 0x81 && third <= 0xfe;
      if (!finished && (i + 2 >= bytesRead || (thirdIsLead && i + 3 >= bytesRead))) return i;
      if (thirdIsLead && fourth >= 0x30 && fourth <= 0x39) width = 4;
    } else if (trail >= 0x40 && trail !== 0x7f && trail <= 0xfe) {
      width = 2;
    }
    if (i + width > count) return i === 0 ? width : i;
    i += width;
  }
  return i;
}

function utf8PageSize(buffer, count, bytesRead, finished) {
  if (count === 0) return 0;
  let lead = count - 1;
  while (lead >= 0 && (buffer[lead] & 0xc0) === 0x80) lead--;
  if (lead < 0) return count;
  const byte = buffer[lead], width = byte >= 0xf0 ? 4 : byte >= 0xe0 ? 3 : byte >= 0xc0 ? 2 : 1;
  if (count - lead >= width) return count;
  if (lead === 0 && bytesRead >= width) return width;
  // Advance after exit even when the final bytes cannot form a complete character.
  return finished && bytesRead < lead + width ? bytesRead : lead;
}

// Fixed pi-bg primitives only: importing its extension entry would replace bash
// and introduce UI/injection behavior. Each manager owns a fresh registry.
async function loadPrimitives() {
  const cache = join(process.env.PI_CODING_AGENT_DIR || join(homedir(), ".pi", "agent"), "cache", "umeko-background-jobs");
  const jiti = createJiti(import.meta.url, { moduleCache: false, tryNative: false, fsCache: cache });
  const root = new URL("./", import.meta.resolve("@alexlikevibe/pi-bg/package.json"));
  const { BackgroundRegistry } = await jiti.import(fileURLToPath(new URL("src/state.ts", root)));
  return { BackgroundRegistry };
}

// Only report on a named artifact in the working directory, never scan for
// unrelated files. Existing or inaccessible files are not proof of success.
export async function observeOutput(command, cwd, expectedOutput) {
  const flag = command.match(/(?:^|\s)--screenshot=(?:"([^"]+)"|'([^']+)'|([^\s"';&|]+))/i);
  const name = expectedOutput || flag?.slice(1).find(Boolean);
  if (!name || /[\0*?<>|]/.test(name)) return;
  const file = resolve(cwd, name);
  if (resolve(file, '..') !== resolve(cwd) || !file.startsWith(resolve(cwd)) || file.slice(resolve(cwd).length).includes(':')) return;
  async function probe() {
    try {
      const info = await lstat(file);
      return info.isFile() ? {size:info.size, modified:info.mtimeMs} : null;
    } catch (error) { return error.code === 'ENOENT' ? false : null; }
  }
  const before = await probe();
  return async () => {
    const after = await probe();
    const state = after === false ? "missing" : !after || before === null ? "unknown"
      : after.size === 0 ? "empty" : before && before.size === after.size && before.modified === after.modified
        ? "unchanged" : "written";
    return {path:file, state, ...(after && {bytes:after.size}),
      ...(state === "missing" && {message:"No output file was produced at the expected path."})};
  };
}

const snapshot = job => ({ id: job.id, command: job.command, cwd: job.cwd, pid: job.pid,
  status: job.status, exitCode: job.exitCode, signal: job.signal, shell: job.shellName,
  startedAt: job.startedAt, completedAt: job.completedAt, ...activity(job),
  stdoutPath: job.logPath, stderrPath: job.errPath, ...(job.error ? { error: job.error } : {}),
  ...(job.reason ? { reason: job.reason } : {}),
  ...(job.artifact && {artifact:job.artifact}),
  ...(job.sandboxNotice ? { sandboxNotice: job.sandboxNotice } : {}),
  ...(job.sandboxFailure ? { sandboxFailure: job.sandboxFailure } : {}) });

export async function createJobManager({ shellPath, cwd = process.cwd(), host, hostScript, nativeHost, commandHostEndpoint, commandHostAuth, commandLogProfile, onCleanup, onBackgroundChange, waitForSandbox,
  getBashConfig = piShell.getShellConfig, onDirectoryCleanupFailed } = {}) {
  const { BackgroundRegistry } = await loadPrimitives();
  const registry = new BackgroundRegistry();
  const inputHistory = new Map();
  const directory = await mkdtemp(join(tmpdir(), "umeko-background-jobs-"));
  let disposed = false, disposal;
  function owned(id) {
    const job = registry.jobs.get(id);
    if (!job) throw new Error("Unknown background job in this session");
    return job;
  }
  function publishBackground(job) {
    onBackgroundChange?.({ ...snapshot(job), toolStop:!!job.toolStop, stopping: job.status === "running" && !!job.stopping });
  }
  function detach(id) {
    const job = owned(id);
    if (!job.background) {
      job.background = true;
      publishBackground(job);
    }
  }
  async function start({ command, cwd: workingDirectory = cwd, workspace = cwd, env, shellPath: sessionShellPath = shellPath,
    shellName = "bash", shellConfig, timeoutMs, silentTimeoutMs = defaultSilentMs, signal, toolCallId, owner, outputEncoding, expectedOutput, stdinOpen = false, background = false } = {}) {
    if (disposed) throw new Error("Background job manager is closed");
    if (signal?.aborted) throw new Error("aborted");
    if (typeof command !== "string" || !command.trim()) throw new Error("A command is required");
    // Pi passes the display name "PowerShell"; policy and command guards use the tool id.
    shellName = shellName.toLowerCase();
    assertProcessCommandAllowed(command, shellName);
    if (outputEncoding !== undefined && outputEncoding !== "utf8" &&
        (outputEncoding !== "gbk" || process.platform !== "win32" || shellName !== "powershell")) {
      throw new Error("GBK output encoding is only supported for local Windows PowerShell commands");
    }
    const { shell, args, commandTransport = "argv" } = shellConfig ||
      (shellName === "powershell" ? piShell.getPowerShellConfig() : await getBashConfig(sessionShellPath, signal));
    if (commandTransport === "stdin") throw new Error("Command sessions require a shell that accepts the command as an argument");
    // Pi 1.8's Git Bash runner reads the command from its environment to avoid
    // Windows argument truncation. Keep the runner inside the managed job.
    if (commandTransport === "env" && piShell.SHELL_COMMAND_ENV_VAR) {
      env = { ...(env ?? process.env), [piShell.SHELL_COMMAND_ENV_VAR]: command };
    } else if (commandTransport !== "argv") {
      throw new Error("Unsupported Pi shell command transport");
    }
    const id = randomUUID(), logPath = join(directory, `${id}.stdout.log`), errPath = join(directory, `${id}.stderr.log`);
    const { policy, notice } = await waitForSandbox?.(signal, { report: true, file: shell }) || {};
    if (disposed || signal?.aborted) throw new Error("aborted");
    if (shellName === "powershell" && !windowsPowerShellEnabled(policy)) throw new Error(POWERSHELL_DISABLED);
    const wrap = (file, argv) => sandboxCommand({ file, args: argv, cwd: workingDirectory, env, workspace, policy, stdinOpen });
    const usesPowerShellScript = commandTransport === "argv" && process.platform === "win32" && shellName.toLowerCase() === "powershell" &&
      args.at(-1)?.toLowerCase() === "-command";
    const launch = usesPowerShellScript
      ? preparePowerShellScript(shell, args, command, { wrap, directory: policy?.enabled ? policy.temp : directory })
      : wrap(shell, commandTransport === "argv" ? [...args, command] : args);
    outputEncoding ??= process.platform === "win32" ? "auto" : "utf8";
    // Direct spawn opens both logs before argument validation or the async
    // error event. A failed start returns no ID with which to retrieve them.
    const discardLogs = () => Promise.allSettled([logPath, errPath].map(path => rm(path, { force: true })));
    let child, inspectOutput;
    try {
      inspectOutput = launch.level === "off" && await observeOutput(command, workingDirectory, expectedOutput);
      if (disposed || signal?.aborted) throw new Error("aborted");
      child = launchCommand({ host, hostScript, nativeHost, commandHostEndpoint, commandHostAuth,
        commandLogProfile, file: launch.file, fileArgs: launch.args, cwd: workingDirectory,
        logPath, errPath, logId: id, env: launch.env, stdinOpen });
    } catch (error) {
      await discardLogs();
      launch.cleanup?.();
      throw error;
    }
    const job = { id, command, cwd: workingDirectory, child, shellName, logPath, errPath, toolCallId, owner, outputEncoding, stdinOpen,
      status: "running", exitCode: null, signal: null, startedAt: Date.now(), outputBytes: 0,
      silentTimeoutMs: Math.max(0, Math.min(silentTimeoutMs, 86_400_000)),
      sandboxNotice: [notice, launch.notice].filter(Boolean).join("\n") };
    registry.jobs.set(id, job);
    registry.totalStarted++;
    let killTimer;
    const abort = () => void kill(id, "aborted").catch(() => {});
    if (timeoutMs !== undefined) {
      job.timeoutDeadlineAt = Date.now() + timeoutMs;
      killTimer = setTimeout(() => void kill(id, "timeout").catch(() => {}), timeoutMs);
    }
    const ready = child.ready.then(info => {
      if (info) Object.assign(job, info, { managedLogs: !!info.logPath });
    });
    job.donePromise = child.exit.then(async result => {
      clearTimeout(killTimer);
      await ready;
      job.exitCode = result.code; job.signal = result.signal ?? null; job.error = result.error;
      job.cleanup = { cleanup: result.cleanup, remaining: result.remaining };
      try { launch.cleanup?.(); }
      catch (error) { job.error ||= error.message; }
      if (launch.level !== "off" && result.code && !job.reason && !result.error) {
        let stderr = "";
        try {
          const handle = await open(job.errPath, "r");
          try {
            const size = (await handle.stat()).size;
            const offset = Math.max(0, size - 8192);
            const tail = Buffer.alloc(size - offset);
            const { bytesRead } = await handle.read(tail, 0, tail.length, offset);
            stderr = decodeOutput(tail.subarray(0, bytesRead), job.outputEncoding);
          } finally { await handle.close(); }
        } catch { /* The exit result is still available if the log is gone. */ }
        job.sandboxFailure = sandboxFailure(launch.level, launch.allowNetwork, stderr);
      }
      if (inspectOutput) job.artifact = await inspectOutput();
      job.status = result.cleanup !== "done" ? "failed" : job.reason ? "killed" : result.code === 0 ? "completed" : "failed";
      job.completedAt = Date.now();
      clearTimeout(job.outputTimer);
      onCleanup?.(job);
      if (job.background) publishBackground(job);
      return snapshot(job);
    });
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) abort();
    await ready.finally(() => signal?.removeEventListener("abort", abort));
    if (!job.pid) {
      await job.donePromise;
      registry.jobs.delete(id);
      await discardLogs();
      throw new Error(signal?.aborted ? "aborted" : job.error || "Failed to spawn command");
    }
    if (signal?.aborted) throw new Error("aborted");
    if (job.status === "running") trackOutput(job);
    if (background) detach(id);
    return snapshot(job);
  }
  function status(id) { return snapshot(owned(id)); }
  async function read(id, { stdoutOffset = 0, stderrOffset = 0, maxBytes = 65536 } = {}, follow = false) {
    const job = owned(id);
    const finished = job.status !== "running";
    if (![stdoutOffset, stderrOffset].every(value => Number.isSafeInteger(value) && value >= 0)) throw new Error("Output offsets must be non-negative byte offsets");
    if (!Number.isSafeInteger(maxBytes) || maxBytes < 1 || maxBytes > 1048576) throw new Error("maxBytes must be between 1 and 1048576");
    async function chunk(path, offset) {
      const handle = await open(path, "r");
      try {
        const size = (await handle.stat()).size;
        if (offset > size) throw new Error("Output offset is beyond this job's log");
        const requested = offset;
        const gap = follow && size - offset > maxBytes;
        // A monitor may jump into a cluster. Retain left context when
        // there is no nearby newline to start the visible tail.
        const before = gap ? Math.min(maxBytes, size - maxBytes) : 0;
        if (gap) offset = size - maxBytes - before;
        // Look past the boundary for combining marks, joiners and flags.
        // Even a one-byte request must advance over the first cluster.
        let buffer = Buffer.alloc(Math.min(before + maxBytes + 64, size - offset));
        let { bytesRead } = await handle.read(buffer, 0, buffer.length, offset);
        if (gap) {
          // Prefer a line boundary when entering the middle of a log, including
          // for legacy encodings where a byte position can split a character.
          const newline = buffer.subarray(before, Math.min(bytesRead, before + 1024)).indexOf(10);
          if (newline >= 0) {
            const skip = before + newline + 1;
            offset += skip;
            bytesRead -= skip;
            buffer = buffer.subarray(skip);
          } else {
            let skip = before;
            let start = 0;
            while ((buffer[start] & 0xc0) === 0x80) start++;
            const complete = utf8PageSize(buffer, bytesRead, bytesRead, finished);
            const context = buffer.subarray(start, complete);
            if (job.outputEncoding !== "gbk" && isUtf8(context)) {
              const decoded = context.toString("utf8");
              const tail = clipBytes(decoded, maxBytes - (bytesRead - complete), true);
              // No boundary fits in the visible window. Don't skip a live
              // cluster that may grow again before the next monitor call.
              if (!tail && !finished && decoded) {
                const last = segments.segment(decoded).containing(decoded.length - 1);
                if (extending(last.segment) || complete < bytesRead) {
                  const boundary = last.index ? offset + complete - Buffer.byteLength(last.segment) : requested;
                  return { text: "", offset: Math.max(requested, boundary), hasMore: true, gap };
                }
              }
              skip = complete - Buffer.byteLength(tail);
            }
            offset += skip;
            bytesRead -= skip;
            buffer = buffer.subarray(skip);
          }
        }
        const limit = Math.min(bytesRead, maxBytes);
        const page = (text, count) => ({ text, offset: offset + count, hasMore: offset + count < size, gap });
        if (job.outputEncoding === "gbk") {
          const count = gbkPageSize(buffer, limit, bytesRead, finished);
          return page(decodeOutput(buffer.subarray(0, count), "gbk"), count);
        }
        const count = utf8PageSize(buffer, limit, bytesRead, finished);
        const utf8 = buffer.subarray(0, count);
        if (job.outputEncoding === "auto" && !isUtf8(utf8)) {
          const legacyCount = gbkPageSize(buffer, limit, bytesRead, finished);
          const legacy = tryGbk(buffer.subarray(0, legacyCount));
          if (legacy !== undefined) return page(legacy, legacyCount);
        }
        if (count && (!finished || count < bytesRead) && isUtf8(utf8)) {
          const decodeWindow = () => new TextDecoder("utf-8", { ignoreBOM: true })
            .decode(buffer.subarray(0, bytesRead), { stream: !finished || offset + bytesRead < size });
          const text = decodeWindow();
          let prefix = clipText(text, utf8.toString("utf8").length);
          if (!finished && prefix && prefix === text) {
            const last = segments.segment(text).containing(text.length - 1);
            if (extending(last.segment) || Buffer.byteLength(text) < bytesRead)
              prefix = text.slice(0, last.index);
            if (!prefix && offset + bytesRead >= size) return page("", 0);
          }
          if (prefix) return page(prefix, Buffer.byteLength(prefix));
          // One cluster may exceed a tiny page request. Read through its end
          // before advancing the cursor, up to the existing maximum page size.
          for (;;) {
            // A code point split by the lookahead is not a replacement
            // character. It might still extend the first grapheme.
            const atEnd = offset + bytesRead >= size;
            const window = decodeWindow();
            const first = segments.segment(window).containing(0).segment;
            const length = Buffer.byteLength(first);
            if (length > 1048576) throw new Error("Output grapheme exceeds maximum page size");
            if (first.length < window.length || (atEnd && finished)) return page(first, length);
            if (atEnd) return page("", 0);
            const next = Math.min(size - offset, bytesRead * 2, 1048576 + 4);
            if (next <= bytesRead) throw new Error("Output grapheme exceeds maximum page size");
            buffer = Buffer.alloc(next);
            ({ bytesRead } = await handle.read(buffer, 0, next, offset));
            if (!bytesRead) return page("", 0);
          }
        }
        return page(utf8.toString("utf8"), count);
      } finally { await handle.close(); }
    }
    try {
      const [stdout, stderr] = await Promise.all([chunk(job.logPath, stdoutOffset), chunk(job.errPath, stderrOffset)]);
      return { ...snapshot(job), stdout: stdout.text, stderr: stderr.text,
        stdoutOffset: stdout.offset, stderrOffset: stderr.offset, hasMore: stdout.hasMore || stderr.hasMore,
        ...(follow ? { stdoutGap: stdout.gap, stderrGap: stderr.gap } : {}) };
    } catch (error) {
      if (finished && job.managedLogs && error.code === "ENOENT") {
        throw Object.assign(new Error("Background job output has expired or was removed. The chat receipt may still contain a preview."),
          { code: expiredLogs });
      }
      throw error;
    }
  }
  async function monitor(id, { stdoutOffset, stderrOffset, stdinRevision, initial }) {
    const job = owned(id);
    if (!job.background) throw new Error("Unknown background job in this session");
    const status = job.status;
    const { stdout, stderr, stdoutOffset: out, stderrOffset: err, stdoutGap, stderrGap, hasMore } =
      await read(id, { stdoutOffset, stderrOffset, maxBytes: monitorBytesPerStream }, true);
    const revision = job.stdinRevision ?? 0;
    return { status, exitCode: job.exitCode, hasMore, stdout, stderr, stdoutOffset: out, stderrOffset: err, stdoutGap, stderrGap,
      ...(initial === true ? { command: clipText(job.command, 65536), commandTruncated: job.command.length > 65536 } : {}),
      ...(revision !== stdinRevision ? { stdin: inputHistory.get(id) ?? "", stdinRevision: revision,
        stdinTruncated: job.stdinTruncated === true || (revision > 0 && !inputHistory.has(id)) } : {}) };
  }
  async function wait(id, { timeoutMs = 10000, signal } = {}, mode = "background") {
    const job = owned(id);
    if (timeoutMs !== Infinity && (!Number.isSafeInteger(timeoutMs) || timeoutMs < 0 || timeoutMs > 60000))
      throw new Error("timeoutMs must be between 0 and 60000");
    if (job.status !== "running") return { ...snapshot(job), timedOut: false };
    // Count startup against the hard deadline. Treat a few milliseconds of
    // timer jitter as a tie so cleanup wins over a near-simultaneous yield.
    const hard = job.timeoutDeadlineAt ?? Infinity;
    const deadline = Date.now() + timeoutMs;
    const cleanup = mode === "cleanup";
    const yieldAt = mode === "foreground" && hard <= deadline + 5 ? Infinity : deadline;
    let timer, abort;
    try {
      const result = await Promise.race([job.donePromise, new Promise((resolve, reject) => {
        function schedule() {
          const now = Date.now();
          const stopping = job.stopping || now >= hard;
          if (mode === "foreground" && stopping) return;
          // Only new bytes re-arm an early wake. While already warned, check
          // again one interval later, before any new quiet period can expire.
          const warned = job.lastSilentWarnedBytes === job.outputBytes;
          const silentAt = !stopping && !cleanup && mode !== "exit" && job.silentTimeoutMs
            ? (warned ? now : job.lastOutputAt ?? job.startedAt) + job.silentTimeoutMs
            : Infinity;
          if (now >= silentAt) {
            const state = snapshot(job); // Recheck both log sizes at the deadline.
            if (state.warning) {
              job.lastSilentWarnedBytes = job.outputBytes;
              return resolve(state);
            }
            if (job.status !== "running") return;
            return schedule();
          }
          if (now >= yieldAt) return resolve(null);
          const next = Math.min(yieldAt, silentAt);
          if (Number.isFinite(next) && (mode !== "foreground" || next < hard))
            timer = setTimeout(schedule, next - now);
        }
        schedule();
        abort = () => reject(new Error("aborted"));
        signal?.addEventListener("abort", abort, { once: true });
        if (signal?.aborted) abort();
      })]);
      const state = result || snapshot(job);
      if (!result && state.warning) job.lastSilentWarnedBytes = job.outputBytes;
      return { ...state, timedOut: result === null };
    } finally { clearTimeout(timer); signal?.removeEventListener("abort", abort); }
  }
  async function kill(id, reason = "stopped", toolStop = false) {
    const job = owned(id);
    if (job.status !== "running") return snapshot(job);
    if (job.killPromise) return job.killPromise;
    job.toolStop = toolStop;
    job.stopping = true;
    job.killPromise = (async () => {
      job.reason = reason;
      try {
        await job.child.terminate();
        const result = await wait(id, { timeoutMs: 10000 }, "cleanup");
        if (result.timedOut) throw new Error("Background process did not exit after stop");
        if (job.cleanup.cleanup !== "done") throw new Error(`Command tree cleanup ${job.cleanup.cleanup}`);
        return snapshot(job);
      } catch (error) { if (job.status === "running") job.reason = undefined; throw error; }
    })();
    if (job.background) publishBackground(job);
    try { return await job.killPromise; }
    finally {
      job.toolStop = false;
      job.killPromise = undefined;
      job.stopping = false;
      if (job.background && job.status === "running") publishBackground(job);
    }
  }
  async function stopBackground(id) {
    if (!owned(id).background) throw new Error("This command is still running in the foreground");
    return kill(id);
  }
  async function write(id, input) {
    const job = owned(id);
    if (!job.stdinOpen) throw new Error("Standard input is closed for this command. Use background_job start for interactive input.");
    if (job.status !== "running") throw new Error("Standard input is closed for this command.");
    if (typeof input !== "string" || !input || Buffer.byteLength(input) > 16_384) {
      throw new Error("Input must be between 1 and 16384 UTF-8 bytes");
    }
    assertProcessCommandAllowed(input, job.shellName);
    await job.child.write(input);
    const previous = inputHistory.get(id);
    const received = (previous ?? "") + input;
    inputHistory.delete(id);
    inputHistory.set(id, clipText(received, monitorInputLimit, true));
    if (inputHistory.size > monitorInputJobs) inputHistory.delete(inputHistory.keys().next().value);
    job.stdinTruncated ||= received.length > monitorInputLimit || (job.stdinRevision > 0 && previous === undefined);
    job.stdinRevision = (job.stdinRevision ?? 0) + 1;
    return snapshot(job);
  }
  async function stopRunning(reason, { includeBackground = true } = {}) {
    const running = [...registry.jobs.values()].filter(
      job => job.status === "running" && (includeBackground || !job.background)
    );
    return Promise.all(running.map(async job => {
      try { await kill(job.id, reason); } catch { /* stop reports the outcome below */ }
      return job.cleanup || { cleanup: "failed", remaining: job.pid ? [job.pid] : null };
    }));
  }
  function dispose({ removeDirectory = false } = {}) {
    if (disposal) return disposal;
    disposed = true;
    disposal = (async () => {
      const results = await stopRunning("session closed");
      // A host can report failed cleanup on natural exit before disposal starts.
      if (results.some(result => result.cleanup !== "done") ||
          [...registry.jobs.values()].some(job => job.cleanup && job.cleanup.cleanup !== "done")) {
        throw new Error("Could not stop all background jobs");
      }
      if (removeDirectory) {
        try { await rm(directory, { recursive: true, force: true, maxRetries: 3 }); }
        catch (error) {
          onDirectoryCleanupFailed?.(directory);
          throw error;
        }
      } else await rmdir(directory).catch(() => {});
    })();
    return disposal;
  }
  function pendingStop(id) {
    const job = owned(id);
    if (job.stopping || Date.now() >= job.timeoutDeadlineAt) return job.donePromise;
  }
  return { start, status, read, monitor, wait, pendingStop, detach, kill, stopBackground, write, stopRunning,
    list: () => [...registry.jobs.values()].map(snapshot), dispose, directory };
}

const parameters = { type: "object", properties: {
  action: { type: "string", description: "Operation on a command in this session", enum: ["start", "status", "read", "write", "wait", "kill", "list"] },
  command: { type: "string", description: "Shell command for start" },
  expectedOutput: { type:"string", maxLength:512, description:"Optional output filename in cwd for start. On local unsandboxed exit or kill, check artifact.state. A running wait timeout is not a process exit." },
  shell: { type: "string", enum: ["bash", "powershell"], description: "Shell for start (default: bash)" },
  output_encoding: { type: "string", enum: ["utf8", "gbk"], description: "Windows PowerShell start only: force UTF-8 or GBK; omit to detect the encoding" },
  input: { type: "string", description: "Text to send to standard input; include a newline to submit a line" },
  cwd: { type: "string", description: "Working directory for start" },
  id: { type: "string", description: "Job ID returned by start; only jobs in this session are accessible" },
  stdoutOffset: { type: "integer", minimum: 0, description: "Byte cursor returned by the previous read" },
  stderrOffset: { type: "integer", minimum: 0, description: "Byte cursor returned by the previous read" },
  maxBytes: { type: "integer", minimum: 1, maximum: 1048576, description: "Maximum bytes per stream for a read" },
  silentTimeoutMs: { type: "integer", minimum: 0, maximum: 86400000, description: "For start, wake waits and warn after this many milliseconds without stdout or stderr (default 25000, 0 disables). Never stops the job." },
  timeoutMs: { type: "integer", minimum: 0, maximum: 60000, description: "Maximum time to wait for exit in milliseconds" },
}, required: ["action"] };

export function createBackgroundJobsExtension(options = {}) {
  const managers = new Map();
  const closing = new Map();
  const childSessions = new Set();
  const pendingDirectoryCleanup = new Set();
  const sessionId = ctx => ctx?.sessionManager?.getSessionId();
  const getManager = async id => {
    if (closing.has(id)) await closing.get(id);
    if (!managers.has(id)) managers.set(id, createJobManager({ ...options,
      onCleanup: job => options.onCleanup?.(id, job),
      onBackgroundChange: job => options.onBackgroundChange?.(id, job),
      onDirectoryCleanupFailed: directory => pendingDirectoryCleanup.add(directory),
    }));
    return managers.get(id);
  };
  function dispose(id, { removeDirectory = childSessions.has(id) } = {}) {
    if (closing.has(id)) return closing.get(id);
    const current = managers.get(id);
    if (!current) return;
    const release = current.then(manager => manager.dispose({ removeDirectory })).finally(() => {
      managers.delete(id);
      closing.delete(id);
    });
    closing.set(id, release);
    return release;
  }
  function disposeChild(id) {
    if (childSessions.delete(id)) return dispose(id, { removeDirectory: true });
  }
  async function stop(id, options) {
    const current = managers.get(id);
    return current ? (await current).stopRunning("aborted", options) : [];
  }
  async function disposeAll() {
    const results = await Promise.allSettled([...managers.keys()].map(id => dispose(id)));
    const directories = [...pendingDirectoryCleanup];
    pendingDirectoryCleanup.clear();
    const retries = await Promise.allSettled(directories.map(directory => rm(directory, { recursive: true, force: true })));
    return results.concat(retries);
  }
  async function foreground({ signal, timeout, yieldMs, onData, owner, sessionId: id, waitForExit = false, ...request }) {
    const jobs = await getManager(id);
    const job = await jobs.start({ ...request, signal, owner });
    let cancelled;
    const abort = () => { cancelled ||= jobs.kill(job.id, "aborted").catch(() => {}); };
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) abort();
    try {
      const delay = Number.isFinite(yieldMs) ? Math.max(0, Math.min(60_000, Math.trunc(yieldMs))) : DEFAULT_YIELD_MS;
      const state = await jobs.wait(job.id, { timeoutMs: waitForExit ? Infinity : delay, signal },
        waitForExit ? "exit" : "foreground");
      let chunk = await jobs.read(job.id, { maxBytes: modelBytesPerStream });
      // A stop may have started while reading the log files.
      const stopping = chunk.status === "running" && jobs.pendingStop(job.id);
      if (stopping) {
        await stopping;
        chunk = await jobs.read(job.id, { maxBytes: modelBytesPerStream });
      }
      if (signal?.aborted || chunk.reason === "aborted") throw new Error("aborted");
      if (chunk.status !== "running" && chunk.reason === "timeout") throw new Error(`timeout:${timeout}`);
      if (chunk.error) throw new Error(chunk.error);
      const details = [chunk.sandboxNotice, chunk.sandboxFailure].filter(Boolean);
      if ((state.timedOut || state.warning) && chunk.status === "running") {
        if (chunk.stdout) onData(Buffer.from(chunk.stdout));
        if (chunk.stderr) onData(Buffer.from(`${chunk.stdout ? "\n" : ""}${chunk.stderr}`));
        if (chunk.warning) details.push(chunk.warning);
        if (details.length) onData(Buffer.from(`\n${details.join("\n")}\n`));
        jobs.detach(job.id);
        return { exitCode: null, commandSession: {
          ...(chunk.warning && { warning: chunk.warning, silentMs: chunk.silentMs, lastOutputAt: chunk.lastOutputAt }),
          id: job.id, status: "running", stdoutOffset: chunk.stdoutOffset, stderrOffset: chunk.stderrOffset,
          stdoutPath: job.stdoutPath, stderrPath: job.stderrPath, hasMore: chunk.hasMore,
        } };
      }
      const stdout = outputWindow(), stderr = outputWindow();
      for (;;) {
        stdout.append(chunk.stdout);
        stderr.append(chunk.stderr);
        if (!chunk.hasMore) break;
        signal?.throwIfAborted();
        chunk = await jobs.read(job.id, { stdoutOffset: chunk.stdoutOffset, stderrOffset: chunk.stderrOffset, maxBytes: 65_536 });
      }
      const preview = formatCommandOutput(stdout.value, stderr.value, details, job, chunk.stdoutOffset + chunk.stderrOffset);
      if (preview.text) onData(Buffer.from(preview.text));
      return { exitCode: chunk.exitCode ?? 1,
        ...(preview.truncated ? { outputPreview: { fullOutputPath: preview.outputPath } } : {}) };
    } finally {
      signal?.removeEventListener("abort", abort);
      if (cancelled) await cancelled;
    }
  }
  function extension(pi, child = false) {
    pi.on("tool_call", event => {
      // Pi's native command tools share input.command, including calls made
      // through codemode. Other built-ins are file tools, not shell executors.
      if (!["bash", "powershell"].includes(event.toolName) && !(event.toolName === "background_job" && event.input?.action === "start")) return;
      const name = event.toolName === "powershell" || event.input?.shell === "powershell" ? "powershell" : "bash";
      const reason = blockedProcessCommand(event.input?.command, name);
      if (reason) return { block: true, reason };
    });
    const close = (_event, ctx) => child ? disposeChild(sessionId(ctx)) : dispose(sessionId(ctx));
    if (child) pi.on("session_start", (_event, ctx) => childSessions.add(sessionId(ctx)));
    pi.on("session_before_switch", close);
    pi.on("session_shutdown", close);
    pi.registerTool({ name: "background_job", label: "Background job",
      promptSnippet: "Start, inspect and control shell jobs in this session.",
      promptGuidelines: ["Reuse the job ID and byte cursors for new output. Avoid polling while other work can proceed."],
      description: "Manage shell commands in this conversation. Start returns as soon as the command launches. The main desktop session receives a message when a background command ends, so continue other work instead of polling or waiting unless the result is needed immediately. Use the ID returned by bash, PowerShell, or start to read output with byte cursors, write to stdin, wait for exit, or kill the command tree.",
      parameters,
      async execute(toolCallId, input, signal, _onUpdate, ctx) {
        try {
          if (input.action === "start" && options.canStart && !(await options.canStart())) throw new Error("Checkpoint restoration is active in this workspace");
          if (options.authorizeLocal && ["start","write"].includes(input.action))
            input = await options.authorizeLocal(input, signal, ctx);
          const jobs = await getManager(sessionId(ctx));
          let result;
          if (input.action === "start") {
            const shellPath = options.getShellPath?.(ctx) || options.shellPath;
            const shellName = input.shell === "powershell" ? "powershell" : "bash";
            const env = await options.getEnvironment?.(ctx, shellPath, shellName);
            const workspace = ctx?.cwd || options.cwd || process.cwd();
            result = await jobs.start({ command: input.command, env, shellPath, shellName, signal, toolCallId,
              silentTimeoutMs: input.silentTimeoutMs, expectedOutput: input.expectedOutput, outputEncoding: input.output_encoding, stdinOpen: true, background: true,
              workspace, cwd: resolve(workspace, input.cwd || ".") });
          }
          else if (input.action === "list") result = jobs.list();
          else if (input.action === "status") result = jobs.status(input.id);
          else if (input.action === "read") result = await jobs.read(input.id, { ...input, maxBytes: Math.min(input.maxBytes ?? modelBytesPerStream, modelBytesPerStream) });
          else if (input.action === "write") result = await jobs.write(input.id, input.input);
          else if (input.action === "wait") result = await jobs.wait(input.id, { ...input, signal });
          else if (input.action === "kill") result = await jobs.kill(input.id, "stopped", true);
          else throw new Error("Unknown background job action");
          return { content: [{ type: "text", text: JSON.stringify(result) }], details: result };
        } catch (error) {
          return { content: [{ type: "text", text: error.message }], isError: true,
            ...(error.code === expiredLogs ? { details: { code: expiredLogs } } : {}) };
        }
      },
    });
  }
  return {
    extension, childExtension: pi => extension(pi, true), dispose, disposeChild, foreground, stop, disposeAll,
    getManager(id) {
      // Callers inspecting a standalone extension can omit the ID when it has
      // one manager. Tool execution itself always uses its own context.
      return arguments.length === 0 && managers.size === 1 ? managers.values().next().value : getManager(id);
    },
  };
}

export function backgroundJobsExtension(pi) { return createBackgroundJobsExtension().extension(pi); }
export default backgroundJobsExtension;
