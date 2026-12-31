"""Keep the sidebar's row identities across selection and status changes."""

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Slot


def insert_session(metadata, siblings, identifier, anchor, after):
    """Rank one pin group, including the hidden tail and any newly transferred session."""
    if identifier == anchor or anchor not in siblings:
        return False
    pinned = bool(metadata.get(anchor, {}).get("pinned"))
    order = [sid for sid in siblings if bool(metadata.get(sid, {}).get("pinned")) == pinned]
    reordered = [sid for sid in order if sid != identifier]
    reordered.insert(reordered.index(anchor) + int(after), identifier)
    if reordered == order:
        return False
    # Only an explicit drop into a different project's pin group can change pinning.
    meta = metadata.setdefault(identifier, {})
    if pinned:
        meta["pinned"] = True
    else:
        meta.pop("pinned", None)
    for rank, sid in enumerate(reordered):
        metadata.setdefault(sid, {})["sidebarOrder"] = rank
    return True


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


class SidebarPickerModel(SidebarModel):
    """Keep the popup independent of the project tree and release it on close."""

    def __init__(self, parent):
        super().__init__(parent)
        self.project_id = None
        self._query = ""
        self._source = []

    @Slot(str)
    def begin(self, project_id):
        self.project_id = project_id
        self._query = ""
        self.parent()._ensure_project_rows()
        self.refresh()

    def refresh(self):
        if self.project_id is None:
            return
        self._source = self.parent()._sidebar_picker_rows(self.project_id)
        self.search(self._query)

    @Slot(str)
    def search(self, text):
        self._query = text.strip().casefold()
        if not self._query:
            self.update(self._source)
            return
        self.update([row for row in self._source
                     if self._query in row["title"].casefold()
                     or (not self.project_id and self._query in row["projectName"].casefold())])

    @Slot(int, result="QVariantMap")
    def at(self, index):
        return self._items[index] if 0 <= index < len(self._items) else {}

    def project_rows(self, project_id):
        return (row for row in self._items if row["projectId"] == project_id)

    @Slot(int, result="QVariantMap")
    def dragSource(self, index):
        row = self.at(index)
        if not row or self.parent().sessionFiles.busy:
            return {}
        # Check live state once at drag start, not for every hidden row.
        return {**row, "busy": self.parent()._session_flags(row["id"])["busy"]}

    @Slot()
    def end(self):
        self.project_id = None
        self._source = []
        self.search("")
