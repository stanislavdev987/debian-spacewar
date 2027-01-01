/* SPDX-License-Identifier: LGPL-2.1-or-later */
/*
 * RAW10 preview for Spacewar. Work in linear light and filter each Bayer
 * phase separately before white balance and colour correction.
 */
#ifdef GL_ES
precision highp float;
#endif

varying vec2 textureOut;
uniform sampler2D tex_y;
uniform vec2 tex_size;
uniform vec2 tex_step;
uniform vec2 tex_bayer_first_red;
uniform vec3 awb;
uniform mat3 ccm;
uniform vec3 blacklevel;
uniform float gamma;
uniform float contrastExp;
uniform float analogueGain;
#ifdef APPLY_LSC
uniform sampler2D lsc_tex;
#endif

/* Same scale as the ISP black level (one 8-bit step is 4 RAW10 codes).
 * Mirror the nearest Bayer pair at the boundary, excluding stride padding. */
float raw10(vec2 pos)
{
	vec2 phase = mod(pos, 2.0);
	pos = clamp(pos, phase, tex_size - 2.0 + phase);
#ifdef RAW10_UNPACKED
	vec2 word = texture2D(tex_y, (pos + 0.5) * tex_step).rg;
	return word.r * 0.25 + word.g * 64.0;
#else
	float group = floor(pos.x * 0.25);
	float lane = pos.x - 4.0 * group;
	vec2 start = vec2(5.0 * group + 0.5, pos.y + 0.5);
	float high = texture2D(tex_y, (start + vec2(lane, 0.0)) * tex_step).r;
	float tail = texture2D(tex_y, (start + vec2(4.0, 0.0)) * tex_step).r;
	float bits = floor(255.0 * tail + 0.5);
	return high + mod(floor(bits * exp2(-2.0 * lane)), 4.0) / 1020.0;
#endif
}

/* The 5x5 footprint contains two interleaved grids along each axis.
 * x and y average the even and odd offsets, z retains the centre. */
vec3 rowAt(vec2 pos, out vec2 maxima)
{
	float a = raw10(pos - vec2(2.0, 0.0));
	float b = raw10(pos - vec2(1.0, 0.0));
	float c = raw10(pos);
	float d = raw10(pos + vec2(1.0, 0.0));
	float e = raw10(pos + vec2(2.0, 0.0));
	maxima = vec2(max(c, max(a, e)), max(b, d));
	return vec3(0.25 * (a + e + 2.0 * c), 0.5 * (b + d), c);
}

float peak(vec3 p)
{
	return max(max(p.r, p.g), p.b);
}

void main(void)
{
	vec2 pos = floor(textureOut * tex_size);
	vec2 phase = mod(pos + tex_bayer_first_red, 2.0);
	vec2 a, b, c, d, e;
	vec3 mid = rowAt(pos, c);
	vec3 outer = 0.25 * (rowAt(pos - vec2(0.0, 2.0), a) + 2.0 * mid +
	                     rowAt(pos + vec2(0.0, 2.0), e));
	vec3 inner = 0.5 * (rowAt(pos - vec2(0.0, 1.0), b) +
	                    rowAt(pos + vec2(0.0, 1.0), d));
	vec2 outerMax = max(c, max(a, e));
	vec2 innerMax = max(b, d);

	vec3 brightest;
	vec3 detail;
	vec3 smoothRgb;
	if (phase.x == phase.y) {
		brightest = vec3(outerMax.x, max(outerMax.y, innerMax.x), innerMax.y);
		detail = vec3(mid.z, 0.5 * (mid.y + inner.z), inner.y);
		smoothRgb = vec3(outer.x, 0.5 * (outer.y + inner.x), inner.y);
	} else {
		brightest = vec3(outerMax.y, max(outerMax.x, innerMax.y), innerMax.x);
		/* Match the spatial spread of green to the two neighbouring
		 * red and blue pairs. A green centre alone undersamples
		 * the dark side of a defocused white edge. */
		detail = vec3(mid.y, 0.5 * (mid.z + inner.y), inner.z);
		smoothRgb = vec3(outer.y, 0.5 * (outer.x + inner.y), inner.x);
	}
	if (phase.y > 0.5) {
		brightest = brightest.bgr;
		detail = detail.bgr;
		smoothRgb = smoothRgb.bgr;
	}
	brightest = (brightest - blacklevel) / (1.0 - blacklevel);
	detail = (detail - blacklevel) / (1.0 - blacklevel);
	smoothRgb = (smoothRgb - blacklevel) / (1.0 - blacklevel);

	/* Suppress chroma speckles in flat areas. Restore luminance detail,
	 * and use the local interpolation directly at strong colour edges. */
	const vec3 luma = vec3(0.2126, 0.7152, 0.0722);
	float gain = clamp(log2(max(1.0, analogueGain)) * 0.25, 0.0, 1.0);
	float dark = 1.0 - smoothstep(0.004, 0.15, peak(smoothRgb));
	vec3 delta = detail - smoothRgb;
	float edge = smoothstep(0.025 + 0.03 * gain, 0.12 + 0.1 * gain,
	                        peak(abs(delta)));
	float amount = min(1.0, 0.18 + 0.57 * gain + 0.50 * dark) * (1.0 - edge);
	float keepY = mix(0.93, 0.20, max(dark, 0.7 * gain));
	vec3 scale = awb;
#ifdef APPLY_LSC
	scale *= texture2D(lsc_tex, textureOut).rgb * (255.0 / 64.0);
#endif
	/* Restore detail in balanced RGB. Adding equal RAW values before
	 * white balance would tint a change in brightness red and blue. */
	vec3 base = smoothRgb * scale;
	vec3 rgb = mix(detail * scale, base + keepY * dot(luma, delta * scale), amount);

	/* Near a white stroke the different Bayer phases sample different
	 * positions on the slope. Use the brightest sample of each phase
	 * from the same footprint to tell a neutral edge from a coloured
	 * one. At the dark foot of a steep edge, one phase can miss the
	 * bright side altogether. Chroma there is especially unreliable. */
	vec3 highs = brightest * scale;
	float hi = max(0.001, peak(highs));
	float green = highs.g / hi;
	float slope = 1.0 - dot(luma, base) / max(0.001, dot(luma, highs));
	float neutral = smoothstep(0.75, 0.92, -peak(-highs) / hi);
	float fringe = smoothstep(0.045, 0.23, slope) * neutral * smoothstep(0.08, 0.27, hi);
	/* A clipped green sample understates both slope and green share. */
	float clipped = smoothstep(0.86, 0.99, brightest.g);
	float foot = smoothstep(0.68, 0.88, slope + 0.13 * clipped) * smoothstep(0.04, 0.16, hi)
	             * smoothstep(0.35, 0.68, green + 0.17 * clipped);

	/* Green can saturate before the other RAW channels. Only reconstruct
	 * a neutral highlight if both balanced red and blue are also bright.
	 * Do this before the colour matrix amplifies the clipping error. */
	float white = clipped
	              * smoothstep(0.72, 0.97, min(highs.r, highs.b))
	              * smoothstep(0.28, 0.50, green);
	/* If every RAW channel has clipped, its ratios carry no colour
	 * information even under a very warm illuminant. */
	white = max(white, smoothstep(0.90, 0.99, -peak(-brightest)));
	rgb = ccm * mix(rgb, vec3(dot(luma, rgb)), max(white, max(fringe, foot)));

	/* Colour differences at the read-noise floor are unreliable.
	 * Desaturate only those shadows, before gamma magnifies their error. */
	float y = max(0.0, dot(rgb, luma));
	float floorY = 0.001 + 0.003 * gain;
	float reliable = smoothstep(floorY, 0.012 + 0.018 * gain, y);
	rgb = mix(vec3(y * smoothstep(0.0, floorY, y)), rgb, reliable);

	/* Compress highlights with the same factor for all three channels. */
	float top = peak(rgb);
	if (top > 0.85)
		rgb *= (0.85 + 0.15 * (top - 0.85) / (top - 0.70)) / top;
	rgb = clamp(rgb, 0.0, 1.0);
	vec3 v = 0.5 * pow(2.0 * min(rgb, 1.0 - rgb), vec3(contrastExp));
	rgb = mix(v, 1.0 - v, step(vec3(0.5), rgb));
	rgb = pow(rgb, vec3(gamma));
#ifdef SWAP_BLUE
	gl_FragColor = vec4(rgb.bgr, 1.0);
#else
	gl_FragColor = vec4(rgb, 1.0);
#endif
}
