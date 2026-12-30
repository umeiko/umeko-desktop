// Session capture and replay adapted from OpenAI Codex (Apache-2.0),
// rust-v0.172.0: codex-rs/core/src/shell_snapshot.rs and
// codex-rs/core/src/unified_exec/shell_snapshot.rs. See licenses/codex-NOTICE.txt.
import { execFile } from "node:child_process";
import { lstatSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, win32 } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);
const marker = "\0UMEKO_SHELL_ENV\0";
const captureOptions = { timeout: 10_000, maxBuffer: 2 * 1024 * 1024, windowsHide: true };
const powershellEncoding = "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false);";
const windows = process.platform === "win32";
const reference = /%([^%]+)%/g;
const privateName = /(?:API_KEY|TOKEN|PASSWORD|SECRET|_AK|_SK|_SECRET_KEY)$/i;
const defaults = {
  SystemDrive: "C:", SystemRoot: "%SystemDrive%\\Windows", WINDIR: "%SystemRoot%",
  ComSpec: "%SystemRoot%\\System32\\cmd.exe", ProgramData: "%SystemDrive%\\ProgramData",
  USERPROFILE: "%SystemDrive%\\Users\\Default", LOCALAPPDATA: "%USERPROFILE%\\AppData\\Local",
  APPDATA: "%USERPROFILE%\\AppData\\Roaming", TEMP: "%LOCALAPPDATA%\\Temp", TMP: "%TEMP%",
};
const coreNames = new Map(Object.keys(defaults).map(name => [name.toUpperCase(), name]));
const pathKeys = new Set(["PATH", "PATHEXT", "PSMODULEPATH", "PUBLIC", "ALLUSERSPROFILE",
  "COMMONPROGRAMFILES", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES(X86)", "HOMEPATH", "HOMEDRIVE"]);
const clean = value => value && value.length <= 32767 && !/%[^%]+%/.test(value);

// Partial registry overlays must not introduce absent keys into the snapshot.
export function windowsEnvironment(values, parent = process.env, {
  full = true, expandable = new Set(), resolvedBase = new Set(),
} = {}) {
  const base = new Map(Object.entries(parent).map(([key, value]) => [key.toUpperCase(), value]));
  const merged = new Map(base);
  const rows = new Map();
  for (const [name, value] of Object.entries(values)) {
    if (value === undefined) continue;
    const key = name.toUpperCase();
    rows.set(key, coreNames.get(key) ?? name);
    merged.set(key, String(value));
  }
  const resolving = new Set();
  const invalid = Symbol("invalid expansion");
  let remaining;
  function inherited(key) {
    let value = base.get(key);
    if (!value || value.length > 32767) throw invalid;
    if (!resolvedBase.has(key) && !clean(value)) {
      // Keep the override on the recursion stack while resolving its parent.
      value = resolve(Symbol(key), value);
      if (!clean(value)) throw invalid;
    }
    return value;
  }
  function resolve(key, raw) {
    if (resolving.has(key) || resolving.size >= 16 || raw.length > 32767 || --remaining < 0) throw invalid;
    resolving.add(key);
    try {
      let size = raw.length;
      return raw.replace(reference, (match, name) => {
        const ref = name.toUpperCase();
        if (privateName.test(ref) || !merged.has(ref)) return match;
        const value = ref === key || (resolvedBase.has(ref) && !rows.has(ref))
          ? inherited(ref) : resolve(ref, merged.get(ref));
        size += value.length - match.length;
        if (size > 32767) throw invalid;
        return value;
      });
    } finally {
      resolving.delete(key);
    }
  }
  function expand(key, raw) {
    remaining = 32767;
    try { return resolve(key, raw); }
    catch (error) {
      if (error !== invalid) throw error;
      resolving.add(key);
      try { return inherited(key); }
      catch (failure) {
        if (failure !== invalid) throw failure;
        return raw;
      } finally { resolving.delete(key); }
    }
  }
  const short = new Map();
  for (const [key, name] of coreNames) {
    const pattern = key === "SYSTEMDRIVE" ? /^[A-Za-z]:$/
      : /^(?:[A-Za-z]:[\\/]|\\\\[^\\/?:*"><|\r\n]+\\[^\\/?:*"><|\r\n]+(?:[\\/].*)?$)/;
    // Keep a bounded chain independent of oversized profile and root paths.
    short.set(key, defaults[name].replace(reference, (_, ref) => short.get(ref.toUpperCase())));
    let selected = short.get(key);
    for (const raw of [merged.get(key), base.get(key), defaults[name]]) {
      const value = expand(key, raw ?? "");
      if (clean(value) && pattern.test(value)) {
        selected = value;
        break;
      }
    }
    merged.set(key, selected);
    if (key === "SYSTEMDRIVE") short.set(key, selected);
    if (full) rows.set(key, name);
  }
  return Object.fromEntries(Array.from(rows, ([key, name]) => {
    const raw = merged.get(key);
    const allowed = !coreNames.has(key) && !privateName.test(key) && (pathKeys.has(key) || expandable.has(key));
    return [name, allowed ? expand(key, raw) : raw];
  }));
}
export const blockedShellEnvKey = key =>
  /API_KEY$|ACCESS_TOKEN$|_(AK|SK|SECRET_KEY|SECURITY_TOKEN)$|^NODE_(OPTIONS|PATH)$/i.test(key);
const shellLocalKeys = /^(PWD|OLDPWD|SHLVL|_|BASH_ENV|ENV|UMEKO_(BASH_JOB_HOST|BASH_JOB_SCRIPT))$/i;
const runtimeSessionKeys = /^PI_(SESSION_ID|SESSION_FILE|PROVIDER|MODEL|REASONING_LEVEL)$/;
const windowsApps = entry => /[\\/]Microsoft[\\/]WindowsApps[\\/]?$/i.test(entry);
const pathEntry = entry => entry.trim().replace(/^"(.*)"$/, "$1");
const normalized = entry => win32.normalize(pathEntry(entry)).toLowerCase();
const entries = (path, separator = delimiter) => (path || "").split(separator).map(pathEntry).filter(Boolean);

function executable(path) {
  try { const stat = lstatSync(path); return stat.isFile() || stat.isSymbolicLink(); }
  catch { return false; }
}

function appAlias(path) {
  try { const stat = lstatSync(path); return stat.isSymbolicLink() || stat.size === 0; }
  catch { return false; }
}

export function preferRealExecutables(pathEntries) {
  const ordered = [...pathEntries];
  for (const directory of pathEntries.filter(windowsApps)) {
    let aliases;
    try { aliases = readdirSync(directory).filter(name => /\.exe$/i.test(name) && appAlias(win32.join(directory, name))); }
    catch { continue; }
    const index = ordered.indexOf(directory);
    const lastReal = ordered.reduce((last, candidate, position) => position > index && !windowsApps(candidate) &&
      aliases.some(name => executable(win32.join(candidate, name))) ? position : last, index);
    if (lastReal > index) {
      ordered.splice(index, 1);
      ordered.splice(lastReal, 0, directory);
    }
  }
  return ordered;
}

function setEnv(env, key, value) {
  const name = windows ? Object.keys(env).find(name => name.toLowerCase() === key.toLowerCase()) || key : key;
  env[name] = value;
}

function getEnv(env, key) {
  return env[windows ? Object.keys(env).find(name => name.toLowerCase() === key.toLowerCase()) || key : key];
}

function prefixPath(env, directories) {
  const path = entries(getEnv(env, "PATH"));
  const equal = windows ? normalized : entry => entry;
  const prepend = directories.filter(directory => directory && !path.some(entry => equal(entry) === equal(directory)));
  setEnv(env, "PATH", [...prepend, ...path].join(delimiter));
}

export function parseCapturedEnvironment(stdout) {
  const start = stdout.lastIndexOf(marker);
  if (start < 0 || !stdout.endsWith("\0")) throw new Error("Missing shell environment");
  const environment = Object.create(null);
  for (const item of stdout.slice(start + marker.length).split("\0")) {
    const separator = item.indexOf("=");
    if (separator < 1) continue;
    const key = item.slice(0, separator);
    if (!blockedShellEnvKey(key) && !shellLocalKeys.test(key) && !runtimeSessionKeys.test(key)) {
      setEnv(environment, key, item.slice(separator + 1));
    }
  }
  return environment;
}

const registryScript = powershellEncoding + String.raw`
  $ErrorActionPreference = "Stop"
  function Read-Environment($root, $path) {
    $key = $root.OpenSubKey($path)
    if ($null -eq $key) { throw "Missing environment key" }
    try {
      foreach ($name in $key.GetValueNames()) {
        $kind = switch ($key.GetValueKind($name)) {
          "ExpandString" { "REG_EXPAND_SZ" }
          "String" { "REG_SZ" }
          default { continue }
        }
        if (!$name -or !$kind) { continue }
        $value = $key.GetValue($name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        if ($null -ne $value) { @{ name = $name; value = $value; kind = $kind } }
      }
    } finally { $key.Dispose() }
  }
  $machine = @(Read-Environment ([Microsoft.Win32.Registry]::LocalMachine) 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')
  $user = @(Read-Environment ([Microsoft.Win32.Registry]::CurrentUser) 'Environment')
  [Console]::Write((ConvertTo-Json -Compress -Depth 4 -InputObject @{ machine = $machine; user = $user }))
`;

export async function readWindowsRegistry(shell, env, cwd) {
  const {stdout} = await run(shell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", registryScript],
    { ...captureOptions, cwd, env });
  return JSON.parse(stdout);
}

export function mergeWindowsRegistry({machine, user}, base) {
  function collect(layer) {
    const rows = new Map();
    const expandable = new Set();
    for (const {name, value, kind} of layer) {
      if (!name || blockedShellEnvKey(name)) continue;
      const key = name.toUpperCase();
      if (kind === "REG_EXPAND_SZ") expandable.add(key);
      rows.set(key, [key === "PATH" ? "Path" : name, value]);
    }
    return {rows, expandable};
  }
  const lower = collect(machine), upper = collect(user);
  const context = {...base};
  for (const [key, [, value]] of upper.rows) {
    if (coreNames.has(key) && !lower.rows.has(key)) context[key] = value;
  }
  const resolved = windowsEnvironment(Object.fromEntries(lower.rows.values()), context,
    {full: false, expandable: lower.expandable});
  const parent = {...base};
  for (const [name, value] of Object.entries(resolved)) parent[name.toUpperCase()] = value;
  const path = upper.rows.get("PATH");
  if (resolved.Path && path && !/%PATH%/i.test(path[1])) path[1] = "%PATH%;" + path[1];
  const overrides = windowsEnvironment(Object.fromEntries(upper.rows.values()), parent,
    {full: false, expandable: upper.expandable, resolvedBase: lower.rows});
  const retained = Object.entries(resolved).filter(([name]) => !upper.rows.has(name.toUpperCase()));
  return {...Object.fromEntries(retained), ...overrides};
}

const powershellCapture = powershellEncoding + String.raw`
  $separator = [char]0
  [Console]::Write([string]$separator + "UMEKO_SHELL_ENV" + $separator)
  foreach ($item in [Environment]::GetEnvironmentVariables().GetEnumerator()) {
    [Console]::Write($item.Key + "=" + $item.Value + $separator)
  }
`;

async function findRegisteredPython(env, path, cwd) {
  if (!path.some(directory => windowsApps(directory) && appAlias(win32.join(directory, "python.exe"))) ||
      path.some(directory => !windowsApps(directory) && executable(win32.join(directory, "python.exe")))) return;
  const launcher = path.filter(directory => !windowsApps(directory))
    .map(directory => win32.join(directory, "py.exe")).find(executable);
  if (!launcher) return;
  try {
    // Enumeration prints the registered paths without executing an interpreter or a Store alias.
    const { stdout } = await run(launcher, ["-0p"], { ...captureOptions, cwd, env });
    for (const line of stdout.split(/\r?\n/)) {
      const candidate = line.match(/[A-Za-z]:[\\/].+?python\.exe\s*$/i)?.[0].trim();
      if (candidate && !windowsApps(win32.dirname(candidate)) && executable(candidate)) return win32.dirname(candidate);
    }
  } catch { /* A missing Python launcher must not prevent the shell from starting. */ }
}

async function refreshWindowsEnvironment(base, powerShell, cwd, previousPath, readRegistry) {
  if (!powerShell) return { environment: base, registryPath: previousPath };
  try {
    const values = await readRegistry?.();
    const overlay = values ?? mergeWindowsRegistry(await readWindowsRegistry(powerShell.shell, base, cwd), base);
    const persistent = windowsEnvironment(Object.fromEntries(Object.entries(overlay).filter(([name]) =>
      !blockedShellEnvKey(name) && !shellLocalKeys.test(name) && !runtimeSessionKeys.test(name))), base, {full: false});
    const registryPath = entries(getEnv(persistent, "PATH"));
    const currentPath = new Set(registryPath.map(normalized));
    const path = entries(getEnv(base, "PATH")).filter(directory =>
      !previousPath.has(normalized(directory)) || currentPath.has(normalized(directory)));
    const known = new Set(path.map(normalized));
    path.push(...registryPath.filter(directory => !known.has(normalized(directory))));
    const environment = { ...base };
    for (const [key, value] of Object.entries(persistent)) setEnv(environment, key, value);
    const python = await findRegisteredPython(environment, path, cwd);
    if (python) path.push(python);
    setEnv(environment, "PATH", preferRealExecutables(path).join(";"));
    return { environment, registryPath: currentPath };
  } catch {
    return { environment: base, failed: true };
  }
}

async function capture(shellName, config, env, cwd, prepareCapture) {
  if (!config || config.commandTransport === "stdin") return null;
  let args;
  if (shellName === "powershell") {
    args = ["-NoLogo", "-NonInteractive", "-Command", powershellCapture];
  } else {
    // Git Bash reports PATH in MSYS syntax; convert it before giving it back to Win32.
    const script = String.raw`printf "\0UMEKO_SHELL_ENV\0"; command env -0`;
    const windowsPath = String.raw`; printf "PATH=%s\0" "$(/usr/bin/cygpath -wp "$PATH")"`;
    args = ["--login", "-i", "-c", windows ? script + windowsPath : script];
  }
  try {
    const command = await prepareCapture?.({ file: config.shell, args, env, cwd }) || { file: config.shell, args, env, cwd };
    const childEnv = windows ? windowsEnvironment(command.env, env) : command.env;
    const { stdout } = await run(command.file, command.args, { ...captureOptions, env: childEnv, cwd: command.cwd });
    const result = parseCapturedEnvironment(stdout);
    if (!windows) return result;
    const expanded = windowsEnvironment(result, env);
    setEnv(expanded, "PATH", preferRealExecutables(entries(getEnv(expanded, "PATH"))).join(";"));
    return expanded;
  } catch {
    return null;
  }
}

export function createShellSnapshots({ getShellConfig, getPowerShellConfig, bundledBin, bundledNodeDir,
  cwd = homedir(), prepareCapture, registerCleanup, readRegistry, deferCapture = false }) {
  const sessions = new Map();
  const parents = new Map();
  const snapshotOwner = id => parents.get(id) ?? id;
  let previousPath = new Set();
  let invalidateGen = 0;
  let probeSeq = 0;
  let registrySeq = 0;
  const inherited = () => {
    const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !blockedShellEnvKey(key)));
    return windows ? windowsEnvironment(env, env) : env;
  };
  function refresh(id, shellPath, base = inherited()) {
    const owner = snapshotOwner(id);
    shellPath = id === owner ? shellPath ?? sessions.get(owner)?.shellPath : sessions.get(owner)?.shellPath;
    const generation = invalidateGen;
    const sequence = ++probeSeq;
    const session = { shellPath };
    sessions.set(owner, session);
    const isCurrent = () => sessions.get(owner) === session;
    const fallback = { base, bash: null, powershell: null };
    session.pending = (async () => {
      let failed = false;
      const config = get => {
        try { return get?.(); } catch { failed = true; return null; }
      };
      const bash = config(() => getShellConfig(shellPath));
      const powershell = windows ? config(getPowerShellConfig) : null;
      if (bundledNodeDir) {
        const equal = windows ? normalized : entry => entry.replace(/\/$/, "");
        const path = entries(getEnv(base, "PATH")).filter(entry => equal(entry) !== equal(bundledNodeDir));
        setEnv(base, "PATH", path.join(delimiter));
      }
      const updated = windows ? await refreshWindowsEnvironment(base, powershell, cwd, previousPath, readRegistry) : { environment: base };
      if (!isCurrent()) return fallback;
      const [bashEnv, powerShellEnv] = await Promise.all([
        capture("bash", bash, updated.environment, cwd, prepareCapture),
        capture("powershell", powershell, updated.environment, cwd, prepareCapture),
      ]);
      if (!isCurrent()) return fallback;
      const missed = (shell, env) => shell && shell.commandTransport !== "stdin" && !env;
      if (failed || updated.failed || missed(bash, bashEnv) || missed(powershell, powerShellEnv)) {
        sessions.set(owner, { shellPath });
      } else if (updated.registryPath && generation === invalidateGen && sequence > registrySeq) {
        // Only a newer successful probe can supersede shared registry history.
        previousPath = updated.registryPath;
        registrySeq = sequence;
      }
      return { base: updated.environment, bash: bashEnv, powershell: powerShellEnv };
    })().catch(() => {
      if (isCurrent()) sessions.set(owner, { shellPath });
      return fallback;
    });
    return session.pending;
  }
  function current(id, shellPath) {
    const session = sessions.get(snapshotOwner(id));
    return session?.pending || refresh(id, session?.shellPath ?? shellPath, session?.base);
  }
  function forget(id) {
    parents.delete(id);
    sessions.delete(id);
  }
  // Pi also calls resource cleanup when a restored session is disposed directly.
  registerCleanup?.(forget);
  return {
    invalidate() {
      ++invalidateGen;
      for (const [id, { shellPath }] of sessions) sessions.set(id, { shellPath });
    },
    begin(id, shellPath) {
      if (snapshotOwner(id) !== id) return;
      if (sessions.has(id)) {
        if (sessions.get(id).shellPath === shellPath) return;
        ++invalidateGen;
      }
      // Pin inherited state now, but don't run login profiles for read-only
      // sessions. The first consumer installs a single shared promise.
      if (deferCapture) sessions.set(id, { shellPath, base: inherited() });
      else void refresh(id, shellPath);
    },
    linkChild(id, parentId) {
      const owner = snapshotOwner(parentId);
      if (owner !== id) parents.set(id, owner);
    },
    forget,
    shellPath(id) { return sessions.get(snapshotOwner(id))?.shellPath; },
    async refresh(id, shellPath) {
      ++invalidateGen;
      const data = await refresh(id, shellPath);
      return { bash: data.bash ? "captured" : "inherited",
        ...(windows ? { powershell: data.powershell ? "captured" : "inherited" } : {}) };
    },
    async environment(shellName, id, spawnEnv, shellPath) {
      const data = await current(id, shellPath);
      const env = { ...(data[shellName.toLowerCase()] || data.base) };
      // Only the local command adapter can supply a current session's scratch path.
      for (const key of Object.keys(env)) if (key.toUpperCase() === "UMEKO_SCRATCH_DIR") delete env[key];
      for (const [key, value] of Object.entries(spawnEnv || {})) {
        if (runtimeSessionKeys.test(key)) setEnv(env, key, value);
      }
      prefixPath(env, [bundledBin]);
      if (bundledNodeDir) {
        const path = entries(getEnv(env, "PATH"));
        setEnv(env, "PATH", [...path, bundledNodeDir].join(delimiter));
      }
      return env;
    },
  };
}
