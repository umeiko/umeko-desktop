import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Item {
    id: root
    objectName: "databasePane"
    property var manager: backend.database
    property bool live: false
    property bool enabledForSession: manager?.sessionEnabled !== false
    property string workspaceId: manager?.workspaceScopeId || ""
    property int tab: 0
    signal closed()
    signal openSettingsRequested()
    signal previewCsv(string path)
    signal starterClicked(string question, string sourceId, string scope)
    function statusLabel(status) {
        return ({ready: I18n.t("已就绪"), starting: I18n.t("正在启动"), learning: I18n.t("正在处理资料"), running: I18n.t("运行中"), error: I18n.t("启动失败")}[status] || I18n.t("已就绪"))
    }
    FileDialog {
        id: filePicker; title: I18n.t("选择 Excel 或 CSV 文件"); fileMode: FileDialog.OpenFiles
        nameFilters: ["Excel/CSV (*.xlsx *.xls *.csv)", I18n.t("所有文件 (*)")]
        property string targetScope: "session"; property string targetId: ""
        onAccepted: { for (const file of selectedFiles) { if (manager && typeof manager.addSource === "function") manager.addSource(String(file), targetScope, targetId) } }
    }
    Column {
        anchors.fill: parent
        spacing: 0
        Rectangle { id: headerRect; width: parent.width; height: Theme.control(52); color: Theme.surface; border.color: Theme.line
            RowLayout { anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 10; spacing: 8
                Text { text: I18n.t("数据库"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold; Layout.fillWidth: true }
                Label {
                    text: root.statusLabel(manager?.status || "ready")
                    color: manager?.status === "error" ? Theme.danger : Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); padding: 5
                    background: Rectangle { color: Theme.accentBg; radius: 8 }
                    HoverHandler { id: statusHover }
                    HoverTip { active: statusHover.hovered; text: manager?.status === "error" ? I18n.t("启动失败 · 查看原因") + (manager?.lastError ? "\n" + I18n.t(manager.lastError) : "") : manager?.status === "ready" ? I18n.t("已就绪 · 使用时自动启动") : parent.text }
                }
                Switch { objectName: "databasePaneSessionSwitch"; Accessible.name: I18n.t("在当前对话启用"); checked: root.enabledForSession; enabled: manager.sessionSupported && !backend.config.agent.safeMode; onToggled: root.manager.setSessionEnabled(checked) }
                ActionButton { objectName: "databasePaneSettingsButton"; glyph: "settings"; quiet: true; Layout.preferredWidth: Theme.control(30); Layout.preferredHeight: Theme.control(30); hint: I18n.t("设置"); onClicked: root.openSettingsRequested() }
                ActionButton { objectName: "closeDatabasePaneButton"; glyph: "x"; quiet: true; Layout.preferredWidth: Theme.control(30); Layout.preferredHeight: Theme.control(30); hint: I18n.t("关闭"); onClicked: root.closed() }
            }
        }
        TabBar {
            id: tabs
            objectName: "databaseTabs"
            width: parent.width
            padding: 3
            spacing: 3
            currentIndex: root.tab
            onCurrentIndexChanged: if (currentIndex >= 0) root.tab = currentIndex
            background: Rectangle { color: Theme.bg; border.color: Theme.line; radius: 8 }
            Repeater {
                model: 2
                TabButton {
                    id: tabButton
                    required property int index
                    objectName: "databaseTab_" + index
                    text: index === 0 ? I18n.t("资料库") : I18n.t("查询记录")
                    implicitHeight: Theme.control(34)
                    background: Rectangle {
                        radius: 6
                        color: tabButton.checked ? Theme.accentBg : tabButton.hovered ? Theme.surface : "transparent"
                        border.color: tabButton.activeFocus ? Theme.accent : "transparent"
                    }
                    contentItem: Text {
                        text: tabButton.text
                        color: tabButton.checked ? Theme.accent : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                }
            }
        }
        StackLayout { width: parent.width; height: Math.max(0, parent.height - headerRect.height - tabs.height); currentIndex: root.tab
            Flickable { contentWidth: width; contentHeight: sourceBody.implicitHeight + 30; clip: true; boundsBehavior: Flickable.StopAtBounds
                Column { id: sourceBody; x: 14; y: 14; width: parent.width - 28; spacing: 16
                    Text { visible: !!manager?.unavailableReason; width: parent.width; text: I18n.t(manager?.unavailableReason || ""); color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap }
                    Text { visible: !manager?.unavailableReason && !root.enabledForSession; width: parent.width; text: I18n.t("当前对话已关闭数据库，打开上方开关即可继续查数。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap }
                    Item { width: parent.width; implicitHeight: sessionScopeColumn.implicitHeight
                        id: sessionScope
                        Column { width: parent.width; spacing: 7
                        id: sessionScopeColumn
                        RowLayout { width: parent.width
                            Text { text: I18n.t("当前会话"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold; Layout.fillWidth: true }
                            ActionButton { text: I18n.t("添加表格"); glyph: "plus"; quiet: true; enabled: root.enabledForSession; onClicked: { filePicker.targetScope = "session"; filePicker.targetId = manager?.sessionId || ""; filePicker.open() } }
                        }
                        Text { width: parent.width; text: I18n.t("仅在当前对话中使用，删除对话时自动清理"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
                        DatabaseSources { id: sessionSources; width: parent.width; manager: root.manager; scope: "session"; scopeId: manager?.sessionId || ""; canEdit: root.enabledForSession; emptyText: I18n.t("暂无当前会话表格，可直接拖入 .xlsx、.xls 或 .csv 文件。"); onStarterClicked: (question, sourceId, sourceScope) => root.starterClicked(question, sourceId, sourceScope) }
                        }
                        DatabaseDropArea { manager: root.manager; enabled: root.enabledForSession; dashed: sessionSources.rows.length === 0; objectName: "databaseSessionDropArea"; anchors.fill: parent; scope: "session"; scopeId: root.manager?.sessionId || "" }
                    }
                    Item { width: parent.width; implicitHeight: projectScopeColumn.implicitHeight
                        id: projectScope
                        Column { width: parent.width; spacing: 7
                        id: projectScopeColumn
                        RowLayout { width: parent.width
                            Text { text: I18n.t("当前项目"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold; Layout.fillWidth: true }
                            ActionButton { text: I18n.t("添加表格"); glyph: "plus"; quiet: true; enabled: root.enabledForSession && !!root.workspaceId; onClicked: { filePicker.targetScope = "project"; filePicker.targetId = root.workspaceId; filePicker.open() } }
                        }
                        Text { width: parent.width; text: I18n.t("同一项目下的对话共享，不同项目互不干扰"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
                        DatabaseSources { id: projectSources; width: parent.width; manager: root.manager; scope: "project"; scopeId: root.workspaceId; canEdit: root.enabledForSession && !!root.workspaceId; emptyText: I18n.t("暂无数据表，拖入文件或点击「添加表格」导入 .xlsx、.xls 或 .csv。"); onStarterClicked: (question, sourceId, sourceScope) => root.starterClicked(question, sourceId, sourceScope) }
                        }
                        DatabaseDropArea { manager: root.manager; enabled: root.enabledForSession && !!root.workspaceId; dashed: projectSources.rows.length === 0; objectName: "databaseProjectDropArea"; anchors.fill: parent; scope: "project"; scopeId: root.workspaceId }
                    }
                    Column { width: parent.width; spacing: 7
                        RowLayout { width: parent.width
                            Text { text: I18n.t("全局"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold; Layout.fillWidth: true }
                            ActionButton { text: I18n.t("在设置中管理"); quiet: true; onClicked: root.openSettingsRequested() }
                        }
                        Text { width: parent.width; text: I18n.t("所有启用数据库的本地对话通用"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); elide: Text.ElideRight }
                        DatabaseSources { width: parent.width; manager: root.manager; scope: "global"; scopeId: "global"; canEdit: false; onStarterClicked: (question, sourceId, sourceScope) => root.starterClicked(question, sourceId, sourceScope) }
                    }
                }
            }
            Flickable { contentWidth: width; contentHeight: traceBody.implicitHeight + 30; clip: true; boundsBehavior: Flickable.StopAtBounds
                Column { id: traceBody; x: 14; y: 14; width: parent.width - 28; spacing: 10
                    property var traces: manager && typeof manager.traceRows === "function" ? manager.traceRows(manager.sessionId || "") : []
                    Connections { target: root.manager; function onChanged() { traceBody.traces = manager && typeof manager.traceRows === "function" ? manager.traceRows(manager.sessionId || "") : [] } function onTracesChanged() { traceBody.traces = manager.traceRows(manager.sessionId || "") } }
                    Repeater { model: traceBody.traces || []
                        delegate: Frame { required property var modelData; width: traceBody.width; padding: 12; background: Rectangle { color: Theme.surface; radius: 9; border.color: Theme.line }
                            ColumnLayout { width: parent.width; spacing: 7
                                RowLayout { Layout.fillWidth: true
                                    Text { text: modelData.question || ""; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); Layout.fillWidth: true; elide: Text.ElideRight }
                                    Label { objectName: "databaseBadge_" + modelData.status; text: ["failed", "error"].includes(modelData.status) ? I18n.t("失败") : modelData.status === "clarification" ? I18n.t("待澄清") : modelData.status === "cancelled" ? I18n.t("已取消") : I18n.t("成功"); color: ["failed", "error"].includes(modelData.status) ? Theme.danger : Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                                }
                                Text { text: modelData.timestamp ? new Date(modelData.timestamp).toLocaleString(Qt.locale(I18n.language === "en" ? "en_US" : "zh_CN"), Locale.ShortFormat) : ""; color: Theme.muted; font.pixelSize: Theme.font(10) }
                                Text { text: [modelData.source_name || modelData.source, ({global: I18n.t("全局"), project: I18n.t("当前项目"), session: I18n.t("当前会话")}[modelData.scope] || "")].filter(Boolean).join(" · "); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                                Text { visible: !!modelData.error; text: modelData.error || ""; textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.danger; font.pixelSize: Theme.font(11) }
                                TextArea {
                                    visible: !!modelData.sql; Layout.fillWidth: true; text: modelData.sql || ""; readOnly: true; wrapMode: TextEdit.WrapAnywhere; selectByMouse: true
                                    font.family: Theme.monoFont; font.pixelSize: Theme.font(10); color: Theme.ink; Layout.preferredHeight: contentHeight + 12
                                    background: Rectangle { color: Theme.bg; radius: 5; border.color: Theme.line }
                                }
                                Text {
                                    objectName: "databaseTraceMeta"
                                    text: I18n.t("%1 行").arg(modelData.row_count || 0) + " · " + (modelData.duration_ms || 0) + " ms"
                                    color: Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(10)
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                }
                                Flow {
                                    objectName: "databaseTraceActions"
                                    visible: !!modelData.sql || !!modelData.csv_path || !!modelData.csv
                                    Layout.fillWidth: true
                                    spacing: 6
                                    ActionButton { objectName: "databaseTraceCopySql"; visible: !!modelData.sql; text: I18n.t("复制 SQL"); quiet: true; onClicked: backend.database.copySql(modelData.sql) }
                                    ActionButton { objectName: "databaseTraceOpenCsv"; visible: !!modelData.csv_path || !!modelData.csv; text: I18n.t("打开 CSV"); quiet: true; onClicked: root.previewCsv(modelData.csv_path || modelData.csv) }
                                    ActionButton { objectName: "databaseTraceOpenFolder"; visible: !!modelData.csv_path || !!modelData.csv; text: I18n.t("所在文件夹"); quiet: true; onClicked: backend.openChatboxPath(modelData.csv_path || modelData.csv, true) }
                                }
                            }
                        }
                    }
                    Text { visible: !traceBody.traces || traceBody.traces.length === 0; width: parent.width; text: I18n.t("本会话还没有查询记录。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); horizontalAlignment: Text.AlignHCenter; topPadding: 20 }
                }
            }
        }
    }
}
