import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmdirSync, rmSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const directory = join(process.env.SystemRoot || process.env.windir || "", "System32", "WindowsPowerShell", "v1.0");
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
'中文','中文' > '重定向.txt'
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
Add-Content -LiteralPath 'original-unicode.txt' -Value '追加'
Add-Content -LiteralPath 'original-utf8.txt' -Value '中文'
Add-Content -LiteralPath 'original-utf8.txt' -Value '中文'
'追加' | Out-File -LiteralPath 'out-file-unicode.txt' -Append
'追加' >> 'redirect-unicode.txt'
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
  assert.deepEqual(readFileSync(join(cwd, "重定向.txt")), withDefault(4));
  assert.deepEqual(readFileSync(join(cwd, "二次追加.txt")), withDefault(2));
  for (const filename of ["redirect-bom.txt", "append-utf8.txt"]) {
    assert.deepEqual(readFileSync(join(cwd, filename)), Buffer.concat([bom, utf8, utf8]));
  }
  assert.deepEqual(readFileSync(join(cwd, "redirect-bomless.txt")), Buffer.concat([utf8, utf8]));
  assert.deepEqual(readFileSync(join(cwd, "original-utf8.txt")), Buffer.from(text.repeat(3)));
  const systemBytes = readFileSync(join(cwd, "append-system-encoding.bin"));
  assert.deepEqual(readFileSync(join(cwd, "original-gbk.txt")), Buffer.concat([gbk, systemBytes]));
  assert.deepEqual(readFileSync(join(cwd, "redirect-gbk.txt")), Buffer.concat([gbk, systemBytes]));
  for (const filename of ["redirect-unicode.txt", "out-file-unicode.txt", "original-unicode.txt"]) {
    const bytes = readFileSync(join(cwd, filename));
    const expected = "\uFEFF中文\r\n追加\r\n";
    assert.equal(bytes.toString("utf16le"), expected, filename);
    assert.deepEqual(bytes, Buffer.from(expected, "utf16le"), filename);
  }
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
  await t.test("Out-File pins relative paths and distinguishes null, no input and empty strings", t => {
    const cwd = mkdtempSync(join(tmpdir(), "powershell-output-"));
    t.after(() => rmSync(cwd, { recursive: true, force: true }));
    mkdirSync(join(cwd, "sub"));
    const read = name => readFileSync(join(cwd, name));
    const untouched = Buffer.from("untouched");
    writeFileSync(join(cwd, "sub", "out.txt"), untouched);
    writeFileSync(join(cwd, "preview.txt"), untouched);
    const script = prefix + `
$ErrorActionPreference = 'Stop'
function Move-WhileWriting {
    1..3 | ForEach-Object {
        if ($_ -eq 2) { Set-Location sub }
        $_
    }
}
Move-WhileWriting | Out-File out.txt -Encoding UTF8
Set-Location ..
Move-WhileWriting | Out-File -LiteralPath 'new[1].txt' -NoClobber
Set-Location ..
Move-WhileWriting | Out-File preview.txt -WhatIf
Set-Location ..
'old' > existing.txt
$null > existing.txt
'old' > empty.txt
@() > empty.txt
'old' > blank.txt
"" > blank.txt
$null | Out-File explicit.txt -Encoding Unicode
`;
    writeFileSync(join(cwd, "output.ps1"), "\uFEFF" + script);
    const result = spawnSync(powershell, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
      "-File", "output.ps1"], { cwd, encoding: "utf8", windowsHide: true, timeout: 15_000 });
    assert.equal(result.error, undefined);
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stderr, "");
    const lines = Buffer.from("\uFEFF1\r\n2\r\n3\r\n");
    assert.deepEqual(read("out.txt"), lines);
    assert.deepEqual(read("new[1].txt"), lines);
    assert.deepEqual(read("preview.txt"), untouched);
    assert.deepEqual(readdirSync(join(cwd, "sub")), ["out.txt"]);
    assert.deepEqual(read("sub/out.txt"), untouched);
    assert.deepEqual(read("existing.txt"), Buffer.from("efbbbf", "hex"));
    assert.deepEqual(read("empty.txt"), Buffer.alloc(0));
    assert.deepEqual(read("blank.txt"), Buffer.from("efbbbf0d0a", "hex"));
    assert.deepEqual(read("explicit.txt"), Buffer.from("fffe", "hex"));
  });
  await t.test("an upstream throw releases Out-File before the next append", t => {
    const cwd = mkdtempSync(join(tmpdir(), "powershell-unlock-"));
    t.after(() => {
      for (const name of readdirSync(cwd)) unlinkSync(join(cwd, name));
      rmdirSync(cwd);
    });
    const script = prefix + `
try {
    1..3 | ForEach-Object {
        if ($_ -eq 2) { throw 'stop' }
        $_
    } | Out-File result.txt
} catch {
    if ($_.Exception.Message -ne 'stop') { throw }
}
'after' >> result.txt
`;
    writeFileSync(join(cwd, "unlock.ps1"), "\uFEFF" + script);
    const result = spawnSync(powershell, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
      "-File", "unlock.ps1"], {cwd, encoding: "utf8", windowsHide: true, timeout: 15_000});
    assert.equal(result.error, undefined);
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stderr, "");
    assert.deepEqual(readFileSync(join(cwd, "result.txt")), Buffer.from("\uFEFF1\r\nafter\r\n"));
  });
  await t.test("formatted output, literal targets and append bytes", checkRedirects);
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

function checkRedirects(t) {
  const cwd = mkdtempSync(join(tmpdir(), "powershell-redirect-"));
  t.after(() => {
    for (const name of readdirSync(cwd)) unlinkSync(join(cwd, name));
    rmdirSync(cwd);
  });
  const read = name => readFileSync(join(cwd, name));
  const seed = "原文\r\n";
  const encodings = {
    utf8: s => Buffer.from("\uFEFF" + s),
    bomless: s => Buffer.from(s),
    le: s => Buffer.from("\uFEFF" + s, "utf16le"),
    be: s => Buffer.from("\uFEFF" + s, "utf16le").swap16(),
  };
  const commands = {
    redirect: p => "'追加' >> '" + p + "'",
    add: p => "Add-Content -LiteralPath '" + p + "' -Value '追加'",
    out: p => "'追加' | Out-File -Append -LiteralPath '" + p + "'",
  };
  const matrix = [];
  for (const [encoding, encode] of Object.entries(encodings)) {
    for (const [op, command] of Object.entries(commands)) {
      const name = encoding + "-" + op;
      writeFileSync(join(cwd, name), encode(seed));
      matrix.push({name, command: command(name), expected: encode(seed + "追加\r\n")});
    }
  }
  writeFileSync(join(cwd, "foo1.txt"), "untouched");
  writeFileSync(join(cwd, "locked.txt"), encodings.be(seed));
  const script = prefix + `
$rows = 1..3 | ForEach-Object { [pscustomobject]@{Name = "item$_"; Value = $_} }
$rows | Format-Table | Microsoft.PowerShell.Utility\\Out-File -Encoding UTF8 table.ref
$rows | Format-List | Microsoft.PowerShell.Utility\\Out-File -Encoding UTF8 -Append table.ref
$rows | Format-Table > table.txt
$rows | Format-List >> table.txt
$rows | Microsoft.PowerShell.Utility\\Out-File -Encoding UTF8 implicit.ref
$rows | Write-Output > implicit.txt
$rows > array.txt
$v = @([pscustomobject]@{'Key[1]'='left';Key1='right'})
$v > brackets.txt
'甲' > 'foo[1].txt'
if ([IO.File]::ReadAllText((Join-Path $PWD 'foo[1].txt')) -cne ('甲' + [Environment]::NewLine)) {
    throw 'Redirection did not release the literal file'
}
'乙' >> 'foo[1].txt'
'丙' | Out-File -Append -LiteralPath 'foo[1].txt'
${matrix.map(entry => entry.command).join("\n")}
$target = Join-Path $PWD 'locked.txt'
# Exercise the repeated-call path in Windows PowerShell before denying reads.
1..40 | ForEach-Object { $_ | Out-File warmup.txt }
$lock = [IO.File]::Open($target, 'Open', 'Write', 'Write')
try {
    foreach ($action in @({ '追加' >> 'locked.txt' }, { '追加' | Out-File locked.txt -Append }, { Add-Content locked.txt '追加' })) {
        try { & $action } catch { $_.Exception.Message; continue }
        throw 'Append succeeded without read access'
    }
} finally { $lock.Dispose() }
`;
  writeFileSync(join(cwd, "regression.ps1"), "\uFEFF" + script);
  const result = spawnSync(powershell, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
    "-File", join(cwd, "regression.ps1")], {cwd, encoding: "utf8", windowsHide: true, timeout: 20_000});
  assert.equal(result.error, undefined);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stderr, "");
  assert.equal(result.stdout.match(/cannot determine.*encoding/gi)?.length, 3);
  assert.deepEqual(read("locked.txt"), encodings.be(seed));
  assert.deepEqual(read("table.txt"), read("table.ref"));
  assert.deepEqual(read("implicit.txt"), read("implicit.ref"));
  assert.equal(read("table.txt").toString().match(/Name\s+Value/g)?.length, 1);
  assert.equal(read("implicit.txt").toString().match(/Name\s+Value/g)?.length, 1);
  const array = read("array.txt").toString();
  assert.equal(array.match(/Name\s+Value/g)?.length, 1);
  assert.deepEqual(array.match(/item\d/g), ["item1", "item2", "item3"]);
  assert.match(array, /item1\s+1\s+item2\s+2\s+item3\s+3/);
  assert.deepEqual(read("brackets.txt").toString().trim().split(/\s+/),
    ["Key[1]", "Key1", "------", "----", "left", "right"]);
  assert.deepEqual(read("foo[1].txt"), encodings.utf8("甲\r\n乙\r\n丙\r\n"));
  assert.equal(read("foo1.txt").toString(), "untouched");
  for (const {name, expected} of matrix) assert.deepEqual(read(name), expected, name);
}
