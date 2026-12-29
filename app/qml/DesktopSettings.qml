import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtQuick.Window
import "remoteConnectionStatus.js" as RemoteStatus

Column {
    id: root
    objectName: "umekoDesktopSettings"
    property string section: "all" // "general" | "environment" | "advanced" | "all"
    readonly property bool showGeneral: section === "all" || section === "general"
    readonly property bool showEnvironment: section === "all" || section === "environment"
    readonly property bool showAdvanced: section === "all" || section === "advanced"
    readonly property string quickWakeState: typeof quickWake === "undefined" ? "" : quickWake.state
    spacing: 16
    signal requestHeadersRequested()
    property bool startupSettingsReady: false
    readonly property bool coworkEnabled: backend.desktopSettings.coworkEnabled === true
    readonly property bool externalPiEnabled: backend.desktopSettings.externalPiEnabled === true
    readonly property var externalPiStatus: backend.externalPiStatus || ({})
    readonly property var webNetwork: backend.cowork ? backend.cowork.webNetwork : null
    readonly property bool remoteWorkspaceEnabled: backend.desktopSettings.remoteWorkspaceEnabled === true
    onRemoteWorkspaceEnabledChanged: if (startupSettingsReady && visible && remoteWorkspaceEnabled) backend.refreshSshConfigHosts()
    onExternalPiEnabledChanged: if (startupSettingsReady && visible && externalPiEnabled) backend.refreshExternalPi()
    Component.onCompleted: {
        startupSettingsReady = true
        if (visible) {
            if (root.showGeneral) backend.loginStartup.refresh()
            if (root.showEnvironment && remoteWorkspaceEnabled) backend.refreshSshConfigHosts()
            if (root.showEnvironment && externalPiEnabled) backend.refreshExternalPi()
        }
    }
    onVisibleChanged: if (startupSettingsReady && visible) {
        if (root.showGeneral) backend.loginStartup.refresh()
        if (root.showEnvironment && remoteWorkspaceEnabled) backend.refreshSshConfigHosts()
        if (root.showEnvironment && externalPiEnabled) backend.refreshExternalPi()
    }
    component GroupHeading: Text {
        property bool first: false
        width: parent.width
        topPadding: first ? 2 : 12
        bottomPadding: -4
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        font.weight: Font.DemiBold
        wrapMode: Text.Wrap
    }
    Loader {
        width: parent.width; active: root.showGeneral; visible: active
        sourceComponent: Column {
            width: parent ? parent.width : 0; spacing: 16
    GroupHeading { text: I18n.t("常用与聊天交互"); first: true }
    SectionCard {
        objectName: "runningInputSettings"
        width: parent.width
        ColumnLayout {
            id: runningInput
            width: parent.width; spacing: 6
            readonly property string mode: backend.desktopSettings.runningInputDelivery || "afterTask"
            Text { text: I18n.t("任务运行中发送消息"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
            Repeater {
                model: [{mode:"afterTools",label:I18n.t("当前这轮工具调用结束后插入")},
                        {mode:"sendNow",label:I18n.t("立即发送，停止当前输出")},
                        {mode:"afterTask",label:I18n.t("整个任务完成后发送")}]
                RadioButton {
                    required property var modelData
                    objectName: "runningInput_" + modelData.mode
                    text: modelData.label
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, true)
                    checked: runningInput.mode === modelData.mode
                    Accessible.role: Accessible.RadioButton
                    Accessible.checked: checked
                    onClicked: {
                        checked = Qt.binding(function() { return runningInput.mode === modelData.mode })
                        backend.saveDesktopSettings(JSON.stringify({runningInputDelivery:modelData.mode}))
                    }
                }
            }
            Text {
                objectName: "runningInputDescription"
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: (runningInput.mode === "afterTools"
                    ? I18n.t("任务继续运行。消息在当前这轮工具调用全部完成后、下一次请求模型前送达；模型正在输出文字时，等这段文字结束后送达。侧边聊天按「整个任务完成后发送」处理。")
                    : runningInput.mode === "sendNow"
                    ? I18n.t("停止正在进行的输出，马上发送这条消息。")
                    : I18n.t("消息排队，等整个任务完成后再发送。"))
                    + " " + I18n.t("Ctrl+S 始终立即发送。切换立即保存并生效。")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            Text { text: I18n.t("推荐后续提问"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
            HelpButton { help: I18n.t("输入框为空时，使用当前模型和近期聊天文本生成推荐提问。按 Tab 补全，按回车发送。"); Layout.alignment: Qt.AlignVCenter }
            Toggle {
                objectName: "desktopComposerSuggestions"
                checked: backend.desktopSettings.composerSuggestions !== false
                Accessible.name: I18n.t("推荐后续提问")
                onClicked: { const value = checked; checked = Qt.binding(function() { return backend.desktopSettings.composerSuggestions !== false }); backend.saveDesktopSettings(JSON.stringify({composerSuggestions:value})) }
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            Text { text: I18n.t("自动生成会话标题"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
            HelpButton { help: I18n.t("新会话发送有效消息后，使用当前模型自动总结简洁标题。独立于推荐后续提问，可在侧栏右键或双击顶部标题随时重命名。"); Layout.alignment: Qt.AlignVCenter }
            Toggle {
                objectName: "desktopAutoTitleEnabled"
                checked: backend.desktopSettings.autoTitleEnabled !== false
                Accessible.name: I18n.t("自动生成会话标题")
                onClicked: { const value = checked; checked = Qt.binding(function() { return backend.desktopSettings.autoTitleEnabled !== false }); backend.saveDesktopSettings(JSON.stringify({autoTitleEnabled:value})) }
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            Text { text: I18n.t("显示语音输入按钮"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
            ActionButton {
                text: I18n.t("配置语音转写")
                quiet: true
                onClicked: if (root.Window.window && root.Window.window.openVoiceInputSettings) root.Window.window.openVoiceInputSettings()
            }
            Toggle {
                objectName: "desktopShowVoiceInputButton"
                checked: backend.desktopSettings.showVoiceInputButton !== false
                Accessible.name: I18n.t("显示语音输入按钮")
                onClicked: {
                    const value = checked
                    checked = Qt.binding(function() { return backend.desktopSettings.showVoiceInputButton !== false })
                    backend.saveDesktopSettings(JSON.stringify({showVoiceInputButton:value}))
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 12
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text {
                    text: I18n.t("任务完成提示音")
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                Toggle {
                    objectName: "desktopTaskCompletionSoundToggle"
                    checked: backend.desktopSettings.taskCompletionSoundEnabled === true
                    Accessible.name: I18n.t("任务完成提示音")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(function() { return backend.desktopSettings.taskCompletionSoundEnabled === true })
                        backend.saveDesktopSettings(JSON.stringify({taskCompletionSoundEnabled: value}))
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Picker {
                    id: completionSoundChoice
                    objectName: "desktopTaskCompletionSoundChoice"
                    Layout.fillWidth: true
                    model: [
                        {id: "beep", label: I18n.t("滴滴")},
                        {id: "chime", label: I18n.t("叮咚")},
                        {id: "bell", label: I18n.t("叮～")},
                        {id: "smile", label: I18n.t("笑容")},
                        {id: "custom", label: I18n.t("自定义")}
                    ]
                    textRole: "label"
                    valueRole: "id"
                    enabled: !backend.taskCompletionSoundState.selecting
                    function syncSelection() { currentIndex = indexOfValue(backend.desktopSettings.taskCompletionSound) }
                    onModelChanged: Qt.callLater(syncSelection)
                    Component.onCompleted: syncSelection()
                    Connections { target: backend; function onDesktopSettingsChanged() { completionSoundChoice.syncSelection() } }
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    implicitHeight: Theme.control(38)
                    Accessible.name: I18n.t("任务完成提示音")
                    onActivated: {
                        backend.saveDesktopSettings(JSON.stringify({taskCompletionSound: currentValue}))
                        syncSelection()
                    }
                }
                ActionButton {
                    objectName: "desktopTaskCompletionSoundPreview"
                    text: I18n.t("试听")
                    enabled: !backend.taskCompletionSoundState.selecting
                             && (backend.desktopSettings.taskCompletionSound !== "custom" || !!backend.taskCompletionSoundState.name)
                    onClicked: backend.previewTaskCompletionSound()
                }
            }
            RowLayout {
                Layout.fillWidth: true
                visible: backend.desktopSettings.taskCompletionSound === "custom"
                Text {
                    objectName: "desktopTaskCompletionSoundFilename"
                    Layout.fillWidth: true
                    text: backend.taskCompletionSoundState.selecting ? I18n.t("正在导入提示音…")
                          : backend.taskCompletionSoundState.name || I18n.t("MP3 或 WAV，最长 10 秒。")
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                }
                ActionButton {
                    objectName: "desktopTaskCompletionSoundFileButton"
                    text: I18n.t(backend.taskCompletionSoundState.name ? "更换音频…" : "选择音频…")
                    enabled: !backend.taskCompletionSoundState.selecting
                    onClicked: completionSoundPicker.open()
                }
                FileDialog {
                    id: completionSoundPicker
                    objectName: "desktopTaskCompletionSoundPicker"
                    title: I18n.t("选择任务完成提示音")
                    nameFilters: ["MP3 / WAV (*.mp3 *.wav *.MP3 *.WAV)"]
                    onAccepted: backend.selectTaskCompletionSound(selectedFile)
                }
            }
            Text {
                Layout.fillWidth: true
                visible: !!text
                text: I18n.t(backend.taskCompletionSoundState.error)
                wrapMode: Text.Wrap
                color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line; opacity: 0.65 }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 6
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Text {
                        text: I18n.t("提示音与小助手音量")
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                        wrapMode: Text.Wrap; Layout.fillWidth: true
                    }
                    Text {
                        objectName: "desktopSoundVolumeLabel"
                        text: Math.round(soundVolumeSlider.value) + "%"
                        color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 10
                    Glyph {
                        name: Math.round(soundVolumeSlider.value) === 0 ? "audio-muted" : "audio-volume"
                        width: Theme.icon(16); height: width; color: Theme.muted
                    }
                    Slider {
                        id: soundVolumeSlider
                        objectName: "desktopSoundVolumeSlider"
                        Layout.fillWidth: true
                        padding: 0
                        implicitHeight: Theme.control(24)
                        from: 0; to: 100; stepSize: 1
                        value: backend.desktopSettings.soundVolume !== undefined ? backend.desktopSettings.soundVolume : 70
                        function saveVolume() {
                            const vol = Math.round(value)
                            if (vol !== backend.desktopSettings.soundVolume)
                                backend.saveDesktopSettings(JSON.stringify({soundVolume: vol}))
                        }
                        onPressedChanged: if (!pressed) saveVolume()
                        onMoved: if (!pressed) saveVolume()
                        Accessible.name: I18n.t("提示音与小助手音量")
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: Rectangle {
                            x: soundVolumeSlider.handle.width / 2
                            y: (soundVolumeSlider.height - height) / 2
                            width: Math.max(0, soundVolumeSlider.availableWidth - soundVolumeSlider.handle.width)
                            height: Theme.control(4); radius: height / 2
                            color: Theme.line
                            Rectangle {
                                x: soundVolumeSlider.mirrored ? parent.width - width : 0
                                width: parent.width * soundVolumeSlider.position
                                height: parent.height; radius: parent.radius
                                color: Theme.accent
                            }
                        }
                        handle: Rectangle {
                            x: soundVolumeSlider.visualPosition * Math.max(0, soundVolumeSlider.availableWidth - width)
                            y: (soundVolumeSlider.height - height) / 2
                            width: Theme.control(16); height: width; radius: width / 2
                            color: soundVolumeSlider.pressed ? Theme.accent : Theme.surface
                            border.color: Theme.accent
                            border.width: (soundVolumeSlider.visualFocus || soundVolumeSlider.hovered || soundVolumeSlider.pressed) ? 2 : 1.5
                        }
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("同时调节任务完成提示音与桌面小助手的音频音量。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                    wrapMode: Text.Wrap
                }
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
    GroupHeading { text: I18n.t("启动与系统") }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            Text { text: I18n.t("重新打开后自动续接中断的任务"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
            HelpButton { help: I18n.t("因应用关闭、崩溃或更新重启而中断的任务，重新打开 Umeko 后会自动打开原会话并续接执行；等待工具确认的任务仅打开原会话，不会自动批准。"); Layout.alignment: Qt.AlignVCenter }
            Toggle {
                objectName: "desktopAutoResumeInterruptedTasks"
                checked: backend.desktopSettings.autoResumeInterruptedTasks !== false
                Accessible.name: I18n.t("重新打开后自动续接中断的任务")
                onClicked: {
                    const value = checked
                    checked = Qt.binding(function() { return backend.desktopSettings.autoResumeInterruptedTasks !== false })
                    backend.saveDesktopSettings(JSON.stringify({autoResumeInterruptedTasks: value}))
                }
            }
        }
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
            width: parent.width; spacing: 12
            ColumnLayout {
                Layout.fillWidth: true; spacing: 3
                Text { text: I18n.t("界面语言"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: backend.language === "zh" ? "简体中文" : "English"; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
            }
            ActionButton {
                objectName: "desktopOpenLanguageSettings"
                text: I18n.t("前往外观设置")
                quiet: true
                onClicked: if (root.Window.window && root.Window.window.settings) root.Window.window.settings(5)
            }
        }
    }
    GroupHeading { text: I18n.t("预览与浏览器") }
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
                Picker {
                    id: browserChoice
                    objectName: "desktopWebDisplay"
                    Layout.fillWidth: true
                    model: [I18n.t("内置网页预览"), I18n.t("系统默认浏览器")]
                    function syncSelection() { currentIndex = backend.desktopSettings.webDisplay === "external" ? 1 : 0 }
                    onModelChanged: Qt.callLater(syncSelection)
                    Component.onCompleted: syncSelection()
                    Connections { target: backend; function onDesktopSettingsChanged() { browserChoice.syncSelection() } }
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    implicitHeight: Theme.control(38)
                    Accessible.name: I18n.t("网页打开方式")
                    onActivated: index => { backend.saveDesktopSettings(JSON.stringify({webDisplay:index === 1 ? "external" : "embedded"})); syncSelection() }
                }
            }
        }
    }
    GroupHeading { text: I18n.t("数据与存储") }
    Loader {
        objectName: "dataDirectorySettings"
        active: root.showGeneral && backend.dataLocation !== undefined
        visible: active
        width: parent.width
        sourceComponent: DataDirectorySettings {}
    }
        }
    }
    Loader {
        width: parent.width; active: root.showEnvironment; visible: active
        sourceComponent: Column {
            width: parent ? parent.width : 0; spacing: 16
    GroupHeading { text: I18n.t("本地能力与环境"); first: root.section === "environment" }
    SectionCard {
        width: parent.width
        contentItem: RowLayout {
            spacing: 12
            SettingsIcon { name: "settings-local" }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 5
                Text {
                    text: I18n.t("本地能力管理")
                    color: Theme.ink; font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(14); font.weight: Font.DemiBold
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: I18n.t("安装和校验 Cowork、语音、生图及远程工作区使用的本地引擎与权重。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                }
            }
            ActionButton {
                objectName: "openLocalCapabilities"
                text: I18n.t("管理")
                onClicked: root.Window.window.openLocalCapabilities("")
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 9
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                SettingsIcon { name: "cowork-workspace" }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 5
                    Text {
                        text: backend.language === "en" ? "Enable workbenches" : "启用工作台"
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        text: backend.language === "en" ? "Show Workbenches in the sidebar and start chats with dedicated tools, skills and Widgets." : "在侧栏显示工作台，用专属工具、技能和 Widget 开始会话。"
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    }
                }
                Toggle {
                    objectName: "desktopWorkbenchEnabled"
                    checked: backend.desktopSettings.workbenchEnabled === true
                    Accessible.name: backend.language === "en" ? "Enable workbenches" : "启用工作台"
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => backend.desktopSettings.workbenchEnabled === true)
                        backend.saveDesktopSettings(JSON.stringify({workbenchEnabled:value}))
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 12
            SettingsIcon { name: "cowork-mode" }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 5
                Text { text: "Cowork"; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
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
        }
    }
    SectionCard {
        width: parent.width
        Component.onCompleted: backend.refreshExternalPi()
        ColumnLayout {
            width: parent.width; spacing: 10
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                Image {
                    Layout.preferredWidth: Theme.icon(24)
                    Layout.preferredHeight: Theme.icon(24)
                    source: "../icons/pi.svg"
                    sourceSize.width: 48
                    sourceSize.height: 48
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 5
                    RowLayout {
                        spacing: 8
                        Text { text: I18n.t("外部 Pi 运行时"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold }
                        ExperimentalBadge {}
                        Rectangle {
                            visible: !root.externalPiStatus.checking
                            implicitHeight: Theme.control(20)
                            implicitWidth: healthLabel.implicitWidth + 12
                            radius: 6
                            color: !!root.externalPiStatus.healthy ? "#10b9811f" : Theme.bg
                            border.color: !!root.externalPiStatus.healthy ? "#10b98166" : Theme.line
                            Text {
                                id: healthLabel
                                anchors.centerIn: parent
                                text: !!root.externalPiStatus.healthy ? I18n.t("健康正常") : I18n.t("未就绪")
                                color: !!root.externalPiStatus.healthy ? "#059669" : Theme.muted
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                            }
                        }
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        text: I18n.t("允许新建与 Umeko 原生共存的外部 Pi 会话，复用本机已安装的 pi（及 ~/.pi 中的 /login 认证与模型），并尽量桥接 Umeko 工具、预览、会话间通信与子智能体。")
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    }
                }
                Toggle {
                    objectName: "desktopExternalPiEnabled"
                    enabled: !!root.externalPiStatus.healthy || root.externalPiEnabled
                    checked: root.externalPiEnabled && !!root.externalPiStatus.healthy
                    Accessible.name: I18n.t("外部 Pi 运行时")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.externalPiEnabled && !!root.externalPiStatus.healthy)
                        if (value && !root.externalPiStatus.healthy) {
                            backend.toast.emit(I18n.t("请先完成外部 Pi 配置并确认健康检测通过后再启用"))
                            return
                        }
                        backend.saveDesktopSettings(JSON.stringify({externalPiEnabled: value}))
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 8
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Text {
                        objectName: "externalPiDetectionStatus"
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        color: root.externalPiStatus.healthy ? Theme.ink : Theme.muted
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                        text: root.externalPiStatus.checking
                            ? I18n.t("正在检测本机外部 Pi…")
                            : root.externalPiStatus.healthy
                                ? I18n.t("已检测到：%1").replace("%1", (root.externalPiStatus.version ? "v" + root.externalPiStatus.version + " · " : "") + root.externalPiStatus.path)
                                : I18n.t("未检测到本机外部 Pi（可运行 npm i -g @earendil-works/pi-coding-agent 安装，或在下方指定路径）")
                    }
                    ActionButton {
                        objectName: "externalPiRefreshButton"
                        text: I18n.t("检测")
                        enabled: !root.externalPiStatus.checking
                        onClicked: backend.refreshExternalPi()
                    }
                    ActionButton {
                        objectName: "externalPiLoginButton"
                        text: I18n.t("终端登录 /login")
                        enabled: !!root.externalPiStatus.healthy
                        onClicked: backend.openExternalPiLogin()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    InputField {
                        id: externalPiPathField
                        objectName: "desktopExternalPiPath"
                        Layout.fillWidth: true
                        text: backend.desktopSettings.externalPiPath || ""
                        placeholderText: I18n.t("可执行文件路径（留空自动检测 PATH 中的 pi，也可填写 omp 等兼容 RPC 路径）")
                        onAccepted: backend.saveDesktopSettings(JSON.stringify({externalPiPath: text.trim()}))
                    }
                    ActionButton {
                        objectName: "desktopExternalPiPathSave"
                        text: I18n.t("保存")
                        onClicked: backend.saveDesktopSettings(JSON.stringify({externalPiPath: externalPiPathField.text.trim()}))
                    }
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    visible: !!root.externalPiStatus.error && !root.externalPiStatus.healthy
                    text: root.externalPiStatus.error || ""
                    color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        visible: !!root.webNetwork
        RowLayout {
            width: parent.width; spacing: 12
            SettingsIcon { name: "settings-network" }
            Text {
                Layout.fillWidth: true; text: I18n.t("联网工具")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold
            }
            ActionButton {
                objectName: "openCoworkWebNetwork"
                glyph: "settings"; text: I18n.t("网络设置")
                onClicked: {
                    if (coworkWeb.item) coworkWeb.item.open()
                    else coworkWeb.active = true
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
                spacing: 4
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("远程工作区设置")
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(14)
                    font.weight: Font.DemiBold
                    wrapMode: Text.Wrap
                }
                Text {
                    objectName: "remoteEngineStartupHint"
                    Layout.fillWidth: true
                    visible: root.remoteWorkspaceEnabled
                    text: I18n.t("启动后在后台下载远程引擎到本机。仅在连接时部署到服务器。")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    wrapMode: Text.Wrap
                }
            }
            ActionButton {
                objectName: "openRemoteEngineCapabilities"
                visible: root.remoteWorkspaceEnabled
                text: I18n.t("管理远程引擎")
                onClicked: root.Window.window.openLocalCapabilities("remote-engine")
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
    GroupHeading { text: I18n.t("命令行与外部集成") }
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
        }
    }
    Loader {
        width: parent.width; active: root.showAdvanced; visible: active
        sourceComponent: Column {
            width: parent ? parent.width : 0; spacing: 16
    GroupHeading { text: I18n.t("系统与请求高级设置"); first: root.section === "advanced" }
    Loader {
        objectName: "windowsShellSettings"
        active: root.showAdvanced && Qt.platform.os === "windows"
        visible: active
        width: parent.width
        sourceComponent: WindowsShellSettings {}
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width
            spacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("后台任务日志保留时间")
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14)
                    font.weight: Font.DemiBold; wrapMode: Text.Wrap
                }
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("从任务结束时开始计时。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    wrapMode: Text.Wrap
                }
            }
            Picker {
                id: retentionChoice
                objectName: "desktopBackgroundJobLogRetention"
                Layout.preferredWidth: Theme.control(120)
                model: [I18n.t("24 小时"), I18n.t("1 小时")]
                Accessible.name: I18n.t("后台任务日志保留时间")
                function syncSelection() {
                    currentIndex = backend.desktopSettings.backgroundJobLogRetentionHours === 1 ? 1 : 0
                }
                onModelChanged: Qt.callLater(syncSelection)
                Component.onCompleted: syncSelection()
                Connections { target: backend; function onDesktopSettingsChanged() { retentionChoice.syncSelection() } }
                onActivated: index => {
                    backend.saveDesktopSettings(JSON.stringify({backgroundJobLogRetentionHours: index === 1 ? 1 : 24}))
                    syncSelection()
                }
            }
        }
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
        }
    }
    Loader {
        id: coworkWeb
        active: false
        sourceComponent: CoworkWebNetworkDialog { network: root.webNetwork }
        onLoaded: item.open()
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
                        remotePortInput.clear()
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
                    Accessible.name: I18n.t("主机别名、IP 或 user@host")
                    delegate: ItemDelegate {
                        id: remoteHostDelegate
                        required property string modelData
                        required property int index
                        width: remoteHostInput.width - 10
                        height: Math.max(Theme.control(32), remoteHostDelegate.font.pixelSize + 14)
                        font: remoteHostInput.font
                        text: modelData || I18n.t("OpenSSH 主机别名")
                        highlighted: remoteHostInput.highlightedIndex === index
                        contentItem: Text {
                            text: remoteHostDelegate.text
                            textFormat: Text.PlainText
                            color: remoteHostDelegate.modelData ? Theme.ink : Theme.muted
                            font: remoteHostDelegate.font
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                        }
                        background: Rectangle { radius: 5; color: remoteHostDelegate.highlighted ? Theme.accentBg : "transparent" }
                    }
                    popup: Popup {
                        y: remoteHostInput.height + 4; width: remoteHostInput.width; padding: 5
                        implicitHeight: Math.min(280, remoteHostList.contentHeight + 10)
                        background: Rectangle { radius: 8; color: Theme.surface; border.color: Theme.line }
                        contentItem: ListView {
                            id: remoteHostList
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds
                            implicitHeight: contentHeight
                            model: remoteHostInput.popup.visible ? remoteHostInput.delegateModel : null
                            currentIndex: remoteHostInput.highlightedIndex
                            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        }
                    }
                    background: Rectangle { radius: 8; color: Theme.surface; border.color: remoteHostInput.activeFocus ? Theme.accent : Theme.line }
                    contentItem: TextField {
                        text: remoteHostInput.editable ? remoteHostInput.editText : remoteHostInput.displayText
                        placeholderText: I18n.t("主机别名、IP 或 user@host")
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
                SshPortField {
                    id: remotePortInput
                    objectName: "remoteEnvironmentPortInput"
                    hostText: remoteHostInput.editText
                    enabled: !remoteSettingsSection.addingRemote
                    onTextEdited: remoteSettingsSection.remoteActionMessage = ""
                    onAccepted: if (remoteAddButton.enabled) remoteAddButton.clicked()
                }
                Picker {
                    id: remotePlatformInput
                    objectName: "remoteEnvironmentPlatformInput"
                    Layout.preferredWidth: Math.max(112, Math.ceil(platformMetrics.advanceWidth(remotePlatformInput.displayText)) + 44)
                    implicitHeight: Theme.control(36)
                    leftPadding: 10; rightPadding: 26
                    model: [I18n.t("自动检测"), "Linux", "Windows"]
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(13)
                    FontMetrics { id: platformMetrics; font: remotePlatformInput.font }
                    indicator: Glyph { name: "chevron-down"; width: Theme.icon(13); height: width; x: parent.width - width - 8; y: (parent.height - height) / 2; color: Theme.muted }
                }
                Button {
                    id: remoteAddButton
                    objectName: "remoteEnvironmentAddButton"
                    implicitHeight: Theme.control(36)
                    leftPadding: 14; rightPadding: 14
                    enabled: !remoteSettingsSection.addingRemote && remotePortInput.endpoint.length > 0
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
                        const host = remotePortInput.endpoint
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
                visible: text.length > 0
                text: remotePortInput.errorText || remoteSettingsSection.remoteActionMessage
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
                                onClicked: root.Window.window.openLocalCapabilities("remote-engine")
                            }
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
