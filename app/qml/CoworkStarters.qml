import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: root
    objectName: "coworkStarters"
    signal selected(string text)
    spacing: Theme.control(8)
    readonly property var questions: backend.cowork.starters
    readonly property bool compact: width < questions.length * Theme.control(135)
    readonly property var icons: ({
        study: ["clock", "bulb", "edit"],
        office: ["file-word", "file-spreadsheet", "file-presentation"],
        papers: ["globe", "file-pdf", "file-text"],
        ocr: ["eye", "file-table", "layers"],
        knowledge: ["folder", "bulb", "layers"],
        media: ["image", "layout", "video"],
        data: ["file-database", "search", "cowork-data"],
        briefing: ["cowork-briefing", "layers", "search"]
    })[backend.cowork.study.workspaceType] || ["chat", "bulb", "spark"]

    Repeater {
        model: root.questions
        Button {
            id: chip
            required property int index
            required property string modelData
            objectName: "coworkStarter" + index
            text: modelData
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.minimumWidth: 0
            Layout.preferredHeight: Theme.control(root.compact ? 44 : 36)
            padding: 0
            hoverEnabled: true
            Accessible.name: text
            onClicked: root.selected(text)
            HoverHandler { cursorShape: Qt.PointingHandCursor }
            HoverTip { active: chip.hovered && label.truncated; text: chip.text }
            background: Rectangle {
                radius: Theme.control(11)
                color: chip.down || chip.hovered ? Theme.accentBg : Theme.surface
                border.color: chip.visualFocus || chip.hovered ? Theme.accent : Theme.line
            }
            contentItem: Item {
                Row {
                    anchors.centerIn: parent
                    spacing: 6
                    Glyph {
                        id: symbol
                        visible: !root.compact
                        anchors.verticalCenter: parent.verticalCenter
                        name: root.icons[chip.index] || "chat"
                        color: Theme.accent
                        width: Theme.icon(16); height: width
                    }
                    Text {
                        id: label
                        anchors.verticalCenter: parent.verticalCenter
                        width: Math.min(implicitWidth, Math.max(1, chip.width - (root.compact ? 12 : symbol.width + 24)))
                        text: chip.text; textFormat: Text.PlainText
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                        color: chip.hovered || chip.down ? Theme.accent : Theme.ink
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: root.compact ? Text.Wrap : Text.NoWrap
                        maximumLineCount: root.compact ? 2 : 1
                        elide: Text.ElideRight
                    }
                }
            }
        }
    }
}
