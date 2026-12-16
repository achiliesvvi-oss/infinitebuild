"""Virtual receipt printer: an ESC/POS network printer (the "raw TCP port 9100"
protocol used by Epson, Xprinter, Rongta, most kitchen printers and many POS apps).

Point your app's printer at the host:
  * official emulator:   10.0.2.2 : 9100
  * Docker (redroid):    the docker bridge gateway (usually 172.17.0.1) : 9100
  * web devices / iOS:   localhost : 9100
Ports 9101, 9102, ... are also open, one per fleet index (device 0 -> 9101), so a
receipt can be traced to the device that printed it.

Every receipt is rendered to a PNG (paper width 80 mm / 576 dots by default) and
saved with its plain text in ~/.infinitebuild/receipts/, so tests, Claude and the
dashboard can read it. Supports text styles, sizes, alignment, code pages,
barcodes, QR codes, raster logos, cuts, cash-drawer kicks and status queries.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DF_HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
RECEIPTS = DF_HOME / "receipts"
BASE_PORT = int(os.environ.get("INFINITEBUILD_PRINTER_PORT", 9100))
PER_DEVICE_PORTS = int(os.environ.get("INFINITEBUILD_PRINTER_DEVICE_PORTS", 16))
PAPER_DOTS = int(os.environ.get("INFINITEBUILD_PRINTER_DOTS", 576))  # 576 = 80 mm, 384 = 58 mm

ESC, GS, FS, DLE = 0x1B, 0x1D, 0x1C, 0x10
CODEPAGES = {0: "cp437", 2: "cp850", 16: "cp1252", 17: "cp866", 19: "cp858", 255: "cp437"}


@dataclass
class Style:
    bold: bool = False
    underline: bool = False
    align: int = 0          # 0 left, 1 center, 2 right
    w: int = 1              # width multiplier
    h: int = 1              # height multiplier
    reverse: bool = False

    def copy(self) -> "Style":
        return Style(**self.__dict__)


@dataclass
class Receipt:
    source: str
    started: float = field(default_factory=time.time)
    blocks: list = field(default_factory=list)    # ("line", [(text, Style)], align) | ("image", Image) | ("qr", data, size) | ("barcode", data) | ("feed", dots)
    events: list = field(default_factory=list)    # "drawer", "cut", "status"
    run: list = field(default_factory=list)
    run_style: Style = field(default_factory=Style)

    def text(self) -> str:
        out = []
        for b in self.blocks:
            if b[0] == "line":
                out.append("".join(t for t, _ in b[1]))
            elif b[0] == "qr":
                out.append(f"[QR {b[1]}]")
            elif b[0] == "barcode":
                out.append(f"[BARCODE {b[1]}]")
            elif b[0] == "image":
                out.append("[IMAGE]")
        return "\n".join(out).strip("\n")

    def empty(self) -> bool:
        return not any(b[0] != "feed" for b in self.blocks) and not self.run


class Parser:
    """Incremental ESC/POS parser. feed(bytes) -> list of finished receipts."""

    def __init__(self, source: str, reply=None):
        self.source = source
        self.reply = reply or (lambda b: None)
        self.buf = b""
        self.style = Style()
        self.codepage = "cp437"
        self.qr_data = b""
        self.qr_size = 6
        self.r = Receipt(source)

    def _flush_line(self):
        self.r.blocks.append(("line", self.r.run or [("", self.style.copy())], self.style.align))
        self.r.run = []

    def _text(self, raw: bytes):
        txt = raw.decode(self.codepage, errors="replace").replace("\t", "    ")
        if self.r.run and self.r.run[-1][1].__dict__ == self.style.__dict__:
            self.r.run[-1] = (self.r.run[-1][0] + txt, self.r.run[-1][1])
        else:
            self.r.run.append((txt, self.style.copy()))

    def _finish(self, done: list):
        if self.r.run:
            self._flush_line()
        if not self.r.empty() or self.r.events:
            done.append(self.r)
        self.r = Receipt(self.source)

    def close(self) -> list:
        done: list = []
        self._finish(done)
        return done

    def feed(self, data: bytes) -> list:
        self.buf += data
        if len(self.buf) > MAX_JOB:   # e.g. a raster image that claims to be 4 GB: drop it
            self.buf = b""
            self.r.events.append("dropped: job too big")
            done: list = []
            self._finish(done)
            return done
        done: list = []
        b, i, n = self.buf, 0, len(self.buf)

        def need(k):  # are k bytes available from i?
            return i + k <= n

        while i < n:
            c = b[i]
            if c == 0x0A:
                self._flush_line(); i += 1; continue
            if c in (0x0D, 0x00):
                i += 1; continue
            if c == 0x0C:  # form feed: page end
                self._finish(done); i += 1; continue
            if c >= 0x20 or c == 0x09:
                j = i
                while j < n and (b[j] >= 0x20 or b[j] == 0x09):
                    j += 1
                self._text(b[i:j]); i = j; continue
            if c == DLE:
                if not need(3):
                    break
                if b[i + 1] == 0x04:  # DLE EOT n: real-time status
                    self.reply(bytes([{1: 0x16, 2: 0x12, 3: 0x12, 4: 0x12}.get(b[i + 2], 0x12)]))
                    self.r.events.append("status")
                    i += 3; continue
                i += 3 if b[i + 1] in (0x05, 0x14) else 2; continue
            if c == ESC:
                if not need(2):
                    break
                cmd = b[i + 1]
                one_arg = {ord("E"), ord("G"), ord("-"), ord("a"), ord("!"), ord("d"), ord("J"), ord("t"),
                           ord("R"), ord("M"), ord("3"), ord(" "), ord("{"), ord("c"), ord("V"), ord("U"), ord("r")}
                if cmd == ord("@"):
                    self.style = Style(); self.codepage = "cp437"; i += 2; continue
                if cmd in (ord("2"), ord("<"), ord("i"), ord("m")):
                    if cmd in (ord("i"), ord("m")):
                        self.r.events.append("cut"); i += 2; self._finish(done); continue
                    i += 2; continue
                if cmd == ord("p"):  # ESC p m t1 t2: cash drawer kick
                    if not need(5):
                        break
                    self.r.events.append("drawer"); i += 5; continue
                if cmd == ord("*"):  # ESC * m nL nH d: bit image (column format)
                    if not need(5):
                        break
                    m, cols = b[i + 2], b[i + 3] + b[i + 4] * 256
                    per = 3 if m in (32, 33) else 1
                    if not need(5 + cols * per):
                        break
                    data = b[i + 5:i + 5 + cols * per]
                    img = Image.new("1", (cols, 8 * per), 1)
                    px = img.load()
                    for x in range(cols):
                        for k in range(per):
                            byte = data[x * per + k]
                            for bit in range(8):
                                if byte & (0x80 >> bit):
                                    px[x, k * 8 + bit] = 0
                    self.r.blocks.append(("image", img.convert("L")))
                    i += 5 + cols * per; continue
                if cmd in one_arg:
                    if not need(3):
                        break
                    v = b[i + 2]
                    if cmd in (ord("E"), ord("G")):
                        self.style.bold = bool(v & 1)
                    elif cmd == ord("-"):
                        self.style.underline = bool(v & 3)
                    elif cmd == ord("a"):
                        self.style.align = (v - 48) if v >= 48 else v
                        self.style.align = max(0, min(2, self.style.align))
                    elif cmd == ord("!"):
                        self.style.bold = bool(v & 0x08)
                        self.style.h = 2 if v & 0x10 else 1
                        self.style.w = 2 if v & 0x20 else 1
                        self.style.underline = bool(v & 0x80)
                    elif cmd == ord("d"):
                        if self.r.run:
                            self._flush_line()
                        self.r.blocks.append(("feed", v * 30))
                    elif cmd == ord("J"):
                        self.r.blocks.append(("feed", v))
                    elif cmd == ord("t"):
                        self.codepage = CODEPAGES.get(v, "cp437")
                    i += 3; continue
                i += 2; continue  # unknown ESC x: skip it
            if c == GS:
                if not need(2):
                    break
                cmd = b[i + 1]
                if cmd == ord("V"):  # cut
                    if not need(3):
                        break
                    m = b[i + 2]
                    size = 4 if m in (65, 66, 97, 98) else 3
                    if not need(size):
                        break
                    i += size
                    self.r.events.append("cut")
                    self._finish(done); continue
                if cmd == ord("!"):
                    if not need(3):
                        break
                    v = b[i + 2]
                    self.style.w, self.style.h = (v >> 4 & 7) + 1, (v & 7) + 1
                    i += 3; continue
                if cmd in (ord("B"), ord("H"), ord("h"), ord("w"), ord("f"), ord("a"), ord("L") - 0, ord("I"), ord("r")):
                    size = 4 if cmd in (ord("L"), ord("W")) else 3
                    if not need(size):
                        break
                    if cmd == ord("B"):
                        self.style.reverse = bool(b[i + 2] & 1)
                    if cmd == ord("I"):
                        self.reply(b"InfiniteBuild\x00" if b[i + 2] in (66, 67) else b"\x00")
                    if cmd == ord("r"):
                        self.reply(b"\x00")
                    i += size; continue
                if cmd == ord("k"):  # barcode
                    if not need(3):
                        break
                    m = b[i + 2]
                    if m <= 6:
                        end = b.find(b"\x00", i + 3)
                        if end < 0:
                            break
                        data, i = b[i + 3:end], end + 1
                    else:
                        if not need(4):
                            break
                        k = b[i + 3]
                        if not need(4 + k):
                            break
                        data, i = b[i + 4:i + 4 + k], i + 4 + k
                    if self.r.run:
                        self._flush_line()
                    self.r.blocks.append(("barcode", data.decode("latin-1").lstrip("{").lstrip("ABC")))
                    continue
                if cmd == ord("(") and need(5):  # GS ( k / GS ( L: function blocks
                    fn_class = b[i + 2]
                    ln = b[i + 3] + b[i + 4] * 256
                    if not need(5 + ln):
                        break
                    body = b[i + 5:i + 5 + ln]
                    if fn_class == ord("k") and len(body) >= 3 and body[0] == 49:  # QR
                        fn = body[1]
                        if fn == 67:            # module size
                            self.qr_size = body[2]
                        elif fn == 80:          # store data
                            self.qr_data = body[3:]
                        elif fn == 81:          # print
                            if self.r.run:
                                self._flush_line()
                            self.r.blocks.append(("qr", self.qr_data.decode("utf-8", "replace"), self.qr_size))
                    i += 5 + ln; continue
                if cmd == ord("v") and need(8) and b[i + 2] == ord("0"):  # GS v 0: raster image
                    xb, yh = b[i + 4] + b[i + 5] * 256, b[i + 6] + b[i + 7] * 256
                    if not need(8 + xb * yh):
                        break
                    raw = b[i + 8:i + 8 + xb * yh]
                    img = Image.frombytes("1", (xb * 8, yh), bytes(~x & 0xFF for x in raw))
                    if self.r.run:
                        self._flush_line()
                    self.r.blocks.append(("image", img.convert("L")))
                    i += 8 + xb * yh; continue
                i += 2; continue
            if c == FS:
                if not need(2):
                    break
                i += 4 if b[i + 1] == ord("p") and need(4) else 2; continue
            i += 1  # any other control byte
        self.buf = b[i:]
        return done


# ------------------------------------------------------------------ render ---
_FONT_CACHE: dict = {}


def _font(px: int, bold: bool):
    key = (px, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    cands = (["/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/SFNSMono.ttf"] +
             ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold else
              "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"])
    f = None
    for c in cands:
        if os.path.exists(c):
            try:
                f = ImageFont.truetype(c, px, index=1 if (bold and c.endswith(".ttc")) else 0)
                break
            except OSError:
                continue
    _FONT_CACHE[key] = f or ImageFont.load_default(px)
    return _FONT_CACHE[key]


MAX_BLOCKS = 3000
MAX_HEIGHT = 20000     # px of paper per receipt
MAX_JOB = 4 * 1024 * 1024   # bytes buffered for one job
MAX_RECEIPTS = 2000    # kept on disk; older ones are removed


def render(r: Receipt, width: int = PAPER_DOTS) -> Image.Image:
    char_w = width / 48            # Font A: 48 columns on 80 mm paper (12-dot cells)
    probe = _font(100, False)
    adv = (probe.getlength("M") / 100) if hasattr(probe, "getlength") else 0.6
    base_px = max(8, int(char_w / adv))   # font size whose character advance == one printer cell
    margin = 20
    parts: list[Image.Image] = []
    height = 0
    for blk in r.blocks[:MAX_BLOCKS]:
        if height > MAX_HEIGHT:   # a print job is untrusted input: a few bytes mustn't make a giant image
            break
        height += parts[-1].height if parts else 0
        if blk[0] == "feed":
            parts.append(Image.new("L", (width, max(1, min(blk[1], MAX_HEIGHT))), 255))
        elif blk[0] == "line":
            runs, align = blk[1], blk[2]
            imgs = []
            for text, st in runs:
                if not text:
                    continue
                text = text[:96]   # 48 columns on the paper; anything longer is off the edge anyway
                f = _font(base_px, st.bold)
                tw = max(1, int(round(f.getlength(text))) + 2)
                im = Image.new("L", (tw, int(base_px * 1.25)), 0 if st.reverse else 255)
                d = ImageDraw.Draw(im)
                d.text((0, 0), text, font=f, fill=255 if st.reverse else 0)
                if st.underline:
                    d.line([(0, im.height - 3), (tw, im.height - 3)], fill=0, width=2)
                if st.w > 1 or st.h > 1:
                    im = im.resize((im.width * st.w, im.height * st.h), Image.NEAREST)
                imgs.append(im)
            h = max([im.height for im in imgs], default=int(base_px * 1.25))
            line = Image.new("L", (width, h), 255)
            total = sum(im.width for im in imgs)
            x = {0: 0, 1: (width - total) // 2, 2: width - total}.get(align, 0)
            for im in imgs:
                line.paste(im, (max(0, x), h - im.height))
                x += im.width
            parts.append(line)
        elif blk[0] == "image":
            im = blk[1]
            if im.width > width:
                im = im.resize((width, int(im.height * width / im.width)))
            line = Image.new("L", (width, im.height), 255)
            line.paste(im, ((width - im.width) // 2, 0))
            parts.append(line)
        elif blk[0] == "qr":
            try:
                import qrcode
                q = qrcode.QRCode(border=1, box_size=max(3, min(10, blk[2])))
                q.add_data(blk[1])
                q.make(fit=True)
                im = q.make_image(fill_color="black", back_color="white").convert("L")
            except ImportError:
                im = Image.new("L", (200, 200), 255)
                ImageDraw.Draw(im).rectangle([0, 0, 199, 199], outline=0, width=4)
                ImageDraw.Draw(im).text((10, 90), "QR", fill=0, font=_font(base_px, True))
            line = Image.new("L", (width, im.height + 10), 255)
            line.paste(im, ((width - im.width) // 2, 5))
            parts.append(line)
        elif blk[0] == "barcode":
            data = blk[1]
            bw, bh = min(width - 40, 40 + len(data) * 22), 90
            im = Image.new("L", (bw, bh + base_px + 6), 255)
            d = ImageDraw.Draw(im)
            x, seed = 0, sum(map(ord, data)) or 1
            while x < bw:  # visual representation (not scannable)
                seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
                wbar = 2 + seed % 5
                if (seed >> 3) & 1:
                    d.rectangle([x, 0, x + wbar - 1, bh], fill=0)
                x += wbar
            d.text(((bw - len(data) * char_w) / 2, bh + 4), data, font=_font(base_px, False), fill=0)
            line = Image.new("L", (width, im.height + 8), 255)
            line.paste(im, ((width - bw) // 2, 4))
            parts.append(line)
    body_h = sum(p.height for p in parts) + 2 * margin
    paper = Image.new("L", (width + 2 * margin, max(body_h, 120)), 255)
    y = margin
    for p in parts:
        paper.paste(p, (margin, y))
        y += p.height
    # torn-paper zig-zag at the bottom when the receipt was cut
    out = Image.new("RGB", (paper.width + 40, paper.height + 50), (24, 25, 31))
    out.paste(paper.convert("RGB"), (20, 20))
    if "cut" in r.events:
        d = ImageDraw.Draw(out)
        yb = 20 + paper.height
        pts = [(20, yb)]
        for k in range(0, paper.width + 1, 12):
            pts.append((20 + k, yb + (6 if (k // 12) % 2 else 0)))
        pts.append((20 + paper.width, yb))
        d.polygon(pts, fill=(255, 255, 255))
    return out


# ------------------------------------------------------------------- store ---
def save(r: Receipt) -> dict:
    RECEIPTS.mkdir(parents=True, exist_ok=True)
    rid = f"{int(r.started * 1000)}-{abs(hash(r.source)) % 10000:04d}"
    img = render(r)
    img.save(RECEIPTS / f"{rid}.png", compress_level=1)
    meta = {"id": rid, "time": r.started, "device": r.source, "text": r.text(), "events": r.events,
            "lines": len([b for b in r.blocks if b[0] == "line"]), "width": img.width, "height": img.height}
    (RECEIPTS / f"{rid}.json").write_text(json.dumps(meta))
    _prune()
    return meta


def _prune() -> None:
    try:
        metas = sorted(RECEIPTS.glob("*.json"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for old in metas[:max(0, len(metas) - MAX_RECEIPTS)]:
        for f in (old, old.with_suffix(".png")):
            try:
                f.unlink()
            except OSError:
                pass


def list_receipts(since: float = 0, contains: str | None = None, limit: int = 50) -> list[dict]:
    if not RECEIPTS.exists():
        return []
    out = []
    for f in sorted(RECEIPTS.glob("*.json")):
        try:
            m = json.loads(f.read_text())
        except ValueError:
            continue
        if m["time"] < since:
            continue
        if contains and contains.lower() not in m["text"].lower():
            continue
        out.append(m)
    return out[-limit:]


def clear() -> int:
    n = 0
    if RECEIPTS.exists():
        for f in RECEIPTS.iterdir():
            f.unlink()
            n += 1
    return n // 2


# ------------------------------------------------------------------ server ---
class PrinterServer:
    def __init__(self, on_receipt=lambda meta: None):
        self.servers: list[asyncio.base_events.Server] = []
        self.ports: list[int] = []
        self.on_receipt = on_receipt

    async def _device_for_port(self, port: int) -> str:
        if port == BASE_PORT:
            return "unknown device (shared port 9100)"
        try:
            from .fleet import serials
            s = await serials()
            idx = port - BASE_PORT - 1
            if 0 <= idx < len(s):
                from .labels import get
                return s[idx] + (f" ({get(s[idx])})" if get(s[idx]) else "")
        except Exception:  # noqa: BLE001
            pass
        return f"port {port}"

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        port = writer.get_extra_info("sockname")[1]
        source = await self._device_for_port(port)
        p = Parser(source, reply=lambda data: writer.write(data))
        try:
            while True:
                chunk = await asyncio.wait_for(reader.read(65536), timeout=300)
                if not chunk:
                    break
                for r in p.feed(chunk):
                    self._store(r)
                await writer.drain()
        except (asyncio.TimeoutError, ConnectionError):
            pass
        finally:
            for r in p.close():
                self._store(r)
            writer.close()

    def _store(self, r: Receipt):
        if r.empty() and r.events == ["status"]:
            return  # a status check, not a print job
        if r.empty() and all(e in ("cut", "drawer", "status") for e in r.events):
            return  # nothing printed: don't fill the disk with blank receipts
        meta = save(r)
        try:
            self.on_receipt(meta)
        except Exception:  # noqa: BLE001
            pass

    async def start(self, host: str = "127.0.0.1") -> list[int]:
        for port in [BASE_PORT] + [BASE_PORT + 1 + k for k in range(PER_DEVICE_PORTS)]:
            try:
                self.servers.append(await asyncio.start_server(self._handle, host, port))
                self.ports.append(port)
            except OSError:
                pass  # in use (another InfiniteBuild process already runs the printer)
        return self.ports

    async def stop(self):
        for s in self.servers:
            s.close()
        self.servers, self.ports = [], []


PRINTER = PrinterServer()


# ---------------------------------------------------------- test helper ---
def sample_receipt_bytes(order: str = "1042", total: str = "18.50") -> bytes:
    """A realistic ESC/POS kitchen + customer receipt (used by tests and the demo button)."""
    def qr(data: str) -> bytes:
        d = data.encode()
        store = bytes([49, 80, 48]) + d
        return (b"\x1d(k\x03\x00\x31\x43\x06" + b"\x1d(k" + bytes([len(store) & 255, len(store) >> 8]) + store +
                b"\x1d(k\x03\x00\x31\x51\x30")
    return (b"\x1b@" + b"\x1ba\x01" + b"\x1d!\x11" + b"ORHAN'S PLACE\n" + b"\x1d!\x00" + b"12 High St, London\n\n" +
            b"\x1ba\x00" + b"\x1bE\x01" + f"Order #{order}".encode() + b"\x1bE\x00" + b"        Table 4\n" +
            b"-" * 48 + b"\n" +
            b"2x Chicken Shawarma                        14.00\n" +
            b"1x Falafel Wrap                             4.50\n" +
            b"   - no onions\n" + b"-" * 48 + b"\n" +
            b"\x1bE\x01\x1d!\x01" + f"TOTAL                    {total}".encode() + b"\n" + b"\x1d!\x00\x1bE\x00" +
            b"\x1ba\x01\n" + qr(f"https://platterpos.com/r/{order}") + b"\n" +
            b"\x1dk\x49\x0a{B" + order.encode()[:8].ljust(8, b"0") + b"\n" +
            b"Thank you!\n" + b"\x1bd\x03" + b"\x1bp\x00\x19\xfa" + b"\x1dVA\x03")
