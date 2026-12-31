// Official Codex exec-server v0.172.0 JSON-RPC over a private OpenSSH tunnel.
// Sources at tag rust-v0.172.0: codex-rs/exec-server/README.md,
// codex-rs/exec-server-protocol/src/{protocol,rpc}.rs,
// codex-rs/exec-server/src/client_recovery.rs, codex-rs/websocket-auth/src/lib.rs.
// SSH owns authentication and host identity; Umeko never handles private keys.
import { spawn } from "node:child_process";
import { createReadStream, rmSync } from "node:fs";
import { access, chmod, copyFile, mkdir, mkdtemp, readFile, rename, rmdir, stat, unlink, writeFile } from "node:fs/promises";
import { createHash, randomBytes } from "node:crypto";
import { homedir, tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "node:net";
import { pipeline } from "node:stream/promises";
import { deflateRawSync } from "node:zlib";
import WebSocket from "ws";
import { updateRequest } from "./update-engine.mjs";
import { parseSshTarget, selectSshClient, sshDiagnostic } from "./remote-ssh-client.mjs";
import { releaseLeaseScript, refreshLeaseScript, uploadLeaseScript, withBootstrapLock } from "./remote-bootstrap-lock.mjs";
import { networkProbeUrl, networkTestScript, outboundLabels, remoteForwardStatus, remoteOutbound, serverNetwork } from "./remote-network.mjs";
import { prepareRemoteShellProcess } from "./remote-network-command.mjs";
import { windowsSessionScript } from "./remote-windows-session.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const manifest = JSON.parse(await readFile(join(here, "remote-exec-assets.json"), "utf8"));
const retryable = new Set(["environment/info", "fs/readFile", "fs/readDirectory", "fs/getMetadata", "fs/getMetadataBatch", "fs/canonicalize", "fs/walk", "fs/readBlock", "process/read"]);
const sessionBound = new Set(["fs/readBlock", "fs/writeBlock", "process/read"]);
const quoteSh = value => `'${String(value).replaceAll("'", "'\\''")}'`;
const quotePs = value => `'${String(value).replaceAll("'", "''")}'`;
const exists = async path => access(path).then(() => true, () => false);
const abortError = () => Object.assign(new Error("Remote request cancelled"), { name: "AbortError" });
const connectionError = () => Object.assign(new Error("Remote connection interrupted"), { transport: true });
// ws rejects a frame over maxPayload with WS_ERR_UNSUPPORTED_MESSAGE_LENGTH and
// closes the socket; a peer that finds our message too big closes with 1009.
// Replaying such a request would close the connection again, forever.
const MAX_PAYLOAD_BYTES = 32 * 1024 * 1024;
const payloadLost = (side, alone) => Object.assign(new Error("Remote connection interrupted"), { transport: true, payloadTooLarge: side, alone });
function payloadTooLarge(method, side, limitBytes) {
  const message = side === "reply"
    ? `Remote ${method} reply is larger than the ${limitBytes / (1024 * 1024)} MiB message limit; the request was not retried`
    : `Remote ${method} was closed by the server as a message too big (1009); the request was not retried`;
  return Object.assign(new Error(message), { code: "REMOTE_PAYLOAD_TOO_LARGE" });
}
const fatalSsh = /permission denied|authentication failed|host key verification failed|remote host identification has changed|no matching host key|too many authentication failures|bad configuration|could not resolve hostname|unprotected private key|bad permissions|sign_and_send_pubkey: signing failed|posix_spawnp: no such file/i;
const disconnectedSsh = /connection (?:reset|timed out|closed)|connection to .+ closed by remote host|broken pipe|send\(\) failed,\s*10054|lost connection/i;
const rejectedSsh = /host key verification failed|remote host identification has changed|permission denied \(|no matching host key type found/i;
const retryDelays = [2_000, 4_000, 8_000, 16_000, 32_000, 60_000];
export const DEFAULT_RECONNECT_DELAYS_MS = retryDelays;
const outageTimeoutMs = 10 * 60_000;
const handshakeTimeoutMs = 10_000;
const reverseForwardDenied = "服务器拒绝 SSH 反向转发，无法使用本机网络";
const sshSessionConnected = "服务器不允许 SSH 端口转发，已改为通过 SSH 会话连接";
const sessionChanged = () => Object.assign(new Error("Remote session expired; reopen the process or file handle"), { code: "REMOTE_SESSION_CHANGED" });
function sshFailure(message, stderr, transport, fatal = false) {
  const sshError = sshDiagnostic(stderr);
  return Object.assign(new Error(sshError ? `${message}\n${sshError}` : message), {
    transport, fatal: fatal || fatalSsh.test(sshError), ...(sshError ? { sshError } : {}),
  });
}
// Upload lease (remote-bootstrap-lock.mjs uploadLeaseScript): the uploader
// refreshes it every 20 s; one not refreshed for 90 s is taken over. A waiting
// connection asks again every 5 s.
const UPLOAD_LEASE_REFRESH_MS = 20_000;
const UPLOAD_LEASE_STALE_MS = 90_000;
const UPLOAD_LEASE_POLL_MS = 5_000;
const sleep = (ms, signal) => new Promise((resolve, reject) => {
  if (signal?.aborted) return reject(abortError());
  const abort = () => { clearTimeout(timer); reject(abortError()); };
  const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, ms);
  signal?.addEventListener("abort", abort, { once: true });
});
export function sshArguments(host, options = {}) {
  const { portArgs } = parseSshTarget(host);
  const strictMode = options?.acceptNewHostKey ? "accept-new" : "yes";
  const args = ["-T", "-o", options?.passwordOnly ? "BatchMode=no" : "BatchMode=yes", "-o", `StrictHostKeyChecking=${strictMode}`, "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2"];
  args.push(...portArgs);
  if (options?.passwordOnly) {
    args.push("-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "PubkeyAuthentication=no",
      "-o", "PasswordAuthentication=yes", "-o", "NumberOfPasswordPrompts=1", "-o", "ControlPath=none");
  } else if (typeof options?.identityFile === "string" && options.identityFile.trim()) {
    args.push("-i", options.identityFile.trim(), "-o", "IdentitiesOnly=yes");
  }
  return args;
}

function remoteCommand(platform, script) {
  if (platform !== "windows") return `sh -c ${quoteSh(script)}`;
  // An inline startup command avoids depending on stdin EOF through Windows
  // OpenSSH. Compress the longer listener script to fit cmd.exe's argv limit.
  const payload = deflateRawSync(script).toString("base64");
  const source = `$m=[IO.MemoryStream]::new([Convert]::FromBase64String('${payload}'));` +
    `$d=[IO.Compression.DeflateStream]::new($m,[IO.Compression.CompressionMode]::Decompress);` +
    `$r=[IO.StreamReader]::new($d);try{&([ScriptBlock]::Create($r.ReadToEnd()))}finally{$r.Dispose()}`;
  const command = `powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand ${Buffer.from(source, "utf16le").toString("base64")}`;
  if (command.length > 8191) throw new Error("Remote Windows startup command exceeds the cmd.exe command length limit");
  return command;
}

function sftpPath(value, windows, remote = false) {
  if (/[\r\n]/.test(value)) throw new Error("An SFTP path contains a newline");
  const normalized = windows ? value.replaceAll("\\", "/") : value;
  const absolute = remote && windows && /^[a-z]:\//i.test(normalized) ? `/${normalized}` : normalized;
  return `"${absolute.replaceAll("\\", "\\\\").replaceAll('"', '\\"')}"`;
}

export function discoveryScript(platform, uploadId) {
  if (platform === "windows") return `
$ErrorActionPreference='Stop'
$arch=[System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString().ToLowerInvariant()
if($arch -eq 'amd64'){$arch='x64'}
if($arch -notin @('x64','arm64')){throw 'Unsupported remote architecture'}
$root=Join-Path $HOME '.local/share/umeko/remote-exec/${manifest.version}'
$root=Join-Path $root $arch
$binary=Join-Path $root 'codex-exec-server.exe'
New-Item -ItemType Directory -Force -Path $root | Out-Null
$acl=New-Object System.Security.AccessControl.DirectorySecurity
$acl.SetAccessRuleProtection($true,$false)
$sid=[System.Security.Principal.WindowsIdentity]::GetCurrent().User
$rule=New-Object System.Security.AccessControl.FileSystemAccessRule($sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
$acl.AddAccessRule($rule);Set-Acl -LiteralPath $root -AclObject $acl
$stagedSize=-1
${uploadId ? `$stagedPath=Join-Path $root ${quotePs(`upload-${uploadId}`)}
if(Test-Path -LiteralPath $stagedPath -PathType Leaf){$stagedSize=(Get-Item -LiteralPath $stagedPath).Length}
` : ""}@{arch=$arch;root=$root;binary=$binary;present=(Test-Path -LiteralPath $binary -PathType Leaf);staged=($stagedSize -ge 0);stagedSize=$stagedSize} | ConvertTo-Json -Compress
`;
  return `set -eu
case "$(uname -m)" in x86_64|amd64) arch=x64;; aarch64|arm64) arch=arm64;; *) echo 'Unsupported remote architecture' >&2; exit 1;; esac
root="$HOME/.local/share/umeko/remote-exec/${manifest.version}/$arch"
umask 077; mkdir -p "$root"; chmod 700 "$root"
present=false; [ ! -f "$root/codex-exec-server" ] || present=true
staged=false; staged_size=-1${uploadId ? `; if [ -f "$root/"${quoteSh(`upload-${uploadId}`)} ]; then staged=true; staged_size=$(wc -c < "$root/"${quoteSh(`upload-${uploadId}`)} | tr -d ' '); fi` : ""}
printf '%s\\n' "$arch" "$root" "$root/codex-exec-server" "$present" "$staged" "$staged_size"
`;
}

// State is in a private home directory. Reuse requires the recorded executable
// to own the actual loopback listener, rather than trusting a saved port alone.
export function listenerScript(platform, root, binary) {
  if (platform === "windows") return `
$ErrorActionPreference='Stop'
$root=${quotePs(root)};$binary=${quotePs(binary)}
$statePath=Join-Path $root 'listener.json';$tokenPath=Join-Path $root 'listener.token'
function Owns-Listener([int]$processId,[int]$port){
 $pattern='(?m)^\\s*TCP\\s+127\\.0\\.0\\.1:'+$port+'\\s+0\\.0\\.0\\.0:0\\s+\\S+\\s+'+$processId+'\\s*$'
 return ((& netstat.exe -ano -p tcp | Out-String) -match $pattern)
}
$state=$null
if(Test-Path -LiteralPath $statePath){try{
 $saved=Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
 $proc=Get-Process -Id ([int]$saved.pid) -ErrorAction SilentlyContinue
 if($proc -and $proc.Path -eq $binary -and (Owns-Listener ([int]$saved.pid) ([int]$saved.port)) -and (Test-Path -LiteralPath $tokenPath)){$state=$saved}
}catch{}}
if(!$state){
 # Reuse the native breakaway/hidden-console launch method exercised by
 # remote-command.mjs. CIM/WMI is unavailable to ordinary SSH tokens.
 Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class UmekoRemoteExecutor {
 [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
 struct STARTUPINFO { public int cb; public string reserved, desktop, title; public int x,y,xSize,ySize,xChars,yChars,fill,flags; public short show,reserved2; public IntPtr reservedPtr,input,output,error; }
 [StructLayout(LayoutKind.Sequential)]
 struct PROCESS_INFORMATION { public IntPtr process,thread; public int pid,tid; }
 [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
 static extern bool CreateProcess(string app, StringBuilder command, IntPtr pa, IntPtr ta, bool inherit, uint flags, IntPtr env, string cwd, ref STARTUPINFO startup, out PROCESS_INFORMATION info);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
 public static int Launch(string app, string command, string cwd) {
  STARTUPINFO si = new STARTUPINFO(); si.cb = Marshal.SizeOf(si); si.flags = 1; si.show = 0;
  PROCESS_INFORMATION pi;
  if (!CreateProcess(app, new StringBuilder(command), IntPtr.Zero, IntPtr.Zero, false,
      0x01000210, IntPtr.Zero, cwd, ref si, out pi))
   throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
  CloseHandle(pi.thread); CloseHandle(pi.process); return pi.pid;
 }
}
'@
 $probe=New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback,0);$probe.Start();$port=$probe.LocalEndpoint.Port;$probe.Stop()
 $bytes=New-Object byte[] 32;$rng=[System.Security.Cryptography.RandomNumberGenerator]::Create();$rng.GetBytes($bytes);$rng.Dispose()
 [IO.File]::WriteAllText($tokenPath,[Convert]::ToBase64String($bytes))
 $line='"'+$binary+'" --listen ws://127.0.0.1:'+$port+' --concurrent-requests 16 --ws-auth capability-token --ws-token-file "'+$tokenPath+'"'
 $processId=[UmekoRemoteExecutor]::Launch($binary,$line,$HOME)
 $state=@{pid=$processId;port=$port}
 $ready=$false
 for($i=0;$i -lt 80;$i++){
  if(Owns-Listener $processId $port){$ready=$true;break};Start-Sleep -Milliseconds 100
 }
 if(!$ready){throw 'Remote executor did not open its private listener'}
 [IO.File]::WriteAllText($statePath,($state|ConvertTo-Json -Compress))
}
@{port=$state.port;token=([IO.File]::ReadAllText($tokenPath)).Trim()}|ConvertTo-Json -Compress
`;
  return `set -eu
root=${quoteSh(root)}; binary=${quoteSh(binary)}
umask 077
valid=false
if [ -f "$root/listener.state" ]; then
 read -r pid port < "$root/listener.state"
 case "$pid:$port" in *[!0-9:]*|:*) ;; *)
  if [ "$(readlink "/proc/$pid/exe" 2>/dev/null || true)" = "$binary" ]; then
   # Match the TCP socket inode to this process, including the loopback bind.
   hex=$(printf '%04X' "$port")
   for inode in $(awk -v addr="0100007F:$hex" '$2==addr && $4=="0A" {print $10}' /proc/net/tcp); do
    for fd in "/proc/$pid/fd/"*; do [ "$(readlink "$fd" 2>/dev/null || true)" != "socket:[$inode]" ] || valid=true; done
   done
  fi;; esac
fi
if [ "$valid" != true ] || [ ! -s "$root/listener.token" ]; then
 # Kernel assigns a free port. Read the executor's own startup record, never
 # substitute a different service found by scanning a preferred port.
 od -An -N32 -tx1 /dev/urandom | tr -d ' \\n' > "$root/listener.token"
 : > "$root/listener.log"
 (cd "$HOME"; nohup "$binary" --listen ws://127.0.0.1:0 --concurrent-requests 16 --ws-auth capability-token --ws-token-file "$root/listener.token" > "$root/listener.log" 2>&1 < /dev/null & echo $! > "$root/listener.pid")
 pid=$(cat "$root/listener.pid"); port=''
 i=0; while [ "$i" -lt 80 ]; do
  for fd in "/proc/$pid/fd/"*; do
   inode=$(readlink "$fd" 2>/dev/null | sed -n 's/socket:\\[\\([0-9]*\\)\\]/\\1/p' || true)
   [ -n "$inode" ] || continue
   hex=$(awk -v inode="$inode" '$10==inode && $4=="0A" && $2 ~ /^0100007F:/ {split($2,a,":");print a[2]}' /proc/net/tcp)
   [ -z "$hex" ] || { port=$(printf '%d' "0x$hex"); break; }
  done
  [ -z "$port" ] || break
  kill -0 "$pid" 2>/dev/null || { echo 'Remote executor exited during startup' >&2; exit 1; }
  sleep 0.1; i=$((i+1))
 done
 [ -n "$port" ] || { echo 'Remote executor did not open its private listener' >&2; exit 1; }
 printf '%s %s\\n' "$pid" "$port" > "$root/listener.state"
fi
printf '%s\\n' "$port" "$(cat "$root/listener.token")"
`;
}

export async function downloadReleaseAsset(url, target, { signal, onData, onStart, request = updateRequest } = {}) {
  // Reuse Umeko's maintained proxy/TLS routing; never touch proxy services.
  const response = await request(url, { signal });
  if (response.statusCode !== 200) { response.resume(); throw new Error(`Release download failed (${response.statusCode})`); }
  onStart?.(Number(response.headers?.["content-length"]) || 0);
  const digest = createHash("sha256"), chunks = [];
  for await (const chunk of response) { digest.update(chunk); chunks.push(chunk); onData?.(chunk.length); }
  // Authorized product hash; only download admission checks bytes once.
  if (digest.digest("hex") !== target.sha256) throw Object.assign(new Error("Official exec-server release digest mismatch"), { fatal: true });
  await writeFile(target.temporary, Buffer.concat(chunks), { mode: 0o600 });
}

// A missing executor download is retried once after the first reconnect
// delay. The whole step (every attempt and the wait between them) ends once
// no byte of the asset has arrived for ASSET_STALL_TIMEOUT_MS, the updater's
// own idle limit (update-engine.mjs requestOnRoute, req.setTimeout(60000)).
// Each received chunk restarts that limit, so a slow download that keeps
// receiving data finishes, while an unreachable release server ends in a
// clear error instead of repeated per-hop timeouts.
export const ASSET_DOWNLOAD_RETRY_DELAYS_MS = retryDelays.slice(0, 1);
export const ASSET_STALL_TIMEOUT_MS = 60_000;
// Progress reaches the connection state at most once per interval, the same
// cadence as the updater's download progress (update-engine.mjs).
export const ASSET_PROGRESS_INTERVAL_MS = 1_000;
const assetDownloads = new Map();

// fs.access(W_OK) does not read Windows ACLs (Node.js fs.access docs), so a
// folder whose ACL denies writing passes it. Creating and removing a file is
// the check that matches the final write of the downloaded asset.
async function ensureWritableFolder(folder) {
  await mkdir(folder, { recursive: true });
  const probe = join(folder, `.write-check-${randomBytes(6).toString("hex")}`);
  await writeFile(probe, "", { flag: "wx" });
  await unlink(probe).catch(() => {});
}

async function fileSha256(file) {
  const hash = createHash("sha256");
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  return hash.digest("hex");
}

export async function remoteExecAsset(platform, arch, options = {}) {
  const key = `${platform}-${arch}`;
  const asset = manifest.assets[key];
  if (!asset) throw new Error("Unsupported remote architecture");
  const sha256 = options.assetSha256 ?? asset.sha256;
  const managedMap = options.managedAssets || (typeof options.getManagedAssetPaths === "function" ? options.getManagedAssetPaths() : null);
  const managedPath = managedMap && typeof managedMap[key] === "string" ? managedMap[key] : "";
  if (managedPath && await exists(managedPath) && await fileSha256(managedPath).catch(() => "") === sha256) {
    return managedPath;
  }
  const capRoot = options.localCapabilitiesRoot ?? (typeof options.getLocalCapabilitiesRoot === "function" ? options.getLocalCapabilitiesRoot() : "") ?? process.env.UMEKO_LOCAL_CAPABILITIES_ROOT ?? "";
  if (capRoot) {
    const catalogVersion = manifest.catalogVersion || String(manifest.version || "").replace(/^rust-v/, "");
    const libraryAsset = join(capRoot, "engines", `remote-engine-${key}`, catalogVersion, "all", asset.name);
    if (await exists(libraryAsset) && await fileSha256(libraryAsset).catch(() => "") === sha256) {
      return libraryAsset;
    }
  }
  const packaged = join(options.assetsDir || join(here, "remote-exec-assets"), asset.name);
  if (await exists(packaged)) return packaged;
  const cache = options.cacheDir || join(process.env.LOCALAPPDATA || process.env.XDG_CACHE_HOME || join(homedir(), ".cache"), "Umeko", "remote-exec", manifest.version);
  const target = join(cache, asset.name);
  // A cached file may have been placed by hand (the failure text asks for
  // that) or left incomplete; only a file with the release digest is used.
  // Any other file is removed and downloaded again, and the user is told.
  let discarded = false;
  if (await exists(target)) {
    if (await fileSha256(target).catch(() => "") === sha256) return target;
    await unlink(target).catch(() => {});
    discarded = true;
  }
  const requireManaged = options.requireManagedAsset === true
    || (typeof options.shouldRequireManagedAsset === "function" && options.shouldRequireManagedAsset());
  if (requireManaged) {
    const archLabel = `${platform === "windows" ? "Windows" : "Linux"} ${arch === "arm64" ? "ARM64" : "x64"}`;
    const sizeText = asset.bytes ? `（约 ${Math.max(1, Math.round(asset.bytes / 1048576))} MB）` : "";
    throw Object.assign(
      new Error(`检测到远程服务器架构为 ${archLabel}，需先下载对应的远程工作区引擎${sizeText}后再连接。`),
      {
        code: "REMOTE_ENGINE_REQUIRED",
        transport: false,
        missingEngine: {
          assetId: `remote-engine-${key}`,
          targetPlatform: key,
          label: archLabel,
          asset: asset.name,
          bytes: asset.bytes || 0,
        },
      },
    );
  }
  // Every caller waiting on the same file sees its progress; the download
  // itself runs once.
  const joined = assetDownloads.get(target);
  if (joined) {
    if (options.onProgress) joined.listeners.add(options.onProgress);
    try { return await joined.promise; }
    finally { joined.listeners.delete(options.onProgress); }
  }
  const listeners = new Set(options.onProgress ? [options.onProgress] : []);
  const promise = (async () => {
    // Check before a download that can take many minutes on a slow link,
    // not when its result is written at the end.
    try { await ensureWritableFolder(cache); }
    catch (error) {
      throw Object.assign(new Error(`本机缓存目录 ${cache} 无法写入（${error.code || error.message}），无法下载远程组件 ${asset.name}。请检查该目录的写入权限后重新连接。`), {
        code: "REMOTE_ASSET_DOWNLOAD", transport: false, asset: asset.name, cacheDir: cache, unwritable: true,
      });
    }
    const downloadBase = (manifest.downloadBaseUrl || `https://github.com/umeiko/umeko-desktop/releases/download/${manifest.releaseTag || "remote-engine"}`).replace(/\/+$/, "");
    const url = `${downloadBase}/${asset.name}`;
    const fetchAsset = options.downloadAsset ?? downloadReleaseAsset;
    const delays = options.assetRetryDelaysMs ?? ASSET_DOWNLOAD_RETRY_DELAYS_MS;
    const stallMs = options.assetStallTimeoutMs ?? ASSET_STALL_TIMEOUT_MS;
    const step = new AbortController();
    let stalled = false, timer;
    const restart = () => {
      clearTimeout(timer);
      timer = setTimeout(() => { stalled = true; step.abort(abortError()); }, stallMs);
    };
    const cancel = () => step.abort(abortError());
    options.signal?.addEventListener("abort", cancel, { once: true });
    const failure = error => {
      const reason = stalled ? `${Math.round(stallMs / 1000)} 秒内没有收到数据` : error.message || String(error);
      return Object.assign(new Error(`下载远程组件 ${asset.name} 失败：${reason}。可将该文件放到本机缓存目录 ${cache} 后重新连接。`), {
        code: "REMOTE_ASSET_DOWNLOAD", transport: false, asset: asset.name, cacheDir: cache, stalled,
      });
    };
    const progressMs = options.assetProgressIntervalMs ?? ASSET_PROGRESS_INTERVAL_MS;
    let received = 0, total = 0, reportedAt = 0;
    const report = force => {
      const now = Date.now();
      if (!force && now - reportedAt < progressMs) return;
      reportedAt = now;
      const progress = { asset: asset.name, cacheDir: cache, received, total, ...(discarded ? { discarded: true } : {}) };
      for (const listener of listeners) { try { listener(progress); } catch {} }
    };
    const onStart = size => { received = 0; total = size; report(true); };
    const onData = size => { received += size; restart(); report(false); };
    // The failure text tells the user to place the file in the cache folder.
    // A file placed there while a slow download is still running is used at
    // once instead of after the download ends.
    // It is used only once its size has stayed the same for one interval and
    // its digest matches, so a copy still in progress is not taken.
    let placed = false, checking = false, seen = "", rejected = "";
    const watch = setInterval(async () => {
      if (placed || checking) return;
      checking = true;
      try {
        const info = await stat(target).catch(() => null);
        const key = info ? `${info.size}:${info.mtimeMs}` : "";
        if (!info || key !== seen) { seen = key; return; }
        if (key === rejected) return;
        if (await fileSha256(target) === sha256) { placed = true; step.abort(abortError()); }
        else rejected = key;
      } catch {} finally { checking = false; }
    }, progressMs);
    restart();
    if (discarded) report(true);
    try {
      for (let attempt = 0; ; attempt++) {
        const temporary = `${target}.${randomBytes(6).toString("hex")}.download`;
        try {
          await fetchAsset(url, { ...asset, sha256, temporary }, { signal: step.signal, onData, onStart });
          await rename(temporary, target);
          return target;
        } catch (error) {
          // Never wait on cleanup before reporting: fs calls share libuv's
          // thread pool with DNS lookups that may still be pending.
          unlink(temporary).catch(() => {});
          if (placed) return target;
          if (stalled) throw Object.assign(failure(error), { attempts: attempt + 1 });
          if (error.fatal || error.name === "AbortError" || options.signal?.aborted) throw error;
          if (attempt >= delays.length) throw Object.assign(failure(error), { attempts: attempt + 1 });
        }
        try { await (options.reconnectSleep ?? sleep)(delays[attempt], step.signal); }
        catch (error) {
          if (placed) return target;
          if (stalled) throw Object.assign(failure(error), { attempts: attempt + 1 });
          throw error;
        }
      }
    } finally {
      clearTimeout(timer);
      clearInterval(watch);
      options.signal?.removeEventListener("abort", cancel);
    }
  })().finally(() => assetDownloads.delete(target));
  assetDownloads.set(target, { promise, listeners });
  return promise;
}

export class RemoteRpcError extends Error {
  constructor(error) { super(error.message || "Remote RPC failed"); this.name = "RemoteRpcError"; this.code = error.code; this.data = error.data; }
}

function checkedSshCommand(command) {
  const args = typeof command === "string" ? [command] : command;
  if (!Array.isArray(args) || !args.length || args.some(value => typeof value !== "string" || !value)) throw new Error("Invalid SSH command");
  return args;
}


function watchLocalForward(localPort, remotePort) {
  const request = "Connection to port " + localPort + " forwarding to 127.0.0.1 port " + remotePort + " requested.";
  let resolve;
  const outcome = new Promise(done => { resolve = done; });
  let settled, waitingForChannel = false, channel, partial = "";
  function finish(refused) {
    if (settled !== undefined) return;
    settled = refused;
    resolve(refused);
  }
  return {
    feed(data) {
      if (settled !== undefined) return;
      const lines = (partial + data).split(/\r?\n/);
      partial = lines.pop().slice(-8192);
      for (const line of lines) {
        if (line.includes(request)) {
          waitingForChannel = true;
          continue;
        }
        const opened = /^debug1: channel (\d+): new (?:\[direct-tcpip\]|direct-tcpip \[direct-tcpip\])(?:\s|$)/.exec(line);
        if (waitingForChannel && opened) {
          channel = opened[1];
          waitingForChannel = false;
        }
        const failed = /^channel (\d+): open failed: (.*)/.exec(line);
        if (failed && failed[1] === channel) finish(/^administratively prohibited(?:[:\s]|$)/.test(failed[2]));
      }
    },
    finish,
    async refusedBefore(deadline) {
      if (settled !== undefined) return settled;
      const remaining = deadline - Date.now();
      if (remaining <= 0) return false;
      let timer;
      try {
        return await Promise.race([outcome, new Promise(done => { timer = setTimeout(done, remaining, false); })]);
      } finally {
        clearTimeout(timer);
      }
    },
  };
}

function sshSessionScript(platform, port, marker) {
  if (platform === "windows") return windowsSessionScript(port, marker);
  const script = [
    'exec 3<>"/dev/tcp/127.0.0.1/$1" || exit',
    'reader= writer= stopped=',
    'stop_copies() {',
    '  local pid',
    '  for pid in "$reader" "$writer"; do',
    '    [ -z "$pid" ] || kill "$pid" 2>/dev/null || :',
    '  done',
    '}',
    'trap \'stopped=1; stop_copies\' USR1 HUP INT TERM',
    'trap \'trap "" USR1; stop_copies; wait 2>/dev/null || :\' EXIT',
    'copy_stream() {',
    '  local child= interrupted=',
    '  trap \'interrupted=1; [ -z "$child" ] || kill "$child" 2>/dev/null || :\' TERM',
    '  cat <&0 &',
    '  child=$!',
    '  [ -z "$interrupted" ] || kill "$child" 2>/dev/null || :',
    '  wait "$child" || :',
    '  if [ -n "$interrupted" ]; then',
    '    wait "$child" 2>/dev/null || :',
    '  else',
    '    kill -USR1 "$$" 2>/dev/null || :',
    '  fi',
    '}',
    'printf "%s\\n" "$2"',
    "exec 4<&0",
    "copy_stream <&3 &",
    "reader=$!",
    "copy_stream <&4 >&3 &",
    "writer=$!",
    '[ -n "$stopped" ] || wait || :',
  ].join("\n");
  return [
    "if command -v bash >/dev/null 2>&1; then exec bash -pc " + quoteSh(script) + " sh " + port + " " + quoteSh(marker) + "; fi",
    // Netcat has no portable connected signal. Its first line is the
    // WebSocket server's HTTP status line, which must be forwarded verbatim.
    "nc 127.0.0.1 " + port + ' | { IFS= read -r status || exit 1; printf "%s\\n%s\\n" ' +
      quoteSh(marker) + ' "$status"; exec cat; }',
  ].join("\n");
}

function attachSessionStream(child, socket, marker) {
  const boundary = Buffer.from(marker + "\n", "ascii");
  let partial = Buffer.alloc(0);
  const handleSetup = bytes => {
    const buffered = Buffer.concat([partial, bytes]);
    const end = buffered.indexOf(boundary);
    if (end < 0) {
      partial = buffered.subarray(-boundary.length + 1);
      return;
    }
    child.stdout.off("data", handleSetup);
    const payload = buffered.subarray(end + boundary.length);
    if (payload.length && !socket.write(payload)) {
      child.stdout.pause();
      socket.once("drain", () => child.stdout.pipe(socket));
    } else {
      child.stdout.pipe(socket);
    }
  };
  socket.on("error", () => {});
  socket.once("close", () => child.kill());
  child.once("error", () => socket.destroy());
  child.once("close", () => socket.destroy());
  child.stdin.on("error", () => socket.destroy());
  child.stdout.on("data", handleSetup);
  socket.pipe(child.stdin);
}

export class RemoteConnection {
  constructor(config, options = {}) {
    if (!config || !["windows", "linux"].includes(config.platform)) throw new Error("Remote platform must be windows or linux");
    this.target = parseSshTarget(config.host);
    this.config = { ...config }; this.options = options;
    const command = options.sshCommand;
    this.sshCommand = command === undefined ? null : checkedSshCommand(command);
    this.sshClient = this.sshCommand?.[0];
    this.state = "disconnected"; this.sessionId = null; this.sessionGeneration = 0;
    this.closed = false; this.nextId = 1; this.pending = new Map(); this.children = new Set(); this.controller = new AbortController();
    this.waiters = new Set();
    this.networkMode = "auto";
    this.networkRevision = 0;
  }

  _state(state, detail = {}) {
    this.state = state;
    this.options.onState?.(state, { ...detail, ...(this.sshClient ? { sshClient: this.sshClient } : {}),
      ...(state === "connected" && this.networkStatus ? { networkStatus: this.networkStatus } : {}) });
  }

  _progress(phase, percent, extra = {}) {
    const details = this.outageStartedAt === undefined ? {} : this._outageDetails();
    const clamped = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
    this._state(this.state === "reconnecting" ? "reconnecting" : "connecting", {
      ...details,
      progress: { phase, percent: clamped, ...extra },
    });
  }

  commandProxyPort() {
    return this.networkStatus?.port;
  }

  refreshNetwork() {
    this.networkRevision++;
    if (this.state === "connected" && !this.connecting && !this.closed) {
      this._drop();
      this._lost();
    }
  }

  async setNetworkMode(mode, signal) {
    signal?.throwIfAborted();
    if (this.useSshSession && mode === "on") return serverNetwork(reverseForwardDenied);
    if (this.networkMode !== mode) {
      this.networkMode = mode;
      this.refreshNetwork();
    }
    await this.waitForReady(signal);
    if (this.useSshSession && mode === "on") return serverNetwork(reverseForwardDenied);
    return this.networkStatus ?? serverNetwork();
  }

  async testNetwork(url, signal) {
    await this.waitForReady(signal);
    const script = networkTestScript(this.config.platform, url, this.commandProxyPort());
    return await this._ssh(script, { timeout: 15_000 }) === "reachable";
  }

  async _networkRoute() {
    const config = this.options.getNetworkConfig?.();
    if (!config) return;
    if (config.enabled === false || this.networkMode === "off") {
      this.networkStatus = serverNetwork("本机网络共享已关闭");
      return;
    }
    if (this.networkMode === "auto") {
      const probe = networkTestScript(this.config.platform, networkProbeUrl, undefined, true);
      if (await this._ssh(probe, { timeout: 15_000 }) === "reachable") {
        this.networkStatus = serverNetwork();
        return;
      }
    }
    try { return await remoteOutbound(config, this.sshEnv, this.controller.signal); }
    catch {
      if (this.closed) throw abortError();
      this.networkStatus = serverNetwork("本机代理无法启动或代理地址无效");
    }
  }

  async _selectSsh() {
    if (this.config.passwordOnly) {
      this.askpass?.close();
      this.askpass = undefined;
      const readPassword = () => this.options.getPassword?.(this.controller.signal);
      if (!await readPassword()) throw Object.assign(new Error("请在「选择工作目录 → 远程」中重新输入 SSH 登录密码。"),
        { code: "REMOTE_AUTH_REQUIRED", fatal: true });
      if (this.closed) throw abortError();
      // Do not retain a stale password in an active tunnel after sign-in changes.
      this.askpass = await createAskpass(readPassword);
      if (this.closed) { this.askpass.close(); throw abortError(); }
    }
    if (this.options.sshCommand !== undefined) return;
    // The fault injector forwards the selected real client and never chooses it.
    const wrapper = this.options.sshWrapper === undefined ? null : checkedSshCommand(this.options.sshWrapper);
    const env = await this.options.getSshEnvironment?.() ?? process.env;
    this.sshClient = await selectSshClient(this.config.host, { env });
    if (this.closed) throw abortError();
    this.sshCommand = wrapper || [this.sshClient];
    this.sshEnv = wrapper ? { ...env, UMEKO_REAL_SSH: this.sshClient,
      UMEKO_SSH_TEST_CONTROL: process.env.UMEKO_SSH_TEST_CONTROL } : env;
    this._state(this.state, this.outageStartedAt === undefined ? {} : this._outageDetails());
  }

  _spawn(args, binaryStdout = false) {
    return this._spawnClient(this.sshCommand[0], [...this.sshCommand.slice(1), ...sshArguments(this.config.host, this.config), ...args], this.sshEnv, binaryStdout);
  }

  _spawnClient(executable, args, env, binaryStdout = false) {
    if (this.config.passwordOnly) env = this.askpass.environment(env ?? process.env);
    const child = spawn(executable, args, { env, windowsHide: true, stdio: ["pipe", "pipe", "pipe"] });
    child.stdin.on("error", () => {}); // Exit diagnostics are collected from stderr.
    if (!binaryStdout) child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    this.children.add(child); child.once("exit", () => this.children.delete(child));
    return child;
  }

  async _ssh(script, { inputFile, timeout = 30_000, onBytes } = {}) {
    if (this.closed) throw abortError();
    const streamScript = !inputFile && process.platform !== "win32" && this.config.platform === "linux";
    const child = this._spawn([...(inputFile || streamScript ? [] : ["-n"]), this.target.host,
      streamScript ? "sh -s" : remoteCommand(this.config.platform, script)]);
    return this._readChild(child, { inputFile, inputText: streamScript ? `${script}\n` : undefined, timeout, label: "SSH command", onBytes });
  }

  async _readChild(child, { inputFile, inputText, timeout, label, sftp = false, onBytes }) {
    let output = "", diagnostics = "";
    const result = new Promise((resolve, reject) => {
      const cleanup = () => { clearTimeout(timer); this.controller.signal.removeEventListener("abort", abort); };
      const timer = setTimeout(() => {
        cleanup();
        child.kill();
        const fatal = rejectedSsh.test(sshDiagnostic(diagnostics));
        reject(sshFailure(`${label} timed out`, diagnostics, !fatal, fatal));
      }, timeout);
      const abort = () => { cleanup(); child.kill(); reject(abortError()); };
      this.controller.signal.addEventListener("abort", abort, { once: true });
      child.stdout.on("data", data => { output += data; if (output.length > 1024 * 1024) child.kill(); });
      child.stderr.on("data", data => { diagnostics = (diagnostics + data).slice(-8192); });
      child.once("error", error => { cleanup(); reject(sshFailure(`Unable to start ${label}`, error.message, false, true)); });
      child.once("close", code => {
        cleanup();
        if (code === 0) resolve(output.trim());
        else {
          // SFTP builds do not all report the SSH child's exit as numeric 255.
          const sshError = sshDiagnostic(diagnostics);
          const disconnected = !rejectedSsh.test(sshError) && (code === 255 || sftp && disconnectedSsh.test(sshError));
          // Stdout can contain the listener bearer. Publish only bounded stderr.
          reject(sshFailure(`${label} failed (exit ${code ?? "signal"})`, diagnostics, disconnected, !disconnected));
        }
      });
    });
    // The upload and child can fail independently; attach a handler immediately
    // while streaming so a remote exit cannot become an unhandled rejection.
    result.catch(() => {});
    if (inputFile) {
      try {
        const stream = createReadStream(inputFile);
        if (typeof onBytes === "function") {
          let sent = 0, lastAt = 0;
          stream.on("data", chunk => {
            sent += chunk.length;
            const now = Date.now();
            if (now - lastAt >= 200) { lastAt = now; onBytes(sent); }
          });
          stream.on("end", () => { onBytes(sent); });
        }
        await pipeline(stream, child.stdin);
      }
      catch { child.kill(); const error = await result.then(() => null, failure => failure); throw error || new Error("Unable to upload the official remote executor"); }
    } else child.stdin.end(inputText);
    return result;
  }

  async _sftpUpload(inputFile, destination, { timeout, resume }) {
    const windowsClient = process.platform === "win32";
    const executable = join(dirname(this.sshClient), windowsClient ? "sftp.exe" : "sftp");
    if (!await exists(executable)) throw new Error(`OpenSSH SFTP is missing next to ${this.sshClient}`);
    const folder = await mkdtemp(join(tmpdir(), "umeko-sftp-"));
    const batch = join(folder, "upload.sftp");
    try {
      const put = resume ? "put -a" : "put";
      await writeFile(batch, `${put} ${sftpPath(inputFile, windowsClient)} ${sftpPath(destination, this.config.platform === "windows", true)}\n`, { mode: 0o600 });
      // -b adds BatchMode=yes. OpenSSH takes the first value, so override it first.
      const child = this._spawnClient(executable, [...sshArguments(this.config.host, this.config).slice(1), "-b", batch, "-S", this.sshClient, this.target.host], this.sshEnv);
      await this._readChild(child, { timeout, label: "OpenSSH SFTP upload", sftp: true });
    } finally {
      await unlink(batch).catch(() => {});
      await rmdir(folder).catch(() => {});
    }
  }

  // A retry after a failed install step finds this connection's staging file
  // already complete. OpenSSH sftp refuses to resume onto a destination that is
  // the same size or larger (sftp-client.c do_upload: "destination file same
  // size or larger"), so resuming is only for a shorter file; a complete one is
  // used when its digest matches, anything else is uploaded again from the start.
  async _stagedUpload(asset, temporary, info) {
    if (info.staged !== true) return "fresh";
    if (typeof info.stagedSize !== "number") return "resume";
    const size = (await stat(asset)).size;
    if (info.stagedSize < size) return "resume";
    if (info.stagedSize === size) {
      const command = this.config.platform === "windows"
        ? `$ErrorActionPreference='Stop';(Get-FileHash -Algorithm SHA256 -LiteralPath ${quotePs(temporary)}).Hash.ToLowerInvariant()`
        : `sha256sum ${quoteSh(temporary)} | cut -d ' ' -f 1`;
      let remote = "";
      try { remote = (await this._ssh(command)).trim().toLowerCase(); }
      catch (error) { if (error.transport || error.name === "AbortError") throw error; }
      if (remote && remote === await fileSha256(asset)) return "complete";
    }
    return "fresh";
  }

  async _bootstrap() {
    const sftp = process.platform === "win32" || this.config.platform === "windows";
    // A connection owns its staging name across retries. Other sessions use
    // different names, so their partial uploads cannot be mistaken for ours.
    const uploadId = sftp ? (this.sftpUploadId ||= randomBytes(6).toString("hex")) : undefined;
    const discover = async () => {
      const infoText = await this._ssh(discoveryScript(this.config.platform, uploadId));
      if (this.config.platform === "windows") return JSON.parse(infoText);
      const [arch, root, binary, present, staged, stagedSize] = infoText.split(/\r?\n/);
      return { arch, root, binary, present: present === "true", staged: staged === "true",
        ...(stagedSize !== undefined && /^-?\d+$/.test(stagedSize) ? { stagedSize: Number(stagedSize) } : {}) };
    };
    const info = await discover();
    // The desktop service and each Pi session connect from their own process
    // with their own connection. Only the holder of the server's upload lease
    // uploads; the others wait until the executor is installed.
    if (!info.present) {
      const owner = uploadId || randomBytes(6).toString("hex");
      if (await this._acquireUploadLease(info, owner) === "acquired") {
        const refresh = setInterval(() => {
          this._ssh(refreshLeaseScript(this.config.platform, info.root, owner), { timeout: 30_000 }).catch(() => {});
        }, this.options.uploadLeaseRefreshMs ?? UPLOAD_LEASE_REFRESH_MS);
        refresh.unref?.();
        let installed = false;
        try { await this._install(info, uploadId, sftp, owner); installed = true; }
        finally {
          clearInterval(refresh);
          // A failed upload frees the lease for the next attempt at once; if
          // this command fails too, the lease goes stale.
          if (!installed) await this._ssh(releaseLeaseScript(this.config.platform, info.root, owner), { timeout: 30_000 }).catch(() => {});
        }
      }
    }
    this.sftpUploadId = undefined;
    this._progress("start", 84);
    const listener = await this._ssh(withBootstrapLock(this.config.platform, info.root,
      listenerScript(this.config.platform, info.root, info.binary)), { timeout: 120_000 });
    let result;
    if (this.config.platform === "windows") result = JSON.parse(listener);
    else { const [port, token] = listener.split(/\r?\n/); result = { port: Number(port), token }; }
    if (!Number.isInteger(result.port) || result.port < 1 || result.port > 65535 || !/^[A-Za-z0-9+/=_-]{32,128}$/.test(result.token)) throw Object.assign(new Error("Invalid private executor listener"), { fatal: true });
    this._progress("tunnel", 92);
    return result;
  }

  // Takes the upload lease under the server bootstrap lock, or waits while
  // another connection holds a fresh one. Returns "present" once the executor
  // is installed, "acquired" when this connection uploads.
  async _acquireUploadLease(info, owner) {
    const stale = Math.round((this.options.uploadLeaseStaleMs ?? UPLOAD_LEASE_STALE_MS) / 1000);
    for (;;) {
      const outcome = (await this._ssh(withBootstrapLock(this.config.platform, info.root,
        uploadLeaseScript(this.config.platform, info.root, info.binary, owner, stale)), { timeout: 90_000 })).trim().split(/\r?\n/).pop();
      if (outcome === "present" || outcome === "acquired") return outcome;
      if (outcome !== "wait") throw new Error(`Unexpected upload lease reply: ${outcome}`);
      await sleep(this.options.uploadLeasePollMs ?? UPLOAD_LEASE_POLL_MS, this.controller.signal);
    }
  }

  async _install(info, uploadId, sftp, owner) {
    const assetId = `remote-engine-${this.config.platform}-${info.arch}`;
    const managedMap = this.options.managedAssets || (typeof this.options.getManagedAssetPaths === "function"
      ? this.options.getManagedAssetPaths() : null);
    const capRoot = this.options.localCapabilitiesRoot || (typeof this.options.getLocalCapabilitiesRoot === "function"
      ? this.options.getLocalCapabilitiesRoot() : "") || process.env.UMEKO_LOCAL_CAPABILITIES_ROOT || "";
    // Packaged/cache fallback executors have no removable managed asset. Only
    // a configured managed map or capability root needs an occupancy lease.
    const leaseRequired = Boolean(managedMap?.[`${this.config.platform}-${info.arch}`] || capRoot);
    let localLease;
    if (leaseRequired && typeof this.options.acquireRuntimeLease === "function") {
      const reply = await this.options.acquireRuntimeLease({
        capability: "remote-engine", assetId,
      });
      if (!reply || reply.ok === false) throw new Error(reply?.error || "Unable to reserve the local remote engine");
      localLease = reply.result && typeof reply.result === "object" ? reply.result : reply;
      // No managed copy means the normal packaged/cache fallback remains
      // available and has no live install path to protect.
      if (!localLease.leaseId && !localLease.unmanaged) throw new Error("Remote engine lease response is missing leaseId");
    }
    let temporary;
    try {
      this.controller.signal.throwIfAborted();
      const key = `${this.config.platform}-${info.arch}`;
      const paths = localLease ? {
        managedAssets: localLease.unmanaged ? {} : {[key]: localLease.paths.asset},
        localCapabilitiesRoot: "",
      } : {};
      temporary = await this._uploadAsset(info, uploadId, sftp, paths);
    } finally {
      if (localLease?.leaseId) {
        await this.options.releaseRuntimeLease({leaseId: localLease.leaseId}).catch(() => {});
      }
    }
    await this._installUploaded(info, temporary, owner);
  }

  async _uploadAsset(info, uploadId, sftp, paths) {
    const details = () => this.outageStartedAt === undefined ? {} : this._outageDetails();
    let downloading = false;
    const asset = await remoteExecAsset(this.config.platform, info.arch, { ...this.options, ...paths, signal: this.controller.signal,
      onProgress: download => { downloading = true; this._state(this.state, { ...details(), download }); } });
    // The asset is ready (downloaded or placed by hand): the status goes back
    // to connecting and preparing while it is uploaded and started.
    if (downloading) this._state(this.state, details());
    const temporary = `${info.root}/upload-${uploadId || randomBytes(6).toString("hex")}`;
    // First deployment can take minutes over a jump host. This is a single
    // scoped transfer, not a background retry or a server-wide operation.
    const timeout = 30 * 60_000;
    const totalBytes = await stat(asset).then(infoStat => infoStat.size, () => 0);
    if (sftp) {
      const upload = await this._stagedUpload(asset, temporary, info);
      if (upload !== "complete") {
        this._progress("upload", 35, { sent: 0, total: totalBytes });
        await this._sftpUpload(asset, temporary, { timeout, resume: upload === "resume" });
        this._progress("upload", 72, { sent: totalBytes, total: totalBytes });
      }
    } else {
      this._progress("upload", 20, { sent: 0, total: totalBytes });
      await this._ssh(`umask 077; cat > ${quoteSh(temporary)}`, {
        inputFile: asset,
        timeout,
        onBytes: sent => {
          const ratio = totalBytes > 0 ? Math.min(1, sent / totalBytes) : 0.5;
          this._progress("upload", 20 + Math.round(52 * ratio), { sent, total: totalBytes });
        },
      });
    }
    return temporary;
  }

  async _installUploaded(info, temporary, owner) {
    this._progress("install", 76);
    const install = this.config.platform === "windows"
      ? `$ErrorActionPreference='Stop';if (Test-Path -LiteralPath ${quotePs(info.binary)} -PathType Leaf) { Remove-Item -LiteralPath ${quotePs(temporary)} -Force } else { Move-Item -LiteralPath ${quotePs(temporary)} -Destination ${quotePs(info.binary)} };${releaseLeaseScript("windows", info.root, owner)}`
      : `set -eu
if [ ! -x ${quoteSh(info.binary)} ]; then
  unpack=${quoteSh(temporary + ".unpack")}
  mkdir -p "$unpack"
  trap 'rm -rf -- "$unpack"' EXIT
  tar -xzf ${quoteSh(temporary)} -C "$unpack"
  found=$(find "$unpack" -maxdepth 2 -type f -name 'codex-exec-server*' ! -name '*tar*' | head -n 1)
  [ -n "$found" ]
  chmod 700 "$found"
  mv "$found" ${quoteSh(info.binary)}
fi
rm -f ${quoteSh(temporary)}
${releaseLeaseScript("linux", info.root, owner)}`;
    await this._ssh(withBootstrapLock(this.config.platform, info.root, install), { timeout: 90_000 });
  }

  async _forward(remotePort, route) {
    const localPort = await new Promise((resolve, reject) => {
      const probe = createServer(); probe.once("error", reject); probe.listen(0, "127.0.0.1", () => { const port = probe.address().port; probe.close(() => resolve(port)); });
    });
    const child = this._spawn(["-v", "-n", "-N", "-o", "ClearAllForwardings=no", "-o", "ExitOnForwardFailure=yes",
      "-L", `127.0.0.1:${localPort}:127.0.0.1:${remotePort}`,
      ...(route ? ["-R", `127.0.0.1:0:${route.host}:${route.port}`] : []), this.target.host]);
    child.stdin.end(); this.tunnel = child;
    let failure, diagnostics = "", ended = false, listening = false, forwarded;
    const forward = watchLocalForward(localPort, remotePort);
    this.localForward = forward;
    this.tunnelDiagnostics = "";
    child.stderr.on("data", data => {
      diagnostics = (diagnostics + data).slice(-8192);
      forward.feed(data);
      if (this.tunnel === child) this.tunnelDiagnostics = diagnostics;
      // Do not send the bearer to a port merely because it accepts TCP. The
      // SSH child itself must report that it owns this loopback bind first.
      if (diagnostics.includes(`Local forwarding listening on 127.0.0.1 port ${localPort}.`)) listening = true;
      if (route && forwarded === undefined) forwarded = remoteForwardStatus(diagnostics, route);
    });
    child.once("error", error => { failure = sshFailure("Unable to start OpenSSH", error.message, false, true); });
    child.once("close", () => { ended = true; forward.finish(false); });
    child.once("exit", () => { if (this.tunnel === child) { this.tunnel = null; this._lost(); } });
    for (let i = 0; i < 100; i++) {
      if (failure) throw failure;
      if (forwarded === false) {
        this.tunnel = null;
        child.kill();
        return false;
      }
      if (ended) {
        const fatal = rejectedSsh.test(sshDiagnostic(diagnostics));
        throw sshFailure(`SSH tunnel exited (${child.exitCode ?? child.signalCode ?? "unknown"})`, diagnostics, !fatal, fatal);
      }
      if (this.closed) throw abortError();
      if (listening && (!route || forwarded) && child.exitCode === null && child.signalCode === null) {
        if (route) this.networkStatus = { network: "local", port: forwarded, outbound: route.outbound,
          outboundLabel: outboundLabels[route.outbound], message: "服务器正在使用本机网络" };
        return localPort;
      }
      await sleep(100, this.controller.signal);
    }
    const fatal = rejectedSsh.test(sshDiagnostic(diagnostics));
    throw sshFailure("SSH tunnel timed out", diagnostics, !fatal, fatal);
  }

  async _openSessionSocket(listener) {
    const marker = randomBytes(16).toString("hex");
    const script = remoteCommand(this.config.platform, sshSessionScript(this.config.platform, listener.port, marker));
    let child;
    const bridge = createServer(socket => {
      bridge.close();
      child = this._spawn(["-v", "-o", "ClearAllForwardings=yes", this.target.host, script], true);
      this.tunnel = child;
      child.stderr.on("data", data => {
        if (this.tunnel === child) this.tunnelDiagnostics = (this.tunnelDiagnostics + data).slice(-8192);
      });
      child.once("exit", () => { if (this.tunnel === child) { this.tunnel = null; this._lost(); } });
      attachSessionStream(child, socket, marker);
    });
    try {
      await new Promise((resolve, reject) => {
        bridge.once("error", reject);
        bridge.listen(0, "127.0.0.1", resolve);
      });
      if (this.closed) throw abortError();
      await this._openSocket(bridge.address().port, listener.token);
    } catch (error) {
      child?.kill();
      throw error;
    } finally {
      if (bridge.listening) bridge.close();
    }
  }

  async _openSocket(port, token) {
    const ws = new WebSocket(`ws://127.0.0.1:${port}`, { headers: { Authorization: `Bearer ${token}` }, handshakeTimeout: handshakeTimeoutMs, maxPayload: this.options.maxPayloadBytes ?? MAX_PAYLOAD_BYTES });
    this.socket = ws;
    ws.on("message", bytes => {
      let message; try { message = JSON.parse(bytes.toString()); } catch { return; }
      if (message.id !== undefined) {
        const pending = this.pending.get(message.id);
        if (pending) { this.pending.delete(message.id); pending.cleanup(); message.error ? pending.reject(new RemoteRpcError(message.error)) : pending.resolve(message.result); }
      } else if (typeof message.method === "string") this.options.onNotification?.(message.method, message.params);
    });
    let oversize;
    ws.on("close", code => { if (this.socket === ws) { this.socket = null; this._lost(oversize ?? (code === 1009 ? "request" : undefined)); } });
    // Handshake failure is sanitized below.
    ws.on("error", error => { if (error?.code === "WS_ERR_UNSUPPORTED_MESSAGE_LENGTH") oversize = "reply"; });
    await new Promise((resolve, reject) => {
      ws.once("open", resolve);
      ws.once("unexpected-response", (_request, response) => {
        response.resume(); ws.terminate();
        reject(Object.assign(new Error([401, 403].includes(response.statusCode) ? "Remote executor bearer authentication failed" : `Remote executor handshake failed (${response.statusCode})`), { fatal: true }));
      });
      ws.once("error", () => reject(connectionError())); ws.once("close", () => reject(connectionError()));
    });
  }

  _request(method, serialized, signal) {
    if (signal?.aborted) return Promise.reject(abortError());
    const ws = this.socket;
    if (!ws || ws.readyState !== WebSocket.OPEN) return Promise.reject(connectionError());
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const abort = () => { this.pending.delete(id); cleanup(); reject(abortError()); };
      const cleanup = () => { signal?.removeEventListener("abort", abort); clearTimeout(timer); };
      const timer = setTimeout(() => { this.pending.delete(id); cleanup(); reject(Object.assign(new Error(`Remote ${method} timed out; completion may be unknown`), { transport: true })); this._drop(); this._lost(); }, this.options.rpcTimeoutMs || 120_000);
      this.pending.set(id, { resolve, reject, cleanup });
      signal?.addEventListener("abort", abort, { once: true });
      ws.send(JSON.stringify({ id, method, ...(serialized === undefined ? {} : { params: JSON.parse(serialized) }) }), error => {
        if (error && this.pending.delete(id)) { cleanup(); reject(connectionError()); }
      });
    });
  }

  _lost(payload) {
    // With one request in flight it is the one that was too big. With several,
    // each may replay once; a second oversize close while it waits ends it.
    const alone = this.pending.size === 1;
    for (const pending of this.pending.values()) { pending.cleanup(); pending.reject(payload ? payloadLost(payload, alone) : connectionError()); }
    this.pending.clear();
    if (this.closed || this.connecting) return;
    this._beginOutage();
    const reason = sshDiagnostic(this.tunnelDiagnostics);
    if (reason) this.reconnectSshError = reason;
    // Keep a single connection attempt alive across concurrent tools. The
    // per-tool wait can expire without cancelling this environment's recovery.
    this.ready().catch(() => {});
  }

  _beginOutage() {
    if (this.outageStartedAt !== undefined) return;
    this.outageStartedAt = Date.now();
    for (const waiter of this.waiters) waiter.startDeadline();
  }

  _outageDetails() {
    return {
      outageStartedAt: this.outageStartedAt, attempt: this.reconnectAttempt,
      outageNoticeAt: this.outageStartedAt + (this.options.outageTimeoutMs ?? outageTimeoutMs),
      nextRetryAt: this.nextRetryAt, sshError: this.reconnectSshError,
    };
  }

  // A retry before the first successful connection is still part of
  // connecting (uploading and starting the remote executor); only a
  // connection that had a session can be reconnecting.
  _retryState() {
    return this.sessionId ? "reconnecting" : "connecting";
  }

  _clearOutage() {
    this.outageStartedAt = this.nextRetryAt = this.reconnectSshError = undefined;
  }

  async _connect() {
    if (this.sessionId) this._beginOutage();
    const delays = Array.isArray(this.options.reconnectDelaysMs) ? this.options.reconnectDelaysMs : retryDelays;
    for (let attempt = this.outageStartedAt === undefined ? 0 : 1; !this.closed; attempt++) {
      this.reconnectAttempt = attempt;
      if (attempt) {
        const retryAfterMs = delays[Math.min(attempt - 1, delays.length - 1)];
        this.nextRetryAt = Date.now() + retryAfterMs;
        this._state(this._retryState(), { ...this._outageDetails(), retryAfterMs });
        await (this.options.reconnectSleep ?? sleep)(retryAfterMs, this.controller.signal);
        if (this.closed) throw abortError();
      }
      this.nextRetryAt = undefined;
      if (this.outageStartedAt === undefined) this._state("connecting", { progress: { phase: "discover", percent: 12 } });
      else this._state(this._retryState(), this._outageDetails());
      try {
        this._drop();
        this.tunnelDiagnostics = "";
        await this._selectSsh();
        const listener = await this._bootstrap();
        const revision = this.networkRevision;
        if (!this.useSshSession) {
          const route = this.networkUpstream = await this._networkRoute();
          let port = await this._forward(listener.port, route);
          if (port === false) {
            route.close?.();
            this.networkUpstream = undefined;
            this.networkStatus = serverNetwork(reverseForwardDenied);
            port = await this._forward(listener.port);
          }
          const deadline = Date.now() + handshakeTimeoutMs;
          try {
            await this._openSocket(port, listener.token);
          } catch (error) {
            if (!error.transport || !await this.localForward?.refusedBefore(deadline)) throw error;
            this._drop();
            this.tunnelDiagnostics = "";
            this.useSshSession = true;
          }
        }
        if (this.useSshSession) {
          this.networkStatus = serverNetwork(sshSessionConnected);
          await this._openSessionSocket(listener);
        }
        const previous = this.sessionId;
        let result;
        try { result = await this._request("initialize", JSON.stringify({ clientName: "umeko-remote", ...(previous ? { resumeSessionId: previous } : {}) }), this.controller.signal); }
        catch (error) {
          if (!(error instanceof RemoteRpcError) || !/unknown session id/i.test(error.message)) throw error;
          // Retention expired. A fresh session has no process/file handles.
          result = await this._request("initialize", JSON.stringify({ clientName: "umeko-remote" }), this.controller.signal);
        }
        this.sessionId = result.sessionId;
        if (previous !== this.sessionId) this.sessionGeneration++;
        this.socket.send(JSON.stringify({ method: "initialized", params: {} }));
        this.environmentInfo = result.environmentInfo || await this._request("environment/info", "{}", this.controller.signal);
        if (revision !== this.networkRevision) continue;
        const recovered = this.outageStartedAt !== undefined;
        const recovery = recovered ? { outageStartedAt: this.outageStartedAt, attempt, recovered } : {};
        this._clearOutage();
        this._state("connected", { sessionId: this.sessionId, sessionGeneration: this.sessionGeneration, resumed: !!previous && previous === this.sessionId, ...recovery });
        return this.environmentInfo;
      } catch (error) {
        this._drop();
        this.askpass?.close();
        this.askpass = undefined;
        if (this.closed || error.name === "AbortError") throw abortError();
        // Detection skew can leave the old WS attachment alive briefly. Keep
        // the same resume ID; never fork a session
        // while the retained attachment still owns its process/file handles.
        if (error instanceof RemoteRpcError && /session .*already attached/i.test(error.message)) error.transport = true;
        if (error.transport && !error.sshError && sshDiagnostic(this.tunnelDiagnostics)) error = sshFailure(error.message, this.tunnelDiagnostics, true, error.fatal);
        this.sshClient ||= error.sshClient;
        error.sshClient = this.sshClient;
        if (error.fatal || !error.transport) {
          this._clearOutage();
          this._state("error", {
            message: error.message,
            sshError: error.sshError,
            ...(error.missingEngine ? { missingEngine: error.missingEngine } : {}),
          });
          throw error;
        }
        if (error.sshError) this.reconnectSshError = error.sshError;
        this._beginOutage();
      }
    }
    throw abortError();
  }

  _finishWaiters(error, info) {
    for (const waiter of this.waiters) waiter.finish(error, info);
  }

  ready() {
    if (this.closed) return Promise.reject(new Error("Remote connection is closed"));
    if (this.socket?.readyState === WebSocket.OPEN && this.state === "connected") return Promise.resolve(this.environmentInfo);
    if (!this.connecting) this.connecting = this._connect().then(info => {
      this.connecting = null;
      this._finishWaiters(null, info);
      return info;
    }, error => {
      this.connecting = null;
      this._finishWaiters(error);
      throw error;
    });
    return this.connecting;
  }

  waitForReady(signal) {
    if (signal?.aborted || this.closed) return Promise.reject(abortError());
    if (this.socket?.readyState === WebSocket.OPEN && this.state === "connected") return Promise.resolve(this.environmentInfo);
    return new Promise((resolve, reject) => {
      let timer;
      const abort = () => waiter.finish(abortError());
      const waiter = {
        finish: (error, info) => {
          clearTimeout(timer);
          signal?.removeEventListener("abort", abort);
          this.waiters.delete(waiter);
          if (error) reject(error);
          else resolve(info);
        },
        startDeadline: () => {
          if (this.outageStartedAt === undefined || timer) return;
          const remaining = Math.max(0, this._outageDetails().outageNoticeAt - Date.now());
          timer = setTimeout(() => {
            const error = sshFailure("The host has not reconnected. Umeko is still retrying in the background.", this.reconnectSshError);
            const retryAfterMs = this.nextRetryAt === undefined ? undefined : Math.max(0, this.nextRetryAt - Date.now());
            waiter.finish(Object.assign(error, this._outageDetails(), { code: "REMOTE_RECONNECT_TIMEOUT", state: "reconnecting", retryAfterMs, sshClient: this.sshClient }));
          }, remaining);
        },
      };
      this.waiters.add(waiter);
      signal?.addEventListener("abort", abort, { once: true });
      this.ready().catch(() => {});
      waiter.startDeadline();
    });
  }

  async rpc(method, params, { signal, retry, sessionGeneration, wait = true, shellSetup } = {}) {
    // Serialize before awaiting so caller mutation cannot change a replay.
    const serialized = params === undefined ? undefined : JSON.stringify(params);
    if (signal?.aborted) throw abortError();
    const optedInWrite = retry === true && (method === "fs/writeFile" || method === "fs/writeBlock" || method === "fs/createDirectory" && params?.recursive === true);
    const canReplay = wait && retry !== false && (retryable.has(method) || optedInWrite);
    let payloadStrikes = 0;
    for (;;) {
      if (wait) await this.waitForReady(signal);
      else if (this.state !== "connected" || this.socket?.readyState !== WebSocket.OPEN) throw connectionError();
      if (sessionBound.has(method) && sessionGeneration === undefined) sessionGeneration = this.sessionGeneration;
      if (sessionGeneration !== undefined && sessionGeneration !== this.sessionGeneration) throw sessionChanged();
      const socket = this.socket;
      const remotePort = method === "process/start" && this.commandProxyPort();
      // Workspace shells start a streaming exec-server process directly.
      // Apply the same proxy setup used by durable remote_command launches.
      const requestParams = method === "process/start" && (remotePort || shellSetup) && serialized
        ? JSON.stringify(prepareRemoteShellProcess(JSON.parse(serialized), remotePort, this.config.platform === "windows", shellSetup))
        : serialized;
      try { return await this._request(method, requestParams, signal); }
      catch (error) {
        if (!error.transport || signal?.aborted || this.closed) throw error;
        if (this.socket === socket) {
          this._drop();
          this._lost();
        }
        if (error.payloadTooLarge && (error.alone || !canReplay || payloadStrikes++ > 0)) {
          throw payloadTooLarge(method, error.payloadTooLarge, this.options.maxPayloadBytes ?? MAX_PAYLOAD_BYTES);
        }
        if (!canReplay) throw error;
      }
    }
  }

  _drop() {
    this.localForward?.finish(false); this.localForward = undefined;
    const socket = this.socket; this.socket = null; socket?.terminate();
    const tunnel = this.tunnel; this.tunnel = null; tunnel?.kill();
    this.networkUpstream?.close?.();
    this.networkUpstream = this.networkStatus = undefined;
    for (const pending of this.pending.values()) { pending.cleanup(); pending.reject(connectionError()); }
    this.pending.clear();
  }

  close() {
    if (this.closed) return;
    this.closed = true; this.controller.abort(); this._drop();
    this.askpass?.close();
    this._finishWaiters(abortError());
    for (const child of this.children) child.kill();
    this._state("disconnected");
  }
}

function runOneShotSsh(command, args, env, signal, timeoutMs = 15_000) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(abortError());
    const child = spawn(command[0], [...command.slice(1), ...args], { env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "", stderr = "";
    const cleanup = () => { clearTimeout(timer); signal?.removeEventListener("abort", abort); };
    const timer = setTimeout(() => { cleanup(); child.kill(); reject(sshFailure("SSH platform check timed out", stderr, true)); }, timeoutMs);
    const abort = () => { cleanup(); child.kill(); reject(abortError()); };
    signal?.addEventListener("abort", abort, { once: true });
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", chunk => { stdout = (stdout + chunk).slice(0, 8192); });
    child.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-8192); });
    child.once("error", error => { cleanup(); reject(sshFailure("Unable to start OpenSSH", error.message, false, true)); });
    child.once("close", code => { cleanup(); resolve({ code, stdout: stdout.trim(), stderr }); });
  });
}

const authRequiredSsh = /permission denied|authentication failed|too many authentication failures|sign_and_send_pubkey|no more authentication methods|agent refused operation|enter passphrase/i;
const hostKeyChangedSsh = /remote host identification has changed|offending .* key/i;
const passphraseRequiredSsh = /passphrase|incorrect passphrase|load key .* invalid format|sign_and_send_pubkey|permission denied/i;

function parseSshAuthMethods(stderr) {
  const match = String(stderr || "").match(/permission denied\s*\(([^)]+)\)/i);
  if (!match) return ["password", "publickey"];
  const methods = match[1].split(",").map(s => s.trim().toLowerCase()).filter(Boolean);
  return methods.length ? methods : ["password", "publickey"];
}

// The desktop can open several SSH processes per connection. Keep the
// password out of their arguments, environment, scripts and long-lived tunnels.
// A local pipe and random ticket are private to this connection's askpass.
async function createAskpass(readSecret) {
  const dir = await mkdtemp(join(tmpdir(), "umeko-askpass-"));
  const isWin = process.platform === "win32";
  const scriptPath = join(dir, isWin ? "askpass.cmd" : "askpass.sh");
  const pipe = isWin ? "\\\\.\\pipe\\umeko-ssh-" + randomBytes(16).toString("hex") : join(dir, "sock");
  const ticket = randomBytes(32).toString("hex");
  const server = createServer(socket => {
    socket.on("error", () => {}).setTimeout(5000, () => socket.destroy());
    let input = "";
    socket.on("data", async function receive(chunk) {
      input += chunk;
      if (input.length >= ticket.length) {
        socket.off("data", receive);
        if (input !== ticket) return socket.destroy();
        try {
          const secret = await readSecret();
          if (secret) socket.end(secret + "\n");
          else socket.destroy();
        } catch { socket.destroy(); }
      }
    });
  });
  const close = () => {
    if (server.listening) server.close();
    // The remote service may exit immediately after dispose().
    try { rmSync(dir, { recursive: true, force: true }); } catch { /* child still exiting */ }
  };
  try {
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(pipe, resolve);
    });
    server.unref();
    const helper = join(dir, "askpass.cjs");
    await writeFile(helper, [
      'const s = require("node:net").connect(process.env.UMEKO_ASKPASS_PIPE);',
      's.on("error", () => process.exit(1)).setTimeout(5000, () => process.exit(1));',
      's.write(process.env.UMEKO_ASKPASS_TICKET); s.pipe(process.stdout);',
    ].join("\n"), { mode: 0o600 });
    const launcher = isWin
      ? '@echo off\r\n"' + process.execPath.replaceAll("%", "%%") + '" "%~dp0askpass.cjs"\r\n'
      : "#!/bin/sh\nexec " + quoteSh(process.execPath) + " " + quoteSh(helper) + "\n";
    await writeFile(scriptPath, launcher, { mode: 0o700 });
    return {
      close,
      environment: env => ({ ...env, SSH_ASKPASS: scriptPath, SSH_ASKPASS_REQUIRE: "force",
        DISPLAY: env.DISPLAY || "umeko:0", UMEKO_ASKPASS_PIPE: pipe, UMEKO_ASKPASS_TICKET: ticket }),
    };
  } catch (error) {
    close();
    throw error;
  }
}

async function withEphemeralAskpass(secret, baseEnv, fn) {
  const askpass = await createAskpass(() => secret);
  try { return await fn(askpass.environment(baseEnv)); }
  finally { askpass.close(); }
}

async function ensureLocalSshKeypair(sshClient, env, signal) {
  const sshDir = join(homedir(), ".ssh");
  for (const name of ["id_ed25519", "id_rsa", "id_ed25519_umeko"]) {
    const priv = join(sshDir, name);
    const pub = `${priv}.pub`;
    if (await exists(priv) && await exists(pub)) {
      const publicKey = (await readFile(pub, "utf8")).trim();
      if (publicKey) return { privateKeyPath: priv, publicKey };
    }
  }
  await mkdir(sshDir, { recursive: true, mode: 0o700 });
  if (process.platform !== "win32") await chmod(sshDir, 0o700).catch(() => {});
  const target = join(sshDir, "id_ed25519_umeko");
  const keygenBin = join(dirname(sshClient || "ssh"), process.platform === "win32" ? "ssh-keygen.exe" : "ssh-keygen");
  const executable = await exists(keygenBin) ? keygenBin : "ssh-keygen";
  const gen = await runOneShotSsh([executable], ["-t", "ed25519", "-N", "", "-C", "umeko-desktop", "-f", target], env, signal, 15_000);
  if (gen.code !== 0) {
    throw new Error(`无法生成本机 SSH 密钥对：${sshDiagnostic(gen.stderr) || gen.stdout || "ssh-keygen failed"}`);
  }
  if (process.platform !== "win32") await chmod(target, 0o600).catch(() => {});
  const publicKey = (await readFile(`${target}.pub`, "utf8")).trim();
  if (!publicKey) throw new Error("生成的 SSH 公钥为空");
  return { privateKeyPath: target, publicKey };
}

function normalizeLocalFilePath(rawPath) {
  const text = String(rawPath || "").trim();
  if (!text) return "";
  if (text.startsWith("file://")) {
    try { return fileURLToPath(text); } catch { /* fall through */ }
  }
  return text.startsWith("~/") ? join(homedir(), text.slice(2)) : text;
}

async function stagePrivateKeyFile(rawPath, keyStoreDir) {
  const source = normalizeLocalFilePath(rawPath);
  if (!source) throw Object.assign(new Error("请选择或拖入 SSH 私钥文件"), { code: "REMOTE_AUTH_REQUIRED", authFailed: true });
  if (/\.pub$/i.test(source)) {
    throw Object.assign(new Error("您选择的是公钥文件（.pub），请拖入或选择对应的私钥文件。"), { code: "REMOTE_AUTH_REQUIRED", authFailed: true });
  }
  let info;
  try { info = await stat(source); } catch {
    throw Object.assign(new Error(`找不到私钥文件：${source}`), { code: "REMOTE_AUTH_REQUIRED", authFailed: true });
  }
  if (!info.isFile()) {
    throw Object.assign(new Error("请拖入单个 SSH 私钥文件，而非文件夹。"), { code: "REMOTE_AUTH_REQUIRED", authFailed: true });
  }
  if (info.size === 0 || info.size > 256 * 1024) {
    throw Object.assign(new Error("私钥文件大小异常，请确认拖入的是有效的 SSH 私钥。"), { code: "REMOTE_AUTH_REQUIRED", authFailed: true });
  }
  const resolvedSource = resolve(source);
  const sshDir = resolve(join(homedir(), ".ssh"));
  const inSshDir = resolvedSource.startsWith(sshDir + "/") || resolvedSource.startsWith(sshDir + "\\");
  if (inSshDir && (process.platform === "win32" || (info.mode & 0o077) === 0)) {
    return resolvedSource;
  }
  if (!keyStoreDir) return resolvedSource;
  await mkdir(keyStoreDir, { recursive: true, mode: 0o700 });
  if (process.platform !== "win32") await chmod(keyStoreDir, 0o700).catch(() => {});
  const rawBytes = await readFile(resolvedSource);
  const hash = createHash("sha256").update(rawBytes).digest("hex").slice(0, 10);
  const safeBase = basename(resolvedSource).replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 48) || "id_key";
  const dest = join(keyStoreDir, `${hash}-${safeBase}`);
  await writeFile(dest, rawBytes, { mode: 0o600 });
  if (process.platform !== "win32") await chmod(dest, 0o600).catch(() => {});
  return dest;
}

function posixInstallKeyAndDetectCommand(publicKey) {
  const b64 = Buffer.from(String(publicKey).trim(), "utf8").toString("base64");
  return `sh -c 'set -e; pub=$(printf %s "$1" | base64 -d 2>/dev/null || printf %s "$1" | base64 -D); [ -n "$pub" ]; umask 077; mkdir -p "$HOME/.ssh"; chmod 700 "$HOME/.ssh"; touch "$HOME/.ssh/authorized_keys"; chmod 600 "$HOME/.ssh/authorized_keys"; grep -qxF "$pub" "$HOME/.ssh/authorized_keys" 2>/dev/null || printf "%s\\n" "$pub" >> "$HOME/.ssh/authorized_keys"; uname -s' -- ${quoteSh(b64)}`;
}

function windowsInstallKeyAndDetectCommand(publicKey) {
  const pubPs = quotePs(publicKey);
  const script = `$ErrorActionPreference='Stop';` +
    `$pub=${pubPs};` +
    `$sshDir=Join-Path $HOME '.ssh'; New-Item -ItemType Directory -Force -Path $sshDir | Out-Null;` +
    `$ak=Join-Path $sshDir 'authorized_keys';` +
    `if(!(Test-Path -LiteralPath $ak) -or -not ((Get-Content -LiteralPath $ak -ErrorAction SilentlyContinue) -contains $pub)){Add-Content -LiteralPath $ak -Value $pub -Encoding utf8};` +
    `$isAdmin=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator);` +
    `if($isAdmin){$adminAk=Join-Path $env:ProgramData 'ssh\\administrators_authorized_keys'; New-Item -ItemType Directory -Force -Path (Split-Path $adminAk) | Out-Null; if(!(Test-Path -LiteralPath $adminAk) -or -not ((Get-Content -LiteralPath $adminAk -ErrorAction SilentlyContinue) -contains $pub)){Add-Content -LiteralPath $adminAk -Value $pub -Encoding utf8}};` +
    `Write-Output 'Windows_NT'`;
  return `powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand ${Buffer.from(script, "utf16le").toString("base64")}`;
}

async function resolveSshClientCommand(host, { getSshEnvironment, sshWrapper, sshCommand } = {}) {
  const env = await getSshEnvironment?.() ?? process.env;
  if (sshCommand !== undefined) {
    const command = checkedSshCommand(sshCommand);
    return { command, sshClient: command[0], sshEnv: env };
  }
  const wrapper = sshWrapper === undefined ? null : checkedSshCommand(sshWrapper);
  const sshClient = await selectSshClient(host, { env });
  const command = wrapper || [sshClient];
  const sshEnv = wrapper ? { ...env, UMEKO_REAL_SSH: sshClient, UMEKO_SSH_TEST_CONTROL: process.env.UMEKO_SSH_TEST_CONTROL } : env;
  return { command, sshClient, sshEnv };
}

async function probePlatformWithArgs(command, baseArgs, host, sshEnv, sshClient, signal) {
  const first = await runOneShotSsh(command, [...baseArgs, "-n", host, "uname -s"], sshEnv, signal);
  if (first.code === 255) {
    const error = sshFailure(`Unable to connect to ${host}`, first.stderr, true, false);
    error.sshClient = sshClient;
    if (hostKeyChangedSsh.test(first.stderr)) {
      error.code = "REMOTE_HOST_KEY_CHANGED";
    } else if (authRequiredSsh.test(first.stderr)) {
      error.code = "REMOTE_AUTH_REQUIRED";
      error.authMethods = parseSshAuthMethods(first.stderr);
    }
    throw error;
  }
  if (first.code === 0) {
    if (/linux/i.test(first.stdout)) return { platform: "linux", sshClient };
    if (/mingw|msys|cygwin|windows/i.test(first.stdout)) return { platform: "windows", sshClient };
    throw Object.assign(new Error(`Unsupported remote system: ${first.stdout || "unknown"}`), { sshClient, fatal: true });
  }
  const second = await runOneShotSsh(command, [...baseArgs, "-n", host, "cmd /c echo %OS%"], sshEnv, signal);
  if (second.code === 0 && /windows_nt/i.test(second.stdout)) return { platform: "windows", sshClient };
  const error = sshFailure(`Unable to detect operating system on ${host}`, second.stderr || first.stderr, second.code === 255, second.code !== 255);
  error.sshClient = sshClient;
  throw error;
}

/** Detect whether an OpenSSH alias runs Linux or Windows; optionally authenticate via password or dragged SSH private key. */
export async function detectRemotePlatform(target, { getSshEnvironment, sshWrapper, sshCommand, signal, acceptNewHostKey = false, identityFile = "", auth = null, keyStoreDir = "" } = {}) {
  const { host, portArgs } = parseSshTarget(target);
  const { command: client, sshClient, sshEnv } = await resolveSshClientCommand(target, { getSshEnvironment, sshWrapper, sshCommand });
  // Use the same port for discovery, password/key setup and verification.
  const command = [...client, ...portArgs];

  if (auth?.mode === "password" || auth?.mode === "installKey") {
    const password = String(auth.password ?? "");
    if (!password) {
      throw Object.assign(new Error("请输入 SSH 登录密码"), { code: "REMOTE_AUTH_REQUIRED", authFailed: true, sshClient });
    }
    if (auth.mode === "password") {
      const args = sshArguments(host, { acceptNewHostKey, passwordOnly: true });
      try {
        return await withEphemeralAskpass(password, sshEnv, env =>
          probePlatformWithArgs(command, args, host, env, sshClient, signal));
      } catch (error) {
        if (error.code === "REMOTE_AUTH_REQUIRED") error.authFailed = true;
        throw error;
      }
    }
    const { privateKeyPath, publicKey } = await ensureLocalSshKeypair(sshClient, sshEnv, signal);
    const pwArgs = [
      "-T", "-o", "BatchMode=no", "-o", "StrictHostKeyChecking=accept-new",
      "-o", "PreferredAuthentications=password,keyboard-interactive",
      "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1",
      "-o", "ConnectTimeout=15", host,
    ];
    let detectedPlatform = "";
    await withEphemeralAskpass(password, sshEnv, async askEnv => {
      const first = await runOneShotSsh(command, [...pwArgs, posixInstallKeyAndDetectCommand(publicKey)], askEnv, signal, 25_000);
      if (first.code === 255) {
        const error = sshFailure(`Unable to connect to ${host}`, first.stderr, true, false);
        error.sshClient = sshClient;
        if (hostKeyChangedSsh.test(first.stderr)) {
          error.code = "REMOTE_HOST_KEY_CHANGED";
        } else {
          error.code = "REMOTE_AUTH_REQUIRED";
          error.authFailed = true;
          error.authMethods = parseSshAuthMethods(first.stderr);
        }
        throw error;
      }
      if (first.code === 0 && /linux/i.test(first.stdout)) {
        detectedPlatform = "linux";
        return;
      }
      if (first.code === 0 && /mingw|msys|cygwin|windows/i.test(first.stdout)) {
        detectedPlatform = "windows";
        return;
      }
      const second = await runOneShotSsh(command, [...pwArgs, windowsInstallKeyAndDetectCommand(publicKey)], askEnv, signal, 25_000);
      if (second.code === 0 && /windows_nt/i.test(second.stdout)) {
        detectedPlatform = "windows";
        return;
      }
      const error = sshFailure(`Unable to configure SSH key on ${host}`, second.stderr || first.stderr, second.code === 255, second.code !== 255);
      error.sshClient = sshClient;
      if (authRequiredSsh.test(second.stderr || first.stderr)) {
        error.code = "REMOTE_AUTH_REQUIRED";
        error.authFailed = true;
      }
      throw error;
    });
    // Verify the installed key works cleanly under BatchMode=yes.
    const verified = await probePlatformWithArgs(command, sshArguments(host, { acceptNewHostKey: true, identityFile: privateKeyPath }), host, sshEnv, sshClient, signal);
    return { platform: verified.platform || detectedPlatform, identityFile: privateKeyPath, keyInstalled: true, sshClient };
  }

  if (auth && typeof auth === "object" && auth.mode === "key") {
    const stagedKey = await stagePrivateKeyFile(auth.keyPath, keyStoreDir);
    const passphrase = String(auth.passphrase ?? "");
    if (passphrase) {
      // Load encrypted key into ssh-agent when available so future BatchMode=yes calls work.
      const addBin = join(dirname(sshClient || "ssh"), process.platform === "win32" ? "ssh-add.exe" : "ssh-add");
      const addExec = await exists(addBin) ? addBin : "ssh-add";
      await withEphemeralAskpass(passphrase, sshEnv, async askEnv => {
        await runOneShotSsh([addExec], [stagedKey], askEnv, signal, 10_000).catch(() => {});
      });
    }
    try {
      const verified = await probePlatformWithArgs(command, sshArguments(host, { acceptNewHostKey: true, identityFile: stagedKey }), host, sshEnv, sshClient, signal);
      return { ...verified, identityFile: stagedKey };
    } catch (error) {
      if (passphrase && error.code === "REMOTE_AUTH_REQUIRED") {
        // Fallback when ssh-agent is unavailable: authenticate once with passphrase and authorize a local passwordless key.
        const { privateKeyPath, publicKey } = await ensureLocalSshKeypair(sshClient, sshEnv, signal);
        const keyArgs = [
          "-T", "-o", "BatchMode=no", "-o", "StrictHostKeyChecking=accept-new",
          "-i", stagedKey, "-o", "IdentitiesOnly=yes", "-o", "PasswordAuthentication=no",
          "-o", "ConnectTimeout=15", host,
        ];
        await withEphemeralAskpass(passphrase, sshEnv, async askEnv => {
          const first = await runOneShotSsh(command, [...keyArgs, posixInstallKeyAndDetectCommand(publicKey)], askEnv, signal, 25_000);
          if (first.code === 0) return;
          if (first.code !== 255) {
            const second = await runOneShotSsh(command, [...keyArgs, windowsInstallKeyAndDetectCommand(publicKey)], askEnv, signal, 25_000);
            if (second.code === 0) return;
          }
          error.authFailed = true;
          error.passphraseRequired = passphraseRequiredSsh.test(first.stderr || error.message);
          throw error;
        });
        const verified = await probePlatformWithArgs(command, sshArguments(host, { acceptNewHostKey: true, identityFile: privateKeyPath }), host, sshEnv, sshClient, signal);
        return { ...verified, identityFile: privateKeyPath, keyInstalled: true };
      }
      if (error.code === "REMOTE_AUTH_REQUIRED") {
        error.authFailed = true;
        error.passphraseRequired = !passphrase && passphraseRequiredSsh.test(error.sshError || error.message);
      }
      throw error;
    }
  }

  const baseArgs = sshArguments(host, { acceptNewHostKey, identityFile });
  const result = await probePlatformWithArgs(command, baseArgs, host, sshEnv, sshClient, signal);
  return identityFile ? { ...result, identityFile } : result;
}
