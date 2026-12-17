#version 440
layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;
layout(location = 0) out vec2 vSocketUv;
layout(location = 1) out vec2 vPartLocal;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 uMaskRect;   // sclera rect in atlas (u0, v0, du, dv)
    vec4 uPartRect;   // iris/highlight/star/tear rect in atlas (u0, v0, du, dv)
    vec4 uPartMap;    // (offsetX, offsetY, scaleX, scaleY) mapping socket [0..1] -> part [0..1]
    vec4 uGaze;       // (shiftX, shiftY, pupilScale, shadowStrength)
    vec4 uEyeAnim;    // (eyeOpen, eyeSmile, headX, taper)
};

void main() {
    vec2 uv = qt_MultiTexCoord0;
    vSocketUv = uv;

    // Keep the iris/highlight 100% ROUND and UN-SQUASHED during blinking!
    // Only horizontal perspective taper & smooth gaze/pupil scale apply here.
    vec2 centered = (uv - vec2(0.5)) / max(0.5, uGaze.z) + vec2(0.5);
    vec2 shifted = centered - uGaze.xy;
    vPartLocal = (shifted - uPartMap.xy) * uPartMap.zw;

    vec4 p = qt_Vertex;
    float cx = uv.x - 0.5;
    p.x += cx * uEyeAnim.z * uEyeAnim.w * 12.0;

    gl_Position = qt_Matrix * p;
}
