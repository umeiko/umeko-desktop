import QtQuick
import QtQuick.Controls

Item {
    id: strip
    required property var host
    readonly property int buttonSize: Math.min(36, Theme.control(28))
    readonly property bool overflow: host.count > 1 && host.count * (Theme.control(108) + 3) > width - buttonSize - 6
    readonly property int arrowSpace: overflow ? buttonSize : 0

    FloatingMenu {
        id: tabMenu
        objectName: "webTabMenu"
        popupType: Popup.Window
        property Item target
        readonly property int index: strip.host.tabs.indexOf(target)
        onIndexChanged: if (index < 0) close()
        ContextAction {
            objectName: "webCloseTab"
            text: I18n.t("关闭标签页")
            onTriggered: strip.host.closeTab(tabMenu.target)
        }
        ContextAction {
            objectName: "webCloseOtherTabs"
            text: I18n.t("关闭其他标签页")
            enabled: strip.host.count > 1
            onTriggered: strip.host.closeTab(tabMenu.target, "others")
        }
        ContextAction {
            objectName: "webCloseLeftTabs"
            text: I18n.t("关闭左侧标签页")
            enabled: tabMenu.index > 0
            onTriggered: strip.host.closeTab(tabMenu.target, "left")
        }
        ContextAction {
            objectName: "webCloseRightTabs"
            text: I18n.t("关闭右侧标签页")
            enabled: tabMenu.index >= 0 && tabMenu.index < strip.host.count - 1
            onTriggered: strip.host.closeTab(tabMenu.target, "right")
        }
    }

    ActionButton {
        id: previous
        objectName: "previousWebTab"
        anchors.verticalCenter: parent.verticalCenter
        visible: strip.overflow
        width: strip.buttonSize; height: width
        quiet: true; glyph: "chevron-right"; contentItem.rotation: 180
        hint: I18n.t("上一个标签页"); Accessible.name: hint
        onClicked: strip.host.step(-1)
    }
    ListView {
        id: list
        objectName: "browserTabList"
        x: strip.arrowSpace
        width: Math.max(0, strip.width - 2 * strip.arrowSpace - strip.buttonSize - 6)
        height: parent.height
        clip: true
        orientation: ListView.Horizontal
        boundsBehavior: Flickable.StopAtBounds
        spacing: 3
        model: strip.host.tabs
        currentIndex: strip.host.currentIndex
        readonly property int capacity: Math.max(1, Math.floor((width + spacing) / (Theme.control(108) + spacing)))
        readonly property int tabWidth: Math.min(Theme.control(175),
            Math.floor((width + spacing) / Math.max(1, Math.min(count, capacity))) - spacing)
        function reveal() {
            if (currentIndex >= 0 && currentIndex < count && width > 0)
                positionViewAtIndex(currentIndex, ListView.Contain)
        }
        onCurrentIndexChanged: Qt.callLater(reveal)
        onCountChanged: Qt.callLater(reveal)
        onWidthChanged: Qt.callLater(reveal)
        delegate: Item {
            id: cell
            required property var modelData
            required property int index
            readonly property bool selected: strip.host.current === modelData
            readonly property bool controlled: strip.host.controlled(modelData)
            readonly property bool targeted: controlled && strip.host.controlTarget === modelData
            readonly property string description: !controlled ? "" : targeted ? I18n.t("正在操作网页") : I18n.t("本轮已操作")
            width: Math.max(0, list.tabWidth)
            height: list.height
            Button {
                id: tabButton
                objectName: "webTab_" + cell.index
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width; height: Theme.control(30)
                hoverEnabled: true
                padding: 0
                Accessible.role: Accessible.PageTab
                Accessible.name: cell.modelData.label
                Accessible.description: cell.description
                Accessible.selected: cell.selected
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                background: Rectangle {
                    radius: 8
                    color: cell.controlled ? "transparent" : cell.selected ? Theme.accentBg
                        : tabButton.hovered || closeButton.hovered ? Theme.hover : "transparent"
                    Rectangle {
                        id: highlight
                        visible: cell.controlled
                        anchors.fill: parent; radius: parent.radius
                        readonly property real tint: cell.selected ? .16 : tabButton.hovered ? .11 : .06
                        gradient: Gradient {
                            orientation: Gradient.Horizontal
                            GradientStop { position: 0; color: Qt.alpha(strip.host.controlBlue, highlight.tint) }
                            GradientStop { position: 1; color: Qt.alpha(strip.host.controlViolet, highlight.tint) }
                        }
                        border.color: Qt.alpha(strip.host.controlViolet, cell.selected ? .38 : .19)
                    }
                }
                contentItem: Item {
                    Item {
                        id: icon
                        x: 9; anchors.verticalCenter: parent.verticalCenter
                        visible: parent.width >= Theme.control(cell.controlled ? 132 : 98)
                        width: Theme.icon(15); height: width
                        Image {
                            id: logo
                            objectName: "webTabIcon_" + cell.index
                            anchors.fill: parent
                            source: cell.modelData.item?.siteIcon || ""
                            sourceSize: Qt.size(32, 32)
                            mipmap: true
                        }
                        Glyph {
                            anchors.fill: parent
                            visible: logo.status !== Image.Ready
                            name: cell.modelData.item?.errorMessage ? "alert-triangle" : "globe"
                            color: cell.selected ? Theme.ink : Theme.muted
                        }
                    }
                    Rectangle {
                        id: mark
                        objectName: "browserControlMark_" + cell.index
                        visible: cell.controlled && parent.width > width + closeButton.width + 16
                        x: parent.width - width - closeButton.width - 6
                        anchors.verticalCenter: parent.verticalCenter
                        width: Theme.control(21); height: Theme.control(15); radius: 5
                        gradient: Gradient {
                            orientation: Gradient.Horizontal
                            GradientStop { position: 0; color: cell.targeted ? "#2875e3" : Qt.alpha(strip.host.controlBlue, .13) }
                            GradientStop { position: 1; color: cell.targeted ? "#7650df" : Qt.alpha(strip.host.controlViolet, .16) }
                        }
                        Text {
                            anchors.centerIn: parent
                            text: "AI"; color: cell.targeted ? "#ffffff" : strip.host.controlInk
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(9); font.weight: Font.Bold
                        }
                    }
                    Text {
                        x: icon.visible ? icon.x + icon.width + 7 : 6
                        width: Math.max(0, (mark.visible ? mark.x - 5 : parent.width - closeButton.width - 6) - x)
                        anchors.verticalCenter: parent.verticalCenter
                        text: cell.modelData.label; textFormat: Text.PlainText; elide: Text.ElideRight
                        color: cell.controlled && cell.selected ? strip.host.controlInk : cell.selected ? Theme.accent : Theme.ink
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                        font.weight: cell.selected ? Font.DemiBold : Font.Normal
                    }
                }
                HoverTip {
                    active: tabButton.hovered && !closeButton.hovered
                    text: cell.controlled ? cell.description + " · " + cell.modelData.label : cell.modelData.label
                }
                onClicked: strip.host.select(cell.modelData)
                TapHandler { acceptedButtons: Qt.MiddleButton; onTapped: strip.host.closeTab(cell.modelData) }
            }
            ActionButton {
                id: closeButton
                objectName: "closeWebTab_" + cell.index
                anchors.right: parent.right; anchors.rightMargin: 3; anchors.verticalCenter: parent.verticalCenter
                width: Math.min(parent.width, Theme.control(23)); height: width
                quiet: true; hint: I18n.t("关闭标签页")
                Accessible.name: hint + " · " + cell.modelData.label
                contentItem: Item {
                    Glyph {
                        name: "x"; color: closeButton.hovered ? Theme.ink : Theme.muted
                        anchors.centerIn: parent; width: Theme.icon(14); height: width
                    }
                }
                onClicked: strip.host.closeTab(cell.modelData)
            }
            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.RightButton
                onClicked: mouse => {
                    tabMenu.target = cell.modelData
                    tabMenu.openAt(mapToItem(tabMenu.parent, mouse.x, mouse.y))
                }
            }
        }
    }
    ActionButton {
        id: next
        objectName: "nextWebTab"
        visible: strip.overflow
        x: list.x + list.width; anchors.verticalCenter: parent.verticalCenter
        width: strip.buttonSize; height: width
        quiet: true; glyph: "chevron-right"; hint: I18n.t("下一个标签页"); Accessible.name: hint
        onClicked: strip.host.step(1)
    }
    ActionButton {
        objectName: "newWebTab"
        x: list.x + Math.min(list.width, list.contentWidth) + strip.arrowSpace + 5
        anchors.verticalCenter: parent.verticalCenter
        width: strip.buttonSize; height: width
        quiet: true; glyph: "plus"
        enabled: strip.host.available
        hint: I18n.t("新建标签页"); Accessible.name: hint
        onClicked: strip.host.addTab()
    }
}
