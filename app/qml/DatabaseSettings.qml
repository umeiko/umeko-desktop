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
        nameFilters: ["Excel/CSV (*.xlsx *.csv)", I18n.t("所有文件 (*)")]
        onAccepted: root.addFiles(selectedFiles)
    }
    FileDialog {
        id: zipPicker
        title: I18n.t("从本地文件导入…")
        fileMode: FileDialog.OpenFiles
        nameFilters: ["ZIP (*.zip)", I18n.t("所有文件 (*)")]
        onAccepted: if (capabilities && typeof capabilities.importDataFiles === "function") capabilities.importDataFiles(selectedFiles)
    }
    function addFiles(files) {
        for (const file of files || []) {
            const value = String(file)
            if (db && typeof db.addSource === "function") db.addSource(value, "global", "global")
        }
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
                Text { textFormat: Text.PlainText; text: I18n.t("安装 Database 组件"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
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
                            text: modelData === "data-qa-engine" ? I18n.t("Database 本地数据引擎") : I18n.t("Database 中文向量模型")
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
                Text { textFormat: Text.PlainText; visible: componentSize() > 0; text: (downloadState() === "active" ? I18n.t("正在准备 Database 组件：%1%").arg(Math.round(downloadProgress() * 100)) + " · " : "") + sizeText(componentSize()); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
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
                        Text { textFormat: Text.PlainText; text: I18n.t("新对话默认启用 Database"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: I18n.t("开启后，新对话会自动挂载 Database 工具与专属 Skill，并可在主对话的 Widgets 菜单随时切换。后台引擎仅在实际提问或管理数据源时按需唤醒，闲置自动释放内存。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap }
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
                        text: root.db?.status === "running" ? I18n.t("运行中") : root.db?.status === "learning" ? I18n.t("正在学习") : I18n.t("未启动（不占内存）")
                        color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); padding: 6
                        background: Rectangle { radius: 8; color: Theme.accentBg }
                    }
                    Text { textFormat: Text.PlainText; text: root.db?.version || ""; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
                    Item { Layout.fillWidth: true }
                    ActionButton { text: I18n.t("管理存储与卸载"); quiet: true; onClicked: root.openManager() }
                }
                Text { textFormat: Text.PlainText; text: I18n.t("存储位置") + "  " + (capabilities?.root || ""); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); elide: Text.ElideMiddle; Layout.fillWidth: true }
            }
        }
        Column {
            objectName: "databaseSourcesSection"
            width: parent.width; visible: root.installed; spacing: 12
            RowLayout { width: parent.width; spacing: 8
                Text { textFormat: Text.PlainText; text: I18n.t("全局数据源"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold; Layout.fillWidth: true }
                ActionButton { text: I18n.t("添加表格"); glyph: "plus"; quiet: true; onClicked: sourcePicker.open() }
            }
            Text { textFormat: Text.PlainText; text: I18n.t("所有启用 Database 的对话均可直接提问，无需重复上传。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
            DatabaseSources { width: parent.width; manager: root.db; scope: "global"; scopeId: "global"; canEdit: root.installed }
            RowLayout { width: parent.width; spacing: 8
                ColumnLayout { Layout.fillWidth: true; spacing: 3
                    Text { textFormat: Text.PlainText; text: I18n.t("项目数据源"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                    Text { textFormat: Text.PlainText; text: I18n.t("仅在对应项目工作区的对话中自动可见，不同项目互不干扰。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
                }
                Picker {
                    objectName: "databaseProjectSelector"
                    visible: root.projects.length > 0
                    model: root.projects.map(item => item.name)
                    plainText: true
                    currentIndex: Math.max(0, root.projects.findIndex(item => item.id === root.projectId))
                    onActivated: index => root.projectId = root.projects[index]?.id || ""
                    Layout.preferredWidth: Theme.control(180)
                }
                ActionButton { text: I18n.t("添加表格"); glyph: "plus"; quiet: true; onClicked: if (root.projectId) projectPicker.open() }
            }
            Text { textFormat: Text.PlainText; visible: !projectId; text: I18n.t("未选择项目工作区，请先在主界面打开一个项目。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
            DatabaseSources { width: parent.width; manager: root.db; scope: "project"; scopeId: root.projectId; canEdit: root.installed && !!root.projectId; emptyText: I18n.t("暂无数据源，点击「添加表格」导入 .xlsx 或 .csv 文件。") }
            Text { textFormat: Text.PlainText; visible: root.installed; Layout.fillWidth: true; text: I18n.t("数据与隐私说明：提问时仅将表结构及回答所需的查询片段发送给当前对话所选模型；底层索引存放在应用私有目录中。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap; topPadding: 8 }
        }
    }
    FileDialog { id: projectPicker; title: I18n.t("选择 Excel 或 CSV 文件"); fileMode: FileDialog.OpenFiles; nameFilters: ["Excel/CSV (*.xlsx *.csv)", I18n.t("所有文件 (*)")]; onAccepted: { for (const file of selectedFiles) { if (db && typeof db.addSource === "function") db.addSource(String(file), "project", root.projectId) } } }
    SectionCard {
        id: unsupported
        visible: !root.supported; width: parent.width
        ColumnLayout { width: parent.width; spacing: 8
            Text { textFormat: Text.PlainText; text: I18n.t("Database"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
            Text { textFormat: Text.PlainText; text: I18n.t("本地 Database 引擎当前仅支持 Windows x64。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap }
        }
    }
}
