import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: review
    objectName: "workbenchReview"
    parent: Overlay.overlay
    anchors.centerIn: parent
    modal: true; dim: true; focus: true; padding: 24
    closePolicy: Popup.CloseOnEscape
    width: Math.min(540, parent.width - 40)
    height: Math.min(parent.height - 40, info.implicitHeight + 172)
    readonly property var dataRow: backend.workbenches.review
    readonly property bool plain: !!dataRow.plain
    readonly property bool english: backend.language === "en"
    property bool approved: false
    onClosed: backend.workbenches.confirm(approved)
    Overlay.modal: Rectangle { color: "#660b1324" }
    background: Rectangle { radius: 18; color: Theme.surface; border.color: Theme.line }
    contentItem: ColumnLayout {
        spacing: 14
        Text {
            Layout.fillWidth: true; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(18); font.weight: Font.DemiBold
            textFormat: Text.PlainText; elide: Text.ElideRight
            text: (review.dataRow.update ? (review.english ? "Update " : "更新工作台 · ") : (review.english ? "Import " : "导入工作台 · ")) + (review.dataRow.name || "")
        }
        Flickable {
            id: scroll
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true
            contentWidth: width; contentHeight: info.implicitHeight
            ScrollBar.vertical: ScrollBar {}
            Column {
                id: info; width: scroll.width - 10; spacing: 12
                Text {
                    width: parent.width; wrapMode: Text.Wrap; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    text: review.plain ? (review.dataRow.id === "builder"
                        ? (review.english ? "These shortcuts open the workbench builder." : "这些快捷任务会打开搭建工作台的对话。")
                        : (review.english ? "Each shortcut starts a new chat with the message below." : "点击快捷任务会新建对话，并发送对应的开场白。"))
                        : review.english ? "Only install trusted code. QML pages and MCP servers can run with your local account’s permissions. The lists below configure the chat, not a sandbox."
                        : "请只安装你信任的代码。QML 页面和 MCP 服务可使用当前用户的本机权限。以下配置只限定会话能力，无法隔离本机代码。"
                }
                Repeater {
                    model: review.plain ? [] : [[review.english ? "Source" : "来源", [review.dataRow.source || ""]],
                            [review.english ? "Tools" : "工具", review.dataRow.tools],
                            ["MCP", review.dataRow.servers], [review.english ? "Skills" : "技能", review.dataRow.skills],
                            ["Widget", review.dataRow.widgets]]
                    Column {
                        required property var modelData
                        width: info.width; spacing: 3
                        Text { text: modelData[0]; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.muted }
                        Text {
                            width: parent.width; text: (modelData[1] || []).join("  ·  ") || "—"; textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink
                        }
                    }
                }
                Text {
                    visible: !!text; width: parent.width; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.muted
                    text: [review.dataRow.description, review.dataRow.role].filter(Boolean).join("\n")
                }
                Repeater {
                    model: review.dataRow.tasks || []
                    Column {
                        required property var modelData
                        width: info.width; spacing: 5
                        Text {
                            width: parent.width; wrapMode: Text.Wrap; text: modelData.name; textFormat: Text.PlainText
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold; color: Theme.ink
                        }
                        Text {
                            width: parent.width; wrapMode: Text.Wrap; text: modelData.prompt; textFormat: Text.PlainText
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.muted
                        }
                    }
                }
            }
        }
        RowLayout {
            Layout.alignment: Qt.AlignRight
            ActionButton { text: review.english ? "Cancel" : "取消"; quiet: true; onClicked: review.close() }
            ActionButton {
                objectName: "workbenchTrust"; primary: true
                text: review.plain ? (review.dataRow.update ? (review.english ? "Update card" : "更新卡片")
                    : (review.english ? "Add card" : "添加卡片")) : (review.english ? "Trust and install" : "信任并安装")
                onClicked: { review.approved = true; review.close() }
            }
        }
    }
}
