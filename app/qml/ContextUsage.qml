import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "contextUsageIndicator"
    property var controller: backend
    property bool menuBelow: false
    property bool showCompaction: true
    property var compactionModel: null
    signal configureProvider()
    readonly property bool menuOpen: compactPopup.desiredOpen
    function dismissMenu() { compactPopup.close() }
    function back() {
        if (compactPopup.choosingModel) {
            compactPopup.choosingModel = false
            modelChoice.forceActiveFocus()
        } else {
            dismissMenu()
        }
    }
    property string selectedModel: controller === backend && !backend.modelGroupSelected ? backend.modelSelection.model : ""
    property var usage: {
        const current = root.controller.contextUsage
        return !root.selectedModel || current.model === root.selectedModel ? current : ({})
    }
    readonly property bool known: usage.tokens !== undefined && usage.tokens !== null && usage.contextWindow > 0 && typeof usage.percent === "number"
    readonly property bool asyncCompacting: !!(root.controller && root.controller.asyncCompacting === true)
    readonly property real fraction: known ? Math.max(0, Math.min(1, usage.percent / 100)) : 0
    readonly property color ringColor: !known ? Theme.muted : usage.percent >= 90 ? Theme.danger : usage.percent >= 75 ? (Theme.dark ? "#d6b66c" : "#b98a37") : Theme.accent
    readonly property string baseDescription: known ? I18n.t("上下文约使用 ") + usage.percent.toFixed(1) + "%\n" + Math.round(usage.tokens).toLocaleString(Qt.locale(), "f", 0) + " / " + usage.contextWindow.toLocaleString(Qt.locale(), "f", 0) + " tokens" : usage.contextWindow > 0 ? I18n.t("上下文用量待更新\n窗口：") + usage.contextWindow.toLocaleString(Qt.locale(), "f", 0) + " tokens" : I18n.t("上下文用量待更新")
    readonly property string description: asyncCompacting ? baseDescription + "\n" + I18n.t("正在后台压缩中") : baseDescription
    width: Theme.control(25); height: Theme.control(31)
    Rectangle {
        id: breathHalo; objectName: "contextUsageBreathHalo"
        width: ring.width; height: ring.height; radius: width / 2
        anchors.centerIn: parent
        color: root.ringColor
        visible: root.asyncCompacting
        opacity: 0
        scale: 1.0
    }
    Canvas {
        id: ring; objectName: "contextUsageRing"
        width: Theme.icon(14); height: Theme.icon(14); anchors.centerIn: parent
        property color track: Theme.line
        property color stroke: root.ringColor
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onTrackChanged: requestPaint()
        onStrokeChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d"), center = width / 2, radius = center - 1.3
            ctx.reset(); ctx.lineWidth = 1.8 * Theme.fontScale; ctx.lineCap = "round"
            ctx.beginPath(); ctx.strokeStyle = track; ctx.arc(center, center, radius, 0, 2 * Math.PI); ctx.stroke()
            if (root.known && root.fraction > 0) {
                ctx.beginPath(); ctx.strokeStyle = stroke
                ctx.arc(center, center, radius, -Math.PI / 2, -Math.PI / 2 + root.fraction * 2 * Math.PI); ctx.stroke()
            }
        }
    }
    SequentialAnimation {
        id: breathAnimation; objectName: "contextUsageBreathAnimation"
        running: root.asyncCompacting && root.visible
        loops: Animation.Infinite
        onRunningChanged: if (!running) {
            ring.opacity = 1.0
            ring.scale = 1.0
            breathHalo.opacity = 0.0
            breathHalo.scale = 1.0
        }
        ParallelAnimation {
            NumberAnimation { target: ring; property: "opacity"; from: 1.0; to: 0.42; duration: 950; easing.type: Easing.InOutSine }
            NumberAnimation { target: ring; property: "scale"; from: 1.0; to: 1.09; duration: 950; easing.type: Easing.InOutSine }
            NumberAnimation { target: breathHalo; property: "opacity"; from: 0.08; to: 0.34; duration: 950; easing.type: Easing.InOutSine }
            NumberAnimation { target: breathHalo; property: "scale"; from: 1.0; to: 1.55; duration: 950; easing.type: Easing.InOutSine }
        }
        ParallelAnimation {
            NumberAnimation { target: ring; property: "opacity"; from: 0.42; to: 1.0; duration: 950; easing.type: Easing.InOutSine }
            NumberAnimation { target: ring; property: "scale"; from: 1.09; to: 1.0; duration: 950; easing.type: Easing.InOutSine }
            NumberAnimation { target: breathHalo; property: "opacity"; from: 0.34; to: 0.08; duration: 950; easing.type: Easing.InOutSine }
            NumberAnimation { target: breathHalo; property: "scale"; from: 1.55; to: 1.0; duration: 950; easing.type: Easing.InOutSine }
        }
    }
    onFractionChanged: ring.requestPaint()
    onKnownChanged: ring.requestPaint()
    Accessible.role: Accessible.Button; Accessible.name: root.description
    MouseArea {
        id: hover; objectName: "contextUsageMouse"
        anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
        onClicked: compactPopup.toggle()
    }
    ToolTip {
        objectName: "contextUsageTooltip"
        parent: root; x: 0; y: -height - 8; margins: 12; padding: 12
        visible: hover.containsMouse && !compactPopup.visible; delay: 250
        background: Rectangle { radius: 8; color: Theme.ink }
        contentItem: Text { font.family: Theme.fontFamily; text: root.description; color: Theme.bg; font.pixelSize: Theme.font(11, visible); lineHeight: 1.5 }
    }
    // Both levels use one popup. Consume an outside click on the picker so it
    // cannot also trigger the underlying control or dismiss the parent menu.
    MouseArea {
        parent: Overlay.overlay
        anchors.fill: parent
        z: -1
        visible: compactPopup.desiredOpen && compactPopup.choosingModel
        acceptedButtons: Qt.AllButtons
        onClicked: mouse => {
            if (root.contains(mapToItem(root, mouse.x, mouse.y))) root.dismissMenu()
            else root.back()
        }
    }
    AnchoredPidPopup {
        id: compactPopup; objectName: "compactContextPopup"
        parent: root
        openBelow: root.menuBelow
        property bool choosingModel: false
        onAboutToShow: choosingModel = false
        onClosed: choosingModel = false
        closePolicy: desiredOpen && !choosingModel ? Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent : Popup.NoAutoClose
        fullWidth: choosingModel ? 365 : 320
        fullHeight: choosingModel && picker.item ? picker.item.implicitHeight : popupContents.implicitHeight + padding * 2
        contentItem: Item {
            clip: true
            Loader {
                id: picker
                anchors.fill: parent
                active: compactPopup.choosingModel
                onLoaded: item.focusSearch()
                Keys.onEscapePressed: event => {
                    event.accepted = true
                    root.back()
                }
                sourceComponent: ModelPickerContent {
                    popup: compactPopup
                    compactionMode: true
                    scopedModel: root.compactionModel
                    allowModelGroup: false
                    onModelRequested: (provider, alias) => backend.setCompactionModel(provider, alias)
                    onConfigure: root.configureProvider()
                }
            }
            ColumnLayout {
                id: popupContents
                visible: !compactPopup.choosingModel
                width: compactPopup.expandedWidth - compactPopup.padding * 2
                spacing: 10; opacity: compactPopup.contentOpacity
                Text { font.family: Theme.fontFamily;
                    Layout.fillWidth: true; text: root.description
                    color: Theme.muted; font.pixelSize: Theme.font(11, visible); lineHeight: 1.5; wrapMode: Text.Wrap
                }
                Rectangle {
                    visible: root.controller === backend && !backend.historyOnly
                    Layout.fillWidth: true; height: 1; color: Theme.line
                }
                ColumnLayout {
                    objectName: "asyncAutoCompactionSection"
                    visible: root.controller === backend && !backend.historyOnly
                    Layout.fillWidth: true
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Row {
                            Layout.fillWidth: true
                            spacing: 6
                            Text {
                                font.family: Theme.fontFamily
                                text: I18n.t("异步自动压缩")
                                color: Theme.ink
                                font.pixelSize: Theme.font(12, visible)
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            ExperimentalBadge {
                                objectName: "asyncAutoCompactionBadge"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                        Toggle {
                            id: asyncCompactionToggle
                            objectName: "asyncAutoCompactionToggle"
                            checked: backend.config.agent.asyncAutoCompaction === true
                            enabled: backend.config.agent.autoCompaction !== false
                            Accessible.name: I18n.t("异步自动压缩")
                            onClicked: {
                                const value = checked
                                checked = Qt.binding(function() { return backend.config.agent.asyncAutoCompaction === true })
                                backend.setAsyncAutoCompaction(value)
                            }
                        }
                    }
                    Text {
                        font.family: Theme.fontFamily
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        text: backend.config.agent.autoCompaction === false
                            ? I18n.t("需先在设置中开启自动压缩上下文。")
                            : I18n.t("上下文接近阈值时在后台自动压缩，不打断当前对话。")
                        color: Theme.muted
                        font.pixelSize: Theme.font(10, visible)
                        lineHeight: 1.4
                    }
                }
                Rectangle { visible: modelChoice.visible; Layout.fillWidth: true; height: 1; color: Theme.line }
                AbstractButton {
                    id: modelChoice
                    objectName: "chooseCompactionModel"
                    visible: root.showCompaction && root.compactionModel?.supported === true
                    Layout.fillWidth: true
                    implicitHeight: Theme.control(32)
                    hoverEnabled: true
                    Accessible.name: modelLabel.text + " " + modelValue.text
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    background: Rectangle {
                        radius: 7
                        color: modelChoice.down ? Theme.accentBg : modelChoice.hovered ? Theme.hover : "transparent"
                    }
                    contentItem: RowLayout {
                        spacing: 6
                        Text {
                            id: modelLabel
                            text: I18n.t("选择压缩模型")
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
                            color: modelChoice.hovered ? Theme.accent : Theme.ink
                        }
                        Text {
                            id: modelValue
                            objectName: "compactionModelValue"
                            Layout.fillWidth: true
                            text: root.compactionModel?.alias || I18n.t("跟随主会话")
                            textFormat: Text.PlainText; elide: Text.ElideRight; horizontalAlignment: Text.AlignRight
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                            color: root.compactionModel?.alias ? Theme.accent : Theme.muted
                        }
                        Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13); color: Theme.muted }
                    }
                    onClicked: compactPopup.choosingModel = true
                }
                Rectangle { visible: root.showCompaction; Layout.fillWidth: true; height: 1; color: Theme.line }
                ActionButton {
                    objectName: "compactContextAction"
                    visible: root.showCompaction
                    Layout.fillWidth: true; quiet: true
                    text: I18n.t("压缩上下文")
                    enabled: root.showCompaction && root.controller.compactionAvailable === true && !root.controller.busy && !!root.controller.activeSession
                    onClicked: { compactPopup.close(); root.controller.compactSession() }
                }
                Text { font.family: Theme.fontFamily;
                    visible: root.showCompaction && root.controller.busy === true
                    Layout.fillWidth: true
                    text: I18n.t("仅在当前任务结束后可压缩上下文。")
                    color: Theme.muted; font.pixelSize: Theme.font(10, visible); wrapMode: Text.Wrap
                }
            }
        }
    }
}
