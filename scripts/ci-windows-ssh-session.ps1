param([Parameter(Mandatory)][string]$Executor)

$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$fixture=Join-Path $env:RUNNER_TEMP 'windows-ssh-session'
[void][IO.Directory]::CreateDirectory($fixture)
$archive=Join-Path $fixture 'OpenSSH-Win64.zip'
Invoke-WebRequest -Uri 'https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64.zip' -OutFile $archive
# Asset digest of OpenSSH-Win64.zip in release 10.4.0.0p1-Preview, as published by
# https://api.github.com/repos/PowerShell/Win32-OpenSSH/releases/tags/10.4.0.0p1-Preview
$archiveSha256='b67ff8becd203502190ec42ac7787c24c2cd3325ed7700485fe7a1c83d2a7957'
$actualSha256=(Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash
if($actualSha256 -ine $archiveSha256){throw "OpenSSH-Win64.zip SHA-256 is $actualSha256, expected $archiveSha256"}
Expand-Archive -LiteralPath $archive -DestinationPath $fixture
$server=Join-Path $fixture 'OpenSSH-Win64\sshd.exe'
$native='C:\Windows\System32\OpenSSH\ssh.exe'
$git='C:\Program Files\Git\usr\bin\ssh.exe'
& $native -V
& $git -V
& (Join-Path $fixture 'OpenSSH-Win64\ssh.exe') -V

$hostKey=Join-Path $fixture 'host_ed25519'
$clientKey=Join-Path $fixture 'client_ed25519'
foreach($key in @($hostKey,$clientKey)){
    & 'C:\Windows\System32\OpenSSH\ssh-keygen.exe' -q -t ed25519 -N '' -f $key
    if($LASTEXITCODE){throw 'Cannot create a test-only key'}
}
$security=[Security.AccessControl.FileSecurity]::new()
$security.SetAccessRuleProtection($true,$false)
$system=[Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$administrators=[Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$security.SetOwner($system)
foreach($principal in @($system,$administrators)){
    $security.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($principal,'FullControl','Allow'))
}
Set-Acl -LiteralPath $hostKey -AclObject $security

$socket=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
$socket.Start()
$port=$socket.LocalEndpoint.Port
$socket.Stop()
$base=$fixture.Replace('\','/')
$login=$env:USERNAME.ToLowerInvariant()
$serverConfig=Join-Path $fixture 'sshd_config'
@"
Port $port
ListenAddress 127.0.0.1
HostKey $base/host_ed25519
PidFile $base/sshd.pid
AuthorizedKeysFile $base/client_ed25519.pub
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AllowUsers $login
AllowTcpForwarding no
LogLevel VERBOSE
"@ | Set-Content -LiteralPath $serverConfig -Encoding ascii

$sshConfig=Join-Path $fixture 'ssh_config'
$known=Join-Path $fixture 'known_hosts'
$public=(Get-Content -LiteralPath "$hostKey.pub" -Raw).Trim()
"[127.0.0.1]:$port $public" | Set-Content -LiteralPath $known -Encoding ascii
@"
Host bridge-direct
    HostName 127.0.0.1
    Port $port
    User $login
    IdentityFile $base/client_ed25519
    UserKnownHostsFile $base/known_hosts
    IdentitiesOnly yes
    StrictHostKeyChecking yes
"@ | Set-Content -LiteralPath $sshConfig -Encoding ascii

$serverLog=Join-Path $fixture 'sshd.log'
$startupLog=Join-Path $fixture 'startup.log'
$wrapper=Join-Path $fixture 'start-sshd.ps1'
& $server -t -f $serverConfig
if($LASTEXITCODE){throw 'The isolated sshd configuration failed validation'}
[IO.File]::WriteAllLines($wrapper,@(
    ('& "'+$server+'" -D -f "'+$serverConfig+'" -E "'+$serverLog+'" > "'+$startupLog+'" 2>&1'),
    'exit $LASTEXITCODE'
))
$task='Umeko Windows SSH session fixture'
$command='powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File '+$wrapper
& schtasks.exe /Create /TN $task /SC ONCE /ST 00:00 /RU SYSTEM /TR $command /F
if($LASTEXITCODE){throw 'Cannot register the isolated sshd'}
$serverPid=$null
try{
    & schtasks.exe /Run /TN $task
    if($LASTEXITCODE){throw 'Cannot start the isolated sshd'}
    $end=[DateTime]::UtcNow.AddSeconds(15)
    do{
        $listener=Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
        if($listener){$serverPid=$listener.OwningProcess;break}
        Start-Sleep -Milliseconds 200
    }while([DateTime]::UtcNow -lt $end)
    if(!$serverPid){
        & schtasks.exe /Query /TN $task /V /FO LIST
        if(Test-Path -LiteralPath $startupLog){Get-Content -LiteralPath $startupLog}
        throw 'The isolated sshd did not bind its loopback port'
    }
    foreach($client in @($native,$git)){
        foreach($alias in @('bridge-direct')){
            & $client -F $sshConfig -T -o BatchMode=yes $alias 'echo ci-sshd-ok'
            if($LASTEXITCODE){Write-Warning "The isolated SSH smoke check failed for $client $alias"}
        }
    }
    $env:UMEKO_WINDOWS_SSH_CONFIG=$sshConfig
    $env:UMEKO_WINDOWS_NATIVE_SSH=$native
    $env:UMEKO_WINDOWS_GIT_SSH=$git
    node (Join-Path $PSScriptRoot '..\tests\remote_windows_ssh_session_real.mjs') $Executor
    if($LASTEXITCODE){throw 'A Windows SSH bridge check failed'}
}finally{
    try{
        if($serverPid){
            $instance=Get-CimInstance Win32_Process -Filter "ProcessId=$serverPid"
            if($instance.ExecutablePath -eq $server){& taskkill.exe /PID $serverPid /F}
        }
    }finally{& schtasks.exe /Delete /TN $task /F}
    if(Test-Path -LiteralPath $serverLog){
        Get-Content -LiteralPath $serverLog | Where-Object {$_ -match 'direct-tcpip|refused|error|subsystem'} |
            Select-Object -Last 30
    }
}
