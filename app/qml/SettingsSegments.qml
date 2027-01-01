import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// One tab stop per choice group. The current value comes from the saved preference.
Rectangle {
    id: strip
    required property var options
    required property string namePrefix
    required property var value
    signal selected(var choice)
    readonly property int selectedIndex: options.findIndex(option => option.value === value)
    implicitWidth: choices.implicitWidth + 6
    implicitHeight: Theme.control(30)
    radius: Theme.radius(8)
    color: Qt.alpha(Theme.settingsInk, Theme.dark ? 0.08 : 0.065)
    RowLayout {
        id: choices
        anchors.fill: parent
        anchors.margins: 3
        spacing: 1
        Repeater {
            id: segments
            model: strip.options
            AbstractButton {
                id: choice
                required property var modelData
                required property int index
                objectName: strip.namePrefix + modelData.value
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.fillHeight: true
                text: I18n.t(modelData.label)
                implicitWidth: Math.max(Theme.control(38), label.implicitWidth + Theme.control(20))
                checked: index === strip.selectedIndex
                hoverEnabled: true
                activeFocusOnTab: activeFocus || index === Math.max(0, strip.selectedIndex)
                Accessible.role: Accessible.RadioButton
                Accessible.checked: checked
                Accessible.name: text
                onClicked: strip.selected(modelData.value)
                function step(delta) {
                    const next = segments.itemAt((index + delta + segments.count) % segments.count)
                    next.forceActiveFocus(Qt.TabFocusReason)
                    strip.selected(next.modelData.value)
                }
                Keys.onLeftPressed: step(-1)
                Keys.onRightPressed: step(1)
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                contentItem: Text {
                    id: label
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    text: choice.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize()
                    font.weight: choice.checked ? Font.Medium : Font.Normal
                    color: choice.checked || choice.hovered ? Theme.settingsInk : Qt.alpha(Theme.settingsInk, 0.82)
                    elide: Text.ElideRight
                }
                background: Rectangle {
                    radius: Theme.radius(6)
                    color: choice.checked ? (Theme.dark ? Qt.alpha(Theme.settingsInk, 0.16) : Theme.settingsSurface)
                         : choice.hovered ? Qt.alpha(Theme.settingsInk, 0.06) : "transparent"
                    border.color: choice.visualFocus ? Theme.settingsMark
                                : choice.checked && !Theme.dark ? Qt.alpha(Theme.settingsInk, 0.07) : "transparent"
                }
            }
        }
    }
}
