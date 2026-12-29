import QtQuick
import QtQuick.Layouts
import "briefing-page.js" as Daily

Column {
    id: bar
    objectName: "briefingBar"
    required property var browser
    required property url previewUrl
    readonly property bool live: !!browser && browser.visible && browser.pageReady
                                 && String(browser.url) === String(previewUrl)
    property var page: null
    property int revision: 0
    property int session: -1
    readonly property var playback: backend.briefingPlayback
    readonly property string state: session === playback.session ? playback.state : "idle"
    readonly property bool active: ["loading", "playing", "paused"].includes(state)
    visible: live && !!page
    spacing: 4

    function reset() {
        ++revision
        if (playback && session === playback.session) playback.stop()
        session = -1
        page = null
    }

    function inspect(start) {
        if (!live) return
        const request = ++revision
        const previous = page?.target
        browser.runJavaScript(Daily.read(start), raw => {
            if (!bar || request !== revision || !live) return
            let value
            try { value = JSON.parse(raw) } catch (_) { reset(); return }
            if (!value || typeof value.title !== "string") { reset(); return }
            page = {target: value.target, title: value.title, article: value.article}
            if (start && previous === value.target) {
                const parts = Array.isArray(value.parts) ? value.parts.filter(p => typeof p === "string") : []
                session = playback.play(parts, value.language || "auto")
            }
        })
    }

    onLiveChanged: {
        if (!live) reset()
        else inspect(false)
    }
    Component.onDestruction: reset()
    Connections {
        target: bar.browser
        function onTitleChanged() {
            if (bar.page) {
                bar.reset()
                bar.inspect(false)
            }
        }
    }

    RowLayout {
        width: parent.width
        spacing: 6
        Text {
            Layout.fillWidth: true
            text: bar.state === "loading" ? I18n.t("正在准备语音…") : bar.page?.title || ""
            textFormat: Text.PlainText
            elide: Text.ElideRight
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(14)
            font.weight: Font.DemiBold
            color: Theme.ink
        }
        ActionButton {
            objectName: "briefingPlay"
            glyph: bar.state === "paused" ? "audio-play" : bar.active ? "audio-pause" : "audio-volume"
            text: bar.state === "paused" ? I18n.t("继续") : bar.active ? I18n.t("暂停")
                : bar.page?.article ? I18n.t("朗读本篇") : I18n.t("听早报")
            onClicked: {
                if (bar.state === "paused") bar.playback.resume()
                else if (bar.active) bar.playback.pause()
                else bar.inspect(true)
            }
        }
        ActionButton {
            objectName: "briefingStop"
            visible: bar.active
            glyph: "stop"
            text: I18n.t("停止")
            onClicked: bar.playback.stop()
        }
    }
    Text {
        objectName: "briefingNotice"
        width: parent.width
        visible: !!text
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        text: bar.state === "unavailable" ? I18n.t("暂无可用的本地语音，请在本地能力中检查语音引擎和音色。")
            : bar.state === "failed" ? I18n.t("语音播放失败，请检查音频输出。")
            : bar.state === "empty" ? I18n.t("没有可朗读的内容。") : ""
    }
}
