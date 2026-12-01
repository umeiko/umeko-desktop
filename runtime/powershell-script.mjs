import { closeSync, openSync, rmSync, writeFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { join, win32 } from "node:path";

// Windows PowerShell 的编码命令在重定向时默认把错误和警告写成 CLIXML。
// 5.1 的控制台宿主会忽略 -OutputFormat Text 对错误流的设置。
const legacyTextErrors = `& {
    if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') { return }
    $flags = [Reflection.BindingFlags]'Instance,NonPublic,Public'
    $property = $Host.GetType().GetProperty('ExternalHost', $flags)
    if ($property) {
        $consoleHost = $property.GetValue($Host)
        $field = $consoleHost.GetType().GetField('wasInitialCommandEncoded', $flags)
        if ($field) { $field.SetValue($consoleHost, $false) }
    }
}
`;

// CreateProcessW 的上限计入空字符。用 Windows 原生参数加引号规则计算长度。
export function windowsArgvUnits(file, args) {
  return [file, ...args].reduce((units, arg) => {
    if (arg && !/[ \t"]/.test(arg)) return units + arg.length + 1;
    const quoted = arg.replace(/(\\*)"/g, '$1$1\\"').replace(/\\+$/, '$&$&');
    return units + quoted.length + 3;
  }, 0);
}

function fitsWindowsCommandLine({ file, args }) {
  const throughCmd = /(?:^|[\\/])cmd(?:\.exe)?$|\.(?:bat|cmd)$/i.test(file);
  return windowsArgvUnits(file, args) <= (throughCmd ? 8_192 : 32_767);
}

export function preparePowerShellScript(file, args, command, {
  wrap = (executable, argv) => ({ file: executable, args: argv }),
  directory = tmpdir(),
} = {}) {
  if (args.at(-1)?.toLowerCase() !== "-command") {
    throw new Error("Windows PowerShell requires a final -Command option");
  }
  const options = args.slice(0, -1);
  const legacy = win32.basename(file).toLowerCase() === "powershell.exe";
  // 文件执行和点调用需要补齐 -Command 的最后语句退出规则。
  const suffix = command.endsWith("`") ? "" : "\n;\nif (-not $?) { exit 1 }\n";
  const commandWithStatus = command + suffix;
  let script = command;
  if (legacy) {
    // 先设置控制台输出格式，再解析用户脚本。转义 PowerShell 识别的所有单引号。
    const literal = commandWithStatus.replace(/['\u2018\u2019\u201a\u201b]/g, "$&$&");
    script = legacyTextErrors + `try { . ([scriptblock]::Create('${literal}')) }
catch [System.Management.Automation.ParseException] {
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
    throw
}`;
  }
  const encoded = Buffer.from(script, "utf16le").toString("base64");
  const inline = wrap(file, [...options, "-OutputFormat", "Text", "-EncodedCommand", encoded]);
  if (fitsWindowsCommandLine(inline)) return inline;

  const path = join(directory, `powershell-${randomUUID()}.ps1`);
  const launch = wrap(file, [...options, "-File", path]);
  if (!fitsWindowsCommandLine(launch)) throw new Error("Windows PowerShell launcher arguments exceed the command-line limit");
  const cleanup = () => rmSync(path, { force: true });
  const handle = openSync(path, "wx");
  try {
    try { writeFileSync(handle, "\uFEFF" + commandWithStatus, "utf8"); }
    finally { closeSync(handle); }
  } catch (error) {
    cleanup();
    throw error;
  }
  return { ...launch, cleanup };
}
