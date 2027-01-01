#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
output="${1:-dist}"
.venv/bin/python - "$output" <<'PY'
from pathlib import Path
import sys
root = Path.cwd().resolve()
output = (root / sys.argv[1]).resolve()
if output == root or not output.is_relative_to(root):
    raise SystemExit('Build output must stay inside this workspace')
PY
developer_id=false
if [[ "$(uname -s)" == Darwin && ( -n "${UMEKO_MAC_SIGN_IDENTITY+x}" || -n "${UMEKO_MAC_NOTARY_PROFILE+x}" ) ]]; then
    .venv/bin/python scripts/macos_signing.py check
    developer_id=true
fi
.venv/bin/python -m pip install pyinstaller==6.19.0 cmake==3.31.6 Pillow==13.0.0
.venv/bin/python scripts/build-notifications.py
.venv/bin/python scripts/webview_package.py --frontend build/webview-support
if [[ "$(uname -s)" == Linux ]]; then .venv/bin/python scripts/build-input-method.py; fi
.venv/bin/python scripts/bundle_node.py
.venv/bin/python scripts/build-code-intel.py
.venv/bin/python scripts/build-command-host.py
.venv/bin/python scripts/build-system-snapshot.py
.venv/bin/python scripts/build-local-capabilities.py --with-cua
cua_bundle=$(.venv/bin/python -c 'from scripts.cua_bundle import bundle_name, host_target; print(bundle_name(host_target()))')
.venv/bin/python scripts/build-pet-speech.py
.venv/bin/python scripts/build-pet-soul.py
.venv/bin/python scripts/build-umeko-core.py
.venv/bin/python scripts/build-transcript-worker.py
.venv/bin/python prepare_runtime.py
.venv/bin/python scripts/fetch-search-tools.py
QT_QPA_PLATFORM=offscreen .venv/bin/python build_icons.py
.venv/bin/python scripts/write-build-info.py
.venv/bin/python scripts/build-provider-resources.py
.venv/bin/python scripts/build-desktop-plugin-resources.py
extra=()
if [[ "$(uname -s)" == Darwin ]]; then
    extra+=(--icon app/icons/app.icns --osx-bundle-identifier io.github.umeiko.umeko-desktop --hidden-import keyring.backends.macOS --add-binary "build/notification-runtime/libumeko_notifications.dylib:notification-runtime")
    extra+=(--add-binary "build/pet-speech/libumeko_pet_speech.dylib:pet-speech")
    extra+=(--add-binary "build/pet-soul/libumeko_pet_soul.dylib:pet-soul")
    extra+=(--add-binary "build/umeko-core/libumeko_core.dylib:umeko-core")
else
    extra+=(--add-binary "build/pet-speech/libumeko_pet_speech.so:pet-speech")
    extra+=(--add-binary "build/pet-soul/libumeko_pet_soul.so:pet-soul")
    extra+=(--add-binary "build/umeko-core/libumeko_core.so:umeko-core")
    extra+=(--add-binary "build/input-method/plugins/platforminputcontexts/libfcitx5platforminputcontextplugin.so:PySide6/Qt/plugins/platforminputcontexts" --hidden-import PySide6.QtDBus)
    extra+=(--hidden-import keyring.backends.SecretService --hidden-import keyring.backends.kwallet)
fi
bundle_output="$output"
if [[ "$(uname -s)" == Linux ]]; then
    # PyInstaller creates library links; stage on a native filesystem, then copy.
    bundle_output=$(mktemp -d "${TMPDIR:-/tmp}/umeko-freeze.XXXXXX")
    trap 'rm -rf -- "$bundle_output"' EXIT
fi
.venv/bin/python -m PyInstaller --clean --noconfirm --windowed --onedir --name Umeko \
    --additional-hooks-dir scripts/pyinstaller-hooks \
    --add-data "build/local-capabilities/$cua_bundle:local-capabilities" \
    --add-binary 'build/local-capabilities/umeko-local-capabilities:local-capabilities' \
    --add-binary 'build/code-intel/umeko-code-intel:code-intel' --add-data 'runtime/code-intel.mjs:runtime' \
    --add-binary 'build/system-snapshot/umeko-system-snapshot:system-snapshot' \
    --add-binary 'build/transcript-worker/umeko-transcript-worker:transcript-worker' \
    --distpath "$bundle_output" "${extra[@]}" --add-binary 'build/command-host/umeko-command-host:command-host' --collect-all keyring --collect-all pypinyin --collect-all tzdata --hidden-import zoneinfo --add-data 'bundled-skills:bundled-skills' --add-data 'cowork-skills:cowork-skills' \
    --add-data 'build/desktop-plugin-resources:desktop-plugin-resources' --add-data 'plugin-runtime:plugin-runtime' --add-data 'build/builtin-widgets:umeko-plugins' --add-data 'app/qml:app/qml' --add-data 'app/theme-prompt.txt:app' --add-data 'app/character-defaults.json:app' --add-data 'app/provider-presets.json:app' --add-data 'app/icons:app/icons' \
    --add-data 'runtime/coordinator-skills.mjs:runtime' --add-data 'runtime/cowork-tools.mjs:runtime' --add-data 'runtime/cowork-local.mjs:runtime' --add-data 'runtime/quick-ocr.mjs:runtime' --add-data 'runtime/cowork-subagents.mjs:runtime' --add-data 'runtime/skills.mjs:runtime' --add-data 'runtime/markdown-preview.mjs:runtime' --add-data 'runtime/math-service.mjs:runtime' --add-data 'runtime/mermaid-service.cjs:runtime' --add-data 'runtime/session-capabilities.mjs:runtime' --add-data 'runtime/tool-visibility.mjs:runtime' --add-data 'runtime/conversation-search.mjs:runtime' --add-data 'runtime/session-files.mjs:runtime' --add-data 'runtime/context-tokens.mjs:runtime' --add-data 'runtime/session-archive-files.mjs:runtime' --add-data 'runtime/session-archive-index.mjs:runtime' --add-data 'runtime/tool-spill.mjs:runtime' --add-data 'runtime/session-archive.mjs:runtime' --add-data 'runtime/session-fork.mjs:runtime' --add-data 'runtime/pet-catalog.mjs:runtime' --add-data 'runtime/update-engine.mjs:runtime' --add-data 'runtime/update-cleanup.mjs:runtime' --add-data 'runtime/widget-market.mjs:runtime' --add-data 'runtime/async-compaction.mjs:runtime' --add-data 'runtime/compaction-policy.mjs:runtime' --add-data 'runtime/context-recovery.mjs:runtime' --add-data 'runtime/database-mcp.mjs:runtime' --add-data 'runtime/skills:runtime/skills' \
    --add-data 'runtime/bridge.mjs:runtime' --add-data 'runtime/desktop-output.mjs:runtime' --add-data 'runtime/input-queue.mjs:runtime' --add-data 'runtime/widget-messages.mjs:runtime' --add-data 'runtime/background-jobs.mjs:runtime' --add-data 'runtime/tool-failures.mjs:runtime' --add-data 'runtime/shell-snapshot.mjs:runtime' --add-data 'runtime/session-scratch.mjs:runtime' --add-data 'runtime/command-process.mjs:runtime' --add-data 'runtime/process-guard.mjs:runtime' --add-data 'runtime/tool-permissions.mjs:runtime' --add-data 'runtime/apply-patch.mjs:runtime' --add-data 'runtime/edit-tool.mjs:runtime' --add-data 'runtime/editable-text.mjs:runtime' --add-data 'runtime/read-text.mjs:runtime' --add-data 'runtime/subagents.mjs:runtime' --add-data 'runtime/batch.mjs:runtime' --add-data 'runtime/subagent-admission.mjs:runtime' --add-data 'runtime/subagent-sdk.mjs:runtime' --add-data 'runtime/subagent-settings.mjs:runtime' --add-data 'runtime/rpc-ui.mjs:runtime' --add-data 'runtime/provider-policy.mjs:runtime' \
    --add-data 'runtime/subagent-defaults.mjs:runtime' \
    --add-data 'runtime/resources.mjs:runtime' --add-data 'runtime/chatbox.mjs:runtime' --add-data 'runtime/network-retry.mjs:runtime' --add-data 'runtime/pi-commands.mjs:runtime' --add-data 'runtime/umeko-control.mjs:runtime' --add-data 'runtime/user-hooks.mjs:runtime' --add-data 'runtime/umeko-documents.mjs:runtime' --add-data 'runtime/umeko-operations.json:runtime' --add-data 'runtime/umeko-docs:runtime/umeko-docs' --add-data 'runtime/webview-component.mjs:runtime' --add-data 'runtime/webview-component.json:runtime' --add-data 'build/webview-support:webview-support' \
    --add-data 'runtime/visible-text.mjs:runtime' \
    --add-data 'runtime/package-install.mjs:runtime' --add-data 'runtime/windows-sandbox.mjs:runtime' --add-data 'runtime/computer-use.mjs:runtime' --add-data 'runtime/browser-use.mjs:runtime' \
    --add-data 'runtime/powershell-text-files.ps1:runtime' \
    --add-data 'runtime/powershell-script.mjs:runtime' \
    --add-data 'runtime/auxiliary-vision.mjs:runtime' --add-data 'runtime/command-output.mjs:runtime' \
    --add-data 'runtime/generation.mjs:runtime' --add-data 'runtime/multimodal-tools.mjs:runtime' --add-data 'runtime/quotemem.mjs:runtime' --add-data 'runtime/http-retry-boundary.mjs:runtime' \
    --add-data 'runtime/mcp-connection-pool.mjs:runtime' --add-data 'runtime/recent-images.mjs:runtime' \
    --add-data 'runtime/side-chat.mjs:runtime' --add-data 'runtime/system-prompt.mjs:runtime' \
    --add-data 'runtime/windows-sandbox-mcp.mjs:runtime' --add-data 'runtime/study-pdf.mjs:runtime' --add-data 'runtime/pi-web-network.mjs:runtime' --add-data 'runtime/external-pi-bridge.mjs:runtime' --add-data 'runtime/external-pi-extension.mjs:runtime' \
    --add-data 'build/build-info.json:.' --add-data 'docs/releases:docs/releases' --add-data 'build/provider-resources:provider-resources' --add-data 'THIRD_PARTY_NOTICES.md:.' --add-data 'licenses:licenses' main.py
.venv/bin/python - "$output" "$bundle_output" <<'PY'
from pathlib import Path
import shutil, sys
sys.path.insert(0, str(Path.cwd() / 'scripts'))
from package_payload import optimize_payload
from webview_package import strip_linux_engine
import json
from app.pi_runtime import RELEASE_NAME
root = Path.cwd().resolve()
output = (root / sys.argv[1]).resolve()
bundle = (root / sys.argv[2]).resolve()
if not output.is_relative_to(root) or output == root:
    raise SystemExit('Build output must stay inside this workspace')
targets = [bundle / 'Umeko/_internal']
if sys.platform == 'darwin':
    targets.append(bundle / 'Umeko.app/Contents/Frameworks')
for target in targets:
    if target.is_dir():
        if sys.platform.startswith('linux'):
            # Remove engine leftovers before copytree dereferences library links.
            strip_linux_engine(target / 'PySide6/Qt')
        shutil.copytree(root / 'runtime/releases' / RELEASE_NAME, target / 'runtime/releases' / RELEASE_NAME, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.cache'))
        shutil.copytree(root / 'runtime/node', target / 'runtime/node', dirs_exist_ok=True, symlinks=True)
        shutil.copy2(root / 'runtime/preview-network.mjs', target / 'runtime/preview-network.mjs')
        shutil.copy2(root / 'runtime/package.json', target / 'runtime/package.json')
        for source in [*(root / 'runtime').glob('remote-*.mjs'), root / 'runtime/remote-exec-assets.json']:
            shutil.copy2(source, target / 'runtime')
        # Non-code files belong in Resources on macOS. Placing the receipt in
        # Frameworks gives it a separate signature stored in extended attributes.
        payload_resources = target.with_name('Resources') if target.name == 'Frameworks' else target
        report = optimize_payload(payload_resources)
        (root / 'build' / ('payload-' + target.name + '.json')).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
shutil.copy2(root / 'README.md', bundle / 'Umeko/README.md')
if sys.platform == 'darwin':
    shutil.copy2(root / 'umeko', bundle / 'Umeko.app/Contents/Resources/umeko')
else:
    shutil.copy2(root / 'umeko', bundle / 'Umeko/umeko')
if bundle != output:
    if (output / 'Umeko').exists(): shutil.rmtree(output / 'Umeko')
    shutil.copytree(bundle / 'Umeko', output / 'Umeko', symlinks=False)
print('Build output:', output)
PY
if [[ "$(uname -s)" == Darwin ]]; then
    /usr/libexec/PlistBuddy -c 'Add :NSMicrophoneUsageDescription string Umeko uses the microphone to transcribe audio you record in the chat composer.' "$output/Umeko.app/Contents/Info.plist"
    if [[ "$developer_id" == true ]]; then
        .venv/bin/python scripts/macos_signing.py sign "$output/Umeko.app"
    else
        /usr/bin/codesign --force --deep --sign - "$output/Umeko.app"
    fi
fi
