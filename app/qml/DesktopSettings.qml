import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtQuick.Window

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
    onExternalPiEnabledChanged: if (startupSettingsReady && visible && externalPiEnabled) backend.refreshExternalPi()
    Component.onCompleted: {
        startupSettingsReady = true
        if (visible) {
            if (root.showGeneral) backend.loginStartup.refresh()
            if (root.showEnvironment && externalPiEnabled) backend.refreshExternalPi()
        }
    }
    onVisibleChanged: if (startupSettingsReady && visible) {
        if (root.showGeneral) backend.loginStartup.refresh()
        if (root.showEnvironment && externalPiEnabled) backend.refreshExternalPi()
    }
    component GroupHeading: Text {
        property bool first: false
        width: parent.width
        topPadding: first ? 0 : 18
        bottomPadding: 3
        color: Theme.settingsInk
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsBodySize()
        font.weight: Font.DemiBold
        wrapMode: Text.Wrap
    }
    Loader {
        width: parent.width; active: root.showGeneral; visible: active
        sourceComponent: Column {
            width: parent ? parent.width : 0; spacing: Theme.space(4)
    GroupHeading { text: I18n.t("常用与聊天交互"); first: true }
    SectionCard {
        objectName: "runningInputSettings"
        width: parent.width
        GridLayout {
            id: runningInput
            width: parent.width
            columns: width > Theme.control(530) ? 2 : 1
            columnSpacing: 16
            rowSpacing: 6
            readonly property string mode: backend.desktopSettings.runningInputDelivery || "afterTask"
            SettingsLabel {
                id: deliveryLabel
                text: I18n.t("任务运行中发送消息")
                helpName: "runningInputDescription"
                help: (runningInput.mode === "afterTools"
                    ? I18n.t("任务继续运行。消息在当前这轮工具调用全部完成后、下一次请求模型前送达；模型正在输出文字时，等这段文字结束后送达。侧边聊天按「整个任务完成后发送」处理。")
                    : runningInput.mode === "sendNow"
                    ? I18n.t("停止正在进行的输出，马上发送这条消息。")
                    : I18n.t("消息排队，等整个任务完成后再发送。"))
                    + "\n" + I18n.t("Ctrl+S 始终立即发送。切换立即保存并生效。")
            }
            SettingsPicker {
                id: delivery
                objectName: "runningInputDeliveryPicker"
                Layout.fillWidth: runningInput.columns === 1
                Layout.preferredWidth: Theme.control(270)
                Accessible.name: deliveryLabel.text
                Accessible.description: deliveryLabel.help
                model: [
                    { id: "afterTools", label: I18n.t("本轮工具调用后插入") },
                    { id: "sendNow", label: I18n.t("立即发送并中断输出") },
                    { id: "afterTask", label: I18n.t("任务完成后发送") }
                ]
                textRole: "label"
                valueRole: "id"
                currentIndex: model.findIndex(option => option.id === runningInput.mode)
                onActivated: index => {
                    backend.saveDesktopSettings(JSON.stringify({runningInputDelivery: model[index].id}))
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            SettingsLabel {
                text: I18n.t("推荐后续提问")
                help: I18n.t("输入框为空时，使用当前模型和近期聊天文本生成推荐提问。按 Tab 补全，按回车发送。")
            }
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
            SettingsLabel {
                text: I18n.t("自动生成会话标题")
                help: I18n.t("新会话发送有效消息后，使用当前模型自动总结简洁标题。独立于推荐后续提问，可在侧栏右键或双击顶部标题随时重命名。")
            }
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
            SettingsLabel {
                id: collapseLabel
                text: I18n.t("自动折叠项目会话")
                help: I18n.t("开启后，侧栏每个项目默认显示 5 条会话，点「查看全部」可浏览其余会话。关闭后，展开项目即可看到全部会话。")
            }
            Toggle {
                objectName: "desktopAutoCollapseProjectSessions"
                checked: backend.desktopSettings.autoCollapseProjectSessions !== false
                Accessible.name: collapseLabel.text
                onClicked: {
                    const value = checked
                    checked = Qt.binding(function() { return backend.desktopSettings.autoCollapseProjectSessions !== false })
                    backend.saveDesktopSettings(JSON.stringify({autoCollapseProjectSessions: value}))
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            Text { text: I18n.t("显示语音输入按钮"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); wrapMode: Text.Wrap; Layout.fillWidth: true }
            SettingsAction {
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
        objectName: "generalSound"
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 12
            GridLayout {
                id: completionSound
                columns: width >= Theme.control(540) ? 3 : 2
                Layout.fillWidth: true; columnSpacing: 12; rowSpacing: 8
                Text {
                    text: I18n.t("任务完成提示音")
                    color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize()
                    wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                RowLayout {
                    Layout.row: completionSound.columns === 3 ? 0 : 1
                    Layout.column: completionSound.columns === 3 ? 1 : 0
                    Layout.columnSpan: completionSound.columns === 3 ? 1 : 2
                    Layout.fillWidth: completionSound.columns !== 3
                    Layout.preferredWidth: Theme.control(270)
                    spacing: 8
                    SettingsPicker {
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
                        font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize()
                            Accessible.name: I18n.t("任务完成提示音")
                        onActivated: {
                            backend.saveDesktopSettings(JSON.stringify({taskCompletionSound: currentValue}))
                            syncSelection()
                        }
                    }
                    SettingsAction {
                        objectName: "desktopTaskCompletionSoundPreview"
                        text: I18n.t("试听")
                        enabled: !backend.taskCompletionSoundState.selecting
                                 && (backend.desktopSettings.taskCompletionSound !== "custom" || !!backend.taskCompletionSoundState.name)
                        onClicked: backend.previewTaskCompletionSound()
                    }
                }
                Toggle {
                    Layout.row: 0
                    Layout.column: completionSound.columns - 1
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
                Layout.fillWidth: true
                visible: backend.desktopSettings.taskCompletionSound === "custom"
                Text {
                    objectName: "desktopTaskCompletionSoundFilename"
                    Layout.fillWidth: true
                    text: backend.taskCompletionSoundState.selecting ? I18n.t("正在导入提示音…")
                          : backend.taskCompletionSoundState.name || I18n.t("MP3 或 WAV，最长 10 秒。")
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    color: Theme.settingsMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
                SettingsAction {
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
                color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.settingsLine; opacity: 0.65 }
            GridLayout {
                Layout.fillWidth: true
                columns: width > Theme.control(530) ? 2 : 1
                columnSpacing: 16; rowSpacing: 6
                SettingsLabel {
                    text: I18n.t("提示音与小助手音量")
                    helpName: "desktopSoundVolumeHelp"
                    help: I18n.t("同时调节任务完成提示音与桌面小助手的音频音量。")
                }
                RowLayout {
                    Layout.fillWidth: parent.columns === 1
                    Layout.preferredWidth: Theme.control(270)
                    spacing: 12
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
                            color: Theme.settingsLine
                            Rectangle {
                                x: soundVolumeSlider.mirrored ? parent.width - width : 0
                                width: parent.width * soundVolumeSlider.position
                                height: parent.height; radius: parent.radius
                                color: Theme.settingsMark
                            }
                        }
                        handle: Rectangle {
                            x: soundVolumeSlider.visualPosition * Math.max(0, soundVolumeSlider.availableWidth - width)
                            y: (soundVolumeSlider.height - height) / 2
                            width: Theme.control(16); height: width; radius: width / 2
                            color: soundVolumeSlider.pressed ? Theme.settingsMark : Theme.settingsSurface
                            border.color: Theme.settingsMark
                            border.width: (soundVolumeSlider.visualFocus || soundVolumeSlider.hovered || soundVolumeSlider.pressed) ? 2 : 1.5
                        }
                    }
                    Text {
                        Layout.preferredWidth: Theme.control(42)
                        horizontalAlignment: Text.AlignRight
                        objectName: "desktopSoundVolumeLabel"
                        text: Math.round(soundVolumeSlider.value) + "%"
                        color: Theme.settingsMark; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize()
                    }
                }
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            SettingsLabel {
                text: I18n.t("聊天区域左右展开提示")
                help: I18n.t("鼠标移到聊天区域两侧时显示展开或收起提示。关闭后保留当前布局。")
            }
            Toggle {
                objectName: "desktopChatWidthHints"
                checked: backend.desktopSettings.chatWidthHints
                Accessible.name: I18n.t("聊天区域左右展开提示")
                onClicked: { const value = checked; checked = Qt.binding(function() { return backend.desktopSettings.chatWidthHints }); backend.saveDesktopSettings(JSON.stringify({chatWidthHints:value})) }
            }
        }
    }
    GroupHeading { objectName: "generalStartup"; text: I18n.t("启动与系统") }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 8
            SettingsLabel {
                text: I18n.t("重新打开后自动续接中断的任务")
                help: I18n.t("因应用关闭、崩溃或更新重启而中断的任务，重新打开 Umeko 后会自动打开原会话并续接执行；等待工具确认的任务仅打开原会话，不会自动批准。")
            }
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
            width: parent.width; spacing: Theme.space(12)
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                SettingsLabel {
                    text: I18n.t("开机启动 Umeko")
                    help: I18n.t("登录系统后在托盘中启动 Umeko。")
                }
                Toggle {
                    objectName: "desktopLoginUmeko"
                    enabled: backend.loginStartup.state.available
                    checked: backend.loginStartup.state.umeko
                    Accessible.name: I18n.t("开机启动 Umeko")
                    onClicked: { const value = checked; checked = Qt.binding(function() { return backend.loginStartup.state.umeko }); backend.loginStartup.setEnabled(value, backend.loginStartup.state.proxy) }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsLine }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                SettingsLabel {
                    text: I18n.t("开机启动 API 代理")
                    help: I18n.t("登录系统后在后台启动 API 代理，无需打开 Umeko 窗口。")
                }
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
                color: Theme.settingsMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(); wrapMode: Text.Wrap
            }
        }
    }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width; spacing: 12
            ColumnLayout {
                Layout.fillWidth: true; spacing: 3
                Text { text: I18n.t("界面语言"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: backend.language === "zh" ? "简体中文" : "English"; color: Theme.settingsMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize() }
            }
            SettingsAction {
                objectName: "desktopOpenLanguageSettings"
                text: I18n.t("前往外观设置")
                quiet: true
                onClicked: if (root.Window.window && root.Window.window.settings) root.Window.window.settings(5)
            }
        }
    }
    GroupHeading { objectName: "generalPreview"; text: I18n.t("预览与浏览器") }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: Theme.space(12)
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                SettingsLabel {
                    text: I18n.t("提交后自动打开预览")
                    help: I18n.t("模型提交网页或文档后自动打开预览。关闭后，内容仍会显示在聊天中，点击时再打开。")
                }
                Toggle {
                    objectName: "desktopAutoOpenSubmissions"
                    checked: backend.desktopSettings.autoOpenSubmissions
                    Accessible.name: I18n.t("提交后自动打开预览")
                    onClicked: { const value = checked; checked = Qt.binding(function() { return backend.desktopSettings.autoOpenSubmissions }); backend.saveDesktopSettings(JSON.stringify({autoOpenSubmissions:value})) }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsLine }
            GridLayout {
                Layout.fillWidth: true
                columns: width > Theme.control(550) ? 2 : 1
                columnSpacing: 16; rowSpacing: 6
                SettingsLabel {
                    text: I18n.t("网页打开方式")
                    help: I18n.t("网页链接和本地 HTML 均遵循此设置。系统默认浏览器可绕过内置 WebView 的兼容性问题。")
                }
                SettingsPicker {
                    id: browserChoice
                    objectName: "desktopWebDisplay"
                    Layout.fillWidth: parent.columns === 1
                    Layout.preferredWidth: Theme.control(270)
                    Layout.minimumWidth: 120
                    model: [I18n.t("内置网页预览"), I18n.t("系统默认浏览器")]
                    function syncSelection() { currentIndex = backend.desktopSettings.webDisplay === "external" ? 1 : 0 }
                    onModelChanged: Qt.callLater(syncSelection)
                    Component.onCompleted: syncSelection()
                    Connections { target: backend; function onDesktopSettingsChanged() { browserChoice.syncSelection() } }
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize()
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
            width: parent ? parent.width : 0; spacing: Theme.space(4)
    GroupHeading { text: I18n.t("本地能力与环境"); visible: root.section === "all" }
    SectionCard {
        width: parent.width
        contentItem: RowLayout {
            spacing: 12
            SettingsLabel {
                text: I18n.t("本地能力管理")
                help: I18n.t("安装和校验 Cowork、语音、生图及远程工作区使用的本地引擎与权重。")
            }
            SettingsAction {
                objectName: "openLocalCapabilities"
                text: I18n.t("管理")
                onClicked: root.Window.window.openLocalCapabilities("")
            }
        }
    }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: Theme.space(12)
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                SettingsLabel {
                    text: backend.language === "en" ? "Enable workbenches" : "启用工作台"
                    help: backend.language === "en" ? "Show Workbenches in the sidebar and start chats with dedicated tools, skills and Widgets." : "在侧栏显示工作台，用专属工具、技能和 Widget 开始会话。"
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
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsLine }
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                SettingsLabel {
                    text: "Cowork"
                    help: backend.language === "en" ? "Show Cowork above Settings in the sidebar and organize tasks by role." : "在侧栏设置上方显示 Cowork，按角色管理不同目录下的任务。"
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
        objectName: "environmentPi"
        width: parent.width
        Component.onCompleted: backend.refreshExternalPi()
        ColumnLayout {
            width: parent.width; spacing: 10
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Text { text: I18n.t("外部 Pi 运行时"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize() }
                    HelpButton {
                        help: I18n.t("允许新建与 Umeko 原生共存的外部 Pi 会话，复用本机已安装的 pi（及 ~/.pi 中的 /login 认证与模型），并尽量桥接 Umeko 工具、预览、会话间通信与子智能体。")
                              + "\n" + I18n.t("可执行文件路径（留空自动检测 PATH 中的 pi，也可填写 omp 等兼容 RPC 路径）")
                              + (root.externalPiStatus.healthy ? "" :
                              "\n" + I18n.t("未检测到本机外部 Pi（可运行 npm i -g @earendil-works/pi-coding-agent 安装，或在下方指定路径）"))
                    }
                    ExperimentalBadge { font.pixelSize: Theme.settingsMetaSize(visible) }
                    Rectangle {
                        visible: !root.externalPiStatus.checking
                        implicitHeight: Theme.control(20)
                        implicitWidth: healthLabel.implicitWidth + 12
                        radius: 6
                        color: !!root.externalPiStatus.healthy ? "#10b9811f" : Theme.settingsBg
                        border.color: !!root.externalPiStatus.healthy ? "#10b98166" : Theme.settingsLine
                        Text {
                            id: healthLabel
                            anchors.centerIn: parent
                            text: !!root.externalPiStatus.healthy ? I18n.t("健康正常") : I18n.t("未就绪")
                            color: !!root.externalPiStatus.healthy ? "#059669" : Theme.settingsMuted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                        }
                    }
                    Item { Layout.fillWidth: true }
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
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.settingsLine }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Text {
                        objectName: "externalPiDetectionStatus"
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        color: root.externalPiStatus.healthy ? Theme.settingsInk : Theme.settingsMuted
                        font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                        text: root.externalPiStatus.checking
                            ? I18n.t("正在检测本机外部 Pi…")
                            : root.externalPiStatus.healthy
                                ? I18n.t("已检测到：%1").replace("%1", (root.externalPiStatus.version ? "v" + root.externalPiStatus.version + " · " : "") + root.externalPiStatus.path)
                                : I18n.t("未检测到外部 Pi")
                    }
                    SettingsAction {
                        objectName: "externalPiRefreshButton"
                        text: I18n.t("检测")
                        enabled: !root.externalPiStatus.checking
                        onClicked: backend.refreshExternalPi()
                    }
                    SettingsAction {
                        objectName: "externalPiLoginButton"
                        text: I18n.t("终端登录 /login")
                        enabled: !!root.externalPiStatus.healthy
                        onClicked: backend.openExternalPiLogin()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    SettingsField {
                        id: externalPiPathField
                        objectName: "desktopExternalPiPath"
                        Layout.fillWidth: true
                        text: backend.desktopSettings.externalPiPath || ""
                        placeholderText: I18n.t("可执行文件路径（留空自动检测）")
                        onAccepted: backend.saveDesktopSettings(JSON.stringify({externalPiPath: text.trim()}))
                    }
                    SettingsAction {
                        objectName: "desktopExternalPiPathSave"
                        text: I18n.t("保存")
                        onClicked: backend.saveDesktopSettings(JSON.stringify({externalPiPath: externalPiPathField.text.trim()}))
                    }
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    visible: !!root.externalPiStatus.error && !root.externalPiStatus.healthy
                    text: root.externalPiStatus.error || ""
                    color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
            }
        }
    }
    SectionCard {
        objectName: "environmentNetwork"
        width: parent.width
        visible: !!root.webNetwork
        RowLayout {
            width: parent.width; spacing: 12
            Text {
                Layout.fillWidth: true; text: I18n.t("联网工具")
                color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.Medium
            }
            SettingsAction {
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
        ColumnLayout {
            width: parent.width
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                SettingsLabel {
                    text: I18n.t("远程工作区设置")
                    helpName: "remoteEngineStartupHint"
                    help: root.remoteWorkspaceEnabled ? I18n.t("启动后在后台下载远程引擎到本机。仅在连接时部署到服务器。") : ""
                }
                SettingsAction {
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
            RowLayout {
                Layout.fillWidth: true
                visible: root.remoteWorkspaceEnabled
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("服务器无法访问外网时使用本机网络")
                    color: Theme.settingsInk
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize()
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
        }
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
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                SettingsLabel {
                    text: I18n.t("限制子智能体并发")
                    help: I18n.t("默认不限并发。设限后，超出的任务会排队，等有空位再运行。")
                }
                Toggle {
                    id: limitEnabled
                    objectName: "desktopSubagentLimitEnabled"
                    Accessible.name: I18n.t("限制子智能体并发")
                    onToggled: {
                        if (checked) return
                        if (subagentLimit.savedLimit >= 1 && !backend.saveDesktopSettings(JSON.stringify({subagentConcurrency: null})))
                            checked = true
                    }
                }
            }
            RowLayout {
                visible: limitEnabled.checked
                Layout.alignment: Qt.AlignRight; spacing: 8
                SettingsField {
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
                SettingsAction {
                    id: confirmLimit
                    objectName: "desktopSubagentConcurrencyConfirm"
                    text: I18n.t("确认"); primary: true
                    enabled: limitInput.acceptableInput && Number.isSafeInteger(Number(limitInput.text))
                    onClicked: subagentLimit.confirm()
                }
            }
        }
    }
    GroupHeading { objectName: "environmentCli"; text: I18n.t("命令行与外部集成") }
    SectionCard {
        width: parent.width
        RowLayout {
            width: parent.width
            spacing: 12
            SettingsLabel {
                text: I18n.t("命令行与 ACP")
                help: backend.packagedCliAvailable
                    ? I18n.t("将打包版 CLI 加入当前用户的 PATH，之后可从任意目录运行。")
                    : I18n.t("请使用包含 CLI 启动器的桌面安装包。")
            }
            SettingsAction {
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
            width: parent ? parent.width : 0; spacing: Theme.space(4)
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
            SettingsLabel {
                text: I18n.t("后台任务日志保留时间")
                help: I18n.t("从任务结束时开始计时。")
            }
            SettingsPicker {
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
        implicitHeight: Math.max(Theme.control(56), customRequestsRow.implicitHeight + 20)
        horizontalPadding: 0; verticalPadding: 10; hoverEnabled: true
        Accessible.name: I18n.t("自定义请求")
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            color: customRequestsEntry.hovered ? Theme.settingsSelected : "transparent"
            radius: 6
            border.color: customRequestsEntry.visualFocus ? Theme.settingsMark : "transparent"
        }
        contentItem: RowLayout {
            id: customRequestsRow; spacing: 12
            Text { Layout.fillWidth: true; text: I18n.t("自定义请求"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); elide: Text.ElideRight }
            Glyph { name: "chevron-right"; color: Theme.settingsMuted; Layout.preferredWidth: Theme.icon(16); Layout.preferredHeight: Theme.icon(16) }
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
}
