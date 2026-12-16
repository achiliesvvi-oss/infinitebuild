"""Accessibility check for the screen a device is showing: buttons with no label (screen readers
say "button" and nothing else), tap targets that are too small, and text with low contrast.

Rules: Android 48dp touch targets, iOS 44pt, web 24px (WCAG 2.2); text contrast 4.5:1 (WCAG AA).
Contrast is measured from the screenshot, so treat those findings as "please check" rather than
certain."""
from __future__ import annotations

import io
import re
from collections import Counter


def _lum(rgb) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb[:3]
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def text_contrast(img, box) -> float | None:
    """Background = the commonest colour in the box; text = the most different colour that
    covers at least 1.5% of it."""
    x1, y1, x2, y2 = box
    if x2 - x1 < 6 or y2 - y1 < 6:
        return None
    crop = img.crop((x1, y1, x2, y2)).convert("RGB")
    crop.thumbnail((160, 160))
    q = crop.quantize(colors=6).convert("RGB")
    counts = Counter(q.getdata())
    total = sum(counts.values())
    common = counts.most_common()
    bg = common[0][0]
    cands = [c for c, n in common[1:] if n / total >= 0.015]
    if not cands:
        return None
    return round(max(contrast(bg, c) for c in cands), 2)


async def density(dev) -> int:
    try:
        out = await dev.shell("wm density")
        vals = re.findall(r"density: (\d+)", out)
        return int(vals[-1]) if vals else 160
    except Exception:  # noqa: BLE001
        return 160


def _label_inside(e, els) -> str:
    x1, y1, x2, y2 = e.bounds
    for o in els:
        if o is e:
            continue
        a1, b1, a2, b2 = o.bounds
        if a1 >= x1 and b1 >= y1 and a2 <= x2 and b2 <= y2 and (o.text or o.desc):
            return o.text or o.desc
    return ""


async def check(dev, contrast_check: bool = True) -> dict:
    els = await dev.ui_elements()
    serial = dev.serial
    if serial.startswith("ios-"):
        min_px, unit = 44 * 3, "44pt"   # simulator screenshots are @3x on modern iPhones
        try:
            min_px = int(44 * getattr(dev, "scale", 3))
        except Exception:  # noqa: BLE001
            pass
    elif serial.startswith("web-"):
        min_px, unit = 24, "24px"
    else:
        dpi = await density(dev)
        min_px, unit = round(48 * dpi / 160), "48dp"
    img = None
    if contrast_check:
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(await dev.screenshot()))
        except Exception:  # noqa: BLE001
            img = None
    issues = []
    for e in els:
        name = e.text or e.desc or _label_inside(e, els)
        x1, y1, x2, y2 = e.bounds
        w, h = x2 - x1, y2 - y1
        where = f"at ({(x1 + x2) // 2},{(y1 + y2) // 2})"
        if e.clickable and not name:
            ident = e.rid.split("/")[-1] if e.rid else e.cls.split(".")[-1]
            issues.append({"severity": "error", "rule": "no-label", "where": where, "element": ident,
                           "message": f"{ident} {where} has no label: screen readers can't say what it does",
                           "fix": "add contentDescription (Android), accessibilityLabel (React Native/iOS) or aria-label (web)"})
        if e.clickable and (w < min_px or h < min_px) and w > 0 and h > 0:
            issues.append({"severity": "warning", "rule": "small-target", "where": where, "element": name or e.cls,
                           "message": f"\"{name or e.cls.split('.')[-1]}\" {where} is {w}×{h}px; tap targets should be at least {unit} ({min_px}px)",
                           "fix": "make it bigger or add padding / hitSlop"})
        if img is not None and e.text:
            ratio = text_contrast(img, e.bounds)
            if ratio is not None and ratio < 4.5:
                issues.append({"severity": "warning", "rule": "contrast", "where": where, "element": e.text[:40],
                               "message": f"\"{e.text[:40]}\" {where} has contrast about {ratio}:1 (needs 4.5:1)",
                               "fix": "darken the text or lighten the background"})
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"device": serial, "issues": issues, "errors": errors, "warnings": len(issues) - errors,
            "elements": len(els)}


def format_result(r: dict) -> str:
    if not r["issues"]:
        return f"✅ {r['device']}: no accessibility issues on this screen ({r['elements']} elements checked)"
    lines = [f"{'❌' if r['errors'] else '⚠️'} {r['device']}: {r['errors']} error(s), {r['warnings']} warning(s)"]
    for i in r["issues"][:40]:
        lines.append(f"  {'✗' if i['severity'] == 'error' else '!'} {i['message']}\n      fix: {i['fix']}")
    return "\n".join(lines)
