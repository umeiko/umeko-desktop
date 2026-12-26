import QtQuick
import "ReasoningLevels.js" as Reasoning

ActionButton {
    id: modelButton
    objectName: "modelSelector"
    quiet: true
    height: Theme.control(31)
    property var sideModel: null
    property bool compact: false
    readonly property bool groupSelected: sideModel ? !!sideModel.group : backend.modelGroupSelected
    readonly property string selectedProvider: sideModel ? (sideModel.provider || "") : backend.modelSelection.provider
    readonly property string reasoningEffort: sideModel ? (sideModel.effort || "off") : backend.reasoningEffort
    readonly property string reasoningFormat: sideModel ? (sideModel.format || "openai") : backend.reasoningFormat
    readonly property bool externalPiMode: !sideModel && backend.activeExternalPi === true
    readonly property string providerName: {
        if (externalPiMode) return selectedProvider || I18n.t("外部 Pi")
        if (groupSelected) return I18n.t("模型组")
        const name = backend.providerNames[selectedProvider]
        return name !== undefined ? name : I18n.t("选择供应商")
    }
    readonly property string modelName: groupSelected ? "" : (sideModel ? (sideModel.alias || "") : (backend.modelSelection.model || (externalPiMode ? I18n.t("默认模型") : "")))
    readonly property string effort: !compact && !groupSelected && reasoningEffort !== "off"
        ? "· " + (Reasoning.isSwitchOnly(reasoningFormat)
            ? I18n.reasoningLabel("开启") : Reasoning.label(reasoningEffort)) : ""
    readonly property real nonTextWidth: 20 + Theme.icon(12) + modelRow.spacing
    readonly property real separatorWidth: slashMetrics.advanceWidth + 2 * modelRow.spacing
    readonly property real preferredModelWidth: Math.min(modelMetrics.advanceWidth, Theme.control(135))
    readonly property real minimumWidth: nonTextWidth
        + Math.min(modelName.length ? modelMetrics.advanceWidth : providerMetrics.advanceWidth, Theme.control(32))
    readonly property real naturalWidth: nonTextWidth
        + (compact && modelName.length ? preferredModelWidth : providerMetrics.advanceWidth
            + (modelName.length ? separatorWidth + preferredModelWidth : 0))
        + (effort.length ? effortMetrics.advanceWidth + modelRow.spacing : 0)
    readonly property real namesWidth: Math.max(0, width - nonTextWidth
        - (effortBadge.visible ? effortMetrics.advanceWidth + modelRow.spacing : 0))
    readonly property bool showProvider: !modelName.length || (!compact
        && namesWidth >= Math.min(providerMetrics.advanceWidth, Theme.control(48))
            + Math.min(modelMetrics.advanceWidth, Theme.control(90)) + separatorWidth)
    readonly property real providerWidth: Math.min(providerMetrics.advanceWidth, modelName.length
        ? Math.max(Math.min(providerMetrics.advanceWidth, Theme.control(48)), namesWidth - preferredModelWidth - separatorWidth)
        : namesWidth)
    property bool chooserVisible: false
    readonly property string accessibleLabel: providerName + (modelName.length ? " / " + modelName : "") + (effort.length ? " " + effort : "")
    hint: chooserVisible ? "" : accessibleLabel
    Accessible.name: accessibleLabel
    TextMetrics { renderType: Text.QtRendering; id: providerMetrics; text: modelButton.providerName; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    TextMetrics { renderType: Text.QtRendering; id: modelMetrics; text: modelButton.modelName; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    TextMetrics { renderType: Text.QtRendering; id: slashMetrics; text: "/"; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    TextMetrics { renderType: Text.QtRendering; id: effortMetrics; text: modelButton.effort; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
    contentItem: Item { clip: true; Row {
        id: modelRow; objectName: "composerModelLabels"; spacing: 7; anchors.verticalCenter: parent.verticalCenter; x: 10
        Text { id: providerText; objectName: "composerProviderName"; visible: modelButton.showProvider; width: modelButton.providerWidth; text: modelButton.providerName; textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
        Text { visible: providerText.visible && modelButton.modelName.length > 0; width: slashMetrics.advanceWidth; text: "/"; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); color: Theme.muted; anchors.verticalCenter: parent.verticalCenter }
        Text {
            objectName: "composerModelName"
            visible: modelButton.modelName.length > 0
            width: Math.min(modelMetrics.advanceWidth, Math.max(0, modelButton.namesWidth
                - (providerText.visible ? providerText.width + modelButton.separatorWidth : 0)))
            text: modelButton.modelName; textFormat: Text.PlainText; elide: Text.ElideRight
            color: providerText.visible ? Theme.muted : Theme.ink
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
            anchors.verticalCenter: parent.verticalCenter
        }
        Text { id: effortBadge; objectName: "reasoningEffortBadge"; width: effortMetrics.advanceWidth; visible: modelButton.effort.length > 0 && modelButton.width >= effortMetrics.advanceWidth + Theme.icon(12) + Theme.control(36) + 34; text: modelButton.effort; color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); anchors.verticalCenter: parent.verticalCenter }
        Glyph { objectName: "composerModelChevron"; name: "chevron-down"; width: Theme.icon(12); height: Theme.icon(12); anchors.verticalCenter: parent.verticalCenter }
    } }
}
