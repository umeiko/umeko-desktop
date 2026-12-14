"""Assemble the model's slide fragments into a portable presentation."""

import json
import re
import shutil
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

PROJECT_SUFFIX = '.umeko-slides'
PROJECT_TYPES = {PROJECT_SUFFIX: ('slides', 'index.html'),
                 '.umeko-research': ('research', 'index.html'),
                 '.umeko-video': ('video', 'render.mp4')}
PAGE_LIMIT = 96 * 1024


def project_directory(entry):
    project = PROJECT_TYPES.get(entry.parent.suffix)
    if project and entry.name == project[1]:
        return entry.parent
    return None


def read_part(path, limit):
    if path.resolve() != path or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f'Missing or invalid presentation file: {path.name}')
    return path.read_text(encoding='utf-8-sig')


class SlideFragment(HTMLParser):
    def __init__(self, draft):
        super().__init__()
        self.draft = draft

    def handle_starttag(self, tag, attrs):
        if tag in {'html', 'head', 'body', 'base', 'script', 'iframe', 'object', 'embed', 'style', 'link', 'meta'}:
            raise ValueError('Slide pages must be HTML fragments')
        for key, value in attrs:
            if key.startswith('on') or key in {'srcset', 'formaction'}:
                raise ValueError('Slide pages use the presentation player for interaction')
            if key in {'href', 'src', 'poster', 'xlink:href'} and value and not value.startswith('#'):
                url = urlsplit(value)
                name = Path(unquote(url.path))
                if url.scheme in {'http', 'https'} and key == 'href' and tag == 'a':
                    continue
                if url.scheme or url.netloc or name.is_absolute() or '..' in name.parts or name.parts[:1] != ('assets',):
                    raise ValueError('Slide media must use a relative assets/ path')
                target = self.draft / name
                if target.resolve() != target or not target.is_file():
                    raise ValueError(f'Missing slide asset: {name.name}')


def build_presentation(draft, destination, resources, pages, language):
    if (draft.resolve() != draft or destination.parent.resolve() != destination.parent or destination.exists()):
        raise ValueError('The presentation directory is unavailable')
    info = json.loads(read_part(draft / 'deck.json', 4096))
    title = info.get('title') if isinstance(info, dict) else None
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 140:
        raise ValueError('The presentation needs a title')
    title = title.strip()
    lang = language if language != 'auto' else info.get('lang', 'en')
    if not isinstance(lang, str) or not re.fullmatch(r'[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*', lang):
        lang = 'en'
    read_part(draft / 'theme.css', PAGE_LIMIT)
    sections = []
    for page in range(1, pages + 1):
        fragment = read_part(draft / 'slides' / f'{page:02}.html', PAGE_LIMIT).strip()
        if not fragment.startswith('<') or not re.search(r'<(?:h[1-6]|figure|img|svg)\b', fragment, re.I):
            raise ValueError(f'Page {page} needs a heading or a visual')
        parser = SlideFragment(draft)
        parser.feed(fragment)
        parser.close()
        sections.append(f'<section class="slide" id="slide-{page}" aria-label="{page} / {pages}">{fragment}</section>')
    for name in ('player.css', 'player.js'):
        source = resources / name
        with (draft / name).open('xb') as target, source.open('rb') as stream:
            shutil.copyfileobj(stream, target)
    labels = {'zh': ('上一页', '下一页', '全屏'), 'ja': ('前へ', '次へ', '全画面')}
    previous, following, fullscreen = labels.get(lang.split('-')[0], ('Previous', 'Next', 'Fullscreen'))
    document = (resources / 'player.html').read_text(encoding='utf-8')
    document = document.format(lang=escape(lang), title=escape(title), slides='\n'.join(sections),
                               pages=pages, previous=previous, following=following, fullscreen=fullscreen)
    with (draft / 'index.html').open('x', encoding='utf-8') as entry:
        entry.write(document)
    draft.rename(destination)
    return {'title': title}
