import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning

Popup {
    id: root
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(Theme.control(460), parent.width - 40)
    height: Math.min(content.implicitHeight + padding * 2, parent.height - 40)
    padding: 24; modal: true; focus: true
    closePolicy: Popup.CloseOnEscape
    property string modelName: ""
    property int rowIndex: -1
    property string error: ""
    // Draft state; saving the provider or mappings applies it.
    property bool levelsAuto: false
    property bool formatAuto: true
    property string formatValue: "openai"
    // Saved model used to read resolved settings; empty for unsaved rows.
    property string providerId: ""
    property string lookupAlias: ""
    property string api: ""
    property var settings: ({})
    // Ephemeral manual diagnostic test state (never persisted).
    property string activeTestToken: ""
    property bool testing: activeTestToken !== ""
    property string testSummary: ""
    property bool testOk: false
    onOpened: refreshDetection()
    onClosed: {
        if (testing && typeof backend.cancelModelReasoningTest === "function")
            backend.cancelModelReasoningTest()
        activeTestToken = ""
        testSummary = ""
        testOk = false
    }
    readonly property bool saved: !!settings && settings.states !== undefined
    readonly property var levelsDetection: saved && settings.reasoningDetection ? settings.reasoningDetection : ({})
    readonly property var formatDetection: saved && settings.reasoningFormatDetection ? settings.reasoningFormatDetection : ({})
    readonly property string levelsState: saved ? (levelsDetection.state || "unknown") : "unknown"
    readonly property string formatState: saved ? (formatDetection.state || "unknown") : "unknown"
    readonly property var detectedLevels: levelsDetection.levels && levelsDetection.levels.length !== undefined ? Array.from(levelsDetection.levels, String) : []
    readonly property bool detectedSwitchOnly: Reasoning.isSwitchOnly(formatDetection.format || formatValue)
    readonly property bool alwaysThinks: formatAuto && formatState === "known" && formatDetection.offSupported === false
    readonly property var formatIds: {
        let values = []
        const options = backend.reasoningFormatOptions
        if (options && options.length) { for (const option of options) values.push(option.value) }
        else values = ["openai", "openai-none", "chat-template", "qwen", "deepseek", "openrouter", "gemini", "anthropic-adaptive", "anthropic-budget"]
        if (api === "openai") values = values.filter(value => value !== "anthropic-adaptive" && value !== "anthropic-budget")
        if (values.indexOf(formatValue) < 0) values.push(formatValue)
        return values
    }
    function claudePreset() {
        const name = String(root.modelName || "").trim().toLowerCase().split("/").pop()
        const isHaiku5 = /^claude-haiku-5(?:[.-]|$)/.test(name)
        const isAdaptive = /^claude-(?:(?:opus|sonnet|haiku)-)?5(?:[.-]|$)/.test(name)
            || /^claude-(?:(?:opus|sonnet)-4[.-]6|4[.-]6-(?:opus|sonnet))(?:$|-)/.test(name)
        const isBudget = !isAdaptive && (/^claude-3[.-]7(?:$|-)/.test(name)
            || /^claude-(?:(?:opus|sonnet|haiku)-4(?:[.-][0-5])?|4(?:[.-][0-5])?-(?:opus|sonnet|haiku)|4(?:[.-][0-5])?)(?:$|-)/.test(name))
        if (isBudget)
            return { id: "claude", label: "Claude (adaptive / budget)", format: "anthropic-budget", levels: ["low", "medium", "high"] }
        return { id: "claude", label: "Claude (adaptive / budget)", format: "anthropic-adaptive", levels: isHaiku5 ? ["low", "medium", "high"] : ["low", "medium", "high", "max"] }
    }
    readonly property var quickPresets: {
        const list = [
            { id: "openai", label: "OpenAI (reasoning_effort)", format: "openai", levels: ["low", "medium", "high"] },
            { id: "deepseek", label: "DeepSeek / 火山方舟 / GLM (thinking.type)", format: "deepseek", levels: ["low", "medium", "high"] },
            { id: "qwen", label: "Qwen / 通义 (enable_thinking)", format: "qwen", levels: ["low", "medium", "high"] },
            { id: "vllm", label: "vLLM / SGLang (chat_template_kwargs)", format: "chat-template", levels: ["low", "medium", "high"] }
        ]
        if (root.api !== "openai") list.push(root.claudePreset())
        list.push(
            { id: "openrouter", label: "OpenRouter", format: "openrouter", levels: ["low", "medium", "high"] },
            { id: "none", label: "无思考", format: "openai", levels: [] }
        )
        return list
    }
    signal confirmed(int rowIndex, string levelsJson, bool levelsAuto, string format, bool formatAuto)

    function formatLabel(value) {
        switch (value) {
        case "openai": return I18n.t("通过 reasoning_effort 设置，关闭时不发送")
        case "openai-none": return I18n.t("通过 reasoning_effort 设置，关闭时发送 none")
        case "chat-template": return I18n.t("通过 chat_template_kwargs 里的 enable_thinking 开关")
        case "qwen": return I18n.t("通过 enable_thinking 开关")
        case "qwen-switch": return I18n.t("通过 enable_thinking 开关")
        case "reasoning-switch": return I18n.t("通过 enable_reasoning 开关")
        case "template-thinking": return I18n.t("通过 chat_template_kwargs 里的 thinking 开关")
        case "deepseek": return I18n.t("通过 thinking.type 开关")
        case "deepseek-switch": return I18n.t("通过 thinking.type 开关")
        case "openrouter": return I18n.t("通过 OpenRouter reasoning 参数设置")
        case "gemini": return I18n.t("通过 Gemini thinking_config 参数设置")
        case "anthropic-adaptive": return I18n.t("通过 Anthropic 自适应思考开关")
        case "anthropic-budget": return I18n.t("通过 Anthropic 思考预算 (budget_tokens) 设置")
        case "anthropic": return I18n.t("使用 Anthropic 原生思考参数")
        case "responses": return I18n.t("使用 Responses 原生思考参数")
        default: return I18n.t("其他方式")
        }
    }
    function stateText(state) {
        switch (state) {
        case "probing": return I18n.t("获取中…")
        case "known": return I18n.t("已识别")
        case "failed": return I18n.t("识别失败")
        default: return I18n.t("未识别（默认透传，可选择快捷预设或手动配置）")
        }
    }
    function failureText(detection) {
        const reason = String(detection.error || "").trim()
        return reason ? I18n.t("原因：") + reason : I18n.t("可选择快捷预设或手动配置。")
    }
    function formatSourceText() {
        if (formatState !== "known") return ""
        const src = formatDetection.source || ""
        if (src === "host") return I18n.t("按供应商接口规则离线匹配")
        if (src === "preset" || src === "catalog") return I18n.t("按内置模型库离线匹配")
        return I18n.t("可点击下方「测试当前配置」验证")
    }
    function detectedLabel(level) {
        return detectedSwitchOnly ? I18n.reasoningLabel("开启") : Reasoning.label(level)
    }
    function refreshDetection() {
        settings = providerId && lookupAlias && typeof backend.modelReasoningSettings === "function"
            ? backend.modelReasoningSettings(providerId, lookupAlias) || ({}) : ({})
    }
    function loadNames(values) {
        names.clear()
        for (let i = 0; i < values.length; ++i) names.append({value: values[i]})
        count.value = values.length
    }
    function edit(index, name, raw, row, provider, protocol) {
        rowIndex = index; modelName = name; error = ""
        activeTestToken = ""; testSummary = ""; testOk = false
        row = row || {}
        providerId = provider || ""; api = protocol || ""
        lookupAlias = row.savedAlias || ""
        levelsAuto = row.reasoningLevelsAuto === true
        formatAuto = row.reasoningFormatAuto !== false
        formatValue = row.reasoningFormat || "openai"
        refreshDetection()
        loadNames(JSON.parse(raw))
        open()
    }
    function setLevelsAuto(automatic) {
        if (!automatic && levelsAuto && levelsState === "known" && detectedLevels.length) loadNames(detectedLevels)
        levelsAuto = automatic; error = ""
    }
    function setFormat(index) {
        if (index <= 0) { formatAuto = true; return }
        formatAuto = false; formatValue = formatIds[index - 1]
    }
    function applyPreset(preset) {
        levelsAuto = false
        formatAuto = false
        formatValue = preset.format
        loadNames(preset.levels)
        error = ""
        testSummary = ""
    }
    function testCurrentConfig() {
        if (!saved) return
        if (testing) {
            if (typeof backend.cancelModelReasoningTest === "function")
                backend.cancelModelReasoningTest()
            activeTestToken = ""
            return
        }
        if (typeof backend.testModelReasoning !== "function") return
        let effort = "off"
        if (levelsAuto) {
            if (detectedLevels.length > 0) effort = detectedLevels[detectedLevels.length - 1]
        } else {
            const manual = []
            for (let i = 0; i < names.count; ++i) {
                const v = names.get(i).value.trim()
                if (v) manual.push(v)
            }
            if (manual.length > 0) effort = manual[manual.length - 1]
        }
        const effectiveFormat = formatAuto ? (formatDetection.format || formatValue || "openai") : formatValue
        testSummary = ""
        testOk = false
        activeTestToken = backend.testModelReasoning(providerId, lookupAlias, effort, effectiveFormat) || ""
    }
    function resize(count) {
        while (names.count < count) names.append({value: ""})
        if (names.count > count) names.remove(count, names.count - count)
        error = ""
    }
    function confirm() {
        let values = [], seen = []
        if (levelsAuto) {
            for (let i = 0; i < names.count; ++i) values.push(names.get(i).value)
            confirmed(rowIndex, JSON.stringify(levelsState === "known" ? detectedLevels : values.filter(Boolean)), true, formatValue, formatAuto); close()
            return
        }
        for (let i = 0; i < names.count; ++i) {
            const value = names.get(i).value.trim() || Reasoning.defaults[i] || ""
            if (!value || value.length > 64 || /[\s\x00-\x1f\x7f]/.test(value)) {
                error = I18n.t("档位名称需为 1–64 个字符，不能包含空白"); return
            }
            if (value.toLowerCase() === "off" || seen.indexOf(value.toLowerCase()) >= 0) {
                error = I18n.t("档位名称不能重复，也不能使用保留名称 off"); return
            }
            values.push(value); seen.push(value.toLowerCase())
        }
        confirmed(rowIndex, JSON.stringify(values), false, formatValue, formatAuto); close()
    }
    function formatTestSummary(result) {
        if (!result) return ""
        const key = result.summaryKey ? String(result.summaryKey) : ""
        if (!key) return result.summary ? I18n.t(String(result.summary)) : ""
        if (result.cancelled) return I18n.t(key)
        const status = Number(result.status || 0)
        if (!result.ok) {
            const prefix = status > 0 ? ("HTTP " + status) : I18n.t(key)
            const err = result.error ? String(result.error) : ""
            return err ? (prefix + " · " + err) : prefix
        }
        const detail = result.detail ? String(result.detail) : ""
        let text = "HTTP " + (status || 200) + " · " + I18n.t(key) + detail
        const offKey = result.offSummaryKey ? String(result.offSummaryKey) : ""
        if (offKey) {
            if (offKey === "关闭档失败") {
                const offStatus = Number(result.offStatus || 0)
                text += offStatus > 0 ? (I18n.t("；关闭档 ") + "HTTP " + offStatus) : (I18n.t("；") + I18n.t("关闭档失败"))
            } else {
                text += I18n.t("；") + I18n.t(offKey)
            }
        }
        return text
    }
    Connections {
        target: backend; ignoreUnknownSignals: true; enabled: root.visible
        function onReasoningDetectionChanged() { root.refreshDetection() }
        function onReasoningTestFinished(token, result) {
            if (token !== root.activeTestToken) return
            root.activeTestToken = ""
            root.testOk = !!(result && result.ok)
            root.testSummary = root.formatTestSummary(result)
        }
    }
    ListModel { id: names }
    background: Rectangle { color: Theme.surface; radius: 14; border.color: Theme.line }
    ColumnLayout {
        id: content
        anchors.fill: parent; spacing: 16
        ColumnLayout {
            Layout.fillWidth: true; spacing: 6
            Text { text: I18n.t("思考档位"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(17, visible); font.weight: Font.DemiBold }
            Text { text: root.modelName; textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible); Layout.fillWidth: true; elide: Text.ElideRight }
        }
        ScrollView {
            id: bodyScroll
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.preferredHeight: body.implicitHeight; Layout.minimumHeight: Math.min(body.implicitHeight, Theme.control(90))
            clip: true; contentWidth: availableWidth
            ColumnLayout {
                id: body; width: bodyScroll.availableWidth; spacing: 14
                // 1-click Quick Presets for relays and custom aliases.
                ColumnLayout {
                    objectName: root.objectName + "_presetsSection"
                    Layout.fillWidth: true; spacing: 6
                    Text { text: I18n.t("快捷预设"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
                    Flow {
                        Layout.fillWidth: true; spacing: 6
                        Repeater {
                            model: root.quickPresets
                            Rectangle {
                                id: presetChip
                                required property var modelData
                                objectName: root.objectName + "_preset_" + modelData.id
                                height: Theme.control(26); radius: 6
                                width: Math.min(presetLabel.implicitWidth + 16, body.width)
                                color: presetMouse.containsMouse ? Theme.hover : Theme.sidebar
                                border.color: Theme.line
                                Accessible.role: Accessible.Button
                                Accessible.name: I18n.t(modelData.label)
                                Accessible.onPressAction: root.applyPreset(modelData)
                                Text {
                                    id: presetLabel
                                    anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                                    text: I18n.t(presetChip.modelData.label); textFormat: Text.PlainText
                                    verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
                                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                                }
                                MouseArea {
                                    id: presetMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: root.applyPreset(presetChip.modelData)
                                }
                            }
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Text { text: I18n.t("档位来源"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
                    HelpButton { help: I18n.t("自动识别会优先根据内置模型库、供应商目录和历史请求信息离线匹配档位，不会在后台自动发送探测请求。手动设置后以手动填写的为准。") }
                    Item { Layout.fillWidth: true }
                    Picker {
                        id: levelsMode; objectName: root.objectName + "_levelsMode"
                        Layout.preferredWidth: Theme.control(190)
                        model: [I18n.t("自动识别"), I18n.t("手动设置")]
                        currentIndex: root.levelsAuto ? 0 : 1
                        Accessible.name: I18n.t("档位来源")
                        onActivated: index => root.setLevelsAuto(index === 0)
                    }
                }
                // Automatic levels: read-only offline resolution result.
                ColumnLayout {
                    objectName: root.objectName + "_autoLevels"
                    visible: root.levelsAuto
                    Layout.fillWidth: true; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Rectangle { width: 7; height: 7; radius: 3.5; color: root.levelsState === "failed" ? Theme.danger : root.levelsState === "known" ? Theme.accent : Theme.muted }
                        Text {
                            objectName: root.objectName + "_levelsState"
                            Layout.fillWidth: true; wrapMode: Text.Wrap
                            text: root.levelsState === "known" ? I18n.t(Reasoning.detectedStatus(root.levelsDetection, root.formatDetection))
                                : (root.levelsState === "unknown" && root.levelsDetection.observedThinking === true) ? I18n.t("已观察到思考输出，未识别控制参数")
                                : root.stateText(root.levelsState)
                            color: root.levelsState === "failed" ? Theme.danger : Theme.ink
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
                        }
                    }
                    Text {
                        objectName: root.objectName + "_levelsNote"
                        visible: text !== ""
                        Layout.fillWidth: true; wrapMode: Text.Wrap; maximumLineCount: 4; elide: Text.ElideRight; textFormat: Text.PlainText
                        text: root.levelsState === "failed" ? root.failureText(root.levelsDetection)
                            : root.levelsState === "unknown" ? I18n.t("可选择上方快捷预设，或切换手动设置填写档位。")
                            : ""
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                    }
                    Flow {
                        objectName: root.objectName + "_detectedLevels"
                        visible: root.detectedLevels.length > 0
                        Layout.fillWidth: true; spacing: 6
                        Repeater {
                            model: root.detectedLevels
                            Rectangle {
                                required property int index
                                required property string modelData
                                height: Theme.control(26); radius: 6
                                width: Math.min(levelText.implicitWidth + 16, body.width)
                                color: Theme.accentBg; border.color: Theme.line
                                Text {
                                    id: levelText
                                    anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                                    text: (root.detectedSwitchOnly ? "" : (index + 1) + "  ") + root.detectedLabel(modelData); textFormat: Text.PlainText
                                    verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
                                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                                }
                            }
                        }
                    }
                }
                // Manual levels editor.
                ColumnLayout {
                    objectName: root.objectName + "_manualLevels"
                    visible: !root.levelsAuto
                    Layout.fillWidth: true; spacing: 16
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Text { text: I18n.t("档位数量"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
                        HelpButton { help: I18n.t("不含关闭。按从低到高填写，名称须与供应商支持的档位一致。") }
                        Item { Layout.fillWidth: true }
                        SpinBox {
                            id: count; objectName: root.objectName + "_count"
                            from: 0; to: 32; value: 3; editable: true
                            implicitWidth: Theme.control(126); implicitHeight: Math.max(38, Theme.font(13) + 20)
                            leftPadding: Theme.control(36); rightPadding: Theme.control(36)
                            Accessible.name: I18n.t("档位数量（不含关闭）")
                            onValueModified: root.resize(value)
                            background: Rectangle { color: Theme.surface; radius: 8; border.color: count.activeFocus ? Theme.accent : Theme.line }
                            contentItem: TextInput {
                                text: count.textFromValue(count.value, count.locale)
                                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible)
                                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                selectByMouse: true; validator: count.validator; inputMethodHints: Qt.ImhDigitsOnly
                                selectionColor: Theme.accent; selectedTextColor: Theme.buttonText
                            }
                            down.indicator: ActionButton {
                                objectName: root.objectName + "_decrease"
                                x: 1; y: 1; width: Theme.control(34); height: count.height - 2
                                glyph: "minus"; quiet: true; enabled: count.value > count.from
                                Accessible.name: I18n.t("减少档位")
                                onClicked: { count.decrease(); root.resize(count.value) }
                            }
                            up.indicator: ActionButton {
                                objectName: root.objectName + "_increase"
                                x: count.width - width - 1; y: 1; width: Theme.control(34); height: count.height - 2
                                glyph: "plus"; quiet: true; enabled: count.value < count.to
                                Accessible.name: I18n.t("增加档位")
                                onClicked: { count.increase(); root.resize(count.value) }
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: I18n.t("档位名称"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible) }
                        Item { Layout.fillWidth: true }
                        Text { text: I18n.t("从低到高"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible) }
                    }
                    ColumnLayout {
                        id: fields; Layout.fillWidth: true; spacing: 8
                        Repeater {
                            model: names
                            RowLayout {
                                required property int index
                                required property string value
                                Layout.fillWidth: true
                                Text { text: String(index + 1); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); Layout.preferredWidth: 16 }
                                InputField {
                                    objectName: root.objectName + "_name_" + index
                                    Layout.fillWidth: true; text: value
                                    placeholderText: Reasoning.defaults[index] || I18n.t("例如：xhigh")
                                    maximumLength: 64
                                    Accessible.name: I18n.t("档位名称") + " " + (index + 1)
                                    onTextChanged: if (text !== value) {
                                        names.setProperty(index, "value", text)
                                        root.error = ""
                                    }
                                }
                            }
                        }
                        Text { visible: names.count === 0; text: I18n.t("此模型仅提供关闭档位"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12) }
                    }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                // Thinking switch: how off and each level are sent.
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Text { text: I18n.t("思考开关方式"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
                        HelpButton { help: I18n.t("不同服务开关思考的参数不同。自动识别会按供应商地址与模型族离线选择参数格式；手动选择后始终按所选方式发送。") }
                        Item { Layout.fillWidth: true }
                    }
                    Picker {
                        id: formatPicker; objectName: root.objectName + "_format"
                        Layout.fillWidth: true
                        model: [I18n.t("自动识别")].concat(root.formatIds.map(value => root.formatLabel(value)))
                        currentIndex: root.formatAuto ? 0 : root.formatIds.indexOf(root.formatValue) + 1
                        Accessible.name: I18n.t("思考开关方式")
                        onActivated: index => root.setFormat(index)
                    }
                    RowLayout {
                        visible: root.formatAuto
                        Layout.fillWidth: true; spacing: 6
                        Rectangle { width: 7; height: 7; radius: 3.5; color: root.formatState === "failed" ? Theme.danger : root.formatState === "known" ? Theme.accent : Theme.muted }
                        Text {
                            objectName: root.objectName + "_formatState"
                            Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                            text: root.formatState === "known" ? I18n.t("已识别：") + root.formatLabel(root.formatDetection.format || root.formatValue) : root.stateText(root.formatState)
                            color: root.formatState === "failed" ? Theme.danger : Theme.ink
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
                        }
                    }
                    Text {
                        objectName: root.objectName + "_formatNote"
                        visible: text !== ""
                        Layout.fillWidth: true; wrapMode: Text.Wrap; maximumLineCount: 4; elide: Text.ElideRight; textFormat: Text.PlainText
                        text: !root.formatAuto ? I18n.t("按所选方式发送，自动识别结果不会覆盖。")
                            : root.formatState === "failed" ? root.failureText(root.formatDetection) : root.formatSourceText()
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                    }
                    Rectangle {
                        objectName: root.objectName + "_alwaysThinks"
                        visible: root.alwaysThinks
                        Layout.fillWidth: true; implicitHeight: alwaysText.implicitHeight + 16; radius: 8
                        color: Theme.accentBg; border.color: Theme.line
                        Text {
                            id: alwaysText
                            anchors.fill: parent; anchors.margins: 8; wrapMode: Text.Wrap
                            text: I18n.t("本次未找到可关闭思考的方式")
                            color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
                        }
                    }
                    // Ephemeral manual diagnostic result (never persisted).
                    Rectangle {
                        objectName: root.objectName + "_testResult"
                        visible: root.testing || root.testSummary !== ""
                        Layout.fillWidth: true; implicitHeight: testResultText.implicitHeight + 14; radius: 8
                        color: root.testing ? Theme.sidebar : (root.testOk ? Theme.accentBg : Theme.sidebar)
                        border.color: root.testing ? Theme.line : (root.testOk ? Theme.accent : Theme.danger)
                        Text {
                            id: testResultText
                            objectName: root.objectName + "_testResultText"
                            anchors.fill: parent; anchors.margins: 7; wrapMode: Text.Wrap; textFormat: Text.PlainText
                            text: root.testing ? I18n.t("正在测试当前配置（最多 2 次短请求）…") : root.testSummary
                            color: root.testing ? Theme.muted : (root.testOk ? Theme.ink : Theme.danger)
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                        }
                    }
                }
            }
        }
        Text { visible: !!root.error; text: root.error; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); Layout.fillWidth: true; wrapMode: Text.Wrap }
        RowLayout {
            Layout.fillWidth: true
            ActionButton {
                objectName: root.objectName + "_testConfig"
                text: root.testing ? I18n.t("取消测试") : I18n.t("测试当前配置")
                glyph: root.testing ? "x" : "refresh"; quiet: true
                enabled: root.saved
                onClicked: root.testCurrentConfig()
            }
            ActionButton { objectName: root.objectName + "_reset"; visible: !root.levelsAuto; text: I18n.t("恢复默认"); quiet: true; onClicked: { names.clear(); Reasoning.defaults.forEach(value => names.append({value:value})); count.value = 3; root.error = "" } }
            Item { Layout.fillWidth: true }
            ActionButton { objectName: root.objectName + "_cancel"; text: I18n.t("取消"); quiet: true; onClicked: root.close() }
            ActionButton { objectName: root.objectName + "_save"; text: I18n.t("确定"); primary: true; onClicked: root.confirm() }
        }
    }
}
