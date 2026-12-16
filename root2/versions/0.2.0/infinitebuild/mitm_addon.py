"""mitmproxy addon: writes every HTTP(S) call as one JSON line, tagged with the
device that made it (each device talks to its own proxy port). It also applies
per-device network conditions (latency, bandwidth, loss, offline) and API mocks.
Config files are re-read whenever they change, so no proxy restart is needed."""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import time
from pathlib import Path

NET_DIR = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild")) / "network"
PORTS = NET_DIR / "ports.json"
FLOWS = NET_DIR / "flows.jsonl"
CONDITIONS = NET_DIR / "conditions.json"   # {serial|"all": {latency_ms, kbps, loss, offline}}
MOCKS = NET_DIR / "mocks.json"             # [ {id, device, method, match, status, body, headers, delay_ms, times} ]
MAX_BODY = int(os.environ.get("INFINITEBUILD_MAX_BODY", 65536))

TEXTY = ("json", "text", "xml", "javascript", "x-www-form-urlencoded", "graphql")


def _load_posthog():
    # this file runs inside mitmproxy's own Python, where InfiniteBuild isn't installed: load the
    # PostHog helper (standard library only) straight from its file
    import importlib.util
    spec = importlib.util.spec_from_file_location("ib_posthog", Path(__file__).with_name("posthog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


try:
    PH = _load_posthog()
except Exception:  # noqa: BLE001 - analytics capture is optional
    PH = None


def _inflate(data: bytes, enc: str, limit: int) -> bytes | None:
    import zlib
    if enc not in ("gzip", "x-gzip", "deflate"):
        return None
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS if "gzip" in enc else zlib.MAX_WBITS)
        return d.decompress(data, limit)
    except zlib.error:
        try:
            return zlib.decompressobj(-zlib.MAX_WBITS).decompress(data, limit)
        except zlib.error:
            return None


def _body(msg) -> str | None:
    if msg is None or not msg.raw_content:
        return None
    ctype = msg.headers.get("content-type", "").lower()
    if not any(t in ctype for t in TEXTY) and ctype:
        return f"<{len(msg.raw_content)} bytes {ctype}>"
    enc = msg.headers.get("content-encoding", "").lower().strip()
    if enc and enc != "identity":
        # decode at most what we keep: a small compressed body can expand to gigabytes
        raw = _inflate(msg.raw_content, enc, MAX_BODY * 4 + 1)
        if raw is None:
            return f"<{len(msg.raw_content)} bytes, {enc}-compressed>"
        text = raw.decode("utf-8", "replace")
        return text[:MAX_BODY] + ("…<truncated>" if len(raw) > MAX_BODY else "")
    try:
        text = msg.get_text(strict=False) or ""
    except Exception:  # noqa: BLE001
        return f"<{len(msg.raw_content)} bytes, undecodable>"
    return text[:MAX_BODY] + ("…<truncated>" if len(text) > MAX_BODY else "")


class _Watched:
    def __init__(self, path: Path, default):
        self.path, self.default, self.mtime, self.value = path, default, -1.0, default

    def get(self):
        try:
            m = self.path.stat().st_mtime
        except OSError:
            self.value, self.mtime = self.default, -1.0
            return self.value
        if m != self.mtime:
            try:
                self.value, self.mtime = json.loads(self.path.read_text()), m
            except ValueError:
                pass
        return self.value


class FleetRecorder:
    def __init__(self):
        NET_DIR.mkdir(parents=True, exist_ok=True)
        self._ports = _Watched(PORTS, {})
        self._cond = _Watched(CONDITIONS, {})
        self._mocks = _Watched(MOCKS, [])
        self._mock_hits: dict[str, int] = {}
        self._n = 0
        self._out = open(FLOWS, "a", buffering=1)

    def _device(self, flow) -> str:
        port = str(flow.client_conn.sockname[1]) if flow.client_conn.sockname else "?"
        return self._ports.get().get(port, f"port:{port}")

    # ---- conditions + mocks ----------------------------------------------
    async def request(self, flow):
        from mitmproxy import http

        dev = self._device(flow)
        flow.metadata["df_device"] = dev
        conds = self._cond.get()
        c = conds.get(dev) or conds.get("all") or {}
        if c.get("offline"):
            flow.kill()
            return
        if c.get("loss") and random.random() < float(c["loss"]):
            flow.kill()
            return
        if c.get("latency_ms"):
            jitter = float(c.get("jitter_ms", 0))
            await asyncio.sleep(max(0.0, (float(c["latency_ms"]) + random.uniform(-jitter, jitter)) / 1000))
        if PH is not None and flow.request.method == "POST":
            k = PH.kind(flow.request.pretty_url)
            if k == "capture":
                try:
                    events = PH.parse(flow.request.pretty_url, dict(flow.request.headers), flow.request.raw_content)
                except Exception:  # noqa: BLE001
                    events = []
                held = PH.mode() == "hold"
                PH.record(dev, flow.request.pretty_url, events, held)
                if held:   # test events stay out of the real PostHog project
                    status, body = PH.held_answer(flow.request.pretty_url, events)
                    flow.response = http.Response.make(status, json.dumps(body).encode(),
                                                       {"content-type": "application/json"})
                    flow.metadata["df_mock"] = "posthog-hold"
                    return
        for m in self._mocks.get():
            if m.get("device", "all") not in ("all", dev):
                continue
            if m.get("method") and m["method"].upper() != flow.request.method:
                continue
            if not re.search(m["match"], flow.request.pretty_url):
                continue
            hits = self._mock_hits.get(m["id"], 0)
            if m.get("times") and hits >= int(m["times"]):
                continue
            self._mock_hits[m["id"]] = hits + 1
            if m.get("delay_ms"):
                await asyncio.sleep(float(m["delay_ms"]) / 1000)
            body = m.get("body", "")
            if not isinstance(body, str):
                body = json.dumps(body)
            headers = {"content-type": "application/json", **(m.get("headers") or {})}
            flow.response = http.Response.make(int(m.get("status", 200)), body.encode(), headers)
            flow.metadata["df_mock"] = m["id"]
            return

    async def _throttle(self, flow):
        dev = flow.metadata.get("df_device") or self._device(flow)
        conds = self._cond.get()
        c = conds.get(dev) or conds.get("all") or {}
        kbps = float(c.get("kbps") or 0)
        if kbps > 0 and flow.response and flow.response.raw_content:
            # simulate bandwidth: hold the response for size / bandwidth
            await asyncio.sleep(min(60.0, len(flow.response.raw_content) * 8 / (kbps * 1000)))

    def _write(self, flow, error: str | None = None) -> None:
        req, resp = flow.request, flow.response
        self._n += 1
        rec = {
            "id": f"{int(time.time() * 1000)}-{self._n}",
            "device": self._device(flow),
            "ts": req.timestamp_start,
            "ms": round(((resp.timestamp_end if resp and resp.timestamp_end else time.time())
                         - req.timestamp_start) * 1000, 1),
            "method": req.method,
            "url": req.pretty_url,
            "host": req.pretty_host,
            "path": req.path.split("?")[0],
            "status": resp.status_code if resp else None,
            "error": error,
            "req_headers": dict(req.headers),
            "req_body": _body(req),
            "resp_headers": dict(resp.headers) if resp else {},
            "resp_body": _body(resp),
            "resp_size": len(resp.raw_content or b"") if resp else 0,
            "mock": flow.metadata.get("df_mock"),
        }
        self._out.write(json.dumps(rec) + "\n")

    async def response(self, flow):
        if PH is not None and flow.response is not None and PH.kind(flow.request.pretty_url) == "flags":
            over = PH.flag_overrides(flow.metadata.get("df_device") or self._device(flow))
            if over:
                try:
                    flow.response.content = PH.patch_flags(flow.response.content, over)
                    flow.response.headers["content-type"] = "application/json"
                    flow.metadata["df_mock"] = "posthog-flags"
                except Exception:  # noqa: BLE001
                    pass
        if not flow.metadata.get("df_mock"):
            await self._throttle(flow)
        self._write(flow)

    def error(self, flow):
        self._write(flow, error=str(flow.error) if flow.error else "connection error")


addons = [FleetRecorder()]
