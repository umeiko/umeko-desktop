# Install only on a disposable hosted runner, never on a developer workstation.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:UMEKO_MSI_RUNNER -ne 'github-hosted') {
    throw 'The MSI lifecycle check requires a fresh GitHub-hosted Windows runner.'
}
$report = Get-Content -Raw -LiteralPath 'release-assets/build.json' | ConvertFrom-Json
$installer = $report.windowsInstaller
$msi = (Resolve-Path -LiteralPath (Join-Path 'release-assets' $installer.name)).Path
if ((Get-FileHash -LiteralPath $msi -Algorithm SHA256).Hash -ne $installer.sha256) {
    throw 'MSI checksum mismatch'
}
$root = Join-Path $env:ProgramFiles 'Umeko'
$shortcut = Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'Umeko.lnk'
if ((Test-Path -LiteralPath $root) -or (Test-Path -LiteralPath $shortcut)) {
    throw 'Expected a clean runner without Umeko'
}
function Invoke-UmekoMsi([string]$action, [string]$log) {
    $process = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -WindowStyle Hidden -Wait -PassThru `
        -ArgumentList @($action, "`"$msi`"", '/qn', '/norestart', '/l*v', "`"$log`"")
    if ($process.ExitCode -ne 0) {
        Select-String -LiteralPath $log -Pattern 'Return value 3' -Context 15,2
        throw "msiexec $action failed with $($process.ExitCode)"
    }
}
$work = Join-Path $env:RUNNER_TEMP 'umeko-msi-smoke'
New-Item -ItemType Directory -Path $work | Out-Null
Invoke-UmekoMsi '/i' "$work\install.log"
try {
    foreach ($path in @("$root\Umeko.exe", "$root\Umeko-cli.exe", "$root\umeko-msi.txt", $shortcut)) {
        if (!(Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing installed file $path" }
    }
    # Exercise repair with the same MSI on the disposable runner before launching.
    $marker = Join-Path $root 'umeko-msi.txt'
    $expectedMarker = (Get-FileHash -LiteralPath $marker -Algorithm SHA256).Hash
    Remove-Item -LiteralPath $marker
    Invoke-UmekoMsi '/fp' "$work\repair.log"
    if ((Get-FileHash -LiteralPath $marker -Algorithm SHA256).Hash -ne $expectedMarker) {
        throw 'MSI repair did not restore the original installation marker'
    }
    $env:UMEKO_DATA_DIR = "$work\profile"
    $env:PI_CODING_AGENT_DIR = "$work\agent"
    $env:QT_QPA_PLATFORM = 'offscreen'
    $env:QT_QUICK_BACKEND = 'software'
    $app = Start-Process -FilePath "$root\Umeko.exe" -WorkingDirectory $root -WindowStyle Hidden -PassThru `
        -ArgumentList @('--smoke', '--snapshot', "`"$work\startup.png`"")
    if (!$app.WaitForExit(90000)) {
        $app.Kill($true)
        throw 'MSI-installed application timed out'
    }
    if ($app.ExitCode -ne 0 -or !(Test-Path "$work\startup.png")) {
        throw 'MSI-installed application failed to render'
    }
} finally {
    Invoke-UmekoMsi '/x' "$work\uninstall.log"
}
if ((Test-Path "$root\Umeko.exe") -or (Test-Path $shortcut)) { throw 'MSI uninstall did not remove Umeko' }
