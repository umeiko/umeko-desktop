# One PyInstaller analysis for the desktop and its console companion.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all


root = Path(SPECPATH).parent
runtime_files = (
    'package.json',
    'coordinator-skills.mjs',
    'cowork-tools.mjs',
    'pi-web-network.mjs',
    'cowork-local.mjs',
    'quick-ocr.mjs',
    'study-pdf.mjs',
    'cowork-subagents.mjs',
    'skills.mjs',
    'database-mcp.mjs',
    'markdown-preview.mjs',
    'math-service.mjs',
    'mermaid-service.cjs',
    'session-capabilities.mjs',
    'tool-visibility.mjs',
    'conversation-search.mjs',
    'session-files.mjs',
    'context-tokens.mjs',
    'session-archive-files.mjs',
    'session-archive-index.mjs',
    'tool-spill.mjs',
    'tool-failures.mjs',
    'session-archive.mjs',
    'session-fork.mjs',
    'update-engine.mjs',
    'package-install.mjs',
    'pet-catalog.mjs',
    'update-cleanup.mjs',
    'widget-market.mjs',
    'async-compaction.mjs',
    'compaction-policy.mjs', 'context-recovery.mjs',
    'bridge.mjs',
    'code-intel.mjs',
    'computer-use.mjs',
    'browser-use.mjs',
    'desktop-output.mjs',
    'input-queue.mjs',
    'widget-messages.mjs',
    'background-jobs.mjs',
    'shell-snapshot.mjs',
    'session-scratch.mjs',
    'command-process.mjs',
    'powershell-script.mjs',
    'command-output.mjs',
    'recent-images.mjs',
    'auxiliary-vision.mjs',
    'generation.mjs',
    'multimodal-tools.mjs',
    'quotemem.mjs',
    'http-retry-boundary.mjs',
    'system-prompt.mjs',
    'side-chat.mjs',
    'mcp-connection-pool.mjs',
    'windows-sandbox-mcp.mjs',
    'windows-sandbox.mjs',
    'process-guard.mjs',
    'tool-permissions.mjs',
    'apply-patch.mjs',
    'read-text.mjs',
    'powershell-text-files.ps1',
    'edit-tool.mjs',
    'editable-text.mjs',
    'subagents.mjs',
    'batch.mjs',
    'subagent-admission.mjs',
    'subagent-sdk.mjs',
    'subagent-settings.mjs',
    'subagent-defaults.mjs',
    'rpc-ui.mjs',
    'provider-policy.mjs',
    'resources.mjs',
    'chatbox.mjs',
    'network-retry.mjs',
    'pi-commands.mjs',
    'umeko-control.mjs',
    'user-hooks.mjs',
    'visible-text.mjs',
    'umeko-documents.mjs',
    'umeko-operations.json',
    'webview-component.mjs',
    'webview-component.json',
    'external-pi-bridge.mjs',
    'external-pi-extension.mjs',
)
data_files = (
    ('runtime/remote-*.mjs', 'runtime'),
    ('runtime/remote-exec-assets.json', 'runtime'),
    ('runtime/skills', 'runtime/skills'),
    ('bundled-skills', 'bundled-skills'),
    ('cowork-skills', 'cowork-skills'),
    ('build/desktop-plugin-resources', 'desktop-plugin-resources'),
    ('plugin-runtime', 'plugin-runtime'),
    ('build/builtin-widgets', 'umeko-plugins'),
    ('app/qml', 'app/qml'),
    ('app/theme-prompt.txt', 'app'),
    ('app/character-defaults.json', 'app'),
    ('app/provider-presets.json', 'app'),
    ('app/icons', 'app/icons'),
    ('runtime/umeko-docs', 'runtime/umeko-docs'),
    ('docs/releases', 'docs/releases'),
    ('build/webview-support', 'webview-support'),
    ('build/build-info.json', '.'),
    ('build/provider-resources', 'provider-resources'),
    ('THIRD_PARTY_NOTICES.md', '.'),
    ('licenses', 'licenses'),
)
datas = [(str(root / path), destination) for path, destination in data_files]
datas += [(str(root / "runtime" / name), "runtime") for name in runtime_files]
cua_bundle = root / "build/local-capabilities/umeko-cua-win-x64.zip"
if cua_bundle.is_file():
    datas.append((str(cua_bundle), "local-capabilities"))
binaries = [
    (str(root / "build/notification-runtime/umeko_notifications.dll"), "notification-runtime"),
    (str(root / "build/code-intel/umeko-code-intel.exe"), "code-intel"),
    (str(root / "build/command-host/umeko-command-host.exe"), "command-host"),
    (str(root / "build/system-snapshot/umeko-system-snapshot.exe"), "system-snapshot"),
    (str(root / "build/local-capabilities/umeko-data-launcher.exe"), "local-capabilities"),
    (str(root / "build/local-capabilities/umeko-local-capabilities.exe"), "local-capabilities"),
    (str(root / "build/pet-speech/umeko_pet_speech.dll"), "pet-speech"),
    (str(root / "build/pet-soul/umeko_pet_soul.dll"), "pet-soul"),
    (str(root / "build/umeko-core/umeko_core.dll"), "umeko-core"),
]
transcript_worker = root / "build/transcript-worker/umeko-transcript-worker.exe"
if transcript_worker.is_file():
    binaries.append((str(transcript_worker), "transcript-worker"))
hidden_imports = ["zoneinfo"]
for package in ("pypinyin", "tzdata", "sspilib"):
    package_data, package_binaries, package_imports = collect_all(package)
    datas += package_data
    binaries += package_binaries
    hidden_imports += package_imports

analysis = Analysis(
    [str(root / "main.py")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[str(root / "scripts/pyinstaller-hooks")],
)
modules = PYZ(analysis.pure)
entry = dict(exclude_binaries=True, icon=str(root / "app/icons/app.ico"))
# The desktop process keeps PyInstaller's default manifest and adds the Windows segment heap.
desktop = EXE(modules, analysis.scripts, [], name="Umeko", console=False,
              manifest=str(root / "scripts/umeko-windows.manifest"), **entry)
cli = EXE(modules, analysis.scripts, [], name="Umeko-cli", console=True, **entry)
bundle = COLLECT(desktop, cli, analysis.binaries, analysis.datas, name="Umeko")
