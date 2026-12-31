"""App-local icon packs. Only decoded images are installed, never ZIP paths."""
import logging
import re
import tempfile
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from PySide6.QtCore import QObject, Property, QThreadPool, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QImage, QPainter
from shiboken6 import isValid


ALIASES = {
    'search-assistant': 'umeko-mode', 'settings-video': 'study-video',
    'tool-desktop': 'umeko-mode', 'tool-resources': 'cowork-knowledge',
    'tool-ocr': 'cowork-ocr', 'tool-slide-check': 'study-html',
    'file-word': 'study-word', 'file-spreadsheet': 'study-excel',
    'file-presentation': 'study-powerpoint', 'file-video': 'study-video',
}


def sources(folder, suffix):
    result = {p.stem: QUrl.fromLocalFile(str(p)).toString() for p in folder.glob('*.' + suffix)}
    for key, original in ALIASES.items():
        if original in result:
            result.setdefault(key, result[original])
    return result


def _discard(folder):
    """Only discard app-generated rasters from a superseded import."""
    if folder.is_symlink() or (hasattr(folder, 'is_junction') and folder.is_junction()):
        return
    try:
        for path in folder.glob('*.png'):
            path.unlink()
        folder.rmdir()
    except OSError:
        logging.getLogger(__name__).debug('Could not clean up previous icons', exc_info=True)


def _render(data, extension):
    # Rasterize once on the worker. Only static, self-contained SVG shapes are allowed.
    if extension == '.svg':
        from PySide6.QtSvg import QSvgRenderer

        text = data.decode('utf-8-sig')
        if re.search(r'<!\s*(?:DOCTYPE|ENTITY)', text, re.I):
            raise ValueError
        document = ElementTree.fromstring(text)
        for element in document.iter():
            tag = element.tag.rsplit('}', 1)[-1]
            if tag not in ('svg', 'g', 'defs', 'title', 'desc', 'path', 'rect', 'circle', 'ellipse',
                           'line', 'polyline', 'polygon', 'linearGradient', 'radialGradient', 'stop',
                           'clipPath', 'mask'):
                raise ValueError
            if any(key.endswith('href') for key in element.attrib):
                raise ValueError
        renderer = QSvgRenderer(data)
        if not renderer.isValid():
            raise ValueError
        renderer.setAspectRatioMode(Qt.KeepAspectRatio)
        image = QImage(160, 160, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        with QPainter(image) as painter:
            renderer.render(painter)
        return image
    if not data.startswith(b'\x89PNG\r\n\x1a\n') or max(int.from_bytes(data[i:i+4], 'big') for i in (16, 20)) > 2048:
        raise ValueError
    image = QImage.fromData(data, 'PNG')
    if image.isNull():
        raise ValueError
    return image.scaled(160, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def install_pack(archive, directory, icons):
    allowed = {p.stem for folder in (icons, icons / 'full') for p in folder.glob('*.svg')}
    allowed.update(ALIASES)
    if archive.stat().st_size > 16 * 1024**2:
        raise ValueError
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / uuid.uuid4().hex
    with tempfile.TemporaryDirectory(dir=directory) as stage, zipfile.ZipFile(archive) as pack:
        entries = pack.infolist()
        if len(entries) > 512 or sum(i.file_size for i in entries) > 32 * 1024**2:
            raise ValueError
        seen = set()
        for entry in entries:
            parts = entry.filename.split('/')
            if any(part in ('.', '..', '') for part in parts[:-1]) or '\\' in entry.filename:
                raise ValueError
            if entry.is_dir() or '__MACOSX' in parts:
                continue
            file = Path(parts[-1])
            ext = file.suffix.lower()
            if ext not in ('.svg', '.png') or file.stem not in allowed:
                continue
            if file.stem in seen or entry.file_size > 1024**2:
                raise ValueError
            seen.add(file.stem)
            image = _render(pack.read(entry), ext)
            if not image.save(str(Path(stage) / (file.stem + '.png'))):
                raise OSError('Failed to save icon')
        if not seen:
            raise ValueError
        Path(stage).rename(target)
    return {'id': target.name, 'name': archive.stem[:80]}, sources(target, 'png')


class IconPacks(QObject):
    changed = Signal()
    busyChanged = Signal()
    _finished = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self._controller = controller
        self._icons = controller.root / 'app' / 'icons'
        self._directory = controller.store.directory / 'icon-packs'
        self._busy = False
        self._custom = {}
        self._installed = None
        self._name = ''
        self._finished.connect(self._apply)
        ui = controller.store.data['ui']
        pack = ui.get('iconPack')
        if isinstance(pack, dict) and isinstance(pack.get('id'), str) and re.fullmatch('[0-9a-f]{32}', pack['id']):
            self._custom = sources(self._directory / pack['id'], 'png')
            if self._custom:
                self._installed = self._directory / pack['id']
                self._name = str(pack.get('name') or '')
        if ui['iconStyle'] == 'custom' and not self._custom:
            ui['iconStyle'] = 'line'

    @Property('QVariantMap', constant=True)
    def full(self):
        return sources(self._icons / 'full', 'svg')

    @Property('QVariantMap', notify=changed)
    def custom(self):
        return self._custom

    @Property(str, notify=changed)
    def name(self):
        return self._name

    @Property(bool, notify=busyChanged)
    def busy(self):
        return self._busy

    @Slot(str)
    def importFile(self, url):
        if self._busy:
            return
        self._busy = True
        self.busyChanged.emit()
        archive = Path(QUrl(url).toLocalFile())

        def work():
            try:
                result = install_pack(archive, self._directory, self._icons)
            except Exception:
                logging.getLogger(__name__).warning('Icon pack import failed', exc_info=True)
                result = None
            if isValid(self):
                self._finished.emit(result)

        QThreadPool.globalInstance().start(work)

    @Slot(object)
    def _apply(self, result):
        self._busy = False
        self.busyChanged.emit()
        controller = self._controller
        if not result:
            controller.toast.emit('Choose a ZIP with valid Umeko SVG or PNG icons.' if controller.language == 'en'
                                  else '导入失败，请选择包含有效 Umeko 图标的 ZIP 文件（SVG 或 PNG）。')
            return
        pack, icons = result
        ui = controller.store.data['ui']
        previous = ui.copy()
        ui.update(iconPack=pack, iconStyle='custom')
        try:
            # Persist before retiring the previous images. Cancelling the dialog or
            # failing to save must leave the last working selection intact.
            controller.store.save()
        except OSError:
            ui.clear()
            ui.update(previous)
            controller.toast.emit('Could not save icon pack.' if controller.language == 'en' else '无法保存图标包。')
            QThreadPool.globalInstance().start(lambda: _discard(self._directory / pack['id']))
            return
        old = self._installed
        self._installed = self._directory / pack['id']
        self._custom = icons
        self._name = pack['name']
        self.changed.emit()
        controller.appearanceChanged.emit()
        if old and old != self._installed:
            QThreadPool.globalInstance().start(lambda: _discard(old))
