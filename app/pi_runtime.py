"""Install the full Pi Coding Agent; change only its built-in provider catalog."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from .text_limits import clip_text
from .filesystem_paths import filesystem_path, ordinary_path
from .project_info import VERSION as APP_VERSION

PACKAGE = "@earendil-works/pi-coding-agent"
PINNED_VERSION = "1.5.2"
RELEASE_NAME = "coding-" + PINNED_VERSION
VERIFICATION_STAMP = ".umeko-verified.json"
VERIFICATION_STAMP_VERSION = 3
SUBAGENT_BUNDLE = "subagents-bundled.mjs"
_PATCHED_RUNTIME_TARGETS = (
    "manifest.json",
    "bridge.mjs",
    "node_modules/@earendil-works/pi-ai/dist/utils/retry.js",
    "node_modules/@earendil-works/pi-ai/dist/api/openai-completions.js",
    "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/bash.js",
    "node_modules/@earendil-works/pi-coding-agent/dist/core/model-runtime.js",
    "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/powershell.js",
    "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/grep.js",
    "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/find.js",
    "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/read.js",
    "node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/index.js",
    "node_modules/@earendil-works/pi-mcp/dist/output-limit.js",
    "node_modules/@gotgenes/pi-subagents/src/lifecycle/subagent.ts",
    "node_modules/@gotgenes/pi-subagents/src/session/builtin-extensions.ts",
    "node_modules/@gotgenes/pi-subagents/src/config/agent-types.ts",
)
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CATALOG = '''// Umeko provider policy. Native coding-agent implementation is unchanged.
import { createModels } from "../models.js";
export const getBuiltinModel = () => undefined;
export const getBuiltinImageModel = () => undefined;
export const getBuiltinClassifierModel = () => undefined;
export const getBuiltinProviders = () => [];
export const getBuiltinModelDataGeneratedAt = () => undefined;
export const getBuiltinModels = () => [];
export const getBuiltinImageModels = () => [];
export const getBuiltinClassifierModels = () => [];
export const getAllBuiltinModels = () => [];
export const builtinProviders = () => [];
export const builtinModels = (options) => createModels(options);
export const radiusProvider = () => { throw new Error("Configure suppliers in Umeko settings"); };
'''


def node_executable():
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    bundled = root / "runtime/node" / ("node.exe" if os.name == "nt" else "bin/node")
    if bundled.is_file():
        return str(bundled.resolve())
    if getattr(sys, "frozen", False):
        raise RuntimeError("内置 Node.js 缺失，请重新解压完整安装包，不要只复制可执行文件")
    found = shutil.which("node")
    if not found and sys.platform == "darwin":
        found = next((path for path in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if Path(path).is_file()), None)
    if not found:
        raise RuntimeError("需要 Node.js 22.19 或更新版本来运行 Pi 内核")
    return found


def node_environment(values=None):
    environment = dict(os.environ if values is None else values)
    environment["PATH"] = str(Path(node_executable()).parent) + os.pathsep + environment.get("PATH", "")
    environment.pop("NODE_OPTIONS", None)
    environment.pop("NODE_PATH", None)
    return environment


def npm_command():
    node = Path(node_executable())
    installed = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    candidates = [node.parent / "node_modules/npm/bin/npm-cli.js",
                  node.parent.parent / "lib/node_modules/npm/bin/npm-cli.js"]
    if installed:
        candidates.append(Path(installed).resolve())
    candidates.extend((Path("/usr/share/nodejs/npm/bin/npm-cli.js"), Path("/usr/local/lib/node_modules/npm/bin/npm-cli.js")))
    for path in candidates:
        if path.is_file() and path.suffix == ".js":
            return [str(node), str(path)]
    raise RuntimeError("内置 npm 缺失，请重新解压完整安装包")


def build_only_packages(source: Path):
    """copytree ignore for node_modules packages the lockfile marks as development only."""
    try:
        lock = json.loads((source / "package-lock.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    names = {path[len("node_modules/"):] for path, entry in lock.get("packages", {}).items()
             if entry.get("dev") and path.startswith("node_modules/") and "/node_modules/" not in path}
    if not names:
        return None
    top = source / "node_modules"
    # npm links each package's commands into node_modules/.bin (a shim plus
    # .cmd and .ps1 on Windows); drop the ones only build tools provide, as
    # `npm prune --omit=dev` does.
    def commands(dev):
        return {name for path, entry in lock.get("packages", {}).items()
                if path.startswith("node_modules/") and bool(entry.get("dev")) == dev
                and isinstance(entry.get("bin"), dict) for name in entry["bin"]}
    build_commands = commands(True) - commands(False)
    shims = {name + suffix for name in build_commands for suffix in ("", ".cmd", ".ps1")}

    def ignore(directory, entries):
        directory = Path(directory)
        if directory == top / ".bin":
            return [name for name in entries if name in shims]
        if directory == top:
            return [name for name in entries if name in names]
        if directory.parent == top and directory.name.startswith("@"):
            return [name for name in entries if directory.name + "/" + name in names]
        return []
    return ignore


def _update_dependencies(runtime: Path, version: str):
    dependencies = json.loads((runtime / "package.json").read_text(encoding="utf-8"))["dependencies"]
    if not isinstance(dependencies, dict) or PACKAGE not in dependencies:
        raise RuntimeError("Pi 内核依赖清单无效")
    # pi-bg and pi-subagents accept newer peers. Letting npm pick those
    # independently can leave Pi using a nested, unpatched provider catalog.
    for name in (PACKAGE, "@earendil-works/pi-ai", "@earendil-works/pi-agent-core", "@earendil-works/pi-tui"):
        dependencies[name] = version
    return dependencies


def install_kernel_update(runtime: Path, kernels: Path, version: str, environment: dict) -> Path:
    """Publish a verified, self-contained release without modifying any existing one."""
    from .data_location import _remove_staging_tree
    from .windows_job import run_managed

    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", version):
        raise ValueError("版本号无效")
    runtime, kernels = filesystem_path(runtime), filesystem_path(kernels)
    dependencies = _update_dependencies(runtime, version)
    kernels.mkdir(exist_ok=True)
    temporary = Path(tempfile.mkdtemp(dir=kernels, prefix="staging-"))
    candidate = None
    try:
        stage = temporary / "install"
        stage.mkdir()
        (stage / "package.json").write_text(json.dumps({"private": True, "dependencies": dependencies}), encoding="utf-8")
        result = run_managed([*npm_command(), "install", "--prefix", str(ordinary_path(stage)),
                              "--ignore-scripts", "--no-audit", "--no-fund"],
                             env=environment, cwd=ordinary_path(stage), capture_output=True,
                             timeout=180, creationflags=CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError("内核下载失败；原有版本未改变")
        for name, expected in dependencies.items():
            package = stage / "node_modules" / name / "package.json"
            if not package.is_file() or json.loads(package.read_text(encoding="utf-8")).get("version") != expected:
                raise RuntimeError(f"Pi 内核依赖缺失或版本不匹配：{name}")
        # Reserve a private destination. Windows may lock files opened by Node
        # during verification, so never rename or overwrite a release tree.
        candidate = Path(tempfile.mkdtemp(dir=kernels, prefix="coding-" + version + "-"))
        _project_modules(stage, candidate)
        factory = runtime / "releases" / RELEASE_NAME
        for name in ("bin", "remote-exec-assets"):
            if (factory / name).is_dir():
                shutil.copytree(factory / name, candidate / name)
        verify_runtime(candidate, runtime / "bridge.mjs")
        final = ordinary_path(candidate)
        pointer = temporary / "active.json"
        pointer.write_text(json.dumps({"version": version, "directory": final.name}), encoding="utf-8")
        pointer.replace(kernels / "active.json")
        candidate = None  # Committed. Cleanup must never roll back or mask success.
        return final
    finally:
        if candidate is not None:
            _remove_staging_tree(candidate)
        _remove_staging_tree(temporary)


def subagent_compat(bridge: Path) -> str | None:
    match = re.search(r'^const SUBAGENT_BUNDLE_COMPAT = "([\w.-]+)";$',
                      bridge.read_text(encoding="utf-8"), re.MULTILINE)
    return match[1] if match else None


def current_subagent_bundle(release: Path, bridge: Path) -> bool:
    try:
        with (release / SUBAGENT_BUNDLE).open("rb") as bundle:
            version = subagent_compat(bridge)
            if not version:
                return False
            footer = f'export const subagentCompat = "{version}";\n'.encode()
            bundle.seek(-len(footer), os.SEEK_END)
            return bundle.read() == footer
    except (OSError, UnicodeError, ValueError):
        return False


def project_runtime(source: Path, destination: Path, *, typebox_bundle: Path | None = None):
    source, destination = filesystem_path(source), filesystem_path(destination)
    if destination.exists():
        raise ValueError("内核目标目录已存在")
    _project_modules(source, destination, typebox_bundle=typebox_bundle)
    if typebox_bundle:
        # Build only from the patched release. Downloaded kernels have no
        # build toolchain and continue to load their TypeScript via jiti.
        patch_subagent_admission(destination)
        patch_child_mcp(destination)
        compat = subagent_compat(source / "bridge.mjs")
        if not compat:
            raise RuntimeError("Missing subagent bundle compatibility version")
        subprocess.run([node_executable(), str(ordinary_path(source / "bundle-typebox.mjs")),
                        "--release", str(ordinary_path(destination)), compat],
                       check=True, env=node_environment(), creationflags=CREATE_NO_WINDOW)


def _project_modules(source: Path, destination: Path, *, typebox_bundle: Path | None = None):
    modules = source / "node_modules"
    version = json.loads((modules / PACKAGE / "package.json").read_text(encoding="utf-8"))["version"]
    # Preserve the complete upstream SDK, native tools, resource loader and dependencies.
    # The source checkout can live under a long Windows workspace path. npm
    # installs nested SDK type declarations beyond MAX_PATH; preserve them too.
    # Build-only packages (the formula service bundler and its sources) stay out.
    build_only = build_only_packages(source)

    def ignore(directory, entries):
        # Keep declarations and package exports in place. Updated kernels
        # installed without the build toolchain retain their native modules.
        if typebox_bundle and Path(directory).is_relative_to(modules / "typebox/build"):
            return [name for name in entries if name.endswith(".mjs")]
        ignored = build_only(directory, entries) if build_only else []
        if typebox_bundle:
            # Exclude only sidecar source maps, never arbitrary .map assets.
            ignored.extend(name for name in entries if name.endswith(
                (".js.map", ".cjs.map", ".mjs.map", ".d.ts.map", ".d.cts.map", ".d.mts.map")))
        return ignored

    shutil.copytree(modules, destination / "node_modules", ignore=ignore)
    if typebox_bundle:
        shutil.copytree(typebox_bundle, destination / "node_modules/typebox/build", dirs_exist_ok=True)
    ai = destination / "node_modules/@earendil-works/pi-ai/dist"
    if not (ai / "providers/all.js").is_file() or not (ai / "models.generated.js").is_file():
        raise RuntimeError("Pi provider 接口已变化，需要更新桥接适配")
    (ai / "providers/all.js").write_text(CATALOG, encoding="utf-8")
    # Newer Pi versions append this provider outside builtinProviders().
    model_runtime = destination / "node_modules" / PACKAGE / "dist/core/model-runtime.js"
    if model_runtime.is_file():
        text = model_runtime.read_text(encoding="utf-8")
        extra = "            builtinProviderCatalog.googleAiUltraProvider(PI_GOOGLE_AI_ULTRA_CLIENT),\n"
        if text.count(extra) == 1:
            model_runtime.write_text(text.replace(extra, ""), encoding="utf-8")
    (ai / "models.generated.js").write_text("export const MODELS = {};\nexport const IMAGE_MODELS = {};\nexport const CLASSIFIER_MODELS = {};\n", encoding="utf-8")
    (destination / "manifest.json").write_text(json.dumps({
        "package": PACKAGE, "version": version, "providerCatalog": False,
        "projection": 2, "engine": "full-coding-agent", "nativeTools": True,
    }, indent=2), encoding="utf-8")


def patch_retry_diagnostics(release: Path):
    # Pi recognizes transient errors from text. Random report IDs can contain
    # status digits such as 503; exclude only that opaque marker from matching.
    path = filesystem_path(release) / "node_modules/@earendil-works/pi-ai/dist/utils/retry.js"
    original = "const errorMessage = message.errorMessage;"
    replacement = r'const errorMessage = message.errorMessage.replace(/\[Umeko:[a-f0-9-]{36}\]/gi, "[Umeko report]");'
    text = path.read_text(encoding="utf-8")
    if replacement not in text:
        if text.count(original) != 1:
            raise RuntimeError("Pi retry classifier changed; update the diagnostics adapter")
        path.write_text(text.replace(original, replacement), encoding="utf-8")


def patch_gemini_completions(release: Path):
    """Preserve Google's per-call signature in Pi's existing session field."""
    path = release / "node_modules/@earendil-works/pi-ai/dist/api/openai-completions.js"
    if not path.is_file():
        return  # The compatibility check below reports a missing SDK.
    text = path.read_text(encoding="utf-8")
    # Pi resolves streamed calls by index/ID and strips thoughtSignature across
    # model changes. Never copy the first signature to unsigned parallel calls.
    # A summary is display-only, not a reasoning_content field to replay.
    replacements = {
        "const { block, state } = ensureToolCallBlock(toolCall);":
            """const { block, state } = ensureToolCallBlock(toolCall);
                            const googleSignature = toolCall.extra_content?.google?.thought_signature;
                            if (typeof googleSignature === "string" && googleSignature)
                                block.thoughtSignature = googleSignature;""",
        'type: "function",\n                        function: {\n                            name: tc.name,':
            """type: "function",
                        ...(tc.thoughtSignature && !parseLegacyEncryptedReasoningDetail(tc.thoughtSignature)
                            ? { extra_content: { google: { thought_signature: tc.thoughtSignature } } } : {}),
                        function: {
                            name: tc.name,""",
        "const block = ensureThinkingBlock(thinkingSignature);":
            """const block = ensureThinkingBlock(deltaFields.extra_content?.google?.thought === true
                                ? "google.thought" : thinkingSignature);""",
    }
    updated = text
    for original, replacement in replacements.items():
        if replacement in updated:
            continue
        if updated.count(original) != 1:
            raise RuntimeError("Pi OpenAI completions changed; update the Gemini adapter")
        updated = updated.replace(original, replacement)
    if updated != text:
        path.write_text(updated, encoding="utf-8")


def _unique_anchor(text, *variants):
    """Accept only one occurrence across all supported upstream layouts."""
    matches = [anchor for anchor in variants if anchor in text]
    if len(matches) != 1 or text.count(matches[0]) != 1:
        raise RuntimeError("Pi Bash 接口已变化，需要更新进程清理适配")
    return matches[0]


def _transport_anchor(text):
    return _unique_anchor(text,
        'const commandFromStdin = shellConfig.commandTransport === "stdin";',
        'const transport = shellConfig.commandTransport ?? "argv";')


def patch_bash_job(release: Path):
    # Keep the built-in tool's source, policy, output handling, and shell
    # settings. The hook also covers Pi's direct Bash execution API.
    path = release / "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/bash.js"
    if not path.is_file():
        return  # The compatibility check below reports a missing SDK.
    text = path.read_text(encoding="utf-8")
    hook = 'const host = globalThis[Symbol.for("umeko:bash-job")];'
    if hook in text:
        return
    transport = _transport_anchor(text)
    replacements = {
        "exec: async (command, cwd, { onData, signal, timeout, env }) => {":
            "exec: async (command, cwd, { onData, signal, timeout, env, toolCallId }) => {",
        transport:
            f'{hook}\n            if (shellName === "bash" && host) {{\n'
            '                return host({ shellConfig, command, cwd, onData, signal, timeout, timeoutMs, env: env ?? getShellEnv(), toolCallId });\n'
            f'            }}\n            {transport}',
        "env: spawnContext.env,": "env: spawnContext.env,\n                        toolCallId: _toolCallId,",
    }
    for original, replacement in replacements.items():
        if text.count(original) != 1:
            raise RuntimeError("Pi Bash 接口已变化，需要更新进程清理适配")
        text = text.replace(original, replacement)
    path.write_text(text, encoding="utf-8")


def patch_shell_environment(release: Path, bridge_source: Path):
    # The existing Pi shell adapter remains the command and output entrypoint.
    path = release / "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/bash.js"
    if not path.is_file():
        return
    copy_runtime_file(bridge_source.parent / 'shell-snapshot.mjs', release / 'shell-snapshot.mjs')
    copy_runtime_file(bridge_source.parent / 'session-scratch.mjs', release / 'session-scratch.mjs')
    text = path.read_text(encoding="utf-8")
    hook = 'const snapshotEnv = globalThis[Symbol.for("umeko:shell-environment")];'
    if hook in text:
        return
    anchor = 'const host = globalThis[Symbol.for("umeko:bash-job")];'
    if text.count(anchor) != 1:
        raise RuntimeError("Pi shell environment adapter is unavailable")
    path.write_text(text.replace(anchor, f'{hook}\n'
        '            if (snapshotEnv) env = await snapshotEnv(shellName, env ?? getShellEnv(), shellConfig);\n'
        f'            {anchor}'), encoding="utf-8")


def patch_command_sessions(release: Path, bridge_source: Path):
    path = release / "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/bash.js"
    if not path.is_file():
        return
    copy_runtime_file(bridge_source.parent / 'command-process.mjs', release / 'command-process.mjs')
    text = path.read_text(encoding="utf-8")
    if "command_session: Type.Optional" in text:
        return
    replacements = {
        'if (shellName === "bash" && host) {\n                return host({ shellConfig, command, cwd, onData, signal, timeout, timeoutMs, env: env ?? getShellEnv(), toolCallId });':
            'if (host) {\n                const result = await host({ shellName, shellConfig, command, cwd, onData, signal, timeout, timeoutMs, env: env ?? getShellEnv(), toolCallId });\n'
            '                if (result) return result;',
        'exit_code: Type.Number(),': 'exit_code: Type.Union([Type.Number(), Type.Null()]),\n'
            '    command_session: Type.Optional(Type.Record(Type.String(), Type.Unknown())),',
        'let exitCode;': 'let exitCode, commandSession;',
        'exitCode = result.exitCode;': 'exitCode = result.exitCode;\n                    commandSession = result.commandSession;',
        'if (exitCode === null) {': 'if (exitCode === null && !commandSession) {',
        'exit_code: exitCode,': 'exit_code: exitCode,\n'
            '                    ...(commandSession ? { command_session: commandSession } : {}),',
        'if (exitCode !== 0) {': 'if (commandSession) {\n'
            '                    let text = appendStatus(snapshot.content, "Command session: " + JSON.stringify(commandSession));\n'
            '                    const failed = exitCode !== null && exitCode !== 0;\n'
            '                    if (failed) text = appendStatus(text, "Command exited with code " + exitCode);\n'
            '                    return { content: [{ type: "text", text }], details: { ...details, commandSession }, structuredContent, isError: failed };\n'
            '                }\n'
            '                if (exitCode !== 0) {',
    }
    for original, replacement in replacements.items():
        if text.count(original) != 1:
            raise RuntimeError("Pi shell tool interface changed; update command session adapter")
        text = text.replace(original, replacement)
    path.write_text(text, encoding="utf-8")


def patch_command_waits(release: Path):
    path = release / "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/bash.js"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    # Local PowerShell supplies its own operations even when using the same host.
    powershell = path.with_name("powershell.js")
    shell = powershell.read_text(encoding="utf-8")
    anchor = "        supportsOutputEncoding: process.platform"
    if "supportsCommandWait:" not in shell:
        if shell.count(anchor) != 1:
            raise RuntimeError("Pi PowerShell operations changed; update command wait options")
        powershell.write_text(shell.replace(anchor, '        supportsCommandWait: !options?.operations,\n' + anchor),
                              encoding="utf-8")
    if "silentTimeoutMs: Type.Optional" in text:
        return
    replacements = {
        '        parameters: options?.supportsOutputEncoding ?':
            '        parameters: options?.operations && !options.supportsCommandWait ? bashSchema : Type.Object({\n'
            '            yieldMs: Type.Optional(Type.Integer({ minimum: 0, maximum: 60000, description: "Foreground wait in ms before background handoff (default 25000). Does not extend timeout." })),\n'
            '            silentTimeoutMs: Type.Optional(Type.Integer({ minimum: 0, maximum: 86400000, description: "Hand off the running command and warn after no stdout or stderr for this many ms (default 25000, 0 disables). Does not stop execution." })),\n'
            '            ...(options?.supportsOutputEncoding ?',
        '        }) : bashSchema,': '        }) : bashSchema).properties,\n        }),',
        'command, timeout, output_encoding': 'command, timeout, output_encoding, yieldMs, silentTimeoutMs',
        'toolCallId: _toolCallId,': 'toolCallId: _toolCallId, yieldMs, silentTimeoutMs,',
        'toolCallId, outputEncoding }) =>': 'toolCallId, outputEncoding, yieldMs, silentTimeoutMs }) =>',
        'toolCallId, outputEncoding });': 'toolCallId, outputEncoding, yieldMs, silentTimeoutMs });',
    }
    for original, replacement in replacements.items():
        if text.count(original) != 1:
            raise RuntimeError("Pi shell interface changed; update command wait options")
        text = text.replace(original, replacement)
    path.write_text(text, encoding="utf-8")


def patch_powershell_output_encoding(release: Path):
    # Extend the host-backed tool only; custom PowerShell operations (e.g. remote)
    # do not run through Umeko's local command log reader.
    tools = release / "node_modules/@earendil-works/pi-coding-agent/dist/core/tools"
    bash, powershell = tools / "bash.js", tools / "powershell.js"
    if not bash.is_file() or not powershell.is_file():
        return
    old_description = "Force UTF-8 or GBK on both streams; omit to detect the encoding"
    description = (
        "Use gbk for known Windows CP936/GBK output, including native commands piped to PowerShell cmdlets. "
        "Use utf8 for known UTF-8 output. Omit when the encoding is unknown."
    )
    plans = [
        (bash, "supportsOutputEncoding ?", {
            'timeout, env, toolCallId }) => {': 'timeout, env, toolCallId, outputEncoding }) => {',
            'env: env ?? getShellEnv(), toolCallId });': 'env: env ?? getShellEnv(), toolCallId, outputEncoding });',
            '        parameters: bashSchema,': '        parameters: options?.supportsOutputEncoding ? Type.Object({ ...bashSchema.properties,\n'
                '            output_encoding: Type.Optional(Type.Union([Type.Literal("utf8"), Type.Literal("gbk")], { description: "Force UTF-8 or GBK on both streams; omit to detect the encoding" })),\n'
                '        }) : bashSchema,',
            'async execute(_toolCallId, { command, timeout }, signal, onUpdate, ctx)':
                'async execute(_toolCallId, { command, timeout, output_encoding }, signal, onUpdate, ctx)',
            '                        toolCallId: _toolCallId,':
                '                        toolCallId: _toolCallId,\n'
                '                        outputEncoding: options?.supportsOutputEncoding ? output_encoding : undefined,',
        }),
        (powershell, "supportsOutputEncoding:", {
            '        ...options,\n        operations: options?.operations ?? createLocalPowerShellOperations(),':
                '        ...options,\n        supportsOutputEncoding: process.platform === "win32" && options?.supportsOutputEncoding !== false && !options?.operations,\n'
                '        operations: options?.operations ?? createLocalPowerShellOperations(),',
        }),
    ]
    pending = []
    for path, marker, replacements in plans:
        text = path.read_text(encoding="utf-8")
        original_text = text
        if marker not in text:
            if path == bash:
                transport = _transport_anchor(text)
                replacements[transport] = (
                    'if (outputEncoding === "gbk") throw new Error("GBK output requires the Umeko Windows command host");\n'
                    f'            {transport}')
            for original, replacement in replacements.items():
                if text.count(original) != 1:
                    raise RuntimeError("Pi PowerShell interface changed; update output encoding adapter")
                text = text.replace(original, replacement)
        if path == bash:
            marker = "/* umeko-powershell-output-encoding "
            digest = hashlib.sha256(description.encode("utf-8")).hexdigest()
            declaration = f"{marker}{digest} */{json.dumps(description)}"
            field = re.compile(
                r'^( +output_encoding: Type\.Optional\(Type\.Union\(\[Type\.Literal\("utf8"\), '
                r'Type\.Literal\("gbk"\)\], \{ description: )'
                rf'((?:{re.escape(marker)}[0-9a-f]{{64}} \*/)?)'
                r'("(?:[^"\\\n]|\\.)*")( \}\)\),)$', re.M,
            )
            match = list(field.finditer(text))
            if len(match) != 1 or (not match[0][2] and json.loads(match[0][3]) not in (old_description, description)):
                raise RuntimeError("PowerShell 的输出编码参数说明已变更")
            text = field.sub(lambda item: item[1] + declaration + item[4], text)
        if path == powershell:
            # 部分原生命令按控制台代码页选择本地化输出。
            prefix = "[Console]::OutputEncoding=[System.Text.Encoding]::GetEncoding(936)\n"
            digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()
            declaration = f"// umeko-powershell-gbk {digest}\nconst GBK_OUTPUT_PREFIX = {json.dumps(prefix)};\n"
            existing = re.compile(r"^(?:// umeko-powershell-gbk [0-9a-f]{64}\n)?const GBK_OUTPUT_PREFIX = [^\n]*;\n", re.M)
            text, matches = existing.subn(lambda _: declaration, text)
            if matches == 0:
                anchor = '            return createLocalShellOperations("PowerShell", () => shellConfig).exec(`${UTF8_OUTPUT_PREFIX}${command}${suffix}`, cwd, options);'
                if text.count(anchor) != 1 or text.count("const UTF8_OUTPUT_PREFIX") != 1:
                    raise RuntimeError("PowerShell 的命令包装已变更")
                text = text.replace("const UTF8_OUTPUT_PREFIX", declaration + "const UTF8_OUTPUT_PREFIX", 1)
                text = text.replace(anchor,
                    '            const outputPrefix = options.outputEncoding === "gbk" ? GBK_OUTPUT_PREFIX : UTF8_OUTPUT_PREFIX;\n'
                    '            return createLocalShellOperations("PowerShell", () => shellConfig).exec(`${outputPrefix}${command}${suffix}`, cwd, options);')
            elif matches != 1:
                raise RuntimeError("PowerShell 的 GBK 声明出现多次")
        if text != original_text:
            pending.append((path, text))
    for path, text in pending:
        path.write_text(text, encoding="utf-8")


def patch_powershell_formatted_output(release: Path):
    path = release / "node_modules" / PACKAGE / "dist/core/tools/powershell.js"
    if os.name != "nt" or not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    original = (
        r'\n;\nif ($?) { exit 0 }\nif (($LASTEXITCODE -eq 0) -and '
        r'("$($Error[0].FullyQualifiedErrorId)" -like "NativeCommandError*")) { exit 0 }\nexit 1'
    )
    # 正常结束脚本会完成格式化。用静默错误保留失败退出码和已产生的结果。
    replacement = (
        r'\n;\nif ((-not $?) -and (($LASTEXITCODE -ne 0) -or '
        r'("$($Error[0].FullyQualifiedErrorId)" -notlike "NativeCommandError*"))) { '
        r'Microsoft.PowerShell.Utility\\Write-Error -Message "PowerShell 命令未成功" -ErrorAction Ignore }'
    )
    digest = hashlib.sha256(replacement.encode("utf-8")).hexdigest()
    marker = "// umeko-powershell-exit "
    declaration = re.compile(
        rf"^(?:{re.escape(marker)}[0-9a-f]{{64}}\n)?"
        r"const WINDOWS_POWERSHELL_EXIT_SUFFIX = '([^\n]*)';$", re.MULTILINE
    )
    matches = list(declaration.finditer(text))
    updated = f"{marker}{digest}\nconst WINDOWS_POWERSHELL_EXIT_SUFFIX = '{replacement}';"
    if len(matches) != 1:
        raise RuntimeError("PowerShell 命令退出规则已变更，请更新运行时适配")
    match = matches[0]
    if match[0] == updated:
        return
    if not match[0].startswith(marker) and match[1] not in (original, replacement):
        raise RuntimeError("PowerShell 命令退出规则已变更，请更新运行时适配")
    text = text[:match.start()] + updated + text[match.end():]
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            output.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def patch_powershell_text_files(release: Path, bridge_source: Path):
    path = release / 'node_modules' / PACKAGE / 'dist/core/tools/powershell.js'
    if os.name != 'nt' or not path.is_file():
        return
    original = path.read_text(encoding='utf-8')
    prefix = (bridge_source.parent / 'powershell-text-files.ps1').read_text(encoding='utf-8')
    digest = hashlib.sha256(prefix.encode('utf-8')).hexdigest()
    declaration = f'// umeko-powershell-text-files {digest}\nconst TEXT_FILE_PREFIX = {json.dumps(prefix)};\n'
    existing = re.compile(
        r'^(?:// umeko-powershell-text-files [0-9a-f]{64}\n)?const TEXT_FILE_PREFIX = [^\n]*;\n', re.M)
    text, matches = existing.subn(lambda _: declaration, original)
    if matches == 0:
        anchor = 'const UTF8_OUTPUT_PREFIX'
        command = '            return createLocalShellOperations("PowerShell", () => shellConfig).exec('
        if text.count(anchor) != 1 or text.count(command) != 1:
            raise RuntimeError('PowerShell 的文件编码接口已变更')
        text = text.replace(anchor, declaration + anchor, 1)
        text = text.replace(command, '            command = TEXT_FILE_PREFIX + command;\n' + command, 1)
    elif matches != 1:
        raise RuntimeError('PowerShell 的文件编码声明出现多次')
    if text != original:
        path.write_text(text, encoding='utf-8')


def patch_powershell_script_transport(release: Path):
    if os.name != 'nt':
        return
    tools = release / 'node_modules' / PACKAGE / 'dist/core/tools'
    bash, powershell = tools / 'bash.js', tools / 'powershell.js'
    if not bash.is_file() or not powershell.is_file():
        return
    pending = []
    plans = [
        (powershell, {
            'import { win32 } from "node:path";':
                'import { win32 } from "node:path";\n'
                'import { preparePowerShellScript } from "../../../../../../powershell-script.mjs";',
            'const shellConfig = getPowerShellConfig();':
                'const shellConfig = { ...getPowerShellConfig(), prepareCommand: preparePowerShellScript };',
        }),
        (bash, {
            '            const child = spawn(shellConfig.shell, commandFromStdin ? shellConfig.args : [...shellConfig.args, command], {\n'
            '                cwd,\n                detached: process.platform !== "win32",\n'
            '                env: env ?? getShellEnv(),\n'
            '                stdio: [commandFromStdin ? "pipe" : "ignore", "pipe", "pipe"],':
                '            const preparedCommand = shellConfig.prepareCommand?.(shellConfig.shell, shellConfig.args, command);\n'
                '            const file = preparedCommand?.file ?? shellConfig.shell;\n'
                '            const args = preparedCommand?.args ?? (commandFromStdin ? shellConfig.args : [...shellConfig.args, command]);\n'
                '            let child;\n'
                '            try {\n'
                '                child = spawn(file, args, {\n'
                '                    cwd,\n                    detached: process.platform !== "win32",\n'
                '                    env: env ?? getShellEnv(),\n'
                '                    stdio: [commandFromStdin ? "pipe" : "ignore", "pipe", "pipe"],',
            '                windowsHide: true,\n            });\n            if (commandFromStdin)':
                '                    windowsHide: true,\n                });\n'
                '            } catch (error) {\n'
                '                preparedCommand?.cleanup?.();\n'
                '                throw error;\n'
                '            }\n'
                '            if (commandFromStdin)',
            '                if (signal)\n                    signal.removeEventListener("abort", onAbort);':
                '                if (signal)\n                    signal.removeEventListener("abort", onAbort);\n'
                '                preparedCommand?.cleanup?.();',
        }),
    ]
    for path, replacements in plans:
        original_text = path.read_text(encoding='utf-8')
        text = original_text
        for index, (original, replacement) in enumerate(replacements.items()):
            marker = f'/* umeko-powershell-script-{index} '
            boundary = f'/* umeko-powershell-script-{index} end */'
            digest = hashlib.sha256(replacement.encode('utf-8')).hexdigest()
            updated = f'{marker}{digest} */{replacement}{boundary}'
            existing = re.compile(rf'{re.escape(marker)}[0-9a-f]{{64}} \*/.*?{re.escape(boundary)}', re.S)
            text, count = existing.subn(lambda _: updated, text)
            if count == 1:
                continue
            if count != 0:
                raise RuntimeError('PowerShell 的本机脚本传递补丁出现多次')
            # 兼容已安装旧版适配的源码，以及第一次加载的源码。
            anchor = replacement if replacement in text else original
            if text.count(anchor) != 1:
                raise RuntimeError('PowerShell 的本机脚本传递接口已变更')
            text = text.replace(anchor, updated, 1)
        if text != original_text:
            pending.append((path, text))
    for path, text in pending:
        path.write_text(text, encoding='utf-8')


def patch_windows_shell_selection(release: Path):
    path = release / "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/bash.js"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    hook = 'globalThis[Symbol.for("umeko:bash-config")]'
    if hook in text:
        return
    local = _unique_anchor(text,
        'createLocalShellOperations("bash", () => getShellConfig(options?.shellPath))',
        'createLocalShellOperations("bash", cacheShellConfig(() => getShellConfig(options?.shellPath)))')
    replacements = {
        "createLocalShellOperations(shellName, resolveShellConfig)":
            "createLocalShellOperations(shellName, resolveShellConfig, shellPath)",
        "const shellConfig = resolveShellConfig();":
            f'const resolveBash = {hook};\n'
            '            const shellConfig = shellName === "bash" && resolveBash\n'
            '                ? await resolveBash(shellPath, signal) : resolveShellConfig();',
        local: local[:-1] + ', options?.shellPath)',
        'Optionally provide a timeout in seconds.`,':
            'Optionally provide a timeout in seconds.' +
            '${globalThis[Symbol.for("umeko:shell-hints")]?.(config.name) || ""}`,',
    }
    for original, replacement in replacements.items():
        if text.count(original) != 1:
            raise RuntimeError("Pi shell interface changed; update Windows shell selection")
        text = text.replace(original, replacement)
    path.write_text(text, encoding="utf-8")


def patch_command_previews(release: Path, bridge_source: Path):
    path = release / "node_modules/@earendil-works/pi-coding-agent/dist/core/tools/bash.js"
    if not path.is_file():
        return
    copy_runtime_file(bridge_source.parent / "command-output.mjs", release / "command-output.mjs")
    text = path.read_text(encoding="utf-8")
    if 'Process running with session ID' in text:
        return
    # Pi 1.8 reports failed writes separately. Keep its full_output_error branch.
    saved = _unique_anchor(text,
        'fullOutput.truncated && snapshot.fullOutputPath\n                        ? { full_output_path: snapshot.fullOutputPath }',
        'fullOutput.truncated && snapshot.fullOutputFile?.kind === "saved"\n                        ? { full_output_path: snapshot.fullOutputFile.path }')
    replacements = {
        'let exitCode, commandSession;': 'let exitCode, commandSession, outputPreview;',
        'commandSession = result.commandSession;':
            'commandSession = result.commandSession;\n                    outputPreview = result.outputPreview;',
        'truncated: fullOutput.truncated,': 'truncated: fullOutput.truncated || Boolean(outputPreview),',
        saved: 'outputPreview?.fullOutputPath ? { full_output_path: outputPreview.fullOutputPath }\n'
               f'                        : {saved}',
        'let text = appendStatus(snapshot.content, "Command session: " + JSON.stringify(commandSession));':
            'let text = appendStatus(snapshot.content, `Process running with session ID ${commandSession.id}. '
            'Use background_job with action read, stdoutOffset ${commandSession.stdoutOffset} and '
            'stderrOffset ${commandSession.stderrOffset} to continue reading, or action wait to wait for completion.`);',
        'Output is truncated to last ${DEFAULT_MAX_LINES} lines or ${DEFAULT_MAX_BYTES / 1024}KB (whichever is hit first). '
        'If truncated, full output is saved to a temp file.':
            'Completed local commands show up to ${DEFAULT_MAX_LINES} lines or ${DEFAULT_MAX_BYTES / 1024} KiB, keeping the '
            'beginning and end when truncated. Full output remains in the logs. A command that is still running returns a '
            'session ID for background_job. Use background_job start if a command needs standard input.',
    }
    for original, replacement in replacements.items():
        if text.count(original) != 1:
            raise RuntimeError("Pi shell interface changed; update the local command preview")
        text = text.replace(original, replacement)
    path.write_text(text, encoding="utf-8")


def copy_runtime_file(source, destination):
    """Leave prepared adapters untouched; publish changed files atomically."""
    source, destination = Path(source), Path(destination)
    try:
        if source.read_bytes() == destination.read_bytes():
            return str(destination)
    except FileNotFoundError:
        pass
    descriptor, temporary = tempfile.mkstemp(prefix='.' + destination.name + '.', dir=destination.parent)
    os.close(descriptor)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return str(destination)


def patch_search_sandbox(release: Path):
    # Keep Pi's argument parsing, output limits and cancellation for rg and fd.
    tools = release / 'node_modules/@earendil-works/pi-coding-agent/dist/core/tools'
    for name, file, directory, original in (
        ('grep', 'rgPath', 'isDirectory ? searchPath : undefined',
         'const child = spawn(rgPath, args, {\n'
         '                            cwd: isDirectory ? searchPath : undefined,\n'
         '                            stdio: ["ignore", "pipe", "pipe"],\n'
         '                        });'),
        ('find', 'fdPath', 'undefined',
         'const child = spawn(fdPath, args, { stdio: ["ignore", "pipe", "pipe"] });'),
    ):
        path = tools / f'{name}.js'
        if not path.is_file():
            continue
        text = path.read_text(encoding='utf-8')
        hook = 'const prepare = globalThis[Symbol.for("umeko:search-command")];'
        if 'child.once("close", () => launch.cleanup?.());' in text:
            continue
        current = f'''{hook}
                        const directory = {directory};
                        const launch = prepare ? await prepare({file}, args, directory, ctx?.cwd || cwd, signal) :
                            {{ file: {file}, args, cwd: directory }};
                        signal?.throwIfAborted();
                        const child = spawn(launch.file, launch.args, {{
                            cwd: launch.cwd, env: launch.env, windowsHide: launch.windowsHide,
                            stdio: ["ignore", "pipe", "pipe"],
                        }});'''
        anchor = current if hook in text else original
        if text.count(anchor) != 1:
            raise RuntimeError(f'Pi {name} tool interface changed; update the search sandbox adapter')
        path.write_text(text.replace(anchor, f'''{hook}
                        const directory = {directory};
                        const launch = prepare ? await prepare({file}, args, directory, ctx?.cwd || cwd, signal) :
                            {{ file: {file}, args, cwd: directory }};
                        let child;
                        try {{
                            signal?.throwIfAborted();
                            child = spawn(launch.file, launch.args, {{
                                cwd: launch.cwd, env: launch.env, windowsHide: launch.windowsHide,
                                stdio: ["ignore", "pipe", "pipe"],
                            }});
                        }} catch (error) {{
                            launch.cleanup?.();
                            throw error;
                        }}
                        child.once("close", () => launch.cleanup?.());'''), encoding='utf-8')


def patch_subagent_admission(release: Path):
    path = release / 'node_modules/@gotgenes/pi-subagents/src/lifecycle/subagent.ts'
    text = path.read_text(encoding='utf-8')
    marker = 'umeko:desktop-subagent-admission'
    if marker in text:
        return
    replacements = {
        '\tstart(): void {\n\t\tthis._promise = this.guardedRun();\n\t}': '''\tprivate desktopAdmission(run: SubagentRun, source: AbortSignal | undefined, work: () => Promise<void>, schedule?: RunScheduler): Promise<void> | undefined {
		type DesktopAdmission = (item: {id: string, signal: AbortSignal, foreground: boolean, resume: boolean}, work: () => Promise<void>) => Promise<boolean>;
		const hook = (globalThis as typeof globalThis & Record<symbol, DesktopAdmission | undefined>)[Symbol.for("umeko:desktop-subagent-admission")];
		if (!hook) return undefined;
		const cancelQueued = () => { if (run === this.currentRun && this.status === "queued") this.stopQueued(); };
		if (source?.aborted) cancelQueued();
		else source?.addEventListener("abort", cancelQueued, { once: true });
		const askDesktop = async () => {
			if (run !== this.currentRun || !run.isActive()) return;
			await hook({id: this.id, signal: run.signal, foreground: !run.inBackground, resume: run.kind === "resume"}, async () => {
				if (run === this.currentRun && run.isActive()) await work();
			}).then(started => {
				if (!started) cancelQueued();
			}, error => {
				if (run === this.currentRun && run.isActive()) this.fail(run, error);
			});
		};
		// Locally queued runs must not reserve a desktop slot.
		return (schedule ? schedule(askDesktop) : askDesktop()).finally(() => source?.removeEventListener("abort", cancelQueued));
	}

	start(): void {
		const work = () => this.guardedRun();
		this._promise = this.desktopAdmission(this.currentRun, this.execution.signal, work) ?? work();
	}''',
        '\t\tthis._promise = schedule(() => this.guardedRun());': '''\t\tconst work = () => this.guardedRun();
		this._promise = this.desktopAdmission(this.currentRun, this.execution.signal, work, schedule) ?? schedule(work);''',
        '''\t\tthis._promise = schedule(() =>
			run.isActive() ? this.startResumedRun(run, subagentSession, prompt, options.signal) : Promise.resolve(),
		);''': '''\t\tconst work = () => run.isActive() ? this.startResumedRun(run, subagentSession, prompt, options.signal) : Promise.resolve();
		this._promise = this.desktopAdmission(run, options.signal, work, schedule) ?? schedule(work);''',
        '\t\tthis.currentRun.stopQueued();': '\t\tthis.currentRun.stopQueued();\n\t\tif (Symbol.for("umeko:desktop-subagent-admission") in globalThis) this.currentRun.abort();',
    }
    for original, replacement in replacements.items():
        if text.count(original) != 1:
            raise RuntimeError('Pi subagent lifecycle changed; desktop admission not installed')
        text = text.replace(original, replacement)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            output.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def patch_child_mcp(release: Path):
    modules = release / 'node_modules'
    extension = modules / '@earendil-works/pi-coding-agent/dist/extensions/mcp/index.js'
    builtins = modules / '@gotgenes/pi-subagents/src/session/builtin-extensions.ts'
    for path, replacements in (
        # Pi's byte cuts precede the desktop UTF-16 preview. Move both cuts
        # inward on the original text before Pi counts the omitted code points.
        (modules / '@earendil-works/pi-mcp/dist/output-limit.js', {
            'const head = buf.subarray(0, headEnd).toString("utf-8");': '''const segments = new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text);
    const headUnits = buf.subarray(0, headEnd).toString("utf-8").length;
    const tailIndex = text.length - buf.subarray(tailStart).toString("utf-8").length;
    const end = segments.containing(headUnits).index;
    const { index, segment } = segments.containing(tailIndex);
    const start = index === tailIndex ? index : index + segment.length;
    headEnd = Buffer.byteLength(text.slice(0, end));
    tailStart = buf.length - Buffer.byteLength(text.slice(start));
    const head = buf.subarray(0, headEnd).toString("utf-8");''',
        }),
        (extension, {
            'const connection = new runtime.McpServerConnection({': 'const connectionOptions = {',
            '});\n            server.connection = connection;': '''};
            const create = values => new runtime.McpServerConnection(values);
            const connection = options.acquireConnection?.(connectionOptions, create) ?? create(connectionOptions);
            server.connection = connection;''',
        }),
        # Both the bundled and Jiti loaders use this fallback for agents without
        # an explicit tool list. Leave restricted agent definitions intact.
        (modules / '@gotgenes/pi-subagents/src/config/agent-types.ts', {
            'export const BUILTIN_TOOL_NAMES: string[] = ["read",':
            'export const BUILTIN_TOOL_NAMES: string[] = ["update_plan", "read",',
        }),
        (builtins, {
            '    factory,\n    builtin: true,': '''    factory: name === "mcp" ? selectMcpFactory(toolNames) ?? factory : factory,
    builtin: true,''',
            '/** MCP\'s resource tools,': '''function selectMcpFactory(toolNames: readonly string[]): ExtensionFactory | undefined {
  type FactorySelector = (tools: readonly string[]) => ExtensionFactory;
  const hooks = globalThis as typeof globalThis & Record<symbol, FactorySelector | undefined>;
  return hooks[Symbol.for("umeko:child-mcp-factory")]?.(toolNames);
}

/** MCP's resource tools,''',
        }),
    ):
        text = path.read_text(encoding='utf-8')
        if all(new in text for new in replacements.values()):
            continue
        for original, replacement in replacements.items():
            if text.count(original) != 1:
                raise RuntimeError('Pi MCP 接口已变化，请更新子智能体连接适配')
            text = text.replace(original, replacement)
        descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                output.write(text)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


def patch_read_tool(release: Path, bridge_source: Path):
    path = release / 'node_modules/@earendil-works/pi-coding-agent/dist/core/tools/read.js'
    if not path.is_file():
        return  # The runtime self-test handles missing SDK files.
    copy_runtime_file(bridge_source.parent / 'read-text.mjs', release / 'read-text.mjs')
    text = path.read_text(encoding='utf-8')
    hook = 'from "../../../../../../read-text.mjs";'
    streaming = hook in text and 'readTextRange' in text
    documents = 'documentChunks(' in text
    described = 'Zero-based Unicode code point offset' in text
    if streaming and documents and described:
        return
    replacements = {} if hook in text else {
        'const readSchema = Type.Object({':
            'import { buffer as collectReadBytes } from "node:stream/consumers";\n'
            f'import {{ readDecodedText, readLineSlice, withEncodingNote }} {hook}\n'
            'const readSchema = Type.Object({\n'
            '    charOffset: Type.Optional(Type.Integer({ minimum: 0, maximum: Number.MAX_SAFE_INTEGER, description: "Zero-based Unicode character offset within the line selected by offset; reads only that line" })),\n'
            '    charLimit: Type.Optional(Type.Integer({ minimum: 1, maximum: Number.MAX_SAFE_INTEGER, description: "Maximum characters to return from one line, also bounded by the byte cap" })),',
        'When you need the full file, continue with offset until complete.':
            'When you need the full file, follow the continuation notice. For long lines, use offset to select '
            'the line and charOffset/charLimit to read a character range within it.',
        'async execute(_toolCallId, { path, offset, limit }, signal, _onUpdate, ctx)':
            'async execute(_toolCallId, { path, offset, limit, charOffset, charLimit }, signal, _onUpdate, ctx)',
        '                            // Read text content. Convert offset from 1-indexed input to 0-indexed line access.':
            '''                            const characterRange = charOffset !== undefined || charLimit !== undefined;
                            const streamable = isStreamableRange(offset, limit);
                            const chunks = ops.createReadStream && (streamable || characterRange)
                                ? () => ops.createReadStream(absolutePath, { signal })
                                : async function* () { yield await ops.readFile(absolutePath); };
                            const slice = line => readLineSlice(chunks, { line, charOffset, charLimit, maxBytes: DEFAULT_MAX_BYTES, signal });
                            if (characterRange) {
                                const page = await slice(offset ?? 1);
                                if (aborted) return;
                                signal?.removeEventListener("abort", onAbort);
                                resolve({ content: [{ type: "text", text: page.text }], details: page.details });
                                return;
                            }
                            // Read text content. Convert offset from 1-indexed input to 0-indexed line access.''',
        '''const { totalFileLines, truncation, firstLineBytes } = ops.createReadStream && isStreamableRange(offset, limit)
                                ? await selectLinesFromStream(ops.createReadStream(absolutePath, { signal }), startLine, limit, signal)
                                : selectLinesFromBuffer(await ops.readFile(absolutePath), startLine, limit);''':
            '''const { value, encoding } = await readDecodedText(chunks, streamable
                                ? source => selectLinesFromStream(source, startLine, limit, signal)
                                : async source => selectLinesFromBuffer(await collectReadBytes(source), startLine, limit));
                            const { totalFileLines, truncation } = value;''',
        '''                                // First line alone exceeds the byte limit. Point the model at a bash fallback.
                                const firstLineSize = formatSize(firstLineBytes);
                                outputText = `[Line ${startLineDisplay} is ${firstLineSize}, exceeds ${formatSize(DEFAULT_MAX_BYTES)} limit. Use bash: sed -n '${startLineDisplay}p' ${path} | head -c ${DEFAULT_MAX_BYTES}]`;
                                details = { truncation };''':
            '''                                const page = await slice(Math.floor(startLineDisplay));
                                outputText = page.text;
                                details = { truncation, ...page.details };''',
        '                            content = [{ type: "text", text: outputText }];':
            '''                            if (!details?.lineSlice && encoding) {
                                outputText = withEncodingNote(outputText, encoding);
                                details = { ...details, encoding };
                            }
                            content = [{ type: "text", text: outputText }];''',
    }
    # Upgrade both earlier text-only kernels and document-aware kernels.
    if not streaming:
        replacements.update(_streaming_read_replacements(documents))
    if not described:
        replacements.update({
            'Zero-based Unicode character offset within the line selected by offset; reads only that line':
                'Zero-based Unicode code point offset within one line (offset defaults to 1). '
                'Either character parameter selects only that line and ignores limit.',
            'Maximum characters to return from one line, also bounded by the byte cap':
                'Maximum Unicode code points from that line (charOffset defaults to 0), capped at 50 KiB of UTF-8.',
        })
    if not documents:
        replacements.update({
            'import { readTextRange,': 'import { documentChunks, readTextRange,',
            'const chunks = ops.createReadStream': 'const sourceChunks = ops.createReadStream',
            'const slice = line => readLineSlice(chunks,': (
                'const chunks = documentChunks(absolutePath, sourceChunks, signal);\n'
                '                            const slice = line => readLineSlice(chunks,'),
            'When you need the full file, follow the continuation notice.': (
                'Desktop read also extracts text from DOCX, XLSX and PDF files. '
                'When you need the full file, follow the continuation notice.'),
        })
    for original, replacement in replacements.items():
        if 'Use bash: sed ' in original and 'const absolutePath = lookup.candidate.absolutePath;' in text:
            original = original.replace('${path}', '${lookup.candidate.spelling}')
        if text.count(original) != 1:
            raise RuntimeError('Pi read tool interface changed; update the text reader adapter')
        text = text.replace(original, replacement, 1)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as output:
            output.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _streaming_read_replacements(documents):
    prefix = 'documentChunks, ' if documents else ''
    source = ('sourceChunks = ops.createReadStream' if documents else
              'chunks = ops.createReadStream && (streamable || characterRange)')
    target = 'sourceChunks' if documents else 'chunks'
    return {
        'import { buffer as collectReadBytes } from "node:stream/consumers";\n'
        f'import {{ {prefix}readDecodedText, readLineSlice, withEncodingNote }}':
            f'import {{ {prefix}readTextRange, readLineSlice, firstLinePage, withEncodingNote }}',
        f'''const streamable = isStreamableRange(offset, limit);
                            const {source}''':
            f'const {target} = ops.createReadStream',
        '''const { value, encoding } = await readDecodedText(chunks, streamable
                                ? source => selectLinesFromStream(source, startLine, limit, signal)
                                : async source => selectLinesFromBuffer(await collectReadBytes(source), startLine, limit));''':
            '''const { value, encoding, bom } = await readTextRange(chunks, selectLinesFromStream, startLine, limit, signal);''',
        'withEncodingNote(outputText, encoding)': 'withEncodingNote(outputText, encoding, bom)',
        '        select(decoder.decode(chunk, { stream: true }));':
            '''        select(decoder.decode(chunk, { stream: true }));
        if (firstLineBytes > DEFAULT_MAX_BYTES || (selectedLines === 0 && lineBytes > DEFAULT_MAX_BYTES)) {
            return { firstLinePrefix: storedLines[0] ?? pieces.join("") };
        }''',
        'const { totalFileLines, truncation } = value;':
            '''if (value.firstLinePrefix !== undefined) {
                                const page = firstLinePage(value.firstLinePrefix, Math.floor(startLineDisplay), DEFAULT_MAX_BYTES, encoding, bom);
                                if (aborted) return;
                                signal?.removeEventListener("abort", onAbort);
                                resolve({ content: [{ type: "text", text: page.text }], details: page.details });
                                return;
                            }
                            const { totalFileLines, truncation } = value;''',
    }


def _stat_signature(path: Path):
    try:
        info = path.stat()
    except OSError:
        return None
    return [info.st_size, info.st_mtime_ns]


def _bridge_source_entries(runtime_dir: Path):
    entries = []
    try:
        top = sorted(runtime_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return entries
    for entry in top:
        if entry.suffix in (".mjs", ".json", ".ps1") and entry.is_file():
            sig = _stat_signature(entry)
            if sig is not None:
                entries.append([entry.name, sig[0], sig[1]])
    for subdir_name in ("skills", "umeko-docs"):
        subdir = runtime_dir / subdir_name
        if not subdir.is_dir():
            continue
        files = sorted(p for p in subdir.rglob("*") if p.is_file())
        for file in files:
            sig = _stat_signature(file)
            if sig is not None:
                entries.append([file.relative_to(runtime_dir).as_posix(), sig[0], sig[1]])
    return entries


def _release_copied_entries(release_dir: Path):
    entries = []
    try:
        top = sorted(release_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return entries
    for entry in top:
        if entry.name == VERIFICATION_STAMP:
            continue
        if entry.suffix in (".mjs", ".json") and entry.is_file():
            sig = _stat_signature(entry)
            if sig is not None:
                entries.append([entry.name, sig[0], sig[1]])
    for rel in ("node_modules/parse5/package.json", "node_modules/parse5/node_modules/entities/package.json"):
        sig = _stat_signature(release_dir / rel)
        entries.append([rel, sig[0] if sig else -1, sig[1] if sig else -1])
    return entries


def runtime_verification_fingerprint(release: Path, bridge_source: Path) -> str | None:
    """Compute a fast stat-based fingerprint of the kernel and bridge sources."""
    release_fs = filesystem_path(release)
    bridge_fs = filesystem_path(bridge_source)
    manifest_sig = _stat_signature(release_fs / "manifest.json")
    if manifest_sig is None:
        return None
    module_sig = _stat_signature(Path(__file__))
    if module_sig is None:
        return None
    try:
        node_path = Path(node_executable())
        node_sig = _stat_signature(node_path)
    except (OSError, RuntimeError):
        return None
    if node_sig is None:
        return None
    targets = []
    for rel in _PATCHED_RUNTIME_TARGETS:
        sig = _stat_signature(release_fs / rel)
        targets.append([rel, sig[0] if sig else -1, sig[1] if sig else -1])
    payload = {
        "stampVersion": VERIFICATION_STAMP_VERSION,
        "appVersion": APP_VERSION,
        "runtimeModule": module_sig,
        "package": PACKAGE,
        "projection": 2,
        "manifest": manifest_sig,
        "node": [str(node_path), node_sig[0], node_sig[1]],
        "bridgeSources": _bridge_source_entries(bridge_fs.parent),
        "releaseFiles": _release_copied_entries(release_fs),
        "targets": targets,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def is_runtime_verified(release: Path, bridge_source: Path) -> bool:
    """Return True when this exact kernel and bridge source set already passed verification."""
    release_fs = filesystem_path(release)
    stamp_file = release_fs / VERIFICATION_STAMP
    if not stamp_file.is_file() or not (release_fs / "bridge.mjs").is_file():
        return False
    try:
        saved = json.loads(stamp_file.read_text(encoding="utf-8"))
        if not isinstance(saved, dict) or saved.get("stampVersion") != VERIFICATION_STAMP_VERSION:
            return False
        manifest = json.loads((release_fs / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("package") != PACKAGE or manifest.get("projection") != 2:
            return False
    except (OSError, ValueError, TypeError):
        return False
    expected = runtime_verification_fingerprint(release, bridge_source)
    return bool(expected) and saved.get("fingerprint") == expected


def _write_verification_stamp(release: Path, bridge_source: Path) -> None:
    fingerprint = runtime_verification_fingerprint(release, bridge_source)
    if not fingerprint:
        return
    release_fs = filesystem_path(release)
    stamp_file = release_fs / VERIFICATION_STAMP
    data = json.dumps(
        {
            "stampVersion": VERIFICATION_STAMP_VERSION,
            "appVersion": APP_VERSION,
            "fingerprint": fingerprint,
        },
        separators=(",", ":"),
    )
    try:
        descriptor, temporary = tempfile.mkstemp(prefix="." + VERIFICATION_STAMP + ".", dir=release_fs)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(data)
            os.replace(temporary, stamp_file)
        finally:
            Path(temporary).unlink(missing_ok=True)
    except OSError:
        pass


def verify_runtime(release: Path, bridge_source: Path, *, skip_if_verified: bool = False):
    node_release = ordinary_path(release)
    release, bridge_source = filesystem_path(release), filesystem_path(bridge_source)
    bundle = release / SUBAGENT_BUNDLE
    if bundle.is_file() and not current_subagent_bundle(release, bridge_source):
        try:
            bundle.unlink()
        except OSError:
            # A reader may hold the file on Windows. The updated bridge
            # rejects incompatible bundles and loads the patched TS instead.
            pass
    elif skip_if_verified and is_runtime_verified(node_release, ordinary_path(bridge_source)):
        return
    try:
        (release / VERIFICATION_STAMP).unlink(missing_ok=True)
    except OSError:
        pass
    manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("package") != PACKAGE or manifest.get("projection") != 2:
        raise RuntimeError("旧 Agent Core 内核不能用于完整 Pi Coding Agent")
    patch_retry_diagnostics(release)
    patch_gemini_completions(release)
    patch_bash_job(release)
    patch_shell_environment(release, bridge_source)
    patch_command_sessions(release, bridge_source)
    patch_powershell_output_encoding(release)
    patch_command_waits(release)
    patch_powershell_formatted_output(release)
    patch_powershell_text_files(release, bridge_source)
    patch_windows_shell_selection(release)
    patch_command_previews(release, bridge_source)
    patch_search_sandbox(release)
    patch_read_tool(release, bridge_source)
    patch_subagent_admission(release)
    if os.name == 'nt':
        copy_runtime_file(bridge_source.parent / 'powershell-script.mjs', release / 'powershell-script.mjs')
        patch_powershell_script_transport(release)
    for name in ("compaction-policy.mjs", "context-recovery.mjs", "async-compaction.mjs", "context-tokens.mjs", "tool-visibility.mjs", "session-capabilities.mjs", "bridge.mjs", "session-archive-files.mjs", "session-archive-index.mjs", "tool-spill.mjs", "tool-failures.mjs", "session-archive.mjs", "session-fork.mjs", "desktop-output.mjs", "package-install.mjs", "update-engine.mjs", "pet-catalog.mjs", "provider-policy.mjs", "resources.mjs", "chatbox.mjs", "network-retry.mjs", "pi-commands.mjs", "umeko-control.mjs", "umeko-documents.mjs", "widget-messages.mjs", "tool-permissions.mjs", "background-jobs.mjs", "process-guard.mjs", "subagents.mjs", "batch.mjs", "subagent-admission.mjs", "code-intel.mjs", "subagent-sdk.mjs", "subagent-settings.mjs", "subagent-defaults.mjs", "input-queue.mjs", "recent-images.mjs", "auxiliary-vision.mjs", "rpc-ui.mjs", "umeko-operations.json", "webview-component.mjs", "webview-component.json"):
        copy_runtime_file(bridge_source.parent / name, release / name)
    copy_runtime_file(bridge_source.parent / 'visible-text.mjs', release / 'visible-text.mjs')
    copy_runtime_file(bridge_source.parent / 'user-hooks.mjs', release / 'user-hooks.mjs')
    copy_runtime_file(bridge_source.parent / 'update-cleanup.mjs', release / 'update-cleanup.mjs')
    copy_runtime_file(bridge_source.parent / 'apply-patch.mjs', release / 'apply-patch.mjs')
    for name in ('editable-text.mjs', 'edit-tool.mjs'):
        copy_runtime_file(bridge_source.parent / name, release / name)
    copy_runtime_file(bridge_source.parent / 'computer-use.mjs', release / 'computer-use.mjs')
    copy_runtime_file(bridge_source.parent / 'browser-use.mjs', release / 'browser-use.mjs')
    for ext_name in ('external-pi-bridge.mjs', 'external-pi-extension.mjs'):
        ext_src = bridge_source.parent / ext_name
        if ext_src.is_file():
            copy_runtime_file(ext_src, release / ext_name)
    mcp_pool = bridge_source.parent / 'mcp-connection-pool.mjs'
    if mcp_pool.is_file():
        patch_child_mcp(release)
        copy_runtime_file(mcp_pool, release / mcp_pool.name)
    # Older bridge sources have no sandbox adapter. The runtime self-test below
    # rejects a newer bridge whose import cannot be resolved.
    for name in ('windows-sandbox.mjs', 'windows-sandbox-mcp.mjs'):
        sandbox_adapter = bridge_source.parent / name
        if sandbox_adapter.is_file():
            copy_runtime_file(sandbox_adapter, release / name)
    copy_runtime_file(bridge_source.parent / 'generation.mjs', release / 'generation.mjs')
    if (bridge_source.parent / 'quotemem.mjs').is_file():
        copy_runtime_file(bridge_source.parent / 'quotemem.mjs', release / 'quotemem.mjs')
    if (bridge_source.parent / 'multimodal-tools.mjs').is_file():
        copy_runtime_file(bridge_source.parent / 'multimodal-tools.mjs', release / 'multimodal-tools.mjs')
    for name in ('cowork-tools.mjs', 'cowork-local.mjs', 'quick-ocr.mjs', 'cowork-subagents.mjs', 'study-pdf.mjs', 'pi-web-network.mjs'):
        copy_runtime_file(bridge_source.parent / name, release / name)
    # Updated or previously prepared Pi kernels may predate the Cowork parser.
    modules = release / 'node_modules'
    # Kernels installed before the edit adapter lack its runtime dependencies.
    for dependency in ('diff', 'safer-buffer', 'iconv-lite', 'jschardet'):
        if (modules / dependency / 'package.json').is_file():
            continue
        for source in (bridge_source.parent / 'node_modules',
                       bridge_source.parent / 'releases' / RELEASE_NAME / 'node_modules'):
            if (source / dependency / 'package.json').is_file():
                shutil.copytree(source / dependency, modules / dependency, dirs_exist_ok=True)
                break
    if not (modules / 'parse5/package.json').is_file():
        for source in (bridge_source.parent / 'node_modules',
                       bridge_source.parent / 'releases' / RELEASE_NAME / 'node_modules'):
            if (source / 'parse5/package.json').is_file() and (source / 'entities/package.json').is_file():
                shutil.copytree(source / 'parse5', modules / 'parse5', dirs_exist_ok=True)
                shutil.copytree(source / 'entities', modules / 'parse5/node_modules/entities', dirs_exist_ok=True)
                break
    copy_runtime_file(bridge_source.parent / 'http-retry-boundary.mjs', release / 'http-retry-boundary.mjs')
    copy_runtime_file(bridge_source.parent / 'side-chat.mjs', release / 'side-chat.mjs')
    copy_runtime_file(bridge_source.parent / 'session-files.mjs', release / 'session-files.mjs')
    copy_runtime_file(bridge_source.parent / 'system-prompt.mjs', release / 'system-prompt.mjs')
    copy_runtime_file(bridge_source.parent / 'database-mcp.mjs', release / 'database-mcp.mjs')
    shutil.copytree(bridge_source.parent / 'skills', release / 'skills', dirs_exist_ok=True, copy_function=copy_runtime_file)
    copy_runtime_file(bridge_source.parent / 'skills.mjs', release / 'skills.mjs')
    copy_runtime_file(bridge_source.parent / 'coordinator-skills.mjs', release / 'coordinator-skills.mjs')
    copy_runtime_file(bridge_source.parent / 'markdown-preview.mjs', release / 'markdown-preview.mjs')
    for source in sorted(bridge_source.parent.glob('remote-*')):
        if source.suffix in ('.mjs', '.json'):
            copy_runtime_file(source, release / source.name)
    shutil.copytree(bridge_source.parent/'umeko-docs', release/'umeko-docs', dirs_exist_ok=True, copy_function=copy_runtime_file)
    environment = node_environment(dict(os.environ, PI_OFFLINE="1"))
    environment.pop("NODE_OPTIONS", None)
    environment.pop("NODE_PATH", None)
    from .windows_job import run_managed
    result = run_managed([node_executable(), str(node_release / "bridge.mjs"), "--self-test"],
                         capture_output=True, text=True, encoding="utf-8", timeout=60,
                         env=environment, creationflags=CREATE_NO_WINDOW)
    if result.returncode or '"ok":true' not in result.stdout:
        raise RuntimeError("新版本未通过完整 Pi 兼容性验证；已保留原有内核。" + clip_text(result.stderr, 350, tail=True))
    _write_verification_stamp(node_release, ordinary_path(bridge_source))


def installed_version(release: Path):
    return json.loads((filesystem_path(release) / "manifest.json").read_text(encoding="utf-8"))["version"]
