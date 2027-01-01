import QtQuick
import QtQuick.Controls

// One keyboard stop for the group. Use arrows to select and reveal a tab.
Flickable {
    id: bar
    required property var labels
    property int currentIndex: 0
    property string namePrefix: ""
    signal selected(int index)
    implicitHeight: Theme.control(43)
    contentHeight: height
    contentWidth: Math.max(width, tabs.implicitWidth)
    boundsBehavior: Flickable.StopAtBounds
    flickableDirection: Flickable.HorizontalFlick
    clip: true
    function reveal() {
        const tab = entries.itemAt(currentIndex)
        if (!tab) return
        if (tab.x < contentX) contentX = tab.x
        else if (tab.x + tab.width > contentX + width) contentX = tab.x + tab.width - width
    }
    onCurrentIndexChanged: Qt.callLater(reveal)
    onWidthChanged: Qt.callLater(reveal)
    Rectangle { width: bar.contentWidth; y: bar.height - 1; height: 1; color: Theme.settingsLine }
    Row {
        id: tabs
        spacing: Theme.space(bar.width < 620 ? 18 : 28)
        Repeater {
            id: entries
            model: bar.labels
            AbstractButton {
                id: choice
                required property string modelData
                required property int index
                readonly property bool chosen: bar.currentIndex === index
                objectName: bar.namePrefix + index
                text: modelData
                height: bar.height
                hoverEnabled: true
                activeFocusOnTab: activeFocus || chosen
                Accessible.role: Accessible.PageTab
                Accessible.selected: chosen
                Accessible.name: text
                onClicked: { forceActiveFocus(Qt.MouseFocusReason); bar.selected(index) }
                function step(delta) {
                    const next = (index + delta + entries.count) % entries.count
                    entries.itemAt(next).forceActiveFocus(Qt.TabFocusReason)
                    bar.selected(next)
                }
                Keys.onLeftPressed: step(-1)
                Keys.onRightPressed: step(1)
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                contentItem: Text {
                    text: choice.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize()
                    font.weight: choice.chosen ? Font.DemiBold : Font.Normal
                    color: choice.chosen || choice.hovered ? Theme.settingsInk : Theme.muted
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    color: "transparent"
                    border.color: choice.visualFocus ? Theme.settingsMark : "transparent"
                    radius: 4
                    Rectangle {
                        anchors.bottom: parent.bottom; width: parent.width
                        height: 2; color: Theme.settingsMark
                        visible: choice.chosen
                    }
                }
            }
        }
    }
    ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded; height: 4 }
}
