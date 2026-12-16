# InfiniteBuild architecture

```
 Claude / any MCP client          Browser (dashboard.html)            CLI (infinitebuild ...)
          │ MCP (stdio)                    │ HTTP + WebSocket                 │
          ▼                                ▼                                  ▼
   mcp_server.py ──────────────── dashboard.py (aiohttp) ─────────────── __main__.py
          │                                │
          └──────────────┬─────────────────┘
                         ▼
                     fleet.py   ← one list of every device: Android (adb), iOS (simctl), web (Playwright)
                         │
     ┌───────────────────┼────────────────────────┐
     ▼                   ▼                        ▼
 device.py           ios.py                    web.py
 Device (adb)        IOSDevice (simctl+idb)    WebDevice (Chromium)
     │                   │
 backends.py         ios.py: IOSBackend
 RedroidBackend (Docker) / AvdBackend (emulator)
```

## Devices: one interface, three platforms

Everything above `fleet.py` talks to devices through the same methods, so features work on every platform:

| Method | Android `Device` | iOS `IOSDevice` | Web `WebDevice` |
|---|---|---|---|
| `screenshot()`, `frame()`, `screenshot_jpeg()` | raw `screencap` | `simctl io screenshot` | Playwright |
| `tap`, `swipe`, `long_press`, `type_text`, `key` | `adb shell input` | `idb ui ...` | mouse/keyboard |
| `ui_elements`, `find`, `wait_for` | uiautomator XML | `idb ui describe-all` | DOM |
| `launch`, `install`, `stop_app`, `clear_app` | `am`, `pm`, `adb install` | `simctl launch/install/terminate` | URL / cookies |
| `logs`, `crashes`, `clear_logs` | logcat | `simctl spawn log` + crash reports | console errors |
| `set_location`, `set_screen`, `size`, `info` | `geo fix` / test provider, `wm size` | `simctl location`, (fixed per model) | geolocation, viewport |

A platform that can't do something raises `AdbError` with a clear message instead of silently doing nothing.

**Serials:** Android uses adb serials (`emulator-5554`, `127.0.0.1:5600`), iOS uses `ios-<UDID>`, web uses `web-N`. Any tool's `devices` argument also takes fleet indexes (`0-3`) or device names (`labels.py`).

## Backends

A backend starts and stops devices of one kind. To add one (e.g. Genymotion, USB phones, a cloud provider), implement:

```python
class MyBackend:
    name = "mine"
    async def up(self, count: int, start_index: int = -1, profile: str = "phone", image=None) -> list[str | Exception]: ...
    async def down(self) -> int: ...
    # optional: save_state / load_state / pause / resume / watchdog
```

Register it in `get_backend()` (`backends.py`). Devices it starts only need to show up in `adb devices` (Android) or `simctl list` (iOS) to join the fleet.

| Backend | Where | Notes |
|---|---|---|
| `redroid` | Linux + Docker | Densest: 50–100+ devices per server; lean mode; Sunmi images; Play services via `build-image --gapps` |
| `avd` | macOS / Linux / Windows | Official emulator, headless; one AVD per device type; fast-boot snapshots; watchdog |
| `ios` | macOS + Xcode | iOS simulators; needs `idb` for taps and typing |
| web | anywhere | Headless Chromium contexts, lives inside the MCP/dashboard process |

## Live video (`stream.py`)

Android: `screenrecord --output-format=h264` (the phone's own encoder), split into frames by `AUSplitter` and sent over WebSocket. The browser decodes it with WebCodecs. iOS: `idb video-stream --format h264` uses the same path. Web: Chrome's screencast pushes JPEGs. `StreamHub` runs one encoder per device for all viewers and sends a snapshot first, because a still screen produces no video frames.

## API capture (`network.py`, `mitm_addon.py`)

One mitmproxy process with a listening port per device, so every request is tagged with the device that made it. The addon also applies network conditions and mocks, re-reading its JSON config files whenever they change. mitmproxy lives in its own virtualenv because its pinned dependencies conflict with `mcp`.

## State on disk (`~/.infinitebuild/`)

`config.json` (default image, lean settings), `labels.json` (device names), `devloop.json` (build fingerprints, installed APK hashes), `paused.json`, `network/` (flows, mocks, conditions, proxy ports). The CLI, the dashboard and the MCP server are separate processes, and they share state through these files and through adb/simctl, never through memory.

## Tests

Everything runs against fakes (`scripts/fake_adb.py`, `fake_docker.py`, `fake_xcrun.py`, `fake_idb.py`), so CI needs no emulator. If you add device behavior, teach the fake first, then write the test.
