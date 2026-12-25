pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtMultimedia

Popup {
    id: root
    objectName: "videoPreview"
    parent: Overlay.overlay
    x: 0; y: 0
    width: parent ? parent.width : 1; height: parent ? parent.height : 1
    padding: 0; margins: 0; modal: true; focus: true; dim: false
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { color: "#e512151d" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 120 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 90 } }
    property var current: ({})
    property string session: ""
    readonly property color highlight: "#8dc1ff"
    function show(item) {
        session = backend.activeSession
        current = item
        if (item.source === "remote") backend.remoteFiles.holdVideo(item.path)
        open()
    }
    function label(zh, en) { return backend.language === "en" ? en : zh }
    function clock(ms) {
        const seconds = Math.floor(Math.max(0, ms) / 1000)
        return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0")
    }

    // Drop the decoder and the audio output as soon as this preview closes.
    onAboutToHide: surface.item?.pause()
    onClosed: {
        if (current.source === "remote") backend.remoteFiles.holdVideo("")
        current = ({})
    }
    contentItem: Loader {
        id: surface
        active: root.visible
        focus: true
        sourceComponent: playback
    }

    Component {
        id: playback
        FocusScope {
            id: deck
            objectName: "studyVideoPlayer"
            focus: true
            readonly property bool playing: player.playbackState === MediaPlayer.PlayingState
            readonly property bool ended: player.mediaStatus === MediaPlayer.EndOfMedia
            readonly property bool failed: player.error !== MediaPlayer.NoError
            readonly property bool compact: controls.width < Theme.control(400)
            readonly property real aspect: video.sourceRect.height > 0 ? video.sourceRect.width / video.sourceRect.height : 16 / 9
            function pause() { player.pause() }
            function toggle() {
                if (playing) player.pause()
                else {
                    if (ended) player.position = 0
                    player.play()
                }
            }
            function mute() {
                if (!audio.volume) audio.volume = .75
                audio.muted = !audio.muted
            }
            MediaPlayer {
                id: player
                objectName: "studyVideoMedia"
                source: root.current.videoUrl || root.current.url || ""
                autoPlay: true
                videoOutput: video
                audioOutput: AudioOutput { id: audio }
            }
            Keys.onSpacePressed: toggle()
            Keys.onLeftPressed: if (player.seekable) player.position = Math.max(0, player.position - 5000)
            Keys.onRightPressed: if (player.seekable) player.position = Math.min(player.duration, player.position + 5000)
            Keys.onPressed: event => {
                if (event.key === Qt.Key_M) {
                    mute()
                    event.accepted = true
                }
            }

            MouseArea { anchors.fill: parent; onClicked: root.close() }
            RowLayout {
                id: heading
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20; topMargin: 14 }
                spacing: 12
                Glyph {
                    name: "file-video"; color: "white"
                    Layout.preferredWidth: Theme.icon(22); Layout.preferredHeight: Theme.icon(22)
                }
                Text {
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    text: root.current.display || root.current.title || root.current.name || ""
                    textFormat: Text.PlainText; elide: Text.ElideMiddle
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(15); font.weight: Font.DemiBold
                    color: "white"
                }
                PlayerButton {
                    glyph: "external-link"
                    hint: root.label("用系统播放器打开", "Open in system player")
                    onClicked: {
                        player.pause()
                        if (root.current.source === "remote") backend.remoteFiles.open(root.current, "external")
                        else backend.openChatboxPath(root.current.path, false)
                    }
                }
                ActionButton {
                    objectName: "closeVideoPreview"
                    Layout.preferredWidth: Theme.control(36); Layout.preferredHeight: Theme.control(36)
                    glyph: "x"; hint: I18n.t("关闭预览")
                    background: Rectangle { radius: width / 2; color: "#fafbfc" }
                    onClicked: root.close()
                }
            }

            Item {
                id: stage
                anchors { top: heading.bottom; bottom: controls.top; left: parent.left; right: parent.right
                          topMargin: 12; bottomMargin: 16; leftMargin: 24; rightMargin: 24 }
                Rectangle {
                    objectName: "studyVideoPicture"
                    anchors.centerIn: parent
                    width: Math.max(1, Math.min(stage.width, stage.height * deck.aspect))
                    height: width / deck.aspect
                    color: "#0b0e15"
                    VideoOutput {
                        id: video
                        anchors.fill: parent
                        fillMode: VideoOutput.PreserveAspectFit
                        endOfStreamPolicy: VideoOutput.KeepLastFrame
                    }
                    MouseArea {
                        anchors.fill: parent
                        enabled: !deck.failed
                        cursorShape: Qt.PointingHandCursor
                        onClicked: { deck.forceActiveFocus(); deck.toggle() }
                    }
                    BusyIndicator {
                        id: spinner
                        anchors.centerIn: parent
                        running: player.mediaStatus === MediaPlayer.LoadingMedia || player.mediaStatus === MediaPlayer.StalledMedia
                    }
                    Rectangle {
                        anchors.centerIn: parent
                        width: Theme.control(54); height: width; radius: width / 2
                        color: "#b0101520"; border.color: "#55ffffff"
                        visible: !deck.playing && !spinner.running && !deck.failed
                        Glyph {
                            anchors.centerIn: parent
                            width: Theme.icon(30); height: width; color: "white"
                            name: deck.ended ? "refresh-cw" : "audio-play"
                        }
                    }
                    Text {
                        anchors.centerIn: parent; width: parent.width - 32
                        visible: deck.failed
                        text: root.label("无法播放此视频，请尝试用系统播放器打开。", "Cannot play this video. Try the system player.")
                        wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: "white"
                    }
                }
            }

            Rectangle {
                id: controls
                anchors { bottom: parent.bottom; horizontalCenter: parent.horizontalCenter; bottomMargin: 18 }
                width: Math.max(1, Math.min(Theme.control(730), deck.width - 40))
                height: Theme.control(72)
                radius: Theme.control(16)
                color: "#ed242934"
                MouseArea { anchors.fill: parent }
                Track {
                    id: seek
                    objectName: "studyVideoSeek"
                    anchors { top: parent.top; left: parent.left; right: parent.right; topMargin: 4; leftMargin: 12; rightMargin: 12 }
                    height: Theme.control(20)
                    from: 0; to: Math.max(1, player.duration)
                    enabled: player.seekable
                    value: player.position
                    Accessible.name: root.label("播放进度", "Playback position")
                    onMoved: player.position = Math.round(value)
                }
                RowLayout {
                    anchors { left: parent.left; right: parent.right; top: seek.bottom; bottom: parent.bottom; leftMargin: 12; rightMargin: 12; bottomMargin: 8 }
                    spacing: deck.compact ? 1 : 5
                    PlayerButton {
                        objectName: "studyVideoToggle"
                        glyph: deck.playing ? "audio-pause" : "audio-play"
                        enabled: !deck.failed
                        hint: deck.playing ? root.label("暂停", "Pause") : deck.ended ? root.label("重播", "Replay") : root.label("播放", "Play")
                        onClicked: deck.toggle()
                    }
                    Text {
                        text: root.clock(seek.pressed ? seek.value : player.position)
                        color: "white"; font.family: Theme.monoFont; font.pixelSize: Theme.font(12)
                    }
                    Text {
                        text: " / " + root.clock(player.duration); color: "#afbbcd"
                        font.family: Theme.monoFont; font.pixelSize: Theme.font(12)
                    }
                    Item { Layout.fillWidth: true }
                    PlayerButton {
                        objectName: "studyVideoMute"
                        glyph: audio.muted ? "audio-muted" : "audio-volume"
                        hint: audio.muted ? root.label("取消静音", "Unmute") : root.label("静音", "Mute")
                        onClicked: deck.mute()
                    }
                    Track {
                        objectName: "studyVideoVolume"
                        visible: !deck.compact
                        Layout.preferredWidth: Theme.control(74); Layout.preferredHeight: Theme.control(26)
                        Accessible.name: root.label("音量", "Volume")
                        value: audio.muted ? 0 : audio.volume
                        onMoved: { audio.volume = value; audio.muted = value === 0 }
                    }
                    PlayerButton {
                        id: speed
                        objectName: "studyVideoSpeed"
                        visible: deck.width >= Theme.control(270)
                        rate: player.playbackRate + "×"
                        hint: root.label("播放速度", "Playback speed")
                        onClicked: speeds.visible ? speeds.close() : speeds.open()
                        Popup {
                            id: speeds
                            x: speed.width - width; y: -height - 5
                            padding: 5; focus: true
                            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                            background: Rectangle { radius: 9; color: "#252c3a"; border.color: "#4c5668" }
                            contentItem: Column {
                                Repeater {
                                    model: [.75, 1, 1.25, 1.5, 2]
                                    delegate: PlayerButton {
                                        required property real modelData
                                        objectName: "studyVideoRate_" + modelData
                                        width: Theme.control(78)
                                        rate: modelData + "×"
                                        highlighted: player.playbackRate === modelData
                                        onClicked: { player.playbackRate = modelData; speeds.close() }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    component PlayerButton: Button {
        id: control
        property string hint: ""
        property string glyph: ""
        property string rate: ""
        implicitWidth: Theme.control(rate ? 52 : 32); implicitHeight: Theme.control(32)
        padding: 0; hoverEnabled: true; focusPolicy: Qt.TabFocus
        Accessible.name: hint || rate
        background: Rectangle {
            radius: 7
            color: control.highlighted || control.pressed ? "#394866" : control.hovered ? "#303949" : "transparent"
            border.color: control.visualFocus ? root.highlight : "transparent"
        }
        contentItem: Item {
            Glyph {
                anchors.centerIn: parent
                visible: !!control.glyph
                name: control.glyph; color: "white"
                width: Theme.icon(21); height: width
            }
            Text {
                anchors.centerIn: parent; text: control.rate
                color: control.highlighted ? root.highlight : "white"
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold
            }
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        HoverTip { active: control.hovered && !control.down; text: control.hint }
    }

    component Track: Slider {
        id: control
        padding: 6
        hoverEnabled: true
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            x: control.leftPadding; width: control.availableWidth
            y: (control.height - height) / 2
            height: control.hovered || control.pressed ? 5 : 3
            radius: height / 2; color: "#485265"
            Rectangle {
                width: parent.width * control.position
                height: parent.height; radius: parent.radius
                color: root.highlight
            }
        }
        handle: Rectangle {
            x: control.leftPadding + control.position * control.availableWidth - width / 2
            y: (control.height - height) / 2
            width: control.hovered || control.pressed || control.visualFocus ? 12 : 9
            height: width; radius: width / 2
            color: "white"
        }
    }
}
