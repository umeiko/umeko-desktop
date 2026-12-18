import QtQuick
import QtQuick.Controls

Item {
    required property var sdk
    objectName: "standaloneWindowDemoPanel"
    readonly property bool windowSupported: sdk.canOpenWindow === true && typeof sdk.openWindow === "function"
    Label {
        anchors.centerIn: parent
        width: parent.width - 24
        visible: !parent.windowSupported
        wrapMode: Text.WordWrap
        horizontalAlignment: Text.AlignHCenter
        text: qsTr("This Umeko host does not support standalone Widget windows.")
    }
    Button {
        objectName: "standaloneWindowDemoOpen"
        anchors.centerIn: parent
        text: qsTr("Open sample window")
        visible: parent.windowSupported
        enabled: sdk.active && parent.windowSupported
        onClicked: if (parent.windowSupported) sdk.openWindow()
    }
}
