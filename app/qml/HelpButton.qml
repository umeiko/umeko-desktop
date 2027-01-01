import QtQuick
import QtQuick.Controls
import QtQuick.Window

ToolButton {
    id: control
    property string help: ""
    property bool suppressed: false
    property bool bubbleVisited: false
    readonly property bool pinned: !!bubbleLoader.item && bubbleLoader.item.visible
    implicitWidth: Theme.control(23)
    implicitHeight: Theme.control(23)
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    Keys.onShortcutOverride: event => {
        if (pinned && event.key === Qt.Key_Escape) event.accepted = true
    }
    Keys.onEscapePressed: event => {
        if (pinned) bubbleLoader.item.close()
        else event.accepted = false
    }
    Accessible.name: I18n.t("帮助")
    Accessible.description: help
    HoverHandler { cursorShape: Qt.PointingHandCursor }

    function openHelp(keepOpen) {
        openTimer.stop()
        suppressed = false
        bubbleLoader.active = true
        bubbleLoader.item.keepOpen = keepOpen
        bubbleLoader.item.open()
    }
    onClicked: {
        if (!activeFocus) forceActiveFocus(Qt.MouseFocusReason)
        if (pinned && bubbleLoader.item.keepOpen) bubbleLoader.item.close()
        else openHelp(true)
    }
    Keys.onReturnPressed: clicked()
    onHoveredChanged: {
        if (hovered && !suppressed && !pinned) openTimer.restart()
        if (!hovered) { openTimer.stop(); suppressed = false }
        if (pinned) bubbleLoader.item.updateDismissal()
    }
    onVisibleChanged: if (!visible) {
        openTimer.stop()
        if (pinned) bubbleLoader.item.close()
    }
    background: Rectangle {
        radius: width / 2
        color: control.hovered || control.pinned ? Theme.settingsSelected : "transparent"
        border.color: control.visualFocus ? Theme.settingsMark : "transparent"
    }
    contentItem: Item {
        Glyph {
            name: "help"
            width: Theme.icon(15)
            height: width
            anchors.centerIn: parent
            color: control.hovered || control.pinned ? Theme.settingsInk : Theme.settingsMuted
        }
    }
    Timer {
        id: openTimer
        interval: 350
        onTriggered: if (control.hovered && !control.suppressed) control.openHelp(false)
    }
    // Many rows have help. Allocate the selectable text view only on first use.
    Loader {
        id: bubbleLoader
        active: false
        sourceComponent: ToolTip {
            id: bubble
            property bool keepOpen: false
            objectName: "helpTooltip_" + control.objectName
            parent: control
            x: 0
            y: control.height + 6
            margins: 12
            width: Math.min(Theme.control(340), control.Window.window ? control.Window.window.width - 24 : 340)
            padding: 13
            timeout: -1
            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
            function updateDismissal() {
                if (!visible || keepOpen || control.hovered || bubbleHover.hovered || explanation.selectionStart !== explanation.selectionEnd) {
                    closeTimer.stop()
                    return
                }
                closeTimer.interval = control.bubbleVisited ? 3000 : 300
                closeTimer.restart()
            }
            Timer { id: closeTimer; onTriggered: if (!bubble.keepOpen) bubble.close() }
            onAboutToShow: control.bubbleVisited = false
            onOpened: updateDismissal()
            onClosed: {
                openTimer.stop()
                closeTimer.stop()
                explanation.deselect()
                control.suppressed = control.hovered
            }
            background: Rectangle {
                radius: 8
                color: Theme.settingsSurface
                border.color: Qt.alpha(Theme.settingsInk, 0.2)
                HoverHandler {
                    id: bubbleHover
                    onHoveredChanged: {
                        if (hovered) control.bubbleVisited = true
                        bubble.updateDismissal()
                    }
                }
            }
            contentItem: ScrollView {
                id: helpScroll
                clip: true
                contentWidth: availableWidth
                implicitHeight: Math.min(explanation.implicitHeight, Math.max(120, control.Window.window ? control.Window.window.height - 100 : 600))
                TextArea {
                    id: explanation
                    objectName: "helpText_" + control.objectName
                    width: helpScroll.availableWidth
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize()
                    text: control.help
                    color: Theme.settingsInk
                    wrapMode: TextEdit.Wrap
                    Keys.onShortcutOverride: event => {
                        if (event.key === Qt.Key_Escape) event.accepted = true
                    }
                    Keys.onEscapePressed: bubble.close()
                    readOnly: true
                    selectByMouse: true
                    textFormat: TextEdit.PlainText
                    padding: 0
                    background: null
                    onSelectionStartChanged: bubble.updateDismissal()
                    onSelectionEndChanged: bubble.updateDismissal()
                }
            }
        }
    }
}
