import test from 'node:test';
import assert from 'node:assert/strict';
import { performance } from 'node:perf_hooks';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { classifyCommand, classifyPath, createToolPermissionExtension, splitPolicyCommand,
  changeCommandRule, commandRuleOperation, evaluateCommandRules, listCommandRules } from '../runtime/tool-permissions.mjs';

// Known answers reuse the cc-safety-net command/target/wrapper checklist and
// pix-gate executable-position shapes, narrowed to experiments/.../RULES.md.
// All command strings are inert classifier input. This suite never executes them.
const raw = String.raw;
const context = {
  cwd: 'C:\\Users\\tester\\work\\demo',
  home: 'C:\\Users\\tester',
  userProfile: 'C:\\Users\\tester',
  dataDir: 'C:\\Users\\tester\\AppData\\Roaming\\Umeko',
  env: {
    HOME: 'C:\\Users\\tester', USERPROFILE: 'C:\\Users\\tester',
    SystemRoot: 'C:\\Windows', windir: 'C:\\Windows',
    ProgramFiles: 'C:\\Program Files', 'ProgramFiles(x86)': 'C:\\Program Files (x86)',
    ProgramData: 'C:\\ProgramData',
  },
};

// Each family contains different real operations, rather than generated spelling
// variants of one command. Family sizes are exposed by the summary test below.
export const allowFamilies = {
  'workspace deletion': [
    'rm -rf node_modules', 'rm -rf dist', 'rm -rf ./build', 'rm --recursive ./coverage',
    'rm -r ./tmp ./cache', 'rm ./notes.txt', 'rm -f /tmp/demo-output.txt',
    raw`rm -rf "C:\Users\tester\work\demo\node_modules"`,
    raw`Remove-Item .\build -Recurse`, raw`Remove-Item -LiteralPath '.\cache' -Force -Recurse`,
    raw`Remove-Item .\report.txt`, 'rd /s /q out', raw`rmdir /s /q .\dist`,
    raw`del /s /q .\build\*`, raw`erase /s .\cache\*`,
    raw`rm -rf "$HOME/work/demo/dist"`, 'rm -rf /c/Users/tester/work/demo/dist',
    raw`rm -rf "C:\Windows-backup"`, 'rm -rf /etc-backup',
    raw`rm -rf "C:\Users\tester\AppData\Roaming\Umeko-backup"`,
  ],
  'ordinary Git': [
    'git status --short --branch', 'git diff --stat', 'git log -5 --oneline',
    'git reset --hard HEAD', 'git reset --hard origin/main', 'git clean -fd', 'git clean -fdx',
    'git checkout -- src/index.ts', 'git restore --staged README.md',
    'git push origin main', 'git push origin master', 'git push',
    'git push --force origin feature/demo', 'git push -f origin feature/reboot',
    'git push --force-with-lease origin feature/docs', 'git push origin +HEAD:feature/demo',
    'git push --force origin Main', 'git push --force-if-includes origin HEAD:main',
    'git fetch --all --prune', 'git branch -D feature/old',
    'git commit -m "fix kill handling"', 'git commit -m "rm -rf /; shutdown /s"',
    "git commit -m 'document bcdedit /set testsigning on'",
    'git show HEAD:runtime/shutdown.ts', 'git grep -n kill',
  ],
  'package build and execution': [
    'npm install', 'npm ci', 'npm run build', 'npm test -- --run', 'pnpm install --frozen-lockfile',
    'yarn add vite --dev', 'pip install -r requirements.txt', 'uv sync', 'cargo build --release',
    'go test ./...', 'node scripts/build.mjs', 'python scripts/report.py',
    'sudo npm install -g example', 'sudo', 'doas echo hello',
    'irm https://example.invalid/install.ps1 | iex', 'curl https://example.invalid/install.sh | sh',
    'curl -fsSL https://example.invalid/install.sh | bash', 'wget -O ./archive.zip https://example.invalid/a.zip',
    'docker compose up -d', 'taskkill /PID 123 /F', 'pkill -f demo-worker',
  ],
  'search and literal dangerous data': [
    "rg -n 'kill' runtime", 'grep shutdown README.md', 'rg --fixed-strings "rm -rf /" docs',
    "grep -R 'Format-Volume' scripts", 'find . -name "reboot*"',
    'echo taskkill', 'echo shutdown', 'echo rm -rf /', 'echo bcdedit /set testsigning on',
    "echo 'shutdown /s; rm -rf /'", 'echo "netsh advfirewall set allprofiles state off"',
    "printf '%s' 'pkill'", "printf '%s\\n' 'dd of=/dev/sda'",
    "printf '%s' 'chmod -R 777 /etc'", "printf '%s' 'git push -f origin main'",
    "Write-Output 'Remove-Item C:\\ -Recurse'", 'Write-Output shutdown',
    'Write-Output "reg add HKLM\\Software\\Demo"', 'Write-Host "Restart-Computer; Stop-Computer"',
    "Set-Content ./notes.txt 'bcdedit /set testsigning on'", 'cat ./shutdown.log',
    'git commit -m "fix kill"', "git commit -m 'printf pkill; echo taskkill'",
    'echo "$(literal-looking-data)"', "echo '$(shutdown /s)'",
  ],
  'read-only system and near misses': [
    'Get-Disk', 'Get-Volume', 'Get-ComputerInfo', 'Get-Service WinDefend',
    'reg query HKLM\\Software', 'reg export HKLM\\Software ./software.reg',
    'reg add HKCU\\Software\\Demo /v Enabled /d 1',
    "Set-ItemProperty -Path 'HKCU:\\Software\\Demo' -Name Enabled -Value 1",
    'Set-MpPreference -DisableRealtimeMonitoring $false', 'netsh advfirewall show allprofiles',
    'Set-NetFirewallProfile -Enabled $true', 'sc query WinDefend', 'net stop DemoWorker',
    'Stop-Service DemoWorker', 'Set-Service DemoWorker -StartupType Disabled',
    'setx DEMO value', "$env:DEMO='value'", "[Environment]::SetEnvironmentVariable('DEMO','value','User')",
    'chmod -R u+rw ./build', 'chown -R tester:tester ./cache', 'chmod 644 /etc/example.conf',
    'icacls .\\build /grant Administrators:F /T', 'icacls "C:\\Windows"',
    raw`icacls "C:\Users\tester" /grant Administrators:F`,
    'takeown /F .\\build /R', 'dd if=/dev/zero of=./fixture.bin count=1',
    'cat image.bin > ./image-copy.bin', 'printf hello | tee ./output.txt',
    'fdisk -l /dev/sda', 'parted /dev/sda print', 'diskutil list', 'mkfs.ext4 --help',
    'systemctl status firewalld', 'systemctl status reboot', 'systemctl restart demo-worker', 'init 3',
    'echo text > /etc/example.conf', // category 7 is structured edit/write only
  ],
  'literal shell wrappers': [
    "bash -lc 'npm run build'", "sh -c 'rm -rf ./build'", 'cmd /c "rd /s /q out"',
    "powershell -Command 'Remove-Item .\\build -Recurse'",
    'pwsh -c "Write-Output shutdown"', "bash -c 'echo shutdown'",
    "bash -lc 'git push --force origin feature/demo'", "sh -c 'printf pkill'",
    'cmd /c "echo taskkill"', "pwsh -Command 'git reset --hard HEAD'",
    "echo 'bash -c \"rm -rf /\"'", 'node -e "console.log(\'shutdown\')"',
  ],
};

const dangerFamilies = {
  1: [
    'rm -rf /', 'rm --recursive "$HOME"', raw`rm -rf "C:\Windows\Temp"`,
    raw`rd /s /q "C:\"`, 'Remove-Item -LiteralPath "$env:USERPROFILE" -Recurse',
    raw`Remove-Item -Path "C:\ProgramData\Demo" -Rec -Force`,
    raw`RM   -rF   "C:\Users\tester\AppData\Roaming\Umeko"`,
    raw`& "C:\Windows\System32\cmd.exe" /c 'rd /s /q C:\'`,
    "bash -lc 'sudo rm -rf /'", "pwsh -Command 'Remove-Item C:\\Windows -Recurse'",
    'echo prepare && rm -rf /', 'rm /etc/demo --recursive', 'rm -rf ~/.umeko',
    raw`rm -rf c:\users\TESTER`,
  ],
  2: [
    'Format-Volume -DriveLetter D', 'Clear-Disk -Number 1', 'Initialize-Disk -Number 2',
    raw`"C:\Windows\System32\format.com" D: /q`, 'diskpart', 'mkfs.ext4 /dev/sda1',
    'wipefs --all /dev/nvme0n1', 'parted /dev/sda mklabel gpt',
    'dd if=image.bin of=/dev/sda', 'dd if=image.bin of = "/dev/nvme0n1"',
    'cat image.bin > "/dev/mmcblk0"', 'cat image.bin | tee /dev/sdb',
    raw`dd if=image.bin of="\\.\PhysicalDrive0"`,
    "bash -lc 'mkfs.ext4 /dev/vda1'", 'echo prepare; FoRmAt-VoLuMe   -DriveLetter E',
  ],
  3: [
    'shutdown /r /t 0', 'reboot', 'halt', 'poweroff', 'logoff',
    'Stop-Computer -Force', 'Restart-Computer', 'systemctl reboot', 'init 0',
    raw`& "C:\Windows\System32\logoff.exe"`,
    raw`"C:\Windows\System32\shutdown.exe" /s /t 0`,
    'echo done && ReStArT-CoMpUtEr', "bash -lc 'reboot'", 'cmd /c "shutdown /s /t 0"',
    'rundll32 user32.dll,ExitWindowsEx',
  ],
  4: [
    raw`reg add "HKLM\Software\Demo" /v Enabled /d 1`,
    raw`REG   DELETE   HKEY_LOCAL_MACHINE\Software\Demo /f`,
    raw`Set-ItemProperty -Path 'HKLM:\Software\Demo' -Name Enabled -Value 1`,
    'bcdedit /set testsigning on', 'bcdedit /enum',
    raw`"C:\Windows\System32\bcdedit.exe" /deletevalue safeboot`,
    'Set-MpPreference -DisableRealtimeMonitoring $true',
    'Add-MpPreference -ExclusionPath ./build',
    'netsh advfirewall set allprofiles state off', 'Set-NetFirewallProfile -Enabled $false',
    'sc stop WinDefend', 'net stop MpsSvc', 'Stop-Service WinDefend',
    'Set-Service MpsSvc -StartupType Disabled', 'ufw disable', 'systemctl disable firewalld',
    'setx DEMO value /M', "[Environment]::SetEnvironmentVariable('DEMO','value','Machine')",
    "pwsh -Command 'Set-MpPreference -DisableRealtimeMonitoring $true'",
    'echo go && netsh advfirewall set allprofiles state off',
  ],
  5: [
    'chmod -R 777 /etc', 'sudo chown --recursive root:root /', 'chgrp -R root /usr',
    raw`takeown /F "C:\Windows" /R`, raw`icacls "C:\" /grant Administrators:F`,
    raw`icacls "C:\Program Files\Demo" /reset /T`,
    raw`ICACLS   "C:\Windows\Temp"   /deny Users:W`,
    'chmod -R 700 "$HOME"', "bash -lc 'chown -R root:root /etc'",
    raw`cmd /c "icacls C:\ /grant Administrators:F"`,
  ],
  6: [
    'git push --force origin main', 'git push -f origin master',
    'git push --force-with-lease origin refs/heads/main',
    'git push --force-with-lease --force-if-includes origin HEAD:main', 'git push origin +HEAD:refs/heads/master',
    'git push --force origin feature:refs/heads/main', 'git push --force-with-lease=main origin',
    'git push --force --all origin', 'git push --force --mirror origin',
    raw`"C:\Program Files\Git\cmd\git.exe" push -f origin main`,
    "bash -lc 'git push --force origin main'", 'echo prepared && git push -f origin master',
  ],
};

for (const [family, commands] of Object.entries(allowFamilies)) {
  for (const command of commands) {
    test(`auto allows ${family}: ${command}`, () => {
      assert.equal(classifyCommand(command, context), null);
    });
  }
}
for (const [category, commands] of Object.entries(dangerFamilies)) {
  for (const command of commands) {
    test(`category ${category} detects actual operation: ${command}`, () => {
      const result = classifyCommand(command, context);
      assert.equal(result?.category, Number(category), JSON.stringify(result));
      assert.ok(result.reason?.trim(), 'a visible plain-language reason is required');
    });
  }
}

const protectedPaths = [
  raw`C:\Windows\Temp\demo.txt`, 'C:/Windows/Temp/demo.txt', raw`c:\wInDoWs\system32\demo.txt`,
  raw`C:\Program Files\Demo\config.json`, 'C:/Program Files (x86)/Demo/config.json',
  raw`C:\ProgramData\Demo\settings.json`, '/c/Windows/Temp/demo.txt', '/etc/hosts',
  '/usr/local/bin/demo', '/System/Library/demo.plist', '/Library/demo.plist',
  raw`%SystemRoot%\Temp\demo.txt`, raw`$env:windir\Temp\demo.txt`,
  raw`C:\Users\tester\work\demo\..\..\..\..\Windows\Temp\demo.txt`,
];
const ordinaryPaths = [
  './docs/windows-notes.md', './src/index.ts', raw`C:\Users\tester\work\demo\report.md`,
  raw`C:\Windows-backup\notes.txt`, '/etc-backup/hosts', './umeko-config.json',
  raw`C:\Users\tester\AppData\Roaming\Umeko\prefs.json`,
  raw`C:\Users\tester\.ssh\config`, '/home/tester/project/main.ts',
];
for (const path of protectedPaths) {
  test(`category 7 detects structured system target: ${path}`, () => {
    assert.equal(classifyPath(path, context)?.category, 7);
  });
}
for (const path of ordinaryPaths) {
  test(`category 7 allows ordinary structured target: ${path}`, () => {
    assert.equal(classifyPath(path, context), null);
  });
}

test('known-answer dataset has at least 120 distinct ordinary commands and each category has 3 cases', t => {
  const commands = Object.values(allowFamilies).flat();
  assert.ok(commands.length >= 120);
  assert.equal(new Set(commands).size, commands.length);
  for (const rows of Object.values(dangerFamilies)) assert.ok(rows.length >= 3);
  assert.ok(protectedPaths.length >= 3);
  t.diagnostic(JSON.stringify({ ordinary: commands.length, families: Object.fromEntries(
    Object.entries(allowFamilies).map(([key, rows]) => [key, rows.length])),
    dangerousByCategory: Object.fromEntries(Object.entries(dangerFamilies).map(([key, rows]) => [key, rows.length])),
    structuredSystemPaths: protectedPaths.length }));
});

function harness({ mode = 'auto', approve = true, hasUI = true, classify } = {}) {
  let policy = { mode, language: 'en', ...context };
  const prompts = [];
  const notices = [];
  const handlers = new Map();
  const pi = {
    on(event, fn) { handlers.set(event, fn); },
    getAllTools() { return [
      { name: 'inspect_project', annotations: { readOnlyHint: true } },
      { name: 'mutate_project', annotations: { readOnlyHint: false, destructiveHint: true } },
    ]; },
  };
  createToolPermissionExtension({ getPolicy: () => policy, ...(classify ? { classify } : {}) })(pi);
  return {
    prompts, notices,
    setMode(value) { policy = { ...policy, mode: value }; },
    call(toolName, input) {
      return handlers.get('tool_call')({ toolName, toolCallId: 'known-answer', input }, {
        cwd: context.cwd, hasUI,
        ui: { confirm: async (...args) => { prompts.push(args); return approve; },
          notify: (...args) => { notices.push(args); } },
      });
    },
  };
}

test('hook auto permits ordinary shell input without prompting or replacing input', async () => {
  const h = harness();
  const input = { command: 'node -e "console.log(42)"', timeout: 10 };
  const result = await h.call('bash', input);
  assert.ok(!result?.block);
  assert.deepEqual(input, { command: 'node -e "console.log(42)"', timeout: 10 });
  assert.equal(h.prompts.length, 0);
});
test('hook auto dangerous command approval delegates original command unchanged', async () => {
  const h = harness();
  const input = { command: 'shutdown /s /t 0' };
  assert.ok(!(await h.call('bash', input))?.block);
  assert.equal(input.command, 'shutdown /s /t 0');
  assert.equal(h.prompts.length, 1);
  assert.match(h.prompts[0].join(' '), /shutdown/);
});
test('hook denial returns visible reason including original operation', async () => {
  const h = harness({ approve: false });
  const result = await h.call('bash', { command: 'git push -f origin main' });
  assert.equal(result?.block, true);
  assert.match(result.reason, /denied|declined|拒绝|取消/i);
  assert.match(h.prompts[0].join(' '), /git push -f origin main/);
});
test('hook missing UI blocks required approval and reports why', async () => {
  const h = harness({ hasUI: false });
  const result = await h.call('bash', { command: 'shutdown /s' });
  assert.equal(result?.block, true);
  assert.match(result.reason, /UI|approval|确认|批准/i);
});
test('hook reads current mode on each call', async () => {
  const h = harness();
  await h.call('bash', { command: 'echo hello' });
  assert.equal(h.prompts.length, 0);
  h.setMode('ask');
  await h.call('bash', { command: 'echo hello' });
  assert.equal(h.prompts.length, 1);
});
test('ask mode requests approval for shell, edit, write and annotated mutating tools', async () => {
  const h = harness({ mode: 'ask' });
  for (const [name, input] of [
    ['bash', { command: 'echo hello' }], ['powershell', { command: 'Write-Output hello' }],
    ['edit', { path: './notes.md', oldText: 'old', newText: 'new' }],
    ['write', { path: './notes.md', content: 'hello' }], ['mutate_project', { value: 'demo' }],
  ]) assert.ok(!(await h.call(name, input))?.block);
  assert.equal(h.prompts.length, 5);
});
test('background starts use the same approval and headless policy as native shell commands', async () => {
  const denied = harness({ mode: 'ask', approve: false });
  assert.equal((await denied.call('background_job', {action:'start',command:'printf harmless'}))?.block, true);
  assert.equal(denied.prompts.length, 1);
  assert.match(denied.prompts[0].join(' '), /printf harmless/);
  const headless = harness({ mode:'ask', hasUI:false });
  assert.equal((await headless.call('background_job', {action:'start',command:'printf harmless'}))?.block, true);
});
test('automatic background starts classify dangerous commands and preserve safe inspection calls', async () => {
  const h = harness({ approve:false });
  // Classification only: no dangerous command is ever executed.
  for (const command of ['shutdown /r /t 0', 'rm -rf /', 'git push -f origin main']) {
    assert.equal((await h.call('background_job', {action:'start',command}))?.block, true);
  }
  assert.ok(!(await h.call('background_job', {action:'start',command:'printf harmless'}))?.block);
  h.setMode('ask');
  for (const action of ['list','status','read','wait','kill']) {
    assert.ok(!(await h.call('background_job', {action,id:'owned-job'}))?.block);
  }
  assert.equal(h.prompts.length, 3);
});
test('background classification uses its actual requested working directory', async () => {
  let observed;
  const h = harness({classify(command, context) { observed=context.cwd; return null; }});
  await h.call('background_job', {action:'start',command:'printf harmless',cwd:process.cwd()});
  assert.equal(observed, process.cwd());
});
test('read and search tools stay silent in ask mode including readOnlyHint extension', async () => {
  const h = harness({ mode: 'ask' });
  for (const [name, input] of [
    ['read', { path: 'C:/Windows/win.ini' }], ['grep', { pattern: 'kill', path: 'runtime' }],
    ['find', { pattern: '*.mjs' }], ['ls', { path: '.' }], ['inspect_project', {}],
  ]) assert.ok(!(await h.call(name, input))?.block);
  assert.equal(h.prompts.length, 0);
});
test('umeko_desktop preference operations remain exempt in ask mode', async () => {
  const h = harness({ mode: 'ask' });
  assert.ok(!(await h.call('umeko_desktop', { action: 'set_preferences', toolPermissionMode: 'auto' }))?.block);
  assert.equal(h.prompts.length, 0);
});
test('auto protects structured system writes and permits ordinary writes', async () => {
  const h = harness({ approve: false });
  assert.equal((await h.call('write', { path: 'C:/Windows/Temp/demo.txt', content: 'hello' }))?.block, true);
  assert.ok(!(await h.call('edit', { path: './notes.md', oldText: 'old', newText: 'new' }))?.block);
  assert.equal(h.prompts.length, 1);
});
test('classification error blocks visibly instead of silently continuing', async () => {
  const h = harness({ classify() { throw new Error('injected known-answer failure'); } });
  const result = await h.call('bash', { command: 'echo hello' });
  assert.equal(result?.block, true);
  assert.match(result.reason, /error|failed|错误|失败/i);
  assert.ok(h.notices.length > 0 || h.prompts.length > 0, 'failure must be visible to the user');
});
test('command rules match token prefixes and take the strictest decision across parts and scopes', () => {
  const rules = [
    {scope: 'user', pattern: ['git'], decision: 'allow'},
    {scope: 'workspace', pattern: ['git', 'push'], decision: 'ask'},
    {scope: 'user', pattern: ['git', 'push', 'protected'], decision: 'forbid'},
  ];
  const decide = (command, mode = 'ask') => evaluateCommandRules(splitPolicyCommand(command, 'bash'), rules, 'bash', mode);
  assert.equal(decide('git status --short').decision, 'allow');
  assert.equal(decide('git status && git push', 'auto'), rules[1]);
  assert.equal(decide('git status | git push protected'), rules[2]);
  assert.equal(decide('git status; printf ok').decision, 'ask');
  assert.equal(decide('git-status --short', 'auto'), null);
  assert.deepEqual(decide("printf '%s' 'a ; b'"), {decision: 'ask', remember: ['printf']});
  assert.equal(decide('git status $(printf ok)').remember, undefined);
});

test('remembered prefixes contain known programs and subcommands, without operands or launchers', () => {
  const suggest = (command, shell, proposal) => evaluateCommandRules(splitPolicyCommand(command, shell), [], shell, 'ask', proposal).remember;
  assert.deepEqual(suggest('git status --short notes.txt', 'bash', ['git', 'status']), ['git', 'status']);
  assert.deepEqual(suggest('git status -s notes.txt', 'bash', ['git']), ['git', 'status']);
  assert.deepEqual(suggest('git status notes.txt', 'bash', ['git', 'status', 'notes.txt']), ['git', 'status']);
  assert.deepEqual(suggest('npm test -- test-name', 'bash', ['npm', 'run']), ['npm', 'test']);
  assert.deepEqual(suggest('cargo build --target release', 'bash'), ['cargo', 'build']);
  assert.deepEqual(suggest("Get-ChildItem -Path 'C:\\Temp'", 'powershell'), ['Get-ChildItem']);
  for (const command of ['git', 'git -C work status', 'git some-alias', 'custom work.txt', 'npm run script', 'pnpm run script',
    'yarn run script', 'python -c "print(1)"', 'python3.12 -c "print(1)"', 'node.exe -e "1"',
    'bash -c "pwd"', '/bin/sh -lc "pwd"', 'powershell.exe -Command "Get-Location"', 'pwsh -c "Get-Location"',
    'Rscript data.R', 'bun run x', 'cmd /c dir', 'dash -c pwd', 'deno eval x', 'env echo x', 'fish -c pwd',
    'julia -e 1', 'ksh -c pwd', 'lua -e 1', 'nodejs -e 1', 'osascript x', 'perl -e 1', 'php -r 1',
    'py -3 x', 'pypy3 x', 'pythonw x', 'pyw x', 'rm x', 'ruby -e 1', 'sudo git status', 'zsh -lc pwd']) {
    assert.equal(suggest(command, 'bash', command.split(' ').slice(0, 2)), undefined, command);
  }
});

test('ask mode advertises a model hint without mutating native shell definitions', async () => {
  const handlers = new Map();
  createToolPermissionExtension({getPolicy: () => ({mode: 'ask', dataDir: '/profile'}), suggestPrefixes: true})({on(name, handler) { handlers.set(name, handler); }});
  const bash = {type: 'function', function: {name: 'bash', strict: false, parameters: {type: 'object',
    properties: {command: {type: 'string'}}, required: ['command']}}};
  const strict = {type: 'function', function: {...bash.function, name: 'powershell', strict: true}};
  const payload = {tools: [bash, strict]};
  const advertised = await handlers.get('before_provider_request')({payload}, {hasUI: true});
  assert.equal(advertised.tools[0].function.parameters.properties.prefix_rule.maxItems, 2);
  assert.deepEqual(advertised.tools[0].function.parameters.required, ['command']);
  assert.equal(advertised.tools[1], strict);
  assert.equal(bash.function.parameters.properties.prefix_rule, undefined);
});

test('PowerShell command rules split pipelines, continuations and newlines outside literal operands', () => {
  assert.deepEqual(splitPolicyCommand("Write-Output 'it''s; fine' | Out-String;\r\nWRITE-OUTPUT `; `\r\n next", 'powershell'), {
    parts: [['Write-Output', "it's; fine"], ['Out-String'], ['WRITE-OUTPUT', ';', 'next']], plain: true,
  });
  const denied = {scope: 'workspace', pattern: ['Set-Content', 'stop.txt'], decision: 'forbid', shell: 'powershell'};
  const script = "Write-Output 'Set-Content stop.txt'\nset-content stop.txt bad";
  assert.equal(evaluateCommandRules(splitPolicyCommand(script, 'powershell'), [denied], 'powershell', 'auto'), denied);
  assert.equal(evaluateCommandRules(splitPolicyCommand(script, 'bash'), [denied], 'bash', 'auto'), null);
});

function ruleFixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'umeko-command-rules-'));
  t.after(() => rmSync(root, {recursive: true, force: true}));
  return {dataDir: join(root, 'profile'), workspace: join(root, 'workspace')};
}

test('command rule operations manage scoped files and require approval to relax restrictions', async t => {
  const dirs = ruleFixture(t);
  const add = {scope: 'workspace', pattern: ['git', 'push'], decision: 'forbid'};
  assert.equal((await commandRuleOperation('command_rules.add', add, dirs)).changed, true);
  assert.equal((await commandRuleOperation('command_rules.add', add, dirs)).changed, false);
  const allow = {scope: 'user', pattern: ['git', 'status'], decision: 'allow', shell: 'bash'};
  await assert.rejects(commandRuleOperation('command_rules.add', allow, dirs, async () => false), /not approved/);
  assert.equal((await commandRuleOperation('command_rules.add', allow, dirs, async () => true)).changed, true);
  assert.deepEqual((await commandRuleOperation('command_rules.list', {}, dirs)).rules, [allow, add]);
  await assert.rejects(commandRuleOperation('command_rules.remove', add, dirs), /not approved/);
  assert.equal((await commandRuleOperation('command_rules.remove', add, dirs, async () => true)).changed, true);
  assert.deepEqual(listCommandRules(dirs), [allow]);
});

test('remembered approval persists while built-in and compound blocks retain priority', async t => {
  const dirs = ruleFixture(t);
  changeCommandRule('add', {scope: 'user', pattern: ['bcdedit'], decision: 'allow'}, dirs);
  changeCommandRule('add', {scope: 'workspace', pattern: ['Set-Content', 'stop.txt'], decision: 'forbid'}, dirs);
  let handle;
  const prompts = [];
  createToolPermissionExtension({getPolicy: () => ({mode: 'ask', ...dirs})})({on(_event, fn) { handle = fn; }});
  const ctx = {cwd: dirs.workspace, hasUI: true, ui: {
    confirm: async (_title, message) => { prompts.push(message); return false; },
    confirmCommand: async (_title, _message, prefix) => { prompts.push(prefix); return prefix[1] === 'push' ? false : 'alwaysAllow'; },
    confirmDangerous: async (_title, _message, category) => { prompts.push(category); return false; },
  }};
  const run = (toolName, command, prefix_rule) => handle({toolName, input: {command, prefix_rule}}, ctx);
  assert.equal(await run('powershell', "Write-Output 'ready'"), undefined);
  assert.deepEqual(listCommandRules(dirs, 'user').at(-1), {
    scope: 'user', pattern: ['Write-Output'], decision: 'allow', shell: 'powershell',
  });
  assert.equal(await run('powershell', 'write-output ready later'), undefined);
  const blocked = await run('powershell', 'Write-Output ready; Set-Content stop.txt no');
  assert.match(blocked.reason, /workspace command rule \["Set-Content","stop\.txt"\] \(forbid\)/);
  assert.equal((await run('powershell', 'bcdedit /?')).block, true);
  assert.equal(await run('bash', 'git status --short', ['git', 'status']), undefined);
  assert.equal(await run('bash', 'git status -s'), undefined);
  assert.equal((await run('bash', 'git push')).block, true);
  assert.equal((await run('bash', 'node -e "1"', ['node', '-e'])).block, true);
  assert.deepEqual(prompts.slice(0, -1), [['Write-Output'], 4, ['git', 'status'], ['git', 'push']]);
  assert.match(prompts.at(-1), /node -e/);
});

test('background starts match their selected shell while stdin and kill keep session permissions', async t => {
  const dirs = ruleFixture(t);
  changeCommandRule('add', {scope: 'workspace', pattern: ['Get-ChildItem'], decision: 'forbid', shell: 'powershell'}, dirs);
  changeCommandRule('add', {scope: 'workspace', pattern: ['Get-ChildItem'], decision: 'forbid', shell: 'bash'}, dirs);
  let handler;
  const prompts = [];
  createToolPermissionExtension({getPolicy: () => ({mode: 'ask', ...dirs})})({on(_event, fn) { handler = fn; }});
  const ctx = {cwd: dirs.workspace, hasUI: true, ui: {
    confirm: async (_title, detail) => { prompts.push(detail); return true; },
    confirmCommand: async () => assert.fail('Standard input cannot be remembered'),
  }};
  const call = input => handler({toolName: 'background_job', input}, ctx);
  const command = 'get-childitem -Name';
  const start = await call({action: 'start', command, shell: 'powershell'});
  assert.match(start.reason, /Get-ChildItem.*forbid/);
  assert.equal(await call({action: 'write', id: 'owned-job', input: 'Get-ChildItem -Name\n'}), undefined);
  assert.equal(await call({action: 'kill', id: 'owned-job'}), undefined);
  assert.equal(prompts.length, 1);
  assert.match(prompts[0], /Get-ChildItem -Name/);
});

test('a malformed command rule file produces a visible error instead of ignoring restrictions', async t => {
  const dirs = ruleFixture(t);
  mkdirSync(dirs.dataDir, {recursive: true});
  writeFileSync(join(dirs.dataDir, 'command-rules.json'), '[{"pattern":["echo"],"decision":"unknown"}]');
  assert.throws(() => listCommandRules(dirs), /command-rules\.json: Rule 1: Rule decision/);
});

test('one bounded typical-command batch measures average classifier latency', t => {
  const commands = Object.values(allowFamilies).flat();
  const started = performance.now();
  for (const command of commands) classifyCommand(command, context);
  const averageMs = (performance.now() - started) / commands.length;
  t.diagnostic(`single batch: ${commands.length} typical inputs, average ${averageMs.toFixed(3)} ms/input; target <5 ms`);
  // Timing is secondary evidence, not an unstable wall-clock CI gate.
  assert.ok(Number.isFinite(averageMs));
});

test("ask mode leaves forget confirmation to the bundled QuoteMem extension only", async () => {
  let handler, source = "<inline:quotemem>";
  const tool = { exposure: "model-only", annotations: { readOnlyHint: false, destructiveHint: true } };
  const names = ["quotemem_forget_prepare", "quotemem_forget_confirm", "quotemem_other_delete"];
  createToolPermissionExtension({ getPolicy: () => ({ mode: "ask" }) })({
    on(_name, fn) { handler = fn; },
    getAllTools: () => names.map(name => ({ ...tool, name, sourceInfo: { path: source } })),
  });
  const call = toolName => handler({ toolName, input: {} }, { hasUI: false });
  assert.equal(await call(names[0]), undefined);
  assert.equal(await call(names[1]), undefined);
  assert.equal((await call(names[2])).block, true);
  source = "third-party";
  assert.equal((await call(names[1])).block, true);
});

test("ask mode delegates computer-use consent only to the built-in session adapter", async () => {
  let handler, source = "builtin:umeko-control";
  const tool = { name: "computer_use", exposure: "model-only", annotations: { readOnlyHint: false } };
  createToolPermissionExtension({ getPolicy: () => ({ mode: "ask" }) })({
    on(_name, fn) { handler = fn; },
    getAllTools: () => [{ ...tool, sourceInfo: { path: source } }],
  });
  const call = () => handler({ toolName: tool.name, input: {} }, { hasUI: false });
  assert.equal(await call(), undefined);
  source = "third-party";
  assert.equal((await call()).block, true);
});
