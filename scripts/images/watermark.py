"""SportWear watermark: a mark in the middle of the garment, hard to crop or paint out.

Phase 1 (2026-11-30): prototypes for the owner's choice; nothing here touches the store.
Usage: python3 scripts/images/watermark.py <in_image> <out_dir> [--variant v1|v2|v3|all] [--seed N] [--debug]
The seed defaults to a hash of the file name; in phase 2 pass the media id so every photo gets its own jitter.
Fonts are read from the theme's own woff2 files (assets/font-anton-latin.woff2, font-heebo-latin.woff2).

Variants
  v1  large centred SW monogram, white with a soft dark outline, ~22% opacity, ~40% of the image width,
      placed on the garment's centre of mass (on a model: the torso).
  v2  v1 + a fine diagonal tiled "sportwear.co.il" across the garment only, ~9% opacity.
  v3  bold diagonal "SPORTWEAR" wordmark (Anton) across the garment centre, ~17% opacity.

The garment is found from the background: the image border gives a background model (a quadratic fit per
channel, so the studio gradient of the model photos is handled as well as the flat #F4F4F4), pixels far
from it are the garment. Product pixels are never moved or scaled: the mark is alpha-blended on top.
"""
import argparse
import hashlib
import math
import re
from pathlib import Path

import io
from functools import lru_cache

import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ASSETS = Path(__file__).resolve().parents[2] / 'assets'
ANTON = 'font-anton-latin.woff2'
HEEBO = 'font-heebo-latin.woff2'


@lru_cache(maxsize=None)
def _font_bytes(name):
    """The theme's woff2 as plain TrueType bytes (Pillow reads TTF, not woff2)."""
    font = TTFont(str(ASSETS / name))
    font.flavor = None
    buf = io.BytesIO()
    font.save(buf)
    return buf.getvalue()


def load_font(name, size):
    return ImageFont.truetype(io.BytesIO(_font_bytes(name)), size)

# design/logo/sw-mark.svg, viewBox 0 0 144.92 120: two polygons
SW_POLYS = [
    [(0, 0), (69.28, 40), (69.28, 60), (17.32, 30), (17.32, 40), (69.28, 70), (69.28, 120), (0, 80), (0, 60),
     (51.96, 90), (51.96, 80), (0, 50)],
    [(144.92, 0), (127.6, 10), (127.6, 70), (118.94, 75), (118.94, 15), (101.62, 25), (101.62, 85), (92.96, 90),
     (92.96, 30), (75.64, 40), (75.64, 120), (144.92, 80)],
]
SW_W, SW_H = 144.92, 120.0


# ---------------------------------------------------------------- garment detection
def background_model(a):
    """Quadratic surface per channel fitted to a 12 px border."""
    h, w, _ = a.shape
    b = 12
    ys, xs = np.mgrid[0:h, 0:w]
    border = np.zeros((h, w), bool)
    border[:b] = border[-b:] = True
    border[:, :b] = border[:, -b:] = True
    X = xs[border] / w
    Y = ys[border] / h
    A = np.stack([np.ones_like(X), X, Y, X * X, Y * Y, X * Y], 1)
    Xf, Yf = xs / w, ys / h
    Af = np.stack([np.ones_like(Xf), Xf, Yf, Xf * Xf, Yf * Yf, Xf * Yf], -1)
    bg = np.zeros_like(a, dtype=np.float32)
    for c in range(3):
        coef, *_ = np.linalg.lstsq(A, a[..., c][border].astype(np.float64), rcond=None)
        bg[..., c] = Af @ coef
    return bg


def garment_mask(img):
    """True where the garment (or the model) is. Flat studio backgrounds: distance from the fitted background.
    Gradient backdrops (the model photos): edge density, since colour alone can't separate a light shirt from
    a light backdrop. In both cases holes are filled by flooding the background in from the border."""
    a = np.asarray(img.convert('RGB'), dtype=np.float32)
    h, w, _ = a.shape
    bg = background_model(a)
    diff = np.abs(a - bg).max(-1)
    b = 12
    border = np.concatenate([diff[:b].ravel(), diff[-b:].ravel(), diff[:, :b].ravel(), diff[:, -b:].ravel()])
    resid = float(np.percentile(border, 95))
    if resid < 6:
        m = diff > max(5.0, resid * 2 + 3)
        close = 15
    else:
        lum = a @ np.array([0.299, 0.587, 0.114], np.float32)
        gx = np.zeros_like(lum)
        gy = np.zeros_like(lum)
        gx[:, 1:-1] = lum[:, 2:] - lum[:, :-2]
        gy[1:-1] = lum[2:] - lum[:-2]
        g = np.hypot(gx, gy)
        m = g > 7
        close = 21
    mi = Image.fromarray(m.astype(np.uint8) * 255, 'L')
    mi = mi.filter(ImageFilter.MaxFilter(close)).filter(ImageFilter.MinFilter(close))
    mi = mi.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))
    filled = mi.copy()
    for seed in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        if filled.getpixel(seed) == 0:
            ImageDraw.floodfill(filled, seed, 128)
    return np.asarray(filled) != 128


PERSON_NAME = re.compile(r'wear|worn|ai-wearing|model', re.I)


def torso(mask, y0, y1):
    """Chest of a person: the shoulder line is the first row (below the head) at least twice as wide as the
    head; the chest sits about half a shoulder width below it. Works for full figures and for photos cut at
    the waist or thighs."""
    rows = []
    for y in range(int(y0), int(y1)):
        xs = np.nonzero(mask[y])[0]
        rows.append((y, xs.min(), xs.max()) if len(xs) > 3 else (y, 0, -1))
    spans = np.array([r[2] - r[1] for r in rows], float)
    top = max(3, int(0.06 * len(rows)))
    head = np.median(spans[:top][spans[:top] > 0]) if (spans[:top] > 0).any() else spans.max() * 0.3
    shoulder_i = next((i for i, v in enumerate(spans) if i > top and v > 2.0 * head), int(0.2 * len(rows)))
    sy = rows[shoulder_i][0]
    # shoulder width: the widest span in the next band (arms hanging down widen it later, so keep it short)
    band = spans[shoulder_i:shoulder_i + max(5, int(0.06 * len(rows)))]
    sw = float(band.max()) if len(band) else float(spans.max())
    cy = sy + 0.5 * sw
    yy = int(min(cy, y1 - 1))
    xs = np.nonzero(mask[yy])[0]
    cx = float(np.median(xs)) if len(xs) else mask.shape[1] / 2
    width = sw * 0.62
    return dict(cx=cx, cy=cy, width=width, kind='person',
                box=(int(cx - sw / 2), int(sy), int(cx + sw / 2), int(min(sy + sw, y1))))


def side_by_side(mask):
    """The mask of the larger of two separate garments (a tracksuit's top beside its pants), or None for one garment.
    Pieces are the connected parts of the mask, found on a 4x smaller copy."""
    from collections import deque
    k = 4
    small = mask[::k, ::k]
    h, w = small.shape
    label = np.zeros((h, w), np.int32)
    sizes = [0]
    for y0, x0 in zip(*np.nonzero(small)):
        if label[y0, x0]:
            continue
        n = len(sizes)
        label[y0, x0] = n
        q, size = deque([(y0, x0)]), 0
        while q:
            y, x = q.popleft()
            size += 1
            for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= yy < h and 0 <= xx < w and small[yy, xx] and not label[yy, xx]:
                    label[yy, xx] = n
                    q.append((yy, xx))
        sizes.append(size)
    total = sum(sizes)
    big = [i for i in range(1, len(sizes)) if sizes[i] > 0.12 * total]  # specks and loose strings are not pieces
    if len(big) < 2:
        return None
    best = max(big, key=lambda i: sizes[i])
    keep = np.kron(label == best, np.ones((k, k), bool))[:mask.shape[0], :mask.shape[1]]
    return mask & keep


def placement(mask, name=''):
    """Centre and usable width for the mark: the chest on a model, the shirt's centre of mass otherwise."""
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return dict(cx=w / 2, cy=h / 2, width=w * 0.4, kind='empty', box=(0, 0, w, h))
    y0, y1 = np.percentile(ys, [0.5, 99.5])
    x0, x1 = np.percentile(xs, [0.5, 99.5])
    bw, bh = x1 - x0, y1 - y0
    if mask.mean() > 0.8:  # a close-up: the fabric fills the frame, so the mark goes in the middle
        return dict(cx=w / 2, cy=h / 2, width=w * 0.4, kind='closeup', box=(0, 0, w, h))
    if bh / max(bw, 1) > 1.9 or PERSON_NAME.search(name):
        return torso(mask, y0, y1)
    # two pieces laid side by side (a tracksuit's top and pants, 2026-12-05): the mark goes on the larger piece, the
    # top, instead of the gap between them
    piece = side_by_side(mask)
    if piece is not None:
        return placement(piece, name)
    # flat garment; a kids set (shirt over shorts) keeps the mark on the shirt
    top = y0 + (0.62 if bh / max(bw, 1) > 1.12 else 1.0) * bh
    sel = ys <= top
    cy = ys[sel].mean()
    cx = xs[sel].mean()
    cy = min(cy, y0 + 0.42 * bh) if bh / max(bw, 1) > 1.12 else cy
    return dict(cx=cx, cy=cy, width=min(bw * 0.62, w * 0.42), kind='flat', box=(int(x0), int(y0), int(x1), int(y1)))


# ---------------------------------------------------------------- mark layers
def blend(base, colour, alpha):
    """base RGB float array, colour (3,), alpha HxW 0..1"""
    return base * (1 - alpha[..., None]) + np.array(colour, np.float32) * alpha[..., None]


def monogram_alpha(size_w, W, H, cx, cy, angle=0.0):
    scale = size_w / SW_W
    ss = 3  # supersample
    lay = Image.new('L', (W * ss, H * ss), 0)
    d = ImageDraw.Draw(lay)
    ox, oy = cx - SW_W * scale / 2, cy - SW_H * scale / 2
    for poly in SW_POLYS:
        d.polygon([((ox + x * scale) * ss, (oy + y * scale) * ss) for x, y in poly], fill=255)
    lay = lay.resize((W, H), Image.LANCZOS)
    if angle:
        lay = lay.rotate(angle, resample=Image.BICUBIC, center=(cx, cy))
    return np.asarray(lay, np.float32) / 255


def outline_from(alpha_fill, radius):
    """Soft dark ring around a fill: dilate, blur, subtract nothing (the fill is drawn over it)."""
    im = Image.fromarray((alpha_fill * 255).astype(np.uint8), 'L')
    ring = im.filter(ImageFilter.MaxFilter(radius * 2 + 1)).filter(ImageFilter.GaussianBlur(radius * 0.8))
    return np.asarray(ring, np.float32) / 255


def apply_mark(a, fill_alpha, fill_op, line_op, radius):
    ring = outline_from(fill_alpha, radius)
    a = blend(a, (13, 14, 17), np.clip(ring - fill_alpha, 0, 1) * line_op)  # outline only outside the fill
    a = blend(a, (255, 255, 255), fill_alpha * fill_op)
    return a


def tiled_text_alpha(W, H, text, font_px, angle, step_x, step_y, seed):
    """Tile 'text' over a rotated grid, return its alpha (and the alpha of a 1 px dark stroke)."""
    font = load_font(HEEBO, font_px)
    try:
        font.set_variation_by_axes([600])
    except Exception:
        pass
    D = int(math.hypot(W, H)) + step_x * 2
    lay = Image.new('L', (D, D), 0)
    stroke = Image.new('L', (D, D), 0)
    d, ds = ImageDraw.Draw(lay), ImageDraw.Draw(stroke)
    rng = np.random.default_rng(seed)
    off = int(rng.integers(0, step_x))
    for r, y in enumerate(range(0, D, step_y)):
        shift = off + (step_x // 2 if r % 2 else 0)
        for x in range(-step_x + shift, D, step_x):
            ds.text((x, y), text, font=font, fill=255, stroke_width=max(1, font_px // 14), stroke_fill=255)
            d.text((x, y), text, font=font, fill=255)
    lay = lay.rotate(angle, resample=Image.BICUBIC)
    stroke = stroke.rotate(angle, resample=Image.BICUBIC)
    l, t = (D - W) // 2, (D - H) // 2
    return (np.asarray(lay.crop((l, t, l + W, t + H)), np.float32) / 255,
            np.asarray(stroke.crop((l, t, l + W, t + H)), np.float32) / 255)


def wordmark_alpha(W, H, cx, cy, length, angle, text='SPORTWEAR'):
    font_px = 200
    font = load_font(ANTON, font_px)
    l, t, r, b = font.getbbox(text)
    font_px = int(font_px * length / (r - l))
    font = load_font(ANTON, font_px)
    l, t, r, b = font.getbbox(text)
    lay = Image.new('L', (W, H), 0)
    ImageDraw.Draw(lay).text((cx - (r - l) / 2 - l, cy - (b - t) / 2 - t), text, font=font, fill=255)
    lay = lay.rotate(angle, resample=Image.BICUBIC, center=(cx, cy))
    return np.asarray(lay, np.float32) / 255


# ---------------------------------------------------------------- variants
def jitter(seed):
    """Per-image jitter (position ±2.5% of the mark width, angle ±3°), seeded by the media id, so one
    template can't be subtracted from every photo."""
    rng = np.random.default_rng(seed)
    return rng.uniform(-0.025, 0.025, 2), rng.uniform(-3, 3)


def render(img, variant, seed=0, debug=False, name=''):
    img = img.convert('RGB')
    W, H = img.size
    a = np.asarray(img, np.float32)
    mask = garment_mask(img)
    p = placement(mask, name)
    (jx, jy), jang = jitter(seed)
    mono_w = max(min(p['width'], W * 0.45), W * 0.30 if p['kind'] != 'person' else W * 0.16)
    cx, cy = p['cx'] + jx * mono_w, p['cy'] + jy * mono_w
    r = max(2, int(W / 420))  # outline radius: 3 px at 1254
    out = a.copy()
    if variant in ('v1', 'v2'):
        fa = monogram_alpha(mono_w, W, H, cx, cy, angle=jang)
        out = apply_mark(out, fa, fill_op=0.22, line_op=0.22, radius=r)
    if variant == 'v2':
        clip = Image.fromarray(mask.astype(np.uint8) * 255).filter(ImageFilter.GaussianBlur(4))
        clip = np.asarray(clip, np.float32) / 255
        fpx = max(14, int(W / 52))
        ta, sa = tiled_text_alpha(W, H, 'sportwear.co.il', fpx, 30 + jang, int(fpx * 10.5), int(fpx * 3.4), seed)
        out = blend(out, (13, 14, 17), np.clip(sa - ta, 0, 1) * clip * 0.10)
        out = blend(out, (255, 255, 255), ta * clip * 0.10)
    if variant == 'v3':
        # the longest diagonal that stays on the garment: the garment's width on the mark's row and the
        # height of the shirt part bound it
        row = np.nonzero(mask[int(cy)])[0]
        w_row = (np.percentile(row, 97) - np.percentile(row, 3)) if len(row) else W * 0.5
        x0, y0, x1, y1 = p['box']
        h_avail = (y1 - y0) * (0.55 if p['kind'] == 'flat' else 1.0)
        ang = 28 + jang
        length = min(0.92 * w_row / math.cos(math.radians(ang)), 0.95 * h_avail / math.sin(math.radians(ang)), W * 0.8)
        fa = wordmark_alpha(W, H, cx, cy, length, ang)
        clip = Image.fromarray(mask.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(3))
        fa = fa * (np.asarray(clip, np.float32) / 255)
        out = apply_mark(out, fa, fill_op=0.18, line_op=0.20, radius=r)
    res = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    if debug:
        d = ImageDraw.Draw(res)
        d.rectangle(p['box'], outline=(255, 0, 0), width=3)
        d.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), outline=(255, 0, 0), width=3)
    return res, p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('src')
    ap.add_argument('out_dir')
    ap.add_argument('--variant', default='all')
    ap.add_argument('--seed', type=int, default=None)
    ap.add_argument('--debug', action='store_true')
    ap.add_argument('--name', default=None, help="the photo's file name in Shopify (model photos are recognised by it)")
    args = ap.parse_args()
    src = Path(args.src)
    seed = args.seed if args.seed is not None else int(hashlib.md5(src.name.encode()).hexdigest()[:8], 16)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    img = Image.open(src)
    for v in (['v1', 'v2', 'v3'] if args.variant == 'all' else [args.variant]):
        res, p = render(img, v, seed, args.debug, args.name or src.name)
        res.save(out / f'{src.stem}-{v}.jpg', quality=90)
        print(src.name, v, p['kind'], [round(x) for x in (p['cx'], p['cy'], p['width'])])


if __name__ == '__main__':
    main()
