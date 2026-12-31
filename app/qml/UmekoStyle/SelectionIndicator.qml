import QtQuick
import QtQuick.Controls.impl

Item {
    id: root
    property int checkState: Qt.Unchecked
    property bool radio: false
    property bool round: false
    property bool pressed: false
    property bool hovered: false
    property bool focused: false
    property real uiScale: SurfaceStyle.uiScale
    property color tone: enabled ? SurfaceStyle.accent : SurfaceStyle.colors.iconMuted
    property color markColor: SurfaceStyle.accentMark
    readonly property bool selected: checkState !== Qt.Unchecked
    readonly property bool active: enabled && (hovered || pressed)
    readonly property color selectedFill: active ? Qt.tint(tone, pressed ? SurfaceStyle.pressTint : SurfaceStyle.hoverTint) : tone
    readonly property real corner: radio || round ? width / 2 : 5 * uiScale
    objectName: radio ? "umekoRadioIndicator" : "umekoCheckIndicator"
    implicitWidth: Math.round(18 * uiScale)
    implicitHeight: implicitWidth

    Rectangle {
        anchors.fill: parent
        anchors.margins: -3
        visible: root.focused
        radius: root.corner + 3
        color: "transparent"
        border.width: 2
        border.color: Qt.alpha(root.tone, 0.75)
    }
    Rectangle {
        anchors.fill: parent
        radius: root.corner
        antialiasing: true
        color: root.selected ? root.selectedFill
             : root.active ? Qt.alpha(root.tone, root.pressed ? 0.16 : 0.07) : "transparent"
        border.width: root.selected ? 0 : 1
        border.color: root.active ? root.tone : SurfaceStyle.outline
    }
    Rectangle {
        anchors.centerIn: parent
        visible: root.radio && root.selected
        width: Math.round(8 * root.uiScale)
        height: width
        radius: width / 2
        color: root.markColor
    }
    IconImage {
        anchors.centerIn: parent
        visible: !root.radio && root.checkState === Qt.Checked
        width: Math.round(16 * root.uiScale)
        height: width
        sourceSize: Qt.size(32, 32)
        source: "../../icons/control-check.svg"
        color: root.markColor
    }
    Rectangle {
        anchors.centerIn: parent
        visible: !root.radio && root.checkState === Qt.PartiallyChecked
        width: Math.round(10 * root.uiScale)
        height: Math.round(2 * root.uiScale)
        radius: height / 2
        color: root.markColor
    }
}
