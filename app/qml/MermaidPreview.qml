import QtQuick
import QtQuick.Window

Item {
    id: root
    required property string sourceText
    required property real headerHeight
    required property real rightInset
    property var selectionController
    property bool showCode: false
    property string requestKey: ""
    property var result: ({pending: true})
    readonly property bool dark: Theme.dark
    readonly property bool failed: !result.pending && (!result.url || diagram.status === Image.Error)
    readonly property bool preview: !failed && !showCode
    readonly property color background: result.background || Theme.surface
    readonly property real bodyHeight: result.url ? diagram.height + 16 : Theme.control(74)
    implicitHeight: headerHeight + (preview ? bodyHeight : 0)
    function openImage() {
        const window = root.Window.window
        if (!window || typeof window.previewChatImage !== "function" || !result.url) return
        const key = requestKey
        const scale = Math.min(3, 4096 / Math.max(result.width, result.height))
        window.previewChatImage({
            kind: "image", source: "local", preview: true, name: "Mermaid",
            url: result.url, pixelWidth: Math.ceil(result.width * scale), pixelHeight: Math.ceil(result.height * scale),
            withFile: action => mermaidRenderer.exportPng(key, action)
        })
    }
    function schedule(retry = false) {
        requestKey = ""
        result = {pending: true}
        delay.retry = retry
        delay.restart()
    }
    onSourceTextChanged: { showCode = false; schedule() }
    onDarkChanged: schedule()
    Component.onCompleted: schedule()
    Timer {
        id: delay
        property bool retry: false
        interval: 80
        onTriggered: {
            root.requestKey = mermaidRenderer.request(root.sourceText, root.dark, retry)
            root.result = mermaidRenderer.lookup(root.requestKey)
        }
    }
    Connections {
        target: mermaidRenderer
        function onReady(key) {
            if (key === root.requestKey) root.result = mermaidRenderer.lookup(key)
        }
    }
    Item {
        width: parent.width - root.rightInset
        height: root.headerHeight
        Text {
            id: title
            x: 14
            anchors.verticalCenter: parent.verticalCenter
            text: "Mermaid"
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
            font.weight: Font.Medium
            visible: parent.width > Theme.control(275)
        }
        Rectangle {
            x: title.visible ? title.x + title.width + 12 : 6
            anchors.verticalCenter: parent.verticalCenter
            height: Theme.control(28)
            width: tabs.width + 4
            radius: 8
            color: Qt.rgba(Theme.ink.r, Theme.ink.g, Theme.ink.b, Theme.dark ? 0.18 : 0.055)
            Row {
                id: tabs
                anchors.centerIn: parent
                Repeater {
                    model: 2
                    Rectangle {
                        required property int index
                        readonly property bool selected: root.preview === (index === 0)
                        height: Theme.control(24)
                        width: Theme.control(51)
                        radius: 6
                        color: selected ? Theme.surface : hit.interactionHovered ? Theme.hover : "transparent"
                        Text {
                            id: caption
                            anchors.centerIn: parent
                            text: index === 0 ? I18n.t("图表") : I18n.t("代码")
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                            font.weight: selected ? Font.Medium : Font.Normal
                            color: selected ? Theme.ink : Theme.muted
                        }
                        ChatHitArea {
                            id: hit
                            anchors.fill: parent
                            objectName: index === 0 ? "mermaidDiagram" : "mermaidCode"
                            selectionController: root.selectionController
                            activeFocusOnTab: true
                            function activate() {
                                if (!index && root.failed) root.schedule(true)
                                root.showCode = index === 1
                            }
                            onClicked: activate()
                            Keys.onReturnPressed: activate()
                            Keys.onSpacePressed: activate()
                            Accessible.role: Accessible.Button
                            Accessible.name: caption.text
                            Accessible.onPressAction: activate()
                        }
                    }
                }
            }
        }
        ActionButton {
            objectName: "mermaidExpand"
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            visible: root.preview && diagram.status === Image.Ready
            selectionController: root.selectionController
            height: Theme.control(26)
            quiet: true
            glyph: "expand"
            hint: I18n.t("放大查看")
            onClicked: root.openImage()
        }
        Text {
            objectName: "mermaidError"
            visible: root.failed && parent.width > Theme.control(230)
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: I18n.t("无法预览")
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(11)
        }
    }
    Image {
        id: diagram
        objectName: "mermaidImage"
        visible: root.preview && !!root.result.url
        anchors.horizontalCenter: parent.horizontalCenter
        y: root.headerHeight + 8
        readonly property real fit: Math.min(1.1 * Theme.fontScale,
            Math.max(1, root.width - 18) / (root.result.width || 1), 600 / (root.result.height || 1))
        width: fit * (root.result.width || 1)
        height: fit * (root.result.height || 1)
        sourceSize.width: Math.max(1, Math.ceil(width * 2))
        source: root.result.url || ""
        asynchronous: true
        smooth: true
        mipmap: true
        Accessible.role: Accessible.Graphic
        Accessible.name: "Mermaid"
        ChatHitArea {
            anchors.fill: parent
            selectionController: root.selectionController
            onClicked: root.openImage()
        }
    }
    Text {
        anchors.horizontalCenter: parent.horizontalCenter
        y: root.headerHeight + (root.bodyHeight - height) / 2
        visible: root.preview && !!root.result.pending
        text: I18n.t("正在绘制图表…")
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
    }
}
