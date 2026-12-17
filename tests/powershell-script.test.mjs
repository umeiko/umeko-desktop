import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, rmdirSync, unlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { runInNewContext } from "node:vm";
import { preparePowerShellScript, windowsArgvUnits } from "../runtime/powershell-script.mjs";

const powershell = join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
const options = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command"];
const prefix = "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n";

test("PowerShell transports nested quotes and keeps Windows PowerShell errors as text", {
  skip: process.platform !== "win32",
}, () => {
  const script = `${prefix}$text = @'\n"中文" '引号' ‘引号’\n'@\nWrite-Output $text\nWrite-Error '中文错误'`;
  const launch = preparePowerShellScript(powershell, options, script);
  assert.equal(launch.args.at(-2), "-Command");
  const run = spawnSync(launch.file, launch.args, { encoding: "utf8", windowsHide: true, timeout: 15_000 });
  assert.equal(run.error, undefined);
  assert.equal(run.status, 1);
  assert.equal(run.stdout.trim(), `"中文" '引号' ‘引号’`);
  assert.match(run.stderr, /中文错误/);
  assert.doesNotMatch(run.stderr, /#< CLIXML/);
  const invalid = preparePowerShellScript(powershell, options, "Get-Location |");
  const parseError = spawnSync(invalid.file, invalid.args, { windowsHide: true, timeout: 15_000 });
  assert.equal(parseError.error, undefined);
  assert.equal(parseError.status, 1);
  assert.match(parseError.stderr.toString("ascii"), /FullyQualifiedErrorId\s*:\s*EmptyPipeElement/);
  assert.doesNotMatch(parseError.stderr.toString("ascii"), /#< CLIXML/);
  const command = "$ExecutionContext.SessionState.LanguageMode = 'ConstrainedLanguage'\n" +
    "Write-Output $ExecutionContext.SessionState.LanguageMode\nWrite-Output 'sandbox command'\n" +
    "Write-Progress -Activity example -Status testing\nWrite-Error 'sandbox error'\nexit 7";
  const constrained = preparePowerShellScript(powershell, options, command);
  const restricted = spawnSync(constrained.file, constrained.args,
    { encoding: "utf8", windowsHide: true, timeout: 15_000 });
  assert.equal(restricted.error, undefined);
  assert.equal(restricted.status, 7, restricted.stderr);
  assert.deepEqual(restricted.stdout.trim().split(/\r?\n/), ["ConstrainedLanguage", "sandbox command"]);
  assert.match(restricted.stderr, /sandbox error/);
  assert.doesNotMatch(restricted.stderr, /#< CLIXML/);

  const encoded = preparePowerShellScript("pwsh.exe", options, script);
  assert.equal(encoded.args.at(-2), "-EncodedCommand");
  assert.equal(Buffer.from(encoded.args.at(-1), "base64").toString("utf16le"), script);

});

test("Windows PowerShell 5.1 transports Pi scripts through the native command host", {
  skip: process.platform !== "win32", timeout: 30_000,
}, async t => {
  const root = fileURLToPath(new URL("../", import.meta.url));
  const release = process.env.UMEKO_TEST_PI_RELEASE || join(root, "runtime", "releases", "coding-1.5.2");
  const nativeHost = process.env.UMEKO_TEST_COMMAND_HOST || join(root, "build", "command-host", "umeko-command-host.exe");
  const nativeSandbox = process.env.UMEKO_TEST_SANDBOX_LAUNCHER;
  const cwd = mkdtempSync(join(tmpdir(), "powershell-script-host-"));
  const workspace = join(cwd, "workspace");
  mkdirSync(workspace);
  const keys = ["PATH", "ProgramFiles", "PI_CODING_AGENT_DIR"];
  const saved = Object.fromEntries(keys.map(key => [key, process.env[key]]));
  const hostKey = Symbol.for("umeko:bash-job");
  const priorHost = globalThis[hostKey];
  let adapter, manager, closeCommandHost;
  t.after(async () => {
    try {
      await adapter?.disposeAll();
      await closeCommandHost?.();
      if (manager) rmSync(manager.directory, { recursive: true, force: true });
    } finally {
      for (const key of keys) {
        if (saved[key] === undefined) delete process.env[key];
        else process.env[key] = saved[key];
      }
      if (priorHost === undefined) delete globalThis[hostKey];
      else globalThis[hostKey] = priorHost;
      rmSync(cwd, { recursive: true, force: true });
    }
  });

  // 只为本测试选择系统自带的 5.1，无需改变整台机器上的安装。
  process.env.PATH = [join(process.env.SystemRoot, "System32"), dirname(powershell)].join(";");
  process.env.ProgramFiles = cwd;
  process.env.PI_CODING_AGENT_DIR = cwd;
  const { createBackgroundJobsExtension } = await import(pathToFileURL(join(release, "background-jobs.mjs")));
  ({ closeCommandHost } = await import(pathToFileURL(join(release, "command-process.mjs"))));
  const tools = join(release, "node_modules", "@earendil-works", "pi-coding-agent", "dist", "core", "tools");
  const { createPowerShellToolDefinition } = await import(pathToFileURL(join(tools, "powershell.js")));
  const tool = createPowerShellToolDefinition(workspace);
  let finished, policy;
  adapter = createBackgroundJobsExtension({
    cwd: workspace, nativeHost, onCleanup: (_session, job) => { finished = job; },
    waitForSandbox: async () => policy && { policy },
  });
  manager = await adapter.getManager("powershell-script");
  let sent;
  globalThis[hostKey] = request => {
    assert.equal(request.shellConfig.shell.toLowerCase(), powershell.toLowerCase());
    sent = request.command;
    const script = policy ? "$ExecutionContext.SessionState.LanguageMode = 'ConstrainedLanguage'\n" + sent : sent;
    return adapter.foreground({ ...request, command: script, sessionId: "powershell-script", waitForExit: true });
  };
  const command = [
    '$name = "中文"',
    'Write-Output "普通 $name"',
    'Write-Output "外层 `"内层 $name`""',
    'Write-Output (1 +',
    '  2)',
    "Write-Error '测试错误'",
  ].join("\n");
  const result = await tool.execute("native-host", { command, timeout: 15 });
  assert.equal(result.structuredContent.exit_code, 1);
  const job = manager.list().at(-1);
  assert.ok(finished.ppid > 0 && finished.ppid !== process.pid);
  const host = spawnSync(powershell, [...options, `(Get-Process -Id ${finished.ppid}).Path`], {
    encoding: "utf8", windowsHide: true, timeout: 10_000,
  });
  assert.equal(host.status, 0, host.stderr);
  assert.equal(host.stdout.trim().toLowerCase(), nativeHost.toLowerCase(), "命令由实际的宿主管理");
  assert.deepEqual(readFileSync(job.stdoutPath, "utf8").trim().split(/\r?\n/),
    ["普通 中文", '外层 "内层 中文"', "3"]);
  const stderr = readFileSync(job.stderrPath, "utf8");
  assert.match(stderr, /测试错误/);
  assert.doesNotMatch(stderr, /#< CLIXML/);
  const source = readFileSync(join(tools, "powershell.js"), "utf8");
  const declaration = source.match(/^const WINDOWS_POWERSHELL_EXIT_SUFFIX = ('(?:[^'\\\r\n]|\\.)*'|"(?:[^"\\\r\n]|\\.)*");\r?$/m);
  assert.ok(declaration, "应从正在运行的 PowerShell 工具读取退出脚本");
  const suffix = runInNewContext(declaration[1]);
  assert.equal(sent.slice(-suffix.length), suffix);
  const textSetup = join(root, "runtime", "powershell-text-files.ps1");
  if (existsSync(textSetup)) {
    const prefix = readFileSync(textSetup, "utf8").replace(/\r\n/g, "\n");
    assert.ok(sent.includes(prefix + command), "运行时先应用文件和标准输入设置");
  }
  if (nativeSandbox) {
    const home = join(cwd, "sandbox");
    const temp = join(cwd, "sandbox-temp");
    mkdirSync(home);
    mkdirSync(temp);
    policy = { enabled: true, allowNetwork: true, launcher: nativeSandbox, home, temp };
    const result = await tool.execute("sandbox-host", {
      command: "Write-Output $PID\nWrite-Output $ExecutionContext.SessionState.LanguageMode\n" + command, timeout: 15,
    });
    assert.equal(result.structuredContent.exit_code, 1, JSON.stringify(result.content));
    const sandboxJob = manager.list().at(-1);
    const from936 = path => new TextDecoder("gbk").decode(readFileSync(path));
    const [pid, ...lines] = from936(sandboxJob.stdoutPath).trim().split(/\r?\n/);
    assert.match(pid, /^\d+$/);
    assert.notEqual(Number(pid), finished.pid, "沙箱启动器和 PowerShell 是不同的进程");
    assert.deepEqual(lines, ["ConstrainedLanguage", "普通 中文", '外层 "内层 中文"', "3"]);
    const error = from936(sandboxJob.stderrPath);
    assert.match(error, /测试错误/);
    assert.doesNotMatch(error, /#< CLIXML|PropertySetterNotSupportedInConstrainedLanguage/);
  }
});

test("PowerShell chooses a BOM script using the final Windows launcher argv length", {
  skip: process.platform !== "win32",
}, t => {
  const directory = mkdtempSync(join(tmpdir(), "powershell-script-test-"));
  let launch;
  t.after(() => {
    launch?.cleanup?.();
    rmdirSync(directory);
  });
  const script = `${prefix}Write-Output '中文'; $null = 42\n#${"a".repeat(6_000)}`;
  assert.equal(windowsArgvUnits("pwsh.exe", ["", "has space"]), '"pwsh.exe" "" "has space"'.length + 1);
  const plain = preparePowerShellScript(powershell, options, script, { directory });
  assert.equal(plain.args.at(-2), "-Command");
  const wrapper = "C:\\Program Files\\sandbox.exe";
  const wrapperUnits = windowsArgvUnits(wrapper, [powershell, ...plain.args]);
  const overhead = "a".repeat(32_767 - wrapperUnits - 3);
  const wrap = (file, args, excess = "") => ({ file: wrapper, args: [file, ...args, overhead + excess] });
  const lastInline = preparePowerShellScript(powershell, options, script, { directory, wrap });
  assert.equal(lastInline.args.at(-3), "-Command");
  assert.equal(windowsArgvUnits(lastInline.file, lastInline.args), 32_767);

  launch = preparePowerShellScript(powershell, options, script, {
    directory, wrap: (file, args) => wrap(file, args, "ab"),
  });
  const [shell, ...argsWithWrapper] = launch.args;
  const args = argsWithWrapper.slice(0, -1);
  assert.equal(args.at(-2), "-File");
  const path = args.at(-1);
  assert.deepEqual(readFileSync(path).subarray(0, 3), Buffer.from([0xef, 0xbb, 0xbf]));
  const run = spawnSync(shell, args, { encoding: "utf8", windowsHide: true, timeout: 15_000 });
  assert.equal(run.error, undefined);
  assert.equal(run.status, 0);
  assert.equal(run.stdout.trim(), "中文");
  launch.cleanup();
  assert.equal(existsSync(path), false);

  const partialScript = "Get-Command Get-Location,MissingFixtureCommand -ErrorAction SilentlyContinue | Select-Object Name";
  for (const language of ["FullLanguage", "ConstrainedLanguage"]) {
    launch = preparePowerShellScript(powershell, options, [
      `$ExecutionContext.SessionState.LanguageMode = '${language}'`, partialScript, `#${"a".repeat(33_000)}`,
    ].join("\n"), { directory });
    assert.equal(launch.args.at(-2), "-File");
    const partial = spawnSync(launch.file, launch.args, { encoding: "utf8", windowsHide: true, timeout: 15_000 });
    assert.equal(partial.error, undefined);
    assert.equal(partial.status, 1);
    assert.match(partial.stdout, /Get-Location/);
    assert.equal(partial.stderr, "");
    launch.cleanup();
  }
  for (const [command, expectedStatus, expectedOutput] of [
    ["Write-Error '测试错误'; return", 1, ""],
    ["Write-Error '测试错误'; return '中文'", 1, "中文"],
    ["Write-Output '中文'; return", 0, "中文"],
  ]) {
    launch = preparePowerShellScript(powershell, options, `${prefix}${command}\n#${"a".repeat(33_000)}`, { directory });
    assert.equal(launch.args.at(-2), "-File");
    const run = spawnSync(launch.file, launch.args, { encoding: "utf8", windowsHide: true, timeout: 15_000 });
    assert.equal(run.error, undefined);
    assert.equal(run.status, expectedStatus, run.stderr);
    assert.equal(run.stdout.trim(), expectedOutput);
    launch.cleanup();
  }
});

test("PowerShell command sessions delete a temporary script after killing the command", {
  skip: process.platform !== "win32",
}, async () => {
  const { createJobManager } = await import("../runtime/background-jobs.mjs");
  const { setTimeout: delay } = await import("node:timers/promises");
  const jobs = await createJobManager();
  try {
    const command = `${prefix}Write-Output $PSCommandPath\nStart-Sleep -Seconds 45\n#${"a".repeat(33_000)}`;
    const job = await jobs.start({ command, shellName: "powershell", shellConfig: { shell: powershell, args: options } });
    let path;
    for (let attempt = 0; attempt < 80 && !path; attempt++) {
      path = readFileSync(job.stdoutPath, "utf8").trim();
      if (!path) await delay(100);
    }
    assert.match(path, /powershell-[0-9a-f-]+\.ps1$/);
    assert.equal(existsSync(path), true);
    const killed = await jobs.kill(job.id);
    assert.equal(killed.status, "killed");
    assert.equal(existsSync(path), false);
  } finally {
    await jobs.dispose();
    for (const filename of readdirSync(jobs.directory)) unlinkSync(join(jobs.directory, filename));
    rmdirSync(jobs.directory);
  }
});
