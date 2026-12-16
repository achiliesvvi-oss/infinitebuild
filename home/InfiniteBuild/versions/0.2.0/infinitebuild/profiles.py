"""Device profiles: what each kind of device looks like."""
from __future__ import annotations

ANDROID = {
    # name: (width, height, dpi)
    "phone":        (1080, 2400, 420),
    "phone-small":  (720, 1600, 320),
    "tablet":       (1600, 2560, 320),
    "tablet-land":  (2560, 1600, 320),
    "fold-closed":  (1080, 2092, 420),   # foldable, outer screen
    "fold-open":    (2208, 1840, 420),   # foldable, opened
    "pos":          (1920, 1200, 213),   # 14" landscape counter screen
    "kds":          (1920, 1080, 160),   # kitchen display
}

# Sunmi POS hardware. Screen sizes are approximate (check your exact SKU and
# edit them here). The emulator reports itself as SUNMI <model>, so apps that
# check Build.MANUFACTURER / Build.MODEL behave as on the real device.
SUNMI = {
    # name: (width, height, dpi, model)
    "sunmi-t2s":     (1920, 1080, 160, "T2s"),     # 15.6" countertop
    "sunmi-t2mini":  (1366, 768, 160, "T2mini"),   # 11.6" countertop
    "sunmi-d2s":     (1920, 1080, 160, "D2s"),     # 15.6" countertop
    "sunmi-d3mini":  (1280, 800, 160, "D3 MINI"),  # 10.1" countertop
    "sunmi-v2pro":   (720, 1440, 320, "V2_PRO"),   # handheld with printer
    "sunmi-v2s":     (720, 1600, 320, "V2s"),      # handheld with printer
    "sunmi-p2pro":   (720, 1440, 320, "P2_PRO"),   # card payment handheld
    "sunmi-k2":      (1080, 1920, 160, "K2"),      # 24" self-order kiosk (portrait)
}
for _name, (_w, _h, _d, _m) in SUNMI.items():
    ANDROID[_name] = (_w, _h, _d)

WEB = {
    # name: playwright context options
    "desktop": {"viewport": {"width": 1440, "height": 900}},
    "laptop": {"viewport": {"width": 1280, "height": 800}},
    "ipad": {"viewport": {"width": 820, "height": 1180}, "device_scale_factor": 2,
             "is_mobile": True, "has_touch": True},
    "iphone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 3,
               "is_mobile": True, "has_touch": True,
               "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"},
    "android": {"viewport": {"width": 412, "height": 915}, "device_scale_factor": 2.6,
                "is_mobile": True, "has_touch": True,
                "user_agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"},
}

# handy place presets for GPS tests
PLACES = {
    "dubai-marina": (25.0805, 55.1403), "downtown-dubai": (25.1972, 55.2744),
    "london-soho": (51.5136, -0.1365), "nairobi-eastleigh": (-1.2741, 36.8480),
    "stockholm": (59.3293, 18.0686), "istanbul": (41.0082, 28.9784),
    "new-york": (40.7580, -73.9855),
}


def parse_mix(spec: str) -> list[tuple[str, int]]:
    """'phone:60,tablet:30,web-desktop:10' -> [('phone', 60), ...]"""
    out = []
    for part in spec.split(","):
        name, _, n = part.strip().partition(":")
        out.append((name.strip(), int(n or 1)))
    return out
