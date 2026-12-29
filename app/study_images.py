"""Workspace-scoped raster study assets and their provenance."""

from collections import OrderedDict
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from PySide6.QtCore import QBuffer, QIODevice, QObject, Property, QSize, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QImageReader

from .windows_job import run_managed


CACHE = '.study-images'
INBOX = '.study-image-inbox'
IMAGE_EXTENSIONS = {'.avif', '.bmp', '.gif', '.jpeg', '.jpg', '.png', '.tif', '.tiff', '.webp'}
DOCUMENT_EXTENSIONS = {'.html', '.htm', '.md'}
SOURCE_EXTENSIONS = IMAGE_EXTENSIONS | DOCUMENT_EXTENSIONS | {'.pdf'}
IMAGE_FORMATS = {b'avif', b'bmp', b'gif', b'jpeg', b'png', b'tiff', b'webp'}
MAX_ASSETS = 180
MAX_INDEX_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
MAX_SOURCE_BYTES = 160 * 1024 * 1024
MAX_CACHE_BYTES = 180 * 1024 * 1024
MAX_SOURCE_FILES = 2000
MAX_ORIGINS = 10
ID = re.compile(r'[0-9a-f]{64}\Z')


def _local_dir(parent, name):
    directory = parent / name
    directory.mkdir(exist_ok=True)
    if directory.resolve(strict=True) != directory or not directory.is_dir():
        raise ValueError('Invalid image library directory')
    return directory


def _local_file(path, root):
    return path.is_relative_to(root) and path.resolve(strict=True) == path and path.is_file()


def _string(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _labels(values):
    tags = values.get('tags', [])
    if isinstance(tags, str):
        tags = re.split(r'[,，]', tags)
    return {'caption': _string(values.get('caption'), 500),
            'label': _string(values.get('label'), 100),
            'tags': list(dict.fromkeys(tag for value in tags[:24]
                                       if (tag := _string(value, 36)))) if isinstance(tags, list) else []}


class _ImageTags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = []

    def handle_starttag(self, tag, attrs):
        if tag == 'img' and len(self.images) < 128:
            attributes = dict(attrs)
            self.images.append((attributes.get('src') or '', attributes.get('alt') or ''))


def _embedded_images(document, workspace):
    text = document.read_text(encoding='utf-8', errors='replace')
    if document.suffix.lower() == '.md':
        links = re.findall(r'!\[([^\]\n]*)\]\(<?([^\s)>]+)>?(?:\s+"[^"]*")?\)', text)[:128]
        candidates = [(href, alt) for alt, href in links]
    else:
        parser = _ImageTags()
        parser.feed(text)
        candidates = parser.images
    for href, caption in candidates:
        try:
            url = urlsplit(href)
            if url.scheme or url.netloc or not url.path:
                continue
            path = Path(os.path.abspath(document.parent / unquote(url.path)))
            if path.suffix.lower() not in IMAGE_EXTENSIONS or not _local_file(path, workspace):
                continue
            yield path, _string(caption, 500)
        except (OSError, ValueError, RuntimeError):
            continue


def _read_index(workspace):
    path = workspace / CACHE / 'index.json'
    try:
        if not _local_file(path, workspace) or path.stat().st_size > MAX_INDEX_BYTES:
            return {}, set()
        data = json.loads(path.read_text(encoding='utf-8'))
        images = {}
        for row in data['images'][:MAX_ASSETS]:
            identifier = row.get('id')
            if isinstance(identifier, str) and ID.fullmatch(identifier):
                sources = row.get('sources', [])
                images[identifier] = {**row, **_labels(row), 'name': _string(row.get('name'), 180),
                                      'bytes': max(0, min(MAX_CACHE_BYTES, row.get('bytes', 0)))
                                      if type(row.get('bytes')) is int else 0,
                                      'sources': [_string(value, 380) for value in sources[:MAX_ORIGINS]
                                                  if isinstance(value, str)] if isinstance(sources, list) else []}
        return images, {identifier for identifier in data.get('removed', [])[:2000]
                        if isinstance(identifier, str) and ID.fullmatch(identifier)}
    except (OSError, ValueError, RuntimeError, AttributeError, KeyError, TypeError):
        return {}, set()


def _save_index(workspace, rows, removed):
    cache = _local_dir(workspace, CACHE)
    temp = cache / (uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as file:
            json.dump({'images': list(rows.values()), 'removed': sorted(removed)}, file, ensure_ascii=False)
        temp.replace(cache / 'index.json')
    finally:
        temp.unlink(missing_ok=True)


def _scaled(size, limit):
    return size.scaled(QSize(limit, limit), Qt.KeepAspectRatio) if max(size.width(), size.height()) > limit else size


def _image_file(cache, identifier, thumbnail=False, extension='png'):
    return cache / (identifier + ('.thumb.png' if thumbnail else '.' + extension))


def _write_image(image, destination):
    temp = destination.parent / (uuid4().hex + '.tmp')
    try:
        if not image.save(str(temp), 'PNG'):
            return False
        temp.replace(destination)
        return True
    finally:
        temp.unlink(missing_ok=True)


def _write_original(data, destination):
    temp = destination.parent / (uuid4().hex + '.tmp')
    try:
        with temp.open('xb') as file:
            file.write(data)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def _extension(row):
    return 'jpg' if row.get('extension') == 'jpg' else 'png'


def _cache_image(path, cache, known, removed, space):
    with path.open('rb') as file:
        data = file.read(MAX_IMAGE_BYTES + 1)
    if not data or len(data) > MAX_IMAGE_BYTES:
        return None
    identifier = sha256(data).hexdigest()
    if identifier in removed:
        return None
    thumb = _image_file(cache, identifier, True)
    if identifier in known:
        full = _image_file(cache, identifier, extension=_extension(known[identifier]))
        if full.exists() and thumb.exists() and _local_file(full, cache) and _local_file(thumb, cache):
            return known[identifier]
    elif len(known) >= MAX_ASSETS or len(data) > space:
        return None
    device = QBuffer()
    device.setData(data)
    device.open(QIODevice.ReadOnly)
    reader = QImageReader(device)
    reader.setAutoTransform(True)
    size = reader.size()
    image_format = bytes(reader.format())
    if not size.isValid() or size.width() * size.height() > 18_000_000 or image_format not in IMAGE_FORMATS:
        return None
    reader.setScaledSize(_scaled(size, 1600))
    image = reader.read()
    if image.isNull():
        return None
    extension = 'jpg' if image_format == b'jpeg' else 'png'
    full = _image_file(cache, identifier, extension=extension)
    if image_format in (b'png', b'jpeg'):
        _write_original(data, full)
    elif not _write_image(image, full):
        return None
    preview = image.scaled(_scaled(image.size(), 300), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if not _write_image(preview, thumb):
        full.unlink(missing_ok=True)
        return None
    total = full.stat().st_size + thumb.stat().st_size
    if total > space and identifier not in known:
        full.unlink(missing_ok=True)
        thumb.unlink(missing_ok=True)
        return None
    return {'id': identifier, 'name': path.name[:180], 'width': size.width(), 'height': size.height(),
            'extension': extension, 'bytes': total, 'sources': []}


def _track(rows, cached, origin, caption, label='', tags=None):
    identifier = cached['id']
    row = rows.setdefault(identifier, dict(cached))
    if origin not in row['sources'] and len(row['sources']) < MAX_ORIGINS:
        row['sources'] = [*row['sources'], origin]
    if caption and not row.get('caption'):
        row['caption'] = caption
    if label and not row.get('label'):
        row['label'] = label
    if tags and not row.get('tags'):
        row['tags'] = tags


def _scan_directory(directory):
    try:
        # os.walk(followlinks=False) can still descend into Windows junctions.
        return not directory.is_symlink() and directory.resolve(strict=True) == directory
    except (OSError, ValueError, RuntimeError):
        return False


def _files(workspace):
    """Yield validated sources and one None per ordinary non-source file for the scan limit."""
    for name in ('reference', 'output'):
        root = workspace / name
        if not _scan_directory(root):
            continue
        for current, directories, names in os.walk(root, followlinks=False):
            current = Path(current)
            directories[:] = [name for name in sorted(directories)
                              if not name.startswith('.') and _scan_directory(current / name)]
            for name in sorted(names):
                if not name.startswith('.'):
                    path = current / name
                    try:
                        if path.suffix.lower() not in SOURCE_EXTENSIONS:
                            info = path.lstat()
                            if (stat.S_ISREG(info.st_mode)
                                    and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                                yield None
                                continue
                        if _local_file(path, workspace):
                            yield path
                    except (OSError, ValueError, RuntimeError):
                        pass


def _pdf_fingerprints(cache):
    path = cache / 'pdf-fingerprints.json'
    try:
        if _local_file(path, cache) and path.stat().st_size <= MAX_INDEX_BYTES:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RuntimeError):
        pass
    return {}


def _scan_pdf(command, cache, path, source, register, timeout):
    with TemporaryDirectory(prefix='pdf-', dir=cache) as temporary:
        directory = Path(temporary)
        result = run_managed([*command, 'figures', str(path), temporary, '1', '100'],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        manifest = directory / 'result.json'
        if result.returncode or not manifest.is_file() or manifest.stat().st_size > 64 * 1024:
            return False
        data = json.loads(manifest.read_text(encoding='utf-8'))
        if 'figures' not in data:
            return False
        for row in data['figures']:
            filename = row['filename']
            if Path(filename).name != filename or '..' in filename:
                continue
            register(directory / filename, f'{source} · p. {row["page"]}', f'{row["title"]} · p. {row["page"]}')
        return True


def _scan(workspace, known, removed, incoming, pdf_command):
    cache = _local_dir(workspace, CACHE)
    found = {}
    remaining = MAX_SOURCE_BYTES
    space = MAX_CACHE_BYTES - sum(row.get('bytes', 0) for row in known.values())
    processed = {}
    input_snapshot = {}
    previous_pdfs = _pdf_fingerprints(cache)
    pdfs = {}
    pdf_deadline = monotonic() + 22

    def register(path, source, caption='', label='', tags=None):
        nonlocal remaining, space
        if path not in processed:
            if not _local_file(path, workspace):
                return
            size = path.stat().st_size
            if size > min(MAX_IMAGE_BYTES, remaining):
                return
            remaining -= size
            row = _cache_image(path, cache, input_snapshot, removed, space)
            processed[path] = row
            if row:
                if row['id'] not in input_snapshot:
                    space -= row['bytes']
                input_snapshot[row['id']] = row
        if (row := processed[path]) is not None:
            _track(found, row, source, caption, label, tags)

    input_snapshot.update(known)
    for path, metadata in incoming.items():
        try:
            register(path, metadata.get('source') or path.name, metadata['caption'], metadata['label'], metadata['tags'])
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            try:
                if _local_file(path, workspace / INBOX):
                    path.unlink(missing_ok=True)
            except (OSError, ValueError, RuntimeError):
                pass
    for index, path in enumerate(_files(workspace)):
        if index >= MAX_SOURCE_FILES or remaining <= 0:
            break
        if path is None:
            continue
        try:
            extension = path.suffix.lower()
            source = path.relative_to(workspace).as_posix()[:380]
            if extension in IMAGE_EXTENSIONS:
                register(path, source)
            elif extension in DOCUMENT_EXTENSIONS and path.stat().st_size <= MAX_DOCUMENT_BYTES:
                for image, caption in _embedded_images(path, workspace):
                    register(image, source, caption)
            elif extension == '.pdf' and pdf_command and len(input_snapshot) < MAX_ASSETS:
                stat = path.stat()
                fingerprint = [stat.st_size, stat.st_mtime_ns]
                seconds = min(5, pdf_deadline - monotonic())
                if previous_pdfs.get(source) == fingerprint or (seconds > 0 and _scan_pdf(
                        pdf_command, cache, path, source, register, seconds)):
                    pdfs[source] = fingerprint
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            continue
    return found, pdfs if pdfs != previous_pdfs else None


class StudyImages(QObject):
    changed = Signal()

    def __init__(self, study):
        super().__init__(study)
        self.study = study
        self.controller = study.b
        self._cache = OrderedDict()
        self._jobs = {}
        self._workspaces = set()
        self._again = set()
        self._inbox = {}
        study.changed.connect(self.changed)
        self.controller.jobDone.connect(self._finished)

    def _workspace(self):
        return Path(value) if (value := self.study.workspacePath) else None

    def _state(self, workspace):
        if workspace not in self._cache:
            self._cache[workspace] = _read_index(workspace)
        self._cache.move_to_end(workspace)
        if len(self._cache) > 8:
            self._cache.popitem(last=False)
        return self._cache[workspace]

    def refresh(self, workspace):
        if self.controller._closing:
            return
        if workspace in self._workspaces:
            self._again.add(workspace)
            return
        rows, removed = self._state(workspace)
        incoming = self._inbox.pop(workspace, {})
        name = 'study-images:' + uuid4().hex
        self._jobs[name] = workspace
        self._workspaces.add(workspace)
        self.changed.emit()
        pdf_command = self.study.pdf_worker_command()
        self.controller._job(name, lambda: _scan(workspace, dict(rows), set(removed), incoming, pdf_command))

    def _commit(self, workspace, rows, removed):
        _save_index(workspace, rows, removed)
        self._cache[workspace] = rows, removed
        self.changed.emit()

    @Slot(str, object)
    def _finished(self, name, result):
        workspace = self._jobs.pop(name, None)
        if workspace is None:
            return
        self._workspaces.discard(workspace)
        if self.controller._closing:
            return
        if result['ok']:
            rows, removed = self._state(workspace)
            updated = dict(rows)
            discovered_rows, pdfs = result['value']
            for identifier, discovered in discovered_rows.items():
                if identifier in removed:
                    self._remove_cache_file(workspace, identifier)
                    continue
                if identifier not in updated and len(updated) >= MAX_ASSETS:
                    continue
                previous = updated.get(identifier) or {}
                merged = {**discovered, **previous}
                if not previous.get('labelled'):
                    for key in ('caption', 'label', 'tags'):
                        if not merged.get(key) and discovered.get(key):
                            merged[key] = discovered[key]
                merged['sources'] = list(dict.fromkeys([*previous.get('sources', []), *discovered['sources']]))[:MAX_ORIGINS]
                updated[identifier] = merged
            try:
                if updated != rows:
                    self._commit(workspace, updated, removed)
                if pdfs is not None:
                    cache = _local_dir(workspace, CACHE)
                    _write_original(json.dumps(pdfs, ensure_ascii=False).encode('utf-8'),
                                    cache / 'pdf-fingerprints.json')
            except (OSError, ValueError, RuntimeError):
                self.study._notify('图片素材库保存失败', 'Could not save the image library')
        self.changed.emit()
        if workspace in self._again:
            self._again.discard(workspace)
            self.refresh(workspace)

    def _row(self, workspace, row):
        cache = workspace / CACHE
        full = _image_file(cache, row['id'], extension=_extension(row))
        thumb = _image_file(cache, row['id'], True)
        return {**row, 'caption': row.get('caption', ''), 'label': row.get('label', ''), 'tags': row.get('tags', []),
                'path': str(full), 'thumbnail': QUrl.fromLocalFile(str(thumb)).toString()}

    def _search(self, workspace, query='', limit=MAX_ASSETS):
        rows, _ = self._state(workspace)
        tokens = query.casefold().split()
        matches = []
        for row in reversed(rows.values()):
            haystack = ' '.join([row.get('name', ''), row.get('caption', ''), row.get('label', ''),
                                 *row.get('tags', []), *row.get('sources', [])]).casefold()
            if all(token in haystack for token in tokens):
                matches.append(self._row(workspace, row))
                if len(matches) == limit:
                    break
        return matches

    @Property('QVariantList', notify=changed)
    def images(self):
        return self._search(workspace) if (workspace := self._workspace()) else []

    @Property(bool, notify=changed)
    def busy(self):
        return self._workspace() in self._workspaces

    @Property(str, notify=changed)
    def scope(self):
        return self.study.workspacePath

    def _label(self, workspace, identifier, values):
        rows, removed = self._state(workspace)
        if identifier not in rows:
            raise ValueError('Image not found in the current workspace')
        row = {**rows[identifier], **_labels({**rows[identifier], **values}), 'labelled': True}
        self._commit(workspace, {**rows, identifier: row}, removed)
        return self._row(workspace, row)

    @Slot(str, str, str, str, result=bool)
    def labelImage(self, identifier, caption, label, tags):
        try:
            if (workspace := self._workspace()) is not None:
                self._label(workspace, identifier, {'caption': caption, 'label': label, 'tags': tags})
                return True
        except (OSError, ValueError, RuntimeError):
            self.study._notify('图片标签保存失败', 'Could not save the image label')
        return False

    @Slot(str, result=bool)
    def removeImage(self, identifier):
        if (workspace := self._workspace()) is None:
            return False
        rows, removed = self._state(workspace)
        if identifier not in rows or len(removed) >= 2000:
            return False
        try:
            self._commit(workspace, {key: row for key, row in rows.items() if key != identifier}, removed | {identifier})
        except (OSError, ValueError, RuntimeError):
            self.study._notify('图片移除失败', 'Could not remove the image')
            return False
        self._remove_cache_file(workspace, identifier)
        return True

    @staticmethod
    def _remove_cache_file(workspace, identifier):
        try:
            cache = _local_dir(workspace, CACHE)
            _image_file(cache, identifier).unlink(missing_ok=True)
            _image_file(cache, identifier, extension='jpg').unlink(missing_ok=True)
            _image_file(cache, identifier, True).unlink(missing_ok=True)
        except (OSError, ValueError, RuntimeError):
            pass

    def agent(self, workspace, body):
        action = body.get('action')
        if action == 'search':
            limit = body.get('limit', 12)
            if type(limit) is not int or not 1 <= limit <= 24:
                raise ValueError('Image search limit must be between 1 and 24')
            return {'images': self._search(workspace, _string(body.get('query'), 180), limit),
                    'indexing': workspace in self._workspaces}
        if action == 'label':
            return {'image': self._label(workspace, _string(body.get('id'), 64), body)}
        if action == 'import':
            path = Path(_string(body.get('path'), 1500))
            if not path.is_absolute() or not _local_file(path, workspace / INBOX):
                raise ValueError('Image import must use a file in the current workspace inbox')
            inbox = self._inbox.setdefault(workspace, {})
            if len(inbox) >= 24:
                raise ValueError('Too many images are already queued')
            inbox[path] = {**_labels(body), 'source': _string(body.get('source'), 380)}
            self.refresh(workspace)
            return {'queued': True}
        raise ValueError('Unknown image library action')
