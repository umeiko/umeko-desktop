import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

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
    readonly property bool archiveError: Boolean(installer.status.archiveError)
    readonly property string statusText: {
        switch (state) {
        case "complete": return installer.status.archiveError || installer.status.launchError || (migrating
            ? (english ? "Migration complete" : "迁移完成") : (english ? "Installed" : "安装完成"))
        case "blocked":
        case "error": return installer.status.message || (english ? "Installation failed" : "安装失败")
        case "waiting": return english ? "Waiting for Umeko…" : "等待退出…"
        case "scanning": return english ? "Scanning data…" : "正在读取目录…"
        case "copying": return english ? "Copying data…" : "正在迁移数据…"
        case "activating": return english ? "Saving the new location…" : "正在切换目录…"
        case "verifying": return english ? "Verifying…" : "校验中…"
        default: return english ? "Installing…" : "安装中…"
        }
    }
    onClosing: function(close) {
        close.accepted = settled && installer.prepareClose()
        if (blocked) installer.finish()
    }
    component InstallerButton: Button {
        property bool primary: true
        Layout.preferredWidth: 112
        implicitHeight: 36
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
            Accessible.name: window.archiveError || installer.status.launchError ? text : installer.status.message || text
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
                checked: false
                onToggled: installer.setDeleteArchiveOnExit(checked)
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
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 12
            visible: window.settled || window.blocked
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
                text: window.english ? "Retry" : "重试"
                onClicked: installer.retry()
            }
        }
    }
}
