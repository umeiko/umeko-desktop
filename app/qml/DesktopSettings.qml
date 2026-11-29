import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "umekoDesktopSettings"
    spacing: 16
    signal requestHeadersRequested()
    property bool startupSettingsReady: false
    readonly property bool coworkEnabled: backend.desktopSettings.coworkEnabled === true
    readonly property bool remoteWorkspaceEnabled: backend.desktopSettings.remoteWorkspaceEnabled === true
    onRemoteWorkspaceEnabledChanged: if (startupSettingsReady && visible && remoteWorkspaceEnabled) backend.refreshSshConfigHosts()
    Component.onCompleted: {
        startupSettingsReady = true
        if (visible) {
            backend.loginStartup.refresh()
            if (remoteWorkspaceEnabled) backend.refreshSshConfigHosts()
        }
    }
    onVisibleChanged: if (startupSettingsReady && visible) {
        backend.loginStartup.refresh()
        if (remoteWorkspaceEnabled) backend.refreshSshConfigHosts()
    }
    Loader {
        id: coworkWeb
        active: root.coworkEnabled
        sourceComponent: CoworkWebNetworkDialog { network: backend.cowork.webNetwork }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 9
            RowLayout {
                Layout.fillWidth: true; spacing: 12
            Glyph { name: "spark"; Layout.preferredWidth: Theme.icon(20); Layout.preferredHeight: Theme.icon(20); color: Theme.accent }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 5
                RowLayout {
                    spacing: 8
                    Text { text: "Cowork"; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                    ExperimentalBadge {}
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: backend.language === "en" ? "Show Cowork above Settings in the sidebar and organize tasks by role." : "在侧栏设置上方显示 Cowork，按角色管理不同目录下的任务。"
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                }
            }
            Toggle {
                objectName: "desktopCoworkEnabled"
                checked: root.coworkEnabled
                Accessible.name: "Cowork"
                onClicked: {
                    const value = checked
                    checked = Qt.binding(() => root.coworkEnabled)
                    backend.saveDesktopSettings(JSON.stringify({coworkEnabled:value}))
                }
            }
            }
            ActionButton {
                objectName: "openCoworkWebNetwork"
                Layout.alignment: Qt.AlignRight
                visible: root.coworkEnabled
                glyph: "settings"; text: I18n.t("网络设置")
                onClicked: coworkWeb.item.open()
            }
        }
    }
    TeamCollaborationSettings { width: parent.width }
    SectionCard {
        id: subagentLimit
        width: parent.width
        readonly property var savedLimit: backend.desktopSettings.subagentConcurrency

        function resetDraft() {
            const limit = Number(savedLimit)
            limitEnabled.checked = limit >= 1
            limitInput.text = limitEnabled.checked ? String(limit) : "1"
        }
        function confirm() {
            if (limitEnabled.checked && confirmLimit.enabled)
                backend.saveDesktopSettings(JSON.stringify({subagentConcurrency: Number(limitInput.text)}))
        }

        Component.onCompleted: resetDraft()
        onSavedLimitChanged: resetDraft()
        onVisibleChanged: if (visible) resetDraft()

        ColumnLayout {
            width: parent.width; spacing: 8
            CheckBox {
                id: limitEnabled
                objectName: "desktopSubagentLimitEnabled"
                text: I18n.t("限制子智能体并发")
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold
                onToggled: {
                    if (checked) return
                    if (subagentLimit.savedLimit >= 1 && !backend.saveDesktopSettings(JSON.stringify({subagentConcurrency: null})))
                        checked = true
                }
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: I18n.t("默认不限并发。设限后，超出的任务会排队，等有空位再运行。")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            RowLayout {
                visible: limitEnabled.checked
                Layout.fillWidth: true; spacing: 8
                InputField {
                    id: limitInput
                    objectName: "desktopSubagentConcurrency"
                    Layout.fillWidth: true; Layout.maximumWidth: Theme.control(180)
                    placeholderText: I18n.t("至少 1 个")
                    Accessible.name: I18n.t("子智能体并发上限")
                    maximumLength: 16
                    inputMethodHints: Qt.ImhDigitsOnly
                    validator: RegularExpressionValidator { regularExpression: /[1-9][0-9]*/ }
                    onAccepted: subagentLimit.confirm()
                }
                ActionButton {
                    id: confirmLimit
                    objectName: "desktopSubagentConcurrencyConfirm"
                    text: I18n.t("确认"); primary: true
                    enabled: limitInput.acceptableInput && Number.isSafeInteger(Number(limitInput.text))
                    onClicked: subagentLimit.confirm()
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width
            spacing: 12
            Text {
                Layout.fillWidth: true
                text: I18n.t("远程工作区设置")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(14)
                font.weight: Font.DemiBold
                wrapMode: Text.Wrap
            }
            Toggle {
                objectName: "desktopRemoteWorkspaceEnabled"
                checked: root.remoteWorkspaceEnabled
                Accessible.name: I18n.t("远程工作区设置")
                onClicked: {
                    const value = checked
                    checked = Qt.binding(() => root.remoteWorkspaceEnabled)
                    backend.saveDesktopSettings(JSON.stringify({remoteWorkspaceEnabled: value}))
                }
            }
        }
    }
    Loader {
        width: parent.width
        active: root.remoteWorkspaceEnabled
        visible: active
        sourceComponent: remoteEnvironmentSettings
    }
    Button {
        id: customRequestsEntry
        objectName: "openRequestHeaders"
        width: parent.width
        implicitHeight: Math.max(Theme.control(64), customRequestsRow.implicitHeight + 32)
        padding: 20; hoverEnabled: true
        Accessible.name: I18n.t("自定义请求")
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle { radius: 12; color: customRequestsEntry.hovered ? Theme.hover : Theme.surface; border.color: customRequestsEntry.activeFocus ? Theme.accent : Theme.line }
        contentItem: RowLayout {
            id: customRequestsRow; spacing: 12
            Glyph { name: "sliders"; color: Theme.muted; Layout.preferredWidth: Theme.icon(20); Layout.preferredHeight: Theme.icon(20) }
            Text { Layout.fillWidth: true; text: I18n.t("自定义请求"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); elide: Text.ElideRight }
            Glyph { name: "chevron-right"; color: Theme.muted; Layout.preferredWidth: Theme.icon(16); Layout.preferredHeight: Theme.icon(16) }
        }
        onClicked: root.requestHeadersRequested()
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 20
            Text { text: I18n.t("开机启动"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text { text: I18n.t("开机启动 Umeko"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
                HelpButton { help: I18n.t("登录系统后在托盘中启动 Umeko。"); Layout.alignment: Qt.AlignVCenter }
                Toggle {
                    objectName: "desktopLoginUmeko"
                    enabled: backend.loginStartup.state.available
                    checked: backend.loginStartup.state.umeko
                    Accessible.name: I18n.t("开机启动 Umeko")
                    onClicked: { const value = checked; checked = Qt.binding(function() { return backend.loginStartup.state.umeko }); backend.loginStartup.setEnabled(value, backend.loginStartup.state.proxy) }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text { text: I18n.t("开机启动 API 代理"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
                HelpButton { help: I18n.t("登录系统后在后台启动 API 代理，无需打开 Umeko 窗口。"); Layout.alignment: Qt.AlignVCenter }
                Toggle {
                    objectName: "desktopLoginProxy"
                    enabled: backend.loginStartup.state.available
                    checked: backend.loginStartup.state.proxy
                    Accessible.name: I18n.t("开机启动 API 代理")
                    onClicked: { const value = checked; checked = Qt.binding(function() { return backend.loginStartup.state.proxy }); backend.loginStartup.setEnabled(backend.loginStartup.state.umeko, value) }
                }
            }
            Text {
                objectName: "desktopLoginStartupReason"
                Layout.fillWidth: true
                visible: !backend.loginStartup.state.available && text.length > 0
                text: I18n.t(backend.loginStartup.state.reason)
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            Text { text: I18n.t("聊天区域左右展开提示"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
            HelpButton { help: I18n.t("鼠标移到聊天区域两侧时显示展开或收起提示。关闭后保留当前布局。"); Layout.alignment: Qt.AlignVCenter }
            Toggle {
                objectName: "desktopChatWidthHints"
                checked: backend.desktopSettings.chatWidthHints
                Accessible.name: I18n.t("聊天区域左右展开提示")
                onClicked: { const value = checked; checked = Qt.binding(function() { return backend.desktopSettings.chatWidthHints }); backend.saveDesktopSettings(JSON.stringify({chatWidthHints:value})) }
            }
        }
    }
    SectionCard {
        width: parent.width
        visible: Qt.platform.os === "windows"
        RowLayout {
            width: parent.width
            spacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("Windows 图形兼容模式")
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(13)
                    wrapMode: Text.Wrap
                }
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("用于排查桌宠或锁屏恢复后的窗口卡死。从托盘退出 Umeko 并重新打开后生效。")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    wrapMode: Text.Wrap
                }
            }
            Toggle {
                objectName: "desktopGraphicsCompatibility"
                checked: backend.desktopSettings.disableDxgiVblankThread === true
                Accessible.name: I18n.t("Windows 图形兼容模式")
                onClicked: {
                    const value = checked
                    checked = Qt.binding(function() { return backend.desktopSettings.disableDxgiVblankThread === true })
                    backend.saveDesktopSettings(JSON.stringify({disableDxgiVblankThread: value}))
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 20
            Text { text: I18n.t("提交与预览"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text { text: I18n.t("提交后自动打开预览"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
                HelpButton { help: I18n.t("模型提交网页或文档后自动打开预览。关闭后，内容仍会显示在聊天中，点击时再打开。"); Layout.alignment: Qt.AlignVCenter }
                Toggle {
                    objectName: "desktopAutoOpenSubmissions"
                    checked: backend.desktopSettings.autoOpenSubmissions
                    Accessible.name: I18n.t("提交后自动打开预览")
                    onClicked: { const value = checked; checked = Qt.binding(function() { return backend.desktopSettings.autoOpenSubmissions }); backend.saveDesktopSettings(JSON.stringify({autoOpenSubmissions:value})) }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 10
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Text { text: I18n.t("网页打开方式"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); Layout.fillWidth: true }
                    HelpButton { help: I18n.t("网页链接和本地 HTML 均遵循此设置。系统默认浏览器可绕过内置 WebView 的兼容性问题。"); Layout.alignment: Qt.AlignVCenter }
                }
                ComboBox {
                    id: browserChoice
                    objectName: "desktopWebDisplay"
                    Layout.fillWidth: true
                    model: [I18n.t("内置网页预览"), I18n.t("系统默认浏览器")]
                    function syncSelection() { currentIndex = backend.desktopSettings.webDisplay === "external" ? 1 : 0 }
                    onModelChanged: Qt.callLater(syncSelection)
                    Component.onCompleted: syncSelection()
                    Connections { target: backend; function onDesktopSettingsChanged() { browserChoice.syncSelection() } }
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    palette.text: Theme.ink; palette.buttonText: Theme.ink; palette.base: Theme.surface
                    palette.window: Theme.surface; palette.highlight: Theme.accentBg; palette.highlightedText: Theme.ink
                    implicitHeight: Theme.control(38)
                    Accessible.name: I18n.t("网页打开方式")
                    onActivated: index => { backend.saveDesktopSettings(JSON.stringify({webDisplay:index === 1 ? "external" : "embedded"})); syncSelection() }
                    background: Rectangle { radius: 8; color: Theme.surface; border.color: browserChoice.activeFocus ? Theme.accent : Theme.line }
                    contentItem: Text { text: browserChoice.displayText; font: browserChoice.font; color: Theme.ink; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight; leftPadding: 12; rightPadding: 30 }
                    indicator: Glyph { name: "chevron-down"; width: Theme.icon(14); height: width; x: parent.width-width-12; y: (parent.height-height)/2; color: Theme.muted }
                }
            }
        }
    }
    Loader {
        active: Qt.platform.os === "windows"
        visible: active
        width: parent.width
        sourceComponent: WindowsShellSettings {}
    }
    SectionCard {
        id: feishuSection
        objectName: "feishuSettingsSection"
        width: parent.width
        readonly property var settings: backend.feishuSettings
        readonly property string feishuState: settings.state || "off"
        readonly property bool configured: settings.configured === true
        readonly property bool connecting: feishuState === "connecting"
        readonly property string statusText: feishuState === "connecting" ? I18n.t("正在连接…")
            : feishuState === "connected" || feishuState === "ready" ? (settings.notifyFinished === true ? I18n.t("已连接，任务结束后自动通知") : I18n.t("已连接，仅按需发送"))
            : feishuState === "error" ? I18n.t(settings.message || "连接失败")
            : I18n.t("未连接")
        function submit() {
            const payload = {}
            const webhook = webhookInput.text.trim()
            const secret = secretInput.text.trim()
            if (webhook) payload.webhook = webhook
            if (secret) payload.secret = secret
            if (backend.connectFeishu(JSON.stringify(payload))) {
                webhookInput.clear()
                secretInput.clear()
            }
        }
        Timer {
            id: feishuAutoConnect
            interval: 600
            repeat: false
            onTriggered: if (webhookInput.text.trim() && !feishuSection.connecting) feishuSection.submit()
        }
        ColumnLayout {
            width: parent.width; spacing: 10
            RowLayout {
                Layout.fillWidth: true; spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 5
                    RowLayout {
                        spacing: 8
                        Text { text: I18n.t("飞书群通知"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                        HelpButton { help: I18n.t("把任务完成或失败的消息发送到飞书群。使用群自定义机器人的 Webhook，只能向群里发消息，不能读取群消息。") }
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        text: I18n.t("粘贴 Webhook 后会自动连接；也可以按回车或点击连接。Umeko 会发送一条测试消息确认通路。")
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    }
                }
                RowLayout {
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 6
                    Text {
                        text: I18n.t("任务结束后推送")
                        color: feishuSection.configured ? Theme.ink : Theme.muted
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    }
                    HelpButton { help: I18n.t("关闭后仍保留连接，只是不再推送任务结果。") }
                    Toggle {
                        objectName: "feishuNotifyFinishedToggle"
                        checked: feishuSection.settings.notifyFinished === true
                        enabled: feishuSection.configured
                        Accessible.name: I18n.t("任务结束后推送到飞书")
                        onClicked: {
                            const value = checked
                            checked = Qt.binding(function() { return feishuSection.settings.notifyFinished === true })
                            backend.setFeishuNotifyFinished(value)
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                InputField {
                    id: webhookInput
                    objectName: "feishuWebhookInput"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: feishuSection.configured
                        ? I18n.t("已保存，留空保持不变") + (feishuSection.settings.hint ? "（" + feishuSection.settings.hint + "）" : "")
                        : I18n.t("https://open.feishu.cn/open-apis/bot/v2/hook/…")
                    Accessible.name: I18n.t("飞书群机器人 Webhook 地址")
                    onAccepted: feishuSection.submit()
                    onTextEdited: {
                        const value = text.trim()
                        if (/^https:\/\/open\.(feishu\.cn|larksuite\.com)\/open-apis\/bot\/v2\/hook\/[A-Za-z0-9_-]{16,128}\/?$/.test(value))
                            feishuAutoConnect.restart()
                    }
                }
                ActionButton {
                    objectName: "feishuConnectButton"
                    text: feishuSection.connecting ? I18n.t("连接中…") : I18n.t("连接")
                    primary: true
                    enabled: !feishuSection.connecting
                    onClicked: feishuSection.submit()
                }
            }
            InputField {
                id: secretInput
                objectName: "feishuSecretInput"
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: I18n.t("签名校验密钥（机器人开启签名校验时填写）")
                Accessible.name: I18n.t("飞书签名校验密钥")
                onAccepted: feishuSection.submit()
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text {
                    objectName: "feishuStatusText"
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: feishuSection.statusText
                    color: feishuSection.feishuState === "error" ? Theme.danger : Theme.muted
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                }
                ActionButton {
                    objectName: "feishuDisconnectButton"
                    visible: feishuSection.configured
                    text: I18n.t("断开")
                    quiet: true
                    onClicked: backend.disconnectFeishu()
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width
            spacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 5
                Text { text: I18n.t("命令行与 ACP"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: backend.packagedCliAvailable
                          ? I18n.t("将打包版 CLI 加入当前用户的 PATH，之后可从任意目录运行。")
                          : I18n.t("请使用包含 CLI 启动器的桌面安装包。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                }
            }
            ActionButton {
                objectName: "configureUmekoCliPath"
                text: I18n.t("配置 CLI 到 PATH")
                enabled: backend.packagedCliAvailable
                onClicked: backend.configureCliPath()
            }
        }
    }
    Component {
        id: remoteEnvironmentSettings
        SectionCard {
        objectName: "remoteWorkspaceEnvironmentSettings"
        ColumnLayout {
            id: remoteSettingsSection
            width: parent.width
            spacing: 12
            property bool addingRemote: false
            property string addReqId: ""
            property string remoteActionMessage: ""
            property string testingName: ""
            property string testReqId: ""

            Connections {
                target: backend
                ignoreUnknownSignals: true
                function onRemoteAddHostFinished(reqId, result) {
                    if (reqId !== remoteSettingsSection.addReqId) return
                    remoteSettingsSection.addingRemote = false
                    remoteSettingsSection.addReqId = ""
                    if (result.ok) {
                        remoteHostInput.currentIndex = 0
                        remoteHostInput.editText = ""
                        remoteSettingsSection.remoteActionMessage = ""
                    } else {
                        remoteSettingsSection.remoteActionMessage = result.error || I18n.t("无法添加远程机器")
                    }
                }
                function onRemoteTestFinished(reqId, result) {
                    if (reqId !== remoteSettingsSection.testReqId) return
                    remoteSettingsSection.testingName = ""
                    remoteSettingsSection.testReqId = ""
                    if (result.ok) {
                        remoteSettingsSection.remoteActionMessage = ""
                    } else {
                        remoteSettingsSection.remoteActionMessage = result.error || I18n.t("连接失败")
                    }
                }
            }

            Text {
                text: I18n.t("远程环境")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(14)
                font.weight: Font.DemiBold
            }
            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("服务器无法访问外网时使用本机网络")
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(13)
                    wrapMode: Text.Wrap
                }
                Toggle {
                    objectName: "remoteNetworkSharingToggle"
                    checked: backend.remoteNetworkEnabled !== false
                    Accessible.name: I18n.t("服务器无法访问外网时使用本机网络")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(function() { return backend.remoteNetworkEnabled !== false })
                        backend.setRemoteNetworkEnabled(value)
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ComboBox {
                    id: remoteHostInput
                    objectName: "remoteEnvironmentHostInput"
                    Layout.fillWidth: true
                    implicitHeight: Theme.control(36)
                    editable: true
                    model: [""].concat((backend && backend.sshConfigHosts ? backend.sshConfigHosts : []).map(item => item.alias))
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(13)
                    palette.text: Theme.ink; palette.buttonText: Theme.ink; palette.base: Theme.surface
                    palette.window: Theme.surface; palette.highlight: Theme.accentBg; palette.highlightedText: Theme.ink
                    Accessible.name: I18n.t("OpenSSH 主机别名")
                    delegate: ItemDelegate {
                        required property string modelData
                        required property int index
                        width: remoteHostInput.width
                        text: modelData || I18n.t("OpenSSH 主机别名")
                        highlighted: remoteHostInput.highlightedIndex === index
                    }
                    background: Rectangle { radius: 8; color: Theme.surface; border.color: remoteHostInput.activeFocus ? Theme.accent : Theme.line }
                    contentItem: TextField {
                        text: remoteHostInput.editable ? remoteHostInput.editText : remoteHostInput.displayText
                        placeholderText: I18n.t("OpenSSH 主机别名")
                        placeholderTextColor: Theme.muted
                        font: remoteHostInput.font
                        color: Theme.ink
                        verticalAlignment: Text.AlignVCenter
                        leftPadding: 10; rightPadding: 28
                        selectByMouse: true
                        background: Item {}
                        onTextEdited: remoteHostInput.editText = text
                    }
                    indicator: Glyph { name: "chevron-down"; width: Theme.icon(13); height: width; x: parent.width - width - 10; y: (parent.height - height) / 2; color: Theme.muted }
                }
                ComboBox {
                    id: remotePlatformInput
                    objectName: "remoteEnvironmentPlatformInput"
                    Layout.preferredWidth: Math.max(112, Math.ceil(platformMetrics.advanceWidth(remotePlatformInput.displayText)) + 44)
                    implicitHeight: Theme.control(36)
                    leftPadding: 0; rightPadding: 0
                    model: [I18n.t("自动检测"), "Linux", "Windows"]
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(13)
                    FontMetrics { id: platformMetrics; font: remotePlatformInput.font }
                    palette.text: Theme.ink; palette.buttonText: Theme.ink; palette.base: Theme.surface
                    palette.window: Theme.surface; palette.highlight: Theme.accentBg; palette.highlightedText: Theme.ink
                    background: Rectangle { radius: 8; color: Theme.surface; border.color: remotePlatformInput.activeFocus ? Theme.accent : Theme.line }
                    contentItem: Text { text: remotePlatformInput.displayText; font: remotePlatformInput.font; color: Theme.ink; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight; leftPadding: 10; rightPadding: 26 }
                    indicator: Glyph { name: "chevron-down"; width: Theme.icon(13); height: width; x: parent.width - width - 8; y: (parent.height - height) / 2; color: Theme.muted }
                }
                Button {
                    objectName: "remoteEnvironmentAddButton"
                    implicitHeight: Theme.control(36)
                    leftPadding: 14; rightPadding: 14
                    enabled: !remoteSettingsSection.addingRemote && remoteHostInput.editText.trim().length > 0
                    hoverEnabled: true
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    background: Rectangle { radius: 8; color: parent.enabled ? Theme.button : Theme.hover; opacity: parent.enabled ? 1.0 : 0.5 }
                    contentItem: Text {
                        text: remoteSettingsSection.addingRemote ? I18n.t("添加中…") : I18n.t("添加")
                        color: parent.enabled ? Theme.buttonText : Theme.muted
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    }
                    onClicked: {
                        const host = remoteHostInput.editText.trim()
                        if (!host) return
                        const platform = remotePlatformInput.currentIndex === 1 ? "linux" : remotePlatformInput.currentIndex === 2 ? "windows" : ""
                        remoteSettingsSection.addingRemote = true
                        remoteSettingsSection.remoteActionMessage = ""
                        remoteSettingsSection.addReqId = backend.addRemoteEnvironment("", host, platform)
                    }
                }
            }
            Text {
                objectName: "remoteEnvironmentActionError"
                Layout.fillWidth: true
                visible: remoteSettingsSection.remoteActionMessage.length > 0
                text: remoteSettingsSection.remoteActionMessage
                textFormat: Text.PlainText
                wrapMode: Text.WrapAnywhere
                color: Theme.danger
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
            }
            Text {
                Layout.fillWidth: true
                text: I18n.t("让 Agent 用 OpenSSH 主机别名添加远程环境，或测试现有连接。")
                color: Theme.muted
                wrapMode: Text.Wrap
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(13)
            }
            Repeater {
                model: backend.remoteEnvironments
                RowLayout {
                    id: environmentRow
                    required property var modelData
                    property double clock: Date.now()
                    readonly property bool prolongedOutage: modelData.state === "reconnecting"
                        && !!modelData.outageNoticeAt && clock >= modelData.outageNoticeAt
                    Layout.fillWidth: true
                    spacing: 12
                    Timer {
                        interval: 1000
                        repeat: true
                        running: environmentRow.modelData.state === "reconnecting"
                            && !!environmentRow.modelData.outageNoticeAt && !environmentRow.prolongedOutage
                        onTriggered: environmentRow.clock = Date.now()
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Text {
                            Layout.fillWidth: true
                            text: modelData.name
                            wrapMode: Text.Wrap
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(13)
                        }
                        Text {
                            Layout.fillWidth: true
                            text: modelData.host + " · " + modelData.platform
                            wrapMode: Text.Wrap
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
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
                            visible: environmentRow.prolongedOutage
                            text: I18n.t("服务器暂时无法访问，Umeko 会在后台继续重试。")
                            color: Theme.muted
                            wrapMode: Text.Wrap
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                        Text {
                            objectName: "remoteEnvironmentError_" + modelData.name
                            Layout.fillWidth: true
                            visible: modelData.state === "error" && text.length > 0
                            text: modelData.message || modelData.sshError || ""
                            color: Theme.muted
                            wrapMode: Text.WrapAnywhere
                            textFormat: Text.PlainText
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                    }
                    BusyIndicator {
                        visible: running
                        running: modelData.state === "connecting" || modelData.state === "reconnecting" || remoteSettingsSection.testingName === modelData.name
                        Layout.preferredWidth: Theme.icon(20)
                        Layout.preferredHeight: Theme.icon(20)
                    }
                    Text {
                        objectName: "remoteEnvironmentState_" + modelData.name
                        property string connectionState: modelData.state
                        text: I18n.t(({connected: "已连接", connecting: "连接中", reconnecting: "正在重新连接",
                                       disconnected: "未连接", error: "连接失败"})[modelData.state] || "未连接")
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(13)
                    }
                    Button {
                        objectName: "remoteEnvironmentTest_" + modelData.name
                        implicitHeight: Theme.control(30)
                        leftPadding: 10; rightPadding: 10
                        enabled: remoteSettingsSection.testingName !== modelData.name
                        hoverEnabled: true
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: Rectangle { radius: 6; color: parent.hovered ? Theme.hover : Theme.bg; border.color: Theme.line }
                        contentItem: Text {
                            text: I18n.t("测试")
                            color: Theme.ink
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                        }
                        onClicked: {
                            remoteSettingsSection.testingName = modelData.name
                            remoteSettingsSection.remoteActionMessage = ""
                            remoteSettingsSection.testReqId = backend.testRemoteEnvironment(modelData.name)
                        }
                    }
                    Button {
                        objectName: "remoteEnvironmentRemove_" + modelData.name
                        implicitHeight: Theme.control(30)
                        leftPadding: 10; rightPadding: 10
                        hoverEnabled: true
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: Rectangle { radius: 6; color: parent.hovered ? Theme.hover : "transparent"; border.color: Theme.line }
                        contentItem: Text {
                            text: I18n.t("移除")
                            color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                        }
                        onClicked: backend.removeRemoteEnvironment(modelData.name)
                    }
                }
            }
        }
        }
    }
}
