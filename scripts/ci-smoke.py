"""Verify the frozen GUI and bundled Pi on the current build platform."""
from __future__ import annotations

import ast
import hashlib
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.pi_runtime import RELEASE_NAME, PINNED_VERSION
from app.builtin_widgets import WITHHELD_BUILTIN_WIDGETS
from app.cli_path import WINDOWS_CLI
from app.project_info import VERSION, git_output
from scripts.ci_process import run_logged


SUBAGENT_BUNDLE = Path('subagents-bundled.mjs')
RELEASE_BUNDLE = Path('releases') / RELEASE_NAME / SUBAGENT_BUNDLE


def runtime_bridge_resources(source):
    """Find bundled resources needed by the bridge and runtime verification."""
    runtime = (source / 'runtime').resolve()
    tree = ast.parse((source / 'app/pi_runtime.py').read_text(encoding='utf-8'))
    release_modules = Path('releases') / RELEASE_NAME / 'node_modules'
    fallback = ast.dump(ast.parse("bridge_source.parent / 'releases' / RELEASE_NAME / 'node_modules'", mode='eval').body)
    patterns = {name: set() for name in ('direct path join', 'for tuple', 'glob', 'fallback copytree')}

    def bridge_directory(node):
        return (isinstance(node, ast.Attribute) and node.attr == 'parent'
                and isinstance(node.value, ast.Name) and node.value.id == 'bridge_source')

    def collect(node, names, fallback_alias=None):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
            values = node.iter.elts if isinstance(node.iter, (ast.Tuple, ast.List)) else ()
            if any(ast.dump(value) == fallback for value in values):
                fallback_alias = node.target.id
            names = {**names, node.target.id: values}
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and bridge_directory(node.left):
            if isinstance(node.right, ast.Name):
                matches, values = patterns['for tuple'], names.get(node.right.id, ())
            else:
                matches, values = patterns['direct path join'], (node.right,)
            # The checkout uses node_modules for dependencies. The package
            # supplies the same fallback dependencies in the bundled release.
            matches.update(Path(value.value) for value in values
                           if isinstance(value, ast.Constant) and isinstance(value.value, str)
                           and value.value not in {'node_modules', 'releases'})
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'glob':
            if bridge_directory(node.func.value) and node.args and isinstance(node.args[0], ast.Constant):
                patterns['glob'].update(file.relative_to(runtime) for file in runtime.glob(node.args[0].value)
                                        if file.is_file() and file.suffix in {'.mjs', '.json'})
        if (fallback_alias and isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'copytree' and node.args):
            copied = node.args[0]
            if (isinstance(copied, ast.BinOp) and isinstance(copied.op, ast.Div)
                    and isinstance(copied.left, ast.Name) and copied.left.id == fallback_alias
                    and isinstance(copied.right, ast.Constant) and isinstance(copied.right.value, str)):
                patterns['fallback copytree'].add(release_modules / copied.right.value / 'package.json')
        for child in ast.iter_child_nodes(node):
            collect(child, names, fallback_alias)

    for function in tree.body:
        if isinstance(function, ast.FunctionDef) and (function.name == 'verify_runtime' or function.name.startswith('patch_')):
            collect(function, {})
    for pattern, matches in patterns.items():
        if not matches:
            raise RuntimeError(f'No runtime resources found by the {pattern} pattern in app/pi_runtime.py')

    required = {Path('bridge.mjs'), Path('package.json')}.union(*patterns.values())
    # project_runtime generates this only in the prepared release.
    if (runtime / RELEASE_BUNDLE).is_file():
        required.add(RELEASE_BUNDLE)
    pending = deque(sorted(path for path in required if path.suffix == '.mjs'))
    relative_module = r'''(["'])(\.\.?/[^"'\r\n]+\.mjs)\1'''
    imports = re.compile(r'(?:\bfrom\s+|\bimport\s*(?:\(\s*)?)' + relative_module)
    urls = re.compile(r'\bnew\s+URL\s*\(\s*' + relative_module + r'\s*,\s*import\.meta\.url\s*\)')
    while pending:
        module = pending.popleft()
        code = (runtime / module).read_text(encoding='utf-8')
        references = list(urls.finditer(code))
        if module == Path('bridge.mjs') and not (runtime / SUBAGENT_BUNDLE).exists():
            # Fail closed if the optional declaration, compatibility guard or
            # native fallback changes. Never waive another use of the same URL.
            guard = """  const optionalSubagentBundle = new URL("./subagents-bundled.mjs", import.meta.url);
  const pkg = !input.cowork && !input.agent?.automaticWorktrees && existsSync(optionalSubagentBundle)
    ? await compatibleSubagents(optionalSubagentBundle) : null;
  subagents = pkg
    ? createSubagentExtension({ ...subagentOptions, loadPackage: () => pkg })
    : nativeSubagents;"""
            if code.count(guard) == 1:
                optional = code.index(guard) + guard.index('new URL')
                references = [ref for ref in references if ref.start() != optional]
        for _, name in imports.findall(code) + [ref.groups() for ref in references]:
            dependency = (runtime / module.parent / name).resolve()
            # Other parts of the package have their own checks.
            if not dependency.is_relative_to(runtime):
                continue
            dependency = dependency.relative_to(runtime)
            if dependency not in required:
                required.add(dependency)
                pending.append(dependency)
    return sorted(required)


def verify_runtime_bridge_resources(bundled, source=ROOT):
    runtime = source / 'runtime'
    required = set(runtime_bridge_resources(source))
    if not (bundled / RELEASE_BUNDLE).is_file():
        raise RuntimeError(f'Bundled runtime resources are missing: {RELEASE_BUNDLE.as_posix()}')
    for name in sorted(required):
        if (runtime / name).is_dir():
            required.update(path.relative_to(runtime) for path in (runtime / name).rglob('*'))
    missing = []
    for name in sorted(required):
        original, packaged = runtime / name, bundled / name
        if original.is_dir():
            present = packaged.is_dir()
        else:
            present = original.is_file() and packaged.is_file()
        if not present:
            missing.append(name.as_posix())
    if missing:
        raise RuntimeError('Bundled runtime resources are missing: ' + ', '.join(missing))
    for name in sorted(required):
        if (runtime / name).is_file() and (bundled / name).read_bytes() != (runtime / name).read_bytes():
            raise RuntimeError('Bundled runtime resource differs from the source: ' + name.as_posix())


def isolated_profile(directory):
    # This verifier intentionally runs with system Python, outside the app's
    # virtualenv. Seed only the preference override using the standard library.
    directory.mkdir(parents=True, exist_ok=True)
    settings = directory / 'settings.json'
    data = json.loads(settings.read_text(encoding='utf-8')) if settings.exists() else {}
    data.setdefault('agent', {})['agentDir'] = str((directory / 'agent').resolve())
    settings.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def verify_preview_network(node, resources, environment):
    """Exercise the packaged helper's imports and safe protocol without networking."""
    result = subprocess.run([str(node), str(resources / 'runtime/preview-network.mjs'), 'classify'],
        input='CERTIFICATE_VERIFY_FAILED', capture_output=True, text=True, env=environment,
        timeout=15, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    try:
        category = json.loads(result.stdout).get('category')
    except (ValueError, AttributeError):
        category = None
    if result.returncode or category != 'certificate':
        raise RuntimeError('Packaged Preview network helper is unavailable')


def verify_update_downloader(node, resources, environment):
    """Run the updater through the bundle path that the application passes to Node."""
    with TemporaryDirectory(prefix='packaged-updater-') as directory:
        cache = Path(directory)
        archive = cache / 'Umeko-update-smoke.zip'
        payload = b'Package updater download fixture'
        archive.write_bytes(payload)
        job_file = cache / 'job.json'
        job_file.write_text(json.dumps({
            'repo': 'umeko-desktop',
            'version': 'v' + VERSION,
            'cache': str(cache),
            'asset': {
                'name': archive.name,
                'url': 'https://github.com/umeiko/umeko-desktop/releases/download/v' + VERSION + '/' + archive.name,
                'bytes': len(payload),
                'sha256': hashlib.sha256(payload).hexdigest(),
            },
        }), encoding='utf-8')
        result = subprocess.run([str(node), str(resources / 'runtime/update-engine.mjs'), 'download', str(job_file)],
            input='', capture_output=True, text=True, encoding='utf-8', env=environment, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        if result.returncode or not any(event.get('state') == 'ready' and event.get('archive') == str(archive)
                                       for event in events):
            raise RuntimeError('Packaged updater did not complete the download check: ' + result.stdout + result.stderr)


def verify_packaged_cli(executable, environment, report_dir):
    if sys.platform == 'win32':
        launcher = executable.with_name(WINDOWS_CLI)
    elif sys.platform == 'darwin':
        launcher = executable.parent.parent / 'Resources/umeko'
    else:
        launcher = executable.with_name('umeko')
    env = {**environment, 'PYTHONIOENCODING': 'ascii'}
    if os.name != 'nt':
        env['PATH'] = os.defpath  # The launcher uses standard system shell utilities.

    def run(*args, input=None):
        result = subprocess.run([str(launcher), *args], env=env, input=input, capture_output=True, timeout=30)
        if result.returncode:
            raise RuntimeError(f'Packaged CLI {args} failed: {result.stderr.decode("utf-8", "replace")}')
        return result.stdout.decode('utf-8')

    help_text = run('--help')
    assert all(command in help_text for command in ('chat', 'session', 'acp', 'models'))
    diagnostic = report_dir / 'packaged-cli-host.log'
    diagnostic.unlink(missing_ok=True)
    with TemporaryDirectory(prefix='packaged-cli-', dir=report_dir) as directory:
        profile = Path(directory)
        isolated_profile(profile)
        env.update(UMEKO_DATA_DIR=str(profile), UMEKO_DIAGNOSTICS=str(diagnostic))
        title = '打包会话 ✨'
        (profile / 'sessions.json').write_text(json.dumps([
            {'id': 'cli-fixture', 'title': title, 'workspace': str(profile)}
        ], ensure_ascii=False), encoding='utf-8')
        with subprocess.Popen([str(executable), '--cli-host'], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as host:
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and host.poll() is None:
                    if diagnostic.exists() and 'QML_READY' in diagnostic.read_text(encoding='utf-8'):
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError('Could not start the packaged CLI host')
                rows = json.loads(run('session', 'list'))
                assert [(row['id'], row['title']) for row in rows] == [('cli-fixture', title)]
                models = json.loads(run('models'))
                assert isinstance(models, list) and all(isinstance(model, str) for model in models)
                requests = [
                    ('initialize', {'protocolVersion': 1}),
                    ('session/list', {'cwd': str(profile)}),
                ]
                messages = ''.join(json.dumps({
                    'jsonrpc': '2.0', 'id': index, 'method': method, 'params': params
                }) + '\n' for index, (method, params) in enumerate(requests))
                responses = [json.loads(line) for line in run('acp', '--connect-only', input=messages.encode('utf-8')).splitlines()]
                assert [response['id'] for response in responses] == [0, 1]
                assert responses[0]['result']['protocolVersion'] == 1
                assert responses[0]['result']['agentCapabilities']['sessionCapabilities']['delete'] == {}
                assert responses[1]['result']['sessions'] == [
                    {'sessionId': 'cli-fixture', 'title': title, 'cwd': str(profile)}
                ]
            finally:
                host.terminate()
                try:
                    host.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    host.kill()


def verify_windows_preview(executable, environment, report_dir):
    import ctypes
    from ctypes import wintypes
    ready = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/ready': ready.set()
            raw = b'<title>Packaged preview</title><h1>Umeko WebView</h1><script>requestAnimationFrame(()=>fetch("/ready"))</script>'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html;charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def log_message(self, *args): pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    diagnostic = report_dir / 'web-preview.log'
    diagnostic.unlink(missing_ok=True)
    finish_file = report_dir / 'web-preview-finish'
    finish_file.unlink(missing_ok=True)
    screenshot = report_dir / 'web-preview.png'
    screenshot.unlink(missing_ok=True)
    env = dict(environment, QT_QPA_PLATFORM='windows', UMEKO_DIAGNOSTICS=str(diagnostic),
               UMEKO_DATA_DIR=str(report_dir / 'preview-profile'), UMEKO_WEB_PREVIEW_URL=f'http://127.0.0.1:{server.server_port}/',
               WEBVIEW2_USER_DATA_FOLDER=str((report_dir / 'preview-profile/webview2').resolve()),
               UMEKO_SMOKE_FINISH_FILE=str(finish_file.resolve()))
    isolated_profile(report_dir / 'preview-profile')
    user32 = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, callback, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    seen = []
    with subprocess.Popen([str(executable), '--demo', '--smoke', '--snapshot', str(screenshot.resolve())], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        @callback
        def child(handle, unused):
            name = ctypes.create_unicode_buffer(200)
            user32.GetClassNameW(handle, name, len(name))
            if name.value == 'Chrome_RenderWidgetHostHWND' and user32.IsWindowVisible(handle):
                seen.append(True)
            return True
        @callback
        def window(handle, unused):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            if pid.value == process.pid: user32.EnumChildWindows(handle, child, 0)
            return True
        try:
            deadline = time.monotonic() + 20
            while process.poll() is None and time.monotonic() < deadline:
                user32.EnumWindows(window, 0)
                # Native WebView2 startup can outlast the application's old 5.5 s
                # demo timer. Finish only after JavaScript's rendered-frame
                # callback AND a visible native browser child are observed.
                # Keep the existing 20 s deadline and all failure checks.
                if ready.is_set() and seen and not finish_file.exists():
                    finish_file.write_text('ready\n', encoding='utf-8')
                time.sleep(0.05)
            if process.poll() is None:
                process.kill()
                raise RuntimeError('Frozen browser did not exit its smoke test')
            stdout, stderr = process.communicate(timeout=5)
            (report_dir / 'web-preview-output.log').write_bytes(stdout + stderr)
            log = diagnostic.read_text(encoding='utf-8') if diagnostic.exists() else ''
            if process.returncode or not ready.is_set() or not seen or 'WebSurface.qml:' in log or 'EXIT:0' not in log:
                raise RuntimeError('Frozen Windows browser failed: '
                    + f'returncode={process.returncode}, ready={ready.is_set()}, visibleChromeChild={bool(seen)}\n'
                    + log + '\nstderr:\n' + stderr.decode('utf-8', errors='replace'))
            if not screenshot.is_file() or screenshot.read_bytes()[:8] != b'\x89PNG\r\n\x1a\n':
                raise RuntimeError('Frozen Windows browser did not capture its verified preview')
        finally:
            server.shutdown()


def verify_chat_renderers(node, resources, environment):
    """Verify the packaged MathJax and Mermaid services and Qt SVG support."""
    service = resources / "runtime/math-service.mjs"
    if not service.is_file():
        raise RuntimeError("Bundled formula service is missing")
    qt = resources / "PySide6"
    if sys.platform == "win32" and not ((qt / "QtSvg.pyd").is_file() and (qt / "Qt6Svg.dll").is_file()):
        raise RuntimeError("Qt SVG module is missing from the package")
    reply = subprocess.run([str(node), str(service)], input='{"id":1,"tex":"x^2","display":false,"em":16,"ex":8}\n',
                           env=environment, capture_output=True, text=True, encoding="utf-8", timeout=60)
    lines = [json.loads(line) for line in reply.stdout.splitlines() if line.strip()]
    if reply.returncode or not any(line.get("id") == 1 and line.get("svg", "").startswith("<svg") for line in lines):
        raise RuntimeError("Packaged formula service failed: " + reply.stdout[-500:] + reply.stderr[-500:])
    diagram = subprocess.run([str(node), str(resources / 'runtime/mermaid-service.cjs')],
                             input='flowchart LR\nA-->B', env=environment, capture_output=True,
                             text=True, encoding='utf-8', timeout=30)
    if diagram.returncode or '<svg' not in diagram.stdout or 'data-from="A"' not in diagram.stdout:
        raise RuntimeError('Packaged Mermaid rendering failed')


def verify_computer_use(binary, resources, node, runtime):
    """Install only from the packaged archive, independent of the user's profile."""
    with TemporaryDirectory(prefix="umeko-cua-") as root:
        def asset(operation):
            request = dict(operation=operation, root=root, resources=str(resources.resolve()), id="umeko-cua")
            result = subprocess.run([str(binary)], input=json.dumps(request), encoding="utf-8",
                                    capture_output=True, check=True, timeout=90)
            response = json.loads(result.stdout)
            if not response["ok"]:
                raise RuntimeError(response["error"])
            return response["result"]

        asset("download")
        row = asset("verify")
        paths = row["paths"]
        if row["state"] != "installed" or not os.access(paths["helper"], os.X_OK if sys.platform == "darwin" else os.R_OK):
            raise RuntimeError("CUA native helper is unavailable")
        subprocess.run([str(node), str(ROOT / "scripts/computer-use-smoke.mjs"),
                        str(runtime / "computer-use.mjs"), paths["entry"]], check=True, timeout=45)
        if asset("remove")["state"] != "missing":
            raise RuntimeError("CUA uninstall failed")


def verify_qt_payload(resources):
    """Check both halves of a macOS bundle and the separate WebView frontend."""
    roots = [resources]
    if sys.platform == 'darwin':
        roots.append(resources.with_name('Resources'))
    for root in roots:
        for folder in (root, root / 'PySide6', root / 'webview-support'):
            entries = folder.glob('*') if folder == root else folder.rglob('*')
            for entry in entries:
                if 'webengine' in entry.name.lower():
                    raise RuntimeError(f'Package unexpectedly contains Qt WebEngine: {entry}')

    qt = resources / 'PySide6'
    support = resources / 'webview-support'
    qml = qt / ('qml' if sys.platform == 'win32' else 'Qt/qml')
    required = [support / 'qml/QtWebView/qmldir', qml / 'QtMultimedia/qmldir']
    if sys.platform == 'win32':
        required += [qt / 'QtMultimedia.pyd', qt / 'Qt6Multimedia.dll',
                     support / 'bin/Qt6WebView.dll', support / 'plugins/webview/qtwebview_webview2.dll']
    elif sys.platform == 'darwin':
        required += [qt / 'Qt/lib/QtMultimedia.framework/Versions/A/QtMultimedia',
                     support / 'lib/QtWebView.framework/Versions/A/QtWebView',
                     support / 'plugins/webview/libqtwebview_darwin.dylib']
    else:
        required += [qt / 'Qt/lib/libQt6Multimedia.so.6', support / 'lib/libQt6WebView.so.6',
                     support / 'lib/libQt6WebViewQuick.so.6', resources / 'runtime/webview-component.json']
    for path in required:
        if not path.is_file():
            raise RuntimeError(f'Missing Qt runtime file: {path}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", default="dist")
    parser.add_argument("--preview", action="store_true",
                        help="Only package startup and core runtime checks; skip extended UI scenarios")
    args = parser.parse_args()
    output = ROOT / args.dist
    if sys.platform == "darwin":
        executable = output / "Umeko.app/Contents/MacOS/Umeko"
        resources = output / "Umeko.app/Contents/Frameworks"
    else:
        executable = output / ("Umeko/Umeko.exe" if sys.platform == "win32" else "Umeko/Umeko")
        resources = output / "Umeko/_internal"
    if not executable.is_file(): raise RuntimeError("Packaged executable is missing")
    verify_qt_payload(resources)
    verify_runtime_bridge_resources(resources / 'runtime')
    if sys.platform == 'win32':
        sandbox = resources / f'runtime/releases/{RELEASE_NAME}/bin/windows-sandbox'
        if any(sandbox.glob('git-bash-*.tar.xz')) or (sandbox / 'git').exists():
            raise RuntimeError('Windows package unexpectedly contains the Git Bash component')
    for identifier in WITHHELD_BUILTIN_WIDGETS:
        if (resources/'umeko-plugins'/identifier).exists():
            raise RuntimeError('Withheld Widget was bundled: ' + identifier)
    with zipfile.ZipFile(resources/'desktop-plugin-resources/umeko-plugin-sdk.zip') as sdk:
        names = set(sdk.namelist())
        if any(name.startswith('examples/'+identifier+'/') for name in names
               for identifier in WITHHELD_BUILTIN_WIDGETS):
            raise RuntimeError('Withheld Widget leaked into SDK examples')
        if 'examples/custom-starter/manifest.json' not in names:
            raise RuntimeError('SDK package is missing examples/custom-starter/manifest.json')
    skill_source = resources / 'bundled-skills/sources.json'
    skills = json.loads(skill_source.read_text(encoding='utf-8'))
    if len(skills) != 9 or any(not (skill_source.parent / row['name'] / 'SKILL.md').is_file() for row in skills):
        raise RuntimeError('Preinstalled Skill distribution is incomplete')
    report_dir = ROOT / "build/ci-smoke"
    report_dir.mkdir(parents=True, exist_ok=True)
    diagnostic = report_dir / "application.log"
    screenshot = report_dir / "application.png"
    stacks = report_dir / "application-stacks.log"
    isolated_profile(report_dir / 'profile')
    environment = dict(os.environ, UMEKO_DATA_DIR=str(report_dir / "profile"),
        UMEKO_DIAGNOSTICS=str(diagnostic), UMEKO_SMOKE_STACKS=str(stacks),
        QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
    environment["PATH"] = str(report_dir / "no-system-node")
    environment.pop("NODE_OPTIONS", None); environment.pop("NODE_PATH", None)
    for name in ('QT_PLUGIN_PATH', 'LD_LIBRARY_PATH', 'QML_IMPORT_PATH', 'QML2_IMPORT_PATH'):
        environment.pop(name, None)
    node = resources / "runtime/node" / ("node.exe" if os.name == "nt" else "bin/node")
    if not node.is_file(): raise RuntimeError("Bundled Node.js is missing")
    verify_preview_network(node, resources, environment)
    verify_update_downloader(node, resources, environment)
    diagnostic.unlink(missing_ok=True)
    stacks.unlink(missing_ok=True)
    output_log = report_dir / "application-output.log"
    try:
        result = run_logged([str(executable), "--smoke", "--snapshot", str(screenshot)],
            output_log, env=environment, timeout=45)
    except subprocess.TimeoutExpired:
        for path in (output_log, diagnostic, stacks):
            if path.is_file():
                print(path.name + ':\n' + path.read_text(encoding='utf-8', errors='replace'), flush=True)
        raise
    gui_output = output_log.read_text(encoding="utf-8", errors="replace")
    log = diagnostic.read_text(encoding="utf-8") if diagnostic.exists() else ""
    lines = log.strip().splitlines()
    selected = next((line.split(":", 1)[1] for line in lines if line.startswith("NODE_EXECUTABLE:")), "")
    # The packaged app records the Qt Quick render loop it configured; Windows defaults to basic.
    render_loop = environment.get('QSG_RENDER_LOOP') or ('basic' if sys.platform == 'win32' else 'default')
    expected = ['QSG_RENDER_LOOP:' + render_loop, 'QML_READY', 'NATIVE_NOTIFICATIONS_READY:1']
    if sys.platform.startswith('linux'): expected.append('IME_PLUGIN_READY:1')
    expected += ["NODE_EXECUTABLE:" + selected, "TRAY_ICON_READY:1", "EXIT:0"]
    if result.returncode or lines != expected or not selected or Path(selected).resolve() != node.resolve():
        raise RuntimeError("Frozen GUI startup failed: " + log + gui_output[-2000:])
    if sys.platform == 'win32' and not args.preview:
        verify_windows_preview(executable, environment, report_dir)
    if not screenshot.is_file() or screenshot.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("Frozen GUI did not render a screenshot")
    from terminal_smoke import verify_terminal_worker
    verify_terminal_worker([str(executable),'--umeko-plugin-worker'],resources,environment,report_dir)
    verify_packaged_cli(executable, environment, report_dir)
    metadata = json.loads((resources / "build-info.json").read_text(encoding="utf-8"))
    if metadata["version"] != VERSION or metadata["commit"] != git_output(ROOT, "rev-parse", "HEAD"):
        raise RuntimeError("Frozen build provenance is missing")
    for name in ("umeko-provider-sdk-0.2.1.zip", "develop-umeko-provider.zip", "create-umeko-character.zip", "create-umeko-pet.zip"):
        if not (resources / "provider-resources" / name).is_file():
            raise RuntimeError("Provider development resource is missing: " + name)
    runtime = resources / "runtime/releases" / RELEASE_NAME
    if not (resources / "runtime/package-install.mjs").is_file():
        raise RuntimeError("Bundled Pi package installer is missing")
    if not (runtime / 'apply-patch.mjs').is_file() or not (resources / 'runtime/apply-patch.mjs').is_file():
        raise RuntimeError('Bundled apply_patch module is missing')
    if os.name == 'nt':
        name = 'powershell-script.mjs'
        if (resources / 'runtime' / name).read_bytes() != (runtime / name).read_bytes():
            raise RuntimeError('Bundled PowerShell script module differs from source')
    for folder in (runtime, resources / 'runtime'):
        if not (folder / 'skills/batch/SKILL.md').is_file():
            raise RuntimeError('Bundled batch skill is missing')
        if (folder / 'read-text.mjs').read_bytes() != (ROOT / 'runtime/read-text.mjs').read_bytes():
            raise RuntimeError('Bundled Pi text reader differs from the source')
    for name in ("fd", "rg"):
        tool = runtime / "bin" / (name + (".exe" if os.name == "nt" else ""))
        subprocess.run([str(tool), "--version"], check=True, capture_output=True, timeout=15)
    if not (resources / "runtime/pet-catalog.mjs").is_file():
        raise RuntimeError("Missing pet catalog helper")
    for name in ("context-tokens.mjs", "session-archive-files.mjs", "session-archive-index.mjs",
                 "tool-spill.mjs", "session-archive.mjs", "session-fork.mjs", "compaction-policy.mjs", "context-recovery.mjs", "async-compaction.mjs", "bridge.mjs", "package-install.mjs", "update-engine.mjs", "update-cleanup.mjs", "pet-catalog.mjs", "provider-policy.mjs", "resources.mjs", "chatbox.mjs", "network-retry.mjs", "pi-commands.mjs", "umeko-control.mjs", "umeko-documents.mjs", "widget-messages.mjs", "background-jobs.mjs", "process-guard.mjs", "tool-permissions.mjs", "umeko-operations.json", "webview-component.mjs", "webview-component.json"):
        if hashlib.sha256((runtime / name).read_bytes()).digest() != hashlib.sha256((ROOT / "runtime" / name).read_bytes()).digest():
            raise RuntimeError("Packaged Pi bridge differs from the source: " + name)
    for name in ("subagents.mjs", "batch.mjs", "subagent-admission.mjs", "subagent-sdk.mjs", "subagent-settings.mjs", "subagent-defaults.mjs", "input-queue.mjs", "rpc-ui.mjs", "widget-messages.mjs", "background-jobs.mjs", "process-guard.mjs", "tool-permissions.mjs"):
        if not (runtime / name).is_file() or not (resources / "runtime" / name).is_file():
            raise RuntimeError("Bundled subagent runtime module is missing: " + name)
    npm = resources / "runtime/node" / ("node_modules/npm/bin/npm-cli.js" if os.name == "nt" else "lib/node_modules/npm/bin/npm-cli.js")
    for document in (ROOT/'runtime/umeko-docs').glob('*.md'):
        if (runtime/'umeko-docs'/document.name).read_bytes() != document.read_bytes():
            raise RuntimeError('Packaged Umeko document differs: ' + document.name)
    release_notes = list((ROOT/'docs/releases').glob('*.md'))
    if not release_notes:
        raise RuntimeError('Source docs/releases contains no release notes')
    for note in release_notes:
        packaged_note = resources / 'docs/releases' / note.name
        if not packaged_note.is_file() or packaged_note.read_bytes() != note.read_bytes():
            raise RuntimeError('Packaged release note differs: ' + note.name)
    if not (resources / 'docs/releases' / f'v{VERSION}.md').is_file():
        raise RuntimeError(f'Packaged release note for current version is missing: v{VERSION}.md')
    subprocess.run([str(node), str(npm), "--version"], env=environment, check=True, capture_output=True, timeout=15)
    pi = subprocess.run([str(node), str(runtime / "bridge.mjs"), "--self-test"],
        env=environment, timeout=60, capture_output=True, text=True, encoding="utf-8", errors="replace")
    (report_dir / "pi.log").write_text(pi.stdout + pi.stderr, encoding="utf-8")
    if pi.returncode or '"ok":true' not in pi.stdout or '"version":"' + PINNED_VERSION + '"' not in pi.stdout:
        raise RuntimeError("Packaged Pi self-test failed: " + pi.stdout[-1500:] + pi.stderr[-1500:])
    verify_chat_renderers(node, resources, environment)
    command_host = resources / "command-host" / ("umeko-command-host.exe" if os.name == "nt" else "umeko-command-host")
    host_test = subprocess.run([str(node), "--test", str(ROOT / "tests/native-command-host.test.mjs")],
        env={**environment, "UMEKO_TEST_COMMAND_HOST": str(command_host)}, timeout=45, capture_output=True)
    (report_dir / "command-host.log").write_bytes(host_test.stdout + host_test.stderr)
    if host_test.returncode:
        raise RuntimeError("Packaged resident command host failed. See " + str(report_dir / "command-host.log"))
    # Exercise the installed bridge's sibling-binary lookup, including frozen layouts.
    navigation = """
        import {pathToFileURL} from 'node:url';
        const {codeIntelExtension} = await import(pathToFileURL(process.argv[1]));
        const tools = {};
        codeIntelExtension().factory({registerTool: t => { tools[t.name] = t; }});
        const page = await tools.symbol_outline.execute('smoke', {path:'sample.py'},
            undefined, undefined, {cwd:process.cwd()});
        if (page.details.results[0]?.name !== 'sample') throw Error('Missing symbol');
    """
    with TemporaryDirectory() as workspace:
        (Path(workspace) / "sample.py").write_text("def sample(): pass\n", encoding="utf-8")
        subprocess.run([str(node.resolve()), "--input-type=module", "-e", navigation,
                        str((runtime / "code-intel.mjs").resolve())],
                       env=environment, cwd=workspace, timeout=15, check=True)
    snapshot = resources / "system-snapshot" / ("umeko-system-snapshot.exe" if os.name == "nt" else "umeko-system-snapshot")
    if not snapshot.is_file():
        raise RuntimeError("打包产物缺少系统信息采集程序")
    collector_version = subprocess.check_output([str(snapshot), "--version"], timeout=10, text=True)
    if not collector_version.startswith("umeko-system-snapshot "):
        raise RuntimeError("系统信息采集程序未返回版本")
    assets_binary = resources / "local-capabilities" / ("umeko-local-capabilities.exe" if os.name == "nt" else "umeko-local-capabilities")
    request = {"operation": "list", "root": str((report_dir / "asset-fixture").resolve()), "resources": str(resources.resolve())}
    check = subprocess.run([str(assets_binary)], input=json.dumps(request), encoding="utf-8", capture_output=True, timeout=15, check=True)
    asset_rows = {row["id"]: row for row in json.loads(check.stdout)["result"]["assets"]}
    if asset_rows["frontend-slides"]["state"] != "bundled" or asset_rows["quick-ocr-engine"]["state"] != "missing":
        raise RuntimeError("Packaged capability catalog did not resolve application resources")
    verify_computer_use(assets_binary, resources, node, runtime)
    pet_speech = ("umeko_pet_speech.dll" if sys.platform == "win32" else
                  "libumeko_pet_speech.dylib" if sys.platform == "darwin" else "libumeko_pet_speech.so")
    if not (resources / "pet-speech" / pet_speech).is_file():
        raise RuntimeError("打包产物缺少桌宠语音合成库")
    pet_soul = ("umeko_pet_soul.dll" if sys.platform == "win32" else
                "libumeko_pet_soul.dylib" if sys.platform == "darwin" else "libumeko_pet_soul.so")
    if not (resources / "pet-soul" / pet_soul).is_file():
        raise RuntimeError("打包产物缺少桌宠人格灵魂库")
    umeko_core = ("umeko_core.dll" if sys.platform == "win32" else
                  "libumeko_core.dylib" if sys.platform == "darwin" else "libumeko_core.so")
    if not (resources / "umeko-core" / umeko_core).is_file():
        raise RuntimeError("打包产物缺少 umeko-core 原生加速库")
    if not args.preview:
        command = [str(node), str(ROOT / "scripts/background_jobs_smoke.mjs"), str(runtime)]
        if sys.platform == 'win32':
            command.append(str(executable))
        log = report_dir / 'background-jobs-smoke.log'
        try:
            result = run_logged(command, log, env=environment, timeout=45)
        finally:
            print(log.read_text(encoding='utf-8', errors='replace'), end='', flush=True)
        result.check_returncode()
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(output / "Umeko.app")], check=True)
    (report_dir / "result.json").write_text(json.dumps({"scope": "preview" if args.preview else "full", "gui": "passed", "pi": "passed", "terminal":"passed", "cli": "passed", "build": metadata}, indent=2), encoding="utf-8")
    print("Packaged GUI rendered; CLI, ACP, bundled Pi and build provenance verified")


if __name__ == "__main__": main()
