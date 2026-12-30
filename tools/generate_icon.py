#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate the AiControl icon (isometric Minecraft cube + glowing AI neural core).

Outputs:
  src/main/resources/assets/aicontrol/icon.png  (128x128, Fabric mod icon)
  assets/icon.png                               (256x256, README / Web UI)
"""
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
S = 512  # supersampling canvas

def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))

def background():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    px = img.load()
    cx = cy = S / 2
    for y in range(S):
        for x in range(S):
            d = math.hypot(x - cx, y - cy) / (S * 0.72)
            t = min(1.0, max(0.0, (x + y) / (2 * S)))
            base = lerp((11, 17, 29), (24, 36, 58), t)
            glow = max(0.0, 1.0 - d) ** 2
            r = min(255, int(base[0] + 18 * glow))
            g = min(255, int(base[1] + 48 * glow))
            b = min(255, int(base[2] + 52 * glow))
            px[x, y] = (r, g, b, 255)
    return img

def rounded_border(img):
    draw = ImageDraw.Draw(img)
    m = 18
    draw.rounded_rectangle((m, m, S - m, S - m), radius=64,
                           outline=(56, 217, 169, 180), width=5)
    draw.rounded_rectangle((m + 11, m + 11, S - m - 11, S - m - 11), radius=54,
                           outline=(90, 169, 255, 65), width=2)
    # Corner pixel accents
    for (x, y) in [(54, 54), (S - 54, 54), (54, S - 54), (S - 54, S - 54)]:
        draw.rounded_rectangle((x - 7, y - 7, x + 7, y + 7), radius=3,
                               fill=(56, 217, 169, 230))

def circuit_traces(img):
    draw = ImageDraw.Draw(img)
    traces = [
        ([(256, 60), (256, 104), (256, 128)], (56, 217, 169, 150)),
        ([(256, 452), (256, 408), (256, 384)], (90, 169, 255, 140)),
        ([(60, 256), (104, 256), (128, 256)], (90, 169, 255, 140)),
        ([(452, 256), (408, 256), (384, 256)], (56, 217, 169, 150)),
        ([(96, 96), (132, 132), (156, 156)], (56, 217, 169, 90)),
        ([(416, 416), (380, 380), (356, 356)], (90, 169, 255, 90)),
    ]
    for pts, color in traces:
        draw.line(pts, fill=color, width=4, joint="curve")
        ex, ey = pts[0]
        draw.ellipse((ex - 6, ey - 6, ex + 6, ey + 6), fill=color)

def iso_grid(draw, poly, u, v, color):
    """Draw subtle isometric tile lines inside a rhombus face."""
    p0, p1, p2, p3 = poly  # top, right, bottom, left
    for i in range(1, 4):
        t = i / 4.0
        a = (p0[0] + (p3[0] - p0[0]) * t, p0[1] + (p3[1] - p0[1]) * t)
        b = (p1[0] + (p2[0] - p1[0]) * t, p1[1] + (p2[1] - p1[1]) * t)
        draw.line([a, b], fill=color, width=2)
        c = (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)
        d = (p3[0] + (p2[0] - p3[0]) * t, p3[1] + (p2[1] - p3[1]) * t)
        draw.line([c, d], fill=color, width=2)

def cube(img):
    top =    [(256, 122), (368, 184), (256, 246), (144, 184)]
    left =   [(144, 184), (256, 246), (256, 370), (144, 308)]
    right =  [(256, 246), (368, 184), (368, 308), (256, 370)]

    # Soft drop shadow
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(x, y + 16) for x, y in left + right[2:]], fill=(0, 0, 0, 120))
    sh = sh.filter(ImageFilter.GaussianBlur(22))
    img.alpha_composite(sh)

    d = ImageDraw.Draw(img)
    d.polygon(left,  fill=(22, 118, 106, 255), outline=(84, 224, 190, 230))
    d.polygon(right, fill=(25, 74, 128, 255), outline=(90, 169, 255, 220))
    d.polygon(top,   fill=(54, 206, 166, 255), outline=(160, 255, 224, 255))
    iso_grid(d, top,   1, 1, (28, 150, 128, 120))
    iso_grid(d, left,  1, 1, (12, 78, 74, 130))
    iso_grid(d, right, 1, 1, (15, 52, 96, 140))
    d.line([(256, 246), (256, 370)], fill=(180, 255, 230, 160), width=3)

def neural_core(img):
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    cx, cy = 256, 184
    nodes = [(cx, cy - 34), (cx + 44, cy), (cx, cy + 34), (cx - 44, cy)]
    for nx, ny in nodes:
        g.line([(cx, cy), (nx, ny)], fill=(220, 255, 245, 230), width=7)
        g.ellipse((nx - 11, ny - 11, nx + 11, ny + 11), fill=(235, 255, 248, 255))
    g.polygon([(cx, cy - 22), (cx + 26, cy), (cx, cy + 22), (cx - 26, cy)],
              fill=(255, 255, 255, 255))
    glow = glow.filter(ImageFilter.GaussianBlur(14))
    img.alpha_composite(glow)

    d = ImageDraw.Draw(img)
    for nx, ny in nodes:
        d.line([(cx, cy), (nx, ny)], fill=(232, 255, 247, 255), width=4)
        d.ellipse((nx - 8, ny - 8, nx + 8, ny + 8),
                  fill=(255, 255, 255, 255), outline=(24, 160, 132, 255), width=2)
    d.polygon([(cx, cy - 19), (cx + 22, cy), (cx, cy + 19), (cx - 22, cy)],
              fill=(245, 255, 250, 255), outline=(56, 217, 169, 255))
    d.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=(56, 217, 169, 255))

def build():
    img = background()
    rounded_border(img)
    circuit_traces(img)
    cube(img)
    neural_core(img)

    out_mod = ROOT / "src/main/resources/assets/aicontrol/icon.png"
    out_asset = ROOT / "assets/icon.png"
    out_mod.parent.mkdir(parents=True, exist_ok=True)
    out_asset.parent.mkdir(parents=True, exist_ok=True)
    img.resize((128, 128), Image.Resampling.LANCZOS).save(out_mod, optimize=True)
    img.resize((256, 256), Image.Resampling.LANCZOS).save(out_asset, optimize=True)
    print("WROTE", out_mod, out_mod.stat().st_size, "bytes")
    print("WROTE", out_asset, out_asset.stat().st_size, "bytes")

if __name__ == "__main__":
    build()
