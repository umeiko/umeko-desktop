import QtQuick
import QtQuick.Controls
import QtQuick.Window
import QtQuick.Layouts
import QtQuick.Dialogs
import "PetImages.js" as PetImages

Window {
    id: root
    objectName: "desktopPetWindow"
    required property var pet
    // The native sprite remains logically visible while an external Sakiko
    // companion owns the rendered surface.  Keep this window alive so its
    // caption and task state can be handed back without rebuilding QML.
    readonly property bool externalActive: !!pet.externalActive
    readonly property var externalAnchor: pet.externalAnchor || ({})
    property bool hostResizing: false
    readonly property var state: pet.state
    readonly property var config: pet.config
    readonly property var assistant: pet.assistantStatus
    property string caption: ""
    property bool assistantCaption: false
    onAssistantCaptionChanged: if (pet) pet.setAssistantCaptionActive(assistantCaption)
    property bool modelFailureCaption: false
    property bool liveAudioCaption: false
    property var captionBoundaries: []
    property var speechTimeline: []
    property int revealedGlyphs: 0
    property real speechLift: 0
    readonly property string revealedCaption: revealedGlyphs ? caption.slice(0, captionBoundaries[revealedGlyphs - 1]) : ""
    property bool placed: false
    property bool dragged: false
    property real pressX: 0
    property real pressY: 0
    property real startX: 0
    property real startY: 0
    readonly property real tilt: 0
    readonly property var reminderCard: pet.reminderCard || []
    readonly property var soulState: pet.soulState || ({})
    property string reminderKeys: ""
    property bool rigFailed: false
    property string chosenExpression: ""
    readonly property string activeAppearance: state.appearance || ""
    readonly property string imageRevision: state.imageRevision || ""
    onImageRevisionChanged: rigFailed = false
    onActiveAppearanceChanged: {
        rigFailed = false
        chosenExpression = ""
    }
    readonly property bool usePuppet: !!state.spineDirectory && !state.rareIdle && !rigFailed
    readonly property url spriteSource: usePuppet ? (state.liveHit || (state.spineDirectory + "hit.png")) : state.source
    onUsePuppetChanged: if (!usePuppet && expressions) expressions.close()
    readonly property rect artRect: Qt.rect(art.x, art.y, art.width, art.height)
    readonly property rect bubbleRect: bubble.visible ? Qt.rect(bubble.x, bubble.y, bubble.width, bubble.height) : Qt.rect(0, 0, 0, 0)
    readonly property rect reminderRect: reminder.visible ? Qt.rect(reminder.x, reminder.y, reminder.width, reminder.height) : Qt.rect(0, 0, 0, 0)
    readonly property bool replySoundEnabled: assistantCaption && config.speechSoundEnabled && config.speechVoiceMode !== "off"
    readonly property bool speechBounceEnabled: replySoundEnabled && !config.paused && config.speechEngine === "bibibobo"
    property rect menuScreen: Qt.rect(0, 0, 0, 0)
    function updateInputMask() {
        if (visible) pet.inputMask.update(root, spriteSource, artRect, tilt, bubbleRect, reminderRect)
    }
    readonly property real maskScale: screen ? screen.devicePixelRatio : 1
    onMaskScaleChanged: pet.inputMask.rescale(root)
    onSpriteSourceChanged: Qt.callLater(updateInputMask)
    onArtRectChanged: Qt.callLater(updateInputMask)
    onBubbleRectChanged: Qt.callLater(updateInputMask)
    onReminderRectChanged: Qt.callLater(updateInputMask)
    onTiltChanged: Qt.callLater(updateInputMask)
    onSpeechBounceEnabledChanged: if (!speechBounceEnabled && bounce) stopSpeechBounce()
    onReplySoundEnabledChanged: {
        if (!replySoundEnabled) {
            liveAudioCaption = false
            if (speechTimeline.length) {
                speechTimeline = []
                typing.interval = config.speechIntervalMs
            }
        }
    }
    Connections {
        target: root.pet.inputMask
        function onChanged() { Qt.callLater(root.updateInputMask) }
    }
    function syncReminderCard() {
        if(!speech)return
        const keys=reminderCard.map(item=>item.id+":"+item.occurrence).join("|")
        if(keys && keys!==reminderKeys)clearCaption()
        reminderKeys=keys
    }
    function clearCaption(stopAudio = true) {
        if (externalActive && caption)
            pet.project_external_caption(stopAudio ? "cancel" : "end", {})
        typing.stop()
        speech.clipDuration = 0
        speech.stop()
        speech.waitedForTyping = false
        speech.audioMs = 0
        stopSpeechBounce()
        revealedGlyphs = 0
        captionBoundaries = []
        speechTimeline = []
        caption = ""
        assistantCaption = false
        modelFailureCaption = false
        liveAudioCaption = false
        if (stopAudio) pet.stopSpeechSound()
    }
    function projectCaption() {
        if (externalActive && caption)
            pet.project_external_caption("start", {text: caption, durationMs: speech.interval,
                                                    assistant: assistantCaption})
    }
    onExternalActiveChanged: {
        if (externalActive) projectCaption()
        if (taskWindow) taskWindow.scheduleFit()
    }
    function stopSpeechBounce() {
        bounce.stop()
        speechLift = 0
    }
    function showPreparedCaption(text, boundaries, timeline, durationMs, hasAudio) {
        clearCaption(false)
        if (!text) return
        assistantCaption = true
        modelFailureCaption = false
        liveAudioCaption = !!hasAudio
        captionBoundaries = boundaries
        speechTimeline = timeline || []
        caption = text
        typing.interval = speechTimeline.length ? 16 : config.speechIntervalMs
        speech.audioMs = hasAudio ? durationMs : 0
        revealGlyphs()
        if (revealedGlyphs < captionBoundaries.length) typing.start()
        speech.restart()
        if (!hasAudio) projectCaption()
    }
    function showCaption(text, assistant, modelFailure = false, keepClip = false) {
        if (assistant && !modelFailure && text && config.speechSoundEnabled
                && config.speechVoiceMode !== "off" && pet.usesAsyncTts()) {
            pet.enqueue_assistant_speech(text)
            return
        }
        // The host owns the queue. Replacing a bubble must preserve later utterances.
        clearCaption(!keepClip && (!assistant || modelFailure))
        if (!text) return
        assistantCaption = assistant
        modelFailureCaption = modelFailure
        liveAudioCaption = false
        captionBoundaries = pet.speechBoundaries(text)
        speechTimeline = replySoundEnabled ? pet.speakReply(text, captionBoundaries) : []
        caption = text
        typing.interval = speechTimeline.length ? 16 : assistant ? config.speechIntervalMs : 52
        revealGlyphs()
        if (revealedGlyphs < captionBoundaries.length) typing.start()
        speech.restart()
        if (!keepClip) projectCaption()
    }
    function revealGlyphs() {
        let next = revealedGlyphs
        if (speechTimeline.length) {
            const elapsed = pet.speechElapsedMs()
            while (next < speechTimeline.length && speechTimeline[next] <= elapsed) next++
        } else {
            next = Math.min(next + 1, captionBoundaries.length)
        }
        if (next === revealedGlyphs) return
        const start = revealedGlyphs ? captionBoundaries[revealedGlyphs - 1] : 0
        revealedGlyphs = next
        if (bubble.visible && speechBounceEnabled && caption.slice(start, captionBoundaries[next - 1]).trim())
            bounce.restart()
        if (revealedGlyphs >= captionBoundaries.length) {
            typing.stop()
            if (speech.waitedForTyping) speech.restart()
        }
    }
    function closeReminderCard(){clearCaption();pet.dismissReminders()}
    function viewReminderCard(){const id=reminderCard.length===1?reminderCard[0].id:"";closeReminderCard();pet.openReminders(id,false)}
    function localTime(value){return value?new Date(value).toLocaleString(Qt.locale(),"yyyy-MM-dd HH:mm"):I18n.t("无提醒时间")}
    onReminderCardChanged:syncReminderCard()
    property bool windowsReady: false
    Component.onCompleted: {
        pet.prepareWindows(root, taskWindow)
        windowsReady = true
        syncReminderCard()
        updateInputMask()
    }
    readonly property real baseHeight: config.size * 1.5 + 72
    readonly property real artHeight: config.size * 1.5
    readonly property real baseHeadTop: baseHeight - (art.item ? art.item.paintedHeight : artHeight) * (1 - (root.state.contentTop || 0))
    readonly property real maxExtraHeight: Math.max(0, (root.screen ? root.screen.desktopAvailableHeight : 1080) - baseHeight - 8)
    readonly property real extraBubbleHeight: bubble.visible
        ? Math.min(maxExtraHeight, Math.max(0, Math.ceil(bubble.height + 12 - baseHeadTop)))
        : 0
    property real lastExtraHeight: 0
    property real shiftedForBubble: 0
    readonly property int petWidth: config.size + 32
    readonly property int petHeight: Math.round(baseHeight + extraBubbleHeight)
    width: petWidth
    height: petHeight
    color: "transparent"
    visible: windowsReady && pet.visible && !externalActive
    transientParent: null
    // macOS hides Tool windows when another app is active. Keep a non-modal panel there.
    flags: (Qt.platform.os === "osx" ? Qt.Dialog : Qt.Tool) | Qt.FramelessWindowHint
           | (config.alwaysOnTop ? Qt.WindowStaysOnTopHint : 0)
    title: I18n.t("桌面伴侣")
    // Native geometry can change before the frame binding updates on a DPI transition.
    function currentFrame() {
        return externalActive ? effectivePetFrame : Qt.rect(x, y, width, height)
    }
    function bounds() { return effectiveBounds(currentFrame()) }
    readonly property rect effectivePetFrame: externalActive
        ? Qt.rect(Number(externalAnchor.x || 0), Number(externalAnchor.y || 0),
                  Number(externalAnchor.width || petWidth), Number(externalAnchor.height || petHeight))
        : Qt.rect(x, y, width, height)
    readonly property real effectiveHeadTop: externalActive && externalAnchor.headTop !== undefined
        ? Number(externalAnchor.headTop) : baseHeadTop
    function effectiveBounds(frame = effectivePetFrame) {
        const area = pet.screenBounds(Math.round(frame.x + frame.width / 2),
                                      Math.round(frame.y + frame.height / 2))
        return Qt.rect(area.x, area.y, area.width, area.height)
    }
    function openContextMenu(point) {
        const globalPoint = menu.parent.mapToGlobal(point)
        const area = pet.screenBounds(Math.round(globalPoint.x), Math.round(globalPoint.y))
        menuScreen = Qt.rect(area.x, area.y, area.width, area.height)
        menu.popup(menu.parent.mapFromGlobal(menu.fitToScreen(globalPoint, menu.width, menu.height)))
    }
    function place(reset) {
        const area = bounds()
        const pos = pet.position()
        const saved = !reset && (pos.x !== -1 || pos.y !== -1)
        shiftedForBubble = 0
        x = saved ? pos.x : area.x + area.width - width - 32
        y = saved ? pos.y : area.y + area.height - height - 28
        constrain()
        placed = true
    }
    function constrain() {
        const area = bounds()
        x = Math.round(Math.max(area.x, Math.min(area.x+area.width-width,x)))
        y = Math.round(Math.max(area.y, Math.min(area.y+area.height-height,y)))
    }
    onVisibleChanged: {
        if (visible) { if (!placed) place(false); else constrain(); Qt.callLater(updateInputMask) }
        else {
            hoverDwellTimer.stop()
            // Switching to the external renderer hides this native window
            // while retaining the active caption and composer queue.
            if (!pet.visible) {
                if (speech) clearCaption()
                if (taskComposer) taskComposer.close()
            }
            if (expressions) expressions.close()
        }
    }
    Connections {
        target: root.pet
        function onExternalComposerRequested() {
            if (root.externalActive && root.assistant.bound) root.openTaskComposer(true)
        }
        function onExternalAnchorChanged() { taskWindow.scheduleFit() }
    }
    onAssistantChanged: {
        if (taskComposer && (!assistant.bound || taskComposer.targetId !== assistant.id)) taskComposer.close()
    }
    onExtraBubbleHeightChanged: {
        const delta = extraBubbleHeight - lastExtraHeight
        lastExtraHeight = extraBubbleHeight
        if (!placed || !visible || delta === 0) return
        if (delta > 0) {
            const prevY = y
            y = Math.round(y - delta)
            constrain()
            shiftedForBubble += prevY - y
        } else {
            const restore = Math.min(shiftedForBubble, -delta)
            if (restore > 0) {
                y = Math.round(y + restore)
                shiftedForBubble -= restore
            }
            constrain()
        }
    }
    onWidthChanged: Qt.callLater(screenLayoutChanged)
    onHeightChanged: Qt.callLater(screenLayoutChanged)
    onClosing: close => { close.accepted = false; pet.ui("hide",{}) }
    Connections {
        target: root.pet
        function onSpeechPlaybackAborted() {
            root.liveAudioCaption = false
            if (root.speechTimeline.length) {
                root.speechTimeline = []
                typing.interval = root.config.speechIntervalMs
            }
        }
        function onSpeechAudioFinished(hasMore) {
            if (!root.assistantCaption) return
            root.liveAudioCaption = false
            if (root.revealedGlyphs < root.captionBoundaries.length) {
                root.revealedGlyphs = root.captionBoundaries.length
                typing.stop()
            }
            if (!hasMore) {
                speech.audioMs = 0
                speech.waitedForTyping = true
                speech.restart()
            }
        }
        function onAssistantSpeechPrepared(text, boundaries, timeline, durationMs, hasAudio) {
            if (!text) { root.clearCaption(); return }
            if (root.reminderCard.length) return
            root.showPreparedCaption(text.slice(0, 1024), boundaries, timeline, durationMs, hasAudio)
        }
        function onSpeechClipStarted(text, duration) {
            if (text === root.caption) {
                speech.clipDuration = duration + 500
                speech.restart()
            }
        }
        function onReaction(text) {
            // A pack reaction already scheduled its own clip. Clear only the old bubble.
            const keepClip = root.pet.isClipReaction()
            if (root.pet.awaitingSpeech() || root.assistantCaption && speech.running) return
            if(!text){root.clearCaption(!keepClip);return}
            if(root.reminderCard.length)return
            root.showCaption(text, false, false, keepClip)
        }
        function onSpeechReady(duration) {
            if (!root.assistantCaption) return
            speech.audioMs = duration
            speech.restart()
        }
        function onAssistantSpeech(text) {
            if(!text){root.clearCaption();return}
            if(root.reminderCard.length)return
            root.showCaption(text.slice(0,1024), true)
        }
        function onAssistantModelUnavailable(needsModel) {
            if (taskComposer.sending) taskComposer.close()
            if (root.reminderCard.length) return
            root.showCaption(needsModel
                ? I18n.t("还没有可用的模型，帮我选一个吧！")
                : I18n.t("模型服务暂时不可用，帮帮我吧！"), true, true)
        }
        function onResetPositionRequested() { root.place(true) }
    }
    function screenLayoutChanged() {
        if (!placed || !visible) return
        // Windows may retain the previous screen's pixel size at a seam.
        // Keep the logical size tied to the pet and its current speech bubble.
        if (width !== petWidth || height !== petHeight)
            setGeometry(x, y, petWidth, petHeight)
        if (!pointer.pressed) constrain()
        taskWindow.scheduleFit()
    }
    onScreenChanged: Qt.callLater(screenLayoutChanged)
    Connections {
        target: root.screen
        function onWidthChanged() { Qt.callLater(root.screenLayoutChanged) }
        function onHeightChanged() { Qt.callLater(root.screenLayoutChanged) }
        function onVirtualXChanged() { Qt.callLater(root.screenLayoutChanged) }
        function onVirtualYChanged() { Qt.callLater(root.screenLayoutChanged) }
        function onDesktopGeometryChanged() { Qt.callLater(root.screenLayoutChanged) }
        function onDevicePixelRatioChanged() { Qt.callLater(root.screenLayoutChanged) }
    }
    Timer {
        id:speech; objectName:"desktopPetSpeechTimer"
        property int clipDuration: 0
        property bool waitedForTyping: false
        property int audioMs: 0
        interval: {
            const extra = root.assistantCaption ? 2500 : 0
            if (root.modelFailureCaption) return Math.max(12000, root.pet.speechDuration(root.caption) + extra)
            if (audioMs) return audioMs + extra
            if (waitedForTyping) return 900 + extra
            if (root.assistantCaption) return root.pet.speechDuration(root.caption) + extra
            return Math.max(clipDuration, root.pet.speechDuration(root.caption), root.state.rareIdle ? 4200 : 2600, 900 + root.captionBoundaries.length * 68)
        }
        onTriggered: {
            if (typing.running) { waitedForTyping = true; return }
            if (root.pet.hasQueuedSpeech()) {
                const prev = root.caption
                root.pet.notifyCaptionFinished()
                if (root.caption === prev) restart()
                return
            }
            // A recorded reaction may outlast its short caption.
            root.clearCaption(false)
            root.pet.notifyCaptionFinished()
        }
    }
    Timer {
        id:typing
        repeat:true
        onTriggered:root.revealGlyphs()
    }
    SequentialAnimation {
        id:bounce
        NumberAnimation { target:root; property:"speechLift"; to:-Math.min(5,root.config.size*.025); duration:22; easing.type:Easing.OutQuad }
        NumberAnimation { target:root; property:"speechLift"; to:0; duration:36; easing.type:Easing.InOutQuad }
    }
    // Owned by the window so hiding it cancels pending loop callbacks.
    Timer { id:idleCycleCompletion; interval:0; onTriggered:root.pet.idleCycle() }
    // Compatibility for imported still images; built-in rare scenes are animated.
    Timer {
        interval: 4200; repeat: true
        running: root.visible && !root.config.paused && root.state.action === "idle" && !root.state.animated
        onTriggered: root.pet.idleCycle()
    }
    Rectangle {
        id:bubble; objectName:"desktopPetSpeechBubble"; anchors.horizontalCenter:parent.horizontalCenter
        readonly property int paddingX: 12
        readonly property real firstLineInset: root.assistantCaption ? soundToggle.x + soundToggle.width + 2 - paddingX : 0
        // Reserve the control only on the first line. Measure the complete reply
        // and lay out the animated prefix with exactly the same wrapping.
        function wrapCaption(line, availableWidth) {
            if (line.number === 0 && firstLineInset > 0) {
                line.width = Math.max(1, availableWidth - firstLineInset)
                line.x = firstLineInset
            }
        }
        readonly property real textWidth: width - paddingX * 2
        readonly property real bodyHeight: Math.max(captionMeasure.implicitHeight + 16,
                                                    root.assistantCaption ? soundToggle.height + 8 : 0)
        // Respect both letterboxing and the transparent margin inside the art.
        y:root.externalActive ? 4 : Math.max(4,art.y+art.height-(art.item?art.item.paintedHeight:art.height)*(1-(root.state.contentTop || 0))-height-8)
        z: root.assistantCaption ? 2 : 0
        width: Math.min(root.width, paddingX * 2 + Math.max(Math.ceil(captionUnwrapped.implicitWidth) + firstLineInset,
                                                            root.modelFailureCaption ? modelSettings.implicitWidth : 0))
        height: bodyHeight + (root.modelFailureCaption ? modelSettings.height + 6 : 0)
        radius:12
        color:Theme.surface;border.color:Theme.line;visible:!!root.caption && !root.reminderCard.length && (root.assistantCaption || !taskComposer.visible)
        Text {
            id:captionUnwrapped; visible:false
            text:root.caption;textFormat:Text.PlainText
            font.family:Theme.fontFamily;font.pixelSize:Theme.font(11)
        }
        Text {
            id: captionMeasure
            visible: false
            // Measure against the window limit before the bubble has a width.
            // Measuring against its old width can briefly displace the pet and composer.
            width: Math.max(1, root.width - bubble.paddingX * 2)
            text: root.caption
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font: captionUnwrapped.font
            onLineLaidOut: line => bubble.wrapCaption(line, width)
        }
        Text {
            objectName: "desktopPetSpeechText"
            x: bubble.paddingX; y: 8
            width: bubble.textWidth
            text: root.revealedCaption
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.ink
            font: captionUnwrapped.font
            onLineLaidOut: line => bubble.wrapCaption(line, width)
        }
        ActionButton {
            id: soundToggle
            objectName: "desktopPetSpeechSoundToggle"
            visible: root.assistantCaption
            anchors.left: parent.left; anchors.leftMargin: 6
            anchors.top: parent.top; anchors.topMargin: 4
            readonly property int iconSize: Theme.icon(15)
            width: Math.max(24, iconSize + 8); height: width
            // The hit area extends beyond the glyph. Never paint over line two.
            background: null
            glyph: root.config.speechSoundEnabled ? "audio-volume" : "audio-muted"
            contentItem: Item {
                Glyph {
                    anchors.centerIn: parent
                    width: soundToggle.iconSize; height: width
                    name: soundToggle.glyph
                    color: soundToggle.visualFocus ? Theme.accent : soundToggle.glyphColor
                }
            }
            Accessible.name: I18n.t(root.config.speechSoundEnabled ? "关闭伴侣声音" : "开启伴侣声音")
            onClicked: root.pet.ui("configure", {speechSoundEnabled: !root.config.speechSoundEnabled})
        }
        ActionButton {
            id: modelSettings
            objectName: "desktopPetModelSettings"
            visible: root.modelFailureCaption
            anchors.right: parent.right; anchors.rightMargin: 12
            anchors.bottom: parent.bottom; anchors.bottomMargin: 8
            height: Theme.control(28)
            width: Math.min(implicitWidth, parent.width - 24)
            primary: true
            text: I18n.t("去设置")
            onClicked: {
                taskComposer.close()
                root.clearCaption()
                root.pet.assistantSettingsRequested()
            }
        }
    }
    PetDueCard {
        id: reminder
        host: root
        visible: !root.externalActive && root.reminderCard.length > 0
        y: Math.max(4,art.y+art.height-(art.item?art.item.paintedHeight:art.height)*(1-(root.state.contentTop || 0))-height-8)
    }
    ExternalPetReminderWindow {
        id: reminderWindow
        objectName: "desktopPetExternalReminderWindow"
        host: root
        composerHeight: taskWindow.visible ? taskComposer.height : 0
        onYChanged: taskWindow.scheduleFit()
        onHeightChanged: taskWindow.scheduleFit()
        onVisibleChanged: taskWindow.scheduleFit()
    }
    Loader {
        id:art;objectName:"desktopPetAnimationLoader"
        anchors.horizontalCenter:parent.horizontalCenter;anchors.bottom:parent.bottom
        width:root.config.size;height:width*1.5
        active:root.visible
        sourceComponent:Component {
            Item {
                rotation:root.tilt
                transform: Translate { y:root.speechLift }
                function dragBy(x,y) {
                    if (root.usePuppet && picture.item) picture.item.dragBy(x,y)
                }
                function tap(x, y) {
                    if (root.usePuppet && picture.item)
                        picture.item.tap(x / width, (y - height + width) / width)
                }
                readonly property real paintedHeight:picture.item && picture.item.paintedHeight>0?picture.item.paintedHeight:height
                Loader {
                    id:picture
                    anchors.fill:parent
                    sourceComponent:root.usePuppet ? puppet : root.state.animated ? animation : still
                }
                Component {
                    id: puppet
                    YanamiPuppet {
                        id: livePet
                        skeleton: (root.state.appearance && root.state.spineDirectory) ? root.pet.petSkeleton() : ""
                        directory: root.state.spineDirectory
                        shaderDirectory: root.state.shaderDirectory || ""
                        atlasSource: PetImages.source(root.state, root.state.liveAtlas)
                        appearanceId: root.state.appearance || ""
                        action: root.state.action
                        paused: root.config.paused || !root.visible || root.hostResizing
                        performanceMode: root.config.performanceMode || "balanced"
                        dragging: pointer.pressed && root.dragged
                        tracking: pointer.containsMouse && !pointer.pressed && !paused
                        gazeTarget: tracking ? Qt.point(pointer.mouseX / pointer.width - .48,
                            (pointer.mouseY - pointer.height) / pointer.width + .52) : Qt.point(0,0)
                        cursorSampler: () => root.pet.cursorPosition()
                        amplitudeSampler: () => root.pet.speechAmplitude()
                        windowOrigin: Qt.point(root.x + art.x, root.y + art.y)
                        selectedFace: expressions.preview || root.chosenExpression
                        soulState: root.soulState
                        reply: root.assistantCaption ? root.caption : ""
                        spokenText: root.assistantCaption ? root.revealedCaption : ""
                        hasLiveAudio: root.liveAudioCaption
                        failedReply: root.modelFailureCaption
                        onFailed: {
                            const failedAtlas = atlasSource
                            Qt.callLater(() => {
                                if (picture.item === livePet && atlasSource === failedAtlas)
                                    root.rigFailed = true
                            })
                        }
                    }
                }
                Component {
                    id:animation
                    AnimatedImage {objectName:"desktopPetAnimation";
                        property int previousFrame: -1
                        onSourceChanged: previousFrame = -1
                        onCurrentFrameChanged: {
                            if (previousFrame > currentFrame && root.visible && !root.config.paused)
                                idleCycleCompletion.restart()
                            previousFrame = currentFrame
                        }
                        readonly property bool ready:status===Image.Ready
                        // AnimatedImage.cache would retain every frame of a movie.
                        readonly property string movieKey: !root.usePuppet && root.state.animated
                                                           ? PetImages.source(root.state, root.state.source) : ""
                        property string movieFile: ""
                        function changeMovie(next) {
                            const old = movieFile
                            movieFile = next
                            source = PetImages.source(root.state, next)
                            if (old && root.pet) root.pet.releaseMovieSource(old)
                        }
                        onMovieKeyChanged: changeMovie(movieKey ? root.pet.acquireMovieSource() : "")
                        Component.onDestruction: { playing = false; changeMovie("") }
                        fillMode:Image.PreserveAspectFit;verticalAlignment:Image.AlignBottom;cache:false;asynchronous:true;playing:!root.usePuppet && root.state.animated && root.visible && !root.config.paused;mipmap:false;onStatusChanged:if(status===Image.Error)root.showCaption(I18n.t("形象加载失败，请在伴侣设置中更换形象"),false)}
                }
                Component {
                    id: still
                    Image {
                        source: PetImages.source(root.state, root.state.source)
                        fillMode: Image.PreserveAspectFit
                        verticalAlignment: Image.AlignBottom
                        asynchronous: true
                        retainWhileLoading: true
                        mipmap: true
                    }
                }
            }
        }
    }
    MouseArea {
        id:pointer;objectName:"desktopPetPointer";anchors.fill:art
        acceptedButtons:Qt.LeftButton | Qt.RightButton;hoverEnabled:true;cursorShape:pressed?Qt.ClosedHandCursor:Qt.PointingHandCursor
        onEntered: {
            if (root.visible && !root.config.paused && !pointer.pressed && !menu.visible)
                hoverDwellTimer.restart()
        }
        onExited: hoverDwellTimer.stop()
        onPressed:mouse => {
            hoverDwellTimer.stop()
            root.dragged=false
            const cursor = root.pet.cursorPosition()
            root.pressX=cursor.x;root.pressY=cursor.y;root.startX=root.x;root.startY=root.y
            if (mouse.button === Qt.RightButton)
                root.openContextMenu(mapToItem(menu.parent, mouse.x, mouse.y))
        }
        onPositionChanged:mouse => {
            if(!(pressedButtons & Qt.LeftButton))return
            const cursor = root.pet.cursorPosition()
            const dx=cursor.x-root.pressX,dy=cursor.y-root.pressY
            if(!root.dragged && Math.abs(dx)+Math.abs(dy)<7)return
            if(!root.dragged){root.dragged=true;root.pet.interact("drag")}
            // Move both windows before returning to the renderer. Waiting for
            // xChanged/yChanged can show the old surface at the new scale.
            if (art.item) art.item.dragBy(root.startX+dx-root.x,root.startY+dy-root.y)
            root.setGeometry(root.startX + dx, root.startY + dy, root.petWidth, root.petHeight)
            taskWindow.fit()
        }
        onReleased:mouse => {
            if(mouse.button!==Qt.LeftButton)return
            if(root.dragged){root.pet.notifyDragReturn();root.shiftedForBubble=0;root.constrain();root.pet.savePosition(root.x,root.y+Math.round(root.extraBubbleHeight))}
            else {
                if (art.item) art.item.tap(mouse.x, mouse.y)
                root.pet.interact("tap")
            }
        }
        onDoubleClicked: mouse => {
            if (mouse.button === Qt.LeftButton && !root.dragged) root.openTaskComposer()
        }
        onCanceled: {
            hoverDwellTimer.stop()
            if(root.dragged){root.shiftedForBubble=0;root.constrain();root.pet.savePosition(root.x,root.y+Math.round(root.extraBubbleHeight))}
        }
    }
    Timer {
        id: hoverDwellTimer
        interval: 1200
        repeat: false
        onTriggered: {
            if (pointer.containsMouse && !pointer.pressed && root.visible
                    && !root.config.paused && !menu.visible)
                root.pet.interact("hover")
        }
    }
    DropArea {
        id: petDropArea
        objectName: "desktopPetDropArea"
        anchors.fill: art
        keys: ["text/uri-list"]
        onEntered: drag => {
            if (drag.hasUrls && root.assistant.bound) {
                drag.accept(Qt.CopyAction)
                bounce.restart()
            } else {
                drag.accepted = false
            }
        }
        onDropped: drop => {
            if (!drop.hasUrls || !root.assistant.bound) return
            const urls = []
            for (let i = 0; i < drop.urls.length; ++i) urls.push(String(drop.urls[i]))
            if (urls.length && root.pet.addTaskAttachments(urls)) {
                drop.acceptProposedAction()
                root.raise()
                root.requestActivate()
                root.openTaskComposer(true)
            }
        }
    }
    function openTaskComposer(deferActivation = false) {
        if (!root.assistant.bound) return
        if (taskComposer.targetId !== root.assistant.id) taskInput.clear()
        taskComposer.targetId = root.assistant.id
        taskComposer.error = ""
        taskComposer.activationPhase = "opening"
        taskWindow.fit(true)
        if (taskComposer.notificationBlocked) {
            taskComposer.activationPhase = "closed"
            return
        }
        taskComposer.activationPhase = deferActivation ? "awaiting_activation" : "active"
        pet.setExternalTracking(true)
        taskComposer.open()
        if (deferActivation) {
            activationGrace.restart()
            Qt.callLater(() => {
                if (!taskComposer.visible) return
                taskWindow.raise()
                taskWindow.requestActivate()
                taskInput.forceActiveFocus(Qt.PopupFocusReason)
            })
        }
    }
    // A non-modal tool window does not grab/rewrite pet mouse events.
    Window {
        id: taskWindow
        objectName: "desktopPetTaskWindow"
        transientParent: root.externalActive ? null : root
        color: "transparent"
        flags: Qt.Tool | Qt.FramelessWindowHint | (root.config.alwaysOnTop ? Qt.WindowStaysOnTopHint : 0)
        visible: taskComposer.visible
        // A native DPI change can resize this window without changing the popup.
        // Always derive its geometry from the content, never from that stale size.
        property int widthLimit: 400
        property bool applyingGeometry: false
        readonly property rect petFrame: root.effectivePetFrame
        readonly property var notice: reminder.visible ? reminder : bubble.visible && root.assistantCaption ? bubble : null
        readonly property real headTop: root.externalActive ? root.effectiveHeadTop : notice ? notice.y
            : art.y + art.height - (art.item ? art.item.paintedHeight : art.height) * (1 - (root.state.contentTop || 0))
        readonly property real noticeBottom: notice ? notice.y + notice.height : 0
        function fit(opening = false) {
            if (!visible && !opening) return
            const frame = root.currentFrame()
            const area = root.effectiveBounds(frame)
            widthLimit = Math.max(1, area.width - 16)
            const w = taskComposer.width
            const h = taskComposer.height
            const left = frame.x + (frame.width - w) / 2
            const top = (root.externalActive ? (reminderWindow.visible ? reminderWindow.y : headTop) : frame.y + headTop) - h - 8
            const minimum = area.y + 8
            const maximum = area.y + area.height - h - 8
            const below = reminderWindow.visible ? reminderWindow.y + reminderWindow.height + 8 : frame.y + noticeBottom + 8
            const aboveFits = top >= minimum && top <= maximum
            const belowFits = below >= minimum && below <= maximum
            // Prefer above the notice; use below near the top edge. Only
            // hide the capsule if neither placement can leave it readable.
            const hasNotice = !!(notice || reminderWindow.visible)
            const preferred = hasNotice && !aboveFits && belowFits ? below : top
            const tx = Math.round(Math.max(area.x + 8, Math.min(area.x + area.width - w - 8, left)))
            const ty = Math.round(Math.max(minimum, Math.min(maximum, preferred)))
            taskComposer.notificationBlocked = hasNotice && !aboveFits && !belowFits
            if (x === tx && y === ty && width === w && height === h) return
            applyingGeometry = true
            setGeometry(tx, ty, w, h)
            applyingGeometry = false
        }
        // Coalesce both axes and any scale change from the same move. Ignore
        // synchronous echoes of setGeometry, but repair late native resizes.
        function scheduleFit() {
            if (visible && !applyingGeometry) Qt.callLater(fit)
        }
        onPetFrameChanged: scheduleFit()
        onHeadTopChanged: scheduleFit()
        onNoticeBottomChanged: scheduleFit()
        onScreenChanged: scheduleFit()
        onVisibleChanged: scheduleFit()
        onXChanged: scheduleFit()
        onYChanged: scheduleFit()
        onWidthChanged: scheduleFit()
        onHeightChanged: scheduleFit()
        onActiveChanged: {
            if (active && taskComposer.activationPhase === "awaiting_activation") {
                taskComposer.activationPhase = "active"
                activationGrace.stop()
            }
        }
        onClosing: event => { event.accepted = false; taskComposer.close() }
        Timer {
            id: activationGrace
            interval: 1200
            repeat: false
            onTriggered: if (taskWindow.active && taskComposer.activationPhase === "awaiting_activation")
                taskComposer.activationPhase = "active"
        }
        // Defer focus checks so pet-to-input transitions, file pickers, drag-drops, and IME composition
        // do not dismiss the draft. No global mouse grab is used.
        Timer {
            interval: 150; repeat: true; running: taskComposer.opened
            onTriggered: {
                if ((taskComposer.activationPhase === "awaiting_activation" && activationGrace.running)
                        || taskComposer.activationPhase === "opening")
                    return
                const cursor = root.pet.cursorPosition()
                const overPet = root.externalActive && cursor.x >= taskWindow.petFrame.x
                    && cursor.y >= taskWindow.petFrame.y
                    && cursor.x < taskWindow.petFrame.x + taskWindow.petFrame.width
                    && cursor.y < taskWindow.petFrame.y + taskWindow.petFrame.height
                const pointerInside = overPet || (cursor.x >= taskWindow.x && cursor.y >= taskWindow.y
                    && cursor.x < taskWindow.x + taskWindow.width && cursor.y < taskWindow.y + taskWindow.height)
                // Windows can leave foreground ownership with the external renderer.
                if (root.externalActive && taskComposer.activationPhase === "awaiting_activation"
                        && Qt.application.state !== Qt.ApplicationActive)
                    return
                if (!taskWindow.active && !root.active && !pointerInside && !taskInput.inputMethodComposing
                    && !taskComposer.pickingAttachment)
                    taskComposer.close()
            }
        }
        FileDialog {
            id: taskFileDialog
            objectName: "desktopPetTaskFileDialog"
            title: I18n.t("选择文件或图片")
            fileMode: FileDialog.OpenFiles
            onAccepted: {
                taskComposer.pickingAttachment = false
                const urls = []
                for (let i = 0; i < selectedFiles.length; ++i)
                    urls.push(String(selectedFiles[i]))
                if (urls.length) root.pet.addTaskAttachments(urls)
                taskWindow.requestActivate()
                taskInput.forceActiveFocus()
            }
            onRejected: {
                taskComposer.pickingAttachment = false
                taskWindow.requestActivate()
                taskInput.forceActiveFocus()
            }
        }
        PidPopup {
            id: taskComposer
            objectName: "desktopPetTaskComposer"
            parent: taskWindow.contentItem
            popupType: Popup.Item
            property string targetId: ""
            property string error: ""
            property bool sending: false
            property bool notificationBlocked: false
            property bool pickingAttachment: false
            property string activationPhase: "closed"
            readonly property var attachmentItems: root.pet.taskAttachments || []
            readonly property real attachmentOffset: attachmentItems.length > 0 ? Theme.control(32) : 0
            readonly property color inputBlue: Theme.dark ? "#83b7ff" : "#2463c4"
            readonly property bool controlFocused: taskInput.activeFocus || taskAttach.activeFocus || taskSend.activeFocus || taskDesktop.activeFocus
            opacity: notificationBlocked ? 0 : animationProgress
            onNotificationBlockedChanged: if (notificationBlocked && visible) close()
            modal: false
            width: Math.min(Theme.control(400), taskWindow.widthLimit)
            height: Math.ceil(taskScroll.height + attachmentOffset + Theme.control(12))
            onWidthChanged: taskWindow.scheduleFit()
            onHeightChanged: taskWindow.scheduleFit()
            padding: 0
            // Native popups may extend beyond the small, masked pet window.
            // Fit to the work area ourselves instead of shrinking to its parent.
            margins: -1
            focus: true
            closePolicy: (taskInput.inputMethodComposing || pickingAttachment) ? Popup.NoAutoClose : Popup.CloseOnEscape
            onAboutToHide: {
                activationPhase = "closed"
                activationGrace.stop()
                root.pet.setExternalTracking(false)
                Qt.inputMethod.reset()
            }
            onOpened: {
                if (root.externalActive || activationGrace.running) return
                taskWindow.requestActivate()
                taskInput.forceActiveFocus(Qt.PopupFocusReason)
                Qt.inputMethod.update(Qt.ImQueryAll)
            }
            function submit() {
                if (sending || (!taskInput.text.trim().length && !attachmentItems.length)) return
                Qt.inputMethod.commit()
                if (taskInput.inputMethodComposing) return
                sending = true
                const result = root.pet.sendTask(taskInput.text, targetId)
                sending = false
                if (result.ok) { taskInput.clear(); close() }
                else if (result.status !== "model_unavailable") { error = I18n.t(result.error); taskInput.forceActiveFocus() }
            }
            component ComposerButton: Button {
                id:key
                property bool primary:false
                property string glyph:""
                implicitWidth:Theme.control(primary?30:26)
                implicitHeight:implicitWidth
                padding:0;hoverEnabled:true
                Accessible.name:text
                ToolTip.visible:hovered;ToolTip.delay:700;ToolTip.text:Accessible.name
                HoverHandler {cursorShape:key.enabled?Qt.PointingHandCursor:Qt.ArrowCursor}
                background:Item {
                    MachinedButtonFace {anchors.fill:parent;visible:key.primary;pressed:key.down;focused:key.visualFocus;active:key.enabled}
                    Rectangle {
                        visible:!key.primary;y:key.down?1:0;width:parent.width;height:parent.height-1;radius:width/2
                        border.color:key.visualFocus?taskComposer.inputBlue:Theme.dark?"#232a33":"#b1b8c0"
                        gradient:Gradient {
                            GradientStop {position:0;color:key.down?Theme.dark?"#2e3640":"#ccd2d9":Theme.dark?"#555e69":"#fafcfd"}
                            GradientStop {position:1;color:Theme.dark?"#343e49":"#d1d8df"}
                        }
                        Rectangle {anchors.fill:parent;anchors.margins:1;radius:width/2;color:"transparent";border.color:Theme.dark?"#30ffffff":"#c0ffffff"}
                    }
                }
                contentItem:Item {
                    // A light lower cut edge, a dark upper recess and blue ink.
                    Glyph {anchors.centerIn:parent;anchors.verticalCenterOffset:(key.down?1:0)+0.8;name:key.glyph;width:Theme.icon(key.primary?16:13);height:width;color:Theme.dark?"#c5d3df":"#ffffff";opacity:key.enabled?0.95:0.5}
                    Glyph {anchors.centerIn:parent;anchors.verticalCenterOffset:(key.down?1:0)-0.4;name:key.glyph;width:Theme.icon(key.primary?16:13);height:width;color:"#465767";opacity:key.enabled?0.8:0.35}
                    Glyph {anchors.centerIn:parent;anchors.verticalCenterOffset:key.down?1:0;name:key.glyph;width:Theme.icon(key.primary?16:13);height:width;color:key.primary?(key.enabled?"#355d80":"#84929e"):Theme.dark?"#d2d9df":"#6e7e8d"}
                }
            }
            background:Rectangle {
                objectName:"desktopPetTaskSurface"
                radius:taskComposer.attachmentItems.length > 0 ? Theme.control(16) : height/2;border.width:1
                border.color:taskComposer.error?Theme.danger:Theme.dark?"#202329":"#aab1ba"
                gradient:Gradient {GradientStop {position:0;color:Theme.dark?"#4b5058":"#f5f6f8"} GradientStop {position:1;color:Theme.dark?"#363a41":"#dce0e5"}}
                Rectangle {anchors.fill:parent;anchors.margins:1;radius:parent.radius;color:"transparent";border.color:Theme.dark?"#18ffffff":"#c0ffffff"}
            }
            contentItem:Item {
                enabled:taskComposer.desiredOpen && !taskComposer.notificationBlocked
                DropArea {
                    anchors.fill: parent
                    keys: ["text/uri-list"]
                    onEntered: drag => { if (drag.hasUrls) drag.accept(Qt.CopyAction) }
                    onDropped: drop => {
                        if (!drop.hasUrls) return
                        const urls = []
                        for (let i = 0; i < drop.urls.length; ++i) urls.push(String(drop.urls[i]))
                        if (urls.length) root.pet.addTaskAttachments(urls)
                        drop.acceptProposedAction()
                    }
                }
                Flickable {
                    id: taskAttachmentsBar
                    objectName: "desktopPetTaskAttachments"
                    visible: taskComposer.attachmentItems.length > 0
                    anchors.left: parent.left; anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.leftMargin: Theme.control(8); anchors.rightMargin: Theme.control(8)
                    anchors.topMargin: Theme.control(6)
                    height: visible ? Theme.control(26) : 0
                    clip: true
                    contentWidth: taskAttachmentRow.implicitWidth
                    contentHeight: height
                    boundsBehavior: Flickable.StopAtBounds
                    Row {
                        id: taskAttachmentRow
                        spacing: Theme.control(5)
                        height: parent.height
                        Repeater {
                            model: taskComposer.attachmentItems
                            Rectangle {
                                id: petChip
                                required property var modelData
                                objectName: "desktopPetTaskAttachment_" + modelData.id
                                height: Theme.control(24)
                                width: chipRow.implicitWidth + Theme.control(10)
                                radius: Theme.control(12)
                                color: Theme.dark ? "#2c313a" : "#ffffff"
                                border.color: Theme.dark ? "#434b57" : "#c7cfd8"
                                ToolTip.visible: chipHover.hovered; ToolTip.delay: 500; ToolTip.text: modelData.path || modelData.name
                                HoverHandler { id: chipHover }
                                Row {
                                    id: chipRow
                                    anchors.centerIn: parent
                                    spacing: Theme.control(4)
                                    Rectangle {
                                        visible: petChip.modelData.kind === "image" && !!petChip.modelData.preview
                                        width: Theme.control(18); height: width; radius: Theme.control(4)
                                        clip: true; anchors.verticalCenter: parent.verticalCenter
                                        color: Theme.dark ? "#1d2128" : "#eef2f6"
                                        Image {
                                            anchors.fill: parent
                                            source: petChip.modelData.preview || ""
                                            fillMode: Image.PreserveAspectCrop
                                            asynchronous: true; mipmap: true; smooth: true
                                        }
                                    }
                                    Glyph {
                                        visible: petChip.modelData.kind !== "image" || !petChip.modelData.preview
                                        name: petChip.modelData.kind === "folder" ? "folder" : "file"
                                        width: Theme.icon(12); height: width
                                        color: Theme.muted
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                    Text {
                                        text: petChip.modelData.name || ""
                                        textFormat: Text.PlainText
                                        color: Theme.ink
                                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                                        elide: Text.ElideMiddle
                                        width: Math.min(implicitWidth, Theme.control(110))
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                    AbstractButton {
                                        id: chipRemove
                                        objectName: "desktopPetTaskAttachmentRemove_" + petChip.modelData.id
                                        width: Theme.control(16); height: width
                                        anchors.verticalCenter: parent.verticalCenter
                                        hoverEnabled: true
                                        Accessible.name: I18n.t("移除附件")
                                        onClicked: root.pet.removeTaskAttachment(petChip.modelData.id)
                                        background: Rectangle {
                                            radius: width / 2
                                            color: chipRemove.hovered ? (Theme.dark ? "#464f5c" : "#e3e8ee") : "transparent"
                                        }
                                        contentItem: Glyph {
                                            anchors.centerIn: parent
                                            name: "x"; width: Theme.icon(10); height: width
                                            color: Theme.muted
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                ComposerButton {
                    id: taskAttach; objectName: "desktopPetTaskAttach"
                    anchors.left: parent.left; anchors.leftMargin: Theme.control(5)
                    anchors.verticalCenter: taskScroll.verticalCenter
                    glyph: "paperclip"; text: I18n.t("添加附件")
                    onClicked: {
                        taskComposer.pickingAttachment = true
                        taskFileDialog.open()
                    }
                }
                ScrollView {
                    id: taskScroll
                    anchors.left: taskAttach.right; anchors.right: taskDesktop.left
                    anchors.leftMargin: 5*Theme.fontScale; anchors.rightMargin: 5*Theme.fontScale
                    anchors.bottom: parent.bottom; anchors.bottomMargin: Theme.control(6)
                    readonly property real singleLineHeight: Theme.control(28)
                    readonly property real verticalInset: Math.max(0, (singleLineHeight - taskFont.height) / 2)
                    height: taskInput.lineCount <= 1 ? singleLineHeight
                        : Math.min(taskInput.contentHeight + 2 * verticalInset, Theme.control(104))
                    clip: true
                    contentWidth: availableWidth
                    FontMetrics { id: taskFont; font: taskInput.font }
                    ChatInput {
                        id: taskInput; objectName: "desktopPetTaskInput"
                        pasteFiles: () => root.pet.pasteTaskAttachments()
                        leftPadding: 9*Theme.fontScale; rightPadding: 8*Theme.fontScale
                        topPadding: taskScroll.verticalInset; bottomPadding: taskScroll.verticalInset
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, true)
                        color: Theme.ink; wrapMode: TextArea.Wrap; selectByMouse: true
                        background: null
                        Accessible.name: I18n.t("给悬浮小助手派活")
                        Accessible.description: taskComposer.error
                        onTextChanged: taskComposer.error = ""
                        KeyNavigation.priority: KeyNavigation.BeforeItem
                        KeyNavigation.tab: taskDesktop
                        Keys.onPressed: event => {
                            if (event.matches(StandardKey.Paste) && taskInput.pasteFiles()) event.accepted = true
                        }
                        Keys.onEscapePressed: event => {
                            if (inputMethodComposing) { Qt.inputMethod.reset(); event.accepted = true }
                            else event.accepted = false
                        }
                        onSubmitted: taskComposer.submit()
                    }
                    background:Rectangle {
                        radius:Math.min(height/2,Theme.control(14));color:Theme.dark?"#25292f":"#fdfefe"
                        border.color:taskComposer.error?Theme.danger:taskInput.activeFocus?Qt.alpha(taskComposer.inputBlue,0.75):Theme.dark?"#181b20":"#a8afb7"
                        Rectangle {x:8;y:1;width:parent.width-16;height:2;radius:1;gradient:Gradient {GradientStop {position:0;color:Theme.dark?"#40000000":"#20000000"} GradientStop {position:1;color:"transparent"}}}
                        Rectangle {x:5;y:parent.height-1;width:parent.width-10;height:1;color:Theme.dark?"#20ffffff":"#e0ffffff"}
                    }
                }
                ComposerButton {
                    id:taskDesktop;objectName:"desktopPetTaskDesktop"
                    anchors.right:taskSend.left;anchors.rightMargin:5*Theme.fontScale;anchors.verticalCenter:taskScroll.verticalCenter
                    glyph:"external-link";Accessible.name:I18n.t("打开 Umeko")
                    onClicked:{taskComposer.close();root.pet.restoreRequested()}
                }
                ComposerButton {
                    id:taskSend;objectName:"desktopPetTaskSend"
                    anchors.right:parent.right;anchors.rightMargin:Theme.control(5);anchors.verticalCenter:taskScroll.verticalCenter
                    primary:true;glyph:"arrow-up";text:I18n.t("发送")
                    enabled:(taskInput.text.trim().length>0 || taskComposer.attachmentItems.length>0) && !taskComposer.sending
                    onClicked:taskComposer.submit()
                }
            }
            ToolTip {
                parent: taskComposer.contentItem
                x: 0
                y: -height - 8
                width: Math.min(implicitWidth, taskComposer.width)
                visible: taskComposer.opened && taskComposer.error.length > 0
                text: taskComposer.error
                padding: 10
                background: Rectangle { radius: 10; color: Theme.surface; border.color: Theme.danger }
                contentItem: Text {
                    text: taskComposer.error; textFormat: Text.PlainText
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
                    color: Theme.ink; wrapMode: Text.Wrap
                }
            }
        }
    }
    component PetMenu: FloatingMenu {
        id: petMenu
        popupType: Popup.Window
        constrainToWindow: false
        readonly property rect screenArea: root.menuScreen.width ? root.menuScreen : root.bounds()
        readonly property int screenInset: 8
        width: Math.min(implicitWidth, screenArea.width - 2 * screenInset)
        height: Math.min(implicitHeight, screenArea.height - 2 * screenInset)
        function fitToScreen(point, menuWidth, menuHeight) {
            return Qt.point(
                Math.max(screenArea.x + screenInset,
                         Math.min(point.x, screenArea.x + screenArea.width - menuWidth - screenInset)),
                Math.max(screenArea.y + screenInset,
                         Math.min(point.y, screenArea.y + screenArea.height - menuHeight - screenInset)))
        }
        function fitPopupToScreen() {
            if (!visible || !parent) return
            const popupWindow = contentItem.Window.window
            const parentWindow = parent.Window.window
            if (!popupWindow || popupWindow === parentWindow) return
            let left = popupWindow.x
            // A cascading submenu may have opened on a neighboring display.
            // Flip it to the left when there is room beside its parent.
            if (parentWindow && parentWindow !== root
                && left + popupWindow.width > screenArea.x + screenArea.width - screenInset
                && parentWindow.x - popupWindow.width >= screenArea.x + screenInset)
                left = parentWindow.x - popupWindow.width
            const fitted = fitToScreen(Qt.point(left, popupWindow.y), popupWindow.width, popupWindow.height)
            if (popupWindow.x !== fitted.x) popupWindow.x = fitted.x
            if (popupWindow.y !== fitted.y) popupWindow.y = fitted.y
        }
        delegate: ContextAction {
            glyph: ({
                desktopPetReminderMenu: "clock",
                desktopPetSizeMenu: "sliders"
            })[subMenu ? subMenu.objectName : ""] || "pet"
        }
        Connections {
            target: petMenu
            function onAboutToShow() {
                hoverDwellTimer.stop()
                // Retain stacking after toggling the pet's always-on-top flag.
                const popupWindow = petMenu.contentItem.Window.window
                popupWindow.flags |= Qt.WindowStaysOnTopHint
                popupWindow.raise()
            }
            function onOpened() { Qt.callLater(petMenu.fitPopupToScreen) }
            function onWidthChanged() { if (petMenu.visible) Qt.callLater(petMenu.fitPopupToScreen) }
            function onHeightChanged() { if (petMenu.visible) Qt.callLater(petMenu.fitPopupToScreen) }
        }
    }
    PetExpressionPicker {
        id: expressions
        sheetSource: PetImages.source(root.state, root.state.liveFaces ||
                                      (root.state.spineDirectory ? root.state.spineDirectory + "faces.png" : ""))
        chosen: root.chosenExpression
        onPicked: name => root.chosenExpression = name
    }
    component PetSeparator: MenuSeparator {
        contentItem: Rectangle { implicitHeight: 1; color: Theme.line }
    }
    PetMenu {
        id: menu; objectName: "desktopPetContextMenu"
        ContextAction { text: I18n.t("打开 Umeko"); glyph: "external-link"; onTriggered: root.pet.restoreRequested() }
        PetMenu {
            objectName: "desktopPetReminderMenu"; title: I18n.t("提醒与待办") + " (" + root.pet.reminderItems.length + ")"
            ContextAction { visible: root.pet.reminderItems.length === 0; text: I18n.t("暂无待办"); enabled: false }
            Repeater {
                model: root.pet.reminderItems.slice(0, 3)
                ContextAction {
                    required property var modelData
                    text: modelData.title + " · " + root.localTime(modelData.dueAt)
                    implicitWidth: Theme.control(300)
                    onTriggered: root.pet.openReminders(modelData.id, false)
                }
            }
            PetSeparator {}
            ContextAction { objectName: "desktopPetReminderNewMenu"; text: I18n.t("新增事项…"); glyph: "plus"; onTriggered: root.pet.openReminders("", true) }
            ContextAction { objectName: "desktopPetReminderManageMenu"; text: I18n.t("管理全部…"); glyph: "sliders"; onTriggered: root.pet.openReminders("", false) }
        }
        ContextAction { text: I18n.t("伴侣设置"); glyph: "settings"; onTriggered: root.pet.settingsRequested() }
        PetSeparator {}
        PetMenu {
            objectName: "desktopPetAppearanceMenu"; title: I18n.t("动画形象")
            Repeater {
                model: root.pet.appearances
                ContextAction {
                    required property var modelData
                    objectName: "desktopPetAppearance_" + modelData.id
                    text: modelData.name; glyph: "pet"
                    checkable: true; checked: root.config.appearance === modelData.id
                    onTriggered: root.pet.ui("selectAppearance", {id: modelData.id})
                }
            }
        }
        ContextAction { objectName: "desktopPetPauseAction"; text: I18n.t("暂停动作"); glyph: "stop"; checkable: true; checked: root.config.paused; onTriggered: root.pet.ui("configure", {paused: !root.config.paused}) }
        ContextAction { objectName: "desktopPetPinAction"; text: I18n.t("保持置顶"); glyph: "pin"; checkable: true; checked: root.config.alwaysOnTop; onTriggered: root.pet.ui("configure", {alwaysOnTop: !root.config.alwaysOnTop}) }
        PetMenu {
            objectName: "desktopPetSizeMenu"; title: I18n.t("伴侣大小")
            Repeater {
                model: [96, 128, 160, 192, 224, 256, 288, 320]
                ContextAction {
                    required property int modelData
                    objectName: "desktopPetSize_" + modelData
                    text: modelData + " px"
                    checkable: true
                    checked: root.config.size === modelData
                    onTriggered: {
                        const size = modelData
                        Qt.callLater(() => root.pet.ui("configure", {size: size}))
                    }
                }
            }
        }
        ContextAction {
            objectName: "desktopPetPersonaAction"
            text: I18n.t("人格管理")
            glyph: "spark"
            onTriggered: root.pet.openPersonaManager()
        }
        ContextAction { text: I18n.t("重置位置"); glyph: "refresh"; onTriggered: root.pet.ui("resetPosition", {}) }
        PetSeparator {}
        ContextAction {
            objectName: "desktopPetSoundAction"
            text: I18n.t(root.config.speechSoundEnabled ? "静音" : "启用声音")
            glyph: root.config.speechSoundEnabled ? "audio-muted" : "audio-volume"
            onTriggered: root.pet.ui("configure", {speechSoundEnabled: !root.config.speechSoundEnabled})
        }
        ContextAction { text: I18n.t("隐藏桌面伴侣"); glyph: "eye-off"; onTriggered: root.pet.ui("hide", {}) }
    }
}
