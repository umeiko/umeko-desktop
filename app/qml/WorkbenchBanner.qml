import QtQuick

Rectangle {
    id: banner
    readonly property bool english: backend.language === "en"
    readonly property bool compact: width < (english ? 700 : 590)
    implicitHeight: Math.max(compact ? 124 : 160, copy.height + 50)
    radius: 18
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: Theme.dark ? "#162544" : "#eaf4ff" }
        GradientStop { position: 0.55; color: Theme.dark ? "#163963" : "#def1ff" }
        GradientStop { position: 1; color: Theme.dark ? "#332e63" : "#d7edff" }
    }
    Image {
        id: art
        anchors.right: parent.right; anchors.rightMargin: banner.compact ? 0 : parent.width * .045
        anchors.verticalCenter: parent.verticalCenter
        source: "workbench/welcome.svg"
        sourceSize: Qt.size(960, 368)
        width: Math.min(parent.width * (banner.compact ? .36 : .40), parent.height * 2.28)
        height: parent.height; fillMode: Image.PreserveAspectFit
        visible: parent.width > 380
    }
    Column {
        id: copy
        anchors.left: parent.left; anchors.leftMargin: Math.min(44, parent.width * .055)
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width - anchors.leftMargin * 2 - (art.visible ? art.width * .89 : 0)
        spacing: 12
        Text {
            width: parent.width; wrapMode: Text.Wrap
            text: banner.english ? "What would you like to do?" : "今天想做点什么？"
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(banner.compact ? 21 : 26); font.weight: Font.Bold
            color: Theme.dark ? "#f1f7ff" : "#123b88"
        }
        Text {
            width: parent.width; wrapMode: Text.Wrap; lineHeight: 1.2
            text: banner.english ? "Choose a workbench and I’ll walk you through it." : "选一个工作台，我来带你一步步完成。"
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(14)
            color: Theme.dark ? "#bedaff" : "#426699"
        }
    }
}
