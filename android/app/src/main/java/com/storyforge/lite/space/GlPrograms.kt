package com.storyforge.lite.space

import android.opengl.GLES30

/**
 * 一个 GL 上下文内的全部着色器程序、uniform 位置与共享四边形 VAO。
 *
 * 程序清单：
 * - envProgram      环境层 cubemap
 * - photoProgram    相纸卡片 / 放大面板（圆角、悬停暖金、扫光、双纹理淡入）
 * - overlayProgram  墙顶牌位 / 返回按钮 / 自动校准提示条 / 回正 Toast（悬停扫光、进度条、透明度）
 * - auraProgram     加法柔光光晕（串灯、壁灯、悬停光环）
 * - cursorProgram   注视光标（发光、进度环、触发脉冲）
 * - distortionProgram 桶形畸变 + 色差 + 暖调 + 舒适暗角 + 入眼淡入 + 抖动去色带
 * - particleProgram 世界锚定的漂浮光尘（实例化公告板）
 * - dimProgram      放大时的聚焦压暗幕布
 */
class GlResources {
    var envProgram = 0; private set
    var envWorldFromCamLoc = -1; private set
    var envTanLoc = -1; private set
    var envCubeLoc = -1; private set

    var photoProgram = 0; private set
    var photoViewProjLoc = -1; private set
    var photoModelLoc = -1; private set
    var photoTexLoc = -1; private set
    var photoTexAltLoc = -1; private set
    var photoTexMixLoc = -1; private set
    var photoHighlightLoc = -1; private set
    var photoTimeLoc = -1; private set
    var photoModeLoc = -1; private set
    var photoOpacityLoc = -1; private set

    var overlayProgram = 0; private set
    var overlayViewProjLoc = -1; private set
    var overlayModelLoc = -1; private set
    var overlayTexLoc = -1; private set
    var overlayHighlightLoc = -1; private set
    var overlayTimeLoc = -1; private set
    var overlayProgressLoc = -1; private set
    var overlayOpacityLoc = -1; private set

    var auraProgram = 0; private set
    var auraViewProjLoc = -1; private set
    var auraModelLoc = -1; private set
    var auraColorLoc = -1; private set
    var auraFalloffLoc = -1; private set

    var cursorProgram = 0; private set
    var cursorViewProjLoc = -1; private set
    var cursorModelLoc = -1; private set
    var cursorProgressLoc = -1; private set
    var cursorActiveLoc = -1; private set
    var cursorTimeLoc = -1; private set
    var cursorPulseLoc = -1; private set

    var distortionProgram = 0; private set
    var distEyeTexLoc = -1; private set
    var distAspectLoc = -1; private set
    var distShiftLoc = -1; private set
    var distTanHalfLoc = -1; private set
    var distSrcTanHalfLoc = -1; private set
    var distK1Loc = -1; private set
    var distK2Loc = -1; private set
    var distChromaLoc = -1; private set
    var distFadeLoc = -1; private set

    var particleProgram = 0; private set
    var particleViewProjLoc = -1; private set
    var particleTimeLoc = -1; private set
    var particleRightLoc = -1; private set
    var particleUpLoc = -1; private set
    var particleOpacityLoc = -1; private set

    var dimProgram = 0; private set
    var dimAlphaLoc = -1; private set

    var fadeProgram = 0; private set
    var fadeAlphaLoc = -1; private set

    val quad = QuadVao()

    fun init() {
        envProgram = GlUtil.createProgram(ENV_VS, ENV_FS)
        envWorldFromCamLoc = GLES30.glGetUniformLocation(envProgram, "uWorldFromCam")
        envTanLoc = GLES30.glGetUniformLocation(envProgram, "uTan")
        envCubeLoc = GLES30.glGetUniformLocation(envProgram, "uEnvCube")

        photoProgram = GlUtil.createProgram(QUAD_MODEL_VS, PHOTO_FS)
        photoViewProjLoc = GLES30.glGetUniformLocation(photoProgram, "uViewProj")
        photoModelLoc = GLES30.glGetUniformLocation(photoProgram, "uModel")
        photoTexLoc = GLES30.glGetUniformLocation(photoProgram, "uTex")
        photoTexAltLoc = GLES30.glGetUniformLocation(photoProgram, "uTexAlt")
        photoTexMixLoc = GLES30.glGetUniformLocation(photoProgram, "uTexMix")
        photoHighlightLoc = GLES30.glGetUniformLocation(photoProgram, "uHighlight")
        photoTimeLoc = GLES30.glGetUniformLocation(photoProgram, "uTime")
        photoModeLoc = GLES30.glGetUniformLocation(photoProgram, "uMode")
        photoOpacityLoc = GLES30.glGetUniformLocation(photoProgram, "uOpacity")

        overlayProgram = GlUtil.createProgram(QUAD_MODEL_VS, OVERLAY_FS)
        overlayViewProjLoc = GLES30.glGetUniformLocation(overlayProgram, "uViewProj")
        overlayModelLoc = GLES30.glGetUniformLocation(overlayProgram, "uModel")
        overlayTexLoc = GLES30.glGetUniformLocation(overlayProgram, "uTex")
        overlayHighlightLoc = GLES30.glGetUniformLocation(overlayProgram, "uHighlight")
        overlayTimeLoc = GLES30.glGetUniformLocation(overlayProgram, "uTime")
        overlayProgressLoc = GLES30.glGetUniformLocation(overlayProgram, "uProgress")
        overlayOpacityLoc = GLES30.glGetUniformLocation(overlayProgram, "uOpacity")

        auraProgram = GlUtil.createProgram(QUAD_MODEL_VS, AURA_FS)
        auraViewProjLoc = GLES30.glGetUniformLocation(auraProgram, "uViewProj")
        auraModelLoc = GLES30.glGetUniformLocation(auraProgram, "uModel")
        auraColorLoc = GLES30.glGetUniformLocation(auraProgram, "uColor")
        auraFalloffLoc = GLES30.glGetUniformLocation(auraProgram, "uFalloff")

        cursorProgram = GlUtil.createProgram(CURSOR_VS, CURSOR_FS)
        cursorViewProjLoc = GLES30.glGetUniformLocation(cursorProgram, "uViewProj")
        cursorModelLoc = GLES30.glGetUniformLocation(cursorProgram, "uModel")
        cursorProgressLoc = GLES30.glGetUniformLocation(cursorProgram, "uProgress")
        cursorActiveLoc = GLES30.glGetUniformLocation(cursorProgram, "uActive")
        cursorTimeLoc = GLES30.glGetUniformLocation(cursorProgram, "uTime")
        cursorPulseLoc = GLES30.glGetUniformLocation(cursorProgram, "uPulse")

        distortionProgram = GlUtil.createProgram(DISTORTION_VS, DISTORTION_FS)
        distEyeTexLoc = GLES30.glGetUniformLocation(distortionProgram, "uEyeTex")
        distAspectLoc = GLES30.glGetUniformLocation(distortionProgram, "uAspect")
        distShiftLoc = GLES30.glGetUniformLocation(distortionProgram, "uShift")
        distTanHalfLoc = GLES30.glGetUniformLocation(distortionProgram, "uTanHalfY")
        distSrcTanHalfLoc = GLES30.glGetUniformLocation(distortionProgram, "uSrcTanHalfY")
        distK1Loc = GLES30.glGetUniformLocation(distortionProgram, "uK1")
        distK2Loc = GLES30.glGetUniformLocation(distortionProgram, "uK2")
        distChromaLoc = GLES30.glGetUniformLocation(distortionProgram, "uChroma")
        distFadeLoc = GLES30.glGetUniformLocation(distortionProgram, "uFade")

        particleProgram = GlUtil.createProgram(PARTICLE_VS, PARTICLE_FS)
        particleViewProjLoc = GLES30.glGetUniformLocation(particleProgram, "uViewProj")
        particleTimeLoc = GLES30.glGetUniformLocation(particleProgram, "uTime")
        particleRightLoc = GLES30.glGetUniformLocation(particleProgram, "uRight")
        particleUpLoc = GLES30.glGetUniformLocation(particleProgram, "uUp")
        particleOpacityLoc = GLES30.glGetUniformLocation(particleProgram, "uOpacity")

        dimProgram = GlUtil.createProgram(ENV_VS, DIM_FS)
        dimAlphaLoc = GLES30.glGetUniformLocation(dimProgram, "uAlpha")

        fadeProgram = GlUtil.createProgram(ENV_VS, FADE_FS)
        fadeAlphaLoc = GLES30.glGetUniformLocation(fadeProgram, "uAlpha")

        quad.create()
        GlUtil.requireNoError("GlResources.init")
    }

    fun release() {
        val programs = intArrayOf(
            envProgram, photoProgram, overlayProgram, auraProgram,
            cursorProgram, distortionProgram, particleProgram, dimProgram, fadeProgram
        )
        for (p in programs) if (p != 0) GLES30.glDeleteProgram(p)
        envProgram = 0; photoProgram = 0; overlayProgram = 0; auraProgram = 0
        cursorProgram = 0; distortionProgram = 0; particleProgram = 0; dimProgram = 0; fadeProgram = 0
        quad.release()
    }

    companion object {
        private const val QUAD_MODEL_VS = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
layout(location = 1) in vec2 aUv;
uniform mat4 uViewProj;
uniform mat4 uModel;
out vec2 vUv;
void main() {
    vUv = aUv;
    gl_Position = uViewProj * uModel * vec4(aPos, 0.0, 1.0);
}
"""

        private const val PHOTO_FS = """#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uTex;
uniform sampler2D uTexAlt;
uniform float uTexMix;
uniform float uHighlight;
uniform float uTime;
uniform float uMode;
uniform float uOpacity;
out vec4 fragColor;

float sdRoundBox(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}
float hash21(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}
void main() {
    float zoom = clamp(uMode, 0.0, 1.0);
    vec2 p = vUv - 0.5;
    float radius = mix(0.055, 0.032, zoom);
    float cardD = sdRoundBox(p, vec2(0.5), radius);
    float aa = max(fwidth(cardD), 0.0008);
    float edgeAlpha = 1.0 - smoothstep(-aa, aa, cardD);
    if (edgeAlpha <= 0.002) discard;

    float inset = mix(0.052, 0.030, zoom);
    vec2 uv = (vUv - vec2(inset)) / (1.0 - 2.0 * inset);
    vec2 pc = vUv - 0.5;
    float photoHalf = 0.5 - inset;
    float photoD = sdRoundBox(pc, vec2(photoHalf), mix(0.042, 0.026, zoom));
    float pa = max(fwidth(photoD), 0.0012);
    float photoMask = 1.0 - smoothstep(-pa, pa, photoD);

    // 相纸底：暖米白 + 细颗粒 + 右下略深
    vec3 frame = vec3(0.965, 0.932, 0.878);
    float grain = hash21(floor(vUv * vec2(720.0, 480.0)));
    frame *= 0.972 + 0.056 * grain;
    frame *= mix(1.02, 0.93, smoothstep(-0.2, 0.9, vUv.x + vUv.y - 1.0));
    float bevel = smoothstep(0.0, 0.048, photoD);
    frame *= mix(0.70, 1.0, bevel);
    // 悬停：相纸外缘泛暖金
    float rim = smoothstep(-0.026, -0.004, cardD);
    vec3 gold = vec3(1.0, 0.80, 0.36) * (0.88 + 0.12 * sin(uTime * 4.2));
    frame = mix(frame, gold, rim * clamp(uHighlight, 0.0, 1.0) * 0.88);

    // 照片本体（Bitmap 顶行在 V=0，采样时翻转）
    vec2 st = clamp(uv, 0.0, 1.0);
    vec3 texA = texture(uTex, vec2(st.x, 1.0 - st.y)).rgb;
    vec3 texB = texture(uTexAlt, vec2(st.x, 1.0 - st.y)).rgb;
    vec3 img = mix(texA, texB, clamp(uTexMix, 0.0, 1.0));
    img = img * vec3(1.035, 1.005, 0.965) + vec3(0.018, 0.012, 0.004);
    float innerEdge = smoothstep(0.0, 0.022, -photoD);
    img *= mix(0.80, 1.0, innerEdge);
    // 悬停：提亮 + 缓慢扫光
    float hl = clamp(uHighlight, 0.0, 1.0);
    img *= 1.0 + 0.075 * hl;
    float sweepPos = fract(uTime * 0.11) * 2.6 - 0.8;
    float sweep = 1.0 - smoothstep(0.0, 0.16, abs((vUv.x + vUv.y * 0.45) - sweepPos));
    img += vec3(1.0, 0.88, 0.62) * sweep * 0.075 * hl * photoMask;

    vec3 col = mix(frame, img, photoMask);
    col *= 1.0 + 0.03 * hl * (1.0 - zoom);
    fragColor = vec4(col, edgeAlpha * clamp(uOpacity, 0.0, 1.0));
}
"""

        private const val OVERLAY_FS = """#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uTex;
uniform float uHighlight;
uniform float uTime;
uniform float uProgress;
uniform float uOpacity;
out vec4 fragColor;

float sdRound(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}
void main() {
    vec3 col = texture(uTex, vec2(vUv.x, 1.0 - vUv.y)).rgb;
    // 悬停：整体提亮 + 斜向扫光
    col *= 1.0 + 0.07 * clamp(uHighlight, 0.0, 1.0);
    float sweepPos = fract(uTime * 0.42) * 1.7 - 0.35;
    float band = 1.0 - smoothstep(0.0, 0.16, abs((vUv.x + (1.0 - vUv.y) * 0.22) - sweepPos));
    col += vec3(1.0, 0.88, 0.62) * band * 0.10 * clamp(uHighlight, 0.0, 1.0);
    // 底部进度条（仅 uProgress >= 0 时绘制，用于自动校准提示条）
    if (uProgress >= 0.0) {
        vec2 b = vec2((vUv.x - 0.5) / 0.37, (vUv.y - 0.098) / 0.026);
        float d = sdRound(b, vec2(1.0), 1.0);
        float barMask = 1.0 - smoothstep(-0.08, 0.08, d);
        col = mix(col, vec3(0.20, 0.145, 0.11), barMask);
        float px = (vUv.x - 0.13) / 0.74;
        float p = clamp(uProgress, 0.0, 1.0);
        float filled = 1.0 - smoothstep(p - 0.004, p + 0.004, px);
        vec3 amber = mix(vec3(1.0, 0.72, 0.30), vec3(1.0, 0.88, 0.55), 0.35 + 0.25 * sin(uTime * 3.0));
        col = mix(col, amber, barMask * filled);
    }
    fragColor = vec4(col, clamp(uOpacity, 0.0, 1.0));
}
"""

        private const val AURA_FS = """#version 300 es
precision highp float;
in vec2 vUv;
uniform vec4 uColor;
uniform float uFalloff;
out vec4 fragColor;
void main() {
    vec2 p = (vUv - 0.5) * 2.0;
    float r2 = dot(p, p);
    float a = exp(-r2 * max(uFalloff, 0.1));
    a *= 1.0 - smoothstep(0.85, 1.0, sqrt(r2));
    fragColor = vec4(uColor.rgb * (uColor.a * a), 1.0);
}
"""

        private const val CURSOR_VS = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
layout(location = 1) in vec2 aUv;
uniform mat4 uViewProj;
uniform mat4 uModel;
out vec2 vUv;
void main() {
    vUv = aUv * 2.0 - 1.0;
    gl_Position = uViewProj * uModel * vec4(aPos, 0.0, 1.0);
}
"""

        private const val CURSOR_FS = """#version 300 es
precision highp float;
in vec2 vUv;
uniform float uProgress;
uniform float uActive;
uniform float uTime;
uniform float uPulse;
out vec4 fragColor;
const float PI = 3.14159265;
void main() {
    vec2 p = vUv;
    float r = length(p);
    float aa = max(fwidth(r), 0.0012);
    float act = clamp(uActive, 0.0, 1.0);
    float breathe = 1.0 + 0.03 * sin(uTime * 3.4) * act;
    float dotR = mix(0.065, 0.085, act) * breathe;
    float ringR = 0.62 * breathe;
    float ringHalf = mix(0.046, 0.060, act);

    // 阴影层，保证在浅色照片上也可辨识
    float shadowDot = 1.0 - smoothstep(0.110, 0.110 + aa, r);
    float shadowOuter = 0.73 + ringHalf;
    float shadowRing = smoothstep(0.55 - aa, 0.55, r) * (1.0 - smoothstep(shadowOuter, shadowOuter + aa, r));
    float shadow = max(shadowDot, shadowRing);

    // 柔光
    float gd = (r - ringR) / (ringHalf * 3.2);
    float glowRing = exp(-gd * gd) * (0.18 + 0.14 * act);
    float glowDot = exp(-r * r * 11.0) * 0.32;

    float dotMask = 1.0 - smoothstep(dotR - aa, dotR + aa, r);
    float ringMask = smoothstep(ringR - ringHalf - aa, ringR - ringHalf, r) * (1.0 - smoothstep(ringR + ringHalf, ringR + ringHalf + aa, r));

    // 进度弧：从正上方顺时针
    float angle = atan(p.x, p.y);
    float norm = angle / (2.0 * PI);
    if (norm < 0.0) norm += 1.0;
    float prog = clamp(uProgress, 0.0, 1.0);
    float arcMask = 0.0;
    float trackMask = 0.0;
    if (prog > 0.001) {
        if (prog >= 0.999) {
            arcMask = ringMask;
        } else {
            float head = 1.0 - smoothstep(prog - 0.008, prog + 0.008, norm);
            arcMask = ringMask * head;
        }
        trackMask = ringMask * (1.0 - arcMask);
    }

    // 触发脉冲：扩散光环
    float pulseMask = 0.0;
    if (uPulse > 0.001) {
        float pt = 1.0 - clamp(uPulse, 0.0, 1.0);
        float pulseR = mix(0.18, 0.98, pt);
        float ph = mix(0.040, 0.014, pt);
        pulseMask = smoothstep(pulseR - ph - aa, pulseR - ph, r) * (1.0 - smoothstep(pulseR + ph, pulseR + ph + aa, r));
        pulseMask *= clamp(uPulse, 0.0, 1.0);
    }

    vec3 white = vec3(1.0);
    vec3 amber = vec3(1.0, 0.78, 0.34);
    vec3 accent = mix(white, amber, act);

    vec3 col = vec3(0.06, 0.04, 0.02);
    float alpha = shadow * (0.22 + 0.16 * act);

    float glowA = clamp(glowRing + glowDot, 0.0, 0.42) * (0.65 + 0.35 * act);
    col = mix(col, mix(white, amber, 0.45 + 0.4 * act), glowA);
    alpha = max(alpha, glowA * 0.80);

    float trackA = trackMask * 0.34;
    col = mix(col, white, trackA);
    alpha = max(alpha, trackA);

    col = mix(col, accent, arcMask);
    alpha = max(alpha, arcMask);

    col = mix(col, accent, dotMask);
    alpha = max(alpha, dotMask);

    col = mix(col, amber, pulseMask);
    alpha = max(alpha, pulseMask * 0.85);

    fragColor = vec4(col, clamp(alpha, 0.0, 1.0));
}
"""

        private const val ENV_VS = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
out vec2 vNdc;
void main() {
    vNdc = aPos;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

        private const val ENV_FS = """#version 300 es
precision highp float;
in vec2 vNdc;
uniform mat3 uWorldFromCam;
uniform vec2 uTan;
uniform samplerCube uEnvCube;
out vec4 fragColor;
void main() {
    vec3 dirCam = normalize(vec3(vNdc.x * uTan.x, vNdc.y * uTan.y, -1.0));
    vec3 dirWorld = uWorldFromCam * dirCam;
    fragColor = vec4(texture(uEnvCube, dirWorld).rgb, 1.0);
}
"""

        private const val DISTORTION_VS = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
out vec2 vNdc;
void main() {
    vNdc = aPos;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

        private const val DISTORTION_FS = """#version 300 es
precision highp float;
in vec2 vNdc;
uniform sampler2D uEyeTex;
uniform float uAspect;
uniform vec2 uShift;
uniform float uTanHalfY;
uniform float uSrcTanHalfY;
uniform float uK1;
uniform float uK2;
uniform float uChroma;
uniform float uFade;
out vec4 fragColor;
void main() {
    vec2 ndc = vNdc - uShift;
    vec2 p = vec2(ndc.x * uAspect, ndc.y);
    float rCorner = sqrt(uAspect * uAspect + 1.0);
    float r = length(p) / rCorner;
    float r2 = r * r;
    float base = 1.0 + uK1 * r2 + uK2 * r2 * r2;
    float chroma = uChroma * r2;
    vec2 denom = vec2(2.0 * uAspect * uSrcTanHalfY, 2.0 * uSrcTanHalfY);
    vec2 uvG = vec2(0.5) + (p * (base * uTanHalfY)) / denom;
    vec2 uvR = vec2(0.5) + (p * ((base + chroma) * uTanHalfY)) / denom;
    vec2 uvB = vec2(0.5) + (p * ((base - chroma) * uTanHalfY)) / denom;
    float rCh = texture(uEyeTex, clamp(uvR, 0.0, 1.0)).r;
    float gCh = texture(uEyeTex, clamp(uvG, 0.0, 1.0)).g;
    float bCh = texture(uEyeTex, clamp(uvB, 0.0, 1.0)).b;
    vec3 col = vec3(rCh, gCh, bCh);
    // 暖调与曝光微调
    col *= vec3(1.025, 1.0, 0.975) * 1.015;
    // 舒适暗角：边缘略压暗，引导视觉中心
    float vr = length(vNdc * vec2(0.82, 1.0)) / 1.22;
    col *= mix(1.0, 0.84, smoothstep(0.50, 1.05, vr));
    // 入眼淡入
    col *= clamp(uFade, 0.0, 1.0);
    // 抖动去色带（暗部渐变更平滑）
    float dither = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
    col += dither / 255.0;
    fragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
"""

        private const val PARTICLE_VS = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
layout(location = 2) in vec3 aBase;
layout(location = 3) in vec4 aParams;
uniform mat4 uViewProj;
uniform float uTime;
uniform vec3 uRight;
uniform vec3 uUp;
out vec2 vUv;
out float vTwinkle;
void main() {
    float seed = aParams.x;
    float size = aParams.y;
    float speed = aParams.z;
    float t = uTime * speed;
    vec3 p = aBase;
    p.x += sin(t * 0.63 + seed * 41.0) * 0.20 + sin(t * 0.21 + seed * 13.0) * 0.10;
    p.y += sin(t * 0.47 + seed * 57.0) * 0.16 + sin(t * 0.17 + seed * 7.0) * 0.06;
    p.z += cos(t * 0.55 + seed * 31.0) * 0.18;
    vec3 world = p + uRight * (aPos.x * size) + uUp * (aPos.y * size);
    gl_Position = uViewProj * vec4(world, 1.0);
    vUv = aPos;
    vTwinkle = (0.45 + 0.55 * (0.5 + 0.5 * sin(uTime * (0.7 + fract(seed * 7.7) * 0.9) + seed * 83.0))) * aParams.w;
}
"""

        private const val PARTICLE_FS = """#version 300 es
precision highp float;
in vec2 vUv;
in float vTwinkle;
uniform float uOpacity;
out vec4 fragColor;
void main() {
    float r2 = dot(vUv, vUv);
    if (r2 > 1.0) discard;
    float a = exp(-r2 * 4.2) * (1.0 - smoothstep(0.72, 1.0, r2));
    vec3 col = mix(vec3(1.0, 0.74, 0.42), vec3(1.0, 0.90, 0.72), 0.45 + 0.4 * vTwinkle);
    fragColor = vec4(col * (a * vTwinkle * clamp(uOpacity, 0.0, 1.0)), 1.0);
}
"""

        private const val DIM_FS = """#version 300 es
precision highp float;
in vec2 vNdc;
uniform float uAlpha;
out vec4 fragColor;
void main() {
    float r = length(vNdc * vec2(0.88, 1.0));
    float a = mix(0.58, 1.0, 1.0 - smoothstep(0.25, 1.05, r));
    fragColor = vec4(0.05, 0.033, 0.022, clamp(a * uAlpha, 0.0, 1.0));
}
"""

        private const val FADE_FS = """#version 300 es
precision highp float;
uniform float uAlpha;
out vec4 fragColor;
void main() {
    fragColor = vec4(0.02, 0.014, 0.01, clamp(uAlpha, 0.0, 1.0));
}
"""
    }
}
