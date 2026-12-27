import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import QtMultimedia

PidPopup {
    id: root
    objectName: "voiceCloneDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(548, parent.width - 32)
    height: Math.min(ready ? 504 : 380, parent.height - 32)
    closePolicy: Popup.CloseOnEscape
    property int step: 0
    property string capability
    readonly property bool irodori: capability === "speech-irodori"
    readonly property bool qwen: capability === "speech-qwen3"
    readonly property var service: backend.voiceCloning
    readonly property var state: service.state
    readonly property var manager: backend.localCapabilities
    readonly property var provider: manager.providerRows.find(p => p.id === capability)
    readonly property var asset: manager.rows.find(a => a.id === (irodori ? "irodori-zh" : qwen ? "qwen3-tts-base" : "sovits-clone"))
    readonly property var blocker: visible ? manager.activity.operationBlockers?.installProvider?.[capability] : null
    readonly property bool installed: ["enabled", "installed"].includes(provider?.state)
    readonly property bool ready: installed && asset?.state === "installed"
        && (!irodori || manager.displayAssets.filter(a => a.capability === capability && !a.optional)
                            .every(a => a.state === "installed"))
    readonly property bool needsClone: installed && !irodori
    readonly property var transfer: manager.downloads.progress[asset?.id || ""]
    readonly property real fraction: transfer?.total ? Math.min(1, (transfer.bytes || 0) / transfer.total) : 0
    readonly property string engine: irodori ? "Irodori-TTS v5" : qwen ? "Qwen3-TTS" : "GPT-SoVITS"
    readonly property string phrase: I18n.t("早上好，今天的阳光很温暖，我们一起出去走走吧。")

    function start(id) {
        capability = id
        step = 0
        service.begin(id)
        open()
    }
    function silence() {
        player.stop()
        player.source = ""
    }
    function listen(url) {
        if (player.playing) silence()
        else {
            player.source = url
            player.play()
        }
    }
    onAboutToHide: {
        silence()
        service.close()
    }
    Connections {
        target: root.service
        function onChanged() { if (root.state.preview) root.step = 2 }
    }
    MediaPlayer { id: player; audioOutput: AudioOutput {} }
    FileDialog {
        id: files
        nameFilters: [I18n.t("音频文件 (*.wav *.mp3 *.m4a *.flac)")]
        onAccepted: root.service.importFile(String(selectedFile))
    }
    component Copy: Text {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(13, visible)
        color: Theme.ink
    }
    contentItem: ColumnLayout {
        spacing: 16
        RowLayout {
            Copy { text: I18n.t("克隆音色"); font.pixelSize: Theme.font(19, visible); font.weight: Font.DemiBold }
            Copy { Layout.fillWidth: false; text: root.engine + I18n.t("  ·  本地处理"); color: Theme.muted }
        }
        RowLayout {
            spacing: 6
            Repeater {
                model: [I18n.t("采集样本"), I18n.t("音色信息"), I18n.t("试听并应用")]
                delegate: Rectangle {
                    required property int index
                    required property string modelData
                    Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: 36; radius: 8
                    color: index === root.step ? Theme.accentBg : Theme.sidebar
                    Text {
                        anchors.centerIn: parent; color: index === root.step ? Theme.accent : Theme.muted
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
                        text: (index + 1) + "   " + modelData
                    }
                }
            }
        }
        ScrollView {
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: parent.width; spacing: 12
                ColumnLayout {
                    visible: !root.ready && root.step === 0
                    spacing: 14; Layout.fillWidth: true
                    Copy { text: root.needsClone ? I18n.t("准备克隆权重") : I18n.t("准备本地语音引擎"); font.weight: Font.DemiBold }
                    Copy {
                        color: Theme.muted
                        text: root.provider?.state === "unsupported" ? I18n.t("当前平台暂不支持此引擎。")
                            : root.irodori ? I18n.t("安装 Irodori 必需组件后即可在本机克隆音色，无需额外权重。安装后将切换语音合成供应商。")
                            : !root.installed ? I18n.t("请先安装并启用 %1，再下载克隆权重。安装后将切换当前语音合成供应商。").arg(root.engine)
                            : I18n.t("仅首次使用需要下载额外权重。你提供的样本和生成的音色都只保存在本机。")
                    }
                    ActionButton {
                        objectName: "voiceCloneInstall"
                        hint: root.needsClone ? "" : I18n.t(root.blocker?.message || "")
                        enabled: (root.needsClone || !root.blocker?.blocked) && !!root.provider?.available && !root.manager.busy
                        text: root.manager.busy ? (root.fraction > 0 ? I18n.t("正在下载  ") + Math.floor(root.fraction * 100) + "%" : I18n.t("正在准备资源…")) : (root.needsClone ? I18n.t("下载克隆权重") : I18n.t("安装并启用")) +
                              "  ·  " + Math.ceil((root.needsClone ? root.asset?.source?.bytes : root.provider?.downloadBytes) / 1048576 || 0) + " MB"
                        onClicked: root.manager.perform(root.needsClone ? "download" : "installProvider",
                                                       root.needsClone ? root.asset.id : root.capability, "")
                    }
                    ProgressBar { Layout.fillWidth: true; visible: root.manager.busy; value: root.fraction; indeterminate: visible && !root.fraction }
                }
                ColumnLayout {
                    visible: root.ready && root.step === 0
                    Layout.fillWidth: true; spacing: 14
                    Copy { text: I18n.t("录制或导入 3–%1 秒的单人语音，尽量避开背景音乐和回声。").arg(root.state.limit); color: Theme.muted }
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: sample.implicitHeight + 36
                        radius: 12; color: Theme.sidebar
                        ColumnLayout {
                            id: sample
                            anchors.centerIn: parent; width: parent.width - 36; spacing: 12
                            Copy { text: I18n.t("推荐朗读"); color: Theme.muted }
                            Copy { text: root.phrase; font.pixelSize: Theme.font(16, visible); lineHeight: 1.25 }
                            RowLayout {
                                ProgressBar { Layout.fillWidth: true; from: 0; to: root.state.limit; value: root.state.seconds }
                                Copy { Layout.fillWidth: false; text: root.state.seconds.toFixed(1) + " / " + root.state.limit + " s" }
                            }
                        }
                    }
                    RowLayout {
                        ActionButton {
                            objectName: "voiceCloneRecord"
                            text: root.state.recording ? I18n.t("停止录音") : root.state.source ? I18n.t("重新录音") : I18n.t("开始录音")
                            enabled: !root.state.busy
                            onClicked: { root.silence(); root.state.recording ? root.service.stop() : root.service.record() }
                        }
                        ActionButton {
                            text: I18n.t("选择音频文件"); enabled: !root.state.recording && !root.state.busy
                            onClicked: { root.silence(); files.open() }
                        }
                        ActionButton { visible: !!root.state.source; text: player.playing ? I18n.t("停止") : I18n.t("试听样本"); onClicked: root.listen(root.state.source) }
                    }
                    Copy { text: I18n.t("支持 WAV、MP3、M4A 和 FLAC。音频仅用于本机克隆。"); color: Theme.muted }
                }
                ColumnLayout {
                    visible: root.step === 1; Layout.fillWidth: true; spacing: 10; enabled: !root.state.busy
                    Copy { text: I18n.t(root.irodori ? "音色名称" : "音色名称和样本语言") }
                    RowLayout {
                        InputField { id: title; objectName: "cloneVoiceName"; Layout.fillWidth: true; maximumLength: 40; placeholderText: I18n.t("例如，清晨旁白") }
                        Picker { id: language; visible: !root.irodori; Layout.preferredWidth: 120; model: root.qwen ? [I18n.t("中文"),I18n.t("英语"),I18n.t("日语"),I18n.t("韩语"),I18n.t("自动"),I18n.t("德语"),I18n.t("法语"),I18n.t("俄语"),I18n.t("葡萄牙语"),I18n.t("西班牙语"),I18n.t("意大利语")] : [I18n.t("中文"),I18n.t("英语"),I18n.t("日语"),I18n.t("韩语"),I18n.t("粤语")]; currentIndex: I18n.language === "en" ? 1 : 0 }
                    }
                    Copy { visible: !root.irodori; text: root.qwen ? I18n.t("样本原文（可选，填写准确原文可提升还原度）") : I18n.t("样本原文（需与录音逐字一致）") }
                    InputField { id: transcript; visible: !root.irodori; objectName: "cloneVoiceText"; Layout.fillWidth: true; maximumLength: 500; placeholderText: I18n.t("输入录音中实际说的内容") }
                    ActionButton { visible: !root.irodori; text: I18n.t("填入推荐朗读内容"); quiet: true; onClicked: transcript.text = root.phrase }
                    Copy { visible: root.irodori; color: Theme.muted; text: I18n.t("Irodori 直接使用参考录音，无需填写原文。保存后录音将保留在本机。") }
                    CheckBox { id: rights; objectName: "cloneVoiceConsent"; text: I18n.t("这是我的声音，或我已获得声音所有者的授权") }
                }
                ColumnLayout {
                    visible: root.step === 2; Layout.fillWidth: true; spacing: 18
                    Copy { text: title.text; font.pixelSize: Theme.font(18, visible); font.weight: Font.DemiBold }
                    Copy { text: I18n.t("试听内容  ·  你好，很高兴认识你。"); color: Theme.muted }
                    ActionButton { text: player.playing ? I18n.t("停止播放") : I18n.t("试听新音色"); onClicked: root.listen(root.state.preview) }
                    Copy { text: I18n.t("保存后将启用语音合成并设为默认音色。选择 Umeko 语音合成的小宠物也会使用此声音。"); color: Theme.muted }
                }
                Copy { visible: root.state.busy; text: root.step === 1 ? I18n.t("正在本机克隆音色并生成试听，请稍候…") : I18n.t("正在读取音频…"); color: Theme.accent }
                Copy { visible: !!text; text: root.state.error || (!root.ready && root.manager.error) || player.errorString || ""; color: Theme.danger }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            ActionButton { text: I18n.t("取消"); quiet: true; onClicked: root.close() }
            Item { Layout.fillWidth: true }
            ActionButton {
                text: I18n.t("上一步"); visible: root.step > 0; enabled: !root.state.busy
                onClicked: { root.silence(); root.service.discardPreview(); root.step--; rights.checked = false }
            }
            ActionButton {
                primary: true; objectName: "voiceCloneNext"; visible: root.ready
                text: [I18n.t("下一步"), I18n.t("生成试听"), I18n.t("保存并使用")][root.step]
                hint: I18n.t(root.blocker?.message || "")
                enabled: !root.blocker?.blocked && root.ready && !root.state.busy && !!root.state.source &&
                         (root.step !== 1 || (!!title.text.trim() && (root.irodori || root.qwen || !!transcript.text.trim()) && rights.checked))
                onClicked: {
                    root.silence()
                    if (root.step === 0) root.step++
                    else if (root.step === 1)
                        root.service.generate(title.text, ["zh","en","ja","ko",root.qwen ? "auto" : "yue","de","fr","ru","pt","es","it"][language.currentIndex],
                                              transcript.text, rights.checked)
                    else if (root.service.save()) root.close()
                }
            }
        }
    }
}
