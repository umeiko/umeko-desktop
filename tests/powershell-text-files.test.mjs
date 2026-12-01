import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmdirSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const directory = join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0");
const powershell = join(directory, "powershell.exe");
const prefix = readFileSync(new URL("../runtime/powershell-text-files.ps1", import.meta.url), "utf8");

test("Windows PowerShell writes UTF-8 and appends using the existing file encoding", {
  skip: process.platform !== "win32",
}, t => {
  const cwd = mkdtempSync(join(tmpdir(), "powershell-text-files-test-"));
  t.after(() => {
    for (const name of readdirSync(cwd)) unlinkSync(join(cwd, name));
    rmdirSync(cwd);
  });
  const text = "中文\r\n";
  const utf8 = Buffer.from(text, "utf8");
  const unicode = Buffer.from("\uFEFF" + text, "utf16le");
  writeFileSync(join(cwd, "original-utf8.txt"), utf8);
  writeFileSync(join(cwd, "original-unicode.txt"), unicode);
  const script = `[Console]::OutputEncoding = [Text.Encoding]::UTF8\n` + prefix + `
Set-Content -LiteralPath '新建.txt' -Value '中文'
Add-Content -LiteralPath '追加新建.txt' -Value '中文'
'中文' | Out-File -LiteralPath '输出.txt'
'中文' > '重定向.txt'
Add-Content -LiteralPath 'original-unicode.txt' -Value '中文'
Add-Content -LiteralPath 'original-utf8.txt' -Value '中文'
Add-Content -LiteralPath 'original-utf8.txt' -Value '中文'
Set-Content -LiteralPath '显式.txt' -Value '中文' -Encoding Unicode
`;
  writeFileSync(join(cwd, "fixture.ps1"), "\uFEFF" + script);
  const result = spawnSync(powershell, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
    "-File", join(cwd, "fixture.ps1")], { cwd, encoding: "utf8", timeout: 20_000, windowsHide: true });
  assert.equal(result.error, undefined);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stderr, "");
  for (const filename of ["新建.txt", "追加新建.txt", "输出.txt", "重定向.txt"]) {
    assert.deepEqual(readFileSync(join(cwd, filename)), Buffer.from("\uFEFF" + text, "utf8"));
  }
  assert.deepEqual(readFileSync(join(cwd, "original-utf8.txt")), Buffer.from(text.repeat(3), "utf8"));
  assert.deepEqual(readFileSync(join(cwd, "original-unicode.txt")), Buffer.from("\uFEFF" + text.repeat(2), "utf16le"));
  assert.deepEqual(readFileSync(join(cwd, "显式.txt")), unicode);
});
