import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../../app/qml" as Umeko

ColumnLayout {
    id: directory

    required property var agents
    required property var activityText
    signal openAgent(string id)
    signal configure(string id)

    spacing: 8
    readonly property string query: search.text.trim().toLowerCase()
    readonly property bool compact: width < Umeko.Theme.control(275)
    readonly property int rowHeight: Umeko.Theme.control(compact ? 78 : 66)
    readonly property var results: agents.filter(row => {
        if (status.currentIndex > 0 && stateIndex(row) !== status.currentIndex) return false
        return !query || row.name.toLowerCase().includes(query) || (row.model || "").toLowerCase().includes(query)
    })

    function stateIndex(row) {
        if (row.state === "quota_paused") return 4
        if (row.busy) return 1
        return row.queued ? 2 : 3
    }

    function resetFilters() {
        search.clear()
        status.currentIndex = 0
    }

    onAgentsChanged: if (!agents.length) resetFilters()
    onVisibleChanged: if (!visible) wheel.stop()

    RowLayout {
        visible: directory.agents.length > 0
        Layout.fillWidth: true
        spacing: 8

        Umeko.InputField {
            id: search
            objectName: "globalAgentSearch"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredHeight: Umeko.Theme.control(36)
            placeholderText: width < Umeko.Theme.control(175) ? Umeko.I18n.t("搜索") : Umeko.I18n.t("搜索名称或模型")
            Accessible.name: Umeko.I18n.t("搜索名称或模型")
            leftPadding: Math.min(46, Umeko.Theme.control(34))
            rightPadding: text ? Umeko.Theme.control(32) : 10
            maximumLength: 256
            onTextChanged: list.positionViewAtBeginning()
            onAccepted: if (directory.results.length) directory.openAgent(directory.results[0].id)
            Keys.onShortcutOverride: event => {
                if (event.key === Qt.Key_Escape && text) event.accepted = true
            }
            Keys.onEscapePressed: event => {
                event.accepted = text.length > 0
                clear()
            }
            Umeko.Glyph {
                name: "search"
                width: Umeko.Theme.icon(15); height: width
                anchors.left: parent.left
                anchors.leftMargin: 10
                anchors.verticalCenter: parent.verticalCenter
            }
            Umeko.ActionButton {
                objectName: "clearGlobalAgentSearch"
                visible: search.text.length > 0
                anchors.right: parent.right
                anchors.rightMargin: 4
                anchors.verticalCenter: parent.verticalCenter
                width: Umeko.Theme.control(26); height: width
                quiet: true
                glyph: "x"
                hint: Umeko.I18n.t("清除搜索")
                Accessible.name: hint
                onClicked: { search.clear(); search.forceActiveFocus() }
            }
        }
        Umeko.Picker {
            id: status
            objectName: "globalAgentStatusFilter"
            Layout.preferredWidth: Math.min(directory.width * 0.45, Umeko.Theme.control(112))
            Layout.preferredHeight: Umeko.Theme.control(36)
            Accessible.name: Umeko.I18n.t("状态")
            displayText: directory.compact && currentIndex === 0 ? Umeko.I18n.t("全部") : currentText
            model: [Umeko.I18n.t("全部状态"),
                    Umeko.I18n.t("运行中"), Umeko.I18n.t("排队中"),
                    Umeko.I18n.t("空闲"), Umeko.I18n.t("额度不足")]
            onActivated: list.positionViewAtBeginning()
        }
    }

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 0
        ColumnLayout {
            anchors.centerIn: parent
            visible: !list.count
            spacing: 14
            Umeko.Glyph {
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: Umeko.Theme.icon(32)
                Layout.preferredHeight: Layout.preferredWidth
                name: directory.agents.length ? "search" : "tool-agent"
                color: Umeko.Theme.muted
            }
            Text {
                Layout.alignment: Qt.AlignHCenter
                text: directory.agents.length ? Umeko.I18n.t("未找到匹配的智能体") : Umeko.I18n.t("暂无全局智能体")
                color: Umeko.Theme.muted
                font.family: Umeko.Theme.fontFamily
                font.pixelSize: Umeko.Theme.font(13)
            }
            Umeko.ActionButton {
                objectName: "createFirstGlobalAgentButton"
                Layout.alignment: Qt.AlignHCenter
                visible: !directory.agents.length
                text: Umeko.I18n.t("创建第一个全局智能体")
                primary: true
                onClicked: directory.configure("")
            }
            Umeko.ActionButton {
                objectName: "resetGlobalAgentFilters"
                Layout.alignment: Qt.AlignHCenter
                visible: !!directory.agents.length
                text: Umeko.I18n.t("清除筛选")
                onClicked: directory.resetFilters()
            }
        }

        ListView {
            id: list
            objectName: "globalAgentsList"
            anchors.fill: parent
            // Leave 12 px for the frameless window resize handle at the right edge.
            anchors.rightMargin: -4
            visible: count > 0
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            // Widget snapshots replace the array, even on a status-only update.
            // Keep the delegates and scroll position while refreshing their data.
            model: directory.results.length
            currentIndex: -1
            cacheBuffer: 2 * directory.rowHeight
            onCountChanged: wheel.stop()
            onHeightChanged: wheel.stop()
            onDraggingChanged: if (dragging) wheel.stop()
            Umeko.SidebarWheelHandler {
                id: wheel
                view: list
                rowHeight: directory.rowHeight
                enabled: !bar.pressed
            }
            ScrollBar.vertical: Umeko.HoverScrollBar {
                id: bar
                objectName: "globalAgentsBar"
                reveal: true
                width: 16
                minThumbRatio: Math.min(1, 36 / Math.max(1, availableHeight))
                z: 2
                onPressedChanged: if (pressed) {
                    wheel.stop()
                    list.cancelFlick()
                }
            }
            delegate: ItemDelegate {
                id: entry
                required property int index
                readonly property var agent: directory.results[index] || ({})
                readonly property bool paused: agent.state === "quota_paused"
                readonly property string activity: paused ? Umeko.I18n.t("额度不足") : directory.activityText(agent)
                objectName: "globalAgentRow_" + (agent.id || "")
                width: list.width - bar.width
                height: directory.rowHeight
                leftPadding: 8; rightPadding: 6
                topPadding: 0; bottomPadding: 0
                hoverEnabled: true
                Accessible.name: [agent.name, activity, agent.model].filter(Boolean).join(" · ")
                onClicked: if (agent.id) directory.openAgent(agent.id)
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                background: Rectangle {
                    radius: Umeko.Theme.controlRadius
                    color: entry.down ? Umeko.Theme.accentBg : entry.hovered ? Umeko.Theme.hover : "transparent"
                    border.color: entry.visualFocus ? Umeko.Theme.accent : "transparent"
                }
                contentItem: RowLayout {
                    spacing: 10
                    Image {
                        source: entry.agent.portrait || ""
                        Layout.preferredWidth: Math.min(50, Umeko.Theme.control(42))
                        Layout.preferredHeight: Layout.preferredWidth
                        sourceSize: Qt.size(Umeko.Theme.icon(84), Umeko.Theme.icon(84))
                        fillMode: Image.PreserveAspectFit
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        rowSpacing: directory.compact ? 2 : 4
                        columnSpacing: 8
                        Text {
                            Layout.row: 0; Layout.column: 0
                            Layout.fillWidth: true
                            text: entry.agent.name || ""
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            font.family: Umeko.Theme.fontFamily
                            font.pixelSize: Umeko.Theme.font(14)
                            font.weight: Font.DemiBold
                            color: Umeko.Theme.ink
                        }
                        Text {
                            Layout.row: 1; Layout.column: 0
                            Layout.fillWidth: true
                            text: (entry.agent.model || "") + (entry.agent.queued ? Umeko.I18n.t(" · 待处理 %1").arg(entry.agent.queued) : "")
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            font.family: Umeko.Theme.fontFamily
                            font.pixelSize: Umeko.Theme.font(12)
                            color: Umeko.Theme.muted
                        }
                        RowLayout {
                            Layout.row: directory.compact ? 2 : 0
                            Layout.column: directory.compact ? 0 : 1
                            Layout.rowSpan: directory.compact ? 1 : 2
                            Layout.minimumWidth: directory.compact ? 0 : implicitWidth
                            spacing: 6
                            Rectangle {
                                Layout.preferredWidth: Umeko.Theme.icon(7)
                                Layout.preferredHeight: Layout.preferredWidth
                                radius: width / 2
                                color: entry.paused ? Umeko.Theme.warning : entry.agent.busy ? Umeko.Theme.success
                                     : entry.agent.queued ? Umeko.Theme.accent : Umeko.Theme.muted
                                opacity: entry.paused || entry.agent.busy || entry.agent.queued ? 1 : 0.45
                            }
                            Text {
                                Layout.minimumWidth: 0
                                elide: Text.ElideRight
                                text: entry.activity
                                color: entry.paused || entry.agent.busy ? Umeko.Theme.ink : Umeko.Theme.muted
                                font.family: Umeko.Theme.fontFamily
                                font.pixelSize: Umeko.Theme.font(12)
                            }
                        }
                    }
                    Umeko.ActionButton {
                        objectName: "globalAgentEdit_" + (entry.agent.id || "")
                        Layout.preferredWidth: Math.min(42, Umeko.Theme.control(30))
                        Layout.preferredHeight: Layout.preferredWidth
                        quiet: true
                        glyph: entry.paused || entry.agent.busy ? "sliders" : "settings"
                        hint: entry.paused || entry.agent.busy ? Umeko.I18n.t("切换模型") : Umeko.I18n.t("设置")
                        Accessible.name: hint + " · " + (entry.agent.name || "")
                        onClicked: if (entry.agent.id) directory.configure(entry.agent.id)
                    }
                }
            }
        }
    }
}
