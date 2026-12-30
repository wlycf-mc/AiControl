#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate submission-ready artwork for the MC wiki (mcmod.cn).

Outputs (build/mcmod/):
  AiControl-cover-240x150.png   百科条目封面（官方标准尺寸）
  AiControl-cover-960x600.png   同构图高清版
  AiControl-icon-128.png        正方形图标（无外框，列表/资料用）
  AiControl-icon-64.png         正方形小图标
  AiControl-icon-256.png        正方形大图标
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "mcmod"

FONT_DIR = Path("C:/Windows/Fonts")
FONT_EN = FONT_DIR / "arialbd.ttf"
FONT_CN = FONT_DIR / "msyhbd.ttc"

# palette
INK_TOP = (10, 16, 28)
INK_BOTTOM = (23, 35, 56)
CYAN = (56, 217, 169)
CYAN_BRIGHT = (150, 255, 224)
BLUE = (90, 169, 255)
BLUE_DEEP = (25, 74, 128)
TEAL_DEEP = (22, 118, 106)
TEAL_TOP = (54, 206, 166)
WHITE = (245, 255, 252)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def vertical_gradient(w, h, top, bottom):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        c = lerp(top, bottom, t)
        for x in range(w):
            px[x, y] = (c[0], c[1], c[2], 255)
    return img


def radial_glow(w, h, cx, cy, radius, color, strength=1.0):
    """Soft additive-ish glow blob."""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = layer.load()
    for y in range(h):
        for x in range(w):
            d = math.hypot(x - cx, y - cy) / radius
            if d < 1.0:
                a = int(strength * (1.0 - d) ** 2 * 255)
                px[x, y] = (color[0], color[1], color[2], a)
    return layer.filter(ImageFilter.GaussianBlur(radius * 0.12))


def iso_horizon(draw, w, h, color, alpha=22):
    """Faint isometric ground grid, confined to the lower-right stage."""
    step = max(24, w // 14)
    origin_y = int(h * 1.18)
    ymin = int(h * 0.74)
    x_start = int(w * 0.38)
    span = h * 1.1
    t_max = max(0.0, (origin_y - ymin) / span)
    for k in range(-8, 20):
        x = k * step
        for sign in (1, -1):
            draw.line([(x, origin_y), (x + sign * span * t_max, origin_y - span * t_max)],
                      fill=color + (alpha,), width=1)
    j = 0
    while True:
        y = origin_y - j * step * 1.15
        if y < ymin:
            break
        t = (y - ymin) / (origin_y - ymin)
        draw.line([(x_start, y), (w, y)], fill=color + (int(alpha * t),), width=1)
        j += 1


def draw_cube(img, cx, cy, hw, hh, vh, shadow=True):
    """Isometric Minecraft-style cube."""
    top = [(cx, cy - hh), (cx + hw, cy), (cx, cy + hh), (cx - hw, cy)]
    left = [(cx - hw, cy), (cx, cy + hh), (cx, cy + hh + vh), (cx - hw, cy + vh)]
    right = [(cx, cy + hh), (cx + hw, cy), (cx + hw, cy + vh), (cx, cy + hh + vh)]

    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).polygon(
            [(x, y + vh * 0.13) for x, y in left + right[2:]], fill=(0, 0, 0, 130))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(hw * 0.18)))

    d = ImageDraw.Draw(img)
    d.polygon(left, fill=TEAL_DEEP + (255,), outline=(84, 224, 190, 230))
    d.polygon(right, fill=BLUE_DEEP + (255,), outline=(90, 169, 255, 220))
    d.polygon(top, fill=TEAL_TOP + (255,), outline=(160, 255, 224, 255))

    # tile seams on each face
    for i in range(1, 4):
        t = i / 4.0
        a = (top[0][0] + (top[3][0] - top[0][0]) * t, top[0][1] + (top[3][1] - top[0][1]) * t)
        b = (top[1][0] + (top[2][0] - top[1][0]) * t, top[1][1] + (top[2][1] - top[1][1]) * t)
        d.line([a, b], fill=(28, 150, 128, 120), width=max(1, hw // 56))
        c = (top[0][0] + (top[1][0] - top[0][0]) * t, top[0][1] + (top[1][1] - top[0][1]) * t)
        e = (top[3][0] + (top[2][0] - top[3][0]) * t, top[3][1] + (top[2][1] - top[3][1]) * t)
        d.line([c, e], fill=(28, 150, 128, 120), width=max(1, hw // 56))

        a2 = (left[0][0] + (left[1][0] - left[0][0]) * t, left[0][1] + (left[1][1] - left[0][1]) * t)
        b2 = (left[0][0] + (left[3][0] - left[0][0]) * t, left[0][1] + (left[3][1] - left[0][1]) * t)
        d.line([a2, b2], fill=(12, 78, 74, 130), width=max(1, hw // 56))
        a3 = (right[1][0] + (right[2][0] - right[1][0]) * t, right[1][1] + (right[2][1] - right[1][1]) * t)
        b3 = (right[0][0] + (right[3][0] - right[0][0]) * t, right[0][1] + (right[3][1] - right[0][1]) * t)
        d.line([a3, b3], fill=(15, 52, 96, 140), width=max(1, hw // 56))

    d.line([(cx, cy + hh), (cx, cy + hh + vh)], fill=(180, 255, 230, 160), width=max(1, hw // 40))


def draw_core(img, cx, cy, r, glow=True):
    """Glowing AI neural core sitting on the cube's top face."""
    if glow:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        g = ImageDraw.Draw(layer)
        nodes = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
        for nx, ny in nodes:
            g.line([(cx, cy), (nx, ny)], fill=(220, 255, 245, 230), width=max(2, r // 6))
            g.ellipse((nx - r * 0.32, ny - r * 0.32, nx + r * 0.32, ny + r * 0.32),
                      fill=(235, 255, 248, 255))
        g.polygon([(cx, cy - r * 0.65), (cx + r * 0.62, cy), (cx, cy + r * 0.65), (cx - r * 0.62, cy)],
                  fill=(255, 255, 255, 255))
        img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(r * 0.42)))

    d = ImageDraw.Draw(img)
    nodes = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
    for nx, ny in nodes:
        d.line([(cx, cy), (nx, ny)], fill=(232, 255, 247, 255), width=max(2, r // 11))
        d.ellipse((nx - r * 0.23, ny - r * 0.23, nx + r * 0.23, ny + r * 0.23),
                  fill=(255, 255, 255, 255), outline=(24, 160, 132, 255), width=max(1, r // 26))
    d.polygon([(cx, cy - r * 0.56), (cx + r * 0.51, cy), (cx, cy + r * 0.56), (cx - r * 0.51, cy)],
              fill=(245, 255, 250, 255), outline=CYAN + (255,))
    d.ellipse((cx - r * 0.17, cy - r * 0.17, cx + r * 0.17, cy + r * 0.17), fill=CYAN + (255,))


def glow_text(img, xy, text, font, color, glow_color, glow_radius, anchor="la"):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, text, font=font, fill=glow_color, anchor=anchor)
    img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(glow_radius)))
    ImageDraw.Draw(img).text(xy, text, font=font, fill=color, anchor=anchor)


def build_cover(w, h):
    """Horizontal cover: wordmark on the left, hero cube on the right."""
    img = vertical_gradient(w, h, INK_TOP, INK_BOTTOM)

    img.alpha_composite(radial_glow(w, h, w * 0.74, h * 0.40, w * 0.36, (14, 64, 60), 0.8))
    img.alpha_composite(radial_glow(w, h, w * 0.16, h * 0.16, w * 0.30, (18, 44, 78), 0.5))

    d = ImageDraw.Draw(img)
    iso_horizon(d, w, h, CYAN, 15)

    # --- hero cube (right side)
    cx, cy = int(w * 0.755), int(h * 0.44)
    hw = int(h * 0.225)
    hh = int(hw * 0.56)
    vh = int(hw * 1.06)
    draw_cube(img, cx, cy, hw, hh, vh)
    draw_core(img, cx, cy - int(hh * 0.16), int(hw * 0.32))

    # --- wordmark block (left)
    title_font = ImageFont.truetype(str(FONT_EN), int(h * 0.155))
    sub1_font = ImageFont.truetype(str(FONT_CN), int(h * 0.085))
    sub2_font = ImageFont.truetype(str(FONT_CN), int(h * 0.062))
    x = w * 0.052

    glow_text(img, (x, h * 0.15), "AiControl", title_font,
              WHITE, (56, 217, 169, 170), h * 0.018)

    d = ImageDraw.Draw(img)
    d.rectangle((x, h * 0.365, x + w * 0.062, h * 0.365 + max(3, h // 34)),
                fill=CYAN + (255,))

    ImageDraw.Draw(img).text((x, h * 0.44), "大模型自主游玩", font=sub1_font,
                             fill=(222, 240, 250, 255))
    ImageDraw.Draw(img).text((x, h * 0.575), "纯客户端 Fabric 模组", font=sub2_font,
                             fill=(126, 166, 202, 255))

    # --- decorative circuit lines under the text
    d = ImageDraw.Draw(img)
    d.line([(x, h * 0.735), (x + w * 0.26, h * 0.735)], fill=(56, 217, 169, 150),
           width=max(1, h // 200))
    d.ellipse((x - 3, h * 0.735 - 3, x + 3, h * 0.735 + 3), fill=CYAN + (230,))

    # --- frame accent
    d.rounded_rectangle((2, 2, w - 3, h - 3), radius=int(h * 0.06),
                        outline=(56, 217, 169, 110), width=max(1, h // 110))
    return img


def build_icon(size):
    """Clean square icon: hero cube only, no frame, legible at 64px."""
    s = size * 4
    img = vertical_gradient(s, s, INK_TOP, INK_BOTTOM)
    img.alpha_composite(radial_glow(s, s, s * 0.5, s * 0.46, s * 0.62, (16, 70, 66), 0.9))

    cx, cy = int(s * 0.5), int(s * 0.47)
    hw = int(s * 0.345)
    hh = int(hw * 0.56)
    vh = int(hw * 1.06)
    draw_cube(img, cx, cy, hw, hh, vh)
    draw_core(img, cx, cy - int(hh * 0.16), int(hw * 0.32))

    d = ImageDraw.Draw(img)
    for (sx, sy, col) in [(0.13, 0.20, CYAN), (0.87, 0.30, BLUE), (0.16, 0.80, BLUE)]:
        x, y = s * sx, s * sy
        d.ellipse((x - s * 0.012, y - s * 0.012, x + s * 0.012, y + s * 0.012), fill=col + (200,))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    cover_hd = build_cover(960, 600)
    cover_hd.save(OUT / "AiControl-cover-960x600.png", optimize=True)
    cover_hd.resize((240, 150), Image.Resampling.LANCZOS).save(
        OUT / "AiControl-cover-240x150.png", optimize=True)

    for size in (64, 128, 256):
        build_icon(size).save(OUT / f"AiControl-icon-{size}.png", optimize=True)

    for p in sorted(OUT.glob("*.png")):
        print(f"WROTE {p.name:<34} {p.stat().st_size:>7} bytes  {Image.open(p).size}")


if __name__ == "__main__":
    main()
