import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs as NativeDialogs
import "remoteConnectionStatus.js" as RemoteStatus

Rectangle {
    id: card
    required property var modelData
    required property bool expanded
    required property bool testing
    required property bool canTest
    required property bool tested
    required property string testError
    signal detailsRequested()
    signal testRequested()
    signal loginRequested()
    signal engineSettingsRequested()
    property bool confirming: false
    readonly property bool windows: modelData.platform === "windows"
    readonly property bool needsPassword: !!modelData.passwordRequired
    readonly property bool busy: modelData.state === "connecting" || modelData.state === "reconnecting"
    readonly property bool failed: !!testError || modelData.state === "error"
    readonly property bool online: modelData.state === "connected"
    readonly property bool compact: width < Theme.control(500)
    readonly property color statusTint: needsPassword ? Theme.warning : failed ? Theme.danger
        : busy || testing ? Theme.accent : online ? Theme.success : Theme.muted
    property double clock: Date.now()
    readonly property bool prolongedOutage: modelData.state === "reconnecting"
        && !!modelData.outageNoticeAt && clock >= modelData.outageNoticeAt
    onExpandedChanged: confirming = false

    implicitHeight: body.implicitHeight + 28
    radius: Theme.radius(13)
    color: headerHover.hovered ? Qt.tint(Theme.surface, Qt.alpha(Theme.accent, 0.025)) : Theme.surface
    border.color: expanded || headerHover.hovered ? Qt.alpha(Theme.accent, 0.35) : Theme.line
    Behavior on border.color { ColorAnimation { duration: 110 } }
    Timer {
        interval: 1000
        repeat: true
        running: card.modelData.state === "reconnecting" && !!card.modelData.outageNoticeAt && !card.prolongedOutage
        onTriggered: card.clock = Date.now()
    }

    ColumnLayout {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 14
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                HoverHandler { id: headerHover; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: card.detailsRequested() }
                Rectangle {
                    implicitWidth: Theme.control(44)
                    implicitHeight: implicitWidth
                    radius: Theme.radius(12)
                    readonly property color tone: Theme.softToneColor(machineIcon.resolvedTone)
                    color: machineIcon.useColor ? Qt.alpha(tone, Theme.dark ? 0.17 : 0.09) : Theme.hover
                    border.color: machineIcon.useColor ? Qt.alpha(tone, Theme.dark ? 0.22 : 0.12) : Theme.line
                    StyledIcon {
                        id: machineIcon
                        objectName: "remoteMachineIcon_" + modelData.name
                        anchors.centerIn: parent
                        assetName: card.windows ? "remote-windows" : "remote-linux"
                        softTint: true
                        tint: Theme.ink
                        width: Theme.icon(28); height: width
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 5
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 9
                        Text {
                            id: nameLabel
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.maximumWidth: implicitWidth
                            text: modelData.name
                            textFormat: Text.PlainText
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(15)
                            font.weight: Font.DemiBold
                            color: Theme.ink
                            elide: Text.ElideMiddle
                        }
                        Rectangle {
                            implicitHeight: Theme.control(21)
                            implicitWidth: statusRow.implicitWidth + 16
                            radius: height / 2
                            color: Qt.alpha(card.statusTint, Theme.dark ? 0.18 : 0.10)
                            Row {
                                id: statusRow
                                anchors.centerIn: parent
                                spacing: 5
                                Rectangle {
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: Theme.icon(6); height: width
                                    radius: width / 2
                                    color: card.statusTint
                                }
                                Text {
                                    id: stateLabel
                                    objectName: "remoteEnvironmentState_" + modelData.name
                                    property string connectionState: modelData.state
                                    text: card.needsPassword ? I18n.t("待登录") : card.testing ? I18n.t("测试中…")
                                        : card.failed ? I18n.t("连接失败") : card.online ? I18n.t("已连接")
                                        : modelData.state === "reconnecting" ? I18n.t("正在重新连接")
                                        : card.busy ? I18n.t("连接中") : I18n.t("未连接")
                                    color: card.statusTint
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(11)
                                    font.weight: Font.Medium
                                }
                            }
                        }
                        Item { Layout.fillWidth: true }
                    }
                    Text {
                        id: addressLabel
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: (modelData.host === modelData.name ? "" : modelData.host + "  ·  ")
                            + (card.windows ? "Windows" : "Linux")
                            + (modelData.authMode === "password" ? "  ·  " + I18n.t("密码登录") : "")
                        textFormat: Text.PlainText
                        elide: Text.ElideMiddle
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                        color: Theme.muted
                    }
                }
                HoverTip {
                    active: headerHover.hovered && (nameLabel.truncated || addressLabel.truncated)
                    text: modelData.name + "\n" + modelData.host
                }
            }
            ActionButton {
                objectName: (card.needsPassword ? "remoteEnvironmentLogin_" : "remoteEnvironmentTest_") + modelData.name
                implicitHeight: Theme.control(32)
                readonly property string label: card.needsPassword ? I18n.t("输入密码")
                    : card.testing ? I18n.t("测试中…") : card.tested && !card.failed ? I18n.t("测试通过") : I18n.t("测试连接")
                text: card.compact ? "" : label
                hint: card.compact ? label : ""
                glyph: card.compact ? (card.needsPassword ? "lock" : "refresh") : ""
                Accessible.name: label
                enabled: card.needsPassword || (card.canTest && !card.busy)
                textColor: card.needsPassword ? Theme.accent : card.tested && !card.failed ? Theme.success : Theme.ink
                onClicked: card.needsPassword ? card.loginRequested() : card.testRequested()
            }
            ActionButton {
                objectName: "remoteEnvironmentDetails_" + modelData.name
                implicitWidth: Theme.control(30)
                implicitHeight: implicitWidth
                glyph: card.expanded ? "chevron-up" : "chevron-down"
                quiet: true
                hint: card.expanded ? I18n.t("收起详情") : I18n.t("查看详情")
                Accessible.name: hint + " " + modelData.name
                onClicked: card.detailsRequested()
            }
        }

        // Progress and failures stay visible even when the details are collapsed.
        ColumnLayout {
            id: envProgressBox
            objectName: "remoteEnvironmentProgress_" + modelData.name
            readonly property var connStatus: RemoteStatus.describe(modelData, false)
            Layout.fillWidth: true
            visible: modelData.state === "connecting" || (modelData.state === "reconnecting" && (connStatus.progress >= 0 || connStatus.phaseText.length > 0))
            spacing: 4

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: I18n.t(envProgressBox.connStatus.phaseText || envProgressBox.connStatus.text)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(11.5)
                }
                Text {
                    visible: envProgressBox.connStatus.percent >= 0
                    text: envProgressBox.connStatus.percent + "%"
                    color: Theme.accent
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(11.5)
                    font.weight: Font.DemiBold
                }
            }
            Rectangle {
                Layout.fillWidth: true
                height: 5
                radius: 2.5
                color: Theme.line
                clip: true
                Rectangle {
                    visible: envProgressBox.connStatus.progress >= 0
                    height: parent.height
                    radius: 2.5
                    color: Theme.accent
                    width: Math.max(parent.height, parent.width * Math.max(0, Math.min(1, envProgressBox.connStatus.progress)))
                    Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                }
                Rectangle {
                    visible: envProgressBox.connStatus.progress < 0
                    width: Math.max(36, parent.width * 0.3)
                    height: parent.height
                    radius: 2.5
                    color: Theme.accent
                    property real phase: 0
                    x: (parent.width + width) * phase - width
                    NumberAnimation on phase {
                        running: envProgressBox.visible && envProgressBox.connStatus.progress < 0
                        from: 0; to: 1; duration: 1200; loops: Animation.Infinite
                        easing.type: Easing.InOutQuad
                    }
                }
            }
        }
        Text {
            objectName: "remoteEnvironmentRetry_" + modelData.name
            Layout.fillWidth: true
            visible: modelData.state === "reconnecting"
            text: (modelData.attempt ? I18n.t("第 %1 次重试").arg(modelData.attempt) : I18n.t("正在重新连接"))
                  + (modelData.nextRetryAt ? " · " + I18n.t("下次重试：%1").arg(Qt.formatDateTime(new Date(modelData.nextRetryAt), "hh:mm:ss"))
                     : modelData.retryAfterMs ? " · " + I18n.t("%1 秒后重试").arg(Math.ceil(modelData.retryAfterMs / 1000)) : "")
            color: Theme.muted
            wrapMode: Text.Wrap
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
        }
        Text {
            objectName: "remoteEnvironmentOutage_" + modelData.name
            Layout.fillWidth: true
            visible: card.prolongedOutage
            text: I18n.t("服务器暂时无法访问，Umeko 会在后台继续重试。")
            color: Theme.muted
            wrapMode: Text.Wrap
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
        }
        Text {
            objectName: "remoteEnvironmentError_" + modelData.name
            Layout.fillWidth: true
            visible: modelData.state === "error" && text.length > 0 || !!card.testError
            text: card.testError || modelData.message || modelData.sshError || ""
            color: Theme.danger
            maximumLineCount: card.expanded ? undefined : 2
            elide: Text.ElideRight
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
        }
        RowLayout {
            visible: modelData.state === "error" && !!(modelData.missingEngine && modelData.missingEngine.assetId)
            spacing: 8
            ActionButton {
                objectName: "remoteEnvironmentDownloadEngine_" + modelData.name
                readonly property string engineId: modelData.missingEngine ? modelData.missingEngine.assetId : ""
                readonly property bool downloading: !!engineId && (backend.localCapabilities.downloads.active === engineId
                    || backend.localCapabilities.downloads.queued.includes(engineId))
                readonly property bool ready: !!engineId && backend.localCapabilities.rows.some(
                    row => row.id === engineId && (row.state === "installed" || row.state === "bundled"))
                height: Theme.control(28)
                primary: true
                enabled: !!engineId && !downloading && !ready
                text: ready ? I18n.t("已就绪") : downloading ? I18n.t("下载中…") : I18n.t("立即下载引擎")
                onClicked: {
                    backend.localCapabilities.perform("download", engineId, "")
                }
            }
            ActionButton {
                height: Theme.control(28)
                quiet: true
                text: I18n.t("本地能力管理")
                onClicked: card.engineSettingsRequested()
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: card.expanded
            spacing: 10
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
            RowLayout {
                Layout.fillWidth: true
                visible: !card.confirming
                spacing: 6
                Text {
                    text: I18n.t("访问本机")
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink
                }
                HelpButton {
                    help: I18n.t("仅用于此主机的远程会话和子智能体。指定目录允许在目录内操作文件，仍遵守会话权限。执行本机命令始终需要单独确认，命令可能访问目录外的内容。")
                }
                Item { Layout.fillWidth: true }
                Picker {
                    id: localAccess
                    objectName: "remoteLocalAccess_" + card.modelData.name
                    readonly property var modes: ["deny", "ask", "directory"]
                    readonly property int saved: modes.indexOf(card.modelData.localAccess || "ask")
                    model: [I18n.t("禁止"), I18n.t("每次询问"), I18n.t("指定目录")]
                    currentIndex: saved
                    Layout.preferredWidth: Theme.control(150)
                    onActivated: index => {
                        currentIndex = Qt.binding(() => saved)
                        if (index === 2) localFolder.open()
                        else backend.setRemoteLocalAccess(card.modelData.name, card.modelData.host, modes[index], "")
                    }
                }
            }
            ActionButton {
                visible: !card.confirming && !!card.modelData.localDirectory
                Layout.fillWidth: true
                glyph: "folder"; quiet: true
                text: folderMetrics.elidedText
                hint: card.modelData.localDirectory || ""
                onClicked: localFolder.open()
                TextMetrics {
                    id: folderMetrics
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    elide: Text.ElideMiddle; elideWidth: Math.max(40, card.width - 100)
                    text: card.modelData.localDirectory || ""
                }
            }
            NativeDialogs.FolderDialog {
                id: localFolder
                title: I18n.t("选择工作目录")
                onAccepted: backend.setRemoteLocalAccess(card.modelData.name, card.modelData.host, "directory", selectedFolder)
            }
            RowLayout {
                Layout.fillWidth: true
                visible: !card.confirming
                spacing: 6
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        visible: !sshClientLabel.visible
                        text: modelData.authMode === "password" ? I18n.t("仅用密码登录")
                            : modelData.identityFile ? I18n.t("SSH 密钥") : I18n.t("默认 SSH 配置")
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                        color: Theme.ink
                    }
                    Text {
                        objectName: "remoteEnvironmentNetwork_" + modelData.name
                        Layout.fillWidth: true
                        visible: modelData.state === "connected" && !!modelData.networkStatus
                        text: I18n.t(modelData.networkStatus ? modelData.networkStatus.message : "")
                        color: Theme.muted
                        wrapMode: Text.Wrap
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                    }
                    Text {
                        id: sshClientLabel
                        objectName: "remoteEnvironmentSshClient_" + modelData.name
                        readonly property string executable: String(modelData.sshClient || "")
                        Layout.fillWidth: true
                        visible: executable.length > 0
                        text: I18n.t("SSH 客户端：") + executable.split(/[\\/]/).pop()
                        color: Theme.muted
                        wrapMode: Text.WrapAnywhere
                        textFormat: Text.PlainText
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                        HoverHandler { id: sshClientHover }
                        ToolTip.visible: sshClientHover.hovered
                        ToolTip.text: sshClientLabel.executable
                    }
                }
                ActionButton {
                    objectName: card.needsPassword ? "" : "remoteEnvironmentLogin_" + modelData.name
                    visible: modelData.authMode === "password" && !card.needsPassword
                    quiet: true
                    glyph: card.compact ? "lock" : ""
                    text: card.compact ? "" : I18n.t("重新登录")
                    hint: I18n.t("重新登录")
                    Accessible.name: hint
                    onClicked: card.loginRequested()
                }
                ActionButton {
                    objectName: "remoteEnvironmentRemove_" + modelData.name
                    quiet: true
                    destructive: true
                    glyph: "trash"
                    text: card.compact ? "" : I18n.t("移除")
                    hint: I18n.t("移除")
                    Accessible.name: hint
                    enabled: !card.testing
                    onClicked: card.confirming = true
                }
            }
            RowLayout {
                Layout.fillWidth: true
                visible: card.confirming
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("移除这台机器的连接配置？远程文件会保留。")
                    wrapMode: Text.Wrap
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                }
                ActionButton {
                    objectName: "remoteEnvironmentCancelRemove_" + modelData.name
                    text: I18n.t("取消")
                    quiet: true
                    onClicked: card.confirming = false
                }
                ActionButton {
                    objectName: "remoteEnvironmentConfirmRemove_" + modelData.name
                    text: I18n.t("确认移除")
                    destructive: true
                    enabled: !card.testing
                    onClicked: backend.removeRemoteEnvironment(modelData.name)
                }
            }
        }
    }
}
