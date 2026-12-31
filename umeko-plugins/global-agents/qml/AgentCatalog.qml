import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../../app/qml" as Umeko

ColumnLayout {
    id: catalog
    required property var host
    required property bool skills
    property alias actions: buttons.data
    property var collapsed: []
    property var collapsedMatches: []
    readonly property bool filtering: !!query || onlySelected.checked
    readonly property var c: host.c
    readonly property real unit: host.sdk.scale
    readonly property string query: search.text.trim().toLowerCase()
    readonly property string prefix: skills ? "globalAgentSkill" : "globalAgentTool"
    readonly property var matchingTools: skills ? [] : list.model.filter(row => !row.heading && !row.automatic)
    spacing: 8 * unit

    function description(row) {
        return skills ? host.skillDescription(row) : row.description || ""
    }
    function selected(row) {
        if (skills) return host.chosenSkills.includes(row.id)
        return row.automatic ? host.activeAutomaticTools.includes(row.id) : host.chosenTools.includes(row.id)
    }
    function group(key, title, rows) {
        const matches = rows.filter(row => (!onlySelected.checked || (!row.automatic && selected(row)))
            && (!query || [row.name, row.id, description(row)].join(" ").toLowerCase().includes(query)))
        if (!matches.length) return []
        const expanded = !(filtering ? collapsedMatches : collapsed).includes(key)
        const header = {heading: true, key, title, count: matches.length, expanded}
        return [header].concat(expanded ? matches : [])
    }
    function outline() {
        if (skills) {
            const imported = host.skillCatalog.filter(row => row.source !== "builtin")
            const builtins = host.skillCatalog.filter(row => row.source === "builtin")
            return group("imported", Umeko.I18n.t("已导入"), imported)
                .concat(group("builtin", Umeko.I18n.t("内置"), builtins))
        }
        return group("native", Umeko.I18n.t("可选工具"), host.nativeToolCatalog)
            .concat(group("managed", Umeko.I18n.t("系统管理"), host.automaticToolCatalog.concat(host.widgetToolCatalog)))
    }
    function reset() {
        search.clear()
        onlySelected.checked = false
        collapsed = []
        collapsedMatches = []
        list.positionViewAtBeginning()
    }
    function revealMatches() {
        collapsedMatches = []
        list.positionViewAtBeginning()
    }
    onQueryChanged: revealMatches()

    RowLayout {
        Layout.fillWidth: true
        spacing: 10 * catalog.unit
        TextField {
            id: search
            objectName: catalog.prefix + "Search"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            implicitHeight: Math.max(38, 38 * catalog.unit)
            leftPadding: 36 * catalog.unit
            rightPadding: clearSearch.visible ? clearSearch.width + 6 : 10
            placeholderText: catalog.skills ? Umeko.I18n.t("搜索 Skills") : Umeko.I18n.t("搜索工具")
            Accessible.name: placeholderText
            color: catalog.c.ink
            placeholderTextColor: catalog.c.muted
            font.pixelSize: 13 * catalog.unit
            background: Rectangle {
                radius: 8
                color: catalog.c.surface
                border.color: search.activeFocus ? catalog.c.accent : catalog.c.line
            }
            Umeko.Glyph {
                anchors.verticalCenter: parent.verticalCenter
                x: 12 * catalog.unit
                width: 15 * catalog.unit; height: width
                name: "search"; color: catalog.c.muted
            }
            Umeko.ActionButton {
                id: clearSearch
                objectName: catalog.prefix + "ClearSearch"
                visible: !!search.text
                anchors.right: parent.right; anchors.rightMargin: 4
                anchors.verticalCenter: parent.verticalCenter
                width: 28 * catalog.unit; height: width
                glyph: "x"; quiet: true
                Accessible.name: Umeko.I18n.t("清空搜索")
                onClicked: { search.clear(); search.forceActiveFocus() }
            }
        }
        CheckBox {
            id: onlySelected
            objectName: catalog.prefix + "SelectedOnly"
            text: Umeko.I18n.t("仅看已选")
            font.pixelSize: 12 * catalog.unit
            onToggled: catalog.revealMatches()
        }
        RowLayout { id: buttons; spacing: 8 * catalog.unit }
        Umeko.HelpButton {
            help: catalog.skills ? Umeko.I18n.t("仅对这个全局智能体启用")
                : Umeko.I18n.t("勾选要启用的 Pi 原生工具。灰色项由宿主管理，勾选表示当前可用。")
        }
    }
    ListView {
        id: list
        objectName: catalog.prefix + "sList"
        Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
        clip: true
        ScrollBar.vertical: ScrollBar {}
        model: catalog.outline()
        delegate: Loader {
            required property var modelData
            width: list.width - 8 * catalog.unit
            height: (modelData.heading ? 30 : 29) * catalog.unit
            sourceComponent: modelData.heading ? headingDelegate : entryDelegate
        }
        Text {
            anchors.centerIn: parent
            visible: !list.count
            text: catalog.skills && catalog.host.skillWorking ? Umeko.I18n.t("正在加载…")
                : catalog.skills && !catalog.host.skillCatalog.length ? Umeko.I18n.t("暂无 Skills") : Umeko.I18n.t("没有匹配项")
            color: catalog.c.muted; font.pixelSize: 13 * catalog.unit
        }
    }

    Component {
        id: headingDelegate
        Button {
            id: heading
            readonly property var section: parent.modelData
            objectName: catalog.prefix + "Group_" + section.key
            text: section.title
            horizontalPadding: 6 * catalog.unit; verticalPadding: 0
            onClicked: {
                const previous = catalog.filtering ? catalog.collapsedMatches : catalog.collapsed
                const next = section.expanded ? previous.concat(section.key) : previous.filter(key => key !== section.key)
                if (catalog.filtering) catalog.collapsedMatches = next
                else catalog.collapsed = next
            }
            HoverHandler { cursorShape: Qt.PointingHandCursor }
            background: Rectangle {
                radius: 5
                color: heading.hovered ? catalog.c.hover : "transparent"
                border.color: heading.visualFocus ? catalog.c.accent : "transparent"
            }
            contentItem: RowLayout {
                spacing: 7 * catalog.unit
                Umeko.Glyph {
                    Layout.preferredWidth: 13 * catalog.unit; Layout.preferredHeight: Layout.preferredWidth
                    name: heading.section.expanded ? "chevron-down" : "chevron-right"
                }
                Text {
                    text: heading.text; font.weight: Font.DemiBold
                    color: catalog.c.ink; font.pixelSize: 13 * catalog.unit
                }
                Umeko.Glyph {
                    visible: heading.section.key === "managed"; name: "lock"
                    Layout.preferredWidth: 12 * catalog.unit; Layout.preferredHeight: Layout.preferredWidth
                }
                Text {
                    text: heading.section.count
                    color: catalog.c.muted; font.pixelSize: 12 * catalog.unit
                }
                Rectangle { Layout.fillWidth: true; Layout.leftMargin: 4; implicitHeight: 1; color: catalog.c.line }
            }
        }
    }
    Component {
        id: entryDelegate
        Item {
            id: cell
            readonly property var row: parent.modelData
            readonly property string summary: catalog.description(row)
            Rectangle {
                x: 12 * catalog.unit; width: 1; height: parent.height; color: catalog.c.line
            }
            CheckBox {
                id: entry
                objectName: (catalog.skills ? "globalSkill_" : "globalTool_") + cell.row.id
                anchors.fill: parent; anchors.leftMargin: 19 * catalog.unit
                text: catalog.skills ? cell.row.name : cell.row.id
                horizontalPadding: 8 * catalog.unit; verticalPadding: 0
                checked: catalog.selected(cell.row)
                enabled: catalog.skills ? cell.row.valid : !cell.row.automatic
                opacity: 1
                Accessible.description: cell.summary
                onToggled: {
                    if (catalog.skills) catalog.host.toggleSkill(cell.row.id, checked)
                    else catalog.host.toggleTool(cell.row.id, checked)
                }
                background: Rectangle {
                    radius: 5
                    color: hover.hovered ? catalog.c.hover : "transparent"
                    border.color: entry.visualFocus ? catalog.c.accent : "transparent"
                }
                contentItem: Item {
                    RowLayout {
                        anchors.left: parent.left; anchors.leftMargin: entry.indicator.width + 10 * catalog.unit
                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        spacing: 14 * catalog.unit
                        Text {
                            id: title
                            Layout.minimumWidth: 0
                            Layout.preferredWidth: Math.min(170 * catalog.unit, parent.width * 0.4)
                            text: entry.text
                            textFormat: Text.PlainText; elide: Text.ElideRight
                            font.pixelSize: 13 * catalog.unit; font.weight: entry.checked ? Font.DemiBold : Font.Normal
                            color: entry.enabled && entry.checked ? catalog.c.accent : catalog.c.ink
                        }
                        Text {
                            id: summaryLabel
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                            text: cell.summary.replace(/\s+/g, " ")
                            textFormat: Text.PlainText; elide: Text.ElideRight
                            color: catalog.c.muted; font.pixelSize: 12 * catalog.unit
                        }
                    }
                }
            }
            HoverHandler { id: hover }
            Umeko.HoverTip {
                active: (hover.hovered || entry.visualFocus) && !list.moving && (title.truncated || summaryLabel.truncated)
                text: entry.text + (cell.summary ? "\n" + cell.summary : "")
                maximumWidth: 480
            }
        }
    }
}
