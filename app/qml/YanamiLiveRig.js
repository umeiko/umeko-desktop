.pragma library

// YanamiLiveRig.js — Live2D-class 2.5D Parametric Physics & Animation Kernel
// Drives 24 continuous orthogonal VTuber parameters + 8 second-order spring chains
// in canonical 1254x1254 Y-down pixel coordinates.

function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v }
function lerp(a, b, t) { return a + (b - a) * t }
function smoothstep(v) { v = clamp(v, 0, 1); return v * v * (3 - 2 * v) }
function damp(cur, target, rate, dt) {
    return cur + (target - cur) * (1 - Math.exp(-rate * dt))
}

function spring(st, target, k, c, dt, limit) {
    // Semi-implicit Euler in substeps (called at 120Hz) for unconditional stability
    const f = k * (target - st.p) - c * st.v
    st.v += f * dt
    st.p += st.v * dt
    if (limit > 0) {
        if (st.p > limit) { st.p = limit; if (st.v > 0) st.v *= -0.25 }
        else if (st.p < -limit) { st.p = -limit; if (st.v < 0) st.v *= -0.25 }
    }
}

// 20 curated, 100% hand-painted VTuber expressions (continuous orthogonal parameter targets!)
// Fields:
//   eL, eR: eye open (0=shut, 1=normal, 1.12=wide)
//   sL, sR: eye smile crescent (0..1)
//   bL, bR: brow Y offset (-1=raised, +1=lowered)
//   baL, baR: brow tilt (-1=worried outer down, +1=fierce inner down)
//   mRest: resting mouth sprite ("closed"|"open"|"wide"|"oh"|"cat"|"tongue"|"pout")
//   mArch: closed-mouth smile curvature (-1=frown, 0=neutral, +1=happy)
//   cheek: rosy blush glow (0..1)
//   star, tear: glistening eye overlay opacity (0..1)
//   pupil: subtle iris scale (0.88..1.06)
//   fx: optional hand-painted comic accent (""|"sparkle"|"music"|"heart"|"sweat"|"question"|"anger")
//   tilt: subtle emotional head tilt bias in degrees
// Curated open-eyed hand-painted VTuber expressions (closed-eye poses omitted
// so chibi proportions stay expressive and bright).
const EXPRESSIONS = {
    smile:    { eL:1.00, eR:1.00, sL:0.10, sR:0.10, bL: 0.00, bR: 0.00, baL: 0.00, baR: 0.00, mRest:"closed", mArch: 0.25, cheek:0.22, star:0.0, tear:0.0, pupil:1.00, fx:"",         tilt: 0.0 },
    amazed:   { eL:1.10, eR:1.10, sL:0.15, sR:0.15, bL:-0.65, bR:-0.65, baL:-0.10, baR:-0.10, mRest:"closed", mArch: 0.92, cheek:0.62, star:1.0, tear:0.0, pupil:1.05, fx:"sparkle",  tilt:-1.8 },
    shy:      { eL:0.88, eR:0.88, sL:0.20, sR:0.20, bL: 0.25, bR: 0.25, baL:-0.65, baR:-0.65, mRest:"pout",   mArch:-0.15, cheek:0.98, star:0.0, tear:0.30,pupil:1.04, fx:"",         tilt:-3.2 },
    thinking: { eL:0.86, eR:0.92, sL:0.00, sR:0.00, bL: 0.25, bR:-0.25, baL:-0.25, baR: 0.35, mRest:"pout",   mArch:-0.20, cheek:0.12, star:0.0, tear:0.0, pupil:0.96, fx:"",         tilt: 4.2 },
    puzzled:  { eL:0.92, eR:0.98, sL:0.00, sR:0.00, bL: 0.30, bR:-0.40, baL:-0.35, baR: 0.25, mRest:"oh",     mArch:-0.10, cheek:0.18, star:0.0, tear:0.0, pupil:0.98, fx:"question", tilt: 5.0 },
    focused:  { eL:0.84, eR:0.84, sL:0.00, sR:0.00, bL: 0.45, bR: 0.45, baL: 0.45, baR: 0.45, mRest:"closed", mArch:-0.25, cheek:0.08, star:0.0, tear:0.0, pupil:0.92, fx:"",         tilt:-1.2 },
    expect:   { eL:1.08, eR:1.08, sL:0.12, sR:0.12, bL:-0.50, bR:-0.50, baL:-0.15, baR:-0.15, mRest:"oh",     mArch: 0.35, cheek:0.52, star:0.85,tear:0.0, pupil:1.05, fx:"sparkle",  tilt: 1.5 },
    smug:     { eL:0.78, eR:0.80, sL:0.32, sR:0.32, bL:-0.15, bR: 0.20, baL: 0.30, baR:-0.15, mRest:"cat",    mArch: 0.75, cheek:0.42, star:0.0, tear:0.0, pupil:0.98, fx:"sparkle",  tilt: 3.4 },
    pouting:  { eL:0.82, eR:0.82, sL:0.00, sR:0.00, bL: 0.55, bR: 0.55, baL: 0.65, baR: 0.65, mRest:"pout",   mArch:-0.65, cheek:0.75, star:0.0, tear:0.0, pupil:0.96, fx:"",         tilt:-2.8 },
    nervous:  { eL:1.04, eR:1.04, sL:0.00, sR:0.00, bL: 0.35, bR: 0.35, baL:-0.75, baR:-0.75, mRest:"pout",   mArch:-0.45, cheek:0.35, star:0.0, tear:0.15,pupil:0.90, fx:"sweat",    tilt:-2.0 },
    angry:    { eL:0.80, eR:0.80, sL:0.00, sR:0.00, bL: 0.72, bR: 0.72, baL: 0.90, baR: 0.90, mRest:"pout",   mArch:-0.85, cheek:0.82, star:0.0, tear:0.0, pupil:0.92, fx:"anger",    tilt:-2.2 },
    sad:      { eL:0.86, eR:0.86, sL:0.00, sR:0.00, bL: 0.45, bR: 0.45, baL:-0.85, baR:-0.85, mRest:"pout",   mArch:-0.75, cheek:0.42, star:0.0, tear:1.0, pupil:1.02, fx:"",         tilt:-3.8 },
    startled: { eL:1.14, eR:1.14, sL:0.00, sR:0.00, bL:-0.75, bR:-0.75, baL:-0.35, baR:-0.35, mRest:"oh",     mArch:-0.20, cheek:0.30, star:0.0, tear:0.0, pupil:0.88, fx:"sweat",    tilt: 2.0 },
}

const ALIASES = {
    happy: "amazed", laugh: "amazed", grin: "amazed", wink: "smug",
    adore: "expect", proud: "smug", playful: "smug",
    sleepy: "thinking", dozing: "thinking",
    serious: "focused", blank: "thinking",
    deadpan: "pouting", pleading: "sad", crying: "sad", ouch: "startled",
    dizzy: "nervous", panic: "startled"
}

function resolveExpression(name) {
    const key = EXPRESSIONS[name] ? name : (ALIASES[name] || "smile")
    return EXPRESSIONS[key]
}

// Map Pet Soul runtime state (10 emotions + mood/energy/bond/inertia) into the
// 20 hand-painted Yanami expressions. Returns "" when Soul is disabled so the
// puppet preserves its default task-driven / regex behavior untouched.
function soulExpression(soulState) {
    if (!soulState || !soulState.enabled) return ""
    const st = soulState.state
    if (!st || typeof st !== "object") return ""
    const emo = String(st.last_emotion || "warm").toLowerCase()
    const mood = typeof st.mood === "number" ? st.mood : 76
    const energy = typeof st.energy === "number" ? st.energy : 80
    const bond = typeof st.bond === "number" ? st.bond : 35
    const upset = typeof st.upset_turns === "number" ? st.upset_turns : 0
    const disgust = typeof st.disgust_turns === "number" ? st.disgust_turns : 0

    if (disgust > 0 || emo === "disgust") return mood <= 48 ? "angry" : "pouting"
    if (upset > 0 || emo === "pout") return mood <= 42 ? "sad" : "pouting"
    if (emo === "sleepy" || energy <= 35) return "thinking"
    if (emo === "worry") return mood <= 48 ? "sad" : "nervous"
    if (emo === "shy") return "shy"
    if (emo === "proud" || emo === "playful") return "smug"
    if (emo === "happy") return "amazed"
    if (emo === "care") return (bond >= 60 && mood >= 72) ? "expect" : "smile"
    if (mood <= 48) return "pouting"
    if (mood >= 88) return "amazed"
    return "smile"
}

function soulIsNegative(soulState) {
    if (!soulState || !soulState.enabled || !soulState.state) return false
    const st = soulState.state
    const emo = String(st.last_emotion || "warm").toLowerCase()
    const mood = typeof st.mood === "number" ? st.mood : 76
    const upset = typeof st.upset_turns === "number" ? st.upset_turns : 0
    const disgust = typeof st.disgust_turns === "number" ? st.disgust_turns : 0
    return disgust > 0 || upset > 0 || mood <= 48 || emo === "disgust" || emo === "pout" || emo === "worry"
}

function soulEnergyScale(soulState) {
    if (!soulState || !soulState.enabled || !soulState.state) return 1.0
    const energy = typeof soulState.state.energy === "number" ? soulState.state.energy : 80
    const mood = typeof soulState.state.mood === "number" ? soulState.state.mood : 76
    if (energy <= 35) return 0.68
    if (mood <= 45) return 0.80
    if (energy >= 85 && mood >= 82) return 1.08
    return 1.0
}

function createState() {
    return {
        t: 0,
        // Current smoothed continuous parameters
        angleX: 0, angleY: 0, angleZ: 0,
        bodyX: 0, bodyY: 0, bodyZ: 0,
        breath: 0,
        eyeLOpen: 1, eyeROpen: 1, eyeLSmile: 0.1, eyeRSmile: 0.1,
        ballX: 0, ballY: 0,
        browLY: 0, browRY: 0, browLAngle: 0, browRAngle: 0,
        mouthOpen: 0, mouthArch: 0.25, mouthVowel: 0,
        cheek: 0.22, star: 0, tear: 0, pupil: 1.0,
        fxName: "", fxAlpha: 0, fxAge: 0,
        dragLift: 0,
        dragShock: 0,
        // Autonomous micro-life timers
        blinkTimer: 1.4,
        blinkPhase: -1,
        blinkDouble: false,
        blinkSoft: false,
        saccadeTimer: 2.1,
        saccadeX: 0, saccadeY: 0,
        idlePoseTimer: 5.5,
        idleTiltTarget: 0,
        // Global gaze input + idle-return tracking
        gazeRawX: 0, gazeRawY: 0,
        gazeActive: false,
        gazeIdleAge: 0,
        lastCursorX: -99999, lastCursorY: -99999,
        // Tap & Landing impulses
        tapTimer: -1, tapZone: 0, tapSide: 1,
        landTimer: -1, landStrength: 0,
        // Drag impulses (consumed per step)
        dragImpX: 0, dragImpY: 0,
        // 8 Second-order spring chains
        sAhoge:   { p: 0, v: 0 },
        sBangs:   { p: 0, v: 0 },
        sSideL:   { p: 0, v: 0 },
        sSideR:   { p: 0, v: 0 },
        sBackH:   { p: 0, v: 0 },
        sRibbon:  { p: 0, v: 0 },
        sSkirt:   { p: 0, v: 0 },
        sJellyX:  { p: 0, v: 0 },
        sJellyY:  { p: 0, v: 0 },
        sDragX:   { p: 0, v: 0 },
        sDragY:   { p: 0, v: 0 },
        prevAngleX: 0,
        prevAngleZ: 0,
        prevBallX: 0,
        prevBallY: 0,
        // Muted syllable lip-sync state
        textPulse: 0,
        textVowel: 0,
        // Autonomous tearful sniffle + flustered double-blink to hide tears when user talks!
        sniffleTimer: 5.5,
        sniffleAge: -1,
        hideTearAge: -1,
        tearCleared: 0,
        prevEngaged: false,
    }
}

function triggerHideTears(st) {
    if (!st) return
    st.hideTearAge = 0
    st.sniffleAge = -1
    // Crisp hurried double-blink + tiny startled ahoge bounce to blink tears away cleanly
    st.blinkPhase = 0
    st.blinkDouble = true
    st.blinkSoft = false
    st.sAhoge.v += 16
}

function injectDrag(st, dxArt, dyArt) {
    st.dragImpX += clamp(dxArt, -90, 90)
    st.dragImpY += clamp(dyArt, -90, 90)
}

function triggerTap(st, zone, side) {
    // zone: 0=head pat, 1=cheek poke, 2=body/bow tap
    st.tapTimer = 0
    st.tapZone = zone
    st.tapSide = side >= 0 ? 1 : -1
    // Inject crisp physical sparkle into ahoge, hair, ribbon & jelly eyes!
    if (zone === 0) {
        st.sAhoge.v += 28 * st.tapSide
        st.sSideL.v -= 14
        st.sSideR.v += 14
        st.sJellyY.v += 9
    } else if (zone === 1) {
        st.sAhoge.v -= 22 * st.tapSide
        st.sSideL.v += 18 * st.tapSide
        st.sSideR.v += 18 * st.tapSide
        st.sJellyX.v += 11 * st.tapSide
    } else {
        st.sRibbon.v += 32
        st.sSkirt.v += 18 * st.tapSide
        st.sAhoge.v += 16
    }
}

function triggerSpokenChar(st, ch, len) {
    if (!ch || /[\s.,!?，。！？、…—~]/.test(ch)) {
        st.textPulse = Math.min(st.textPulse, 0.12)
        return
    }
    st.textPulse = 0.88
    if (/[oOuU哦喔呜唔噢啊]/.test(ch)) st.textVowel = 1 // rounded 'oh'
    else if (/[aAeE哈呀啦哇啊！!]/.test(ch)) st.textVowel = 2 // wide 'ah'
    else st.textVowel = (len % 5 === 0) ? 1 : 0 // natural open
}

function setGlobalCursor(st, relX, relY, rawScreenX, rawScreenY) {
    const moved = Math.hypot(rawScreenX - st.lastCursorX, rawScreenY - st.lastCursorY)
    if (moved > 2.5) {
        st.lastCursorX = rawScreenX
        st.lastCursorY = rawScreenY
        st.gazeIdleAge = 0
        st.gazeActive = true
    }
    // Smooth hyperbolic-tangent falloff: responsive near pet, gentle across wide monitors
    const nx = Math.tanh(relX / 340.0)
    const ny = Math.tanh(relY / 280.0)
    st.gazeRawX = clamp(nx, -1, 1)
    st.gazeRawY = clamp(ny, -1, 1)
}

function step(st, dt, inputs) {
    dt = clamp(dt, 0.001, 0.05)
    st.t += dt
    const t = st.t
    const expr = resolveExpression(inputs.face || "smile")
    const dragging = !!inputs.dragging
    const speaking = !!inputs.speaking
    const energyScale = clamp(inputs.energyScale === undefined ? 1.0 : inputs.energyScale, 0.55, 1.15)
    const calm = (inputs.action === "idle" ? 1.0 : 0.72) * energyScale

    // 1. Asymmetric organic breathing (3.85s period, 42% inhale / 58% exhale)
    const bPhase = (t / 3.85) % 1.0
    const bWave = bPhase < 0.42
        ? 0.5 - 0.5 * Math.cos(Math.PI * (bPhase / 0.42))
        : 0.5 + 0.5 * Math.cos(Math.PI * ((bPhase - 0.42) / 0.58))
    st.breath = bWave

    // 2. Non-repeating slow organic sway (irrational frequencies -> never feels like a loop!)
    const sway1 = Math.sin(t * 0.63) * 0.55 + Math.sin(t * 0.37 + 1.1) * 0.30 + Math.sin(t * 0.19 + 2.4) * 0.15
    const sway2 = Math.cos(t * 0.47 + 0.5) * 0.60 + Math.sin(t * 0.29 + 1.8) * 0.40

    // Occasional gentle curious head tilt every 5..10s
    st.idlePoseTimer -= dt
    if (st.idlePoseTimer <= 0) {
        st.idlePoseTimer = 4.8 + Math.random() * 5.2
        st.idleTiltTarget = (Math.random() < 0.38) ? 0 : (Math.random() * 2 - 1) * 3.8
    }

    // 3. Global cursor gaze with gentle 3.5s idle return + natural micro-saccades
    st.gazeIdleAge += dt
    const gazeWeight = (st.gazeActive && !dragging)
        ? clamp(1.0 - (st.gazeIdleAge - 3.2) / 1.4, 0, 1)
        : 0.0

    st.saccadeTimer -= dt
    if (st.saccadeTimer <= 0) {
        st.saccadeTimer = 1.8 + Math.random() * 3.4
        if (Math.random() < 0.45) {
            st.saccadeX = 0; st.saccadeY = 0
        } else {
            st.saccadeX = (Math.random() * 2 - 1) * 0.42
            st.saccadeY = (Math.random() * 2 - 1) * 0.26
        }
    }

    const targetBallX = lerp(st.saccadeX * calm, st.gazeRawX, gazeWeight)
    const targetBallY = lerp(st.saccadeY * calm, st.gazeRawY, gazeWeight)

    // 4. Drag lift & landing release choreography
    if (dragging) {
        const wasLifted = st.dragLift > 0.2
        st.dragLift = Math.min(1.0, st.dragLift + dt * 5.5)
        st.landTimer = -1
        if (!wasLifted && st.dragLift >= 0.2) {
            st.dragShock = 0.34
            st.sAhoge.v += 24
            st.sRibbon.v += 22
        }
        if (st.dragShock > 0) st.dragShock = Math.max(0, st.dragShock - dt)
    } else {
        if (st.dragLift > 0.01 && st.landTimer < 0) {
            st.landTimer = 0
            st.landStrength = smoothstep(st.dragLift)
            st.sAhoge.v -= 28 * st.landStrength
            st.sRibbon.v += 30 * st.landStrength
            st.sSkirt.v += 16 * st.landStrength
            st.sSideL.v -= 18 * st.landStrength
            st.sSideR.v += 18 * st.landStrength
        }
        st.dragLift = Math.max(0.0, st.dragLift - dt * 6.5)
        st.dragShock = 0
    }
    if (st.landTimer >= 0) {
        st.landTimer += dt
        if (st.landTimer > 0.72) st.landTimer = -1
    }
    const held = smoothstep(st.dragLift)
    const ground = 1.0 - held

    // Landing damped bounce pulse (foot -> body -> head cascade)
    let landSquash = 0
    if (st.landTimer >= 0) {
        const lt = st.landTimer
        landSquash = st.landStrength * Math.exp(-lt * 6.8) * Math.sin(lt * 13.5)
    }

    // Tap envelope (0..0.85s)
    let tapPulse = 0
    let tapHeadDip = 0
    let tapTilt = 0
    if (st.tapTimer >= 0) {
        st.tapTimer += dt
        const tt = st.tapTimer
        if (tt > 0.85) {
            st.tapTimer = -1
        } else {
            tapPulse = Math.exp(-tt * 5.2) * Math.sin(tt * 10.5)
            if (st.tapZone === 0) { // head pat: affectionate dip & cozy tilt
                tapHeadDip = Math.sin(clamp(tt / 0.55, 0, 1) * Math.PI) * 1.0
                tapTilt = st.tapSide * 5.5 * tapHeadDip
            } else if (st.tapZone === 1) { // cheek poke: cute shy dodge
                tapTilt = -st.tapSide * 7.5 * Math.sin(clamp(tt / 0.45, 0, 1) * Math.PI)
            } else { // chest/bow tap: cheerful little bounce
                tapHeadDip = -0.7 * tapPulse
            }
        }
    }

    // 5. Crisp natural blinking (fast 150ms flick; never lingers half-closed)
    let blinkMod = 1.0
    const eyesNaturallyOpen = (expr.eL > 0.45 || expr.eR > 0.45)
    if (st.blinkPhase >= 0) {
        st.blinkPhase += dt
        const hold = 0.015
        if (st.blinkPhase < 0.055) {
            blinkMod = 1.0 - smoothstep(st.blinkPhase / 0.055)
        } else if (st.blinkPhase < 0.055 + hold) {
            blinkMod = 0.0
        } else if (st.blinkPhase < 0.145 + hold) {
            blinkMod = smoothstep((st.blinkPhase - 0.055 - hold) / 0.09)
            if (st.blinkPhase - dt < 0.055 + hold) {
                st.sJellyY.v -= 7.5
            }
        } else {
            st.blinkPhase = -1
            if (st.blinkDouble) {
                st.blinkDouble = false
                st.blinkTimer = 0.14
            }
        }
    } else {
        st.blinkTimer -= dt
        if (st.blinkTimer <= 0) {
            if (eyesNaturallyOpen && st.dragShock <= 0) {
                st.blinkPhase = 0
                st.blinkDouble = Math.random() < 0.14
                st.blinkSoft = false
            }
            st.blinkTimer = 2.8 + Math.random() * 3.8
        }
    }

    // 5b. Subtle idle sniffle when tearful & flustered double-blink to hide tears when user talks!
    const engaged = Boolean(speaking || (inputs.reply && inputs.reply.length > 0)
        || inputs.action === "thinking" || inputs.action === "working" || st.tapTimer >= 0)
    const visibleTear = st.tear * (1.0 - st.tearCleared * 0.96)
    if (engaged && !st.prevEngaged && visibleTear > 0.22 && st.hideTearAge < 0) {
        triggerHideTears(st)
    }
    st.prevEngaged = engaged

    if (!engaged && !dragging && expr.tear >= 0.45 && visibleTear > 0.30 && st.sniffleAge < 0 && st.hideTearAge < 0) {
        st.sniffleTimer -= dt
        if (st.sniffleTimer <= 0) {
            st.sniffleAge = 0
            st.sniffleTimer = 6.5 + Math.random() * 4.5
            st.sAhoge.v -= 7
        }
    } else if (expr.tear < 0.25) {
        st.sniffleTimer = 5.5
    }

    let sniffleWave = 0
    if (st.sniffleAge >= 0) {
        st.sniffleAge += dt
        if (st.sniffleAge >= 0.55) {
            st.sniffleAge = -1
        } else {
            sniffleWave = Math.sin((st.sniffleAge / 0.55) * Math.PI)
        }
    }

    let hidePerk = 0
    let hideBlush = 0
    if (st.hideTearAge >= 0) {
        st.hideTearAge += dt
        const u = st.hideTearAge / 0.62
        if (u >= 1.0) {
            st.hideTearAge = -1
        } else {
            hidePerk = Math.sin(clamp(u / 0.55, 0, 1) * Math.PI)
            hideBlush = smoothstep(u / 0.25) * smoothstep((1.0 - u) / 0.35)
            // Tears clear smoothly right across the hurried double-blink
            st.tearCleared = Math.max(st.tearCleared, smoothstep((u - 0.12) / 0.42))
        }
    }
    if (expr.tear < 0.1) {
        st.tearCleared = damp(st.tearCleared, 0, 2.5, dt)
    } else if (st.hideTearAge < 0 && st.tearCleared > 0) {
        // Stay composed while conversing; gently well back up if left alone & still sad
        st.tearCleared = Math.max(0, st.tearCleared - dt * (engaged ? 0.04 : 0.14))
    }

    // 6. Target Head 2.5D XYZ & Body coordinates
    const headPatSmile = (st.tapTimer >= 0 && st.tapZone === 0 && expr.mArch >= 0) ? tapHeadDip : 0
    const shockBlend = clamp(st.dragShock / 0.34, 0, 1)

    const targetAngleX = clamp(targetBallX * 0.78 + sway1 * 0.14 * ground * calm, -1, 1)
    const targetAngleY = clamp(targetBallY * 0.62 + (bWave - 0.5) * 0.14 + sway2 * 0.08 * ground - headPatSmile * 0.18 + sniffleWave * 0.14 - hidePerk * 0.16, -1, 1)
    const targetAngleZ = clamp(
        expr.tilt + st.idleTiltTarget * ground * calm + sway1 * 2.1 * ground * calm + tapTilt + targetBallX * 2.8 - st.sDragX.p * 0.65,
        -14, 14
    )

    st.angleX = damp(st.angleX, targetAngleX, 9.5, dt)
    st.angleY = damp(st.angleY, targetAngleY, 9.5, dt)
    st.angleZ = damp(st.angleZ, targetAngleZ, 8.5, dt)

    st.bodyX = damp(st.bodyX, targetBallX * 0.25 + sway1 * 0.28 * ground * calm, 5.5, dt)
    st.bodyY = damp(st.bodyY, (bWave - 0.5) * 1.0 - landSquash * 1.2 - tapPulse * 0.5 + sniffleWave * 0.65 - hidePerk * 0.4, 11.0, dt)
    st.bodyZ = damp(st.bodyZ, sway1 * 1.6 * ground * calm + tapTilt * 0.22 + st.sDragX.p * 0.45, 7.0, dt)

    // Smoothly interpolate orthogonal facial parameters (keep eyes bright & open; never awkward half-shut slits)
    const rawEyeL = lerp(expr.eL, 1.14, shockBlend)
    const rawEyeR = lerp(expr.eR, 1.14, shockBlend)
    st.eyeLOpen = damp(st.eyeLOpen, clamp(rawEyeL * blinkMod, 0, 1.16), 24, dt)
    st.eyeROpen = damp(st.eyeROpen, clamp(rawEyeR * blinkMod, 0, 1.16), 24, dt)
    st.eyeLSmile = damp(st.eyeLSmile, expr.sL, 14, dt)
    st.eyeRSmile = damp(st.eyeRSmile, expr.sR, 14, dt)

    st.ballX = damp(st.ballX, targetBallX, 18, dt)
    st.ballY = damp(st.ballY, targetBallY, 18, dt)

    st.browLY = damp(st.browLY, lerp(expr.bL, -0.75, shockBlend) - (bWave - 0.5) * 0.08, 13, dt)
    st.browRY = damp(st.browRY, lerp(expr.bR, -0.75, shockBlend) - (bWave - 0.5) * 0.08, 13, dt)
    st.browLAngle = damp(st.browLAngle, expr.baL, 13, dt)
    st.browRAngle = damp(st.browRAngle, expr.baR, 13, dt)

    st.cheek = damp(st.cheek, clamp(Math.max(expr.cheek, headPatSmile * 0.72) + hideBlush * 0.30, 0, 1), 9, dt)
    st.star = damp(st.star, expr.star, 12, dt)
    st.tear = damp(st.tear, expr.tear, 10, dt)
    const renderedTear = clamp(st.tear * (1.0 - st.tearCleared * 0.96), 0, 1)
    st.pupil = damp(st.pupil, lerp(expr.pupil, 0.88, shockBlend), 14, dt)
    st.mouthArch = damp(st.mouthArch, expr.mArch, 12, dt)

    // Hand-painted FX accent fade
    if (expr.fx) {
        if (st.fxName !== expr.fx) { st.fxName = expr.fx; st.fxAge = 0 }
        st.fxAlpha = damp(st.fxAlpha, 1.0, 11, dt)
        st.fxAge += dt
    } else {
        st.fxAlpha = damp(st.fxAlpha, 0.0, 12, dt)
        if (st.fxAlpha < 0.02) st.fxName = ""
    }

    // 7. Orthogonal Lip-Sync (real pet-speech PCM amplitude OR smooth muted syllable cadence!)
    st.textPulse = Math.max(0, st.textPulse - dt * 5.2)
    let rawMouth = 0
    if (speaking) {
        const amp = clamp(inputs.speechAmp || 0, 0, 1)
        rawMouth = inputs.hasLiveAudio ? amp : (amp > 0.02 ? amp : st.textPulse)
        if (rawMouth > 0.05) {
            // Subtle speaking head-nod liveliness!
            st.angleY = clamp(st.angleY + rawMouth * 0.05, -1, 1)
        }
    }
    st.mouthOpen = damp(st.mouthOpen, rawMouth, rawMouth > st.mouthOpen ? 28 : 16, dt)

    // 8. Integrate all 8 Second-Order Spring Chains at fixed 120Hz substeps!
    const dAngleX = (st.angleX - st.prevAngleX) / dt
    const dAngleZ = (st.angleZ - st.prevAngleZ) / dt
    const dBallX = (st.ballX - st.prevBallX) / dt
    const dBallY = (st.ballY - st.prevBallY) / dt
    st.prevAngleX = st.angleX
    st.prevAngleZ = st.angleZ
    st.prevBallX = st.ballX
    st.prevBallY = st.ballY

    // Feed drag velocity impulse (only when actively dragging; holding still injects ZERO energy!)
    if (dragging) {
        st.sDragX.v -= st.dragImpX * 0.72
        st.sDragY.v += st.dragImpY * 0.95
    }
    st.dragImpX = 0
    st.dragImpY = 0

    // Excite hair, ribbon, skirt, and jelly highlights from real head & gaze accelerations!
    st.sAhoge.v  -= dAngleZ * 0.34 + dAngleX * 1.4
    st.sBangs.v  -= dAngleZ * 0.16 + dAngleX * 0.8
    st.sSideL.v  -= dAngleZ * 0.24 + dAngleX * 1.1
    st.sSideR.v  -= dAngleZ * 0.24 + dAngleX * 1.1
    st.sBackH.v  -= dAngleZ * 0.22 + dAngleX * 1.0
    st.sRibbon.v -= dAngleZ * 0.18
    st.sJellyX.v -= dBallX * 1.6
    st.sJellyY.v -= dBallY * 1.6

    const subDt = 1 / 120
    let rem = dt
    while (rem > 0.0001) {
        const h = Math.min(rem, subDt)
        rem -= h
        spring(st.sDragX, 0, 78, 10.8, h, 14)
        spring(st.sDragY, 0, 96, 13.0, h, 22)

        const dragWindX = held * st.sDragX.p * 2.1
        spring(st.sAhoge,  dragWindX * 1.15 - st.angleZ * 0.45, 165, 11.2, h, 28)
        spring(st.sBangs,  dragWindX * 0.55 - st.angleZ * 0.25, 145, 14.5, h, 14)
        spring(st.sSideL,  dragWindX * 1.10 - st.angleZ * 0.65 - (bWave - 0.5) * 2.0, 112, 11.5, h, 26)
        spring(st.sSideR,  dragWindX * 1.10 - st.angleZ * 0.65 + (bWave - 0.5) * 2.0, 112, 11.5, h, 26)
        spring(st.sBackH,  dragWindX * 1.25 - st.angleZ * 0.55, 86, 10.5, h, 28)
        spring(st.sRibbon, dragWindX * 0.85, 175, 13.5, h, 16)
        spring(st.sSkirt,  dragWindX * 1.35 + sway1 * 3.5 * ground, 95, 11.2, h, 24)
        spring(st.sJellyX, 0, 360, 15.0, h, 1.0)
        spring(st.sJellyY, 0, 360, 15.0, h, 1.0)
    }

    // 9. Compute final pose bundle consumed by YanamiPuppet.qml
    // Choose active mouth sprite smoothly without breaking emotion!
    // Happy/laughing expressions use open/wide smiles; neutral, calm, and negative
    // expressions (angry/pouting/sad/nervous/shy/smile) speak with neutral "oh" so
    // lip-sync never flashes an uncanny grin while talking or upset.
    let mouthId = expr.mRest
    let mouthScaleX = 1.0
    let mouthScaleY = 1.0
    const joyful = expr.mArch >= 0.75
    if (shockBlend > 0.35) {
        mouthId = "oh"
        mouthScaleX = 0.94
        mouthScaleY = 0.94
    } else if (st.mouthOpen > 0.14) {
        const open = clamp(st.mouthOpen, 0, 1)
        if (!joyful) {
            mouthId = "oh"
            if (expr.mArch <= -0.5) {
                mouthScaleX = 0.86 + 0.24 * open
                mouthScaleY = 0.36 + 0.56 * open
            } else {
                mouthScaleX = 0.74 + 0.22 * open
                mouthScaleY = 0.30 + 0.56 * open
            }
        } else if (st.textVowel === 1 && open < 0.72) {
            mouthId = "oh"
            mouthScaleX = 0.78 + 0.18 * open
            mouthScaleY = 0.36 + 0.50 * open
        } else {
            mouthId = "open"
            mouthScaleX = 0.76 + 0.14 * open
            mouthScaleY = 0.38 + 0.48 * open
        }
    } else if (mouthId === "oh") {
        mouthScaleX = 0.84
        mouthScaleY = 0.82
    } else if (mouthId === "open") {
        const bigLaugh = expr.mArch >= 0.95
        mouthScaleX = bigLaugh ? 0.88 : 0.78
        mouthScaleY = bigLaugh ? 0.84 : 0.72
    }

    // Legs: grounded subtle squash vs hip-pivoted soft dangle when picked up!
    const dragSwing = held * st.sDragX.p
    const legLAng = held * (-7.5 + dragSwing * 1.15)
    const legRAng = held * ( 6.5 + dragSwing * 1.15)

    // Arms: lively soft breath + smooth reaction lift + cute drag balance + tiny natural shoulder tuck on sniffle (always inside sleeve!)
    const happyLift = st.star * 6.5 * ground
    const tapArm = tapPulse * 11.0 * ground
    const shyTuck = (sniffleWave * 5.5 + hidePerk * 6.0) * ground
    const armLAng = -(2.5 * bWave * ground + happyLift + tapArm + held * (14 - dragSwing * 0.9) + sway1 * 2.2 * ground - shyTuck)
    const armRAng =  (2.5 * bWave * ground + happyLift + tapArm + held * (14 + dragSwing * 0.9) - sway1 * 2.2 * ground - shyTuck)

    return {
        // Global body hierarchy (Y-down pixels in 1254x1254 space)
        rootX: st.bodyX * 14,
        rootY: -st.bodyY * 9 + held * (st.sDragY.p * 0.65 - 12),
        bodyRot: st.bodyZ,
        bodySquash: landSquash * 0.75 + tapPulse * 0.35 + (bWave - 0.5) * 0.25,
        held: held,
        ground: ground,
        breath: bWave,

        // Head 2.5D transform & parallax drivers
        headX: st.bodyX * 10 + st.angleX * 14,
        headY: -st.bodyY * 12 + st.angleY * 10 + tapHeadDip * 16 + landSquash * 16 + held * (st.sDragY.p * 0.35 - 6) + sniffleWave * 5 - hidePerk * 6,
        headRot: st.angleZ,
        angleX: st.angleX,
        angleY: st.angleY,

        // Eyes (continuous blink + smile + masked gaze + jelly highlights!)
        eyeLOpen: st.eyeLOpen,
        eyeROpen: st.eyeROpen,
        eyeLSmile: st.eyeLSmile,
        eyeRSmile: st.eyeRSmile,
        ballX: st.ballX,
        ballY: st.ballY,
        jellyX: st.sJellyX.p,
        jellyY: st.sJellyY.p,
        pupil: st.pupil,
        star: st.star,
        tear: renderedTear,
        tearCycleL: (t * 0.68) % 1.0,
        tearCycleR: (t * 0.68 + 0.48) % 1.0,

        // Brows & Blush & Mouth & FX
        browLY: st.browLY,
        browRY: st.browRY,
        browLAngle: st.browLAngle,
        browRAngle: st.browRAngle,
        cheek: st.cheek,
        mouthId: mouthId,
        mouthOpen: st.mouthOpen,
        mouthArch: st.mouthArch,
        mouthScaleX: mouthScaleX,
        mouthScaleY: mouthScaleY,
        fxName: st.fxName,
        fxAlpha: st.fxAlpha,
        fxBob: Math.sin(st.fxAge * 5.0) * 7.0,

        // Limbs & Secondary Physics outputs
        armLAng: armLAng,
        armRAng: armRAng,
        legLAng: legLAng,
        legRAng: legRAng,
        legDropY: held * 12,
        ahoge:  st.sAhoge.p,
        bangs:  st.sBangs.p,
        sideL:  st.sSideL.p,
        sideR:  st.sSideR.p,
        backH:  st.sBackH.p,
        ribbon: st.sRibbon.p,
        skirt:  st.sSkirt.p,
        dragSwing: st.sDragX.p,
        dragSpeed: st.sDragX.v,
        tapTime: st.tapTimer,
        wave:   t * 2.4,
    }
}
