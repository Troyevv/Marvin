#version 440
layout(location=0) in vec2 qt_TexCoord0;
layout(location=0) out vec4 fragColor;
layout(std140,binding=0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float phase;
    float amplitude;
    float organic;
    float pixelHeight;
    vec4 ink;
};
void main() {
    float u=(qt_TexCoord0.x-.055)/.89;
    if(u<0. || u>1.) {fragColor=vec4(0);return;}
    float envelope=pow(max(0.,sin(3.14159*u)),1.5);
    float y=(qt_TexCoord0.y-.5)*390.;
    float aa=max(0.5,390./max(1.,pixelHeight));
    if(abs(y)>envelope*(amplitude*1.6+6.)+48.) {fragColor=vec4(0);return;}
    float light=0.;
    for(int i=-3;i<=3;i++) {
        float k=float(i)/3.;
        float signal=organic>.5 ? sin(u*36.-phase*4.+k)*.62+sin(u*81.+phase*5.+k*.7)*.23+sin(u*13.-phase*2.)*.25
            : round((sin(u*48.-phase*5.+k)*.7+sin(u*96.+phase*6.+k)*.3)*7.)/7.;
        float d=abs(y-envelope*(signal*amplitude+k*(5.+amplitude*.4)*(organic>.5?cos(u*8.-phase*.7):1.)));
        light+=(1.-smoothstep(0.,aa+1.,d))*(i==0?.82:.13);
        if(i==0)light+=.18*exp(-d*.22);
    }
    float pulse=exp(-abs(u-fract(phase*.31))*38.);
    light+=pulse*.32*exp(-abs(y)*.08)*envelope;
    float alpha=clamp(light,0.,1.)*qt_Opacity;
    fragColor=vec4(ink.rgb*alpha,alpha);
}
