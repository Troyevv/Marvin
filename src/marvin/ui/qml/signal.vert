#version 440
layout(location=0) in vec4 qt_Vertex;
layout(location=1) in vec2 qt_MultiTexCoord0;
layout(location=0) out float distancePx;
layout(location=1) out float pulse;
layout(location=2) out float along;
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
    float u = qt_MultiTexCoord0.x;
    along = u;
    float envelope = pow(max(0., sin(3.14159*u)), 1.5);
    float signal = organic > .5
        ? sin(u*36. - phase*4. + band)*.62 + sin(u*81. + phase*5. + band*.7)*.23 + sin(u*13. - phase*2.)*.25
        : round((sin(u*48. - phase*5. + band)*.7 + sin(u*96. + phase*6. + band)*.3)*7.) / 7.;
    float tiers = band*(5. + amplitude*.4) * (organic > .5 ? cos(u*8. - phase*.7) : 1.);
    bool middle = abs(band) < .1;
    float radius = middle ? 3.8 : 1.2;
    distancePx = (2.*qt_MultiTexCoord0.y - 1.) * radius;
    pulse = max(0., 1. - abs(u - fract(phase*.31))*12.) * envelope;
    vec2 position = vec2((.055 + u*.89)*extent.x,
        extent.y*(.5 + envelope*(signal*amplitude + tiers)/390.) + distancePx / dpr);
    gl_Position = qt_Matrix * vec4(position, qt_Vertex.z, qt_Vertex.w);
}
