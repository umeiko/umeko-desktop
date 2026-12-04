import QtQuick
import "ReasoningLevels.js" as Reasoning

ActionButton {
    id: modelButton
    objectName: "modelSelector"
    quiet: true
    height: Theme.control(31)
    property var sideModel: null
    property bool compact: false
    readonly property bool useDshModels: !sideModel && backend.sessionBackend === "dsh" && backend.dshOwnConfig === true
    readonly property bool groupSelected: sideModel ? !!sideModel.group : backend.modelGroupSelected
    readonly property string selectedProvider: sideModel ? sideModel.provider : backend.config.selectedProvider
    readonly property string reasoningEffort: sideModel ? sideModel.effort : backend.reasoningEffort
    readonly property string reasoningFormat: sideModel ? sideModel.format : backend.reasoningFormat
    readonly property string providerName: { if (useDshModels) return I18n.t(backend.dshProviderName); if (groupSelected) return I18n.t("模型组"); const p = backend.config.providers.find(p => p.id === selectedProvider); return p ? p.name : I18n.t("选择供应商") }
    readonly property string modelName: useDshModels ? I18n.t(backend.dshModelName) : groupSelected ? "" : (sideModel ? sideModel.alias : backend.config.selectedModel)
    readonly property string effort: !compact && !groupSelected && reasoningEffort !== "off"
        ? "· " + (!useDshModels && Reasoning.isSwitchOnly(reasoningFormat)
            ? I18n.reasoningLabel("开启") : Reasoning.label(reasoningEffort)) : ""
    readonly property real naturalWidth: compact ? compactMetrics.advanceWidth + Theme.icon(12) + 27 : providerMetrics.advanceWidth + (modelName.length ? slashMetrics.advanceWidth + Math.min(modelMetrics.advanceWidth, Theme.control(135)) + 14 : 0) + (effort.length ? effortMetrics.advanceWidth + 7 : 0) + Theme.icon(12) + 27
    readonly property real namesWidth: Math.max(0, width - 20 - Theme.icon(12) - 7 - (effortBadge.visible ? effortMetrics.advanceWidth + 7 : 0))
    readonly property bool showProvider: !modelName.length || namesWidth >= Math.min(providerMetrics.advanceWidth, Theme.control(48)) + Math.min(modelMetrics.advanceWidth, Theme.control(90)) + slashMetrics.advanceWidth + 14
    readonly property real providerWidth: Math.min(providerMetrics.advanceWidth, modelName.length ? Math.max(Math.min(providerMetrics.advanceWidth, Theme.control(48)), namesWidth - Math.min(modelMetrics.advanceWidth, Theme.control(135)) - slashMetrics.advanceWidth - 14) : namesWidth)
    hint: (!sideModel && backend.sessionBackend === "dsh" ? "DeepSeek Harness · " : "") + providerName + (modelName.length ? " / " + modelName : "") + (effort.length ? " " + effort : "")
    Accessible.name: compact ? "Models" : hint
    TextMetrics { id: compactMetrics; text: "Models"; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    TextMetrics { renderType: Text.QtRendering; id: providerMetrics; text: modelButton.providerName; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    TextMetrics { renderType: Text.QtRendering; id: modelMetrics; text: modelButton.modelName; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    TextMetrics { renderType: Text.QtRendering; id: slashMetrics; text: "/"; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    TextMetrics { renderType: Text.QtRendering; id: effortMetrics; text: modelButton.effort; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    contentItem: Item { clip: true; Row {
        id: modelRow; objectName: "composerModelLabels"; spacing: 7; anchors.verticalCenter: parent.verticalCenter; x: 10
        Text { id: providerText; objectName: "composerProviderName"; visible: modelButton.compact || modelButton.showProvider; width: modelButton.compact ? Math.min(compactMetrics.advanceWidth, modelButton.namesWidth) : modelButton.providerWidth; text: modelButton.compact ? "Models" : modelButton.providerName; textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
        Text { visible: !modelButton.compact && providerText.visible && modelButton.modelName.length > 0; width: slashMetrics.advanceWidth; text: "/"; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); color: Theme.muted; anchors.verticalCenter: parent.verticalCenter }
        Text { objectName: "composerModelName"; visible: !modelButton.compact && modelButton.modelName.length > 0; width: Math.min(modelMetrics.advanceWidth, Math.max(0, modelButton.namesWidth - (providerText.visible ? providerText.width + slashMetrics.advanceWidth + 14 : 0))); text: modelButton.modelName; textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
        Text { id: effortBadge; objectName: "reasoningEffortBadge"; width: effortMetrics.advanceWidth; visible: modelButton.effort.length > 0 && modelButton.width >= effortMetrics.advanceWidth + Theme.icon(12) + Theme.control(36) + 34; text: modelButton.effort; color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
        Glyph { objectName: "composerModelChevron"; name: "chevron-down"; width: Theme.icon(12); height: Theme.icon(12); anchors.verticalCenter: parent.verticalCenter }
    } }
}
