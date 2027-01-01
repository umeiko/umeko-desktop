import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning

ColumnLayout {
    id: root
    spacing: 10
    property int count: entries.count
    signal addingModel()
    property bool fixedModels: false
    property bool compact: false
    // Saved provider used to show detection results in the gear dialog.
    property string providerId: ""
    property bool savedRoute: true
    property string api: ""
    property string baseUrl: ""
    property string apiKey: ""
    property bool fetchingModels: false
    property string fetchError: ""
    function load(models) {
        entries.clear()
        models.forEach(m => entries.append({upstream:m.upstream, savedUpstream:m.upstream, alias:m.alias || "", contextWindowText:String(m.contextWindow || ""), contextWindowAuto:m.contextWindowAuto !== false, providerContextWindow:Number(m.providerContextWindow || 0), visionValue:m.vision === true, visionAuto:m.visionAuto !== false, audioInputValue:m.audioInput === true, audioInputAuto:m.audioInputAuto !== false, videoInputValue:m.videoInput === true, videoInputAuto:m.videoInputAuto !== false, reasoningLevelsJson:JSON.stringify(m.reasoningLevels || Reasoning.defaults), reasoningLevelsAuto:m.reasoningLevelsAuto === true || m.reasoningLevels === undefined, reasoningFormat:m.reasoningFormat || "openai", reasoningFormatAuto:m.reasoningFormatAuto !== false, savedAlias:m.alias || "", applyPatch:m.applyPatch !== false, hiddenModel:m.hidden === true}))
        if (!entries.count && !fixedModels) addModel()
    }
    function addModel() { entries.append({upstream:"", savedUpstream:"", alias:"", contextWindowText:"", contextWindowAuto:true, providerContextWindow:0, visionValue:false, visionAuto:true, audioInputValue:false, audioInputAuto:true, videoInputValue:false, videoInputAuto:true, reasoningLevelsJson:JSON.stringify(Reasoning.defaults), reasoningLevelsAuto:true, reasoningFormat:"openai", reasoningFormatAuto:true, savedAlias:"", applyPatch:true, hiddenModel:false}) }
    function json() {
        let rows = []
        for(let i = 0; i < entries.count; i++) {
            let item = entries.get(i)
            rows.push({upstream:item.upstream, alias:item.alias, contextWindow:item.contextWindowText, contextWindowAuto:item.contextWindowAuto, vision:item.visionValue, visionAuto:item.visionAuto, audioInput:item.audioInputValue, audioInputAuto:item.audioInputAuto, videoInput:item.videoInputValue, videoInputAuto:item.videoInputAuto, reasoningLevels:JSON.parse(item.reasoningLevelsJson), reasoningLevelsAuto:item.reasoningLevelsAuto, reasoningFormat:item.reasoningFormat, reasoningFormatAuto:item.reasoningFormatAuto, applyPatch:item.applyPatch, hidden:item.hiddenModel})
        }
        return JSON.stringify(rows)
    }
    function fetchFromOfficial() {
        if (fetchingModels) return
        fetchingModels = true
        fetchError = ""
        try {
            const resp = JSON.parse(backend.fetchProviderModels(root.providerId, root.api || "openai", root.baseUrl, root.apiKey, "chat"))
            if (!resp.ok) {
                fetchError = resp.error || I18n.t("拉取可用模型失败")
                backend.toast.emit(fetchError)
                return
            }
            const existing = new Set()
            for (let i = 0; i < entries.count; i++) {
                const u = entries.get(i).upstream.trim()
                if (u) existing.add(u)
            }
            fetchedModels.clear()
            for (const m of (resp.models || [])) {
                const id = m.upstream || m.id || ""
                if (!id) continue
                fetchedModels.append({
                    upstream: id,
                    contextWindow: Number(m.contextWindow || 0),
                    providerContextWindow: Number(m.providerContextWindow || 0),
                    vision: m.vision === true,
                    audioInput: m.audioInput === true,
                    videoInput: m.videoInput === true,
                    alreadyAdded: existing.has(id),
                    checked: !existing.has(id)
                })
            }
            if (!fetchedModels.count) {
                backend.toast.emit(I18n.t("接口未返回可用的对话模型"))
                return
            }
            fetchModelsPopup.open()
        } catch (err) {
            fetchError = String(err)
            backend.toast.emit(fetchError)
        } finally {
            fetchingModels = false
        }
    }
    function importSelectedFetchedModels() {
        const existing = new Set()
        for (let i = 0; i < entries.count; i++) {
            const u = entries.get(i).upstream.trim()
            if (u) existing.add(u)
        }
        // Remove a single blank placeholder row before importing.
        if (entries.count === 1 && !entries.get(0).upstream.trim()) entries.remove(0)
        let added = 0
        for (let i = 0; i < fetchedModels.count; i++) {
            const item = fetchedModels.get(i)
            if (!item.checked || existing.has(item.upstream)) continue
            entries.append({
                upstream: item.upstream,
                savedUpstream: item.upstream,
                alias: "",
                contextWindowText: item.contextWindow > 0 ? String(item.contextWindow) : "",
                contextWindowAuto: true,
                providerContextWindow: item.providerContextWindow,
                visionValue: item.vision,
                visionAuto: true,
                audioInputValue: item.audioInput,
                audioInputAuto: true,
                videoInputValue: item.videoInput,
                videoInputAuto: true,
                reasoningLevelsJson: JSON.stringify(Reasoning.defaults),
                reasoningLevelsAuto: true,
                reasoningFormat: "openai",
                reasoningFormatAuto: true,
                savedAlias: "",
                applyPatch: true,
                hiddenModel: false
            })
            existing.add(item.upstream)
            added++
        }
        if (!entries.count && !fixedModels) addModel()
        fetchModelsPopup.close()
        if (added > 0) backend.toast.emit(I18n.t("已导入 %1 个模型，请点击保存生效").replace("%1", String(added)))
    }
    ListModel { id: entries }
    ListModel { id: fetchedModels }
    Popup {
        id: fetchModelsPopup
        objectName: "fetchModelsPopup"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(Theme.control(480), parent ? parent.width - 32 : 480)
        height: Math.min(Theme.control(520), parent ? parent.height - 48 : 520)
        padding: 18; modal: true; focus: true
        background: Rectangle { color: Theme.surface; radius: 14; border.color: Theme.line }
        Overlay.modal: Rectangle { color: "#66000000" }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("从官方接口拉取的模型") + " (" + fetchedModels.count + ")"
                    color: Theme.ink; font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
                }
                SettingsAction { glyph: "x"; quiet: true; hint: I18n.t("关闭"); onClicked: fetchModelsPopup.close() }
            }
            InputField {
                id: fetchFilter
                Layout.fillWidth: true
                placeholderText: I18n.t("搜索模型 ID…")
            }
            ListView {
                Layout.fillWidth: true; Layout.fillHeight: true
                clip: true; spacing: 6
                model: fetchedModels
                delegate: Rectangle {
                    required property int index
                    required property string upstream
                    required property bool vision
                    required property bool audioInput
                    required property bool videoInput
                    required property bool alreadyAdded
                    required property bool checked
                    readonly property bool matches: !fetchFilter.text.trim()
                        || upstream.toLowerCase().includes(fetchFilter.text.trim().toLowerCase())
                    visible: matches
                    width: ListView.view.width
                    height: matches ? Math.max(Theme.control(38), rowContent.implicitHeight + 12) : 0
                    radius: 8; color: Theme.sidebar; border.color: Theme.line
                    RowLayout {
                        id: rowContent
                        anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 10; spacing: 8
                        CheckBox {
                            enabled: !alreadyAdded
                            checked: alreadyAdded || parent.parent.checked
                            onToggled: fetchedModels.setProperty(index, "checked", checked)
                        }
                        Text {
                            Layout.fillWidth: true
                            text: upstream + (alreadyAdded ? " · " + I18n.t("已存在") : "")
                            color: alreadyAdded ? Theme.muted : Theme.ink
                            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                            elide: Text.ElideRight
                        }
                        Text {
                            visible: vision || audioInput || videoInput
                            text: [vision ? I18n.t("图") : "", audioInput ? I18n.t("音") : "", videoInput ? I18n.t("视") : ""].filter(Boolean).join("/")
                            color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                SettingsAction {
                    text: I18n.t("全选新增"); quiet: true
                    onClicked: {
                        for (let i = 0; i < fetchedModels.count; i++) {
                            if (!fetchedModels.get(i).alreadyAdded) fetchedModels.setProperty(i, "checked", true)
                        }
                    }
                }
                SettingsAction {
                    text: I18n.t("取消全选"); quiet: true
                    onClicked: {
                        for (let i = 0; i < fetchedModels.count; i++) fetchedModels.setProperty(i, "checked", false)
                    }
                }
                Item { Layout.fillWidth: true }
                SettingsAction { text: I18n.t("取消"); quiet: true; onClicked: fetchModelsPopup.close() }
                SettingsAction { text: I18n.t("导入选中"); primary: true; onClicked: root.importSelectedFetchedModels() }
            }
        }
    }
    ModelReasoningDialog {
        id: reasoningDialog; objectName: root.fixedModels ? "pluginModelReasoning" : "providerModelReasoning"
        onConfirmed: (rowIndex, levelsJson, levelsAuto, format, formatAuto) => entries.set(rowIndex, {reasoningLevelsJson:levelsJson, reasoningLevelsAuto:levelsAuto, reasoningFormat:format, reasoningFormatAuto:formatAuto})
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 7
        SettingsIcon { name: "settings-model-group" }
        Text {
            text: I18n.t("模型")
            color: Theme.ink
            font.family: Theme.fontFamily
            font.weight: Font.DemiBold
            font.pixelSize: Theme.settingsBodySize()
        }
        Rectangle {
            implicitWidth: Math.max(implicitHeight, countLabel.implicitWidth + 12)
            implicitHeight: Theme.control(20)
            radius: height / 2
            color: Theme.accentBg
            Text {
                id: countLabel
                anchors.centerIn: parent
                text: entries.count
                color: Theme.accent
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
            }
        }
        HelpButton { help: I18n.t("一个供应商可以添加多个模型。模型 ID 填服务端名称，别名用于聊天选择和 API 代理服务；别名留空时使用模型 ID。") }
        Item { Layout.fillWidth: true }
        SettingsAction {
            visible: !root.fixedModels && !root.compact
            objectName: "fetchProviderModelsButton"
            text: root.fetchingModels ? I18n.t("拉取中…") : I18n.t("拉取可用模型")
            glyph: "refresh"
            enabled: !root.fetchingModels && root.baseUrl.trim().length > 0
            quiet: true
            onClicked: root.fetchFromOfficial()
        }
        SettingsAction {
            visible: !root.fixedModels
            objectName: "addProviderModelButton"
            text: I18n.t("添加模型")
            glyph: "plus"
            glyphColor: Theme.accent
            textColor: Theme.accent
            quiet: true
            onClicked: {
                root.addingModel()
                root.addModel()
                modelRows.itemAt(entries.count - 1)?.focusId()
            }
        }
    }
    Text {
        visible: !root.compact
        Layout.fillWidth: true
        Layout.topMargin: -7
        wrapMode: Text.Wrap
        text: I18n.t("上下文长度以及图片、音频、视频输入会自动匹配模型，也可手动调整。")
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsMetaSize()
    }

    Repeater {
        id: modelRows
        model: entries
        Rectangle {
            id: modelRow
            required property int index
            required property string upstream
            required property string savedUpstream
            required property string alias
            required property string contextWindowText
            required property bool contextWindowAuto
            required property double providerContextWindow
            required property bool visionValue
            required property bool visionAuto
            required property bool applyPatch
            required property bool hiddenModel
            required property string reasoningLevelsJson
            function focusId() { modelId.forceActiveFocus() }

            Layout.fillWidth: true
            implicitHeight: fields.implicitHeight + 28
            color: Theme.sidebar
            radius: 12
            border.color: Theme.line
            ColumnLayout {
                id: fields
                anchors.fill: parent
                anchors.margins: 14
                spacing: 12
                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= Theme.control(450) ? 3 : 1
                    columnSpacing: 12
                    rowSpacing: 8
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        spacing: 6
                        Text {
                            text: I18n.t("模型 ID")
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize()
                            color: Theme.ink
                        }
                        InputField {
                            id: modelId
                            objectName: "providerModelId_" + modelRow.index
                            readOnly: root.fixedModels
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            text: modelRow.upstream
                            placeholderText: I18n.t("服务端模型 ID")
                            onTextChanged: if (!readOnly && text !== modelRow.upstream)
                                entries.setProperty(modelRow.index, "upstream", text)
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        spacing: 6
                        Text {
                            text: I18n.t("别名")
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize()
                            color: Theme.ink
                        }
                        InputField {
                            objectName: "providerModelAlias_" + modelRow.index
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            text: modelRow.alias
                            placeholderText: I18n.t("与模型 ID 相同")
                            onTextChanged: if (text !== modelRow.alias)
                                entries.setProperty(modelRow.index, "alias", text)
                        }
                    }
                    RowLayout {
                        Layout.alignment: Qt.AlignRight | Qt.AlignBottom
                        spacing: 3
                        SettingsAction {
                            visible: !root.compact
                            objectName: (root.fixedModels ? "pluginModelSettings_" : "providerModelSettings_") + modelRow.index
                            glyph: "sliders"
                            implicitWidth: Theme.control(34)
                            quiet: true
                            hint: I18n.t("模型思考档位")
                            Accessible.name: hint
                            onClicked: reasoningDialog.edit(modelRow.index, modelRow.alias || modelRow.upstream,
                                modelRow.reasoningLevelsJson, entries.get(modelRow.index), root.providerId, root.api)
                        }
                        SettingsAction {
                            visible: !root.fixedModels
                            glyph: "trash"
                            implicitWidth: Theme.control(34)
                            quiet: true
                            enabled: entries.count > 1
                            hint: I18n.t("移除模型")
                            Accessible.name: hint
                            glyphColor: hovered ? Theme.danger : Theme.muted
                            onClicked: entries.remove(modelRow.index)
                        }
                    }
                }
                CheckBox {
                    visible: !root.compact
                    objectName: "providerApplyPatch_" + modelRow.index
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                    text: I18n.t("应用补丁")
                    checked: modelRow.applyPatch
                    onToggled: entries.setProperty(modelRow.index, "applyPatch", checked)
                }
                ModelOptions {
                    visible: !root.compact
                    prefix: root.fixedModels ? "plugin" : "provider"
                    providerId: root.savedRoute ? root.providerId : ""
                    row: modelRow
                    onFieldEdited: (name, value) => entries.setProperty(modelRow.index, name, value)
                }
            }
        }
    }
}
