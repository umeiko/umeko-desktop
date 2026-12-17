import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmdirSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const directory = join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0");
const powershell = join(directory, "powershell.exe");
const prefix = readFileSync(new URL("../runtime/powershell-text-files.ps1", import.meta.url), "utf8");

function checkTextFiles(t, executable, legacy) {
  const cwd = mkdtempSync(join(tmpdir(), "powershell-text-files-test-"));
  t.after(() => {
    for (const name of readdirSync(cwd)) unlinkSync(join(cwd, name));
    rmdirSync(cwd);
  });
  const text = "中文\r\n";
  const utf8 = Buffer.from(text, "utf8");
  const bom = Buffer.from("\uFEFF", "utf8");
  const gbk = Buffer.from("d6d0cec40d0a", "hex");
  const appended = "追加é\r\n";
  const unicode = Buffer.from("\uFEFF" + text, "utf16le");
  writeFileSync(join(cwd, "receive.cjs"), "process.stdin.pipe(process.stdout);");
  writeFileSync(join(cwd, "original-utf8.txt"), utf8);
  writeFileSync(join(cwd, "original-unicode.txt"), unicode);
  writeFileSync(join(cwd, "out-file-unicode.txt"), unicode);
  writeFileSync(join(cwd, "redirect-unicode.txt"), unicode);
  writeFileSync(join(cwd, "redirect-bom.txt"), Buffer.concat([bom, utf8]));
  writeFileSync(join(cwd, "redirect-bomless.txt"), utf8);
  writeFileSync(join(cwd, "append-utf8.txt"), Buffer.concat([bom, utf8]));
  writeFileSync(join(cwd, "redirect-gbk.txt"), gbk);
  writeFileSync(join(cwd, "original-gbk.txt"), gbk);
  const script = `[Console]::OutputEncoding = [Text.Encoding]::UTF8\n` + prefix + `
Set-Content -LiteralPath '新建.txt' -Value '中文'
Add-Content -LiteralPath '追加新建.txt' -Value '中文'
'中文' | Out-File -LiteralPath '输出.txt'
'中文' > '重定向.txt'
'中文' >> '重定向.txt'
'中文' >> '重定向.txt'
'中文' >> '二次追加.txt'
'中文' >> '二次追加.txt'
'中文' >> 'redirect-bom.txt'
'中文' >> 'redirect-bomless.txt'
'中文' | Out-File -LiteralPath 'append-utf8.txt' -Append
'中文' | Out-File -LiteralPath 'append-new.txt' -Append
'${appended.trimEnd()}' >> 'redirect-gbk.txt'
Add-Content -LiteralPath 'original-gbk.txt' -Value '${appended.trimEnd()}'
$nativeEncoding = ${legacy ? "[Text.Encoding]::Default" : "[System.Text.CodePagesEncodingProvider]::Instance.GetEncoding(0)"}
[IO.File]::WriteAllBytes((Join-Path $PWD 'append-system-encoding.bin'), $nativeEncoding.GetBytes('${appended.trimEnd()}' + [Environment]::NewLine))
Add-Content -LiteralPath 'original-unicode.txt' -Value '中文'
Add-Content -LiteralPath 'original-utf8.txt' -Value '中文'
Add-Content -LiteralPath 'original-utf8.txt' -Value '中文'
'中文' | Out-File -LiteralPath 'out-file-unicode.txt' -Append ${legacy ? "-Encoding Unicode" : ""}
'中文' >> 'redirect-unicode.txt'
Set-Content -LiteralPath '显式.txt' -Value '中文' -Encoding Unicode
Add-Content -LiteralPath '显式追加.txt' -Value '中文' -Encoding Unicode
'中文' | Out-File -LiteralPath '显式输出.txt' -Encoding Unicode
${legacy ? "" : "'中文' | Out-File -LiteralPath '代码页.txt' -Encoding 936"}
'中文' | & '${process.execPath.replaceAll("'", "''")}' './receive.cjs'
`;
  writeFileSync(join(cwd, "fixture.ps1"), "\uFEFF" + script);
  const result = spawnSync(executable, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
    "-File", join(cwd, "fixture.ps1")], { cwd, encoding: "utf8", timeout: 20_000, windowsHide: true });
  assert.equal(result.error, undefined);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stderr, "");
  assert.equal(result.stdout, text);
  const withDefault = count => Buffer.concat([legacy ? bom : Buffer.alloc(0), Buffer.from(text.repeat(count))]);
  for (const filename of ["新建.txt", "追加新建.txt", "输出.txt", "append-new.txt"]) {
    assert.deepEqual(readFileSync(join(cwd, filename)), withDefault(1));
  }
  assert.deepEqual(readFileSync(join(cwd, "重定向.txt")), withDefault(3));
  assert.deepEqual(readFileSync(join(cwd, "二次追加.txt")), withDefault(2));
  for (const filename of ["redirect-bom.txt", "append-utf8.txt"]) {
    assert.deepEqual(readFileSync(join(cwd, filename)), Buffer.concat([bom, utf8, utf8]));
  }
  assert.deepEqual(readFileSync(join(cwd, "redirect-bomless.txt")), Buffer.concat([utf8, utf8]));
  assert.deepEqual(readFileSync(join(cwd, "original-utf8.txt")), Buffer.from(text.repeat(3)));
  const systemBytes = readFileSync(join(cwd, "append-system-encoding.bin"));
  const appendedUtf8 = Buffer.from(appended, "utf8");
  assert.deepEqual(readFileSync(join(cwd, "original-gbk.txt")), Buffer.concat([gbk, systemBytes]));
  assert.deepEqual(readFileSync(join(cwd, "redirect-gbk.txt")), Buffer.concat([gbk, legacy ? appendedUtf8 : systemBytes]));
  const unicodePair = Buffer.concat([unicode, Buffer.from(text, "utf16le")]);
  assert.deepEqual(readFileSync(join(cwd, "original-unicode.txt")), unicodePair);
  assert.deepEqual(readFileSync(join(cwd, "out-file-unicode.txt")), unicodePair);
  assert.deepEqual(readFileSync(join(cwd, "redirect-unicode.txt")),
    legacy ? Buffer.concat([unicode, utf8]) : unicodePair);
  for (const filename of ["显式.txt", "显式追加.txt", "显式输出.txt"]) {
    assert.deepEqual(readFileSync(join(cwd, filename)), unicode);
  }
  if (!legacy) {
    assert.deepEqual(readFileSync(join(cwd, "代码页.txt")), Buffer.from("d6d0cec40d0a", "hex"));
  }
}

test("Windows PowerShell writes UTF-8 and appends using the existing file encoding", {
  skip: process.platform !== "win32",
}, async t => {
  await t.test("Windows PowerShell 5.1", t => checkTextFiles(t, powershell, true));
  await t.test("Windows PowerShell 5.1 with ConstrainedLanguage", t => {
    const cwd = mkdtempSync(join(tmpdir(), "powershell-restricted-text-files-test-"));
    t.after(() => {
      for (const name of readdirSync(cwd)) unlinkSync(join(cwd, name));
      rmdirSync(cwd);
    });
    const script = "$ErrorActionPreference = 'Stop'\n$ExecutionContext.SessionState.LanguageMode = 'ConstrainedLanguage'\n" +
      prefix + "\n'中文' | Out-File -LiteralPath '文本.txt'\nWrite-Output $ExecutionContext.SessionState.LanguageMode\n";
    const result = spawnSync(powershell, ["-NoProfile", "-NonInteractive", "-EncodedCommand",
      Buffer.from(script, "utf16le").toString("base64")], { cwd, encoding: "utf8", windowsHide: true, timeout: 15_000 });
    assert.equal(result.error, undefined);
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stdout.trim(), "ConstrainedLanguage");
    assert.deepEqual(readFileSync(join(cwd, "文本.txt")), Buffer.from("\uFEFF中文\r\n", "utf8"));
  });
  const version = spawnSync("pwsh.exe", ["-NoProfile", "-NonInteractive", "-Command", "$PSVersionTable.PSVersion.Major"], {
    encoding: "utf8", timeout: 10_000, windowsHide: true,
  });
  const available = version.status === 0 && Number(version.stdout.trim()) >= 7;
  await t.test("PowerShell 7", {skip: !available}, t => checkTextFiles(t, "pwsh.exe", false));
});
