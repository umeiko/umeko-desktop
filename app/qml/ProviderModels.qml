import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning

ColumnLayout {
    id: root
    spacing: 10
    property int count: entries.count
    property bool fixedModels: false
    property bool compact: false
    // Saved provider used to show detection results in the gear dialog.
    property string providerId: ""
    property string api: ""
    function load(models) {
        entries.clear()
        models.forEach(m => entries.append({upstream:m.upstream, alias:m.alias || "", contextWindowText:String(m.contextWindow || ""), contextWindowAuto:m.contextWindowAuto !== false, providerContextWindow:Number(m.providerContextWindow || 0), visionValue:m.vision === true, visionAuto:m.visionAuto !== false, reasoningLevelsJson:JSON.stringify(m.reasoningLevels || Reasoning.defaults), reasoningLevelsAuto:m.reasoningLevelsAuto === true || m.reasoningLevels === undefined, reasoningFormat:m.reasoningFormat || "openai", reasoningFormatAuto:m.reasoningFormatAuto !== false, savedAlias:m.alias || "", hiddenModel:m.hidden === true}))
        if (!entries.count && !fixedModels) addModel()
    }
    function addModel() { entries.append({upstream:"", alias:"", contextWindowText:"", contextWindowAuto:true, providerContextWindow:0, visionValue:false, visionAuto:true, reasoningLevelsJson:JSON.stringify(Reasoning.defaults), reasoningLevelsAuto:true, reasoningFormat:"openai", reasoningFormatAuto:true, savedAlias:"", hiddenModel:false}) }
    function json() {
        let rows = []
        for(let i = 0; i < entries.count; i++) {
            let item = entries.get(i)
            rows.push({upstream:item.upstream, alias:item.alias, contextWindow:item.contextWindowText, contextWindowAuto:item.contextWindowAuto, vision:item.visionValue, visionAuto:item.visionAuto, reasoningLevels:JSON.parse(item.reasoningLevelsJson), reasoningLevelsAuto:item.reasoningLevelsAuto, reasoningFormat:item.reasoningFormat, reasoningFormatAuto:item.reasoningFormatAuto, hidden:item.hiddenModel})
        }
        return JSON.stringify(rows)
    }
    ListModel { id: entries }
    ModelReasoningDialog {
        id: reasoningDialog; objectName: root.fixedModels ? "pluginModelReasoning" : "providerModelReasoning"
        onConfirmed: (rowIndex, levelsJson, levelsAuto, format, formatAuto) => entries.set(rowIndex, {reasoningLevelsJson:levelsJson, reasoningLevelsAuto:levelsAuto, reasoningFormat:format, reasoningFormatAuto:formatAuto})
    }
    RowLayout {
        Layout.fillWidth: true
        Text { font.family: Theme.fontFamily; text: I18n.t("模型"); color: Theme.ink; font.pixelSize: Theme.font(12, visible) }
        Text { font.family: Theme.fontFamily; text: entries.count.toString(); color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
        HelpButton { help: I18n.t("一个供应商可以添加多个模型。模型 ID 填服务端名称，别名用于聊天选择和 API 代理服务；别名留空时使用模型 ID。") }
        Item { Layout.fillWidth: true }
        ActionButton { visible: !root.fixedModels; objectName: "addProviderModelButton"; text: I18n.t("添加模型"); glyph: "plus"; quiet: true; onClicked: root.addModel() }
    }
    RowLayout {
        Layout.fillWidth: true; spacing: 12
        Text { font.family: Theme.fontFamily; text: I18n.t("模型 ID"); color: Theme.muted; font.pixelSize: Theme.font(10, visible); Layout.fillWidth: true; Layout.preferredWidth: 1 }
        Text { font.family: Theme.fontFamily; text: I18n.t("别名"); color: Theme.muted; font.pixelSize: Theme.font(10, visible); Layout.fillWidth: true; Layout.preferredWidth: 1 }
        Item { Layout.preferredWidth: root.compact ? 38 : 82 }
    }
    Repeater {
        model: entries
        ColumnLayout {
            id: modelRow
            required property int index
            required property string upstream
            required property string alias
            required property string contextWindowText
            required property bool contextWindowAuto
            required property double providerContextWindow
            required property bool visionValue
            required property bool visionAuto
            required property bool hiddenModel
            required property string reasoningLevelsJson
            Layout.fillWidth: true; spacing: 4
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                InputField {
                    objectName: "providerModelId_" + index
                    readOnly: root.fixedModels; Layout.fillWidth: true; Layout.preferredWidth: 1
                    text: modelRow.upstream; placeholderText: I18n.t("服务端模型 ID")
                    onTextChanged: if (!readOnly && text !== modelRow.upstream)
                        entries.setProperty(index, "upstream", text)
                }
                InputField {
                    objectName: "providerModelAlias_" + index
                    Layout.fillWidth: true; Layout.preferredWidth: 1
                    text: modelRow.alias; placeholderText: I18n.t("与模型 ID 相同")
                    onTextChanged: if (text !== modelRow.alias)
                        entries.setProperty(index, "alias", text)
                }
                ActionButton { visible: !root.compact; objectName: (root.fixedModels ? "pluginModelSettings_" : "providerModelSettings_") + index; glyph: "settings"; Layout.preferredWidth: Theme.control(34); quiet: true; hint: I18n.t("模型思考档位"); Accessible.name: hint; onClicked: reasoningDialog.edit(index, alias || upstream, reasoningLevelsJson, entries.get(index), root.providerId, root.api) }
                ActionButton { visible: !root.fixedModels; glyph: "trash"; width: Theme.control(32); quiet: true; enabled: entries.count > 1; onClicked: entries.remove(index) }
            }
            RowLayout {
                visible: !root.compact; Layout.fillWidth: true; spacing: 8
                Text { font.family: Theme.fontFamily; text: I18n.t("上下文长度"); color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                HelpButton { help: I18n.t("自动优先使用供应商提供的上下文长度；未提供时按原始模型名匹配，未知名称使用 128000 token。输入整数、256K 或 1M 可自定义；K=1024，M=1048576。供应商上限为只读信息，可在模型映射中刷新。") }
                ContextWindowField {
                    id: providerContext
                    objectName: "providerContext_" + index
                    Layout.preferredWidth: 190; Layout.fillWidth: false
                    modelName: upstream; customText: contextWindowText; automatic: contextWindowAuto; providerTokens: providerContextWindow
                    onEdited: (value, automatic) => { entries.setProperty(index, "contextWindowText", value); entries.setProperty(index, "contextWindowAuto", automatic) }
                }
                VisionField {
                    objectName: "providerVision_" + index
                    Layout.leftMargin: 12; Layout.preferredWidth: 190; Layout.fillWidth: false
                    modelName: upstream; visionEnabled: visionValue; automatic: visionAuto
                    onEdited: (value, automatic) => { entries.setProperty(index, "visionValue", value); entries.setProperty(index, "visionAuto", automatic) }
                }
                Item { Layout.fillWidth: true }
                CheckBox {
                    objectName: (root.fixedModels ? "pluginModelHidden_" : "providerModelHidden_") + index
                    text: I18n.t("隐藏模型")
                    checked: modelRow.hiddenModel
                    onToggled: entries.setProperty(index, "hiddenModel", checked)
                }
            }
        }
    }
}
