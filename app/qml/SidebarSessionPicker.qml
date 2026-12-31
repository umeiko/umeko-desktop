import QtQuick
import QtQuick.Controls
import "sidebarTime.js" as SidebarTime

Popup {
    id: root
    objectName: "sidebarSessionPicker"
    required property double nowMs
    property string projectId: ""
    property string projectTitle: ""
    property real anchorY: 0
    property int initialCount: 0
    readonly property bool recent: !projectId
    readonly property int rowHeight: Theme.control(32)
    readonly property int headerHeight: Theme.control(76)
    signal chosen(var session, bool fromRecent)
    padding: 0
    modal: true
    dim: false
    focus: true
    closePolicy: pointer.dragging ? Popup.NoAutoClose : Popup.CloseOnEscape | Popup.CloseOnPressOutside
    margins: 10
    width: Math.min(parent.width - 20, Math.max(316, Theme.control(298)))
    height: Math.min(parent.height - 20, headerHeight + 16 + Math.min(10, Math.max(2, initialCount)) * rowHeight)
    y: Math.max(10, Math.min(parent.height - height - 10, anchorY - (recent ? height - 22 : headerHeight + 18)))

    function showAt(point, pid, title) {
        projectId = pid
        projectTitle = title
        x = Math.max(10, Math.min(parent.width - width - 10, point.x))
        anchorY = point.y
        query.clear()
        backend.sidebarPicker.begin(pid)
        initialCount = sessions.count
        open()
        sessions.positionViewAtBeginning()
        sessions.currentIndex = -1
        query.forceActiveFocus()
    }
    function select(index) {
        const item = backend.sidebarPicker.at(index)
        if (!item.id) return
        close()
        chosen(item, recent)
    }
    onAboutToHide: {
        pointer.cancel()
        wheel.stop()
    }
    onClosed: backend.sidebarPicker.end()
    background: Item {
        Rectangle { anchors.fill: parent; anchors.margins: -5; radius: 18; color: Qt.rgba(0, 0, 0, 0.025) }
        Rectangle { anchors.fill: parent; anchors.margins: -2; radius: 15; color: Qt.rgba(0, 0, 0, 0.045) }
        Rectangle { anchors.fill: parent; radius: 13; color: Theme.surface; border.color: Theme.line }
    }
    contentItem: Item {
        Text {
            id: titleLabel
            x: 16; y: (searchBox.y - height) / 2
            width: Math.min(implicitWidth, Math.max(0, closeButton.x - total.implicitWidth - 34))
            text: root.recent ? I18n.t("最近对话") : root.projectTitle
            color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText
        }
        Text {
            id: total
            anchors.left: titleLabel.right; anchors.leftMargin: 8; anchors.verticalCenter: titleLabel.verticalCenter
            text: sessions.count; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); color: Theme.muted
        }
        ActionButton {
            id: closeButton
            objectName: "closeSidebarPicker"
            anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: titleLabel.verticalCenter
            width: Theme.control(27); height: width; quiet: true; glyph: "x"
            hint: I18n.t("关闭"); Accessible.name: hint; onClicked: root.close()
        }
        Rectangle {
            id: searchBox
            x: 11; y: Theme.control(40); width: parent.width - 22; height: Theme.control(31)
            radius: 8; color: Theme.sidebar; border.color: query.activeFocus ? Theme.accent : Theme.line
            Glyph {
                id: searchIcon
                x: 10; anchors.verticalCenter: parent.verticalCenter
                name: "search"; width: Theme.icon(14); height: width
            }
            TextField {
                id: query; objectName: "sidebarPickerSearch"
                anchors.left: searchIcon.right; anchors.leftMargin: 8
                anchors.right: parent.right; anchors.rightMargin: 8; height: parent.height
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                padding: 0; background: null; selectByMouse: true
                color: Theme.ink; placeholderTextColor: Theme.muted
                selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
                placeholderText: root.recent ? I18n.t("搜索会话或项目") : I18n.t("搜索项目会话")
                Accessible.name: placeholderText
                onTextChanged: {
                    if (!root.visible) return
                    wheel.stop()
                    backend.sidebarPicker.search(text)
                    sessions.currentIndex = text && sessions.count ? 0 : -1
                    sessions.positionViewAtBeginning()
                }
                Keys.onPressed: event => {
                    if (pointer.dragging) {
                        if (event.key === Qt.Key_Escape) pointer.cancel()
                        event.accepted = true
                        return
                    }
                    if (inputMethodComposing || !sessions.count) return
                    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                        root.select(Math.max(0, sessions.currentIndex))
                        event.accepted = true
                    } else if (event.key === Qt.Key_Down || event.key === Qt.Key_Up) {
                        const direction = event.key === Qt.Key_Down ? 1 : -1
                        sessions.currentIndex = Math.max(0, Math.min(sessions.count - 1, sessions.currentIndex + direction))
                        sessions.positionViewAtIndex(sessions.currentIndex, ListView.Contain)
                        event.accepted = true
                    }
                }
            }
        }
        ListView {
            id: sessions; objectName: "sidebarPickerList"
            x: 8; width: parent.width - 16; y: root.headerHeight + 6
            height: Math.max(0, parent.height - y - 10)
            clip: true; cacheBuffer: 96; boundsBehavior: Flickable.StopAtBounds
            model: backend.sidebarPicker
            currentIndex: -1; keyNavigationEnabled: false
            HoverHandler { id: listHover }
            acceptedButtons: Qt.NoButton
            SidebarWheelHandler {
                id: wheel; view: sessions; rowHeight: root.rowHeight
                enabled: !pointer.dragging
            }
            onCountChanged: wheel.stop()
            onHeightChanged: wheel.stop()
            onDraggingChanged: if (dragging) wheel.stop()
            ScrollBar.vertical: SidebarScrollBar {
                id: scrollBar; objectName: "sidebarPickerScrollBar"
                reveal: listHover.hovered || sessions.moving || pointer.dragging
                z: 4
                onPressedChanged: if (pressed) wheel.stop()
            }
            delegate: PickerRow {
                required property int index
                objectName: "sidebarPickerRow_" + row.id
                width: sessions.width; height: root.rowHeight
                opacity: pointer.sourceRow?.id === row.id ? 0 : 1
                highlighted: !pointer.dragging && (pointer.hoveredIndex === index || sessions.currentIndex === index)
                Accessible.role: Accessible.Button
                Accessible.name: row.title + (root.recent ? " · " + row.projectName : "")
                Accessible.onPressAction: root.select(index)
            }
            SidebarPickerDrag {
                id: pointer
                parent: sessions
                anchors.fill: parent; anchors.rightMargin: scrollBar.visible ? scrollBar.width : 0
                z: 2; view: sessions; recent: root.recent
                onPressed: wheel.stop()
                onChosen: index => root.select(index)
                onDroppedOutside: root.close()
            }
        }
        Loader {
            objectName: "sidebarPickerDragPreview"
            active: pointer.dragging
            // Keep the target folder readable while dragging out to the sidebar.
            readonly property bool overSidebar: pointer.mouseX + sessions.x < 0
            x: Math.max(4 - root.x, sessions.x + pointer.mouseX + (overSidebar ? 14 : -pointer.offset.x))
            y: sessions.y + pointer.mouseY + (overSidebar ? 10 : -pointer.offset.y)
            width: sessions.width; height: root.rowHeight
            z: 5
            sourceComponent: PickerRow {
                row: pointer.sourceRow || ({title: ""})
                lifted: true
            }
        }
        Rectangle {
            objectName: "pickerInsertionLine"
            visible: !!pointer.insertion
            x: sessions.x + 7; y: sessions.y + (pointer.insertion?.y ?? 0) - 1
            width: sessions.width - 14; height: 2; radius: 1; color: Theme.accent; z: 6
        }
        component PickerRow: Item {
            id: entry
            required property var row
            property bool highlighted: false
            property bool lifted: false
            Rectangle {
                anchors.fill: parent; anchors.margins: 1; radius: 7
                border.color: entry.lifted ? Theme.line : "transparent"
                color: entry.lifted ? Theme.surface : entry.row.selected ? Theme.accentBg
                     : entry.highlighted ? Theme.hover : "transparent"
            }
            Text {
                id: stamp
                anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
                text: entry.row.lastRunAt ? SidebarTime.formatElapsed(entry.row.lastRunAt, root.nowMs) : ""
                font.features: ({ "tnum": 1 }); font.family: Theme.fontFamily
                font.pixelSize: Theme.font(10); color: Theme.muted
            }
            Text {
                id: label
                x: 12; anchors.verticalCenter: parent.verticalCenter
                maximumLineCount: 1
                width: Math.max(0, stamp.x - x - (marker.visible ? marker.width + 18 : 8))
                text: entry.row.title; elide: Text.ElideRight; textFormat: Text.PlainText
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                color: entry.row.selected ? Theme.accent : Theme.ink
            }
            Item {
                id: marker
                visible: entry.row.pinned || entry.row.unread
                width: Theme.icon(13); height: width
                anchors.left: label.right; anchors.leftMargin: 6; anchors.verticalCenter: parent.verticalCenter
                Glyph { name: "pin"; anchors.fill: parent; visible: entry.row.pinned }
                Rectangle { anchors.centerIn: parent; width: 6; height: 6; radius: 3; color: Theme.accent; visible: !entry.row.pinned }
            }
            HoverTip {
                active: !pointer.dragging && entry.highlighted && label.truncated && pointer.containsMouse
                text: entry.row.title
            }
        }
        Text {
            anchors.centerIn: sessions; visible: !sessions.count
            text: query.text ? I18n.t("没有匹配项") : I18n.t("暂无会话")
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); color: Theme.muted
        }
    }
}
