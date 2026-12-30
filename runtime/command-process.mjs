import { spawn } from "node:child_process";
import { closeSync, existsSync, openSync } from "node:fs";
import { readFile, rename } from "node:fs/promises";
import { createConnection } from "node:net";
import { setTimeout as delay } from "node:timers/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { windowsEnvironment } from "./shell-snapshot.mjs";

const windows = process.platform === "win32";
const cleanupDeadlineMs = 1_500;
const clean = { cleanup: "done", remaining: [] };

function hostReply(line) {
  try {
    const value = JSON.parse(line);
    if (value && typeof value === "object" && !Array.isArray(value)) return value;
  } catch { /* Ignore non-protocol diagnostics. */ }
}

function launchWindowsHost({ host, hostScript, file, fileArgs, cwd, logPath, errPath, env, stdinOpen }) {
  const child = spawn(host, [...(hostScript ? [hostScript] : []), "--umeko-bash-job"], {
    cwd, env: { ...commandEnvironment(env ?? process.env), ...(!hostScript && { PYINSTALLER_RESET_ENVIRONMENT: "1" }) },
    windowsHide: true, stdio: ["pipe", "pipe", "ignore"],
  });
  const lines = createInterface({ input: child.stdout });
  const ready = Promise.withResolvers();
  const done = Promise.withResolvers();
  const writes = new Map();
  let sequence = 0, cleanupTimer, settled = false, stopping = false;

  function finish(result) {
    if (settled) return;
    settled = true;
    clearTimeout(cleanupTimer);
    child.stdin.end();
    lines.close();
    ready.resolve();
    for (const write of writes.values()) write.reject(new Error("Command input closed"));
    writes.clear();
    done.resolve(result);
  }

  child.stdin.on("error", () => {});
  child.once("error", error => finish({ code: 1, error: error.message, cleanup: "failed", remaining: null }));
  child.once("close", () => finish({ code: 1, error: "Windows command host exited", cleanup: "failed", remaining: null }));
  lines.on("line", line => {
    const result = hostReply(line);
    if (!result) return;
    if (Number.isInteger(result.pid)) ready.resolve({ pid: result.pid, ppid: result.ppid });
    if (result.writeId !== undefined) {
      const write = writes.get(result.writeId);
      if (!write) return;
      writes.delete(result.writeId);
      if (result.error) write.reject(new Error(result.error));
      else write.resolve();
    }
    if (result.cleanup) finish({ ...result, code: result.exitCode,
      ...(Object.hasOwn(result, "error") ? { error: `Unable to start Windows command (${result.error ?? "unknown error"})` } : {}) });
  });
  child.stdin.write(JSON.stringify({ args: [file, ...fileArgs], cwd, stdoutPath: logPath, stderrPath: errPath, stdinOpen }) + "\n");

  function terminate() {
    if (settled || stopping) return;
    stopping = true;
    child.stdin.end("stop\n");
    cleanupTimer = setTimeout(() => {
      // The host's last job handle closes even if its reply cannot reach Node.
      child.kill();
      finish({ code: 1, cleanup: "timed_out", remaining: null });
    }, cleanupDeadlineMs);
  }

  async function write(input) {
    if (settled || stopping) throw new Error("Command input closed");
    if (writes.size >= 8) throw new Error("Command input queue is full");
    const pending = Promise.withResolvers();
    const writeId = ++sequence;
    writes.set(writeId, pending);
    child.stdin.write(JSON.stringify({ writeId, input }) + "\n", error => {
      if (!error || !writes.delete(writeId)) return;
      pending.reject(error);
    });
    let timer;
    try {
      await Promise.race([pending.promise, new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("Command did not accept input before the deadline")), cleanupDeadlineMs);
      })]);
    } finally {
      clearTimeout(timer);
    }
  }
  return { ready: ready.promise, exit: done.promise, terminate, write };
}

const commandHosts = new Map();
const hostIdleMs = 120_000;
const hostStartupMs = 5_000;
const hostShutdownMs = 800;
const maxControlLine = 2 * 1024 * 1024;
const closedInput = "Standard input is closed for this command.";
const failedHost = { code: 1, error: "命令宿主意外退出，当前命令已中断。", cleanup: "failed", remaining: null };

function commandEnvironment(env) {
  // A later override wins regardless of how the Windows name is cased.
  const entries = [];
  for (const [key, input] of Object.entries(env)) {
    const folded = key.toUpperCase();
    if (input === undefined || folded === "PYINSTALLER_RESET_ENVIRONMENT") continue;
    const value = String(input);
    if (key.includes("\0") || value.includes("\0")) throw new Error("Windows 命令环境变量包含空字符。");
    entries.push([key, value]);
  }
  return windowsEnvironment(Object.fromEntries(entries));
}

class CommandHost {
  constructor({ host, hostScript, nativeHost, port, commandHostAuth, commandLogProfile }, forget) {
    if (port) {
      const socket = createConnection({ host: "127.0.0.1", port });
      this.child = socket;
      this.input = this.output = socket;
      this.kill = () => socket.destroy();
      socket.write(JSON.stringify({ auth: commandHostAuth }) + "\n");
    } else {
      const args = nativeHost ? (commandLogProfile ? ["--log-profile", commandLogProfile] : [])
        : [...(hostScript ? [hostScript] : []), "--umeko-command-host"];
      this.child = spawn(nativeHost || host, args, {
        cwd: tmpdir(), env: { ...(windows ? windowsEnvironment(process.env) : process.env),
          ...(!nativeHost && { PYINSTALLER_RESET_ENVIRONMENT: "1" }) },
        windowsHide: true, stdio: ["pipe", "pipe", "ignore"],
      });
      this.input = this.child.stdin;
      this.output = this.child.stdout;
      this.kill = () => this.child.kill();
    }
    this.commands = new Map();
    this.sequence = 0;
    this.ready = Promise.withResolvers();
    this.closed = Promise.withResolvers();
    const lines = createInterface({ input: this.output });
    const startupTimer = setTimeout(() => {
      this.closing = true;
      this.kill();
    }, hostStartupMs);
    this.input.on("error", () => {});
    this.output.on("error", () => {});
    this.child.on("error", () => {});
    this.child.once("close", () => {
      clearTimeout(startupTimer);
      clearTimeout(this.idleTimer);
      clearTimeout(this.shutdownTimer);
      this.closing = true;
      this.exited = true;
      lines.close();
      this.ready.resolve(false);
      forget();
      for (const command of this.commands.values()) {
        if (!windows && command.pid) {
          // A forced Unix host exit does not close a Windows-style job handle.
          // Reap known process groups before reporting the interrupted request.
          try { terminateGroup(command.pid); } catch { /* Report unconfirmed cleanup. */ }
        }
        command.finish(this.failure || failedHost);
      }
      this.commands.clear();
      this.closed.resolve();
    });
    lines.on("line", line => {
      const reply = hostReply(line);
      if (!reply) return;
      if (reply.type === "host_ready") {
        clearTimeout(startupTimer);
        this.ready.resolve(!this.closing);
        this.scheduleIdle();
      } else if (reply.type === "error") {
        this.failure = { ...failedHost, error: reply.error || failedHost.error };
      } else {
        const command = this.commands.get(reply.cmdId);
        if (!command) return;
        if (reply.type === "ready") {
          command.pid = reply.pid;
          const paths = typeof reply.stdoutPath === "string" && typeof reply.stderrPath === "string"
            ? { logPath: reply.stdoutPath, errPath: reply.stderrPath } : {};
          command.ready.resolve({ pid: reply.pid, ppid: reply.ppid, ...paths });
        }
        if (reply.type === "write_ack") command.acknowledge(reply);
        if (reply.type === "exit") {
          command.finish({ cleanup: reply.cleanup, remaining: reply.remaining, code: reply.exitCode, signal: reply.signal,
            ...(Object.hasOwn(reply, "error") ? { error: "命令启动或运行失败（" + (reply.error ?? "未知错误") + "）。" } : {}) });
        }
      }
    });
  }

  setReferenced(ref) {
    const method = ref ? "ref" : "unref";
    this.child[method]();
    this.input[method]?.();
    this.output[method]?.();
  }

  scheduleIdle() {
    if (this.closing || this.commands.size) return;
    clearTimeout(this.idleTimer);
    this.idleTimer = setTimeout(() => this.close(false), hostIdleMs);
    this.idleTimer.unref?.();
    this.setReferenced(false);
  }

  send(message, callback) {
    const line = JSON.stringify(message) + "\n";
    if (Buffer.byteLength(line) > maxControlLine) throw new Error("命令宿主消息超过长度上限。");
    this.input.write(line, callback);
  }

  close(ref = true) {
    if (this.exited) return this.closed.promise;
    if (ref) this.setReferenced(true);
    if (!this.closing) {
      this.closing = true;
      this.restartAfterClose = true;
      clearTimeout(this.idleTimer);
      this.input.end('{"type":"shutdown"}\n');
      this.shutdownTimer = setTimeout(() => this.kill(), hostShutdownMs);
      if (!ref) this.shutdownTimer.unref();
    } else if (ref) {
      this.shutdownTimer?.ref();
    }
    return this.closed.promise;
  }

  launch({ file, fileArgs, cwd, logPath, errPath, logId, env, stdinOpen, stopTimeout = cleanupDeadlineMs }) {
    if (this.closing || this.exited) return undefined;
    if (!this.input.writable) {
      void this.close();
      return undefined;
    }
    const cmdId = ++this.sequence;
    const ready = Promise.withResolvers();
    const done = Promise.withResolvers();
    const writes = new Map();
    let writeSequence = 0, cleanupTimer, settled = false, stopping = false;
    const finish = result => {
      if (settled) return;
      settled = true;
      clearTimeout(cleanupTimer);
      this.commands.delete(cmdId);
      this.scheduleIdle();
      ready.resolve();
      for (const pending of writes.values()) pending.reject(new Error(closedInput));
      writes.clear();
      done.resolve(result);
    };
    const acknowledge = ({ writeId, error }) => {
      const pending = writes.get(writeId);
      if (!pending) return;
      writes.delete(writeId);
      if (error) pending.reject(new Error(error));
      else pending.resolve();
    };

    clearTimeout(this.idleTimer);
    this.setReferenced(true);
    this.commands.set(cmdId, { ready, acknowledge, finish });
    try {
      this.send({ type: "launch", cmdId, args: [file, ...fileArgs], cwd,
        env: windows ? commandEnvironment(env ?? process.env) : (env ?? process.env),
        stdoutPath: logPath, stderrPath: errPath, logId, stdinOpen: stdinOpen === true },
        error => {
          if (!error) return;
          // A failed write can have reached the host in part. Close the
          // broken connection and report the result without replaying it.
          void this.close();
          finish(this.failure || failedHost);
        });
    } catch (error) {
      finish({ code: 1, error: error.message, ...clean });
    }

    return {
      ready: ready.promise,
      exit: done.promise,
      terminate: () => {
        if (settled || stopping) return;
        stopping = true;
        cleanupTimer = setTimeout(() => {
          finish({ code: 1, cleanup: "timed_out", remaining: null });
        }, stopTimeout);
        if (this.closing || this.exited || !this.input.writable) return;
        try {
          this.send({ type: "stop", cmdId });
        } catch {
          // The close event or the deadline settles only this command.
        }
      },
      write: async input => {
        if (!stdinOpen || settled || stopping) throw new Error(closedInput);
        if (writes.size >= 8) throw new Error("Command input queue is full");
        const pending = Promise.withResolvers();
        const writeId = ++writeSequence;
        writes.set(writeId, pending);
        let timer;
        try {
          this.send({ type: "write", cmdId, writeId, input }, error => {
            if (error) acknowledge({ writeId, error: error.message });
          });
          // A timed-out write still occupies its queue slot until the host
          // acknowledges it. Subsequent writes cannot overfill that command.
          await Promise.race([pending.promise, new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error("Command did not accept input before the deadline")), cleanupDeadlineMs);
          })]);
        } catch (error) {
          if (!timer) writes.delete(writeId);
          throw error;
        } finally {
          clearTimeout(timer);
        }
      },
    };
  }
}

async function getCommandHost(options) {
  const key = JSON.stringify([options.port, options.nativeHost, options.host, options.hostScript, options.commandLogProfile]);
  while (true) {
    let host = commandHosts.get(key);
    if (host?.closing || host?.exited) {
      await host.close();
      continue;
    }
    if (!host) {
      try {
        host = new CommandHost(options, () => commandHosts.delete(key));
      } catch {
        return undefined;
      }
      commandHosts.set(key, host);
    }
    const ready = await host.ready.promise;
    if (!ready && !host.restartAfterClose) return undefined;
    if (!host.closing && !host.exited) return host;
    await host.close();
  }
}

async function sharedHostPort(path, auth, cancelled) {
  if (!path || !auth) return undefined;
  const deadline = Date.now() + 2_000;
  while (!cancelled() && Date.now() < deadline) {
    try {
      const port = Number(await readFile(path, "utf8"));
      if (Number.isInteger(port) && port > 0 && port <= 65_535) return port;
    } catch { /* The desktop may still be opening its listener. */ }
    await delay(25);
  }
}

async function waitForLogRelease(path) {
  // A successful Job Object cleanup confirms membership, not delete sharing.
  // On Windows a same-path rename requests delete access without moving the
  // log or interrupting readers. Retry only transient sharing violations.
  for (let attempt = 0; ; attempt++) {
    try {
      await rename(path, path);
      return;
    } catch (error) {
      if (error.code === "ENOENT") return;
      if (attempt >= 6 || !["EBUSY", "EPERM"].includes(error.code)) throw error;
      await delay(20 * (attempt + 1));
    }
  }
}

function launchHostedSession(options) {
  let stopping = false, active;
  const cancelled = Promise.withResolvers();
  async function launch() {
    const port = await sharedHostPort(options.commandHostEndpoint, options.commandHostAuth, () => stopping);
    while (!stopping) {
      const shared = port ? await getCommandHost({ ...options, port }) : undefined;
      if (stopping) return undefined;
      const host = shared || await getCommandHost(options);
      if (stopping) return undefined;
      active = host ? host.launch(options) : launchFallback(options);
      if (active) return active;
    }
  }
  const command = Promise.race([cancelled.promise, launch()]);
  return {
    ready: command.then(handle => handle?.ready, () => undefined),
    exit: command.then(handle => handle?.exit ?? { code: 1, ...clean },
      error => ({ code: 1, error: error.message, ...clean })).then(async result => {
      if (options.sourceHost && active && stopping && result.cleanup === "done") {
        try {
          await Promise.all([options.logPath, options.errPath].map(waitForLogRelease));
        } catch (error) {
          return { ...result, cleanup: "failed", error: `Windows command log unavailable (${error.code})` };
        }
      }
      return result;
    }),
    terminate() {
      stopping = true;
      if (active) active.terminate();
      else cancelled.resolve();
    },
    async write(input) {
      if (stopping || !options.stdinOpen) throw new Error(closedInput);
      const handle = await command;
      if (!handle) throw new Error(closedInput);
      return handle.write(input);
    },
  };
}

export async function closeCommandHost() {
  await Promise.all([...commandHosts.values()].map(host => host.close()));
}

function terminateGroup(pid) {
  try { process.kill(-pid, "SIGKILL"); }
  catch (error) { if (error.code !== "ESRCH") throw error; }
}

// A Windows PID cannot identify descendants once their parent exits. Source
// runs use the same creation-time Job Object as the desktop, even without
// explicit host configuration. Never retry a command outside a job.
function launchFallback(options) {
  if (!windows) return launchDirect(options);
  if (options.host && !options.sourceHost) return launchWindowsHost(options);
  throw new Error("Windows command host unavailable");
}

function windowsSourceHost() {
  const dir = import.meta.dirname;
  const runtime = basename(dirname(dir)) === "releases" ? dirname(dirname(dir)) : dir;
  const root = dirname(runtime);
  // In packaged builds runtime/ and command-host/ are siblings in _internal/.
  for (const base of [root, join(root, "build")]) {
    const nativeHost = join(base, "command-host", "umeko-command-host.exe");
    if (existsSync(nativeHost)) return { nativeHost };
  }
  const hostScript = join(root, "main.py");
  if (!existsSync(hostScript)) throw new Error("Windows command host unavailable");
  const python = join(root, ".venv", "Scripts", "python.exe");
  return { host: existsSync(python) ? python : "py.exe", hostScript };
}

// Adapted from @alexlikevibe/pi-bg 2.3.0 src/spawn.ts (MIT).
function launchDirect({ file, fileArgs, cwd, logPath, errPath, env, stdinOpen }) {
  const outFd = openSync(logPath, "w");
  let errFd, child;
  try {
    errFd = openSync(errPath, "w");
    child = spawn(file, fileArgs, { cwd, stdio: [stdinOpen ? "pipe" : "ignore", outFd, errFd], detached: true, windowsHide: true, env });
  } finally {
    closeSync(outFd);
    if (errFd !== undefined) closeSync(errFd);
  }
  child.stdin?.on("error", () => {});
  let groupKilled = false;
  const exit = new Promise(resolve => {
    child.once("error", error => resolve({ code: 1, error: error.message, ...clean }));
    child.once("exit", (code, signal) => {
      child.stdin?.end();
      // On a natural exit the shell can leave descendants in its group.
      if (!groupKilled) {
        try { terminateGroup(child.pid); }
        catch (error) { resolve({ code, signal, error: error.message, cleanup: "failed", remaining: null }); return; }
      }
      resolve({ code, signal, ...clean });
    });
  });
  function terminate() {
    if (!child.pid || child.exitCode !== null || child.signalCode !== null) return;
    terminateGroup(child.pid);
    groupKilled = true;
  }
  return {
    ready: child.pid ? Promise.resolve({ pid: child.pid }) : exit.then(() => undefined), exit, terminate,
    write: input => new Promise((resolve, reject) => {
      if (!child.stdin || child.stdin.destroyed) { reject(new Error("Standard input is closed for this command.")); return; }
      child.stdin.write(input, error => error ? reject(error) : resolve());
    }),
  };
}

export function launchCommand(options) {
  if (windows && !options.host && !options.nativeHost)
    return launchHostedSession({ ...options, ...windowsSourceHost(), sourceHost: true, stopTimeout: 3_000 });
  if ((options.nativeHost || (windows && options.host)) && options.logPath && options.errPath)
    return launchHostedSession(options);
  return launchFallback(options);
}
