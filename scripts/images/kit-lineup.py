"""Kit lineup banners: the collection banners built from the shirts the store sells (design/imagery/README.md,
"Kit lineup banners").

Each banner is a lineup of cut-out shirts on a background in the league's colours: the first shirt big in the
middle, the others stepping back and up to the sides, a soft shadow under each, a spotlight, grain and a faint
pitch, court or field pattern. No text, no logos but the shirts' own, no people. The shirts come from our own
studio photos (collector cards, or a product photo cut with recut-card.py), so crests and sponsors are exact.

The title sits at the bottom of the banner on the start side: right in Hebrew and Arabic, left in English, over
the same picture. So the lineup stays in the middle and both lower corners stay calm. Each banner has two
files: desktop 5:1 (sportwear.banner) and phone 12:5 (sportwear.banner_mobile), where the lineup is re-arranged
(fewer shirts, the side ones raised above the title), not cropped.

Usage:
  python3 scripts/images/kit-lineup.py design/imagery/kit-lineups.json <out_dir> [names...]
      [--cache DIR] [--teams] [--cutouts] [--sheet] [--guides]
  names     only these banners (default: all banners; --teams adds the team examples)
  --cutouts writes <out_dir>/cutouts/<key>.png and a sheet of every cut-out on the dark card colour at full size
  --sheet   writes <out_dir>/contact-sheet.jpg (every banner, desktop and phone)
  --guides  also writes <name>-guides.jpg with the title areas measured on the live store drawn in
  --plain   also writes <name>-plain-desktop.jpg / -mobile.jpg: the background alone, for team pages, which
            borrow their league's banner and draw their own collector card on it
  --layers  also writes the layered version (design/imagery/layered-mock/): <name>-shirts-desktop.png and
            -mobile.png, the lineup alone on a transparent background (shirts and their shadows, no floor), and
            <name>-bg-desktop.jpg / -mobile.jpg, the background alone without the floor. The theme stacks
            background, the giant title, then the shirts, and draws its own scrim under the readable title.
            The phone layer is 16:9 (LAYERED below), arranged for the giant word and the title on the floor.
            An AI atmosphere picture of the same size can replace the -bg file; the shirts stay ours.

Needs curl (downloads through the environment's proxy), Pillow, numpy and OpenCV (for recut-card.py).
Downloads and cut-outs are cached in --cache (default ~/.cache/sportwear/kit-lineup).
"""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CARDS = REPO / 'design/imagery/collector-cards.json'
FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'

# The title area on the live collection page (the longest titles, measured with Playwright on 2026-11-28), as
# fractions of the banner: x0, y0, x1, y1. The start side is the right in Hebrew and Arabic, the left in English.
# The layered version (--layers): its own sizes and arrangements. The desktop file keeps the banner's 5:1, with
# the shirts a little smaller so the giant title rows show around them; the phone file is 16:9 (about 200 px
# tall on a phone, so the first row of products shows on the first screen; owner 28.11), three shirts ending at
# 74% of the height: the giant word runs behind their tops and the readable title sits on the floor below them,
# so its scrim never greys a shirt.
# A config's "layered": {"output": ..., "layouts": ...} overrides these.
LAYERED = {
    'output': {'desktop': [3072, 614], 'mobile': [1440, 810]},
    'layouts': {
        'desktop': {'front_height': 0.8, 'decay': 0.86, 'bottom': 0.99, 'rise': 0.07, 'step': 0.1, 'tilt': 5,
                    'shade': 0.09},
        'mobile': {'front_height': 0.62, 'decay': 0.8, 'bottom': 0.74, 'rise': 0.08, 'step': 0.22, 'tilt': 6,
                   'shade': 0.1},
    },
}

TITLE_ZONES = {
    'desktop': {'rtl': (0.70, 0.55, 0.975, 0.90), 'ltr': (0.025, 0.55, 0.30, 0.90)},
    'mobile': {'rtl': (0.40, 0.42, 0.95, 0.90), 'ltr': (0.05, 0.42, 0.60, 0.90)},
}


def hex_rgb(h):
    h = h.lstrip('#')
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)


def curl(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(dest.suffix + '.part')
    subprocess.run(['curl', '-sSfL', '--retry', '3', '-o', str(tmp), url], check=True)
    tmp.rename(dest)
    return dest


class Sources:
    """Finds and caches the cut-out of each item."""

    def __init__(self, cfg, cache):
        self.cfg = cfg
        self.cache = Path(cache).expanduser()
        self.cards = {c['collection']: c for c in json.loads(CARDS.read_text())['cards']}

    def key(self, item):
        if 'card' in item:
            return 'card-' + item['card']
        return 'product-' + item['product'] + '-' + item.get('image', 'auto') + '-' + item['cut'].replace(' ', '_')

    def product(self, handle):
        path = curl(f"{self.cfg['store']}/products/{handle}.json", self.cache / 'products' / f'{handle}.json')
        return json.loads(path.read_text())['product']

    def pick_image(self, product, want):
        names = [(img['src'].split('?')[0], img['src'].split('?')[0].rsplit('/', 1)[-1]) for img in product['images']]
        if want:
            for src, name in names:
                if name.rsplit('.', 1)[0] == want:
                    return src, name
            raise SystemExit(f"{product['handle']}: no photo named {want} (has {[n for _, n in names]})")
        skip = ('model', 'wear', 'ai-', '-ai', 'on-model', 'back', 'detail', 'gallery')
        for src, name in names:
            if not any(s in name for s in skip):
                return src, name
        raise SystemExit(f"{product['handle']}: no flat studio photo among {[n for _, n in names]}")

    def cutout(self, item):
        out = self.cache / 'cutouts' / f'{self.key(item)}.png'
        if not out.exists():
            if 'card' in item:
                card = self.cards.get(item['card'])
                if not card:
                    raise SystemExit(f"no collector card for {item['card']} in collector-cards.json")
                curl(self.cfg['files_cdn'] + card['file'], out)
            else:
                product = self.product(item['product'])
                src, name = self.pick_image(product, item.get('image'))
                photo = curl(src, self.cache / 'photos' / name)
                mode, cut, erode = item['cut'].split()
                out.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([sys.executable, str(HERE / 'recut-card.py'), str(photo), str(out), mode, cut, erode],
                               check=True, stdout=subprocess.DEVNULL)
        im = Image.open(out).convert('RGBA')
        box = im.getchannel('A').point(lambda a: 255 if a > 8 else 0).getbbox()
        return im.crop(box)


# ---------------------------------------------------------------- background

def gradient(w, h, stops, angle=18):
    """A diagonal gradient through the palette's stops (left to right, tilted)."""
    stops = [hex_rgb(s) for s in stops]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    a = math.radians(angle)
    t = (xx / w) * math.cos(a) + (yy / h) * math.sin(a) * (h / w) * 4
    t = (t - t.min()) / (t.max() - t.min())
    seg = t * (len(stops) - 1)
    i = np.clip(seg.astype(int), 0, len(stops) - 2)
    f = (seg - i)[..., None]
    lo = np.stack(stops)[i]
    hi = np.stack(stops)[i + 1]
    f = f * f * (3 - 2 * f)
    return lo * (1 - f) + hi * f


def radial(w, h, cx, cy, rx, ry):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = ((xx - cx * w) / (rx * w)) ** 2 + ((yy - cy * h) / (ry * h)) ** 2
    return np.exp(-d * 1.6)


def screen(base, color, amount):
    c = hex_rgb(color) / 255.0
    b = base / 255.0
    out = 1 - (1 - b) * (1 - c * amount[..., None])
    return out * 255.0


def pattern_layer(w, h, kind, seed):
    """Line art at 2x, returned as an alpha mask (0-1) at w x h."""
    s = 2
    W, H = w * s, h * s
    im = Image.new('L', (W, H), 0)
    d = ImageDraw.Draw(im)
    lw = max(2, int(H * 0.008))
    cx, cy = W / 2, H * 0.5
    if kind == 'pitch':
        # halfway line, centre circle and spot, the touchlines, and the penalty areas towards the sides
        d.line([(cx, 0), (cx, H)], fill=255, width=lw)
        r = H * 0.42
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=255, width=lw)
        d.ellipse([cx - lw * 2, cy - lw * 2, cx + lw * 2, cy + lw * 2], fill=255)
        d.line([(0, H * 0.06), (W, H * 0.06)], fill=255, width=lw)
        d.line([(0, H * 0.94), (W, H * 0.94)], fill=255, width=lw)
        half = W / 2
        for side in (-1, 1):
            goal = cx + side * min(half * 0.98, H * 2.6)
            box_d, box_h = H * 0.85, H * 0.80
            six_d, six_h = H * 0.30, H * 0.40
            for depth, height in ((box_d, box_h), (six_d, six_h)):
                x2 = goal - side * depth
                d.line([(goal, cy - height / 2), (x2, cy - height / 2), (x2, cy + height / 2), (goal, cy + height / 2)],
                       fill=255, width=lw)
            ar = H * 0.30
            ax = goal - side * H * 0.58
            box = [ax - ar, cy - ar, ax + ar, cy + ar]
            d.arc(box, 128 if side > 0 else -52, 232 if side > 0 else 52, fill=255, width=lw)
    elif kind == 'court':
        d.line([(cx, 0), (cx, H)], fill=255, width=lw)
        for r in (H * 0.22, H * 0.40):
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=255, width=lw)
        half = W / 2
        for side in (-1, 1):
            base = cx + side * min(half * 0.98, H * 2.9)
            key_d, key_h = H * 0.95, H * 0.42
            kx = base - side * key_d
            d.line([(base, cy - key_h / 2), (kx, cy - key_h / 2), (kx, cy + key_h / 2), (base, cy + key_h / 2)],
                   fill=255, width=lw)
            fr = key_h / 2
            d.arc([kx - fr, cy - fr, kx + fr, cy + fr], 90 if side > 0 else -90, 270 if side > 0 else 90,
                  fill=255, width=lw)
            tr = H * 1.35
            hx = base - side * H * 0.27
            d.arc([hx - tr, cy - tr, hx + tr, cy + tr], 112 if side > 0 else -68, 248 if side > 0 else 68,
                  fill=255, width=lw)
        d.line([(0, H * 0.04), (W, H * 0.04)], fill=255, width=lw)
        d.line([(0, H * 0.96), (W, H * 0.96)], fill=255, width=lw)
    elif kind == 'yards':
        step = H * 0.55
        n = int(W / step) + 2
        x0 = cx - (n // 2) * step
        for k in range(n + 1):
            x = x0 + k * step
            d.line([(x, 0), (x, H)], fill=255, width=lw if k % 2 == 0 else max(1, lw // 2))
            for j in range(1, 5):
                xx = x + j * step / 5
                for yh in (H * 0.36, H * 0.64):
                    d.line([(xx, yh - H * 0.03), (xx, yh + H * 0.03)], fill=255, width=max(1, lw // 2))
    elif kind == 'confetti':
        rng = np.random.default_rng(seed)
        for _ in range(int(W / H * 26)):
            x, y = rng.uniform(0, W), rng.uniform(0, H)
            r = rng.uniform(H * 0.006, H * 0.018)
            if rng.random() < 0.5:
                d.ellipse([x - r, y - r, x + r, y + r], fill=255)
            else:
                a = rng.uniform(0, math.pi)
                dx, dy = math.cos(a) * r * 2.2, math.sin(a) * r * 2.2
                d.line([(x - dx, y - dy), (x + dx, y + dy)], fill=255, width=max(2, int(r * 0.9)))
    elif kind == 'rays':
        for k in range(-9, 10):
            a = math.radians(90 + k * 9)
            d.line([(cx, -H * 0.4), (cx + math.cos(a) * W, -H * 0.4 + math.sin(a) * W)], fill=255, width=lw)
    im = im.resize((w, h), Image.LANCZOS)
    return np.asarray(im, dtype=np.float32) / 255.0


def background(w, h, pal, seed=7):
    img = gradient(w, h, pal['stops'])
    # the spotlight behind the lineup, and a second light low at both sides
    glow_rx = 0.34 if w / h > 3 else 0.42
    img = screen(img, pal['glow'], radial(w, h, 0.5, 0.28, glow_rx, 0.9) * pal.get('glow_strength', 0.45))
    if pal.get('accent'):
        acc = radial(w, h, 0.12, 1.05, 0.22, 0.7) + radial(w, h, 0.88, 1.05, 0.22, 0.7)
        img = screen(img, pal['accent'], np.clip(acc, 0, 1) * pal.get('accent_strength', 0.15))
    if pal.get('pattern'):
        mask = pattern_layer(w, h, pal['pattern'], seed)
        # the pattern fades out at the far sides and under the spotlight's edge
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        fade = 1 - np.clip((np.abs(xx / w - 0.5) - 0.36) / 0.14, 0, 1) * 0.6
        a = (mask * pal.get('pattern_alpha', 0.08) * fade)[..., None]
        img = img * (1 - a) + hex_rgb(pal.get('pattern_color', '#FFFFFF')) * a
    if pal.get('tone') == 'sepia':
        lum = img @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        sep = np.stack([lum * 1.07 + 12, lum * 0.88 + 6, lum * 0.66], axis=-1)
        img = img * 0.35 + sep * 0.65
    # vignette: darker towards the corners
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    v = ((xx / w - 0.5) * 2) ** 2 * 0.35 + ((yy / h - 0.45) * 2) ** 2 * 0.25
    img = img * (1 - np.clip(v, 0, 1) * 0.55)[..., None]
    return np.clip(img, 0, 255)


def add_grain(img, amount, seed=3):
    rng = np.random.default_rng(seed)
    h, w = img.shape[:2]
    small = rng.normal(0, 1, (h // 2 + 1, w // 2 + 1)).astype(np.float32)
    noise = np.asarray(Image.fromarray(((small * 40) + 128).clip(0, 255).astype('uint8')).resize((w, h), Image.BILINEAR),
                       dtype=np.float32) - 128
    fine = rng.normal(0, 1, (h, w)).astype(np.float32) * 40
    n = (noise * 0.6 + fine * 0.4) / 40
    return np.clip(img + n[..., None] * 255 * amount * 0.35, 0, 255)


# ---------------------------------------------------------------- lineup

def slots(n, w, h, lay):
    """Position, size and tilt of each shirt: the middle one big and low, the others back and up to the sides.
    Returns slots in item order (priority first), each with its depth r."""
    offsets = [i - (n - 1) / 2 for i in range(n)]
    # priority order: the middle first, then alternating right / left (right first: Hebrew reads from the right)
    order = sorted(range(n), key=lambda i: (abs(offsets[i]), -offsets[i]))
    out = []
    for i in order:
        o = offsets[i]
        r = abs(o)
        height = h * lay['front_height'] * lay['decay'] ** r
        bottom = h * (lay['bottom'] - lay['rise'] * r)
        out.append({
            'cx': w / 2 + o * lay['step'] * w,
            'bottom': bottom,
            'height': height,
            'angle': -math.copysign(lay['tilt'] * r, o) if o else 0.0,
            'r': r,
        })
    return out


def place(canvas, shirt, slot, lay, h):
    sw, sh = shirt.size
    target_h = slot['height']
    scale = target_h / sh
    if sw * scale > target_h * 1.12:  # shorts and wide shirts: limit the width instead
        scale = target_h * 1.12 / sw
    im = shirt.resize((max(1, int(sw * scale)), max(1, int(sh * scale))), Image.LANCZOS)
    # the back shirts a little darker
    shade = 1 - lay['shade'] * slot['r']
    if shade < 1:
        rgb = np.asarray(im.convert('RGB'), dtype=np.float32) * shade
        im = Image.merge('RGBA', (*Image.fromarray(rgb.astype('uint8')).split(), im.getchannel('A')))
    im = im.rotate(slot['angle'], resample=Image.BICUBIC, expand=True)
    x = int(slot['cx'] - im.width / 2)
    y = int(slot['bottom'] - im.height)
    # soft shadow: a wide one and a tighter one, offset down
    alpha = im.getchannel('A')
    for blur, dy, opacity in ((h * 0.06, h * 0.045, 0.7), (h * 0.014, h * 0.014, 0.55)):
        pad = int(blur * 3)
        sh_a = Image.new('L', (im.width + 2 * pad, im.height + 2 * pad), 0)
        sh_a.paste(alpha, (pad, pad))
        sh_a = sh_a.filter(ImageFilter.GaussianBlur(blur)).point(lambda a: int(a * opacity))
        black = Image.new('RGBA', sh_a.size, (0, 0, 0, 255))
        black.putalpha(sh_a)
        paste_clipped(canvas, black, x - pad, y - pad + int(dy))
    paste_clipped(canvas, im, x, y)


def paste_clipped(canvas, im, x, y):
    layer = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    layer.paste(im, (x, y), im)
    canvas.alpha_composite(layer)


def render(cfg, banner, sources, size_name, guides=False, plain=False, layers=False):
    """The banner as one picture, or with layers=True the pair (shirts RGBA on transparent, background RGB)."""
    if layers:
        lcfg = cfg.get('layered', {})
        w, h = lcfg.get('output', LAYERED['output'])[size_name]
        lay = dict(lcfg.get('layouts', LAYERED['layouts'])[size_name],
                   **banner.get('layered_layout', {}).get(size_name, {}))
    else:
        w, h = cfg['output'][size_name]
        lay = dict(cfg['layouts'][size_name], **banner.get('layout', {}).get(size_name, {}))
    pal = cfg['palettes'][banner.get('palette', banner['name'])]
    kits = banner['kits']
    if size_name == 'mobile':
        idx = banner.get('mobile', list(range(min(3, len(kits)))))
        kits = [kits[i] for i in idx]
    if plain:
        kits = []
    n = len(kits)
    if size_name == 'desktop' and 0 < n <= 4:
        lay['step'] = lay['step'] * (1.15 if n == 4 else 1.35)
    if size_name == 'mobile' and n == 2 and not layers:
        lay['step'], lay['rise'], lay['decay'] = 0.16, 0.12, 0.86
    bg = add_grain(background(w, h, pal), pal.get('grain', 0.05))
    if layers:
        canvas = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    else:
        canvas = Image.fromarray(bg.astype('uint8')).convert('RGBA')
    placed = list(zip(kits, slots(n, w, h, lay)))
    # the back row first; at the same depth the higher priority comes last, on top
    order = sorted(range(n), key=lambda i: (-placed[i][1]['r'], -i))
    for kit, slot in (placed[i] for i in order):
        place(canvas, sources.cutout(kit), slot, lay, h)
    if layers:
        # the same whisper of grain on the shirts as in the flat banner, alpha untouched; no floor and no dim:
        # the theme's scrim darkens what sits under the readable title
        rgb = add_grain(np.asarray(canvas.convert('RGB'), dtype=np.float32), 0.015, seed=11).astype('uint8')
        shirts = Image.merge('RGBA', (*Image.fromarray(rgb).split(), canvas.getchannel('A')))
        return shirts, Image.fromarray(bg.astype('uint8'))
    out = canvas.convert('RGB')
    # a floor: the lower part darkens, shirts included, so the white title reads over a white shirt too
    # (long titles in Arabic and English run across the phone banner)
    fs, fd = lay.get('floor_start', 0.5), lay.get('floor_dark', 0.35)
    ramp = np.clip((np.arange(h, dtype=np.float32) / h - fs) / (1 - fs), 0, 1) ** 1.2
    # and the phone banner is a little darker all over: its long titles (Arabic, English) run across the shirts
    shade = ((1 - fd * ramp) * (1 - lay.get('dim', 0)))[:, None, None]
    out = Image.fromarray((np.asarray(out, dtype=np.float32) * shade).astype('uint8'))
    # a whisper of grain over everything, so the shirts sit in the same picture
    out = Image.fromarray(add_grain(np.asarray(out, dtype=np.float32), 0.015, seed=11).astype('uint8'))
    guide = None
    if guides:
        guide = out.copy()
        d = ImageDraw.Draw(guide)
        for side, color in (('rtl', (255, 60, 60)), ('ltr', (60, 200, 255))):
            x0, y0, x1, y1 = TITLE_ZONES[size_name][side]
            d.rectangle([x0 * w, y0 * h, x1 * w, y1 * h], outline=color, width=max(3, h // 150))
    return out, guide


def contact_sheet(out_dir, names, path):
    font = ImageFont.truetype(FONT, 28)
    dw, dh = 1536, 307
    mw, mh = 737, 307
    pad, label = 24, 44
    rows = len(names)
    sheet = Image.new('RGB', (pad * 3 + dw + mw, pad + rows * (dh + label + pad)), (13, 14, 17))
    d = ImageDraw.Draw(sheet)
    for k, name in enumerate(names):
        y = pad + k * (dh + label + pad)
        d.text((pad, y), name, font=font, fill=(244, 245, 247))
        d.text((pad * 2 + dw, y), 'phone 12:5', font=font, fill=(167, 173, 184))
        desk = Image.open(out_dir / f'{name}-desktop.jpg').resize((dw, dh), Image.LANCZOS)
        mob = Image.open(out_dir / f'{name}-mobile.jpg').resize((mw, mh), Image.LANCZOS)
        sheet.paste(desk, (pad, y + label))
        sheet.paste(mob, (pad * 2 + dw, y + label))
    sheet.save(path, quality=85, optimize=True)


def cutout_sheet(cfg, banners, sources, out_dir):
    seen = {}
    for b in banners:
        for kit in b['kits']:
            seen.setdefault(sources.key(kit), kit)
    cdir = out_dir / 'cutouts'
    cdir.mkdir(parents=True, exist_ok=True)
    tiles = []
    for key, kit in seen.items():
        im = sources.cutout(kit)
        im.save(cdir / f'{key}.png')
        tile = Image.new('RGBA', (im.width + 40, im.height + 40), (13, 14, 17, 255))
        tile.alpha_composite(im, (20, 20))
        tiles.append((key, tile.convert('RGB')))
    font = ImageFont.truetype(FONT, 22)
    cell = 460
    cols = 6
    rows = math.ceil(len(tiles) / cols)
    sheet = Image.new('RGB', (cols * cell, rows * (cell + 34)), (13, 14, 17))
    d = ImageDraw.Draw(sheet)
    for k, (key, tile) in enumerate(tiles):
        tile.thumbnail((cell - 20, cell - 20))
        x, y = (k % cols) * cell, (k // cols) * (cell + 34)
        sheet.paste(tile, (x + 10, y + 10))
        d.text((x + 10, y + cell - 4), key[:40], font=font, fill=(167, 173, 184))
    sheet.save(out_dir / 'cutouts-sheet.jpg', quality=85)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('config')
    ap.add_argument('out_dir')
    ap.add_argument('names', nargs='*')
    ap.add_argument('--cache', default='~/.cache/sportwear/kit-lineup')
    ap.add_argument('--teams', action='store_true', help='also render the team examples')
    ap.add_argument('--cutouts', action='store_true')
    ap.add_argument('--sheet', action='store_true')
    ap.add_argument('--guides', action='store_true')
    ap.add_argument('--plain', action='store_true')
    ap.add_argument('--layers', action='store_true', help='also write the shirts layer (PNG) and the background')
    args = ap.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    banners = list(cfg['banners'])
    if args.teams or any(n.startswith('team-') for n in args.names):
        banners += cfg.get('team_examples', [])
    if args.names:
        banners = [b for b in banners if b['name'] in args.names]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sources = Sources(cfg, args.cache)
    if args.cutouts:
        cutout_sheet(cfg, banners, sources, out_dir)
    q = cfg['output'].get('quality', 82)
    for b in banners:
        for size_name in ('desktop', 'mobile'):
            img, guide = render(cfg, b, sources, size_name, args.guides)
            img.save(out_dir / f"{b['name']}-{size_name}.jpg", quality=q, optimize=True, progressive=True)
            if guide is not None:
                gdir = out_dir / 'guides'
                gdir.mkdir(exist_ok=True)
                guide.save(gdir / f"{b['name']}-{size_name}-guides.jpg", quality=80)
            if args.plain and not b['name'].startswith('team-'):
                img, _ = render(cfg, b, sources, size_name, plain=True)
                img.save(out_dir / f"{b['name']}-plain-{size_name}.jpg", quality=q, optimize=True, progressive=True)
            if args.layers:
                shirts, bg = render(cfg, b, sources, size_name, layers=True)
                shirts.save(out_dir / f"{b['name']}-shirts-{size_name}.png", optimize=True)
                bg.save(out_dir / f"{b['name']}-bg-{size_name}.jpg", quality=q, optimize=True, progressive=True)
        print(b['name'], 'ok')
    if args.sheet:
        contact_sheet(out_dir, [b['name'] for b in banners], out_dir / 'contact-sheet.jpg')


if __name__ == '__main__':
    main()
