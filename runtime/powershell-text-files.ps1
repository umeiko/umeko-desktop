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
function Set-UmekoAppendEncoding($parameters, [switch]$outFile) {
    if ($parameters.ContainsKey('Encoding') -or $parameters.ContainsKey('AsByteStream') -or
        $parameters['WhatIf']) { return }
    if ($outFile -and !$parameters['Append']) {
        if ($PSVersionTable.PSVersion.Major -eq 5) { $parameters['Encoding'] = 'UTF8' }
        return
    }

    $path = $parameters['LiteralPath']
    if (!$path) {
        $path = if ($outFile) { $parameters['FilePath'] } else { $parameters['Path'] }
        if (!$path -or @($path).Count -ne 1 -or
            [System.Management.Automation.WildcardPattern]::ContainsWildcardCharacters(@($path)[0])) { return }
    }
    if (@($path).Count -ne 1) { return }
    $provider = $drive = $null
    try {
        $target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath(
            @($path)[0], [ref]$provider, [ref]$drive)
    } catch { return }
    if ($provider.Name -ne 'FileSystem' -or $parameters.ContainsKey('Stream')) { return }

    $legacy = $PSVersionTable.PSVersion.Major -eq 5
    $encoding = if ($legacy) { 'UTF8' } else { [System.Text.UTF8Encoding]::new($false) }
    if ([System.IO.File]::Exists($target)) {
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
        } catch [System.Text.DecoderFallbackException] {
            $encoding = if ($legacy) { 'Default' } else { [System.Text.CodePagesEncodingProvider]::Instance.GetEncoding(0) }
        } catch { return }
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
        $setup = 'Set-UmekoAppendEncoding $PSBoundParameters' + $flag + "`n"
        if ($name -eq 'Out-File' -and $PSVersionTable.PSVersion.Major -eq 5) {
            # 5.1 的重定向没有调用行，也不执行代理的 end。逐条关闭文件，避免下一次 >> 被锁住。
            $setup += @'
        $redirect = !$MyInvocation.Line
        if ($redirect) {
            @() | & $wrappedCmd @PSBoundParameters
            $PSBoundParameters['Append'] = $true
            return
        }
'@
            $proxy = $proxy.Replace('$steppablePipeline.Process($_)', @'
        if ($redirect) {
            & $wrappedCmd @PSBoundParameters
        } else {
            $steppablePipeline.Process($_)
        }
'@)
            $proxy = $proxy.Replace('$steppablePipeline.End()', 'if (!$redirect) { $steppablePipeline.End() }')
        }
        $proxy = $proxy.Replace($anchor, ($setup + "`n        " + $anchor))
        Microsoft.PowerShell.Management\Set-Item -LiteralPath "Function:script:$name" -Value ([ScriptBlock]::Create($proxy))
    }
}
