import QtQuick
import QtQuick.Layouts

RowLayout {
    id: root
    required property string title
    required property string artwork
    required property string closeName
    property int titlePixelSize: Theme.font(17)
    property string subtitle: ""
    property color tint: Theme.accent
    signal dismissed()
    spacing: 12

    Rectangle {
        implicitWidth: Theme.control(42)
        implicitHeight: implicitWidth
        radius: 10
        color: Qt.alpha(root.tint, Theme.dark ? 0.16 : 0.08)
        StyledIcon {
            anchors.centerIn: parent
            assetName: root.artwork
            width: Theme.control(22); height: width
            tint: root.tint
        }
    }
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 3
        Text {
            Layout.fillWidth: true
            text: root.title
            color: Theme.ink
            font.family: Theme.fontFamily
            font.pixelSize: root.titlePixelSize
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }
        Text {
            Layout.fillWidth: true
            visible: !!text
            text: root.subtitle
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
            wrapMode: Text.Wrap
        }
    }
    ActionButton {
        objectName: root.closeName
        implicitWidth: Theme.control(32)
        implicitHeight: implicitWidth
        glyph: "x"
        quiet: true
        Accessible.name: I18n.t("关闭")
        onClicked: root.dismissed()
    }
}
