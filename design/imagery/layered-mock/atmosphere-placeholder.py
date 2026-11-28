"""Placeholder atmosphere layers for the layered banner mock (how to build it: render.mjs in this folder).

Made with code only, to show where the AI atmosphere goes: a dark floor in perspective (a striped pitch, or a
hardwood court), floodlight beams from above, haze, dust in the light, a glow behind the lineup, grain and a
vignette, in the league's palette from design/imagery/kit-lineups.json. No shirts, no text, no logos.
The real layers come from the prompt pack (atmosphere-prompts.md and .csv, with the deliverables) and replace
these files one for one: same size, same name.

Usage:
  python3 design/imagery/layered-mock/atmosphere-placeholder.py <out_dir> [names...]
Writes <out_dir>/<name>-atmo-desktop.jpg (3072 x 614) and -mobile.jpg (1440 x 1080).
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

REPO = Path(__file__).resolve().parents[3]
CFG = json.loads((REPO / 'design/imagery/kit-lineups.json').read_text())
SIZES = {'desktop': (3072, 614), 'mobile': (1440, 1080)}
# where the floor's horizon sits, as a fraction of the height
HORIZON = {'desktop': 0.56, 'mobile': 0.5}


def rgb(h):
    h = h.lstrip('#')
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32) / 255.0


def blur(a, r):
    img = Image.fromarray((np.clip(a, 0, 1) * 255).astype('uint8'))
    return np.asarray(img.filter(ImageFilter.GaussianBlur(r)), dtype=np.float32) / 255.0


def blur_rgb(a, r):
    img = Image.fromarray((np.clip(a, 0, 1) * 255).astype('uint8'))
    return np.asarray(img.filter(ImageFilter.GaussianBlur(r)), dtype=np.float32) / 255.0


def fbm(w, h, seed, octaves=5, base=6):
    """Soft fractal noise in 0-1: layered upscaled random grids."""
    rng = np.random.default_rng(seed)
    out = np.zeros((h, w), np.float32)
    amp, total = 1.0, 0.0
    for o in range(octaves):
        cells = base * 2 ** o
        gw, gh = max(2, int(cells * w / h)), cells
        g = rng.random((gh, gw)).astype(np.float32)
        layer = np.asarray(Image.fromarray((g * 255).astype('uint8')).resize((w, h), Image.BICUBIC), np.float32) / 255
        out += layer * amp
        total += amp
        amp *= 0.5
    return out / total


def beams(w, h, sources, seed):
    """Floodlight cones from points above the frame, as a 0-1 mask."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    m = np.zeros((h, w), np.float32)
    for (sx, sy, ang, spread, strength) in sources:
        px, py = sx * w, sy * h
        a = np.arctan2(yy - py, xx - px)
        d = np.abs((a - math.radians(ang) + math.pi) % (2 * math.pi) - math.pi)
        cone = np.clip(1 - d / math.radians(spread), 0, 1) ** 2.2
        dist = np.hypot(xx - px, yy - py) / h
        m += cone * np.exp(-dist * 0.55) * strength
    return np.clip(blur(m, h * 0.01), 0, 1)


def floor(w, h, size, kind, seed):
    """The floor below the horizon: (shade multiplier, line mask), both 0-1."""
    hz = HORIZON[size] * h
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    below = yy > hz + 1
    dy = np.where(below, yy - hz, 1)
    z = (h * 0.9) / dy                     # depth: 1 at the bottom edge, growing to the horizon
    xw = (xx - w / 2) / dy * (h * 0.9) / h  # sideways position on the ground, in floor units
    shade = np.ones((h, w), np.float32)
    lines = np.zeros((h, w), np.float32)
    px = 1.6 / dy  # one pixel in floor units, so lines keep a steady width on screen
    if kind == 'pitch':
        stripes = (np.floor(z * 1.6) % 2).astype(np.float32)          # mowing stripes across the pitch
        near = np.clip(1 - (z - 1) / 4, 0, 1)                           # stripes fade out before they alias
        shade = np.where(below, 0.82 + 0.18 * (stripes * near + 0.5 * (1 - near)), 1)
        halfway = np.abs(xw) < px * 1.2 * h / 600                       # the halfway line, coming at us
        r = np.hypot(xw * 1.0, (z - 3.2) * 0.42)                       # the centre circle in perspective
        circle = np.abs(r - 0.62) < px * 1.4 * h / 600 * 1.2
        touch = np.abs(z - 9) < z * 0.012                               # a far touchline
        lines = np.where(below, (halfway | circle | touch).astype(np.float32), 0)
    elif kind == 'court':
        planks = np.abs((xw * 7) % 1 - 0.5) > 0.47                       # hardwood boards running away from us
        grain = fbm(w, h, seed + 5, 4, 10)
        shade = np.where(below, 0.86 + 0.1 * grain - 0.12 * planks, 1)
        key = (np.abs(np.abs(xw) - 0.55) < px * 1.3 * h / 600) & (z > 2.2)
        r = np.hypot(xw, (z - 2.2) * 0.5)
        arc = (np.abs(r - 1.55) < px * 1.6 * h / 600) & (z > 2.2)
        base = np.abs(z - 7.5) < z * 0.012
        lines = np.where(below, (key | arc | base).astype(np.float32), 0)
    elif kind == 'yards':
        stripes = (np.floor(z * 1.2) % 2).astype(np.float32)
        near = np.clip(1 - (z - 1) / 4, 0, 1)
        shade = np.where(below, 0.84 + 0.16 * (stripes * near + 0.5 * (1 - near)), 1)
        yard = (np.abs((z * 1.2) % 1) < 0.05 / np.maximum(z, 1) * 3) & (z < 5)   # yard lines across the field
        side = np.abs(np.abs(xw) - 2.2) < px * 1.3 * h / 600                       # the sidelines, coming at us
        lines = np.where(below, (yard | side).astype(np.float32), 0)
    elif kind in ('confetti', 'rays'):
        shade = np.where(below, 0.9, 1)                                             # a plain glossy floor
    # fade the floor into the haze towards the horizon
    fade = np.clip((yy - hz) / (h * 0.25), 0, 1)
    return shade, blur(lines * fade, max(0.6, h / 900)), fade * below


def atmosphere(name, size, seed=21):
    pal = CFG['palettes'][name]
    w, h = SIZES[size]
    stops = [rgb(s) for s in pal['stops']]
    glow, accent = rgb(pal['glow']), rgb(pal.get('accent', pal['glow']))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = xx / w, yy / h
    # a deep base: the palette's darkest stop at the edges, its warmest in the middle band
    mid = stops[2] if len(stops) > 2 else stops[-1]
    base = stops[0][None, None] + (mid - stops[0])[None, None] * (np.exp(-((u - 0.5) / 0.38) ** 2) * np.exp(-((v - 0.45) / 0.5) ** 2))[..., None] * 0.55
    kind = pal.get('pattern') if pal.get('pattern') in ('court', 'yards', 'confetti', 'rays') else 'pitch'
    shade, lines, floor_mask = floor(w, h, size, kind, seed)
    img = base * shade[..., None]
    # the floor takes the palette's second stop, lit from the middle
    floor_col = stops[1] * (0.55 + 0.6 * np.exp(-((u - 0.5) / 0.35) ** 2))[..., None]
    if kind == 'court':
        floor_col = (stops[1] * 0.5 + np.array([0.42, 0.22, 0.09], np.float32) * 0.5) * \
            (0.5 + 0.7 * np.exp(-((u - 0.5) / 0.3) ** 2))[..., None]
    img = img * (1 - floor_mask[..., None] * 0.85) + floor_col * shade[..., None] * floor_mask[..., None] * 0.85
    img += lines[..., None] * (rgb(pal.get('pattern_color', '#FFFFFF')) * 0.28)
    # glow behind the lineup
    g = np.exp(-(((u - 0.5) / (0.22 if size == 'desktop' else 0.36)) ** 2 + ((v - 0.5) / 0.42) ** 2))
    img = 1 - (1 - img) * (1 - glow[None, None] * g[..., None] * 0.55)
    # floodlights: two from the top corners and one from above the middle
    src = [(0.18, -0.35, 62, 9, 0.9), (0.82, -0.35, 118, 9, 0.9), (0.5, -0.6, 90, 5, 0.6)]
    if size == 'mobile':
        src = [(0.1, -0.2, 58, 12, 0.9), (0.9, -0.2, 122, 12, 0.9), (0.5, -0.5, 90, 7, 0.6)]
    b = beams(w, h, src, seed)
    img = 1 - (1 - img) * (1 - (glow * 0.6 + 0.4)[None, None] * b[..., None] * 0.42)
    # haze, thicker low down and inside the beams
    haze = fbm(w, h, seed, 5, 3)
    haze = np.clip((haze - 0.42) * 2.2, 0, 1) * (0.35 + 0.65 * np.clip(v * 1.2, 0, 1)) * (0.6 + b)
    img = 1 - (1 - img) * (1 - (glow * 0.35 + 0.15)[None, None] * haze[..., None] * 0.35)
    # side light in the accent colour, low at both sides
    acc = np.exp(-(((u - 0.06) / 0.14) ** 2 + ((v - 0.95) / 0.45) ** 2)) + \
        np.exp(-(((u - 0.94) / 0.14) ** 2 + ((v - 0.95) / 0.45) ** 2))
    img = 1 - (1 - img) * (1 - accent[None, None] * acc[..., None] * pal.get('accent_strength', 0.15) * 1.3)
    # dust in the light
    rng = np.random.default_rng(seed + 1)
    dust = np.zeros((h, w), np.float32)
    n = int(w * h / 2500)
    ys, xs = rng.integers(0, h, n), rng.integers(0, w, n)
    dust[ys, xs] = rng.random(n)
    dust = blur(dust, max(0.8, h / 700)) * 6 * b
    img += dust[..., None] * 0.5
    if kind == 'confetti':
        # soft out-of-focus confetti in the accent and glow colours
        bok = np.zeros((h, w, 3), np.float32)
        for k in range(int(w * h / 9000)):
            cx, cy = rng.uniform(0, w), rng.uniform(0, h * 0.85)
            r = rng.uniform(h * 0.008, h * 0.03)
            col = accent if rng.random() < 0.5 else glow
            x0, x1 = int(max(0, cx - r)), int(min(w, cx + r + 1))
            y0, y1 = int(max(0, cy - r)), int(min(h, cy + r + 1))
            sub_y, sub_x = np.mgrid[y0:y1, x0:x1]
            disc = np.clip(1 - np.hypot(sub_x - cx, sub_y - cy) / r, 0, 1) ** 0.6
            bok[y0:y1, x0:x1] += disc[..., None] * col * rng.uniform(0.15, 0.45)
        img = 1 - (1 - img) * (1 - np.clip(blur_rgb(bok, h / 300), 0, 1))
    if kind == 'rays':
        fan = beams(w, h, [(0.5, -0.4, 90 + a, 3, 0.8) for a in (-40, -26, -13, 0, 13, 26, 40)], seed)
        img = 1 - (1 - img) * (1 - accent[None, None] * fan[..., None] * 0.35)
    if pal.get('tone') == 'sepia':
        lum = img @ np.array([0.299, 0.587, 0.114], np.float32)
        sep = np.stack([lum * 1.07 + 0.04, lum * 0.88 + 0.02, lum * 0.66], axis=-1)
        img = img * 0.3 + sep * 0.7
    # vignette and grain
    vig = ((u - 0.5) * 2) ** 2 * 0.45 + ((v - 0.5) * 2) ** 2 * 0.3
    img *= (1 - np.clip(vig, 0, 1) * 0.6)[..., None]
    img += rng.normal(0, 1, (h, w))[..., None].astype(np.float32) * 0.018
    return Image.fromarray((np.clip(img, 0, 1) * 255).astype('uint8'))


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    names = sys.argv[2:] or [b.get('palette', b['name']) for b in CFG['banners']]
    for name in names:
        for size in SIZES:
            atmosphere(name, size).save(out / f'{name}-atmo-{size}.jpg', quality=84, optimize=True, progressive=True)
        print(name, 'ok')


if __name__ == '__main__':
    main()
