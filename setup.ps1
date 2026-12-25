$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python venv creation failed' }
}
$PreviewPipArgs = @()
# An empty PIP_PROXY environment value does not override pip.ini.
if ($env:UMEKO_PREVIEW_DIRECT -eq '1') { $PreviewPipArgs = @('--proxy=') }
& '.venv/Scripts/python.exe' -m pip install @PreviewPipArgs -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Qt dependency installation failed' }
& '.venv/Scripts/python.exe' scripts/build-provider-resources.py
if ($LASTEXITCODE -ne 0) { throw 'Provider resource preparation failed' }
& '.venv/Scripts/python.exe' scripts/build-desktop-plugin-resources.py
if ($LASTEXITCODE -ne 0) { throw 'Desktop plugin SDK packaging failed' }
npm.cmd ci --prefix runtime --ignore-scripts --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw 'Pi dependency installation failed' }
& '.venv/Scripts/python.exe' prepare_runtime.py
if ($LASTEXITCODE -ne 0) { throw 'Pi compatibility validation failed' }
& '.venv/Scripts/python.exe' scripts/fetch-search-tools.py
if ($LASTEXITCODE -ne 0) { throw 'Pi search tool preparation failed' }
& '.venv/Scripts/python.exe' scripts/build-local-capabilities.py --optional
if ($LASTEXITCODE -ne 0) { throw 'Local capability manager build failed' }
& '.venv/Scripts/python.exe' scripts/build-pet-speech.py --optional
& '.venv/Scripts/python.exe' scripts/build-pet-soul.py --optional
& '.venv/Scripts/python.exe' scripts/build-umeko-core.py --optional
Write-Output 'Ready. Double-click Start-Umeko.cmd.'
