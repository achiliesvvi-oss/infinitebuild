"""Draws the InfiniteBuild app icon (no image assets needed in the repo).
python -m infinitebuild.appicon OUT_DIR  ->  OUT_DIR/AppIcon.iconset/*.png (+ icon_1024.png)"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


def draw(size: int = 1024) -> Image.Image:
    S = 4  # supersample for smooth edges
    W = size * S
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    # macOS icon grid: rounded square inset ~10%
    pad, rad = int(W * 0.098), int(W * 0.18)
    box = [pad, pad, W - pad, W - pad]
    bg = Image.new("RGBA", (W, W))
    top, bottom = (40, 26, 92), (9, 9, 16)
    grad = Image.linear_gradient("L").resize((W, W))
    bg = Image.composite(Image.new("RGBA", (W, W), bottom + (255,)), Image.new("RGBA", (W, W), top + (255,)), grad)
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, rad, fill=255)
    # soft purple glow behind the devices
    glow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([W * .22, W * .30, W * .78, W * .86], fill=(124, 92, 255, 150))
    glow = glow.filter(ImageFilter.GaussianBlur(W * 0.08))
    bg = Image.alpha_composite(bg, glow)
    img.paste(bg, (0, 0), mask)
    d = ImageDraw.Draw(img)

    def device(cx, cy, w, h, r, body, screen, lw):
        d.rounded_rectangle([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], r, fill=body)
        i = lw
        d.rounded_rectangle([cx - w / 2 + i, cy - h / 2 + i, cx + w / 2 - i, cy + h / 2 - i], max(1, r - i), fill=screen)

    # back: tablet (left) and phone (right), front: phone with live bars
    device(W * .36, W * .50, W * .30, W * .40, W * .035, (58, 52, 92, 255), (28, 24, 52, 255), W * .014)
    device(W * .66, W * .48, W * .20, W * .36, W * .035, (58, 52, 92, 255), (28, 24, 52, 255), W * .012)
    fx, fy, fw, fh = W * .50, W * .58, W * .24, W * .42
    device(fx, fy, fw, fh, W * .04, (236, 234, 255, 255), (16, 14, 30, 255), W * .014)
    # screen content: three bars like a live grid
    cols = [(124, 92, 255, 255), (46, 229, 157, 255), (124, 92, 255, 200)]
    bw = fw * .62
    for k, c in enumerate(cols):
        y = fy - fh * .26 + k * fh * .17
        d.rounded_rectangle([fx - bw / 2, y, fx + bw / 2, y + fh * .10], W * .012, fill=c)
    # live dot
    d.ellipse([fx - W * .018, fy + fh * .33, fx + W * .018, fy + fh * .33 + W * .036], fill=(46, 229, 157, 255))
    return img.resize((size, size), Image.LANCZOS)


def iconset(out: Path) -> Path:
    s = out / "AppIcon.iconset"
    s.mkdir(parents=True, exist_ok=True)
    big = draw(1024)
    big.save(out / "icon_1024.png")
    for px in (16, 32, 128, 256, 512):
        big.resize((px, px), Image.LANCZOS).save(s / f"icon_{px}x{px}.png")
        big.resize((px * 2, px * 2), Image.LANCZOS).save(s / f"icon_{px}x{px}@2x.png")
    return s


if __name__ == "__main__":
    print(iconset(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
