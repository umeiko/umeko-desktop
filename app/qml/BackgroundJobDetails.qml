import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "backgroundJobDetails"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: parent ? Math.min(870, parent.width - 36) : 870
    height: parent ? Math.min(560, parent.height - 36) : 560
    padding: 18
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape

    property var job: ({})
    property string command: ""
    property bool commandTruncated: false
    property string state: "running"
    property var exitCode: null
    property bool reading: false
    property bool initial: true
    property bool finished: false
    property bool unavailable: false
    property bool followingTail: true
    property real browsingY: 0
    property bool stdoutTruncated: false
    property bool stderrTruncated: false
    property bool stdinTruncated: false
    property double stdoutOffset: 0
    property double stderrOffset: 0
    property double stdinRevision: -1
    property string stdout: ""
    property string stderr: ""
    property string stdin: ""
    readonly property int retainedCharacters: 64 * 1024
    readonly property string shellFontFamily: Qt.platform.os === "windows" ? "Consolas" : Qt.platform.os === "osx" ? "Menlo" : "monospace"
    readonly property string selectedOutput: streams.currentIndex === 0 ? stdout : streams.currentIndex === 1 ? stderr : stdin
    readonly property bool selectedTruncated: streams.currentIndex === 0 ? stdoutTruncated : streams.currentIndex === 1 ? stderrTruncated : stdinTruncated
    readonly property color terminalSurface: Theme.dark ? "#12161d" : "#161d2a"
    readonly property color outputInk: streams.currentIndex === 1 ? "#ffb8b8" : streams.currentIndex === 2 ? "#a9ceff" : "#e3eaf5"
    readonly property real tailY: viewport ? viewport.originY + Math.max(0, viewport.contentHeight - viewport.height) : 0

    function showJob(info) {
        job = info
        command = info.command || ""
        commandTruncated = false
        state = "running"
        exitCode = null
        reading = false
        initial = true
        finished = false
        stdoutOffset = stderrOffset = 0
        stdinRevision = -1
        stdout = stderr = stdin = ""
        stdoutTruncated = stderrTruncated = stdinTruncated = false
        followingTail = true
        streams.currentIndex = 0
        unavailable = !backend.openBackgroundJobOutput(info.id)
        open()
        poll()
    }

    function poll() {
        if (reading || finished || unavailable || !visible) return
        reading = true
        if (!backend.pollBackgroundJobOutput({stdoutOffset, stderrOffset, stdinRevision, initial})) {
            reading = false
            unavailable = true
        }
    }

    function keepRecent(value) {
        if (value.length <= retainedCharacters) return value
        let start = value.length - retainedCharacters
        const newline = value.indexOf("\n", start)
        if (newline >= start && newline - start < 1024) start = newline + 1
        const code = value.charCodeAt(start)
        if (code >= 0xdc00 && code <= 0xdfff) start += 1
        return value.slice(start)
    }

    function restoreScrollAnchor() {
        if (visible && viewport && !viewport.moving && !consoleScrollBar.pressed)
            viewport.contentY = followingTail ? tailY : Math.max(viewport.originY, Math.min(tailY, browsingY))
    }

    function followLatest() {
        followingTail = true
        Qt.callLater(restoreScrollAnchor)
    }

    function scrollTo(position) {
        viewport.cancelFlick()
        const target = Math.max(viewport.originY, Math.min(tailY, position))
        browsingY = target
        followingTail = target >= tailY - 1
        viewport.contentY = target
    }

    onClosed: {
        backend.closeBackgroundJobOutput()
        job = ({})
        command = stdout = stderr = stdin = ""
    }
    onOpened: closeButton.forceActiveFocus()

    Timer { interval: 350; repeat: true; running: root.visible && !root.finished && !root.unavailable; onTriggered: root.poll() }
    Connections {
        target: backend
        function onBackgroundJobOutputReceived(result) {
            if (!root.visible || !root.reading) return
            root.reading = false
            if (!result.ok) { root.unavailable = true; return }
            const value = result.value
            root.initial = false
            root.state = value.status
            root.exitCode = value.exitCode
            if (typeof value.command === "string") {
                root.command = value.command
                root.commandTruncated = value.commandTruncated
            }
            root.stdoutOffset = value.stdoutOffset
            root.stderrOffset = value.stderrOffset
            if (value.stdout || value.stdoutGap) {
                const combined = (value.stdoutGap ? "" : root.stdout) + value.stdout
                root.stdout = root.keepRecent(combined)
                root.stdoutTruncated = root.stdoutTruncated || value.stdoutGap || root.stdout.length < combined.length
            }
            if (value.stderr || value.stderrGap) {
                const combined = (value.stderrGap ? "" : root.stderr) + value.stderr
                root.stderr = root.keepRecent(combined)
                root.stderrTruncated = root.stderrTruncated || value.stderrGap || root.stderr.length < combined.length
            }
            if (typeof value.stdin === "string") {
                root.stdinRevision = value.stdinRevision
                root.stdin = value.stdin
                root.stdinTruncated = value.stdinTruncated
            }
            root.finished = value.status !== "running" && !value.hasMore
        }
    }

    background: Rectangle { radius: 13; color: Theme.surface; border.color: Theme.line }
    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Glyph { name: "terminal"; width: Theme.icon(18); height: width; color: Theme.accent }
            Text {
                Layout.fillWidth: true
                text: I18n.t("后台任务详情")
                color: Theme.ink; font.family: Theme.fontFamily
                font.pixelSize: Theme.font(15); font.weight: Font.DemiBold
            }
            Text {
                text: I18n.t("只读")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
            }
            ActionButton {
                id: closeButton
                objectName: "closeBackgroundJobDetails"
                Layout.preferredWidth: Theme.control(28); Layout.preferredHeight: Theme.control(28)
                glyph: "x"; quiet: true; Accessible.name: I18n.t("关闭")
                onClicked: root.close()
            }
        }
        Text {
            Layout.fillWidth: true
            text: root.job.cwd || ""
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
            color: Theme.muted; font.family: root.shellFontFamily; font.pixelSize: Theme.font(11)
        }
        ScrollView {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(100, commandText.implicitHeight)
            clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            background: Rectangle { color: Theme.bg; radius: 7 }
            TextArea {
                id: commandText
                objectName: "backgroundJobCommand"
                text: "$ " + root.command + (root.commandTruncated ? "\n…" : "")
                readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText; wrapMode: TextEdit.WrapAnywhere
                topPadding: 8; bottomPadding: 8; leftPadding: 12; rightPadding: 12
                color: Theme.ink; font.family: root.shellFontFamily; font.pixelSize: Theme.font(12)
                background: null
            }
        }
        RowLayout {
            Layout.fillWidth: true
            TabBar {
                id: streams
                objectName: "backgroundJobStreams"
                padding: 3
                spacing: 3
                background: Rectangle { color: Theme.bg; radius: 8 }
                onCurrentIndexChanged: root.followLatest()
                Repeater {
                    model: ["stdout", "stderr", "stdin"]
                    TabButton {
                        id: tab
                        required property string modelData
                        objectName: "backgroundJobTab_" + modelData
                        text: modelData
                        implicitWidth: Theme.control(72)
                        implicitHeight: Theme.control(30)
                        background: Rectangle {
                            radius: 6
                            color: tab.checked ? Theme.accentBg : tab.hovered ? Theme.hover : "transparent"
                            border.color: tab.activeFocus ? Theme.accent : "transparent"
                        }
                        contentItem: Text {
                            text: tab.text; color: tab.checked ? Theme.accent : Theme.muted
                            font.family: root.shellFontFamily; font.pixelSize: Theme.font(12)
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "backgroundJobJumpToLatest"
                visible: !root.followingTail
                Layout.preferredHeight: Theme.control(30)
                text: I18n.t("跳到最新"); glyph: "arrow-down"; quiet: true
                onClicked: root.followLatest()
            }
            Text {
                objectName: "backgroundJobState"
                text: I18n.t(root.state === "running" ? "运行中" : root.state === "killed" ? "已停止" : root.state === "completed" ? "已完成" : "失败")
                    + (typeof root.exitCode === "number" ? " · " + I18n.t("退出码 %1").arg(root.exitCode) : "")
                color: root.state === "failed" ? Theme.danger : Theme.muted
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
            }
        }
        Frame {
            Layout.fillWidth: true
            Layout.fillHeight: true
            padding: 0
            background: Rectangle { color: root.terminalSurface; radius: 8; border.color: Theme.line }
            Flickable {
                id: viewport
                objectName: "backgroundJobConsole"
                anchors.fill: parent
                clip: true
                contentWidth: width
                contentHeight: streamText.height
                boundsBehavior: Flickable.StopAtBounds
                flickableDirection: Flickable.VerticalFlick
                onContentHeightChanged: Qt.callLater(root.restoreScrollAnchor)
                onHeightChanged: Qt.callLater(root.restoreScrollAnchor)
                // Changes in output height alone do not change the follow setting.
                onContentYChanged: {
                    if (dragging || flicking || consoleScrollBar.pressed) {
                        root.browsingY = contentY
                        root.followingTail = root.browsingY >= root.tailY - 1
                    }
                }
                onMovementEnded: root.restoreScrollAnchor()
                ScrollBar.vertical: ScrollBar {
                    id: consoleScrollBar
                    onPressedChanged: if (!pressed) root.restoreScrollAnchor()
                }
                WheelHandler {
                    target: null
                    acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                    onWheel: event => {
                        const delta = event.pixelDelta.y || event.angleDelta.y / 120 * 60
                        if (!delta) { event.accepted = false; return }
                        root.scrollTo(viewport.contentY - delta)
                        event.accepted = true
                    }
                }
                TextEdit {
                    id: streamText
                    objectName: "backgroundJobStreamText"
                    width: viewport.width
                    height: Math.max(implicitHeight, viewport.height)
                    text: root.selectedOutput
                    readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText; wrapMode: TextEdit.WrapAnywhere
                    topPadding: 12; bottomPadding: 12; leftPadding: 12; rightPadding: 14
                    color: root.outputInk
                    selectionColor: "#3a5787"; selectedTextColor: "#ffffff"
                    font.family: root.shellFontFamily; font.pixelSize: Theme.font(12)
                    Keys.onPressed: event => {
                        if (event.modifiers !== Qt.NoModifier) return
                        if (event.key === Qt.Key_Home) root.scrollTo(viewport.originY)
                        else if (event.key === Qt.Key_End) root.followLatest()
                        else if (event.key === Qt.Key_PageUp) root.scrollTo(viewport.contentY - viewport.height)
                        else if (event.key === Qt.Key_PageDown) root.scrollTo(viewport.contentY + viewport.height)
                        else return
                        event.accepted = true
                    }
                }
                Text {
                    x: streamText.leftPadding; y: streamText.topPadding
                    visible: !streamText.text
                    text: I18n.t(streams.currentIndex === 2 ? "尚无标准输入" : "尚无输出")
                    color: "#a0abc0"; font: streamText.font
                }
            }
        }
        Text {
            Layout.fillWidth: true
            visible: root.selectedTruncated || root.unavailable
            text: I18n.t(root.unavailable ? "暂时无法读取任务输出" : "仅显示最近的记录")
            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
            wrapMode: Text.Wrap
        }
    }
}
