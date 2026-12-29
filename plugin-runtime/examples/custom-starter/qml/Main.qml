import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "style.js" as Style

Rectangle {
    id: root
    objectName: "customStarterPage"
    required property var sdk
    color: sdk.colors.surface

    property string pendingId: ""
    property string statusValue: ""
    property int callCount: 0

    function refresh() {
        pendingId = sdk.call("status", {})
    }

    Component.onCompleted: refresh()

    Connections {
        target: sdk
        function onResponse(id, value) {
            if (id !== root.pendingId) return
            if (value.ok && value.result) {
                root.callCount = Number(value.result.calls || 0)
                root.statusValue = (value.result.greeting || "") + " · #" + root.callCount
            } else {
                root.statusValue = value.error || "Error"
            }
        }
    }

    ColumnLayout {
        anchors { fill: parent; margins: 16 }
        spacing: 12

        Text {
            text: Style.formatHeader(root.sdk.config.greeting || "Custom Widget", root.sdk.uiRevision || 0)
            color: root.sdk.colors.ink
            font.family: root.sdk.theme ? root.sdk.theme.fontFamily : ""
            font.pixelSize: root.sdk.theme ? root.sdk.theme.font(15) : 15
            font.bold: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            Layout.fillWidth: true
        }

        StatCard {
            Layout.fillWidth: true
            colors: root.sdk.colors
            label: root.sdk.language === "en" ? "Worker Response" : "后台进程状态"
            value: root.statusValue || (root.sdk.language === "en" ? "Loading…" : "正在加载…")
        }

        Button {
            text: root.sdk.language === "en" ? "Call Backend" : "调用后台方法"
            onClicked: root.refresh()
        }

        Item { Layout.fillHeight: true }
    }
}
