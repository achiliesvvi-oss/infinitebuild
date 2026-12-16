"""Live screen streaming.

Android: the device's own hardware/system video encoder produces H.264
(`screenrecord --output-format=h264`, built into Android: nothing to install).
We split the byte stream into frames (access units) on the server and send each
one over a WebSocket; the browser decodes it with WebCodecs (hardware decoding in
Chrome, Edge and Safari) and draws it on a canvas: smooth 30-60 fps at a tiny CPU
cost, instead of polling screenshots.

Web devices: Chrome's own screencast (CDP Page.startScreencast) pushes JPEG frames
only when the page changes.

Wire format (binary WebSocket messages): 1 byte kind + payload
  kind 0 = H.264 delta frame, 1 = H.264 key frame, 2 = JPEG frame
Text messages are JSON: {"type": "config", "codec": "avc1.64002a", "width":..., "height":...}
"""
from __future__ import annotations

import asyncio
import json
import os
from typing import AsyncIterator

from .device import ADB

DELTA, KEY, JPEG = 0, 1, 2
SEGMENT_SECONDS = 170  # screenrecord stops at 180 s; restart just before


def _nals(buf: bytes):
    """Yield (start, end) of each NAL unit (including its start code) in buf; the
    last NAL is open-ended and returned separately so more bytes can complete it."""
    starts = []
    i, n = 0, len(buf)
    while True:
        j = buf.find(b"\x00\x00\x01", i)
        if j < 0:
            break
        s = j - 1 if j > 0 and buf[j - 1] == 0 else j  # 4-byte start code
        starts.append((s, j + 3))
        i = j + 3
    return starts


class AUSplitter:
    """Groups an Annex-B H.264 byte stream into access units (one per frame)."""

    def __init__(self):
        self.buf = b""
        self.au: list[bytes] = []
        self.au_has_vcl = False
        self.au_key = False
        self.sps: bytes | None = None

    def feed(self, data: bytes) -> list[tuple[bool, bytes]]:
        self.buf += data
        out: list[tuple[bool, bytes]] = []
        starts = _nals(self.buf)
        if len(starts) < 2:
            return out
        # every NAL except the last is complete
        for (s, body), (nxt, _) in zip(starts, starts[1:]):
            self._nal(self.buf[s:nxt], self.buf[body:nxt], out)
        self.buf = self.buf[starts[-1][0]:]
        return out

    def flush(self) -> list[tuple[bool, bytes]]:
        out: list[tuple[bool, bytes]] = []
        starts = _nals(self.buf)
        if starts:
            s, body = starts[-1]
            self._nal(self.buf[s:], self.buf[body:], out)
        if self.au and self.au_has_vcl:
            out.append((self.au_key, b"".join(self.au)))
        self.buf, self.au, self.au_has_vcl, self.au_key = b"", [], False, False
        return out

    def _nal(self, raw: bytes, body: bytes, out: list) -> None:
        if not body:
            return
        t = body[0] & 0x1F
        vcl = t in (1, 5)
        first_slice = vcl and len(body) > 1 and (body[1] & 0x80)  # first_mb_in_slice == 0
        starts_new = (vcl and first_slice) or t in (6, 7, 8, 9)
        if starts_new and self.au_has_vcl:
            out.append((self.au_key, b"".join(self.au)))
            self.au, self.au_has_vcl, self.au_key = [], False, False
        if t == 7:
            self.sps = body
        self.au.append(raw)
        if vcl:
            self.au_has_vcl = True
            self.au_key = self.au_key or t == 5


def codec_string(sps: bytes) -> str:
    """WebCodecs codec id from an SPS NAL: avc1.PPCCLL (profile, constraints, level)."""
    return "avc1." + "".join(f"{b:02x}" for b in sps[1:4])


async def android_h264(serial: str, bit_rate: int = 2_500_000, max_side: int = 1280) -> AsyncIterator[tuple[int, bytes]]:
    """Endless (kind, frame) stream from one Android device."""
    from .device import Device

    while True:
        # Always record at the screen's CURRENT size (it may have been switched to a
        # tablet/KDS shape); otherwise the picture is letterboxed/zoomed out.
        size: list[str] = []
        try:
            d = Device(serial)
            w, h = await d.size()
            cap_long, cap_short = (max_side, max_side) if max_side else (1920, 1080)
            sc = min(1.0, cap_long / max(w, h), cap_short / min(w, h))
            vw, vh = int(w * sc) // 16 * 16, int(h * sc) // 16 * 16  # encoders like multiples of 16
            size = ["--size", f"{vw}x{vh}"]
        except Exception:  # noqa: BLE001
            pass
        from .plat import cmd_for
        proc = await asyncio.create_subprocess_exec(
            *cmd_for(ADB), "-s", serial, "exec-out", "screenrecord", "--output-format=h264",
            "--bit-rate", str(bit_rate), "--time-limit", str(SEGMENT_SECONDS), *size, "-",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        sp = AUSplitter()
        sent_config = False
        got_any = False
        try:
            assert proc.stdout
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                got_any = True
                for key, au in sp.feed(chunk):
                    if not sent_config and sp.sps:
                        yield (-1, json.dumps({"type": "config", "codec": codec_string(sp.sps)}).encode())
                        sent_config = True
                    yield (KEY if key else DELTA, au)
            for key, au in sp.flush():
                yield (KEY if key else DELTA, au)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if not got_any:
            raise RuntimeError("screenrecord produced no video (device may not support H.264 encoding)")
        if os.environ.get("INFINITEBUILD_STREAM_ONCE"):  # tests
            return
        await asyncio.sleep(0.2)  # next segment


async def ios_h264(serial: str, fps: int = 30) -> AsyncIterator[tuple[int, bytes]]:
    """iOS simulator video via idb (H.264, same frame splitting as Android)."""
    from .ios import IDB
    proc = await asyncio.create_subprocess_exec(
        IDB, "video-stream", "--udid", serial.removeprefix("ios-"), "--format", "h264", "--fps", str(fps),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    sp = AUSplitter()
    sent_config = False
    got_any = False
    try:
        assert proc.stdout
        while True:
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            got_any = True
            for key, au in sp.feed(chunk):
                if not sent_config and sp.sps:
                    yield (-1, json.dumps({"type": "config", "codec": codec_string(sp.sps)}).encode())
                    sent_config = True
                yield (KEY if key else DELTA, au)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if not got_any:
        raise RuntimeError("idb video-stream produced no video (is idb installed?)")


async def web_jpeg(dev, quality: int = 70, max_width: int = 1280) -> AsyncIterator[tuple[int, bytes]]:
    """Chrome screencast frames for a web device (pushed only when the page changes)."""
    import base64

    cdp = await dev.context.new_cdp_session(dev.page)
    q: asyncio.Queue = asyncio.Queue(maxsize=3)

    def on_frame(params):
        asyncio.ensure_future(cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]}))
        if q.full():
            try:
                q.get_nowait()  # drop the oldest frame rather than lag
            except asyncio.QueueEmpty:
                pass
        q.put_nowait(base64.b64decode(params["data"]))

    cdp.on("Page.screencastFrame", on_frame)
    await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": quality,
                                            "maxWidth": max_width, "everyNthFrame": 1})
    try:
        while True:
            yield (JPEG, await q.get())
    finally:
        try:
            await cdp.send("Page.stopScreencast")
            await cdp.detach()
        except Exception:  # noqa: BLE001
            pass


class StreamHub:
    """One producer per device, shared by every viewer. Keeps the current group of
    pictures (last key frame + following frames) so a new viewer can start decoding
    immediately, even if the screen is static and no new frames are coming."""

    def __init__(self):
        self.subs: dict[str, set[asyncio.Queue]] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.config: dict[str, str] = {}
        self.gop: dict[str, list[tuple[int, bytes]]] = {}
        self.errors: dict[str, str] = {}
        self.devs: dict[str, object] = {}

    def _source(self, dev):
        if dev.serial.startswith("web-"):
            return web_jpeg(dev)
        if dev.serial.startswith("ios-"):
            return ios_h264(dev.serial)
        return android_h264(dev.serial)

    async def subscribe(self, dev) -> asyncio.Queue:
        s = dev.serial
        self.devs[s] = dev
        q: asyncio.Queue = asyncio.Queue(maxsize=240)
        self.subs.setdefault(s, set()).add(q)
        self._prime(s, q)
        if not self.gop.get(s):
            asyncio.create_task(self._snapshot(dev, [q]))  # a still screen sends no video: show it now
        if s not in self.tasks or self.tasks[s].done():
            self.errors.pop(s, None)
            self.tasks[s] = asyncio.create_task(self._produce(dev))
        return q

    async def reset(self, serial: str) -> None:
        """Restart a device's stream (e.g. after its screen size changed)."""
        t = self.tasks.pop(serial, None)
        if t:
            t.cancel()
            try:
                await t
            except BaseException:  # noqa: BLE001
                pass
        self.gop.pop(serial, None)
        self.config.pop(serial, None)
        if self.subs.get(serial) and serial in self.devs:
            self.tasks[serial] = asyncio.create_task(self._produce(self.devs[serial]))
            asyncio.create_task(self._snapshot(self.devs[serial], list(self.subs[serial]), delay=1.0))

    def unsubscribe(self, serial: str, q: asyncio.Queue) -> None:
        self.subs.get(serial, set()).discard(q)
        if not self.subs.get(serial):
            asyncio.get_event_loop().call_later(8, self._maybe_stop, serial)

    def _maybe_stop(self, serial: str) -> None:
        if not self.subs.get(serial) and serial in self.tasks:
            self.tasks.pop(serial).cancel()
            self.gop.pop(serial, None)
            self.config.pop(serial, None)

    async def _snapshot(self, dev, queues: list, delay: float = 0.0) -> None:
        """Send one JPEG of the current screen to viewers that have no picture yet.
        Android's recorder only emits frames when the screen changes, so a device
        sitting still would otherwise stay black until someone touches it."""
        try:
            if delay:
                await asyncio.sleep(delay)
            if self.gop.get(dev.serial):
                return  # video already arrived
            jpg, _ = await dev.screenshot_jpeg(1600, 80)
            if self.gop.get(dev.serial):
                return
            for q in queues:
                if not q.full():
                    q.put_nowait((JPEG, jpg))
        except Exception:  # noqa: BLE001
            pass

    def _prime(self, s: str, q: asyncio.Queue) -> None:
        if s in self.config:
            q.put_nowait(("config", self.config[s]))
        for item in self.gop.get(s, []):
            if q.full():
                break
            q.put_nowait(item)

    async def _produce(self, dev) -> None:
        s = dev.serial
        try:
            async for kind, data in self._source(dev):
                if kind == -1:
                    self.config[s] = data.decode()
                    item = ("config", self.config[s])
                else:
                    if kind in (KEY, JPEG):
                        self.gop[s] = []
                    g = self.gop.setdefault(s, [])
                    if len(g) < 600:
                        g.append((kind, data))
                    item = (kind, data)
                for q in list(self.subs.get(s, ())):
                    if q.full():  # slow viewer: drop its backlog, restart from the last key frame
                        while not q.empty():
                            q.get_nowait()
                        self._prime(s, q)
                    else:
                        q.put_nowait(item)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.errors[s] = str(e)
            for q in list(self.subs.get(s, ())):
                q.put_nowait(("error", str(e)))


HUB = StreamHub()
