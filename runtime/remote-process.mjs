import { randomUUID } from "node:crypto";
import { nativePathFromUri, remotePathToUri, resolveRemoteWorkspacePath } from "./remote-paths.mjs";

const loginEnvironments = new WeakMap();
const shellLocalVariables = /^(?:PWD|OLDPWD|SHLVL|_|BASH_ENV|ENV|BASH_FUNC_.*|UMEKO_REMOTE_HTTP_PROXY|UMEKO_LOGIN_FUNCTIONS_\d+)$/;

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
  const captureFunctions = shell.endsWith("/bash")
    ? "{ builtin declare -f; command printf 'builtin '; builtin shopt -p extglob || :; }"
    : shell.endsWith("/zsh") ? "builtin functions" : ":";
  const capture = [
    emit("environment") + " && command -p env -0 || exit",
    emit("functions") + " && " + captureFunctions + " || exit",
    emit("end"),
  ].join("\n");
  const result = await runRemoteProcess(connection, "linux", {
    argv: ["/usr/bin/timeout", "--signal=KILL", "10s", shell, "-i", "-l", "-c", capture],
    cwd: nativePathFromUri(info.userHomeDir || info.cwd, "linux"),
    timeoutMs: 10_000,
    drain: true,
  });
  const start = marker("environment"), middle = marker("functions"), end = marker("end");
  const first = result.stdout.indexOf(start);
  const second = result.stdout.indexOf(middle, first + start.length);
  const last = result.stdout.indexOf(end, second + middle.length);
  if (first < 0 || second < 0 || last < 0 || result.truncated || result.timedOut) return null;
  const env = Object.create(null);
  for (const entry of result.stdout.slice(first + start.length, second).split("\0")) {
    const equal = entry.indexOf("=");
    if (equal <= 0) continue;
    const name = entry.slice(0, equal);
    if (!shellLocalVariables.test(name)) env[name] = entry.slice(equal + 1);
  }
  const functions = result.stdout.slice(second + middle.length, last);
  return { env, functions };
}

export async function remoteLoginEnvironment(connection, info, signal) {
  const shell = remoteLoginShell(info);
  if (!shell) return null;
  signal?.throwIfAborted();
  let saved = loginEnvironments.get(connection);
  if (!saved || saved.generation !== connection.sessionGeneration) {
    saved = {
      generation: connection.sessionGeneration,
      promise: captureLogin(connection, info, shell).catch(() => null),
    };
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
  // Completion functions can contain extended glob patterns. Enable the parser
  // for their definitions; the final shopt line restores the captured setting.
  return setup + (bash ? "builtin shopt -s extglob\n" : "") + 'eval "unset ' + names.join(" ") + '\n' +
    names.map(name => "$" + "{" + name + "}").join("") + '" >/dev/null 2>&1\n';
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
  drain = false,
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
    envPolicy: { inherit: "all", ignoreDefaultExcludes: false, exclude: [], set: cleanEnv, includeOnly: [] },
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
  let exited = false;
  let exitCode = null;
  let failure = null;
  let timedOut = false;
  let aborted = false;
  const deadline = timeoutMs && timeoutMs > 0 ? Date.now() + timeoutMs : null;

  const terminate = () => connection.rpc("process/terminate", { processId }, { retry: false }).catch(() => {});
  const onAbort = () => { aborted = true; void terminate(); };
  signal?.addEventListener("abort", onAbort, { once: true });

  try {
    while (!exited) {
      if (signal?.aborted) {
        aborted = true;
        await terminate();
        break;
      }
      const remaining = deadline !== null ? deadline - Date.now() : 500;
      if (deadline !== null && remaining <= 0) {
        timedOut = true;
        await terminate();
        break;
      }
      const waitMs = Math.max(20, Math.min(500, remaining));
      const page = await connection.rpc("process/read", {
        processId,
        afterSeq,
        maxBytes: 65536,
        waitMs,
      }, { signal });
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
      if (drain ? page.closed && !page.chunks?.length : page.exited || page.closed) {
        exited = true;
        exitCode = page.exitCode ?? (failure ? 1 : 0);
      }
    }
  } finally {
    signal?.removeEventListener("abort", onAbort);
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
