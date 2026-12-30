import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl
import QtQuick.Layouts
import "english.js" as English

ApplicationWindow {
    id: window
    objectName: "updateInstallerWindow"
    visible: true
    width: 360; height: Math.max(380, content.implicitHeight + 64)
    minimumWidth: 320; minimumHeight: 360
    title: migrating ? (english ? "Umeko Data Migration" : "Umeko 数据迁移") : (english ? "Umeko Update" : "Umeko 更新")
    color: "#f7f9fd"
    readonly property string state: installer.status.state || "waiting"
    readonly property bool english: installer.language === "en"
    readonly property bool migrating: installer.migration === true
    readonly property bool settled: state === "complete" || state === "error"
    readonly property bool blocked: state === "blocked"
    readonly property bool canStopBlockers: Boolean(installer.status.canStopBlockers)
    readonly property bool archiveError: Boolean(installer.status.archiveError)
    // The standalone engine has no main-window backend for the I18n singleton.
    function translated(value, fallback) {
        const text = String(value || "")
        if (!text) return fallback
        if (!english || !/[\u3400-\u9fff]/.test(text)) return text
        if (Object.prototype.hasOwnProperty.call(English.strings, text)) return English.strings[text]
        const unsafe = "更新包包含不安全路径："
        if (text.startsWith(unsafe)) return English.strings[unsafe] + text.slice(unsafe.length)
        const recovery = text.match(/^([\s\S]*)；自动恢复失败，旧版本保存在 (.+)：([\s\S]*)$/)
        if (recovery) return translated(recovery[1], fallback) + " Automatic recovery failed. The previous version is in "
                + recovery[2] + ": " + translated(recovery[3], "Restore failed.")
        const busy = text.match(/^安装目录正被这些程序使用：(.+)。请关闭它们后重试。$/)
        if (busy) return "Close these programs and try again: " + busy[1].split("、").join(", ")
        const remaining = text.match(/^仍无法停止这些程序：(.+)。请手动关闭它们后重试。$/)
        if (remaining) return "Could not stop these programs. Close them manually and try again: " + remaining[1].split("、").join(", ")
        const cancelled = text.match(/^已取消管理员授权。请手动关闭 (.+) 后重试，或再次点击「停止这些程序」。$/)
        if (cancelled) return "Administrator approval cancelled. Close " + cancelled[1].split("、").join(", ") + " or click Stop these programs again."
        const stop = text.match(/^未能停止占用程序（(.+)）。请手动关闭后重试。$/)
        if (stop) return "Could not stop programs (" + translated(stop[1], "unknown error") + "). Close them manually and try again."
        return fallback
    }
    readonly property string statusText: {
        switch (state) {
        case "complete": return installer.status.archiveError || installer.status.launchError || (migrating
            ? (english ? "Migration complete" : "迁移完成")
            : installer.autoLaunching
                ? (english ? "Starting the new version…" : "正在启动新版本…")
                : (english ? "Installed" : "安装完成"))
        case "blocked": return translated(installer.status.message, english ? "Close programs using the installation folder and try again." : "安装失败")
        case "error": return translated(installer.status.message, english ? "Installation failed" : "安装失败")
        case "stopping": return translated(installer.status.message, english ? "Stopping programs…" : "正在停止占用程序…")
        case "preparing": return english ? "Preparing update…" : "正在准备更新…"
        case "cleaning": return english ? "Stopping background Umeko processes…" : "正在清理后台 Umeko 及相关进程…"
        case "waiting": return english ? "Waiting for Umeko to save and exit…" : "正在等待主程序保存并退出…"
        case "scanning": return english ? "Scanning data…" : "正在读取目录…"
        case "copying": return english ? "Copying data…" : "正在迁移数据…"
        case "activating": return english ? "Saving the new location…" : "正在切换目录…"
        case "verifying": return english ? "Verifying the package…" : "正在校验安装包…"
        case "extracting": return english ? "Extracting the package…" : "正在解压安装包…"
        case "installing":
        case "finishing": return english ? "Installing the new version…" : "正在安装新版本…"
        default: return english ? "Installing…" : "安装中…"
        }
    }
    onClosing: function(close) {
        close.accepted = state === "cancelled"
                         || (settled && installer.prepareClose())
        if (blocked) installer.finish()
    }
    component InstallerButton: Button {
        property bool primary: true
        Layout.preferredWidth: 112
        implicitHeight: 36
        hoverEnabled: true
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            radius: 7
            border.width: parent.primary ? 0 : 1
            border.color: "#d6e0ed"
            color: parent.primary ? (parent.down ? "#436aa9" : parent.hovered ? "#5d85c4" : "#527bbd")
                                  : parent.down || parent.hovered ? "#eaf0f8" : "transparent"
        }
        contentItem: Text {
            text: parent.text; color: parent.primary ? "white" : "#354862"; font.pixelSize: 13
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        }
    }
    ColumnLayout {
        id: content
        anchors.centerIn: parent
        width: parent.width - 64
        spacing: 22
        Image {
            objectName: "installerMascot"
            source: window.state === "error"
                ? "../icons/yanami-installer-error.png"
                : window.state === "complete"
                    ? "../icons/yanami-installer.png"
                    : "../icons/yanami-installing.png"
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: 192; Layout.preferredHeight: 192
            fillMode: Image.PreserveAspectFit
            smooth: true; mipmap: true
        }
        Text {
            objectName: "installerStatus"
            text: window.statusText
            Accessible.name: window.archiveError || installer.status.launchError ? text : window.translated(installer.status.message, text)
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap; textFormat: Text.PlainText
            color: window.state === "error" || window.blocked || window.archiveError ? "#b94d5b" : "#354862"
            font.pixelSize: 14
        }
        ProgressBar {
            id: progress
            objectName: "installerProgress"
            Layout.fillWidth: true
            visible: window.state !== "error" && !window.blocked
            from: 0; to: 1
            value: Math.max(0, installer.status.progress || 0)
            indeterminate: !window.settled && (installer.status.progress === undefined || installer.status.progress < 0)
            background: Rectangle { implicitHeight: 3; radius: 1.5; color: "#e1e7f0" }
            contentItem: Item {
                implicitHeight: 3; clip: true
                Rectangle {
                    property real slide: 0
                    x: progress.indeterminate ? parent.width * slide : 0
                    width: parent.width * (progress.indeterminate ? 0.3 : progress.visualPosition)
                    height: 3; radius: 1.5; color: "#527bbd"
                    NumberAnimation on slide { running: progress.indeterminate; from: -0.3; to: 1; duration: 1200; loops: Animation.Infinite }
                }
            }
        }
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            visible: installer.hasArchive === true
            spacing: 4
            CheckBox {
                id: removeArchive
                objectName: "deleteInstallerPackage"
                text: window.english ? "Delete installer package" : "删除安装包"
                font.pixelSize: 13
                padding: 4; spacing: 8; hoverEnabled: true
                checked: installer.deleteArchiveOnExit === true
                onToggled: installer.setDeleteArchiveOnExit(checked)
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                indicator: Item {
                    x: removeArchive.leftPadding
                    y: removeArchive.topPadding + (removeArchive.availableHeight - height) / 2
                    implicitWidth: 18; implicitHeight: 18
                    Rectangle {
                        anchors.fill: parent
                        radius: 4
                        border.color: removeArchive.visualFocus
                            ? "#527bbd"
                            : removeArchive.checked
                                ? Qt.darker("#527bbd", 1.15)
                                : removeArchive.hovered ? "#8ca5c9" : "#b9c7db"
                        gradient: Gradient {
                            GradientStop { position: 0; color: removeArchive.checked ? Qt.lighter("#527bbd", removeArchive.down ? 0.94 : 1.18) : "#e8edf5" }
                            GradientStop { position: 0.45; color: removeArchive.checked ? "#527bbd" : "#f7f9fc" }
                            GradientStop { position: 1; color: removeArchive.checked ? Qt.darker("#527bbd", 1.10) : "#ffffff" }
                        }
                        Rectangle {
                            anchors.fill: parent; anchors.margins: 1; radius: 3
                            color: "transparent"
                            border.color: removeArchive.checked ? "#3affffff" : "#b0ffffff"
                        }
                    }
                    IconImage {
                        anchors.centerIn: parent
                        width: 13; height: 13
                        sourceSize: Qt.size(32, 32)
                        source: "../icons/check.svg"
                        color: "#ffffff"
                        visible: removeArchive.checked
                    }
                }
                contentItem: Text {
                    text: removeArchive.text
                    font: removeArchive.font
                    color: "#354862"
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: removeArchive.indicator.width + removeArchive.spacing
                }
            }
            ToolButton {
                objectName: "revealInstallerPackage"
                Accessible.name: window.english ? "Show installer package in file manager" : "在文件管理器中显示安装包"
                ToolTip.text: Accessible.name
                ToolTip.visible: hovered || activeFocus
                ToolTip.delay: 500
                hoverEnabled: true
                Layout.preferredWidth: 26; Layout.preferredHeight: 26
                padding: 6
                background: Rectangle {
                    radius: 5
                    color: parent.down ? "#dfe9f8" : parent.hovered || parent.activeFocus ? "#eaf0f8" : "transparent"
                }
                contentItem: Image {
                    source: "../icons/external-link.svg"
                    fillMode: Image.PreserveAspectFit
                    sourceSize.width: 14; sourceSize.height: 14
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                onClicked: installer.revealArchive()
            }
        }
        ColumnLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 10
            visible: window.settled || window.blocked
            InstallerButton {
                objectName: "stopBlockersButton"
                visible: window.blocked && window.canStopBlockers
                primary: true
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 236
                text: window.english ? "Stop these programs" : "停止这些程序"
                onClicked: installer.stopBlockers()
            }
            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 12
                InstallerButton {
                    objectName: "finishInstallationButton"
                    primary: !window.blocked
                    text: window.state === "complete" && !installer.status.launched
                          ? (window.migrating ? (window.english ? "Launch" : "启动")
                                             : (window.english ? "Open Umeko" : "打开 Umeko"))
                          : installer.canReturn === true ? (window.english ? "Return to Umeko" : "返回 Umeko")
                          : (window.english ? "Close" : "关闭")
                    onClicked: installer.finish()
                }
                InstallerButton {
                    objectName: "retryInstallationButton"
                    visible: window.blocked
                    primary: !window.canStopBlockers
                    text: window.english ? "Retry" : "重试"
                    onClicked: installer.retry()
                }
            }
        }
    }
}
