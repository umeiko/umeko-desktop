import QtQuick
import "YanamiLiveRig.js" as Live

Item {
    id: puppet
    objectName: "desktopPetAnimation"
    required property string skeleton
    required property string directory
    property string shaderDirectory: ""
    property string atlasSource: ""
    property string appearanceId: ""
    required property string action
    required property bool paused
    property string performanceMode: "balanced"
    readonly property int targetFps: performanceMode === "high" ? 60 : performanceMode === "low" ? 15 : 30
    readonly property int cursorPollMs: performanceMode === "high" ? 33 : performanceMode === "low" ? 120 : 66
    required property bool dragging
    required property string selectedFace
    required property string reply
    required property string spokenText
    property bool hasLiveAudio: false
    required property bool failedReply
    // Optional hooks from DesktopPetWindow for global gentle gaze & acoustic lip-sync
    property var cursorSampler: null
    property var amplitudeSampler: null
    property point windowOrigin: Qt.point(0, 0)
    property var soulState: ({})
    signal failed()

    readonly property real paintedHeight: width
    readonly property string shaderBase: shaderDirectory || (directory ? directory + "shaders/" : "")
    readonly property string resolvedAtlas: atlasSource || (directory ? directory + "atlas.png" : "")
    readonly property url softwareAtlas: meshActive ? "" : atlasImg.source
    readonly property real canvasW: (rig && rig.canvas && rig.canvas[0] > 0) ? rig.canvas[0] : 1254.0
    readonly property real canvasH: (rig && rig.canvas && rig.canvas[1] > 0) ? rig.canvas[1] : 1254.0
    readonly property real atlasW: (rig && rig.atlas && rig.atlas[0] > 0) ? rig.atlas[0] : 2048.0
    readonly property real atlasH: (rig && rig.atlas && rig.atlas[1] > 0) ? rig.atlas[1] : 2048.0
    readonly property real headPivotX: (rig && rig.pivots && rig.pivots.head) ? rig.pivots.head[0]
        : (hasLayer("neck") ? layerInfo("neck").pivot[0] : canvasW * 0.475)
    readonly property real headPivotY: (rig && rig.pivots && rig.pivots.head) ? rig.pivots.head[1]
        : (hasLayer("neck") ? layerInfo("neck").pivot[1] - 10 : canvasH * 0.586)
    readonly property real bodyGroundX: (rig && rig.pivots && rig.pivots.ground) ? rig.pivots.ground[0] : canvasW * 0.478
    readonly property real bodyGroundY: (rig && rig.pivots && rig.pivots.ground) ? rig.pivots.ground[1] : canvasH * 0.921
    readonly property real bodyHeldY: (rig && rig.pivots && rig.pivots.held) ? rig.pivots.held[1] : canvasH * 0.542
    readonly property real mouthOriginX: (rig && rig.pivots && rig.pivots.mouth) ? rig.pivots.mouth[0]
        : (hasLayer("mouth_closed") ? layerInfo("mouth_closed").pivot[0] : 588)
    readonly property real mouthOriginY: (rig && rig.pivots && rig.pivots.mouth) ? rig.pivots.mouth[1]
        : (hasLayer("mouth_closed") ? layerInfo("mouth_closed").pivot[1] : 695)
    readonly property real tearRimLX: (rig && rig.pivots && rig.pivots.tearL) ? rig.pivots.tearL[0]
        : (appearanceId && appearanceId !== "yanami" && hasLayer("sclera_l") ? layerInfo("sclera_l").rect[0] + layerInfo("sclera_l").rect[2] * 0.52 : 483)
    readonly property real tearRimLY: (rig && rig.pivots && rig.pivots.tearL) ? rig.pivots.tearL[1]
        : (appearanceId && appearanceId !== "yanami" && hasLayer("sclera_l") ? layerInfo("sclera_l").rect[1] + layerInfo("sclera_l").rect[3] * 0.86 : 657)
    readonly property real tearRimRX: (rig && rig.pivots && rig.pivots.tearR) ? rig.pivots.tearR[0]
        : (appearanceId && appearanceId !== "yanami" && hasLayer("sclera_r") ? layerInfo("sclera_r").rect[0] + layerInfo("sclera_r").rect[2] * 0.48 : 693)
    readonly property real tearRimRY: (rig && rig.pivots && rig.pivots.tearR) ? rig.pivots.tearR[1]
        : (appearanceId && appearanceId !== "yanami" && hasLayer("sclera_r") ? layerInfo("sclera_r").rect[1] + layerInfo("sclera_r").rect[3] * 0.86 : 648)
    readonly property bool useAtlasOpenMouth: (rig && rig.useAtlasOpenMouth !== undefined)
        ? (rig.useAtlasOpenMouth === true)
        : (appearanceId !== "" && appearanceId !== "yanami" && hasLayer("mouth_open"))
    readonly property bool ready: rig !== null && atlasImg.status === Image.Ready
    property var rig: null
    property var byId: ({})
    property var rigState: Live.createState()
    property var pose: Live.step(Live.createState(), 0.016, { face: "smile", action: "idle" })
    property string reaction: ""
    property int tapCount: 0
    property int variation: 0
    property bool meshFailed: false
    readonly property bool meshActive: GraphicsInfo.api !== GraphicsInfo.Software &&
                                       GraphicsInfo.api !== GraphicsInfo.Null && !meshFailed
    // Compatibility & telemetry properties inspected by UI/drag/task smoke tests
    readonly property int loaded: ready && rig ? rig.layers.length : 0
    readonly property real dragWeight: pose.held
    readonly property var motionState: ({ swing: pose.dragSwing || 0, speed: pose.dragSpeed || 0 })
    readonly property string viseme: pose.mouthOpen > 0.14 ? pose.mouthId : ""
    readonly property real tapTime: pose.tapTime !== undefined ? pose.tapTime : -1
    readonly property point eyeOffset: Qt.point(pose.ballX * 14, pose.ballY * 10)
    property bool tracking: false
    property point gazeTarget: Qt.point(0, 0)

    readonly property var moods: ({
        idle:     ["smile"],
        thinking: ["thinking", "puzzled", "focused"],
        working:  ["focused", "thinking", "smug"],
        waiting:  ["expect", "puzzled", "shy"],
        done:     ["amazed", "expect", "smug"],
        error:    ["nervous", "sad", "startled"]
    })

    readonly property string soulFace: Live.soulExpression(soulState)
    readonly property bool soulNegative: Live.soulIsNegative(soulState)

    readonly property string face: {
        if (selectedFace) return selectedFace
        if (reaction) return reaction
        if (failedReply) return "nervous"
        if (reply) {
            if (soulNegative && soulFace) return soulFace
            if (soulFace && soulFace !== "smile") return soulFace
            if (/闭嘴|恶心|滚|恼羞成怒|不奉陪|别来烦|烦死|讨厌|过分|神经|骂人|傻逼/i.test(reply)) return "angry"
            if (/抱歉|失败|出错|sorry|failed/i.test(reply)) return "sad"
            if (/谢谢|喜欢|感谢|thank|[❤💕]/i.test(reply)) return "expect"
            if (/哈哈|嘿嘿|haha|[🤣😂]/i.test(reply)) return "amazed"
            if (/[?？]\s*$/.test(reply)) return "puzzled"
            if (/[!！]|完成|搞定|done\b/i.test(reply)) return "amazed"
            return "smile"
        }
        if (soulNegative && soulFace) {
            return action === "error" ? "nervous" : soulFace
        }
        if (action === "done" && soulFace && soulFace !== "smile") return soulFace
        if (action && action !== "idle") {
            const activeList = moods[action] || moods.idle
            return activeList[variation % activeList.length]
        }
        if (soulFace) return soulFace
        const list = moods[action] || moods.idle
        return list[variation % list.length]
    }

    function dragBy(dx, dy) {
        if (!ready || paused || width <= 0) return
        const scale = canvasW / width
        Live.injectDrag(rigState, dx * scale, dy * scale)
    }

    function tap(nx, ny) {
        if (!ready || paused) return
        const side = nx >= 0.5 ? 1 : -1
        const zone = ny < 0.39 ? 0 : ny < 0.62 ? 1 : 2
        const st = soulState && soulState.enabled ? soulState.state : null
        const disgusted = !!(st && ((st.disgust_turns || 0) > 0 || st.last_emotion === "disgust"))
        const upset = soulNegative
        if (pose && pose.tear > 0.22) {
            Live.triggerHideTears(rigState)
        }
        const pools = disgusted ? [
            ["angry", "pouting", "startled"],
            ["pouting", "angry", "startled"],
            ["angry", "startled", "pouting"]
        ] : upset ? [
            ["pouting", "sad", "nervous"],
            ["pouting", "nervous", "sad"],
            ["sad", "pouting", "nervous"]
        ] : [
            ["amazed", "expect", "shy", "smug"],
            nx < 0.5 ? ["shy", "pouting", "smug", "expect"] : ["shy", "puzzled", "smug", "expect"],
            ["amazed", "expect", "smug", "smile"]
        ]
        const pool = pools[zone]
        reaction = pool[tapCount++ % pool.length]
        Live.triggerTap(rigState, zone, side)
        recover.restart()
    }

    function hasLayer(id) {
        return !!byId[id]
    }

    function layerInfo(id) {
        return byId[id] || { rect: [0, 0, 1, 1], uv: [0, 0, 0, 0], pivot: [0, 0], mode: 0, anchorY: 0.5, mesh: [4, 4] }
    }

    function uvVec(id) {
        const u = layerInfo(id).uv
        return Qt.vector4d(u[0], u[1], u[2], u[3])
    }

    function partMapVec(socketId, partId) {
        const s = layerInfo(socketId).rect
        const p = layerInfo(partId).rect
        const sw = Math.max(1, s[2]), sh = Math.max(1, s[3])
        const pw = Math.max(1, p[2]), ph = Math.max(1, p[3])
        return Qt.vector4d((p[0] - s[0]) / sw, (p[1] - s[1]) / sh, sw / pw, sh / ph)
    }

    onSpokenTextChanged: {
        if (paused || !spokenText) return
        Live.triggerSpokenChar(rigState, spokenText.slice(-1), spokenText.length)
    }

    onActionChanged: variation = 0
    onFaceChanged: {
        if (!paused) {
            wakeRig()
            return
        }
        if (!ready) return
        // Snap expression smoothly when user previews expressions while paused
        for (let i = 0; i < 30; ++i)
            pose = Live.step(rigState, 0.03, { face: face, action: action, dragging: false, speaking: false, speechAmp: 0 })
    }
    onDraggingChanged: if (dragging) { reaction = ""; recover.stop() }
    onPausedChanged: {
        if (!paused) {
            wakeRig()
            return
        }
        reaction = ""
        rigState = Live.createState()
        pose = Live.step(rigState, 0.016, { face: face, action: action, dragging: false, speaking: false, speechAmp: 0 })
    }

    function loadRig() {
        if (!skeleton) return
        try {
            const parsed = JSON.parse(skeleton)
            if (!parsed || parsed.format !== "umeko-live25d" || !parsed.layers || !parsed.layers.length)
                throw new Error("Unsupported or incomplete live25d rig")
            const map = {}
            for (let i = 0; i < parsed.layers.length; ++i)
                map[parsed.layers[i].id] = parsed.layers[i]
            byId = map
            rig = parsed
            rigState = Live.createState()
            meshFailed = false
            pose = Live.step(rigState, 0.016, { face: face, action: action, dragging: false, speaking: false, speechAmp: 0 })
        } catch (err) {
            console.warn("Yanami live rig error:", err)
            failed()
        }
    }

    onSkeletonChanged: loadRig()
    Component.onCompleted: loadRig()

    // Share the full-size decode with the clipped software layers. When the
    // source changes, Qt can evict the old atlas after its last user leaves.
    Image {
        id: atlasImg
        source: puppet.resolvedAtlas
        visible: false
        asynchronous: false
        cache: true
        mipmap: true
        smooth: true
        onStatusChanged: if (status === Image.Error) puppet.failed()
    }

    // Inline reusable deformable atlas sprite (GPU 4x4/GridMesh FFD shader + layered software fallback)
    component WarpLayer: Item {
        id: wl
        required property string partId
        readonly property var info: puppet.layerInfo(partId)
        property vector4d uDeformA: Qt.vector4d(0, 0, 0, 0)
        property vector4d uDeformB: Qt.vector4d(0, 0, 0, 0)
        property vector4d uDeformC: Qt.vector4d(info.anchorY, info.mode, 1, 0)
        property vector4d uTint: Qt.vector4d(0, 0, 0, 0)
        property real shiftX: 0
        property real shiftY: 0
        property real rotDeg: 0
        property real sclX: 1
        property real sclY: 1
        property real pivX: info.pivot[0] - info.rect[0]
        property real pivY: info.pivot[1] - info.rect[1]

        x: info.rect[0] + shiftX
        y: info.rect[1] + shiftY
        width: info.rect[2]
        height: info.rect[3]
        visible: puppet.ready && puppet.hasLayer(partId) && opacity > 0.004
        transform: [
            Scale { origin.x: wl.pivX; origin.y: wl.pivY; xScale: wl.sclX; yScale: wl.sclY },
            Rotation { origin.x: wl.pivX; origin.y: wl.pivY; angle: wl.rotDeg }
        ]
        Loader {
            anchors.fill: parent
            active: puppet.meshActive && !!puppet.shaderBase && puppet.hasLayer(wl.partId)
            sourceComponent: ShaderEffect {
                property variant uAtlas: atlasImg
                property vector4d uUvRect: puppet.uvVec(wl.partId)
                property vector4d uDeformA: wl.uDeformA
                property vector4d uDeformB: wl.uDeformB
                property vector4d uDeformC: wl.uDeformC
                property vector4d uTint: wl.uTint
                mesh: GridMesh { resolution: Qt.size(wl.info.mesh[0], wl.info.mesh[1]) }
                vertexShader: puppet.shaderBase + "warp.vert.qsb"
                fragmentShader: puppet.shaderBase + "atlas.frag.qsb"
                onStatusChanged: if (status === ShaderEffect.Error && puppet.shaderBase) {
                    console.warn("Yanami warp shader error:", wl.partId, log)
                    Qt.callLater(() => { puppet.meshFailed = true })
                }
            }
        }
        Item {
            anchors.fill: parent
            visible: !puppet.meshActive && !!wl.info.atlasRect
            clip: true
            Image {
                source: puppet.softwareAtlas
                width: puppet.atlasW; height: puppet.atlasH
                x: wl.info.atlasRect ? -wl.info.atlasRect[0] : 0
                y: wl.info.atlasRect ? -wl.info.atlasRect[1] : 0
                mipmap: true; smooth: true
            }
        }
    }

    // Inline GPU-masked eye interior layer (clips iris / jelly highlights / star / tear strictly inside live blinking sclera!)
    component EyeMaskedLayer: Item {
        id: eml
        required property string socketId
        required property string partId
        readonly property var sInfo: puppet.layerInfo(socketId)
        readonly property var pInfo: puppet.layerInfo(partId)
        property vector4d uGaze: Qt.vector4d(0, 0, 1, 0.75)
        property vector4d uEyeAnim: Qt.vector4d(1, 0, 0, 0)
        property real shiftX: 0
        property real shiftY: 0

        x: sInfo.rect[0] + shiftX
        y: sInfo.rect[1] + shiftY
        width: sInfo.rect[2]
        height: sInfo.rect[3]
        visible: puppet.ready && puppet.hasLayer(socketId) && puppet.hasLayer(partId) && opacity > 0.004
        Loader {
            anchors.fill: parent
            active: puppet.meshActive && !!puppet.shaderBase && puppet.hasLayer(eml.socketId) && puppet.hasLayer(eml.partId)
            sourceComponent: ShaderEffect {
                property variant uAtlas: atlasImg
                property vector4d uMaskRect: puppet.uvVec(eml.socketId)
                property vector4d uPartRect: puppet.uvVec(eml.partId)
                property vector4d uPartMap: puppet.partMapVec(eml.socketId, eml.partId)
                property vector4d uGaze: eml.uGaze
                property vector4d uEyeAnim: eml.uEyeAnim
                mesh: GridMesh { resolution: Qt.size(12, 12) }
                vertexShader: puppet.shaderBase + "eye_mask.vert.qsb"
                fragmentShader: puppet.shaderBase + "eye_mask.frag.qsb"
                onStatusChanged: if (status === ShaderEffect.Error && puppet.shaderBase) {
                    console.warn("Yanami eye mask shader error:", eml.partId, log)
                    Qt.callLater(() => { puppet.meshFailed = true })
                }
            }
        }
        Item {
            anchors.fill: parent
            visible: !puppet.meshActive && !!eml.pInfo.atlasRect
            clip: true
            Item {
                x: (eml.pInfo.rect[0] - eml.sInfo.rect[0]) + eml.uGaze.x * eml.width
                y: (eml.pInfo.rect[1] - eml.sInfo.rect[1]) + eml.uGaze.y * eml.height
                width: eml.pInfo.rect[2]
                height: eml.pInfo.rect[3]
                clip: true
                Image {
                    source: puppet.softwareAtlas
                    width: puppet.atlasW; height: puppet.atlasH
                    x: eml.pInfo.atlasRect ? -eml.pInfo.atlasRect[0] : 0
                    y: eml.pInfo.atlasRect ? -eml.pInfo.atlasRect[1] : 0
                    mipmap: true; smooth: true
                }
            }
        }
    }

    // Delicate crystal-clear anime lower-rim tear shimmer + alternating gravity-falling teardrops!
    component AnimeTearOverlay: Item {
        id: ato
        required property real rimX
        required property real rimY
        required property real dropX
        required property int side
        property real tearAlpha: 0
        property real cycle: 0
        visible: puppet.ready && tearAlpha > 0.01

        // Soft translucent watery shimmer along the lower inner eye rim
        Rectangle {
            x: ato.rimX - 31; y: ato.rimY - 8
            width: 62; height: 18; radius: 9
            opacity: ato.tearAlpha * (0.54 + 0.14 * Math.sin(ato.cycle * 6.283))
            gradient: Gradient {
                GradientStop { position: 0.0; color: "#00c8ebff" }
                GradientStop { position: 0.45; color: "#b8e6f8ff" }
                GradientStop { position: 1.0; color: "#d8a8dcff" }
            }
        }
        // Two tiny crisp white specular glints on the tear rim
        Rectangle {
            x: ato.rimX - ato.side * 10 - 9; y: ato.rimY - 1
            width: 18; height: 7; radius: 3.5
            opacity: ato.tearAlpha * 0.92
            color: "#ecffffff"
        }
        Rectangle {
            x: ato.rimX + ato.side * 12 - 5.5; y: ato.rimY
            width: 11; height: 5.5; radius: 2.75
            opacity: ato.tearAlpha * 0.85
            color: "#dcffffff"
        }
    }

    // Foreground gravity-falling anime teardrop bead ("吧嗒吧嗒" falling cleanly down cheek & past chin)
    component FallingTeardrop: Item {
        id: ft
        required property real originX
        required property real originY
        property real tearAlpha: 0
        property real cycle: 0
        visible: puppet.ready && tearAlpha > 0.01

        // Phase 0.00..0.38: swells plump at lower-outer eye corner
        // Phase 0.38..1.00: detaches & falls with gravity ~210px down cheek & past chin
        readonly property bool falling: cycle >= 0.38
        readonly property real swellU: Math.min(1.0, cycle / 0.38)
        readonly property real fallU: falling ? Math.min(1.0, (cycle - 0.38) / 0.62) : 0.0
        readonly property real dropScl: falling
            ? (1.06 - 0.12 * fallU)
            : (0.36 + 0.72 * (swellU * swellU * (3.0 - 2.0 * swellU)))
        readonly property real dropW: (falling ? (20.5 - 3.5 * fallU) : 20.0) * dropScl
        readonly property real dropH: (falling ? (23.0 + 9.5 * fallU) : 22.5) * dropScl
        readonly property real dropY: ft.originY + (falling ? (fallU * fallU * 215.0) : (swellU * 6.0))
        readonly property real dropOpacity: ft.tearAlpha * (falling
            ? (fallU < 0.76 ? 0.96 : 0.96 * (1.0 - (fallU - 0.76) / 0.24))
            : (0.35 + 0.62 * swellU))
        readonly property real poolAlpha: ft.tearAlpha * (falling ? Math.min(1.0, fallU * 1.5) * 0.82 : 0.0)

        // Fresh bead forming at the eye corner while the previous drop falls
        Rectangle {
            visible: ft.poolAlpha > 0.02
            opacity: ft.poolAlpha
            x: ft.originX - 6; y: ft.originY
            width: 12; height: 13; radius: 6
            border.width: 1.8
            border.color: "#c062a6e0"
            color: "#e2dff4ff"
            Rectangle { x: 2.5; y: 2.5; width: 4; height: 4.5; radius: 2; color: "#faffffff" }
        }
        // Active swelling & falling glossy teardrop
        Item {
            visible: ft.dropOpacity > 0.02
            opacity: ft.dropOpacity
            x: ft.originX - ft.dropW * 0.5
            y: ft.dropY
            width: ft.dropW
            height: ft.dropH
            Rectangle {
                visible: ft.falling
                anchors.horizontalCenter: parent.horizontalCenter
                y: -height * 0.20
                width: parent.width * 0.54
                height: width
                rotation: 45
                radius: 2
                color: "#dce0f5ff"
                border.width: 1.8
                border.color: "#c85ea4e0"
            }
            Rectangle {
                anchors.fill: parent
                radius: width * 0.5
                border.width: 2.3
                border.color: "#d45ca0dc"
                gradient: Gradient {
                    GradientStop { position: 0.0; color: "#f8ffffff" }
                    GradientStop { position: 0.50; color: "#e8c8ecff" }
                    GradientStop { position: 1.0; color: "#d884c8f4" }
                }
                Rectangle {
                    x: parent.width * 0.22; y: parent.height * 0.22
                    width: Math.max(3.5, parent.width * 0.32)
                    height: Math.max(4.0, parent.height * 0.34)
                    radius: width * 0.5
                    color: "#ffffffff"
                }
            }
        }
    }

    // Classic anime chibi happy open mouth (gently arched-up top lip + soft warm-rose interior + pink tongue;
    // replaces the uncanny banana-crescent atlas mouth_open). Painted once to GPU cache.
    component AnimeHappyMouth: Canvas {
        id: ahm
        property real shiftX: 0
        property real shiftY: 0
        property real sclX: 1.0
        property real sclY: 1.0
        x: (puppet.mouthOriginX - 48) + shiftX
        y: (puppet.mouthOriginY - 33) + shiftY
        width: 96
        height: 68
        visible: puppet.ready && opacity > 0.004
        transform: Scale {
            origin.x: ahm.width * 0.5
            origin.y: 28
            xScale: ahm.sclX
            yScale: ahm.sclY
        }
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            ctx.save()
            ctx.translate(48, 32)

            // Soft compact D-shaped anime chibi open mouth (gentle upward arch on top lip, never U-crescent)
            ctx.beginPath()
            ctx.moveTo(-22, -4)
            ctx.quadraticCurveTo(0, -8.5, 22, -4)
            ctx.bezierCurveTo(20, 14, 10.5, 22, 0, 22)
            ctx.bezierCurveTo(-10.5, 22, -20, 14, -22, -4)
            ctx.closePath()

            const g = ctx.createLinearGradient(0, -8, 0, 22)
            g.addColorStop(0.0, "#a64c52")
            g.addColorStop(0.55, "#d87278")
            g.addColorStop(1.0, "#faa8ac")
            ctx.fillStyle = g
            ctx.fill()

            // Soft pink tongue highlight mound inside lower half (clipped strictly inside mouth!)
            ctx.save()
            ctx.clip()
            ctx.beginPath()
            ctx.ellipse(-16.5, 8.5, 33, 20)
            ctx.fillStyle = "#fcb6ba"
            ctx.fill()
            ctx.restore()

            // Re-trace mouth contour cleanly for delicate lower rim stroke
            ctx.beginPath()
            ctx.moveTo(-22, -4)
            ctx.quadraticCurveTo(0, -8.5, 22, -4)
            ctx.bezierCurveTo(20, 14, 10.5, 22, 0, 22)
            ctx.bezierCurveTo(-10.5, 22, -20, 14, -22, -4)
            ctx.closePath()
            ctx.lineWidth = 2.6
            ctx.lineCap = "round"
            ctx.lineJoin = "round"
            ctx.strokeStyle = "rgba(96, 60, 58, 0.82)"
            ctx.stroke()

            // Crisp warm-brown upper lip stroke matching Yanami lineart
            ctx.beginPath()
            ctx.moveTo(-24, -4)
            ctx.quadraticCurveTo(0, -9, 24, -4)
            ctx.lineWidth = 3.8
            ctx.lineCap = "round"
            ctx.strokeStyle = "rgba(90, 56, 54, 0.96)"
            ctx.stroke()
            ctx.restore()
        }
    }

    // Main logical stage scaled crisply to puppet.width (default 192px)
    Item {
        id: stage
        anchors.bottom: parent.bottom
        width: puppet.canvasW
        height: puppet.canvasH
        transformOrigin: Item.BottomLeft
        scale: puppet.width / puppet.canvasW

        // === ROOT BODY GROUP (Feet stay grounded when standing; swings from upper body when picked up!) ===
        Item {
            id: bodyGroup
            anchors.fill: parent
            visible: puppet.ready
            x: puppet.pose.rootX
            y: puppet.pose.rootY
            transform: Rotation {
                origin.x: puppet.bodyGroundX
                origin.y: puppet.pose.held > 0.35 ? puppet.bodyHeldY : puppet.bodyGroundY
                angle: puppet.pose.bodyRot
            }

            // 1. Back Hair & Ahoge (ahoge sits directly behind back hair crown with zero rigid root rotation!)
            Item {
                id: backHairHolder
                anchors.fill: parent
                x: puppet.pose.headX - puppet.pose.angleX * 14
                y: puppet.pose.headY - puppet.pose.angleY * 4
                transform: Rotation { origin.x: puppet.headPivotX; origin.y: puppet.headPivotY; angle: puppet.pose.headRot }
                WarpLayer {
                    partId: "hair_ahoge"
                    shiftY: 16
                    rotDeg: 0
                    uDeformA: Qt.vector4d(puppet.pose.ahoge * 1.45, -Math.abs(puppet.pose.ahoge) * 0.18, 2.8, 0.2 * puppet.pose.breath)
                    uDeformB: Qt.vector4d(0, 0, 0, puppet.pose.wave * 1.3)
                }
                WarpLayer {
                    partId: "hair_back"
                    uDeformA: Qt.vector4d(puppet.pose.backH * 1.45, Math.abs(puppet.pose.backH) * 0.25, 3.2, 0.35 * puppet.pose.breath + puppet.pose.bodySquash * 0.45)
                    uDeformB: Qt.vector4d(-puppet.pose.angleX * 1.2, -puppet.pose.angleY * 0.5, 0, puppet.pose.wave)
                }
            }

            // 2. Legs (grounded sole-pinned vs hip-pivoted soft dangle on drag!)
            WarpLayer {
                partId: "leg_l"
                shiftY: puppet.pose.legDropY
                rotDeg: puppet.pose.legLAng
                pivY: puppet.pose.held > 0.2 ? 12 : (height - 16)
                uDeformA: Qt.vector4d(puppet.pose.skirt * 0.25, 0, 0, 0)
                uDeformB: Qt.vector4d(0, 0, puppet.pose.bodySquash * 0.45 * puppet.pose.ground, 0)
            }
            WarpLayer {
                partId: "leg_r"
                shiftY: puppet.pose.legDropY
                rotDeg: puppet.pose.legRAng
                pivY: puppet.pose.held > 0.2 ? 12 : (height - 16)
                uDeformA: Qt.vector4d(puppet.pose.skirt * 0.25, 0, 0, 0)
                uDeformB: Qt.vector4d(0, 0, puppet.pose.bodySquash * 0.45 * puppet.pose.ground, 0)
            }

            // 3. Arms & Sleeves (shoulder-coupled, independent left & right, zero seam!)
            WarpLayer {
                partId: "arm_l"
                shiftX: -puppet.pose.breath * 1.5
                shiftY: -puppet.pose.breath * 4.5
                rotDeg: puppet.pose.armLAng
                uDeformA: Qt.vector4d(puppet.pose.skirt * 0.4, puppet.pose.held * 4, 0, 0)
            }
            WarpLayer {
                partId: "arm_r"
                shiftX: puppet.pose.breath * 1.5
                shiftY: -puppet.pose.breath * 4.5
                rotDeg: puppet.pose.armRAng
                uDeformA: Qt.vector4d(puppet.pose.skirt * 0.4, puppet.pose.held * 4, 0, 0)
            }
            WarpLayer {
                partId: "sleeve_l"
                shiftY: -puppet.pose.breath * 4.5
                rotDeg: puppet.pose.armLAng * 0.58
                uDeformA: Qt.vector4d(puppet.pose.skirt * 0.15, 0, 0, 0)
            }
            WarpLayer {
                partId: "sleeve_r"
                shiftY: -puppet.pose.breath * 4.5
                rotDeg: puppet.pose.armRAng * 0.58
                uDeformA: Qt.vector4d(puppet.pose.skirt * 0.15, 0, 0, 0)
            }

            // 4. Pleated Skirt (independent cloth pendulum + flare!)
            WarpLayer {
                partId: "skirt"
                shiftY: -puppet.pose.breath * 2.5
                rotDeg: puppet.pose.skirt * 0.14
                uDeformA: Qt.vector4d(puppet.pose.skirt * 1.35, puppet.pose.held * 5, 2.2, 0.28 * puppet.pose.bodySquash + puppet.pose.held * 0.22)
                uDeformB: Qt.vector4d(0, 0, puppet.pose.bodySquash * 0.35, puppet.pose.wave)
            }

            // 5. Sailor Blouse & Bouncy Double Chest Bow
            WarpLayer {
                partId: "torso_blouse"
                shiftY: -puppet.pose.breath * 5.0
                sclY: 1.0 + puppet.pose.breath * 0.018
                uDeformB: Qt.vector4d(0, 0, puppet.pose.bodySquash * 0.28, 0)
            }
            WarpLayer {
                partId: "ribbon_bow"
                shiftX: puppet.pose.angleX * 5 + puppet.pose.ribbon * 0.35
                shiftY: -puppet.pose.breath * 6.5 - Math.abs(puppet.pose.ribbon) * 0.12
                rotDeg: puppet.pose.ribbon * 0.42
                uDeformA: Qt.vector4d(puppet.pose.ribbon * 0.75, Math.abs(puppet.pose.ribbon) * 0.2, 0, 0.15 * puppet.pose.breath)
            }

            // 6. Neck
            WarpLayer {
                partId: "neck"
                shiftY: -puppet.pose.breath * 4.0
            }

            // === HEAD 2.5D GROUP (Full XYZ Parallax + Masked Jelly Eyes + Translucent Hair-Through Brows!) ===
            Item {
                id: headGroup
                anchors.fill: parent
                x: puppet.pose.headX
                y: puppet.pose.headY
                transform: Rotation { origin.x: puppet.headPivotX; origin.y: puppet.headPivotY; angle: puppet.pose.headRot }

                readonly property real ax: puppet.pose.angleX
                readonly property real ay: puppet.pose.angleY
                readonly property real eyeShiftX: ax * 22
                readonly property real eyeShiftY: ay * 16

                // Ears (back-side depth plane: turn right -> left ear shows slightly, right ear tucks back!)
                WarpLayer {
                    partId: "ear_l"
                    shiftX: -headGroup.ax * 11
                    shiftY: -headGroup.ay * 5
                    sclX: 1.0 + headGroup.ax * 0.09
                }
                WarpLayer {
                    partId: "ear_r"
                    shiftX: -headGroup.ax * 11
                    shiftY: -headGroup.ay * 5
                    sclX: 1.0 - headGroup.ax * 0.09
                }

                // Face Base (Mode 2: Live2D spherical 2.5D head-turn cheek warp!)
                WarpLayer {
                    partId: "face_base"
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, puppet.pose.bodySquash * 0.16, 0)
                }

                // Soft Rosy Cheek Glow + Hand-Painted Blush Marks
                WarpLayer {
                    partId: "blush_rosy"
                    opacity: puppet.pose.cheek
                    shiftX: headGroup.eyeShiftX * 0.92
                    shiftY: headGroup.eyeShiftY * 0.92
                }
                WarpLayer {
                    partId: "blush_marks"
                    opacity: 0.72 + puppet.pose.cheek * 0.28
                    shiftX: headGroup.eyeShiftX * 0.95
                    shiftY: headGroup.eyeShiftY * 0.95
                }

                // === LEFT EYE (Viewer's Left) ===
                readonly property real leftOpenVis: Math.max(0, Math.min(1, (puppet.pose.eyeLOpen - 0.14) / 0.14))
                readonly property real leftShutVis: 1.0 - leftOpenVis
                readonly property real leftHappyMix: puppet.pose.eyeLSmile >= 0.5 ? 1.0 : 0.0

                WarpLayer {
                    partId: "sclera_l"
                    opacity: headGroup.leftOpenVis
                    shiftX: headGroup.eyeShiftX
                    shiftY: headGroup.eyeShiftY
                    uDeformA: Qt.vector4d(0, 0, height, 0.85)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, 0)
                    uDeformC: Qt.vector4d(0.5, 3, puppet.pose.eyeLOpen, puppet.pose.eyeLSmile)
                }
                EyeMaskedLayer {
                    socketId: "sclera_l"; partId: "iris_l"
                    opacity: headGroup.leftOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.115, puppet.pose.ballY * 0.085, puppet.pose.pupil, 0.78)
                    uEyeAnim: Qt.vector4d(puppet.pose.eyeLOpen, puppet.pose.eyeLSmile, headGroup.ax, 0.85)
                }
                EyeMaskedLayer {
                    socketId: "sclera_l"; partId: "highlight_l"
                    opacity: headGroup.leftOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.130 + puppet.pose.jellyX * 0.030,
                                       puppet.pose.ballY * 0.095 + puppet.pose.jellyY * 0.030,
                                       puppet.pose.pupil, 0.15)
                    uEyeAnim: Qt.vector4d(puppet.pose.eyeLOpen, puppet.pose.eyeLSmile, headGroup.ax, 0.85)
                }
                EyeMaskedLayer {
                    socketId: "sclera_l"; partId: "eye_star_l"
                    opacity: headGroup.leftOpenVis * puppet.pose.star
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.122 + puppet.pose.jellyX * 0.022,
                                       puppet.pose.ballY * 0.090 + puppet.pose.jellyY * 0.022,
                                       0.96 + Math.sin(puppet.pose.wave * 2.2) * 0.08, 0.0)
                    uEyeAnim: Qt.vector4d(puppet.pose.eyeLOpen, puppet.pose.eyeLSmile, headGroup.ax, 0.85)
                }
                WarpLayer {
                    partId: "lash_lower_l"
                    opacity: headGroup.leftOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uDeformA: Qt.vector4d(0, 0, height, 0.85)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, 0)
                    uDeformC: Qt.vector4d(0.5, 3, puppet.pose.eyeLOpen, puppet.pose.eyeLSmile)
                }
                AnimeTearOverlay {
                    rimX: puppet.tearRimLX + headGroup.eyeShiftX
                    rimY: puppet.tearRimLY + headGroup.eyeShiftY
                    dropX: puppet.tearRimLX - 55 + headGroup.eyeShiftX
                    side: -1
                    tearAlpha: puppet.hasLayer("sclera_l") ? headGroup.leftOpenVis * puppet.pose.tear : 0
                    cycle: puppet.pose.tearCycleL || 0
                }
                WarpLayer {
                    partId: "lash_upper_l"
                    opacity: headGroup.leftOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uDeformA: Qt.vector4d(0, 0, height, 0.85)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, 0)
                    uDeformC: Qt.vector4d(0.5, 3, puppet.pose.eyeLOpen, puppet.pose.eyeLSmile)
                }
                WarpLayer {
                    partId: "eye_shut_l"
                    opacity: headGroup.leftShutVis * (1.0 - headGroup.leftHappyMix)
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                }
                WarpLayer {
                    partId: "eye_happy_l"
                    opacity: headGroup.leftShutVis * headGroup.leftHappyMix
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                }

                // === RIGHT EYE (Viewer's Right) ===
                readonly property real rightOpenVis: Math.max(0, Math.min(1, (puppet.pose.eyeROpen - 0.14) / 0.14))
                readonly property real rightShutVis: 1.0 - rightOpenVis
                readonly property real rightHappyMix: puppet.pose.eyeRSmile >= 0.5 ? 1.0 : 0.0

                WarpLayer {
                    partId: "sclera_r"
                    opacity: headGroup.rightOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uDeformA: Qt.vector4d(0, 0, height, -0.85)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, 0)
                    uDeformC: Qt.vector4d(0.5, 3, puppet.pose.eyeROpen, puppet.pose.eyeRSmile)
                }
                EyeMaskedLayer {
                    socketId: "sclera_r"; partId: "iris_r"
                    opacity: headGroup.rightOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.115, puppet.pose.ballY * 0.085, puppet.pose.pupil, 0.78)
                    uEyeAnim: Qt.vector4d(puppet.pose.eyeROpen, puppet.pose.eyeRSmile, headGroup.ax, -0.85)
                }
                EyeMaskedLayer {
                    socketId: "sclera_r"; partId: "highlight_r"
                    opacity: headGroup.rightOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.130 + puppet.pose.jellyX * 0.030,
                                       puppet.pose.ballY * 0.095 + puppet.pose.jellyY * 0.030,
                                       puppet.pose.pupil, 0.15)
                    uEyeAnim: Qt.vector4d(puppet.pose.eyeROpen, puppet.pose.eyeRSmile, headGroup.ax, -0.85)
                }
                EyeMaskedLayer {
                    socketId: "sclera_r"; partId: "eye_star_r"
                    opacity: headGroup.rightOpenVis * puppet.pose.star
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.122 + puppet.pose.jellyX * 0.022,
                                       puppet.pose.ballY * 0.090 + puppet.pose.jellyY * 0.022,
                                       0.96 + Math.sin(puppet.pose.wave * 2.2) * 0.08, 0.0)
                    uEyeAnim: Qt.vector4d(puppet.pose.eyeROpen, puppet.pose.eyeRSmile, headGroup.ax, -0.85)
                }
                WarpLayer {
                    partId: "lash_lower_r"
                    opacity: headGroup.rightOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uDeformA: Qt.vector4d(0, 0, height, -0.85)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, 0)
                    uDeformC: Qt.vector4d(0.5, 3, puppet.pose.eyeROpen, puppet.pose.eyeRSmile)
                }
                AnimeTearOverlay {
                    rimX: puppet.tearRimRX + headGroup.eyeShiftX
                    rimY: puppet.tearRimRY + headGroup.eyeShiftY
                    dropX: puppet.tearRimRX + 57 + headGroup.eyeShiftX
                    side: 1
                    tearAlpha: puppet.hasLayer("sclera_r") ? headGroup.rightOpenVis * puppet.pose.tear : 0
                    cycle: puppet.pose.tearCycleR || 0
                }
                WarpLayer {
                    partId: "lash_upper_r"
                    opacity: headGroup.rightOpenVis
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uDeformA: Qt.vector4d(0, 0, height, -0.85)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, 0)
                    uDeformC: Qt.vector4d(0.5, 3, puppet.pose.eyeROpen, puppet.pose.eyeRSmile)
                }
                WarpLayer {
                    partId: "eye_shut_r"
                    opacity: headGroup.rightShutVis * (1.0 - headGroup.rightHappyMix)
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                }
                WarpLayer {
                    partId: "eye_happy_r"
                    opacity: headGroup.rightShutVis * headGroup.rightHappyMix
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                }

                // === HAND-PAINTED MOUTH (Continuous Acoustic Lip-Sync + Mood Variants!) ===
                readonly property real mouthSclX: puppet.pose.mouthScaleX !== undefined ? puppet.pose.mouthScaleX : 1.0
                readonly property real mouthSclY: puppet.pose.mouthScaleY !== undefined ? puppet.pose.mouthScaleY : 1.0
                WarpLayer {
                    partId: "mouth_closed"
                    opacity: puppet.pose.mouthId === "closed" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    uDeformA: Qt.vector4d(0, 0, -puppet.pose.mouthArch * 0.45, puppet.pose.mouthArch * 0.18)
                }
                WarpLayer {
                    partId: "mouth_open"
                    opacity: (puppet.useAtlasOpenMouth && puppet.pose.mouthId === "open") ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    sclY: headGroup.mouthSclY
                    sclX: headGroup.mouthSclX
                }
                AnimeHappyMouth {
                    opacity: (!puppet.useAtlasOpenMouth && puppet.pose.mouthId === "open") ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    sclY: Math.min(1.12, headGroup.mouthSclY * 1.28)
                    sclX: Math.min(1.12, headGroup.mouthSclX * 1.24)
                }
                WarpLayer {
                    partId: "mouth_wide"
                    opacity: puppet.pose.mouthId === "wide" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    sclY: headGroup.mouthSclY
                    sclX: headGroup.mouthSclX
                }
                WarpLayer {
                    partId: "mouth_oh"
                    opacity: puppet.pose.mouthId === "oh" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    sclY: headGroup.mouthSclY
                    sclX: headGroup.mouthSclX
                }
                WarpLayer {
                    partId: "mouth_cat"
                    opacity: puppet.pose.mouthId === "cat" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                }
                WarpLayer {
                    partId: "mouth_tongue"
                    opacity: puppet.pose.mouthId === "tongue" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                }
                WarpLayer {
                    partId: "mouth_pout"
                    opacity: puppet.pose.mouthId === "pout" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                }

                // === EYEBROWS (Strictly UNDER bangs, continuous curve deformation!) ===
                WarpLayer {
                    partId: "brow_l"
                    shiftX: headGroup.eyeShiftX * 1.05
                    shiftY: headGroup.eyeShiftY * 1.05 + puppet.pose.browLY * 15
                    uDeformA: Qt.vector4d(0, puppet.pose.browLAngle * 0.55, puppet.pose.browLAngle * 0.25, 0)
                }
                WarpLayer {
                    partId: "brow_r"
                    shiftX: headGroup.eyeShiftX * 1.05
                    shiftY: headGroup.eyeShiftY * 1.05 + puppet.pose.browRY * 15
                    uDeformA: Qt.vector4d(0, -puppet.pose.browRAngle * 0.55, puppet.pose.browRAngle * 0.25, 0)
                }

                // === FRONT HAIR LAYERS (Bangs Shadow + Side Locks + Bangs!) ===
                WarpLayer {
                    partId: "bangs_shadow"
                    shiftX: headGroup.ax * 14
                    shiftY: headGroup.ay * 10
                    uDeformA: Qt.vector4d(puppet.pose.bangs * 0.85, Math.abs(puppet.pose.bangs) * 0.1, 1.5, 0)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, puppet.pose.wave)
                }
                WarpLayer {
                    partId: "hair_side_l"
                    shiftX: headGroup.ax * 11
                    shiftY: headGroup.ay * 7
                    uDeformA: Qt.vector4d(puppet.pose.sideL * 1.45, Math.abs(puppet.pose.sideL) * 0.2, 2.8, 0.35 * puppet.pose.breath + puppet.pose.bodySquash * 0.4)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, puppet.pose.wave + 0.7)
                }
                WarpLayer {
                    partId: "hair_side_r"
                    shiftX: headGroup.ax * 11
                    shiftY: headGroup.ay * 7
                    uDeformA: Qt.vector4d(puppet.pose.sideR * 1.45, Math.abs(puppet.pose.sideR) * 0.2, 2.8, 0.35 * puppet.pose.breath + puppet.pose.bodySquash * 0.4)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, puppet.pose.wave + 1.4)
                }
                WarpLayer {
                    partId: "hair_bangs"
                    shiftX: headGroup.ax * 16
                    shiftY: headGroup.ay * 6
                    uDeformA: Qt.vector4d(puppet.pose.bangs * 1.15, Math.abs(puppet.pose.bangs) * 0.14, 1.8, 0.15 * puppet.pose.breath)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, puppet.pose.wave + 0.3)
                }

                // === TRANSLUCENT HAIR-THROUGH BROW PASS (Signature High-End Live2D Detail!) ===
                WarpLayer {
                    partId: "brow_l"
                    opacity: 0.54
                    shiftX: headGroup.eyeShiftX * 1.05
                    shiftY: headGroup.eyeShiftY * 1.05 + puppet.pose.browLY * 15
                    uDeformA: Qt.vector4d(0, puppet.pose.browLAngle * 0.55, puppet.pose.browLAngle * 0.25, 0)
                }
                WarpLayer {
                    partId: "brow_r"
                    opacity: 0.54
                    shiftX: headGroup.eyeShiftX * 1.05
                    shiftY: headGroup.eyeShiftY * 1.05 + puppet.pose.browRY * 15
                    uDeformA: Qt.vector4d(0, -puppet.pose.browRAngle * 0.55, puppet.pose.browRAngle * 0.25, 0)
                }

                // === FOREGROUND FALLING TEARDROPS (Above side hair so drops fall cleanly past cheek & chin!) ===
                FallingTeardrop {
                    originX: (puppet.tearRimLX - 35) + headGroup.eyeShiftX
                    originY: (puppet.tearRimLY + 3) + headGroup.eyeShiftY
                    tearAlpha: puppet.hasLayer("sclera_l") ? headGroup.leftOpenVis * puppet.pose.tear : 0
                    cycle: puppet.pose.tearCycleL || 0
                }
                FallingTeardrop {
                    originX: (puppet.tearRimRX + 41) + headGroup.eyeShiftX
                    originY: (puppet.tearRimRY + 3) + headGroup.eyeShiftY
                    tearAlpha: puppet.hasLayer("sclera_r") ? headGroup.rightOpenVis * puppet.pose.tear : 0
                    cycle: puppet.pose.tearCycleR || 0
                }

                // === HAND-PAINTED COMIC EMOTION FX ===
                WarpLayer { partId: "fx_sparkle";  opacity: puppet.pose.fxName === "sparkle"  ? puppet.pose.fxAlpha : 0; shiftY: puppet.pose.fxBob; sclX: 0.94 + 0.08 * Math.sin(puppet.pose.wave * 2); sclY: sclX }
                WarpLayer { partId: "fx_music";    opacity: puppet.pose.fxName === "music"    ? puppet.pose.fxAlpha : 0; shiftY: puppet.pose.fxBob; rotDeg: Math.sin(puppet.pose.wave * 1.6) * 8 }
                WarpLayer { partId: "fx_heart";    opacity: puppet.pose.fxName === "heart"    ? puppet.pose.fxAlpha : 0; shiftY: puppet.pose.fxBob; sclX: 0.95 + 0.08 * Math.sin(puppet.pose.wave * 2.4); sclY: sclX }
                WarpLayer { partId: "fx_sweat";    opacity: puppet.pose.fxName === "sweat"    ? puppet.pose.fxAlpha : 0; shiftY: Math.abs(puppet.pose.fxBob) * 0.8 }
                WarpLayer { partId: "fx_question"; opacity: puppet.pose.fxName === "question" ? puppet.pose.fxAlpha : 0; shiftY: puppet.pose.fxBob; rotDeg: Math.sin(puppet.pose.wave * 1.4) * 5 }
                WarpLayer { partId: "fx_anger";    opacity: puppet.pose.fxName === "anger"    ? puppet.pose.fxAlpha : 0; sclX: 0.92 + 0.12 * Math.sin(puppet.pose.wave * 3.5); sclY: sclX }
            }
        }
    }

    Timer { id: recover; interval: 1850; onTriggered: puppet.reaction = "" }

    Timer {
        interval: 7100
        running: puppet.ready && !puppet.paused && !puppet.selectedFace && !puppet.reply && puppet.action !== "idle"
        repeat: true
        onTriggered: puppet.variation++
    }

    // Let the initial motion and any reaction finish before resting. High
    // performance mode explicitly opts into continuous motion.
    readonly property bool canRest: performanceMode !== "high" && action === "idle"
        && !dragging && !tracking && !reaction && !selectedFace && !reply && !hasLiveAudio
    // Both tear cycles, eye glints and all comic effects advance with the pose.
    readonly property bool emotionAnimating: pose.tear > 0.01 || pose.star > 0.001 || !!pose.fxName
    property bool resting: false
    property double lastMotionMs: 0
    property point sampledCursor: Qt.point(0, 0)
    function wakeRig() {
        lastMotionMs = Date.now()
        resting = false
    }
    onPerformanceModeChanged: wakeRig()
    onCanRestChanged: wakeRig()
    onReadyChanged: wakeRig()
    onVisibleChanged: wakeRig()
    onWindowOriginChanged: wakeRig()

    // Gentle global cursor gaze sampling scaled by performanceMode (zero cost when paused or hidden)
    Timer {
        interval: puppet.resting ? 250 : puppet.cursorPollMs
        running: puppet.ready && !puppet.paused && puppet.visible && !puppet.dragging
        repeat: true
        onTriggered: {
            if (puppet.tracking) {
                Live.setGlobalCursor(puppet.rigState, puppet.gazeTarget.x * 460, puppet.gazeTarget.y * 360,
                                     puppet.gazeTarget.x * 460, puppet.gazeTarget.y * 360)
            } else if (puppet.cursorSampler) {
                const c = puppet.cursorSampler()
                if (c && c.x !== undefined && c.y !== undefined) {
                    if (c.x !== puppet.sampledCursor.x || c.y !== puppet.sampledCursor.y) {
                        puppet.sampledCursor = Qt.point(c.x, c.y)
                        puppet.wakeRig()
                    }
                    const eyeScreenX = puppet.windowOrigin.x + puppet.width * 0.50
                    const eyeScreenY = puppet.windowOrigin.y + puppet.height - puppet.width * 0.52
                    Live.setGlobalCursor(puppet.rigState, c.x - eyeScreenX, c.y - eyeScreenY, c.x, c.y)
                }
            }
        }
    }

    property double lastStepMs: 0
    function stepRig(dtSeconds) {
        const dt = Math.min(0.08, Math.max(0.004, dtSeconds))
        const amp = puppet.amplitudeSampler ? puppet.amplitudeSampler() : 0
        puppet.pose = Live.step(puppet.rigState, dt, {
            face: puppet.face,
            action: puppet.action,
            dragging: puppet.dragging,
            reply: puppet.reply,
            speaking: amp > 0.01 || (!puppet.hasLiveAudio && !!puppet.reply && !!puppet.spokenText),
            speechAmp: amp,
            hasLiveAudio: puppet.hasLiveAudio,
            energyScale: Live.soulEnergyScale(puppet.soulState)
        })
    }

    // Use a paced timer so 100Hz/120Hz displays do not spin the shared GUI thread
    // faster than the selected performance mode (60 / 30 / 15 FPS).
    Timer {
        interval: Math.max(16, Math.round(1000 / Math.max(1, puppet.targetFps)))
        repeat: true
        running: puppet.ready && !puppet.paused && puppet.visible && !puppet.resting
        onRunningChanged: puppet.lastStepMs = running ? Date.now() : 0
        onTriggered: {
            const now = Date.now()
            const dt = puppet.lastStepMs > 0 ? (now - puppet.lastStepMs) / 1000.0 : (interval / 1000.0)
            puppet.lastStepMs = now
            puppet.stepRig(dt)
            // Allow the rig's 3.2 s gaze hold and 1.4 s return to finish.
            // Never hold a partially closed blink or a recovering tap.
            if (puppet.canRest && !puppet.emotionAnimating && now - puppet.lastMotionMs >= 2400
                    && (!puppet.rigState.gazeActive || puppet.rigState.gazeIdleAge >= 4.9)
                    && puppet.rigState.blinkPhase < 0 && puppet.rigState.blinkTimer > 0.4
                    && puppet.tapTime < 0)
                puppet.resting = true
        }
    }
}
