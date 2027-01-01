import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtMultimedia

ColumnLayout {
    id: root
    objectName: "irodoriSpeechSettings"
    spacing: 12

    readonly property var service: backend.irodoriTts
    readonly property var state: service ? service.state : ({})
    readonly property var discovered: state.discovered || ({})
    readonly property var customVoices: (state.voices || []).filter(v => v.custom)
    readonly property var languageIds: ["zh", "ja", "auto"]
    readonly property var decoderIds: ["fast-24k", "distilled-48k", "dacvae-48k"]
    readonly property var deployModeIds: ["managed", "url"]
    readonly property var backendIds: ["cpu", "cuda"]
    readonly property var stepPresets: [4, 6, 8, 14, 16, 20]
    readonly property var modelRows: service ? service.modelCatalog : []
    readonly property var prosodyTags: service ? service.prosodyTags : []
    property string draftDeployMode: state.deployMode || "managed"
    property int voiceAddModeIndex: 0 // 0=voice_caption, 1=irospk, 2=wav
    property string previewStatus: ""
    property bool loaded: false

    readonly property string savedDeploySignature: JSON.stringify([
        state.deployMode || "managed",
        state.binaryPath || "",
        state.modelDir || "",
        state.configuredServerUrl || "",
        state.backend || "cpu",
        state.lowRam !== false,
        state.idleUnloadSecs !== undefined ? state.idleUnloadSecs : 300
    ])
    readonly property string savedSpeechSignature: JSON.stringify([
        state.language || "zh",
        state.model || "irodori-v5-zh-mf",
        state.steps || 6,
        state.decoder || "fast-24k",
        state.expressivePromptEnabled === true,
        state.expressivePromptExtra || ""
    ])

    function syncDeployFromState(force) {
        if (!state || !state.deployMode) return
        draftDeployMode = state.deployMode || "managed"
        deployModePicker.currentIndex = Math.max(0, deployModeIds.indexOf(draftDeployMode))
        if (force || !binaryField.activeFocus) binaryField.text = state.binaryPath || ""
        if (force || !modelDirField.activeFocus) modelDirField.text = state.modelDir || ""
        if (force || !serverUrlField.activeFocus) serverUrlField.text = state.configuredServerUrl || ""
        backendPicker.currentIndex = Math.max(0, backendIds.indexOf(state.backend || "cpu"))
        if (force || !idleUnloadField.activeFocus) idleUnloadField.text = String(state.idleUnloadSecs !== undefined ? state.idleUnloadSecs : 300)
    }

    function syncSpeechFromState(force) {
        if (!state || !state.deployMode) return
        languagePicker.currentIndex = Math.max(0, languageIds.indexOf(state.language || "zh"))
        const modelIdx = modelRows.findIndex(m => m.id === (state.model || "irodori-v5-zh-mf"))
        modelPicker.currentIndex = Math.max(0, modelIdx)
        const stepsVal = state.steps || 6
        if (force || !stepsField.activeFocus) stepsField.text = String(stepsVal)
        const presetIdx = stepPresets.indexOf(stepsVal)
        stepsPicker.currentIndex = presetIdx >= 0 ? presetIdx : stepPresets.length
        decoderPicker.currentIndex = Math.max(0, decoderIds.indexOf(state.decoder || "fast-24k"))
        if (force || !expressiveExtraField.activeFocus) expressiveExtraField.text = state.expressivePromptExtra || ""
    }

    function syncFromState(force) {
        syncDeployFromState(force)
        syncSpeechFromState(force)
    }

    onSavedDeploySignatureChanged: if (loaded) syncDeployFromState(false)
    onSavedSpeechSignatureChanged: if (loaded) syncSpeechFromState(false)

    function savePatch(patch) {
        if (!service) return false
        return service.saveConfig(JSON.stringify(patch))
    }

    function saveDeploySettings() {
        const idle = parseInt(idleUnloadField.text, 10)
        const patch = {
            deployMode: draftDeployMode,
            backend: backendIds[Math.max(0, backendPicker.currentIndex)],
            lowRam: lowRamSwitch.checked,
            idleUnloadSecs: isNaN(idle) ? 300 : Math.max(0, Math.min(86400, idle))
        }
        if (draftDeployMode === "url") {
            patch.serverUrl = serverUrlField.text.trim()
        } else {
            patch.binaryPath = binaryField.text.trim()
            patch.modelDir = modelDirField.text.trim()
        }
        return savePatch(patch)
    }

    function playPreviewUrl(url) {
        if (!url) return
        if (service && service.testAudioMuted) return
        previewPlayer.stop()
        previewPlayer.source = url
        previewPlayer.play()
    }

    Component.onCompleted: {
        syncFromState(true)
        loaded = true
    }

    Connections {
        target: root.service
        function onVoiceAdded(ok, err) {
            if (ok) {
                newVoiceNameField.text = ""
                newVoiceCaptionField.text = ""
                newVoicePathField.text = ""
            }
        }
        function onTestFinished(result) {
            if (result && result.ok) {
                if (result.url) {
                    root.previewStatus = I18n.t("试听合成成功（%1 ms，%2 ms 音频）")
                        .arg(Math.round(result.latencyMs || 0)).arg(Math.round(result.durationMs || 0))
                    root.playPreviewUrl(result.url)
                } else {
                    root.previewStatus = I18n.t("服务连通正常（%1 · %2 ms）")
                        .arg(result.activeModel || "irodori").arg(Math.round(result.latencyMs || 0))
                }
            } else if (result && result.error) {
                root.previewStatus = result.error
            }
        }
    }

    MediaPlayer {
        id: previewPlayer
        audioOutput: AudioOutput {
            muted: !!(root.service && root.service.testAudioMuted)
            volume: Math.max(0, Math.min(1, ((backend.desktopSettings?.soundVolume ?? 70) / 100.0)))
        }
    }

    FileDialog {
        id: binaryDialog
        title: I18n.t("选择 iro 可执行文件")
        onAccepted: {
            if (root.service) binaryField.text = root.service.urlToLocalPath(String(selectedFile))
        }
    }

    FolderDialog {
        id: modelDirDialog
        title: I18n.t("选择 Irodori-TTS 模型目录")
        onAccepted: {
            if (root.service) modelDirField.text = root.service.urlToLocalPath(String(selectedFolder))
        }
    }

    FileDialog {
        id: voiceFileDialog
        title: root.voiceAddModeIndex === 1 ? I18n.t("选择 .irospk 音色包") : I18n.t("选择参考 WAV 音频")
        nameFilters: root.voiceAddModeIndex === 1 ? ["Irodori Speaker (*.irospk)"] : ["WAV (*.wav)"]
        onAccepted: {
            if (root.service) newVoicePathField.text = root.service.urlToLocalPath(String(selectedFile))
        }
    }

    // 1. Recommended Local Engine Header
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: headerColumn.implicitHeight + 24
        radius: 10
        color: Theme.sidebar
        border.color: root.state.active ? Theme.accent : Theme.line

        ColumnLayout {
            id: headerColumn
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: 12
            spacing: 8

            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text {
                    text: "Irodori-TTS"
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize(visible)
                    font.weight: Font.DemiBold
                }
                Rectangle {
                    objectName: "irodoriExternalBadge"
                    radius: 6
                    color: Theme.accentBg
                    implicitWidth: recLabel.implicitWidth + 14
                    implicitHeight: recLabel.implicitHeight + 6
                    Text {
                        id: recLabel
                        anchors.centerIn: parent
                        text: I18n.t("外部服务")
                        color: Theme.accent
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize(visible)
                        font.weight: Font.DemiBold
                    }
                }
                Item { Layout.fillWidth: true }
                Text {
                    objectName: "irodoriReadyState"
                    text: root.state.active ? I18n.t("已启用")
                        : root.state.ready ? I18n.t("已就绪") : I18n.t("待配置")
                    color: root.state.active || root.state.ready ? Theme.accent : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                }
            }

            Text {
                Layout.fillWidth: true
                text: I18n.t("外部服务需填写正在运行的 iro serve 地址，或手动导入本机 iro 可执行文件与模型目录。一键本地安装请选择 Haidass Irodori-TTS v5。")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize(visible)
            }

            Flow {
                Layout.fillWidth: true
                spacing: 8
                SettingsAction {
                    objectName: "irodoriEnableButton"
                    primary: !root.state.active
                    text: root.state.active ? I18n.t("已启用 Irodori-TTS") : I18n.t("启用 Irodori-TTS")
                    enabled: !root.state.active && !!root.state.ready
                    onClicked: root.service.activate()
                }
                SettingsAction {
                    objectName: "openSpeechLocalCapabilities"
                    text: I18n.t("本地能力管理")
                    quiet: true
                    onClicked: {
                        if (root.Window.window && root.Window.window.openLocalCapabilities)
                            root.Window.window.openLocalCapabilities("speech-irodori-service")
                    }
                }
                SettingsAction {
                    objectName: "openVoiceClone"
                    text: I18n.t("克隆音色")
                    onClicked: cloneLoader.active = true
                }
                SettingsAction {
                    objectName: "irodoriStopServer"
                    visible: !!root.state.running
                    text: I18n.t("停止本地服务")
                    quiet: true
                    onClicked: root.service.stopServer()
                }
            }
        }
    }

    // 2. Dual-Track Deployment & Connection
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 8

        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Text {
                text: I18n.t("部署方式")
                color: Theme.muted
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
            }
            SettingsPicker {
                id: deployModePicker
                objectName: "irodoriDeployModePicker"
                Layout.fillWidth: true
                model: [I18n.t("本机托管（iro serve）"), I18n.t("连接已有服务地址")]
                onActivated: index => {
                    root.draftDeployMode = root.deployModeIds[index] || "managed"
                }
            }
        }

        // Managed local `iro serve` config
        ColumnLayout {
            visible: root.draftDeployMode === "managed"
            Layout.fillWidth: true
            spacing: 8

            RowLayout {
                Layout.fillWidth: true; spacing: 8
                InputField {
                    id: binaryField
                    objectName: "irodoriBinaryPath"
                    Layout.fillWidth: true
                    placeholderText: I18n.t("iro 可执行文件路径（可选，留空自动查找目录或 PATH 中的 iro）")
                    Accessible.name: I18n.t("iro 可执行文件路径")
                }
                SettingsAction {
                    text: I18n.t("浏览…")
                    quiet: true
                    onClicked: binaryDialog.open()
                }
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 8
                InputField {
                    id: modelDirField
                    objectName: "irodoriModelDir"
                    Layout.fillWidth: true
                    placeholderText: I18n.t("本地 Irodori-TTS 模型目录（含权重、DACVAE 编解码器、tokenizer 及可选 Fast-Decoder 24k）")
                    Accessible.name: I18n.t("本地模型目录")
                }
                SettingsAction {
                    text: I18n.t("浏览…")
                    quiet: true
                    onClicked: modelDirDialog.open()
                }
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 10
                Text { text: I18n.t("推理设备"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
                SettingsPicker {
                    id: backendPicker
                    objectName: "irodoriBackendPicker"
                    Layout.preferredWidth: 110
                    model: ["CPU", "CUDA"]
                }
                Switch {
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                    id: lowRamSwitch
                    objectName: "irodoriLowRamSwitch"
                    text: I18n.t("低内存模式")
                    checked: root.state.lowRam !== false
                }
                Text { text: I18n.t("空闲卸载(秒)"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
                InputField {
                    id: idleUnloadField
                    objectName: "irodoriIdleUnloadSecs"
                    Layout.preferredWidth: 74
                    validator: IntValidator { bottom: 0; top: 86400 }
                    Accessible.name: I18n.t("空闲自动卸载秒数")
                }
            }

            Text {
                objectName: "irodoriDiscoverySummary"
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                color: root.discovered.ready ? Theme.accent : Theme.muted
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                text: {
                    const parts = []
                    parts.push((root.discovered.binary ? "✓ " : "○ ") + "iro")
                    parts.push((root.discovered.zhMf ? "✓ " : "○ ") + "ZH-MF")
                    parts.push((root.discovered.zhRf ? "✓ " : "○ ") + "ZH-RF")
                    parts.push((root.discovered.jaMf ? "✓ " : "○ ") + "JA-MF")
                    parts.push((root.discovered.jaRf ? "✓ " : "○ ") + "JA-RF")
                    parts.push((root.discovered.codec ? "✓ " : "○ ") + "DACVAE")
                    parts.push((root.discovered.tokenizer ? "✓ " : "○ ") + I18n.t("分词器"))
                    parts.push((root.discovered.fastDecoder ? "✓ " : "○ ") + "Fast-Decoder 24k")
                    parts.push((root.discovered.distilledDecoder ? "✓ " : "○ ") + "Distilled 48k")
                    const labels = {
                        binary: I18n.t("引擎程序"),
                        codec: I18n.t("音频编解码器"),
                        tokenizer: I18n.t("分词器"),
                        "model.safetensors": I18n.t("模型权重").toLowerCase()
                    }
                    const messages = (root.discovered.diagnostics || []).map(item => {
                        const args = item.args.slice()
                        if (item.missingItems)
                            args[1] = item.missingItems.map(key => labels[key]).join(I18n.language === "zh" ? "、" : ", ")
                        return I18n.t(item.template).replace(/%([12])/g, (_, index) => args[Number(index) - 1])
                    })
                    return I18n.t("本地资产检测：") + parts.join("  ·  ")
                        + (messages.length ? "\n" + messages.join("\n") : "")
                }
            }
        }

        // Direct existing `iro serve` URL config
        RowLayout {
            visible: root.draftDeployMode === "url"
            Layout.fillWidth: true; spacing: 8
            Text { text: I18n.t("服务地址"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
            InputField {
                id: serverUrlField
                objectName: "irodoriServerUrl"
                Layout.fillWidth: true
                placeholderText: "http://127.0.0.1:7865"
                Accessible.name: I18n.t("Irodori 服务地址")
            }
        }

        RowLayout {
            Layout.fillWidth: true; spacing: 8
            SettingsAction {
                objectName: "irodoriSaveDeploy"
                text: I18n.t("保存部署配置")
                onClicked: root.saveDeploySettings()
            }
            SettingsAction {
                objectName: "irodoriCheckConnection"
                text: root.state.testing ? I18n.t("检测中…") : I18n.t("检测连通性")
                quiet: true
                enabled: !root.state.testing
                onClicked: {
                    if (root.saveDeploySettings())
                        root.service.runTestAsync(true, "", "")
                }
            }
            SettingsAction {
                objectName: "irodoriTestSynth"
                text: I18n.t("试听测试")
                quiet: true
                enabled: !root.state.testing
                onClicked: {
                    if (root.saveDeploySettings())
                        root.service.runTestAsync(false, "", "")
                }
            }
            Item { Layout.fillWidth: true }
        }

        Text {
            objectName: "irodoriConnectionStatus"
            visible: text.length > 0
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            color: root.state.error ? Theme.danger : Theme.accent
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
            text: root.state.error || root.previewStatus
        }
    }

    // 3. Language, Model, Inference Steps & Decoder
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }

    GridLayout {
        Layout.fillWidth: true
        columns: 2
        columnSpacing: 12
        rowSpacing: 8

        ColumnLayout {
            Layout.fillWidth: true; spacing: 4
            Text { text: I18n.t("合成语言"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
            SettingsPicker {
                id: languagePicker
                objectName: "irodoriLanguagePicker"
                Layout.fillWidth: true
                model: [I18n.t("中文 (zh)"), I18n.t("日文 (ja)"), I18n.t("自动检测 (auto)")]
                onActivated: index => {
                    const lang = root.languageIds[index] || "zh"
                    const patch = { language: lang }
                    if (lang === "zh" && (root.state.model || "").indexOf("-ja-") >= 0) patch.model = "irodori-v5-zh-mf"
                    else if (lang === "ja" && (root.state.model || "").indexOf("-zh-") >= 0) patch.model = "irodori-v5-ja-mf"
                    root.savePatch(patch)
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true; spacing: 4
            Text { text: I18n.t("Irodori 模型"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
            SettingsPicker {
                id: modelPicker
                objectName: "irodoriModelPicker"
                Layout.fillWidth: true
                plainText: true
                model: root.modelRows.map(m => I18n.language === "zh" ? m.nameZh : m.name)
                onActivated: index => {
                    if (index < 0 || index >= root.modelRows.length) return
                    const chosen = root.modelRows[index]
                    root.savePatch({ model: chosen.id, steps: chosen.defaultSteps })
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true; spacing: 4
            Text { text: I18n.t("推理步数"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
            RowLayout {
                Layout.fillWidth: true; spacing: 6
                SettingsPicker {
                    id: stepsPicker
                    objectName: "irodoriStepsPicker"
                    Layout.fillWidth: true
                    model: [
                        I18n.t("4 步（极速）"),
                        I18n.t("6 步（推荐）"),
                        I18n.t("8 步（高保真）"),
                        I18n.t("14 步（RF 疾速）"),
                        I18n.t("16 步（RF 稳健）"),
                        I18n.t("20 步（RF 金标）"),
                        I18n.t("自定义")
                    ]
                    onActivated: index => {
                        if (index >= 0 && index < root.stepPresets.length) {
                            const val = root.stepPresets[index]
                            stepsField.text = String(val)
                            root.savePatch({ steps: val })
                        }
                    }
                }
                InputField {
                    id: stepsField
                    objectName: "irodoriStepsInput"
                    Layout.preferredWidth: 64
                    validator: IntValidator { bottom: 1; top: 64 }
                    Accessible.name: I18n.t("自定义推理步数")
                    onEditingFinished: {
                        const val = parseInt(text, 10)
                        if (!isNaN(val) && val >= 1 && val <= 64) root.savePatch({ steps: val })
                    }
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true; spacing: 4
            Text { text: I18n.t("声码解码器"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
            SettingsPicker {
                id: decoderPicker
                objectName: "irodoriDecoderPicker"
                Layout.fillWidth: true
                model: [
                    I18n.t("Fast-Decoder 24k（中文推荐）"),
                    I18n.t("Distilled 48k（日文高保真）"),
                    I18n.t("DACVAE 48k（原版）")
                ]
                onActivated: index => {
                    root.savePatch({ decoder: root.decoderIds[index] || "fast-24k" })
                }
            }
        }
    }

    // 4. Optional Expressive Prosody Prompt Mode vs Efficiency-First Direct Mode
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 8

        Switch {
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
            id: expressiveSwitch
            objectName: "irodoriExpressiveToggle"
            text: I18n.t("启用表现力语气提示词模式")
            checked: root.state.expressivePromptEnabled === true
            onClicked: {
                const next = checked
                checked = Qt.binding(() => root.state.expressivePromptEnabled === true)
                root.savePatch({ expressivePromptEnabled: next })
            }
        }

        Text {
            objectName: "irodoriExpressiveHint"
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
            text: root.state.expressivePromptEnabled
                ? I18n.t("已开启：首次调用 voice_gen 时自动注入 Irodori-TTS 情绪标签与 instructions 语气指令规范；可随时关闭恢复极速直出。")
                : I18n.t("默认关闭（效率优先）：直接纯文本快速合成，不向 voice_gen 注入额外提示词，零额外 token 开销。")
        }

        Rectangle {
            objectName: "irodoriProsodyCheatSheet"
            visible: root.state.expressivePromptEnabled === true
            Layout.fillWidth: true
            implicitHeight: cheatCol.implicitHeight + 20
            radius: 8
            color: Theme.sidebar
            border.color: Theme.line

            ColumnLayout {
                id: cheatCol
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 10
                spacing: 6

                Text {
                    text: I18n.t("Irodori-TTS 语气与副语言标签速查")
                    color: Theme.ink
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); font.weight: Font.DemiBold
                }

                Repeater {
                    model: root.prosodyTags
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            text: modelData.tag
                            color: Theme.accent
                            font.family: "Consolas"; font.pixelSize: Theme.settingsMetaSize(visible)
                            Layout.preferredWidth: 165
                        }
                        Text {
                            text: I18n.language === "zh" ? modelData.labelZh : modelData.labelEn
                            color: Theme.ink
                            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                            Layout.preferredWidth: 80
                        }
                        Text {
                            Layout.fillWidth: true
                            text: I18n.language === "zh" ? modelData.exampleZh : modelData.exampleEn
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: I18n.t("附加自定义语气指令（可选，开启表现力模式时追加到提示词末尾）")
                    color: Theme.muted
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    InputField {
                        id: expressiveExtraField
                        objectName: "irodoriExpressiveExtra"
                        Layout.fillWidth: true
                        placeholderText: I18n.t("例如：默认保持播音腔，仅在感叹句末尾轻度强调")
                        Accessible.name: I18n.t("附加自定义语气指令")
                    }
                    SettingsAction {
                        objectName: "irodoriSaveExpressiveExtra"
                        text: I18n.t("保存")
                        onClicked: root.savePatch({ expressivePromptExtra: expressiveExtraField.text })
                    }
                }
            }
        }
    }

    // 5. Custom Voices & Clear In-UI Configuration Instructions
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }

    Rectangle {
        objectName: "irodoriVoiceGuideCard"
        Layout.fillWidth: true
        implicitHeight: voiceGuideCol.implicitHeight + 22
        radius: 10
        color: Theme.sidebar
        border.color: Theme.line

        ColumnLayout {
            id: voiceGuideCol
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: 11
            spacing: 8

            Text {
                text: I18n.t("自定义音色配置指引（支持 3 种方式）")
                color: Theme.ink
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                text: I18n.t("1. 参考音频克隆（3–30 秒清晰 .wav，免填参考原文）：点击「克隆音色」录音或选择文件，自动生成便携 .irospk 音色包或上传至服务。\n2. 直接导入 .irospk 音色包：选择已预编码的 .irospk 文件（约 48 KB，加载 < 1 ms）。\n3. 零音频文本捏声线（voice_caption）：无需音频文件，用文字描述音色特征即可生成稳定角色声线。")
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 8
                SettingsPicker {
                    id: voiceAddModePicker
                    objectName: "irodoriVoiceAddMode"
                    Layout.preferredWidth: 190
                    model: [
                        I18n.t("文本捏声线 (voice_caption)"),
                        I18n.t("导入 .irospk 音色包"),
                        I18n.t("导入参考 WAV (3–30s)")
                    ]
                    onActivated: index => root.voiceAddModeIndex = index
                }
                InputField {
                    id: newVoiceNameField
                    objectName: "irodoriNewVoiceName"
                    Layout.fillWidth: true
                    maximumLength: 60
                    placeholderText: I18n.t("音色名称，例如：温润旁白")
                    Accessible.name: I18n.t("自定义音色名称")
                }
            }

            InputField {
                id: newVoiceCaptionField
                objectName: "irodoriNewVoiceCaption"
                visible: root.voiceAddModeIndex === 0
                Layout.fillWidth: true
                maximumLength: 500
                placeholderText: I18n.t("声线描述（voice_caption），例如：沉稳清晰的年轻男声，吐字自然、带一点播音质感")
                Accessible.name: I18n.t("声线描述")
            }

            RowLayout {
                visible: root.voiceAddModeIndex !== 0
                Layout.fillWidth: true; spacing: 8
                InputField {
                    id: newVoicePathField
                    objectName: "irodoriNewVoicePath"
                    Layout.fillWidth: true
                    placeholderText: root.voiceAddModeIndex === 1
                        ? I18n.t("本机 .irospk 文件绝对路径")
                        : I18n.t("本机 3–30 秒清晰 .wav 文件绝对路径")
                }
                SettingsAction {
                    text: I18n.t("浏览…")
                    quiet: true
                    onClicked: voiceFileDialog.open()
                }
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 8
                SettingsAction {
                    objectName: "irodoriSaveNewVoice"
                    text: root.state.busy ? I18n.t("处理中…") : I18n.t("保存为自定义音色")
                    enabled: !root.state.busy && newVoiceNameField.text.trim().length > 0 && (
                        root.voiceAddModeIndex === 0
                            ? newVoiceCaptionField.text.trim().length > 0
                            : newVoicePathField.text.trim().length > 0
                    )
                    onClicked: {
                        const lang = root.state.language || "zh"
                        if (root.voiceAddModeIndex === 0) {
                            if (root.service.addVoiceCaption(newVoiceNameField.text, newVoiceCaptionField.text, "", lang, true)) {
                                newVoiceNameField.text = ""
                                newVoiceCaptionField.text = ""
                                newVoicePathField.text = ""
                            }
                        } else if (root.voiceAddModeIndex === 1) {
                            if (root.service.importIrospk(newVoiceNameField.text, newVoicePathField.text, lang, true)) {
                                newVoiceNameField.text = ""
                                newVoiceCaptionField.text = ""
                                newVoicePathField.text = ""
                            }
                        } else {
                            // Async: clears fields in Connections.onVoiceAdded when background pack-speaker finishes.
                            root.service.addVoiceFromWav(newVoiceNameField.text, newVoicePathField.text, lang, true)
                        }
                    }
                }
                Item { Layout.fillWidth: true }
            }

            // Saved custom voices list
            ColumnLayout {
                objectName: "irodoriCustomVoicesList"
                visible: root.customVoices.length > 0
                Layout.fillWidth: true
                spacing: 6

                Repeater {
                    model: root.customVoices
                    delegate: Rectangle {
                        required property var modelData
                        objectName: "irodoriCustomVoiceRow_" + modelData.id
                        Layout.fillWidth: true
                        implicitHeight: voiceRow.implicitHeight + 14
                        radius: 8
                        color: Theme.bg
                        border.color: modelData.isDefault ? Theme.accent : Theme.line

                        RowLayout {
                            id: voiceRow
                            anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 10; anchors.rightMargin: 10
                            spacing: 8

                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 2
                                Text {
                                    Layout.fillWidth: true
                                    text: modelData.name + (modelData.isDefault ? "  ·  " + I18n.t("默认") : "")
                                    textFormat: Text.PlainText; elide: Text.ElideRight
                                    color: Theme.ink; font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible); font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: modelData.mode === "voice_caption"
                                        ? "voice_caption · " + (modelData.voiceCaption || "")
                                        : (modelData.mode === "irospk" ? ".irospk" : "WAV")
                                            + (modelData.durationSec > 0 ? " · " + modelData.durationSec.toFixed(1) + "s" : "")
                                    textFormat: Text.PlainText; elide: Text.ElideRight
                                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                                }
                            }
                            SettingsAction {
                                objectName: "irodoriUseVoice_" + modelData.id
                                visible: !modelData.isDefault
                                text: I18n.t("设为默认")
                                quiet: true
                                onClicked: root.service.setDefaultVoice(modelData.id)
                            }
                            SettingsAction {
                                objectName: "irodoriPreviewVoice_" + modelData.id
                                text: I18n.t("试听")
                                quiet: true
                                enabled: !root.state.testing
                                onClicked: root.service.runTestAsync(false, modelData.id, "")
                            }
                            SettingsAction {
                                objectName: "irodoriDeleteVoice_" + modelData.id
                                text: I18n.t("删除")
                                quiet: true
                                onClicked: root.service.deleteVoice(modelData.id)
                            }
                        }
                    }
                }
            }
        }
    }

    Loader {
        id: cloneLoader
        active: false
        sourceComponent: VoiceCloneDialog { onClosed: cloneLoader.active = false }
        onLoaded: item.start("speech-irodori-service")
    }
}
