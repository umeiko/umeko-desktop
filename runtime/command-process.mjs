import { spawn } from "node:child_process";
import { closeSync, openSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";

const windows = process.platform === "win32";
const cleanupDeadlineMs = 1_500;
const clean = { cleanup: "done", remaining: [] };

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
    let result;
    try { result = JSON.parse(line); } catch { return; }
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
const failedHost = { code: 1, error: "Windows 命令宿主意外退出，当前命令已中断。", cleanup: "failed", remaining: null };

function commandEnvironment(env) {
  // Match Node's Windows spawn behavior for case-insensitive duplicate keys.
  const seen = new Set(["PYINSTALLER_RESET_ENVIRONMENT"]);
  const entries = [];
  for (const key of Object.keys(env).sort()) {
    const folded = key.toUpperCase();
    if (env[key] === undefined || seen.has(folded)) continue;
    seen.add(folded);
    const value = String(env[key]);
    if (key.includes("\0") || value.includes("\0")) throw new Error("Windows 命令环境变量包含空字符。");
    entries.push([key, value]);
  }
  return Object.fromEntries(entries);
}

class WindowsCommandHost {
  constructor({ host, hostScript }, forget) {
    this.child = spawn(host, [...(hostScript ? [hostScript] : []), "--umeko-command-host"], {
      cwd: tmpdir(), env: { ...process.env, PYINSTALLER_RESET_ENVIRONMENT: "1" },
      windowsHide: true, stdio: ["pipe", "pipe", "ignore"],
    });
    this.commands = new Map();
    this.sequence = 0;
    this.ready = Promise.withResolvers();
    this.closed = Promise.withResolvers();
    const lines = createInterface({ input: this.child.stdout });
    const startupTimer = setTimeout(() => {
      this.closing = true;
      this.child.kill();
    }, hostStartupMs);
    this.child.stdin.on("error", () => {});
    this.child.stdout.on("error", () => {});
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
      for (const command of this.commands.values()) command.finish(this.failure || failedHost);
      this.commands.clear();
      this.closed.resolve();
    });
    lines.on("line", line => {
      let reply;
      try { reply = JSON.parse(line); } catch { return; }
      if (reply.type === "host_ready") {
        clearTimeout(startupTimer);
        this.ready.resolve(!this.closing);
        this.scheduleIdle();
      } else if (reply.type === "error") {
        this.failure = { ...failedHost, error: reply.error || failedHost.error };
      } else {
        const command = this.commands.get(reply.cmdId);
        if (!command) return;
        if (reply.type === "ready") command.ready.resolve({ pid: reply.pid, ppid: reply.ppid });
        if (reply.type === "write_ack") command.acknowledge(reply);
        if (reply.type === "exit") {
          command.finish({ cleanup: reply.cleanup, remaining: reply.remaining, code: reply.exitCode,
            ...(Object.hasOwn(reply, "error") ? { error: "Windows 命令启动或运行失败（" + (reply.error ?? "未知错误") + "）。" } : {}) });
          this.commands.delete(reply.cmdId);
          this.scheduleIdle();
        }
      }
    });
  }

  setReferenced(ref) {
    const method = ref ? "ref" : "unref";
    this.child[method]();
    this.child.stdin[method]?.();
    this.child.stdout[method]?.();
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
    if (Buffer.byteLength(line) > maxControlLine) throw new Error("Windows 命令宿主消息超过长度上限。");
    this.child.stdin.write(line, callback);
  }

  close(ref = true) {
    if (this.exited) return this.closed.promise;
    if (ref) this.setReferenced(true);
    if (!this.closing) {
      this.closing = true;
      clearTimeout(this.idleTimer);
      this.child.stdin.end('{"type":"shutdown"}\n');
      this.shutdownTimer = setTimeout(() => this.child.kill(), hostShutdownMs);
      if (!ref) this.shutdownTimer.unref();
    } else if (ref) {
      this.shutdownTimer?.ref();
    }
    return this.closed.promise;
  }

  launch({ file, fileArgs, cwd, logPath, errPath, env, stdinOpen }) {
    const cmdId = ++this.sequence;
    const ready = Promise.withResolvers();
    const done = Promise.withResolvers();
    const writes = new Map();
    let writeSequence = 0, cleanupTimer, settled = false, stopping = false;
    const finish = result => {
      if (settled) return;
      settled = true;
      clearTimeout(cleanupTimer);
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
        env: commandEnvironment(env ?? process.env), stdoutPath: logPath, stderrPath: errPath, stdinOpen: stdinOpen === true });
    } catch (error) {
      this.commands.delete(cmdId);
      this.scheduleIdle();
      finish({ code: 1, error: error.message, ...clean });
    }

    return {
      ready: ready.promise,
      exit: done.promise,
      terminate: () => {
        if (settled || stopping) return;
        stopping = true;
        this.send({ type: "stop", cmdId });
        cleanupTimer = setTimeout(() => {
          finish({ code: 1, cleanup: "timed_out", remaining: null });
        }, cleanupDeadlineMs);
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
  const key = JSON.stringify([options.host, options.hostScript ?? null]);
  let host = commandHosts.get(key);
  if (host?.closing) {
    await host.close();
    return getCommandHost(options);
  }
  if (!host) {
    try {
      host = new WindowsCommandHost(options, () => commandHosts.delete(key));
    } catch {
      return undefined;
    }
    commandHosts.set(key, host);
  }
  return await host.ready.promise ? host : undefined;
}

function launchWindowsSession(options) {
  let stopping = false, active;
  const cancelled = Promise.withResolvers();
  const command = Promise.race([cancelled.promise, getCommandHost(options).then(host => {
    if (stopping) return undefined;
    active = host ? host.launch(options) : launchWindowsHost(options);
    return active;
  })]);
  return {
    ready: command.then(handle => handle?.ready, () => undefined),
    exit: command.then(handle => handle?.exit ?? { code: 1, ...clean },
      error => ({ code: 1, error: error.message, ...clean })),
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

// Adapted from @alexlikevibe/pi-bg 2.3.0 src/spawn.ts (MIT).
// Windows desktop sessions use the Job Object host above. Node-only callers
// without the native host retain the standalone PID-tree implementation.
function launchDirect({ file, fileArgs, cwd, logPath, errPath, env, stdinOpen }) {
  const outFd = openSync(logPath, "w");
  let errFd, child;
  try {
    errFd = openSync(errPath, "w");
    child = spawn(file, fileArgs, { cwd, stdio: [stdinOpen ? "pipe" : "ignore", outFd, errFd], detached: !windows, windowsHide: true, env });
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
      if (!windows && !groupKilled) {
        try { terminateGroup(child.pid); }
        catch (error) { resolve({ code, signal, error: error.message, cleanup: "failed", remaining: null }); return; }
      }
      resolve({ code, signal, ...clean });
    });
  });
  function terminate() {
    if (!child.pid || child.exitCode !== null || child.signalCode !== null) return;
    if (!windows) {
      terminateGroup(child.pid);
      groupKilled = true;
      return;
    }
    return new Promise((resolve, reject) => {
      const killer = spawn(join(process.env.SystemRoot || "C:\\Windows", "System32", "taskkill.exe"),
        ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore", windowsHide: true });
      killer.once("error", reject);
      killer.once("exit", code => code === 0 || child.exitCode !== null || child.signalCode !== null
        ? resolve() : reject(new Error(`Could not stop command tree (taskkill exit ${code})`)));
    });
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
  if (!windows || !options.host) return launchDirect(options);
  return options.logPath && options.errPath ? launchWindowsSession(options) : launchWindowsHost(options);
}
