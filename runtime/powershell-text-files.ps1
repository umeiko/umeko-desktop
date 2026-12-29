if ($ExecutionContext.SessionState.LanguageMode -eq 'FullLanguage') {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    try { [Console]::InputEncoding = $OutputEncoding } catch {}
}

if ($PSVersionTable.PSVersion.Major -eq 5) {
    $PSDefaultParameterValues['Set-Content:Encoding'] = 'UTF8'
    if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {
        $PSDefaultParameterValues['Out-File:Encoding'] = {
            if ($args[0].BoundParameters -contains 'Append') { 'Unicode' } else { 'UTF8' }
        }
    }
}

# 追加到已有文件时沿用原编码。新建文件继续使用该版本的 UTF-8 写入方式。
function Set-UmekoAppendEncoding($parameters, [switch]$outFile, [switch]$pin) {
    $detect = !$parameters.ContainsKey('Encoding') -and !$parameters.ContainsKey('AsByteStream') -and
        !$parameters['WhatIf']
    if ($detect -and $outFile -and !$parameters['Append']) {
        if ($PSVersionTable.PSVersion.Major -eq 5) { $parameters['Encoding'] = 'UTF8' }
        $detect = $false
    }
    if (!$detect -and !$pin) { return }

    $target = $provider = $drive = $null
    $path = $parameters['LiteralPath']
    if (!$path) {
        $path = if ($outFile) { $parameters['FilePath'] } else { $parameters['Path'] }
        if (!$path -or @($path).Count -ne 1) { return }
        if ([System.Management.Automation.WildcardPattern]::ContainsWildcardCharacters(@($path)[0])) {
            if (!$outFile) { return }
            $resolved = @(Resolve-Path -Path $path -ErrorAction Stop)
            if ($resolved.Count -ne 1) { throw "Cannot determine a single output target for $path." }
            $target = $resolved[0].ProviderPath
            $provider = $resolved[0].Provider
            $path = $parameters['LiteralPath'] = $resolved[0].Path
            $null = $parameters.Remove('FilePath')
        }
    }
    if (@($path).Count -ne 1) { return }
    if (!$target) {
        try {
            $target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath(
                @($path)[0], [ref]$provider, [ref]$drive)
        } catch {
            if (!$detect) { throw }
            throw "Cannot determine append encoding for $path. $($_.Exception.Message)"
        }
    }
    if ($pin) {
        # The formatter can emit lines after upstream code changes location.
        if ($provider.Name -ne 'FileSystem') { throw "Not a file system path: $path." }
        $parameters['LiteralPath'] = $target
        $null = $parameters.Remove('FilePath')
    }
    if (!$detect -or $provider.Name -ne 'FileSystem' -or $parameters.ContainsKey('Stream')) { return }

    $legacy = $PSVersionTable.PSVersion.Major -eq 5
    $encoding = if ($legacy) { 'UTF8' } else { [System.Text.UTF8Encoding]::new($false) }
    # File.Exists also returns false for access errors. Only a missing file is safe to create.
    try {
        $reader = [System.IO.StreamReader]::new($target, [System.Text.UTF8Encoding]::new($false, $true), $true)
        try {
            $buffer = New-Object char[] 4096
            while ($reader.Read($buffer, 0, $buffer.Length)) {}
            if ($legacy) {
                $encoding = switch ($reader.CurrentEncoding.CodePage) {
                    1200 { 'Unicode' }
                    1201 { 'BigEndianUnicode' }
                    12000 { 'UTF32' }
                    12001 { if (!$outFile) { 'BigEndianUTF32' } }
                    default { 'UTF8' }
                }
            } else { $encoding = $reader.CurrentEncoding }
        } finally { $reader.Dispose() }
    } catch {
        # After repeated calls, 5.1 can route a wrapped access error to a
        # FileNotFoundException catch. Only a genuinely missing file is safe.
        $cause = $_.Exception.GetBaseException()
        if ($cause -is [System.Text.DecoderFallbackException]) {
            $encoding = if ($legacy) { 'Default' } else { [System.Text.CodePagesEncodingProvider]::Instance.GetEncoding(0) }
        } elseif ($cause -isnot [System.IO.FileNotFoundException]) {
            throw "Cannot determine append encoding for $path. $($_.Exception.Message)"
        }
    }
    if ($encoding) { $parameters['Encoding'] = $encoding }
}

# 使用 PowerShell 自带的代理生成器，保留原命令的参数、提供程序和管道行为。
& {
    # 受限语言模式继续使用内置文件命令和原生输入设置。
    if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') { return }
    $commands = @{
        'Add-Content' = 'Microsoft.PowerShell.Management\Add-Content'
    }
    $commands['Out-File'] = 'Microsoft.PowerShell.Utility\Out-File'
    foreach ($name in $commands.Keys) {
        $command = Get-Command -Name $commands[$name] -CommandType Cmdlet
        $metadata = [System.Management.Automation.CommandMetadata]::new($command)
        if ($name -eq 'Out-File' -and $PSVersionTable.PSVersion.Major -ge 7) {
            # 原 cmdlet 负责把编码名称或代码页转换成 Encoding。
            $metadata.Parameters['Encoding'].ParameterType = [object]
        }
        $proxy = [System.Management.Automation.ProxyCommand]::Create($metadata)
        $anchor = '$scriptCmd = {& $wrappedCmd @PSBoundParameters }'
        if (!$proxy.Contains($anchor)) { continue }
        $flag = if ($name -eq 'Out-File') { ' -outFile' } else { '' }
        $setup = ''
        $pipeline = $anchor
        if ($name -eq 'Out-File') {
            # Redirection binds FilePath. Treat it literally, but keep explicit -FilePath
            # wildcard expansion for callers who request native wildcard behaviour.
            $setup = @'
        $redirect = !$MyInvocation.Line -and $PSBoundParameters.ContainsKey('FilePath')
        if ($redirect) {
            $PSBoundParameters['LiteralPath'] = $PSBoundParameters['FilePath']
            $null = $PSBoundParameters.Remove('FilePath')
        }
'@
            if ($PSVersionTable.PSVersion.Major -eq 5) {
                $flag += ' -pin:($redirect -or $MyInvocation.ExpectingInput)'
                # Out-String emits nothing for a null record. Let the native writer
                # emit its encoding preamble only if a record actually arrives.
                $proxy = $proxy.Replace('$steppablePipeline.Process($_)', @'
        if ($firstWrite -and $null -eq $_) {
            & $wrappedCmd @firstWrite -InputObject $null
        }
        $firstWrite = $null
        $steppablePipeline.Process($_)
'@)
                # 5.1 uses BindForExpression for "$values > file" and skips End there.
                # For expressions, open/truncate once, then use
                # one streaming formatter for the entire pipeline. Each completed line
                # is written without retaining a file handle that can block the next >>.
                $pipeline = @'
        $expression = $redirect -and [Diagnostics.StackTrace]::new().GetFrames().GetMethod().Name -contains 'BindForExpression'
        $firstWrite = $null
        if ($expression -or $MyInvocation.ExpectingInput) {
            $destination = $PSBoundParameters['LiteralPath']
            if ($PSCmdlet.ShouldProcess($destination)) {
                $write = @{} + $PSBoundParameters
                $write['Confirm'] = $false
                @() | & $wrappedCmd @write
                $write['Append'] = $true
                $null = $write.Remove('NoClobber')
                $firstWrite = $write
            }
        }
        if ($expression -and $firstWrite) {
            $fileEncoding = $write['Encoding']
            $scriptCmd = {
                ForEach-Object -Begin { $view = $null } -Process {
                    # The default custom-object table waits for End to size its columns.
                    # A fixed-width view streams even a short array of objects immediately.
                    $custom = $_.PSObject.BaseObject -is [System.Management.Automation.PSCustomObject]
                    if ($view -and !$custom) {
                        try { $view.End() } finally { $view.Dispose(); $view = $null }
                    }
                    if (!$view -and $custom) {
                        $names = @($_.PSObject.Properties.Name)
                        # PowerShell defaults to a list above four properties.
                        if ($names.Count -in 1..4) {
                            $width = [Math]::Max(1, [int][Math]::Floor($Host.UI.RawUI.BufferSize.Width / $names.Count) - 1)
                            # A string Expression is a wildcard pattern, even for names like Key[1].
                            # Capture only the property name, not the proxy's validated parameters.
                            $columns = foreach ($key in $names) {
                                $value = & { param($name) { $_.PSObject.Properties[$name].Value }.GetNewClosure() } $key
                                @{ Label=$key; Width=$width; Expression=$value }
                            }
                            $view = { Format-Table -Property $columns -Wrap }.GetSteppablePipeline()
                            $view.Begin($true)
                        }
                    }
                    if ($view) { $view.Process($_) } else { $_ }
                } | Microsoft.PowerShell.Utility\Out-String -Stream |
                    ForEach-Object {
                        Microsoft.PowerShell.Management\Add-Content -LiteralPath $destination -Encoding $fileEncoding -Value $_
                    }
            }
        } elseif ($firstWrite) {
            # An upstream throw skips End in 5.1. Keep only the formatter alive
            # between records, never a steppable Out-File holding the file open.
            $format = @{}
            if ($Width) { $format['Width'] = $Width }
            $scriptCmd = {
                Microsoft.PowerShell.Utility\Out-String -Stream @format | ForEach-Object {
                    & $wrappedCmd @write -InputObject $_
                }
            }
        } elseif ($expression -or $MyInvocation.ExpectingInput) {
            $scriptCmd = { Out-Null }
        } else {
            $scriptCmd = {& $wrappedCmd @PSBoundParameters }
        }
'@
            }
        }
        $setup += "`n        Set-UmekoAppendEncoding `$PSBoundParameters" + $flag
        $proxy = $proxy.Replace($anchor, ($setup + "`n        " + $pipeline))
        Microsoft.PowerShell.Management\Set-Item -LiteralPath "Function:script:$name" -Value ([ScriptBlock]::Create($proxy))
    }
}
