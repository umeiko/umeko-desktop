import QtQuick
import "YanamiLiveRig.js" as Live

Item {
    id: puppet
    objectName: "desktopPetAnimation"
    required property string skeleton
    required property string directory
    required property string action
    required property bool paused
    required property bool dragging
    required property string selectedFace
    required property string reply
    required property string spokenText
    required property bool failedReply
    // Optional hooks from DesktopPetWindow for global gentle gaze & acoustic lip-sync
    property var cursorSampler: null
    property var amplitudeSampler: null
    property point windowOrigin: Qt.point(0, 0)
    signal failed()

    readonly property real paintedHeight: width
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
        done:     ["amazed", "happy", "laugh", "proud"],
        error:    ["nervous", "sad", "startled"]
    })

    readonly property string face: {
        if (selectedFace) return selectedFace
        if (reaction) return reaction
        if (failedReply) return "nervous"
        if (reply) {
            if (/抱歉|失败|出错|sorry|failed/i.test(reply)) return "sad"
            if (/谢谢|喜欢|感谢|thank|[❤💕]/i.test(reply)) return "adore"
            if (/哈哈|嘿嘿|haha|[🤣😂]/i.test(reply)) return "laugh"
            if (/[?？]\s*$/.test(reply)) return "puzzled"
            if (/[!！]|完成|搞定|done\b/i.test(reply)) return "amazed"
            return "smile"
        }
        const list = moods[action] || moods.idle
        return list[variation % list.length]
    }

    function dragBy(dx, dy) {
        if (!ready || paused || width <= 0) return
        const scale = 1254.0 / width
        Live.injectDrag(rigState, dx * scale, dy * scale)
    }

    function tap(nx, ny) {
        if (!ready || paused) return
        const side = nx >= 0.5 ? 1 : -1
        const zone = ny < 0.39 ? 0 : ny < 0.62 ? 1 : 2
        const pools = [
            ["happy", "adore", "shy", "proud"],
            nx < 0.5 ? ["wink", "playful", "shy", "pouting"] : ["wink", "shy", "puzzled", "smug"],
            ["laugh", "happy", "amazed", "playful"]
        ]
        const pool = pools[zone]
        reaction = pool[tapCount++ % pool.length]
        Live.triggerTap(rigState, zone, side)
        recover.restart()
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
    onFaceChanged: if (paused && ready) {
        // Snap expression smoothly when user previews expressions while paused
        for (let i = 0; i < 30; ++i)
            pose = Live.step(rigState, 0.03, { face: face, action: action, dragging: false, speaking: false, speechAmp: 0 })
    }
    onDraggingChanged: if (dragging) { reaction = ""; recover.stop() }
    onPausedChanged: if (paused) {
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
            meshFailed = false
            pose = Live.step(rigState, 0.016, { face: face, action: action, dragging: false, speaking: false, speechAmp: 0 })
        } catch (err) {
            console.warn("Yanami live rig error:", err)
            failed()
        }
    }

    onSkeletonChanged: loadRig()
    Component.onCompleted: loadRig()

    // Single shared 2048x2048 premultiplied texture atlas uploaded ONCE to GPU
    Image {
        id: atlasImg
        source: puppet.directory ? puppet.directory + "atlas.png" : ""
        visible: false
        asynchronous: false
        cache: false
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
        visible: puppet.ready && opacity > 0.004
        transform: [
            Scale { origin.x: wl.pivX; origin.y: wl.pivY; xScale: wl.sclX; yScale: wl.sclY },
            Rotation { origin.x: wl.pivX; origin.y: wl.pivY; angle: wl.rotDeg }
        ]
        Loader {
            anchors.fill: parent
            active: puppet.meshActive && !!puppet.directory
            sourceComponent: ShaderEffect {
                property variant uAtlas: atlasImg
                property vector4d uUvRect: puppet.uvVec(wl.partId)
                property vector4d uDeformA: wl.uDeformA
                property vector4d uDeformB: wl.uDeformB
                property vector4d uDeformC: wl.uDeformC
                property vector4d uTint: wl.uTint
                mesh: GridMesh { resolution: Qt.size(wl.info.mesh[0], wl.info.mesh[1]) }
                vertexShader: puppet.directory + "shaders/warp.vert.qsb"
                fragmentShader: puppet.directory + "shaders/atlas.frag.qsb"
                onStatusChanged: if (status === ShaderEffect.Error && puppet.directory) {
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
                source: atlasImg.source
                width: 2048; height: 2048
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
        visible: puppet.ready && opacity > 0.004
        Loader {
            anchors.fill: parent
            active: puppet.meshActive && !!puppet.directory
            sourceComponent: ShaderEffect {
                property variant uAtlas: atlasImg
                property vector4d uMaskRect: puppet.uvVec(eml.socketId)
                property vector4d uPartRect: puppet.uvVec(eml.partId)
                property vector4d uPartMap: puppet.partMapVec(eml.socketId, eml.partId)
                property vector4d uGaze: eml.uGaze
                property vector4d uEyeAnim: eml.uEyeAnim
                mesh: GridMesh { resolution: Qt.size(12, 12) }
                vertexShader: puppet.directory + "shaders/eye_mask.vert.qsb"
                fragmentShader: puppet.directory + "shaders/eye_mask.frag.qsb"
                onStatusChanged: if (status === ShaderEffect.Error && puppet.directory) {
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
                    source: atlasImg.source
                    width: 2048; height: 2048
                    x: eml.pInfo.atlasRect ? -eml.pInfo.atlasRect[0] : 0
                    y: eml.pInfo.atlasRect ? -eml.pInfo.atlasRect[1] : 0
                    mipmap: true; smooth: true
                }
            }
        }
    }

    // Main 1254x1254 logical stage scaled crisply to puppet.width (default 192px)
    Item {
        id: stage
        anchors.bottom: parent.bottom
        width: 1254
        height: 1254
        transformOrigin: Item.BottomLeft
        scale: puppet.width / 1254.0

        // === ROOT BODY GROUP (Feet stay grounded when standing; swings from upper body when picked up!) ===
        Item {
            id: bodyGroup
            anchors.fill: parent
            visible: puppet.ready
            x: puppet.pose.rootX
            y: puppet.pose.rootY
            transform: Rotation {
                origin.x: 600
                origin.y: puppet.pose.held > 0.35 ? 680 : 1155
                angle: puppet.pose.bodyRot
            }

            // 1. Back Hair (attached to head motion, inverse 2.5D depth parallax!)
            Item {
                id: backHairHolder
                anchors.fill: parent
                x: puppet.pose.headX - puppet.pose.angleX * 16
                y: puppet.pose.headY - puppet.pose.angleY * 10
                transform: Rotation { origin.x: 596; origin.y: 735; angle: puppet.pose.headRot }
                WarpLayer {
                    partId: "hair_back"
                    uDeformA: Qt.vector4d(puppet.pose.backH * 1.45, Math.abs(puppet.pose.backH) * 0.25, 3.2, 0.35 * puppet.pose.breath + puppet.pose.bodySquash * 0.45)
                    uDeformB: Qt.vector4d(-puppet.pose.angleX * 1.4, -puppet.pose.angleY, 0, puppet.pose.wave)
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
                transform: Rotation { origin.x: 596; origin.y: 735; angle: puppet.pose.headRot }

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
                EyeMaskedLayer {
                    socketId: "sclera_l"; partId: "eye_tear_l"
                    opacity: headGroup.leftOpenVis * puppet.pose.tear
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.04, puppet.pose.ballY * 0.03 + Math.sin(puppet.pose.wave * 2.5) * 0.015, 1.0, 0.0)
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
                EyeMaskedLayer {
                    socketId: "sclera_r"; partId: "eye_tear_r"
                    opacity: headGroup.rightOpenVis * puppet.pose.tear
                    shiftX: headGroup.eyeShiftX; shiftY: headGroup.eyeShiftY
                    uGaze: Qt.vector4d(puppet.pose.ballX * 0.04, puppet.pose.ballY * 0.03 + Math.sin(puppet.pose.wave * 2.5) * 0.015, 1.0, 0.0)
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
                readonly property real openScaleY: 0.45 + 0.72 * Math.max(puppet.pose.mouthOpen, puppet.pose.mouthId === "open" || puppet.pose.mouthId === "wide" || puppet.pose.mouthId === "oh" ? 0.75 : 0.0)
                WarpLayer {
                    partId: "mouth_closed"
                    opacity: puppet.pose.mouthId === "closed" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    uDeformA: Qt.vector4d(0, 0, -puppet.pose.mouthArch * 0.45, puppet.pose.mouthArch * 0.18)
                }
                WarpLayer {
                    partId: "mouth_open"
                    opacity: puppet.pose.mouthId === "open" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    sclY: headGroup.openScaleY
                    sclX: 0.92 + 0.14 * puppet.pose.mouthOpen
                }
                WarpLayer {
                    partId: "mouth_wide"
                    opacity: puppet.pose.mouthId === "wide" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    sclY: headGroup.openScaleY
                    sclX: 0.94 + 0.12 * puppet.pose.mouthOpen
                }
                WarpLayer {
                    partId: "mouth_oh"
                    opacity: puppet.pose.mouthId === "oh" ? 1 : 0
                    shiftX: headGroup.eyeShiftX * 1.05; shiftY: headGroup.eyeShiftY * 1.05
                    sclY: 0.75 + 0.35 * Math.max(0.4, puppet.pose.mouthOpen)
                    sclX: 0.88 + 0.18 * Math.max(0.4, puppet.pose.mouthOpen)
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

                // === FRONT HAIR LAYERS (Bangs Shadow + Side Locks + Bangs + Bouncy Ahoge!) ===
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
                    shiftX: headGroup.ax * 18
                    shiftY: headGroup.ay * 11
                    uDeformA: Qt.vector4d(puppet.pose.bangs * 1.15, Math.abs(puppet.pose.bangs) * 0.14, 1.8, 0.15 * puppet.pose.breath)
                    uDeformB: Qt.vector4d(headGroup.ax, headGroup.ay, 0, puppet.pose.wave + 0.3)
                }
                WarpLayer {
                    partId: "hair_ahoge"
                    shiftX: headGroup.ax * 7
                    shiftY: headGroup.ay * 5
                    rotDeg: puppet.pose.ahoge * 0.55
                    uDeformA: Qt.vector4d(puppet.pose.ahoge * 1.65, -Math.abs(puppet.pose.ahoge) * 0.28, 3.0, 0.2 * puppet.pose.breath)
                    uDeformB: Qt.vector4d(headGroup.ax * 0.6, headGroup.ay * 0.5, 0, puppet.pose.wave * 1.3)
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

    // Gentle 30Hz global cursor gaze sampling (zero cost when paused or hidden)
    Timer {
        interval: 33
        running: puppet.ready && !puppet.paused && puppet.visible && !puppet.dragging
        repeat: true
        onTriggered: {
            if (puppet.tracking) {
                Live.setGlobalCursor(puppet.rigState, puppet.gazeTarget.x * 460, puppet.gazeTarget.y * 360,
                                     puppet.gazeTarget.x * 460, puppet.gazeTarget.y * 360)
            } else if (puppet.cursorSampler) {
                const c = puppet.cursorSampler()
                if (c && c.x !== undefined && c.y !== undefined) {
                    const eyeScreenX = puppet.windowOrigin.x + puppet.width * 0.50
                    const eyeScreenY = puppet.windowOrigin.y + puppet.height - puppet.width * 0.52
                    Live.setGlobalCursor(puppet.rigState, c.x - eyeScreenX, c.y - eyeScreenY, c.x, c.y)
                }
            }
        }
    }

    // Smooth 60 FPS GPU animation loop (no 33fps idle stutter!)
    FrameAnimation {
        running: puppet.ready && !puppet.paused && puppet.visible
        onTriggered: {
            const dt = Math.min(0.05, Math.max(0.004, frameTime))
            const amp = (puppet.amplitudeSampler && puppet.reply) ? puppet.amplitudeSampler() : 0
            puppet.pose = Live.step(puppet.rigState, dt, {
                face: puppet.face,
                action: puppet.action,
                dragging: puppet.dragging,
                speaking: !!puppet.reply && (amp > 0.01 || !!puppet.spokenText),
                speechAmp: amp
            })
        }
    }
}
