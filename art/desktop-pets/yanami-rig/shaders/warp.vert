#version 440
layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;
layout(location = 0) out vec2 vTexCoord;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 uUvRect;   // (u0, v0, du, dv) in atlas
    vec4 uDeformA;  // (bendX, bendY, arch_or_rectH, taper)
    vec4 uDeformB;  // (headX, headY, squash, wave)
    vec4 uDeformC;  // (anchorY, mode, eyeOpen, eyeSmile)
    vec4 uTint;     // (r, g, b, mixAmount)
};

void main() {
    vec2 uv = qt_MultiTexCoord0;
    vTexCoord = uUvRect.xy + uv * uUvRect.zw;

    vec4 p = qt_Vertex;
    float anchorY = uDeformC.x;
    int mode = int(uDeformC.y + 0.5);
    float bendX = uDeformA.x;
    float bendY = uDeformA.y;
    float arch  = uDeformA.z;
    float taper = uDeformA.w;
    float headX = uDeformB.x;
    float headY = uDeformB.y;
    float squash = uDeformB.z;
    float wave  = uDeformB.w;

    float cx = uv.x - 0.5;
    float cy = uv.y - 0.5;

    if (mode == 1) {
        // Mode 1: Hair pendulum & silky wave (bangs, side locks, back hair, ahoge)
        float dist = (anchorY > 0.5)
            ? clamp((anchorY - uv.y) / max(0.05, anchorY), 0.0, 1.0)
            : clamp((uv.y - anchorY) / max(0.05, 1.0 - anchorY), 0.0, 1.0);
        float s = dist * dist * (1.45 - 0.45 * dist);
        float tip = dist * dist;
        p.x += s * bendX + tip * (cx * taper * 24.0 + sin(uv.y * 5.2 + wave) * arch) + dist * headX * 6.0;
        p.y += s * bendY - abs(bendX) * tip * 0.12 + dist * headY * 4.0;
    } else if (mode == 2) {
        // Mode 2: Live2D-class 2.5D spherical face contour warp
        float r2 = clamp(1.0 - (cx * cx * 2.4 + cy * cy * 2.4), 0.0, 1.0);
        float cheekMask = smoothstep(-0.15, 0.45, cy);
        float sideFactor = cx * headX;
        p.x += headX * (r2 * 10.0 + cheekMask * 6.0) - cx * abs(headX) * 8.0 + sign(cx) * max(0.0, sideFactor) * 5.0;
        p.y += headY * (r2 * 8.0 + (uv.y - 0.35) * 6.0) - cx * headX * 4.5 * cheekMask;
        p.x += cx * squash * 18.0;
        p.y -= cy * squash * 14.0;
    } else if (mode == 3) {
        // Mode 3: Unified eye-socket eyelid blink & smile (sclera + upper lash + lower lash LOCKED together!)
        // uDeformA.z passes exact local rect height in px so every socket layer moves identically!
        float rectH = max(1.0, uDeformA.z);
        float eyeOpen = uDeformC.z;
        float eyeSmile = uDeformC.w;
        float blinkClose = clamp(1.0 - eyeOpen, -0.12, 1.0);
        float archBell = 1.0 - clamp(cx * cx * 3.2, 0.0, 1.0);
        float closeY = 0.70;
        float upperClose = clamp(blinkClose * (0.88 + 0.12 * archBell), -0.14, 0.96);
        float lowerClose = clamp(blinkClose * 0.22 + eyeSmile * (0.28 + 0.20 * archBell), 0.0, 0.85);
        float newY = (uv.y <= closeY)
            ? mix(uv.y, closeY, upperClose)
            : mix(uv.y, closeY, lowerClose);
        p.y += (newY - uv.y) * rectH;
        p.x += cx * headX * taper * 12.0;
    } else if (mode == 4) {
        // Mode 4: Eyebrow & closed-mouth continuous curve/tilt
        float bell = 1.0 - clamp(cx * cx * 3.8, 0.0, 1.0);
        p.y += cx * bendY * 22.0 + bell * arch * 18.0;
        p.x += cx * taper * 12.0;
    } else if (mode == 5) {
        // Mode 5: Cloth flare (skirt, ribbon, blouse) & soft limb bend (arms, legs)
        float dist = clamp((uv.y - anchorY) / max(0.08, 1.0 - anchorY), 0.0, 1.0);
        float s = dist * dist;
        p.x += s * bendX + cx * dist * taper * 28.0 + cx * squash * 16.0;
        p.y += s * bendY - cy * squash * 12.0 + sin(uv.x * 6.283 + wave) * dist * arch;
    }

    gl_Position = qt_Matrix * p;
}
