import QtQuick
import QtQuick.Controls
import QtQuick.Window

Popup {
    id: root
    objectName: "imagePreview"
    parent: Overlay.overlay
    x: 0; y: 0; width: parent ? parent.width : 1; height: parent ? parent.height : 1
    padding: 0; margins: 0; modal: true; focus: true; dim: false
    closePolicy: Popup.CloseOnEscape
    property var images: []
    property int currentIndex: 0
    readonly property var current: images[currentIndex] || ({})
    property real zoom: 1
    property real panX: 0
    property real panY: 0
    // Keep one decode through a wheel gesture that crosses 1x repeatedly.
    property bool fullResolution: false
    Timer {
        id: returnToFit; interval: 180
        onTriggered: { root.fullResolution = false; viewport.decode() }
    }
    onZoomChanged: {
        if (zoom > 1) {
            returnToFit.stop()
            if (!fullResolution) { fullResolution = true; viewport.decode() }
        }
        else if (fullResolution) returnToFit.restart()
    }
    function resetView() {
        // Detach before changing either the dimensions or the caption, including during a reload.
        viewport.file = ""
        zoom = 1; returnToFit.stop(); fullResolution = false; panX = 0; panY = 0
    }
    function loadCurrent() {
        panX = Math.max(0, (viewport.width - viewport.availableWidth) / 2)
        panY = Math.max(0, (viewport.height - viewport.availableHeight) / 2)
        viewport.decode()
        viewport.file = current.url || ""
    }
    function show(item, siblings) {
        const available = (siblings || [item]).filter(value => value.kind === "image" && value.preview && value.url)
        if (!available.length) return
        resetView()
        images = available
        currentIndex = Math.max(0, images.findIndex(value => value.path === item.path))
        open()
        loadCurrent()
    }
    function step(delta) {
        if (!images.length) return
        resetView()
        currentIndex = (currentIndex + delta + images.length) % images.length
        loadCurrent()
    }
    onClosed: { resetView(); images = [] }
    background: Rectangle { color: "#bd171b22" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 120 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 90 } }
    contentItem: Item {
        Item {
            id: stage; objectName: "imagePreviewStage"; anchors.fill: parent; clip: true
            Item {
                id: viewport
                readonly property int pixelsWide: root.current.pixelWidth || 1
                readonly property int pixelsHigh: root.current.pixelHeight || 1
                readonly property real availableWidth: Math.max(1, stage.width - 96)
                readonly property real availableHeight: Math.max(1, stage.height - 142)
                readonly property real overview: Math.min(1, availableWidth / pixelsWide, availableHeight / pixelsHigh)
                // Start long screenshots at the leading edge, at least one chat thumbnail high/wide.
                readonly property real shortSide: Math.min(pixelsWide, pixelsHigh)
                readonly property real fit: Math.max(pixelsWide, pixelsHigh) < 4 * shortSide ? overview
                    : Math.max(overview, Math.min(1, Math.min(300, availableWidth, availableHeight) / shortSide))
                readonly property bool svgFile: /\.svgz?([?#]|$)/.test(root.current.url || "")
                readonly property bool vector: svgFile || /^image\/svg/.test(root.current.mime || "")
                                               || /^data:image\/svg\+xml/i.test(root.current.url || "")
                // Qt applies DPR itself to .svg files, but not to inline Mermaid SVGs.
                readonly property real scaleToDecode: vector
                    ? Math.min(fit * Math.max(1, root.zoom) * Screen.devicePixelRatio,
                               Math.sqrt(16000000 / (pixelsWide * pixelsHigh))) / (svgFile ? Screen.devicePixelRatio : 1)
                    : root.fullResolution ? 1 : Math.min(1, fit * Screen.devicePixelRatio)
                property size decodeSize
                property string file: ""
                // Layout follows the drag immediately. Only rasterize again once it settles.
                onScaleToDecodeChanged: if (file) resizeDecode.restart()
                Timer { id: resizeDecode; interval: 150; onTriggered: if (viewport.file) viewport.decode() }
                function decode() {
                    resizeDecode.stop()
                    decodeSize = Qt.size(Math.ceil((root.current.transposed ? pixelsHigh : pixelsWide) * scaleToDecode),
                                         Math.ceil((root.current.transposed ? pixelsWide : pixelsHigh) * scaleToDecode))
                }
                readonly property int status: movie.item ? movie.item.status : picture.status
                width: pixelsWide * fit * root.zoom
                height: pixelsHigh * fit * root.zoom
                x: (stage.width - width) / 2 + root.panX; y: (stage.height - height) / 2 + root.panY
                Image {
                    id: picture; objectName: "imagePreviewPicture"; anchors.fill: parent
                    sourceSize: viewport.decodeSize
                    source: root.current.animated ? "" : viewport.file
                    asynchronous: true; cache: false; autoTransform: true; fillMode: Image.PreserveAspectFit
                    retainWhileLoading: true
                    visible: implicitWidth > 0 && implicitHeight > 0
                }
                Loader {
                    id: movie; anchors.fill: parent
                    active: root.visible && !!root.current.animated
                    sourceComponent: AnimatedImage {
                        objectName: "imagePreviewMovie"
                        sourceSize: viewport.decodeSize
                        source: viewport.file
                        // A single-frame GIF or a finished loop leaves the reused player stopped.
                        onStatusChanged: if (status === AnimatedImage.Ready) playing = true
                        cache: false; fillMode: Image.PreserveAspectFit
                    }
                }
            }
            MouseArea {
                id: pan; objectName: "imagePreviewPan"; anchors.fill: parent
                acceptedButtons: Qt.LeftButton | Qt.RightButton; hoverEnabled: true; preventStealing: true
                cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                property point pressedAt: Qt.point(0, 0)
                property point originalPan: Qt.point(0, 0)
                property bool moved: false
                onPressed: mouse => { pressedAt = Qt.point(mouse.x, mouse.y); originalPan = Qt.point(root.panX, root.panY); moved = false }
                onPositionChanged: mouse => {
                    if (!pressed || !(pressedButtons & Qt.LeftButton)) return
                    const dx = mouse.x - pressedAt.x, dy = mouse.y - pressedAt.y
                    if (Math.abs(dx) + Math.abs(dy) >= 6) moved = true
                    if (moved) { root.panX = originalPan.x + dx; root.panY = originalPan.y + dy }
                }
                onClicked: mouse => { if (mouse.button === Qt.RightButton) previewMenu.popup(mouse.x, mouse.y); else if (!moved) root.close() }
                onWheel: wheel => {
                    const delta = wheel.angleDelta.y || wheel.pixelDelta.y
                    if (!delta) return
                    const overviewZoom = viewport.overview / viewport.fit
                    const next = Math.max(Math.min(0.25, overviewZoom), Math.min(8, root.zoom * Math.pow(1.18, delta / 120)))
                    const ratio = next / root.zoom, x = wheel.x - width / 2, y = wheel.y - height / 2
                    root.panX = x - (x - root.panX) * ratio; root.panY = y - (y - root.panY) * ratio
                    if (overviewZoom < 1 && next <= overviewZoom) { root.panX = 0; root.panY = 0 }
                    root.zoom = next; wheel.accepted = true
                }
            }
            BusyIndicator { anchors.centerIn: parent; visible: viewport.status === Image.Loading; running: visible }
            Text { font.family: Theme.fontFamily; anchors.centerIn: parent; visible: viewport.status === Image.Error; text: I18n.t("图片暂不可预览，点击打开"); color: "white"; font.pixelSize: Theme.font(13, visible) }
        }
        Text { font.family: Theme.fontFamily; x: 24; y: 22; text: (root.currentIndex + 1) + " / " + root.images.length; visible: root.images.length > 1; color: "white"; font.pixelSize: Theme.font(12, visible) }
        ActionButton { objectName: "closeImagePreview"; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 20; width: Theme.control(36); height: Theme.control(36); glyph: "x"; hint: I18n.t("关闭预览"); background: Rectangle { radius: width / 2; color: "#fafbfc" } onClicked: root.close() }
        ActionButton { objectName: "previousPreviewImage"; x: 12; anchors.verticalCenter: parent.verticalCenter; visible: root.images.length > 1; width: Theme.control(38); height: Theme.control(48); primary: true; background: Rectangle { radius: 8; color: parent.hovered ? "#22ffffff" : "transparent" } glyph: "chevron-right"; rotation: 180; onClicked: root.step(-1) }
        ActionButton { objectName: "nextPreviewImage"; anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter; visible: root.images.length > 1; width: Theme.control(38); height: Theme.control(48); primary: true; background: Rectangle { radius: 8; color: parent.hovered ? "#22ffffff" : "transparent" } glyph: "chevron-right"; onClicked: root.step(1) }
        Text { font.family: Theme.fontFamily; anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 22; width: parent.width - 100; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideMiddle; text: (root.current.display || root.current.path || root.current.name || "") + "  ·  " + Math.round(root.zoom * 100) + "%"; color: "#f0f2f6"; font.pixelSize: Theme.font(11, visible); textFormat: Text.PlainText }
        MediaContextMenu { id: previewMenu; item: root.current; itemKey: "imagePreview"; chatWindow: root.parent ? root.parent.Window.window : null }
    }
}
