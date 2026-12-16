"""A bounded, local frame provider for trusted, imported image atlases."""
from PySide6.QtCore import QRect, QUrl
from PySide6.QtGui import QImage

ATLAS_DIMS = {'base': (10, 5), 'vertical': (10, 2), 'eyes': (7, 6), 'moods': (2, 1)}


def atlas_assets(pack):
    for section, fields in (('dragAtlas', ('base','vertical')), ('idleAtlas', ('eyes','moods'))):
        if spec := pack.get(section):
            for field in fields:
                yield field, spec[field], spec['tileWidth'], spec['tileHeight']


class PetAtlas:
    def __init__(self):
        self.specs = {}
        self.images = {}
        self.revision = 0

    def replace(self, pack):
        self.revision += 1
        self.specs = {}
        self.images = {}
        for key, asset, width, height in atlas_assets(pack):
            im = QImage(str(pack['directory'] / asset))
            columns, rows = ATLAS_DIMS[key]
            if (im.width(), im.height()) == (columns * width, rows * height):
                self.images[key] = (im, width, height)
                self.specs[key] = {'source':QUrl.fromLocalFile(str(pack['directory']/asset)).toString(),
                                   'w':width,'h':height,'rows':rows,'cols':columns}

    def frame(self, name):
        try:
            rev, kind, row, col = name.split('/')
            image, w, h = self.images[kind]
            ncol, nrow = ATLAS_DIMS[kind]
            if int(rev) == self.revision and 0 <= int(col) < ncol and 0 <= int(row) < nrow:
                return image.copy(QRect(int(col)*w, int(row)*h, w, h))
        except (KeyError, ValueError):
            pass
        return QImage()

