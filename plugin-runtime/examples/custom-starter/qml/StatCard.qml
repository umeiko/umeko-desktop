import QtQuick
import QtQuick.Layouts

Rectangle {
    property var colors: ({})
    property string label: ""
    property string value: ""
    radius: 10
    color: colors.bg || "#f5f5f5"
    border.color: colors.line || "#dddddd"
    implicitHeight: body.implicitHeight + 20

    ColumnLayout {
        id: body
        anchors { fill: parent; margins: 10 }
        spacing: 4
        Text {
            text: label
            color: colors.muted || "#666666"
            font.pixelSize: 11
            textFormat: Text.PlainText
        }
        Text {
            text: value
            color: colors.ink || "#111111"
            font.pixelSize: 13
            font.bold: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            Layout.fillWidth: true
        }
    }
}
