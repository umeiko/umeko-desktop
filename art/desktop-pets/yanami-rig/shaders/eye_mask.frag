#version 440
layout(location = 0) in vec2 vSocketUv;
layout(location = 1) in vec2 vPartLocal;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 uMaskRect;
    vec4 uPartRect;
    vec4 uPartMap;
    vec4 uGaze;
    vec4 uEyeAnim;
};

layout(binding = 1) uniform sampler2D uAtlas;

void main() {
    if (vPartLocal.x < 0.0 || vPartLocal.x > 1.0 || vPartLocal.y < 0.0 || vPartLocal.y > 1.0) {
        fragColor = vec4(0.0);
        return;
    }

    // Exact analytic INVERSE of warp.vert Mode 3 eyelid curve!
    // Clips the crisp un-squashed round iris cleanly behind the descending upper lash & rising lower lid!
    float cx = vSocketUv.x - 0.5;
    float eyeOpen = uEyeAnim.x;
    float eyeSmile = uEyeAnim.y;
    float blinkClose = clamp(1.0 - eyeOpen, -0.12, 1.0);
    float archBell = 1.0 - clamp(cx * cx * 3.2, 0.0, 1.0);
    float closeY = 0.70;
    float upperClose = clamp(blinkClose * (0.88 + 0.12 * archBell), -0.14, 0.96);
    float lowerClose = clamp(blinkClose * 0.22 + eyeSmile * (0.28 + 0.20 * archBell), 0.0, 0.85);

    float topY = closeY * upperClose;
    float botY = 1.0 - (1.0 - closeY) * lowerClose;
    if (vSocketUv.y < topY || vSocketUv.y > botY) {
        fragColor = vec4(0.0);
        return;
    }

    // Map live clipped socket Y back to un-blinked sclera texture coordinate
    float origY = (vSocketUv.y <= closeY)
        ? (closeY - (closeY - vSocketUv.y) / max(0.02, 1.0 - upperClose))
        : (closeY + (vSocketUv.y - closeY) / max(0.02, 1.0 - lowerClose));
    if (origY < 0.0 || origY > 1.0) {
        fragColor = vec4(0.0);
        return;
    }

    vec2 maskUv = uMaskRect.xy + vec2(vSocketUv.x, origY) * uMaskRect.zw;
    float maskA = texture(uAtlas, maskUv).a;
    if (maskA < 0.01) {
        fragColor = vec4(0.0);
        return;
    }

    vec2 partUv = uPartRect.xy + vPartLocal * uPartRect.zw;
    vec4 c = texture(uAtlas, partUv);

    // Soft upper-eyelid cast shadow that glides smoothly downward right beneath the descending upper lash!
    float distFromLid = (vSocketUv.y - topY) / max(0.08, botY - topY);
    float sh = uGaze.w * (1.0 - smoothstep(0.02, 0.34, distFromLid));
    c.rgb *= vec3(1.0 - 0.20 * sh, 1.0 - 0.18 * sh, 1.0 - 0.06 * sh);

    fragColor = c * maskA * qt_Opacity;
}
