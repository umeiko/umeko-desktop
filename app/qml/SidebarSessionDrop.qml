import QtQuick

DropArea {
    id: root
    objectName: "projectDropArea"
    property var listView
    property Item groupButton
    property bool groupTarget: false
    property bool sessionDrop: false
    property var internalSession: null
    signal sessionTransferRequested(var row, string projectId, string title, var anchor, bool after)
    signal groupInviteRequested(string identifier)
    signal folderOpened()
    property string targetProjectId: ""
    property string targetProjectTitle: ""
    property var targetSession: null
    property bool insertAfter: false
    property real insertionY: -1
    function locate(x, y) {
        targetSession = null; insertionY = -1
        targetProjectId = ""; targetProjectTitle = ""
        groupTarget = !!internalSession && !!groupButton?.visible
            && groupButton.contains(groupButton.mapFromItem(root, x, y))
            && backend.sessionGroup.candidates.some(row => row.id === internalSession.id)
        if (groupTarget || internalSession?.busy || !(sessionDrop || backend.cowork.active) || !listView) return
        const point = listView.mapFromItem(root, x, y)
        if (!listView.contains(point)) return
        const contentX = point.x + listView.contentX, contentY = point.y + listView.contentY
        let index = listView.indexAt(contentX, contentY)
        if (index < 0 && internalSession) {
            // The narrow gap between two rows is a natural insertion point.
            const previous = listView.indexAt(contentX, contentY - listView.spacing)
            if (previous >= 0 && listView.sidebarRows[previous].kind === "session") index = previous
            else index = listView.indexAt(contentX, contentY + listView.spacing)
        }
        if (index < 0) return
        const row = listView.sidebarRows[index]
        if (backend.cowork.active) {
            targetProjectId = row.typeId || ""
            return
        }
        if (internalSession && row.kind === "session") {
            const sameProject = row.projectId === internalSession.projectId
            if (backend.showArchived || !row.projectId || row.id === internalSession.id
                    || (sameProject ? row.pinned !== internalSession.pinned : !internalSession.draggable)) return
            const item = listView.itemAtIndex(index)
            if (!item) return
            targetSession = row
            insertAfter = contentY >= item.y + item.height / 2
            insertionY = item.y + (insertAfter ? item.height : 0)
            if (sameProject) return
        }
        if (internalSession && !internalSession.draggable) return
        targetProjectId = row.kind === "project" ? row.id : row.projectId || ""
        const project = listView.sidebarRows.find(item => item.kind === "project" && item.id === targetProjectId)
        if (internalSession && targetProjectId === internalSession.projectId) {
            targetProjectId = ""
            return
        }
        targetProjectTitle = project ? project.title : ""
        if (internalSession && project && row.kind === "project") {
            const item = listView.itemAtIndex(index)
            if (!item) return
            insertionY = item.y + item.height
            if (!backend.showArchived && project.hasSessions && !project.collapsed) {
                // Dropping on a heading starts the group's list, below existing pins.
                const first = listView.sidebarRows.findIndex(child => child.kind === "session"
                        && child.projectId === project.id && !child.pinned)
                if (first >= 0) {
                    targetSession = listView.sidebarRows[first]
                    insertAfter = false
                    const firstItem = listView.itemAtIndex(first)
                    if (firstItem) insertionY = firstItem.y
                }
            }
        }
    }
    onEntered: drag => {
        internalSession = drag.source?.sessionRow || null
        if (internalSession) {
            drag.accepted = !backend.cowork.active && !backend.sessionFiles.busy
            sessionDrop = drag.accepted
            locate(drag.x, drag.y)
            return
        }
        drag.accepted = drag.urls.length > 0 && !backend.sessionFiles.busy
        sessionDrop = drag.urls.some(url => /\.jsonl$/i.test(url.toString()))
        if (backend.cowork.active) {
            drag.accepted = drag.urls.length === 1 && backend.cowork.folderPath(drag.urls[0].toString()) !== ""
            sessionDrop = false
        }
        locate(drag.x, drag.y)
    }
    onPositionChanged: drag => locate(drag.x, drag.y)
    Timer {
        // Both sidebar and picker drags can reach projects beyond the viewport.
        interval: 16; repeat: true
        readonly property real pointerY: root.containsDrag && root.internalSession && !root.internalSession.busy
                                        && root.listView ? root.mapToItem(root.listView, root.drag.x, root.drag.y).y : -1
        running: pointerY >= 0 && pointerY < root.listView.height
                 && (pointerY < 18 || pointerY > root.listView.height - 18)
        onTriggered: {
            const list = root.listView
            const limit = list.originY + Math.max(0, list.contentHeight - list.height)
            const next = Math.max(list.originY, Math.min(limit, list.contentY + (pointerY < 18 ? -8 : 8)))
            if (next === list.contentY) return
            list.contentY = next
            root.locate(root.drag.x, root.drag.y)
        }
    }
    function clearDrop() {
        internalSession = null
        targetSession = null; insertionY = -1
        groupTarget = false
        targetProjectId = ""
        targetProjectTitle = ""
        sessionDrop = false
    }
    onExited: clearDrop()
    onDropped: drop => {
        locate(drop.x, drop.y)
        if (internalSession) {
            if (groupTarget) {
                root.groupInviteRequested(internalSession.id)
                drop.accept(Qt.CopyAction)
            } else if (targetProjectId) {
                root.sessionTransferRequested(internalSession, targetProjectId, targetProjectTitle, targetSession, insertAfter)
                drop.accept(Qt.CopyAction)
            } else if (targetSession) {
                drop.accepted = backend.reorderProjectSession(internalSession.projectId, internalSession.id,
                                                             targetSession.id, insertAfter)
            } else drop.accepted = false
            clearDrop()
            return
        }
        if (backend.cowork.active)
            backend.cowork.requestCreate(targetProjectId, drop.urls[0].toString())
        else if (backend.dropProjects(JSON.stringify(drop.urls.map(url => url.toString())), targetProjectId))
            root.folderOpened()
        drop.accept(Qt.CopyAction)
        clearDrop()
    }
}
