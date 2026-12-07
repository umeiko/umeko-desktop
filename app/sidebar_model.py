"""Keep the sidebar's row identities across selection and status changes."""

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt


class SidebarModel(QAbstractListModel):
    ROW = Qt.ItemDataRole.UserRole + 1

    def __init__(self, parent):
        super().__init__(parent)
        self._items = []

    def roleNames(self):
        return {self.ROW: b'row'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == self.ROW and 0 <= index.row() < len(self._items):
            return self._items[index.row()]
        return None

    @staticmethod
    def _same_row(first, second):
        return first['kind'] == second['kind'] and first['id'] == second['id']

    def update(self, rows):
        old_count, new_count = len(self._items), len(rows)
        shared = min(old_count, new_count)
        start = 0
        while start < shared and self._same_row(self._items[start], rows[start]):
            start += 1
        suffix = 0
        while suffix < shared - start and self._same_row(self._items[-1 - suffix], rows[-1 - suffix]):
            suffix += 1
        old_end, new_end = old_count - suffix, new_count - suffix
        if start < old_end:
            self.beginRemoveRows(QModelIndex(), start, old_end - 1)
            del self._items[start:old_end]
            self.endRemoveRows()
        if start < new_end:
            self.beginInsertRows(QModelIndex(), start, new_end - 1)
            self._items[start:start] = rows[start:new_end]
            self.endInsertRows()
        for position, row in enumerate(rows):
            if self._items[position] != row:
                self._items[position] = row
                index = self.index(position)
                self.dataChanged.emit(index, index, [self.ROW])
