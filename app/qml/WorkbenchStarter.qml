import QtQuick
import QtQuick.Controls

Flickable {
    id: page
    required property var board
    readonly property bool studio: board.id === "builder"
    required property color accent
    signal run(string action)
    objectName: "starterPage"
    contentWidth: width; contentHeight: Math.max(height, body.height + 36)
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    Column {
        id: body
        width: Math.min(850, page.width - (page.width < 660 ? 32 : 72))
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.max(12, (page.height - height) * .4); spacing: page.height < 625 ? 14 : 18
        Rectangle {
            id: banner
            readonly property bool compact: width < 560 || page.height < 625
            readonly property color glow: page.board.style === "office" ? "#39dfba"
                : page.board.style === "finance" ? "#ffbd56"
                : page.board.style === "builder" ? "#dd92ff" : "#65cfff"
            width: parent.width; height: Math.max(compact ? 118 : 154, copy.height + 40)
            radius: 22
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Qt.tint(Theme.surface, Qt.alpha(page.accent, Theme.dark ? .18 : .08)) }
                GradientStop { position: .72; color: Qt.tint(Theme.surface, Qt.alpha(banner.glow, Theme.dark ? .21 : .29)) }
                GradientStop { position: 1; color: Qt.tint(Theme.surface, Qt.alpha(page.accent, Theme.dark ? .24 : .18)) }
            }
            Column {
                id: copy
                x: Math.min(38, parent.width * .055)
                width: parent.width - x * 2 - (scene.visible ? scene.width : 0)
                anchors.verticalCenter: parent.verticalCenter; spacing: 10
                Text {
                    width: parent.width; text: page.board.name; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    color: Qt.tint(Theme.ink, Qt.alpha(page.accent, .5))
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(banner.compact ? 22 : 28); font.weight: Font.Bold
                }
                Text {
                    width: parent.width; wrapMode: Text.Wrap; lineHeight: 1.2; textFormat: Text.PlainText
                    text: page.board.description || (backend.language === "en" ? "Pick a task or tell me what you need below." : "选一个任务，也可以直接在下方告诉我你的想法。")
                    color: Qt.tint(Theme.ink, Qt.alpha(page.accent, .65))
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(14)
                }
            }
            Item {
                id: scene
                anchors.right: parent.right; anchors.rightMargin: copy.x
                anchors.verticalCenter: parent.verticalCenter
                visible: banner.width >= 365
                width: Math.min(banner.width * .34, banner.compact ? 206 : 270)
                height: Math.min(banner.height, width * .85, Math.max(118, width * .6))
                Rectangle {
                    anchors.centerIn: parent
                    width: parent.height * .94; height: width; radius: width / 2
                    color: Qt.alpha("white", Theme.dark ? .06 : .28)
                    border.color: Qt.alpha("white", Theme.dark ? .17 : .62)
                }
                Image {
                    anchors.centerIn: parent
                    height: parent.height; width: height * 1.17
                    source: page.board.cover || ("workbench/" + page.board.style + ".svg")
                    fillMode: Image.PreserveAspectFit; asynchronous: !!page.board.cover
                    sourceSize: Qt.size(384, 328)
                }
                Repeater {
                    model: scene.width >= 195 ? 2 : 0
                    delegate: Rectangle {
                        required property int index
                        width: scene.height * (index ? .21 : .25); height: width; radius: width * .3
                        x: index ? scene.width - width : 0
                        y: scene.height * (index ? .55 : .21)
                        rotation: index ? 12 : -12
                        color: Qt.alpha(Theme.surface, Theme.dark ? .63 : .8)
                        border.color: Qt.alpha("white", Theme.dark ? .18 : .8)
                        Glyph {
                            anchors.centerIn: parent; width: parent.width * .6; height: width
                            name: page.board.tasks?.[parent.index]?.icon || "spark"
                            color: page.accent
                        }
                    }
                }
            }
        }
        WorkbenchTask {
            visible: !!page.board.team
            objectName: page.studio ? "build_team" : "starterTask_team"
            width: parent.width; accent: page.accent; task: page.board.team
            onClicked: page.run("team")
        }
        Grid {
            id: choices
            width: parent.width; columns: width < 620 ? 1 : 2; spacing: 14
            Repeater {
                model: page.board.tasks
                delegate: WorkbenchTask {
                    required property var modelData
                    objectName: (page.studio ? "build_" : "starterTask_") + modelData.id
                    width: (choices.width + choices.spacing) / choices.columns - choices.spacing
                    accent: page.accent; task: modelData
                    onClicked: page.run(modelData.id)
                }
            }
        }
    }
}
