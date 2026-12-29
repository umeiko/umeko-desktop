import QtQuick

Rectangle {
    id: banner
    property bool english: backend.language === "en"
    implicitHeight: Math.max(180, copy.height + 60)
    radius: 22
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: Theme.dark ? "#1b2c48" : "#e5f3ff" }
        GradientStop { position: 0.7; color: Theme.dark ? "#1c395a" : "#d7efff" }
        GradientStop { position: 1; color: Theme.dark ? "#2c355c" : "#e2e9ff" }
    }
    Column {
        id: copy
        anchors.left: parent.left; anchors.leftMargin: Math.min(44, parent.width * 0.06)
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width - anchors.leftMargin * 2 - (art.visible ? art.width : 0)
        spacing: 11
        Text {
            width: parent.width; wrapMode: Text.Wrap
            text: banner.english ? "A workbench of your own" : "定制你的专属工作台"
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(banner.width < 700 ? 23 : 28); font.weight: Font.Bold
            color: Theme.dark ? "#b4d9ff" : "#1558c9"
        }
        Text {
            width: parent.width; wrapMode: Text.Wrap
            text: banner.english ? "Keep tools, skills and Widgets together for each task." : "把常用的工具、技能和 Widget 组合在一起。"
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(14)
            color: Theme.dark ? "#95bce4" : "#4376b7"
        }
    }
    Item {
        id: art
        visible: banner.width > (banner.english ? 740 : 620)
        width: 254; height: 164
        anchors.verticalCenter: parent.verticalCenter; anchors.right: parent.right
        anchors.rightMargin: Math.max(14, banner.width * 0.055)
        Canvas {
            anchors.fill: parent; anchors.leftMargin: -50; anchors.rightMargin: -12
            onPaint: {
                const ctx = getContext("2d")
                ctx.fillStyle = "rgba(255,255,255,0.6)"
                for (let y = 8; y < height; y += 16)
                    for (let x = 6; x < width; x += 16) ctx.fillRect(x,y,2,2)
            }
        }
        Rectangle {
            x: 58; y: 33; width: 160; height: 106; radius: 14; rotation: 10
            color: "#6684ff"; opacity: 0.32
        }
        Rectangle {
            x: 40; y: 26; width: 164; height: 108; radius: 14; rotation: -6
            border.color: "#ffffff"; border.width: 2
            gradient: Gradient {
                GradientStop { position: 0; color: "#ffffff" }
                GradientStop { position: 1; color: "#e8f3ff" }
            }
            WorkbenchMark { x: 16; y: 15; width: 27; height: 27 }
            Rectangle { x: 54; y: 18; width: 70; height: 7; radius: 4; color: "#779ef9" }
            Rectangle { x: 54; y: 32; width: 90; height: 5; radius: 3; color: "#c1d4ff" }
            Row {
                x: 15; y: 54; spacing: 7
                Repeater {
                    model: ["#cef1ff", "#d5e4ff", "#e2e1ff"]
                    Rectangle { width: 40; height: 38; color: modelData; radius: 8 }
                }
            }
        }
        Repeater {
            model: ["code", "layers", "puzzle"]
            Item {
                required property int index
                required property string modelData
                x: [6, 187, 120][index]; y: [66, 50, 102][index]
                width: 47; height: width; rotation: [8, 10, -6][index]
                Rectangle { anchors.fill: parent; anchors.topMargin: 4; anchors.bottomMargin: -4; radius: 13; color: "#20538dfb" }
                Rectangle {
                    anchors.fill: parent; radius: 13
                    color: ["#ffffff","#407cff","#ffffff"][index]
                    Glyph { anchors.centerIn: parent; width: 23; height: width; name: modelData; color: ["#287df7","white","#805def"][index] }
                }
            }
        }
    }
}
