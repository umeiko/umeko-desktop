"""Application-local UI fonts. Nothing is installed in the system font directory."""
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile
from PySide6.QtGui import QFontDatabase

EXTENSIONS = {'.ttf', '.otf', '.ttc', '.otc'}
MAX_BYTES = 64 * 1024 * 1024


def restore_fonts(directory):
    folder = directory / 'fonts'
    families = []
    try:
        paths = sorted(folder.iterdir())
    except OSError:
        return families
    for path in paths:
        try:
            if path.suffix in EXTENSIONS and path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_BYTES:
                handle = QFontDatabase.addApplicationFont(str(path))
                if handle >= 0:
                    families.extend(QFontDatabase.applicationFontFamilies(handle))
        except OSError:
            continue
    return families


def import_font(directory, url):
    path = Path(url.toLocalFile())
    suffix = path.suffix.lower()
    if not url.isLocalFile() or suffix not in EXTENSIONS or not path.is_file():
        raise ValueError('请选择 TTF、OTF、TTC 或 OTC 字体文件')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('字体文件不能超过 64 MB')
    dest = directory / 'fonts' / (sha256(data).hexdigest() + suffix)
    handle = QFontDatabase.addApplicationFontFromData(data)
    if handle < 0:
        raise ValueError('无法识别此字体文件')
    try:
        names = QFontDatabase.applicationFontFamilies(handle)
        if not names:
            raise ValueError('无法识别此字体文件')
        if dest.is_file() and dest.stat().st_size == len(data) and dest.read_bytes() == data:
            QFontDatabase.removeApplicationFont(handle)
            return names
        dest.parent.mkdir(parents=True, exist_ok=True)
        output = QSaveFile(str(dest))
        if not output.open(QIODevice.WriteOnly) or output.write(data) != len(data) or not output.commit():
            raise OSError(output.errorString())
        return names
    except (ValueError, OSError):
        QFontDatabase.removeApplicationFont(handle)
        raise
