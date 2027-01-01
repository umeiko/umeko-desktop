import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "markdown.js" as Markdown

Column {
    id: root
    objectName: "aboutPage"
    readonly property var about: backend.appAbout
    // Progress shares the release notifier. Keep Markdown input stable: Qt's
    // normalized text differs from its source and reassigning it resets reading state.
    readonly property string releaseNotes: about.release.notes || ""
    readonly property bool transferring: about.download.state === "downloading" || about.download.state === "verifying"
    function bytes(value) {
        const n = Math.max(0, Number(value || 0))
        return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : (n / 1024).toFixed(0) + " KB"
    }
    function remaining(seconds) {
        return seconds >= 60 ? Math.ceil(seconds / 60) + I18n.t("分钟") : Math.ceil(seconds) + I18n.t("秒")
    }
    spacing: 18
    AppInstallDialog { id: installConfirmation; about: root.about }
    Connections {
        target: root.about
        function onConfirmationRequired() {
            if (root.visible) installConfirmation.open()
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true; spacing: 16
                CharacterArt { objectName: "aboutApplicationArtwork"; fallbackSource: "../icons/app.png"; artwork: Character.personalityEnabled ? fallbackSource : Character.asset("avatarSmile", fallbackSource); Layout.preferredWidth: 60; Layout.preferredHeight: 60; sourceSize: Qt.size(120, 120); mipmap: true }
                RowLayout {
                    Layout.fillWidth: true; spacing: 4
                    Text { font.family: Theme.fontFamily; text: root.about.info.name; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold }
                    HelpButton { help: I18n.t("以 Pi Coding Agent 为内核的桌面 Agent 客户端") }
                    Item { Layout.fillWidth: true }
                }
                SettingsAction { objectName: "aboutProjectButton"; text: "GitHub"; glyph: "external-link"; onClicked: root.about.openProject() }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
            GridLayout {
                Layout.fillWidth: true; columns: 2; columnSpacing: 18; rowSpacing: 15
                Text { font.family: Theme.fontFamily; text: I18n.t("当前版本"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible); Layout.preferredWidth: 100 }
                TextEdit { Layout.alignment: Qt.AlignRight; horizontalAlignment: Text.AlignRight; selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText; font.family: Theme.fontFamily; objectName: "aboutVersion"; Layout.fillWidth: true; text: "v" + root.about.info.version; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText }
                Text { font.family: Theme.fontFamily; text: I18n.t("作者"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                SettingsAction { Layout.alignment: Qt.AlignRight; objectName: "aboutAuthorButton"; text: root.about.info.author; glyph: "external-link"; quiet: true; implicitHeight: 26; onClicked: root.about.openAuthor() }
                Text { font.family: Theme.fontFamily; text: I18n.t("项目地址"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                TextEdit { Layout.alignment: Qt.AlignRight; horizontalAlignment: Text.AlignRight; selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText; font.family: Theme.fontFamily; objectName: "aboutRepository"; Layout.fillWidth: true; Layout.minimumWidth: 90; text: root.about.info.projectUrl; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap }
                Text { font.family: Theme.fontFamily; text: I18n.t("构建平台"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                Text { Layout.alignment: Qt.AlignRight; horizontalAlignment: Text.AlignRight; font.family: Theme.fontFamily; objectName: "aboutPlatform"; Layout.fillWidth: true; text: root.about.info.buildPlatform; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
                Text { font.family: Theme.fontFamily; text: I18n.t("构建类型"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                Text { Layout.alignment: Qt.AlignRight; horizontalAlignment: Text.AlignRight; font.family: Theme.fontFamily; text: I18n.t(root.about.info.buildType); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
                Text { font.family: Theme.fontFamily; text: I18n.t("构建时间"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                Text { Layout.alignment: Qt.AlignRight; horizontalAlignment: Text.AlignRight; font.family: Theme.fontFamily; text: root.about.info.builtAt; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
                Text { font.family: Theme.fontFamily; text: I18n.t("提交版本"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                TextEdit { Layout.alignment: Qt.AlignRight; horizontalAlignment: Text.AlignRight; selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText; font.family: Theme.fontFamily; text: root.about.info.commit + (root.about.info.dirty ? I18n.t("（含未提交修改）") : ""); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText }
                Text { font.family: Theme.fontFamily; text: I18n.t("Agent 内核"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
                Text { Layout.alignment: Qt.AlignRight; horizontalAlignment: Text.AlignRight; font.family: Theme.fontFamily; text: "Pi Coding Agent · " + backend.kernelVersion; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            }
            SettingsAction { objectName: "copyAboutInfoButton"; Layout.alignment: Qt.AlignRight; text: I18n.t("复制项目信息"); glyph: "copy"; quiet: true; onClicked: root.about.copyInfo() }
        }
    }
    SectionCard {
        objectName: "aboutChannel"
        width: parent.width
        PreviewChannelSettings { width: parent.width; enabled: !root.about.busy && !root.transferring }
    }
    SectionCard {
        objectName: "aboutUpdates"
        visible: root.about.preview.channel === "release"
        enabled: !root.about.preview.busy
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                Text { font.family: Theme.fontFamily; text: I18n.t("客户端更新"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold }
                HelpButton { Layout.leftMargin: -8; help: (root.about.updateChannel === "custom" ? I18n.t("检查第三方更新通道的最新版本。") : I18n.t("检查 GitHub 上的最新正式发布版本。")) }
                Item { Layout.fillWidth: true }
                BusyIndicator { visible: root.about.busy; running: visible; implicitWidth: 22; implicitHeight: 22 }
                SettingsAction { objectName: "checkAppUpdatesButton"; text: root.about.busy ? I18n.t("检查中…") : I18n.t("检查更新"); glyph: "refresh"; primary: true; enabled: !root.about.busy && !root.transferring; onClicked: root.about.checkUpdates() }
            }
            Text { font.family: Theme.fontFamily; objectName: "appUpdateStatus"; Layout.fillWidth: true; text: I18n.t(root.about.release.message); visible: !!text; textFormat: Text.PlainText; wrapMode: Text.Wrap; color: root.about.release.state === "error" ? Theme.danger : root.about.release.state === "available" ? Theme.accent : Theme.ink; font.pixelSize: Theme.settingsMetaSize(visible) }
            Text { font.family: Theme.fontFamily; visible: root.about.checkedAt !== ""; text: I18n.t("上次检查：") + root.about.checkedAt; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
            Text { font.family: Theme.fontFamily; objectName: "appDownloadStatus"; Layout.fillWidth: true; visible: !!root.about.download.state; text: I18n.t(root.about.download.message) + (root.about.download.state === "downloading" ? " " + (root.about.download.progress || 0) + "%" : root.about.download.state === "ready" && root.about.download.path ? " · " + root.about.download.path : ""); color: root.about.download.state === "error" ? Theme.danger : Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap; textFormat: Text.PlainText }
            Text { font.family: Theme.fontFamily;
                objectName: "appDownloadDetails"
                Layout.fillWidth: true; visible: !!root.about.download.total && root.about.download.state !== "ready"
                text: root.bytes(root.about.download.received) + " / " + root.bytes(root.about.download.total)
                      + (root.about.download.speed > 0 ? " · " + root.bytes(root.about.download.speed) + "/s" : "")
                      + (root.about.download.eta > 0 && root.about.download.state === "downloading" ? " · " + I18n.t("剩余约 ") + root.remaining(root.about.download.eta) : "")
                      + (root.about.download.route ? " · " + I18n.t(root.about.download.route) : "")
                color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap
            }
            ProgressBar { objectName: "appDownloadProgress"; Layout.fillWidth: true; visible: root.transferring || !!root.about.download.resumable || root.about.busy && !!root.about.installation.state; value: (root.about.download.progress || 0) / 100; indeterminate: root.about.download.state === "verifying" || root.about.busy && !root.transferring }

            Text { font.family: Theme.fontFamily; Layout.fillWidth: true; visible: !!root.about.installation.message; text: I18n.t(root.about.installation.message); color: root.about.installation.state === "error" ? Theme.danger : Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap; textFormat: Text.PlainText }
            InlineScrollView {
                visible: root.releaseNotes !== ""
                Layout.fillWidth: true; Layout.preferredHeight: 160; clip: true
                TextArea {
                    objectName: "appReleaseNotes"
                    // Preserve literal HTML tags instead of letting Qt consume them.
                    readonly property bool literalHtml: /<\/[a-z][\w-]*\s*>/i.test(root.releaseNotes)
                    textFormat: literalHtml ? TextEdit.PlainText : TextEdit.MarkdownText
                    text: textFormat === TextEdit.PlainText ? root.releaseNotes : Markdown.forQt(root.releaseNotes)
                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                    color: Theme.ink; palette.link: Theme.accent
                    selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible); padding: 12
                    onLinkActivated: link => { if (/^https?:\/\//i.test(link)) Qt.openUrlExternally(link) }
                    background: Rectangle { radius: 8; color: Theme.bg; border.color: Theme.line }
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line; opacity: 0.7 }
            Text {
                objectName: "msiUpdateHint"
                visible: root.about.msiManaged === true
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: I18n.t("此版本由 Windows Installer 管理。发现新版本后，请退出 Umeko 并运行新版 MSI 安装包。")
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize(visible)
                color: Theme.ink
            }
            RowLayout {
                visible: root.about.msiManaged !== true
                Layout.fillWidth: true; spacing: 12
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { font.family: Theme.fontFamily; text: I18n.t("自动后台下载更新"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); wrapMode: Text.Wrap; Layout.minimumWidth: 0 }
                    HelpButton { help: I18n.t("发现新版本后在后台静默下载并校验，完成后提醒重启，不打断当前工作。") }
                    Item { Layout.fillWidth: true }
                }
                Toggle {
                    objectName: "autoDownloadUpdateToggle"
                    checked: root.about.autoDownload
                    Accessible.name: I18n.t("自动后台下载更新")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.about.autoDownload)
                        root.about.setAutoDownload(value)
                    }
                }
            }
            RowLayout {
                visible: root.about.msiManaged !== true
                Layout.fillWidth: true; spacing: 12
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { font.family: Theme.fontFamily; text: I18n.t("更新后自动删除安装包"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); wrapMode: Text.Wrap; Layout.minimumWidth: 0 }
                    HelpButton { help: I18n.t("安装完成后自动清理已下载的安装包，节省磁盘空间。") }
                    Item { Layout.fillWidth: true }
                }
                Toggle {
                    objectName: "deleteUpdatePackageToggle"
                    checked: root.about.deletePackageAfterInstall
                    Accessible.name: I18n.t("更新后自动删除安装包")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.about.deletePackageAfterInstall)
                        root.about.setDeletePackageAfterInstall(value)
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                SettingsAction { objectName: "openAppReleasesButton"; visible: root.about.updateChannel !== "custom" || !!(root.about.release.url || root.about.customChannelUrl); text: root.about.updateChannel === "custom" ? I18n.t("打开通道地址") : I18n.t("查看发布页"); glyph: "external-link"; onClicked: root.about.openReleases() }
                SettingsAction { objectName: "downloadAppUpdateButton"; visible: !!root.about.release.asset && !["ready", "preparing"].includes(root.about.download.state); text: I18n.t(root.about.download.state === "paused" || root.about.download.resumable ? "继续下载" : "下载更新"); glyph: "download"; primary: true; enabled: !root.about.busy && !root.transferring; onClicked: root.about.downloadUpdate() }
                SettingsAction {
                    objectName: "installAppUpdateButton"
                    visible: root.about.download.state === "ready"
                    text: I18n.t("重启更新")
                    glyph: "refresh"
                    primary: true
                    enabled: !root.about.busy
                    onClicked: {
                        if (root.about.busy || root.about.download.state !== "ready") return
                        if (!root.about.restartToUpdate()) installConfirmation.open()
                    }
                }
                SettingsAction { objectName: "cancelAppDownloadButton"; visible: root.transferring; text: I18n.t("暂停下载"); onClicked: root.about.cancelUpdate() }
                SettingsAction { visible: root.about.download.state === "ready"; glyph: "folder"; quiet: true; hint: I18n.t("在文件夹中查看"); onClicked: root.about.showDownloadedUpdate() }
            }
        }
    }
    SectionCard {
        id: nativeFallbackCard
        objectName: "aboutNativeFallbackCard"
        visible: root.about.hasNativeFallbacks
        width: parent.width
        background: Rectangle { color: Theme.surface; radius: 12; border.color: Theme.dark ? "#7a5b24" : "#e3b341" }
        property bool showDiagnostics: true
        ColumnLayout {
            width: parent.width; spacing: 12
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Glyph {
                    objectName: "aboutNativeFallbackIcon"
                    name: "alert-triangle"
                    color: Theme.warning
                    semanticTint: true
                    Layout.preferredWidth: Theme.icon(18)
                    Layout.preferredHeight: Theme.icon(18)
                }
                Text {
                    objectName: "aboutNativeFallbackTitle"
                    font.family: Theme.fontFamily
                    text: I18n.t("原生模块已回退") + " (" + root.about.nativeFallbacks.length + ")"
                    color: Theme.dark ? "#f0c36d" : "#9a6700"
                    font.pixelSize: Theme.settingsBodySize(visible)
                    font.weight: Font.DemiBold
                }
                Item { Layout.fillWidth: true }
                SettingsAction {
                    objectName: "toggleNativeDiagnosticsButton"
                    text: nativeFallbackCard.showDiagnostics ? I18n.t("收起调试信息") : I18n.t("展开调试信息")
                    quiet: true
                    onClicked: nativeFallbackCard.showDiagnostics = !nativeFallbackCard.showDiagnostics
                }
                SettingsAction {
                    objectName: "copyNativeDiagnosticsButton"
                    text: I18n.t("复制调试信息")
                    glyph: "copy"
                    quiet: true
                    onClicked: root.about.copyNativeDiagnostics()
                }
            }
            Text {
                font.family: Theme.fontFamily
                Layout.fillWidth: true
                text: I18n.t("检测到以下 Rust 原生模块加载失败或不可用，应用已自动回退至兼容实现以保障正常使用。如需协助排查，可复制下方调试信息提供给开发人员。")
                color: Theme.muted
                font.pixelSize: Theme.settingsMetaSize(visible)
                wrapMode: Text.Wrap
            }
            Repeater {
                model: root.about.nativeFallbacks
                delegate: Rectangle {
                    required property var modelData
                    Layout.fillWidth: true
                    implicitHeight: itemCol.implicitHeight + 20
                    radius: 8
                    color: Theme.dark ? "#221d14" : "#fffaf0"
                    border.color: Theme.dark ? "#564320" : "#edd8a5"
                    ColumnLayout {
                        id: itemCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 4
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            Text {
                                font.family: Theme.fontFamily
                                text: backend.language === "en" ? (modelData.titleEn || modelData.id) : (modelData.title || modelData.id)
                                color: Theme.ink
                                font.pixelSize: Theme.settingsMetaSize(visible)
                                font.weight: Font.DemiBold
                                Layout.fillWidth: true
                                wrapMode: Text.Wrap
                            }
                            Rectangle {
                                radius: 4
                                color: Theme.dark ? "#4a3714" : "#f7e3b0"
                                implicitWidth: stageText.implicitWidth + 12
                                implicitHeight: stageText.implicitHeight + 4
                                Text {
                                    id: stageText
                                    anchors.centerIn: parent
                                    font.family: Theme.monoFont
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                    color: Theme.dark ? "#f0c36d" : "#7c5200"
                                    text: modelData.stage || "fallback"
                                }
                            }
                        }
                        Text {
                            font.family: Theme.fontFamily
                            Layout.fillWidth: true
                            text: backend.language === "en" ? (modelData.fallbackEn || "") : (modelData.fallback || "")
                            color: Theme.ink
                            font.pixelSize: Theme.settingsMetaSize(visible)
                            wrapMode: Text.Wrap
                        }
                        Text {
                            visible: !!modelData.reason
                            font.family: Theme.monoFont
                            Layout.fillWidth: true
                            text: I18n.t("原因：") + (modelData.reason || "")
                            color: Theme.muted
                            font.pixelSize: Theme.settingsMetaSize(visible)
                            wrapMode: Text.WrapAnywhere
                            textFormat: Text.PlainText
                        }
                        Text {
                            visible: !!modelData.path
                            font.family: Theme.monoFont
                            Layout.fillWidth: true
                            text: I18n.t("路径：") + (modelData.path || "")
                            color: Theme.muted
                            font.pixelSize: Theme.settingsMetaSize(visible)
                            wrapMode: Text.WrapAnywhere
                            textFormat: Text.PlainText
                        }
                    }
                }
            }
            InlineScrollView {
                visible: nativeFallbackCard.showDiagnostics
                Layout.fillWidth: true
                Layout.preferredHeight: 150
                clip: true
                TextArea {
                    objectName: "aboutNativeDiagnosticsText"
                    text: root.about.nativeDebugReport
                    textFormat: TextEdit.PlainText
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.WrapAnywhere
                    color: Theme.ink
                    selectionColor: Theme.selectionBg
                    selectedTextColor: Theme.selectionText
                    font.family: Theme.monoFont
                    font.pixelSize: Theme.settingsMetaSize(visible)
                    padding: 10
                    background: Rectangle { radius: 8; color: Theme.bg; border.color: Theme.line }
                }
            }
        }
    }
}
