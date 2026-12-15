"""View-only share links: let someone watch chosen devices live (a client, a teammate, Phillip)
without being able to tap, type, install or see anything else.

    infinitebuild share --devices "POS · cashier" --minutes 30            # link on this computer
    infinitebuild share --devices 0,1 --minutes 30 --public                # internet link (cloudflared)

Internet links go through a Cloudflare quick tunnel (free, no account). Requests that come through
the tunnel can only open share pages: the dashboard, controls and APIs stay private.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
FILE = HOME / "shares.json"
PORT = int(os.environ.get("INFINITEBUILD_PORT", 8787))


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}
    now = time.time()
    return {k: v for k, v in d.items() if v["expires"] > now}


def _save(d: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(d, indent=1))
    FILE.chmod(0o600)


def get(token: str) -> dict | None:
    s = _load().get(token)
    return s if s and s["expires"] > time.time() else None


def revoke(token: str | None = None) -> int:
    d = _load()
    gone = [k for k in d if token in (None, k)]
    for k in gone:
        pid = d[k].get("tunnel_pid")
        if pid:
            from .plat import kill
            kill(pid)
        del d[k]
    _save(d)
    return len(gone)


def _tunnel(minutes: int) -> tuple[str, int]:
    from .plat import IS_WIN, detached, kill_later, which
    exe = which("cloudflared", ["/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared",
                                r"%ProgramFiles(x86)%\cloudflared\cloudflared.exe", r"%ProgramFiles%\cloudflared\cloudflared.exe"])
    if not exe:
        raise RuntimeError("internet links need cloudflared: " + ("winget install Cloudflare.cloudflared" if IS_WIN
                                                                    else "brew install cloudflared"))
    log = HOME / f"tunnel-{int(time.time())}.log"
    proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PORT}"],
                            stdout=subprocess.DEVNULL, stderr=open(log, "w"), **detached())
    # stop the tunnel when the link expires, even if InfiniteBuild isn't running then
    kill_later(proc.pid, minutes * 60, str(log))
    deadline = time.time() + 25
    while time.time() < deadline:
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", log.read_text() if log.exists() else "")
        if m:
            return m.group(0), proc.pid
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    proc.kill()
    raise RuntimeError("the tunnel didn't start (is this computer online?)")


async def create(devices: str = "all", minutes: int = 60, public: bool = False, note: str = "") -> str:
    from .policy import allowed
    if public and not allowed("outbound"):
        raise PermissionError("public links are turned off by policy (outbound); a link on this network still works")
    from . import fleet
    from .labels import get as label
    devs = await fleet.devices(devices, respect_claims=False)
    if not devs:
        raise RuntimeError("no devices match")
    minutes = max(1, min(int(minutes), 24 * 60))
    token = secrets.token_urlsafe(18)
    rec = {"devices": [d.serial for d in devs], "expires": time.time() + minutes * 60, "note": note,
           "created": time.time()}
    lines = []
    if public:
        url, pid = _tunnel(minutes)
        rec["tunnel_pid"] = pid
        lines.append(f"Internet link (view-only, {minutes} min): {url}/s/{token}")
    d = _load()
    d[token] = rec
    _save(d)
    lines.append(f"On this computer: http://localhost:{PORT}/s/{token}")
    names = ", ".join(label(d.serial) or d.serial for d in devs)
    lines.append(f"Shows {len(devs)} device(s): {names}. Viewers can watch only; they can't control anything.")
    lines.append(f"Stop sharing early: infinitebuild share-stop {token[:8]}")
    return "\n".join(lines)


async def create_control(minutes: int = 60, public: bool = False, device: str = "") -> dict:
    """A private link that opens the FULL dashboard (control included), e.g. inside Claude's browser
    panel. It expires; anyone with the link can control the devices until then, so share it with no one."""
    from .policy import allowed
    if public and not allowed("outbound"):
        raise PermissionError("public links are turned off by policy (outbound); a link on this network still works")
    minutes = max(1, min(int(minutes), 12 * 60))
    token = secrets.token_urlsafe(24)
    rec = {"control": True, "devices": [], "expires": time.time() + minutes * 60, "created": time.time()}
    out = {"minutes": minutes}
    q = f"?device={device}&view=device" if device else ""
    if public:
        url, pid = _tunnel(minutes)
        rec["tunnel_pid"] = pid
        out["public"] = f"{url}/c/{token}{q}"
    d = _load()
    d[token] = rec
    _save(d)
    out["local"] = f"http://localhost:{PORT}/c/{token}{q}"
    out["token"] = token
    return out


def control_ok(token: str) -> bool:
    s = get(token)
    return bool(s and s.get("control"))


def is_tunneled(req) -> bool:
    """Requests that arrived through a tunnel or proxy (never local browser tabs)."""
    h = req.headers
    return any(k in h for k in ("Cf-Connecting-Ip", "X-Forwarded-For", "Cf-Ray", "X-Forwarded-Host"))


SHARE_HTML = r"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>InfiniteBuild · live view</title><style>
body{margin:0;background:#f6f7f9;color:#1d2433;font:14px/1.45 Inter,-apple-system,system-ui,sans-serif}
header{display:flex;align-items:center;gap:10px;padding:14px 22px;background:#fff;border-bottom:1px solid #e4e6eb}
.logo{font-weight:650;display:flex;gap:8px;align-items:center}.logo i{width:20px;height:20px;border-radius:6px;background:linear-gradient(135deg,#0b63e5,#5aa2ff)}
.pill{background:#f3f4f6;color:#6b7280;border-radius:999px;padding:3px 10px;font-size:12px}.sp{flex:1}
#grid{display:flex;flex-wrap:wrap;gap:18px;padding:24px;justify-content:center}
.t{background:#fff;border:1px solid #e4e6eb;border-radius:12px;padding:10px;width:min(360px,90vw)}
.t canvas{width:100%;border-radius:8px;background:#0b0d12;display:block}.t b{display:block;margin-top:8px}.t span{color:#6b7280;font-size:12px}
.live{background:#e11d48;color:#fff;font-size:10px;font-weight:700;border-radius:4px;padding:1px 5px;margin-left:6px}
</style></head><body><header><div class=logo><i></i>InfiniteBuild</div><span class=pill>View only</span><span class=sp></span><span class=pill id=exp></span></header>
<div id=grid></div><script>
const T=location.pathname.split('/')[2];
class SV{constructor(s,c){this.c=c;this.x=c.getContext('2d');this.ts=0;const w=new WebSocket((location.protocol=='https:'?'wss':'ws')+'://'+location.host+'/s/'+T+'/ws/'+encodeURIComponent(s));
 w.binaryType='arraybuffer';w.onmessage=e=>this.m(e.data);this.w=w}
 d(src,W,H){if(this.c.width!=W||this.c.height!=H){this.c.width=W;this.c.height=H}this.x.drawImage(src,0,0)}
 async m(d){if(typeof d=='string'){const m=JSON.parse(d);if(m.type!='config'||!('VideoDecoder' in window))return;
  if(this.k&&this.k.state!='closed')try{this.k.close()}catch(e){}
  this.k=new VideoDecoder({output:f=>{this.d(f,f.displayWidth,f.displayHeight);f.close()},error:e=>{}});this.k.configure({codec:m.codec,optimizeForLatency:true});this.n=true;return}
  const u=new Uint8Array(d),kind=u[0],b=u.subarray(1);
  if(kind==2){const i=await createImageBitmap(new Blob([b],{type:'image/jpeg'}));this.d(i,i.width,i.height);i.close();return}
  if(!this.k||this.k.state!='configured')return;if(this.n&&kind!=1)return;this.n=false;
  try{this.k.decode(new EncodedVideoChunk({type:kind==1?'key':'delta',timestamp:(this.ts+=33333),data:b}))}catch(e){}}}
fetch('/s/'+T+'/devices').then(r=>r.json()).then(d=>{if(d.error){document.getElementById('grid').textContent=d.error;return}
 document.getElementById('exp').textContent='Link ends '+new Date(d.expires*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
 for(const v of d.devices){const t=document.createElement('div');t.className='t';t.innerHTML='<canvas></canvas><b></b><span></span>';
  {const b=t.querySelector('b'),l=document.createElement('span');b.textContent=v.label||v.kind;l.className='live';l.textContent='LIVE';b.appendChild(l)}t.querySelector('span').textContent=v.kind+(v.w?' · '+v.w+'×'+v.h:'');
  document.getElementById('grid').appendChild(t);new SV(v.serial,t.querySelector('canvas'))}})
</script></body></html>"""
