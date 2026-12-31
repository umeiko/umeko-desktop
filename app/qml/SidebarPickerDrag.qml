import QtQuick

// Own the mouse grab on the viewport. Delegates can be recycled during edge scrolling.
MouseArea {
    id: handle
    required property ListView view
    required property bool recent
    signal chosen(int index)
    signal droppedOutside()
    readonly property bool dragging: !!sourceRow
    property var sourceRow: null
    property string pressedId: ""
    property point origin
    property point offset
    readonly property int hoveredIndex: containsMouse ? rowAt(mouseX, mouseY) : -1
    readonly property var insertion: {
        if (!dragging || recent || sourceRow.busy || backend.showArchived || !containsMouse) return null
        const item = view.itemAtIndex(hoveredIndex)
        if (!item || item.row.id === sourceRow.id || item.row.pinned !== sourceRow.pinned
                || item.row.projectId !== sourceRow.projectId) return null
        const y = item.y - view.contentY
        const after = mouseY >= y + item.height / 2
        return { id: item.row.id, after: after, y: y + (after ? item.height : 0) }
    }
    function rowAt(x, y) {
        return view.indexAt(x + view.contentX, y + view.contentY)
    }
    function cancel() {
        if (proxy.Drag.active) proxy.Drag.cancel()
        pressedId = ""
        sourceRow = null
    }

    hoverEnabled: true
    acceptedButtons: Qt.LeftButton
    preventStealing: true
    cursorShape: dragging ? Qt.ClosedHandCursor : Qt.PointingHandCursor
    onPressed: mouse => {
        cancel()
        view.cancelFlick()
        const item = view.itemAtIndex(rowAt(mouse.x, mouse.y))
        if (!item) return
        pressedId = item.row.id
        origin = Qt.point(mouse.x, mouse.y)
        offset = Qt.point(mouse.x, mouse.y + view.contentY - item.y)
    }
    onPositionChanged: mouse => {
        if (!pressedId || dragging || !(pressedButtons & Qt.LeftButton)) return
        if (Math.abs(mouse.x - origin.x) + Math.abs(mouse.y - origin.y) < 10) return
        const row = backend.sidebarPicker.dragSource(rowAt(origin.x, origin.y))
        if (row.id !== pressedId || !(row.draggable || (row.projectId && !backend.showArchived))) {
            cancel()
            return
        }
        sourceRow = row
        proxy.Drag.start()
    }
    onReleased: mouse => {
        if (!pressedId) return
        if (!dragging) {
            const index = rowAt(mouse.x, mouse.y)
            const activate = containsMouse && view.itemAtIndex(index)?.row.id === pressedId
            cancel()
            if (activate) chosen(index)
            return
        }
        const target = insertion
        const row = sourceRow
        if (containsMouse) {
            cancel()
            if (target && !backend.sessionFiles.busy)
                backend.reorderProjectSession(row.projectId, row.id, target.id, target.after)
        } else {
            const accepted = proxy.Drag.drop() !== Qt.IgnoreAction
            cancel()
            if (accepted) droppedOutside()
        }
    }
    onCanceled: cancel()

    Item {
        id: proxy
        width: 1; height: 1
        x: handle.mouseX; y: handle.mouseY
        readonly property var sessionRow: handle.sourceRow
        Drag.keys: ["umeko-session"]
        Drag.source: proxy
        Drag.supportedActions: Qt.CopyAction
        Drag.proposedAction: Qt.CopyAction
    }
    Timer {
        interval: 16; repeat: true
        running: handle.dragging && !!handle.insertion && (handle.mouseY < 24 || handle.mouseY > handle.height - 24)
        onTriggered: {
            const list = handle.view
            const end = list.originY + Math.max(0, list.contentHeight - list.height)
            const delta = handle.mouseY < 24 ? -8 : 8
            list.contentY = Math.max(list.originY, Math.min(end, list.contentY + delta))
        }
    }
}
