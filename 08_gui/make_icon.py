#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成「ITIM-2 分子模拟配置台」的 app 图标（.icns）。

不依赖任何外部素材：用几何图形画一个多肽链的意象 ——
深蓝渐变底 + 白色珠链 + 一颗琥珀色高亮残基（对应关键位点 Y702）。
每个尺寸都在 4 倍画布上绘制再缩下来，保证小图标边缘干净。

用法: python make_icon.py [输出目录]
"""
import os
import sys

from PIL import Image, ImageDraw

SUPERSAMPLE = 4
BG_TOP = (30, 58, 138)       # #1E3A8A
BG_BOTTOM = (37, 99, 235)    # #2563EB
BEAD = (240, 248, 255)       # 近白
HILITE = (251, 191, 36)      # #FBBF24 琥珀
HILITE_RING = (253, 230, 138)

# 珠链节点（相对坐标，落在 0.10–0.90 的圆角方块内）
NODES = [
    (0.205, 0.700),
    (0.330, 0.430),
    (0.500, 0.615),
    (0.660, 0.330),
    (0.800, 0.545),
    (0.700, 0.790),
]
HILITE_INDEX = 3


def _rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1],
                                        radius=radius, fill=255)
    return m


def render(size):
    s = size * SUPERSAMPLE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # --- 背景：竖向渐变，裁进圆角 ---
    grad = Image.new("RGB", (1, s))
    px = grad.load()
    for y in range(s):
        t = y / max(s - 1, 1)
        px[0, y] = tuple(round(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3))
    grad = grad.resize((s, s), Image.BILINEAR)
    inset = round(s * 0.10)
    body = s - 2 * inset
    mask = _rounded_mask(body, round(body * 0.225))
    img.paste(grad.crop((inset, inset, inset + body, inset + body)), (inset, inset), mask)

    d = ImageDraw.Draw(img, "RGBA")

    # --- 内描边，让方块在浅色背景上更立体 ---
    d.rounded_rectangle([inset, inset, inset + body - 1, inset + body - 1],
                        radius=round(body * 0.225),
                        outline=(255, 255, 255, 46), width=max(1, round(s * 0.004)))

    pts = [(round(x * s), round(y * s)) for x, y in NODES]

    # --- 链：白色圆头折线 ---
    d.line(pts, fill=BEAD + (235,), width=round(s * 0.030), joint="curve")

    # --- 珠 ---
    r = s * 0.047
    for i, (x, y) in enumerate(pts):
        if i == HILITE_INDEX:
            continue
        d.ellipse([x - r, y - r, x + r, y + r], fill=BEAD + (255,))
        ri = r * 0.42
        d.ellipse([x - ri, y - ri, x + ri, y + ri], fill=BG_TOP + (150,))

    # --- 高亮残基（Y702）---
    hx, hy = pts[HILITE_INDEX]
    hr = s * 0.082
    d.ellipse([hx - hr * 1.62, hy - hr * 1.62, hx + hr * 1.62, hy + hr * 1.62],
              outline=HILITE_RING + (110,), width=round(s * 0.011))
    d.ellipse([hx - hr, hy - hr, hx + hr, hy + hr], fill=HILITE + (255,))
    d.ellipse([hx - hr * 0.44, hy - hr * 0.44, hx + hr * 0.44, hy + hr * 0.44],
              fill=(255, 255, 255, 210))

    return img.resize((size, size), Image.LANCZOS)


ICONSET = [
    ("icon_16x16.png", 16), ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32), ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128), ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256), ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512), ("icon_512x512@2x.png", 1024),
]


def main():
    out = os.path.realpath(sys.argv[1] if len(sys.argv) > 1 else ".")
    iconset = os.path.join(out, "AppIcon.iconset")
    os.makedirs(iconset, exist_ok=True)
    render(1024).save(os.path.join(out, "AppIcon_1024.png"))
    for name, px in ICONSET:
        render(px).save(os.path.join(iconset, name))
    print("iconset ->", iconset)


if __name__ == "__main__":
    main()
