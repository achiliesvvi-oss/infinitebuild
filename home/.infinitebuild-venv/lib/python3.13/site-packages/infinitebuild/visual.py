"""Visual regression: compare screenshots against approved baselines.

Baselines live in  baselines/<name>/<WxH>.png  so one baseline covers every
device with the same screen size (100 identical emulators share one image)."""
from __future__ import annotations

import io
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

BASELINES = Path(os.environ.get("INFINITEBUILD_BASELINES", "baselines"))
STATUS_BAR_PX = 0.04  # ignore the top 4% (clock, battery) by default


@dataclass
class VisualResult:
    name: str
    status: str            # "match" | "changed" | "new"
    changed_pct: float
    baseline: str
    actual: str
    diff: str | None = None

    def line(self) -> str:
        return f"{self.name}: {self.status} ({self.changed_pct:.2f}% changed)" + (
            f" diff={self.diff}" if self.diff else "")


def _load(png) -> Image.Image:
    if isinstance(png, Image.Image):
        return png.convert("RGB")
    if isinstance(png, (str, Path)):
        return Image.open(png).convert("RGB")
    return Image.open(io.BytesIO(png)).convert("RGB")


def compare(name: str, png: bytes, out_dir: Path, threshold_pct: float = 0.5,
            ignore_top: float = STATUS_BAR_PX, masks: list[list[int]] | None = None) -> VisualResult:
    """masks: list of [x1,y1,x2,y2] device-pixel boxes to ignore (timestamps, ads...)."""
    _check_name(name)
    actual = _load(png)
    w, h = actual.size
    out_dir.mkdir(parents=True, exist_ok=True)
    actual_path = out_dir / f"{name}.actual.png"
    actual.save(actual_path, compress_level=1)
    base_path = BASELINES / name / f"{w}x{h}.png"
    if not base_path.exists():
        base_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(actual_path, base_path)
        return VisualResult(name, "new", 0.0, str(base_path), str(actual_path))

    base = _load(base_path)
    diff = ImageChops.difference(base, actual).convert("L")
    # tolerate antialiasing / compression noise
    diff = diff.point(lambda v: 255 if v > 24 else 0).filter(ImageFilter.MaxFilter(3))
    draw = ImageDraw.Draw(diff)
    if ignore_top:
        draw.rectangle([0, 0, w, int(h * ignore_top)], fill=0)
    for box in masks or []:
        draw.rectangle(box, fill=0)
    changed = sum(diff.histogram()[1:]) / (w * h) * 100   # counted in C, not a Python loop
    if changed <= threshold_pct:
        return VisualResult(name, "match", changed, str(base_path), str(actual_path))

    overlay = Image.blend(base, actual, 0.5)
    red = Image.new("RGB", (w, h), (255, 30, 60))
    overlay.paste(red, mask=diff.point(lambda v: 160 if v else 0))
    sheet = Image.new("RGB", (w * 3 + 20, h), (20, 20, 24))
    for i, img in enumerate((base, actual, overlay)):
        sheet.paste(img, (i * (w + 10), 0))
    diff_path = out_dir / f"{name}.diff.png"
    sheet.save(diff_path, compress_level=1)
    return VisualResult(name, "changed", changed, str(base_path), str(actual_path), str(diff_path))


def _check_name(name: str) -> None:
    import re
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", str(name)) or ".." in str(name):
        raise ValueError(f"visual check names: letters, digits, - _ . only (got {name!r})")


def approve(actual_path: str | Path, name: str) -> str:
    _check_name(name)
    if not str(actual_path).endswith(".actual.png"):
        raise ValueError("approve a screenshot that a visual check saved (a .actual.png file)")
    img = _load(actual_path)
    dest = BASELINES / name / f"{img.width}x{img.height}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, compress_level=1)
    return str(dest)
