import { closeSync, constants, existsSync, lstatSync, openSync, readFileSync, readSync, realpathSync, rmSync } from 'node:fs';
import { copyFile, mkdir } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { basename, isAbsolute, join, relative, resolve, win32 } from 'node:path';
import { fileURLToPath } from 'node:url';

const helper = fileURLToPath(new URL('./bin/windows-sandbox/umeko-sandbox.exe', import.meta.url));
const gitFiles = ['bin/bash.exe', 'usr/bin/bash.exe', 'usr/bin/msys-2.0.dll', 'cmd/git.exe', 'ucrt64/bin/git.exe', 'usr/bin/rg.exe'];

function hasGitBash(policy) {
  if (!policy.gitReady || !policy.gitRoot) return false;
  try {
    const lengths = readFileSync(join(policy.gitRoot, '.ready'), 'ascii').trim().split('\n');
    const header = Buffer.alloc(2);
    return lengths.length === gitFiles.length && gitFiles.every((file, index) => {
      const path = join(policy.gitRoot, file);
      const stat = lstatSync(path);
      if (!stat.isFile() || stat.size < 2 || stat.size !== Number(lengths[index])) return false;
      const fd = openSync(path, 'r');
      try { return readSync(fd, header, 0, 2, 0) === 2 && header.toString('ascii') === 'MZ'; }
      finally { closeSync(fd); }
    });
  } catch { return false; }
}

export function createSandboxPreparation({ getPolicy, request, language, platform = process.platform,
  required = policy => policy?.enabled }) {
  let pending;
  let reportedAttempt;
  function settle(error) {
    const current = pending;
    pending = undefined;
    if (error) current?.reject(error);
    else current?.resolve();
  }
  function changed() {
    if (!pending) return;
    const policy = getPolicy();
    if (!required(policy) || hasGitBash(policy)) settle();
    else if (!policy.preparing && policy.preparationError && policy.preparationAttempt > pending.attempt) {
      settle(new Error(policy.preparationError));
    }
  }
  async function wait(signal, { report = false } = {}) {
    let policy = getPolicy();
    while (platform === 'win32' && required(policy) && !hasGitBash(policy)) {
      if (signal?.aborted) throw new Error('aborted');
      let flight = pending;
      if (!flight) {
        flight = pending = { ...Promise.withResolvers(), attempt: policy.preparationAttempt ?? 0 };
        request();
      }
      const result = flight.promise;
      let abort;
      try {
        await (signal ? Promise.race([result, new Promise((_, reject) => {
          abort = () => reject(new Error('aborted'));
          signal.addEventListener('abort', abort, { once: true });
          if (signal.aborted) abort();
        })]) : result);
      } finally { signal?.removeEventListener('abort', abort); }
      policy = getPolicy();
    }
    if (signal?.aborted) throw new Error('aborted');
    let notice;
    if (report && platform === 'win32' && policy?.enabled && Number.isFinite(policy.preparationSeconds)
        && policy.preparationAttempt !== reportedAttempt) {
      reportedAttempt = policy.preparationAttempt;
      const seconds = policy.preparationSeconds.toFixed(1);
      if (language?.()?.startsWith('zh')) {
        notice = policy.preparationFirstUse ? `首次使用沙箱，已准备 Git Bash，用时 ${seconds} 秒。`
          : `已恢复沙箱的 Git Bash，用时 ${seconds} 秒。`;
      } else {
        notice = policy.preparationFirstUse ? `Prepared Git Bash for first use of the Windows sandbox in ${seconds} seconds.`
          : `Restored Git Bash for the Windows sandbox in ${seconds} seconds.`;
      }
    }
    return { policy, notice };
  }
  return { wait, changed, close: () => settle(new Error('aborted')) };
}

function includesPath(root, target) {
  const suffix = relative(root, target);
  return suffix !== '..' && !suffix.startsWith('..\\') && !suffix.startsWith('../') && !isAbsolute(suffix);
}

function isWslBash(file) {
  return /(?:^|\\)(?:System32|Sysnative|SysWOW64|WindowsApps)\\bash\.exe$/i.test(win32.normalize(file));
}

export function resolveOrdinaryBash({ policy, shellPath, getShellConfig, platform = process.platform }) {
  if (platform !== 'win32' || (shellPath && !policy?.preferGitBash)) return getShellConfig(shellPath);
  const git = policy?.ordinaryBash;
  if (git && !isWslBash(git) && existsSync(git)) return getShellConfig(git);
  if (policy?.preferGitBash) {
    throw new Error('Git Bash from Git for Windows is unavailable. Add it to PATH or set the full bash.exe path in Umeko Desktop settings.');
  }
  const config = getShellConfig();
  if (isWslBash(config.shell)) {
    throw new Error('Found only a WSL Bash launcher. Install Git for Windows or set the full Git Bash path in Umeko Desktop settings.');
  }
  return config;
}

export async function resolveLocalBash({ shellPath, getShellConfig, policy, prepareBundle, signal,
  platform = process.platform }) {
  if (platform === 'win32' && policy?.enabled) {
    const { policy: prepared } = await prepareBundle(signal);
    if (prepared?.enabled && hasGitBash(prepared)) {
      return getShellConfig(join(prepared.gitRoot, 'usr', 'bin', 'bash.exe'));
    }
    policy = prepared;
  }
  return resolveOrdinaryBash({ policy, shellPath, getShellConfig, platform });
}

const bashHints = 'Use bash syntax for Unix commands and pipelines on Windows. Prefer available dedicated file tools for file access. If unavailable, search file contents with rg or grep.';
const powershellHints = [
  'Use PowerShell syntax in the powershell tool. For Unix commands and pipelines use the bash tool if available.',
  'Prefer available dedicated file tools for file access.',
  'If dedicated tools are unavailable, match text with Select-String, read the last lines with Get-Content -Tail, and list files with Get-ChildItem.',
  'Read UTF-8 files with Get-Content -Encoding UTF8.',
  'For background Start-Process use -WindowStyle Hidden. Use -LiteralPath for paths with [ or ].',
  'Never read and redirect the same file in one pipeline because it can be emptied with exit code 0.',
  'ConvertTo-Json defaults to depth 2.',
  'In Windows PowerShell 5.1 pass JSON to native programs via a file or use --% with escaped quotes.',
  'Native stdin uses UTF-8 when available. Set $OutputEncoding for legacy code-page tools such as findstr, or enable UTF-8 mode in the receiver.',
].join(' ');
export const POWERSHELL_DISABLED = 'The Agent PowerShell tool is disabled in Umeko Desktop settings.';

export function windowsPowerShellEnabled(policy, platform = process.platform) {
  return platform !== 'win32' || policy?.powerShellEnabled !== false;
}

export function windowsShellHints(name, { platform = process.platform, powerShellEnabled = true } = {}) {
  if (platform !== 'win32') return '';
  if (name === 'bash') return bashHints;
  return name === 'powershell' && powerShellEnabled
    ? `${powershellHints} New text files use UTF-8. In FullLanguage mode, >> and Out-File -Append preserve UTF-16LE files with a BOM. Use Add-Content -LiteralPath to append while keeping the file's encoding.`
    : '';
}

// Prepare a native argv launch. The existing caller continues to own stdio,
// cancellation, and the Windows Job Object or background job record.
export function sandboxCommand({ file, args, cwd, env = process.env, workspace, policy, stdinOpen = false }, {platform = process.platform} = {}) {
  const legacyWslBash = platform === 'win32' && isWslBash(file);
  if (platform === 'win32' && policy?.gitRoot && /(?:^|[\\/])bash(?:\.exe)?$/i.test(file)) {
    const packagedBash = join(policy.gitRoot, 'usr', 'bin', 'bash.exe');
    if ((policy.enabled && !legacyWslBash) ||
        win32.normalize(file).toLowerCase() === win32.normalize(packagedBash).toLowerCase()) {
      // Launch the actual MSYS executable with its own utilities on PATH.
      const pathKey = Object.keys(env).find(key => key.toUpperCase() === 'PATH') || 'PATH';
      env = { ...env, [pathKey]: [join(policy.gitRoot, 'usr', 'bin'), join(policy.gitRoot, 'ucrt64', 'bin'), env[pathKey]]
        .filter(Boolean).join(win32.delimiter) };
      file = packagedBash;
    }
  }
  if (platform !== 'win32' || !policy?.enabled) return { file, args, env, level: 'off' };
  const launcher = policy.launcher || helper;
  if (!existsSync(launcher)) throw new Error('Windows sandbox could not start: the packaged launcher is missing. Use a complete Windows package.');
  if (!policy.home || !policy.temp || !workspace) throw new Error('Windows sandbox could not start: workspace or sandbox storage is missing.');
  const root = realpathSync.native(workspace);
  const directory = realpathSync.native(resolve(root, cwd || root));
  if (!includesPath(root, directory)) {
    throw new Error('Windows sandbox blocked the working directory: start the command inside the current workspace.');
  }
  if ([policy.home, policy.temp, launcher].some(path => includesPath(root, path))) {
    throw new Error('Windows sandbox blocked this workspace because it contains the launcher or sandbox settings. Choose a project folder inside it.');
  }
  const level = policy.elevated ? 'elevated' : 'non-elevated';
  const allowNetwork = policy.allowNetwork || level === 'non-elevated';
  const notice = allowNetwork && !policy.allowNetwork
    ? 'Windows sandbox is running with file-system restrictions. Network blocking is not active until you complete administrator setup in Agent settings.'
    : undefined;
  if (/(?:^|[\\/])wsl(?:\.exe)?$/i.test(file) || legacyWslBash) {
    throw new Error('Windows sandbox blocked the WSL launcher: use Git Bash or Windows PowerShell for this command.');
  }
  return {
    file: launcher,
    args: ['run', policy.home, policy.temp, root, directory, level, allowNetwork ? 'allow' : 'block',
      ...(policy.denyRead ? ['--deny-read', policy.denyRead] : []),
      ...(stdinOpen ? ['--stdin-open'] : []), file, ...args],
    env,
    level,
    allowNetwork,
    notice,
  };
}

const searchPreparationRetries = [100, 350, 800];
const transientSearchErrors = new Set(['EACCES', 'EBUSY', 'EEXIST', 'ENOENT', 'ENOTDIR', 'EPERM']);

export async function prepareSandboxSearch({ file, args, cwd, workspace, policy, bundledBin, signal },
  { platform = process.platform } = {}) {
  if (platform !== 'win32' || !policy?.enabled) return { file, args, cwd };
  // Search launches the packaged executable directly, so it can run while
  // Git Bash is being prepared. The sandbox account may not see the app's
  // install directory, so retain the existing staging into sandbox temp.
  const name = basename(file).replace(/\.exe$/i, '') + '.exe';
  const executable = join(bundledBin, name);
  if (!existsSync(executable)) {
    throw new Error('This Umeko installation is missing its search program. Install a complete Windows package.');
  }
  for (const retryDelay of [...searchPreparationRetries, undefined]) {
    signal?.throwIfAborted();
    const staged = join(policy.temp, 'search-' + randomUUID() + '-' + name);
    const cleanup = () => { try { rmSync(staged, { force: true }); } catch { /* Windows may still have a file handle open. */ } };
    try {
      await mkdir(policy.temp, { recursive: true });
      await copyFile(executable, staged, constants.COPYFILE_EXCL);
    } catch (error) {
      cleanup();
      if (retryDelay !== undefined && transientSearchErrors.has(error.code)) {
        await delay(retryDelay, undefined, { signal });
        continue;
      }
      throw new Error('Umeko could not prepare the Windows search program in its temporary directory.', { cause: error });
    }
    try {
      signal?.throwIfAborted();
      const launch = sandboxCommand({ file: staged, args, cwd: cwd || workspace, workspace, policy }, { platform });
      return { ...launch, args: ['run-search', ...launch.args.slice(1)], cwd: cwd || workspace, windowsHide: true, cleanup };
    } catch (error) {
      cleanup();
      throw error;
    }
  }
}

export function sandboxFailure(level, allowNetwork, output = '') {
  if (level === 'off') return undefined;
  const startup = output.split(/\r?\n/).find(line => line.startsWith('Windows sandbox could not start:'));
  if (startup) return startup;
  if (/couldn.t create signal pipe, Win32 error 5/i.test(output)) {
    return 'Git Bash could not initialize its signal pipe inside the Windows sandbox. Use the PowerShell tool, or set shell to powershell in background_job.';
  }
  if (!allowNetwork && /\b(?:10013|WSAEACCES|ENETUNREACH)\b|could not connect|failed to connect|network is unreachable|connection refused|proxy error|无法连接/i.test(output)) {
    return 'The command could not connect. This Windows sandbox was configured to block network access.';
  }
  if (/permission denied|access (?:is )?denied|unauthorizedaccessexception|\bEACCES\b|拒绝访问|沒有存取權限/i.test(output)) {
    return 'Windows denied access while the sandbox was active. Write files only in the current workspace or the sandbox temp directory. Check the command output for the path.';
  }
  return `Windows sandbox was active (${level}). Writes are limited to the current workspace and sandbox temp directory. Network access was ${allowNetwork ? 'allowed' : 'blocked'}.`;
}
