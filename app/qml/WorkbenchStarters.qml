import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Grid {
    id: gallery
    required property var boards
    required property var expanded
    required property var colors
    required property string search
    readonly property bool english: backend.language === "en"
    readonly property bool searching: search.length > 0
    readonly property int count: results.count
    readonly property bool allFolded: !boards.some(b => expanded.includes(b.key))
    signal enter(var board)
    signal run(var board, string action)
    signal toggle(var keys)
    signal customize(var board)

    function matches(row) {
        if (!row) return false
        const extra = row.id === "team" ? " 多智能体协同 协作 分工 子智能体 team multi-agent subagents" : ""
        return (row.name + " " + row.description + extra).toLowerCase().includes(search)
    }

    columns: width >= (english ? 1080 : 946) && count !== 4 ? 3 : width >= (english ? 675 : 592) ? 2 : 1
    columnSpacing: width >= 870 ? 34 : 16; rowSpacing: 14
    Repeater {
        id: results
        model: gallery.boards.filter(b => gallery.matches(b) || b.tasks.some(t => gallery.matches(t))
                                     || gallery.matches(b.team))
        delegate: Rectangle {
            id: card
            required property var modelData
            readonly property color accent: gallery.colors[modelData.style]
            readonly property bool folded: !gallery.searching && !gallery.expanded.includes(modelData.key)
            readonly property string suffix: (modelData.url ? "package_" : "") + modelData.id
            objectName: "workbenchTile_" + suffix
            readonly property var tasks: {
                if (card.folded) return []
                const team = modelData.team
                const base = gallery.searching ? modelData.tasks : modelData.tasks.slice(0, team ? 3 : 4)
                const all = team ? base.concat([team]) : base
                return gallery.matches(modelData) ? all : all.filter(t => gallery.matches(t))
            }
            width: (gallery.width + gallery.columnSpacing) / gallery.columns - gallery.columnSpacing
            height: body.height + (tasks.length ? 10 : 0)
            radius: 14
            color: head.hovered || head.visualFocus ? Theme.hover : "transparent"
            border.color: head.visualFocus ? accent : tasks.length ? Theme.line : "transparent"
            Behavior on color { ColorAnimation { duration: 130 } }
            Column {
                id: body
                x: 10; width: parent.width - 20
                RowLayout {
                    width: parent.width; spacing: 5
                    AbstractButton {
                        id: head
                        objectName: card.modelData.url || card.modelData.id === "builder" ? "workbenchCard_" + card.modelData.id : "workbenchStarter_" + card.modelData.id
                        Layout.fillWidth: true; Layout.minimumWidth: 0
                        implicitHeight: Math.max(82, intro.implicitHeight + 22)
                        padding: 0; hoverEnabled: true
                        Accessible.name: card.modelData.name
                        Accessible.description: card.modelData.description
                        onClicked: gallery.enter(card.modelData)
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: null
                        contentItem: RowLayout {
                            spacing: 14
                            Rectangle {
                                implicitWidth: 48; implicitHeight: 48; radius: 13
                                color: Qt.alpha(card.accent, Theme.dark ? .13 : .045)
                                border.color: Qt.alpha(card.accent, .09)
                                Image {
                                    anchors.centerIn: parent
                                    width: 38; height: 36
                                    source: card.modelData.cover || ("workbench/" + card.modelData.style + ".svg")
                                    sourceSize: Qt.size(120, 102)
                                    asynchronous: !!card.modelData.cover; fillMode: Image.PreserveAspectFit
                                }
                            }
                            ColumnLayout {
                                id: intro
                                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 6
                                Text {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                    text: card.modelData.name; textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.ink
                                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(15); font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                    text: card.modelData.description; visible: !!text; textFormat: Text.PlainText
                                    elide: Text.ElideRight; color: Theme.muted
                                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                }
                            }
                        }
                    }
                    ActionButton {
                        Layout.preferredHeight: 30; Layout.preferredWidth: gallery.english ? 56 : 48
                        objectName: "allTasks_" + card.suffix
                        text: gallery.english ? "Open" : "打开"
                        hint: gallery.english ? "Open full size" : "放大查看"
                        onClicked: gallery.enter(card.modelData)
                    }
                    ActionButton {
                        visible: card.tasks.length > 0 && card.width > 330
                        objectName: "customize_" + card.suffix
                        glyph: "edit"; quiet: true; Layout.preferredWidth: 28; Layout.preferredHeight: 30
                        hint: gallery.english ? "Customize card" : "自定义卡片"
                        Accessible.name: hint
                        onClicked: gallery.customize(card.modelData)
                    }
                    ActionButton {
                        objectName: "fold_" + card.suffix
                        visible: !gallery.searching && (card.modelData.tasks.length > 0 || !!card.modelData.team)
                        glyph: card.folded ? "chevron-down" : "chevron-up"
                        quiet: true; Layout.preferredWidth: 28; Layout.preferredHeight: 30
                        hint: card.folded ? (gallery.english ? "Expand" : "展开任务") : (gallery.english ? "Collapse" : "收起任务")
                        Accessible.name: hint
                        onClicked: gallery.toggle(card.folded ? gallery.expanded.concat([card.modelData.key])
                                                               : gallery.expanded.filter(k => k !== card.modelData.key))
                    }
                }
                Repeater {
                    model: card.tasks
                    delegate: WorkbenchTask {
                        required property var modelData
                        objectName: "quickTask_" + card.suffix + "_" + modelData.id
                        task: modelData; compact: true; width: parent.width; accent: card.accent
                        onClicked: gallery.run(card.modelData, modelData.id)
                    }
                }
            }
        }
    }
}
