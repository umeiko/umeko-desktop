import QtQuick
import QtQuick.Window as Native
import QtQuick.Controls.Basic
import QtQuick.Layouts

Native.Window {
    id: root
    required property var sdk
    objectName: "standaloneWindowDemoView"
    title: qsTr("Standalone window demo")
    width: 440
    height: 235
    minimumWidth: 330
    minimumHeight: 180
    color: sdk.colors.bg || "#ffffff"
    property string request: ""
    property string message: ""
    property bool boundToChat: true
    property string lastUpdate: ""
    function refresh() { request = sdk.call("read", {}) }
    Component.onCompleted: refresh()
    Connections {
        target: root.sdk
        function onResponse(key, reply) {
            if (key === root.request && reply.ok) {
                root.message = reply.result.message
                root.boundToChat = reply.result.boundToChat
            }
        }
        function onEvent(topic, data) {
            if (topic === "demo.updated") root.lastUpdate = data.message || ""
        }
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 26
        spacing: 12
        Label { text: root.title; font.pixelSize: 20; color: root.sdk.colors.ink || "#202020" }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: root.message
            color: root.sdk.colors.ink || "#202020"
        }
        Item { Layout.fillHeight: true }
        Button { text: qsTr("Refresh sample"); onClicked: root.refresh() }
    }
}
