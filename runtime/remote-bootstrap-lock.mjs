// Serialize shared-target install/listener publication, not executor lifetimes.
const sh = value => `'${String(value).replaceAll("'", "'\\''")}'`;
const ps = value => `'${String(value).replaceAll("'", "''")}'`;

/** root already exists. Return the body's output/status while holding one OS lock. */
export function withBootstrapLock(platform, root, script) {
  if (platform === 'windows') return `
$umekoBootstrapRoot=[IO.Path]::GetFullPath(${ps(root)}).TrimEnd('\\','/').ToLowerInvariant()
# The root-derived name needs no digest. Collisions only serialize unrelated roots.
$umekoBootstrapKey=($umekoBootstrapRoot -replace '[^a-z0-9_.-]','_')
if($umekoBootstrapKey.Length -gt 200){$umekoBootstrapKey=$umekoBootstrapKey.Substring($umekoBootstrapKey.Length-200)}
$umekoBootstrapMutex=[Threading.Mutex]::new($false,('Global\\UmekoRemoteBootstrap-'+$umekoBootstrapKey))
$umekoBootstrapHeld=$false
try {
 try {$umekoBootstrapHeld=$umekoBootstrapMutex.WaitOne(60000)}
 catch [Threading.AbandonedMutexException] {$umekoBootstrapHeld=$true}
 if(!$umekoBootstrapHeld){throw 'Timed out waiting for remote bootstrap lock'}
 & {
${script}
  $umekoBootstrapBodyOK=$?
  if(!$umekoBootstrapBodyOK){if($LASTEXITCODE){exit $LASTEXITCODE};exit 1}
 }
} finally {
 if($umekoBootstrapHeld){$umekoBootstrapMutex.ReleaseMutex()}
 $umekoBootstrapMutex.Dispose()
}
exit 0
`;
  if (platform !== 'linux') throw new Error('Unsupported remote bootstrap platform');
  return `umask 077
exec 9>${sh(`${root}/bootstrap.lock`)}
flock -x -w 60 9 || { echo 'Timed out waiting for remote bootstrap lock' >&2; exit 1; }
# Only this parent owns descriptor 9; detached descendants must not retain it.
sh -c ${sh(script)} 9>&-
umekoBootstrapStatus=$?
exec 9>&-
exit "$umekoBootstrapStatus"
`;
}

// The executor upload is a separate SFTP or SSH stream, so the OS lock above
// cannot stay held across it. An upload lease in the executor folder carries
// the lock across commands, as VS Code Remote-SSH's server install lock file
// does: it is taken and checked under the bootstrap lock, refreshed by its
// owner while the upload runs, removed by the install step, and a lease that
// has not been refreshed for staleSeconds belongs to an uploader that is gone.
// Output: "present" (executor installed), "wait" (another uploader is active)
// or "acquired" (this owner uploads).
export function uploadLeaseScript(platform, root, binary, owner, staleSeconds) {
  if (platform === 'windows') return `
$umekoLease=Join-Path ${ps(root)} 'upload.lease'
if(Test-Path -LiteralPath ${ps(binary)} -PathType Leaf){[Console]::WriteLine('present')}
else{
 $umekoLeaseBusy=$false
 if(Test-Path -LiteralPath $umekoLease -PathType Leaf){
  $umekoLeaseAge=([DateTime]::UtcNow-[IO.File]::GetLastWriteTimeUtc($umekoLease)).TotalSeconds
  $umekoLeaseBusy=($umekoLeaseAge -lt ${Number(staleSeconds)}) -and ([IO.File]::ReadAllText($umekoLease) -ne ${ps(owner)})
 }
 if($umekoLeaseBusy){[Console]::WriteLine('wait')}
 else{[IO.File]::WriteAllText($umekoLease,${ps(owner)});[Console]::WriteLine('acquired')}
}`;
  if (platform !== 'linux') throw new Error('Unsupported remote bootstrap platform');
  return `lease=${sh(`${root}/upload.lease`)}
if [ -x ${sh(binary)} ]; then echo present; exit 0; fi
if [ -f "$lease" ] && [ "$(cat "$lease")" != ${sh(owner)} ] && [ $(( $(date +%s) - $(stat -c %Y "$lease") )) -lt ${Number(staleSeconds)} ]; then echo wait; exit 0; fi
printf '%s' ${sh(owner)} > "$lease"
echo acquired`;
}

/** Refreshes this owner's lease; does nothing once another owner holds it. */
export function refreshLeaseScript(platform, root, owner) {
  if (platform === 'windows') return `$umekoLease=Join-Path ${ps(root)} 'upload.lease';if((Test-Path -LiteralPath $umekoLease -PathType Leaf) -and [IO.File]::ReadAllText($umekoLease) -eq ${ps(owner)}){[IO.File]::SetLastWriteTimeUtc($umekoLease,[DateTime]::UtcNow)}`;
  return `lease=${sh(`${root}/upload.lease`)}; if [ -f "$lease" ] && [ "$(cat "$lease")" = ${sh(owner)} ]; then touch "$lease"; fi`;
}

/** Removes this owner's lease (after install, or when its upload failed). */
export function releaseLeaseScript(platform, root, owner) {
  if (platform === 'windows') return `$umekoLease=Join-Path ${ps(root)} 'upload.lease';if((Test-Path -LiteralPath $umekoLease -PathType Leaf) -and [IO.File]::ReadAllText($umekoLease) -eq ${ps(owner)}){Remove-Item -LiteralPath $umekoLease -Force}`;
  return `lease=${sh(`${root}/upload.lease`)}; if [ -f "$lease" ] && [ "$(cat "$lease")" = ${sh(owner)} ]; then rm -f "$lease"; fi`;
}
