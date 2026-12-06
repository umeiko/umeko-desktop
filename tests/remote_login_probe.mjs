// CI against the isolated sshd and the pinned official executor.
import assert from "node:assert/strict";
import { performance } from "node:perf_hooks";
import { createRemoteCommands } from "../runtime/remote-command.mjs";
import { remoteLoginEnvironment, runRemoteProcess } from "../runtime/remote-process.mjs";
import { RemoteConnection } from "../runtime/remote-transport.mjs";

const [assetsDir, host, home, nodeVersion] = process.argv.slice(2);
const cwd = `${home}/work`;
const connection = new RemoteConnection({ host, platform: "linux" }, { assetsDir });
const hang = host === "ci-timeout";
const noise = host === "ci-noise-success";
const zsh = host === "ci-zsh";
try {
  const connecting = performance.now();
  const info = await connection.waitForReady(AbortSignal.timeout(30_000));
  const connectedMs = Math.round(performance.now() - connecting);
  const rpc = connection.rpc.bind(connection);
  const captureProcesses = new Set();
  let terminated = false;
  connection.rpc = async (method, params, options) => {
    if (method === "process/start" && params.argv.slice(1, 4).join(" ") === "-i -l -c") captureProcesses.add(params.processId);
    const reply = await rpc(method, params, options);
    if (method === "process/terminate" && captureProcesses.has(params.processId)) terminated = true;
    return reply;
  };
  const start = performance.now();
  const snapshots = await Promise.all(Array.from({ length: 8 }, () => remoteLoginEnvironment(connection, info)));
  const elapsedMs = Math.round(performance.now() - start);
  const login = snapshots[0];
  assert.equal(captureProcesses.size, 1);
  assert.ok(snapshots.every(value => value === login));
  assert.equal(await remoteLoginEnvironment(connection, info), login);
  assert.equal(captureProcesses.size, 1);
  if (hang) {
    assert.equal(login, null);
    assert.equal(terminated, true);
    assert.ok(elapsedMs >= 9_500 && elapsedMs < 12_000, { elapsedMs });
  } else if (noise) {
    assert.equal(login.env.UMEKO_LOGIN_NOISE_PROBE, "environment_loaded");
  } else {
    assert.match(login.functions, /^conda\s*\(\)/m);
    if (!zsh) assert.match(login.functions, /^module \(\)/m);
  }
  console.log(JSON.stringify({ host, connectedMs, elapsedMs, captures: captureProcesses.size, requests: snapshots.length,
    terminated, functionBytes: Buffer.byteLength(login?.functions ?? ""), captured: !!login }));

  let command = 'pwd; printf "clean_stdout\\n"; exit 7';
  let expected = `${cwd}\nclean_stdout\n`;
  const exitCode = hang || noise ? 7 : 0;
  if (noise) command = 'test "$UMEKO_LOGIN_NOISE_PROBE" = environment_loaded || exit 8; ' + command;
  if (!hang && !noise) {
    command = 'set -e; conda activate ~/test-env; printf "%s\\n" "$CONDA_PREFIX"';
    expected = `${home}/test-env\n`;
    if (!zsh) {
      command += '; module load probe; printf "%s\\n" "$UMEKO_MODULE_PROBE"';
      expected += "module_loaded\n";
    }
    if (nodeVersion) {
      assert.match(nodeVersion, /^v\d+\.\d+\.\d+$/);
      command += `; nvm use --silent ${nodeVersion}; printf "%s\\n" "$NVM_BIN"; node --version`;
      expected += `${home}/.nvm/versions/node/${nodeVersion}/bin\n${nodeVersion}\n`;
    }
  }
  const foreground = await runRemoteProcess(connection, "linux", { argv: ["/bin/bash", "-c", command],
    login: "shell", cwd, timeoutMs: 15_000 });
  assert.equal(foreground.stdout, expected);
  assert.equal(foreground.stderr, "");
  assert.equal(foreground.exitCode, exitCode);
  console.log(JSON.stringify({ host, mode: "foreground", output: foreground.stdout, exitCode }));

  const remote = createRemoteCommands(connection);
  let result = await remote.execute({ command, cwd, yieldMs: 1000 });
  let output = result.output;
  while (result.status === "running") {
    result = await remote.execute({ action: "read", sessionId: result.sessionId, yieldMs: 1000 });
    output += result.output;
  }
  assert.equal(output, expected);
  assert.equal(result.exitCode, exitCode);
  console.log(JSON.stringify({ host, mode: "background", output, exitCode: result.exitCode }));
} finally {
  connection.close();
}
