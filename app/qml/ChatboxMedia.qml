import QtQuick
import QtQuick.Controls
import QtQuick.Window

Column {
    id: root
    property var items: []
    property string toolId: ""
    property var expansionState: ({details:({})})
    property var selectionController: null
    readonly property var dataSource: selectionController?.dataSource
    readonly property var attachmentController: dataSource &&
        (dataSource === backend.sideChat.conversation || dataSource === backend.subagents.conversation) ? dataSource : null
    readonly property bool sessionActive: !selectionController || selectionController.sessionActive
    readonly property int renderGeneration: selectionController ? selectionController.renderGeneration : 0
    property int messageIndex: -1
    property int blockOffset: 0
    spacing: 10
    visible: items.length > 0
    function sizeLabel(bytes) { return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : bytes >= 1024 ? (bytes / 1024).toFixed(1) + " KB" : bytes + " B" }
    Repeater {
        model: root.items.length
        Rectangle {
            id: card
            required property int index
            property var item: root.items[index] || ({})
            property string key: root.toolId + "_" + index
            readonly property bool sheet: backend.cowork.active && item.kind === "file" && /\.xlsx$/i.test(item.path || "")
            readonly property bool previewable: sheet || ["markdown", "code", "text"].includes(item.kind)
            readonly property bool inlineImage: item.kind === "image" && !!item.preview
            readonly property bool inlineAudio: item.kind === "audio" && typeof chatboxAudio !== "undefined"
            objectName: "chatboxCard_" + key
            readonly property real previewSpace: previewTag.visible ? previewTag.implicitWidth + Theme.control(8) : 0
            readonly property real formatSpace: formatTag.visible ? formatTag.implicitWidth + Theme.control(7) : 0
            width: inlineAudio ? Math.min(root.width, Theme.control(350))
                : inlineImage ? Math.min(root.width, 460, item.pixelWidth || 460)
                : Math.min(root.width, Theme.control(400), Math.max(Theme.control(120),
                    Math.ceil(nameSize.advanceWidth) + Theme.control(48) + previewSpace + formatSpace))
            height: content.implicitHeight
            radius: inlineAudio ? 12 : 9
            color: inlineImage ? "transparent" : headerArea.pressed || contextMenu.visible ? Theme.accentBg : headerArea.interactionHovered ? Theme.hover : Theme.surface
            border.color: inlineImage ? "transparent" : headerArea.interactionHovered || contextMenu.visible ? Qt.alpha(Theme.accent, 0.45) : Theme.line
            Behavior on color { ColorAnimation { duration: 110 } }
            TextMetrics { id: nameSize; font: filename.font; text: filename.text }
            function open() {
                // A copy of a server file: open the server file itself (fresh copy, host:path title).
                if (item.source === "remote" && root.Window.window) { root.Window.window.previewChatImage(item, root.items); return }
                if (item.kind === "web" && root.Window.window) root.Window.window.previewChatWeb(item, root.dataSource)
                else if (previewable && root.Window.window) root.Window.window.previewChatDocument(
                    sheet ? Object.assign({}, item, {kind:"xlsx"}) : item, "", root.selectionController?.dataSource)
                else if ((inlineImage || item.kind === "video") && root.Window.window) root.Window.window.previewChatImage(item, root.items)
                else backend.openChatboxPath(item.path, false)
            }
            Column {
                id: content; width: parent.width; spacing: 6
                Item {
                    visible: !card.inlineAudio
                    width: parent.width; height: Theme.control(card.inlineImage ? 23 : 34)
                    FileArtwork {
                        id: fileIcon
                        objectName: "chatboxIcon_" + card.key
                        active: !card.inlineImage && !card.inlineAudio
                        visible: active
                        fileName: card.item.path || card.item.name || ""
                        kind: card.item.kind || ""
                        x: Theme.control(8); width: Theme.icon(20); height: width
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text { font.family: Theme.fontFamily;
                        id: filename; objectName: "chatboxLabel_" + card.key
                        x: card.inlineImage ? 0 : fileIcon.x + fileIcon.width + Theme.control(7)
                        width: Math.max(0, parent.width - x - Theme.control(9) - card.previewSpace - card.formatSpace)
                        anchors.verticalCenter: parent.verticalCenter
                        text: card.inlineImage ? [card.item.name || card.item.title, card.item.mime || "image/" + (card.item.name || "").split(".").pop().toLowerCase(), root.sizeLabel(card.item.bytes || 0)].join(" · ") : card.item.title || card.item.name || I18n.t("文件")
                        textFormat: Text.PlainText; elide: Text.ElideMiddle; color: card.inlineImage ? Theme.muted : Theme.ink; font.pixelSize: Theme.font(card.inlineImage ? 11 : 12, visible, root.selectionController)
                    }
                    // A custom title can hide the file's actual extension.
                    Rectangle {
                        id: formatTag
                        objectName: "chatboxFormat_" + card.key
                        visible: fileIcon.active && root.width >= Theme.control(170) &&
                            /^[a-z0-9]{1,7}$/.test(fileIcon.suffix) && !filename.text.toLowerCase().endsWith("." + fileIcon.suffix)
                        anchors.right: parent.right; anchors.rightMargin: Theme.control(9) + card.previewSpace
                        anchors.verticalCenter: parent.verticalCenter
                        implicitWidth: formatText.implicitWidth + Theme.control(10)
                        implicitHeight: formatText.implicitHeight + Theme.control(4)
                        radius: Theme.control(4)
                        color: Qt.alpha(Theme.muted, 0.1)
                        Text {
                            id: formatText
                            anchors.centerIn: parent
                            text: fileIcon.suffix.toUpperCase()
                            textFormat: Text.PlainText
                            color: Theme.muted; font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(9); font.weight: Font.DemiBold
                        }
                    }
                    Text {
                        id: previewTag
                        visible: card.item.kind === "video" || (backend.cowork.active && card.previewable)
                        text: card.item.kind === "video" ? (backend.language === "en" ? "Play" : "播放")
                              : (backend.language === "en" ? "Preview" : "预览")
                        color: Theme.accent
                        anchors.right: parent.right; anchors.rightMargin: 9; anchors.verticalCenter: parent.verticalCenter
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                    }
                    ChatHitArea {
                        id: headerArea; objectName: "openChatbox_" + card.key
                        selectionController: root.selectionController
                        anchors.fill: parent; acceptedButtons: Qt.LeftButton | Qt.RightButton
                        onClicked: mouse => { if (mouse.button === Qt.RightButton) contextMenu.popup(mouse.x, mouse.y); else card.open() }
                    }
                    HoverTip { objectName: "chatboxTip_" + card.key; active: headerArea.interactionHovered && !headerArea.pressed && !contextMenu.visible; heading: card.item.title || card.item.name || ""; text: [card.item.display || card.item.path, card.item.caption, card.item.previewNote].filter(value => !!value).join("\n") }
                    Accessible.role: Accessible.Button; Accessible.name: card.item.title || card.item.name || I18n.t("文件"); Accessible.description: card.item.display || card.item.path || ""
                }
                Loader {
                    active: card.inlineAudio
                    visible: active
                    width: parent.width
                    sourceComponent: ChatboxAudioControls {
                        player: chatboxAudio
                        key: card.key + ":" + (card.item.path || "")
                        path: card.item.path || ""
                        title: card.item.title || card.item.name || ""
                        formatLabel: (card.item.name || "").split(".").pop().toUpperCase()
                        playbackAllowed: root.sessionActive && visible
                        selectionController: root.selectionController
                        itemId: card.key
                        onOpenRequested: card.open()
                        onMenuRequested: at => {
                            const point = mapToItem(card, at.x, at.y)
                            contextMenu.popup(point.x, point.y)
                        }
                    }
                }
                Item {
                    width: parent.width; visible: card.inlineImage
                    height: visible ? preview.status === Image.Error ? 30 : Math.min(300, width * (card.item.pixelHeight || 1) / (card.item.pixelWidth || 1)) : 0
                    Image {
                        id: preview; objectName: "chatboxImage_" + card.key; anchors.fill: parent
                        readonly property bool loaded: status === Image.Ready
                        readonly property string wantedSource: card.inlineImage ? String(card.item.url || "") : ""
                        readonly property bool requestActive: root.sessionActive
                        readonly property int currentGeneration: root.renderGeneration
                        property int requestGeneration: -1
                        property bool initialized: false
                        property var byteOwner: null
                        property double reportedBytes: 0
                        readonly property var accountingOwner: root.selectionController
                        // sourceSize is only the requested bound. With both item
                        // dimensions fixed, implicit size reflects the decoded
                        // pixmap; include it for providers that exceed the bound.
                        // DPR and RGBA give a conservative decoded-memory estimate.
                        readonly property size decodedSize: Qt.size(
                            Math.ceil(Math.max(0, sourceSize.width, implicitWidth * Math.max(1, Screen.devicePixelRatio))),
                            Math.ceil(Math.max(0, sourceSize.height, implicitHeight * Math.max(1, Screen.devicePixelRatio))))
                        readonly property double decodedBytes: loaded ? decodedSize.width * decodedSize.height * 4 : 0
                        function reportBytes() {
                            if (!initialized) return
                            if (byteOwner === accountingOwner) {
                                const delta = decodedBytes - reportedBytes
                                reportedBytes = decodedBytes
                                if (byteOwner && typeof byteOwner.adjustDecodedImageBytes === "function" && delta)
                                    byteOwner.adjustDecodedImageBytes(delta)
                                return
                            }
                            if (byteOwner && typeof byteOwner.adjustDecodedImageBytes === "function")
                                byteOwner.adjustDecodedImageBytes(-reportedBytes)
                            byteOwner = accountingOwner
                            reportedBytes = decodedBytes
                            if (byteOwner && typeof byteOwner.adjustDecodedImageBytes === "function")
                                byteOwner.adjustDecodedImageBytes(reportedBytes)
                        }
                        function syncSource() {
                            if (!initialized) return
                            const sameSource = source.toString() === wantedSource
                            // A completed image belongs to this retained item and
                            // can survive a switch; never retain an in-flight load.
                            if (sameSource && status === Image.Ready) {
                                requestGeneration = currentGeneration
                                return
                            }
                            if (!requestActive || !sameSource || requestGeneration !== currentGeneration)
                                source = "" // Qt disconnects/cancels the old pixmap request.
                            requestGeneration = currentGeneration
                            if (requestActive) source = wantedSource
                        }
                        onWantedSourceChanged: syncSource()
                        onRequestActiveChanged: syncSource()
                        onCurrentGenerationChanged: syncSource()
                        onStatusChanged: {
                            if (initialized && status === Image.Ready && (!requestActive || requestGeneration !== currentGeneration))
                                source = ""
                        }
                        onDecodedBytesChanged: reportBytes()
                        onAccountingOwnerChanged: reportBytes()
                        Component.onCompleted: { initialized = true; syncSource(); reportBytes() }
                        Component.onDestruction: {
                            if (byteOwner && typeof byteOwner.adjustDecodedImageBytes === "function")
                                byteOwner.adjustDecodedImageBytes(-reportedBytes)
                        }
                        asynchronous: true; cache: false; autoTransform: true
                        sourceSize: Qt.size(Math.min(1200, card.item.pixelWidth || 1200), Math.min(900, card.item.pixelHeight || 900)); fillMode: Image.PreserveAspectFit
                    }
                    BusyIndicator { anchors.centerIn: parent; running: preview.status === Image.Loading; visible: running; width: 26; height: 26 }
                    Text { font.family: Theme.fontFamily; anchors.centerIn: parent; visible: preview.status === Image.Error; text: I18n.t("图片暂不可预览，点击打开"); color: Theme.muted; font.pixelSize: Theme.font(11, visible, root.selectionController) }
                    ChatHitArea {
                        objectName: "previewChatbox_" + card.key; selectionController: root.selectionController
                        anchors.fill: parent; acceptedButtons: Qt.LeftButton | Qt.RightButton
                        onClicked: mouse => { if (mouse.button === Qt.RightButton) { const p = mapToItem(card, mouse.x, mouse.y); contextMenu.popup(p.x, p.y) } else card.open() }
                    }
                }
                SelectableText {
                    visible: (card.inlineImage || card.inlineAudio) && text.length > 0
                    x: card.inlineAudio ? Theme.control(12) : 0
                    width: parent.width - 2 * x; text: card.item.caption || ""; textFormat: TextEdit.PlainText; color: Theme.muted
                    font.pixelSize: Theme.font(11, visible, root.selectionController); wrapMode: TextEdit.Wrap
                    selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: root.blockOffset + card.index * 3 + 1
                }
            }
            MediaContextMenu { id: contextMenu; objectName: "chatboxContext_" + card.key; item: card.item; itemKey: card.key; chatWindow: root.Window.window; attachmentController: root.attachmentController }
        }
    }
}
