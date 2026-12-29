import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Flickable {
    id: studio
    required property var sdk
    objectName: "workbenchStudio"
    readonly property bool english: sdk.language === "en"
    contentWidth: width; contentHeight: Math.max(height, body.height + 40)
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    Column {
        id: body
        width: Math.min(760, parent.width - 48); anchors.horizontalCenter: parent.horizontalCenter
        y: Math.max(16, (studio.height - height) * 0.42); spacing: 14
        Rectangle {
            width: 62; height: width; radius: 19; color: Theme.accentBg; anchors.horizontalCenter: parent.horizontalCenter
            WorkbenchMark { width: 32; height: width; anchors.centerIn: parent }
        }
        Text {
            width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
            text: studio.english ? "What would you like to build?" : "今天想搭建什么？"
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(26); font.weight: Font.DemiBold; color: Theme.ink
        }
        Text {
            width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
            text: studio.english ? "Choose a starting point or describe your workflow below." : "选择一个起点，或在下方直接描述你的工作流程。"
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); color: Theme.muted
        }
        Item { width: 1; height: 6 }
        Grid {
            id: choices
            width: parent.width; columns: width < 570 ? 1 : 2; spacing: 16
            Repeater {
                model: [
                    {key:"workbench", label:studio.english ? "Build a workbench" : "搭建工作台",
                     note:studio.english ? "Design a native page with actions, tools, skills and Widgets." : "定制页面、快捷任务、技能和侧栏 Widget。"},
                    {key:"cowork", label:studio.english ? "Create a Cowork scenario" : "搭建协同办公场景",
                     note:studio.english ? "Define an assistant’s role, reference materials and deliverables." : "创建专属助手，设定角色分工、参考资料和交付要求。"}]
                delegate: AbstractButton {
                    id: tile
                    required property var modelData
                    readonly property bool first: modelData.key === "workbench"
                    objectName: "build_" + modelData.key
                    width: (choices.width + choices.spacing) / choices.columns - choices.spacing
                    height: Math.max(164, details.implicitHeight + 40)
                    padding: 20; hoverEnabled: true
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    Accessible.name: modelData.label; onClicked: studio.sdk.run(modelData.key)
                    background: Rectangle {
                        color: tile.hovered ? Theme.hover : Theme.surface
                        border.color: tile.hovered ? Theme.accent : Theme.line; radius: 17
                    }
                    contentItem: ColumnLayout {
                        id: details; spacing: 10
                        RowLayout {
                            Layout.fillWidth: true
                            Rectangle {
                                width: 38; height: width; radius: 11; color: tile.first ? "#1d3679fb" : "#1d9460f5"
                                Glyph { name: tile.first ? "grid" : "cowork-mode"; anchors.centerIn: parent; color: tile.first ? "#4685ff" : "#9365f9" }
                            }
                            Item { Layout.fillWidth: true }
                            Glyph { name: "arrow-up"; rotation: 45; color: tile.hovered ? Theme.accent : Theme.iconMuted; width: 18; height: width }
                        }
                        Text {
                            Layout.fillWidth: true; color: Theme.ink; font.family: Theme.fontFamily; font.weight: Font.DemiBold
                            font.pixelSize: Theme.font(16); text: tile.modelData.label; wrapMode: Text.Wrap
                        }
                        Text {
                            Layout.fillWidth: true; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                            text: tile.modelData.note; wrapMode: Text.Wrap; lineHeight: 1.25
                        }
                    }
                }
            }
        }
    }
}
