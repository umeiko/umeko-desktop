"""Shared document workspace actions and the reusable local PDF translator."""
from pathlib import Path
import json
import sys

from .platform_support import shared_app_directory


DOCUMENT_FORMATS = {'word': '.docx', 'excel': '.xlsx', 'powerpoint': '.pptx', 'html': '.html'}
DOCUMENT_ROLES = {'office': tuple(DOCUMENT_FORMATS), 'papers': ('translate',)}
WORKSPACE_ROLES = {'study', *DOCUMENT_ROLES}
TRANSLATOR_NAME = 'haidass-pdf-translate'
FRONTEND_SLIDES_SKILL = 'frontend-slides'
OFFICE_SKILL = 'office-artifacts'
DOCUMENT_SKILLS = {'office': (OFFICE_SKILL, FRONTEND_SLIDES_SKILL), 'papers': (TRANSLATOR_NAME,)}
TRANSLATOR_VERSION = '0.1.1'
TRANSLATOR_RELEASE = f'https://github.com/Haidass/Haidass_rs/releases/tag/pdf-translate-v{TRANSLATOR_VERSION}'
TRANSLATOR_ASSETS = TRANSLATOR_RELEASE.replace('/tag/', '/download/') + '/'
TRANSLATOR_MODEL = 'doclayout_yolo_docstructbench_imgsz1024.onnx'
TRANSLATOR_MODEL_SHA256 = 'fece9af02f618b603ff7921ccec6861d13e7e1f9830e091dfb7e8ad9311e5b21'
TRANSLATOR_PACKAGES = {
    'Windows x64': f'{TRANSLATOR_NAME}-v{TRANSLATOR_VERSION}-x86_64-pc-windows-msvc.zip',
    'macOS Apple Silicon': f'{TRANSLATOR_NAME}-v{TRANSLATOR_VERSION}-aarch64-apple-darwin.tar.gz',
    'macOS Intel': f'{TRANSLATOR_NAME}-v{TRANSLATOR_VERSION}-x86_64-apple-darwin.tar.gz',
    'Linux x64': f'{TRANSLATOR_NAME}-v{TRANSLATOR_VERSION}-x86_64-unknown-linux-gnu.tar.gz',
}

FRONTEND_SLIDES_GUIDANCE = (
    'The frontend-slides Skill, style presets, and templates ship with Umeko. Use these bundled resources. '
    'Use the presentation tools already available in this session and keep the HTML, fonts, and media local. '
    'Deliver the finished files even if the embedded preview is unavailable. The user can open index.html in their browser.'
)


def translation_paths(root=None):
    root = root if root is not None else shared_app_directory() / 'pdf-translate' / f'v{TRANSLATOR_VERSION}'
    return {
        'root': root,
        'engine': root / (TRANSLATOR_NAME + ('.exe' if sys.platform == 'win32' else '')),
        'model': root / TRANSLATOR_MODEL,
        'skill': root / 'skills' / TRANSLATOR_NAME / 'SKILL.md',
    }


def translation_ready(paths):
    try:
        return all(path.is_file() and not path.is_symlink() and path.stat().st_size > 0
                   and path.resolve() == path for key, path in paths.items() if key != 'root')
    except (OSError, RuntimeError):
        return False


def translation_setup_prompt(paths):
    packages = '\n'.join(f'   - {name}：{TRANSLATOR_ASSETS}{archive}' for name, archive in TRANSLATOR_PACKAGES.items())
    previous_model = paths['root'].with_name('v0.1.0') / TRANSLATOR_MODEL
    return f"""请按论文翻译 Coworker 的共享安装流程部署 HAIDASS PDF Translate {TRANSLATOR_VERSION}。使用官方发布的引擎、版面模型和原始 Skill，全部放在下列版本目录，由 Umeko 为论文翻译角色加载。

1. 检查本机操作系统和 CPU 架构。所有论文翻译实例共用下列路径。若文件齐备、引擎 --version 显示 {TRANSLATOR_VERSION} 且 --help 可用，直接复用。
   - 安装目录：{paths['root']}
   - 引擎路径：{paths['engine']}
   - 版面模型：{paths['model']}
   - Skill 文件：{paths['skill']}
2. 从官方 Release {TRANSLATOR_RELEASE} 下载本机平台的引擎和 Skill ZIP，以及引擎、版面模型、Skill 各自的 .sha256 文件。先逐项校验，再解压。
{packages}
   - 版面模型：{TRANSLATOR_ASSETS}{TRANSLATOR_MODEL}
   - 版面模型 SHA-256：{TRANSLATOR_MODEL_SHA256}
   - 如果已有上一版模型 {previous_model}，校验它与新版 .sha256 文件和上述固定哈希一致后复制到新版本目录。没有匹配文件时下载新版 Release 中的版面模型并校验。
   - Skill：{TRANSLATOR_ASSETS}haidass-pdf-translate-skill.zip
3. 在安装目录旁新建临时目录准备文件。引擎与模型放在同一目录，保持引擎与随包依赖的相对位置。macOS 和 Linux 上给引擎设置执行权限。将 Skill 完整解压到 skills/haidass-pdf-translate/。
4. 运行引擎 --version 和 --help，确认版本为 {TRANSLATOR_VERSION} 且可用后再原子发布准备好的目录。若另一个实例已完成新版安装，复用那份安装。在 Skill 旁的 INSTALLATION.md 记录版本、引擎和模型的绝对路径，只清理临时下载文件。
5. 汇报安装路径。若本轮已经有论文 PDF，使用 read 直接读取上述 SKILL.md，按其步骤继续翻译同一份 PDF。
"""


def translation_guidance(paths):
    files = json.dumps({key: str(value) for key, value in paths.items() if key != 'root'}, ensure_ascii=False)
    return (
        f'For a PDF translation request, first use read on the HAIDASS PDF Translate {TRANSLATOR_VERSION} SKILL.md at the shared skill path. '
        'Use the shared engine, model and Skill paths below for the Skill setup step. Use local extract to produce JSON with the {vN} '
        'formula placeholders intact. Translate the extracted paragraphs with the current model in three passes '
        '(faithful draft, review for terminology and placeholders, polished academic translation). '
        'Use local render to produce both -zh-mono.pdf and -zh-dual.pdf in the output directory. '
        'Check formula and symbol glyphs in the rendered pages. If needed, use the Skill’s --fallback-font option with locally available math fonts. '
        'For papers with the same basename, use separate output subdirectories. '
        'Keep the source PDF intact. Use the configured local or internal model for academic translation. '
        f'Shared files: {files}.'
    )


def document_task_prompt(kind, details, paths, skills=()):
    if kind == 'translate':
        files = details['references']
        instruction = translation_guidance(paths) if files else ''
        if not translation_ready(paths):
            instruction = translation_setup_prompt(paths) + '\n' + instruction
    elif kind == 'html':
        instruction = (
            'Create an HTML presentation that opens in Umeko’s embedded browser. '
            'Save a complete UTF-8 HTML file with locally available styles and assets. '
            'Check the layout and navigation before delivering the file.'
        )
        if FRONTEND_SLIDES_SKILL in skills:
            instruction = (
                f'{FRONTEND_SLIDES_GUIDANCE} '
                'Generate a complete presentation with its own navigation in the requested index.html. '
                'Keep dependent CSS, JavaScript, and media alongside the entry point and link them relatively. '
                'Umeko publishes the presentation directory as one artifact. '
            ) + instruction
    elif kind == 'note':
        instruction = 'Create a Markdown reference from the supplied instructions and files.'
    elif OFFICE_SKILL in skills:
        instruction = (
            'First read the enabled Microsoft Office Skill and its reference for the requested format. '
            f'Generate a valid {DOCUMENT_FORMATS[kind]} with the skill and validate the finished document.'
        )
    else:
        instruction = f'Generate and validate a valid {DOCUMENT_FORMATS[kind]} using available tools.'
    if kind != 'translate' or details['references']:
        instruction += '\nDeliver the finished files with submit_to_chatbox using their actual paths.'
    return instruction + '\n\nTask details: ' + json.dumps(details, ensure_ascii=False)
