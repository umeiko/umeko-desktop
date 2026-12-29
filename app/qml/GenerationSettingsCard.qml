import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SectionCard {
    id: root
    objectName: root.kind + "GenerationSettings"
    required property string kind
    required property string title
    readonly property var saved: backend.multimodalPreferences[kind] || ({})
    readonly property string providerId: saved.providerId || ""
    readonly property string modelId: saved.model || ""
    readonly property string voiceValue: saved.voice || ""
    readonly property string modelLabel: kind === "transcription" ? I18n.t("语音转文字")
        : kind === "decision" ? I18n.t("默认决策模型")
        : kind === "embedding" ? I18n.t("默认嵌入模型")
        : I18n.t("默认模型")
    readonly property string toolName: ({image: "image_gen", speech: "voice_gen", video: "video_gen",
                                         transcription: "audio_recognition", decision: "fast_decision"})[kind] || ""
    readonly property var offeredVoices: {
        const voices = kind === "speech" ? account?.speechVoices?.[modelId] : null
        return voices && typeof voices.length === "number" ? voices : []
    }
    readonly property var voiceChoices: {
        const isIrodori = !!account && (account.presetId === "irodori-tts" || account.localCapability === "speech-irodori-service")
        const rows = modelId === "qwen3-tts-0.6b-base" ? [] : [{id: "", label: I18n.t(account && account.api !== "plugin" && !isIrodori ? "选择音色" : "供应商默认")}]
        for (const row of offeredVoices)
            rows.push({id: row.id, label: (I18n.language === "zh" ? row.nameZh : row.name) || row.name || row.id})
        // Keep a saved custom voice selectable after an upgrade adds a catalog.
        if (voiceValue && !rows.some(row => row.id === voiceValue))
            rows.push({id: voiceValue, label: voiceValue})
        return rows
    }
    readonly property string savedSignature: JSON.stringify(saved)
    property bool loaded: false
    property var accounts: backend.multimodalProviders.filter(p => p.kinds.includes(root.kind))
    readonly property var imagePresets: backend.imageProviderPresets
    readonly property var allPresets: imagePresets.concat(backend.decisionProviderPresets || [], backend.embeddingProviderPresets || [])
    readonly property var account: accounts.find(p => p.id === providerId) || null
    property bool showExternalIrodori: false
    readonly property bool externalRequested: kind === "speech" && !!root.Window.window?.pendingExternalIrodori
    onExternalRequestedChanged: {
        if (externalRequested) {
            showExternalIrodori = true
            const win = root.Window.window
            Qt.callLater(() => { win.pendingExternalIrodori = false })
        }
    }
    readonly property bool isIrodoriAccount: !!account && (account.presetId === "irodori-tts" || account.localCapability === "speech-irodori-service")
    onIsIrodoriAccountChanged: if (isIrodoriAccount) showExternalIrodori = false
    readonly property string savedImagePromptInstructions: account?.imagePromptInstructions || ""
    readonly property string imagePromptSource: JSON.stringify([providerId, savedImagePromptInstructions])
    readonly property bool toolReady: !!account && !!modelId
        && (!isIrodoriAccount || !!backend.irodoriTts?.state?.ready)
        && (kind !== "speech" || account.api === "plugin" || isIrodoriAccount || !!voiceValue)
    readonly property var imagePreset: kind === "image" && account ? imagePresets.find(p => p.id === (account.imagePresetId || account.presetId) && !p.custom) || null : null
    readonly property var imageLimits: imagePreset ? imagePreset.modelDetails.find(m => m.id === modelId) || null : null
    readonly property var choices: defaultChoices(accounts, kind, allPresets)
    function defaultChoices(providers, type, presets) {
        const rows = [{providerId: "", model: "", label: I18n.t("未配置")}]
        for (const provider of providers) {
            const presetId = type === "image" && provider.imagePresetId || provider.presetId
            const preset = presets.find(p => p.id === presetId && !p.custom)
            const name = (preset ? I18n.t(provider.name) : provider.name) +
                (provider.accountLabel ? " (" + provider.accountLabel + ")" : "")
            for (const model of provider.models[type] || []) {
                if (model === "qwen3-tts-0.6b-base" && !provider.speechVoices?.[model]?.length && model !== root.modelId)
                    continue
                const detail = preset ? preset.modelDetails.find(row => row.id === model) : null
                rows.push({providerId: provider.id, model: model, label: (detail ? detail.name : model) + " · " + name})
            }
        }
        return rows
    }
    onSavedSignatureChanged: if (loaded && saved) load()
    onImagePromptSourceChanged: if (loaded) toolPromptInstructions.text = savedImagePromptInstructions
    function syncPickers() {
        if (!choices || !modelPicker || !format || !voicePicker) return
        modelPicker.currentIndex = Math.max(0, choices.findIndex(row => row.providerId === providerId && row.model === modelId))
        format.currentIndex = Math.max(0, formats.indexOf(saved.format))
        voicePicker.currentIndex = Math.max(0, voiceChoices.findIndex(row => row.id === voiceValue))
    }

    function load() {
        const value = saved
        if (!value) return
        size.text = kind === "image" ? value.size || "" : ""
        videoSize.text = kind === "video" ? value.size || "" : ""
        seconds.text = kind === "video" ? value.seconds || "" : ""
        quality.text = kind === "image" ? value.quality || "" : ""
        count.text = kind === "image" ? String(value.count) : "1"
        speed.text = kind === "speech" ? String(value.speed) : "1"
        embeddingDims.text = kind === "embedding" ? (value.dimensions || "") : ""
        Qt.callLater(syncPickers)
    }
    function save(changes) {
        if (!loaded || !kind) return
        if (Object.keys(changes).some(key => changes[key] !== saved[key])
                && !backend.saveMultimodalSettings(JSON.stringify({[kind]: changes}))) {
            load()
            return
        }
        Qt.callLater(syncPickers)
    }
    function saveField(key, field, numeric) {
        if (!account) return
        if (numeric && !field.acceptableInput) { load(); return }
        save({[key]: numeric ? Number(field.text) : field.text.trim()})
    }
    readonly property var formats: kind === "image"
        ? (imageLimits ? [""].concat(imageLimits.formats) : ["", "png", "jpeg", "webp"])
        : account?.speechFormats || ["mp3", "opus", "aac", "flac", "wav", "pcm"]
    readonly property var speechSpeedRange: account?.speechSpeedRange || [0.25, 4]
    Component.onCompleted: { load(); toolPromptInstructions.text = savedImagePromptInstructions; loaded = true }

    ColumnLayout {
        width: parent.width; spacing: 12
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Text {
                Layout.fillWidth: true
                text: root.modelLabel; color: Theme.ink
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold
            }
        }
        RowLayout {
            visible: root.toolName !== ""
            Layout.fillWidth: true
            spacing: 8
            Switch {
                objectName: root.kind + "ToolEnabled"
                text: root.kind === "image" ? I18n.t("启用图像生成工具")
                    : root.kind === "speech" ? I18n.t("启用语音生成工具")
                    : root.kind === "video" ? I18n.t("启用视频生成工具")
                    : root.kind === "decision" ? I18n.t("启用快速决策工具")
                    : I18n.t("启用音频识别工具")
                enabled: root.toolReady
                checked: root.toolReady && root.saved.toolEnabled === true
                onClicked: {
                    const value = checked
                    checked = Qt.binding(() => root.toolReady && root.saved.toolEnabled === true)
                    root.save({toolEnabled: value})
                }
            }
            Text {
                objectName: root.kind + "ToolName"
                text: root.toolName
                color: Theme.muted
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
            }
            Item { Layout.fillWidth: true }
        }
        ActionButton {
            visible: root.kind === "speech"
            quiet: true
            text: I18n.t("本地引擎") + " · Haidass Irodori-TTS v5 / Qwen3-TTS / GPT-SoVITS"
            objectName: root.kind === "speech" ? "toggleSpeechPluginEngines" : ""
            onClicked: pluginEngines.active = !pluginEngines.active
        }
        Loader {
            id: pluginEngines
            Layout.fillWidth: true
            active: false
            visible: active
            sourceComponent: Component {
                ColumnLayout {
                    id: engines
                    visible: root.kind === "speech"
                    Layout.fillWidth: true
                    spacing: 8
                    readonly property var manager: backend.localCapabilities
                    readonly property var ids: ["speech-irodori", "speech-output", "speech-qwen3"]
                    readonly property string currentId: ids[enginePicker.currentIndex] || ids[0]
                    readonly property var providers: visible && manager ? manager.providerRows : []
                    readonly property int selected: ids.indexOf(providers.find(p => p.providerId && p.providerId === root.providerId)?.id)
                    readonly property var provider: providers.find(p => p.id === currentId)
                    readonly property var assetIds: visible && manager ? manager.rows.filter(r => r.capability === currentId).map(r => r.id) : []
                    readonly property var downloads: visible && manager ? manager.downloads : ({ active: "", queued: [], waiting: [], deploying: "", progress: ({}), failed: ({}) })
                    readonly property bool isCurrentActive: !!manager && manager.busy
                        && (manager.activeAsset === currentId || assetIds.includes(manager.activeAsset)
                            || downloads.active === currentId || assetIds.includes(downloads.active))
                    readonly property bool isCurrentQueued: (downloads.queued || []).includes(currentId)
                        || (downloads.queued || []).some(id => assetIds.includes(id))
                    readonly property bool isCurrentWaiting: (downloads.waiting || []).includes(currentId)
                    readonly property bool isCurrentDeploying: downloads.deploying === currentId || assetIds.includes(downloads.deploying)
                    readonly property var activeTransfer: {
                        const progress = downloads.progress || ({})
                        for (const id of assetIds) {
                            const item = progress[id]
                            if (item && item.state && item.state !== "done" && item.state !== "queued")
                                return item
                        }
                        return null
                    }
                    readonly property real progressFraction: activeTransfer && activeTransfer.total
                        ? Math.min(1, (activeTransfer.bytes || 0) / activeTransfer.total) : 0
                    readonly property int progressPercent: Math.floor(progressFraction * 100)
                    readonly property string failedMessage: {
                        const failed = downloads.failed || ({})
                        if (failed[currentId]) return failed[currentId]
                        for (const id of assetIds) {
                            if (failed[id]) return failed[id]
                        }
                        return manager && manager.error ? manager.error : ""
                    }
                    readonly property bool hasError: !isCurrentActive && !isCurrentQueued && !isCurrentDeploying && failedMessage.length > 0
                    readonly property string statusText: {
                        if (activeTransfer) {
                            const state = activeTransfer.state
                            const route = activeTransfer.route === "direct" ? I18n.t("直连") : I18n.t("系统代理")
                            const label = state === "switching-route" ? I18n.t("正在切换到%1…").replace("%1", route) : I18n.t(({
                                preparing: "正在准备下载…", connecting: "正在连接…", downloading: "下载中",
                                retrying: "正在重新连接…", checking: "正在校验 SHA-256…", installing: "正在解压安装…",
                                deploying: "正在部署…", interrupted: "下载中断", failed: "下载失败"
                            })[state] || "正在准备资源…")
                            if (!activeTransfer.total) return label
                            const rate = activeTransfer.rate || 0
                            const speed = rate >= 1000000 ? (rate / 1000000).toFixed(1) + " MB/s"
                                : rate >= 1000 ? Math.round(rate / 1000) + " KB/s" : rate + " B/s"
                            return label + " · " + progressPercent + "%" + (state === "downloading" ? " · " + speed : "")
                        }
                        if (isCurrentDeploying) return I18n.t("正在部署…")
                        if (isCurrentActive) return I18n.t("正在准备本地引擎与权重…")
                        if (isCurrentQueued) return I18n.t("已加入下载队列，等待当前任务完成…")
                        if (isCurrentWaiting) return I18n.t("等待当前任务结束后部署")
                        if (failedMessage) return I18n.t(failedMessage)
                        return ""
                    }
                    function refreshIfNeeded() {
                        if (visible && manager && !manager.rows.length && !manager.busy) manager.refresh()
                    }
                    function openManager() {
                        if (root.Window.window && root.Window.window.openLocalCapabilities)
                            root.Window.window.openLocalCapabilities(currentId)
                    }
                    Component.onCompleted: refreshIfNeeded()
                    onVisibleChanged: refreshIfNeeded()
                    onSelectedChanged: if (selected >= 0 && enginePicker) enginePicker.currentIndex = selected

                    GridLayout {
                        Layout.fillWidth: true
                        readonly property real actionRowWidth: speechEngineActionBtn.implicitWidth
                            + speechCapBtn.implicitWidth + (speechCloneBtn.visible ? speechCloneBtn.implicitWidth + 8 : 0) + 8
                        columns: root.availableWidth >= 220 + actionRowWidth + 12 ? 2 : 1
                        columnSpacing: 8
                        rowSpacing: 8
                        RowLayout {
                            id: enginePickerRow
                            Layout.fillWidth: true
                            Layout.minimumWidth: 180
                            spacing: 8
                            Text {
                                text: I18n.t("本地引擎"); font.family: Theme.fontFamily; color: Theme.muted
                                font.pixelSize: Theme.font(12, visible)
                            }
                            Picker {
                                id: enginePicker
                                objectName: root.kind === "speech" ? "speechLocalEngine" : ""
                                Layout.fillWidth: true
                                Layout.minimumWidth: 120
                                model: ["Haidass Irodori-TTS v5", "GPT-SoVITS", "Qwen3-TTS"]
                                currentIndex: Math.max(0, engines.selected)
                            }
                        }
                        Flow {
                            id: engineActionFlow
                            Layout.fillWidth: parent.columns === 1
                            Layout.preferredWidth: parent.columns === 1 ? -1 : parent.actionRowWidth
                            spacing: 8
                            ActionButton {
                                id: speechEngineActionBtn
                                objectName: root.kind === "speech" ? "speechLocalEngineAction" : ""
                                text: !engines.provider?.available ? I18n.t("暂不可用")
                                    : engines.isCurrentActive ? (engines.progressPercent > 0 ? I18n.t("安装中 ") + engines.progressPercent + "%" : I18n.t("安装中…"))
                                    : engines.isCurrentQueued ? I18n.t("排队中…")
                                    : engines.provider.state === "enabled" ? I18n.t("已启用")
                                    : engines.provider.state === "upgrade" ? I18n.t("升级并启用")
                                    : engines.provider.state === "installed" ? I18n.t("启用") : I18n.t("安装并启用")
                                readonly property var blocker: visible ? engines.manager.activity.operationBlockers?.installProvider?.[engines.currentId] : null
                                hint: I18n.t(blocker?.message || "")
                                enabled: !blocker?.blocked && !!engines.provider?.available && engines.provider.state !== "enabled"
                                    && !engines.isCurrentActive && !engines.isCurrentQueued && !engines.isCurrentWaiting && !engines.isCurrentDeploying
                                    && (!engines.manager.busy || !!engines.downloads.active)
                                onClicked: {
                                    const needsDownload = engines.provider.state === "missing" || engines.provider.state === "upgrade" || (engines.provider.downloadBytes || 0) > 0
                                    engines.manager.perform("installProvider", engines.provider.id, "")
                                    if (needsDownload) engines.openManager()
                                }
                            }
                            ActionButton {
                                id: speechCapBtn
                                objectName: root.kind === "speech" ? "openSpeechLocalCapabilities" : ""
                                text: I18n.t("本地能力管理")
                                quiet: true
                                onClicked: engines.openManager()
                            }
                            ActionButton {
                                id: speechCloneBtn
                                text: I18n.t("克隆音色"); objectName: root.kind === "speech" ? "openPluginVoiceClone" : ""
                                onClicked: cloneLoader.active = true
                            }
                        }
                    }
                    ColumnLayout {
                        visible: engines.statusText.length > 0
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            objectName: root.kind === "speech" ? "speechLocalEngineStatus" : ""
                            Layout.fillWidth: true
                            text: engines.statusText
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: engines.hasError ? Theme.danger : (engines.isCurrentActive || engines.isCurrentDeploying) ? Theme.accent : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(11, visible)
                        }
                        ProgressBar {
                            Layout.fillWidth: true
                            visible: engines.isCurrentActive || engines.isCurrentDeploying || engines.isCurrentQueued
                            value: engines.progressFraction
                            indeterminate: visible && !engines.progressFraction
                        }
                    }
                    Loader {
                        id: cloneLoader
                        active: false
                        sourceComponent: VoiceCloneDialog { onClosed: cloneLoader.active = false }
                        onLoaded: item.start(engines.currentId)
                    }
                }
            }
        }
        ActionButton {
            objectName: root.kind === "speech" ? "toggleExternalIrodoriService" : ""
            visible: root.kind === "speech" && !root.isIrodoriAccount
            quiet: true
            text: I18n.t("外部 Irodori-TTS 服务（自备引擎 / HTTP 地址）")
            onClicked: root.showExternalIrodori = !root.showExternalIrodori
        }
        Loader {
            id: irodoriSpeechLoader
            active: root.kind === "speech" && (root.isIrodoriAccount || root.showExternalIrodori)
            visible: active
            Layout.fillWidth: true
            sourceComponent: Component {
                IrodoriSpeechSettings {
                    width: parent ? parent.width : 0
                }
            }
        }
        Picker {
            id: modelPicker
            objectName: root.kind + "GenerationModel"; Layout.fillWidth: true
            enabled: root.choices.length > 1
            plainText: true
            model: root.choices.map(row => row.label)
            onModelChanged: Qt.callLater(root.syncPickers)
            onActivated: index => {
                if (index < 0 || index >= root.choices.length) return
                const next = root.choices[index]
                root.save({providerId: next.providerId, model: next.model})
            }
            Accessible.name: root.modelLabel
        }
        RowLayout {
            visible: root.kind === "image" && !!root.account; Layout.fillWidth: true; spacing: 12
            ColumnLayout {
                Layout.fillWidth: true; Layout.preferredWidth: 240; Layout.minimumWidth: 80; spacing: 6
                Text { text: I18n.t("尺寸"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                InputField {
                    id: size; objectName: root.kind === "image" ? "imageGenerationSize" : ""; Layout.fillWidth: true
                    placeholderText: root.imagePreset?.protocol === "gemini"
                        ? (root.imageLimits?.sizeTiers.length ? "16:9  ·  " + root.imageLimits.sizeTiers.join(" / ") : "1:1 / 16:9 / 9:16")
                        : root.imageLimits && root.imageLimits.sizeTiers.length ? root.imageLimits.sizeTiers.join(" / ") : I18n.t("供应商默认")
                    Accessible.name: I18n.t("尺寸"); onEditingFinished: root.saveField("size", size, false)
                }
            }
            ColumnLayout {
                visible: !root.imagePreset
                Layout.fillWidth: true; Layout.preferredWidth: 240; Layout.minimumWidth: 80; spacing: 6
                Text { text: I18n.t("质量"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                InputField { id: quality; objectName: root.kind === "image" ? "imageGenerationQuality" : ""; Layout.fillWidth: true; placeholderText: I18n.t("供应商默认"); Accessible.name: I18n.t("质量"); onEditingFinished: root.saveField("quality", quality, false) }
            }
            ColumnLayout {
                Layout.fillWidth: false; Layout.preferredWidth: 90; Layout.maximumWidth: 90; spacing: 6
                Text { text: I18n.t("数量"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                InputField { id: count; objectName: root.kind === "image" ? "imageGenerationCount" : ""; Layout.fillWidth: true; readOnly: !!root.imageLimits && root.imageLimits.maxCount === 1; validator: IntValidator { bottom: 1; top: root.imageLimits ? root.imageLimits.maxCount : 10 } Accessible.name: I18n.t("数量"); onEditingFinished: root.saveField("count", count, true) }
            }
        }
        ColumnLayout {
            visible: root.kind === "image" && !!root.account
            Layout.fillWidth: true; spacing: 8
            ImagePromptInstructionsField {
                id: toolPromptInstructions
                inputName: "imageToolPromptInstructions"
                Layout.fillWidth: true
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("模型首次调用 image_gen 时会先读取说明。")
                    color: Theme.muted; wrapMode: Text.Wrap
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                }
                ActionButton {
                    objectName: "saveImageToolPromptInstructions"
                    text: I18n.t("保存")
                    enabled: toolPromptInstructions.text.trim() !== root.savedImagePromptInstructions
                    onClicked: {
                        if (backend.saveImagePromptInstructions(root.providerId, toolPromptInstructions.text))
                            toolPromptInstructions.text = root.savedImagePromptInstructions
                    }
                }
            }
        }
        RowLayout {
            visible: root.kind === "speech" && !!root.account; Layout.fillWidth: true; spacing: 14
            ColumnLayout {
                Layout.fillWidth: true; spacing: 6
                Text { text: I18n.t("音色"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                Picker {
                    id: voicePicker
                    objectName: root.kind === "speech" ? "speechGenerationVoicePicker" : ""
                    enabled: root.voiceChoices.length > 1 || root.offeredVoices.length > 0
                    Layout.fillWidth: true
                    plainText: true
                    model: root.voiceChoices.map(row => row.label)
                    onModelChanged: Qt.callLater(root.syncPickers)
                    onActivated: index => {
                        if (index >= 0 && index < root.voiceChoices.length)
                            root.save({voice: root.voiceChoices[index].id})
                    }
                    Accessible.name: I18n.t("音色")
                }
                Text {
                    visible: root.offeredVoices.length === 0
                    Layout.fillWidth: true
                    text: I18n.t("在供应商设置中添加音色。")
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                    color: Theme.muted; wrapMode: Text.Wrap
                }
            }
            ColumnLayout {
                Layout.fillWidth: false; Layout.preferredWidth: 100; Layout.maximumWidth: 100; spacing: 6
                Text { text: I18n.t("语速"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                InputField { id: speed; objectName: root.kind === "speech" ? "speechGenerationSpeed" : ""; Layout.fillWidth: true; validator: DoubleValidator { bottom: root.speechSpeedRange[0]; top: root.speechSpeedRange[1]; locale: "C" } Accessible.name: I18n.t("语速"); onEditingFinished: root.saveField("speed", speed, true) }
            }
        }
        RowLayout {
            visible: root.kind === "video" && !!root.account; Layout.fillWidth: true; spacing: 14
            ColumnLayout {
                Layout.fillWidth: true; spacing: 6
                Text { text: I18n.t("时长（秒）"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                InputField { id: seconds; objectName: root.kind === "video" ? "videoGenerationSeconds" : ""; Layout.fillWidth: true; placeholderText: I18n.t("供应商默认"); validator: RegularExpressionValidator { regularExpression: /[0-9]+/ } Accessible.name: I18n.t("时长（秒）"); onEditingFinished: root.saveField("seconds", seconds, false) }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 6
                Text { text: I18n.t("分辨率（宽x高）"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                InputField { id: videoSize; objectName: root.kind === "video" ? "videoGenerationSize" : ""; Layout.fillWidth: true; placeholderText: I18n.t("供应商默认，例如 1280x720"); validator: RegularExpressionValidator { regularExpression: /[0-9]+x[0-9]+/ } Accessible.name: I18n.t("分辨率（宽x高）"); onEditingFinished: root.saveField("size", videoSize, false) }
            }
        }
        RowLayout {
            visible: (root.kind === "image" || root.kind === "speech") && !!root.account
            Layout.fillWidth: true; spacing: 14
            Text { text: I18n.t("输出格式"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
            Picker {
                id: format; objectName: root.kind + "GenerationFormat"; Layout.preferredWidth: 150
                enabled: root.formats.length > 1
                model: root.formats.map(f => f || I18n.t("供应商默认"))
                onModelChanged: Qt.callLater(root.syncPickers)
                onActivated: index => {
                    if (index >= 0 && index < root.formats.length) root.save({format: root.formats[index]})
                }
                Accessible.name: root.title + " " + I18n.t("输出格式")
            }
            Text { text: I18n.t("参数支持因模型而异，留空使用供应商默认值。"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(10, visible); Layout.fillWidth: true; wrapMode: Text.Wrap }
        }
        RowLayout {
            visible: root.kind === "embedding" && !!root.account
            Layout.fillWidth: true; spacing: 14
            ColumnLayout {
                Layout.fillWidth: true; spacing: 6
                Text { text: I18n.t("默认向量维度（可选）"); font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                InputField {
                    id: embeddingDims
                    objectName: root.kind === "embedding" ? "embeddingDimensions" : ""
                    Layout.fillWidth: true
                    placeholderText: I18n.t("供应商默认，例如 1536")
                    validator: RegularExpressionValidator { regularExpression: /[0-9]+/ }
                    onEditingFinished: root.saveField("dimensions", embeddingDims, false)
                }
            }
        }
        Text {
            visible: root.kind === "video" && !!root.account
            text: I18n.t("参数支持因模型而异，留空使用供应商默认值。")
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible); color: Theme.muted; Layout.fillWidth: true; wrapMode: Text.Wrap
        }
        Text {
            visible: root.kind !== "transcription" && !!root.account
            text: root.kind === "image" ? I18n.t("图片提示词会发送给所选供应商。「询问」模式下，生成前会确认。")
                : root.kind === "video" ? I18n.t("视频提示词会发送给所选供应商，生成前逐次确认。")
                : root.kind === "decision" ? I18n.t("支持 Gemini Decisions API（gemini-decision-2 / 1），主模型可调用 fast_decision 进行毫秒级封闭集合判定、分类与打分。")
                : root.kind === "embedding" ? I18n.t("配置后自动通过本地 OpenAI 兼容网关 /v1/embeddings 暴露所选嵌入模型；已添加的 OpenAI / Gemini 账号可直接复用。")
                : I18n.t("朗读文本会发送给所选供应商。「询问」模式下，生成前会确认。")
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible); color: Theme.muted; Layout.fillWidth: true; wrapMode: Text.Wrap
        }
    }
}
