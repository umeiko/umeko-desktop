pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import "../../../app/qml" as Umeko

Rectangle {
    id: root
    objectName: "imBotPage"
    required property var sdk
    readonly property var c: sdk.colors
    property var snapshot: ({})
    property var choices: ({})
    property string channel: "weixin"
    readonly property bool weixin: channel === "weixin"
    readonly property bool custom: channel === "custom"
    readonly property string credentialsUrl: channel === "feishu" ? "https://open.feishu.cn/app"
        : channel === "qqbot" ? "https://q.qq.com/qqbot/openclaw/index.html" : ""
    readonly property var channels: snapshot.channels || ({weixin:snapshot})
    readonly property var info: channels[channel] || ({})
    readonly property string title: channelTitle(channel)
    readonly property string chosen: choices[channel] || ""
    property string request: ""
    property string error: ""
    property bool confirming: false
    readonly property string phase: info.phase || "idle"
    readonly property bool linked: !!info.linked
    readonly property bool connecting: ["scan", "loading", "scanned", "pin", "verifying"].includes(phase)
    readonly property bool online: ["working", "online", "retrying"].includes(phase)
    readonly property bool pairing: phase === "pairing" || phase === "pairExpired"
    readonly property bool running: online || pairing
    readonly property bool credentials: !weixin && !linked && !connecting && phase !== "storage" && phase !== "offline"
    readonly property bool ready: !credentials || (custom ? adapterPath.text.trim() !== "" : !!appId.text.trim() && !!secret.text.trim())
    readonly property var agents: snapshot.agents || []
    readonly property int selected: agents.findIndex(a => a.id === chosen)
    readonly property bool waiting: !info.phase || !!snapshot.refreshing
    readonly property color good: c.dark ? "#50d498" : "#087e55"
    readonly property bool wide: width >= size(580)
    color: wide ? Umeko.Theme.settingsBg : c.surface
    clip: true

    function tr(zh, en) { return sdk.language === "en" ? en : zh }
    function size(px) { return Math.round(px * sdk.scale) }
    function channelTitle(id) {
        if (id === "weixin") return tr("微信", "Weixin")
        if (id === "feishu") return tr("飞书", "Feishu")
        if (id === "qqbot") return "QQ"
        return tr("自定义", "Custom")
    }
    function switchChannel(id) {
        if (id === channel) return
        channel = id
        error = ""
        confirming = false
        pin.clear()
        appId.clear()
        secret.clear()
        adapterPath.clear()
        view.contentY = 0
    }
    function call(method, args) {
        if (request || !sdk.active) return
        error = ""
        request = sdk.call(method, Object.assign({channel:channel}, args || {}))
        if (!request) error = tr("服务暂不可用，请重新打开「消息接入」。", "Reopen IMBot to retry.")
    }
    function apply(data) {
        snapshot = data
        const next = Object.assign({}, choices)
        for (const id of Object.keys(channels)) {
            const state = channels[id]
            if (state.agent && (state.phase !== "paused" || !next[id])) next[id] = state.agent
            if (!snapshot.refreshing && (!state.linked || state.phase === "paused")
                    && !agents.some(a => a.id === next[id]))
                next[id] = agents.length === 1 ? agents[0].id : ""
        }
        choices = next
        if (phase === "idle" || phase === "signedOut") confirming = false
        if (phase !== "pin") pin.clear()
        if (linked) { appId.clear(); secret.clear(); adapterPath.clear() }
    }
    function login() {
        const args = {agent:chosen}
        if (credentials) {
            args.appId = appId.text.trim()
            args.appSecret = secret.text.trim()
            if (custom) args.path = adapterPath.text.trim()
        }
        call(linked ? "resume" : "login", args)
        secret.clear()
    }
    function warning() {
        if (error) return error
        if (phase === "offline") return tr("连接服务已停止，请重试。", "The connection service stopped. Try again.")
        if (phase === "adapterError") return tr("适配器加载失败或文件已更改。请核对代码后重新连接。", "The adapter failed or changed. Review its code before reconnecting.")
        if (phase === "loginError" && !weixin) return tr("连接失败，请检查应用凭据、机器人权限和网络。", "Check your app credentials, bot permissions and network.")
        if (info.issue === "queue") return tr("等待中的消息过多，请稍后重发。", "Too many pending messages. Send again later.")
        if (phase === "storage") return tr("无法读写登录信息，请检查本地目录权限。", "Check access to the local account file.")
        if (phase === "signedOut") return tr("微信登录已失效，请重新扫码。", "Your login expired. Scan again.")
        if (phase === "expired") return tr("二维码已过期，请重新获取。", "The QR code expired. Get a new one.")
        if (phase === "blocked") return tr("验证次数过多，请稍后再试。", "Too many attempts. Try again later.")
        if (phase === "bound") return tr("此微信已绑定，请先在微信中解除原有绑定。", "Remove the previous connection in Weixin first.")
        if (phase === "loginError") return tr("无法连接微信，请检查网络并重试。", "Could not connect to Weixin. Check your network and retry.")
        if (phase === "retrying") return tr("连接中断，正在自动重连。", "Connection lost. Reconnecting…")
        if (phase === "pin" && info.wrong) return tr("数字不匹配，请重新输入。", "The code did not match. Try again.")
        if (snapshot.unavailable) return tr("请在设置的 Widgets 中启用全局智能体。", "Enable Super Agent in Widget settings.")
        if (running && !waiting && selected < 0) return tr("绑定的智能体已删除，请暂停后重新选择。", "Pause and choose another agent.")
        if (phase === "paused") return ""
        if (info.issue === "long") return tr("消息超过 1000 字，请分条发送。", "Split messages longer than 1,000 characters.")
        if (info.issue === "unsupported") return tr("暂不支持这类消息，请私聊发送文字、图片或文件。", "Send text, images or files in a direct message.")
        if (info.issue === "media") return tr("附件接收失败。每条消息最多 8 个附件，合计不超过 32 MiB。", "Could not receive attachments. Send up to 8 files and 32 MiB per message.")
        if (info.issue === "agent") return tr("智能体未能回复，请检查模型与智能体设置。", "No reply. Check the model and agent settings.")
        if (info.issue === "send") return tr("部分内容可能未送达，请检查私聊记录和平台限制。", "Delivery may be incomplete. Check your chat and platform limits.")
        return ""
    }
    Component.onCompleted: call("refresh")
    FileDialog {
        id: dialog
        title: root.tr("选择可信的适配器", "Choose a trusted adapter")
        nameFilters: ["Node.js (*.mjs)"]
        onAccepted: adapterPath.text = selectedFile.toString()
    }
    Connections {
        target: root.sdk
        function onActiveChanged() { if (root.sdk.active) root.call("refresh") }
        function onResponse(id, value) {
            if (root.request !== id) return
            root.request = ""
            if (value.ok) root.apply(value.result)
            else root.error = value.error || root.tr("操作失败，请重试。", "Try again.")
        }
        function onEvent(topic, data) { if (topic === "imbot.state") root.apply(data) }
    }
    component LabelText: Text {
        Layout.fillWidth: true
        color: root.c.ink
        font.family: Umeko.Theme.fontFamily
        font.pixelSize: Umeko.Theme.settingsBodySize()
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
    }
    component Note: LabelText {
        font.pixelSize: Umeko.Theme.settingsMetaSize()
        color: root.c.muted
        lineHeight: 1.25
    }
    Rectangle {
        id: tabs
        anchors { top: parent.top; left: parent.left; right: parent.right; margins: root.wide ? 0 : 14 }
        height: Math.max(40, root.size(32))
        radius: 10
        color: root.wide ? "transparent" : root.c.bg
        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            height: 1
            color: Umeko.Theme.settingsLine
            visible: root.wide
        }
        RowLayout {
            objectName: "imBotTabs"
            anchors.fill: parent
            anchors.margins: root.wide ? 0 : 3
            spacing: root.wide ? root.size(24) : 2
            Repeater {
                model: ["weixin", "feishu", "qqbot", "custom"]
                Button {
                    id: tab
                    required property string modelData
                    objectName: "imBotTab_" + modelData
                    readonly property string phase: (root.channels[modelData] || {}).phase || "idle"
                    readonly property bool selected: modelData === root.channel
                    Layout.fillWidth: !root.wide
                    Layout.preferredWidth: root.wide ? implicitWidth + 8 : 1
                    Layout.fillHeight: true
                    padding: 0
                    hoverEnabled: true
                    text: root.channelTitle(modelData)
                    Accessible.name: text
                    Accessible.role: Accessible.PageTab
                    background: Rectangle {
                        color: root.wide ? "transparent" : tab.selected ? root.c.surface : tab.hovered ? root.c.hover : "transparent"
                        border.color: tab.visualFocus ? Umeko.Theme.settingsMark : !root.wide && tab.selected ? root.c.line : "transparent"
                        radius: 6
                        Rectangle {
                            visible: root.wide && tab.selected
                            anchors.bottom: parent.bottom
                            width: parent.width
                            height: 2
                            color: Umeko.Theme.settingsMark
                        }
                    }
                    contentItem: Text {
                        text: tab.text
                        font.family: Umeko.Theme.fontFamily
                        font.pixelSize: Umeko.Theme.settingsBodySize()
                        font.weight: tab.selected ? Font.DemiBold : Font.Medium
                        color: root.wide ? (tab.selected || tab.hovered ? Umeko.Theme.settingsInk : Umeko.Theme.settingsMuted) : tab.selected ? root.c.accent : root.c.muted
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        fontSizeMode: Text.HorizontalFit
                        minimumPixelSize: 10
                        leftPadding: 5; rightPadding: 5
                        Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            x: Math.min(parent.width - width - 3, (parent.width + parent.paintedWidth) / 2 + 6)
                            width: 5; height: 5; radius: 3
                            visible: ["online", "working", "retrying", "pairing"].includes(tab.phase)
                            color: ["online", "working"].includes(tab.phase) ? root.good : root.c.accent
                        }
                    }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    onClicked: root.switchChannel(modelData)
                }
            }
            Item { visible: root.wide; Layout.fillWidth: true }
        }
    }
    Flickable {
        id: view
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; top: tabs.bottom }
        clip: true
        contentHeight: body.implicitHeight + 38
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: Umeko.HoverScrollBar { reveal: view.moving || hover.hovered }
        HoverHandler { id: hover }
        ColumnLayout {
            id: body
            x: root.wide ? 0 : 18; y: root.wide ? 24 : 16
            width: view.width - x * 2
            spacing: 16
            RowLayout {
                spacing: 12
                Image {
                    objectName: "imBotChannelLogo"
                    visible: root.weixin || root.channel === "qqbot"
                    source: root.channel === "qqbot" ? "../assets/qq.png" : "../assets/weixin.svg"
                    fillMode: Image.PreserveAspectFit
                    Layout.preferredWidth: Math.min(54, root.size(42))
                    Layout.preferredHeight: Layout.preferredWidth
                    sourceSize.width: 108
                }
                Rectangle {
                    visible: root.custom || root.channel === "feishu"
                    Layout.preferredWidth: Math.min(54, root.size(42))
                    Layout.preferredHeight: Layout.preferredWidth
                    radius: 11
                    color: root.custom ? "#7558ca" : "#3477ea"
                    Umeko.Glyph {
                        anchors.centerIn: parent
                        width: Math.round(parent.width * 0.56); height: width
                        name: root.custom ? "code" : "tool-send"
                        color: "white"
                    }
                }
                ColumnLayout {
                    spacing: 3
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        LabelText { Layout.fillWidth: false; text: root.title; font.weight: Font.DemiBold }
                        Umeko.HelpButton {
                            visible: root.linked
                            help: root.weixin ? root.tr("可给 ClawBot 发文字、图片和文件。关闭侧栏后仍会运行。", "Send ClawBot text, images or files. IMBot stays connected when this panel closes.")
                                : root.tr("只接收配对账号的私聊。关闭侧栏后仍会运行。", "Only direct chats from the paired account are accepted. Closing this panel keeps the bot online.")
                        }
                        Item { Layout.fillWidth: true }
                    }
                    Note { visible: root.linked && !!text; text: root.info.account || "" }
                }
                Rectangle {
                    readonly property color tint: root.online && root.phase !== "retrying" ? root.good : root.connecting ? root.c.accent : root.c.muted
                    color: Qt.alpha(tint, 0.1); radius: height / 2
                    implicitWidth: status.implicitWidth + 20
                    implicitHeight: status.implicitHeight + 10
                    Text {
                        id: status
                        anchors.centerIn: parent
                        font.pixelSize: Umeko.Theme.settingsMetaSize()
                        color: parent.tint
                        text: root.phase === "retrying" ? root.tr("重连中", "Retrying")
                            : root.phase === "paused" ? root.tr("已暂停", "Paused")
                            : root.pairing ? root.tr("待配对", "Pairing")
                            : root.online ? root.tr("已连接", "Online")
                            : root.connecting ? root.tr("连接中", "Linking") : root.tr("未连接", "Offline")
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: root.c.line }
            GridLayout {
                Layout.fillWidth: true
                columns: root.wide ? 2 : 1
                columnSpacing: 12; rowSpacing: 8
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 4
                    Umeko.SettingsLabel {
                        text: root.tr("回复的全局智能体", "Replying Super Agent")
                        font.weight: Font.Medium
                        help: root.tr("私聊与桌面共用该智能体的会话和工作区。", "Direct chats share this agent’s desktop conversation and workspace.")
                    }
                    Note {
                        visible: !root.running && !root.connecting && (root.waiting || !root.agents.length)
                        text: root.waiting ? root.tr("正在获取智能体…", "Loading agents…")
                            : root.tr("请先创建一个全局智能体。", "Create a Super Agent first.")
                    }
                }
                RowLayout {
                    Layout.fillWidth: !root.wide
                    Layout.alignment: Qt.AlignRight
                    spacing: 8
                    Umeko.SettingsPicker {
                        id: picker
                        objectName: "imBotAgents"
                        Layout.fillWidth: !root.wide
                        Layout.preferredWidth: root.size(230)
                        Layout.minimumWidth: 80
                        visible: root.agents.length > 0 || root.running
                        enabled: !root.running && !root.connecting && !root.waiting
                        plainText: true
                        model: root.agents.map(a => a.name)
                        currentIndex: root.selected
                        displayText: root.selected < 0 ? root.tr("选择智能体", "Choose an agent") : root.agents[root.selected].name
                        onActivated: index => {
                            const next = Object.assign({}, root.choices)
                            next[root.channel] = root.agents[index].id
                            root.choices = next
                        }
                    }
                    Umeko.SettingsAction {
                        objectName: "imBotOpenAgents"
                        visible: !root.agents.length && !root.waiting && !root.snapshot.unavailable && !root.running
                        Layout.fillWidth: !root.wide
                        text: root.tr("打开全局智能体", "Open Super Agent")
                        primary: true
                        onClicked: root.sdk.openSuperAgents()
                    }
                    Umeko.SettingsAction {
                        objectName: "imBotRefresh"
                        visible: !root.connecting && !root.running
                        glyph: "refresh"; quiet: true
                        hint: root.tr("刷新列表", "Refresh agents")
                        Accessible.name: hint
                        enabled: !root.waiting
                        onClicked: root.call("refresh")
                    }
                }
            }

            ColumnLayout {
                visible: root.credentials && root.agents.length > 0
                Layout.fillWidth: true
                spacing: 9
                RowLayout {
                    Layout.fillWidth: true
                    Umeko.SettingsLabel {
                        font.weight: Font.Medium
                        text: root.custom ? root.tr("适配器入口", "Adapter entry file") : root.tr("应用凭据", "App credentials")
                        help: root.custom ? "" : root.channel === "feishu" ? root.tr("启用自建应用的机器人能力。连接后，选择长连接订阅 im.message.receive_v1 并发布应用。", "Enable the bot in your custom app. Once connected, subscribe to im.message.receive_v1 over a persistent connection and publish the app.")
                        : root.tr("使用 QQ 开放平台的机器人凭据，确认当前账号可向机器人发起单聊。", "Use your bot’s QQ Open Platform credentials. Check that your account can message the bot.")
                    }
                    Umeko.SettingsAction {
                        objectName: "imBotCredentialsLink"
                        visible: root.credentialsUrl !== ""
                        quiet: true
                        glyph: "external-link"
                        glyphColor: root.c.accent
                        textColor: root.c.accent
                        text: root.tr("获取凭据", "Get credentials")
                        onClicked: {
                            if (!Qt.openUrlExternally(root.credentialsUrl))
                                root.error = root.tr("无法打开浏览器，请手动访问 ", "Could not open the browser. Visit ") + root.credentialsUrl
                        }
                    }
                }
                RowLayout {
                    visible: root.custom
                    Umeko.InputField {
                        id: adapterPath
                        objectName: "imBotPath"
                        Layout.fillWidth: true
                        placeholderText: root.tr("本地 .mjs 绝对路径", "Absolute .mjs path")
                        maximumLength: 4096
                    }
                    Umeko.SettingsAction {
                        glyph: "folder"
                        hint: root.tr("选择文件", "Choose file")
                        Accessible.name: hint
                        onClicked: dialog.open()
                    }
                }
                Umeko.InputField {
                    id: appId
                    objectName: "imBotAppId"
                    Layout.fillWidth: true
                    maximumLength: 256
                    placeholderText: root.custom ? root.tr("App ID（可选）", "App ID (optional)")
                        : root.channel === "feishu" ? "App ID · cli_…" : "AppID"
                }
                Umeko.InputField {
                    id: secret
                    objectName: "imBotSecret"
                    Layout.fillWidth: true
                    maximumLength: 1024
                    echoMode: TextInput.Password
                    placeholderText: root.custom ? root.tr("App Secret（可选）", "App Secret (optional)") : "App Secret"
                }
                Note {
                    visible: root.custom
                    text: root.tr("仅加载可信代码。适配器和依赖以本机权限运行，可访问文件和凭据。", "Load trusted code only. The adapter and its dependencies run with your local permissions and can access files and credentials.")
                }
            }
            ColumnLayout {
                visible: root.connecting
                Layout.fillWidth: true
                spacing: 12
                Rectangle {
                    id: code
                    objectName: "imBotQr"
                    readonly property var rows: root.info.qr || []
                    readonly property int step: Math.max(1, Math.floor(Math.min(body.width, 236) / (rows.length + 8)))
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: step * (rows.length + 8)
                    Layout.preferredHeight: Layout.preferredWidth
                    visible: root.phase === "scan"
                    color: "white"
                    border.color: root.c.line; radius: 10
                    onRowsChanged: matrix.requestPaint()
                    Canvas {
                        id: matrix
                        anchors.fill: parent
                        onWidthChanged: requestPaint()
                        onPaint: {
                            const ctx = getContext("2d"), d = code.step
                            ctx.reset()
                            ctx.fillStyle = "#121923"
                            code.rows.forEach((line, y) => {
                                for (let x = 0; x < line.length; x++)
                                    if (line[x] === "1") ctx.fillRect((x+4)*d, (y+4)*d, d, d)
                            })
                        }
                    }
                }
                Umeko.ActivitySpinner {
                    Layout.alignment: Qt.AlignHCenter
                    visible: ["loading", "scanned", "verifying"].includes(root.phase)
                    color: root.c.accent
                }
                LabelText {
                    horizontalAlignment: Text.AlignHCenter
                    text: root.phase === "pin" ? root.tr("输入手机微信显示的数字", "Enter the code shown in Weixin")
                        : root.phase === "scan" ? root.tr("用本人微信扫一扫", "Scan with your Weixin account")
                        : root.phase === "scanned" ? root.tr("已扫码，请在手机上确认", "Confirm on your phone")
                        : root.phase === "verifying" ? root.tr("正在验证…", "Verifying…") : root.weixin ? root.tr("正在获取二维码…", "Getting QR code…") : root.tr("正在连接机器人…", "Connecting to bot…")
                }
                Umeko.InputField {
                    id: pin
                    visible: root.phase === "pin"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    validator: RegularExpressionValidator { regularExpression: /[0-9]{1,12}/ }
                    inputMethodHints: Qt.ImhDigitsOnly
                    onAccepted: if (acceptableInput) root.call("pin", {code: text})
                }
                Umeko.SettingsAction {
                    visible: pin.visible
                    Layout.fillWidth: true
                    text: root.tr("验证", "Verify"); primary: true
                    enabled: pin.acceptableInput
                    onClicked: root.call("pin", {code: pin.text})
                }
                Umeko.SettingsAction {
                    objectName: "imBotCancel"
                    text: root.tr("取消", "Cancel"); quiet: true
                    Layout.alignment: Qt.AlignHCenter
                    onClicked: root.call("cancel")
                }
            }
            Rectangle {
                visible: root.pairing
                Layout.fillWidth: true
                implicitHeight: pairingBody.implicitHeight + 28
                color: root.c.accentBg
                radius: 10
                ColumnLayout {
                    id: pairingBody
                    x: 14; y: 14; width: parent.width - 28
                    spacing: 8
                    LabelText {
                        font.weight: Font.Medium
                        text: root.phase === "pairExpired" ? root.tr("配对码已过期", "Pairing code expired")
                            : root.tr("将配对码私聊发给机器人", "Send this code in a direct chat with the bot")
                    }
                    RowLayout {
                        visible: !!root.info.code
                        LabelText {
                            objectName: "imBotCode"
                            text: root.info.code || ""
                            font.pixelSize: Umeko.Theme.settingsTitleSize()
                            font.letterSpacing: 2
                            font.weight: Font.DemiBold
                            color: root.c.accent
                            fontSizeMode: Text.HorizontalFit
                            wrapMode: Text.NoWrap
                        }
                        Umeko.SettingsAction {
                            glyph: "copy"; quiet: true
                            hint: root.tr("复制配对码", "Copy code")
                            Accessible.name: hint
                            onClicked: root.sdk.copyText(root.info.code)
                        }
                    }
                    Note {
                        text: root.tr("5 分钟内有效。仅绑定首个发送正确配对码的账号，请勿分享。", "Valid for 5 minutes. Only the first account that sends the correct code is linked. Keep it private.")
                    }
                    Umeko.SettingsAction {
                        objectName: "imBotNewCode"
                        text: root.tr("重新生成", "New code")
                        glyph: "refresh"
                        onClicked: root.call("pair")
                    }
                }
            }
            Rectangle {
                visible: root.linked && !root.pairing && !root.connecting
                Layout.fillWidth: true
                implicitHeight: activity.implicitHeight + 28
                color: root.c.bg
                border.color: root.c.line; radius: 10
                ColumnLayout {
                    id: activity
                    x: 14; y: 14; width: parent.width - 28
                    spacing: 10
                    LabelText {
                        text: root.phase === "working" ? root.tr("智能体正在回复…", "Replying…")
                            : root.phase === "paused" ? root.tr("已暂停收发", "Messages paused")
                            : root.tr("最近活动", "Recent activity")
                    }
                    Repeater {
                        model: ["received", "sent"]
                        RowLayout {
                            required property string modelData
                            Note { text: parent.modelData === "sent" ? root.tr("回复", "Sent") : root.tr("收到", "Received") }
                            Note {
                                horizontalAlignment: Text.AlignRight
                                text: root.info[parent.modelData] ? Qt.formatDateTime(new Date(root.info[parent.modelData]), "MM-dd hh:mm:ss") : "—"
                            }
                        }
                    }
                }
            }
            Note { text: root.warning(); visible: !!text; color: root.c.danger }
            Umeko.SettingsAction {
                objectName: "imBotConnect"
                visible: !root.connecting && !root.confirming && root.phase !== "storage"
                         && (root.agents.length > 0 || root.linked || root.phase === "offline")
                enabled: !root.request && (root.running || root.phase === "offline" || (root.ready && root.selected >= 0 && !root.waiting))
                Layout.fillWidth: true
                primary: !root.running
                text: root.running ? root.tr("暂停收发", "Pause")
                    : root.phase === "offline" ? root.tr("重试", "Retry")
                    : root.linked ? root.tr("恢复收发", "Resume")
                    : root.weixin ? root.tr("扫码连接微信", "Connect Weixin")
                    : root.custom ? root.tr("信任并加载适配器", "Trust and load adapter") : root.tr("连接机器人", "Connect bot")
                onClicked: {
                    if (root.running) root.call("pause")
                    else if (root.phase === "offline") root.call("retry")
                    else root.login()
                }
            }
            Note {
                visible: !root.connecting && !root.pairing && !root.confirming && (root.phase === "paused" || (!root.linked && root.agents.length > 0))
                text: root.phase === "paused" ? root.tr("可更换回复的智能体。恢复后会继续接收等待中的消息。", "You can switch agents. Resuming may deliver pending messages.")
                    : !root.weixin ? root.tr("连接后需私聊配对。消息和附件内容可能发送给所选模型的供应商。", "Pair by direct message after connecting. Messages and attachments may be sent to the model provider.")
                    : root.tr("仅接收扫码账号的私聊。消息和附件内容可能发送给所选模型的供应商。", "Only direct messages from the linked account are accepted. Messages and attachment contents may be sent to the model provider.")
            }
            Note {
                visible: root.confirming
                text: root.tr("断开后将清除本机登录凭证，保留会话历史和附件。", "This removes the local login and keeps chat history and attachments.")
            }
            Umeko.SettingsAction {
                objectName: "imBotDisconnect"
                visible: root.linked || root.phase === "storage"
                Layout.fillWidth: true
                text: root.confirming ? root.tr("确认断开", "Confirm disconnect") : root.tr("断开连接", "Disconnect")
                destructive: true; quiet: !root.confirming
                onClicked: {
                    if (root.confirming) root.call("disconnect")
                    root.confirming = !root.confirming
                }
            }
            Umeko.SettingsAction {
                visible: root.confirming
                Layout.fillWidth: true; quiet: true
                text: root.tr("取消", "Cancel")
                onClicked: root.confirming = false
            }
        }
    }
}
