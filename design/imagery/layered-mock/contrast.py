"""Contrast of the readable title and count on the layered banner mock (render.mjs writes the inputs).

For each screenshot: the banner without its text, and the glyph boxes of the h1 and the count. The background
under a box is taken at its 95th-percentile luminance (the lightest pixels the letters cross, not the average),
and compared with the text colour: the title #F4F5F7, the count the accent #C6FF3D. Text shadows are ignored, so
the figures are on the safe side. The target here is 4.5:1 for both (WCAG asks 3:1 for large text).

Usage: python3 design/imagery/layered-mock/contrast.py <out>/contrast
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

COLORS = {'title': '#F4F5F7', 'count': '#C6FF3D'}


def lum(rgb):
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return c @ np.array([0.2126, 0.7152, 0.0722])


def hex_rgb(h):
    return [int(h.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)]


def main():
    d = Path(sys.argv[1])
    rows, worst = [], 99.0
    for shot in json.loads((d / 'boxes.json').read_text()):
        img = np.asarray(Image.open(d / f"{shot['name']}-notext.png").convert('RGB'))
        s = shot['scale']
        line = [shot['name']]
        for part in ('title', 'count'):
            px = []
            for x0, y0, x1, y1 in shot[part]:
                box = img[max(0, int(y0 * s)):int(y1 * s), max(0, int(x0 * s)):int(x1 * s)]
                px.append(box.reshape(-1, 3))
            bg = np.percentile(lum(np.concatenate(px)), 95)
            ratio = (lum(hex_rgb(COLORS[part])) + 0.05) / (bg + 0.05)
            worst = min(worst, ratio)
            line.append(f'{part} {ratio:.1f}:1')
        rows.append('  '.join(line))
    print('\n'.join(rows))
    print(f'worst {worst:.1f}:1', 'PASS' if worst >= 4.5 else 'FAIL (target 4.5:1)')
    (d / 'contrast.txt').write_text('\n'.join(rows) + f'\nworst {worst:.2f}:1\n')


if __name__ == '__main__':
    main()
