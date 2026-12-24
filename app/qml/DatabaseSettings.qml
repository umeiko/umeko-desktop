import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Item {
    id: root
    objectName: "databaseSettings"
    readonly property var db: backend.database
    readonly property var capabilities: backend.localCapabilities
    readonly property bool supported: db?.supported !== false
    readonly property bool installed: !!db?.installed
    readonly property bool supportsDocuments: !!db?.supportsDocuments
    readonly property bool supportsKnowledge: !!db?.supportsKnowledge
    readonly property bool phase2Writable: supportsDocuments && !db?.engineVersionMismatch
    property bool reopened: false
    readonly property bool guideExpanded: reopened || !(db?.guideDismissed || db?.firstQuerySucceeded)
    readonly property int persistentSourceCount: globalSources.rows.length + globalSources.documentRows.length + globalSources.ruleRows.length
                                                 + projectSources.rows.length + projectSources.documentRows.length + projectSources.ruleRows.length
    property string projectId: db?.workspaceScopeId || ""
    readonly property var projects: db?.projects || []
    function selectProject() {
        projectId = projects.find(item => item.id === db?.workspaceScopeId)?.id || projects[0]?.id || ""
    }
    Component.onCompleted: selectProject()
    onProjectsChanged: if (!projectId || !projects.some(item => item.id === projectId)) selectProject()
    Connections { target: backend; function onWorkspaceChanged() { root.selectProject() } }
    implicitHeight: supported ? body.implicitHeight : unsupported.implicitHeight
    FileDialog {
        id: sourcePicker
        title: I18n.t("选择 Excel 或 CSV 文件")
        fileMode: FileDialog.OpenFiles
        nameFilters: ["Excel/CSV (*.xlsx *.xls *.csv)", I18n.t("所有文件 (*)")]
        property string targetScope: "global"
        property string targetId: "global"
        onAccepted: root.addFiles(selectedFiles, targetScope, targetId)
    }
    FileDialog { id: documentPicker; title: I18n.t("选择参考文档"); fileMode: FileDialog.OpenFiles; nameFilters: [I18n.t("参考文档") + " (*.docx *.md *.txt *.pdf)", I18n.t("所有文件 (*)")]; onAccepted: { for (const file of selectedFiles) { if (db && typeof db.addDocument === "function") db.addDocument(String(file), root.materialScope, root.materialScopeId) } } }
    FileDialog { id: rulePicker; title: I18n.t("选择规则文件"); fileMode: FileDialog.OpenFile; nameFilters: [I18n.t("业务规则") + " (*.json *.docx *.md *.txt *.pdf)", I18n.t("所有文件 (*)")]; onAccepted: { if (db && typeof db.startKnowledgePreview === "function") db.startKnowledgePreview("rules", root.materialScope, root.materialScopeId, String(selectedFile)) } }
    FileDialog { id: descriptionPicker; title: I18n.t("选择字段说明文件"); fileMode: FileDialog.OpenFile; nameFilters: [I18n.t("仅显示表或字段说明") + " (*.csv *.docx *.md *.txt *.pdf)", I18n.t("所有文件 (*)")]; onAccepted: { if (db && typeof db.startKnowledgePreview === "function") db.startKnowledgePreview("descriptions", root.materialScope, root.materialScopeId, String(selectedFile)) } }
    property string materialScope: "global"
    property string materialScopeId: "global"
    function openMaterialMenu(button, scope, scopeId) { materialScope = scope || "global"; materialScopeId = scopeId || "global"; materialMenu.openAt(button.mapToItem(materialMenu.parent, 0, button.height)) }
    function openMaterialFile(kind) {
        if (kind === "document") documentPicker.open()
        else if (kind === "rules") rulePicker.open()
        else if (kind === "descriptions") descriptionPicker.open()
        else sourcePicker.open()
    }
    function openSpreadsheet(scope, scopeId) { sourcePicker.targetScope = scope || "global"; sourcePicker.targetId = scopeId || "global"; sourcePicker.open() }
    FloatingMenu {
        id: materialMenu
        objectName: "databaseMaterialMenu"
        ContextAction { objectName: "databaseAddSpreadsheet"; text: I18n.t("添加数据表"); onTriggered: root.openSpreadsheet(root.materialScope, root.materialScopeId) }
        ContextAction { objectName: "databaseAddDocument"; text: I18n.t("添加参考文档"); enabled: root.phase2Writable; onTriggered: { documentPicker.open() } }
        ContextAction { objectName: "databaseAddKnowledge"; text: I18n.t("添加业务知识"); enabled: false }
        ContextAction { objectName: "databaseNewRule"; text: I18n.t("新建业务规则"); enabled: root.supportsKnowledge && root.phase2Writable; onTriggered: ruleDialog.openFor({}, root.materialScope, root.materialScopeId) }
        ContextAction { objectName: "databaseImportRule"; text: I18n.t("导入业务规则"); enabled: root.db.supportsKnowledgePreview && root.phase2Writable; onTriggered: rulePicker.open() }
        ContextAction { objectName: "databaseImportDescription"; text: I18n.t("导入表字段说明"); enabled: root.db.supportsKnowledgePreview && root.phase2Writable; onTriggered: descriptionPicker.open() }
    }
    DatabaseRuleDialog { id: ruleDialog; manager: root.db }
    DatabasePreviewDialog { id: previewDialog; manager: root.db; hostActive: root.visible }
    FileDialog {
        id: zipPicker
        title: I18n.t("从本地文件导入…")
        fileMode: FileDialog.OpenFiles
        nameFilters: ["ZIP (*.zip)", I18n.t("所有文件 (*)")]
        onAccepted: if (capabilities && typeof capabilities.importDataFiles === "function") capabilities.importDataFiles(selectedFiles)
    }
    function addFiles(files, targetScope, targetId) {
        for (const file of files || []) {
            const value = String(file)
            if (db && typeof db.addSource === "function") db.addSource(value, targetScope || "global", targetId || "global")
        }
    }
    function openDatabaseChat() {
        return root.Window.window.openDatabaseChat()
    }
    function fillStarter(question, sourceId, scope) {
        const host = root.Window.window
        if (host.openDatabaseChat()) host.fillDatabaseStarter(question, sourceId, scope)
    }
    function statusText(value) {
        return ({ready: I18n.t("已就绪 · 使用时自动启动"), starting: I18n.t("正在启动"), learning: I18n.t("正在处理资料"), running: I18n.t("运行中"), error: I18n.t("启动失败 · 查看原因")}[value] || I18n.t("已就绪 · 使用时自动启动"))
    }
    function openManager() {
        root.Window.window?.openLocalCapabilities("data-qa")
    }
    function componentSize() {
        const assets = capabilities?.displayAssets || []
        return assets.filter(a => a.capability === "data-qa").reduce((sum, a) => sum + Number(a.source?.bytes || a.bytes || a.sizeBytes || a.size || 0), 0)
    }
    function downloadProgress() {
        const assets = (capabilities?.displayAssets || []).filter(a => a.capability === "data-qa")
        const progress = capabilities?.downloads?.progress || {}
        let done = 0, total = 0
        for (const asset of assets) {
            const row = progress[asset.id] || {}
            const size = Number(row.total || asset.source?.bytes || asset.bytes || 0)
            total += size
            done += Math.min(size, Number(row.bytes || 0))
        }
        return total > 0 ? done / total : 0
    }
    function sizeText(value) {
        if (!value) return ""
        const units = ["B", "KiB", "MiB", "GiB"]
        let n = value, i = 0
        while (n >= 1024 && i < units.length - 1) { n /= 1024; ++i }
        return n.toFixed(i ? 1 : 0) + " " + units[i]
    }
    function downloadState() {
        const d = capabilities?.downloads || {}
        const belongs = id => id === "data-qa" || String(id || "").startsWith("data-qa-")
        if (belongs(d.active)) return "active"
        if ((d.queued || []).some(belongs)) return "queued"
        if ((d.paused || []).some(belongs)) return "paused"
        return ""
    }
    Column {
        id: body
        width: parent.width
        spacing: 14
        visible: root.supported
        SectionCard {
            visible: !root.installed
            width: parent.width
            ColumnLayout { width: parent.width; spacing: 12
                Text { textFormat: Text.PlainText; text: I18n.t("安装数据库组件"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: I18n.t("使用前需一次性下载本地数据引擎与中文向量模型，安装完成后即可在此配置全局和项目数据源，并在主对话中直接使用。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap }
                Repeater {
                    model: ["data-qa-engine", "data-qa-bge-base-zh"]
                    RowLayout {
                        required property string modelData
                        readonly property var asset: (root.capabilities?.displayAssets || []).find(a => a.id === modelData)
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            textFormat: Text.PlainText
                            text: modelData === "data-qa-engine" ? I18n.t("数据库本地数据引擎") : I18n.t("数据库中文向量模型")
                            color: Theme.ink
                            font.pixelSize: Theme.font(13)
                            font.weight: Font.DemiBold
                        }
                        Text {
                            textFormat: Text.PlainText
                            text: !parent.asset || parent.asset.state === "checking" ? I18n.t("正在检查…")
                                : ["installed", "bundled"].includes(parent.asset.state) ? I18n.t("已安装") : I18n.t("未安装")
                            color: Theme.muted
                            font.pixelSize: Theme.font(12)
                        }
                    }
                }
                Text { textFormat: Text.PlainText; visible: componentSize() > 0; text: (downloadState() === "active" ? I18n.t("正在准备数据库组件：%1%").arg(Math.round(downloadProgress() * 100)) + " · " : "") + sizeText(componentSize()); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
                Text {
                    Layout.fillWidth: true
                    text: I18n.t(capabilities?.downloads?.failed?.["data-qa"] || capabilities?.error || "")
                    visible: text.length > 0 && downloadState() !== "active"
                    textFormat: Text.PlainText
                    color: Theme.danger
                    font.pixelSize: Theme.font(12)
                    wrapMode: Text.Wrap
                }
                ProgressBar {
                    id: progressBar
                    Layout.fillWidth: true; visible: downloadState() === "active"; value: downloadProgress()
                    padding: 0
                    background: Rectangle { implicitHeight: 5; radius: 3; color: Theme.accentBg }
                    contentItem: Item {
                        implicitHeight: 5
                        Rectangle {
                            width: parent.width * progressBar.visualPosition
                            height: parent.height
                            radius: 3
                            color: Theme.accent
                            Behavior on width { NumberAnimation { duration: 100 } }
                        }
                    }
                }
                Text { textFormat: Text.PlainText; visible: downloadState() === "queued"; text: I18n.t("正在排队，等待前面的本地能力下载完成…"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
                RowLayout { Layout.fillWidth: true; spacing: 8
                    ActionButton { objectName: "databaseDownloadButton"; text: I18n.t("下载并安装"); primary: true; visible: downloadState() !== "active"; enabled: !!capabilities && downloadState() !== "queued"; onClicked: capabilities.perform("download", "data-qa", "") }
                    ActionButton { objectName: "databasePauseDownloadButton"; text: I18n.t("暂停下载"); visible: downloadState() === "active"; onClicked: capabilities.cancelDataDownload() }
                    ActionButton { objectName: "databaseImportZipButton"; text: I18n.t("从本地文件导入…"); quiet: true; onClicked: zipPicker.open() }
                    Item { Layout.fillWidth: true }
                    ActionButton { text: I18n.t("打开本地能力管理"); quiet: true; onClicked: root.openManager() }
                }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: I18n.t("没有网络时，可在其他电脑下载引擎与向量模型压缩包并拷到本机，点击「从本地文件导入」同时选中两个文件即可（改名或顺序不同均不影响）。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap }
            }
        }
        SectionCard {
            visible: root.installed
            width: parent.width
            ColumnLayout { width: parent.width; spacing: 14
                RowLayout { Layout.fillWidth: true; spacing: 12
                    ColumnLayout { Layout.fillWidth: true; spacing: 4
                        Text { textFormat: Text.PlainText; text: I18n.t("新对话默认启用数据库"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: I18n.t("开启后，新对话会自动挂载数据库工具与专属 Skill，并可在主对话右下角的 Widgets 菜单随时切换。后台引擎仅在实际提问或管理数据源时按需启动。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap }
                    }
                    Toggle { objectName: "databaseDefaultSwitch"; checked: db?.defaultEnabled !== false; onToggled: if (db && typeof db.setDefaultEnabled === "function") db.setDefaultEnabled(checked) }
                }
            }
        }
        SectionCard {
            visible: root.installed
            width: parent.width
            ColumnLayout { width: parent.width; spacing: 10
                Text { textFormat: Text.PlainText; text: I18n.t("引擎状态"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                RowLayout { Layout.fillWidth: true
                    Label {
                        text: root.statusText(root.db?.status || "ready")
                        color: root.db?.status === "error" ? Theme.danger : Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); padding: 6
                        background: Rectangle { radius: 8; color: Theme.accentBg }
                        HoverHandler { id: engineStatusHover }
                        HoverTip { active: engineStatusHover.hovered; text: root.db?.status === "error" ? I18n.t("启动失败 · 查看原因") + (root.db?.lastError ? "\n" + I18n.t(root.db.lastError) : "") : root.statusText(root.db?.status || "ready") }
                    }
                    Text { textFormat: Text.PlainText; text: root.db?.version || ""; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
                    Item { Layout.fillWidth: true }
                    ActionButton { text: I18n.t("管理存储与卸载"); quiet: true; onClicked: root.openManager() }
                }
                Text { textFormat: Text.PlainText; text: I18n.t("存储位置") + "  " + (capabilities?.root || ""); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); elide: Text.ElideMiddle; Layout.fillWidth: true }
                Text { textFormat: Text.PlainText; visible: root.db?.status === "error" && !!root.db?.lastError; text: I18n.t(root.db?.lastError || ""); color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { objectName: "databaseEngineMismatchBanner"; visible: !!root.db?.engineVersionMismatch; text: I18n.t("数据库引擎已更新，请等待当前查询结束后重启应用以启用新功能。"); color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { objectName: "databaseOldEngineHint"; visible: root.installed && !root.supportsDocuments && !root.db.engineVersionMismatch; text: I18n.t("当前本地数据引擎版本较旧，更新组件后可使用参考文档与业务规则功能。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap; Layout.fillWidth: true }
            }
        }
        SectionCard {
            id: quickStartCard
            objectName: "databaseQuickStart"
            visible: root.installed && root.guideExpanded
            width: parent.width
            ColumnLayout { width: parent.width; spacing: 10
                Text { text: I18n.t(root.supportsDocuments ? "用自己的表格、文档和业务规则回答问题" : "用自己的表格回答问题"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                Text { Layout.fillWidth: true; text: I18n.t(root.supportsDocuments ? "① 在下方添加数据表、参考文档或业务规则" : "① 在下方添加常用表格，或在聊天框直接拖入表格"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap }
                Text { Layout.fillWidth: true; text: I18n.t("② 在普通本地对话中直接提问（新对话已默认启用）"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap }
                Text { Layout.fillWidth: true; text: I18n.t(root.supportsDocuments ? "③ 在右侧「数据库」面板查看引用出处、参考规则、SQL 和导出 CSV" : "③ 在右侧「数据库」面板查看表结构、SQL 和导出 CSV"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); wrapMode: Text.Wrap }
                Item {
                    objectName: "databaseSettingsDropZone"
                    Layout.fillWidth: true; Layout.preferredHeight: Theme.control(66)
                    Rectangle { anchors.fill: parent; radius: 8; color: quickDrop.containsDrag ? Theme.accentBg : Theme.bg }
                    Column { anchors.centerIn: parent; spacing: 2
                        Text { anchors.horizontalCenter: parent.horizontalCenter; text: I18n.t(root.supportsDocuments ? "拖入表格或参考文档，或点击添加" : "拖入 Excel 或 CSV 文件，或点击添加"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
                        Text { anchors.horizontalCenter: parent.horizontalCenter; text: I18n.t(root.supportsDocuments ? "支持 .xlsx · .xls · .csv · .docx · .md · .txt · .pdf" : "支持 .xlsx · .xls · .csv"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                    }
                    DatabaseDropArea { id: quickDrop; dashed: true; objectName: "databaseSettingsDropArea"; anchors.fill: parent; scope: "global"; scopeId: "global" }
                    MouseArea { anchors.fill: parent; onClicked: root.supportsDocuments ? root.openMaterialMenu(this, "global", "global") : sourcePicker.open() }
                }
                GridLayout { Layout.fillWidth: true; columns: root.width < 520 ? 1 : 4; columnSpacing: 8; rowSpacing: 6
                    ActionButton { objectName: "databaseQuickStartPrimary"; primary: true; Layout.fillWidth: true; text: root.persistentSourceCount === 0 ? I18n.t(root.supportsDocuments ? "添加资料" : "添加表格") : I18n.t("去对话提问"); onClicked: { if (root.persistentSourceCount === 0) { if (root.supportsDocuments) root.openMaterialMenu(this, "global", "global"); else sourcePicker.open() } else root.openDatabaseChat() } }
                    ActionButton { objectName: "databaseQuickStartChat"; visible: root.persistentSourceCount === 0; Layout.fillWidth: root.width < 520; quiet: true; text: I18n.t("去对话提问"); onClicked: root.openDatabaseChat() }
                    Item { visible: root.width >= 520; Layout.fillWidth: true }
                    ActionButton { objectName: "databaseQuickStartHide"; Layout.fillWidth: root.width < 520; text: I18n.t("收起引导"); quiet: true; onClicked: { root.reopened = false; if (db && typeof db.setGuideDismissed === "function") db.setGuideDismissed(true) } }
                }
            }
        }
        ActionButton { objectName: "databaseQuickStartReopen"; visible: root.installed && !root.guideExpanded; text: I18n.t("使用引导"); quiet: true; onClicked: { root.reopened = true; if (db && typeof db.setGuideDismissed === "function") db.setGuideDismissed(false) } }
        Column {
            objectName: "databaseSourcesSection"
            width: parent.width; visible: root.installed; spacing: 12
            GridLayout { width: parent.width; columns: root.width < 520 ? 1 : 2; rowSpacing: 4; columnSpacing: 8
                Text { objectName: "databaseGlobalHeading"; textFormat: Text.PlainText; text: I18n.t("全局数据源"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold; Layout.fillWidth: true }
                ActionButton { objectName: "databaseGlobalAddButton"; text: I18n.t(root.supportsDocuments ? "添加资料" : "添加表格"); glyph: "plus"; quiet: true; onClicked: { if (root.supportsDocuments) root.openMaterialMenu(this, "global", "global"); else sourcePicker.open() } }
            }
            Text { textFormat: Text.PlainText; width: parent.width; wrapMode: Text.Wrap; text: I18n.t("所有启用数据库的本地对话均可直接提问，无需重复上传。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
            Item { width: parent.width; implicitHeight: globalSources.implicitHeight
                DatabaseSources { id: globalSources; width: parent.width; manager: root.db; scope: "global"; scopeId: "global"; canEdit: root.installed; onStarterClicked: (question, sourceId, sourceScope) => root.fillStarter(question, sourceId, sourceScope) }
                DatabaseDropArea { objectName: "databaseGlobalDropArea"; dashed: globalSources.empty; anchors.fill: parent; scope: "global"; scopeId: "global" }
            }
            GridLayout { width: parent.width; columns: root.width < 520 ? 2 : 3; columnSpacing: 8; rowSpacing: 4
                ColumnLayout { Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.columnSpan: root.width < 520 ? 2 : 1; spacing: 3
                    Text { objectName: "databaseProjectHeading"; textFormat: Text.PlainText; text: I18n.t("项目数据源"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                    Text { textFormat: Text.PlainText; text: I18n.t("同一项目下的对话共享，不同项目互不干扰"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap; Layout.fillWidth: true }
                }
                Picker {
                    objectName: "databaseProjectSelector"
                    visible: root.projects.length > 0
                    model: root.projects.map(item => item.name)
                    plainText: true
                    currentIndex: Math.max(0, root.projects.findIndex(item => item.id === root.projectId))
                    onActivated: index => root.projectId = root.projects[index]?.id || ""
                    Layout.fillWidth: root.width < 520
                    Layout.preferredWidth: root.width < 520 ? Theme.control(120) : Theme.control(180)
                }
                ActionButton { objectName: "databaseProjectAddButton"; text: I18n.t(root.supportsDocuments ? "添加资料" : "添加表格"); glyph: "plus"; quiet: true; onClicked: { if (root.projectId) { if (root.supportsDocuments) root.openMaterialMenu(this, "project", root.projectId); else projectPicker.open() } } }
            }
            Text { textFormat: Text.PlainText; visible: !projectId; width: parent.width; wrapMode: Text.Wrap; text: I18n.t("未选择项目工作区，请先在主界面打开一个项目。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
            Item { width: parent.width; implicitHeight: projectSources.implicitHeight
                DatabaseSources { id: projectSources; width: parent.width; manager: root.db; scope: "project"; scopeId: root.projectId; canEdit: root.installed && !!root.projectId; emptyText: I18n.t("暂无数据表，拖入文件或点击「添加表格」导入 .xlsx、.xls 或 .csv。"); onStarterClicked: (question, sourceId, sourceScope) => root.fillStarter(question, sourceId, sourceScope) }
                DatabaseDropArea { enabled: !!root.projectId; objectName: "databaseSettingsProjectDropArea"; dashed: projectSources.empty; anchors.fill: parent; scope: "project"; scopeId: root.projectId }
            }
            Text { textFormat: Text.PlainText; visible: root.installed; width: parent.width; text: I18n.t("数据与隐私说明：提问时仅将表结构及回答所需的查询片段发送给当前对话所选模型；底层索引存放在应用私有目录中。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap; topPadding: 8 }
        }
    }
    FileDialog { id: projectPicker; title: I18n.t("选择 Excel 或 CSV 文件"); fileMode: FileDialog.OpenFiles; nameFilters: ["Excel/CSV (*.xlsx *.xls *.csv)", I18n.t("所有文件 (*)")]; onAccepted: { for (const file of selectedFiles) { if (db && typeof db.addSource === "function") db.addSource(String(file), "project", root.projectId) } } }
    SectionCard {
        id: unsupported
        visible: !root.supported; width: parent.width
        ColumnLayout { width: parent.width; spacing: 8
            Text { textFormat: Text.PlainText; text: I18n.t("数据库"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
            Text { textFormat: Text.PlainText; text: I18n.t("本地数据库引擎当前仅支持 Windows x64。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap }
        }
    }
}
