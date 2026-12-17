#version 440
layout(location = 0) in vec2 vTexCoord;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 uUvRect;
    vec4 uDeformA;
    vec4 uDeformB;
    vec4 uDeformC;
    vec4 uTint;
};

layout(binding = 1) uniform sampler2D uAtlas;

void main() {
    vec4 c = texture(uAtlas, vTexCoord);
    // Optional gentle tint (preserving premultiplied alpha invariant)
    if (uTint.a > 0.001) {
        vec3 tinted = mix(c.rgb, uTint.rgb * c.a, uTint.a);
        c.rgb = tinted;
    }
    fragColor = c * qt_Opacity;
}
