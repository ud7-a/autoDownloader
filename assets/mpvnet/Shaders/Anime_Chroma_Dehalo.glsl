// Anime Chroma Dehalo -- Auto Episodes Downloader
//
// Removes the red/cyan colour halos that some anime masters carry beside dark
// line art (seen on Frieren's Crunchyroll and iQIYI releases), without touching
// brightness. Finds a dark line along the local edge normal, compares the colour
// on both sides with the background further out, and pulls the pixel's colour
// back to its own background only where the two sides lean in opposite colour
// directions (a halo), not where a real colour boundary or a coloured outline is.
// Distances scale with the video height (1080p = 1.0, 2160p = 2.0).
//
// Measured on an RTX 3050 at 2560x1440: 0.17 ms on 1080p, 0.7 ms on 2160p.
// Frieren 1080p (after Restore): fringe beside lines -16%, sharpness unchanged;
// Frieren 2160p: -8%. Black Clover, Hyouken, Tensei (15 scenes): no visible change
// beyond trimming faint tints along outlines.
// Written for this project (with GPT-6.3), released under the project's licence.
//!PARAM dh_strength
//!DESC Maximum chroma correction
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 1.0
1.0

//!PARAM dh_contrast
//!DESC Minimum dark line contrast
//!TYPE float
//!MINIMUM 0.005
//!MAXIMUM 0.50
0.055

//!PARAM dh_chroma
//!DESC Minimum chroma excursion
//!TYPE float
//!MINIMUM 0.001
//!MAXIMUM 0.10
0.007

//!PARAM dh_opposition
//!DESC Minimum opposing chroma cosine
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 0.89
0.30

//!PARAM dh_boundary
//!DESC Maximum background chroma difference
//!TYPE float
//!MINIMUM 0.005
//!MAXIMUM 0.20
0.065

//!PARAM dh_spacing
//!DESC Sobel spacing at 1080p
//!TYPE float
//!MINIMUM 0.5
//!MAXIMUM 3.0
1.75

//!PARAM dh_radius
//!DESC Fringe radius at 1080p
//!TYPE float
//!MINIMUM 1.0
//!MAXIMUM 3.0
3.0

//!PARAM dh_scale
//!DESC Override spatial scale, zero for automatic
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 3.0
0.0

//!PARAM dh_protect
//!DESC Coloured line protection strength
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.80

//!PARAM dh_debug
//!DESC 0 normal, 1 detection, 2 protection, 3 correction
//!TYPE int
//!MINIMUM 0
//!MAXIMUM 3
0

//!HOOK MAIN
//!BIND HOOKED
//!DESC Anime Chroma Dehalo (scale aware)

float dh3_y(vec3 c)
{
    return dot(c, vec3(0.2126, 0.7152, 0.0722));
}

vec2 dh3_uv(vec3 c)
{
    float y = dh3_y(c);

    return vec2(
        (c.b - y) / 1.8556,
        (c.r - y) / 1.5748
    );
}

vec3 dh3_delta(vec2 uv)
{
    float dr = 1.5748 * uv.y;
    float db = 1.8556 * uv.x;

    float dg =
        -(0.2126 * dr + 0.0722 * db)
        / 0.7152;

    return vec3(dr, dg, db);
}

vec3 dh3_sample(vec2 offset)
{
    return HOOKED_tex(
        HOOKED_pos + offset * HOOKED_pt
    ).rgb;
}

float dh3_luma(vec2 offset)
{
    return dh3_y(dh3_sample(offset));
}

vec4 dh3_skip(vec4 src)
{
    if (dh_debug != 0)
        return vec4(0.0, 0.0, 0.0, 1.0);

    return src;
}

// Estimate the chroma contribution from antialiasing
// between a background and a coloured dark line.
vec2 dh3_expected(
    float pixelY,
    float bgY,
    float lineY,
    vec2 bgUV,
    vec2 lineUV
)
{
    float coverage = clamp(
        (bgY - pixelY) /
        max(bgY - lineY, 0.025),
        0.0,
        1.0
    );

    return coverage * (lineUV - bgUV);
}

// Protect only the part of the observed residual
// aligned with the estimated line colour.
vec2 dh3_protected(
    vec2 observed,
    vec2 expected
)
{
    float e2 = dot(expected, expected);

    float projection = clamp(
        dot(observed, expected) /
        max(e2, 1e-10),
        0.0,
        1.0
    );

    return expected * projection;
}

vec4 hook()
{
    vec4 src = HOOKED_tex(HOOKED_pos);

    float y = dh3_y(src.rgb);
    vec2 uv = dh3_uv(src.rgb);

    // 1. Resolution-aware geometry.
    float k = dh_scale > 0.0
        ? dh_scale
        : clamp(HOOKED_size.y / 1080.0, 0.75, 2.0);

    float spacing = dh_spacing * k;

    float maxRadius = min(
        dh_radius * k,
        6.0
    );

    // 2. Estimate the normal using scaled Sobel.
    float s = spacing;

    float tl = dh3_luma(vec2(-s, -s));
    float tc = dh3_luma(vec2( 0, -s));
    float tr = dh3_luma(vec2( s, -s));

    float ml = dh3_luma(vec2(-s,  0));
    float mr = dh3_luma(vec2( s,  0));

    float bl = dh3_luma(vec2(-s,  s));
    float bc = dh3_luma(vec2( 0,  s));
    float br = dh3_luma(vec2( s,  s));

    vec2 gradient = vec2(
        tr + 2.0 * mr + br
        - tl - 2.0 * ml - bl,

        bl + 2.0 * bc + br
        - tl - 2.0 * tc - tr
    ) * 0.125;

    float g2 = dot(gradient, gradient);

    if (g2 < 0.000036)
        return dh3_skip(src);

    vec2 n = -gradient * inversesqrt(g2);

    // 3. Find the dark line.
    float darkest = y;
    float radius = 0.0;

    vec3 lineRGB = src.rgb;

    for (int i = 1; i <= 6; ++i) {

        float r = float(i);

        if (r > ceil(maxRadius))
            break;

        r = min(r, maxRadius);

        vec3 c = dh3_sample(n * r);
        float lum = dh3_y(c);

        if (lum < darkest) {
            darkest = lum;
            radius = r;
            lineRGB = c;
        }
    }

    if (y - darkest < dh_contrast)
        return dh3_skip(src);

    // 4. Confirm the opposite side exists.
    vec2 oppositePos = n * (2.0 * radius);

    vec3 oppositeRGB = dh3_sample(oppositePos);

    float oppositeY = dh3_y(oppositeRGB);
    vec2 oppositeUV = dh3_uv(oppositeRGB);

    float lineContrast =
        min(y, oppositeY) - darkest;

    if (lineContrast < dh_contrast)
        return dh3_skip(src);

    float lineMask = smoothstep(
        dh_contrast,
        dh_contrast * 2.0,
        lineContrast
    );

    // 5. Estimate clean backgrounds on both sides.
    float outer = max(
        1.5 * k,
        maxRadius + k - radius
    );

    vec3 bgRGB_A = 0.5 * (
        dh3_sample(-n * outer) +
        dh3_sample(-n * (outer + k))
    );

    vec3 bgRGB_B = 0.5 * (
        dh3_sample(oppositePos + n * outer) +
        dh3_sample(oppositePos + n * (outer + k))
    );

    vec2 bgA = dh3_uv(bgRGB_A);
    vec2 bgB = dh3_uv(bgRGB_B);

    float bgYA = dh3_y(bgRGB_A);
    float bgYB = dh3_y(bgRGB_B);

    // 6. Reject genuine colour boundaries.
    float bgDifference = length(bgA - bgB);

    float boundaryMask = 1.0 - smoothstep(
        dh_boundary * 0.4,
        dh_boundary,
        bgDifference
    );

    if (boundaryMask <= 0.0)
        return dh3_skip(src);

    // 7. Estimate intrinsic line colour contribution.
    vec2 lineUV = dh3_uv(lineRGB);

    vec2 rawA = uv - bgA;
    vec2 rawB = oppositeUV - bgB;

    vec2 expectedA = dh3_expected(
        y, bgYA, darkest, bgA, lineUV
    );

    vec2 expectedB = dh3_expected(
        oppositeY, bgYB, darkest, bgB, lineUV
    );

    vec2 protectedA = dh3_protected(
        rawA, expectedA
    );

    vec2 protectedB = dh3_protected(
        rawB, expectedB
    );

    vec2 a = rawA - dh_protect * protectedA;
    vec2 b = rawB - dh_protect * protectedB;

    // 8. Detect opposing chroma excursions.
    float ma2 = dot(a, a);
    float mb2 = dot(b, b);

    float magnitude = sqrt(min(ma2, mb2));

    float chromaMask = smoothstep(
        dh_chroma,
        dh_chroma * 2.0,
        magnitude
    );

    float opposition =
        -dot(a, b) *
        inversesqrt(max(ma2 * mb2, 1e-12));

    float oppositionMask = smoothstep(
        dh_opposition,
        0.90,
        opposition
    );

    float confidence =
        lineMask *
        boundaryMask *
        chromaMask *
        oppositionMask;

    // 9. Limit large asymmetric corrections.
    float balance = min(
        1.0,
        1.5 * sqrt(mb2 / max(ma2, 1e-10))
    );

    vec2 correction =
        -a * confidence * balance * dh_strength;

    // 10. Diagnostic views.
    if (dh_debug == 1) {
        return vec4(vec3(confidence), 1.0);
    }

    if (dh_debug == 2) {

        float protection = clamp(
            length(protectedA) /
            max(length(rawA), 1e-6),
            0.0,
            1.0
        );

        return vec4(vec3(protection), 1.0);
    }

    if (dh_debug == 3) {
        return vec4(
            vec3(min(length(correction) * 20.0, 1.0)),
            1.0
        );
    }

    // 11. Luma-preserving RGB reconstruction.
    vec3 delta = dh3_delta(correction);

    vec3 limits = mix(
        src.rgb / max(-delta, vec3(1e-7)),
        (vec3(1.0) - src.rgb) /
            max(delta, vec3(1e-7)),
        greaterThan(delta, vec3(0.0))
    );

    float safe = clamp(
        min(limits.r, min(limits.g, limits.b)),
        0.0,
        1.0
    );

    return vec4(src.rgb + delta * safe, src.a);
}
