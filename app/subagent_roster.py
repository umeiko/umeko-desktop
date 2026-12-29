"""Stable rows and a filtered view for the subagent roster."""
from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Property, QSortFilterProxyModel, Qt, Signal


ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1
ACTIVE_ROLE = ENTRY_ROLE + 1


class SubagentEntry(QObject):
    fieldsChanged = Signal()

    def __init__(self, fields, position, parent):
        super().__init__(parent)
        self._fields = fields
        self.position = position

    @Property("QVariantMap", notify=fieldsChanged)
    def fields(self):
        return self._fields


class SubagentRoster(QAbstractListModel):
    membershipChanged = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._entries = []
        self._by_id = {}

    def roleNames(self):
        return {ENTRY_ROLE: b"agentEntry", ACTIVE_ROLE: b"agentActive"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._entries):
            return None
        entry = self._entries[index.row()]
        if role == ENTRY_ROLE:
            return entry
        if role == ACTIVE_ROLE:
            return entry.fields["active"]
        return None

    def entry(self, identifier):
        return self._by_id.get(identifier)

    def update_entry(self, identifier, fields, position=None):
        entry = self._by_id[identifier]
        if position is not None:
            entry.position = position
        if entry.fields == fields:
            return
        roles = [ENTRY_ROLE]
        if entry.fields["active"] != fields["active"]:
            roles.append(ACTIVE_ROLE)
        entry._fields = fields
        index = self.index(entry.position)
        self.dataChanged.emit(index, index, roles)
        entry.fieldsChanged.emit()

    def sync(self, rows):
        root = QModelIndex()
        for index in range(len(self._entries) - 1, -1, -1):
            entry = self._entries[index]
            identifier = entry.fields["id"]
            if identifier not in rows:
                self.beginRemoveRows(root, index, index)
                self._entries.pop(index)
                del self._by_id[identifier]
                self.endRemoveRows()
                self.membershipChanged.emit(identifier)
                entry.deleteLater()
        for index, (identifier, fields) in enumerate(rows.items()):
            entry = self._by_id.get(identifier)
            if entry is None:
                self.beginInsertRows(root, index, index)
                entry = SubagentEntry(fields, index, self)
                self._entries.insert(index, entry)
                self._by_id[identifier] = entry
                self.endInsertRows()
                self.membershipChanged.emit(identifier)
            else:
                position = self._entries.index(entry)
                if position != index:
                    self.beginMoveRows(root, position, position, root, index)
                    self._entries.insert(index, self._entries.pop(position))
                    self.endMoveRows()
                self.update_entry(identifier, fields, index)


class ActiveSubagentRoster(QSortFilterProxyModel):
    def __init__(self, roster, parent):
        super().__init__(parent)
        self.setFilterRole(ACTIVE_ROLE)
        self.setSourceModel(roster)

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        return bool(model.data(model.index(row, 0, parent), ACTIVE_ROLE))
