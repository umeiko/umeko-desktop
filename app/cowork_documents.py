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
TRANSLATOR_MODEL = 'doclayout_yolo_docstructbench_imgsz1024.onnx'


FRONTEND_SLIDES_GUIDANCE = (
    'The frontend-slides Skill, style presets, and templates ship with Umeko. Use these bundled resources. '
    'Use the presentation tools already available in this session and keep the HTML, fonts, and media local. '
    'Deliver the finished files even if the embedded preview is unavailable. The user can open index.html in their browser.'
)


def translation_paths(root=None, *, assets=None):
    if assets is not None:
        paths = {
            'engine': assets.paths('pdf-translate-engine').get('engine'),
            'model': assets.paths('pdf-translate-layout').get('model'),
            'skill': assets.paths('pdf-translate-skill').get('skill'),
        }
        if all(paths.values()):
            return {key: Path(value) for key, value in paths.items()}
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


def translation_setup_prompt():
    return (
        'Use umeko_desktop with operation localCapabilities.download and arguments {"id":"pdf-translate"}. '
        'Wait for the returned job with jobs.get, then use localCapabilities.get with the same id to get '
        'the verified engine, model and Skill paths. Read the returned SKILL.md and follow steps 1–3 using '
        'those paths. The desktop asset manager handles the entire Step 0 for Umeko. '
        'If a PDF is already attached, continue translating it in this turn once the assets are ready.'
    )


def translation_guidance(paths):
    files = json.dumps({key: str(value) for key, value in paths.items() if key != 'root'}, ensure_ascii=False)
    return (
        f'For a PDF translation request, first use read on the HAIDASS PDF Translate {TRANSLATOR_VERSION} SKILL.md at the shared skill path and follow steps 1–3. '
        'The shared engine and model below are already prepared. Use local extract to produce JSON with the {vN} '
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
        instruction = (translation_guidance(paths) if files else '') if translation_ready(paths) else translation_setup_prompt()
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
