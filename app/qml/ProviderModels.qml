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
    property string api: ""
    function load(models) {
        entries.clear()
        models.forEach(m => entries.append({upstream:m.upstream, savedUpstream:m.upstream, alias:m.alias || "", contextWindowText:String(m.contextWindow || ""), contextWindowAuto:m.contextWindowAuto !== false, providerContextWindow:Number(m.providerContextWindow || 0), visionValue:m.vision === true, visionAuto:m.visionAuto !== false, reasoningLevelsJson:JSON.stringify(m.reasoningLevels || Reasoning.defaults), reasoningLevelsAuto:m.reasoningLevelsAuto === true || m.reasoningLevels === undefined, reasoningFormat:m.reasoningFormat || "openai", reasoningFormatAuto:m.reasoningFormatAuto !== false, savedAlias:m.alias || "", hiddenModel:m.hidden === true}))
        if (!entries.count && !fixedModels) addModel()
    }
    function addModel() { entries.append({upstream:"", savedUpstream:"", alias:"", contextWindowText:"", contextWindowAuto:true, providerContextWindow:0, visionValue:false, visionAuto:true, reasoningLevelsJson:JSON.stringify(Reasoning.defaults), reasoningLevelsAuto:true, reasoningFormat:"openai", reasoningFormatAuto:true, savedAlias:"", hiddenModel:false}) }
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
        spacing: 7
        SettingsIcon { name: "settings-model-group" }
        Text {
            text: I18n.t("模型")
            color: Theme.ink
            font.family: Theme.fontFamily
            font.weight: Font.DemiBold
            font.pixelSize: Theme.font(14)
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
                font.pixelSize: Theme.font(11)
            }
        }
        HelpButton { help: I18n.t("一个供应商可以添加多个模型。模型 ID 填服务端名称，别名用于聊天选择和 API 代理服务；别名留空时使用模型 ID。") }
        Item { Layout.fillWidth: true }
        ActionButton {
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
        text: I18n.t("上下文长度和图片输入会自动匹配模型，也可手动调整。")
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(11)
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
                            font.pixelSize: Theme.font(12)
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
                            font.pixelSize: Theme.font(12)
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
                        ActionButton {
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
                        ActionButton {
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
                ModelOptions {
                    visible: !root.compact
                    prefix: root.fixedModels ? "plugin" : "provider"
                    row: modelRow
                    onFieldEdited: (name, value) => entries.setProperty(modelRow.index, name, value)
                }
            }
        }
    }
}
