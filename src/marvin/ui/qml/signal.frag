#version 440
layout(location=0) in float distancePx;
layout(location=1) in float pulse;
layout(location=2) in float along;
layout(location=0) out vec4 fragColor;
layout(std140, binding=0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float phase;
    float amplitude;
    float organic;
    float band;
    vec2 extent;
    float dpr;
    vec4 ink;
};

void main() {
    bool middle = abs(band) < .1;
    float distance = abs(distancePx);
    float core = 1. - smoothstep(.2, middle ? 1.4 : 1.1, distance);
    float halo = middle ? .14 * (1. - smoothstep(0., 3.8, distance)) : 0.;
    float tail = smoothstep(0., .13, along) * smoothstep(0., .13, 1.-along);
    float samplePhase = fract(along * extent.x / (organic > .5 ? 4.8 : 7.) - phase * .7);
    float grain = abs(band) > .7 ? 1. - smoothstep(.18,.6,samplePhase) : 1.;
    float alpha = min(1., core*(middle ? .92 : .40)*grain + halo + core*pulse*.30) * tail * qt_Opacity;
    fragColor = vec4(ink.rgb * alpha, alpha);
}
