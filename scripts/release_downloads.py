"""Direct platform downloads shared by README and versioned release notes."""
import base64
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

REPOS = ('umeiko/umeko-desktop', 'umeiko/umeko-desktop-cpp')
PLATFORMS = (
    ('windows-x64', '.zip', 'windows.svg', 'Windows x64 ZIP'),
    ('macos-arm64', '.dmg', 'macos-arm64.svg', 'macOS Apple Silicon DMG'),
    ('macos-x64', '.dmg', 'macos-x64.svg', 'macOS Intel DMG'),
    ('linux-x64', '.tar.gz', 'linux.svg', 'Linux x64 TAR.GZ'),
)


def download_buttons(repo, tag, assets, section='release', language='bilingual', *, platforms=None):
    assert repo in REPOS and re.fullmatch(r'v\d+\.\d+\.\d+(?:-minimal)?', tag)
    assert section in ('standard', 'minimal', 'release')
    assert language in ('en', 'zh', 'bilingual')
    names = [a['name'] if isinstance(a, dict) else a for a in assets]
    selected = {p[0] for p in PLATFORMS} if platforms is None else set(platforms)
    if not selected or not selected <= {p[0] for p in PLATFORMS}:
        raise ValueError('Invalid download platforms')
    prefix = ('UmekoCpp-' + tag if repo.endswith('-cpp') else 'Umeko-' + tag[1:]) + '-'
    links = []
    for platform, suffix, icon, label in PLATFORMS:
        if platform not in selected:
            continue
        candidates = [name for name in names if name.startswith(prefix + platform) and name.endswith(suffix)]
        if len(candidates) != 1:
            raise ValueError(f'Expected exactly one {platform} {suffix} download, found {len(candidates)}')
        buttons = [(candidates[0], icon, label)]
        if platform == 'windows-x64' and repo == 'umeiko/umeko-desktop':
            installer = candidates[0].removesuffix('.zip') + '.msi'
            if installer in names:
                # Keep both formats on the release page, but only the installer in READMEs.
                if section != 'release':
                    buttons.clear()
                buttons.append((installer, 'windows-msi.svg', 'Windows x64 MSI'))
        for name, image_name, title in buttons:
            url = f'https://github.com/{repo}/releases/download/{tag}/{quote(name, safe="")}'
            image = f'https://raw.githubusercontent.com/{repo}/main/docs/downloads/{image_name}'
            links.append(f'[![{title}]({image})]({url})')
    edition_label = {'en': 'Minimal', 'zh': '精简版', 'bilingual': 'Minimal / 精简版'}[language]
    edition = ' · ' + edition_label if tag.endswith('-minimal') else ''
    heading = f'Download {tag}{edition}' if language == 'en' else f'下载 {tag}{edition} · 点击下载' if language == 'zh' else f'Download {tag}{edition} · 点击下载'
    heading_line = '' if repo == 'umeiko/umeko-desktop' and section == 'standard' else f'**{heading}**\n\n'
    return (f'<!-- umeko-downloads:{section}:start -->\n\n{heading_line}'
            + '\n'.join(links) +
            f'\n\n<!-- umeko-downloads:{section}:end -->')


def replace_block(text, block, section):
    pattern = rf'<!-- umeko-downloads:{section}:start -->.*?<!-- umeko-downloads:{section}:end -->'
    if len(re.findall(pattern, text, flags=re.S)) != 1:
        raise ValueError(f'Expected one {section} download block')
    return re.sub(pattern, lambda _: block, text, flags=re.S)


def release_notes(text, repo, tag, assets, *, platforms=None):
    block = download_buttons(repo, tag, assets, platforms=platforms)
    if '<!-- umeko-downloads:release:start -->' in text:
        return replace_block(text, block, 'release')
    heading, separator, rest = text.partition('\n')
    return heading + '\n\n' + block + '\n' + (rest if separator else '')


def refresh_readmes(repo, tag, assets, api, gh, *, platforms=None):
    """Update only marked blocks on main after all release assets are verified."""
    section = 'minimal' if tag.endswith('-minimal') else 'standard'
    paths = ('README.md',) if repo.endswith('-cpp') else ('README.md', 'README.zh-CN.md')
    for path in paths:
        language = 'bilingual' if repo.endswith('-cpp') else 'zh' if path.endswith('.zh-CN.md') else 'en'
        block = download_buttons(repo, tag, assets, section, language=language, platforms=platforms)
        for attempt in range(3):
            current = api('contents/' + path + '?ref=main')
            text = base64.b64decode(current['content']).decode('utf-8')
            updated = replace_block(text, block, section)
            if updated == text:
                break
            payload = Path('.release/readme-downloads.json')
            payload.parent.mkdir(parents=True, exist_ok=True)
            payload.write_text(json.dumps({
                'message': f'docs: refresh {tag} download buttons [skip ci]',
                'branch': 'main', 'sha': current['sha'],
                'content': base64.b64encode(updated.encode('utf-8')).decode('ascii'),
            }), encoding='utf-8')
            try:
                gh('api', '--method', 'PUT', f'repos/{repo}/contents/{path}', '--input', payload)
                print('Updated direct downloads:', path, tag, flush=True)
                break
            except subprocess.CalledProcessError:
                # Read the new content again rather than overwrite concurrent edits.
                if attempt == 2 or api('contents/' + path + '?ref=main')['sha'] == current['sha']:
                    raise
