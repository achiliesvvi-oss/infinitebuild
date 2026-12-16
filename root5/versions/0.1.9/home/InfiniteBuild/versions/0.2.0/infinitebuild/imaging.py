"""Screenshot shrinking and grid montages (so Claude can see 100 screens in one image)."""
from __future__ import annotations

import io
import math

from PIL import Image, ImageDraw, ImageFont


def to_jpeg(png, max_side: int = 900, quality: int = 72) -> tuple[bytes, float]:
    """png: PNG bytes or a PIL image. Returns (jpeg_bytes, scale = output_px / device_px)."""
    img = (png if isinstance(png, Image.Image) else Image.open(io.BytesIO(png))).convert("RGB")
    scale = min(1.0, max_side / max(img.size))
    if scale < 1.0:
        img = img.reduce(max(1, int(1 / scale) // 2)) if scale < 0.5 else img  # fast integer pre-shrink
        scale_now = min(1.0, max_side / max(img.size))
        img = img.resize((round(img.width * scale_now), round(img.height * scale_now)), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue(), scale


def montage(shots: list[tuple[str, bytes | None]], cols: int = 0, tile_w: int = 180) -> bytes:
    n = max(1, len(shots))
    tile_w = max(40, min(int(tile_w), 800))
    cols = max(1, min(int(cols or min(10, math.ceil(math.sqrt(n * 1.6)))), 20))
    rows = math.ceil(n / cols)
    tile_h = int(tile_w * 16 / 9)
    label_h, gap = 18, 6
    W = cols * (tile_w + gap) + gap
    H = rows * (tile_h + label_h + gap) + gap
    sheet = Image.new("RGB", (W, H), (14, 15, 18))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for k, (label, png) in enumerate(shots):
        x = gap + (k % cols) * (tile_w + gap)
        y = gap + (k // cols) * (tile_h + label_h + gap)
        draw.text((x + 2, y + 3), f"[{k}] {label}"[:30], fill=(200, 205, 215), font=font)
        if png is not None:
            img = (png if isinstance(png, Image.Image) else Image.open(io.BytesIO(png))).convert("RGB")
            img.thumbnail((tile_w, tile_h), Image.BILINEAR)
            sheet.paste(img, (x + (tile_w - img.width) // 2, y + label_h))
        else:
            draw.rectangle([x, y + label_h, x + tile_w, y + label_h + tile_h], outline=(180, 60, 60))
            draw.text((x + 8, y + label_h + 8), "no screen", fill=(220, 90, 90), font=font)
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=70)
    return buf.getvalue()
