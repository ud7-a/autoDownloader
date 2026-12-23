// Anime Chroma Dehalo -- Auto Episodes Downloader
//
// Removes the red/cyan (or yellow/blue) edges beside line art. They are not halos:
// in some shows the red and blue pictures sit a fraction of a pixel away from the
// green one (Frieren S2: red about 1 px, blue 0.7 px, each in its own direction; Black
// Clover: another shift in every shot). This measures both shifts on every frame and
// moves red and blue back onto green, which also sharpens the lines a little, since
// brightness is made of all three. A frame without a shift passes through untouched.
//
// Goes FIRST in the chain, on the source frame. Needs vo=gpu-next (compute shaders
// and a storage buffer).
//   small copy, local colour   the frame at 540 lines, and its colour without the lines
//   measure, decide (twice)    least-squares shift in 32x32 cells, then one shift for
//                              the frame; kept between frames, renewed at a cut
//   moved red and blue, apply
// The shift is used when it is clearly larger than its own error, lowers the colour
// error, and most of the picture agrees with it.
//
// Clean frames given a known shift: colour error beside lines -65 to -79% (version 3,
// which only muted the colours: -3 to -18%), brightness error -32 to -54%.
// 5,300 keyframes of two clean shows: active in under 2%, the strongest of them scenes
// drawn with split colours. RTX 3050: 1.0 ms on 1080p, 2.7-2.9 ms on 2160p.
// Written for this project (with GPT-6.3), released under the project's licence.

//!PARAM dh_strength
//!DESC Amount of the measured shift to undo
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 1.0
1.0

//!PARAM dh_debug
//!DESC 0 normal, 1 measured shift as flat colours
//!TYPE int
//!MINIMUM 0
//!MAXIMUM 1
0

//!BUFFER DH_STATE
//!VAR vec4 st_shift
//!VAR vec4 st_info
//!VAR vec4 st_flag
//!VAR vec4 st_last
//!VAR vec4 st_frame
//!STORAGE

//!HOOK MAIN
//!BIND HOOKED
//!SAVE DH_SMALL
//!WIDTH HOOKED.w HOOKED.h / 540 *
//!HEIGHT 540
//!COMPONENTS 4
//!DESC Chroma De-halo: small copy
vec4 box(vec2 o) {
    return 0.25 * (HOOKED_tex(HOOKED_pos + vec2(-o.x, -o.y)) + HOOKED_tex(HOOKED_pos + vec2(o.x, -o.y)) +
                   HOOKED_tex(HOOKED_pos + vec2(-o.x,  o.y)) + HOOKED_tex(HOOKED_pos + vec2(o.x,  o.y)));
}
vec4 hook() {
    float o = HOOKED_size.y / 540.0 * 0.25, k = max(HOOKED_size.y / 1080.0, 1.0);
    vec4 c = box(o * HOOKED_pt);
    // Colour is stored at half size, so it is softer than brightness: soften brightness alike,
    // or the shift reads too small.
    vec4 y = box(sqrt(o * o + 0.3333 * k * k) * HOOKED_pt) - c;
    return c + dot(y.rgb, vec3(0.2126, 0.7152, 0.0722));
}
//!HOOK MAIN
//!BIND DH_SMALL
//!SAVE DH_MEAN
//!WIDTH DH_SMALL.w 8 /
//!HEIGHT DH_SMALL.h 8 /
//!COMPONENTS 4
//!DESC Chroma De-halo: local colour
vec4 hook() {
    vec3 s = vec3(0.0);
    for (int j = -3; j <= 3; j += 2)
        for (int i = -3; i <= 3; i += 2)
            s += DH_SMALL_tex(DH_SMALL_pos + vec2(i, j) * DH_SMALL_pt).rgb;
    s /= 16.0;
    return vec4(s.r - s.g, s.b - s.g, 0.0, 1.0);
}

//!HOOK MAIN
//!BIND DH_SMALL
//!BIND DH_MEAN
//!BIND DH_STATE
//!SAVE DH_CELLS
//!WIDTH DH_SMALL.w 32 / 3 *
//!HEIGHT 17
//!COMPONENTS 4
//!COMPUTE 3 1 16 16
//!DESC Chroma De-halo: measure
shared vec4 acc[256][3];
void hook() {
    ivec2 cell = ivec2(gl_WorkGroupID.xy) * 32, size = ivec2(DH_SMALL_size);
    vec4 a = st_flag.w == 4.0 ? st_shift * 0.5 : vec4(0.0);           // px of the small copy
    vec4 s0 = vec4(0.0), s1 = vec4(0.0), s2 = vec4(0.0);
    for (int k = 0; k < 4; k++) {
        ivec2 q = cell + ivec2(gl_LocalInvocationID.xy) * 2 + ivec2(k & 1, k >> 1);
        if (any(lessThan(q, ivec2(4))) || any(greaterThanEqual(q, size - 4))) continue;
        vec2 p = (vec2(q) + 0.5) * DH_SMALL_pt;
        vec3 c = texelFetch(DH_SMALL_raw, q, 0).rgb;
        vec2 g = 0.5 * vec2(texelFetch(DH_SMALL_raw, q + ivec2(1, 0), 0).g - texelFetch(DH_SMALL_raw, q - ivec2(1, 0), 0).g,
                            texelFetch(DH_SMALL_raw, q + ivec2(0, 1), 0).g - texelFetch(DH_SMALL_raw, q - ivec2(0, 1), 0).g);
        s2.zw += vec2(dot(g, g), dot(g, g) * c.r);                    // tells frames apart
        float w = smoothstep(0.03, 0.05, length(g));
        if (w <= 0.0) continue;
        vec2 m = DH_MEAN_tex(p).xy;
        vec2 e0 = vec2(c.r, c.b) - c.g - m;
        vec2 e = vec2(DH_SMALL_tex(p + a.xy * DH_SMALL_pt).r, DH_SMALL_tex(p + a.zw * DH_SMALL_pt).b) - c.g - m;
        // A large colour difference is real colour, not a shift.
        float n = min(dot(e0, e0), dot(e, e)) / 0.01;
        w /= 1.0 + n * n;
        s0 += w * vec4(g.x * g.x, g.x * g.y, g.y * g.y, 1.0);
        s1 += w * vec4(g * e.x, g * e.y);
        s2.xy += w * vec2(dot(e0, e0), dot(e, e));
    }
    uint id = gl_LocalInvocationIndex;
    acc[id][0] = s0; acc[id][1] = s1; acc[id][2] = s2;
    barrier();
    if (id == 0u) {
        for (int i = 1; i < 256; i++) { s0 += acc[i][0]; s1 += acc[i][1]; s2 += acc[i][2]; }
        ivec2 o = ivec2(gl_WorkGroupID.xy) * ivec2(3, 1);
        imageStore(out_image, o, s0);
        imageStore(out_image, o + ivec2(1, 0), s1);
        imageStore(out_image, o + ivec2(2, 0), s2);
    }
}

//!HOOK MAIN
//!BIND DH_CELLS
//!BIND DH_STATE
//!SAVE DH_REG
//!WIDTH 2
//!HEIGHT 1
//!COMPONENTS 4
//!COMPUTE 2 1 1 1
//!DESC Chroma De-halo: decide
vec2 solve(vec3 m, vec2 q) { return vec2(m.z * q.x - m.y * q.y, m.x * q.y - m.y * q.x) / max(m.x * m.z - m.y * m.y, 1e-12); }
void hook() {
    bool known = st_flag.w == 4.0;
    vec4 a = known ? st_shift : vec4(0.0);
    vec3 info = known ? st_info.xyz : vec3(0.0);
    float strength = known ? st_flag.x : 0.0;
    if (!known) st_flag.z = 2.0;
    ivec2 n = ivec2(DH_CELLS_size) / ivec2(3, 1);
    vec4 S0 = vec4(0.0), S1 = vec4(0.0); vec4 E = vec4(0.0); float up = 0.0, dn = 0.0;
    for (int j = 0; j < n.y; j++) for (int i = 0; i < n.x; i++) {
        S0 += texelFetch(DH_CELLS_raw, ivec2(3 * i, j), 0);
        S1 += texelFetch(DH_CELLS_raw, ivec2(3 * i + 1, j), 0);
        vec4 e = texelFetch(DH_CELLS_raw, ivec2(3 * i + 2, j), 0);
        E += e; up += max(e.x - e.y, 0.0); dn += max(e.y - e.x, 0.0);
    }
    vec3 M = S0.xyz + vec3(1.0, 0.0, 1.0) * 1e-3 * (S0.x + S0.z);
    // e = -(shift left) . grad, in small-copy px; twice that at 1080p
    vec4 d = -2.0 * vec4(solve(M, S1.xy), solve(M, S1.zw));
    vec3 spread = vec3(0.0); vec3 spreadB = vec3(0.0);                // how much the cells disagree
    for (int j = 0; j < n.y; j++) for (int i = 0; i < n.x; i++) {
        vec3 m = texelFetch(DH_CELLS_raw, ivec2(3 * i, j), 0).xyz;
        vec4 q = texelFetch(DH_CELLS_raw, ivec2(3 * i + 1, j), 0);
        vec2 u = q.xy + 0.5 * vec2(m.x * d.x + m.y * d.y, m.y * d.x + m.z * d.y);
        vec2 v = q.zw + 0.5 * vec2(m.x * d.z + m.y * d.w, m.y * d.z + m.z * d.w);
        spread += vec3(u.x * u.x, u.x * u.y, u.y * u.y); spreadB += vec3(v.x * v.x, v.x * v.y, v.y * v.y);
    }
    vec2 c0 = solve(M, vec2(1.0, 0.0)), c1 = solve(M, vec2(0.0, 1.0));
    #define VAR(s, c) (s.x * c.x * c.x + 2.0 * s.y * c.x * c.y + s.z * c.y * c.y)
    float seR = 2.0 * sqrt(VAR(spread, c0) + VAR(spread, c1)), seB = 2.0 * sqrt(VAR(spreadB, c0) + VAR(spreadB, c1));
    float mid = 0.5 * (M.x + M.z), rad = sqrt(max(0.25 * (M.x - M.z) * (M.x - M.z) + M.y * M.y, 0.0));
    bool valid = S0.w > 400.0 && (mid - rad) > 0.08 * (mid + rad) && max(seR, seB) < 0.15;
    // A redraw of the same frame is no new evidence: each frame counts once and is refined once.
    float pass = known && all(equal(st_frame.xy, E.zw)) ? st_frame.z + 1.0 : 0.0;
    float weak = !known || valid ? 0.0 : st_frame.w + (pass == 0.0 ? 1.0 : 0.0);
    st_frame = vec4(E.zw, min(pass, 2.0), weak);
    if (weak > 72.0 && pass == 0.0) strength = strength < 0.02 ? 0.0 : strength * 0.9;   // nothing to measure for 3 s
    if (valid && pass < 2.0) {
        float jr = length(d.xy), jb = length(d.zw);
        bool fresh = st_flag.z == 2.0;                                // first check of a new shift
        bool jump = length(d.xy) > max(0.2, 4.0 * seR) || length(d.zw) > max(0.2, 4.0 * seB);
        // Snap to another shift only when the picture changed too; inside a shot, ease into it.
        bool cut = jump && pass == 0.0 && (!known || distance(st_last, S0) > 0.25 * length(st_last));
        st_last = S0;
        if (pass == 0.0) info = (cut ? 0.0 : jump ? 0.8 : 0.94) * info + M;
        a += -2.0 * vec4(solve(info, S1.xy), solve(info, S1.zw));
        float len = max(length(a.xy), length(a.zw));
        // E compares this frame with and without the shift known before it.
        float gain = 1.0 - E.y / max(E.x, 1e-9), agree = up / max(up + dn, 1e-9);
        float want = smoothstep(0.15, 0.30, len) * smoothstep(0.04, 0.12, gain) * smoothstep(0.65, 0.85, agree) * step(len, 2.0);
        want *= smoothstep(3.0, 5.0, max(length(a.xy) / max(seR, 1e-6), length(a.zw) / max(seB, 1e-6)));
        strength = cut ? 0.0 : fresh ? want : pass == 0.0 ? strength : mix(strength, want, 0.25);
        if (strength < 0.02) strength = 0.0; else if (strength > 0.98) strength = 1.0;
        if (len > 2.0) { a = vec4(0.0); info = vec3(0.0); strength = 0.0; }
        st_info.w = gain; st_flag.y = agree; st_flag.z = cut ? 2.0 : 1.0;
    }
    if (any(isnan(a)) || any(isinf(a))) { a = vec4(0.0); info = vec3(0.0); strength = 0.0; }
    st_shift = a; st_info.xyz = info; st_flag.x = strength; st_flag.w = 4.0;
    imageStore(out_image, ivec2(0, 0), a);
    imageStore(out_image, ivec2(1, 0), vec4(strength, st_info.w, st_flag.y, st_flag.z));
}


//!HOOK MAIN
//!BIND DH_SMALL
//!BIND DH_MEAN
//!BIND DH_STATE
//!SAVE DH_CELLS
//!WIDTH DH_SMALL.w 32 / 3 *
//!HEIGHT 17
//!COMPONENTS 4
//!COMPUTE 3 1 16 16
//!DESC Chroma De-halo: measure
shared vec4 acc[256][3];
void hook() {
    ivec2 cell = ivec2(gl_WorkGroupID.xy) * 32, size = ivec2(DH_SMALL_size);
    vec4 a = st_flag.w == 4.0 ? st_shift * 0.5 : vec4(0.0);           // px of the small copy
    vec4 s0 = vec4(0.0), s1 = vec4(0.0), s2 = vec4(0.0);
    for (int k = 0; k < 4; k++) {
        ivec2 q = cell + ivec2(gl_LocalInvocationID.xy) * 2 + ivec2(k & 1, k >> 1);
        if (any(lessThan(q, ivec2(4))) || any(greaterThanEqual(q, size - 4))) continue;
        vec2 p = (vec2(q) + 0.5) * DH_SMALL_pt;
        vec3 c = texelFetch(DH_SMALL_raw, q, 0).rgb;
        vec2 g = 0.5 * vec2(texelFetch(DH_SMALL_raw, q + ivec2(1, 0), 0).g - texelFetch(DH_SMALL_raw, q - ivec2(1, 0), 0).g,
                            texelFetch(DH_SMALL_raw, q + ivec2(0, 1), 0).g - texelFetch(DH_SMALL_raw, q - ivec2(0, 1), 0).g);
        s2.zw += vec2(dot(g, g), dot(g, g) * c.r);                    // tells frames apart
        float w = smoothstep(0.03, 0.05, length(g));
        if (w <= 0.0) continue;
        vec2 m = DH_MEAN_tex(p).xy;
        vec2 e0 = vec2(c.r, c.b) - c.g - m;
        vec2 e = vec2(DH_SMALL_tex(p + a.xy * DH_SMALL_pt).r, DH_SMALL_tex(p + a.zw * DH_SMALL_pt).b) - c.g - m;
        // A large colour difference is real colour, not a shift.
        float n = min(dot(e0, e0), dot(e, e)) / 0.01;
        w /= 1.0 + n * n;
        s0 += w * vec4(g.x * g.x, g.x * g.y, g.y * g.y, 1.0);
        s1 += w * vec4(g * e.x, g * e.y);
        s2.xy += w * vec2(dot(e0, e0), dot(e, e));
    }
    uint id = gl_LocalInvocationIndex;
    acc[id][0] = s0; acc[id][1] = s1; acc[id][2] = s2;
    barrier();
    if (id == 0u) {
        for (int i = 1; i < 256; i++) { s0 += acc[i][0]; s1 += acc[i][1]; s2 += acc[i][2]; }
        ivec2 o = ivec2(gl_WorkGroupID.xy) * ivec2(3, 1);
        imageStore(out_image, o, s0);
        imageStore(out_image, o + ivec2(1, 0), s1);
        imageStore(out_image, o + ivec2(2, 0), s2);
    }
}

//!HOOK MAIN
//!BIND DH_CELLS
//!BIND DH_STATE
//!SAVE DH_REG
//!WIDTH 2
//!HEIGHT 1
//!COMPONENTS 4
//!COMPUTE 2 1 1 1
//!DESC Chroma De-halo: decide
vec2 solve(vec3 m, vec2 q) { return vec2(m.z * q.x - m.y * q.y, m.x * q.y - m.y * q.x) / max(m.x * m.z - m.y * m.y, 1e-12); }
void hook() {
    bool known = st_flag.w == 4.0;
    vec4 a = known ? st_shift : vec4(0.0);
    vec3 info = known ? st_info.xyz : vec3(0.0);
    float strength = known ? st_flag.x : 0.0;
    if (!known) st_flag.z = 2.0;
    ivec2 n = ivec2(DH_CELLS_size) / ivec2(3, 1);
    vec4 S0 = vec4(0.0), S1 = vec4(0.0); vec4 E = vec4(0.0); float up = 0.0, dn = 0.0;
    for (int j = 0; j < n.y; j++) for (int i = 0; i < n.x; i++) {
        S0 += texelFetch(DH_CELLS_raw, ivec2(3 * i, j), 0);
        S1 += texelFetch(DH_CELLS_raw, ivec2(3 * i + 1, j), 0);
        vec4 e = texelFetch(DH_CELLS_raw, ivec2(3 * i + 2, j), 0);
        E += e; up += max(e.x - e.y, 0.0); dn += max(e.y - e.x, 0.0);
    }
    vec3 M = S0.xyz + vec3(1.0, 0.0, 1.0) * 1e-3 * (S0.x + S0.z);
    // e = -(shift left) . grad, in small-copy px; twice that at 1080p
    vec4 d = -2.0 * vec4(solve(M, S1.xy), solve(M, S1.zw));
    vec3 spread = vec3(0.0); vec3 spreadB = vec3(0.0);                // how much the cells disagree
    for (int j = 0; j < n.y; j++) for (int i = 0; i < n.x; i++) {
        vec3 m = texelFetch(DH_CELLS_raw, ivec2(3 * i, j), 0).xyz;
        vec4 q = texelFetch(DH_CELLS_raw, ivec2(3 * i + 1, j), 0);
        vec2 u = q.xy + 0.5 * vec2(m.x * d.x + m.y * d.y, m.y * d.x + m.z * d.y);
        vec2 v = q.zw + 0.5 * vec2(m.x * d.z + m.y * d.w, m.y * d.z + m.z * d.w);
        spread += vec3(u.x * u.x, u.x * u.y, u.y * u.y); spreadB += vec3(v.x * v.x, v.x * v.y, v.y * v.y);
    }
    vec2 c0 = solve(M, vec2(1.0, 0.0)), c1 = solve(M, vec2(0.0, 1.0));
    #define VAR(s, c) (s.x * c.x * c.x + 2.0 * s.y * c.x * c.y + s.z * c.y * c.y)
    float seR = 2.0 * sqrt(VAR(spread, c0) + VAR(spread, c1)), seB = 2.0 * sqrt(VAR(spreadB, c0) + VAR(spreadB, c1));
    float mid = 0.5 * (M.x + M.z), rad = sqrt(max(0.25 * (M.x - M.z) * (M.x - M.z) + M.y * M.y, 0.0));
    bool valid = S0.w > 400.0 && (mid - rad) > 0.08 * (mid + rad) && max(seR, seB) < 0.15;
    // A redraw of the same frame is no new evidence: each frame counts once and is refined once.
    float pass = known && all(equal(st_frame.xy, E.zw)) ? st_frame.z + 1.0 : 0.0;
    float weak = !known || valid ? 0.0 : st_frame.w + (pass == 0.0 ? 1.0 : 0.0);
    st_frame = vec4(E.zw, min(pass, 2.0), weak);
    if (weak > 72.0 && pass == 0.0) strength = strength < 0.02 ? 0.0 : strength * 0.9;   // nothing to measure for 3 s
    if (valid && pass < 2.0) {
        float jr = length(d.xy), jb = length(d.zw);
        bool fresh = st_flag.z == 2.0;                                // first check of a new shift
        bool jump = length(d.xy) > max(0.2, 4.0 * seR) || length(d.zw) > max(0.2, 4.0 * seB);
        // Snap to another shift only when the picture changed too; inside a shot, ease into it.
        bool cut = jump && pass == 0.0 && (!known || distance(st_last, S0) > 0.25 * length(st_last));
        st_last = S0;
        if (pass == 0.0) info = (cut ? 0.0 : jump ? 0.8 : 0.94) * info + M;
        a += -2.0 * vec4(solve(info, S1.xy), solve(info, S1.zw));
        float len = max(length(a.xy), length(a.zw));
        // E compares this frame with and without the shift known before it.
        float gain = 1.0 - E.y / max(E.x, 1e-9), agree = up / max(up + dn, 1e-9);
        float want = smoothstep(0.15, 0.30, len) * smoothstep(0.04, 0.12, gain) * smoothstep(0.65, 0.85, agree) * step(len, 2.0);
        want *= smoothstep(3.0, 5.0, max(length(a.xy) / max(seR, 1e-6), length(a.zw) / max(seB, 1e-6)));
        strength = cut ? 0.0 : fresh ? want : pass == 0.0 ? strength : mix(strength, want, 0.25);
        if (strength < 0.02) strength = 0.0; else if (strength > 0.98) strength = 1.0;
        if (len > 2.0) { a = vec4(0.0); info = vec3(0.0); strength = 0.0; }
        st_info.w = gain; st_flag.y = agree; st_flag.z = cut ? 2.0 : 1.0;
    }
    if (any(isnan(a)) || any(isinf(a))) { a = vec4(0.0); info = vec3(0.0); strength = 0.0; }
    st_shift = a; st_info.xyz = info; st_flag.x = strength; st_flag.w = 4.0;
    imageStore(out_image, ivec2(0, 0), a);
    imageStore(out_image, ivec2(1, 0), vec4(strength, st_info.w, st_flag.y, st_flag.z));
}

//!HOOK MAIN
//!BIND HOOKED
//!BIND DH_REG
//!SAVE DH_DELTA
//!COMPONENTS 2
//!DESC Chroma De-halo: moved red and blue
// Catmull-Rom without the four corners: five bilinear fetches.
vec2 cr(vec2 off) {
    vec2 p = HOOKED_pos * HOOKED_size + off - 0.5;
    vec2 f = fract(p), c = floor(p) + 0.5;
    vec2 w0 = f * (-0.5 + f * (1.0 - 0.5 * f)), w1 = 1.0 + f * f * (-2.5 + 1.5 * f);
    vec2 w2 = f * (0.5 + f * (2.0 - 1.5 * f)), w3 = f * f * (-0.5 + 0.5 * f);
    vec2 w12 = w1 + w2, t = (c + w2 / w12) * HOOKED_pt, a = (c - 1.0) * HOOKED_pt, b = (c + 2.0) * HOOKED_pt;
    vec4 s = vec4(HOOKED_tex(t).rb, 1.0, 0.0) * w12.x * w12.y;
    s += vec4(HOOKED_tex(vec2(a.x, t.y)).rb, 1.0, 0.0) * w0.x * w12.y;
    s += vec4(HOOKED_tex(vec2(b.x, t.y)).rb, 1.0, 0.0) * w3.x * w12.y;
    s += vec4(HOOKED_tex(vec2(t.x, a.y)).rb, 1.0, 0.0) * w12.x * w0.y;
    s += vec4(HOOKED_tex(vec2(t.x, b.y)).rb, 1.0, 0.0) * w12.x * w3.y;
    return s.xy / s.z;
}
vec4 hook() {
    float g = texelFetch(DH_REG_raw, ivec2(1, 0), 0).x * dh_strength;
    if (g <= 0.0) return vec4(0.0);
    vec4 a = texelFetch(DH_REG_raw, ivec2(0, 0), 0) * g * HOOKED_size.y / 1080.0;
    return vec4(vec2(cr(a.xy).x, cr(a.zw).y) - HOOKED_tex(HOOKED_pos).rb, 0.0, 1.0);
}

//!HOOK MAIN
//!BIND HOOKED
//!BIND DH_DELTA
//!BIND DH_REG
//!DESC Chroma De-halo: apply
vec4 hook() {
    vec4 src = HOOKED_tex(HOOKED_pos);
    vec4 reg = texelFetch(DH_REG_raw, ivec2(1, 0), 0);
    if (dh_debug == 1) {
        vec4 a = texelFetch(DH_REG_raw, ivec2(0, 0), 0) * 0.25 + 0.5;
        return vec4(HOOKED_pos.y > 0.5 ? reg.xyz : HOOKED_pos.x < 0.5 ? vec3(a.xy, 0.0) : vec3(a.zw, 0.0), 1.0);
    }
    if (reg.x * dh_strength <= 0.0) return src;
    const vec2 kw = vec2(0.2126, 0.0722);
    // Chroma was stored at half size, so its part of the change is smoothed the same way.
    vec2 o = 0.5 * HOOKED_size.y / 1080.0 * HOOKED_pt;
    vec2 soft = 0.25 * (DH_DELTA_tex(HOOKED_pos + vec2(-o.x, -o.y)).xy + DH_DELTA_tex(HOOKED_pos + vec2(o.x, -o.y)).xy +
                        DH_DELTA_tex(HOOKED_pos + vec2(-o.x,  o.y)).xy + DH_DELTA_tex(HOOKED_pos + vec2(o.x,  o.y)).xy);
    float dy = dot(DH_DELTA_tex(HOOKED_pos).xy, kw);
    vec2 dc = soft - dot(soft, kw);
    vec3 c = src.rgb + dy + vec3(dc.x, -dot(dc, kw) / 0.7152, dc.y);
    return vec4(clamp(c, min(src.rgb, 0.0), max(src.rgb, 1.0)), src.a);
}
