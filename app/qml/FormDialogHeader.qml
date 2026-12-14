import QtQuick
import QtQuick.Layouts

RowLayout {
    id: root
    required property string title
    required property string artwork
    required property string closeName
    property string subtitle: ""
    property color tint: Theme.accent
    signal dismissed()
    spacing: 12

    Rectangle {
        implicitWidth: Theme.control(42)
        implicitHeight: implicitWidth
        radius: width * .3
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.alpha(root.tint, Theme.dark ? .20 : .075) }
            GradientStop { position: 1; color: Qt.alpha(root.tint, Theme.dark ? .12 : .14) }
        }
        border.color: Qt.alpha(root.tint, .14)
        Image {
            anchors.centerIn: parent
            source: "../icons/" + root.artwork + ".svg"
            width: Theme.control(28); height: width
            sourceSize: Qt.size(width, height)
            fillMode: Image.PreserveAspectFit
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
            font.pixelSize: Theme.font(17)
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
