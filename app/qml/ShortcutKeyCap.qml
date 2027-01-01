import QtQuick

Rectangle {
    required property string label
    property bool highlighted: false
    property bool recording: false
    property bool invalid: false
    implicitWidth: Math.max(Theme.control(26), keyText.implicitWidth + 14)
    implicitHeight: Theme.control(24)
    radius: 6
    color: recording ? Qt.alpha(invalid ? Theme.danger : Theme.accent, 0.14)
         : highlighted ? Qt.alpha(Theme.settingsInk, 0.13)
         : Theme.dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.045)
    border.width: 1
    border.color: invalid ? Theme.danger : recording ? Theme.accent
                : highlighted ? Theme.settingsMuted : Theme.settingsLine
    Text {
        id: keyText
        anchors.centerIn: parent
        text: parent.label
        color: Theme.settingsInk
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsMetaSize(visible)
        font.weight: Font.Medium
    }
}
