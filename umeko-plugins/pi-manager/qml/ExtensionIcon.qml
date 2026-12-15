import QtQuick
import QtQuick.Controls.impl
Rectangle {
    required property var colors
    property string iconName: "package"
    width: 40; height: width; radius: width/5
    color: colors.accentBg
    IconImage {
        visible:parent.iconName==="code";anchors.fill:parent;source:"assets/pi.svg";color:parent.colors.muted;sourceSize:Qt.size(80,80)
    }
    IconImage {
        visible:parent.iconName!=="code"
        anchors.centerIn: parent
        width: Math.round(parent.width*.58); height: width
        source: "assets/extensions/" + (["codemode","tool-search","mcp","chatbox","umeko-control","background-jobs","subagents"].indexOf(parent.iconName)>=0 ? parent.iconName : "package") + ".svg"
        fillMode: Image.PreserveAspectFit
        sourceSize: width > 0 && height > 0 ? Qt.size(width, height) : Qt.size(64, 64)
        opacity: enabled ? 0.9 : 0.4
        color: parent.colors.accent
    }
}
