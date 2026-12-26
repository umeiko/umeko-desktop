import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning

Item {
    id: root
    required property Popup popup
    clip: true
    property real heightLimit: 470
    property var sideChat: null
    property var scopedModel: null
    property bool compactionMode: false
    property bool allowModelGroup: true
    property bool showUnknownConfigHint: true
    signal modelRequested(string provider, string alias)
    signal effortRequested(string effort)
    signal groupRequested()
    signal configure()
    signal configureReasoning(string provider, string alias)
    // Gate heavy provider/reasoning bindings when the popup is closed so
    // session switches do zero work for hidden popups in Main/Side/Subagent.
    readonly property bool active: root.popup.visible || root.popup.desiredOpen
    readonly property bool externalPiMode: !root.sideChat && root.scopedModel === null && backend.activeExternalPi === true
    readonly property var selection: sideChat ? sideChat.state.model : scopedModel
    readonly property string selectedProvider: selection ? selection.provider : backend.modelSelection.provider
    readonly property string selectedModel: selection ? selection.alias : backend.modelSelection.model
    readonly property bool groupSelected: selection ? !!selection.group : backend.modelGroupSelected === true
    readonly property string currentEffort: selection ? selection.effort || "off" : backend.reasoningEffort
    function setEffort(value) {
        if (scopedModel !== null) effortRequested(value)
        else (sideChat || backend).setReasoningEffort(value)
    }
    readonly property var reasoningSettings: {
        if (!root.active || root.compactionMode) return ({})
        backend.reasoningDetectionState
        return typeof backend.modelReasoningSettings === "function"
            ? backend.modelReasoningSettings(root.selectedProvider || "", root.selectedModel || "") || ({}) : ({})
    }
    readonly property var formatDetection: reasoningSettings.reasoningFormatDetection || ({})
    readonly property bool offUnsupported: (selection ? formatDetection.offSupported : backend.reasoningOffSupported) === false
    readonly property bool defaultReasoning: reasoningSettings.reasoningFormatAuto !== false
        && !offUnsupported && reasoningSettings.reasoningFormat === "openai"
    readonly property bool switchOnly: Reasoning.isSwitchOnly(reasoningSettings.reasoningFormat)
    readonly property bool unknownReasoning: root.showUnknownConfigHint && root.active && !root.externalPiMode && !root.groupSelected && !root.compactionMode
        && root.selectedProvider !== "" && root.selectedModel !== ""
        && reasoningControls.levels.length === 1
        && (reasoningSettings.states ? reasoningSettings.states.levels === "unknown"
            : (!root.selection && backend.reasoningDetectionState === "unknown"))
    function effortLabel(value) {
        if (value === "off") return defaultReasoning ? I18n.t("默认") : I18n.reasoningLabel("关闭")
        return switchOnly ? I18n.reasoningLabel("开启") : Reasoning.label(value)
    }
    readonly property string reasoningEffectHint: {
        if (!root.active) return ""
        const row = reasoningSettings
        if (!row.states) return ""
        if (root.unknownReasoning) return ""
        const levels = row.reasoningDetection || {}, format = formatDetection
        const levelText = row.reasoningLevelsAuto === false ? I18n.t("档位手动设置")
            : I18n.t(Reasoning.detectedStatus(levels, format))
        const formatText = row.reasoningFormatAuto === false ? I18n.t("开关手动设置")
            : format.state === "known" ? I18n.t("开关已识别") : I18n.t("开关未识别")
        return levelText + " · " + formatText
    }
    implicitHeight: Math.max(220, Math.min(470, heightLimit, modelList.contentHeight
        + (root.compactionMode ? 137 + inheritChoice.height + compactionHint.implicitHeight + 2 * popupLayout.spacing : root.groupSelected ? 137 : 222)
        + (unknownConfigHint.visible ? unknownConfigHint.implicitHeight + reasoningControls.spacing + 3 : 0)
        + (effectHint.visible ? effectHint.implicitHeight + reasoningControls.spacing + 3 : 0)
        + (offNote.visible ? offNote.implicitHeight + reasoningControls.spacing + 3 : 0)))
    function resetSearch() {
        modelSearch.clear()
        if (compactionMode) modelList.positionViewAtBeginning()
    }
    function focusSearch() {
        modelSearch.forceActiveFocus()
    }
    component ModelChoice: Rectangle {
        id: choice
        required property string title
        property string subtitle: ""
        property bool matches: true
        property bool selected: false
        signal chosen()
        Accessible.role: Accessible.Button
        Accessible.name: title
        Accessible.description: subtitle
        Accessible.onPressAction: chosen()
        height: matches ? 44 : 0
        visible: matches
        radius: 7
        color: modelMouse.containsMouse ? Theme.hover : selected ? Theme.accentBg : "transparent"
        Column {
            x: 11; width: parent.width - 44; anchors.verticalCenter: parent.verticalCenter; spacing: 3
            Text {
                text: choice.title; width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible); color: Theme.ink
            }
            Text {
                text: choice.subtitle; visible: text.length > 0; width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(9, visible); color: Theme.muted
            }
        }
        Glyph {
            anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
            name: "check"; width: Theme.icon(15); height: Theme.icon(15); visible: choice.selected
        }
        MouseArea {
            id: modelMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
            onClicked: choice.chosen()
        }
    }
    ColumnLayout {
        id: popupLayout
        width: root.popup.expandedWidth - root.popup.padding * 2; height: root.popup.expandedHeight - root.popup.padding * 2; spacing: 10
        opacity: root.popup.contentOpacity
        InputField { id: modelSearch; objectName: "modelSearch"; Layout.fillWidth: true; placeholderText: I18n.t("搜索供应商或模型…"); height: 39 }
        ModelChoice {
            id: inheritChoice
            objectName: "followChatCompactionModel"
            Layout.fillWidth: true
            matches: root.compactionMode
            title: I18n.t("跟随主会话")
            selected: root.compactionMode && !root.selectedModel
            onChosen: { root.popup.close(); root.modelRequested("", "") }
        }
        ListView {
            id: modelList; objectName: "modelOptionsList"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 9
            model: !root.active ? []
                : root.externalPiMode
                    ? backend.activeExternalPiModels
                    : (backend.modelPickerProviders || backend.config.providers).filter(p =>
                        !p.generationOnly && !["image", "speech", "video", "transcription"].includes(p.api))
                        .map(p => ({id: p.id, name: p.name, models: p.models.filter(m => m.hidden !== true)}))
                        .filter(p => p.models.length > 0)
            ScrollBar.vertical: ScrollBar {}
            delegate: Column {
                required property var modelData
                width: modelList.width; spacing: 3
                property var provider: modelData
                Text { font.family: Theme.fontFamily; x: 9; topPadding: 5; bottomPadding: 7; text: provider.name + "  ·  " + I18n.modelCount(provider.models.length); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
                Repeater {
                    model: provider.models
                    ModelChoice {
                        required property var modelData
                        objectName: "modelOption_" + provider.id + "_" + modelData.alias
                        width: modelList.width
                        title: modelData.alias
                        subtitle: modelData.upstream
                        matches: (provider.name + " " + title + " " + subtitle).toLowerCase().includes(modelSearch.text.toLowerCase())
                        selected: !root.groupSelected && root.selectedProvider === provider.id && root.selectedModel === modelData.alias
                        onChosen: {
                            const providerId = provider.id, alias = modelData.alias
                            root.popup.close()
                            if (root.scopedModel !== null) root.modelRequested(providerId, alias)
                            else (root.sideChat || backend).selectModel(providerId, alias)
                        }
                    }
                }
            }
            footer: ModelChoice {
                objectName: "modelGroupOption"
                width: modelList.width
                title: I18n.t(root.sideChat ? "使用主会话模型" : "模型组")
                matches: !root.externalPiMode && (root.sideChat ? !!root.selection.overridden : root.allowModelGroup
                    && backend.modelGroupReady === true
                    && (title + " 模型组 Model group").toLowerCase().includes(modelSearch.text.trim().toLowerCase()))
                selected: !root.sideChat && root.groupSelected
                onChosen: {
                    root.popup.close()
                    if (root.sideChat) root.sideChat.inheritModel()
                    else if (root.scopedModel !== null) root.groupRequested()
                    else backend.selectModelGroup()
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
        Text {
            id: compactionHint
            visible: root.compactionMode
            Layout.fillWidth: true; Layout.leftMargin: 6; Layout.rightMargin: 6
            text: I18n.t("仅限当前会话。待压缩的历史消息会发送给所选模型。")
            wrapMode: Text.Wrap; color: Theme.muted
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible)
        }
        ColumnLayout {
            id: reasoningControls
            objectName: "reasoningControls"
            visible: !root.groupSelected && !root.compactionMode
            Layout.fillWidth: true; spacing: 3
            readonly property var levels: ["off", ...(root.selection ? root.selection.levels || [] : backend.reasoningLevels)]
            RowLayout {
                Layout.fillWidth: true
                Text { text: I18n.t("思考强度"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
                Item { Layout.fillWidth: true }
                Text {
                    objectName: "reasoningSelectedLabel"
                    text: root.effortLabel(root.currentEffort); textFormat: Text.PlainText
                    Accessible.role: Accessible.StaticText; Accessible.name: text
                    color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    Layout.maximumWidth: reasoningControls.width * 0.6; elide: Text.ElideRight
                }
            }
            Slider {
                id: effortSlider; objectName: "reasoningEffortSlider"
                Layout.fillWidth: true
                implicitHeight: Theme.control(36); padding: 0
                readonly property real travel: Math.max(0, availableWidth - handle.width)
                readonly property real handleCenter: leftPadding + handle.width / 2 + visualPosition * travel
                from: 0; to: Math.max(1, reasoningControls.levels.length - 1)
                stepSize: 1; snapMode: Slider.SnapAlways
                enabled: reasoningControls.levels.length > 1
                value: Math.max(0, reasoningControls.levels.indexOf(root.currentEffort))
                Accessible.name: I18n.t("思考强度")
                onMoved: root.setEffort(reasoningControls.levels[Math.round(value)])
                // Assistive tools set value directly. Wait for range and value bindings to settle.
                onValueChanged: if (root.popup.opened) Qt.callLater(applyAccessibleValue)
                function applyAccessibleValue() {
                    const levels = reasoningControls.levels
                    const index = Math.round(value)
                    if (root.popup.opened && enabled && index >= 0 && index < levels.length
                            && index !== Math.max(0, levels.indexOf(root.currentEffort)))
                        root.setEffort(levels[index])
                }
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Home || event.key === Qt.Key_End) {
                        root.setEffort(reasoningControls.levels[event.key === Qt.Key_Home ? 0 : reasoningControls.levels.length - 1])
                        event.accepted = true
                    }
                }
                background: Rectangle {
                    x: 0; y: (effortSlider.height - height) / 2
                    width: effortSlider.width; height: Theme.control(24); radius: height / 2
                    color: Theme.line; antialiasing: true
                    Rectangle {
                        width: effortSlider.enabled && effortSlider.value > effortSlider.from ? effortSlider.handleCenter : 0
                        height: parent.height
                        topLeftRadius: height / 2; bottomLeftRadius: height / 2
                        topRightRadius: 0; bottomRightRadius: 0
                        color: Theme.accent; antialiasing: true
                    }
                    Repeater {
                        model: reasoningControls.levels
                        Rectangle {
                            required property int index
                            width: 4; height: 4; radius: width / 2; antialiasing: true
                            x: effortSlider.leftPadding + effortSlider.handle.width / 2 + (reasoningControls.levels.length > 1 ? index / (reasoningControls.levels.length - 1) : 0) * effortSlider.travel - width / 2
                            anchors.verticalCenter: parent.verticalCenter
                            color: index <= effortSlider.value && effortSlider.enabled ? "#65ffffff" : Theme.muted
                            opacity: index <= effortSlider.value && effortSlider.enabled ? 1 : 0.45
                        }
                    }
                }
                handle: Rectangle {
                    x: effortSlider.leftPadding + effortSlider.visualPosition * effortSlider.travel
                    y: (effortSlider.height - height) / 2
                    implicitWidth: Theme.control(32); implicitHeight: implicitWidth; radius: width / 2
                    color: "white"; border.color: "#26000000"; border.width: 1; antialiasing: true
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Text { text: root.effortLabel("off"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10) }
                Item { Layout.fillWidth: true }
                Text { text: reasoningControls.levels.length > 1 ? root.effortLabel(reasoningControls.levels[reasoningControls.levels.length - 1]) : ""; textFormat: Text.PlainText; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); Layout.maximumWidth: reasoningControls.width * 0.6; elide: Text.ElideRight }
            }
            Rectangle {
                id: unknownConfigHint; objectName: "reasoningUnknownConfigHint"
                visible: root.unknownReasoning
                Layout.fillWidth: true; Layout.topMargin: 3
                implicitHeight: unknownHintText.implicitHeight + 8; radius: 6
                color: unknownHintMouse.containsMouse ? Theme.hover : "transparent"
                Accessible.role: Accessible.Button
                Accessible.name: unknownHintText.text
                Accessible.onPressAction: {
                    root.popup.close()
                    root.configureReasoning(root.selectedProvider, root.selectedModel)
                }
                Text {
                    id: unknownHintText
                    anchors.verticalCenter: parent.verticalCenter; anchors.left: parent.left; anchors.right: parent.right
                    anchors.leftMargin: 4; anchors.rightMargin: 4
                    text: (root.reasoningSettings.reasoningDetection && root.reasoningSettings.reasoningDetection.observedThinking === true)
                        ? I18n.t("检测到思考输出 · 去配置") : I18n.t("未识别思考参数 · 去配置")
                    textFormat: Text.PlainText
                    color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                    elide: Text.ElideRight
                }
                MouseArea {
                    id: unknownHintMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        root.popup.close()
                        root.configureReasoning(root.selectedProvider, root.selectedModel)
                    }
                }
            }
            Text {
                id: effectHint; objectName: "reasoningEffectHint"
                visible: text !== ""
                text: root.reasoningEffectHint; textFormat: Text.PlainText
                Layout.fillWidth: true; Layout.topMargin: 3; wrapMode: Text.Wrap
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
            }
            Text {
                id: offNote; objectName: "reasoningOffNote"
                visible: root.offUnsupported
                text: I18n.t("本次未找到可关闭思考的方式")
                Layout.fillWidth: true; Layout.topMargin: 3; wrapMode: Text.Wrap
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
            }
        }
        RowLayout {
            visible: root.externalPiMode
            Layout.fillWidth: true; spacing: 6
            ActionButton {
                objectName: "refreshExternalPiModelsButton"
                Layout.fillWidth: true
                text: I18n.t("刷新外部模型")
                onClicked: backend.refreshActiveExternalPiModels()
            }
            ActionButton {
                objectName: "popupExternalPiLoginButton"
                Layout.fillWidth: true
                text: I18n.t("终端登录 /login")
                onClicked: { root.popup.close(); backend.openExternalPiLogin() }
            }
        }
        ActionButton {
            id: manageProviders; objectName: "manageProvidersButton"
            visible: !root.externalPiMode
            text: I18n.t("管理供应商与模型"); quiet: true; Layout.fillWidth: true
            contentItem: Item {
                Row {
                    anchors.centerIn: parent; spacing: 8
                    Glyph {
                        id: providersIcon; name: "providers-stack"
                        width: Theme.icon(51); height: Theme.icon(17); anchors.verticalCenter: parent.verticalCenter
                        color: manageProviders.interactionHovered ? Theme.accent : Theme.muted
                    }
                    Text {
                        text: manageProviders.text; textFormat: Text.PlainText
                        width: Math.min(implicitWidth, Math.max(0, manageProviders.availableWidth - providersIcon.width - 8))
                        anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.ink
                    }
                }
            }
            onClicked: { root.popup.close(); root.configure() }
        }
    }
}
