import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning

AnchoredPidPopup {
    id: root
    objectName: "modelPopup"
    property real heightLimit: 470
    property var sideChat: null
    readonly property var sideModel: sideChat ? sideChat.state.model : null
    readonly property string selectedProvider: sideModel ? sideModel.provider : backend.config.selectedProvider
    readonly property string selectedModel: sideModel ? sideModel.alias : backend.config.selectedModel
    readonly property bool groupSelected: sideModel ? !!sideModel.group : backend.modelGroupSelected === true
    readonly property string currentEffort: sideModel ? sideModel.effort : backend.reasoningEffort
    function setEffort(value) { (sideChat || backend).setReasoningEffort(value) }
    readonly property bool useDshModels: !sideChat && backend.sessionBackend === "dsh" && backend.dshOwnConfig === true
    readonly property bool hasDshPath: backend.dshRuntime ? String(backend.dshRuntime.path || backend.dshRuntime.resolvedPath || "").trim().length > 0 : false
    readonly property var reasoningSettings: {
        backend.reasoningDetectionState
        return typeof backend.modelReasoningSettings === "function"
            ? backend.modelReasoningSettings(root.selectedProvider || "", root.selectedModel || "") || ({}) : ({})
    }
    readonly property var formatDetection: reasoningSettings.reasoningFormatDetection || ({})
    readonly property bool offUnsupported: (sideChat ? formatDetection.offSupported : backend.reasoningOffSupported) === false
        && (useDshModels || formatDetection.onObserved === true)
    readonly property bool defaultReasoning: !useDshModels && reasoningSettings.reasoningFormatAuto !== false
        && !offUnsupported && formatDetection.offVerified !== true
    readonly property bool switchOnly: !useDshModels && Reasoning.isSwitchOnly(reasoningSettings.reasoningFormat)
    function effortLabel(value) {
        if (value === "off") return defaultReasoning ? I18n.t("默认") : I18n.reasoningLabel("关闭")
        return switchOnly ? I18n.reasoningLabel("开启") : Reasoning.label(value)
    }
    readonly property string reasoningEffectHint: {
        const row = reasoningSettings
        if (!row.states) return ""
        const levels = row.reasoningDetection || {}, format = formatDetection
        const levelText = row.reasoningLevelsAuto === false ? I18n.t("档位手动设置")
            : levels.state === "probing" ? I18n.t("档位检测中…")
            : I18n.t(Reasoning.detectedStatus(levels, format))
        const formatText = row.reasoningFormatAuto === false ? I18n.t("开关手动设置")
            : format.state === "probing" ? I18n.t("开关检测中…")
            : format.verified === true ? I18n.t("开关已确认") : I18n.t("开关效果未能确认")
        return levelText + " · " + formatText
    }
    readonly property bool showBackendChoices: !sideChat && (hasDshPath || backend.sessionBackend === "dsh")
    fullWidth: 365
    fullHeight: Math.max(220, Math.min(470, heightLimit, modelList.contentHeight
        + (root.groupSelected ? 185 : 270)
        - (showBackendChoices ? 0 : piChoice.implicitHeight + popupLayout.spacing)
        + (effectHint.visible ? effectHint.implicitHeight + reasoningControls.spacing + 3 : 0)
        + (offNote.visible ? offNote.implicitHeight + reasoningControls.spacing + 3 : 0)
        + (ownModelsHint.visible ? ownModelsHint.implicitHeight + 10 : 0)))
    signal configure()
    signal dismissed()
    onAboutToShow: modelSearch.clear()
    onAboutToHide: { focus = false; dismissed() }
    onOpened: {
        modelSearch.forceActiveFocus()
        if (!sideChat && backend.sessionBackend !== "dsh" && typeof backend.ensureReasoningDetection === "function") backend.ensureReasoningDetection()
    }
    onClosed: dismissed()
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
    contentItem: Item {
        clip: true
    ColumnLayout {
        id: popupLayout
        width: root.expandedWidth - root.padding * 2; height: root.expandedHeight - root.padding * 2; spacing: 10
        opacity: root.contentOpacity
        RowLayout {
            visible: root.showBackendChoices
            Layout.fillWidth: true
            Text { visible: backend.sessionBackend !== "pi"; text: I18n.t("会话后端"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11) }
            Item { Layout.fillWidth: true }
            BackendChoice { id: piChoice; objectName: "choosePiBackend"; text: "Pi Coding Agent"; artwork: "../icons/pi.svg"; selected: backend.sessionBackend === "pi"; enabled: backend.canChooseBackend === true; onClicked: backend.setSessionBackend("pi") }
            BackendChoice { objectName: "chooseDshBackend"; text: "DeepSeek Harness"; artwork: "../icons/dsh.svg"; monochrome: true; experimental: true; selected: backend.sessionBackend === "dsh"; enabled: backend.canChooseBackend === true; onClicked: backend.setSessionBackend("dsh") }
        }
        InputField { id: modelSearch; objectName: "modelSearch"; Layout.fillWidth: true; placeholderText: I18n.t("搜索供应商或模型…"); height: 39 }
        Text {
            id: ownModelsHint; objectName: "dshOwnModelsHint"
            Layout.fillWidth: true; wrapMode: Text.Wrap
            visible: root.useDshModels && modelList.count === 0
            text: I18n.t("连接 dsh 后显示其 ACP profile 的模型")
            textFormat: Text.PlainText; color: Theme.muted
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
        }
        ListView {
            id: modelList; objectName: "modelOptionsList"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 9
            model: root.useDshModels ? backend.dshModelProviders : backend.config.providers.filter(p =>
                !p.generationOnly && !["image", "speech", "video", "transcription"].includes(p.api))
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
                        subtitle: root.useDshModels ? "" : modelData.upstream
                        matches: (provider.name + " " + title + " " + subtitle).toLowerCase().includes(modelSearch.text.toLowerCase())
                        selected: root.useDshModels ? backend.dshCurrentModelValue === modelData.value : !root.groupSelected && root.selectedProvider === provider.id && root.selectedModel === modelData.alias
                        onChosen: {
                            const controller = root.sideChat || backend, providerId = provider.id, alias = modelData.alias, nativeValue = modelData.value, useDshModels = root.useDshModels
                            root.close()
                            if (useDshModels) controller.selectDshModel(nativeValue)
                            else controller.selectModel(providerId, alias)
                        }
                    }
                }
            }
            footer: ModelChoice {
                objectName: "modelGroupOption"
                width: modelList.width
                title: I18n.t(root.sideChat ? "使用主会话模型" : "模型组")
                matches: root.sideChat ? !!root.sideModel.overridden : backend.sessionBackend === "pi" && backend.modelGroupReady === true &&
                         (title + " 模型组 Model group").toLowerCase().includes(modelSearch.text.trim().toLowerCase())
                selected: !root.sideChat && root.groupSelected
                onChosen: { root.close(); if (root.sideChat) root.sideChat.inheritModel(); else backend.selectModelGroup() }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
        ColumnLayout {
            id: reasoningControls
            objectName: "reasoningControls"
            visible: !root.groupSelected
            Layout.fillWidth: true; spacing: 3
            // Effective levels; detection results can replace them while the popup is open.
            readonly property var levels: { backend.reasoningDetectionState; let values = ["off"]; for (const level of (root.sideModel ? root.sideModel.levels : backend.reasoningLevels)) values.push(level); return values }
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
                enabled: reasoningControls.levels.length > 1 && (backend.sessionBackend !== "dsh" || !backend.busy)
                value: Math.max(0, reasoningControls.levels.indexOf(root.currentEffort))
                Accessible.name: I18n.t("思考强度")
                onMoved: root.setEffort(reasoningControls.levels[Math.round(value)])
                // Assistive tools set value directly. Wait for range and value bindings to settle.
                onValueChanged: if (root.opened) Qt.callLater(applyAccessibleValue)
                function applyAccessibleValue() {
                    const levels = reasoningControls.levels
                    const index = Math.round(value)
                    if (root.opened && enabled && index >= 0 && index < levels.length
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
            Text {
                id: effectHint; objectName: "reasoningEffectHint"
                visible: !root.useDshModels && text !== ""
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
        ActionButton {
            id: manageProviders; objectName: "manageProvidersButton"
            visible: !root.useDshModels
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
            onClicked: { root.close(); root.configure() }
        }
    }
    }
}
