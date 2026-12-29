import { randomUUID } from "node:crypto";
import { nativePathFromUri, remotePathToUri, resolveRemoteWorkspacePath } from "./remote-paths.mjs";

const loginEnvironments = new WeakMap();
const shellLocalVariables = /^(?:PWD|OLDPWD|SHLVL|_|BASH_ENV|ENV|BASH_FUNC_.*|UMEKO_REMOTE_HTTP_PROXY|UMEKO_LOGIN_FUNCTIONS_\d+)$/;
const loginCaptureTimeoutMs = 10_000;
const outputDrainTimeoutMs = 10_000;
const outputReadWaitMs = 500;
const loginFunctionLimitBytes = 256 * 1024;
const linuxMinArgumentBytes = 128 * 1024;
const argumentReserveBytes = 32 * 1024;

export function remoteLoginShell(info) {
  const reported = typeof info.shell === "string" ? info.shell : info.shell?.path;
  if (!reported) return null;
  const shell = nativePathFromUri(reported, "linux");
  return /^\/.*\/(?:bash|zsh|sh)$/.test(shell) ? shell : null;
}

async function captureLogin(connection, info, shell) {
  const boundary = randomUUID();
  const marker = label => "\0" + boundary + "-" + label + "\0";
  const emit = label => "command printf '\\0%s\\0' '" + boundary + "-" + label + "'";
  const bash = shell.endsWith("/bash");
  const functionsCommand = bash ? "builtin declare -f" : shell.endsWith("/zsh") ? "builtin functions" : ":";
  const capture = [
    emit("environment") + " && command -p env -0 || exit",
    emit("functions"),
    `command -p getconf ARG_MAX 2>/dev/null || command printf '%s\\n' ${linuxMinArgumentBytes}`,
    ...(bash ? ["builtin shopt -p extglob || :"] : []),
    `${functionsCommand} | command -p head -c ${loginFunctionLimitBytes + 1} || :`,
    emit("end"),
  ].join("\n");
  const result = await runRemoteProcess(connection, "linux", {
    argv: [shell, "-i", "-l", "-c", capture],
    cwd: nativePathFromUri(info.userHomeDir || info.cwd, "linux"),
    timeoutMs: loginCaptureTimeoutMs,
    retryRead: false,
  });
  const start = marker("environment"), middle = marker("functions"), end = marker("end");
  const first = result.stdout.indexOf(start);
  const second = result.stdout.indexOf(middle, first + start.length);
  const last = result.stdout.indexOf(end, second + middle.length);
  if (first < 0 || second < 0 || last < 0 || result.truncated || result.timedOut) return null;
  const exported = result.stdout.slice(first + start.length, second);
  const env = Object.create(null);
  for (const entry of exported.split("\0")) {
    const equal = entry.indexOf("=");
    if (equal <= 0) continue;
    const name = entry.slice(0, equal);
    if (!shellLocalVariables.test(name)) env[name] = entry.slice(equal + 1);
  }
  let functions = result.stdout.slice(second + middle.length, last);
  const newline = functions.indexOf("\n");
  const argMax = Number(functions.slice(0, newline)) || linuxMinArgumentBytes;
  functions = functions.slice(newline + 1);
  const extglob = bash && functions.startsWith("shopt -s extglob\n");
  if (bash) functions = functions.replace(/^shopt -[su] extglob\n/, "");
  const environmentBudget = argMax - Buffer.byteLength(exported) - argumentReserveBytes;
  if (Buffer.byteLength(functions) > Math.min(loginFunctionLimitBytes, environmentBudget)) functions = "";
  return { env, functions, extglob };
}

export async function remoteLoginEnvironment(connection, info, signal) {
  const shell = remoteLoginShell(info);
  if (!shell) return null;
  signal?.throwIfAborted();
  let saved = loginEnvironments.get(connection);
  if (!saved || saved.generation !== connection.sessionGeneration) {
    const entry = { generation: connection.sessionGeneration };
    entry.promise = captureLogin(connection, info, shell).catch(() => {
      if (loginEnvironments.get(connection) === entry) loginEnvironments.delete(connection);
      return null;
    });
    saved = entry;
    loginEnvironments.set(connection, saved);
  }
  if (!signal) return saved.promise;
  let onAbort;
  try {
    const cancelled = new Promise((_, reject) => {
      onAbort = () => reject(signal.reason);
      signal.addEventListener("abort", onAbort, { once: true });
    });
    return await Promise.race([saved.promise, cancelled]);
  } finally {
    signal.removeEventListener("abort", onAbort);
  }
}

export function cleanShellFlag(shell, command = false) {
  const flag = shell.endsWith("/bash") ? "-p" : shell.endsWith("/zsh") ? "-f" : "";
  return command ? flag + (flag ? "c" : "-c") : flag;
}

export function restoreShellFunctions(shell, login, env) {
  const bash = shell.endsWith("/bash");
  const setup = bash ? "set +o privileged\n" : "";
  if (!login?.functions) return setup;
  const values = Array.from(login.functions);
  const names = [];
  // Keep each environment value below the per-string Linux argv limit.
  for (let offset = 0; offset < values.length; offset += 15_000) {
    const name = "UMEKO_LOGIN_FUNCTIONS_" + names.length;
    names.push(name);
    env[name] = values.slice(offset, offset + 15_000).join("");
  }
  const applyFunctions = 'eval "unset ' + names.join(" ") + '\n' +
    names.map(name => "$" + "{" + name + "}").join("") + '" >/dev/null 2>&1 || :\n';
  if (shell.endsWith("/zsh")) {
    // Zsh's default aliases (such as run-help) can collide with names that the
    // login files turned into functions. Disable expansion only while parsing.
    return "() {\n  builtin setopt localoptions noaliases\n  " + applyFunctions + "}\n";
  }
  // Completion functions can contain extended glob patterns. Enable the parser
  // for their definitions, then restore the setting even if eval fails.
  return setup + (bash ? "builtin shopt -s extglob\n" : "") + applyFunctions +
    (bash && !login.extglob ? "builtin shopt -u extglob\n" : "");
}

export async function runRemoteProcess(connection, platform, {
  argv,
  cwd,
  env = {},
  timeoutMs,
  maxOutputBytes = 4 * 1024 * 1024,
  onData,
  signal,
  login,
  retryRead = true,
} = {}) {
  signal?.throwIfAborted();
  const info = typeof connection.waitForReady === "function"
    ? await connection.waitForReady(signal)
    : await connection.ready();
  const effectivePlatform = platform || (String(info.platformOs || "").toLowerCase() === "windows" ? "windows" : "linux");
  const home = nativePathFromUri(info.userHomeDir || info.cwd, effectivePlatform);
  const resolvedCwd = resolveRemoteWorkspacePath(nativePathFromUri(info.cwd || info.userHomeDir, effectivePlatform), cwd || ".", {
    platform: effectivePlatform,
    homeDir: home,
  });
  const processId = `umeko-proc-${randomUUID()}`;
  const snapshot = login && effectivePlatform === "linux" ? await remoteLoginEnvironment(connection, info, signal) : null;
  const cleanEnv = { ...snapshot?.env };
  for (const [k, v] of Object.entries(env || {})) {
    if (typeof v === "string") cleanEnv[k] = v;
  }
  let shellSetup;
  if (login === "shell" && effectivePlatform === "linux") {
    const shell = remoteLoginShell(info) ?? "/bin/sh";
    argv = [shell, cleanShellFlag(shell, true), argv[2], ...argv.slice(3)];
    shellSetup = restoreShellFunctions(shell, snapshot, cleanEnv);
  }
  await connection.rpc("process/start", {
    processId,
    argv,
    cwd: remotePathToUri(resolvedCwd, effectivePlatform),
    envPolicy: { inherit: "all", ignoreDefaultExcludes: false, exclude: [], set: {}, includeOnly: [] },
    env: cleanEnv,
    tty: false,
    pipeStdin: false,
    arg0: null,
  }, { signal, retry: false, shellSetup });

  const stdoutChunks = [];
  const stderrChunks = [];
  const combinedChunks = [];
  let totalBytes = 0;
  let truncated = false;
  let afterSeq = null;
  let closed = false;
  let drainDeadline = Infinity;
  let exitCode = null;
  let failure = null;
  let timedOut = false;
  let aborted = false;
  const deadline = timeoutMs > 0 ? Date.now() + timeoutMs : Infinity;
  const terminate = () => connection.rpc("process/terminate", { processId }, {
    retry: false, wait: false, signal: AbortSignal.timeout(outputReadWaitMs),
  }).catch(() => {});
  let terminateProcess = false;
  try {
    for (;;) {
      if (signal?.aborted) {
        aborted = true;
        terminateProcess = true;
        break;
      }
      const remaining = closed ? Infinity : Math.min(deadline, drainDeadline) - Date.now();
      if (remaining <= 0) {
        timedOut = deadline <= drainDeadline;
        if (!timedOut) truncated = true;
        terminateProcess = true;
        break;
      }
      const waitMs = Math.min(outputReadWaitMs, remaining);
      const readTimeout = Number.isFinite(remaining) ? AbortSignal.timeout(remaining) : null;
      const readSignal = signal && readTimeout ? AbortSignal.any([signal, readTimeout]) : readTimeout || signal;
      let page;
      try {
        page = await connection.rpc("process/read", { processId, afterSeq, maxBytes: 65536, waitMs },
          { signal: readSignal, retry: retryRead });
      } catch (error) {
        if (signal?.aborted || readTimeout?.aborted) continue;
        throw error;
      }
      for (const item of page.chunks || []) {
        // The executor returns the next sequence to allocate; afterSeq is
        // exclusive, so acknowledge only the last chunk actually consumed.
        afterSeq = item.seq ?? afterSeq;
        const buf = Buffer.from(item.chunk, "base64");
        if (!buf.length) continue;
        onData?.(buf, item.stream);
        if (totalBytes < maxOutputBytes) {
          const slice = buf.length + totalBytes > maxOutputBytes ? buf.subarray(0, maxOutputBytes - totalBytes) : buf;
          totalBytes += slice.length;
          if (slice.length < buf.length) truncated = true;
          if (item.stream === "stderr") stderrChunks.push(slice);
          else stdoutChunks.push(slice);
          combinedChunks.push(slice);
        } else {
          truncated = true;
        }
      }
      if (page.failure) failure = page.failure;
      if (page.exited || page.closed) {
        exitCode = page.exitCode ?? exitCode ?? (failure ? 1 : 0);
        if (drainDeadline === Infinity) drainDeadline = Date.now() + outputDrainTimeoutMs;
      }
      if (page.closed) {
        closed = true;
        if (!page.chunks?.length) break;
      }
    }
  } finally {
    if (terminateProcess) {
      if (aborted) {
        // Send terminate over the socket immediately, but never stall user Stop cleanup.
        await Promise.race([terminate(), new Promise(resolve => setTimeout(resolve, 150))]);
      } else {
        await terminate();
      }
    }
  }

  return {
    stdout: Buffer.concat(stdoutChunks).toString("utf8"),
    stderr: Buffer.concat(stderrChunks).toString("utf8"),
    combined: Buffer.concat(combinedChunks).toString("utf8"),
    stdoutBytes: Buffer.concat(stdoutChunks),
    stderrBytes: Buffer.concat(stderrChunks),
    exitCode,
    failure,
    timedOut,
    aborted,
    truncated,
  };
}
