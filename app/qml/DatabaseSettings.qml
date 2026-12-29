import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import "DatabaseStatus.js" as Status

Item {
    id: root
    objectName: "databaseSettings"
    property bool analysisSession: false
    readonly property var db: backend.database
    readonly property var capabilities: backend.localCapabilities
    readonly property bool supported: db?.supported !== false
    readonly property bool installed: !!db?.installed
    readonly property bool supportsDocuments: !!db?.supportsDocuments
    implicitHeight: supported ? body.implicitHeight : unsupported.implicitHeight

    FileDialog {
        id: zipPicker
        title: I18n.t("从本地文件导入…")
        fileMode: FileDialog.OpenFiles
        nameFilters: ["ZIP (*.zip)", I18n.t("所有文件 (*)")]
        onAccepted: if (capabilities && typeof capabilities.importDataFiles === "function") capabilities.importDataFiles(selectedFiles)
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
    component Title: Text {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(13)
        font.weight: Font.DemiBold
        color: Theme.ink
    }
    component Note: Text {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        color: Theme.muted
    }
    component Divider: Rectangle {
        Layout.fillWidth: true
        implicitHeight: 1
        color: Theme.line
    }
    Column {
        id: body
        width: parent.width
        spacing: 14
        visible: root.supported
        SectionCard {
            visible: !root.installed
            width: parent.width
            padding: 20
            ColumnLayout {
                width: parent.width
                spacing: 12
                RowLayout {
                    spacing: 10
                    Glyph { name: "file-database"; color: Theme.accent }
                    Title { text: I18n.t("安装数据库组件") }
                    Note { Layout.fillWidth: false; text: root.sizeText(root.componentSize()) }
                }
                Note {
                    text: {
                        if (!root.analysisSession) return I18n.t("安装后，即可在本地对话中查询表格和参考文档。")
                        if (root.db.unavailableReason) return I18n.t(root.db.unavailableReason)
                        return root.db.analysisAutoSetup
                            ? I18n.t("首次发送消息时，Umeko 会自动安装数据库组件，安装完成后继续分析。")
                            : I18n.t("已关闭 Rubik 引擎，表格将作为普通附件发送。")
                    }
                }
                Divider {}
                Repeater {
                    model: ["data-qa-engine", "data-qa-bge-base-zh"]
                    RowLayout {
                        required property string modelData
                        readonly property var asset: (root.capabilities?.displayAssets || []).find(a => a.id === modelData)
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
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
                Note {
                    visible: root.downloadState() === "active"
                    text: I18n.t("正在准备数据库组件：%1%").arg(Math.round(progressBar.value * 100))
                }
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
                Note {
                    visible: root.downloadState() === "queued"
                    text: I18n.t("正在排队，等待前面的本地能力下载完成…")
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    ActionButton {
                        objectName: "databaseDownloadButton"
                        text: I18n.t(root.downloadState() === "paused" ? "继续下载" : "下载并安装")
                        primary: true
                        visible: root.downloadState() !== "active"
                        enabled: !!root.capabilities && root.downloadState() !== "queued"
                        onClicked: root.capabilities.perform("download", "data-qa", "")
                    }
                    ActionButton {
                        objectName: "databasePauseDownloadButton"
                        text: I18n.t("暂停下载")
                        visible: root.downloadState() === "active"
                        onClicked: root.capabilities.cancelDataDownload()
                    }
                    ActionButton {
                        objectName: "databaseImportZipButton"
                        text: I18n.t("离线安装")
                        hint: I18n.t("选择本地引擎和向量模型的 ZIP 压缩包。")
                        onClicked: zipPicker.open()
                    }
                    ActionButton {
                        text: I18n.t("管理组件")
                        quiet: true
                        onClicked: root.openManager()
                    }
                }
            }
        }
        SectionCard {
            visible: root.installed
            width: parent.width
            padding: 20
            ColumnLayout {
                width: parent.width
                spacing: 16
                RowLayout {
                    spacing: 12
                    Glyph { name: "file-database"; color: Theme.accent }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 4
                        Title { id: defaultTitle; text: I18n.t("新对话默认启用数据库") }
                        Note { text: I18n.t("已有对话的设置保持不变。") }
                    }
                    Toggle {
                        objectName: "databaseDefaultSwitch"
                        Accessible.name: defaultTitle.text
                        checked: root.db?.defaultEnabled !== false
                        onToggled: root.db.setDefaultEnabled(checked)
                    }
                }
                Divider {}
                RowLayout {
                    spacing: 12
                    Glyph { name: "settings-local"; color: Theme.accent }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 4
                        Title { text: I18n.t("本地引擎") }
                        RowLayout {
                            spacing: 6
                            Rectangle {
                                implicitWidth: 7
                                implicitHeight: 7
                                radius: 4
                                color: root.db?.status === "error" ? Theme.danger : Theme.accent
                            }
                            Note {
                                objectName: "databaseEngineStatus"
                                text: Status.engineText(root.db?.status, I18n, true)
                                color: root.db?.status === "error" ? Theme.danger : Theme.muted
                            }
                        }
                    }
                    ActionButton {
                        objectName: "databaseManageComponents"
                        text: I18n.t("管理组件")
                        hint: I18n.t("管理存储与卸载")
                        onClicked: root.openManager()
                    }
                }
                Note {
                    visible: root.db?.status === "error" && !!root.db?.lastError
                    text: I18n.t(root.db?.lastError || "")
                    color: Theme.danger
                }
                Note {
                    objectName: "databaseEngineMismatchBanner"
                    visible: !!root.db?.engineVersionMismatch
                    text: I18n.t("数据库引擎已更新，请等待当前查询结束后重启应用以启用新功能。")
                    color: Theme.danger
                }
                Note {
                    objectName: "databaseOldEngineHint"
                    visible: !root.supportsDocuments && !root.db?.engineVersionMismatch
                    text: I18n.t("当前本地数据引擎版本较旧，更新组件后可使用参考文档与业务规则功能。")
                }
                Divider {}
                RowLayout {
                    objectName: "databaseSourcesSection"
                    spacing: 12
                    Glyph { name: "sidebar-folder"; color: Theme.accent }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 4
                        Title { text: I18n.t("资料库") }
                        Note { text: I18n.t("在对话侧栏管理会话、项目和全局资料。") }
                    }
                    ActionButton {
                        objectName: "databaseOpenLibrary"
                        text: I18n.t("打开侧栏")
                        onClicked: root.Window.window.openDatabaseChat()
                    }
                }
            }
        }
        RowLayout {
            width: parent.width
            spacing: 7
            Glyph {
                Layout.alignment: Qt.AlignTop
                Layout.preferredWidth: Theme.icon(15)
                Layout.preferredHeight: Theme.icon(15)
                name: "lock"
            }
            Note {
                font.pixelSize: Theme.font(11)
                text: I18n.t("索引保存在本机。提问时，会将表结构和相关资料片段发送给当前对话的模型。")
            }
        }
    }
    SectionCard {
        id: unsupported
        visible: !root.supported; width: parent.width
        ColumnLayout { width: parent.width; spacing: 8
            Text { textFormat: Text.PlainText; text: I18n.t("数据库"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
            Text { textFormat: Text.PlainText; text: I18n.t("本地数据库引擎当前仅支持 Windows x64。"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap }
        }
    }
}
