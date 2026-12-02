import { closeSync, openSync, rmSync, writeFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { join, win32 } from "node:path";

// 按常驻宿主的规则计算每项参数的引号，并计入 CreateProcessW 的终止空字符。
export function windowsArgvUnits(file, args) {
  return [file, ...args].reduce((units, arg) => {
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
  // Windows PowerShell 5.1 会在编码命令中将进度和错误写为 CLIXML。
  // 现有启动器逐项传递参数，因此 5.1 可按原样接收多行 -Command。
  const transport = legacy ? ["-Command", command] :
    ["-OutputFormat", "Text", "-EncodedCommand", Buffer.from(command, "utf16le").toString("base64")];
  const inline = wrap(file, [...options, ...transport]);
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
